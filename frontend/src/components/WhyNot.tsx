import { useState } from "react";
import { Link } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import { rateMatch } from "../api/jobsApi";
import { savePreference } from "../api/preferencesApi";
import type { FeedbackReason, PreferenceOffer } from "../api/types";
import { describe, inLakhs, type Skip } from "../lib/preferences";
import "./WhyNot.css";

const REASONS: [FeedbackReason, string][] = [
  ["pay", "Pay too low"],
  ["location", "Wrong location"],
  ["experience", "Too much experience"],
  ["wrong_technology", "Wrong technology"],
  ["company", "Company"],
  ["industry", "Industry"],
  ["applied", "Already applied"],
  ["not_a_match", "Not a good match"],
];

const QUESTIONS: Partial<Record<PreferenceOffer["kind"], string>> = {
  avoid_location: "Which place?",
  avoid_skill: "Which one don't you want?",
  avoid_industry: "Which industry?",
};

interface Props {
  sessionId: string;
  jobId: string;
  /** The reason was saved, so the next ranking changes */
  onReason: () => void;
  /** Use a setting in this search; missing once the search is approved */
  onSkip?: (skip: Skip) => void;
}

/** After "Not for me": why, if they want to say, and whether to remember it. */
export default function WhyNot({ sessionId, jobId, onReason, onSkip }: Props) {
  const queryClient = useQueryClient();
  const [offer, setOffer] = useState<PreferenceOffer | null>(null);
  const [choice, setChoice] = useState<string | null>(null);
  const [amount, setAmount] = useState("");
  const [done, setDone] = useState<React.ReactNode>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setFailed(false);
    try {
      await action();
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }

  const choose = (reason: FeedbackReason) =>
    run(async () => {
      const saved = await rateMatch(sessionId, jobId, -1, reason);
      onReason();
      if (saved.applied) {
        queryClient.invalidateQueries({ queryKey: ["savedJobs"] });
        setDone(<>Marked as applied. It's in your <Link to="/saved">saved jobs</Link>.</>);
      } else if (saved.offer) {
        const { options, value, currency } = saved.offer;
        setOffer(saved.offer);
        setChoice(options.length === 1 ? options[0] : null);
        setAmount(value == null ? "" : String(inLakhs(currency) ? value / 100_000 : value));
        // With a single technology there's nothing to choose, so it's named right away
        if (reason === "wrong_technology" && options.length === 1) await rateMatch(sessionId, jobId, -1, reason, options[0]);
      } else {
        setDone(reason === "not_a_match" ? "Thanks. Jobs like it will rank lower." : "Thanks. Similar jobs stay where they are.");
      }
    });

  const pick = (option: string) => {
    setChoice(option);
    if (offer?.kind === "avoid_skill") run(async () => void (await rateMatch(sessionId, jobId, -1, "wrong_technology", option)));
  };

  if (done) return <p className="why-not why-not-done" role="status">{done}</p>;

  if (!offer) {
    return (
      <div className="why-not">
        <p id={`why-${jobId}`}>What's wrong with it? (optional)</p>
        <div className="why-not-options" role="group" aria-labelledby={`why-${jobId}`}>
          {REASONS.map(([reason, label]) => (
            <button key={reason} type="button" className="why-not-option" disabled={busy} onClick={() => choose(reason)}>
              {label}
            </button>
          ))}
        </div>
        {failed && <p className="feedback-error" role="alert">Couldn't save that. Try again.</p>}
      </div>
    );
  }

  const isNumber = offer.kind === "salary_min" || offer.kind === "max_experience";
  const typed = Number(amount);
  const valid = amount.trim() !== "" && (offer.kind === "salary_min" ? typed > 0 : typed >= 0 && Number.isInteger(typed));
  const value = isNumber
    ? valid
      ? Math.round(inLakhs(offer.currency) ? typed * 100_000 : typed)
      : null
    : choice;

  const always = () =>
    run(async () => {
      if (value === null) return;
      await savePreference({ kind: offer.kind, value, session_id: sessionId, job_id: jobId });
      queryClient.invalidateQueries({ queryKey: ["preferences"] });
      if (offer.this_search) onSkip?.({ kind: offer.kind, value });
      setDone(<>Saved for every search. You can change it under <Link to="/preferences">What I remember</Link>.</>);
    });

  const thisSearch = () => {
    if (value === null) return;
    onSkip?.({ kind: offer.kind, value });
    setDone("OK, for this search. Update the list to see the change.");
  };

  return (
    <div className="why-not">
      {offer.options.length > 1 && (
        <>
          <p id={`which-${jobId}`}>{QUESTIONS[offer.kind]}</p>
          {offer.kind === "avoid_industry" ? (
            <select
              className="text-input why-not-select"
              aria-labelledby={`which-${jobId}`}
              value={choice ?? ""}
              onChange={(e) => setChoice(e.target.value || null)}
            >
              <option value="">Choose one</option>
              {offer.options.map((option) => <option key={option}>{option}</option>)}
            </select>
          ) : (
            <div className="why-not-options" role="group" aria-labelledby={`which-${jobId}`}>
              {offer.options.map((option) => (
                <button
                  key={option}
                  type="button"
                  className={`why-not-option ${choice === option ? "why-not-option--on" : ""}`}
                  aria-pressed={choice === option}
                  disabled={busy}
                  onClick={() => pick(option)}
                >
                  {option}
                </button>
              ))}
            </div>
          )}
        </>
      )}

      {isNumber && (
        <label className="why-not-number">
          {offer.kind === "salary_min" ? "Skip jobs that pay under" : "Skip jobs that ask for more than"}
          <input
            className="text-input"
            type="number"
            min={0}
            step={offer.kind === "salary_min" ? "any" : 1}
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
          />
          {offer.kind === "max_experience" ? "years" : inLakhs(offer.currency) ? "LPA" : offer.currency}
        </label>
      )}

      {!isNumber && choice && <p className="why-not-question">{describe(offer.kind, choice)}?</p>}

      {(isNumber || choice) && (
        <div className="why-not-answers">
          {onSkip && offer.this_search && (
            <button type="button" className="btn btn-secondary btn-sm" disabled={busy || value === null} onClick={thisSearch}>
              This search
            </button>
          )}
          <button type="button" className="btn btn-secondary btn-sm" disabled={busy || value === null} onClick={always}>
            Always
          </button>
          <button type="button" className="btn btn-ghost btn-sm" disabled={busy} onClick={() => setDone("OK, only this job.")}>
            No, only this job
          </button>
        </div>
      )}
      {failed && <p className="feedback-error" role="alert">Couldn't save that. Try again.</p>}
    </div>
  );
}
