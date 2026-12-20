const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})$/;

/** Today's date in the user's local time zone as YYYY-MM-DD. */
export function todayIso(now: Date = new Date()): string {
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

/** Parses a strict YYYY-MM-DD calendar date; returns null if malformed or not a real date. */
export function parseIsoDate(value: string): { year: number; month: number; day: number } | null {
  const match = ISO_DATE.exec(value.trim());
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const date = new Date(Date.UTC(year, month - 1, day));
  if (
    date.getUTCFullYear() !== year ||
    date.getUTCMonth() !== month - 1 ||
    date.getUTCDate() !== day
  ) {
    return null;
  }
  return { year, month, day };
}

/** Validation message for a date of birth, or null if it is valid. */
export function validateDateOfBirth(value: string, now: Date = new Date()): string | null {
  if (!value.trim()) return "Enter a date of birth.";
  const parsed = parseIsoDate(value);
  if (!parsed) return "Use the format YYYY-MM-DD, e.g. 1985-04-23.";
  if (value.trim() >= todayIso(now)) return "Date of birth must be in the past.";
  if (parsed.year < 1900) return "Date of birth must be after 1900.";
  return null;
}

/** Whole years between a YYYY-MM-DD date of birth and `now`. */
export function ageOn(dateOfBirth: string, now: Date = new Date()): number | null {
  const dob = parseIsoDate(dateOfBirth);
  if (!dob) return null;
  let age = now.getFullYear() - dob.year;
  const month = now.getMonth() + 1;
  if (month < dob.month || (month === dob.month && now.getDate() < dob.day)) age -= 1;
  return age;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** e.g. "23 Apr 1985" — unambiguous regardless of locale. */
export function formatDate(value: string): string {
  const parsed = parseIsoDate(value.slice(0, 10));
  if (!parsed) return value;
  return `${parsed.day} ${MONTHS[parsed.month - 1]} ${parsed.year}`;
}

/** An ISO timestamp in local time, e.g. "23 Apr 2026, 06:05". */
export function formatDateTime(value: string): string {
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}, ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
