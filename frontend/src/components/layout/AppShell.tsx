import { Suspense, type ReactNode } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router";
import { useAuth } from "../../context/AuthContext";
import Logo from "./Logo";
import "./AppShell.css";

function hoursLeft(expiresAt: string): number {
  return Math.max(0, Math.ceil((new Date(expiresAt).getTime() - Date.now()) / 3_600_000));
}

/** The signed-in app: top navigation, and for demo guests a note on what the demo is. */
export default function AppShell({ children }: { children: ReactNode }) {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const guest = user?.guest ?? null;
  const { pathname } = useLocation();

  const signOut = () => {
    const wasGuest = Boolean(guest);
    logout();
    navigate(wasGuest ? "/" : "/login");
  };

  // Signing up keeps the demo: it becomes the account
  const createAccount = () => navigate("/login?mode=signup");

  // A guest can upload their own resume in the demo itself
  const openUploader = () => navigate("/", { state: { upload: true } });

  return (
    <div className="app-shell">
      <header className="app-nav">
        <div className="app-nav-inner">
          <Link to="/" className="brand" aria-label="CareerPilot home">
            <Logo />
            <span className="brand-name">CareerPilot</span>
          </Link>

          <nav className="app-nav-links" aria-label="Main">
            <NavLink to="/" end className="app-nav-link">
              Search
            </NavLink>
            {/* Results belong to a search, so they're under My searches too */}
            <NavLink
              to="/searches"
              className={({ isActive }) => `app-nav-link ${isActive || pathname === "/review" ? "active" : ""}`}
            >
              <span className="nav-long">My searches</span>
              <span className="nav-short">History</span>
            </NavLink>
            <NavLink to="/saved" className="app-nav-link">
              <span className="nav-long">Saved jobs</span>
              <span className="nav-short">Saved</span>
            </NavLink>
          </nav>

          <div className="app-nav-right">
            {guest ? (
              <>
                <span className="demo-badge" title="A private demo account that is deleted after 24 hours">
                  <span className="demo-badge-dot" />
                  Demo · {hoursLeft(guest.expires_at)}h left
                </span>
                <button type="button" className="btn btn-primary btn-sm nav-cta" onClick={createAccount}>
                  Create free account
                </button>
              </>
            ) : (
              user?.email && (
                <NavLink to="/account" className="nav-account" title={user.email}>
                  Account
                </NavLink>
              )
            )}
            <button type="button" className={`btn btn-ghost btn-sm sign-out-btn ${guest ? "" : "sign-out-btn--account"}`} onClick={signOut}>
              {guest ? "Leave demo" : "Sign out"}
            </button>
          </div>
        </div>
      </header>

      {guest && (
        <div className="demo-bar" role="note">
          <div className="demo-bar-inner">
            <span className="demo-bar-text demo-bar-text--long">
              <strong>You're using the live demo</strong> with a sample resume. Searches run on real job boards
              and AI models: {guest.searches_left} of {guest.limits.search} searches left.
            </span>
            <span className="demo-bar-text demo-bar-text--short">
              <strong>Demo</strong> · {guest.searches_left} of {guest.limits.search} searches left
            </span>
            <button type="button" className="demo-bar-link" onClick={openUploader}>
              Use your own resume →
            </button>
            <button type="button" className="btn btn-primary btn-sm demo-bar-cta" onClick={createAccount}>
              Sign up free
            </button>
          </div>
        </div>
      )}

      <main className="app-main">
        <Suspense fallback={<PageLoading />}>{children}</Suspense>
      </main>
    </div>
  );
}

/** While a page's code downloads (pages load on first use) */
function PageLoading() {
  return (
    <div className="page-loading" role="status" aria-label="Loading">
      <span className="spinner" />
    </div>
  );
}
