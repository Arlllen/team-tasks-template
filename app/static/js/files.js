// TT-20b: files on the site, the pure half (no DOM, no Vue: `node --test tests/js/` imports
// it). The server decides (docs/API.md, Files); the page refuses early only what the server
// would refuse (over 15 MB, an empty file, a type not in the list, more than 10 files or 32 MB
// at a time) and asks once before it sends a file over 5 MB (docs/DECISIONS.md, Attachments).
// Here: those numbers and rules, a size in the person's language, the files a paste or a drop
// carries, a pasted screenshot's name, the server's refusal named by file, the lightbox's steps.
import { translate } from './i18n.js';
import { pad } from './format.js';

const MIB = 1024 * 1024;
export const FILE_MAX = 15 * MIB; // over it: 413 file_too_large
export const FILE_BIG = 5 * MIB; // over it: the page asks once before sending
export const FILES_MAX = 10; // per request
export const REQUEST_MAX = 32 * MIB; // per request's body

// The four types shown inline (the server's `is_image`), and every name the server takes.
export const IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/gif', 'image/webp'];
const IMAGE_EXTS = ['png', 'jpg', 'jpeg', 'jfif', 'gif', 'webp'];
const OTHER_EXTS = ['pdf', 'zip', 'docx', 'xlsx', 'pptx', 'mp4', 'mov', 'heic', 'txt', 'csv', 'md', 'html', 'htm'];
export const ACCEPTED_EXTS = [...IMAGE_EXTS, ...OTHER_EXTS];
// The file input's `accept`: `image/*` opens the phone's photos and camera; the rest by name.
export const ACCEPT = ['image/*', ...OTHER_EXTS.map((ext) => `.${ext}`)].join(',');

// A name's extension, lower case ('' when it has none).
export function extOf(name) {
  const found = /\.([^./\\]+)$/.exec(String(name || ''));
  return found ? found[1].toLowerCase() : '';
}

// A file on the page (a File, or its { name, type }) that shows as a picture.
export function isImage(file) {
  if (!file) return false;
  if (IMAGE_TYPES.includes(file.type)) return true;
  return !file.type && IMAGE_EXTS.includes(extOf(file.name));
}

// A stored file (the server's row) that is an HTML page: it opens in a new tab, in the
// server's sandbox (docs/API.md, Files); its download asks for `download=1`.
export function isPage(file) {
  return Boolean(file) && file.mime === 'text/html';
}

export function downloadUrl(url) {
  return `${url}?download=1`;
}

// Why the server would refuse this one file ('empty', 'tooBig', 'type'), or null. A name
// without an extension goes to the server, which reads the bytes.
export function refusal(file) {
  const size = Number(file && file.size) || 0;
  if (size <= 0) return 'empty';
  if (size > FILE_MAX) return 'tooBig';
  const ext = extOf(file.name);
  if (ext && !ACCEPTED_EXTS.includes(ext) && !IMAGE_TYPES.includes(file.type)) return 'type';
  return null;
}

export function isBig(file) {
  return (Number(file && file.size) || 0) > FILE_BIG;
}

// Files joining a tray that holds `count` files of `bytes` bytes: the ones taken in order,
// and the ones refused with their reason (their own, else more than 10, else over 32 MB).
export function admit(incoming, { count = 0, bytes = 0 } = {}) {
  const take = [];
  const refused = [];
  let n = count;
  let total = bytes;
  for (const file of incoming || []) {
    let reason = refusal(file);
    if (!reason && n >= FILES_MAX) reason = 'tooMany';
    if (!reason && total + file.size > REQUEST_MAX) reason = 'together';
    if (reason) {
      refused.push({ name: file.name, reason });
      continue;
    }
    take.push(file);
    n += 1;
    total += file.size;
  }
  return { take, refused };
}

// A size in the person's language: "340 B", "12 KB", "1.5 MB" / "1,5 МБ", "12 MB" (binary
// units, as the limits: the owner's "15 MB" is 15 MiB).
export function sizeText(bytes, lang = 'en') {
  const n = Math.max(0, Number(bytes) || 0);
  if (n < 1024) return translate(lang, 'size.b', { n });
  if (n < MIB) return translate(lang, 'size.kb', { n: Math.min(1023, Math.max(1, Math.round(n / 1024))) });
  const mb = n / MIB;
  const shown = new Intl.NumberFormat(lang, { maximumFractionDigits: mb < 10 ? 1 : 0 }).format(mb);
  return translate(lang, 'size.mb', { n: shown });
}

// The files a paste (`clipboardData`) or a drop (`dataTransfer`) carries, in order.
export function filesOf(transfer) {
  if (!transfer) return [];
  const listed = Array.from(transfer.files || []);
  if (listed.length) return listed;
  const out = [];
  for (const item of Array.from(transfer.items || [])) {
    if (!item || item.kind !== 'file') continue;
    const file = item.getAsFile();
    if (file) out.push(file);
  }
  return out;
}

// A paste's files, or [] for a text paste (left to the browser, unchanged). A paste carrying
// both text and a picture (cells copied from Excel, a Word paragraph) stays a text paste.
export function pastedFiles(clipboard) {
  const files = filesOf(clipboard);
  if (!files.length) return [];
  const text = clipboard && typeof clipboard.getData === 'function' ? clipboard.getData('text/plain') : '';
  return text ? [] : files;
}

// Does a drag carry files (a dragenter / dragover; its files are readable only on the drop)?
export function carriesFiles(transfer) {
  return Boolean(transfer) && Array.from(transfer.types || []).includes('Files');
}

// The name a pasted picture gets: browsers call every clipboard image "image.png", so it
// becomes "screenshot-2026-09-26-143005.png" (the local time); any other name stays.
export function pasteName(name, date = new Date()) {
  const found = /^image\.(png|jpe?g|gif|webp)$/i.exec(String(name || ''));
  if (!found) return name;
  const day = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  const time = `${pad(date.getHours())}${pad(date.getMinutes())}${pad(date.getSeconds())}`;
  return `screenshot-${day}-${time}.${found[1].toLowerCase()}`;
}

// A server's refusal of an upload (docs/API.md, Files) as the reason the tray names, or null
// for any other failure (a network error, a 5xx: the toast's).
const SERVER_REASONS = {
  file_too_large: 'tooBig',
  bad_file_type: 'type',
  empty_file: 'empty',
  request_too_large: 'together',
  storage_full: 'full',
};

export function serverReason(err) {
  if (!err) return null;
  if (err.code === 'bad_request' && err.status === 400 && /files/i.test(err.message || '')) return 'tooMany';
  return SERVER_REASONS[err.code] || null;
}

// The file a server's message names ("shot.png: over 15 MB: ..."): the longest of `names`
// the message holds, or null (a refusal of the whole request).
export function refusedName(message, names) {
  const text = String(message || '');
  const found = (names || []).filter((name) => name && text.includes(name));
  found.sort((a, b) => b.length - a.length);
  return found.length ? found[0] : null;
}

// The Idempotency-Key's slot body of a send with files: the text and each file's name, size
// and time, so a retry of the same send reuses its key (revision.js `createKey`).
export function sendPrint(text, files) {
  return { body: text, files: (files || []).map((file) => [file.name, file.size, file.lastModified || 0]) };
}

// ---------------------------------------------------------------- the lightbox

// The task's pictures in the lightbox's order: the task's own files first, then each
// comment's, in order (`task` is the drawer's detail).
export function taskImages(task) {
  if (!task) return [];
  const own = (task.attachments || []).filter((file) => file && file.is_image);
  const said = (task.comments || []).flatMap((comment) => (comment.attachments || []).filter((file) => file && file.is_image));
  return [...own, ...said];
}

// The picture a key moves to among `count` from `index`: Left / Right one step (no wrap),
// Home / End the first / the last; null for any other key.
export function imageStep(index, key, count) {
  if (!count) return null;
  const at = Math.min(Math.max(index, 0), count - 1);
  if (key === 'ArrowLeft') return Math.max(0, at - 1);
  if (key === 'ArrowRight') return Math.min(count - 1, at + 1);
  if (key === 'Home') return 0;
  if (key === 'End') return count - 1;
  return null;
}

// "2 / 5".
export function imageCounter(index, count) {
  return `${index + 1} / ${count}`;
}
