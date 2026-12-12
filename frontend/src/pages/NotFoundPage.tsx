import { Link } from "react-router";
import Logo from "../components/layout/Logo";
import "./AuthPage.css";

/** Any address the app doesn't have. */
export default function NotFoundPage() {
  return (
    <main className="auth-page-container">
      <Link to="/" className="brand auth-brand">
        <Logo />
        <span>CareerPilot</span>
      </Link>

      <div className="auth-card">
        <div className="auth-header">
          <h1 className="auth-title">Page not found</h1>
          <p className="auth-subtitle">There's nothing at this address. The link may be old or mistyped.</p>
        </div>
        <Link to="/" className="btn btn-primary btn-lg auth-button">
          Go to the home page
        </Link>
      </div>
    </main>
  );
}
