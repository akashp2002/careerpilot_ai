"""Keeps contact details out of what is sent to third-party LLMs.

The parser doesn't need a candidate's email address or phone number to
understand their resume, so both are swapped for placeholders before the
text goes to Groq or Gemini and put back into the parsed result afterwards.
They are found here with regular expressions, which is also more reliable
than asking the model to copy them.
"""
import re
from typing import Any

EMAIL_RE = re.compile(r"(?<![\w.+-])[\w.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?![\w-])")
# A run of digits with the separators phone numbers use; validated by
# digit count below so years ("2019 - 2021") and figures don't qualify.
PHONE_CANDIDATE_RE = re.compile(r"(?<![\w+])(\+?\(?\d[\d\s().-]{7,}\d)(?![\w])")
MIN_PHONE_DIGITS = 10
MAX_PHONE_DIGITS = 15


def _looks_like_phone(candidate: str) -> bool:
    digits = re.sub(r"\D", "", candidate)
    if not MIN_PHONE_DIGITS <= len(digits) <= MAX_PHONE_DIGITS:
        return False
    # Two years side by side ("2019 2021 2023") are not a phone number.
    groups = re.findall(r"\d+", candidate)
    if groups and all(len(g) == 4 and g[:2] in ("19", "20") for g in groups):
        return False
    return True


def mask_contact_details(text: str) -> tuple[str, dict[str, str]]:
    """(text with placeholders, placeholder -> original value)."""
    mapping: dict[str, str] = {}
    by_value: dict[str, str] = {}

    def placeholder(kind: str, value: str) -> str:
        if value not in by_value:
            token = f"[{kind}_{sum(1 for k in mapping if k.startswith(f'[{kind}_')) + 1}]"
            by_value[value] = token
            mapping[token] = value
        return by_value[value]

    text = EMAIL_RE.sub(lambda m: placeholder("EMAIL", m.group(0)), text)

    def phone(match: re.Match) -> str:
        value = match.group(1).strip()
        return placeholder("PHONE", value) if _looks_like_phone(value) else match.group(0)

    text = PHONE_CANDIDATE_RE.sub(phone, text)
    return text, mapping


def restore_contact_details(value: Any, mapping: dict[str, str]) -> Any:
    """Puts the original values back wherever a placeholder appears."""
    if not mapping:
        return value
    if isinstance(value, str):
        for token, original in mapping.items():
            value = value.replace(token, original)
        return value
    if isinstance(value, list):
        return [restore_contact_details(v, mapping) for v in value]
    if isinstance(value, dict):
        return {k: restore_contact_details(v, mapping) for k, v in value.items()}
    return value


def first_of(kind: str, mapping: dict[str, str]) -> str | None:
    return mapping.get(f"[{kind}_1]")
