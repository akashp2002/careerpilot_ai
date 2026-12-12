import { useState } from "react";
import type { ProfileCheck } from "../api/profileApi";
import "./ProfileCheckCard.css";

const COLLAPSED_COUNT = 4;

interface ProfileCheckCardProps {
  check: ProfileCheck;
  warnings: string[];
}

/**
 * Shows how much of the AI-extracted profile could be traced back to the
 * resume text: details that couldn't be found may have been misread or
 * invented, and hidden or scanned text is called out.
 */
export default function ProfileCheckCard({ check, warnings }: ProfileCheckCardProps) {
  const [expanded, setExpanded] = useState(false);
  const { issues, flagged_count, partial_count, checked_count } = check;
  const shown = expanded ? issues : issues.slice(0, COLLAPSED_COUNT);
  const allFound = flagged_count === 0 && partial_count === 0;

  if (checked_count === 0 && warnings.length === 0) return null;

  return (
    <section className={`profile-check ${allFound ? "profile-check--ok" : ""}`} aria-label="Profile check">
      <span className="eyebrow">{allFound ? "✓ Checked against your resume" : "Profile check"}</span>
      <p className="profile-check-summary">
        {allFound
          ? `All ${checked_count} details the AI read from your resume, like skills, job titles and dates, were found in its text.`
          : summaryText(flagged_count, partial_count)}
      </p>

      {warnings.length > 0 && (
        <ul className="profile-check-warnings">
          {warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      )}

      {issues.length > 0 && (
        <>
          <ul className="profile-check-issues">
            {shown.map((issue, i) => (
              <li key={`${issue.label}-${i}`} className="profile-check-issue">
                <div className="profile-check-issue-head">
                  <span className="profile-check-label">{issue.label}</span>
                  <span className={`status-badge status-badge--${issue.status}`}>
                    {issue.status === "unverified" ? "Not found" : "Partly found"}
                  </span>
                </div>
                <p className="profile-check-value">“{issue.value}”</p>
                {issue.evidence && (
                  <p className="profile-check-evidence">Closest text in your resume: {issue.evidence}</p>
                )}
              </li>
            ))}
          </ul>
          {issues.length > COLLAPSED_COUNT && (
            <button className="profile-check-toggle" onClick={() => setExpanded((v) => !v)}>
              {expanded ? "Show fewer" : `Show all ${issues.length}`}
            </button>
          )}
          <p className="profile-check-hint">
            Skills that weren't found aren't used for matching. If something here is wrong, fix it in your
            resume and upload it again.
          </p>
        </>
      )}
    </section>
  );
}

function summaryText(flagged: number, partial: number): string {
  const parts = [];
  if (flagged) parts.push(`${flagged} detail${flagged === 1 ? "" : "s"} couldn't be found in your resume`);
  if (partial) parts.push(`${partial} ${partial === 1 ? "was" : "were"} only partly found`);
  return `${parts.join(" and ")}. The AI may have misread ${flagged + partial === 1 ? "it" : "them"}.`;
}
