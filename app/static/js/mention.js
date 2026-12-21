// Mentions (TT-35): `@username` in a description or a comment names a teammate.
// The server reads the texts (app/mentions.py) and answers who a text names
// (`mentions` on a task and on a comment); this module draws those people as
// chips and helps type a handle. No DOM, no Vue: tests/js/mention.test.mjs
// imports it directly.
//
// A handle's edges are the server's: `@` and a run of ASCII letters, digits and
// `_`; not right after a letter, a digit, `_`, `@`, `/`, `\` or a backtick (an
// email address, a path, `_@ann_`); not when the run goes on with a letter or a
// digit of any script, `@`, or `.` / `-` and a word character (`@ann.com`).
// Code spans, links and URLs never reach it: markdown.js holds them first. A
// handle becomes a chip only when the text's `mentions` name that username (any
// case), so an unknown handle, or one the server did not take, stays text.
import { avatarSrc, discOf, initials, peopleMatch } from './format.js';

export const HANDLE_RE = /(?<![\p{L}\p{N}_@/\\`])@([A-Za-z0-9_]+)(?![\p{L}\p{N}_@]|[.-][\p{L}\p{N}_])/gu;

// The handle being typed right before the caret: `@` at a place a handle may
// start, then the letters so far.
const TYPING_RE = /(?<![\p{L}\p{N}_@/\\`])@([A-Za-z0-9_]*)$/u;

const ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
const esc = (text) => String(text).replace(/[&<>"']/g, (ch) => ESCAPES[ch]);

// One chip: the person's disc (the photo over the initials, so a photo that
// fails to load leaves the initials) and the name the board calls them by; the
// @username on hover. Ink on the chip surface, no gradient (app.css .tt-mention).
// The initials are drawn from `data-initials` by the stylesheet, so a copied
// text reads "Anna", not "AKAnna".
export function chipHtml(person, label, known) {
  const photo = avatarSrc(person, known);
  const img = photo ? `<img class="tt-disc-img" src="${esc(photo)}" alt="">` : '';
  return (
    `<span class="tt-mention" data-user="${Number(person.id)}" title="@${esc(person.username)}">` +
    `<span class="tt-disc tt-mention-disc" data-disc="${discOf(person.id)}" data-initials="${esc(initials(person.name))}" aria-hidden="true">${img}</span>` +
    `<span class="tt-mention-name">${esc(label)}</span></span>`
  );
}

// The chips of the people a text names: lower-case username -> chip HTML.
// `label(person)` is the name shown, `known(person)` what /api/users said about
// the photo (format.js `avatarSrc`).
export function mentionChips(people, { label = (person) => person.name, known = () => undefined } = {}) {
  const chips = new Map();
  for (const person of people || []) {
    if (!person || person.id == null || !person.username) continue;
    const key = String(person.username).toLowerCase();
    if (!chips.has(key)) chips.set(key, chipHtml(person, label(person) || person.name || '', known(person)));
  }
  return chips;
}

// Every handle of `text` that `chips` knows, replaced by `hold(chip)` (a
// placeholder the caller restores after escaping); the rest as it was.
export function replaceHandles(text, chips, hold) {
  const value = String(text);
  if (!chips || !chips.size || !value.includes('@')) return value;
  return value.replace(HANDLE_RE, (match, name) => {
    const chip = chips.get(name.toLowerCase());
    return chip ? hold(chip) : match;
  });
}

// ---------------------------------------------------------------- the typeahead

// The handle being typed: { start (the index of its `@`), query } when the
// caret stands right after `@` and the letters of a handle; else null.
export function mentionQuery(text, caret) {
  const before = String(text || '').slice(0, Math.max(0, caret));
  const match = TYPING_RE.exec(before);
  return match ? { start: match.index, query: match[1] } : null;
}

// Who the typeahead offers for `query`: the team (GET /api/users: active people
// and pending teammates) with a username, matched like the people menu (the
// start of a name, a word of it, the label or the @username; format.js
// `peopleMatch`), in the list's order, at most `limit`.
export function mentionOptions(users, query, label = (user) => user.name, limit = 8) {
  return (users || []).filter((user) => user && user.username && peopleMatch(user, query, label(user))).slice(0, limit);
}

// `text` with the typed handle (from `start` to the end of the handle's letters
// around the caret) replaced by `@username` and a space unless one follows (or
// the end of a sentence), and where the caret goes.
export function insertMention(text, start, caret, username) {
  const value = String(text || '');
  const tail = /^[A-Za-z0-9_]*/.exec(value.slice(caret))[0].length;
  const rest = value.slice(caret + tail);
  const handle = `@${username}`;
  const space = /^[\s.,;:!?)\]]/.test(rest) ? '' : ' ';
  return { text: value.slice(0, start) + handle + space + rest, caret: start + handle.length + space.length };
}
