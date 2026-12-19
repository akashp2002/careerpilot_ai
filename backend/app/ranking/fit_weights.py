"""
Fits the ranking weights and checks them against held-out candidates.

    python -m app.ranking.fit_weights                     # compare models, fit, write the weights file
    python -m app.ranking.fit_weights --feedback          # also learn from users' thumbs up/down
    python -m app.ranking.fit_weights --no-write          # only report
    python -m app.ranking.fit_weights --baseline mod:fn   # also score another ranker (e.g. the old one)

Training data:
- evals/ranking: candidate profiles, analyzed jobs and a 0-3 grade for every
  pair (3 strong, 2 good, 1 stretch, 0 not a fit)
- with --feedback, the match_feedback table: thumbs up counts as 3, down as 0,
  at half the weight of a graded pair; only votes in the same search are
  compared with each other

Each signal is a number from 0 to 1 (see app/core/matcher.py), and the score
is a weighted average of them, so each weight says how much that signal
matters. The weights are learned from pairs: for every two jobs one candidate
graded differently, the better one should score higher (pairwise logistic
loss, weights kept non-negative). With this little data the fit is pulled
toward the hand-set starting weights, and only moves where the pairs say so;
how hard it's pulled is chosen by cross-validation. (Fitting the grades
directly, with ridge regression, did worse: 9 in 10 pairs are graded 0, so it
learned to push scores toward 0 rather than to order the good jobs.)

Evaluation is leave one candidate out: weights fitted on the other candidates
rank the held-out candidate's jobs, scored by NDCG@10 and by the share of job
pairs put in the right order.
"""

import argparse
import asyncio
import importlib
import json
import math
import sys
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path

import numpy as np
from sentence_transformers import CrossEncoder, SentenceTransformer
from scipy.optimize import minimize

from app.core import matcher
from app.core.matcher import (
    DEFAULT_RERANKER_MODEL,
    DEFAULT_WEIGHTS,
    FEATURES,
    RERANK_FEATURE,
    RERANK_TOP_K,
    SCALED_FEATURES,
    Candidate,
    Embeddings,
    features_from_raw,
    linear_score,
    penalty,
    raw_signals,
    rerank_logits,
)

DATA_DIR = Path(__file__).resolve().parents[2] / "evals" / "ranking"
MODELS = ["all-MiniLM-L6-v2", "BAAI/bge-small-en-v1.5", "intfloat/e5-small-v2"]
# How strongly the fit is pulled toward the starting weights
STRENGTHS = [0.003, 0.03, 0.3, 3.0, 1000.0]  # the last one keeps the starting weights
# Scores are weighted averages (about 0-1); differences are sharpened by this
# much before the logistic loss
SHARPNESS = 10.0
RERANK_PRIOR = 0.15
FEEDBACK_WEIGHT = 0.5
TIERS = ["weak", "stretch", "good", "strong"]  # grade 0..3


def load_pairs():
    candidates = {c["id"]: c for c in json.loads((DATA_DIR / "candidates.json").read_text(encoding="utf-8"))}
    jobs = json.loads((DATA_DIR / "jobs.json").read_text(encoding="utf-8"))
    grades = {(l["candidate"], l["job"]): l["grade"]
              for l in json.loads((DATA_DIR / "labels.json").read_text(encoding="utf-8"))}
    return candidates, jobs, grades


async def load_feedback() -> list[dict]:
    from sqlalchemy import and_, or_, select
    from app.core.avoid import NOT_A_MATCH, WRONG_TECHNOLOGY
    from app.core.database import AsyncSessionLocal
    from app.models.db_models import MatchFeedback

    async with AsyncSessionLocal() as session:
        # "Pay too low", or no reason at all, doesn't say the ranking was wrong
        rows = (await session.scalars(select(MatchFeedback).where(or_(
            MatchFeedback.verdict > 0,
            and_(MatchFeedback.verdict < 0, MatchFeedback.reason.in_((NOT_A_MATCH, WRONG_TECHNOLOGY))),
        )))).all()
    return [{"search": row.session_id, "signals": row.signals, "grade": 3 if row.verdict > 0 else 0}
            for row in rows if row.signals]


# ── Metrics ───────────────────────────────────────────────────────────────────

def ndcg_at(grades_in_order: list[int], k: int = 10) -> float:
    def dcg(grades):
        return sum((2 ** g - 1) / math.log2(i + 2) for i, g in enumerate(grades[:k]))
    ideal = dcg(sorted(grades_in_order, reverse=True))
    return dcg(grades_in_order) / ideal if ideal else 1.0


def pair_accuracy(grades_in_order: list[int]) -> float:
    pairs = [(a, b) for a, b in combinations(grades_in_order, 2) if a != b]
    return sum(a > b for a, b in pairs) / len(pairs) if pairs else 1.0


def evaluate_orders(orders: dict[str, list[int]]) -> dict:
    return {
        "ndcg@10": round(float(np.mean([ndcg_at(g) for g in orders.values()])), 3),
        "pair_accuracy": round(float(np.mean([pair_accuracy(g) for g in orders.values()])), 3),
    }


# ── Fitting ───────────────────────────────────────────────────────────────────

def _matrix(rows: list[dict], names: list[str]) -> np.ndarray:
    return np.array([[r["features"].get(n, 0.5) for n in names] for r in rows])


def prior_weights(names: list[str]) -> np.ndarray:
    base = dict(DEFAULT_WEIGHTS["stage1"]["weights"])
    if RERANK_FEATURE in names:
        base = {k: v * (1 - RERANK_PRIOR) for k, v in base.items()} | {RERANK_FEATURE: RERANK_PRIOR}
    prior = np.array([base.get(n, 0.0) for n in names])
    return prior / prior.sum()


def _pairs(rows: list[dict], names: list[str]):
    """Feature differences (better minus worse) for jobs one candidate graded differently."""
    diffs, weights = [], []
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(r["candidate"], []).append(r)
    for group in groups.values():
        X = _matrix(group, names)
        for i, j in combinations(range(len(group)), 2):
            gi, gj = group[i]["grade"], group[j]["grade"]
            if gi == gj:
                continue
            better, worse = (i, j) if gi > gj else (j, i)
            diffs.append(X[better] - X[worse])
            weights.append(abs(gi - gj) * group[i].get("weight", 1.0) * group[j].get("weight", 1.0))
    return np.array(diffs), np.array(weights)


def fit(rows: list[dict], names: list[str], strength: float) -> dict:
    prior = prior_weights(names)
    D, pair_w = _pairs(rows, names)
    if not len(D):
        w = prior
    else:
        def loss(w):
            margins = SHARPNESS * D @ w
            value = np.sum(pair_w * np.logaddexp(0, -margins)) / pair_w.sum() + strength * np.sum((w - prior) ** 2)
            sig = 1 / (1 + np.exp(margins))
            grad = -SHARPNESS * (D.T @ (pair_w * sig)) / pair_w.sum() + 2 * strength * (w - prior)
            return value, grad
        w = minimize(loss, prior, jac=True, method="L-BFGS-B", bounds=[(0, None)] * len(names)).x
        w = w / w.sum() if w.sum() > 0 else prior
    return {"bias": 0.0, "weights": {n: round(float(c), 4) for n, c in zip(names, w)}, "strength": strength}


def rank_candidate(rows: list[dict], stage1: dict, stage2: dict | None) -> list[tuple[float, dict]]:
    """The candidate's jobs in ranked order, as the matcher ranks them."""
    scored = sorted(((linear_score(r["features"], stage1), r) for r in rows), key=lambda s: s[0], reverse=True)
    if stage2:
        top = sorted(((linear_score(r["features"], stage2), r) for _, r in scored[:RERANK_TOP_K]),
                     key=lambda s: s[0], reverse=True)
        floor = min(s for s, _ in top)
        scored = top + [(min(s, floor), r) for s, r in scored[RERANK_TOP_K:]]
    return sorted(((max(0.0, s - penalty(r["raw"])), r) for s, r in scored),
                  key=lambda s: s[0], reverse=True)


def cross_validate(rows: list[dict], extra: list[dict], use_rerank: bool, alpha: float, prior_only: bool = False):
    """Leave one candidate out; returns (metrics, held-out (score, grade) pairs)."""
    orders, predictions = {}, []
    for held_out in sorted({r["candidate"] for r in rows}):
        train = [r for r in rows if r["candidate"] != held_out] + extra
        stage1 = fit([] if prior_only else train, FEATURES, alpha)
        stage2 = fit([] if prior_only else train, FEATURES + [RERANK_FEATURE], alpha) if use_rerank else None
        ranked = rank_candidate([r for r in rows if r["candidate"] == held_out], stage1, stage2)
        orders[held_out] = [r["grade"] for _, r in ranked]
        predictions += [(score, r["grade"]) for score, r in ranked]
    return evaluate_orders(orders), predictions


def fit_tiers(predictions: list[tuple[float, int]]) -> dict:
    """Score cut-offs whose tiers agree best with the grades (balanced across grades)."""
    scores = np.array([s for s, _ in predictions])
    grades = np.array([g for _, g in predictions])
    candidates_cuts = np.unique(np.quantile(scores, np.linspace(0.05, 0.99, 40)))
    best, best_cuts = -1.0, None
    for stretch in candidates_cuts:
        for good in candidates_cuts[candidates_cuts > stretch]:
            for strong in candidates_cuts[candidates_cuts > good]:
                tiers = np.select([scores >= strong, scores >= good, scores >= stretch], [3, 2, 1], 0)
                recalls = [np.mean(tiers[grades == g] == g) for g in range(4) if np.any(grades == g)]
                if np.mean(recalls) > best:
                    best, best_cuts = float(np.mean(recalls)), (stretch, good, strong)
    stretch, good, strong = best_cuts
    return {"strong": round(float(strong), 3), "good": round(float(good), 3), "stretch": round(float(stretch), 3),
            "balanced_accuracy": round(best, 3)}


# ── Signals for every pair ────────────────────────────────────────────────────

def rerank_for_pairs(candidates, jobs) -> dict:
    reranker = CrossEncoder(DEFAULT_RERANKER_MODEL, device="cpu", max_length=384)
    logits = {}
    for cid, c in candidates.items():
        candidate = Candidate(c["profile"], c["preferences"])
        for job, logit in zip(jobs, rerank_logits(reranker, candidate, jobs)):
            logits[(cid, job["id"])] = logit
    return logits


def rows_for_model(model_name, candidates, jobs, grades, logits):
    model = SentenceTransformer(model_name, device="cpu")
    raws = {}
    for cid, c in candidates.items():
        emb = Embeddings(model, model_name)
        for job, raw in zip(jobs, raw_signals(Candidate(c["profile"], c["preferences"]), jobs, emb)):
            raw["rerank_logit"] = logits[(cid, job["id"])]
            raws[(cid, job["id"])] = raw
    scales = {}
    for name in SCALED_FEATURES:
        values = [r[f"{name}_sim"] for r in raws.values() if r.get(f"{name}_sim") is not None]
        scales[name] = [round(float(np.percentile(values, 5)), 4), round(float(np.percentile(values, 95)), 4)]
    rows = [{"candidate": cid, "job": jid, "grade": grades.get((cid, jid), 0),
             "features": features_from_raw(raw, scales), "raw": raw} for (cid, jid), raw in raws.items()]
    return rows, scales


def baseline_metrics(spec: str, candidates, jobs, grades) -> dict:
    module, function = spec.split(":")
    score_jobs = getattr(importlib.import_module(module), function)
    orders = {}
    for cid, c in candidates.items():
        ranked = score_jobs(c["profile"], [dict(j) for j in jobs], c["preferences"])
        orders[cid] = [grades.get((cid, j["id"]), 0) for j in ranked]
    return evaluate_orders(orders)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", nargs="*", default=MODELS)
    parser.add_argument("--feedback", action="store_true")
    parser.add_argument("--no-write", action="store_true")
    parser.add_argument("--baseline", action="append", default=[])
    args = parser.parse_args()

    candidates, jobs, grades = load_pairs()
    feedback = []
    if args.feedback:
        if sys.platform == "win32":
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
        feedback = asyncio.run(load_feedback())
    print(f"{len(candidates)} candidates, {len(jobs)} jobs, {len(candidates) * len(jobs)} pairs, {len(feedback)} feedback")

    report = {}
    for spec in args.baseline:
        report[f"baseline {spec}"] = baseline_metrics(spec, candidates, jobs, grades)
        print(f"baseline {spec}: {report[f'baseline {spec}']}")

    logits = rerank_for_pairs(candidates, jobs)
    results = {}
    for model_name in args.models:
        rows, scales = rows_for_model(model_name, candidates, jobs, grades, logits)
        # Votes are compared only within the same search (same person, same jobs on offer)
        extra = [{"candidate": f"feedback:{f['search']}", "grade": f["grade"], "weight": FEEDBACK_WEIGHT,
                  "features": features_from_raw(f["signals"], scales)} for f in feedback]

        report[f"{model_name} default weights"] = cross_validate(rows, extra, False, 0, prior_only=True)[0]
        report[f"{model_name} default weights + rerank"] = cross_validate(rows, extra, True, 0, prior_only=True)[0]

        for use_rerank in (False, True):
            best = max(((cross_validate(rows, extra, use_rerank, a), a) for a in STRENGTHS),
                       key=lambda x: (x[0][0]["ndcg@10"], x[0][0]["pair_accuracy"]))
            (metrics, predictions), alpha = best
            key = f"{model_name} fitted" + (" + rerank" if use_rerank else "")
            report[key] = metrics
            results[key] = {"model": model_name, "rerank": use_rerank, "alpha": alpha, "rows": rows,
                            "extra": extra, "scales": scales, "predictions": predictions, "metrics": metrics}
        for key in [k for k in report if k.startswith(model_name)]:
            print(f"{key}: {report[key]}")

    best_key = max(results, key=lambda k: (results[k]["metrics"]["ndcg@10"], results[k]["metrics"]["pair_accuracy"]))
    best = results[best_key]
    print(f"\nbest: {best_key} {best['metrics']}")

    train = best["rows"] + best["extra"]
    weights = {
        "fitted_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "embedding_model": best["model"],
        # The re-ranking pass is fitted either way; it runs only when it
        # helped on held-out candidates, or when RERANKER_MODEL turns it on
        "reranker_model": DEFAULT_RERANKER_MODEL,
        "use_reranker": best["rerank"],
        "scales": best["scales"],
        "stage1": fit(train, FEATURES, best["alpha"]),
        "stage2": fit(train, FEATURES + [RERANK_FEATURE], results[f"{best['model']} fitted + rerank"]["alpha"]),
        "tiers": fit_tiers(best["predictions"]),
        "training": {"pairs": len(best["rows"]), "feedback": len(best["extra"]),
                     "candidates": len(candidates), "jobs": len(jobs)},
        "evaluation": report,
    }
    print(json.dumps({k: weights[k] for k in ("embedding_model", "reranker_model", "stage1", "stage2", "tiers")}, indent=1))
    if not args.no_write:
        matcher.WEIGHTS_FILE.write_text(json.dumps(weights, indent=1) + "\n", encoding="utf-8")
        print(f"wrote {matcher.WEIGHTS_FILE}")


if __name__ == "__main__":
    main()
