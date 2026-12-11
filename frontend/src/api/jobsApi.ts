import axios from "axios";
import { apiClient, apiBaseUrl } from "./client";
import type {
  ChatSearchResponse,
  ChatTurn,
  JobResumeRequest,
  JobSearchRequest,
  ExplanationEvent,
  JobSearchResponse,
  MatchVerdict,
} from "./types";
import { AUTH_EXPIRED_EVENT } from "../sessionStorageKeys";

// Searches run in the background on the server. Starting or refining one
// returns a session id right away; progress and the final result arrive
// over a server-sent event stream for that session.

interface SearchStarted {
  session_id: string;
}

export async function startJobSearch(request: JobSearchRequest): Promise<string> {
  const response = await apiClient.post<SearchStarted>("/api/jobs/search", request);
  return response.data.session_id;
}

/** Starts a search from a request in the user's own words, or gets a question back. */
export async function chatJobSearch(message: string, history: ChatTurn[]): Promise<ChatSearchResponse> {
  const response = await apiClient.post<ChatSearchResponse>("/api/jobs/chat", { message, history });
  return response.data;
}

export interface ResumeStarted {
  /** Missing when a refinement message couldn't be applied; `reply` then asks a question. */
  session_id?: string | null;
  reply?: string | null;
}

export async function resumeJobSearch(request: JobResumeRequest): Promise<ResumeStarted> {
  const response = await apiClient.post<ResumeStarted>("/api/jobs/resume", request);
  return response.data;
}

/**
 * Streams the grounded explanation of one ranked job: verified strengths and
 * gaps arrive as they're written, then a `complete` (or `error`) event.
 */
export async function streamJobExplanation(
  sessionId: string,
  jobId: string,
  onEvent: (event: ExplanationEvent) => void,
  signal?: AbortSignal
): Promise<void> {
  const token = localStorage.getItem("token");
  const response = await fetch(
    `${apiBaseUrl}/api/jobs/sessions/${encodeURIComponent(sessionId)}/jobs/${encodeURIComponent(jobId)}/explanation`,
    { headers: token ? { Authorization: `Bearer ${token}` } : {}, signal }
  );
  if (!response.ok) {
    if (response.status === 401) {
      window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
      throw new Error("Your login expired. Please sign in again.");
    }
    if (response.status === 429) throw new Error("Too many requests. Wait a minute and try again.");
    if (response.status === 404) throw new Error("This search has expired. Run it again to see explanations.");
    throw new Error("Couldn't load the explanation. Please try again.");
  }
  if (!response.body) throw new Error("No response stream available");

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) return;
    buffer += decoder.decode(value, { stream: true });
    const messages = buffer.split("\n\n");
    buffer = messages.pop() || "";
    for (const message of messages) {
      if (!message.startsWith("data: ")) continue;
      const event: ExplanationEvent = JSON.parse(message.slice(6));
      onEvent(event);
      if (event.type === "complete" || event.type === "error") return;
    }
  }
}

/** Thumbs up (1), down (-1) or neither (0) on a ranked job; used to refit the ranking. */
export async function rateMatch(sessionId: string, jobId: string, verdict: MatchVerdict): Promise<void> {
  await apiClient.post("/api/jobs/feedback", { session_id: sessionId, job_id: jobId, verdict });
}

export interface StreamProgressEvent {
  type: "progress";
  node: string;
  message: string;
}

interface StreamCompleteEvent {
  type: "complete";
  result: JobSearchResponse;
}

interface StreamErrorEvent {
  type: "error";
  message: string;
}

type StreamEvent = StreamProgressEvent | StreamCompleteEvent | StreamErrorEvent;

/** Follows a search session until it finishes and returns its result. */
export async function followJobSearch(
  sessionId: string,
  onProgress: (event: StreamProgressEvent) => void
): Promise<JobSearchResponse> {
  const token = localStorage.getItem("token");
  const response = await fetch(
    `${apiBaseUrl}/api/jobs/sessions/${encodeURIComponent(sessionId)}/events`,
    { headers: token ? { Authorization: `Bearer ${token}` } : {} }
  );

  if (!response.ok) {
    if (response.status === 401) {
      window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
      throw new Error("Your login expired. Please sign in again.");
    }
    if (response.status === 429) throw new Error("Too many requests. Wait a minute and try again.");
    throw new Error("Couldn't follow the search. Please try again.");
  }
  if (!response.body) throw new Error("No response stream available");

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    const messages = buffer.split("\n\n");
    buffer = messages.pop() || "";

    for (const message of messages) {
      // Lines starting with ":" are keep-alive comments
      if (!message.startsWith("data: ")) continue;
      const event: StreamEvent = JSON.parse(message.slice(6));

      if (event.type === "progress") onProgress(event);
      else if (event.type === "complete") return event.result;
      else if (event.type === "error") throw new Error(event.message);
    }
  }

  throw new Error("The connection closed before the search finished. Please try again.");
}

/** Turns any error from the calls above into a message for the user. */
export function searchErrorMessage(error: unknown, fallback: string): string {
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail;
    if (typeof detail === "string") return detail;
    if (error.response?.status === 429) return "Too many searches. Wait a minute and try again.";
    return fallback;
  }
  if (error instanceof Error && error.message) return error.message;
  return fallback;
}
