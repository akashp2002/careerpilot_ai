export interface Basics {
  name: string | null;
  email: string | null;
  phone: string | null;
  location: string | null;
  summary: string | null;
}

export interface Experience {
  company: string;
  title: string;
  start_date: string | null;
  end_date: string | null;
  bullets: string[];
}

export interface Project {
  name: string;
  description: string | null;
  technologies: string[];
  bullets: string[];
  link: string | null;
}

export type VerificationStatus = "verified" | "partial" | "unverified";

export interface VerificationFlag {
  field_path: string;
  label: string;
  value: string;
  status: VerificationStatus;
  match_score: number;
  flagged: boolean;
  evidence: string | null;
}

export interface VerifiedResume {
  parsed: {
    basics: Basics;
    skills: string[];
    experience: Experience[];
    education: { institution: string; degree: string | null; field: string | null; graduation_date: string | null }[];
    projects: Project[];
    raw_text: string;
  };
  flags: VerificationFlag[];
  flagged_count: number;
  partial_count: number;
  skill_sources: Record<string, string[]>;
  warnings: string[];
  source_format: "pdf" | "docx";
  reused: boolean;
}

export type MatchTier = "strong" | "good" | "stretch" | "weak";

/** Signals are 0-100. */
export interface ScoreBreakdown {
  tier?: MatchTier;
  tier_label?: string;
  semantic_similarity: number;
  skill_overlap: number;
  matched_skills: string[];
  missing_skills: string[];
  matched_preferred_skills?: string[];
  detail_match?: number;
  title_match?: number;
  experience_match: number;
  seniority_match?: number;
  employment_match?: number;
  location_match: number;
  data_completeness: number;
  recency?: number;
  reranked?: boolean;
  seniority_penalty_applied: boolean;
  /** A technology the user asked to avoid, when the job needs it */
  avoided_skill?: string | null;
  /** How the user's thumbs up/down moved this job (points on the 0-100 score) */
  your_feedback?: { change: number; reason: string } | null;
}

export type MatchVerdict = -1 | 0 | 1;

/** Why a job was passed on */
export type FeedbackReason =
  | "not_a_match"
  | "wrong_technology"
  | "pay"
  | "location"
  | "experience"
  | "company"
  | "industry"
  | "applied";

/** A setting that would keep such jobs away, for the user to accept or not */
export interface PreferenceOffer {
  kind: "avoid_location" | "avoid_company" | "avoid_skill" | "avoid_industry" | "salary_min" | "max_experience";
  /** What to choose from; empty for a number */
  options: string[];
  /** A suggested number */
  value: number | null;
  currency: string | null;
  /** False when it would leave this search with nowhere to look */
  this_search: boolean;
}

/** A requirement backed by a quote the server found in the resume */
export interface ExplanationStrength {
  requirement: string;
  resume_quote: string;
  /** Where the quote is: "Backend Engineer at Acme", "Project: Chat app" */
  source: string;
  /** strong: at work, in production or with a result. moderate: at work, or in a project */
  evidence?: "strong" | "moderate";
}

/** Something the resume mentions without showing it was done */
export interface ExplanationWeak {
  requirement: string;
  /** null: it's only in the skills list */
  resume_quote: string | null;
  source: string | null;
  how_to_close: string | null;
}

export interface ExplanationGap {
  requirement: string;
  how_to_close: string;
}

export type ExplanationEvent =
  | { type: "status"; message: string }
  | ({ type: "strength" } & ExplanationStrength)
  | ({ type: "weak" } & ExplanationWeak)
  | ({ type: "gap" } & ExplanationGap)
  | { type: "verdict"; text: string }
  | {
      type: "complete";
      explanation: { verdict: string; strengths: ExplanationStrength[]; weak?: ExplanationWeak[]; gaps: ExplanationGap[] };
      /** Claims left out because the resume or the job didn't back them */
      dropped: number;
      cached: boolean;
    }
  | { type: "error"; message: string };

/** "unknown": the posting is cut short, or doesn't say */
export type CheckState = "met" | "unknown" | "missing";

export interface SkillCheck {
  name: string;
  state: CheckState;
}

export interface RankedJob {
  id: string;
  source?: string;
  title: string;
  company: string;
  location: string;
  redirect_url: string;
  required_skills: string[];
  preferred_skills: string[];
  seniority_level: string | null;
  min_experience_years: number | null;
  max_experience_years?: number | null;
  employment_type: string | null;
  key_responsibilities: string[];
  salary_min: number | null;
  salary_max: number | null;
  salary_currency: string | null;
  posted_at?: string | null;
  remote?: boolean;
  match_score: number;
  /** Missing on results saved before tiers existed */
  match_tier?: MatchTier;
  /** The skills the user insists on, together and one by one; null when there are none */
  must_have_state?: CheckState | null;
  must_haves?: SkillCheck[];
  nice_to_haves?: SkillCheck[];
  /** Whether the listed pay reaches the minimum asked for; null without a minimum */
  pay_state?: CheckState | null;
  score_breakdown: ScoreBreakdown;
  /** The thumbs up or down given before, on a search opened again */
  your_vote?: MatchVerdict;
}

export interface JobSearchRequest {
  role: string;
  locations: string[];
  salary_min?: number | null;
  salary_max?: number | null;
  remote_ok?: boolean | null;
}

export type SearchStatus = "awaiting_review" | "completed";

export interface PlanProbe {
  title: string;
  location: string;
  found: number;
  right_title: number;
  company_jobs?: number;
  sample_titles: string[];
}

export interface SearchSuggestion {
  text: string;
  /** The change to send for it, or null when the user has to say more */
  request: string | null;
}

/** One step of how the assistant searched, in order. */
export type SearchLogEntry =
  | {
      step: "plan";
      round: number;
      mode: "agent" | "single-shot" | "rules" | "cached" | "retry";
      terms: string[];
      locations: string[];
      exclude: string[];
      pages: number;
      rationale: string;
      probes: PlanProbe[];
      /** A refinement: jobs from the last results that still fit, kept without searching again */
      kept?: number;
    }
  | {
      step: "search";
      round: number;
      calls: number;
      failed_calls: number;
      fetched: number;
      excluded: number;
      off_target: number;
      /** Posted longer ago than max_age_days, so most likely filled (newer runs only) */
      too_old?: number;
      max_age_days?: number;
      new: number;
      new_by_source?: Record<string, number>;
    }
  | {
      /** Only when more jobs were found than could be read */
      step: "read";
      round: number;
      found: number;
      read: number;
      waiting: number;
    }
  | {
      step: "reflect";
      round: number;
      ranked: number;
      strong_matches: number;
      threshold: number;
      needed: number;
      decision: "enough" | "broaden" | "limit" | "stalled";
      /** Why the round fell short; newer runs that searched again only */
      problem?: "board_failed" | "too_senior" | "other_language" | "few_jobs" | "unclear";
      counts?: { missed: number; too_senior: number; other_language: number; little_detail: number };
      skip_titles?: string[];
      add_title?: string;
      /** What the user could change, when the search ended short */
      suggestions?: SearchSuggestion[];
    }
  | { step: "feedback"; round: number; message: string; changed: string[] };

export interface JobSearchResponse {
  session_id: string;
  status: SearchStatus;
  ranked_jobs: RankedJob[];
  explanations: Record<string, string>;
  preferences: Record<string, unknown>;
  iteration: number;
  search_log?: SearchLogEntry[];
}

export interface ChatTurn {
  role: "user" | "assistant";
  content: string;
}

export interface ChatSearchResponse {
  type: "clarify" | "search_started";
  reply: string;
  session_id?: string | null;
}

export interface JobResumeRequest {
  session_id: string;
  approved: boolean;
  /** A change in the user's own words, e.g. "only remote" */
  message?: string;
  /** Re-rank the jobs found with the user's thumbs up/down */
  rerank?: boolean;
  updated_preferences?: {
    role?: string;
    locations?: string[];
    salary_min?: number;
    salary_max?: number;
    remote_ok?: boolean;
    avoid_locations?: string[];
    avoid_companies?: string[];
    avoid_skills?: string[];
    avoid_industries?: string[];
    /** -1 for no limit */
    max_experience_years?: number;
  };
}

/** A job in the comparison of two review rounds */
export interface ChangedJob {
  id: string;
  title?: string;
  company?: string;
  rank: number;
  tier?: MatchTier | null;
  previous_rank?: number;
  previous_tier?: MatchTier | null;
}

/** What a minimum pay did: jobs that don't list pay (or list it in another currency) are kept */
export interface PayCheck {
  minimum: number;
  below_minimum: number;
  meeting_minimum: number;
  not_listing_pay: number;
  other_currency: number;
}

export interface IterationComparison {
  from_iteration: number;
  to_iteration: number;
  feedback: { message: string; changed: string[] } | null;
  preference_changes: { field: string; before: unknown; after: unknown }[];
  added: ChangedJob[];
  removed: ChangedJob[];
  moved: ChangedJob[];
  unchanged: number;
  /** Set when the minimum pay changed */
  pay?: PayCheck | null;
}

export interface IterationChanges {
  iterations: number[];
  comparison: IterationComparison | null;
}
