// TT-20b: files on the site, the store's half: the comment box's tray per task (the files
// waiting to go with the next comment, like the text in store.commentDrafts), its notes (a file
// refused before it went, or by the server, named with the reason), the question over 5 MB, the
// task-level upload of a pasted picture waiting for that question, and the lightbox (TT-48: part
// of store.js). The Files themselves stay out of the reactive store (a proxy is not a Blob): the
// tray keeps each one's key, name, size and preview URL, `held` the File.
import { admit, isBig, isImage, refusedName } from '../files.js';
import { store } from './state.js';

const held = new Map(); // a tray item's or a waiting upload's key -> its File
let seq = 0;

function nextKey() {
  seq += 1;
  return `f${seq}`;
}

function previewOf(file) {
  try {
    return URL.createObjectURL(file);
  } catch {
    return null; // no preview: the item shows as a chip
  }
}

function revoke(url) {
  if (!url) return;
  try {
    URL.revokeObjectURL(url);
  } catch {
    /* already gone */
  }
}

// The tray of task `id` (an empty one when it has none; never made on a read).
export function trayOf(id) {
  return store.trays[id] || { items: [], notes: [], ask: false };
}

function ensureTray(id) {
  if (!store.trays[id]) store.trays[id] = { items: [], notes: [], ask: false };
  return store.trays[id];
}

function forgetIfEmpty(id) {
  const tray = store.trays[id];
  if (tray && !tray.items.length && !tray.notes.length) delete store.trays[id];
}

// Files for the comment box of task `id` (the paperclip, a paste, a drop): the ones the server
// would take join the tray (a picture with its preview), the others become its notes. The notes
// of an earlier add go; the question over 5 MB is asked again at the next send.
export function addToTray(id, files) {
  const tray = ensureTray(id);
  const bytes = tray.items.reduce((sum, item) => sum + item.size, 0);
  const { take, refused } = admit(files, { count: tray.items.length, bytes });
  for (const file of take) {
    const key = nextKey();
    held.set(key, file);
    const image = isImage(file);
    tray.items.push({ key, name: file.name, size: file.size, type: file.type, image, big: isBig(file), url: image ? previewOf(file) : null });
  }
  tray.notes = refused.map((note) => ({ key: nextKey(), ...note }));
  tray.ask = false;
  forgetIfEmpty(id);
  return take.length;
}

// The x of a tray item.
export function removeFromTray(id, key) {
  const tray = store.trays[id];
  if (!tray) return;
  const item = tray.items.find((one) => one.key === key);
  if (item) revoke(item.url);
  held.delete(key);
  tray.items = tray.items.filter((one) => one.key !== key);
  if (!tray.items.some((one) => one.big)) tray.ask = false;
  forgetIfEmpty(id);
}

// The x of a note.
export function dropNote(id, key) {
  const tray = store.trays[id];
  if (!tray) return;
  tray.notes = tray.notes.filter((note) => note.key !== key);
  forgetIfEmpty(id);
}

// The files a send takes, in the tray's order, with their keys (so the answer removes only them).
export function trayFiles(id) {
  const items = trayOf(id).items;
  return { keys: items.map((item) => item.key), files: items.map((item) => held.get(item.key)).filter(Boolean) };
}

// Whether a send must ask first: a file over 5 MB is in the tray and the question was not
// shown for it yet. Asking puts the question up (the tray's `ask`); its Send sends.
export function askBeforeSend(id) {
  const tray = store.trays[id];
  if (!tray || tray.ask || !tray.items.some((item) => item.big)) return false;
  tray.ask = true;
  return true;
}

export function dismissAsk(id) {
  const tray = store.trays[id];
  if (tray) tray.ask = false;
}

// After a comment with files was posted: the sent files leave the tray (their previews
// revoked); files added while it was on its way stay.
export function clearSent(id, keys) {
  const tray = store.trays[id];
  if (!tray) return;
  for (const item of tray.items) {
    if (!keys.includes(item.key)) continue;
    revoke(item.url);
    held.delete(item.key);
  }
  tray.items = tray.items.filter((item) => !keys.includes(item.key));
  tray.notes = [];
  tray.ask = false;
  forgetIfEmpty(id);
}

// The server refused a send with files (400 / 413 / 507): the tray stays and says which file
// and why (the server's message names the file; one file sent is that one).
export function noteRefusal(id, err, files, reason) {
  const tray = ensureTray(id);
  const names = (files || []).map((file) => file.name);
  const name = refusedName(err && err.message, names) || (names.length === 1 ? names[0] : '');
  tray.notes = [{ key: nextKey(), name, reason }];
  tray.ask = false;
}

// The drawer closed or moved to another task: its tray keeps the files, the previews go (made
// again by `showTray` when the drawer comes back to it).
export function releaseTray(id) {
  const tray = store.trays[id];
  if (!tray) return;
  for (const item of tray.items) {
    revoke(item.url);
    item.url = null;
  }
}

export function showTray(id) {
  const tray = store.trays[id];
  if (!tray) return;
  for (const item of tray.items) {
    if (item.image && !item.url && held.has(item.key)) item.url = previewOf(held.get(item.key));
  }
}

// ---------------------------------------------------------------- a picture pasted in the description

// A task-level upload waiting for the question over 5 MB (the description's paste; there is no
// tray there): store.fileAsks[id] = { keys, names }. `holdUpload` keeps the files, `takeUpload`
// hands them back (the question's Send) or drops them (its Cancel).
export function holdUpload(id, files) {
  const keys = files.map((file) => {
    const key = nextKey();
    held.set(key, file);
    return key;
  });
  store.fileAsks[id] = { keys, names: files.map((file) => file.name), sizes: files.map((file) => file.size) };
}

export function takeUpload(id) {
  const ask = store.fileAsks[id];
  if (!ask) return [];
  delete store.fileAsks[id];
  const files = ask.keys.map((key) => held.get(key)).filter(Boolean);
  for (const key of ask.keys) held.delete(key);
  return files;
}

// ---------------------------------------------------------------- the lightbox

// Opened on the open task's picture `index` (files.js `taskImages`); `back` is the thumbnail
// that opened it (a selector), where the focus returns when it closes.
export function openLightbox(index, back) {
  store.lightbox = { index, back };
}

export function closeLightbox({ focus = true } = {}) {
  const box = store.lightbox;
  store.lightbox = null;
  if (!focus || !box || !box.back) return;
  window.setTimeout(() => {
    const el = document.querySelector(box.back);
    if (el && el.focus) el.focus({ preventScroll: true });
  }, 0);
}
