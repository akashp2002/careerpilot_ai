"""
Years of experience from a parsed resume.

Resume dates come back from the LLM as free text ("Jan 2022", "2021-06",
"06/2021", "2020", "Present"...). Each job becomes a month interval;
overlapping intervals are merged so two jobs held at the same time aren't
counted twice.
"""

import re
from datetime import date

# Credit for a job whose dates can't be read. Undated entries are usually
# short (internships, student roles), so count less than a full year.
UNDATED_ENTRY_YEARS = 0.5

# Whole words only: "unknown" must not read as "now".
_PRESENT_RE = re.compile(r"\b(present|current(ly)?|now|today|ongoing|till date|to date)\b")

_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def _month_index(year: int, month: int) -> int:
    return year * 12 + (month - 1)


def parse_resume_date(text: str | None, *, is_end: bool, today: date) -> int | None:
    """Parses a resume date into a month index (year * 12 + month - 1).

    Year-only dates are taken as the start of the year for a start date and
    the end of the year for an end date. Returns None if unreadable.
    """
    if not text:
        return None
    value = text.strip().lower()
    if not value:
        return None

    if _PRESENT_RE.search(value) and not re.search(r"\d{4}", value):
        return _month_index(today.year, today.month)

    # "2021-06", "2021/6", "2021.06"
    match = re.search(r"\b((?:19|20)\d{2})[-/.](\d{1,2})\b", value)
    if match and 1 <= int(match.group(2)) <= 12:
        return _month_index(int(match.group(1)), int(match.group(2)))

    # "06/2021", "6-2021", "06.2021"
    match = re.search(r"\b(\d{1,2})[-/.]((?:19|20)\d{2})\b", value)
    if match and 1 <= int(match.group(1)) <= 12:
        return _month_index(int(match.group(2)), int(match.group(1)))

    # "Jan 2022", "January, 2022", "Jan-2022", "Sept 2021", "Jan'22"
    match = re.search(r"\b([a-z]{3,9})\b[\s,.\-']*((?:19|20)?\d{2})\b", value)
    if match and match.group(1)[:3] in _MONTHS:
        year = int(match.group(2))
        if year < 100:
            year += 2000
        return _month_index(year, _MONTHS[match.group(1)[:3]])

    # "2022"
    match = re.search(r"\b((?:19|20)\d{2})\b", value)
    if match:
        return _month_index(int(match.group(1)), 12 if is_end else 1)

    return None


def estimate_experience_years(
    experience: list[dict],
    projects: list[dict] | None = None,
    today: date | None = None,
) -> float:
    """Total years of work experience, from the jobs' dates.

    - Overlapping jobs are merged, so concurrent roles count once.
    - A job with a start date but no end date is treated as ongoing.
    - Jobs whose dates can't be read count UNDATED_ENTRY_YEARS each.
    - With no work experience at all, substantial projects give capped
      partial credit, so a fresher isn't scored as zero.
    """
    today = today or date.today()
    now = _month_index(today.year, today.month)

    if not experience:
        return min(len(projects or []) * 0.5, 2.0)

    intervals: list[tuple[int, int]] = []
    undated = 0
    for entry in experience:
        start = parse_resume_date(entry.get("start_date"), is_end=False, today=today)
        if start is None:
            undated += 1
            continue
        end = parse_resume_date(entry.get("end_date"), is_end=True, today=today)
        if end is None:
            end = now
        start, end = min(start, now), min(end, now)  # ignore future dates
        if end < start:
            start, end = end, start
        intervals.append((start, end + 1))  # inclusive of the end month

    months = 0
    for start, end in _merge(intervals):
        months += end - start

    return round(months / 12 + undated * UNDATED_ENTRY_YEARS, 2)


def _merge(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged
