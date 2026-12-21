// A small, safe Markdown renderer for task descriptions (read-only view).
//
// Everything is HTML-escaped first; the only tags that come out are the ones
// built here: p, br, strong, em, code, pre, ul, ol, li, blockquote, a, and the
// checklist box's span (TT-33), and a mention's chip (TT-35, mention.js). Links
// keep only http(s) and mailto targets and open in a new tab with
// rel="noopener noreferrer". Headings render as a bold paragraph so the
// drawer keeps its quiet type ramp. tests/js/dashboard.test.mjs covers it.
//
// `chips` (TT-35): mention.js `mentionChips` of the text's `mentions`; a
// handle it knows, outside code, links and URLs, becomes the person's chip.
import { HANDLE_RE, replaceHandles } from './mention.js';

const ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };

export function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (ch) => ESCAPES[ch]);
}

function safeHref(url) {
  const trimmed = String(url).trim();
  return /^(https?:\/\/|mailto:)/i.test(trimmed) ? trimmed : null;
}

function link(href, labelHtml) {
  return `<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">${labelHtml}</a>`;
}

function emphasis(html) {
  return html
    .replace(/\*\*(?=\S)([^*]*?\S)\*\*/g, '<strong>$1</strong>')
    .replace(/__(?=\S)([^_]*?\S)__/gu, '<strong>$1</strong>')
    .replace(/(^|[^*\p{L}\p{N}])\*(?=\S)([^*]*?\S)\*(?![*\p{L}\p{N}])/gu, '$1<em>$2</em>')
    .replace(/(^|[^_\p{L}\p{N}])_(?=\S)([^_]*?\S)_(?![_\p{L}\p{N}])/gu, '$1<em>$2</em>');
}

// Inline markup of one line: code spans, links, bare URLs, mentions, bold, italic.
export function renderInline(raw, chips = null) {
  const held = [];
  const hold = (html) => {
    held.push(html);
    return `\u0000${held.length - 1}\u0000`;
  };
  let text = String(raw).replace(/\u0000/g, '');
  text = text.replace(/`([^`]+)`/g, (_m, code) => hold(`<code>${escapeHtml(code)}</code>`));
  text = text.replace(/\[([^\]\n]+)\]\(([^)\s]+)\)/g, (match, label, url) => {
    const href = safeHref(url);
    return href ? hold(link(href, emphasis(escapeHtml(label)))) : match;
  });
  // A placeholder (NUL, index, NUL) is never part of a bare URL.
  text = text.replace(/\bhttps?:\/\/[^\s<>"\u0000]*[^\s<>".,:;!?'")\]\u0000]/g, (url) =>
    hold(link(url, escapeHtml(url))),
  );
  // A placeholder is never a handle's letters, so a handle next to one still reads.
  text = replaceHandles(text, chips, hold);
  let html = emphasis(escapeHtml(text));
  // A held piece can itself hold placeholders (a code span inside a link
  // label): restore until none is left. Each pass resolves at least one level,
  // so this ends after at most held.length passes.
  for (let pass = 0; pass <= held.length && html.includes('\u0000'); pass += 1) {
    html = html.replace(/\u0000(\d+)\u0000/g, (_m, index) => held[Number(index)] ?? '');
  }
  return html.replace(/\u0000/g, '');
}

// A comment's body (TT-33, UX round 2 F13: "I pasted my Drive link in a
// comment and it isn't clickable"): escaped as text, then every http(s) run
// becomes a link that opens in a new tab; a run's trailing . , ; : ! ? ) stays
// outside it (the end of a sentence). Nothing else is interpreted: no
// Markdown, no HTML, no other scheme; but a mention (TT-35) outside the links
// is the person's chip (`chips`, as renderMarkdown takes them).
const URL_RUN = /https?:\/\/\S+/gi;
const URL_TAIL = /[.,;:!?)]+$/;

// A run of plain comment text: escaped, the handles `chips` knows as chips.
function plainText(text, chips) {
  if (!chips || !chips.size || !text.includes('@')) return escapeHtml(text);
  let html = '';
  let last = 0;
  for (const match of text.matchAll(HANDLE_RE)) {
    const chip = chips.get(match[1].toLowerCase());
    if (!chip) continue;
    html += escapeHtml(text.slice(last, match.index)) + chip;
    last = match.index + match[0].length;
  }
  return html + escapeHtml(text.slice(last));
}

export function linkifyComment(raw, chips = null) {
  const text = String(raw || '');
  let html = '';
  let last = 0;
  for (const match of text.matchAll(URL_RUN)) {
    const tail = URL_TAIL.exec(match[0]);
    const url = tail ? match[0].slice(0, -tail[0].length) : match[0];
    if (!/^https?:\/\/[^/\s]/i.test(url)) continue; // nothing after the scheme
    html += plainText(text.slice(last, match.index), chips) + link(url, escapeHtml(url));
    last = match.index + url.length;
  }
  return html + plainText(text.slice(last), chips);
}

const LIST_RE = /^\s*([-*+]|\d+[.)])\s+/;
// TT-33 (F13): a list item that starts with [ ], [x] or [X] is a checklist
// line: a read-only box glyph (nothing is clickable) with its state named.
const BOX_RE = /^\[( |x|X)\](?:\s+|$)/;
const BOX_LABELS = { open: 'not done', done: 'done' };

function listItem(text, boxes, chips) {
  const box = BOX_RE.exec(text);
  if (!box) return `<li>${renderInline(text, chips)}</li>`;
  const done = box[1] !== ' ';
  const label = escapeHtml(done ? boxes.done : boxes.open);
  return `<li class="tt-md-check" data-done="${done}"><span class="tt-md-box" role="img" aria-label="${label}">${done ? '☑' : '☐'}</span> ${renderInline(text.slice(box[0].length), chips)}</li>`;
}
const ORDERED_RE = /^\s*\d+[.)]\s+/;
const HEADING_RE = /^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/;
const FENCE_RE = /^\s*```/;
const QUOTE_RE = /^\s*>/;

function startsBlock(line) {
  return LIST_RE.test(line) || HEADING_RE.test(line) || FENCE_RE.test(line) || QUOTE_RE.test(line);
}

// `boxes`: the words a checklist box is named with ({ open, done }, the UI's language);
// `chips`: the mentions' chips (TT-35, see the top).
export function renderMarkdown(source, { boxes = BOX_LABELS, chips = null } = {}) {
  const lines = String(source || '')
    .replace(/\r\n?/g, '\n')
    .replace(/\u0000/g, '')
    .split('\n');
  const out = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i += 1;
      continue;
    }
    if (FENCE_RE.test(line)) {
      const code = [];
      i += 1;
      while (i < lines.length && !FENCE_RE.test(lines[i])) {
        code.push(lines[i]);
        i += 1;
      }
      i += 1;
      out.push(`<pre><code>${escapeHtml(code.join('\n'))}</code></pre>`);
      continue;
    }
    const heading = HEADING_RE.exec(line);
    if (heading) {
      out.push(`<p class="tt-md-h"><strong>${renderInline(heading[2], chips)}</strong></p>`);
      i += 1;
      continue;
    }
    if (LIST_RE.test(line)) {
      const tag = ORDERED_RE.test(line) ? 'ol' : 'ul';
      const items = [];
      while (i < lines.length && LIST_RE.test(lines[i])) {
        items.push(listItem(lines[i].replace(LIST_RE, ''), boxes, chips));
        i += 1;
      }
      out.push(`<${tag}>${items.join('')}</${tag}>`);
      continue;
    }
    if (QUOTE_RE.test(line)) {
      const quoted = [];
      while (i < lines.length && QUOTE_RE.test(lines[i])) {
        quoted.push(renderInline(lines[i].replace(/^\s*>\s?/, ''), chips));
        i += 1;
      }
      out.push(`<blockquote>${quoted.join('<br>')}</blockquote>`);
      continue;
    }
    const para = [];
    while (i < lines.length && lines[i].trim() && !startsBlock(lines[i])) {
      para.push(renderInline(lines[i].trim(), chips));
      i += 1;
    }
    out.push(`<p>${para.join('<br>')}</p>`);
  }
  return out.join('');
}
