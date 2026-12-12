import { useState } from "react";
import { rateMatch } from "../api/jobsApi";
import type { MatchTier as Tier, MatchVerdict, RankedJob } from "../api/types";
import MatchExplanation from "./MatchExplanation";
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

/** Rupees in lakhs, how pay is quoted in India: 1,850,000 -> "18.5" */
function lakhs(amount: number): string {
  const value = amount / 100_000;
  return String(value >= 10 ? Math.round(value) : Math.round(value * 10) / 10);
}

/** "₹8–10 LPA", "Up to $90,000", "From €40,000"; a 0 counts as not given. */
function formatSalaryRange(min: number | null, max: number | null, currency: string | null): string | null {
  const low = min || null;
  const high = max || null;
  if (currency === "INR") {
    if (low && high) return lakhs(low) === lakhs(high) ? `₹${lakhs(low)} LPA` : `₹${lakhs(low)}–${lakhs(high)} LPA`;
    if (high) return `Up to ₹${lakhs(high)} LPA`;
    if (low) return `From ₹${lakhs(low)} LPA`;
    return null;
  }
  if (low && high) return `${formatAmount(low, currency)} – ${formatAmount(high, currency)}`;
  if (high) return `Up to ${formatAmount(high, currency)}`;
  if (low) return `From ${formatAmount(low, currency)}`;
  return null;
}

interface JobCardProps {
  job: RankedJob;
  /** The search the job came from; thumbs feedback needs it */
  sessionId?: string | null;
  /** Since the last review round: "new", or how many places it moved (+ up) */
  change?: "new" | number;
  /** Its place in the ranking, from 1 */
  rank?: number;
  /** Told the vote that was saved (and the one it replaced) */
  onVote?: (jobId: string, verdict: MatchVerdict, previous: MatchVerdict) => void;
}

/** The vote this job was last ranked with, so it shows after a reload */
function savedVerdict(job: RankedJob): MatchVerdict {
  const reason = job.score_breakdown.your_feedback?.reason;
  if (reason === "You liked this job") return 1;
  if (reason === "You passed on this job") return -1;
  return 0;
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

export default function JobCard({ job, sessionId, change, rank, onVote }: JobCardProps) {
  const { score_breakdown } = job;
  const [verdict, setVerdict] = useState<MatchVerdict>(() => savedVerdict(job));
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
      onVote?.(job.id, value, previous);
    } catch {
      setVerdict(previous);
      setFeedbackError(true);
    }
  }

  return (
    <article className={`job-card job-card--${tierOf(job)}`}>
      {rank != null && (
        <span className="job-rank" aria-label={`Rank ${rank}`}>
          {String(rank).padStart(2, "0")}
        </span>
      )}
      <div className="job-body">
      <div className="job-card-header">
        <div className="job-card-heading">
          <h3>
            {job.title}
            {change === "new" && <span className="job-change job-change--new">New</span>}
            {typeof change === "number" && change !== 0 && (
              <span className={`job-change ${change > 0 ? "job-change--up" : ""}`}>
                {change > 0 ? `↑ ${change}` : `↓ ${-change}`}
              </span>
            )}
          </h3>
          <p className="job-meta">
            <span className="job-company">{job.company}</span>
            <span className="job-dot">·</span>
            {job.location}
            {SOURCE_LABELS[job.source ?? ""] && (
              <span className="job-source">{SOURCE_LABELS[job.source ?? ""]}</span>
            )}
          </p>
          {requirements && <p className="job-meta job-requirements">{requirements}</p>}
        </div>
        <MatchTier tier={tierOf(job)} />
      </div>

      {(score_breakdown.your_feedback ||
        score_breakdown.seniority_penalty_applied ||
        score_breakdown.data_completeness < 50) && (
        <div className="job-flags">
          {score_breakdown.your_feedback && (
            <span
              className={`job-flag ${score_breakdown.your_feedback.change < 0 ? "job-flag--muted" : "job-flag--feedback"}`}
            >
              {score_breakdown.your_feedback.change > 0 ? "↑" : "↓"} {score_breakdown.your_feedback.reason}
            </span>
          )}
          {score_breakdown.seniority_penalty_applied && (
            <span className="job-flag">Seniority level may exceed your current experience</span>
          )}
          {score_breakdown.data_completeness < 50 && (
            <span className="job-flag job-flag--muted">Limited details in this posting</span>
          )}
        </div>
      )}

      {(score_breakdown.matched_skills.length > 0 || score_breakdown.missing_skills.length > 0) && (
        <div className="skills-row">
          {score_breakdown.matched_skills.map((s) => (
            <span key={s} className="skill-tag skill-tag--matched">✓ {s}</span>
          ))}
          {score_breakdown.missing_skills.map((s) => (
            <span key={s} className="skill-tag skill-tag--missing" title="Asked for, not found in your resume">
              {s}
            </span>
          ))}
        </div>
      )}

      {sessionId && <MatchExplanation sessionId={sessionId} jobId={job.id} />}

      <div className="job-card-footer">
        {salary ? <span className="salary">{salary}</span> : <span className="salary salary--none">Salary not listed</span>}
        <div className="job-card-actions">
          {sessionId && (
            <span className="match-feedback" role="group" aria-label="Is this a good match?">
              {feedbackError && <span className="feedback-error">Couldn't save that</span>}
              <button
                type="button"
                className={`feedback-btn ${verdict === 1 ? "feedback-btn--on feedback-btn--up" : ""}`}
                aria-pressed={verdict === 1}
                aria-label="Good match"
                title="Good match: rank jobs like this higher"
                onClick={() => vote(1)}
              >
                <ThumbIcon />
                <span className="feedback-label">Good fit</span>
              </button>
              <button
                type="button"
                className={`feedback-btn ${verdict === -1 ? "feedback-btn--on feedback-btn--down" : ""}`}
                aria-pressed={verdict === -1}
                aria-label="Not a good match"
                title="Not for me: rank jobs like this lower"
                onClick={() => vote(-1)}
              >
                <ThumbIcon down />
                <span className="feedback-label">Not for me</span>
              </button>
            </span>
          )}
          <a href={job.redirect_url} target="_blank" rel="noopener noreferrer" className="btn btn-secondary btn-sm view-link">
            View posting ↗
          </a>
        </div>
      </div>
      </div>
    </article>
  );
}

function ThumbIcon({ down = false }: { down?: boolean }) {
  return (
    <svg
      width="16"
      height="16"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      style={down ? { transform: "rotate(180deg)" } : undefined}
    >
      <path d="M7 10v12" />
      <path d="M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z" />
    </svg>
  );
}
