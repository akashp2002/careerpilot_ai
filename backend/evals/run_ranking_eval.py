"""
Checks that job ranking hasn't got worse. Runs on GitHub before every deploy.

    python -m evals.run_ranking_eval             # exits with 1 if quality dropped
    python -m evals.run_ranking_eval --update    # accept the current scores as the new standard

It ranks the 55 graded jobs for each of the 6 graded candidates with the app's
own ranker and weights, and compares the result with ranking_baseline.json. No
AI provider is called: the ranking model runs on this machine.

- ndcg@10: how close the first ten jobs are to the best possible first ten
- pair_accuracy: of two jobs graded differently, how often the better is first
- bad_jobs_recommended: jobs graded "not a fit" shown as a good or strong match
- worst_candidate_ndcg@10: the same as the first, for the candidate served
  worst, so a change can't help most people by failing one

The weights were fitted on these same grades, so the scores are for spotting a
drop, not for judging how good the ranking is. For that, see the held-out
results of app.ranking.fit_weights.
"""

import argparse
import json
import os
import sys
from pathlib import Path

# The app's modules want these when they load; nothing here uses them
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://unused:unused@localhost/unused")
os.environ.setdefault("GROQ_API_KEY", "unused")
os.environ.setdefault("GEMINI_API_KEY", "unused")

from app.core.matcher import score_jobs
from app.ranking.fit_weights import evaluate_orders, load_pairs, ndcg_at

BASELINE = Path(__file__).parent / "ranking" / "ranking_baseline.json"
# Other processors round differently, which can swap two nearly equal jobs
ALLOWED_DROP = {"ndcg@10": 0.01, "pair_accuracy": 0.005, "worst_candidate_ndcg@10": 0.02}


def measure(rank=score_jobs) -> dict:
    candidates, jobs, grades = load_pairs()
    orders, bad = {}, 0
    for cid, candidate in candidates.items():
        ranked = rank(candidate["profile"], [dict(job) for job in jobs], candidate["preferences"])
        orders[cid] = [grades.get((cid, job["id"]), 0) for job in ranked]
        bad += sum(job["match_tier"] in ("good", "strong") and grades.get((cid, job["id"]), 0) == 0 for job in ranked)
        if len(ranked) != len(jobs):
            raise SystemExit(f"{cid}: only {len(ranked)} of {len(jobs)} jobs were ranked")
    return {**evaluate_orders(orders),
            "worst_candidate_ndcg@10": round(min(ndcg_at(order) for order in orders.values()), 3),
            "bad_jobs_recommended": bad}


def find_drops(now: dict, baseline: dict) -> list[str]:
    drops = [f"{name} fell from {baseline[name]} to {now[name]}" for name, allowed in ALLOWED_DROP.items()
             if now[name] < baseline[name] - allowed]
    if now["bad_jobs_recommended"] > baseline["bad_jobs_recommended"]:
        drops.append(f"{now['bad_jobs_recommended']} jobs graded \"not a fit\" are recommended "
                     f"(was {baseline['bad_jobs_recommended']})")
    return drops


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--update", action="store_true")
    args = parser.parse_args()

    now = measure()
    if args.update:
        BASELINE.write_text(json.dumps(now, indent=1) + "\n", encoding="utf-8")
        print(f"New standard: {now}")
        return
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    for name, value in now.items():
        print(f"{name:<26}{value:>8}   standard {baseline[name]}")
    drops = find_drops(now, baseline)
    if drops:
        print("\nRanking got worse:\n" + "\n".join(f"- {drop}" for drop in drops))
        print("If that's intended, run: python -m evals.run_ranking_eval --update")
        sys.exit(1)
    print("\nRanking is as good as the standard.")


if __name__ == "__main__":
    main()
