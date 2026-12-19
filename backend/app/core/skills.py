"""Skill normalization and discovery.

Resumes name the same technology many ways ("JS", "Javascript", "ReactJS",
"Amazon Web Services (AWS)"), and the skills section is rarely the only
place skills appear: projects list their technologies and experience
bullets mention the tools used. This module maps aliases to one canonical
name and collects skills from all of those places, remembering where each
one was found.

The taxonomy is deliberately a curated list of technologies rather than
free-form extraction, so text search only ever adds real, known skills.
"""
import re

from app.models.resume import ParsedResume

MAX_SKILLS = 60
MAX_SOURCES_PER_SKILL = 3

# "Canonical|alias|alias". Matching is case-insensitive.
_TAXONOMY = """
Python|python3
Java
JavaScript|js|javascript es6|es6|ecmascript|java script
TypeScript|typescript
Go|golang|go
C|c
C++|cpp
C#|csharp|c sharp
Rust|rust
Kotlin
Swift|swift
Objective-C|objective c
Scala
Ruby|ruby
PHP
R|r
MATLAB
Perl
Dart|dart
Elixir
Haskell
Solidity
Bash|shell scripting|shell
PowerShell
SQL
NoSQL
HTML|html5
CSS|css3
Sass|scss|sass
Tailwind CSS|tailwind|tailwindcss
Bootstrap|bootstrap
React|react.js|reactjs|react
React Native|react-native
Next.js|nextjs|next js
Vue.js|vue|vuejs|vue js
Angular|angularjs|angular.js
Svelte
Redux
jQuery
Webpack
Vite|vite
Node.js|nodejs|node js|node
Express.js|expressjs|express js|express
NestJS|nest.js|nest js
Django
Django REST Framework|drf|django rest
Flask
FastAPI|fast api
Spring Boot|springboot|spring-boot
Spring|spring
Ruby on Rails|rails|ror
Laravel
.NET|dotnet|.net core|asp.net|asp.net core
GraphQL
gRPC|grpc
REST APIs|rest api|restful api|restful apis|restful services|rest|restful
WebSockets|websocket|web sockets
Microservices|microservice|microservice architecture
PostgreSQL|postgres|psql|postgre sql
MySQL
SQLite
MongoDB|mongo
Redis
Elasticsearch|elastic search
DynamoDB|dynamo db
Cassandra
Oracle Database|oracle db|oracle
SQL Server|mssql|microsoft sql server|ms sql
Firebase
Supabase
Snowflake|snowflake
BigQuery|big query
Redshift
Databricks
Kafka|apache kafka
RabbitMQ
Celery
Machine Learning|ml
Deep Learning|deep-learning
NLP|natural language processing
Computer Vision
TensorFlow
PyTorch|torch
Keras
scikit-learn|sklearn|scikit learn|scikit
Pandas
NumPy
SciPy
Matplotlib
Seaborn
OpenCV
Hugging Face|huggingface|hugging face transformers|transformers
XGBoost
LightGBM
Apache Spark|pyspark|spark
Hadoop
Airflow|apache airflow
dbt
ETL
Tableau
Power BI|powerbi
Excel|microsoft excel|ms excel|excel
LLMs|llm|large language models|large language model
Generative AI|genai|gen ai|generative-ai
LangChain
LangGraph
LlamaIndex|llama index|llama-index
RAG|retrieval augmented generation|retrieval-augmented generation
Prompt Engineering
OpenAI API|openai
Vector Databases|vector database|vector db|vector store
Pinecone
FAISS
ChromaDB|chroma db|chroma
Weaviate
MLOps
MLflow
Docker|dockers
Kubernetes|k8s
Helm
Terraform
Ansible
Jenkins
GitHub Actions
GitLab CI|gitlab ci/cd|gitlab
CI/CD|cicd|ci cd|ci-cd|continuous integration
Argo CD|argocd
Linux
Unix
Nginx
AWS|amazon web services
AWS Lambda|lambda|amazon lambda
Amazon EC2|ec2|aws ec2
Amazon S3|s3|aws s3
Amazon ECS|ecs|aws ecs
Amazon EKS|eks|aws eks
CloudFormation
Azure|microsoft azure
GCP|google cloud|google cloud platform
Serverless
Prometheus
Grafana
Datadog
Pytest
Jest|jest
Unit Testing|unit tests|unit test
Selenium
Playwright
Cypress
JUnit
TDD|test driven development|test-driven development
Git
GitHub
Jira
Agile
Scrum
Figma
Postman
OAuth|oauth2|oauth 2.0
JWT|json web tokens|json web token
System Design
Android
iOS
Flutter
"""

# Aliases that are also ordinary English words (or too short to be safe):
# they count when listed as a skill, but are not searched for in prose.
# "React to incidents", "go live", "express interest" must not add skills.
_LIST_ONLY_ALIASES = {
    "go", "c", "r", "swift", "rust", "ruby", "dart", "react", "express", "spring",
    "rails", "ror", "excel", "lambda", "spark", "node", "rest", "restful", "shell",
    "oracle", "snowflake", "bootstrap", "sass", "torch", "transformers", "chroma",
    "jest", "vite", "ml", "scikit", "s3", "ecs", "eks", "ec2", "gitlab", "openai",
}

ALIASES: dict[str, str] = {}
_CANONICAL_ALIASES: dict[str, list[str]] = {}
for _line in _TAXONOMY.strip().splitlines():
    _canonical, *_aliases = [part.strip() for part in _line.split("|")]
    for _alias in [_canonical, *_aliases]:
        ALIASES.setdefault(_alias.lower(), _canonical)
        _CANONICAL_ALIASES.setdefault(_canonical, []).append(_alias.lower())

_PROSE_ALIASES = sorted((a for a in ALIASES if a not in _LIST_ONLY_ALIASES), key=len, reverse=True)
# Boundaries treat + # . as part of a token so "C" doesn't match inside
# "C++", "js" doesn't match inside "Node.js", and "Java" doesn't match "JavaScript".
_PROSE_RE = re.compile(
    r"(?<![a-z0-9+#.])(" + "|".join(re.escape(a) for a in _PROSE_ALIASES) + r")(?![a-z0-9+#]|\.[a-z0-9])"
)


def aliases_for(skill: str) -> list[str]:
    """Every way of writing a skill (lowercase), for checking it against text."""
    canonical = ALIASES.get(skill.lower(), skill)
    return _CANONICAL_ALIASES.get(canonical, [skill.lower()])


def is_known(skill: str) -> bool:
    return skill.lower() in ALIASES


def normalize_skill(raw: str) -> str | None:
    """The canonical name for a skill, or the cleaned original if unknown."""
    # Trailing punctuation and leading bullets only: ".NET" keeps its dot.
    skill = re.sub(r"\s+", " ", raw or "").strip().rstrip(".,;:").lstrip("-•* ").strip()
    if not skill or len(skill) > 60:
        return None
    key = skill.lower()
    if key in ALIASES:
        return ALIASES[key]
    without_version = re.sub(r"\s*v?\d+(\.\d+)*\+?(\.x)?$", "", key)
    if without_version != key and without_version in ALIASES:
        return ALIASES[without_version]
    paren = re.fullmatch(r"(.+?)\s*\((.+)\)", key)
    if paren:
        for part in (paren.group(2), paren.group(1)):
            if part.strip() in ALIASES:
                return ALIASES[part.strip()]
    return skill


def _split_if_all_known(text: str, separator: str) -> list[str] | None:
    parts = [p.strip() for p in re.split(separator, text) if p.strip()]
    if len(parts) > 1 and all(normalize_skill(p) and is_known(normalize_skill(p)) for p in parts):
        return parts
    return None


def _split_top_level(text: str) -> list[str]:
    """Splits on , ; | and bullets that are not inside parentheses."""
    parts, depth, current = [], 0, []
    for ch in text:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        if depth == 0 and ch in ",;|•":
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
    parts.append("".join(current))
    return [p.strip() for p in parts if p.strip()]


def split_skill_entry(raw: str) -> list[str]:
    """One skills-list entry as individual skills.

    Handles "Languages: Python, Java", "AWS (EC2, S3, Lambda)",
    "Python/Django" and "Pandas and NumPy", without breaking "CI/CD" or
    "Data Structures and Algorithms".
    """
    entry = (raw or "").strip()
    if not entry:
        return []
    if is_known(entry):
        return [entry]
    if ":" in entry and not entry.lower().startswith("http"):
        entry = entry.split(":", 1)[1]

    pieces: list[str] = []
    for part in _split_top_level(entry):
        group = re.fullmatch(r"(.+?)\s*\((.+)\)", part)
        if group and re.search(r"[,/]", group.group(2)):
            pieces.append(group.group(1))
            pieces.extend(p for p in re.split(r"\s*[,/]\s*", group.group(2)) if p.strip())
            continue
        if not is_known(part):
            split = (_split_if_all_known(part, r"\s*/\s*")
                     or _split_if_all_known(part, r"\s+(?:and|&)\s+"))
            if split:
                pieces.extend(split)
                continue
        pieces.append(part)
    return pieces


def find_skills_in_text(text: str) -> list[str]:
    """Known skills mentioned in prose, canonical names in order of appearance."""
    found: list[str] = []
    for match in _PROSE_RE.finditer((text or "").lower()):
        canonical = ALIASES[match.group(1)]
        if canonical not in found:
            found.append(canonical)
    return found


def merge_profile_skills(parsed: ParsedResume) -> tuple[list[str], dict[str, list[str]]]:
    """All of a candidate's skills, normalized and deduplicated.

    Order: the skills section first (it is what the candidate chose to
    highlight), then skills from projects and experience. Returns the list
    and, for each skill, where it was found.
    """
    skills: list[str] = []
    sources: dict[str, list[str]] = {}
    index: dict[str, str] = {}

    def add(raw: str, source: str) -> None:
        canonical = normalize_skill(raw)
        if not canonical:
            return
        key = canonical.lower()
        if key not in index:
            index[key] = canonical
            skills.append(canonical)
            sources[canonical] = []
        canonical = index[key]
        if source not in sources[canonical] and len(sources[canonical]) < MAX_SOURCES_PER_SKILL:
            sources[canonical].append(source)

    for entry in parsed.skills:
        for skill in split_skill_entry(entry):
            add(skill, "Skills section")

    for project in parsed.projects:
        label = f"Project: {project.name}"
        for entry in project.technologies:
            for skill in split_skill_entry(entry):
                add(skill, label)
        prose = [project.name, project.description or "", *project.bullets]
        for skill in find_skills_in_text(" ".join(prose)):
            add(skill, label)

    for job in parsed.experience:
        label = "Experience: " + " at ".join(p for p in (job.title, job.company) if p)
        for skill in find_skills_in_text(" ".join([job.title or "", *job.bullets])):
            add(skill, label)

    if parsed.basics.summary:
        for skill in find_skills_in_text(parsed.basics.summary):
            add(skill, "Summary")

    kept = skills[:MAX_SKILLS]
    return kept, {skill: sources[skill] for skill in kept}
