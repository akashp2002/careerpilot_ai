import type { ReactNode } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router";
import { useAuth } from "../../context/AuthContext";
import { LAST_RESULT_KEY } from "../../sessionStorageKeys";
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
  const hasResults = pathname === "/review" || Boolean(sessionStorage.getItem(LAST_RESULT_KEY));

  const signOut = () => {
    const wasGuest = Boolean(guest);
    logout();
    navigate(wasGuest ? "/" : "/login");
  };

  const createAccount = () => {
    logout();
    navigate("/login?mode=signup");
  };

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
            {hasResults && (
              <NavLink to="/review" className="app-nav-link">
                Results
              </NavLink>
            )}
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
              user?.email && <span className="nav-email">{user.email}</span>
            )}
            <button type="button" className="btn btn-ghost btn-sm sign-out-btn" onClick={signOut}>
              {guest ? "Leave demo" : "Sign out"}
            </button>
          </div>
        </div>
      </header>

      {guest && (
        <div className="demo-bar" role="note">
          <div className="demo-bar-inner">
            <span>
              <strong>You're using the live demo</strong> with a sample resume. Searches run on real job boards
              and AI models: {guest.searches_left} of {guest.limits.search} searches left.
            </span>
            <button type="button" className="demo-bar-link" onClick={createAccount}>
              Use your own resume →
            </button>
          </div>
        </div>
      )}

      <main className="app-main">{children}</main>
    </div>
  );
}
