import { useState } from "react";
import { Link } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { deleteSearch, listSearches, type PastSearch } from "../api/libraryApi";
import { useSession } from "../context/SessionContext";
import { shortDate } from "../lib/jobText";
import { LAST_RESULT_KEY } from "../sessionStorageKeys";
import "./LibraryPages.css";

function outcome(search: PastSearch): string {
  if (search.status === "running") return "Searching…";
  if (search.status === "failed") return "Didn't finish";
  const total = search.total ?? 0;
  if (!total) return "No roles found";
  const roles = `${total} ${total === 1 ? "role" : "roles"}`;
  if (!search.good) return `${roles}, none a close fit`;
  return `${search.good} good ${search.good === 1 ? "match" : "matches"} out of ${roles}`;
}

export default function SearchesPage() {
  const queryClient = useQueryClient();
  const { sessionId, setSessionId } = useSession();
  const [confirming, setConfirming] = useState<string | null>(null);

  const { data: searches, isLoading, isError } = useQuery({
    queryKey: ["searches"],
    queryFn: listSearches,
    // One still running updates itself when it finishes
    refetchInterval: (query) => (query.state.data?.some((s) => s.status === "running") ? 5000 : false),
  });

  const remove = useMutation({
    mutationFn: deleteSearch,
    onSuccess: (_, deleted) => {
      queryClient.setQueryData<PastSearch[]>(["searches"], (all) => all?.filter((s) => s.session_id !== deleted));
      if (deleted === sessionId) {
        setSessionId(null);
        sessionStorage.removeItem(LAST_RESULT_KEY);
      }
      setConfirming(null);
    },
  });

  return (
    <div className="library-page">
      <div className="page-header">
        <h1>My searches</h1>
        <p className="subtitle">Open an earlier search to see its results again, or carry on refining it.</p>
      </div>

      {isLoading && <p className="library-empty" role="status">Loading your searches…</p>}
      {isError && (
        <div className="error-banner" role="alert">Couldn't load your searches. Reload the page to try again.</div>
      )}
      {remove.isError && (
        <div className="error-banner" role="alert">Couldn't delete that search. Please try again.</div>
      )}

      {searches?.length === 0 && (
        <div className="library-empty">
          <p>You haven't searched yet. Your searches and their results are kept here.</p>
          <Link to="/" className="btn btn-primary">Start a search</Link>
        </div>
      )}

      {searches && searches.length > 0 && (
        <ul className="library-list">
          {searches.map((search) => {
            const name = search.role || "Job search";
            return (
              <li key={search.session_id} className="library-item">
                <div className="library-item-main">
                  <h2>
                    {search.status === "failed" ? (
                      name
                    ) : (
                      <Link to={`/searches/${encodeURIComponent(search.session_id)}`}>{name}</Link>
                    )}
                  </h2>
                  {search.locations && search.locations.length > 0 && (
                    <p className="library-item-where">{search.locations.join(", ")}</p>
                  )}
                  <p className={`library-item-meta ${search.good ? "library-item-meta--good" : ""}`}>
                    <span>{outcome(search)}</span> · {shortDate(search.updated_at)}
                  </p>
                </div>
                <div className="library-item-actions">
                  {confirming === search.session_id ? (
                    <>
                      <span className="library-confirm">Delete this search and its results?</span>
                      <button
                        type="button"
                        className="btn btn-sm library-delete-btn"
                        disabled={remove.isPending}
                        onClick={() => remove.mutate(search.session_id)}
                      >
                        Yes, delete
                      </button>
                      <button type="button" className="btn btn-secondary btn-sm" onClick={() => setConfirming(null)}>
                        Keep it
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      aria-label={`Delete the search for ${name}`}
                      onClick={() => setConfirming(search.session_id)}
                    >
                      Delete
                    </button>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
