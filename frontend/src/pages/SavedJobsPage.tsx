import { Link } from "react-router";
import type { SavedJob } from "../api/libraryApi";
import MatchTier from "../components/MatchTier";
import { useSavedJobs } from "../hooks/useSavedJobs";
import { daysSince, formatSalaryRange, postedAgo, shortDate } from "../lib/jobText";
import "./LibraryPages.css";

// The same age limit the search uses
const LIKELY_FILLED_DAYS = 60;

export default function SavedJobsPage() {
  const { saved, isLoading, isError, setApplied, remove, failed, busyId } = useSavedJobs();
  const toApply = saved.filter((s) => !s.applied_at);
  const applied = saved
    .filter((s) => s.applied_at)
    .sort((a, b) => (b.applied_at ?? "").localeCompare(a.applied_at ?? ""));

  const list = (jobs: SavedJob[]) => (
    <ul className="library-list">
      {jobs.map((s) => (
        <SavedJobItem
          key={s.id}
          saved={s}
          busy={busyId === s.id}
          onApplied={(value) => setApplied(s.id, value)}
          onRemove={() => remove(s.id)}
        />
      ))}
    </ul>
  );

  return (
    <div className="library-page">
      <div className="page-header">
        <h1>Saved jobs</h1>
        <p className="subtitle">Jobs you want to come back to, and the ones you've applied for.</p>
      </div>

      {isLoading && <p className="library-empty" role="status">Loading your saved jobs…</p>}
      {isError && (
        <div className="error-banner" role="alert">Couldn't load your saved jobs. Reload the page to try again.</div>
      )}
      {failed && <div className="error-banner" role="alert">{failed}</div>}

      {!isLoading && !isError && saved.length === 0 && (
        <div className="library-empty">
          <p>Nothing saved yet. Press “Save” on any job in your results to keep it here.</p>
          <Link to="/searches" className="btn btn-primary">Go to my searches</Link>
        </div>
      )}

      {toApply.length > 0 && (
        <section aria-labelledby="to-apply">
          <h2 id="to-apply" className="library-heading">To apply · {toApply.length}</h2>
          {list(toApply)}
        </section>
      )}
      {applied.length > 0 && (
        <section aria-labelledby="applied">
          <h2 id="applied" className="library-heading">Applied · {applied.length}</h2>
          {list(applied)}
        </section>
      )}
    </div>
  );
}

interface ItemProps {
  saved: SavedJob;
  busy: boolean;
  onApplied: (applied: boolean) => void;
  onRemove: () => void;
}

function SavedJobItem({ saved, busy, onApplied, onRemove }: ItemProps) {
  const { job } = saved;
  const salary = formatSalaryRange(job.salary_min, job.salary_max, job.salary_currency);
  const age = daysSince(job.posted_at);
  const details = [
    salary ?? "Salary not listed",
    postedAgo(job.posted_at),
    saved.applied_at ? `Applied ${shortDate(saved.applied_at)}` : `Saved ${shortDate(saved.saved_at)}`,
  ];
  return (
    <li className="library-item">
      <div className="library-item-main">
        <h3>
          {job.title} {job.match_tier && <MatchTier tier={job.match_tier} />}
        </h3>
        <p className="library-item-where">{[job.company, job.location].filter(Boolean).join(" · ")}</p>
        <p className="library-item-meta">{details.filter(Boolean).join(" · ")}</p>
        {!saved.applied_at && age != null && age > LIKELY_FILLED_DAYS && (
          <p className="library-item-note">Posted over {LIKELY_FILLED_DAYS} days ago, so it may be filled.</p>
        )}
      </div>
      <div className="library-item-actions">
        <a href={job.redirect_url} target="_blank" rel="noopener noreferrer" className="btn btn-primary btn-sm">
          View posting ↗
        </a>
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          disabled={busy}
          onClick={() => onApplied(!saved.applied_at)}
        >
          {saved.applied_at ? "Undo applied" : "Mark as applied"}
        </button>
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          aria-label={`Remove ${job.title}`}
          disabled={busy}
          onClick={onRemove}
        >
          Remove
        </button>
      </div>
    </li>
  );
}
