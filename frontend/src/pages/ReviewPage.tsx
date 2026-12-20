import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { followJobSearch, getIterationChanges, isLimitError, isRefused, resumeJobSearch, searchErrorMessage } from "../api/jobsApi";
import { useSession } from "../context/SessionContext";
import { useAuth } from "../context/AuthContext";
import CreateAccountButton from "../components/CreateAccountButton";
import JobCard from "../components/JobCard";
import SearchTrace from "../components/SearchTrace";
import { useSavedJobs } from "../hooks/useSavedJobs";
import { describe, settingsWith, settingsWithout, skippedIn, type Skip } from "../lib/preferences";
import IterationChanges from "../components/IterationChanges";
import type { JobResumeRequest, JobSearchResponse, MatchVerdict, RankedJob } from "../api/types";
import { LAST_RESULT_KEY as RESULT_STORAGE_KEY } from "../sessionStorageKeys";
import "./ReviewPage.css";

const REFINE_SUGGESTIONS = ["More remote roles, no fintech, higher pay", "Add Hyderabad", "At least 15 LPA", "Skip senior roles"];

export default function ReviewPage() {
  const location = useLocation();
  const navigate = useNavigate();
  const { sessionId } = useSession();
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const { saved, save, unsave } = useSavedJobs();
  const savedIds = new Map(saved.map((s) => [s.job.id, s.id]));

  const [result, setResultState] = useState<JobSearchResponse | undefined>(() => {
    const fromRouter = (location.state as { result: JobSearchResponse })?.result;
    if (fromRouter) return fromRouter;

    const stored = sessionStorage.getItem(RESULT_STORAGE_KEY);
    return stored ? JSON.parse(stored) : undefined;
  });

  // A result that came with the navigation is kept for this tab too, so the
  // Results link and a reload find it
  useEffect(() => {
    if (result) sessionStorage.setItem(RESULT_STORAGE_KEY, JSON.stringify(result));
  }, [result]);

  // The browser keeps navigation state through a reload, so drop it once
  // read: after a refinement, a reload must show the newest result (saved
  // above), not the one the page was opened with
  useEffect(() => {
    if ((location.state as { result?: unknown } | null)?.result) {
      navigate(location.pathname, { replace: true, state: null });
    }
  }, [location.state, location.pathname, navigate]);

  const setResult = (data: JobSearchResponse) => {
    setResultState(data);
    sessionStorage.setItem(RESULT_STORAGE_KEY, JSON.stringify(data));
  };

  const [refineOpen, setRefineOpen] = useState(false);
  const [refineText, setRefineText] = useState("");
  const [assistantReply, setAssistantReply] = useState<string | null>(null);

  const [progressMessage, setProgressMessage] = useState("");
  // Votes cast on this page since the last ranking; re-ranking uses all of them
  const [newVotes, setNewVotes] = useState<Record<string, MatchVerdict>>({});
  const voteCount = Object.values(newVotes).filter((v) => v !== 0).length;
  // Chosen on a card for this search ("skip Hyderabad"); used at the next update
  const [newSkips, setNewSkips] = useState<Skip[]>([]);

  // Approving or refining resumes the paused search on the server; a
  // refinement can re-run the whole search, so follow its progress. A
  // refinement the server couldn't apply comes back as a question instead.
  const mutation = useMutation({
    mutationFn: async (request: JobResumeRequest): Promise<JobSearchResponse | null> => {
      setProgressMessage(
        request.approved ? "Saving your decision..." : request.rerank ? "Re-ranking with your ratings..." : "Reading your change...",
      );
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
      setNewVotes({});
      setNewSkips([]);
    },
    onError: (error) => {
      // The server turned the new settings down, so they'd fail again
      if (isRefused(error)) setNewSkips([]);
    },
    // A demo guest's searches left, whether a search ran or not
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["currentUser"] }),
  });

  // After a refinement or re-rank: what changed, from the search's checkpoint history
  const changesQuery = useQuery({
    queryKey: ["iteration-changes", sessionId, result?.iteration],
    queryFn: () => getIterationChanges(sessionId as string),
    enabled: Boolean(sessionId && result && result.iteration > 0 && !mutation.isPending),
    staleTime: Infinity,
    retry: false,
  });
  const comparison = changesQuery.data?.comparison ?? null;
  const jobChanges = new Map<string, "new" | number>();
  comparison?.added.forEach((j) => jobChanges.set(j.id, "new"));
  comparison?.moved.forEach((j) => jobChanges.set(j.id, (j.previous_rank ?? j.rank) - j.rank));

  if (!result) {
    return (
      <div className="review-page">
        <p>No results open. <Link to="/searches">See my searches</Link> or <Link to="/">start a new one</Link>.</p>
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

  const handleRerank = () => {
    if (!sessionId) return;
    setAssistantReply(null);
    mutation.mutate({
      session_id: sessionId,
      approved: false,
      rerank: true,
      ...(newSkips.length > 0 && { updated_preferences: settingsWith(newSkips, result.preferences) }),
    });
  };

  const handleSkip = (skip: Skip) => setNewSkips((skips) => [...skips, skip]);

  const handleStopSkipping = (skip: Skip) => {
    if (!sessionId) return;
    setAssistantReply(null);
    mutation.mutate({ session_id: sessionId, approved: false, updated_preferences: settingsWithout(skip, result.preferences) });
  };

  const handleToggleSave = (jobId: string) => {
    const savedId = savedIds.get(jobId);
    return savedId != null ? unsave(savedId) : save(result.session_id, jobId);
  };

  const handleVote = (jobId: string, verdict: MatchVerdict, previous: MatchVerdict) => {
    // Taking back a vote cast before this ranking is a change too
    setNewVotes((votes) => ({ ...votes, [jobId]: verdict === 0 && previous !== 0 ? (-previous as MatchVerdict) : verdict }));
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

  const prefs = result.preferences as { role?: string; locations?: string[] };
  const searchedFor = [prefs.role, (prefs.locations ?? []).join(", ")].filter(Boolean).join(" · ");
  const total = result.ranked_jobs.length;
  const currency = String(result.preferences.salary_currency ?? "INR");
  const skipped = skippedIn(result.preferences);
  // Skills the user insists on: jobs missing one are listed last, closed, and aren't counted as matches
  const lacking = result.ranked_jobs.filter((job) => job.must_have_state === "missing");
  const listed = result.ranked_jobs.filter((job) => job.must_have_state !== "missing");
  const confirmed = listed.filter((job) => job.must_have_state === "met");
  const unconfirmed = listed.filter((job) => job.must_have_state === "unknown");
  const mustHaves = (result.ranked_jobs[0]?.must_haves ?? []).map((check) => check.name).join(", ");
  const tierCounts = listed.reduce<Record<string, number>>((counts, job) => {
    const tier = job.match_tier ?? "weak";
    counts[tier] = (counts[tier] ?? 0) + 1;
    return counts;
  }, {});
  const goodCount = (tierCounts.strong ?? 0) + (tierCounts.good ?? 0);

  const ranks = new Map(result.ranked_jobs.map((job, i) => [job.id, i + 1]));
  const cards = (jobs: RankedJob[]) => (
    <div className="job-list">
      {jobs.map((job) => (
        <JobCard
          key={`${job.id}-${result.iteration}`} // a new ranking starts the card's questions over
          job={job}
          rank={ranks.get(job.id)}
          sessionId={sessionId}
          change={jobChanges.get(job.id)}
          onVote={isPaused ? handleVote : undefined}
          onSkip={isPaused ? handleSkip : undefined}
          saved={savedIds.has(job.id)}
          onToggleSave={handleToggleSave}
        />
      ))}
    </div>
  );

  const lastCheck = [...(result.search_log ?? [])].reverse().find((entry) => entry.step === "reflect");
  const suggestions = isPaused && lastCheck?.step === "reflect" ? (lastCheck.suggestions ?? []) : [];

  return (
    <div className="review-page">
      <header className="review-header">
        <div className="review-heading">
          <span className="eyebrow">
            {isPaused ? "Your results" : "Search complete"}
            {result.iteration === 1 ? " · updated once" : result.iteration === 2 ? " · updated twice" : result.iteration > 2 ? ` · updated ${result.iteration} times` : ""}
          </span>
          <h1>
            {goodCount > 0
              ? `${goodCount} good ${goodCount === 1 ? "match" : "matches"} out of ${total} ${total === 1 ? "role" : "roles"}`
              : `${total} ${total === 1 ? "role" : "roles"} ranked, none a close fit yet`}
          </h1>
          {searchedFor && <p className="review-query">{searchedFor}</p>}
          {skipped.length > 0 && (
            <ul className="review-skips" aria-label="What this search leaves out">
              {skipped.map((skip) => {
                const text = describe(skip.kind, skip.value, currency);
                return (
                  <li key={text} className="chip">
                    {text}
                    {skip.saved && <span className="review-skip-saved">saved</span>}
                    {isPaused && (
                      <button
                        type="button"
                        aria-label={`Don't use “${text}” in this search`}
                        title="Don't use it in this search"
                        disabled={mutation.isPending}
                        onClick={() => handleStopSkipping(skip)}
                      >
                        ×
                      </button>
                    )}
                  </li>
                );
              })}
              <li><Link to="/preferences">What I remember</Link></li>
            </ul>
          )}
          <div className="tier-summary" aria-label="Matches by tier">
            {(["strong", "good", "stretch", "weak"] as const).map((tier) =>
              tierCounts[tier] ? (
                <span key={tier} className={`tier-count tier-count--${tier}`}>
                  <strong>{tierCounts[tier]}</strong> {tier}
                </span>
              ) : null,
            )}
          </div>
          <p className="tier-legend">
            <strong>Strong</strong> and <strong>good</strong> matches fit your resume well. <strong>Stretch</strong>{" "}
            roles ask for more than your resume shows, and <strong>weak</strong> ones are a partial fit.
          </p>
        </div>

        {isPaused && (
          <div className="review-decision">
          <div className="review-actions">
            <button
              type="button"
              className="btn btn-secondary refine-toggle"
              onClick={() => setRefineOpen((v) => !v)}
              aria-expanded={refineOpen}
            >
              Refine search
            </button>
            <button type="button" className="btn btn-primary" onClick={handleApprove} disabled={mutation.isPending}>
              Approve results
            </button>
          </div>
          <p className="review-actions-hint">
            Approve when the list looks right. Refine to change what the search looks for.
          </p>
          </div>
        )}
      </header>

      {suggestions.length > 0 && !refineOpen && !mutation.isPending && (
        <div className="search-suggestions">
          <p>I couldn't find many good matches with these settings. You could try:</p>
          <div className="refine-suggestions">
            {suggestions.map(({ text, request }) => (
              <button
                key={text}
                type="button"
                className="refine-suggestion"
                onClick={() => (request ? handleRefine(request) : setRefineOpen(true))}
              >
                {text}
              </button>
            ))}
          </div>
        </div>
      )}

      {isPaused && refineOpen && (
        <form
          className="refine-panel"
          onSubmit={(e) => {
            e.preventDefault();
            handleRefine(refineText);
          }}
        >
          <label className="refine-label" htmlFor="refine-text">
            Tell me what to change, in your own words
          </label>
          <div className="refine-row">
            <input
              id="refine-text"
              className="text-input"
              maxLength={600}
              placeholder='e.g. "more remote roles, no fintech, higher pay"'
              value={refineText}
              onChange={(e) => setRefineText(e.target.value)}
              disabled={mutation.isPending}
            />
            <button className="btn btn-primary" type="submit" disabled={mutation.isPending || !refineText.trim()}>
              {mutation.isPending ? "Updating…" : "Update search"}
            </button>
          </div>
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
        </form>
      )}

      {assistantReply && <div className="assistant-reply">{assistantReply}</div>}

      {errorMessage && (
        <div className="error-banner">
          {errorMessage}
          {isLimitError(mutation.error) && user?.guest && (
            <div className="error-banner-action">
              <CreateAccountButton />
            </div>
          )}
        </div>
      )}

      {mutation.isPending && (
        <div className="progress-indicator" role="status">
          <span className="spinner" />
          <span>{progressMessage}</span>
          <span className="progress-hint">Usually under two minutes</span>
        </div>
      )}

      <div className="review-layout">
        <div className="review-main">
          {isPaused && (voteCount > 0 || newSkips.length > 0) && (
            <div className="rerank-bar">
              <span>
                {voteCount > 0 && (
                  <>
                    You rated {voteCount} {voteCount === 1 ? "job" : "jobs"}. Ones you passed on go to the bottom, and
                    jobs like the ones you liked move up.{" "}
                  </>
                )}
                {newSkips.map((skip) => `${describe(skip.kind, skip.value, currency)}.`).join(" ")}
              </span>
              <button type="button" className="btn btn-primary btn-sm" onClick={handleRerank} disabled={mutation.isPending}>
                {newSkips.length > 0 ? "Update the list" : "Re-rank with my ratings"}
              </button>
            </div>
          )}

          {mustHaves ? (
            <>
              {confirmed.length > 0 && (
                <section className="job-group">
                  <h2>Has everything you asked for · {confirmed.length}</h2>
                  <p>These postings name {mustHaves}.</p>
                  {cards(confirmed)}
                </section>
              )}
              {unconfirmed.length > 0 && (
                <section className="job-group">
                  <h2>Couldn't confirm · {unconfirmed.length}</h2>
                  <p>Often because the job board shows only the start of the posting. Open it to check.</p>
                  {cards(unconfirmed)}
                </section>
              )}
              {lacking.length > 0 && (
                <details className="job-group" open={listed.length === 0}>
                  <summary>Missing something you asked for · {lacking.length}</summary>
                  {cards(lacking)}
                </details>
              )}
            </>
          ) : (
            cards(listed)
          )}

          <div className="review-footer">
            {isPaused ? (
              <>
                <p className="subtitle">Happy with these? Approve them, or refine the search above.</p>
                <button className="btn btn-primary btn-lg" onClick={handleApprove} disabled={mutation.isPending}>
                  Approve these results
                </button>
              </>
            ) : (
              <>
                <p className="subtitle">You approved these results. Good luck with your applications!</p>
                <button className="btn btn-primary btn-lg" onClick={() => navigate("/")}>
                  Start a new search
                </button>
              </>
            )}
          </div>
        </div>

        <aside className="review-side">
          {comparison && !mutation.isPending && (
            <IterationChanges
              comparison={comparison}
              currency={currency}
            />
          )}
          <SearchTrace log={result.search_log ?? []} />
          {isPaused && (
            <div className="review-tip">
              <p className="review-tip-title">Tips</p>
              <ul>
                <li>Open “Why this match?” on any job to see the resume lines behind it.</li>
                <li>Mark jobs “Good fit” or “Not for me”, say why if you like, then re-rank with your ratings.</li>
                <li>Refine in plain words, like “only remote, no fintech” or “must use Python”.</li>
              </ul>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}