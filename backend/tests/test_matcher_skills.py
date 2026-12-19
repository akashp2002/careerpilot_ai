"""The ranker's signals, scoring and tiers, with a small fake embedding model:
texts sharing words point the same way, so tests don't load a real model."""

import zlib
from datetime import datetime, timedelta, timezone

import pytest
import torch

from app.core import matcher
from app.ranking import fit_weights


DIMENSIONS = 4096


class _WordModel:
    """Bag of words hashed into 4096 dimensions, so unrelated words rarely
    share one. A fixed hash, not hash(): that is salted per process, so two
    words would collide in some runs only."""

    def encode(self, texts, convert_to_tensor=True, normalize_embeddings=True, **_):
        vectors = []
        for text in texts:
            vector = torch.zeros(DIMENSIONS)
            for word in text.lower().replace(",", " ").replace(":", " ").split():
                vector[zlib.crc32(word.encode()) % DIMENSIONS] += 1.0
            vectors.append(vector / (vector.norm() or 1.0))
        return torch.stack(vectors)


@pytest.fixture
def fake_model(monkeypatch):
    model = _WordModel()
    monkeypatch.setattr(matcher, "get_model", lambda: model)
    monkeypatch.setattr(matcher, "_model_name", "fake")
    monkeypatch.setattr(matcher, "get_reranker", lambda: None)
    # The shipped weights are scaled for the real model's similarities
    monkeypatch.setattr(matcher, "_weights", dict(matcher.DEFAULT_WEIGHTS))
    matcher.Embeddings._shared.clear()
    return model


PROFILE = {
    "basics": {"location": "Bangalore"},
    "skills": ["Python", "Django", "PostgreSQL", "Kubernetes"],
    "experience": [
        {"title": "Backend Engineer", "company": "Fintech", "start_date": "Jan 2024", "end_date": "Present",
         "bullets": ["Built payment APIs in Python and Django", "Ran Redis caching for the ledger service"]},
    ],
    "projects": [{"name": "Chat app", "description": "Realtime chat with WebSockets", "technologies": ["FastAPI"]}],
}
PREFERENCES = {"role": "Backend Engineer", "locations": ["Bangalore"], "remote_ok": True}


def _candidate(profile=PROFILE, preferences=PREFERENCES):
    return matcher.Candidate(profile, preferences)


def _coverage(skills, candidate=None):
    emb = matcher.Embeddings(_WordModel(), "fake")
    candidate = candidate or _candidate()
    emb.add([*candidate.skills, *[p for s in skills for p in matcher.alternatives(s)]])
    return matcher.skill_coverage(skills, candidate, emb, threshold=0.99)


def test_skills_match_by_alias_by_resume_text_and_by_alternative():
    share, matched, missing = _coverage(["k8s", "Postgres", "Redis", "Flask or Django", "Kafka"])
    assert matched == ["k8s", "Postgres", "Redis", "Flask or Django"]
    assert missing == ["Kafka"]
    assert share == pytest.approx(0.8)


def test_a_skill_inside_another_word_does_not_match():
    candidate = _candidate({**PROFILE, "skills": ["JavaScript"], "experience": [], "projects": []})
    _, matched, missing = _coverage(["Java"], candidate)
    assert matched == [] and missing == ["Java"]


def test_no_required_skills_is_neutral():
    assert _coverage([])[0] is None


def test_experience_fit_flags_too_little_and_far_too_much():
    assert matcher.experience_fit(3, 2, None, "", 0) == 1.0
    assert matcher.experience_fit(1, 5, None, "", 0) == pytest.approx(0.2)
    assert matcher.experience_fit(12, 2, 4, "", 0) == 0.6  # role is for 2-4 years
    assert matcher.experience_fit(0.5, None, None, "Senior Backend Engineer", 0) == 0.25


def test_seniority_and_employment_fit():
    assert matcher.seniority_fit("senior", 6) == 1.0
    assert matcher.seniority_fit("senior", 1) < 0.3
    assert matcher.seniority_fit("entry", 8) < matcher.seniority_fit("entry", 1)
    assert matcher.employment_fit("internship", {}, 5) < 0.2
    assert matcher.employment_fit("internship", {"seniority": "internship"}, 0) == 1.0
    assert matcher.employment_fit("contract", {}, 3) < matcher.employment_fit("full-time", {}, 3)


@pytest.mark.parametrize("job, preferences, expected", [
    ({"location": "Bengaluru, Karnataka"}, {"locations": ["Bangalore"]}, 1.0),
    ({"location": "Remote - India", "remote": True}, {"locations": ["Pune"], "remote_ok": True}, 1.0),
    ({"location": "Remote - India", "remote": True}, {"locations": ["Pune"], "remote_ok": False}, 0.3),
    ({"location": "Remote - India", "remote": True}, {"locations": ["Pune"]}, 0.8),
    ({"location": "Mumbai"}, {"locations": ["Remote"], "remote_ok": True}, 0.1),
    ({"location": "Mumbai"}, {"locations": ["Pune"]}, 0.2),
    ({"location": "Remote (US only)", "remote": True}, {"locations": ["Pune"], "remote_ok": True}, 0.2),
])
def test_location_fit_uses_city_aliases_and_the_remote_preference(job, preferences, expected):
    assert matcher.location_fit(job, preferences, None) == expected


def test_recency():
    now = datetime.now(timezone.utc)
    assert matcher.recency((now - timedelta(days=2)).isoformat()) == 1.0
    assert matcher.recency((now - timedelta(days=200)).isoformat()) == 0.2
    assert matcher.recency(None) == matcher.NEUTRAL
    assert matcher.recency("not a date") == matcher.NEUTRAL


def test_display_score_puts_tier_cut_offs_at_fixed_numbers():
    tiers = {"strong": 0.9, "good": 0.7, "stretch": 0.5}
    assert matcher.display_score(0.9, tiers) == pytest.approx(80)
    assert matcher.display_score(0.7, tiers) == pytest.approx(60)
    assert matcher.display_score(0.5, tiers) == pytest.approx(40)
    assert matcher.display_score(0.0, tiers) == 0 and matcher.display_score(1.0, tiers) == 100
    assert matcher.tier_for(0.95, tiers) == "strong" and matcher.tier_for(0.6, tiers) == "stretch"
    assert matcher.tier_for(0.1, tiers) == "weak"


def _job(job_id, title, location, skills, **extra):
    return {"id": job_id, "title": title, "company": "Acme", "location": location, "required_skills": skills,
            "preferred_skills": [], "key_responsibilities": [], "seniority_level": None,
            "min_experience_years": None, "employment_type": "full-time", "description_length": 800, **extra}


def test_score_jobs_ranks_the_fitting_job_first_and_gives_tiers(fake_model):
    jobs = [
        _job("sales", "Head of Sales", "Mumbai", ["Salesforce", "Negotiation"], seniority_level="lead",
             min_experience_years=8),
        _job("backend", "Backend Engineer", "Bengaluru", ["Python", "Django", "PostgreSQL"],
             key_responsibilities=["Build payment APIs in Python"], min_experience_years=2),
    ]
    ranked = matcher.score_jobs(PROFILE, jobs, PREFERENCES)

    assert [j["id"] for j in ranked] == ["backend", "sales"]
    best, worst = ranked
    assert best["match_score"] > worst["match_score"]
    assert best["match_tier"] in ("strong", "good") and worst["match_tier"] in ("stretch", "weak")
    assert best["score_breakdown"]["matched_skills"] == ["Python", "Django", "PostgreSQL"]
    assert best["score_breakdown"]["tier"] == best["match_tier"]
    assert worst["score_breakdown"]["seniority_penalty_applied"] is True
    # What the job was ranked on travels with it, for thumbs feedback
    assert set(best["ranking_signals"]) >= {"skills", "detail_sim", "title_exact", "location"}


def test_score_jobs_still_drops_jobs_below_the_salary_minimum(fake_model):
    jobs = [_job("low", "Backend Engineer", "Bangalore", ["Python"], salary_max=300000, salary_currency="INR")]
    assert matcher.score_jobs(PROFILE, jobs, {**PREFERENCES, "salary_min": 900000, "salary_currency": "INR"}) == []


def test_the_reranker_runs_only_when_the_fit_chose_it(monkeypatch):
    monkeypatch.setattr(matcher, "_weights", {**matcher.DEFAULT_WEIGHTS, "stage2": {"weights": {}},
                                              "reranker_model": "some/cross-encoder", "use_reranker": False})
    monkeypatch.delenv("RERANKER_MODEL", raising=False)
    assert matcher.reranker_model_name() is None
    monkeypatch.setenv("RERANKER_MODEL", "some/cross-encoder")
    assert matcher.reranker_model_name() == "some/cross-encoder"
    monkeypatch.setattr(matcher, "_weights", {**matcher._weights, "use_reranker": True})
    monkeypatch.setenv("RERANKER_MODEL", "off")
    assert matcher.reranker_model_name() is None


def test_the_shipped_weights_file_is_complete():
    matcher._weights = None
    weights = matcher.load_weights()
    assert set(weights["stage1"]["weights"]) == set(matcher.FEATURES)
    assert all(w >= 0 for w in weights["stage1"]["weights"].values())
    assert weights["tiers"]["strong"] > weights["tiers"]["good"] > weights["tiers"]["stretch"]
    assert set(weights["scales"]) == set(matcher.SCALED_FEATURES)


# ── Fitting ───────────────────────────────────────────────────────────────────

def test_ranking_metrics():
    assert fit_weights.ndcg_at([3, 2, 0, 0]) == 1.0
    assert fit_weights.ndcg_at([0, 0, 2, 3]) < 0.6
    assert fit_weights.pair_accuracy([3, 0, 1]) == pytest.approx(2 / 3)


def test_pairwise_fit_moves_weight_to_the_signal_that_orders_the_jobs():
    rows = []
    for candidate in "ABC":
        for i in range(10):
            good = i < 3
            features = {name: 0.5 for name in matcher.FEATURES}
            features["title"] = 0.9 if good else 0.2       # tells good from bad
            features["completeness"] = 0.2 if good else 0.9  # misleading
            rows.append({"candidate": candidate, "grade": 3 if good else 0, "features": features})

    fitted = fit_weights.fit(rows, matcher.FEATURES, strength=0.003)["weights"]
    prior = dict(zip(matcher.FEATURES, fit_weights.prior_weights(matcher.FEATURES)))

    assert fitted["title"] > prior["title"]
    assert fitted["completeness"] < prior["completeness"]
    assert all(w >= 0 for w in fitted.values())
    assert sum(fitted.values()) == pytest.approx(1.0, abs=1e-3)


def test_fitting_with_no_pairs_keeps_the_starting_weights():
    fitted = fit_weights.fit([], matcher.FEATURES, strength=1.0)["weights"]
    prior = fit_weights.prior_weights(matcher.FEATURES)
    assert list(fitted.values()) == pytest.approx(list(prior), abs=1e-4)


def test_tier_cut_offs_follow_the_grades():
    predictions = [(0.95, 3)] * 5 + [(0.8, 2)] * 5 + [(0.6, 1)] * 5 + [(0.2, 0)] * 30
    tiers = fit_weights.fit_tiers(predictions)
    assert tiers["strong"] > tiers["good"] > tiers["stretch"]
    assert tiers["balanced_accuracy"] == 1.0


# ── Thumbs up/down ────────────────────────────────────────────────────────────

def _vote(job, verdict):
    from app.ranking.votes import job_snapshot
    return {"job_id": job["id"], "session_id": "u:s", "verdict": verdict, "job": job_snapshot(job)}


def _loose_tiers(monkeypatch):
    """Cut-offs so low that anything is a strong match unless a rule stops it."""
    monkeypatch.setattr(matcher, "_weights", {**matcher.DEFAULT_WEIGHTS,
                                              "tiers": {"strong": 0.12, "good": 0.11, "stretch": 0.1}})


def test_a_posting_with_no_skills_or_duties_is_never_a_good_match(fake_model, monkeypatch):
    _loose_tiers(monkeypatch)
    jobs = [_job("vague", "Backend Engineer", "Bangalore", []),
            _job("duties", "Backend Engineer", "Bangalore", [], key_responsibilities=["Build payment APIs"])]
    tiers = {j["id"]: j["match_tier"] for j in matcher.score_jobs(PROFILE, jobs, PREFERENCES)}
    assert tiers == {"vague": "stretch", "duties": "strong"}


def test_a_job_far_above_their_level_is_never_a_good_match(fake_model, monkeypatch):
    _loose_tiers(monkeypatch)
    fresher = {**PROFILE, "experience": []}
    jobs = [_job("lead", "Backend Engineer", "Bangalore", ["Python"], seniority_level="lead"),
            _job("entry", "Backend Engineer", "Bangalore", ["Python"], seniority_level="entry")]
    tiers = {j["id"]: j["match_tier"] for j in matcher.score_jobs(fresher, jobs, PREFERENCES)}
    assert tiers == {"lead": "stretch", "entry": "strong"}


@pytest.mark.parametrize("years, asked, far_more", [
    (4, 9, True), (4, 6, True), (0.5, 3, True), (10, 15, True),
    (4, 5, False),       # a step up
    (1, 2, False),       # half the years, but only one short
    (10, 12, False), (4, 4, False), (4, 0, False),
    (4, None, False),    # not stated
])
def test_which_jobs_ask_for_far_more_years(years, asked, far_more):
    assert matcher.asks_far_more_years(years, asked) is far_more


def test_a_job_asking_for_far_more_years_is_never_a_good_match(fake_model, monkeypatch):
    """Its level alone doesn't show it: "lead" is only a step up from four years."""
    _loose_tiers(monkeypatch)
    monkeypatch.setattr(matcher, "estimate_experience_years", lambda *_: 4.0)
    jobs = [_job(str(asked), "Backend Engineer", "Bangalore", ["Python"], seniority_level="mid", min_experience_years=asked)
            for asked in (9, 5)]
    above, step_up = sorted(matcher.score_jobs(PROFILE, jobs, PREFERENCES), key=lambda job: job["id"], reverse=True)
    assert above["match_tier"] == "stretch" and above["score_breakdown"]["seniority_penalty_applied"] is True
    assert step_up["match_tier"] == "strong" and step_up["score_breakdown"]["seniority_penalty_applied"] is False


def test_votes_move_the_voted_job_and_ones_like_it(fake_model):
    liked = _job("liked", "Backend Engineer", "Bangalore", ["Python", "Django", "PostgreSQL"],
                 key_responsibilities=["Build payment APIs in Python"])
    passed = _job("passed", "Backend Engineer", "Bangalore", ["Python", "Django", "PostgreSQL"],
                  key_responsibilities=["Build payment APIs in Python"])
    similar = _job("similar", "Backend Engineer", "Bangalore", ["Python", "Django", "Redis"],
                   key_responsibilities=["Build payment APIs in Python"])
    other = _job("other", "Data Analyst", "Bangalore", ["Excel", "Tableau"])
    jobs = [liked, passed, similar, other]

    plain = {j["id"]: j for j in matcher.score_jobs(PROFILE, [dict(j) for j in jobs], PREFERENCES)}
    ranked = matcher.score_jobs(PROFILE, [dict(j) for j in jobs], PREFERENCES,
                                votes=[_vote(passed, -1), _vote(liked, 1)])
    by_id = {j["id"]: j for j in ranked}

    assert ranked[-1]["id"] == "passed"
    assert by_id["passed"]["score_breakdown"]["your_feedback"] == {"change": -35.0, "reason": "You passed on this job"}
    assert by_id["liked"]["score_breakdown"]["your_feedback"]["reason"] == "You liked this job"
    assert by_id["other"]["score_breakdown"]["your_feedback"] is None  # nothing like it was voted on
    # Without votes nothing changes
    assert all(j["score_breakdown"]["your_feedback"] is None for j in plain.values())


def test_the_latest_vote_on_a_job_wins(fake_model):
    job = _job("j", "Backend Engineer", "Bangalore", ["Python"])
    votes = [_vote(job, 1), _vote(job, -1)]  # newest first
    ranked = matcher.score_jobs(PROFILE, [dict(job)], PREFERENCES, votes=votes)
    assert ranked[0]["score_breakdown"]["your_feedback"]["reason"] == "You liked this job"


def test_prefer_remote_ranks_remote_jobs_above_office_jobs():
    prefs = {"locations": ["Bangalore"], "remote_ok": True, "prefer_remote": True}
    remote = matcher.location_fit({"location": "Remote - India", "remote": True}, prefs, None)
    office = matcher.location_fit({"location": "Bengaluru"}, prefs, None)
    assert remote == 1.0 and office == 0.75
    assert matcher.location_fit({"location": "Bengaluru"}, {**prefs, "prefer_remote": False}, None) == 1.0
