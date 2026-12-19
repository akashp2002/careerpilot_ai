import { useEffect, useRef, useState } from "react";
import { streamJobExplanation } from "../api/jobsApi";
import type { ExplanationGap, ExplanationStrength, ExplanationWeak } from "../api/types";
import "./MatchExplanation.css";

interface State {
  status: string | null;
  verdict: string | null;
  strengths: ExplanationStrength[];
  weak: ExplanationWeak[];
  gaps: ExplanationGap[];
  dropped: number | null;
  error: string | null;
  done: boolean;
}

const EMPTY: State = {
  status: null,
  verdict: null,
  strengths: [],
  weak: [],
  gaps: [],
  dropped: null,
  error: null,
  done: false,
};

/**
 * "Why this match?": written the first time it's opened and streamed in, claim
 * by claim. Every strength quotes the resume; the server checks each quote and
 * leaves out claims it can't find support for.
 */
export default function MatchExplanation({ sessionId, jobId }: { sessionId: string; jobId: string }) {
  const [open, setOpen] = useState(false);
  const [state, setState] = useState<State>(EMPTY);
  const started = useRef(false);
  const abort = useRef<AbortController | null>(null);

  useEffect(() => () => abort.current?.abort(), []);

  function load() {
    started.current = true;
    setState({ ...EMPTY, status: "Reading your resume against this job..." });
    const controller = new AbortController();
    abort.current = controller;
    streamJobExplanation(
      sessionId,
      jobId,
      (event) => {
        setState((s) => {
          switch (event.type) {
            case "status":
              return { ...s, status: event.message };
            case "strength":
              return { ...s, strengths: [...s.strengths, event] };
            case "weak":
              return { ...s, weak: [...s.weak, event] };
            case "gap":
              return { ...s, gaps: [...s.gaps, event] };
            case "verdict":
              return { ...s, verdict: event.text };
            case "complete":
              return {
                ...s,
                verdict: event.explanation.verdict,
                strengths: event.explanation.strengths,
                weak: event.explanation.weak ?? [],
                gaps: event.explanation.gaps,
                dropped: event.dropped,
                status: null,
                done: true,
              };
            case "error":
              return { ...s, error: event.message, status: null, done: true };
          }
        });
      },
      controller.signal
    ).catch((error: unknown) => {
      if (controller.signal.aborted) return;
      setState((s) => ({ ...s, error: error instanceof Error ? error.message : "Couldn't load the explanation.", status: null, done: true }));
    });
  }

  function toggle() {
    const next = !open;
    setOpen(next);
    if (next && !started.current) load();
  }

  function retry() {
    started.current = false;
    load();
  }

  const writing = open && !state.done;

  return (
    <div className="match-explanation">
      <button type="button" className="explanation-toggle" aria-expanded={open} onClick={toggle}>
        {open ? "Hide explanation" : "Why this match?"}
      </button>

      {open && (
        <div className="explanation-body" aria-live="polite" aria-busy={writing}>
          {state.verdict ? (
            <p className="explanation-verdict">{state.verdict}</p>
          ) : (
            state.status && (
              <p className="explanation-status">
                <span className="explanation-dot" /> {state.status}
              </p>
            )
          )}

          {state.strengths.length > 0 && (
            <section>
              <h4>What backs it up</h4>
              <ul className="explanation-list">
                {state.strengths.map((s) => (
                  <li key={s.requirement} className="explanation-item">
                    <span className="explanation-requirement">
                      ✓ {s.requirement}
                      {s.evidence && (
                        <span
                          className="explanation-evidence"
                          title={
                            s.evidence === "strong"
                              ? "Done at work, in production or with a result"
                              : "Done at work or in a project, without a result to show"
                          }
                        >
                          {s.evidence === "strong" ? "Strong evidence" : "Moderate evidence"}
                        </span>
                      )}
                    </span>
                    <blockquote className="explanation-quote">
                      “{s.resume_quote}”
                      <cite>— your resume, {s.source}</cite>
                    </blockquote>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {state.weak.length > 0 && (
            <section>
              <h4>Mentioned, but weak</h4>
              <ul className="explanation-list">
                {state.weak.map((w) => (
                  <li key={w.requirement} className="explanation-item">
                    <span className="explanation-requirement explanation-requirement--weak">{w.requirement}</span>
                    {w.resume_quote ? (
                      <>
                        <blockquote className="explanation-quote">
                          “{w.resume_quote}”
                          <cite>— your resume, {w.source}</cite>
                        </blockquote>
                        <p className="explanation-advice">This doesn't show you did it yourself.</p>
                      </>
                    ) : (
                      <p className="explanation-advice">It's in your skills list, but no job or project shows it.</p>
                    )}
                    {w.how_to_close && <p className="explanation-advice">{w.how_to_close}</p>}
                  </li>
                ))}
              </ul>
            </section>
          )}

          {state.gaps.length > 0 && (
            <section>
              <h4>Gaps to close</h4>
              <ul className="explanation-list">
                {state.gaps.map((g) => (
                  <li key={g.requirement} className="explanation-item">
                    <span className="explanation-requirement explanation-requirement--gap">{g.requirement}</span>
                    <p className="explanation-advice">{g.how_to_close}</p>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {writing && state.verdict && (
            <p className="explanation-status">
              <span className="explanation-dot" /> Checking more claims...
            </p>
          )}

          {state.error && (
            <p className="explanation-error">
              {state.error}{" "}
              <button type="button" className="explanation-retry" onClick={retry}>
                Try again
              </button>
            </p>
          )}

          {state.done && !state.error && (
            <p className="explanation-footnote">
              Every quote was checked against your resume
              {state.dropped
                ? `; ${state.dropped} claim${state.dropped === 1 ? "" : "s"} that couldn't be backed up ${
                    state.dropped === 1 ? "was" : "were"
                  } left out.`
                : "."}
            </p>
          )}
        </div>
      )}
    </div>
  );
}
