// Pure formatting helpers. No DOM. Money is integer cents and is formatted with integer arithmetic only:
// no division that can yield a fraction, and no floating-point formatting.

export const UNKNOWN = "Unknown";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const WEEKDAYS_LONG = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"];
const DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/;
const TS_RE = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})Z$/;

export function isInt(v) {
  return Number.isSafeInteger(v);
}

function pad2(n) {
  return n < 10 ? `0${n}` : `${n}`;
}

function group3(digits) {
  let out = "";
  for (let i = 0; i < digits.length; i++) {
    if (i > 0 && (digits.length - i) % 3 === 0) out += ",";
    out += digits[i];
  }
  return out;
}

// 123456 -> "$1,234.56". null, undefined or anything that is not a safe integer -> "Unknown" (never "$0.00").
export function formatCents(cents) {
  if (!isInt(cents)) return UNKNOWN;
  const negative = cents < 0;
  const abs = negative ? -cents : cents;
  const rem = abs % 100;
  const dollars = (abs - rem) / 100; // exact: abs - rem is a multiple of 100
  return `${negative ? "-" : ""}$${group3(String(dollars))}.${pad2(rem)}`;
}

// Whole dollars without ".00", for compact labels such as the monthly cap.
export function formatCentsShort(cents) {
  if (!isInt(cents)) return UNKNOWN;
  return cents % 100 === 0 ? formatCents(cents).replace(/\.00$/, "") : formatCents(cents);
}

// 3500 -> "35%", 1250 -> "12.5%", 1205 -> "12.05%". Basis points are integers.
export function formatBps(bps) {
  if (!isInt(bps)) return UNKNOWN;
  const negative = bps < 0;
  const abs = negative ? -bps : bps;
  const rem = abs % 100;
  const whole = (abs - rem) / 100;
  let frac = "";
  if (rem !== 0) frac = rem % 10 === 0 ? `.${(rem - (rem % 10)) / 10}` : `.${pad2(rem)}`;
  return `${negative ? "-" : ""}${whole}${frac}%`;
}

// Difference of two bps values the snapshot already gives, for display only: "+2.5 points", "-1 point", "0 points".
export function formatDriftBps(committedBps, targetBps) {
  if (!isInt(committedBps) || !isInt(targetBps)) return UNKNOWN;
  const d = committedBps - targetBps;
  if (d === 0) return "0 points";
  const text = formatBps(d < 0 ? -d : d).replace("%", "");
  return `${d > 0 ? "+" : "-"}${text} ${text === "1" ? "point" : "points"}`;
}

export function parseDate(iso) {
  if (typeof iso !== "string") return null;
  const m = DATE_RE.exec(iso);
  if (!m) return null;
  const y = Number(m[1]), mo = Number(m[2]), d = Number(m[3]);
  const probe = new Date(Date.UTC(y, mo - 1, d));
  if (probe.getUTCFullYear() !== y || probe.getUTCMonth() !== mo - 1 || probe.getUTCDate() !== d) return null;
  return { y, mo, d, weekday: probe.getUTCDay() };
}

const DAY_MS = 86400000;

// ISO 8601 week of a "YYYY-MM-DD" date: "2026-03-04" -> "2026-W10". The week belongs to the year of its
// Thursday. Integer arithmetic only (UTC midnights are whole multiples of a day). null if unparsable.
export function isoWeek(iso) {
  const p = parseDate(iso);
  if (!p) return null;
  const dow = p.weekday === 0 ? 7 : p.weekday; // Mon 1 .. Sun 7
  const thursday = Date.UTC(p.y, p.mo - 1, p.d) + (4 - dow) * DAY_MS;
  const year = new Date(thursday).getUTCFullYear();
  const days = (thursday - Date.UTC(year, 0, 1)) / DAY_MS; // whole days: both are UTC midnights
  const week = 1 + (days - (days % 7)) / 7;
  return `${year}-W${pad2(week)}`;
}

// "2026-03-09" -> "9 Mar 2026"; withWeekday -> "Mon 9 Mar 2026".
export function formatDate(iso, withWeekday = false) {
  const p = parseDate(iso);
  if (!p) return UNKNOWN;
  return `${withWeekday ? `${WEEKDAYS[p.weekday]} ` : ""}${p.d} ${MONTHS[p.mo - 1]} ${p.y}`;
}

// "2026-03-02" -> "2 Mar" (chart labels; the year is in the table beside it)
export function formatDayMonth(iso) {
  const p = parseDate(iso);
  return p ? `${p.d} ${MONTHS[p.mo - 1]}` : UNKNOWN;
}

// "2026-03-04T15:00:00Z" -> "4 Mar 2026, 15:00 UTC"
export function formatTimestamp(iso) {
  if (typeof iso !== "string") return UNKNOWN;
  const m = TS_RE.exec(iso);
  if (!m || !parseDate(iso.slice(0, 10))) return UNKNOWN;
  return `${formatDate(iso.slice(0, 10))}, ${m[4]}:${m[5]} UTC`;
}

export function weekdayName(n) {
  return isInt(n) && n >= 0 && n < WEEKDAYS_LONG.length ? WEEKDAYS_LONG[n] : UNKNOWN;
}

function plural(n, one, many) {
  return `${n} ${n === 1 ? one : many}`;
}

// Whole seconds -> "just now", "5 minutes ago", "3 hours ago", "2 days ago".
export function formatAge(seconds) {
  if (!isInt(seconds)) return UNKNOWN;
  const s = seconds < 0 ? 0 : seconds;
  if (s < 60) return "just now";
  if (s < 3600) return `${plural((s - (s % 60)) / 60, "minute", "minutes")} ago`;
  if (s < 86400) return `${plural((s - (s % 3600)) / 3600, "hour", "hours")} ago`;
  return `${plural((s - (s % 86400)) / 86400, "day", "days")} ago`;
}

export function formatDays(n) {
  return isInt(n) && n >= 0 ? plural(n, "day", "days") : UNKNOWN;
}

// Whole seconds between a server ISO timestamp and `nowMs` (clamped at 0). null if unparsable.
export function secondsSince(iso, nowMs) {
  if (typeof iso !== "string" || !TS_RE.test(iso)) return null;
  const then = Date.parse(iso);
  if (!Number.isFinite(then)) return null;
  const diff = nowMs - then;
  return diff <= 0 ? 0 : (diff - (diff % 1000)) / 1000;
}

export function formatCount(n) {
  return isInt(n) && n >= 0 ? group3(String(n)) : UNKNOWN;
}
