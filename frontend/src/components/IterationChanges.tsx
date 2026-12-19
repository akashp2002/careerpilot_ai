import type { IterationComparison, PayCheck } from "../api/types";
import "./IterationChanges.css";

const FIELD_LABELS: Record<string, string> = {
  role: "Role",
  locations: "Places",
  remote_ok: "Remote jobs",
  prefer_remote: "Remote first",
  salary_min: "Minimum pay",
  seniority: "Level",
  must_have_skills: "Must-have skills",
  nice_to_have_skills: "Preferred skills",
  exclude: "Skipped roles",
  avoid_industries: "Skipped industries",
  avoid_locations: "Skipped places",
  avoid_companies: "Skipped companies",
  avoid_skills: "Technologies to avoid",
  max_experience_years: "Most years asked for",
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

/** Years are the one number that isn't pay, and there 0 is a limit */
function formatField(field: string, value: unknown, currency: string): string {
  return field === "max_experience_years" && typeof value === "number" ? String(value) : formatValue(value, currency);
}

/** What a minimum pay did, since it often removes nothing: most postings don't list pay */
function payNote(pay: PayCheck, currency: string): string {
  const minimum = formatValue(pay.minimum, currency);
  const jobs = (n: number) => `${n} job${n === 1 ? "" : "s"}`;
  if (pay.below_minimum === 0 && pay.meeting_minimum === 0) return "None of these jobs list pay, so none could be removed.";
  const parts = [
    pay.below_minimum
      ? `Removed ${jobs(pay.below_minimum)} whose pay tops out below ${minimum}.`
      : pay.meeting_minimum === 1
        ? `The 1 job that lists pay goes up to ${minimum} or more, so none were removed.`
        : `All ${pay.meeting_minimum} jobs that list pay go up to ${minimum} or more, so none were removed.`,
  ];
  if (pay.not_listing_pay) {
    parts.push(`${jobs(pay.not_listing_pay)} ${pay.not_listing_pay === 1 ? "doesn't" : "don't"} list pay, so ${pay.not_listing_pay === 1 ? "it stays" : "they stay"}.`);
  }
  if (pay.other_currency) parts.push(`${jobs(pay.other_currency)} paid in another currency stay too.`);
  return parts.join(" ");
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
      <p className="eyebrow">What your last change did</p>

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
              <s>{formatField(c.field, c.before, currency)}</s> → <strong>{formatField(c.field, c.after, currency)}</strong>
            </li>
          ))}
        </ul>
      )}

      {comparison.pay && <p className="iteration-pay">{payNote(comparison.pay, currency)}</p>}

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
