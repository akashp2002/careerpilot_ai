// How pay and dates read across the app

function formatAmount(amount: number, currency: string | null): string {
  if (!currency) return Math.round(amount).toLocaleString();
  try {
    return new Intl.NumberFormat(undefined, {
      style: "currency",
      currency,
      maximumFractionDigits: 0,
    }).format(amount);
  } catch {
    return `${currency} ${Math.round(amount).toLocaleString()}`;
  }
}

/** Rupees in lakhs, how pay is quoted in India: 1,850,000 -> "18.5" */
function lakhs(amount: number): string {
  const value = amount / 100_000;
  return String(value >= 10 ? Math.round(value) : Math.round(value * 10) / 10);
}

/** "₹8–10 LPA", "Up to $90,000", "From €40,000"; a 0 counts as not given. */
export function formatSalaryRange(min: number | null, max: number | null, currency: string | null): string | null {
  const low = min || null;
  const high = max || null;
  if (currency === "INR") {
    if (low && high) return lakhs(low) === lakhs(high) ? `₹${lakhs(low)} LPA` : `₹${lakhs(low)}–${lakhs(high)} LPA`;
    if (high) return `Up to ₹${lakhs(high)} LPA`;
    if (low) return `From ₹${lakhs(low)} LPA`;
    return null;
  }
  if (low && high) return `${formatAmount(low, currency)} – ${formatAmount(high, currency)}`;
  if (high) return `Up to ${formatAmount(high, currency)}`;
  if (low) return `From ${formatAmount(low, currency)}`;
  return null;
}

/** Whole days since a date; null when there is none */
export function daysSince(date?: string | null): number | null {
  const time = date ? Date.parse(date) : NaN;
  return Number.isNaN(time) ? null : Math.floor((Date.now() - time) / 86_400_000);
}

/** "Posted 3 days ago", when the source gave a date */
export function postedAgo(postedAt?: string | null): string | null {
  const days = daysSince(postedAt);
  if (days === null) return null;
  if (days < 1) return "Posted today";
  if (days === 1) return "Posted yesterday";
  if (days < 30) return `Posted ${days} days ago`;
  if (days < 365) {
    const months = Math.floor(days / 30);
    return `Posted ${months} month${months === 1 ? "" : "s"} ago`;
  }
  const years = Math.floor(days / 365);
  return `Posted over ${years} year${years === 1 ? "" : "s"} ago`;
}

/** "today", "yesterday", "12 Dec", or "12 Dec 2025" for another year */
export function shortDate(date: string): string {
  const when = new Date(date);
  const now = new Date();
  const midnight = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((midnight(now) - midnight(when)) / 86_400_000);
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  return when.toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    ...(when.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }),
  });
}
