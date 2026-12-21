// A table row and a context row (TT-48: part of components.js).
import { dateOfStamp, formatDate, isOverdue } from '../format.js';
import { opensMenu } from '../rowmenu.js';
import { isClosed, statusColor, statusKind, statusTitle } from '../statuses.js';
import { isSubtask, rowKey } from '../tree.js';
import { boardName, closeTask, flashSaved, moveByKey, openRowMenu, openTask, patchTask, personName, setExpanded, store, t, toggleExpanded } from '../store.js';
import { Check, DOUBLE_CLICK_MS, isPlainClick, lateText, stepTitle, taskDateTip, toggleId } from './cells.js';
import { Author, People } from './faces.js';
import { Grip } from './head.js';
import { DateMenu, PeopleMenu, StatusMenu } from './pickers.js';
import { menuOpen, on, rectOf, toggleMenu } from './popover.js';
import { Bubble, Clip, RowMore, Toggle } from './row-parts.js';
import { BoardTag } from './board.js';

// ---------------------------------------------------------------- a table row

export const TaskRow = {
  name: 'TaskRow',
  components: { People, Author, StatusMenu, PeopleMenu, DateMenu, Check, Grip, Toggle, Bubble, Clip, RowMore, BoardTag },
  props: {
    task: { type: Object, required: true },
    withLabel: Boolean, // the Label column (folds away on a narrow desktop)
    withAuthor: Boolean, // TT-39: the Author column (folds with Label, and on a table up to AUTHOR_PX)
    withBoard: Boolean, // the Board column (My tasks lists several boards)
    doneTab: Boolean,
    movable: Boolean, // TT-26: the row can be dragged and moved with Alt+Arrow (a board's own order)
    // TT-17 (tree.js rows): a nested subtask (depth 1, `last` closes its parent's block and the
    // connector line), a parent's count (`kids` / `done`) and state (`expanded`), a subtask
    // listed flat with its parent's title after its own (`tail`: My tasks).
    depth: { type: Number, default: 0 },
    last: Boolean,
    first: Boolean, // the first nested row of its block: it carries the block's id (the toggle's aria-controls)
    controls: Boolean, // an expanded parent whose block has a row
    hasKids: Boolean,
    kids: { type: Number, default: 0 },
    done: { type: Number, default: 0 },
    expanded: Boolean,
    tail: Boolean,
    // TT-33 (F5b, TT-36's context look): a parent kept only because one of its pieces matches the
    // filter: muted title and cells, a muted status, no grip, no inline edit; a click opens the drawer.
    // TT-36: the same look for a frame row of My tasks (a parent or a piece I am not on).
    muted: Boolean,
    // TT-36: a frame row the list no longer holds, kept while my piece under it folds away, folds with it.
    folding: Boolean,
  },
  data() {
    return { editing: false, draft: '', clickedAt: 0, wasOpen: false, saved: {} };
  },
  setup() {
    return { t, store, on, statusKind, statusColor, statusTitle, isClosed, formatDate, boardName, menuOpen, personName };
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
    // A Done row reads as done (muted) on the Done tab and, for a Done subtask
    // kept under its open parent, on the Open tab too, its deadline struck there (TT-17).
    // TT-38b: any status that closes the task.
    finished() {
      return this.doneTab || isClosed(this.task.status);
    },
    // The Done tab's date column (TT-28, UX round 1 F16): the day the task was
    // closed, the deadline in the tooltip, and a missed one said in words after
    // the day ("3 days late", TT-56: the struck date read as "cancelled").
    closedOn() {
      return this.doneTab && this.task.closed_at ? dateOfStamp(this.task.closed_at) : '';
    },
    late() {
      return lateText(this.task, this.closedOn);
    },
    dateTip() {
      return taskDateTip(this.task, this.doneTab); // TT-63 (R5): by the task's status, not the tab alone
    },
    progressLabel() {
      return t('tree.progress', { done: this.done, total: this.kids });
    },
    tailText() {
      if (!this.tail || !isSubtask(this.task)) return '';
      return t('tree.in', { id: this.task.parent_id, parent: this.task.parent_title || '' });
    },
    // Every name, for the tooltip of a collapsed cell ("Anna Kh., Taras +3") and the aria label.
    peopleNames() {
      return (this.task.assignees || []).map(personName).join(', ');
    },
    peopleLabel() {
      return `${t('col.assignees')}: ${this.peopleNames || t('value.unassigned')}`;
    },
    dateLabel() {
      if (this.doneTab) return `${t('col.closed')}: ${this.closedOn ? formatDate(this.closedOn) : ''}${this.late ? ` · ${this.late}` : ''}`;
      return `${t('col.deadline')}: ${this.task.deadline ? formatDate(this.task.deadline) : t('value.noDate')}`;
    },
    assigneeIds() {
      return (this.task.assignees || []).map((person) => person.id);
    },
    // TT-26: this row is the one being carried, or the one the drop line points at
    // (TT-17: the line's row and edge come from tree.js, so a parent's line can
    // sit on the last row of an expanded block).
    dragged() {
      return Boolean(store.drag && store.drag.id === this.task.id);
    },
    dropMark() {
      const drag = store.drag;
      if (!drag || !drag.valid || !drag.mark || drag.mark.key !== this.key) return null;
      return drag.mark.edge;
    },
    // TT-34: the cell at the row's end, where the `⋯` sits.
    lastCol() {
      if (this.withBoard) return 'board';
      return this.withLabel ? 'label' : 'date';
    },
  },
  methods: {
    // TT-34: a right click opens the row menu at the pointer (Shift keeps the
    // browser's own menu; a field being typed in keeps it too).
    onContext(event) {
      if (event.shiftKey || this.editing || store.drag) return;
      if (event.target.closest('input, textarea, .tt-pop')) return;
      event.preventDefault();
      const at = { left: event.clientX, right: event.clientX, top: event.clientY, bottom: event.clientY };
      openRowMenu(this.task.id, at);
    },
    // Shift+F10 / the Menu key on the focused row: under the `⋯` at its end.
    openMenuFromKey() {
      const more = this.$el.querySelector('.tt-row-more');
      const focused = document.activeElement && this.$el.contains(document.activeElement) ? document.activeElement : this.$el;
      if (more) openRowMenu(this.task.id, rectOf(more), { align: 'end' });
      else openRowMenu(this.task.id, rectOf(focused));
    },
    open(event) {
      if (event && !isPlainClick(event)) return;
      if (event) event.preventDefault();
      // Remember whether this click opened the drawer, so a double-click
      // (rename) can close what its first click opened.
      if (Date.now() - this.clickedAt > DOUBLE_CLICK_MS) this.wasOpen = store.selectedId === this.task.id;
      this.clickedAt = Date.now();
      openTask(this.task.id);
    },
    onRowClick(event) {
      if (event.target.closest('input, textarea, select, button, .tt-pop, a, .tt-grip')) return;
      openTask(this.task.id);
    },
    toggleKids() {
      toggleExpanded(this.task.id);
    },
    // Alt+ArrowUp / Alt+ArrowDown on anything focused inside the row (TT-26):
    // one row up or down, one PATCH; the focus stays on the same control (Vue
    // moves the row's node, which drops the focus, so it is put back).
    // ArrowRight / ArrowLeft on the title (TT-17): show / hide the subtasks; on
    // a subtask's title ArrowLeft hides the block and goes to the parent's title.
    // ArrowUp / ArrowDown on the title (TT-69, F5b): the previous / next row's title.
    onRowKey(event) {
      if (opensMenu(event)) {
        if (this.editing || event.target.closest('input, textarea, .tt-pop')) return;
        event.preventDefault();
        this.openMenuFromKey();
        return;
      }
      if (!this.editing && stepTitle(event)) return;
      if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
        if (event.altKey || event.ctrlKey || event.metaKey || this.editing || store.menu) return;
        if (!event.target.classList || !event.target.classList.contains('tt-title')) return;
        this.onTreeKey(event);
        return;
      }
      if (!event.altKey || (event.key !== 'ArrowUp' && event.key !== 'ArrowDown')) return;
      if (!this.movable || this.muted || this.editing || store.menu) return;
      event.preventDefault();
      const control = event.target;
      if (!moveByKey(this.task.id, event.key === 'ArrowUp' ? -1 : 1)) return;
      this.$nextTick(() => {
        if (control.isConnected && document.activeElement !== control) control.focus();
        if (control.scrollIntoView) control.scrollIntoView({ block: 'nearest' });
      });
    },
    onTreeKey(event) {
      const open = event.key === 'ArrowRight';
      if (this.depth === 0) {
        if (!this.hasKids || this.expanded === open) return;
        event.preventDefault();
        setExpanded(this.task.id, open);
        return;
      }
      if (open || !isSubtask(this.task)) return;
      event.preventDefault();
      const parentId = this.task.parent_id;
      setExpanded(parentId, false);
      this.$nextTick(() => {
        const title = document.querySelector(`.tt-table tr[data-id="${parentId}"] .tt-title`);
        if (title) title.focus();
      });
    },
    toggle(kind) {
      toggleMenu(kind, this.task.id);
    },
    // One PATCH, then the "saved" flash on the cell that changed (TT-28, F9).
    async patch(fields, cell) {
      const ok = await patchTask(this.task.id, fields);
      if (ok) flashSaved(this.saved, cell);
    },
    pickStatus(status) {
      store.menu = null;
      if (status !== this.task.status) this.patch({ status }, 'status');
    },
    togglePerson(id) {
      this.patch({ assignee_ids: toggleId(this.assigneeIds, id) }, 'people');
    },
    closeDate() {
      store.menu = null;
      this.$nextTick(() => this.$refs.dateTrigger && this.$refs.dateTrigger.focus());
    },
    setDeadline(value) {
      this.closeDate();
      if ((value || null) !== (this.task.deadline || null)) this.patch({ deadline: value || null }, 'date');
    },
    startTitle() {
      if (this.muted) return; // a context row is read-only
      // A double-click renames in place: the drawer its first click opened closes.
      if (!this.wasOpen && Date.now() - this.clickedAt < DOUBLE_CLICK_MS) closeTask();
      this.draft = this.task.title;
      this.editing = true;
      this.$nextTick(() => this.$refs.titleInput && this.$refs.titleInput.select());
    },
    saveTitle() {
      if (!this.editing) return;
      this.editing = false;
      const title = this.draft.trim();
      if (title && title !== this.task.title) this.patch({ title }, 'title');
    },
    cancelTitle() {
      this.editing = false;
    },
  },
  template: `
<tr :id="depth === 1 && first ? 'tt-kids-' + task.parent_id : null" :data-id="task.id" :data-key="key" :data-depth="depth" :data-last="on(last)" :data-expanded="on(expanded)" :data-kids="on(hasKids)"
    :data-selected="on(store.selectedId === task.id)" :data-done="on(finished)" :data-saved="on(store.arrived[task.id])"
    :data-celebrate="on(celebrating)" :data-folding="on((celebration && celebration.phase === 'folding') || folding)"
    :data-unfolding="on(celebration && celebration.phase === 'unfolding')"
    :data-movable="on(movable && !muted)" :data-muted="on(muted)" :data-dragging="on(dragged)" :data-drop="dropMark" :data-menu="on(store.rowMenu && store.rowMenu.id === task.id)" @click="onRowClick" @keydown="onRowKey" @contextmenu="onContext">
  <td class="tt-cell-title"><Grip v-if="movable && !muted" :id="task.id"/><div class="tt-fold tt-titlecell" :data-saved="on(saved.title)">
    <Toggle v-if="depth === 0 && hasKids" :id="task.id" :expanded="expanded" :controls="controls ? 'tt-kids-' + task.id : null" @toggle="toggleKids"/><span v-else-if="depth === 0" class="tt-toggle-slot" aria-hidden="true"></span>
    <input v-if="editing" ref="titleInput" v-model="draft" class="tt-title-input" maxlength="200"
      @keydown.enter.prevent="saveTitle" @keydown.esc.stop.prevent="cancelTitle" @blur="saveTitle" @click.stop>
    <template v-else><a class="tt-title" :href="'/?task=' + task.id" :title="task.title" :aria-keyshortcuts="movable && !muted ? 'Alt+ArrowUp Alt+ArrowDown' : null" @click="open" @dblclick.prevent.stop="startTitle">{{ task.title }}</a><span v-if="hasKids" class="tt-count" :title="progressLabel" :aria-label="progressLabel">{{ done }}/{{ kids }}</span><span v-if="tailText" class="tt-in" :title="tailText">{{ tailText }}</span><Clip v-if="task.attachments_count > 0" :id="task.id" :count="task.attachments_count"/><Bubble :id="task.id" :count="task.comments_count || 0"/></template>
  </div></td>
  <template v-if="muted">
  <td class="tt-cell-status" data-muted><div class="tt-fold" :title="statusTitle(task.status)"><span class="tt-status">{{ t('status.' + task.status) }}</span></div></td>
  <td class="tt-cell-people"><div class="tt-fold" :title="peopleNames || null"><People :people="task.assignees"/></div></td>
  <td v-if="withAuthor" class="tt-cell-author"><div class="tt-fold" :title="task.creator ? task.creator.name : null"><Author :person="task.creator"/></div></td>
  <td class="tt-cell-date"><div class="tt-fold" :title="dateTip"><span v-if="task.deadline" class="tt-date">{{ formatDate(task.deadline) }}</span><span v-else class="tt-muted">{{ t('value.noDate') }}</span></div><RowMore v-if="lastCol === 'date'" :id="task.id"/></td>
  </template>
  <template v-else>
  <td class="tt-cell-status" :data-status="statusKind(task.status)" :data-color="statusColor(task.status)" :data-open="on(menuOpen('status', task.id))"
      :data-celebrate="on(celebrating)" data-menu-anchor @click.stop="toggle('status')">
    <div class="tt-fold" tabindex="0" role="button" aria-haspopup="listbox" :aria-expanded="menuOpen('status', task.id) ? 'true' : 'false'" :data-saved="on(saved.status)"
      :aria-label="t('col.status') + ': ' + t('status.' + task.status)" :title="statusTitle(task.status)" @keydown.enter.prevent="toggle('status')" @keydown.space.prevent="toggle('status')"><span class="tt-status"><Check v-if="celebrating"/>{{ t('status.' + task.status) }}</span></div>
    <span v-if="celebrating" class="tt-pulse" aria-hidden="true"></span>
    <StatusMenu v-if="menuOpen('status', task.id)" :current="task.status" :piece="task.parent_id != null" @pick="pickStatus"/>
  </td>
  <td class="tt-cell-people" :data-open="on(menuOpen('people', task.id))" data-menu-anchor @click.stop="toggle('people')">
    <div class="tt-fold" tabindex="0" role="button" aria-haspopup="listbox" :aria-expanded="menuOpen('people', task.id) ? 'true' : 'false'" :data-saved="on(saved.people)"
      :aria-label="peopleLabel" :title="peopleNames || null" @keydown.enter.prevent="toggle('people')" @keydown.space.prevent="toggle('people')"><People :people="task.assignees"/></div>
    <PeopleMenu v-if="menuOpen('people', task.id)" :selected="assigneeIds" :board="task.board" @toggle="togglePerson"/>
  </td>
  <td v-if="withAuthor" class="tt-cell-author"><div class="tt-fold" :title="task.creator ? task.creator.name : null"><Author :person="task.creator"/></div></td>
  <td class="tt-cell-date" :data-open="on(menuOpen('date', task.id))" data-menu-anchor @click.stop="toggle('date')">
    <div ref="dateTrigger" class="tt-fold" tabindex="0" role="button" aria-haspopup="dialog" :aria-expanded="menuOpen('date', task.id) ? 'true' : 'false'" :data-saved="on(saved.date)"
      :aria-label="dateLabel" :title="dateTip" @keydown.enter.prevent="toggle('date')" @keydown.space.prevent="toggle('date')"><template v-if="doneTab"><span v-if="closedOn" class="tt-date tt-closed">{{ formatDate(closedOn) }}</span><template v-if="late">{{ ' ' }}<span class="tt-late">{{ late }}</span></template><span v-if="!closedOn" class="tt-muted">{{ t('value.noDate') }}</span></template><template v-else><span v-if="task.deadline" class="tt-date" :data-overdue="on(overdue)" :data-struck="on(isClosed(task.status))">{{ formatDate(task.deadline) }}<span v-if="overdue" class="tt-ov">{{ t('value.overdue') }}</span></span><span v-else class="tt-muted">{{ t('value.noDate') }}</span></template></div>
    <DateMenu v-if="menuOpen('date', task.id)" :value="task.deadline || ''" @pick="setDeadline" @close="closeDate"/><RowMore v-if="lastCol === 'date'" :id="task.id"/>
  </td>
  </template>
  <td v-if="withLabel"><div class="tt-fold" :title="task.label || null">{{ task.label || '' }}</div><RowMore v-if="lastCol === 'label'" :id="task.id"/></td>
  <td v-if="withBoard"><div class="tt-fold"><BoardTag :slug="task.board"/></div><RowMore v-if="lastCol === 'board'" :id="task.id"/></td>
</tr>`,
};

// ---------------------------------------------------------------- a context row (TT-17)

// A muted row standing in for a parent that is not in this list, so its
// subtasks that ARE here are not lost: on a board's Done tab the Done pieces
// of a still-open parent (UX round 1, a teammate: "it did NOT show up in the board
// Виконано"), on the Open tab the open pieces of a Done parent. The title
// opens the parent; the status cell says why the parent itself is elsewhere.
export const ContextRow = {
  name: 'ContextRow',
  props: {
    id: { type: Number, required: true },
    title: { type: String, default: '' },
    kids: { type: Number, default: 0 },
    cols: { type: Number, default: 4 }, // the table's columns (the empty cells keep the grid)
    doneTab: Boolean,
  },
  setup() {
    return { t, on, stepTitle };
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
  template: `
<tr class="tt-context-row" :data-key="key" data-context data-depth="0" data-expanded @click="open">
  <td class="tt-cell-title"><div class="tt-fold tt-titlecell"><span class="tt-toggle-slot" aria-hidden="true"></span><a class="tt-title tt-context-title" :href="'/?task=' + id" :title="title" @click="open" @keydown="stepTitle"><span class="tt-num">#{{ id }}</span> {{ title }}</a></div></td>
  <td class="tt-cell-status tt-context-note"><div class="tt-fold">{{ note }}</div></td>
  <td v-for="n in cols - 2" :key="n"></td>
</tr>`,
};
