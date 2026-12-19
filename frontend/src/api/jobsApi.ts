import axios from "axios";
import { apiClient, apiBaseUrl } from "./client";
import type {
  IterationChanges,
  ChatSearchResponse,
  ChatTurn,
  JobResumeRequest,
  JobSearchRequest,
  ExplanationEvent,
  JobSearchResponse,
  FeedbackReason,
  MatchVerdict,
  PreferenceOffer,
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
    if (response.status === 429) {
      const { detail } = await response.json().catch(() => ({}));
      throw new Error(typeof detail === "string" ? detail : "Too many requests. Wait a minute and try again.");
    }
    if (response.status === 404) throw new Error("This search has expired. Run it again to see explanations.");
    throw new Error("Couldn't load the explanation. Please try again.");
  }
  if (!response.body) throw new Error("No response stream available");

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    // Closed before the last event, as when the server restarts
    if (done) throw new Error("The connection was lost. Please try again.");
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

/** Thumbs up (1), down (-1) or neither (0) on a ranked job, with why for a thumbs down if they say. */
export async function rateMatch(
  sessionId: string,
  jobId: string,
  verdict: MatchVerdict,
  reason?: FeedbackReason,
  detail?: string,
): Promise<{ offer: PreferenceOffer | null; applied: boolean }> {
  const body = { session_id: sessionId, job_id: jobId, verdict, reason, detail };
  return (await apiClient.post("/api/jobs/feedback", body)).data;
}

/** What changed between the last two review rounds, from the search's checkpoint history */
export async function getIterationChanges(sessionId: string): Promise<IterationChanges> {
  const response = await apiClient.get<IterationChanges>(
    `/api/jobs/sessions/${encodeURIComponent(sessionId)}/changes`
  );
  return response.data;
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
  /** The server is restarting: the search continues, so reconnect */
  retry?: boolean;
}

type StreamEvent = StreamProgressEvent | StreamCompleteEvent | StreamErrorEvent;

/** A dropped connection or a restarting server: worth connecting again. */
class RetryableStreamError extends Error {}

// A deploy restarts the server in well under this; the search then continues
// from its last checkpoint, so the page waits for it instead of failing.
const RECONNECT_GIVE_UP_MS = 3 * 60 * 1000;
const RECONNECT_MAX_DELAY_MS = 8000;

async function readJobSearch(
  sessionId: string,
  onProgress: (event: StreamProgressEvent) => void
): Promise<JobSearchResponse> {
  const token = localStorage.getItem("token");
  let response: Response;
  try {
    response = await fetch(
      `${apiBaseUrl}/api/jobs/sessions/${encodeURIComponent(sessionId)}/events`,
      { headers: token ? { Authorization: `Bearer ${token}` } : {} }
    );
  } catch {
    throw new RetryableStreamError("Lost the connection to the server.");
  }

  if (!response.ok) {
    if (response.status === 401) {
      window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
      throw new Error("Your login expired. Please sign in again.");
    }
    if (response.status === 429) throw new Error("Too many requests. Wait a minute and try again.");
    if (response.status >= 502) throw new RetryableStreamError("The server is restarting.");
    throw new Error("Couldn't follow the search. Please try again.");
  }
  if (!response.body) throw new Error("No response stream available");

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    let chunk: ReadableStreamReadResult<Uint8Array>;
    try {
      chunk = await reader.read();
    } catch {
      throw new RetryableStreamError("Lost the connection to the server.");
    }
    if (chunk.done) break;

    buffer += decoder.decode(chunk.value, { stream: true });
    const messages = buffer.split("\n\n");
    buffer = messages.pop() || "";

    for (const message of messages) {
      // Lines starting with ":" are keep-alive comments
      if (!message.startsWith("data: ")) continue;
      const event: StreamEvent = JSON.parse(message.slice(6));

      if (event.type === "progress") onProgress(event);
      else if (event.type === "complete") return event.result;
      else if (event.type === "error") {
        throw event.retry ? new RetryableStreamError(event.message) : new Error(event.message);
      }
    }
  }

  throw new RetryableStreamError("The connection closed before the search finished.");
}

/**
 * Follows a search until it finishes. If the connection drops, or the server
 * restarts (the search then continues from its last checkpoint), it connects
 * again with growing waits rather than failing.
 */
export async function followJobSearch(
  sessionId: string,
  onProgress: (event: StreamProgressEvent) => void
): Promise<JobSearchResponse> {
  const startedAt = Date.now();
  let delay = 1000;
  while (true) {
    try {
      return await readJobSearch(sessionId, onProgress);
    } catch (error) {
      if (!(error instanceof RetryableStreamError) || Date.now() - startedAt > RECONNECT_GIVE_UP_MS) {
        if (error instanceof RetryableStreamError) {
          throw new Error("Lost the connection to the search. Please try again.", { cause: error });
        }
        throw error;
      }
      onProgress({ type: "progress", node: "reconnecting", message: `${error.message} Reconnecting...` });
      await new Promise((resolve) => setTimeout(resolve, delay));
      delay = Math.min(delay * 2, RECONNECT_MAX_DELAY_MS);
    }
  }
}

/** Turns any error from the calls above into a message for the user. */
/** The request was turned away by a limit (for a demo guest: the demo's allowance). */
export function isLimitError(error: unknown): boolean {
  return axios.isAxiosError(error) && error.response?.status === 429;
}

/** The request itself can't be used, so sending it again won't help */
export function isRefused(error: unknown): boolean {
  return axios.isAxiosError(error) && (error.response?.status === 400 || error.response?.status === 422);
}

export function searchErrorMessage(error: unknown, fallback: string): string {
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail;
    if (typeof detail === "string") return detail;
    if (error.response?.status === 429) return "Too many tries in a short time. Wait a while and try again.";
    return fallback;
  }
  if (error instanceof Error && error.message) return error.message;
  return fallback;
}
