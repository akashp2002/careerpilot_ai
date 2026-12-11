import type { IterationComparison } from "../api/types";
import "./IterationChanges.css";

const FIELD_LABELS: Record<string, string> = {
  role: "Role",
  locations: "Places",
  remote_ok: "Remote jobs",
  prefer_remote: "Remote first",
  salary_min: "Minimum pay",
  seniority: "Level",
  must_have_skills: "Must-have skills",
  exclude: "Skipped roles",
  avoid_industries: "Skipped industries",
};

function formatValue(value: unknown, currency: string): string {
  if (value === null || value === undefined || value === "" || value === 0) return "none";
  if (Array.isArray(value)) return value.length ? value.join(", ") : "none";
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "number") {
    if (currency === "INR" && value >= 100000) return `₹${(value / 100000).toLocaleString()} LPA`;
    return `${currency} ${value.toLocaleString()}`;
  }
  return String(value);
}

interface Props {
  comparison: IterationComparison;
  currency: string;
}

/** What the last refinement or re-rank did, from the search's checkpoint history. */
export default function IterationChanges({ comparison, currency }: Props) {
  const { feedback, preference_changes, added, removed, moved } = comparison;
  const climbers = moved.filter((m) => (m.previous_rank ?? m.rank) > m.rank).slice(0, 3);
  const summary = [
    added.length && `${added.length} new`,
    removed.length && `${removed.length} dropped out`,
    moved.length && `${moved.length} moved`,
  ].filter(Boolean);

  return (
    <section className="iteration-changes" aria-label="What changed since your last review">
      <p className="eyebrow">
        What changed · round {comparison.from_iteration + 1} → {comparison.to_iteration + 1}
      </p>

      {feedback && (
        <p className="iteration-feedback">
          {feedback.message ? <>You asked: “{feedback.message}”</> : <>You re-ranked with {feedback.changed.join(", ")}</>}
        </p>
      )}

      {preference_changes.length > 0 && (
        <ul className="iteration-prefs">
          {preference_changes.map((c) => (
            <li key={c.field}>
              <span className="iteration-field">{FIELD_LABELS[c.field] ?? c.field}</span>{" "}
              <s>{formatValue(c.before, currency)}</s> → <strong>{formatValue(c.after, currency)}</strong>
            </li>
          ))}
        </ul>
      )}

      <p className="iteration-summary">{summary.length ? summary.join(" · ") : "The same jobs, in the same order."}</p>

      {climbers.length > 0 && (
        <ul className="iteration-jobs">
          {climbers.map((m) => (
            <li key={m.id}>
              ↑{(m.previous_rank ?? m.rank) - m.rank} {m.title}
              {m.company && <span className="iteration-company"> · {m.company}</span>}
            </li>
          ))}
        </ul>
      )}

      {removed.length > 0 && (
        <details className="iteration-removed">
          <summary>Jobs no longer shown ({removed.length})</summary>
          <ul className="iteration-jobs">
            {removed.map((m) => (
              <li key={m.id}>
                {m.title}
                {m.company && <span className="iteration-company"> · {m.company}</span>}
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}
