import { useState, useCallback, useEffect, useRef } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { uploadResume } from "../api/resumeApi";
import { getProfileStatus } from "../api/profileApi";
import { useSession } from "../context/SessionContext";
import { useAuth } from "../context/AuthContext";
import type { ProfileStatus } from "../api/profileApi";
import type { JobSearchResponse } from "../api/types";
import { listSearches } from "../api/libraryApi";
import ProfileCheckCard from "../components/ProfileCheckCard";
import SearchChat from "../components/SearchChat";
import "./DashboardPage.css";

const DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
const RESUME_ACCEPT = `.pdf,.docx,application/pdf,${DOCX_MIME}`;

function isResumeFile(file: File): boolean {
  const name = file.name.toLowerCase();
  return file.type === "application/pdf" || file.type === DOCX_MIME || name.endsWith(".pdf") || name.endsWith(".docx");
}

export default function DashboardPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const queryClient = useQueryClient();
  const { setSessionId } = useSession();
  const { isGuest } = useAuth();

  // ── Profile status query ──
  const { data: profile, isLoading: profileLoading } = useQuery<ProfileStatus>({
    queryKey: ["profileStatus"],
    queryFn: getProfileStatus,
  });

  // ── The search to carry on with ──
  const { data: searches } = useQuery({ queryKey: ["searches"], queryFn: listSearches });
  const lastSearch = searches?.find((s) => s.status !== "failed");

  // ── Upload state ──
  const [file, setFile] = useState<File | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [showUploader, setShowUploader] = useState(false);
  const uploaderRef = useRef<HTMLDivElement>(null);

  // "Use your own resume" in the demo bar: open the uploader, once per click
  const wantsUpload = Boolean((location.state as { upload?: boolean } | null)?.upload);
  const [uploadRequest, setUploadRequest] = useState<string | null>(null);
  if (wantsUpload && uploadRequest !== location.key) {
    setUploadRequest(location.key);
    setShowUploader(true);
  }
  // ...and forget the request, so a reload doesn't open it again
  useEffect(() => {
    if (wantsUpload) navigate(location.pathname, { replace: true, state: null });
  }, [wantsUpload, location.pathname, navigate]);

  useEffect(() => {
    if (showUploader) uploaderRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [showUploader]);

  const uploadMutation = useMutation({
    mutationFn: uploadResume,
    onSuccess: () => {
      setFile(null);
      setShowUploader(false);
      queryClient.invalidateQueries({ queryKey: ["profileStatus"] });
    },
  });

  const handleDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(false);
    const dropped = e.dataTransfer.files[0];
    if (dropped && isResumeFile(dropped)) {
      setFile(dropped);
    }
  }, []);

  const handleUpload = () => {
    if (file) uploadMutation.mutate(file);
  };

  const handleSearchComplete = (result: JobSearchResponse) => {
    navigate("/review", { state: { result } });
  };

  // Decide whether to show the uploader by default
  const needsUpload = !profileLoading && !profile?.has_profile;
  const initials = (profile?.name || "You")
    .replace(/\(.*?\)/g, "")
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0]?.toUpperCase())
    .join("");

  // ── Render ──
  return (
    <div className="dashboard">
      {profileLoading && (
        <div className="dashboard-grid">
          <div className="skeleton-card">
            <div className="skeleton-line" />
            <div className="skeleton-line" />
            <div className="skeleton-line" />
          </div>
          <div className="skeleton-card skeleton-card--tall">
            <div className="skeleton-line" />
            <div className="skeleton-line" />
          </div>
        </div>
      )}

      {/* ── State A: No resume yet ── */}
      {needsUpload && (
        <div className="upload-page">
          <UploadSection
            file={file}
            setFile={setFile}
            isDragging={isDragging}
            setIsDragging={setIsDragging}
            handleDrop={handleDrop}
            handleUpload={handleUpload}
            mutation={uploadMutation}
            title="Upload your resume"
            subtitle="We'll read your skills, experience, and projects to find roles worth your time."
            primary
          />
        </div>
      )}

      {/* ── State B: Has resume ── */}
      {!profileLoading && profile?.has_profile && (
        <div className="dashboard-grid">
          <aside className="dashboard-side">
            <div className="profile-card">
              <div className="profile-head">
                <span className="profile-avatar" aria-hidden="true">{initials || "?"}</span>
                <div className="profile-info">
                  <h2>{profile.name || "Your Profile"}</h2>
                  <p className="profile-meta">
                    {profile.experience_count} role{profile.experience_count !== 1 ? "s" : ""}
                    {profile.skill_count ? ` · ${profile.skill_count} skills` : ""}
                  </p>
                </div>
              </div>
              {profile.skills && profile.skills.length > 0 && (
                <div className="profile-skills">
                  {profile.skills.map((skill) => (
                    <span key={skill} className="skill-chip">{skill}</span>
                  ))}
                  {(profile.skill_count ?? 0) > profile.skills.length && (
                    <span className="skill-chip skill-chip--more">
                      +{(profile.skill_count ?? 0) - profile.skills.length} more
                    </span>
                  )}
                </div>
              )}
              {profile.extra_skill_count ? (
                <p className="profile-note">
                  {profile.extra_skill_count} of these were found in your projects and experience, not just
                  your skills list.
                </p>
              ) : null}
              <button
                className="btn btn-secondary btn-sm update-resume-btn"
                onClick={() => setShowUploader((v) => !v)}
              >
                {showUploader ? "Cancel" : isGuest ? "Use your own resume" : "Update resume"}
              </button>
            </div>

            {showUploader && (
              <div ref={uploaderRef}>
                <UploadSection
                  file={file}
                  setFile={setFile}
                  isDragging={isDragging}
                  setIsDragging={setIsDragging}
                  handleDrop={handleDrop}
                  handleUpload={handleUpload}
                  mutation={uploadMutation}
                  title={isGuest ? "Use your own resume" : "Update your resume"}
                  subtitle={
                    isGuest
                      ? "Upload a PDF or Word file to search with it in the demo. It's private and deleted after 24 hours, unless you create an account."
                      : "Upload a new PDF or Word file to refresh your profile."
                  }
                />
              </div>
            )}

            {profile.check && (
              <ProfileCheckCard check={profile.check} warnings={profile.warnings ?? []} />
            )}
          </aside>

          <section className="dashboard-main">
            <div className="page-header">
              <h1>Find your next role</h1>
              <p className="subtitle">
                Describe what you want in plain words. The agent plans the search, reads the most promising
                postings and ranks them against your resume.
              </p>
              {lastSearch && (
                <Link to={`/searches/${encodeURIComponent(lastSearch.session_id)}`} className="last-search">
                  {lastSearch.status === "running" ? "See your running search" : "Continue your last search"}
                  {lastSearch.role ? `: ${lastSearch.role}` : ""} →
                </Link>
              )}
            </div>
            <SearchChat
              skills={profile.skills ?? []}
              onSessionStarted={(id) => {
                setSessionId(id);
                queryClient.invalidateQueries({ queryKey: ["currentUser"] });
                // It shows its own progress here, so the list is only marked out of date
                queryClient.invalidateQueries({ queryKey: ["searches"], refetchType: "none" });
              }}
              onComplete={handleSearchComplete}
            />
          </section>
        </div>
      )}
    </div>
  );
}

/* ── Extracted Upload UI ── */
interface UploadSectionProps {
  file: File | null;
  setFile: (f: File | null) => void;
  isDragging: boolean;
  setIsDragging: (v: boolean) => void;
  handleDrop: (e: React.DragEvent) => void;
  handleUpload: () => void;
  mutation: ReturnType<typeof useMutation<any, any, File, any>>;
  title: string;
  subtitle: string;
  /** The page's main content (its own h1), not a panel beside the profile */
  primary?: boolean;
}

function UploadSection({
  file, setFile, isDragging, setIsDragging,
  handleDrop, handleUpload, mutation, title, subtitle, primary = false,
}: UploadSectionProps) {
  return (
    <div className={`upload-section ${primary ? "upload-section--primary" : ""}`}>
      {primary && <span className="eyebrow">Step 1 of 2</span>}
      {primary ? <h1>{title}</h1> : <h3>{title}</h3>}
      <p className="subtitle">{subtitle}</p>

      <div
        className={`dropzone ${isDragging ? "dropzone--active" : ""} ${file ? "dropzone--filled" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setIsDragging(true); }}
        onDragLeave={() => setIsDragging(false)}
        onDrop={handleDrop}
      >
        {file ? (
          <>
            <p className="file-name mono">{file.name}</p>
            <p className="file-meta">{(file.size / 1024).toFixed(0)} KB · ready to analyze</p>
          </>
        ) : (
          <>
            <span className="dropzone-icon" aria-hidden="true">⬆</span>
            <p>Drag your PDF or Word (.docx) file here, or</p>
            <label className="browse-label">
              browse files
              <input
                type="file"
                accept={RESUME_ACCEPT}
                hidden
                onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              />
            </label>
          </>
        )}
      </div>

      <p className="privacy-note">
        Your resume is read by AI services (Groq, Google Gemini). Your email address and phone
        number are removed before its text is sent. Scanned PDFs are sent as images to be read.
      </p>

      {mutation.isError && (
        <div className="error-banner">
          {(mutation.error as any)?.response?.data?.detail ??
            "Something went wrong reading that file. Try again."}
        </div>
      )}

      <button
        className="btn btn-primary btn-lg upload-btn"
        disabled={!file || mutation.isPending}
        onClick={handleUpload}
      >
        {mutation.isPending ? "Analyzing resume…" : "Upload & Analyze"}
      </button>
    </div>
  );
}
