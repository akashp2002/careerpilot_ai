import type { MatchTier as Tier } from "../api/types";
import "./MatchTier.css";

const LABELS: Record<Tier, string> = {
  strong: "Strong",
  good: "Good",
  stretch: "Stretch",
  weak: "Weak",
};

const HINTS: Record<Tier, string> = {
  strong: "Fits your skills, experience and preferences well",
  good: "A solid fit with a few gaps",
  stretch: "Worth a look, but asks for more than your profile shows",
  weak: "Only a partial fit",
};

/** "Strong / Good / Stretch / Weak" instead of a percentage: the score
 *  isn't precise enough for 66.12% to mean more than 64%. */
export default function MatchTier({ tier }: { tier: Tier }) {
  return (
    <div className={`match-tier match-tier--${tier}`} title={HINTS[tier]}>
      <span className="match-tier-label">{LABELS[tier]}</span>
      <span className="match-tier-sub">match</span>
    </div>
  );
}
