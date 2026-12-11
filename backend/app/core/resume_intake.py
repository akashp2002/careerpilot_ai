"""The resume upload pipeline, from file bytes to a verified profile.

    detect format -> extract visible text -> hidden-text check
    -> (scanned PDF: transcribe) -> sanitize + guardrails
    -> parse (contact details masked) -> merge + normalize skills
    -> verify every value against the text
"""
import asyncio
import hashlib
import logging
from dataclasses import dataclass, field

from fastapi import HTTPException

from app.core.document_text import detect_format, extract_text, pdf_page_count
from app.core.guardrails import MIN_RESUME_CHARS, detect_prompt_injection, sanitize_text, validate_resume_text
from app.core.llm_client import transcribe_pdf
from app.core.parser import parse_resume_text
from app.core.skills import merge_profile_skills
from app.core.verifier import verify_resume
from app.models.resume import VerifiedResume

logger = logging.getLogger(__name__)

MAX_TRANSCRIBE_PAGES = 4
HIDDEN_TEXT_REPORT_MIN_CHARS = 20


@dataclass
class ResumeFileText:
    text: str
    source_format: str
    warnings: list[str] = field(default_factory=list)

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


async def read_resume_file(contents: bytes) -> ResumeFileText:
    file_format = detect_format(contents)
    extracted = await asyncio.to_thread(extract_text, contents, file_format)
    warnings: list[str] = []

    hidden = sanitize_text(extracted.hidden_text).strip()
    if hidden:
        if detect_prompt_injection(hidden):
            raise HTTPException(
                status_code=422,
                detail="Your resume contains hidden text with instructions aimed at an AI system. "
                       "Please remove it and upload again.",
            )
        if len(hidden) >= HIDDEN_TEXT_REPORT_MIN_CHARS:
            logger.info("Ignored %d characters of hidden resume text", len(hidden))
            warnings.append(
                f"We ignored {len(hidden)} characters of hidden text (white or tiny font). "
                "Text a reader can't see isn't used for matching."
            )

    text = extracted.text
    if file_format == "pdf" and len(sanitize_text(text).strip()) < MIN_RESUME_CHARS:
        text = await _transcribe_scanned_pdf(contents)
        warnings.append(
            "This looks like a scanned PDF, so its text was read with image recognition. "
            "Check your profile for misread details."
        )

    return ResumeFileText(text=validate_resume_text(text), source_format=file_format, warnings=warnings)


async def _transcribe_scanned_pdf(contents: bytes) -> str:
    scanned_error = HTTPException(
        status_code=422,
        detail="This PDF seems to be a scanned image and we couldn't read its text. "
               "Please upload a PDF saved from a document editor, or a Word (.docx) file.",
    )
    if await asyncio.to_thread(pdf_page_count, contents) > MAX_TRANSCRIBE_PAGES:
        raise scanned_error
    try:
        text = await transcribe_pdf(contents)
    except Exception:
        logger.exception("Scanned PDF transcription failed")
        raise scanned_error
    if len(sanitize_text(text).strip()) < MIN_RESUME_CHARS:
        raise scanned_error
    return text


async def analyze_resume(resume: ResumeFileText) -> VerifiedResume:
    """Parse, merge skills and verify. Raises ValueError if parsing fails."""
    parsed = await parse_resume_text(resume.text)
    skills, sources = merge_profile_skills(parsed)
    verified = verify_resume(parsed, skills)

    # Only skills that actually appear in the resume are kept for matching:
    # anything the model added on its own would inflate every match score.
    unverified = {f.value for f in verified.flags if f.field_path.startswith("skills[") and f.status == "unverified"}
    parsed.skills = [s for s in skills if s not in unverified]
    warnings = list(resume.warnings)
    if unverified:
        names = ", ".join(sorted(unverified)[:5]) + ("…" if len(unverified) > 5 else "")
        warnings.append(f"We left out {len(unverified)} skill(s) we couldn't find in your resume text: {names}.")

    verified.skill_sources = {s: sources[s] for s in parsed.skills}
    verified.warnings = warnings
    verified.source_format = resume.source_format
    return verified
