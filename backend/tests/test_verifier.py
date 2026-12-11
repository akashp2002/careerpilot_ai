from app.core.verifier import verify_resume
from app.models.resume import Basics, Education, Experience, ParsedResume, Project

RESUME = """Priya Sharma
Bangalore, India | priya@example.com | +91 90000 00000
SKILLS: Python, JS, Postgres, Docker, C++
EXPERIENCE
Software Engineer – Acme Fintech (January 2022 – Present)
• Built FastAPI micro-services handling 2M requests per day on AWS ECS.
Junior Developer – Beta Labs (06/2021 – 12/2021)
EDUCATION
B.Tech in Computer Science, VIT University, 2021
PROJECTS
Order Tracker – real-time tracking API with FastAPI and Redis. github.com/priya/tracker
"""


def _by_path(result):
    return {f.field_path: f for f in result.flags}


def _parsed(**overrides):
    data = dict(
        basics=Basics(name="Priya Sharma", email="priya@example.com", phone="+91 90000 00000", location="Bangalore, India"),
        skills=["Python", "JavaScript", "PostgreSQL", "Docker", "C++"],
        experience=[
            Experience(company="Acme Fintech", title="Software Engineer", start_date="Jan 2022", end_date="Present",
                       bullets=["Built FastAPI microservices handling 2M requests per day on AWS ECS."]),
            Experience(company="Beta Labs", title="Junior Developer", start_date="Jun 2021", end_date="Dec 2021"),
        ],
        education=[Education(institution="VIT University", degree="B.Tech", field="Computer Science", graduation_date="2021")],
        projects=[Project(name="Order Tracker", technologies=["FastAPI", "Redis"], link="github.com/priya/tracker")],
        raw_text=RESUME,
    )
    data.update(overrides)
    return ParsedResume(**data)


def test_faithful_extraction_is_fully_verified_with_evidence():
    result = verify_resume(_parsed())
    not_verified = [(f.field_path, f.value, f.status) for f in result.flags if f.status != "verified"]
    assert not_verified == []
    assert result.flagged_count == 0 and result.partial_count == 0
    flags = _by_path(result)
    # aliases: "JS" and "Postgres" in the text verify the canonical names
    assert "JS" in flags["skills[1]"].evidence
    # dates are compared as month + year, not as strings
    assert "January 2022" in flags["experience[0].start_date"].evidence
    # evidence is quoted from the original text, not the normalized form
    assert "Acme Fintech" in flags["experience[0].company"].evidence


def test_invented_values_are_flagged():
    parsed = _parsed(
        skills=["Python", "Go", "Kubernetes", "C"],
        experience=[Experience(company="Globex Corporation", title="Staff Engineer", start_date="Mar 2019")],
        projects=[Project(name="Fraud Detector", technologies=["PyTorch"])],
    )
    flags = _by_path(verify_resume(parsed))
    for path in ("skills[1]", "skills[2]", "skills[3]", "experience[0].company", "projects[0].name",
                 "projects[0].technologies[0]", "experience[0].start_date"):
        assert flags[path].status == "unverified", path
    assert flags["skills[0]"].status == "verified"
    # "C" must not be "found" inside "C++"; "Go" not inside "Google"-like words
    assert flags["skills[3]"].flagged


def test_reworded_or_corrected_values_are_partial():
    parsed = _parsed(experience=[
        Experience(company="Acme Fintek", title="Senior Software Engineer", start_date="Feb 2022",
                   bullets=["Built FastAPI microservices handling 2 million requests every day on AWS ECS."]),
    ])
    flags = _by_path(verify_resume(parsed))
    assert flags["experience[0].company"].status == "partial"         # typo the model "fixed"
    assert flags["experience[0].title"].status == "partial"           # extra word
    assert flags["experience[0].start_date"].status == "partial"      # year right, month wrong
    assert flags["experience[0].bullets[0]"].status in ("partial", "verified")
