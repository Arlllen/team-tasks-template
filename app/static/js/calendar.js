// Pure calendar helpers of the date picker (TT-23): the month grid (Monday
// first), day arithmetic on ISO dates, and the typed European date. No DOM,
// no Vue: tests/js/dashboard.test.mjs imports this file directly. Every date
// here is a calendar date "YYYY-MM-DD" (the wire format); local time only.
import { pad } from './format.js';

function isoOf(year, month, day) {
  return `${year}-${pad(month)}-${pad(day)}`;
}

function daysIn(year, month) {
  return new Date(year, month, 0).getDate(); // month is 1-12
}

// { year, month (1-12), day } of an ISO date, or null.
export function partsOf(iso) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ''));
  if (!match) return null;
  return { year: Number(match[1]), month: Number(match[2]), day: Number(match[3]) };
}

// A real calendar date (no 31.02, no month 13).
export function validDate(year, month, day) {
  return (
    Number.isInteger(year) && year >= 1000 && year <= 9999 &&
    Number.isInteger(month) && month >= 1 && month <= 12 &&
    Number.isInteger(day) && day >= 1 && day <= daysIn(year, month)
  );
}

export function addDays(iso, n) {
  const p = partsOf(iso);
  const date = new Date(p.year, p.month - 1, p.day + n);
  return isoOf(date.getFullYear(), date.getMonth() + 1, date.getDate());
}

// The same day n months away, clamped to the month's last day (31.01 + 1 = 28.02).
export function addMonths(iso, n) {
  const p = partsOf(iso);
  const first = new Date(p.year, p.month - 1 + n, 1);
  const year = first.getFullYear();
  const month = first.getMonth() + 1;
  return isoOf(year, month, Math.min(p.day, daysIn(year, month)));
}

// TT-64: the Monday of the week an ISO date falls in (the team's weeks run Monday to
// Sunday, as the server's `app/load.py` `week_of`); "" for no date.
export function mondayOf(iso) {
  const p = partsOf(iso);
  if (!p) return '';
  const weekday = (new Date(p.year, p.month - 1, p.day).getDay() + 6) % 7; // Monday = 0
  return addDays(iso, -weekday);
}

// Six weeks of seven days, Monday first, around the month: each day is
// { iso, day, inMonth }.
export function monthGrid(year, month) {
  const first = new Date(year, month - 1, 1);
  const lead = (first.getDay() + 6) % 7; // Monday = 0
  const weeks = [];
  for (let w = 0; w < 6; w += 1) {
    const week = [];
    for (let d = 0; d < 7; d += 1) {
      const date = new Date(year, month - 1, 1 - lead + w * 7 + d);
      week.push({
        iso: isoOf(date.getFullYear(), date.getMonth() + 1, date.getDate()),
        day: date.getDate(),
        inMonth: date.getMonth() === month - 1,
      });
    }
    weeks.push(week);
  }
  return weeks;
}

// What a person typed into a date field, read the European way:
// "25.09.2026", "5.9.2026", "25/09/2026", "25-09-2026" -> "2026-09-25";
// "25.09" -> this year's 25.09; "2026-09-25" (ISO) is accepted as well.
// Returns "" for an empty field (clears the date) and null when the text is
// not a real date.
export function parseDateInput(text, now = new Date()) {
  const raw = String(text || '').trim();
  if (!raw) return '';
  let match = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(raw);
  if (match) {
    const [year, month, day] = [Number(match[1]), Number(match[2]), Number(match[3])];
    return validDate(year, month, day) ? isoOf(year, month, day) : null;
  }
  match = /^(\d{1,2})[./-](\d{1,2})(?:[./-](\d{4}))?\.?$/.exec(raw);
  if (!match) return null;
  const day = Number(match[1]);
  const month = Number(match[2]);
  const year = match[3] ? Number(match[3]) : now.getFullYear();
  return validDate(year, month, day) ? isoOf(year, month, day) : null;
}
