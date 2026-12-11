import uuid
from datetime import datetime
from sqlalchemy import Column, String, Text, Integer, DateTime, JSON
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy import ForeignKey

from app.core.database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(String, primary_key=True)
    email = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    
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