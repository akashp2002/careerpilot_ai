import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { searchErrorMessage } from "../api/jobsApi";
import {
  changePreference,
  deletePreference,
  listPreferences,
  savePreference,
  type SavedPreference,
} from "../api/preferencesApi";
import { describe, inLakhs } from "../lib/preferences";
import "./LibraryPages.css";
import "./PreferencesPage.css";

const KEY = ["preferences"];

/** Everything kept for later searches: to change, turn off or delete. */
export default function PreferencesPage() {
  const queryClient = useQueryClient();
  const { data, isLoading, isError } = useQuery({ queryKey: KEY, queryFn: listPreferences });
  const refresh = () => queryClient.invalidateQueries({ queryKey: KEY });

  const change = useMutation({
    mutationFn: ({ id, ...edit }: { id: number; value?: string | number; on?: boolean }) => changePreference(id, edit),
    onSuccess: refresh,
  });
  const remove = useMutation({ mutationFn: deletePreference, onSuccess: refresh });
  const answer = useMutation({ mutationFn: savePreference, onSuccess: refresh });

  const error = change.error ?? remove.error ?? answer.error;
  const busy = change.isPending || remove.isPending || answer.isPending;
  const saved = data?.preferences ?? [];
  const suggestions = data?.suggestions ?? [];

  return (
    <div className="library-page">
      <div className="page-header">
        <h1>What I remember</h1>
        <p className="subtitle">
          These are used in every new search. What you ask for in a search always comes first: search for a place you
          normally skip, and you'll still see it.
        </p>
      </div>

      {isLoading && <p className="library-empty" role="status">Loading your preferences…</p>}
      {isError && (
        <div className="error-banner" role="alert">Couldn't load your preferences. Reload the page to try again.</div>
      )}
      {error && (
        <div className="error-banner" role="alert">
          {searchErrorMessage(error, "Couldn't change that. Please try again.")}
        </div>
      )}

      {suggestions.length > 0 && (
        <section aria-labelledby="suggested">
          <h2 id="suggested" className="library-heading">Should I remember this?</h2>
          <ul className="library-list">
            {suggestions.map((s) => (
              <li key={s.value} className="library-item">
                <div className="library-item-main">
                  <h3>{describe(s.kind, s.value)}</h3>
                  <p className="library-item-meta">You passed on {s.count} jobs there. Nothing changes unless you say yes.</p>
                </div>
                <div className="library-item-actions">
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    disabled={busy}
                    onClick={() => answer.mutate({ kind: s.kind, value: s.value })}
                  >
                    Yes, skip them
                  </button>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    disabled={busy}
                    onClick={() => answer.mutate({ kind: s.kind, value: s.value, dismissed: true })}
                  >
                    No
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}

      {data && saved.length === 0 && (
        <div className="library-empty">
          <p>
            Nothing yet. Mark a job “Not for me”, say why, and choose “Always” to keep jobs like that out of your searches.
          </p>
        </div>
      )}

      {saved.length > 0 && (
        <section aria-labelledby="saved-preferences">
          <h2 id="saved-preferences" className="library-heading">Your preferences · {saved.length}</h2>
          <ul className="library-list">
            {saved.map((p) => (
              <PreferenceItem
                key={p.id}
                preference={p}
                busy={busy}
                onChange={(edit) => change.mutateAsync({ id: p.id, ...edit })}
                onDelete={() => remove.mutate(p.id)}
              />
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

interface ItemProps {
  preference: SavedPreference;
  busy: boolean;
  onChange: (edit: { value?: string | number; on?: boolean }) => Promise<unknown>;
  onDelete: () => void;
}

function PreferenceItem({ preference: p, busy, onChange, onDelete }: ItemProps) {
  const [draft, setDraft] = useState<string | null>(null);
  const lakhs = p.kind === "salary_min" && inLakhs(p.currency);
  const isNumber = p.kind === "salary_min" || p.kind === "max_experience";
  const text = describe(p.kind, p.value, p.currency);
  const from = p.from_job && [p.from_job.title, p.from_job.company].filter(Boolean).join(" at ");

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!draft?.trim()) return;
    const value = isNumber ? Math.round(Number(draft) * (lakhs ? 100_000 : 1)) : draft.trim();
    try {
      await onChange({ value });
      setDraft(null);
    } catch {
      // The page shows why; what was typed stays
    }
  };

  return (
    <li className={`library-item ${p.on ? "" : "preference--off"}`}>
      <div className="library-item-main">
        <h3>{text}</h3>
        <p className="library-item-meta">
          {[p.on ? null : "Turned off", from ? `From “${from}”` : null].filter(Boolean).join(" · ")}
        </p>
        {draft !== null && (
          <form className="preference-edit" onSubmit={save}>
            <input
              className="text-input"
              aria-label={`New value for “${text}”`}
              type={isNumber ? "number" : "text"}
              step={lakhs ? "any" : 1}
              min={isNumber ? 0 : undefined}
              maxLength={100}
              autoFocus
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
            />
            {lakhs && <span>LPA</span>}
            <button type="submit" className="btn btn-primary btn-sm" disabled={busy || !draft.trim()}>Save</button>
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => setDraft(null)}>Cancel</button>
          </form>
        )}
      </div>
      {draft === null && (
        <div className="library-item-actions">
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            aria-label={`Edit “${text}”`}
            disabled={busy}
            onClick={() => setDraft(lakhs ? String(Number(p.value) / 100_000) : p.value)}
          >
            Edit
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            aria-label={`${p.on ? "Turn off" : "Turn on"} “${text}”`}
            disabled={busy}
            onClick={() => onChange({ on: !p.on }).catch(() => {})}
          >
            {p.on ? "Turn off" : "Turn on"}
          </button>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            aria-label={`Delete “${text}”`}
            disabled={busy}
            onClick={onDelete}
          >
            Delete
          </button>
        </div>
      )}
    </li>
  );
}
