// tasks CLI: files (TT-20a): attach files to a task, the files of a comment, download
// one. The server takes a file up to 15 MB, 10 files and 32 MB in one request; the
// CLI checks the same before sending (exit 2, nothing sent) and asks for --big over
// 5 MB (the owner: "our server is weak").

import { readFile, stat, writeFile } from 'node:fs/promises';
import { basename, join, resolve } from 'node:path';

import { checkKey, createOnce, expectObject, listFrom, request, SHAPES } from './api.mjs';
import { parseId } from './args.mjs';
import { UsageError } from './errors.mjs';
import { formatSize, out, printJson } from './format.mjs';

const MB = 1024 * 1024;
// The server's limits (docs/API.md, Files) and the speed bump the clients keep.
const FILE_MAX = 15 * MB;
const FILE_BUMP = 5 * MB;
const FILES_MAX = 10;
const REQUEST_MAX = 32 * MB;
// What a multipart part costs besides its bytes (its headers and boundary): room kept
// under the request's cap.
const PART_OVERHEAD = 512;

// The files of --file / attach, checked before anything is sent: each one there and a
// file, not empty, at most 15 MB, over 5 MB only with --big; at most 10, 32 MB together.
async function readFiles(paths, { big = false, text = '' } = {}) {
  if (paths.length > FILES_MAX) {
    throw new UsageError(`at most ${FILES_MAX} files in one request, got ${paths.length}: send them in parts`);
  }
  const files = [];
  let total = Buffer.byteLength(text, 'utf8');
  for (const path of paths) {
    let info;
    try {
      info = await stat(path);
    } catch (err) {
      throw new UsageError(`cannot read "${path}": ${err.code === 'ENOENT' ? 'no such file' : err.message}`);
    }
    if (!info.isFile()) throw new UsageError(`"${path}" is not a file`);
    if (info.size === 0) throw new UsageError(`"${path}" is empty: nothing to send`);
    if (info.size > FILE_MAX) {
      throw new UsageError(`"${path}" is ${formatSize(info.size)}, over 15 MB: compress it as you like, the server does not take it`);
    }
    if (info.size > FILE_BUMP && !big) {
      throw new UsageError(
        `"${path}" is ${formatSize(info.size)}: our server is weak: sure you want to send a file over 5 MB? repeat with --big`,
      );
    }
    total += info.size + PART_OVERHEAD;
    files.push({ path, name: basename(path), size: info.size });
  }
  if (total > REQUEST_MAX) {
    throw new UsageError(`these files are ${formatSize(total)} together, over the 32 MB of one request: send them in parts`);
  }
  for (const file of files) {
    try {
      // Node 18 has no fs.openAsBlob and no File: a Blob of the bytes, named by the form.
      file.blob = new Blob([await readFile(file.path)]);
    } catch (err) {
      throw new UsageError(`cannot read "${file.path}": ${err.message}`);
    }
  }
  return files;
}

// A FormData of the files (`files` parts) and, for a comment, its text (`body`).
function formOf(files, text) {
  const form = new FormData();
  if (text !== undefined) form.append('body', text);
  for (const file of files) form.append('files', file.blob, file.name);
  return form;
}

// ------------------------------------------------------------------- attach

async function cmdAttach(ctx) {
  const id = parseId(ctx.args[0]);
  const paths = ctx.args.slice(1);
  if (ctx.values['idempotency-key'] !== undefined) checkKey(ctx.values['idempotency-key']);
  const files = await readFiles(paths, { big: ctx.values.big === true });
  const cfg = ctx.config();
  const path = `/api/tasks/${id}/attachments`;
  const reply = await createOnce(ctx, cfg, path, undefined, { form: formOf(files) });
  const attached = listFrom(reply, 'attachments', SHAPES.attachment);
  if (ctx.json) return printJson(reply);
  const fresh = attached.filter((a) => a.existing !== true).length;
  const lines = [`attached ${fresh} file${fresh === 1 ? '' : 's'} to task #${id}`, `${cfg.url}/?task=${id}`];
  for (const a of attached) {
    const already = a.existing === true ? ', the task has it already' : '';
    lines.push(`#${a.id} ${a.filename} (${formatSize(a.size)}${already}) ${cfg.url}${a.url}`);
  }
  out(lines.join('\n'));
}

// A comment with files (`comment ID [TEXT] --file PATH`, commands_write.mjs): the
// multipart POST, its answer a Comment with its `attachments`.
async function postCommentFiles(ctx, cfg, id, text, paths) {
  const files = await readFiles(paths, { big: ctx.values.big === true, text: text ?? '' });
  const path = `/api/tasks/${id}/comments`;
  const reply = await createOnce(ctx, cfg, path, undefined, { form: formOf(files, text) });
  const comment = expectObject(reply, SHAPES.comment, `POST ${path}`);
  if (comment.attachments !== undefined) listFrom(comment, 'attachments', SHAPES.attachment);
  return comment;
}

// ----------------------------------------------------------------- download

// ATTACHMENT_ID: 31, #31, or the file's url (.../files/31).
function parseFileId(raw) {
  const text = String(raw).trim();
  const match = /^#?([1-9][0-9]*)$/.exec(text) ?? /\/files\/([1-9][0-9]*)\/?$/.exec(text);
  if (!match || !Number.isSafeInteger(Number(match[1]))) {
    throw new UsageError(`ATTACHMENT_ID must be a file's id (31, #31) or its url (.../files/31), got "${raw}"`);
  }
  return Number(match[1]);
}

// The name the server gave (Content-Disposition, `filename*` first) as a plain file
// name for this disk: the last segment, no control character, none of < > : " | ? *,
// no dot or space at either end, never a device name; else `file-<id>`.
function safeName(disposition, id) {
  let name = '';
  const star = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(disposition ?? '');
  const plain = /filename\s*=\s*"([^"]*)"/i.exec(disposition ?? '');
  try {
    name = star ? decodeURIComponent(star[1].trim()) : plain ? plain[1] : '';
  } catch {
    name = plain ? plain[1] : '';
  }
  name = name.split(/[/\\]/).pop() ?? '';
  name = name.replace(/[\x00-\x1f\x7f<>:"|?*]/g, '_').replace(/^[\s.]+|[\s.]+$/g, '');
  if (/^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\.|$)/i.test(name)) name = `_${name}`;
  return name || `file-${id}`;
}

async function isDirectory(path) {
  try {
    return (await stat(path)).isDirectory();
  } catch {
    return false;
  }
}

async function cmdDownload(ctx) {
  const id = parseFileId(ctx.args[0]);
  const cfg = ctx.config();
  // download=1: the bytes as stored (an HTML file opened without it is the site's page around it)
  const path = `/files/${id}?download=1`;
  const { bytes, headers } = await request(cfg, 'GET', path, { raw: true });
  const name = safeName(headers.get('content-disposition'), id);
  const outArg = ctx.values.out;
  let target;
  if (outArg === undefined) target = resolve(name);
  else if (await isDirectory(outArg)) target = join(resolve(outArg), name);
  else target = resolve(outArg);
  try {
    // "wx": never over a file that is there (the check and the write are one step)
    await writeFile(target, bytes, { flag: 'wx' });
  } catch (err) {
    if (err.code === 'EEXIST') {
      throw new UsageError(`"${target}" exists: nothing written; give another path with --out PATH`);
    }
    throw new UsageError(`cannot write "${target}": ${err.message}`);
  }
  const mime = (headers.get('content-type') ?? '').split(';')[0].trim() || null;
  if (ctx.json) return printJson({ id, path: target, filename: name, mime, size: bytes.length });
  out(`saved #${id} ${name} (${formatSize(bytes.length)}${mime ? `, ${mime}` : ''}) to ${target}`);
}

export {
  cmdAttach,
  cmdDownload,
  FILE_BUMP,
  FILE_MAX,
  parseFileId,
  postCommentFiles,
  readFiles,
  safeName,
};
