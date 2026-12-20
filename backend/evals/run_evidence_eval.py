"""
Measures how well resume evidence is graded (app/core/evidence.py).

    python -m evals.run_evidence_eval         # the rules alone: no AI call, also run as a unit test
    python -m evals.run_evidence_eval --ai    # with the model for the pairs the rules leave open

evidence/pairs.json has 60 requirement and resume line pairs, written and
graded for this check (not from real resumes) before the rules were.
The "dev" half was used to write the rules; the "test" half was only scored.

- weak shown as proof: graded weak or none in the data, strong or moderate by the app
- proof called weak: the other way round
- same grade: exactly the grade in the data

"Quote check only" is how it worked before: a quote counted as proof if it was
in the resume and named the skill, and a duty was left to the model writing it.
"""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

PAIRS = Path(__file__).parent / "evidence" / "pairs.json"


def load_pairs() -> list[dict]:
    return json.loads(PAIRS.read_text(encoding="utf-8"))


def by_rules(pair: dict) -> str | None:
    from app.core.evidence import grade_by_rules, shows_skill

    return grade_by_rules(pair["where"], pair["line"]) if shows_skill(pair["requirement"], pair["line"]) else None


def score(pairs: list[dict], grades: list[str | None]) -> dict:
    proof = {"strong", "moderate"}
    decided = [(p, g) for p, g in zip(pairs, grades) if g is not None]
    return {
        "pairs": len(pairs), "graded": len(decided),
        "weak_shown_as_proof": [p for p, g in decided if g in proof and p["grade"] not in proof],
        "proof_called_weak": [p for p, g in decided if g not in proof and p["grade"] in proof],
        "same_grade": sum(g == p["grade"] for p, g in decided),
    }


def show(name: str, result: dict) -> None:
    print(f"{name:<24}{result['graded']:>3} of {result['pairs']} graded | weak shown as proof "
          f"{len(result['weak_shown_as_proof']):>2} | proof called weak {len(result['proof_called_weak']):>2} | "
          f"same grade {result['same_grade']:>2}")


async def main(use_ai: bool) -> None:
    from app.core.evidence import grade_with_model, shows_skill

    pairs = load_pairs()
    grades = [by_rules(p) for p in pairs]
    final = list(grades)
    if use_ai:
        open_ = [i for i, g in enumerate(grades) if g is None]
        for start in range(0, len(open_), 6):  # about as many as one card has
            batch = open_[start:start + 6]
            answers = await grade_with_model([(pairs[i]["requirement"], pairs[i]["where"], pairs[i]["line"]) for i in batch])
            for i, grade in zip(batch, answers):
                final[i] = grade
    for split in ("dev", "test"):
        chosen = [i for i, p in enumerate(pairs) if p["split"] == split]
        part = [pairs[i] for i in chosen]
        print(f"\n{split}")
        before = ["moderate" if shows_skill(p["requirement"], p["line"]) or p["requirement"].count(" ") > 1 else None for p in part]
        show("quote check only", score(part, before))
        show("rules", score(part, [grades[i] for i in chosen]))
        if use_ai:
            result = score(part, [final[i] for i in chosen])
            show("rules and model", result)
            for problem in ("weak_shown_as_proof", "proof_called_weak"):
                for p in result[problem]:
                    print(f"    {problem}: {p['requirement']} <- {p['line']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ai", action="store_true")
    use_ai = parser.parse_args().ai
    if not use_ai:
        for name in ("GROQ_API_KEY", "GEMINI_API_KEY"):
            os.environ.setdefault(name, "unused")
    sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main(use_ai))
