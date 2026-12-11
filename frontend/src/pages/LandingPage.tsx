import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { useAuth } from "../context/AuthContext";
import { searchErrorMessage } from "../api/jobsApi";
import Logo from "../components/layout/Logo";
import "./LandingPage.css";

const REPO_URL = "https://github.com/akashp2002/careerpilot_ai";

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
    body: "Open any job to see why it matches, rate jobs, or refine in plain words. Each round shows what changed.",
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

  return (
    <div className="landing">
      <header className="landing-nav">
        <div className="landing-nav-inner">
          <Link to="/" className="brand">
            <Logo />
            <span>CareerPilot</span>
          </Link>
          <nav className="landing-nav-links" aria-label="Page">
            <a href="#how-it-works">How it works</a>
            <a href="#features">Features</a>
            <a href={REPO_URL} target="_blank" rel="noopener noreferrer">
              GitHub
            </a>
          </nav>
          <div className="landing-nav-actions">
            <Link to="/login" className="btn btn-ghost btn-sm">
              Sign in
            </Link>
            <button type="button" className="btn btn-primary btn-sm" onClick={tryDemo} disabled={starting}>
              Try the demo
            </button>
          </div>
        </div>
      </header>

      <main>
        <section className="hero">
          <div className="hero-copy">
            <span className="hero-pill">AI job search agent · LangGraph + Groq</span>
            <h1>Find jobs that actually fit your resume.</h1>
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
            {error && <div className="error-banner">{error}</div>}
          </div>

          <div className="hero-preview" aria-hidden="true">
            <div className="preview-window">
              <div className="preview-bar">
                <span />
                <span />
                <span />
              </div>
              <div className="preview-body">
                <p className="preview-label">25 matching roles · iteration 2</p>
                <div className="preview-card preview-card--lead">
                  <div className="preview-card-head">
                    <div>
                      <p className="preview-title">Backend Engineer</p>
                      <p className="preview-meta">Fintech company · Bangalore · Posted 3 days ago</p>
                    </div>
                    <span className="preview-tier preview-tier--strong">Strong</span>
                  </div>
                  <div className="preview-skills">
                    <span>✓ Python</span>
                    <span>✓ FastAPI</span>
                    <span>✓ PostgreSQL</span>
                    <span className="preview-skill-gap">Kafka</span>
                  </div>
                  <div className="preview-why">
                    <p className="preview-why-req">✓ Experience building REST APIs at scale</p>
                    <p className="preview-quote">
                      “Built REST APIs in FastAPI serving about 1.5 million requests a day”
                      <span>Your resume, Software Engineer</span>
                    </p>
                  </div>
                </div>
                <div className="preview-card">
                  <div className="preview-card-head">
                    <div>
                      <p className="preview-title">Python Developer</p>
                      <p className="preview-meta">Remote · India</p>
                    </div>
                    <span className="preview-tier preview-tier--good">Good</span>
                  </div>
                  <p className="preview-moved">↑ 4 since your last review · Like a job you liked</p>
                </div>
              </div>
            </div>
          </div>
        </section>

        <section id="how-it-works" className="landing-section">
          <div className="section-head">
            <span className="eyebrow">How it works</span>
            <h2>From resume to a shortlist you can trust</h2>
          </div>
          <ol className="steps">
            {STEPS.map((step, i) => (
              <li key={step.title} className="step">
                <span className="step-number">{i + 1}</span>
                <h3>{step.title}</h3>
                <p>{step.body}</p>
              </li>
            ))}
          </ol>
        </section>

        <section id="features" className="landing-section">
          <div className="section-head">
            <span className="eyebrow">Under the hood</span>
            <h2>An agent you can check, not a black box</h2>
          </div>
          <div className="features">
            {FEATURES.map((feature) => (
              <article key={feature.title} className="feature">
                <h3>{feature.title}</h3>
                <p>{feature.body}</p>
              </article>
            ))}
          </div>
          <ul className="stack" aria-label="Built with">
            {STACK.map((name) => (
              <li key={name} className="chip">
                {name}
              </li>
            ))}
          </ul>
        </section>

        <section className="landing-cta">
          <h2>See it on a real search</h2>
          <p>The demo runs the full agent on live job boards, with a sample resume already loaded.</p>
          <div className="hero-actions hero-actions--center">
            {demoButton()}
            <a href={REPO_URL} target="_blank" rel="noopener noreferrer" className="btn btn-secondary btn-lg">
              View the code
            </a>
          </div>
        </section>
      </main>

      <footer className="landing-footer">
        <span>CareerPilot AI · a portfolio project</span>
        <a href={REPO_URL} target="_blank" rel="noopener noreferrer">
          Source on GitHub
        </a>
      </footer>
    </div>
  );
}
