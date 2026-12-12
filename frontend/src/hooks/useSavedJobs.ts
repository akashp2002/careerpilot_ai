import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { listSavedJobs, removeSavedJob, saveJob, setApplied, type SavedJob } from "../api/libraryApi";
import { searchErrorMessage } from "../api/jobsApi";

const KEY = ["savedJobs"];

/** The jobs this user saved, and changing them. The list is shared between pages. */
export function useSavedJobs() {
  const queryClient = useQueryClient();
  const query = useQuery({ queryKey: KEY, queryFn: listSavedJobs });
  const change = (edit: (all: SavedJob[]) => SavedJob[]) =>
    queryClient.setQueryData<SavedJob[]>(KEY, (all) => edit(all ?? []));

  const save = useMutation({
    mutationFn: ({ sessionId, jobId }: { sessionId: string; jobId: string }) => saveJob(sessionId, jobId),
    onSuccess: (added) => change((all) => [added, ...all.filter((s) => s.id !== added.id)]),
  });
  const apply = useMutation({
    mutationFn: ({ id, applied }: { id: number; applied: boolean }) => setApplied(id, applied),
    onSuccess: (updated) => change((all) => all.map((s) => (s.id === updated.id ? updated : s))),
  });
  const remove = useMutation({
    mutationFn: removeSavedJob,
    onSuccess: (_, id) => change((all) => all.filter((s) => s.id !== id)),
  });

  const error = apply.error ?? remove.error;
  return {
    saved: query.data ?? [],
    isLoading: query.isLoading,
    isError: query.isError,
    save: (sessionId: string, jobId: string) => save.mutateAsync({ sessionId, jobId }),
    unsave: (id: number) => remove.mutateAsync(id),
    setApplied: (id: number, applied: boolean) => apply.mutate({ id, applied }),
    remove: (id: number) => remove.mutate(id),
    failed: error ? searchErrorMessage(error, "Couldn't update that job. Please try again.") : null,
    /** The job being changed right now */
    busyId: apply.isPending ? apply.variables.id : remove.isPending ? remove.variables : null,
  };
}
