import { useState, useCallback } from "react";
import { useNavigate } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { uploadResume } from "../api/resumeApi";
import { getProfileStatus } from "../api/profileApi";
import { useAuth } from "../context/AuthContext";
import { useSession } from "../context/SessionContext";
import type { ProfileStatus } from "../api/profileApi";
import type { JobSearchResponse } from "../api/types";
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
  const queryClient = useQueryClient();
  const { logout } = useAuth();
  const { setSessionId } = useSession();

  // ── Profile status query ──
  const { data: profile, isLoading: profileLoading } = useQuery<ProfileStatus>({
    queryKey: ["profileStatus"],
    queryFn: getProfileStatus,
  });

  // ── Upload state ──
  const [file, setFile] = useState<File | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [showUploader, setShowUploader] = useState(false);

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

  const handleLogout = () => {
    logout();
    navigate("/login");
  };

  // Decide whether to show the uploader by default
  const needsUpload = !profileLoading && !profile?.has_profile;

  // ── Render ──
  return (
    <div className="dashboard">
      <div className="dashboard-top-bar">
        <button onClick={handleLogout} className="sign-out-btn">
          Sign out
        </button>
      </div>

      <div className="dashboard-content">
        {/* Loading skeleton */}
        {profileLoading && (
          <div className="skeleton-card">
            <div className="skeleton-line" />
            <div className="skeleton-line" />
            <div className="skeleton-line" />
          </div>
        )}

        {/* ── State A: No resume yet ── */}
        {needsUpload && !showUploader && (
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
          />
        )}

        {/* ── State B: Has resume ── */}
        {!profileLoading && profile?.has_profile && (
          <>
            {/* Profile summary */}
            <div className="profile-card">
              <div className="profile-info">
                <h2>{profile.name || "Your Profile"}</h2>
                <p className="profile-meta">
                  {profile.experience_count} experience{profile.experience_count !== 1 ? "s" : ""} on file
                  {profile.skill_count ? ` · ${profile.skill_count} skills` : ""}
                  {profile.extra_skill_count
                    ? ` (${profile.extra_skill_count} found in your projects and experience)`
                    : ""}
                </p>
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
              </div>
              <button
                className="update-resume-btn"
                onClick={() => setShowUploader((v) => !v)}
              >
                {showUploader ? "Cancel" : "Update resume"}
              </button>
            </div>

            {profile.check && (
              <ProfileCheckCard check={profile.check} warnings={profile.warnings ?? []} />
            )}

            {/* Inline uploader (toggled) */}
            {showUploader && (
              <UploadSection
                file={file}
                setFile={setFile}
                isDragging={isDragging}
                setIsDragging={setIsDragging}
                handleDrop={handleDrop}
                handleUpload={handleUpload}
                mutation={uploadMutation}
                title="Update your resume"
                subtitle="Upload a new PDF or Word file to refresh your profile."
              />
            )}

            <div className="section-divider">job search</div>

            <SearchChat
              skills={profile.skills ?? []}
              onSessionStarted={setSessionId}
              onComplete={handleSearchComplete}
            />
          </>
        )}
      </div>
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
}

function UploadSection({
  file, setFile, isDragging, setIsDragging,
  handleDrop, handleUpload, mutation, title, subtitle,
}: UploadSectionProps) {
  return (
    <div className="upload-section">
      <p className="eyebrow mono">CANDIDATE PROFILE</p>
      <h1>{title}</h1>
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
        className="submit-btn"
        disabled={!file || mutation.isPending}
        onClick={handleUpload}
      >
        {mutation.isPending ? "Analyzing resume…" : "Upload & Analyze"}
      </button>
    </div>
  );
}
