import { useState } from "react";
import { Link, Navigate, useNavigate } from "react-router";
import { deleteAccount } from "../api/authApi";
import { searchErrorMessage } from "../api/jobsApi";
import { useAuth } from "../context/AuthContext";
import { ACCOUNT_DELETED_KEY } from "../sessionStorageKeys";
import "./AccountPage.css";

export default function AccountPage() {
  const { user, isGuest, logout } = useAuth();
  const navigate = useNavigate();
  const [confirming, setConfirming] = useState(false);
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  // A demo has no account; it's deleted by itself
  if (isGuest) return <Navigate to="/" replace />;

  const handleDelete = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      await deleteAccount(password);
      sessionStorage.setItem(ACCOUNT_DELETED_KEY, "1"); // the home page confirms it
      logout();
    } catch (err) {
      setError(searchErrorMessage(err, "Couldn't delete your account. Nothing was deleted. Please try again."));
      setBusy(false);
    }
  };

  const cancel = () => {
    setConfirming(false);
    setPassword("");
    setError("");
  };

  return (
    <div className="account-page">
      <h1>Your account</h1>
      {user?.email && <p className="subtitle">Signed in as {user.email}</p>}
      <button
        type="button"
        className="btn btn-secondary btn-sm account-sign-out"
        onClick={() => {
          logout();
          navigate("/login");
        }}
      >
        Sign out
      </button>

      <section className="account-delete" aria-labelledby="preferences-heading">
        <h2 id="preferences-heading">What I remember</h2>
        <p>Places, companies and other things you asked to skip in every search.</p>
        <Link to="/preferences" className="btn btn-secondary">See or change them</Link>
      </section>

      <section className="account-delete" aria-labelledby="delete-heading">
        <h2 id="delete-heading">Delete your account</h2>
        <p>
          This permanently deletes your account, your resume, your searches, your saved jobs, your ratings and what I remember about your preferences. It can't be undone.
          Match explanations are kept in a temporary cache for up to 7 days before they expire.
        </p>

        {confirming ? (
          <form onSubmit={handleDelete}>
            <label className="account-label" htmlFor="delete-password">
              Enter your password to confirm
            </label>
            <input
              id="delete-password"
              type="password"
              required
              autoFocus
              autoComplete="current-password"
              className="text-input"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
            {error && (
              <div className="error-banner" role="alert">
                {error}
              </div>
            )}
            <div className="account-actions">
              <button type="submit" className="btn account-delete-btn" disabled={busy || !password}>
                {busy ? "Deleting…" : "Delete permanently"}
              </button>
              <button type="button" className="btn btn-secondary" onClick={cancel} disabled={busy}>
                Keep my account
              </button>
            </div>
          </form>
        ) : (
          <button type="button" className="btn btn-secondary" onClick={() => setConfirming(true)}>
            Delete my account…
          </button>
        )}
      </section>
    </div>
  );
}
