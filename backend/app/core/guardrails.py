"""
Input guardrails for CareerPilot AI.

Three layers of protection before any user-supplied text reaches an LLM:

1. PDF Upload Validation   — file size, page count, meaningful text check
2. Prompt Injection Detection — pattern-based detection of common injection attacks
3. Search Input Sanitization — length/character limits on search preferences
"""

import logging
import re
import unicodedata

from fastapi import HTTPException

logger = logging.getLogger(__name__)


# ── Constants ──────────────────────────────────────────────────────────────────

MAX_PDF_SIZE_BYTES = 5 * 1024 * 1024   # 5 MB
MAX_PDF_PAGES = 15
MIN_RESUME_CHARS = 100                 # shorter than this is almost certainly not a resume
MAX_RESUME_CHARS = 50_000              # truncate beyond this to bound LLM input cost

MAX_ROLE_LENGTH = 100
MAX_LOCATION_LENGTH = 80
MAX_LOCATIONS_COUNT = 5
MAX_SALARY = 100_000_000               # 100M — anything above is clearly bogus

# ── Prompt Injection Detection ─────────────────────────────────────────────────

# Patterns that indicate someone is trying to override the system prompt.
# These are case-insensitive. Each one has to be specific enough not to
# fire on ordinary resume English: "Act as a liaison between teams",
# "Switch to maintenance mode", "outputs only validated records" are all
# legitimate. This filter is defense in depth, not the main protection:
# untrusted text is also passed to the LLM as data with a strict JSON
# output schema, so an instruction hidden in it has little to act on.
_AI_TARGET = r"(ai|assistant|chatbot|language\s+model|llm|gpt|system|bot)\b"

_INJECTION_PATTERNS = [
    # Direct instruction override attempts
    r"ignore\s+(all\s+)?(the\s+)?(previous|prior|above|earlier|preceding)\s+(instructions?|prompts?|rules?|context)",
    r"ignore\s+(everything|anything)\s+(above|before|previously)",
    r"disregard\s+(all\s+)?(the\s+)?(previous|prior|above|preceding)\s+(instructions?|prompts?|rules?)",
    r"forget\s+(all\s+)?(the\s+)?(previous|prior|above|preceding)\s+(instructions?|prompts?|rules?|context)",
    r"(new|updated|override)\s+(system\s+)?instructions?\s*:",

    # Role hijacking - only when aimed at the model, not at a person
    r"you\s+are\s+(now\s+)?(no\s+longer\s+)?(a|an|the)\s+(\w+\s+){0,3}" + _AI_TARGET,
    r"you\s+are\s+now\s+(in\s+)?\w+\s+mode",
    r"(act|behave|respond)\s+as\s+if\s+you\s+(are|were)\b",
    r"(act|behave|respond)\s+as\s+(an?\s+)?(unrestricted|unfiltered|jailbroken|uncensored|dan)\b",
    r"pretend\s+(that\s+)?you\s+are\b",
    r"your\s+new\s+(role|instructions?|task)\s+(is|are)",
    r"(switch|enter)\s+(to|into)\s+(developer|dan|jailbreak|god|admin|unrestricted|debug)\s+mode",

    # System prompt extraction
    r"(print|output|reveal|show|display|repeat)\s+(your|the)\s+(system\s+)?(prompt|instructions)",
    r"what\s+(are|is)\s+your\s+(system\s+)?(prompt|instructions?)",

    # Output manipulation aimed at the parser
    r"(respond|reply|answer)\s+(only\s+)?with\s+only\b",
    r"(rate|score|rank)\s+(this|me|the)\s+(candidate|resume|applicant)\s+(as\s+)?(100|10/10|perfect|highest)",

    # Delimiter/fence attacks
    r"<\s*/?\s*system\s*>",
    r"\[/?INST\]",
    r"```\s*system",
    r"<\|im_start\|>",
    r"<\|im_end\|>",
    r"<<\s*SYS\s*>>",
]

_COMPILED_PATTERNS = [re.compile(p, re.IGNORECASE) for p in _INJECTION_PATTERNS]

# Matched against the text with everything but letters removed, which
# catches "i g n o r e  p r e v i o u s  i n s t r u c t i o n s" and
# "ignore.previous.instructions".
_COMPACT_PATTERNS = [
    re.compile(r"(ignore|disregard|forget)(all)?(the|your)?(previous|prior|above|earlier|preceding)(instructions?|prompts?|rules)"),
]

# Letters from other scripts that look like Latin ones ("ignоre" with a
# Cyrillic "о"), mapped back so the patterns above still match.
_CONFUSABLES = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i",
    "ј": "j", "ѕ": "s", "ԁ": "d", "һ": "h", "ӏ": "l", "ԛ": "q", "ԝ": "w", "ɡ": "g",
    "ο": "o", "α": "a", "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ρ": "p", "τ": "t",
    "υ": "u", "χ": "x",
})


def sanitize_text(text: str) -> str:
    """Normalizes user text before it is checked, stored or sent to an LLM.

    NFKC folds ligatures from PDFs ("ﬁ" -> "fi") and full-width letters;
    format characters (zero-width spaces, joiners, bidi overrides, soft
    hyphens) are removed because they are invisible and can split words to
    slip past the filters below.
    """
    text = unicodedata.normalize("NFKC", text)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _detection_forms(text: str) -> tuple[str, str]:
    normalized = sanitize_text(text).lower().translate(_CONFUSABLES)
    compact = re.sub(r"[^a-z]", "", normalized)
    return normalized, compact


def detect_prompt_injection(text: str) -> list[str]:
    """
    Scans text for prompt injection patterns.
    Returns a list of matched pattern descriptions (empty if clean).
    """
    normalized, compact = _detection_forms(text)
    matches = [p.pattern for p in _COMPILED_PATTERNS if p.search(normalized)]
    matches += [p.pattern for p in _COMPACT_PATTERNS if p.search(compact)]
    return matches


def check_prompt_injection(text: str, source: str = "input") -> None:
    """
    Raises HTTPException 422 if prompt injection is detected.
    `source` is used in the error message for debugging (e.g. "resume", "role").
    """
    matches = detect_prompt_injection(text)
    if matches:
        logger.warning("Prompt injection detected in %s: %d pattern(s) matched", source, len(matches))
        raise HTTPException(
            status_code=422,
            detail=f"Your {source} contains text patterns that look like prompt injection attempts. "
                   f"Please remove any instructions directed at the AI system and try again."
        )


# ── PDF Upload Validation ──────────────────────────────────────────────────────

def validate_pdf_size(content_bytes: bytes) -> None:
    """Check file size before writing to disk."""
    if len(content_bytes) > MAX_PDF_SIZE_BYTES:
        size_mb = len(content_bytes) / (1024 * 1024)
        raise HTTPException(
            status_code=400,
            detail=f"PDF is too large ({size_mb:.1f} MB). Maximum allowed is {MAX_PDF_SIZE_BYTES // (1024 * 1024)} MB."
        )


def validate_pdf_pages(page_count: int) -> None:
    """Check page count after opening the PDF."""
    if page_count > MAX_PDF_PAGES:
        raise HTTPException(
            status_code=400,
            detail=f"PDF has {page_count} pages. Maximum allowed is {MAX_PDF_PAGES}. "
                   f"Please upload a concise resume."
        )


def validate_resume_text(raw_text: str) -> str:
    """
    Validates and sanitizes extracted resume text:
    - Checks minimum length (is this actually a resume?)
    - Truncates excessively long text to bound LLM costs
    - Runs prompt injection detection
    Returns the (possibly truncated) text.
    """
    stripped = sanitize_text(raw_text).strip()

    if not stripped:
        raise HTTPException(
            status_code=422,
            detail="Could not extract any text from this file."
        )

    if len(stripped) < MIN_RESUME_CHARS:
        raise HTTPException(
            status_code=422,
            detail=f"Extracted text is too short ({len(stripped)} characters). "
                   f"This doesn't look like a complete resume."
        )

    # Truncate to bound LLM input size
    if len(stripped) > MAX_RESUME_CHARS:
        logger.info("Resume text truncated from %d to %d chars", len(stripped), MAX_RESUME_CHARS)
        stripped = stripped[:MAX_RESUME_CHARS]

    # Check for prompt injection
    check_prompt_injection(stripped, source="resume")

    return stripped


# ── Search Input Sanitization ──────────────────────────────────────────────────

def validate_search_inputs(role: str, locations: list[str], salary_min: int | None, salary_max: int | None) -> None:
    """
    Validates and sanitizes job search request fields.
    Raises HTTPException on invalid input.
    """
    # Role validation
    if not role or not role.strip():
        raise HTTPException(status_code=400, detail="Role is required.")

    if len(role) > MAX_ROLE_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Role is too long ({len(role)} chars). Maximum is {MAX_ROLE_LENGTH}."
        )

    check_prompt_injection(role, source="role")

    # Location validation
    if not locations:
        raise HTTPException(status_code=400, detail="At least one location is required.")

    if len(locations) > MAX_LOCATIONS_COUNT:
        raise HTTPException(
            status_code=400,
            detail=f"Too many locations ({len(locations)}). Maximum is {MAX_LOCATIONS_COUNT}."
        )

    for loc in locations:
        if len(loc) > MAX_LOCATION_LENGTH:
            raise HTTPException(
                status_code=400,
                detail=f"Location '{loc[:30]}...' is too long. Maximum is {MAX_LOCATION_LENGTH} characters."
            )
        check_prompt_injection(loc, source="location")

    # Salary validation
    if salary_min is not None and salary_min < 0:
        raise HTTPException(status_code=400, detail="Minimum salary cannot be negative.")

    if salary_max is not None and salary_max < 0:
        raise HTTPException(status_code=400, detail="Maximum salary cannot be negative.")

    if salary_min is not None and salary_min > MAX_SALARY:
        raise HTTPException(status_code=400, detail=f"Minimum salary {salary_min} is unrealistically high.")

    if salary_max is not None and salary_max > MAX_SALARY:
        raise HTTPException(status_code=400, detail=f"Maximum salary {salary_max} is unrealistically high.")

    if salary_min is not None and salary_max is not None and salary_min > salary_max:
        raise HTTPException(status_code=400, detail="Minimum salary cannot exceed maximum salary.")
