"""
Measures job-description analysis against hand-labelled postings.

    python -m evals.run_jd_eval                      # the current analyzer
    python -m evals.run_jd_eval --analyzer some.module:function

The postings in jd_eval_set.json were written for this set (not copied from
real ads) to cover hard cases: requirements after a long "About us", the
experience line at the very end, nice-to-have sections, alternatives
("Java or Kotlin"), soft-skill filler, an internship, a contract and a
short snippet. It calls the real model, so it isn't part of the test suite.

Metrics:
- required recall: labelled required skills found in the predicted required list
- skill precision: predicted skills (both lists) that match a labelled skill
- preferred placement: labelled nice-to-haves found, and put in preferred
- experience / seniority / employment type: exact matches
"""

import argparse
import asyncio
import importlib
import json
import re
import sys
from pathlib import Path

from app.core.skills import normalize_skill

EVAL_SET = Path(__file__).with_name("jd_eval_set.json")


def _key(name: str) -> str:
    return (normalize_skill(name) or name).lower()


def _parts(predicted: str) -> set[str]:
    return {_key(p) for p in re.split(r"\s+or\s+|\s*/\s*", predicted) if p.strip()}


def _matches(predicted: str, gold_item: list[str]) -> bool:
    gold = {_key(g) for g in gold_item}
    return bool(_parts(predicted) & gold) or _key(predicted) in gold


def score(case: dict, job: dict) -> dict:
    gold = case["gold"]
    required, preferred = job.get("required_skills") or [], job.get("preferred_skills") or []
    predicted = required + preferred
    known = gold["required"] + gold["preferred"] + [[x] for x in gold.get("extra_ok", [])]

    found_required = sum(any(_matches(p, item) for p in required) for item in gold["required"])
    correct = sum(any(_matches(p, item) for item in known) for p in predicted)
    found_preferred = [item for item in gold["preferred"] if any(_matches(p, item) for p in predicted)]
    placed = sum(any(_matches(p, item) for p in preferred) for item in found_preferred)
    return {
        "required_found": found_required, "required_total": len(gold["required"]),
        "predicted_correct": correct, "predicted_total": len(predicted),
        "preferred_placed": placed, "preferred_found": len(found_preferred),
        "experience": job.get("min_experience_years") == gold["min_experience_years"],
        "seniority": job.get("seniority_level") == gold["seniority"],
        "employment_type": job.get("employment_type") == gold["employment_type"],
        "wrong_skills": [p for p in predicted if not any(_matches(p, item) for item in known)],
        "missed_required": [item[0] for item in gold["required"] if not any(_matches(p, item) for p in required)],
    }


def _ratio(a: int, b: int) -> str:
    return f"{a}/{b} = {a / b:.0%}" if b else "n/a"


async def main(analyzer: str) -> None:
    module, function = analyzer.split(":")
    analyze = getattr(importlib.import_module(module), function)
    cases = json.loads(EVAL_SET.read_text(encoding="utf-8"))
    raw = [{"id": c["id"], "source": "eval", "title": c["title"], "description": c["description"]} for c in cases]

    jobs = []
    for i in range(0, len(raw), 4):
        jobs += [j.model_dump() if hasattr(j, "model_dump") else j for j in await analyze(raw[i:i + 4])]
    by_id = {j["id"]: j for j in jobs}

    totals: dict = {}
    for case in cases:
        job = by_id.get(case["id"])
        if not job:
            print(f"{case['id']}: no analysis")
            continue
        result = score(case, job)
        for k, v in result.items():
            if isinstance(v, (bool, int)):
                totals[k] = totals.get(k, 0) + int(v)
        flags = [k for k in ("experience", "seniority", "employment_type") if not result[k]]
        print(f"{case['id']} {case['title']}: missed {result['missed_required']} wrong {result['wrong_skills']} "
              f"{'wrong ' + ', '.join(flags) if flags else ''}")

    n = len(cases)
    print("\nrequired recall     ", _ratio(totals["required_found"], totals["required_total"]))
    print("skill precision     ", _ratio(totals["predicted_correct"], totals["predicted_total"]))
    print("preferred placement ", _ratio(totals["preferred_placed"], totals["preferred_found"]))
    print("experience          ", _ratio(totals["experience"], n))
    print("seniority           ", _ratio(totals["seniority"], n))
    print("employment type     ", _ratio(totals["employment_type"], n))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--analyzer", default="app.core.job_analyzer:analyze_job_batch")
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main(parser.parse_args().analyzer))
