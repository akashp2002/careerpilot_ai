import { useState } from "react";
import { Link, Navigate, useNavigate, useSearchParams } from "react-router";
import { useAuth } from "../context/AuthContext";
import { searchErrorMessage } from "../api/jobsApi";
import Logo from "../components/layout/Logo";
import "./AuthPage.css";

export default function AuthPage() {
  const [params] = useSearchParams();
  const [isLogin, setIsLogin] = useState(params.get("mode") !== "signup");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const { login, register, startDemo, keepDemo, isAuthenticated, isGuest } = useAuth();
  const navigate = useNavigate();
  // A demo guest signing up keeps the demo: it becomes their account
  const keepingDemo = isGuest && !isLogin;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      if (isLogin) {
        await login(email, password);
      } else if (isGuest) {
        await keepDemo(email, password);
      } else {
        await register(email, password);
      }
      navigate("/");
    } catch (err) {
      setError(searchErrorMessage(err, "Authentication failed. Please try again."));
      setBusy(false);
    }
  };

  const handleDemo = async () => {
    setError("");
    setBusy(true);
    try {
      await startDemo();
      navigate("/");
    } catch (err) {
      setError(searchErrorMessage(err, "Couldn't start the demo. Please try again in a moment."));
      setBusy(false);
    }
  };

  if (isAuthenticated && !isGuest && !busy) return <Navigate to="/" replace />;

  return (
    <div className="auth-page-container">
      <Link to="/" className="brand auth-brand">
        <Logo />
        <span>CareerPilot</span>
      </Link>

      <div className="auth-card">
        <div className="auth-header">
          <h1 className="auth-title">{isLogin ? "Sign in to CareerPilot" : "Create your account"}</h1>
          <p className="auth-subtitle">
            {isLogin
              ? "Welcome back! Please sign in."
              : keepingDemo
                ? "Your demo becomes your account: a resume you uploaded stays, with your searches and ratings."
                : "Create an account to get started."}
          </p>
        </div>

        {error && <div className="auth-error-banner">{error}</div>}

        <form onSubmit={handleSubmit} className="auth-form">
          <div className="auth-input-group">
            <label className="auth-label" htmlFor="auth-email">
              Email
            </label>
            <input
              id="auth-email"
              type="email"
              required
              autoComplete="email"
              className="text-input"
              placeholder="you@example.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>
          <div className="auth-input-group">
            <label className="auth-label" htmlFor="auth-password">
              Password
            </label>
            <input
              id="auth-password"
              type="password"
              required
              minLength={isLogin ? undefined : 8}
              autoComplete={isLogin ? "current-password" : "new-password"}
              className="text-input"
              placeholder="••••••••"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
            {!isLogin && <p className="auth-hint">At least 8 characters</p>}
          </div>

          <button type="submit" className="btn btn-primary btn-lg auth-button" disabled={busy}>
            {isLogin ? "Sign In" : "Create Account"}
          </button>
        </form>

        <div className="auth-divider">
          <span>or</span>
        </div>

        {isGuest ? (
          <Link to="/" className="btn btn-secondary btn-lg auth-demo">
            Back to the demo
          </Link>
        ) : (
          <button type="button" className="btn btn-secondary btn-lg auth-demo" onClick={handleDemo} disabled={busy}>
            Try the live demo, no sign-up
          </button>
        )}

        <div className="auth-footer">
          {isLogin ? "Don't have an account? " : "Already have an account? "}
          <button
            type="button"
            onClick={() => {
              setIsLogin(!isLogin);
              setError("");
            }}
            className="auth-link-button"
          >
            {isLogin ? "Sign up" : "Sign in"}
          </button>
        </div>
      </div>

      <p className="auth-note">Your resume is only used to find and explain matches for you.</p>
    </div>
  );
}
