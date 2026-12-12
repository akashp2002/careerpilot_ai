import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";
import { useAuth } from "../context/AuthContext";
import { searchErrorMessage } from "../api/jobsApi";
import { ACCOUNT_DELETED_KEY, DEMO_ENDED_KEY } from "../sessionStorageKeys";
import { preloadPages } from "./lazyPages";
import "./LandingPage.css";

const REPO_URL = "https://github.com/akashp2002/careerpilot_ai";
const AUTHOR = "Akash";
const AUTHOR_URL = "https://github.com/akashp2002";

const STEPS = [
  {
    title: "Upload a resume",
    body: "Skills, roles and projects are extracted, then every detail is checked against the resume text.",
  },
  {
    title: "Say what you want",
    body: "“Backend roles in Bangalore or remote, at least 15 LPA.” Missing details are asked for or taken from the resume.",
  },
  {
    title: "The agent searches",
    body: "It plans searches with tool calls, reads each posting, ranks the matches and searches wider when there are too few.",
  },
  {
    title: "You review and refine",
    body: "Open any job to see why it matches, rate jobs, or refine in plain words. After each change you see what moved.",
  },
];

const FEATURES = [
  {
    title: "Explanations backed by quotes",
    body: "Each strength quotes the resume line that proves it. Code checks every quote and drops any claim it can't back up.",
  },
  {
    title: "A planner that tests its searches",
    body: "A tool-calling agent probes job boards before committing to a plan, then reflects on the results and broadens if needed.",
  },
  {
    title: "Human review in the loop",
    body: "The search pauses for review. “More remote roles, no fintech” becomes a typed change, applied and re-routed by code.",
  },
  {
    title: "Learns from your ratings",
    body: "Thumbs up or down moves similar jobs up or down in later rankings, with the reason shown on each card.",
  },
  {
    title: "Ranking you can trust",
    body: "Requirements are matched to each role and project separately, with weights fitted on labelled pairs and shown as clear tiers.",
  },
  {
    title: "Built to keep running",
    body: "Checkpointed after every step, with retries and timeouts per step. A search cut off by a restart continues on its own.",
  },
];

const STACK = ["LangGraph", "FastAPI", "Groq", "Gemini", "PostgreSQL", "Redis", "MCP", "React", "TypeScript", "AWS"];

export default function LandingPage() {
  const { startDemo } = useAuth();
  const navigate = useNavigate();
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Back after a demo ran out (24 hours): say so, rather than nothing
  const [accountDeleted] = useState(() => Boolean(sessionStorage.getItem(ACCOUNT_DELETED_KEY)));
  useEffect(() => sessionStorage.removeItem(ACCOUNT_DELETED_KEY), []); // said once
  const [demoEnded, setDemoEnded] = useState(() => Boolean(sessionStorage.getItem(DEMO_ENDED_KEY)));

  useEffect(() => {
    const timer = window.setTimeout(preloadPages, 1500);
    return () => window.clearTimeout(timer);
  }, []);

  const dismissDemoEnded = () => {
    sessionStorage.removeItem(DEMO_ENDED_KEY);
    setDemoEnded(false);
  };

  const tryDemo = async () => {
    setStarting(true);
    setError(null);
    try {
      await startDemo();
      navigate("/");
    } catch (e) {
      setError(searchErrorMessage(e, "Couldn't start the demo. Please try again in a moment."));
      setStarting(false);
    }
  };

  const demoButton = (extra = "") => (
    <button type="button" className={`btn btn-primary btn-lg ${extra}`} onClick={tryDemo} disabled={starting}>
      {starting ? (
        <>
          <span className="spinner spinner--light" /> Starting the demo…
        </>
      ) : (
        "Try the live demo"
      )}
    </button>
  );

  const today = new Date().toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" });

  return (
    <div className="landing">
      <header className="masthead">
        <div className="masthead-top">
          <span className="masthead-slug">An AI job search agent</span>
          <div className="masthead-actions">
            <Link to="/login" className="btn btn-ghost btn-sm">
              Sign in
            </Link>
            <button type="button" className="btn btn-primary btn-sm" onClick={tryDemo} disabled={starting}>
              Try the demo
            </button>
          </div>
        </div>
        <Link to="/" className="nameplate" aria-label="CareerPilot home">
          CareerPilot
        </Link>
        <nav className="masthead-nav" aria-label="Page">
          <span className="masthead-date">{today}</span>
          <div className="masthead-links">
            <a href="#how-it-works">How it works</a>
            <a href="#features">What's inside</a>
            <a href={REPO_URL} target="_blank" rel="noopener noreferrer">
              Source code
            </a>
          </div>
          <span className="masthead-date masthead-date--right">Free · No sign-up for the demo</span>
        </nav>
      </header>

      <main>
        {accountDeleted && (
          <div className="demo-ended" role="status">
            <p>
              <strong>Your account has been deleted,</strong> along with your resume, searches, saved jobs and ratings.
            </p>
          </div>
        )}
        {demoEnded && (
          <div className="demo-ended" role="status">
            <p>
              <strong>Your demo has ended.</strong> Demos last 24 hours, then they're deleted with their searches.
              Start a new one, or create a free account to keep your work next time.
            </p>
            <div className="demo-ended-actions">
              <button type="button" className="btn btn-primary btn-sm" onClick={tryDemo} disabled={starting}>
                Start a new demo
              </button>
              <Link to="/login?mode=signup" className="btn btn-secondary btn-sm">
                Create free account
              </Link>
              <button type="button" className="btn btn-ghost btn-sm" onClick={dismissDemoEnded}>
                Dismiss
              </button>
            </div>
          </div>
        )}

        <section className="hero">
          <div className="hero-copy">
            <span className="eyebrow hero-kicker">Job search, rebuilt around your resume</span>
            <h1>
              Find jobs that actually fit <em>your</em> resume.
            </h1>
            <p className="hero-lead">
              CareerPilot reads your resume, searches live job boards, and ranks every posting against your real
              experience, with an explanation for each match that quotes your resume.
            </p>
            <div className="hero-actions">
              {demoButton()}
              <Link to="/login?mode=signup" className="btn btn-secondary btn-lg">
                Create an account
              </Link>
            </div>
            <p className="hero-note">
              No sign-up needed: the demo uses a sample resume and is deleted after 24 hours.
            </p>
            <p className="hero-byline">
              Built by{" "}
              <a href={AUTHOR_URL} target="_blank" rel="noopener noreferrer">
                {AUTHOR}
              </a>{" "}
              as a portfolio project ·{" "}
              <a href={REPO_URL} target="_blank" rel="noopener noreferrer">
                Source code
              </a>
            </p>
            {error && <div className="error-banner">{error}</div>}
          </div>

          <aside className="hero-listing" aria-hidden="true">
            <p className="listing-head">
              <span>Example results</span>
              <span>Backend Engineer · Bangalore</span>
            </p>
            <ol className="listing">
              <li className="listing-row listing-row--lead">
                <span className="listing-rank">01</span>
                <div>
                  <p className="listing-title">Backend Engineer</p>
                  <p className="listing-meta">Fintech company · Bangalore · ₹18–24 LPA</p>
                  <blockquote className="listing-quote">
                    “Built REST APIs in FastAPI serving about 1.5 million requests a day”
                    <cite>Your resume, Software Engineer</cite>
                  </blockquote>
                </div>
                <span className="listing-fit">Strong match</span>
              </li>
              <li className="listing-row">
                <span className="listing-rank">02</span>
                <div>
                  <p className="listing-title">Python Developer</p>
                  <p className="listing-meta">Remote · India · ↑ 4, like a job you liked</p>
                </div>
                <span className="listing-fit">Good match</span>
              </li>
              <li className="listing-row">
                <span className="listing-rank">03</span>
                <div>
                  <p className="listing-title">Platform Engineer</p>
                  <p className="listing-meta">SaaS company · Bangalore · Kafka to learn</p>
                </div>
                <span className="listing-fit listing-fit--muted">Stretch</span>
              </li>
            </ol>
            <p className="listing-foot">An example: what the demo shows after you rate a few jobs</p>
          </aside>
        </section>

        <section id="how-it-works" className="landing-section">
          <div className="section-head">
            <span className="section-mark">How it works</span>
            <h2>From resume to a shortlist you can trust</h2>
          </div>
          <ol className="steps">
            {STEPS.map((step, i) => (
              <li key={step.title} className="step">
                <span className="step-number">{i + 1}.</span>
                <h3>{step.title}</h3>
                <p>{step.body}</p>
              </li>
            ))}
          </ol>
        </section>

        <section id="features" className="landing-section">
          <div className="section-head">
            <span className="section-mark">What's inside</span>
            <h2>An agent you can check, not a black box</h2>
          </div>
          <div className="features">
            {FEATURES.map((feature, i) => (
              <article key={feature.title} className="feature">
                <span className="feature-index">{String.fromCharCode(65 + i)}</span>
                <div>
                  <h3>{feature.title}</h3>
                  <p>{feature.body}</p>
                </div>
              </article>
            ))}
          </div>
          <p className="stack">
            <span className="stack-label">Built with</span>
            {STACK.join(" / ")}
          </p>
        </section>

        <section className="landing-cta">
          <div className="landing-cta-inner">
            <h2>See it on a real search.</h2>
            <p>The demo runs the full agent on live job boards, with a sample resume already loaded.</p>
            <div className="hero-actions">
              {demoButton("btn-invert")}
              <a href={REPO_URL} target="_blank" rel="noopener noreferrer" className="btn btn-secondary btn-lg btn-invert-outline">
                View the code
              </a>
            </div>
          </div>
        </section>
      </main>

      <footer className="landing-footer">
        <span>
          CareerPilot AI · built by{" "}
          <a href={AUTHOR_URL} target="_blank" rel="noopener noreferrer">
            {AUTHOR}
          </a>
        </span>
        <a href={REPO_URL} target="_blank" rel="noopener noreferrer">
          Source on GitHub
        </a>
      </footer>
    </div>
  );
}
