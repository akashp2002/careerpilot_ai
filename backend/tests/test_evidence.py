"""Grading how well a resume line shows a requirement."""

import json

import pytest

from app.core import evidence
from app.core.evidence import grade_by_rules, shows_skill
from evals.run_evidence_eval import by_rules, load_pairs, score

WORK, PROJECT = "Engineer at Acme", "Project: Shop"


def test_the_rules_are_right_about_every_labelled_pair_they_grade():
    pairs = load_pairs()
    result = score(pairs, [by_rules(p) for p in pairs])
    assert result["weak_shown_as_proof"] == [] and result["proof_called_weak"] == []
    assert result["graded"] >= 31  # the rest go to the model


@pytest.mark.parametrize("where, line, grade", [
    (WORK, "Built APIs in Django", "moderate"),
    (WORK, "Built APIs in Django used by 300 stores", "strong"),
    (WORK, "Built APIs in Django for 6 months", "moderate"),      # a length of time isn't a result
    (PROJECT, "Built APIs in Django used by 300 stores", "moderate"),
    (PROJECT, "Online shop with a Django back end", "moderate"),
    (WORK, "Attended a Django course", "weak"),
    (WORK, "Built the course platform in Django", None),          # not a course they took
    (WORK, "Responsible for Django services", None),
    (PROJECT, "Deep learning model for leaf disease", "moderate"),  # "learning" as a subject
])
def test_rules(where, line, grade):
    assert grade_by_rules(where, line) == grade


def test_a_framework_shows_its_language():
    assert shows_skill("Python", "APIs in FastAPI")
    assert not shows_skill("FastAPI", "APIs in Python")


async def test_the_model_decides_whether_and_the_rules_how_strongly(monkeypatch):
    sent = []

    async def reply(**kwargs):
        sent.append(kwargs["user_content"])
        shows = ["yes", "yes", "partly", "no", "no"]
        return json.dumps({"answers": [{"number": i, "shows": s} for i, s in enumerate(shows, 1)]})

    monkeypatch.setattr(evidence, "get_structured_completion", reply)
    grades = await evidence.grade_with_model([
        ("Run services", WORK, "Looked after services for 300 stores"),
        ("Run services", PROJECT, "Service with 300 users"),
        ("Run services", WORK, "Assisted the platform team"),
        ("Run services", WORK, "Wrote release notes"),
        ("Docker", WORK, "Docker talks, every month"),     # the skill is at least named
        ("Run services", WORK, "The model skipped this one"),
    ])
    assert grades == ["strong", "moderate", "weak", "none", "weak", "none"]
    assert len(sent) == 1
