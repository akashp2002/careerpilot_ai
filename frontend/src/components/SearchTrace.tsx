import { useState } from "react";
import type { SearchLogEntry } from "../api/types";
import "./SearchTrace.css";

const PLAN_MODE_LABEL: Record<string, string> = {
  agent: "planned by the agent",
  "single-shot": "planned in one step (the agent was unavailable)",
  rules: "planned by fixed rules (the AI was unavailable)",
  cached: "reused a plan from a recent identical search",
  retry: "the same searches again",
};

const FIELD_LABELS: Record<string, string> = {
  role: "role",
  locations: "locations",
  remote_ok: "remote",
  salary_min: "minimum salary",
  salary_max: "maximum salary",
  seniority: "level",
  must_have_skills: "required skills",
  nice_to_have_skills: "preferred skills",
  exclude: "roles to skip",
  avoid_industries: "industries to skip",
  avoid_locations: "places to skip",
  avoid_companies: "companies to skip",
  avoid_skills: "technologies to avoid",
  max_experience_years: "most years asked for",
};

function list(items: string[]): string {
  return items.join(", ");
}

function PlanStep({ entry }: { entry: Extract<SearchLogEntry, { step: "plan" }> }) {
  return (
    <>
      <p className="trace-title">
        {entry.round === 0 ? "Planned the search" : entry.round === 1 ? "Broadened the search" : "Broadened the search again"}
        <span className="trace-mode"> · {PLAN_MODE_LABEL[entry.mode] ?? entry.mode}</span>
      </p>
      {entry.rationale && <p className="trace-text">{entry.rationale}</p>}
      {(entry.kept ?? 0) > 0 && (
        <p className="trace-text">
          Kept the {entry.kept === 1 ? "job" : `${entry.kept} jobs`} from your last results that still{" "}
          {entry.kept === 1 ? "fits" : "fit"}, so this search only adds to them.
        </p>
      )}
      {entry.probes.length > 0 && (
        <ul className="trace-probes">
          {entry.probes.map((p, i) => (
            <li key={i}>
              Tested “{p.title}” in {p.location}: {p.found} listing{p.found === 1 ? "" : "s"}, {p.right_title} with
              the right title
              {p.company_jobs ? `, plus ${p.company_jobs} on company careers pages` : ""}
              {p.sample_titles.length > 0 && (
                <span className="trace-samples"> (e.g. {p.sample_titles.slice(0, 3).join("; ")})</span>
              )}
            </li>
          ))}
        </ul>
      )}
      <dl className="trace-facts">
        <dt>Titles</dt>
        <dd>{list(entry.terms)}</dd>
        <dt>Where</dt>
        <dd>{list(entry.locations)}</dd>
        {entry.exclude.length > 0 && (
          <>
            <dt>Skipping</dt>
            <dd>{list(entry.exclude)}</dd>
          </>
        )}
        {entry.pages > 1 && (
          <>
            <dt>Depth</dt>
            <dd>{entry.pages} pages per search</dd>
          </>
        )}
      </dl>
    </>
  );
}

const SOURCE_NAMES: Record<string, string> = {
  adzuna: "Adzuna",
  remoteok: "RemoteOK",
  company: "company careers pages",
};

type ReflectEntry = Extract<SearchLogEntry, { step: "reflect" }>;

/** Why the assistant searched again, from the counts it made. */
function whyAgain(entry: ReflectEntry): string {
  const { problem, counts } = entry;
  if (problem === "too_senior" && counts && entry.skip_titles) {
    return `${counts.too_senior} others ask for more experience than you have, so I skipped ${list(entry.skip_titles)} titles`;
  }
  if (problem === "other_language" && counts && entry.add_title) {
    return `${counts.other_language} others use a language you don't list, so I added ${entry.add_title}`;
  }
  if (problem === "board_failed") return "a job board didn't answer, so I asked it again";
  if (problem === "few_jobs") return "few jobs were found, so I searched wider";
  return `fewer than ${entry.needed}, so I searched wider`;
}

function describe(entry: SearchLogEntry) {
  switch (entry.step) {
    case "plan":
      return <PlanStep entry={entry} />;
    case "search": {
      const skipped = entry.off_target + entry.excluded;
      return (
        <p className="trace-title">
          Ran {entry.calls} search{entry.calls === 1 ? "" : "es"}: {entry.fetched} listings
          {skipped > 0 && `, skipped ${skipped} that weren't the role`}
          {(entry.too_old ?? 0) > 0 &&
            `, dropped ${entry.too_old} posted over ${entry.max_age_days ?? 60} days ago`}
          {entry.round > 0 ? `, ${entry.new} new` : ""}
          {entry.new_by_source && Object.keys(entry.new_by_source).length > 0 && (
            <span className="trace-samples">
              {" "}({Object.entries(entry.new_by_source)
                .map(([source, count]) => `${count} from ${SOURCE_NAMES[source] ?? source}`)
                .join(", ")})
            </span>
          )}
          {entry.failed_calls > 0 && (
            <span className="trace-warn"> · {entry.failed_calls} source request{entry.failed_calls === 1 ? "" : "s"} failed</span>
          )}
        </p>
      );
    }
    case "read":
      return (
        <p className="trace-title">
          Read the {entry.read} of {entry.found} jobs that looked closest to your resume
        </p>
      );
    case "reflect": {
      const outcome = {
        enough: "enough to show you",
        broaden: whyAgain(entry),
        limit: "the best available after searching wider twice",
        stalled: "searching wider added no good match, so I stopped",
      }[entry.decision];
      return (
        <p className="trace-title">
          {entry.strong_matches} good or strong match{entry.strong_matches === 1 ? "" : "es"} out of{" "}
          {entry.ranked}: {outcome}
        </p>
      );
    }
    case "feedback":
      return (
        <p className="trace-title">
          You asked{entry.message ? `: “${entry.message}”` : " for changes"}
          {entry.changed.length > 0 && (
            <span className="trace-mode"> · changed {list(entry.changed.map((f) => FIELD_LABELS[f] ?? f))}</span>
          )}
        </p>
      );
  }
}

/** The search log as a timeline: what was planned, searched and decided. */
export default function SearchTrace({ log }: { log: SearchLogEntry[] }) {
  const [open, setOpen] = useState(false);
  if (log.length === 0) return null;

  return (
    <section className="search-trace">
      <button type="button" className="trace-toggle" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
        <span className="eyebrow">How I searched</span>
        <span className="trace-summary">
          {open ? "Hide details ▴" : "Show details ▾"}
        </span>
      </button>
      {open && (
        <ol className="trace-list">
          {log.map((entry, i) => (
            <li key={i} className={`trace-item trace-item--${entry.step}`}>
              {describe(entry)}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
