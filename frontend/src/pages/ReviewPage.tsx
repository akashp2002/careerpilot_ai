import { useState } from "react";
import { useLocation, useNavigate } from "react-router";
import { useMutation } from "@tanstack/react-query";
import { followJobSearch, resumeJobSearch, searchErrorMessage } from "../api/jobsApi";
import { useSession } from "../context/SessionContext";
import JobCard from "../components/JobCard";
import SearchTrace from "../components/SearchTrace";
import type { JobResumeRequest, JobSearchResponse } from "../api/types";
import { LAST_RESULT_KEY as RESULT_STORAGE_KEY } from "../sessionStorageKeys";
import "./ReviewPage.css";

const REFINE_SUGGESTIONS = ["Only remote roles", "Add Hyderabad", "At least 15 LPA", "Skip senior roles"];

export default function ReviewPage() {
  const location = useLocation();
  const navigate = useNavigate();
  const { sessionId } = useSession();

  const [result, setResultState] = useState<JobSearchResponse | undefined>(() => {
    const fromRouter = (location.state as { result: JobSearchResponse })?.result;
    if (fromRouter) return fromRouter;

    const stored = sessionStorage.getItem(RESULT_STORAGE_KEY);
    return stored ? JSON.parse(stored) : undefined;
  });

  const setResult = (data: JobSearchResponse) => {
    setResultState(data);
    sessionStorage.setItem(RESULT_STORAGE_KEY, JSON.stringify(data));
  };

  const [refineOpen, setRefineOpen] = useState(false);
  const [refineText, setRefineText] = useState("");
  const [assistantReply, setAssistantReply] = useState<string | null>(null);

  const [progressMessage, setProgressMessage] = useState("");

  // Approving or refining resumes the paused search on the server; a
  // refinement can re-run the whole search, so follow its progress. A
  // refinement the server couldn't apply comes back as a question instead.
  const mutation = useMutation({
    mutationFn: async (request: JobResumeRequest): Promise<JobSearchResponse | null> => {
      setProgressMessage(request.approved ? "Saving your decision..." : "Reading your change...");
      const started = await resumeJobSearch(request);
      setAssistantReply(started.reply ?? null);
      if (!started.session_id) return null;
      return followJobSearch(started.session_id, (progress) => setProgressMessage(progress.message));
    },
    onSuccess: (data) => {
      if (!data) return; // a question back; keep the panel open
      setResult(data);
      setRefineOpen(false);
      setRefineText("");
    },
  });

  if (!result) {
    return (
      <div className="review-page">
        <p>No active search. <a href="/">Start a new search</a>.</p>
      </div>
    );
  }

  const isPaused = result.status === "awaiting_review";
  const errorMessage = mutation.isError
    ? searchErrorMessage(mutation.error, "Couldn't update your search. Try again.")
    : null;

  const handleApprove = () => {
    if (!sessionId) {
      alert("Your session expired or wasn't found. Please start a new search.");
      navigate("/");
      return;
    }
    mutation.mutate({ session_id: sessionId, approved: true });
  };

  const handleRefine = (text: string) => {
    if (!sessionId) {
      alert("Your session expired or wasn't found. Please start a new search.");
      navigate("/");
      return;
    }
    const message = text.trim();
    if (!message) return;
    setAssistantReply(null);
    mutation.mutate({ session_id: sessionId, approved: false, message });
  };

  return (
    <div className="review-page">
      <div className="review-topbar">
        <div>
          <p className="eyebrow mono">
            {isPaused ? "REVIEW RESULTS" : "SEARCH COMPLETE"} · ITERATION {result.iteration}
          </p>
          <h1>{result.ranked_jobs.length} matching roles found</h1>
        </div>

        {isPaused && (
          <button
            type="button"
            className="submit-btn submit-btn--secondary refine-toggle"
            onClick={() => setRefineOpen((v) => !v)}
          >
            Refine {refineOpen ? "▴" : "▾"}
          </button>
        )}
      </div>

      {isPaused && refineOpen && (
        <form
          className="refine-panel"
          onSubmit={(e) => {
            e.preventDefault();
            handleRefine(refineText);
          }}
        >
          <label className="refine-label" htmlFor="refine-text">Tell me what to change</label>
          <div className="refine-suggestions">
            {REFINE_SUGGESTIONS.map((s) => (
              <button
                key={s}
                type="button"
                className="refine-suggestion"
                onClick={() => handleRefine(s)}
                disabled={mutation.isPending}
              >
                {s}
              </button>
            ))}
          </div>
          <input
            id="refine-text"
            className="text-input"
            maxLength={600}
            placeholder='e.g. "add Hyderabad and remote", "at least 15 LPA", "no support roles"'
            value={refineText}
            onChange={(e) => setRefineText(e.target.value)}
            disabled={mutation.isPending}
          />
          <button className="submit-btn" type="submit" disabled={mutation.isPending || !refineText.trim()}>
            {mutation.isPending ? "Updating…" : "Update my search"}
          </button>
        </form>
      )}

      {assistantReply && <div className="assistant-reply">{assistantReply}</div>}

      {errorMessage && <div className="error-banner">{errorMessage}</div>}

      {mutation.isPending && (
        <div className="progress-indicator">
          <span className="progress-pulse" />
          <span className="mono">{progressMessage}</span>
        </div>
      )}

      <SearchTrace log={result.search_log ?? []} />

      <div className="job-list">
        {result.ranked_jobs.map((job) => (
          <JobCard key={job.id} job={job} explanation={result.explanations[job.id]} sessionId={sessionId} />
        ))}
      </div>

      <div className="review-footer">
        {isPaused ? (
          <button className="submit-btn submit-btn--large" onClick={handleApprove} disabled={mutation.isPending}>
            Approve these results
          </button>
        ) : (
          <>
            <p className="subtitle">You approved these results. Good luck with your applications!</p>
            <button className="submit-btn submit-btn--large" onClick={() => navigate("/")}>
              Start a new search
            </button>
          </>
        )}
      </div>
    </div>
  );
}