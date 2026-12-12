import { useEffect, useState } from "react";
import { Link, Navigate, useParams } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { followJobSearch } from "../api/jobsApi";
import { getSearchRatings } from "../api/libraryApi";
import { useSession } from "../context/SessionContext";
import type { JobSearchResponse } from "../api/types";
import "./LibraryPages.css";

/** Opens an earlier search on the results page, waiting for it if it's still running. */
export default function OpenSearchPage() {
  const { sessionId = "" } = useParams();
  const { sessionId: current, setSessionId } = useSession();
  const [progress, setProgress] = useState("Opening your search…");

  const { data: result, error } = useQuery({
    queryKey: ["open-search", sessionId],
    queryFn: async (): Promise<JobSearchResponse> => {
      const found = await followJobSearch(sessionId, (event) => setProgress(event.message));
      // Ratings given since the last ranking aren't in the results themselves
      const ratings = await getSearchRatings(sessionId).catch(() => null);
      if (!ratings) return found;
      return { ...found, ranked_jobs: found.ranked_jobs.map((job) => ({ ...job, your_vote: ratings[job.id] ?? 0 })) };
    },
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  });

  useEffect(() => {
    if (result && current !== sessionId) setSessionId(sessionId);
  }, [result, current, sessionId, setSessionId]);

  if (result && current === sessionId) return <Navigate to="/review" replace state={{ result }} />;

  return (
    <div className="library-page">
      {error ? (
        <div className="library-empty" role="alert">
          <p>{error.message}</p>
          <Link to="/searches" className="btn btn-secondary">Back to my searches</Link>
        </div>
      ) : (
        <div className="library-opening" role="status">
          <span className="spinner" />
          <span>{progress}</span>
        </div>
      )}
    </div>
  );
}
