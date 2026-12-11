import pytest

from app.core.skills import find_skills_in_text, merge_profile_skills, normalize_skill, split_skill_entry
from app.models.resume import Basics, Experience, ParsedResume, Project


@pytest.mark.parametrize("raw, expected", [
    ("JS", "JavaScript"), ("ReactJS", "React"), ("react.js", "React"), ("Amazon Web Services (AWS)", "AWS"),
    ("Python 3.11", "Python"), ("Postgres", "PostgreSQL"), ("golang", "Go"), (".NET", ".NET"),
    ("CI/CD", "CI/CD"), ("k8s", "Kubernetes"), ("Next.js 14", "Next.js"), ("Some Internal Tool", "Some Internal Tool"),
    ("  - Docker. ", "Docker"), ("", None),
])
def test_normalize_skill(raw, expected):
    assert normalize_skill(raw) == expected


@pytest.mark.parametrize("entry, expected", [
    ("Languages: Python, Java, Go", ["Python", "Java", "Go"]),
    ("AWS (EC2, S3, Lambda)", ["AWS", "EC2", "S3", "Lambda"]),
    ("Python/Django", ["Python", "Django"]),
    ("Pandas and NumPy", ["Pandas", "NumPy"]),
    ("CI/CD", ["CI/CD"]),
    ("TCP/IP", ["TCP/IP"]),
    ("Data Structures and Algorithms", ["Data Structures and Algorithms"]),
])
def test_split_skill_entry(entry, expected):
    assert split_skill_entry(entry) == expected


def test_finds_known_skills_in_prose_without_false_positives():
    text = ("Built REST APIs with FastAPI and PostgreSQL on AWS Lambda. React to incidents, "
            "go live weekly, express interest, spring cleaning. Wrote C++ (not C) and Node.js services.")
    assert find_skills_in_text(text) == ["REST APIs", "FastAPI", "PostgreSQL", "AWS Lambda", "C++", "Node.js"]
    assert "JavaScript" not in find_skills_in_text("Node.js and Vue.js")  # "js" inside a name
    assert find_skills_in_text("Java and JavaScript") == ["Java", "JavaScript"]


def test_merges_skills_from_every_section_with_sources():
    parsed = ParsedResume(
        basics=Basics(name="P", summary="Backend engineer working with Docker"),
        skills=["Python", "JS", "Postgres"],
        experience=[Experience(title="Software Engineer", company="Acme",
                               bullets=["Built FastAPI services backed by PostgreSQL and Redis"])],
        projects=[Project(name="Resume Agent", technologies=["LangGraph", "Python"], bullets=["RAG over job posts"]),
                  Project(name="Streaming Metrics - Kafka and FastAPI service")],
        raw_text="",
    )
    skills, sources = merge_profile_skills(parsed)

    assert skills[:3] == ["Python", "JavaScript", "PostgreSQL"]  # skills section first
    assert set(skills[3:]) == {"LangGraph", "RAG", "Kafka", "FastAPI", "Redis", "Docker"}
    assert "Project: Streaming Metrics - Kafka and FastAPI service" in sources["Kafka"]  # found in a project name
    assert sources["Python"] == ["Skills section", "Project: Resume Agent"]
    assert sources["FastAPI"] == ["Project: Streaming Metrics - Kafka and FastAPI service", "Experience: Software Engineer at Acme"]
    assert sources["Docker"] == ["Summary"]
