"""
Ranking: how well each job fits the candidate.

Every job gets signals, each between 0 and 1:

  skills       required skills the candidate has: by name or alias, mentioned
               in their experience or projects, then by embedding
  preferred    nice-to-have skills the candidate has
  detail       each requirement and duty against the candidate's single best
               matching experience or project (not one blob of the resume)
  profile      the whole profile against the whole job
  title        job title against the role searched for and recent job titles
  experience   years asked for against the candidate's years
  seniority    the job's level against the candidate's years
  employment   internship, contract or full-time against what they want
  location     city, and the remote preference
  completeness how much the posting said

Stage 1 scores every job from these. Stage 2 has a cross-encoder read the
candidate and each of the top RERANK_TOP_K jobs together, adds that as one
more signal and re-orders them. The weights come from
app/data/ranking_weights.json, fitted on labelled candidate-job pairs and
thumbs-up/down feedback (python -m app.ranking.fit_weights); recency is a
small fixed tie-breaker. The score maps to a tier: strong, good, stretch or
weak.

Some jobs are never shown as a good or strong match, however well the rest
fits (see `cannot_be_good`): ones built on a language the candidate doesn't
know (app/core/stacks.py), far above their level, or whose posting says too
little to tell. The first and last also lose points.

Skills the user insists on are checked against each posting
(app/core/must_haves.py): jobs that have them all come first, then those that
can't be told, then those missing one. Skills they'd only like add a little.

The user's own thumbs up/down then move jobs: one they passed on drops to
the bottom, and jobs resembling ones they liked move up a little. Jobs
resembling one they passed on move down only if it was passed on for what it
is, not for its city, pay or company. See `personal_adjustments`.

Jobs in a place or company the user skips aren't ranked at all, and one that
needs a technology they avoid ranks lower (app/core/avoid.py).
"""

import json
import logging
import math
import os
import re
import threading
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path

import torch
from sentence_transformers import CrossEncoder, SentenceTransformer
from sentence_transformers.util import cos_sim

from app.core.avoid import APPLIED, NOT_A_MATCH, REASONS, WRONG_TECHNOLOGY, avoided_skill, needs_skill, ruled_out
from app.core.currency import preference_currency
from app.core.experience import estimate_experience_years
from app.core.jd_signals import seniority_from_title
from app.core.must_haves import MET, MISSING, UNKNOWN, check_skills, overall
from app.core.job_locations import is_remote_text, location_matches, remote_open_to_market
from app.core.skills import aliases_for, is_known, normalize_skill
from app.core.stacks import CandidateStacks, stack_fit, title_is_their_stack
from app.mcp_servers.job_board_server import role_matches_title

logger = logging.getLogger(__name__)

WEIGHTS_FILE = Path(__file__).resolve().parent.parent / "data" / "ranking_weights.json"

# Per model: how close two skill names must be to count as the same skill
# when name, alias and resume text all failed. Models differ a lot: bge-small
# puts "Java" and "JavaScript" at 0.83, MiniLM at 0.40.
EMBEDDING_MODELS = {
    "all-MiniLM-L6-v2": {"skill_threshold": 0.75, "prefix": ""},
    "BAAI/bge-small-en-v1.5": {"skill_threshold": 0.88, "prefix": ""},
    "intfloat/e5-small-v2": {"skill_threshold": 0.93, "prefix": "query: "},
}
DEFAULT_EMBEDDING_MODEL = "all-MiniLM-L6-v2"
DEFAULT_RERANKER_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"
RERANK_TOP_K = int(os.getenv("RERANK_TOP_K", "20"))
# Labels judge fit, not freshness, so recency can't be fitted; it only
# breaks near-ties
RECENCY_WEIGHT = 0.04
# Taken off a job whose main language the candidate doesn't know; half for one
# they know but don't mainly use. The graded pairs hold too few such jobs to fit
# it, so it was chosen on those pairs and a real search (evals/ranking)
OTHER_STACK_PENALTY = 0.25
# Taken off a posting that lists no skills and no duties. Its title and city can
# fit perfectly while nothing shows that the work does
NO_DETAILS_PENALTY = 0.03
SENIORITY_GAP = 0.3  # a seniority signal under this: the job is far above their level
# A job asks for far more experience than they have when theirs is under this
# share of the years it states, and more than a small step short of them
ENOUGH_YEARS = 0.7
SMALL_STEP_YEARS = 1.5

FEATURES = ["skills", "preferred", "detail", "profile", "title", "experience", "seniority",
            "employment", "location", "completeness"]
RERANK_FEATURE = "rerank"
# Raw similarities are mapped onto 0-1 with these ranges (per model, fitted)
SCALED_FEATURES = ["detail", "profile", "title"]
NEUTRAL = 0.5  # a signal the posting gives no information for

# Used when no fitted weights exist: a hand-set starting point
DEFAULT_WEIGHTS = {
    "embedding_model": DEFAULT_EMBEDDING_MODEL,
    "reranker_model": None,
    "scales": {"detail": [0.15, 0.65], "profile": [0.2, 0.7], "title": [0.2, 0.8]},
    "stage1": {"bias": 0.0, "weights": {
        "skills": 0.25, "preferred": 0.02, "detail": 0.15, "profile": 0.10, "title": 0.15, "experience": 0.08,
        "seniority": 0.07, "employment": 0.04, "location": 0.12, "completeness": 0.02}},
    "stage2": None,
    "use_reranker": False,
    "tiers": {"strong": 0.70, "good": 0.55, "stretch": 0.40},
}

# Thumbs up/down: how far a vote moves jobs that resemble the voted one.
# Job-to-job similarity with bge-small: related postings ~0.74 (median),
# unrelated ~0.64, so resemblance runs from 0 at 0.66 to 1 at 0.82
VOTE_SIMILAR_WEIGHT = 0.08
VOTE_RESEMBLANCE_RANGE = (0.66, 0.82)
# With no reason given, a thumbs down may be about the city or the pay, so it
# says half as much about similar jobs; a reason like "pay too low" says nothing
UNEXPLAINED_VOTE = 0.5
# A job that needs a technology the user asked to avoid
AVOIDED_SKILL_PENALTY = 0.15
# A job with every skill the user would like ("ideally AWS") gains this much
NICE_TO_HAVE_BONUS = 0.04
VOTED_DOWN_PENALTY = 0.35     # the job itself: out of the way
VOTED_UP_BONUS = 0.03

TIER_LABELS = {"strong": "Strong match", "good": "Good match", "stretch": "Stretch", "weak": "Weak match"}


# ── Models and weights ────────────────────────────────────────────────────────

_weights: dict | None = None
_model = None
_model_name = None
_reranker = None
_model_lock = threading.Lock()
_reranker_lock = threading.Lock()


def load_weights() -> dict:
    global _weights
    if _weights is None:
        try:
            _weights = {**DEFAULT_WEIGHTS, **json.loads(WEIGHTS_FILE.read_text(encoding="utf-8"))}
        except (OSError, ValueError) as e:
            logger.warning("No ranking weights (%s); using the defaults", e)
            _weights = dict(DEFAULT_WEIGHTS)
    return _weights


def embedding_model_name() -> str:
    return os.getenv("EMBEDDING_MODEL") or load_weights().get("embedding_model") or DEFAULT_EMBEDDING_MODEL


def reranker_model_name() -> str | None:
    """The cross-encoder for the second pass. By default it runs only when
    the fit found it helped; RERANKER_MODEL=off or =<model name> overrides."""
    weights = load_weights()
    if not weights.get("stage2"):
        return None
    setting = os.getenv("RERANKER_MODEL")
    if setting is not None:
        return None if setting.lower() in ("", "off", "none", "0") else setting
    return weights.get("reranker_model") if weights.get("use_reranker") else None


def get_model() -> SentenceTransformer:
    """The embedding model, loaded once (from worker threads, hence the lock)."""
    global _model, _model_name
    if _model is None:
        with _model_lock:
            if _model is None:
                _model_name = embedding_model_name()
                _model = SentenceTransformer(_model_name, device="cpu")
    return _model


def get_reranker() -> CrossEncoder | None:
    global _reranker
    name = reranker_model_name()
    if not name:
        return None
    if _reranker is None:
        with _reranker_lock:
            if _reranker is None:
                _reranker = CrossEncoder(name, device="cpu", max_length=384)
    return _reranker


def warm_up() -> None:
    get_model()
    get_reranker()


class Embeddings:
    """Encodes each distinct text once; keeps recent ones across searches
    (refinements and broadened rounds re-rank mostly the same jobs)."""

    MAX_CACHED = 6000
    # Every text in a batch is padded to its longest. Next to a whole resume, 64
    # skill names took five times as long as they do in batches of 8
    BATCH_SIZE = 8
    _shared: "OrderedDict[tuple[str, str], torch.Tensor]" = OrderedDict()
    _shared_lock = threading.Lock()

    def __init__(self, model, model_name: str):
        self.model = model
        self.name = model_name
        self.prefix = EMBEDDING_MODELS.get(model_name, {}).get("prefix", "")
        self.vectors: dict[str, torch.Tensor] = {}

    def add(self, texts) -> None:
        missing = []
        with self._shared_lock:
            for text in dict.fromkeys(t for t in texts if t):
                if text in self.vectors:
                    continue
                cached = self._shared.get((self.name, text))
                if cached is not None:
                    self.vectors[text] = cached
                else:
                    missing.append(text)
        if not missing:
            return
        encoded = self.model.encode([self.prefix + t for t in missing], convert_to_tensor=True,
                                    normalize_embeddings=True, batch_size=self.BATCH_SIZE, show_progress_bar=False)
        with self._shared_lock:
            for text, vector in zip(missing, encoded):
                self.vectors[text] = vector
                self._shared[(self.name, text)] = vector
            while len(self._shared) > self.MAX_CACHED:
                self._shared.popitem(last=False)

    def similarity(self, texts_a: list[str], texts_b: list[str]) -> torch.Tensor:
        a = torch.stack([self.vectors[t] for t in texts_a])
        b = torch.stack([self.vectors[t] for t in texts_b])
        return cos_sim(a, b)


# ── The candidate ─────────────────────────────────────────────────────────────

def build_candidate_text(candidate_profile: dict) -> str:
    """The whole profile as one text."""
    parts = []
    skills = candidate_profile.get("skills", [])
    if skills:
        parts.append("Skills: " + ", ".join(skills))
    for exp in candidate_profile.get("experience", []):
        parts.append(f"{exp.get('title', '')}: {' '.join(exp.get('bullets', []))}")
    for proj in candidate_profile.get("projects", []):
        techs = ", ".join(proj.get("technologies", []))
        parts.append(f"Project {proj.get('name', '')}: {proj.get('description', '') or ''} ({techs})")
    return " | ".join(parts)


def _candidate_units(profile: dict) -> list[str]:
    """Each experience and each project on its own, so a requirement is
    matched against the one piece of work that shows it."""
    units = []
    for exp in profile.get("experience") or []:
        head = " at ".join(x for x in (exp.get("title"), exp.get("company")) if x)
        units.append(f"{head}: {' '.join(exp.get('bullets') or [])}"[:600])
    for proj in profile.get("projects") or []:
        techs = ", ".join(proj.get("technologies") or [])
        text = f"{proj.get('name', '')}: {proj.get('description') or ''} {' '.join(proj.get('bullets') or [])} ({techs})"
        units.append(text[:600])
    if not units and profile.get("skills"):
        units.append("Skills: " + ", ".join(profile["skills"]))
    return units


def candidate_summary(profile: dict, preferences: dict, years: float) -> str:
    """What the cross-encoder reads about the candidate."""
    titles = [e.get("title") for e in profile.get("experience") or [] if e.get("title")][:2]
    lines = [f"Looking for: {preferences.get('role') or ', '.join(titles) or 'a role'}",
             f"Experience: {years:.0f} years" + (f" as {', '.join(titles)}" if titles else ""),
             "Skills: " + ", ".join((profile.get("skills") or [])[:20])]
    for exp in (profile.get("experience") or [])[:2]:
        lines.append(" ".join((exp.get("bullets") or [])[:2]))
    return "\n".join(lines)[:1200]


class Candidate:
    def __init__(self, profile: dict, preferences: dict):
        self.profile = profile
        self.preferences = preferences or {}
        self.years = estimate_experience_years(profile.get("experience", []), profile.get("projects", []))
        self.skills = [s for s in profile.get("skills") or [] if isinstance(s, str) and s.strip()]
        self.skill_keys = set()
        for skill in self.skills:
            canonical = normalize_skill(skill) or skill
            self.skill_keys.add(canonical.lower())
            self.skill_keys.update(aliases_for(canonical))
        self.units = _candidate_units(profile)
        self.text = build_candidate_text(profile)
        self.full_text = " ".join([self.text, *self.units]).lower()
        self.role = (self.preferences.get("role") or "").strip()
        self.recent_titles = [e.get("title") for e in profile.get("experience") or [] if e.get("title")][:2]
        self.summary = candidate_summary(profile, self.preferences, self.years)
        self.is_fresher = not profile.get("experience")
        self.stacks = CandidateStacks(self.skills, self.full_text, self.role, self.preferences.get("must_have_skills"))


# ── Signals ───────────────────────────────────────────────────────────────────

_ALTERNATIVES = re.compile(r"\s+or\s+", re.IGNORECASE)
_STOP = {"and", "of", "the", "with", "for", "in", "on", "to", "a", "an", "skills", "experience", "knowledge"}


def alternatives(skill: str) -> list[str]:
    return [part.strip() for part in _ALTERNATIVES.split(skill or "") if part.strip()] or [skill]


def _token_found(name: str, text: str) -> bool:
    return bool(re.search(r"(?<![a-z0-9+#.])" + re.escape(name) + r"(?![a-z0-9+#]|\.[a-z0-9])", text))


def _in_resume(skill: str, candidate: Candidate) -> bool:
    """The candidate lists the skill, or their experience or projects mention it."""
    canonical = normalize_skill(skill) or skill
    names = {canonical.lower(), skill.lower(), *aliases_for(canonical)}
    if names & candidate.skill_keys:
        return True
    if any(_token_found(name, candidate.full_text) for name in names if len(name) > 1):
        return True
    if is_known(canonical):
        return False
    # An unlisted phrase ("API design"): every word in the resume text
    words = [w for w in re.findall(r"[a-z0-9+#.]+", skill.lower()) if w not in _STOP]
    return bool(words) and len(words) <= 3 and all((w[:5] if len(w) > 5 else w) in candidate.full_text for w in words)


def skill_coverage(skills: list[str], candidate: Candidate, emb: Embeddings, threshold: float):
    """(share matched or None when there are none, matched, missing)."""
    if not skills:
        return None, [], []
    matched, missing = [], []
    for skill in skills:
        parts = alternatives(skill)
        ok = any(_in_resume(part, candidate) for part in parts)
        if not ok and candidate.skills:
            best = float(torch.max(emb.similarity(parts, candidate.skills)))
            ok = best >= threshold
        (matched if ok else missing).append(skill)
    return len(matched) / len(skills), matched, missing


def experience_fit(years: float, min_years, max_years, title: str, description_length: int) -> float:
    if min_years is not None:
        if min_years <= 0 or years >= min_years:
            fit = 1.0
        elif min_years <= 2:
            fit = max(0.4, years / min_years)
        else:
            fit = max(0.0, years / min_years)
        if max_years is not None and years > max_years + 3:
            fit = min(fit, 0.6)  # well past what the role is for
        return fit
    level = seniority_from_title(title)
    if level in ("senior", "lead") and years < 2:
        return 0.25
    if level == "entry":
        return 1.0 if years <= 3 else 0.6
    return NEUTRAL if description_length >= 500 else 0.8


def asks_far_more_years(years: float, min_years: int | None) -> bool:
    """Only for a posting that states the years: "not stated" isn't a mismatch."""
    return bool(min_years) and years < ENOUGH_YEARS * min_years and min_years - years > SMALL_STEP_YEARS


def seniority_fit(level: str | None, years: float) -> float:
    """The job's level against the candidate's years: 1 is right on."""
    if level == "entry":
        return 1.0 if years <= 2 else (0.7 if years <= 4 else 0.4)
    if level == "mid":
        return 1.0 if 1 <= years <= 7 else (0.5 if years < 1 else 0.8)
    if level == "senior":
        return 1.0 if years >= 4 else (0.6 if years >= 2 else 0.15)
    if level == "lead":
        return 1.0 if years >= 7 else (0.5 if years >= 4 else 0.1)
    return 0.7


def employment_fit(job_type: str | None, preferences: dict, years: float) -> float:
    wants_internship = preferences.get("seniority") == "internship"
    if job_type == "internship":
        return 1.0 if wants_internship or years < 1 else 0.1
    if wants_internship:
        return 0.6
    if job_type == "contract":
        return 0.7
    if job_type == "part-time":
        return 0.6
    return 1.0


def location_fit(job: dict, preferences: dict, candidate_location: str | None) -> float:
    """City and remote preference. remote_ok: True, False, or None (not said);
    prefer_remote: remote jobs rank above office jobs in the same city."""
    location = job.get("location") or ""
    is_remote = bool(job.get("remote")) or is_remote_text(location)
    remote_ok = preferences.get("remote_ok")
    cities = [c for c in preferences.get("locations") or [] if c.strip().lower() not in ("remote", "anywhere")]
    in_city = any(location_matches(location, False, city) for city in cities)
    if not cities and candidate_location:
        in_city = location_matches(location, False, candidate_location)

    prefers_remote = bool(preferences.get("prefer_remote"))
    if is_remote and remote_open_to_market(location) or (is_remote and in_city):
        if in_city or prefers_remote:
            return 1.0
        return {True: 1.0, None: 0.8, False: 0.3}[remote_ok if remote_ok in (True, False) else None]
    if not cities and remote_ok:
        return 0.1  # remote only, and this job is in an office
    if in_city:
        return 0.75 if prefers_remote else 1.0  # "more remote roles": offices still count, a bit less
    if not location:
        return NEUTRAL
    return 0.2


def recency(posted_at) -> float:
    if not posted_at:
        return NEUTRAL
    try:
        when = datetime.fromisoformat(str(posted_at).replace("Z", "+00:00"))
    except ValueError:
        return NEUTRAL
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    days = (datetime.now(timezone.utc) - when).days
    if days <= 7:
        return 1.0
    return max(0.2, 1.0 - (days - 7) / 75)


def compute_data_completeness(job: dict) -> float:
    """Share of key structured fields the posting gave."""
    present = sum([bool(job.get("required_skills")), job.get("min_experience_years") is not None,
                   bool(job.get("seniority_level"))])
    return present / 3


def build_job_text(job: dict) -> str:
    parts = [job.get("title", "")]
    if job.get("required_skills"):
        parts.append("Required: " + ", ".join(job["required_skills"]))
    if job.get("preferred_skills"):
        parts.append("Preferred: " + ", ".join(job["preferred_skills"]))
    if job.get("key_responsibilities"):
        parts.append(" ".join(job["key_responsibilities"]))
    return " | ".join(parts)


def _requirements(job: dict) -> list[str]:
    return [*(job.get("required_skills") or [])[:12], *(job.get("key_responsibilities") or [])[:5]]


def raw_signals(candidate: Candidate, jobs: list[dict], emb: Embeddings) -> list[dict]:
    """Signals before similarity scaling, plus the matched and missing skills."""
    threshold = EMBEDDING_MODELS.get(emb.name, {}).get("skill_threshold", 0.85)
    role_texts = [t for t in [candidate.role, *candidate.recent_titles] if t]

    texts = [candidate.text, *candidate.units, *candidate.skills, *role_texts]
    for job in jobs:
        texts += [job.get("title") or "", build_job_text(job), *_requirements(job)]
        texts += [p for s in (job.get("required_skills") or []) + (job.get("preferred_skills") or []) for p in alternatives(s)]
    emb.add(texts)

    out = []
    for job in jobs:
        title = job.get("title") or ""
        skills, matched, missing = skill_coverage(job.get("required_skills") or [], candidate, emb, threshold)
        preferred, matched_pref, _ = skill_coverage(job.get("preferred_skills") or [], candidate, emb, threshold)

        requirements = _requirements(job)
        detail = (float(emb.similarity(requirements, candidate.units).max(dim=1).values.mean())
                  if requirements and candidate.units else None)
        profile = float(emb.similarity([candidate.text], [build_job_text(job)])[0, 0]) if candidate.text else None

        title_sim = None
        if title and role_texts:
            sims = emb.similarity([title], role_texts)[0]
            # The role searched for counts fully; past titles slightly less
            title_sim = max(float(sims[i]) * (1.0 if i == 0 and candidate.role else 0.9) for i in range(len(role_texts)))
        title_exact = bool(candidate.role) and (role_matches_title(candidate.role, title)
                                                or title_is_their_stack(title, candidate.stacks))

        out.append({
            "skills": NEUTRAL if skills is None else skills,
            "preferred": NEUTRAL if preferred is None else preferred,
            "detail_sim": detail,
            "profile_sim": profile,
            "title_sim": title_sim,
            "title_exact": title_exact,
            "stack": stack_fit(job, candidate.stacks),
            "no_details": not requirements,
            "experience": experience_fit(candidate.years, job.get("min_experience_years"),
                                         job.get("max_experience_years"), title, job.get("description_length", 0)),
            "seniority": seniority_fit(job.get("seniority_level") or seniority_from_title(title), candidate.years),
            "far_more_years": asks_far_more_years(candidate.years, job.get("min_experience_years")),
            "employment": employment_fit(job.get("employment_type"), candidate.preferences, candidate.years),
            "location": location_fit(job, candidate.preferences, (candidate.profile.get("basics") or {}).get("location")),
            "completeness": compute_data_completeness(job),
            "recency": recency(job.get("posted_at")),
            "_matched": matched, "_missing": missing, "_matched_preferred": matched_pref,
        })
    return out


def scale(value: float | None, low: float, high: float) -> float:
    if value is None:
        return NEUTRAL
    return min(1.0, max(0.0, (value - low) / (high - low))) if high > low else NEUTRAL


def features_from_raw(raw: dict, scales: dict) -> dict:
    """The signals the weights apply to, all 0-1."""
    features = {k: raw[k] for k in ("skills", "preferred", "experience", "seniority", "employment", "location", "completeness")}
    features["detail"] = scale(raw.get("detail_sim"), *scales["detail"])
    features["profile"] = scale(raw.get("profile_sim"), *scales["profile"])
    features["title"] = 1.0 if raw.get("title_exact") else scale(raw.get("title_sim"), *scales["title"])
    if raw.get("rerank_logit") is not None:
        features[RERANK_FEATURE] = 1 / (1 + math.exp(-raw["rerank_logit"]))
    return features


def linear_score(features: dict, model: dict) -> float:
    total = model.get("bias", 0.0) + sum(w * features.get(name, NEUTRAL) for name, w in model["weights"].items())
    return min(1.0, max(0.0, total))


def penalty(raw: dict) -> float:
    """What a job loses for another main language (see `stack_fit`) or for saying too little."""
    stack = raw["stack"]
    return ((0.0 if stack is None else OTHER_STACK_PENALTY * (1 - stack))
            + (NO_DETAILS_PENALTY if raw["no_details"] else 0.0))


def far_above(raw: dict) -> bool:
    """The job's level, or the years it asks for, are far above the candidate's."""
    return raw["seniority"] < SENIORITY_GAP or raw["far_more_years"]


def cannot_be_good(raw: dict) -> bool:
    return raw["stack"] == 0 or raw["no_details"] or far_above(raw)


# Shown scores are mapped so each tier starts at the same number whatever
# the fitted cut-offs: stretch 40, good 60, strong 80
TIER_DISPLAY = {"stretch": 40, "good": 60, "strong": 80}


def display_score(score: float, tiers: dict) -> float:
    points = [(0.0, 0.0), (tiers["stretch"], 40.0), (tiers["good"], 60.0), (tiers["strong"], 80.0), (1.0, 100.0)]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if score <= x1:
            return y0 + (y1 - y0) * ((score - x0) / (x1 - x0) if x1 > x0 else 1.0)
    return 100.0


def tier_for(score: float, tiers: dict) -> str:
    for name in ("strong", "good", "stretch"):
        if score >= tiers[name]:
            return name
    return "weak"


def rerank_logits(reranker: CrossEncoder, candidate: Candidate, jobs: list[dict]) -> list[float]:
    passages = [build_job_text(job)[:1500] for job in jobs]
    scores = reranker.predict([(candidate.summary, p) for p in passages], batch_size=16, show_progress_bar=False)
    return [float(s) for s in scores]


# ── Ranking ───────────────────────────────────────────────────────────────────

def _says_about_similar(vote: dict) -> float:
    """How much a thumbs down says about jobs that resemble the one passed on."""
    reason = vote.get("reason")
    if reason == NOT_A_MATCH:
        return 1.0
    if reason == WRONG_TECHNOLOGY and vote.get("detail"):
        return 0.0  # the jobs that need that technology move instead
    return 0.0 if reason and reason != WRONG_TECHNOLOGY else UNEXPLAINED_VOTE


def _own_vote(vote: dict) -> tuple[float, str]:
    if vote["verdict"] > 0:
        return VOTED_UP_BONUS, "You liked this job"
    if vote.get("reason") == APPLIED:
        return -VOTED_DOWN_PENALTY, "You already applied for this job"
    why = REASONS.get(vote.get("reason") or "")
    return -VOTED_DOWN_PENALTY, "You passed on this job" + (f": {why}" if why else "")


def personal_adjustments(jobs: list[dict], votes: list[dict], emb: Embeddings) -> list[tuple[float, str | None]]:
    """(score change, reason) per job, from the user's thumbs up/down."""
    if not votes:
        return [(0.0, None)] * len(jobs)
    by_id = {}
    for vote in votes:  # newest first: the latest vote on a job wins
        by_id.setdefault(vote["job_id"], vote)
    liked = [v["job"] for v in by_id.values() if v["verdict"] > 0]
    passed_votes = [v for v in by_id.values() if v["verdict"] < 0]
    telling = [(v["job"], _says_about_similar(v)) for v in passed_votes if _says_about_similar(v)]
    passed = [job for job, _ in telling]
    unwanted = list(dict.fromkeys(v["detail"] for v in passed_votes
                                  if v.get("reason") == WRONG_TECHNOLOGY and v.get("detail")))
    voted_texts = [build_job_text(j) for j in liked + passed]
    job_texts = [build_job_text(j) for j in jobs]
    emb.add(voted_texts + job_texts)
    sims = emb.similarity(job_texts, voted_texts) if voted_texts else None
    low, high = VOTE_RESEMBLANCE_RANGE

    out = []
    for i, job in enumerate(jobs):
        own = by_id.get(job.get("id"))
        if own is not None:
            out.append(_own_vote(own))
            continue
        best_like = best_pass = (0.0, None)
        for k, voted in enumerate(liked + passed):
            resemblance = min(1.0, max(0.0, (float(sims[i, k]) - low) / (high - low)))
            if k < len(liked) and resemblance > best_like[0]:
                best_like = (resemblance, voted)
            elif k >= len(liked) and resemblance * telling[k - len(liked)][1] > best_pass[0]:
                best_pass = (resemblance * telling[k - len(liked)][1], voted)
        skill = next((s for s in unwanted if needs_skill(job, s)), None)
        if skill:
            best_pass = (1.0, None)
        change = VOTE_SIMILAR_WEIGHT * (best_like[0] - best_pass[0])
        if abs(change) < 0.01:
            out.append((0.0, None))
            continue
        if change < 0 and skill:
            out.append((change, f"Needs {skill}, which you passed on"))
            continue
        voted = best_like[1] if change > 0 else best_pass[1]
        name = " at ".join(x for x in (voted.get("title"), voted.get("company")) if x)
        out.append((change, f"Like {name}, which you {'liked' if change > 0 else 'passed on'}"))
    return out


def meets_salary_requirement(job: dict, preferences: dict) -> bool:
    """
    Hard filter: excludes jobs whose salary is clearly below the
    candidate's stated minimum. Jobs with no salary data are kept
    (undisclosed, not necessarily disqualifying), and so are jobs paid in a
    different currency: comparing a USD salary with an INR minimum would
    wrongly exclude almost every remote job.
    """
    pref_min = preferences.get("salary_min")
    if not pref_min:
        return True

    pref_currency = preferences.get("salary_currency") or preference_currency()
    job_currency = job.get("salary_currency")
    if job_currency and job_currency != pref_currency:
        return True

    job_max = job.get("salary_max")
    job_min = job.get("salary_min")
    if job_max is not None and job_max < pref_min:
        return False
    if job_max is None and job_min is not None and job_min < pref_min:
        return False
    return True


def pay_state(job: dict, preferences: dict) -> str | None:
    """For a job the salary filter kept: whether its pay is known to reach the
    minimum. None without a minimum."""
    if not preferences.get("salary_min"):
        return None
    listed = job.get("salary_max") is not None or job.get("salary_min") is not None
    currency = preferences.get("salary_currency") or preference_currency()
    return MET if listed and (job.get("salary_currency") or currency) == currency else UNKNOWN


def score_jobs(candidate_profile: dict, analyzed_jobs: list[dict], preferences: dict = None,
               votes: list[dict] | None = None) -> list[dict]:
    if not analyzed_jobs:
        return []
    preferences = preferences or {}
    jobs = [job for job in analyzed_jobs
            if meets_salary_requirement(job, preferences) and not ruled_out(job, preferences)]
    if not jobs:
        return []

    weights = load_weights()
    model = get_model()
    emb = Embeddings(model, _model_name or embedding_model_name())
    candidate = Candidate(candidate_profile, preferences)
    raws = raw_signals(candidate, jobs, emb)

    scored = []
    for job, raw in zip(jobs, raws):
        features = features_from_raw(raw, weights["scales"])
        stage1 = linear_score(features, weights["stage1"])
        scored.append({"job": job, "raw": raw, "features": features, "score": stage1})
    scored.sort(key=lambda s: s["score"], reverse=True)

    # Stage 2: the cross-encoder reads candidate and job together, for the top jobs only
    reranker = get_reranker()
    if reranker and len(scored) > 1:
        top = scored[:RERANK_TOP_K]
        for item, logit in zip(top, rerank_logits(reranker, candidate, [s["job"] for s in top])):
            item["raw"]["rerank_logit"] = logit
            item["features"] = features_from_raw(item["raw"], weights["scales"])
            item["score"] = linear_score(item["features"], weights["stage2"])
        top.sort(key=lambda s: s["score"], reverse=True)
        # The rest stay below the re-ranked jobs, so the order and the scores agree
        floor = min(s["score"] for s in top)
        for item in scored[RERANK_TOP_K:]:
            item["score"] = min(item["score"], floor)
        scored = top + scored[RERANK_TOP_K:]

    adjustments = personal_adjustments([s["job"] for s in scored], votes or [], emb)
    for item, (change, reason) in zip(scored, adjustments):
        recency_change = RECENCY_WEIGHT * (item["raw"]["recency"] - NEUTRAL)
        item["must"] = check_skills(item["job"], preferences.get("must_have_skills"))
        item["nice"] = check_skills(item["job"], preferences.get("nice_to_have_skills"))
        share = sum(c["state"] == MET for c in item["nice"]) / len(item["nice"]) if item["nice"] else 0.0
        item["avoided"] = avoided_skill(item["job"], preferences)
        total = (item["score"] + recency_change + change + NICE_TO_HAVE_BONUS * share - penalty(item["raw"])
                 - (AVOIDED_SKILL_PENALTY if item["avoided"] else 0.0))
        item["score"] = min(1.0, max(0.0, total))
        if cannot_be_good(item["raw"]) or item["avoided"]:
            item["score"] = min(item["score"], weights["tiers"]["good"] - 0.001)
        item["personal"] = (change, reason)
    # Jobs missing a must-have come last and those that can't be told after
    # those that have them all; a job the user passed on goes to the bottom
    # of its part, whatever it scored
    scored.sort(key=lambda s: (overall(s["must"]) == MISSING, s["personal"][0] <= -VOTED_DOWN_PENALTY,
                               overall(s["must"]) == UNKNOWN, -s["score"]))

    ranked = []
    for item in scored:
        job, raw, features, score = item["job"], item["raw"], item["features"], item["score"]
        tier = tier_for(score, weights["tiers"])
        ranked.append({
            **{k: v for k, v in job.items() if k != "posting_skills"},
            "match_score": round(display_score(score, weights["tiers"]), 1),
            "match_tier": tier,
            # What the user asked for, each "met", "unknown" or "missing"
            "must_have_state": overall(item["must"]),
            "must_haves": item["must"],
            "nice_to_haves": item["nice"],
            "pay_state": pay_state(job, preferences),
            "score_breakdown": {
                "tier": tier,
                "tier_label": TIER_LABELS[tier],
                "semantic_similarity": round(features["profile"] * 100, 1),
                "skill_overlap": round(features["skills"] * 100, 1),
                "matched_skills": raw["_matched"],
                "missing_skills": raw["_missing"],
                "matched_preferred_skills": raw["_matched_preferred"],
                "detail_match": round(features["detail"] * 100, 1),
                "title_match": round(features["title"] * 100, 1),
                "experience_match": round(features["experience"] * 100, 1),
                "seniority_match": round(features["seniority"] * 100, 1),
                "employment_match": round(features["employment"] * 100, 1),
                "location_match": round(features["location"] * 100, 1),
                "data_completeness": round(features["completeness"] * 100, 1),
                "recency": round(raw["recency"] * 100, 1),
                # 100 their main language or framework, 50 another they know, 0 neither; null if none is named
                "stack_match": None if raw["stack"] is None else round(raw["stack"] * 100),
                "reranked": RERANK_FEATURE in features,
                # From the user's thumbs up/down; null when they had no effect
                "your_feedback": ({"change": round(item["personal"][0] * 100, 1), "reason": item["personal"][1]}
                                  if item["personal"][1] else None),
                "seniority_penalty_applied": far_above(raw),
                "avoided_skill": item["avoided"],
            },
            # Kept for thumbs feedback: what the job scored on, before scaling
            "ranking_signals": {k: v for k, v in raw.items() if not k.startswith("_")},
        })
    return ranked
