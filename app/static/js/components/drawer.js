// The drawer / phone sheet (TaskPanel): its state and markup; its methods are
// drawer-methods.js (TT-48: part of components.js).
import { ACCEPT, downloadUrl, isPage, sizeText, taskImages } from '../files.js';
import { formatDate, formatStamp, isOverdue } from '../format.js';
import { activityLines, doneWords, translatePlural } from '../i18n.js';
import { linkifyComment, renderMarkdown } from '../markdown.js';
import { drawerLayout, pieceNameFits, sideSticks } from '../prefs.js';
import { previousByLine } from '../revision.js';
import { mayDelete } from '../rowmenu.js';
import { isClosed, statusColor, statusKind, statusTitle } from '../statuses.js';
import { isSubtask } from '../tree.js';
import { unseenHandles } from '../views.js';
import { boardName, boardOf, drawerPx, personName, pieceDraft, piecePeople, setPieceDraft, showTray, store, t, trayOf, userById } from '../store.js';
import { taskDateTip } from './cells.js';
import { panelMethods } from './drawer-methods.js';
import { BoardTag } from './board.js';
import { Disc, People } from './faces.js';
import { MentionMenu, mentionTyping } from './mentions.js';
import { DateMenu, LabelMenu, labelTyping, PeopleMenu, StatusMenu } from './pickers.js';
import { menuOpen, on } from './popover.js';

// ---------------------------------------------------------------- the drawer / phone sheet

// The activity trail's lines (TT-28, UX round 1 F6 / F21): i18n.js
// `activityLines` (pure, tested in every language); the names as the board
// shows them.
const HISTORY_NAMES = { person: personName, byId: userById };

// The history block shows this many lines before it folds behind "Show all (N)" (TT-28, F21).
const ACTIVITY_SHOWN = 5;

// TT-72: the canvas the "Add subtask" placeholder is measured on (made on the first measure).
let measureCtx = null;

// TT-54 (the external review's re-assessment): a drawer opened from a row shows
// the row's fields at once while the task's pieces, comments and history load
// (store/drawer.js `openTask` sets them null). A section still waiting says so
// in one muted line instead of an empty list; after a failed read the line is
// "Could not load. Retry", and Retry reads the task again.
const LoadLine = {
  name: 'LoadLine',
  props: { failed: Boolean },
  emits: ['retry'],
  setup() {
    return { t };
  },
  template: `<p class="tt-wait" :data-failed="failed ? '' : null"><template v-if="failed">{{ t('panel.loadFailed') }} <a class="tt-retry" href="#" role="button" @click.prevent="$emit('retry')" @keydown.space.prevent="$emit('retry')">{{ t('panel.retry') }}</a></template><template v-else>{{ t('panel.loading') }}</template></p>`,
};

// TT-66: the assignees' field sits in one of two places of the fields list, by the layout: in the
// wide drawer's side column right after Status, in the compact grid last, as its full-width row
// (after Status / Deadline, Board / Label, Author). One markup rendered once (`v-if` on `when`), so
// the keyboard meets the fields in the order the eye reads them in both. A person is a disc and
// the name (a row in the side column, a chip in the compact row); the add control is a muted "+"
// disc whose name and tooltip are "Add assignee".
const peopleField = (when) => `<div v-if="${when}" class="tt-field tt-field-people"><dt>{{ t('col.assignees') }}</dt><dd :data-saved="on(saved.people)"><ul class="tt-people-list">
    <li v-for="p in task.assignees" :key="p.id"><Disc :person="p"/><span class="tt-person-name">{{ personName(p) }}</span><a class="tt-remove" href="#" role="button" :aria-label="t('panel.remove') + ' ' + personName(p)" :title="chips ? t('panel.remove') : null" @click.prevent="removePerson(p.id)" @keydown.space.prevent="removePerson(p.id)"><span v-if="chips" aria-hidden="true">×</span><template v-else>{{ t('panel.remove') }}</template></a></li>
    <li class="tt-people-add"><span class="tt-anchor" data-menu-anchor><span ref="trigger_people" class="tt-add-person" data-edit role="button" tabindex="0" aria-haspopup="listbox" :aria-expanded="menuOpen('people', 'panel') ? 'true' : 'false'" :aria-label="t('panel.addPerson')" :title="t('panel.addPerson')" @click.stop="togglePeople" @keydown.enter.prevent="togglePeople" @keydown.space.prevent="togglePeople"><span aria-hidden="true">+</span></span><PeopleMenu v-if="menuOpen('people', 'panel')" :selected="assigneeIds" :board="task.board" @toggle="togglePerson"/></span></li>
  </ul></dd></div>`;

// TT-20b: a row of files (the task's own under the description, a comment's under its body):
// a picture is a thumbnail that opens the lightbox (a missing one says so), an HTML page a chip
// that opens it in a new tab (the server's sandbox) with its download arrow beside the size, any
// other file a chip with its name and size that downloads; each with its x, which asks once
// below the row.
const fileStrip = (list) => `<ul class="tt-files" :aria-label="t('files.head')"><li v-for="f in ${list}" :key="f.id" class="tt-file" :data-kind="f.is_image ? 'image' : 'doc'">
    <button v-if="f.is_image && !missing[f.id]" type="button" class="tt-thumb" :data-file-thumb="f.id" :aria-label="t('files.open', { name: f.filename })" :title="f.filename" @click="openImage(f)"><img :src="fileUrl(f)" alt="" loading="lazy" decoding="async" @error="missing[f.id] = true"></button>
    <span v-else-if="f.is_image" class="tt-thumb" data-missing :title="f.filename"><span class="tt-thumb-missing">{{ t('files.missing') }}</span></span>
    <span v-else-if="isPage(f)" class="tt-chip-file" data-page><a class="tt-file-open" :href="fileUrl(f)" target="_blank" rel="noopener" :title="t('files.open', { name: f.filename })"><span class="tt-file-name">{{ f.filename }}</span><span class="tt-file-size">{{ sizeText(f.size, store.lang) }}</span></a><a class="tt-file-get" :href="downloadUrl(fileUrl(f))" :download="f.filename" :aria-label="t('files.download', { name: f.filename })" :title="t('files.download', { name: f.filename })"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2.5v7.5M4.75 6.75 8 10l3.25-3.25M3 13h10"/></svg></a></span>
    <a v-else class="tt-chip-file" :href="fileUrl(f)" :download="f.filename" :title="t('files.download', { name: f.filename })"><span class="tt-file-name">{{ f.filename }}</span><span class="tt-file-size">{{ sizeText(f.size, store.lang) }}</span></a>
    <button type="button" class="tt-file-x" :data-file-x="f.id" :aria-label="t('files.delete', { name: f.filename })" :title="t('files.delete', { name: f.filename })" @click="askDeleteFile(f)"><span aria-hidden="true">×</span></button>
  </li></ul><p v-if="confirmingIn(${list})" class="tt-file-confirm" role="alert"><span class="tt-file-ask-text">{{ t('files.deleteAsk', { name: confirming.filename }) }}</span> <button type="button" class="tt-btn-text" data-keep @click="cancelDeleteFile" @keydown.esc.stop.prevent="cancelDeleteFile">{{ t('dialog.cancel') }}</button><button type="button" class="tt-btn-text" data-destructive @click="deleteFile" @keydown.esc.stop.prevent="cancelDeleteFile">{{ t('dialog.confirm') }}</button></p>`;

export const TaskPanel = {
  name: 'TaskPanel',
  components: { BoardTag, Disc, LoadLine, MentionMenu, People, StatusMenu, PeopleMenu, DateMenu, LabelMenu },
  mixins: [labelTyping, mentionTyping],
  props: { phone: Boolean },
  data() {
    return { edit: null, draft: '', sending: false, adding: {}, saved: {}, savedComment: null, allActivity: false, reopenLater: null, sideFits: false, pieceNameRoom: false, dragDepth: 0, confirming: null, missing: {} };
  },
  setup() {
    return { t, store, on, statusKind, statusColor, statusTitle, isClosed, formatDate, formatStamp, menuOpen, personName, boardName, linkifyComment, sizeText, isPage, downloadUrl, ACCEPT };
  },
  computed: {
    // TT-93: the composer's @handles of people who cannot see this private board's task
    // (they stay plain text, nobody is told): one line under the box names them.
    unseenMentions() {
      return unseenHandles(this.comment, store.users, boardOf(this.task.board));
    },
    task() {
      return store.detail;
    },
    labelKey() {
      return 'panel';
    },
    labelValue() {
      return this.edit === 'label' ? this.draft : '';
    },
    // TT-66: the layout by the drawer's own width (prefs.js `drawerLayout`, the person's width
    // clamped to the window, so a drag of the edge and a resize both move it): 'wide' (the task
    // on the left, the fields in a side column) from 880 px up, else 'compact'; the phone sheet
    // is always compact.
    layout() {
      return drawerLayout(this.phone ? 0 : drawerPx(), this.phone);
    },
    wide() {
      return this.layout === 'wide';
    },
    // The assignees as chips (the compact row, the phone): Remove is the 24 px "x" after the name.
    chips() {
      return !this.wide;
    },
    // The side column keeps its top in view only while it fits the drawer's height (prefs.js `sideSticks`).
    sideStuck() {
      return this.wide && this.sideFits;
    },
    // TT-17: a subtask's breadcrumb (the parent, clickable) and its requester
    // row, which falls back to the parent's creator when it has none itself.
    parentCrumb() {
      if (!isSubtask(this.task)) return '';
      return `#${this.task.parent_id} ${this.task.parent_title || ''}`;
    },
    creator() {
      if (this.task.creator) return this.task.creator;
      const parent = store.parentDetail;
      return parent && parent.id === this.task.parent_id && parent.creator ? parent.creator : null;
    },
    creatorName() {
      return this.creator ? personName(this.creator) : '';
    },
    // Who may delete (docs/API.md, rowmenu.js `mayDelete`): anyone signed in,
    // any task (TT-55, the owner 2026-09-24, after the CMO lost 14 of 39
    // actions on a Delete that was not there: TT-28 F10 hid it from a reader,
    // TT-33 F6 put a reason in its place). The dialog is the protection.
    canDelete() {
      return mayDelete(this.task, store.me);
    },
    // A parent's pieces (docs/API.md: `subtasks`, Done ones included, in their order).
    pieces() {
      return this.task.subtasks || [];
    },
    // TT-54: while the pieces load, the row's own count (never 0/6). TT-38b: a piece in any
    // status that closes it counts, as the server's `subtasks_done` does.
    piecesDone() {
      if (!Array.isArray(this.task.subtasks)) return this.task.subtasks_done || 0;
      return this.pieces.filter((piece) => isClosed(piece.status)).length;
    },
    piecesTotal() {
      return this.task.subtasks_total || this.pieces.length;
    },
    // TT-54: the sections whose part of the task has not come yet, and whether reading it failed.
    piecesWait() {
      return !Array.isArray(this.task.subtasks) && this.task.subtasks_total > 0;
    },
    commentsWait() {
      return !Array.isArray(this.task.comments);
    },
    activityWait() {
      return !Array.isArray(this.task.events);
    },
    loadFailed() {
      return store.detailFailed === this.task.id;
    },
    // The comments' count by the section's head: the list's own once it came, the row's before.
    commentsCount() {
      return Array.isArray(this.task.comments) ? this.task.comments.length : this.task.comments_count || 0;
    },
    // TT-20b: the task's own files (the detail's; none while it loads), its pictures in the
    // lightbox's order, the comment box's tray (store/files.js), a pasted picture over 5 MB
    // waiting for the question, the task-level files on their way.
    ownFiles() {
      return Array.isArray(this.task.attachments) ? this.task.attachments : [];
    },
    images() {
      return taskImages(this.task);
    },
    tray() {
      return trayOf(this.task.id);
    },
    trayBig() {
      return this.tray.items.filter((item) => item.big).map((item) => `${item.name} (${sizeText(item.size, store.lang)})`).join(', ');
    },
    fileAsk() {
      return store.fileAsks[this.task.id] || null;
    },
    fileAskNames() {
      const ask = this.fileAsk;
      return ask ? ask.names.map((name, i) => `${name} (${sizeText(ask.sizes[i], store.lang)})`).join(', ') : '';
    },
    uploadingText() {
      const n = store.uploading[this.task.id] || 0;
      return n ? translatePlural(store.lang, 'files.uploading', n) : '';
    },
    showFiles() {
      return this.ownFiles.length > 0 || Boolean(this.fileAsk) || Boolean(this.uploadingText);
    },
    dragging() {
      return this.dragDepth > 0;
    },
    // The drawer's "Add subtask" input (review of TT-17, MF2): only for an open
    // parent on an Open tab; the Done tab creates nothing (owner, 2026-09-24),
    // and a Done parent takes no new piece.
    canAddPiece() {
      return store.tab === 'open' && !isClosed(this.task.status);
    },
    // TT-63 (R3): the "Add subtask" text is this parent's own (store.pieceDrafts, per
    // parent id like the comment below): another parent's drawer never shows it, and
    // coming back to this one finds it again. `adding` is per parent too: a create on
    // its way under one parent neither locks nor clears another parent's field.
    pieceTitle: {
      get() {
        return pieceDraft(this.task.id);
      },
      set(value) {
        setPieceDraft(this.task.id, value);
      },
    },
    pieceBusy() {
      return Boolean(this.adding[this.task.id]);
    },
    // Its Enter keycap and hidden sentence, as on the nested add row (review of TT-28, S5: one element, one style).
    pieceHintId() {
      return `tt-key-hint-piece-${this.task.id}`;
    },
    // TT-72: the row's people at its right end, where the pieces show theirs: the person adding the
    // piece while they are on this task (an assignee, or its author), visible before Enter, until a
    // pick in the row's picker replaces them (store `piecePeople`; per parent, like the text).
    pieceIds() {
      return piecePeople(this.task.id, store.piecePeople[this.task.id]);
    },
    pieceWho() {
      return this.pieceIds.map((id) => userById(id) || { id, name: `#${id}` });
    },
    pieceWhoLabel() {
      const names = this.pieceWho.map(personName).join(', ');
      return `${t('col.assignees')}: ${names || t('new.assign')}`;
    },
    // TT-72 (review MF1): the chip stays small so the title keeps its room: one person's disc with
    // the name beside it only while the row has the room for it (`fitPieceName`; never on the phone
    // sheet), two people's two discs, three or more the first disc and "+N"; everyone is named in
    // the chip's label and tooltip.
    pieceDiscs() {
      return this.pieceWho.length === 2 ? this.pieceWho : this.pieceWho.slice(0, 1);
    },
    pieceMore() {
      return this.pieceWho.length > 2 ? this.pieceWho.length - 1 : 0;
    },
    pieceNamed() {
      return !this.phone && this.pieceWho.length === 1 && this.pieceNameRoom;
    },
    // What the name's room is read again on: the task, the row being there, one person or not, the language (the placeholder).
    pieceRowKey() {
      return `${this.task.id}:${this.canAddPiece}:${this.pieceWho.length === 1}:${store.lang}`;
    },
    pieceMenuKey() {
      return `piece-add:${this.task.id}`;
    },
    // The unsent comment lives in the store per task, so closing the drawer
    // (Escape, a click outside) never throws it away.
    comment: {
      get() {
        return store.commentDrafts[this.task.id] || '';
      },
      set(value) {
        if (value) store.commentDrafts[this.task.id] = value;
        else delete store.commentDrafts[this.task.id];
      },
    },
    overdue() {
      return isOverdue(this.task);
    },
    // TT-33 (F9): a Done task's deadline says whether it was met ("· done 1 day late" in the overdue colour, "· done on time" muted).
    doneWhen() {
      return doneWords(store.lang, this.task);
    },
    // TT-63 (R5): a Done task's deadline without the distance from today (never "overdue by N days").
    dateTip() {
      return taskDateTip(this.task);
    },
    assigneeIds() {
      return (this.task.assignees || []).map((person) => person.id);
    },
    // TT-35: the handles the task's `mentions` name are the people's chips.
    description() {
      const boxes = { open: t('md.boxOpen'), done: t('md.boxDone') };
      return renderMarkdown(this.task.description || '', { boxes, chips: this.mentionChips(this.task.mentions) });
    },
    // The option the typeahead highlights, for the field's aria-activedescendant.
    mentionActive() {
      const person = this.mention ? this.mentionPeople[this.mention.index] : null;
      return person ? `tt-mention-${person.id}` : null;
    },
    activity() {
      return activityLines(store.lang, this.task.events, HISTORY_NAMES);
    },
    activityShown() {
      if (this.allActivity || this.activity.length <= ACTIVITY_SHOWN) return this.activity;
      return this.activity.slice(this.activity.length - ACTIVITY_SHOWN);
    },
    // TT-42: the previous description a history line keeps, by line index ("Show previous text").
    previousAt() {
      return previousByLine(this.task.events, (events) => activityLines(store.lang, events, HISTORY_NAMES).length);
    },
    activityHidden() {
      return this.allActivity ? 0 : Math.max(0, this.activity.length - ACTIVITY_SHOWN);
    },
    jumpReady() {
      const jump = store.jump;
      if (!jump || !this.task || this.task.id !== jump.id) return false;
      return (jump.to !== 'comments' && jump.to !== 'files') || Array.isArray(this.task.comments);
    },
  },
  watch: {
    // TT-34: the bubble's click (the comments) and the row menu's Create subtask
    // (the "Add subtask" field) once the drawer shows that task and, for the
    // comments, has read them.
    jumpReady: {
      handler(ready) {
        if (ready) this.takeJump();
      },
      immediate: true,
    },
    'task.id'(id) {
      this.edit = null;
      this.reopenLater = null;
      this.allActivity = false;
      this.confirming = null;
      this.dragDepth = 0;
      this.closeMention();
      this.focusHead();
      showTray(id); // TT-20b: the previews of this task's tray, made again
    },
    // TT-33 review S3: a failed save whose editor could not come back (the
    // person had opened another one) comes back once that one closes, with the
    // kept text, after the render took the other editor away.
    pieceRowKey() {
      this.$nextTick(() => this.watchPieceRow());
    },
    edit(now) {
      if (now !== null || !this.reopenLater) return;
      const { id, field, text, revision } = this.reopenLater;
      this.reopenLater = null;
      this.$nextTick(() => {
        if (this.edit !== null || !this.task || this.task.id !== id || store.editDrafts[`${id}:${field}`] !== text) return;
        this.draft = text;
        this.edit = field;
        this.editRevision = revision;
      });
    },
  },
  mounted() {
    this.focusHead();
    this.watchSide();
    this.watchPieceRow();
    showTray(this.task.id);
  },
  beforeUnmount() {
    if (this.sideObserver) this.sideObserver.disconnect();
    if (this.pieceObserver) this.pieceObserver.disconnect();
  },
  methods: {
    ...panelMethods,
    // TT-66: whether the side column fits the drawer's height (its sticky top), read again whenever
    // the column or the drawer's scroll box changes size (a person added, the window resized, the
    // layout switched). The desktop drawer only: the phone sheet has no side column.
    watchSide() {
      const side = this.$refs.side;
      const box = side && side.closest('.tt-drawer-body');
      if (!box || typeof ResizeObserver === 'undefined') return;
      const measure = () => {
        const style = window.getComputedStyle(box);
        const room = box.clientHeight - (parseFloat(style.paddingTop) || 0) - (parseFloat(style.paddingBottom) || 0);
        this.sideFits = sideSticks(side.offsetHeight, room);
      };
      this.sideObserver = new ResizeObserver(measure); // a plain property, never rendered
      this.sideObserver.observe(side);
      this.sideObserver.observe(box);
    },
    // TT-72 (review MF1): whether the one person's name fits the "Add subtask" row (prefs.js
    // `pieceNameFits`), read again whenever the row, its input or the name change size (the drawer's
    // width, the layout, the text size, another person) and on a language switch (`pieceRowKey`).
    // A name without the room stays in the row unseen and out of its flow, so it is measured still.
    // The desktop drawer only: the phone sheet shows the discs alone.
    watchPieceRow() {
      if (this.phone || typeof ResizeObserver === 'undefined') return;
      if (!this.pieceObserver) this.pieceObserver = new ResizeObserver(() => this.fitPieceName()); // a plain property
      this.pieceObserver.disconnect();
      for (const el of [this.$refs.pieceAdd, this.$refs.pieceInput, this.$refs.pieceName]) if (el) this.pieceObserver.observe(el);
    },
    fitPieceName() {
      const { pieceAdd: row, pieceInput: input, pieceName: name } = this.$refs;
      if (!row || !input || !name) return;
      const style = window.getComputedStyle(input);
      const box = input.getBoundingClientRect().width;
      const frame = box - (input.clientWidth - (parseFloat(style.paddingLeft) || 0) - (parseFloat(style.paddingRight) || 0));
      if (!measureCtx) measureCtx = document.createElement('canvas').getContext('2d');
      measureCtx.font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
      const need = Math.ceil(measureCtx.measureText(input.placeholder).width);
      const room = name.getBoundingClientRect().width + (parseFloat(window.getComputedStyle(name).marginLeft) || 0);
      this.pieceNameRoom = pieceNameFits({ row: row.getBoundingClientRect().width, input: box, frame, name: room, shown: !name.hasAttribute('data-hidden'), need });
    },
  },
  template: `
<div class="tt-drawer-head"><a v-if="phone" ref="back" class="tt-back" href="/" role="button" @click.prevent="back" @keydown.space.prevent="back"><span aria-hidden="true">‹</span> {{ t('panel.back') }}</a><span class="tt-num">#{{ task.id }}</span><span class="tt-spacer"></span><button v-if="!phone" ref="close" type="button" class="tt-close" :title="t('panel.close')" :aria-label="t('panel.close')" @click="close">×</button></div>
<div class="tt-task" :data-layout="layout" :data-stick="on(sideStuck)" :data-drop="on(dragging)" @dragenter="onDragEnter" @dragover="onDragOver" @dragleave="onDragLeave" @drop="onDrop">
<div class="tt-task-top">
<a v-if="parentCrumb" class="tt-crumb" :href="'/?task=' + task.parent_id" :title="task.parent_title" :aria-label="t('panel.parent') + ': ' + parentCrumb" @click="openParent">{{ parentCrumb }} <span class="tt-crumb-arrow" aria-hidden="true">›</span></a>
<h2 class="tt-drawer-title" :data-saved="on(saved.title)"><input v-if="edit === 'title'" ref="editor" v-model="draft" class="tt-edit tt-edit-title" maxlength="200" :aria-label="t('col.title')" @keydown.enter.prevent="save(true)" @keydown.esc.stop.prevent="cancel" @blur="save(false)"><span v-else ref="trigger_title" class="tt-edit-trigger" data-edit role="button" tabindex="0" @click="startEdit('title')" @keydown.enter.prevent="startEdit('title')" @keydown.space.prevent="startEdit('title')">{{ task.title }}</span></h2>
</div>
<div ref="side" class="tt-task-side">
<dl class="tt-fields">
  <div class="tt-field tt-field-status"><dt>{{ t('col.status') }}</dt><dd :data-saved="on(saved.status)"><span class="tt-anchor" data-menu-anchor><span class="tt-status-block" :data-status="statusKind(task.status)" :data-color="statusColor(task.status)" role="button" tabindex="0" aria-haspopup="listbox" :aria-expanded="menuOpen('status', 'panel') ? 'true' : 'false'" :aria-label="t('col.status') + ': ' + t('status.' + task.status)" :title="statusTitle(task.status)" data-edit @click.stop="toggleStatus" @keydown.enter.prevent="toggleStatus" @keydown.space.prevent="toggleStatus"><span class="tt-status-name">{{ t('status.' + task.status) }}</span></span><StatusMenu v-if="menuOpen('status', 'panel')" :current="task.status" :piece="task.parent_id != null" @pick="pickStatus"/></span></dd></div>
  ${peopleField('wide')}
  <div class="tt-field tt-field-deadline"><dt>{{ t('col.deadline') }}</dt><dd :data-saved="on(saved.deadline)"><span class="tt-anchor" data-menu-anchor><span ref="trigger_deadline" class="tt-date-trigger" data-edit role="button" tabindex="0" aria-haspopup="dialog" :aria-expanded="menuOpen('date', 'panel') ? 'true' : 'false'" :aria-label="t('col.deadline') + ': ' + (task.deadline ? formatDate(task.deadline) : t('value.noDate')) + (doneWhen ? ' · ' + doneWhen.text : '')" :title="dateTip" @click.stop="toggleDate" @keydown.enter.prevent="toggleDate" @keydown.space.prevent="toggleDate"><span v-if="task.deadline" class="tt-date" :data-overdue="on(overdue)">{{ formatDate(task.deadline) }}<span v-if="overdue" class="tt-ov">{{ t('value.overdue') }}</span></span><span v-else class="tt-muted">{{ t('value.noDate') }}</span><span v-if="doneWhen" class="tt-done-when" :data-late="on(doneWhen.late)">&nbsp;· {{ doneWhen.text }}</span></span><DateMenu v-if="menuOpen('date', 'panel')" :value="task.deadline || ''" @pick="setDeadline" @close="closeDate"/></span></dd></div>
  <div class="tt-field tt-field-label"><dt>{{ t('col.label') }}</dt><dd :data-saved="on(saved.label)"><span v-if="edit === 'label'" class="tt-anchor" data-menu-anchor><input ref="editor" v-model="draft" class="tt-edit tt-edit-label" maxlength="60" autocomplete="off" :aria-label="t('col.label')" @focus="openLabels" @input="openLabels" @blur="onLabelBlur" @keydown="onLabelKey"><LabelMenu v-if="labelOpen && labelList.length" :options="labelList" :active="labelIndex" @pick="pickLabel"/></span><span v-else ref="trigger_label" class="tt-edit-trigger" data-edit role="button" tabindex="0" :class="task.label ? null : 'tt-muted'" :aria-label="t('col.label') + ': ' + (task.label || t('panel.labelEmpty'))" @click="startEdit('label')" @keydown.enter.prevent="startEdit('label')" @keydown.space.prevent="startEdit('label')">{{ task.label || t('panel.labelEmpty') }}</span></dd></div>
  <div class="tt-field tt-field-board"><dt>{{ t('col.board') }}</dt><dd><BoardTag :slug="task.board"/></dd></div>
  <div class="tt-field tt-field-creator"><dt>{{ t('panel.createdBy') }}</dt><dd><Disc v-if="creator" :person="creator"/><span class="tt-creator-name">{{ creatorName }}</span></dd></div>
  ${peopleField('!wide')}
</dl>
</div>
<div class="tt-task-main">
<div class="tt-desc" :data-saved="on(saved.description)">
  <h3 class="tt-zone-h">{{ t('panel.description') }}</h3>
  <template v-if="edit === 'description'"><div class="tt-mention-anchor" data-menu-anchor><textarea ref="editor" v-model="draft" class="tt-edit-desc" :aria-label="t('panel.description')" aria-autocomplete="list" :aria-activedescendant="mentionOpen('description') ? mentionActive : null" @blur="onEditorBlur" @keydown="onEditorKey" @paste="onDescriptionPaste" @input="readMention('description', $event)" @click="readMention('description', $event)" @keyup="readMention('description', $event)"></textarea><MentionMenu v-if="mentionOpen('description')" :people="mentionPeople" :active="mention.index" :at="mention.at" @pick="pickMention" @hover="mention.index = $event"/></div><p class="tt-hint tt-format-hint"><span class="tt-format-text">{{ t('panel.formatting') }}</span> · <kbd class="tt-key" aria-hidden="true">{{ t('key.ctrl') }}</kbd><kbd class="tt-key" aria-hidden="true">{{ t('key.enter') }}</kbd> <span class="tt-sr">Ctrl+Enter</span>{{ t('panel.saves') }}</p></template>
  <div v-else-if="task.description" ref="trigger_description" class="tt-md tt-edit-trigger" data-edit tabindex="0" @click="onDescriptionClick" @keydown.enter.self.prevent="startEdit('description')" @keydown.space.self.prevent="startEdit('description')" v-html="description"></div>
  <p v-else ref="trigger_description" class="tt-muted tt-edit-trigger" data-edit role="button" tabindex="0" @click="startEdit('description')" @keydown.enter.prevent="startEdit('description')" @keydown.space.prevent="startEdit('description')">{{ t('panel.descriptionEmpty') }}</p>
</div>
<div v-if="showFiles" class="tt-files-zone" @mousedown="keepEditor">
  <h3 class="tt-zone-h">{{ t('files.head') }}<span v-if="ownFiles.length" class="tt-count">{{ ownFiles.length }}</span></h3>
  ${fileStrip('ownFiles')}
  <p v-if="uploadingText" class="tt-wait">{{ uploadingText }}</p>
  <p v-if="fileAsk" class="tt-file-ask" role="alert"><span class="tt-file-ask-text">{{ t('files.bigAsk') }} <span class="tt-file-ask-names">{{ fileAskNames }}</span></span> <button type="button" class="tt-btn-text" @click="cancelUpload" @keydown.esc.stop.prevent="cancelUpload">{{ t('dialog.cancel') }}</button><button type="button" class="tt-btn-text" data-primary @click="confirmUpload" @keydown.esc.stop.prevent="cancelUpload">{{ t('files.sendAnyway') }}</button></p>
</div>
<div v-if="!task.parent_id && (piecesTotal || canAddPiece)" class="tt-pieces">
  <h3 class="tt-zone-h">{{ t('panel.subtasks') }}<span v-if="piecesTotal" class="tt-count" :title="t('tree.progress', { done: piecesDone, total: piecesTotal })">{{ piecesDone }}/{{ piecesTotal }}</span></h3>
  <LoadLine v-if="piecesWait" :failed="loadFailed" @retry="retryLoad"/>
  <ul v-if="pieces.length" class="tt-piece-list">
    <li v-for="s in pieces" :key="s.id" class="tt-piece" :data-done="on(isClosed(s.status))" :data-selected="on(store.selectedId === s.id)" :data-saved="on(saved['piece' + s.id])">
      <span class="tt-anchor" data-menu-anchor><span class="tt-status-block tt-piece-status" :data-status="statusKind(s.status)" :data-color="statusColor(s.status)" role="button" tabindex="0" aria-haspopup="listbox" :aria-expanded="menuOpen('status', 'piece:' + s.id) ? 'true' : 'false'" :aria-label="t('col.status') + ': ' + t('status.' + s.status) + ' · ' + s.title" :title="statusTitle(s.status)" data-edit @click.stop="togglePieceStatus(s.id)" @keydown.enter.prevent="togglePieceStatus(s.id)" @keydown.space.prevent="togglePieceStatus(s.id)"><span class="tt-status-name">{{ t('status.' + s.status) }}</span></span><StatusMenu v-if="menuOpen('status', 'piece:' + s.id)" :current="s.status" piece @pick="pickPieceStatus(s, $event)"/></span>
      <a class="tt-piece-title" :href="'/?task=' + s.id" :title="s.title" @click="openPiece(s.id, $event)">{{ s.title }}</a>
      <span class="tt-piece-people"><People :people="s.assignees"/></span>
    </li>
  </ul>
  <div v-if="canAddPiece" ref="pieceAdd" class="tt-piece-add"><span class="tt-new-mark" aria-hidden="true">+</span><input ref="pieceInput" class="tt-new-input tt-piece-input" type="text" v-model="pieceTitle" :placeholder="t('new.subtask')" :aria-label="t('new.subtask')" :aria-describedby="pieceHintId" maxlength="200" enterkeyhint="go" :disabled="pieceBusy" @keydown.enter.prevent="addPiece" @keydown.esc="onPieceEscape"><kbd class="tt-key tt-key-enter" :data-armed="on(Boolean(pieceTitle.trim()))" aria-hidden="true" @click="addPiece">{{ t('key.enter') }}</kbd><span class="tt-sr" :id="pieceHintId">{{ t('new.enterHintSub') }}</span><span class="tt-anchor tt-piece-who-at" data-menu-anchor><span class="tt-piece-who" role="button" tabindex="0" aria-haspopup="listbox" :aria-expanded="menuOpen('people', pieceMenuKey) ? 'true' : 'false'" :aria-label="pieceWhoLabel" :title="pieceWhoLabel" :data-empty="on(!pieceWho.length)" @click.stop="togglePieceWho" @keydown.enter.prevent="togglePieceWho" @keydown.space.prevent="togglePieceWho" @keydown.esc="onPieceWhoEscape"><template v-if="pieceWho.length"><span class="tt-discs"><Disc v-for="p in pieceDiscs" :key="p.id" :person="p"/></span><span v-if="pieceWho.length === 1 && !phone" ref="pieceName" class="tt-piece-who-name" :data-hidden="on(!pieceNamed)">{{ personName(pieceWho[0]) }}</span><span v-if="pieceMore" class="tt-more">+{{ pieceMore }}</span></template><span v-else class="tt-piece-nobody" aria-hidden="true">+</span></span><PeopleMenu v-if="menuOpen('people', pieceMenuKey)" :selected="pieceIds" :board="task.board" @toggle="pickPieceWho"/></span></div>
</div>
<div class="tt-comments">
  <h3 class="tt-zone-h">{{ t('panel.comments') }}<span v-if="commentsCount" class="tt-count">{{ commentsCount }}</span></h3>
  <LoadLine v-if="commentsWait" :failed="loadFailed" @retry="retryLoad"/>
  <div v-for="c in task.comments || []" :key="c.id" class="tt-comment" :data-saved="on(c.id === savedComment)">
    <div class="tt-comment-meta"><Disc :person="c.author"/><span>{{ personName(c.author) }}</span><time :datetime="c.created_at">{{ formatStamp(c.created_at) }}</time></div>
    <p v-if="c.body" v-html="linkifyComment(c.body, mentionChips(c.mentions))"></p>
    <template v-if="c.attachments && c.attachments.length">${fileStrip('c.attachments')}</template>
  </div>
  <div class="tt-composer"><div class="tt-mention-anchor" data-menu-anchor><textarea ref="composer" v-model="comment" :placeholder="t('panel.writeComment')" :aria-label="t('panel.writeComment')" maxlength="4000" aria-autocomplete="list" :aria-activedescendant="mentionOpen('comment') ? mentionActive : null" @keydown="onComposerKey" @paste="onComposerPaste" @input="readMention('comment', $event)" @click="readMention('comment', $event)" @keyup="readMention('comment', $event)" @blur="closeMention"></textarea><MentionMenu v-if="mentionOpen('comment')" :people="mentionPeople" :active="mention.index" :at="mention.at" @pick="pickMention" @hover="mention.index = $event"/></div>
  <p v-if="unseenMentions.length" class="tt-mention-unseen" role="status">{{ t('mention.unseen', { handles: unseenMentions.join(', ') }) }}</p>
  <div v-if="tray.items.length || tray.notes.length" class="tt-tray">
    <ul v-if="tray.items.length" class="tt-files" :aria-label="t('files.head')"><li v-for="f in tray.items" :key="f.key" class="tt-file" :data-kind="f.url ? 'image' : 'doc'" :data-big="on(f.big)">
      <span v-if="f.url" class="tt-thumb" :title="f.name + ' · ' + sizeText(f.size, store.lang)"><img :src="f.url" alt=""></span>
      <span v-else class="tt-chip-file" :title="f.name"><span class="tt-file-name">{{ f.name }}</span><span class="tt-file-size">{{ sizeText(f.size, store.lang) }}</span></span>
      <button type="button" class="tt-file-x" :aria-label="t('files.remove', { name: f.name })" :title="t('files.remove', { name: f.name })" @click="removeTrayFile(f.key)"><span aria-hidden="true">×</span></button>
    </li></ul>
    <p v-for="n in tray.notes" :key="n.key" class="tt-file-note" role="alert"><span class="tt-file-note-text">{{ noteText(n) }}</span><button type="button" class="tt-file-x" :aria-label="t('files.dismiss')" :title="t('files.dismiss')" @click="dismissNote(n.key)"><span aria-hidden="true">×</span></button></p>
  </div>
  <p v-if="tray.ask" class="tt-file-ask" role="alert"><span class="tt-file-ask-text">{{ t('files.bigAsk') }} <span class="tt-file-ask-names">{{ trayBig }}</span></span> <button type="button" class="tt-btn-text" @click="cancelAsk" @keydown.esc.stop.prevent="cancelAsk">{{ t('dialog.cancel') }}</button><button type="button" class="tt-btn-text" data-primary :disabled="sending" @click="sendAnyway" @keydown.esc.stop.prevent="cancelAsk">{{ t('files.sendAnyway') }}</button></p>
  <div class="tt-composer-row"><span class="tt-hint tt-comment-hint"><kbd class="tt-key" aria-hidden="true">{{ t('key.ctrl') }}</kbd><kbd class="tt-key" aria-hidden="true">{{ t('key.enter') }}</kbd> <span class="tt-sr">Ctrl+Enter</span><span class="tt-hint-word">{{ t('panel.sends') }}</span></span><input ref="fileInput" class="tt-file-input" type="file" multiple :accept="ACCEPT" tabindex="-1" aria-hidden="true" @change="onFilesPicked"><button class="tt-attach" type="button" :aria-label="t('files.attach')" :title="t('files.attach')" @click="pickFiles" @keydown.esc="onAskEscape"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M13.5 7.5 8.1 12.9a3.2 3.2 0 0 1-4.5-4.5L9 3a2.1 2.1 0 0 1 3 3l-5.3 5.3a1 1 0 0 1-1.5-1.5L10 5"/></svg></button><button class="tt-btn-text" type="button" data-primary :disabled="sending" @click="sendComment" @keydown.esc="onAskEscape">{{ t('panel.comment') }}</button></div></div>
</div>
<div class="tt-activity">
  <h3 class="tt-zone-h">{{ t('panel.activity') }}</h3>
  <LoadLine v-if="activityWait" :failed="loadFailed" @retry="retryLoad"/>
  <div v-for="(line, i) in activityShown" :key="i">{{ line }}<details v-if="previousAt[i + activityHidden]" class="tt-prev"><summary class="tt-show-all">{{ t('panel.showPrevious') }}</summary><textarea class="tt-edit-desc" readonly :aria-label="t('panel.showPrevious')" :value="previousAt[i + activityHidden]"></textarea></details></div>
  <a v-if="activityHidden" class="tt-show-all" href="#" role="button" @click.prevent="allActivity = true" @keydown.space.prevent="allActivity = true">{{ t('panel.showAll', { n: activity.length }) }}</a>
</div>
<div v-if="canDelete" class="tt-delete"><a href="#" role="button" @click.prevent="askDelete" @keydown.space.prevent="askDelete">{{ t('panel.delete') }}</a></div>
</div>
</div>`,
};
