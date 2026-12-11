/** The CareerPilot mark: a heading arrow in a rounded square. */
export default function Logo({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true" focusable="false">
      <rect width="32" height="32" rx="8" fill="var(--accent)" />
      <path d="M9 22.5 22.5 9l-3.2 13.8-3.9-4.6-6.4 4.3Z" fill="#fff" />
      <path d="m15.4 18.2 7.1-9.2" stroke="var(--accent)" strokeWidth="1.2" />
    </svg>
  );
}
