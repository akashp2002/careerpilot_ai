import { apiClient } from "./client";

export type PreferenceKind =
  | "avoid_location"
  | "avoid_company"
  | "avoid_skill"
  | "avoid_industry"
  | "salary_min"
  | "max_experience";

/** Something the user asked to have remembered for every search */
export interface SavedPreference {
  id: number;
  kind: PreferenceKind;
  value: string;
  currency: string | null;
  on: boolean;
  /** The job it came from, if it came from one */
  from_job: { title: string | null; company: string | null } | null;
}

/** A pattern in the ratings, to say yes or no to; it changes nothing by itself */
export interface PreferenceSuggestion {
  kind: PreferenceKind;
  value: string;
  count: number;
}

export interface NewPreference {
  kind: PreferenceKind;
  value: string | number;
  session_id?: string;
  job_id?: string;
  dismissed?: boolean;
}

export async function listPreferences(): Promise<{
  preferences: SavedPreference[];
  suggestions: PreferenceSuggestion[];
}> {
  return (await apiClient.get("/api/preferences")).data;
}

export async function savePreference(preference: NewPreference): Promise<SavedPreference> {
  return (await apiClient.post<SavedPreference>("/api/preferences", preference)).data;
}

export async function changePreference(
  id: number,
  change: { value?: string | number; on?: boolean },
): Promise<SavedPreference> {
  return (await apiClient.patch<SavedPreference>(`/api/preferences/${id}`, change)).data;
}

export async function deletePreference(id: number): Promise<void> {
  await apiClient.delete(`/api/preferences/${id}`);
}
