from evals.run_jd_eval import score

CASE = {"gold": {"required": [["Java", "Kotlin"], ["PostgreSQL"]], "preferred": [["Kubernetes"]],
                 "extra_ok": ["Figma"], "min_experience_years": 5, "seniority": "senior", "employment_type": None}}


def test_scoring_counts_alternatives_aliases_and_placement():
    job = {"required_skills": ["Kotlin or Java", "Postgres", "communication"], "preferred_skills": ["Kubernetes", "Figma"],
           "min_experience_years": 5, "seniority_level": "mid", "employment_type": None}
    result = score(CASE, job)
    assert (result["required_found"], result["required_total"]) == (2, 2)
    assert (result["predicted_correct"], result["predicted_total"]) == (4, 5)
    assert result["wrong_skills"] == ["communication"]
    assert (result["preferred_placed"], result["preferred_found"]) == (1, 1)
    assert result["experience"] and not result["seniority"] and result["employment_type"]
