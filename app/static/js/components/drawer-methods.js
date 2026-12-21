// TaskPanel's methods: the edits, the people, the comments, the pieces, delete
// (TT-48: part of components.js, the drawer's `methods`).
import { admit, carriesFiles, filesOf, isBig, pastedFiles, pasteName } from '../files.js';
import { remainingDraft, removeFocus } from '../format.js';
import { failureSpeaks, revisionAfterFailure, sendGeneration } from '../revision.js';
import {
  addComment,
  addPieceDraft,
  addToTray,
  askBeforeSend,
  attachFiles,
  clearSent,
  closeTask,
  deleteAttachment,
  dismissAsk,
  dropNote,
  dropPiecePeople,
  flashSaved,
  holdUpload,
  openLightbox,
  openTask,
  patchTask,
  personName,
  pickPiecePerson,
  pieceSlot,
  refreshDetail,
  removeFromTray,
  showError,
  store,
  t,
  takeUpload,
  trayFiles,
  toastRemoved,
} from '../store.js';
import { isPlainClick, toggleId } from './cells.js';
import { toggleMenu } from './popover.js';

// TT-20b: a picture pasted from the clipboard is named by the time it came ("image.png" for
// every one otherwise, files.js `pasteName`).
function named(file) {
  const name = pasteName(file.name);
  return name === file.name ? file : new File([file], name, { type: file.type, lastModified: file.lastModified });
}

// The drawer's own scroll to `el` (scrollIntoView would move the page and the table under the
// pointer too): its top at the top of the drawer's box, when the box scrolls.
function scrollDrawerTo(el) {
  const box = el.closest('.tt-drawer-body, .tt-msheet');
  if (box && box.scrollHeight > box.clientHeight + 1) box.scrollTop += el.getBoundingClientRect().top - box.getBoundingClientRect().top;
  else el.scrollIntoView({ block: 'start' });
}

export const panelMethods = {
    takeJump() {
      const jump = store.jump;
      store.jump = null;
      // After focusHead (its own nextTick): the drawer's head took the focus first.
      window.setTimeout(() => {
        if (!this.task || this.task.id !== jump.id) return;
        if (jump.to === 'piece') {
          if (this.$refs.pieceInput) this.$refs.pieceInput.focus();
          return;
        }
        // TT-20b: the row's paperclip: the task's own files, else the first comment with files;
        // the focus on its first file.
        if (jump.to === 'files') {
          const strip = document.querySelector('.tt-drawer .tt-files-zone .tt-files, .tt-msheet .tt-files-zone .tt-files') || document.querySelector('.tt-drawer .tt-comment .tt-files, .tt-msheet .tt-comment .tt-files');
          if (!strip) return;
          scrollDrawerTo(strip.closest('.tt-files-zone, .tt-comment') || strip);
          const first = strip.querySelector('.tt-thumb, .tt-chip-file');
          if (first && first.focus) first.focus({ preventScroll: true });
          return;
        }
        const zone = document.querySelector('.tt-drawer .tt-comments, .tt-msheet .tt-comments');
        if (!zone) return;
        // The drawer's own scroll only (scrollIntoView would move the page and the table under the pointer too).
        // TT-69 (UX round 3, F4c: the bubble left the focus on the x at y -322): the comments' head at the
        // top, or, when they are longer than the drawer, the comment box at its bottom; the focus in the box,
        // but on the phone, where the keyboard would rise over the comments: the sheet's Back keeps it.
        const composer = this.$refs.composer;
        const end = composer ? composer.closest('.tt-composer') || composer : null;
        const box = zone.closest('.tt-drawer-body, .tt-msheet');
        if (box && box.scrollHeight > box.clientHeight + 1) {
          const room = box.getBoundingClientRect();
          let delta = zone.getBoundingClientRect().top - room.top;
          const below = end ? end.getBoundingClientRect().bottom - delta - Math.min(room.bottom, window.innerHeight) : 0;
          if (below > 0) delta += below + (parseFloat(window.getComputedStyle(box).paddingBottom) || 0);
          box.scrollTop += delta;
        } else {
          zone.scrollIntoView({ block: 'start' });
          if (end && end.getBoundingClientRect().bottom > window.innerHeight) end.scrollIntoView({ block: 'end' });
        }
        if (composer && !this.phone) composer.focus({ preventScroll: true });
      }, 0);
    },
    // The panel takes the focus when it opens (TT-28, UX round 1 F15): the x
    // on the desktop, the Back link on the phone; closing gives it back.
    focusHead() {
      this.$nextTick(() => {
        const head = this.$refs.close || this.$refs.back;
        if (head && head.focus) head.focus({ preventScroll: true });
      });
    },
    close() {
      closeTask();
    },
    // The phone's "‹ Back" is the browser's Back (TT-33, F1): the task opened
    // before this one (a piece's parent), else the list.
    back() {
      closeTask({ oneStep: true });
    },
    // One PATCH, then the "saved" flash on the field that changed (TT-28, F9).
    async patch(fields, field) {
      const ok = await patchTask(this.task.id, fields);
      if (ok && field) flashSaved(this.saved, field);
      return ok;
    },
    toggleStatus() {
      toggleMenu('status', 'panel');
    },
    pickStatus(status) {
      store.menu = null;
      if (status !== this.task.status) this.patch({ status }, 'status');
    },
    // TT-33 (F4): a piece's status in the parent's drawer is the same live
    // trigger as the drawer's own: the same menu, one PATCH of the piece, the
    // celebration for an own Done, the parent's n/m following at once.
    togglePieceStatus(id) {
      toggleMenu('status', `piece:${id}`);
    },
    async pickPieceStatus(piece, status) {
      store.menu = null;
      if (status === piece.status) return;
      const ok = await patchTask(piece.id, { status });
      if (ok) flashSaved(this.saved, `piece${piece.id}`);
    },
    // TT-33 (F12): a removal answers with "Removed <name>" and Undo (the previous list back).
    // TT-69 (UX round 3, F4b: Enter on a chip's x left the focus on BODY): the chip leaves at
    // once (the PATCH is optimistic) and the focus goes to the next chip's x, else the
    // previous one's, else the "+" (`removeFocus`, pure).
    async removePerson(id) {
      const previous = this.assigneeIds;
      const person = (this.task.assignees || []).find((p) => p.id === id);
      const taskId = this.task.id;
      const saving = this.patch({ assignee_ids: previous.filter((item) => item !== id) }, 'people');
      this.focusAfterRemove(previous.indexOf(id));
      const ok = await saving;
      if (ok) toastRemoved(taskId, person ? personName(person) : `#${id}`, previous);
    },
    focusAfterRemove(at) {
      this.$nextTick(() => {
        const field = document.querySelector('.tt-drawer .tt-field-people, .tt-msheet .tt-field-people');
        if (!field) return;
        const removes = [...field.querySelectorAll('.tt-remove')];
        const pick = removeFocus(removes.length, at);
        const target = pick === null ? field.querySelector('.tt-add-person') : removes[pick];
        if (target) target.focus({ preventScroll: true });
      });
    },
    // "Add a person" opens the same multi-pick popover as the table's cell (TT-25).
    togglePeople() {
      toggleMenu('people', 'panel');
    },
    togglePerson(id) {
      this.patch({ assignee_ids: toggleId(this.assigneeIds, id) }, 'people');
    },
    toggleDate() {
      toggleMenu('date', 'panel');
    },
    closeDate() {
      store.menu = null;
      this.refocus('deadline');
    },
    setDeadline(value) {
      this.closeDate();
      if ((value || null) !== (this.task.deadline || null)) this.patch({ deadline: value || null }, 'deadline');
    },
    startEdit(field) {
      if (this.reopenLater && this.reopenLater.field === field) this.reopenLater = null;
      // TT-33 (B2): a text that failed to save comes back instead of the server's old one.
      const kept = store.editDrafts[`${this.task.id}:${field}`];
      this.draft = kept !== undefined ? kept : this.task[field] || '';
      this.edit = field;
      this.editRevision = this.task.revision; // TT-42: the save names it (a plain property, never rendered)
      this.$nextTick(() => {
        const input = this.$refs.editor;
        if (input) input.focus();
      });
    },
    onDescriptionClick(event) {
      if (event.target.closest('a')) return;
      this.startEdit('description');
    },
    // After an edit ended from the keyboard, the focus goes back to the
    // field's trigger so Tab keeps its place.
    refocus(field) {
      this.$nextTick(() => {
        const trigger = this.$refs[`trigger_${field}`];
        if (trigger && trigger.focus) trigger.focus();
      });
    },
    // TT-33 (B2, external review U2): a save that fails keeps the person's
    // text: the editor opens again with it, the toast says "Not saved: <why>.
    // Your text is kept.", and the text waits in the store per task and field
    // (a poll, closing the drawer) until it is saved or the edit is cancelled.
    async save(byKey = false) {
      const field = this.edit;
      if (!field) return;
      this.edit = null;
      this.closeLabels();
      if (byKey) this.refocus(field);
      const text = this.draft;
      const raw = field === 'description' ? text : text.trim();
      const value = raw.trim() ? raw : null;
      const id = this.task.id;
      const key = `${id}:${field}`;
      if (field === 'title' && !value) return; // a task always has a title
      if ((value || null) === (this.task[field] || null)) {
        delete store.editDrafts[key];
        return;
      }
      store.editDrafts[key] = text;
      const sent = this.editRevision;
      const generation = sendGeneration(key); // TT-54: this save's number among the saves of this field
      // Still this task, and nobody opened another editor meanwhile: the editor comes back with the text,
      // on the revision revisionAfterFailure picks (TT-42: after a 409, the one the person was just told about).
      const reopen = (err) => {
        // TT-54: a newer save of this field went out after this one; its text is the kept draft already
        // and its own answer decides. This older failure touches neither the editor nor the store.
        if (!failureSpeaks(key, generation)) return;
        const revision = revisionAfterFailure(err, sent);
        if (!this.task || this.task.id !== id) return;
        if (this.edit !== null) {
          if (this.edit !== field) this.reopenLater = { id, field, text, revision };
          else this.editRevision = revision; // the person reopened it already, on the old revision
          return;
        }
        this.draft = text;
        this.edit = field;
        this.editRevision = revision;
        if (byKey) this.$nextTick(() => this.$refs.editor && this.$refs.editor.focus());
      };
      const ok = await patchTask(id, { [field]: value, revision: sent }, { keep: true, onFail: reopen });
      if (ok) {
        if (store.editDrafts[key] === text) delete store.editDrafts[key];
        flashSaved(this.saved, field);
      }
    },
    cancel() {
      const field = this.edit;
      this.edit = null;
      this.closeLabels();
      if (field) {
        delete store.editDrafts[`${this.task.id}:${field}`];
        this.refocus(field);
      }
    },
    // The label editor's list (TT-28, F19): Enter takes the highlighted label,
    // else saves; Escape closes the list, else cancels the edit. A pick from
    // the list saves at once (Asana's typeahead applies on pick).
    setLabel(label) {
      this.draft = label;
    },
    pickLabel(label) {
      this.draft = label;
      this.closeLabels();
      this.save(true);
    },
    onLabelEnter() {
      this.save(true);
    },
    onLabelEscape(event) {
      event.stopPropagation();
      event.preventDefault();
      this.cancel();
    },
    onLabelBlur() {
      this.closeLabels();
      this.save(false);
    },
    // The description editor's keys (TT-35: the typeahead's first, mentions.js):
    // Ctrl / Cmd + Enter saves, Escape cancels.
    onEditorKey(event) {
      if (this.mentionKey('description', event)) return;
      if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        this.save(true);
      } else if (event.key === 'Escape') {
        event.stopPropagation();
        event.preventDefault();
        this.cancel();
      }
    },
    onEditorBlur() {
      this.closeMention();
      this.save(false);
    },
    // The comment box's keys (the typeahead's first): Ctrl / Cmd + Enter sends.
    onComposerKey(event) {
      if (this.mentionKey('comment', event)) return;
      if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        this.sendComment();
      } else if (event.key === 'Escape') {
        this.onComposerEscape(event);
      }
    },
    // Escape in a composer with text only leaves the composer (the draft is
    // kept); in an empty one it closes the drawer as everywhere else. TT-20b: the
    // question over 5 MB goes first.
    onComposerEscape(event) {
      if (this.tray.ask) {
        event.stopPropagation();
        dismissAsk(this.task.id);
        return;
      }
      if (!this.comment.trim()) return;
      event.stopPropagation();
      event.target.blur();
    },
    // TT-20b: Send (the button, Ctrl + Enter) takes the text and the tray's files; the text is
    // optional with a file. A file over 5 MB puts the question up once (docs/DECISIONS.md,
    // Attachments); only its own button sends then (`anyway`), so a second Ctrl + Enter
    // pressed in a hurry does not answer it. The sent files leave the tray; a refusal keeps it.
    async sendComment({ anyway = false } = {}) {
      const id = this.task.id;
      const { keys, files } = trayFiles(id);
      if ((!this.comment.trim() && !files.length) || this.sending) return;
      if (!anyway && (this.tray.ask || askBeforeSend(id))) return;
      dismissAsk(id);
      this.sending = true;
      const known = new Set((this.task.comments || []).map((c) => c.id));
      const sent = this.comment;
      const ok = await addComment(id, sent, files);
      this.sending = false;
      if (!ok) return;
      clearSent(id, keys);
      // TT-33 (B1): only what was sent leaves the box; text typed while it was on its way stays.
      const left = remainingDraft(store.commentDrafts[id], sent);
      if (left) store.commentDrafts[id] = left;
      else delete store.commentDrafts[id];
      // The posted comment flashes (TT-28, F9): the one the refreshed detail has that the list did not.
      const fresh = store.detail && store.detail.id === id ? (store.detail.comments || []).find((c) => !known.has(c.id)) : null;
      if (fresh) {
        this.savedComment = fresh.id;
        window.setTimeout(() => {
          if (this.savedComment === fresh.id) this.savedComment = null;
        }, 900);
      }
    },
    // TT-54: the drawer's sections could not be read: Retry reads the task again ("Loading…" meanwhile).
    retryLoad() {
      refreshDetail(this.task.id);
    },
    // ---------------------------------------------------------------- TT-20b: files
    // The paperclip opens the hidden file input (several files; `image/*` for the phone's photos).
    pickFiles() {
      if (this.$refs.fileInput) this.$refs.fileInput.click();
    },
    onFilesPicked(event) {
      const input = event.target;
      const files = Array.from(input.files || []);
      input.value = ''; // the same file picked again is a change again
      if (files.length) addToTray(this.task.id, files);
    },
    // A paste of files into the comment box joins the tray; a text paste is the browser's own.
    onComposerPaste(event) {
      const files = pastedFiles(event.clipboardData);
      if (!files.length) return;
      event.preventDefault();
      addToTray(this.task.id, files.map(named));
    },
    // Files dragged over the task: an outline while they are over it (entering and leaving its
    // parts are counted), on the drop they join the comment box's tray.
    onDragEnter(event) {
      if (!carriesFiles(event.dataTransfer)) return;
      event.preventDefault();
      this.dragDepth += 1;
    },
    onDragOver(event) {
      if (!carriesFiles(event.dataTransfer)) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = 'copy';
    },
    onDragLeave() {
      if (this.dragDepth) this.dragDepth -= 1;
    },
    onDrop(event) {
      if (!carriesFiles(event.dataTransfer)) return;
      event.preventDefault();
      this.dragDepth = 0;
      const files = filesOf(event.dataTransfer);
      if (!files.length) return;
      addToTray(this.task.id, files);
      this.$nextTick(() => this.$refs.composer && this.$refs.composer.focus());
    },
    // A tray file's x: the focus to the next file's x, else the previous one's, else the box.
    removeTrayFile(key) {
      const keys = this.tray.items.map((item) => item.key);
      const at = keys.indexOf(key);
      removeFromTray(this.task.id, key);
      this.$nextTick(() => {
        const xs = [...document.querySelectorAll('.tt-tray .tt-files .tt-file-x')];
        const pick = removeFocus(xs.length, at);
        const target = pick === null ? this.$refs.composer : xs[pick];
        if (target) target.focus({ preventScroll: true });
      });
    },
    dismissNote(key) {
      dropNote(this.task.id, key);
      this.$nextTick(() => this.$refs.composer && this.$refs.composer.focus({ preventScroll: true }));
    },
    // "shot.png: over 15 MB: ..." in the person's language.
    noteText(note) {
      const why = t(`files.refused.${note.reason}`);
      return note.name ? t('files.line', { name: note.name, reason: why }) : why;
    },
    cancelAsk() {
      dismissAsk(this.task.id);
      this.$nextTick(() => this.$refs.composer && this.$refs.composer.focus({ preventScroll: true }));
    },
    // Escape on Comment or the paperclip while the question is up (the focus stays on Comment after
    // the click that raised it) puts the question away, not the drawer; otherwise the page's Escape.
    onAskEscape(event) {
      if (!this.tray.ask) return;
      event.preventDefault();
      event.stopPropagation();
      this.cancelAsk();
    },
    sendAnyway() {
      return this.sendComment({ anyway: true });
    },
    // A picture pasted into the description goes onto the task at once (the markdown stays
    // without pictures); one over 5 MB waits for the question in the Files row.
    onDescriptionPaste(event) {
      const files = pastedFiles(event.clipboardData);
      if (!files.length) return;
      event.preventDefault();
      const { take, refused } = admit(files.map(named));
      if (refused.length) showError('files.notAttached', { line: refused.map((note) => this.noteText(note)).join('; ') });
      if (!take.length) return;
      if (take.some(isBig)) holdUpload(this.task.id, take);
      else attachFiles(this.task.id, take);
    },
    // The question's Send anyway and Cancel (Escape on either is Cancel): the files go, or are
    // dropped; the focus stays in the description editor when it is open (the mouse never took it
    // from there, `keepEditor`), else it goes to the Files row's first file or the description.
    confirmUpload() {
      const id = this.task.id;
      const files = takeUpload(id);
      if (files.length) attachFiles(id, files);
      this.focusAfterAsk();
    },
    cancelUpload() {
      takeUpload(this.task.id);
      this.focusAfterAsk();
    },
    focusAfterAsk() {
      this.$nextTick(() => {
        const active = document.activeElement;
        if (active && active !== document.body && active.isConnected) return;
        const target = document.querySelector('.tt-drawer .tt-files-zone :where(.tt-thumb, .tt-chip-file), .tt-msheet .tt-files-zone :where(.tt-thumb, .tt-chip-file)') || this.$refs.trigger_description;
        if (target && target.focus) target.focus({ preventScroll: true });
      });
    },
    // A press in the Files row while the description is being edited keeps the focus in the
    // editor: its blur would save and close it, the row would move up under the pointer and the
    // click (the 5 MB question's buttons, a file's x, a thumbnail) would land on nothing.
    keepEditor(event) {
      if (this.edit === 'description') event.preventDefault();
    },
    fileUrl(file) {
      return file.url || `/files/${file.id}`;
    },
    // A thumbnail opens the lightbox on it; the focus comes back to it when it closes.
    openImage(file) {
      const index = this.images.findIndex((one) => one.id === file.id);
      if (index >= 0) openLightbox(index, `[data-file-thumb="${file.id}"]`);
    },
    // A file's x asks once, below its row ("Delete shot.png?"), the focus on Cancel.
    confirmingIn(list) {
      return Boolean(this.confirming) && (list || []).some((file) => file.id === this.confirming.id);
    },
    askDeleteFile(file) {
      this.confirming = file;
      this.$nextTick(() => {
        const keep = document.querySelector('.tt-file-confirm [data-keep]');
        if (keep) keep.focus({ preventScroll: true });
      });
    },
    cancelDeleteFile() {
      const file = this.confirming;
      this.confirming = null;
      if (!file) return;
      this.$nextTick(() => {
        const x = document.querySelector(`[data-file-x="${file.id}"]`);
        if (x) x.focus({ preventScroll: true });
      });
    },
    // After the delete the focus goes to the next file's x in that row, else the previous
    // one's, else the comment box.
    async deleteFile() {
      const file = this.confirming;
      if (!file) return;
      this.confirming = null;
      const x = document.querySelector(`[data-file-x="${file.id}"]`);
      const row = x && x.closest('.tt-files') ? [...x.closest('.tt-files').querySelectorAll('.tt-file-x')].map((el) => el.dataset.fileX) : [];
      const at = row.indexOf(String(file.id));
      const near = [...row.slice(at + 1), ...row.slice(0, Math.max(0, at)).reverse()];
      await deleteAttachment(this.task.id, file.id);
      this.$nextTick(() => {
        const next = near.map((id) => document.querySelector(`[data-file-x="${id}"]`)).find(Boolean);
        const target = next || this.$refs.composer;
        if (target) target.focus({ preventScroll: true });
      });
    },
    askDelete() {
      store.menu = null;
      store.confirmDelete = true;
      // The dialog names a parent's subtasks (TT-17). Opened before the drawer's
      // details came, it shows that they are loading and asks for them (review
      // of TT-17, S5); the read in flight may have failed.
      const task = this.task;
      if (!task.parent_id && task.subtasks_total > 0 && !Array.isArray(task.subtasks)) refreshDetail(task.id);
    },
    // From inside the drawer: the row that opened it stays the one the focus returns to (review MF3).
    openParent(event) {
      if (event && !isPlainClick(event)) return;
      if (event) event.preventDefault();
      openTask(this.task.parent_id, { keepOpener: true });
    },
    openPiece(id, event) {
      if (event && !isPlainClick(event)) return;
      if (event) event.preventDefault();
      openTask(id, { keepOpener: true });
    },
    // The drawer's "Add subtask" input: Enter creates (the title and, TT-72, the
    // row's people; date and label are set on the new row), the input keeps the
    // focus for the next one; Escape clears it, a second Escape leaves it (the
    // drawer stays).
    // TT-63 (R3): the parent is the one the text was typed under, taken at the
    // Enter; its answer clears only that parent's text (store `addPieceDraft`) and
    // gives the focus back only while that parent is still the one open.
    async addPiece() {
      const parentId = this.task.id;
      if (this.adding[parentId] || !this.pieceTitle.trim()) return;
      this.adding[parentId] = true;
      const ok = await addPieceDraft(parentId);
      delete this.adding[parentId];
      if (ok && this.task && this.task.id === parentId) this.$nextTick(() => this.$refs.pieceInput && this.$refs.pieceInput.focus());
    },
    onPieceEscape(event) {
      event.stopPropagation();
      if (this.pieceTitle) this.pieceTitle = '';
      else event.target.blur();
    },
    // TT-72: the row's people: the picker as everywhere (it stays open for more), its first pick
    // replacing the pre-filled person; Escape drops the people as any pick, and on nobody leaves
    // the trigger as the input's second Escape does (the drawer stays).
    togglePieceWho() {
      toggleMenu('people', this.pieceMenuKey);
    },
    pickPieceWho(id) {
      pickPiecePerson(this.task.id, pieceSlot(this.task.id), id);
    },
    onPieceWhoEscape(event) {
      if (store.menu) return;
      event.preventDefault();
      event.stopPropagation();
      if (this.pieceIds.length) dropPiecePeople(pieceSlot(this.task.id));
      else event.target.blur();
    },
};
