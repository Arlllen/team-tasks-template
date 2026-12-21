// tasks CLI: deadlines: DD.MM.YYYY, YYYY-MM-DD and DD.MM in, DD.MM.YYYY out.

import { nonEmpty } from './config.mjs';
import { UsageError } from './errors.mjs';

// -------------------------------------------------------------------- dates

// The API speaks YYYY-MM-DD, people write DD.MM.YYYY: --deadline takes both
// (and DD.MM) and sends YYYY-MM-DD; human output prints DD.MM.YYYY.
const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})$/;
const DATE_HINT = 'write DD.MM.YYYY (e.g. 30.01.2030) or YYYY-MM-DD (e.g. 2030-01-30)';

function isRealDay(year, month, day) {
  const leap = (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0;
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  return year >= 1 && month >= 1 && month <= 12 && day >= 1 && day <= days[month - 1];
}

function isoDate(year, month, day) {
  const two = (n) => String(n).padStart(2, '0');
  return `${String(year).padStart(4, '0')}-${two(month)}-${two(day)}`;
}

// Today's local date as [year, month, day]. TASKS_TODAY=YYYY-MM-DD pins it:
// the tests use it to check DD.MM on fixed calendars.
function today() {
  const pinned = process.env.TASKS_TODAY;
  if (nonEmpty(pinned)) {
    const m = ISO_DATE.exec(pinned);
    if (!m || !isRealDay(+m[1], +m[2], +m[3])) {
      throw new UsageError(`TASKS_TODAY must be a date YYYY-MM-DD, got "${pinned}"`);
    }
    return [+m[1], +m[2], +m[3]];
  }
  const now = new Date();
  return [now.getFullYear(), now.getMonth() + 1, now.getDate()];
}

// A full date as written, YYYY-MM-DD or DD.MM.YYYY (one-digit day and month
// in the dotted form), as [year, month, day]; null for anything else.
function fullDate(value) {
  let m = ISO_DATE.exec(value);
  if (m) return [+m[1], +m[2], +m[3]];
  m = /^(\d{1,2})\.(\d{1,2})\.(\d{4})$/.exec(value);
  return m ? [+m[3], +m[2], +m[1]] : null;
}

// --deadline DATE -> "YYYY-MM-DD" for the API, or null for "none" where
// `none` is allowed (update). DATE is DD.MM.YYYY, YYYY-MM-DD, or DD.MM: the
// next such day counting from today (today included), this year or next. The
// dotted forms take one-digit days and months. A malformed or impossible date
// (31.02.2030) is a usage error, raised before config and any request.
function parseDeadline(raw, { none = false } = {}) {
  const value = raw.trim();
  if (none && value === 'none') return null;
  const hint = none ? `${DATE_HINT}, or none to clear it` : DATE_HINT;
  const fail = (why) => new UsageError(`--deadline "${raw}" ${why}: ${hint}`);
  let m;
  const full = fullDate(value);
  if (full) {
    if (!isRealDay(...full)) throw fail('is not a real day');
    return isoDate(...full);
  }
  m = /^(\d{1,2})\.(\d{1,2})$/.exec(value);
  if (!m) throw fail('is not a date');
  const [day, month] = [+m[1], +m[2]];
  // 2000 is a leap year, so 29.02 gets past this line and is placed below.
  if (!isRealDay(2000, month, day)) throw fail('is not a real day');
  const [year, thisMonth, thisDay] = today();
  const ahead = month > thisMonth || (month === thisMonth && day >= thisDay);
  for (const y of ahead ? [year, year + 1] : [year + 1]) {
    if (isRealDay(y, month, day)) return isoDate(y, month, day);
  }
  throw fail(`has no next occurrence in ${year} or ${year + 1}`);
}

// A deadline for people: YYYY-MM-DD -> DD.MM.YYYY; anything else as sent.
function deadlineText(value) {
  const m = typeof value === 'string' ? ISO_DATE.exec(value) : null;
  return m ? `${m[3]}.${m[2]}.${m[1]}` : value;
}

// ------------------------------------------------------------ weeks (TT-64)

// A day given to load --week / --from / --to -> "YYYY-MM-DD": DD.MM.YYYY or
// YYYY-MM-DD, as --deadline takes them (no DD.MM: a week is named in full). A
// malformed or impossible day is a usage error, raised before any request.
function parseDay(raw, flag) {
  const value = String(raw).trim();
  const full = fullDate(value);
  if (!full) throw new UsageError(`${flag} "${raw}" is not a date: ${DATE_HINT}`);
  if (!isRealDay(...full)) throw new UsageError(`${flag} "${raw}" is not a real day: ${DATE_HINT}`);
  return isoDate(...full);
}

// Calendar arithmetic on "YYYY-MM-DD" (in UTC: no clock, no daylight saving).
function shiftDays(iso, n) {
  const [year, month, day] = iso.split('-').map(Number);
  const moved = new Date(Date.UTC(year, month - 1, day + n));
  return isoDate(moved.getUTCFullYear(), moved.getUTCMonth() + 1, moved.getUTCDate());
}

// The Monday of the week a day falls in: the team's weeks run Monday to Sunday.
function mondayOf(iso) {
  const [year, month, day] = iso.split('-').map(Number);
  return shiftDays(iso, -((new Date(Date.UTC(year, month - 1, day)).getUTCDay() + 6) % 7));
}

// A period for people: "22-28.09.2026", "29.09-05.10.2026", "29.12.2025-04.01.2026".
function periodText(from, to) {
  const a = ISO_DATE.exec(String(from));
  const b = ISO_DATE.exec(String(to));
  if (!a || !b) return `${from}-${to}`;
  if (a[1] !== b[1]) return `${a[3]}.${a[2]}.${a[1]}-${b[3]}.${b[2]}.${b[1]}`;
  const head = a[2] === b[2] ? a[3] : `${a[3]}.${a[2]}`;
  return `${head}-${b[3]}.${b[2]}.${b[1]}`;
}

// ------------------------------------------------------------ Kyiv days (TT-21)

// A UTC timestamp's day in Kyiv as DD.MM.YYYY: the day the server counts find's --since /
// --until in. An older ICU knows the zone only by its old name; without either, UTC.
const KYIV_ZONES = ['Europe/Kyiv', 'Europe/Kiev', 'UTC'];
let kyivFormat = null;

function kyivFormatter() {
  for (const timeZone of KYIV_ZONES) {
    if (kyivFormat) break;
    try {
      kyivFormat = new Intl.DateTimeFormat('en-GB', { timeZone, year: 'numeric', month: '2-digit', day: '2-digit' });
    } catch {
      // this ICU does not know the name: the next one
    }
  }
  return kyivFormat;
}

function kyivDay(value) {
  const moment = new Date(value);
  if (typeof value !== 'string' || Number.isNaN(moment.getTime())) return String(value);
  const parts = Object.fromEntries(kyivFormatter().formatToParts(moment).map((part) => [part.type, part.value]));
  return `${parts.day}.${parts.month}.${parts.year}`;
}

// TT-68: the day and the time in Kyiv, "25.09.2026 15:20" (the admin trail's lines).
let kyivTimeFormat = null;

function kyivDayTime(value) {
  const moment = new Date(value);
  if (typeof value !== 'string' || Number.isNaN(moment.getTime())) return String(value);
  for (const timeZone of KYIV_ZONES) {
    if (kyivTimeFormat) break;
    try {
      kyivTimeFormat = new Intl.DateTimeFormat('en-GB', { timeZone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
    } catch {
      // this ICU does not know the name: the next one
    }
  }
  const parts = Object.fromEntries(kyivTimeFormat.formatToParts(moment).map((part) => [part.type, part.value]));
  return `${kyivDay(value)} ${parts.hour}:${parts.minute}`;
}

export {
  deadlineText,
  kyivDay,
  kyivDayTime,
  mondayOf,
  parseDay,
  parseDeadline,
  periodText,
  shiftDays,
};
