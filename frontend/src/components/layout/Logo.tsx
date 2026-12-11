/** The CareerPilot mark: a serif C set in an ink block, with a vermilion full stop. */
export default function Logo({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true" focusable="false">
      <rect width="32" height="32" rx="2" fill="var(--ink)" />
      <text
        x="14.5"
        y="23.5"
        textAnchor="middle"
        fontFamily="Fraunces, Georgia, serif"
        fontSize="22"
        fontWeight="600"
        fill="var(--paper)"
      >
        C
      </text>
      <rect x="22" y="19.5" width="4" height="4" fill="var(--accent)" />
    </svg>
  );
}
