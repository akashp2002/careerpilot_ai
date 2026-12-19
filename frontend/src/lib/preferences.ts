import type { PreferenceKind } from "../api/preferencesApi";

/** A preference chosen for the search on screen */
export interface Skip {
  kind: PreferenceKind;
  value: string | number;
}

type Settings = Record<string, unknown>;

// Where each kind lives among a search's settings
const LIST_FIELDS = {
  avoid_location: "avoid_locations",
  avoid_company: "avoid_companies",
  avoid_skill: "avoid_skills",
  avoid_industry: "avoid_industries",
} as const;

const isListKind = (kind: PreferenceKind): kind is keyof typeof LIST_FIELDS => kind in LIST_FIELDS;
const listIn = (settings: Settings, field: string) => (settings[field] as string[] | undefined) ?? [];

/** Pay in India is quoted in lakhs a year */
export const inLakhs = (currency: string | null | undefined) => currency === "INR";

function pay(amount: number, currency: string | null | undefined): string {
  return inLakhs(currency) ? `₹${amount / 100_000} LPA` : `${currency ?? ""} ${amount.toLocaleString()}`.trim();
}

/** "Skip jobs in Hyderabad": what a preference does, in words */
export function describe(kind: PreferenceKind, value: string | number, currency?: string | null): string {
  switch (kind) {
    case "avoid_location":
      return `Skip jobs in ${value}`;
    case "avoid_company":
      return `Skip jobs at ${value}`;
    case "avoid_skill":
      return `Rank jobs that need ${value} lower`;
    case "avoid_industry":
      return `Skip ${value} companies`;
    case "salary_min":
      return `Skip jobs that pay under ${pay(Number(value), currency)}`;
    case "max_experience":
      return `Skip jobs that ask for more than ${value} ${Number(value) === 1 ? "year" : "years"}`;
  }
}

/** The change to a search's settings that adds these */
export function settingsWith(skips: Skip[], settings: Settings): Settings {
  const changes: Settings = {};
  for (const { kind, value } of skips) {
    if (isListKind(kind)) {
      const field = LIST_FIELDS[kind];
      const current = listIn(changes, field).length ? listIn(changes, field) : listIn(settings, field);
      changes[field] = [...current.filter((v) => v !== value), String(value)];
    } else {
      changes[kind === "salary_min" ? "salary_min" : "max_experience_years"] = Number(value);
    }
  }
  return changes;
}

/** The change that takes one away again */
export function settingsWithout({ kind, value }: Skip, settings: Settings): Settings {
  if (isListKind(kind)) {
    const field = LIST_FIELDS[kind];
    return { [field]: listIn(settings, field).filter((v) => v !== value) };
  }
  return kind === "salary_min" ? { salary_min: 0 } : { max_experience_years: -1 }; // how the server takes "no limit"
}

/** What a search skips, and which of it comes from the saved preferences */
export function skippedIn(settings: Settings): (Skip & { saved: boolean })[] {
  const remembered = (settings.remembered as { kind: string; value: string }[] | undefined) ?? [];
  const isSaved = (kind: PreferenceKind, value: string | number) =>
    remembered.some((r) => r.kind === kind && r.value.toLowerCase() === String(value).toLowerCase());
  const skips: (Skip & { saved: boolean })[] = [];
  for (const kind of Object.keys(LIST_FIELDS) as (keyof typeof LIST_FIELDS)[]) {
    for (const value of listIn(settings, LIST_FIELDS[kind])) skips.push({ kind, value, saved: isSaved(kind, value) });
  }
  const years = settings.max_experience_years as number | null | undefined;
  if (years != null) skips.push({ kind: "max_experience", value: years, saved: isSaved("max_experience", years) });
  // A minimum typed for this search is shown with the search itself
  const minimum = settings.salary_min as number | null | undefined;
  if (minimum && isSaved("salary_min", minimum)) skips.push({ kind: "salary_min", value: minimum, saved: true });
  return skips;
}
