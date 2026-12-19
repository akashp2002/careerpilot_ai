import uuid
from datetime import datetime
from sqlalchemy import Boolean, Column, Date, Float, String, Text, Integer, DateTime, JSON
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy import ForeignKey, UniqueConstraint

from app.core.database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(String, primary_key=True)
    email = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    # Demo guests (app/demo/guests.py): temporary, and what they can spend is counted
    is_guest = Column(Boolean, nullable=False, default=False, server_default="false", index=True)
    guest_searches = Column(Integer, nullable=False, default=0, server_default="0")
    guest_explanations = Column(Integer, nullable=False, default=0, server_default="0")
    guest_uploads = Column(Integer, nullable=False, default=0, server_default="0")
    
class CandidateProfile(Base):
    __tablename__ = "candidate_profiles"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, unique=True, index=True)

    basics = Column(JSON, nullable=False)
    skills = Column(JSON, nullable=False, default=list)
    experience = Column(JSON, nullable=False, default=list)
    education = Column(JSON, nullable=False, default=list)
    projects = Column(JSON, nullable=False, default=list)
    raw_text = Column(Text, nullable=False)

    verification_flags = Column(JSON, nullable=False, default=list)
    flagged_count = Column(Integer, nullable=False, default=0)
    partial_count = Column(Integer, nullable=False, default=0, server_default="0")
    skill_sources = Column(JSON, nullable=True)      # skill -> where in the resume it was found
    intake_warnings = Column(JSON, nullable=True)
    source_format = Column(String(10), nullable=True)
    # A re-upload of the same text with the same parser reuses this profile.
    text_sha256 = Column(String(64), nullable=True)
    parser_version = Column(String(16), nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class SearchTermCache(Base):
    __tablename__ = "search_term_cache"

    role = Column(String, primary_key=True)
    expanded_terms = Column(JSON, nullable=False)
    cached_at = Column(DateTime, default=datetime.utcnow)


class CompanyJob(Base):
    """A job from a company's own careers board (Greenhouse, Lever, Ashby).

    Refreshed daily by app/ingestion/company_boards.py; only jobs open to the
    app's market are kept.
    """
    __tablename__ = "company_jobs"

    id = Column(String(200), primary_key=True)          # "<ats>-<board>-<job id>"
    ats = Column(String(20), nullable=False)
    board = Column(String(100), nullable=False, index=True)
    company = Column(String(200), nullable=False)
    title = Column(String(300), nullable=False)
    title_norm = Column(String(400), nullable=False)    # " word word ... " for whole-word search
    location = Column(String(500), nullable=False, default="")
    is_remote = Column(Boolean, nullable=False, default=False)
    description = Column(Text, nullable=False, default="")
    url = Column(String(1000), nullable=False)
    salary_min = Column(Float)
    salary_max = Column(Float)
    salary_currency = Column(String(3))
    posted_at = Column(DateTime)
    fetched_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class CompanyBoardSync(Base):
    """When each company board was last refreshed, and how it went."""
    __tablename__ = "company_board_sync"

    board_key = Column(String(130), primary_key=True)   # "<ats>:<board>"
    company = Column(String(200), nullable=False)
    last_attempt_at = Column(DateTime)
    last_success_at = Column(DateTime)
    jobs_listed = Column(Integer, nullable=False, default=0)
    jobs_kept = Column(Integer, nullable=False, default=0)
    last_error = Column(String(300))


class MatchFeedback(Base):
    """A user's thumbs up (1) or down (-1) on a ranked job, with the signals
    it was ranked on, so the ranking weights can be refitted from it
    (python -m app.ranking.fit_weights --feedback)."""
    __tablename__ = "match_feedback"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id = Column(String(100), nullable=False)
    job_id = Column(String(200), nullable=False)
    verdict = Column(Integer, nullable=False)
    tier = Column(String(10))
    score = Column(Float)
    signals = Column(JSON)
    reason = Column(String(30))  # why it was passed on, if they said (app/core/avoid.py, REASONS)
    reason_detail = Column(String(100))  # e.g. the technology they don't want
    job = Column(JSON)  # what the job was (title, company, skills), so later searches can find similar ones
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    __table_args__ = (UniqueConstraint("user_id", "session_id", "job_id", name="uq_match_feedback_job"),)


class UserPreference(Base):
    """Something a user asked to have remembered for every search ("skip jobs
    in Hyderabad"). status: on, off, or dismissed (a suggestion they said no to)."""
    __tablename__ = "user_preferences"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    kind = Column(String(20), nullable=False)
    value = Column(String(100), nullable=False)
    value_key = Column(String(100), nullable=False)  # what makes it the same one again; "" for a number
    currency = Column(String(3))  # of a minimum pay
    status = Column(String(10), nullable=False)
    from_job = Column(JSON)  # {title, company} of the job it came from
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    __table_args__ = (UniqueConstraint("user_id", "kind", "value_key", name="uq_user_preferences_value"),)


class SearchRun(Base):
    """A search's run status, so runs a restart interrupted are resumed from
    their last checkpoint when the server comes back (see SearchRunner)."""
    __tablename__ = "search_runs"

    session_id = Column(String(100), primary_key=True)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    summary = Column(JSON)  # {role, locations, good, total}, for the list of past searches
    status = Column(String(20), nullable=False, index=True)  # running, awaiting_review, completed, failed
    resume_count = Column(Integer, nullable=False, default=0)
    started_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class UsageCounter(Base):
    """How much of something a user, or the whole site, used on a day (see
    app/core/usage.py)."""
    __tablename__ = "usage_counters"

    owner = Column(String(64), primary_key=True)  # a user's id, or "site"
    day = Column(Date, primary_key=True)
    action = Column(String(20), primary_key=True)
    count = Column(Integer, nullable=False)


class AICall(Base):
    """One call to an AI model, or a step done without one (see
    app/core/ai_log.py). Holds no text and isn't tied to a user."""
    __tablename__ = "ai_calls"

    id = Column(Integer, primary_key=True, autoincrement=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    step = Column(String(30), nullable=False)  # resume, chat, plan, job_analysis, explanation
    provider = Column(String(10), nullable=False)  # groq, gemini, or app
    model = Column(String(80))
    outcome = Column(String(20), nullable=False)
    duration_ms = Column(Integer, nullable=False)
    input_tokens = Column(Integer, nullable=False)
    output_tokens = Column(Integer, nullable=False)
    error = Column(String(60))  # the error's type, never its message


class SavedJob(Base):
    """A job a user kept, as it was when they saved it: it outlives both the
    search it came from and the posting."""
    __tablename__ = "saved_jobs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    job_id = Column(String(200), nullable=False)
    job = Column(JSON, nullable=False)
    saved_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    applied_at = Column(DateTime)

    __table_args__ = (UniqueConstraint("user_id", "job_id", name="uq_saved_jobs_job"),)
