import { useState } from "react";
import { rateMatch } from "../api/jobsApi";
import type { MatchTier as Tier, MatchVerdict, RankedJob } from "../api/types";
import MatchTier from "./MatchTier";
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
  /** The search the job came from; thumbs feedback needs it */
  sessionId?: string | null;
}

/** Older saved results have only a score: the same cut-offs the ranker uses for display */
function tierOf(job: RankedJob): Tier {
  if (job.match_tier) return job.match_tier;
  const score = job.match_score;
  return score >= 80 ? "strong" : score >= 60 ? "good" : score >= 40 ? "stretch" : "weak";
}

/** "Posted 3 days ago", when the source gave a date */
function postedAgo(postedAt?: string | null): string | null {
  if (!postedAt) return null;
  const time = Date.parse(postedAt);
  if (Number.isNaN(time)) return null;
  const days = Math.floor((Date.now() - time) / 86_400_000);
  if (days < 1) return "Posted today";
  if (days === 1) return "Posted yesterday";
  if (days < 30) return `Posted ${days} days ago`;
  if (days < 365) {
    const months = Math.floor(days / 30);
    return `Posted ${months} month${months === 1 ? "" : "s"} ago`;
  }
  const years = Math.floor(days / 365);
  return `Posted over ${years} year${years === 1 ? "" : "s"} ago`;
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

export default function JobCard({ job, explanation, sessionId }: JobCardProps) {
  const { score_breakdown } = job;
  const [expanded, setExpanded] = useState(false);
  const [verdict, setVerdict] = useState<MatchVerdict>(0);
  const [feedbackError, setFeedbackError] = useState(false);
  const salary = formatSalaryRange(job.salary_min, job.salary_max, job.salary_currency);
  const requirements = [requirementSummary(job), postedAgo(job.posted_at)].filter(Boolean).join(" · ");

  async function vote(next: MatchVerdict) {
    if (!sessionId) return;
    const value: MatchVerdict = verdict === next ? 0 : next; // pressing it again takes the vote back
    const previous = verdict;
    setVerdict(value);
    setFeedbackError(false);
    try {
      await rateMatch(sessionId, job.id, value);
    } catch {
      setVerdict(previous);
      setFeedbackError(true);
    }
  }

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
          {requirements && <p className="job-meta job-requirements">{requirements}</p>}
        </div>
        <MatchTier tier={tierOf(job)} />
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
        {sessionId && (
          <span className="match-feedback" role="group" aria-label="Is this a good match?">
            <button
              type="button"
              className={`feedback-btn ${verdict === 1 ? "feedback-btn--on" : ""}`}
              aria-pressed={verdict === 1}
              aria-label="Good match"
              title="Good match"
              onClick={() => vote(1)}
            >
              👍
            </button>
            <button
              type="button"
              className={`feedback-btn ${verdict === -1 ? "feedback-btn--on" : ""}`}
              aria-pressed={verdict === -1}
              aria-label="Not a good match"
              title="Not a good match"
              onClick={() => vote(-1)}
            >
              👎
            </button>
            {feedbackError && <span className="feedback-error">Couldn't save that</span>}
          </span>
        )}
        <a href={job.redirect_url} target="_blank" rel="noopener noreferrer" className="view-link">
          View posting →
        </a>
      </div>
    </div>
  );
}