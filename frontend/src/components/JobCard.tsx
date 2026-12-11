import { useState } from "react";
import type { RankedJob } from "../api/types";
import MatchScoreRing from "./MatchScoreRing";
import "./JobCard.css";

function formatAmount(amount: number, currency: string | null): string {
  if (!currency) return Math.round(amount).toLocaleString();
  try {
    return new Intl.NumberFormat(undefined, {
      style: "currency",
      currency,
      maximumFractionDigits: 0,
    }).format(amount);
  } catch {
    return `${currency} ${Math.round(amount).toLocaleString()}`;
  }
}

/** "₹8,00,000 – ₹10,00,000", "Up to $90,000", "From €40,000"; a 0 counts as not given. */
function formatSalaryRange(min: number | null, max: number | null, currency: string | null): string | null {
  const low = min || null;
  const high = max || null;
  if (low && high) return `${formatAmount(low, currency)} – ${formatAmount(high, currency)}`;
  if (high) return `Up to ${formatAmount(high, currency)}`;
  if (low) return `From ${formatAmount(low, currency)}`;
  return null;
}

interface JobCardProps {
  job: RankedJob;
  explanation?: string;
}

/** "3–5 yrs · Full-time": what the posting asks for, when it says. */
function requirementSummary(job: RankedJob): string {
  const parts: string[] = [];
  const min = job.min_experience_years;
  const max = job.max_experience_years;
  if (min === 0 && (max == null || max <= 1)) parts.push("Freshers");
  else if (min != null && max != null && max > min) parts.push(`${min}–${max} yrs`);
  else if (min != null) parts.push(`${min}+ yrs`);
  if (job.employment_type) parts.push(job.employment_type.charAt(0).toUpperCase() + job.employment_type.slice(1));
  return parts.join(" · ");
}

// Where a listing came from, when it's worth saying
const SOURCE_LABELS: Record<string, string> = {
  company: "Company careers page",
  remoteok: "RemoteOK",
};

export default function JobCard({ job, explanation }: JobCardProps) {
  const { score_breakdown } = job;
  const [expanded, setExpanded] = useState(false);
  const salary = formatSalaryRange(job.salary_min, job.salary_max, job.salary_currency);

  return (
    <div className="job-card">
      <div className="job-card-header">
        <div>
          <h3>{job.title}</h3>
          <p className="job-meta">
            {job.company} · {job.location}
            {SOURCE_LABELS[job.source ?? ""] && (
              <span className="job-source">{SOURCE_LABELS[job.source ?? ""]}</span>
            )}
          </p>
          {requirementSummary(job) && <p className="job-meta job-requirements">{requirementSummary(job)}</p>}
        </div>
        <MatchScoreRing score={job.match_score} />
      </div>

      {explanation && (
        <div className="job-explanation-wrap">
          <p className={`job-explanation ${expanded ? "" : "job-explanation--clamped"}`}>
            {explanation}
          </p>
          <button
            type="button"
            className="explanation-toggle"
            onClick={() => setExpanded((v) => !v)}
          >
            {expanded ? "Show less" : "Show more"}
          </button>
        </div>
      )}

      {score_breakdown.seniority_penalty_applied && (
        <div className="job-flag">Seniority level may exceed your current experience</div>
      )}
      {score_breakdown.data_completeness < 50 && (
        <div className="job-flag job-flag--muted">Limited details available in this posting</div>
      )}

      <div className="skills-row">
        {score_breakdown.matched_skills.map((s) => (
          <span key={s} className="skill-tag skill-tag--matched mono">✓ {s}</span>
        ))}
        {score_breakdown.missing_skills.map((s) => (
          <span key={s} className="skill-tag skill-tag--missing mono">{s}</span>
        ))}
      </div>

      <div className="job-card-footer">
        {salary && <span className="salary mono">{salary}</span>}
        <a href={job.redirect_url} target="_blank" rel="noopener noreferrer" className="view-link">
          View posting →
        </a>
      </div>
    </div>
  );
}