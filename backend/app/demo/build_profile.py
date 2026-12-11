"""
Builds the demo guests' profile from the synthetic sample resume.

    python -m app.demo.build_profile

Runs the same parsing and verification as a real upload (one LLM call) and
saves the result to app/data/demo_profile.json, so creating a guest copies
it instead of calling a model. Run it again after changing the parser.
"""

import asyncio
import json
from pathlib import Path

from dotenv import load_dotenv

HERE = Path(__file__).parent
OUT = HERE.parent / "data" / "demo_profile.json"


async def main() -> None:
    load_dotenv(HERE.parent.parent / ".env")
    from app.core.parser import PARSER_VERSION
    from app.core.resume_intake import ResumeFileText, analyze_resume

    resume = ResumeFileText(text=(HERE / "sample_resume.txt").read_text(encoding="utf-8"), source_format="pdf")
    verified = await analyze_resume(resume)
    parsed = verified.parsed
    profile = {
        "basics": parsed.basics.model_dump(),
        "skills": parsed.skills,
        "experience": [e.model_dump() for e in parsed.experience],
        "education": [e.model_dump() for e in parsed.education],
        "projects": [p.model_dump() for p in parsed.projects],
        "raw_text": parsed.raw_text,
        "verification_flags": [f.model_dump() for f in verified.flags],
        "flagged_count": verified.flagged_count,
        "partial_count": verified.partial_count,
        "skill_sources": verified.skill_sources,
        "intake_warnings": verified.warnings,
        "source_format": verified.source_format,
        "text_sha256": resume.fingerprint,
        "parser_version": PARSER_VERSION,
    }
    OUT.write_text(json.dumps(profile, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {OUT}: {len(profile['skills'])} skills, {len(profile['experience'])} roles, "
          f"{len(profile['projects'])} projects, {verified.flagged_count} flagged")


if __name__ == "__main__":
    asyncio.run(main())
