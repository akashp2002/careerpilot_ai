import { apiClient } from "./client";
import type { MatchVerdict, RankedJob } from "./types";

/** An earlier search, as the list shows it */
export interface PastSearch {
  session_id: string;
  status: "running" | "awaiting_review" | "completed" | "failed";
  updated_at: string;
  role: string | null;
  locations: string[] | null;
  /** Missing until the search has results */
  good: number | null;
  total: number | null;
}

/** What's kept of a job when it's saved */
export type SavedJobDetails = Pick<
  RankedJob,
  | "id"
  | "source"
  | "title"
  | "company"
  | "location"
  | "remote"
  | "redirect_url"
  | "posted_at"
  | "salary_min"
  | "salary_max"
  | "salary_currency"
  | "match_tier"
>;

export interface SavedJob {
  id: number;
  job: SavedJobDetails;
  saved_at: string;
  applied_at: string | null;
}

const searchPath = (sessionId: string) => `/api/searches/${encodeURIComponent(sessionId)}`;

export async function listSearches(): Promise<PastSearch[]> {
  return (await apiClient.get<PastSearch[]>("/api/searches")).data;
}

/** The thumbs up and down given in a search, by job id */
export async function getSearchRatings(sessionId: string): Promise<Record<string, MatchVerdict>> {
  return (await apiClient.get(`${searchPath(sessionId)}/ratings`)).data;
}

export async function deleteSearch(sessionId: string): Promise<void> {
  await apiClient.delete(searchPath(sessionId));
}

export async function listSavedJobs(): Promise<SavedJob[]> {
  return (await apiClient.get<SavedJob[]>("/api/saved-jobs")).data;
}

export async function saveJob(sessionId: string, jobId: string): Promise<SavedJob> {
  return (await apiClient.post<SavedJob>("/api/saved-jobs", { session_id: sessionId, job_id: jobId })).data;
}

export async function setApplied(savedId: number, applied: boolean): Promise<SavedJob> {
  return (await apiClient.patch<SavedJob>(`/api/saved-jobs/${savedId}`, { applied })).data;
}

export async function removeSavedJob(savedId: number): Promise<void> {
  await apiClient.delete(`/api/saved-jobs/${savedId}`);
}
