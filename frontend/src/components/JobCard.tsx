import { useState } from "react";
import { rateMatch } from "../api/jobsApi";
import type { CheckState, MatchTier as Tier, MatchVerdict, RankedJob } from "../api/types";
import type { Skip } from "../lib/preferences";
import WhyNot from "./WhyNot";
import MatchExplanation from "./MatchExplanation";
import MatchTier from "./MatchTier";
import { formatSalaryRange, postedAgo } from "../lib/jobText";
import "./JobCard.css";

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
  /** Use a setting chosen on the card in this search; missing once it's approved */
  onSkip?: (skip: Skip) => void;
  saved?: boolean;
  /** Saves the job, or takes it off the saved list */
  onToggleSave?: (jobId: string) => Promise<unknown>;
}

/** "You passed on this job: pay too low", as the job was last ranked */
const ratedAs = (job: RankedJob) => job.score_breakdown.your_feedback?.reason ?? "";

/** The vote given before: as saved, or as the job was last ranked with */
function savedVerdict(job: RankedJob): MatchVerdict {
  if (job.your_vote !== undefined) return job.your_vote; // 0: taken back since
  const reason = ratedAs(job);
  if (reason === "You liked this job") return 1;
  // It may go on to say why: "You passed on this job: pay too low"
  if (reason.startsWith("You passed on this job") || reason.startsWith("You already applied")) return -1;
  return 0;
}

/** Older saved results have only a score: the same cut-offs the ranker uses for display */
function tierOf(job: RankedJob): Tier {
  if (job.match_tier) return job.match_tier;
  const score = job.match_score;
  return score >= 80 ? "strong" : score >= 60 ? "good" : score >= 40 ? "stretch" : "weak";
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

const CHECK_LABELS: Record<CheckState, string> = {
  met: "✓",
  unknown: "can't tell",
  missing: "not mentioned",
};

/** What the user asked for, against this posting: "Python ✓", "FastAPI: not mentioned" */
function YouAskedFor({ job }: { job: RankedJob }) {
  const checks = [...(job.must_haves ?? []), ...(job.nice_to_haves ?? []).filter((c) => c.state === "met")];
  const payUnknown = job.pay_state === "unknown";
  if (checks.length === 0 && !payUnknown) return null;
  return (
    <p className="asked-for">
      <span className="asked-for-label">You asked for</span>
      {checks.map(({ name, state }) => (
        <span key={name} className={`asked-for-item asked-for-item--${state}`}>
          {state === "met" ? `${name} ${CHECK_LABELS.met}` : `${name}: ${CHECK_LABELS[state]}`}
        </span>
      ))}
      {payUnknown && <span className="asked-for-item asked-for-item--unknown">Your minimum pay: can't tell</span>}
    </p>
  );
}

// Where a listing came from, when it's worth saying
const SOURCE_LABELS: Record<string, string> = {
  company: "Company careers page",
  remoteok: "RemoteOK",
};

export default function JobCard({ job, sessionId, change, rank, onVote, onSkip, saved = false, onToggleSave }: JobCardProps) {
  const { score_breakdown } = job;
  const [verdict, setVerdict] = useState<MatchVerdict>(() => savedVerdict(job));
  const [askWhy, setAskWhy] = useState(false);
  const saidWhy = ratedAs(job).startsWith("You passed on this job:") || ratedAs(job).startsWith("You already applied");
  const [feedbackError, setFeedbackError] = useState(false);
  const [saving, setSaving] = useState(false);
  const salary = formatSalaryRange(job.salary_min, job.salary_max, job.salary_currency);
  const requirements = [requirementSummary(job), postedAgo(job.posted_at)].filter(Boolean).join(" · ");

  async function vote(next: MatchVerdict) {
    if (!sessionId) return;
    const value: MatchVerdict = verdict === next ? 0 : next; // pressing it again takes the vote back
    const previous = verdict;
    setVerdict(value);
    setAskWhy(false);
    setFeedbackError(false);
    try {
      await rateMatch(sessionId, job.id, value);
      onVote?.(job.id, value, previous);
      setAskWhy(value === -1);
    } catch {
      setVerdict(previous);
      setFeedbackError(true);
    }
  }

  async function toggleSave() {
    if (!onToggleSave) return;
    setSaving(true);
    setFeedbackError(false);
    try {
      await onToggleSave(job.id);
    } catch {
      setFeedbackError(true);
    } finally {
      setSaving(false);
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
        score_breakdown.avoided_skill ||
        score_breakdown.data_completeness < 50) && (
        <div className="job-flags">
          {score_breakdown.your_feedback && (
            <span
              className={`job-flag ${score_breakdown.your_feedback.change < 0 ? "job-flag--muted" : "job-flag--feedback"}`}
            >
              {score_breakdown.your_feedback.change > 0 ? "↑" : "↓"} {score_breakdown.your_feedback.reason}
            </span>
          )}
          {score_breakdown.avoided_skill && (
            <span className="job-flag job-flag--muted">↓ Needs {score_breakdown.avoided_skill}, which you'd rather avoid</span>
          )}
          {score_breakdown.seniority_penalty_applied && (
            <span className="job-flag">Seniority level may exceed your current experience</span>
          )}
          {score_breakdown.data_completeness < 50 && (
            <span className="job-flag job-flag--muted">Limited details in this posting</span>
          )}
        </div>
      )}

      <YouAskedFor job={job} />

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
              {verdict === -1 && !askWhy && !saidWhy && (
                <button type="button" className="say-why" onClick={() => setAskWhy(true)}>Say why</button>
              )}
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
                title="Not for me: move this job to the bottom"
                onClick={() => vote(-1)}
              >
                <ThumbIcon down />
                <span className="feedback-label">Not for me</span>
              </button>
            </span>
          )}
          {onToggleSave && (
            <button
              type="button"
              className={`feedback-btn ${saved ? "feedback-btn--saved" : ""}`}
              aria-pressed={saved}
              disabled={saving}
              title={saved ? "Take it off your saved jobs" : "Keep it in your saved jobs"}
              onClick={toggleSave}
            >
              {saved ? "✓ Saved" : "Save"}
            </button>
          )}
          <a href={job.redirect_url} target="_blank" rel="noopener noreferrer" className="btn btn-secondary btn-sm view-link">
            View posting ↗
          </a>
        </div>
      </div>

      {sessionId && askWhy && (
        <WhyNot sessionId={sessionId} jobId={job.id} onReason={() => onVote?.(job.id, -1, -1)} onSkip={onSkip} />
      )}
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
