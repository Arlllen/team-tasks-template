// The phone's blocks: a task and a context parent (TT-48: part of components.js).
import { dateOfStamp, formatDate, isOverdue } from '../format.js';
import { isClosed, statusColor, statusKind, statusTitle } from '../statuses.js';
import { isSubtask, rowKey } from '../tree.js';
import { boardName, openTask, patchTask, personName, store, t, toggleExpanded } from '../store.js';
import { Check, isPlainClick, lateText, stepTitle, taskDateTip } from './cells.js';
import { People } from './faces.js';
import { StatusMenu } from './pickers.js';
import { menuOpen, on, toggleMenu } from './popover.js';
import { BoardTag } from './board.js';
import { Bubble, Clip, RowMore } from './row-parts.js';

// ---------------------------------------------------------------- a phone block

// TT-17: a parent's block shows the `2/5` count with a chevron (a 44 px tap
// target) and expands its pieces inline; a nested block is indented with a
// rule at its left; a subtask listed flat (My tasks) says whose piece it is
// in its meta line ("частина: <parent>"). TT-28 (F18): the label is a small
// pill and the board sits last, muted, so the meta line is not one grey; the
// block takes the focus back when its sheet closes (tabindex -1).
export const TaskBlock = {
  name: 'TaskBlock',
  components: { People, Check, StatusMenu, Bubble, Clip, RowMore, BoardTag },
  props: {
    task: { type: Object, required: true },
    withBoard: Boolean,
    depth: { type: Number, default: 0 },
    last: Boolean,
    hasKids: Boolean,
    kids: { type: Number, default: 0 },
    done: { type: Number, default: 0 },
    expanded: Boolean,
    tail: Boolean,
    doneTab: Boolean,
    muted: Boolean, // TT-33 (F5b): a parent kept only for a matching piece: muted, its status not a button; TT-36: a frame block of My tasks
    folding: Boolean, // TT-36: a frame block kept while my piece in it folds away, folds with it
  },
  setup() {
    return { t, on, store, statusKind, statusColor, statusTitle, isClosed, formatDate, boardName, menuOpen, stepTitle };
  },
  computed: {
    key() {
      return rowKey('t', this.task.id);
    },
    celebration() {
      return store.celebrating[this.task.id] || null;
    },
    // TT-38b: a quiet fold (another status that closes the task) has no check mark and no pulse.
    celebrating() {
      return Boolean(this.celebration && this.celebration.phase !== 'unfolding' && !this.celebration.quiet);
    },
    overdue() {
      return isOverdue(this.task);
    },
    finished() {
      return this.doneTab || isClosed(this.task.status); // TT-38b: any status that closes the task
    },
    closedOn() {
      return this.doneTab && this.task.closed_at ? dateOfStamp(this.task.closed_at) : '';
    },
    // TT-56: a missed deadline in words after the closing day, as the table says it.
    late() {
      return lateText(this.task, this.closedOn);
    },
    dateTip() {
      return taskDateTip(this.task, this.doneTab); // TT-63 (R5): by the task's status, not the tab alone
    },
    toggleLabel() {
      return `${t(this.expanded ? 'tree.collapse' : 'tree.expand')}: ${t('tree.progress', { done: this.done, total: this.kids })}`;
    },
    // TT-39: "from Anna" under the title, as the bot's /tasks says it: the
    // requester when it is not the reader (the "I asked" view: never).
    byText() {
      const creator = this.task.creator;
      if (!creator || (store.me && creator.id === store.me.id)) return '';
      return t('value.by', { name: personName(creator) });
    },
    // TT-33 (F15): the table's words on the phone too ("у #17 Видео для…"; "частина:" is retired).
    tailText() {
      if (!this.tail || !isSubtask(this.task)) return '';
      return t('tree.in', { id: this.task.parent_id, parent: this.task.parent_title || '' });
    },
  },
  methods: {
    open(event) {
      if (event && !isPlainClick(event)) return;
      if (event) event.preventDefault();
      openTask(this.task.id);
    },
    toggleKids() {
      toggleExpanded(this.task.id);
    },
    // TT-33 (F4): the card's status is its own button with the status menu
    // (a tap elsewhere on the card opens the task, as before).
    toggleStatus() {
      toggleMenu('status', this.task.id);
    },
    pickStatus(status) {
      store.menu = null;
      if (status !== this.task.status) patchTask(this.task.id, { status });
    },
  },
  template: `
<div class="tt-block" tabindex="-1" :data-id="task.id" :data-key="key" :data-depth="depth" :data-last="on(last)" :data-expanded="on(expanded)" :data-done="on(finished)" :data-muted="on(muted)" :data-saved="on(store.arrived[task.id])"
     :data-celebrate="on(celebrating)" :data-folding="on((celebration && celebration.phase === 'folding') || folding)"
     :data-unfolding="on(celebration && celebration.phase === 'unfolding')" @click="open">
  <div class="tt-block-head">
    <a class="tt-title" :href="'/?task=' + task.id" @click.stop="open" @keydown="stepTitle">{{ task.title }}</a><Clip v-if="task.attachments_count > 0" :id="task.id" :count="task.attachments_count"/><Bubble :id="task.id" :count="task.comments_count || 0"/>
    <button v-if="hasKids" type="button" class="tt-toggle tt-toggle-m" :aria-expanded="expanded ? 'true' : 'false'" :aria-label="toggleLabel" @click.stop="toggleKids"><span class="tt-count">{{ done }}/{{ kids }}</span><svg class="tt-chevron" viewBox="0 0 10 10" aria-hidden="true"><path d="M3.5 2 6.5 5 3.5 8"/></svg></button><RowMore :id="task.id" tabbable/>
  </div>
  <p v-if="byText" class="tt-block-by" :title="task.creator.name">{{ byText }}</p>
  <div class="tt-meta">
    <span v-if="muted" class="tt-status-block tt-status-muted" :title="statusTitle(task.status)"><span class="tt-status-name">{{ t('status.' + task.status) }}</span></span>
    <span v-else class="tt-anchor" data-menu-anchor><button type="button" class="tt-status-block tt-block-status" :data-status="statusKind(task.status)" :data-color="statusColor(task.status)" aria-haspopup="listbox" :aria-expanded="menuOpen('status', task.id) ? 'true' : 'false'" :aria-label="t('col.status') + ': ' + t('status.' + task.status)" :title="statusTitle(task.status)" @click.stop="toggleStatus"><Check v-if="celebrating"/><span class="tt-status-name">{{ t('status.' + task.status) }}</span></button><StatusMenu v-if="menuOpen('status', task.id)" :current="task.status" :piece="task.parent_id != null" @pick="pickStatus"/></span>
    <span :title="dateTip"><template v-if="doneTab && closedOn"><span class="tt-date tt-closed">{{ formatDate(closedOn) }}</span><template v-if="late">{{ ' ' }}<span class="tt-late">{{ late }}</span></template></template><span v-else-if="task.deadline" class="tt-date" :data-overdue="on(overdue)" :data-struck="on(isClosed(task.status) && !doneTab)">{{ formatDate(task.deadline) }}<span v-if="overdue" class="tt-ov">{{ t('value.overdue') }}</span></span><span v-else class="tt-muted">{{ t('value.noDate') }}</span></span>
    <People :people="task.assignees"/>
    <span v-if="task.label" class="tt-label-pill">{{ task.label }}</span>
    <span v-if="tailText" class="tt-in">{{ tailText }}</span>
    <span v-if="withBoard" class="tt-block-board"><BoardTag :slug="task.board"/></span>
  </div>
  <span v-if="celebrating" class="tt-pulse" aria-hidden="true"></span>
</div>`,
};

// The phone's context block (the parent of nested pieces that is not in this list).
export const ContextBlock = {
  name: 'ContextBlock',
  props: { id: { type: Number, required: true }, title: { type: String, default: '' }, doneTab: Boolean },
  setup() {
    return { t, stepTitle };
  },
  computed: {
    key() {
      return rowKey('c', this.id);
    },
    note() {
      return t(this.doneTab ? 'tree.parentOpen' : 'tree.parentDone');
    },
  },
  methods: {
    open(event) {
      if (event && !isPlainClick(event)) return;
      if (event) event.preventDefault();
      openTask(this.id);
    },
  },
  template: `<div class="tt-block tt-block-context" :data-key="key" data-context data-depth="0" data-expanded @click="open"><div class="tt-block-head"><a class="tt-title tt-context-title" :href="'/?task=' + id" @click.stop="open" @keydown="stepTitle"><span class="tt-num">#{{ id }}</span> {{ title }}</a></div><div class="tt-meta"><span class="tt-muted">{{ note }}</span></div></div>`,
};
