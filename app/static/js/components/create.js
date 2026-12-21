// The new-task row: the table's last row, the phone's create block, the "Add
// subtask" row (TT-48: part of components.js).
import { formatDate, formatDateFull } from '../format.js';
import { DEFAULT_STATUS } from '../statuses.js';
import { rowKey } from '../tree.js';
import { isPersonal } from '../views.js';
import { createSubtask, createTask, dropPiecePeople, lastInputPointer, newPeopleAtRest, personName, pickPiecePerson, piecePeople, resetNewPeople, stopAdding, store, subDraft, t, userById } from '../store.js';
import { dateTip, toggleId } from './cells.js';
import { Disc, People } from './faces.js';
import { DateMenu, LabelMenu, labelTyping, PeopleMenu } from './pickers.js';
import { menuOpen, on, toggleMenu } from './popover.js';

// ---------------------------------------------------------------- the new-task row

// Desktop (TT-23, owner; TT-25: the LAST row, on the Open tab only): the
// table's last row, drawn as an empty 40 px row waiting to be filled: a small
// "+" and a muted "New task title" in the Title cell, the default status
// muted, and muted Assign / Date / Label / Board items, each in its own
// column, each turning into its field on click. Enter in the title (or the
// label) creates the task, which appears just above this row while the title
// keeps the focus for the next one; Escape clears the field it is in (a
// second one leaves the row), Tab walks its cells. Phone: the block under the list; the title is a full-width line of
// its own, the other fields sit under it as 40 px targets.
export const NewTaskRow = {
  name: 'NewTaskRow',
  components: { Disc, People, PeopleMenu, DateMenu, LabelMenu },
  mixins: [labelTyping],
  // withLabel / withBoard: the table's Label and Board columns are shown (the
  // row follows the table's grid); boardPicker: the task needs a board picked
  // here (My tasks) - in the Board cell when that column is shown, else next
  // to the "+" in the title cell. parent (TT-17): the "Add subtask" row that
  // closes an expanded parent's block: the same row one level down, with its
  // own draft per parent, no board (the parent's is inherited). TT-72: its people
  // start as the person adding the piece while they are on the parent (an
  // assignee, or its creator), shown in the Assign cell before Enter; the first
  // pick replaces them.
  props: { withLabel: Boolean, withAuthor: Boolean, withBoard: Boolean, boardPicker: Boolean, phone: Boolean, parent: { type: Number, default: null }, first: Boolean },
  setup() {
    return { t, store, on, personName, formatDate, formatDateFull, menuOpen, DEFAULT_STATUS };
  },
  computed: {
    sub() {
      return this.parent !== null;
    },
    draft() {
      return this.sub ? subDraft(this.parent) : store.newTask;
    },
    // TT-93: the board the new task goes on (a piece: its parent's), for its people menu.
    boardSlug() {
      if (this.sub) {
        const parent = store.tasks.find((task) => task.id === this.parent) || (store.detail && store.detail.id === this.parent ? store.detail : null);
        return parent ? parent.board : '';
      }
      return isPersonal(store.board) ? this.draft.board || '' : store.board;
    },
    // The key of this row's menus (store.menu) and its DOM key (`data-key`).
    menuKey() {
      return this.sub ? `new:${this.parent}` : 'new';
    },
    labelKey() {
      return this.menuKey;
    },
    labelValue() {
      return this.draft.label;
    },
    key() {
      return this.sub ? rowKey('add', this.parent) : 'new';
    },
    placeholder() {
      return t(this.sub ? 'new.subtask' : 'new.title');
    },
    // The Enter keycap at the input's right end (TT-28, owner: "Enter saves but I
    // had to guess"): muted on the empty row, armed once there is text; the hidden
    // sentence is what the input describes itself with.
    hintId() {
      return `tt-key-hint-${this.menuKey}`;
    },
    hintText() {
      return t(this.sub ? 'new.enterHintSub' : 'new.enterHint');
    },
    armed() {
      return Boolean(this.draft.title.trim());
    },
    // The row's people as a create sends them: the create row's draft (the automatic "me" on My
    // tasks included), an "Add subtask" row's pre-fill until a pick (TT-72, store `piecePeople`).
    people() {
      return this.sub ? piecePeople(this.parent, this.draft) : this.draft.assignees;
    },
    picked() {
      return this.people.map((id) => userById(id) || { id, name: `#${id}` });
    },
    peopleLabel() {
      const names = this.picked.map(personName).join(', ');
      return `${t('col.assignees')}: ${names || t('new.assign')}`;
    },
    dateLabel() {
      return `${t('col.deadline')}: ${this.draft.deadline ? formatDateFull(this.draft.deadline) : t('new.date')}`;
    },
    dateTip() {
      return dateTip(this.draft.deadline);
    },
    // TT-17: a subtask dragged over its block's "Add subtask" row lands last; the line is drawn
    // on the last sibling (tree.js), but a parent carried below the block draws it here.
    dropMark() {
      const drag = store.drag;
      if (!this.sub || !drag || !drag.valid || !drag.mark || drag.mark.key !== this.key) return null;
      return drag.mark.edge;
    },
    // The kind of this row's menu that is open (people, date, label), or null.
    openMenu() {
      return store.menu && store.menu.key === this.menuKey ? store.menu.kind : null;
    },
  },
  watch: {
    // TT-69 (UX round 3, F4e: after a date picked with the mouse, Enter reopened the
    // calendar and created nothing): a menu of the table's create row closed by the
    // pointer (a click outside it) while the row holds a title gives the focus to that
    // title, so Enter creates (the keycap's promise), unless the click put it somewhere;
    // after the popovers' own return to the trigger (a task: the mousedown's blur comes
    // first). An empty row lets the click take the focus away (the poll holds while a
    // field of the list has it).
    openMenu(now, before) {
      if (!before || now || this.phone) return;
      window.setTimeout(() => {
        if (!lastInputPointer() || !this.draft.title.trim()) return;
        const active = document.activeElement;
        if (active && active !== document.body && active.isConnected) return;
        if (this.$refs.title) this.$refs.title.focus({ preventScroll: true });
      }, 0);
    },
  },
  methods: {
    // Where the focus goes after a pick closed a menu of this row (TT-69, F4e): the
    // title after a pointer pick on the table's row (Enter then creates), the menu's
    // trigger after a pick from the keyboard (TT-33 #7) and on the phone block (a
    // focused title would raise the phone's keyboard; the block has its Add button).
    afterPick(trigger) {
      const target = !this.phone && lastInputPointer() ? this.$refs.title : trigger;
      this.$nextTick(() => target && target.focus({ preventScroll: true }));
    },
    pickLabel(label) {
      this.setLabel(label);
      this.closeLabels();
      if (!this.phone && lastInputPointer()) this.afterPick(null);
    },
    setLabel(label) {
      this.draft.label = label;
    },
    onLabelEnter() {
      this.add();
    },
    onLabelEscape(event) {
      this.onEscape(event, 'label');
    },
    togglePicker() {
      toggleMenu('people', this.menuKey);
    },
    togglePick(id) {
      if (this.sub) {
        pickPiecePerson(this.parent, this.draft, id); // TT-72: the first pick replaces the pre-fill
        return;
      }
      this.draft.assignees = toggleId(this.draft.assignees, id);
      this.draft.autoMine = false;
    },
    toggleDate() {
      toggleMenu('date', this.menuKey);
    },
    closeDate() {
      store.menu = null;
      this.afterPick(this.$refs.dateTrigger);
    },
    setDate(value) {
      this.draft.deadline = value || '';
      this.closeDate();
    },
    onDateKey(event) {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        this.toggleDate();
      } else if (event.key === 'Backspace' || event.key === 'Delete') {
        this.draft.deadline = '';
      } else if (event.key === 'Escape') {
        this.onEscape(event, 'deadline');
      }
    },
    // Escape in a field of the row (TT-25, review of TT-23; the Assign and Date
    // cells since the review of TT-25, S3): the first press clears that field
    // only (a sheet reverts the cell, not the row; Assign goes back to nobody,
    // or to the automatic "me" on My tasks; TT-72: an "Add subtask" row's people,
    // its pre-fill too, go as any pick does, to nobody), the second, on a field
    // at rest, leaves the row; neither reaches the page (the drawer stays). With
    // a menu open the menu closes first.
    onEscape(event, field) {
      if (store.menu) return;
      event.preventDefault();
      event.stopPropagation();
      if (field === 'assignees' && this.sub) {
        if (this.people.length) dropPiecePeople(this.draft);
        else event.target.blur();
      } else if (field === 'assignees') {
        if (newPeopleAtRest(this.draft)) event.target.blur();
        else resetNewPeople(this.draft);
      } else if (this.draft[field]) {
        this.draft[field] = '';
      } else {
        event.target.blur();
      }
    },
    // TT-34: the "Add subtask" row the row menu opened under a parent with no
    // piece yet goes once the focus leaves it with nothing typed.
    onLeave(event) {
      if (!this.sub || this.draft.title.trim()) return;
      if (event.relatedTarget && this.$el.contains(event.relatedTarget)) return;
      if (store.menu) return;
      stopAdding(this.parent);
    },
    // One POST; the title keeps (or takes back) the focus for the next task.
    // TT-54 (review MF1): the row is never locked while the task saves, so the
    // answer takes the focus only where nobody is typing: the title itself, no
    // element (a click on the Enter keycap), the row's Add button, or the label
    // whose Enter sent the task once the answer emptied it. A field or a menu of
    // the row the person moved to meanwhile keeps the focus and what it holds.
    async add() {
      const from = document.activeElement;
      const ok = this.sub ? await createSubtask(this.parent) : await createTask();
      if (!ok) return;
      this.$nextTick(() => {
        const title = this.$refs.title;
        if (title && this.focusIsFree(document.activeElement, from)) title.focus();
      });
    },
    focusIsFree(now, from) {
      if (!now || now === document.body || now === this.$refs.title) return true;
      if (!this.$el.contains(now)) return false;
      if (now.matches('.tt-btn-add')) return true;
      return now === from && now.matches('input') && !now.value;
    },
  },
  template: `
<div v-if="phone" class="tt-mnew" data-new-task>
  <div class="tt-mnew-line"><span class="tt-new-mark" aria-hidden="true">+</span><input ref="title" class="tt-mnew-title" type="text" v-model="draft.title" :placeholder="placeholder" :aria-label="placeholder" :aria-describedby="hintId" maxlength="200" enterkeyhint="go" @keydown.enter.prevent="add" @keydown.esc="onEscape($event, 'title')"><kbd class="tt-key tt-key-enter" :data-armed="on(armed)" aria-hidden="true" @click="add">{{ t('key.enter') }}</kbd><span class="tt-sr" :id="hintId">{{ hintText }}</span></div>
  <div class="tt-mnew-fields">
    <select v-if="boardPicker" v-model="draft.board" class="tt-mnew-ctl" :data-empty="on(!draft.board)" :aria-label="t('new.board')"><option value="">{{ t('new.board') }}</option><option v-for="b in store.boards" :key="b.slug" :value="b.slug">{{ b.name }}</option></select>
    <button class="tt-mnew-ctl" type="button" data-menu-anchor :data-empty="on(!picked.length)" :aria-label="peopleLabel" @click.stop="togglePicker" @keydown.esc="onEscape($event, 'assignees')"><span v-if="picked.length" class="tt-discs"><Disc v-for="p in picked" :key="p.id" :person="p"/></span><template v-else>{{ t('new.assign') }}</template></button>
    <button ref="dateTrigger" class="tt-mnew-ctl" type="button" data-menu-anchor :data-empty="on(!draft.deadline)" :aria-label="dateLabel" :title="dateTip" @click.stop="toggleDate" @keydown.esc="onEscape($event, 'deadline')">{{ draft.deadline ? formatDate(draft.deadline) : t('new.date') }}</button>
    <input class="tt-mnew-ctl" type="text" v-model="draft.label" :placeholder="t('new.label')" :aria-label="t('new.label')" maxlength="60" enterkeyhint="go" autocomplete="off" data-menu-anchor @focus="openLabels" @input="openLabels" @blur="closeLabels" @keydown="onLabelKey">
    <button class="tt-mnew-ctl tt-btn-add" type="button" :data-primary="on(draft.title.trim())" :aria-label="t('new.add')" @click="add">{{ t('new.addShort') }}</button>
  </div>
  <PeopleMenu v-if="menuOpen('people', menuKey)" :selected="people" :board="boardSlug" @toggle="togglePick"/>
  <DateMenu v-if="menuOpen('date', menuKey)" :value="draft.deadline" @pick="setDate" @close="closeDate"/>
  <LabelMenu v-if="labelOpen && labelList.length" :options="labelList" :active="labelIndex" @pick="pickLabel"/>
</div>
<tr v-else :id="sub && first ? 'tt-kids-' + parent : null" @focusout="onLeave" :class="sub ? 'tt-sub-tr' : 'tt-new-tr'" :data-new-task="sub ? null : ''" :data-new-subtask="sub ? '' : null" :data-key="key" :data-depth="sub ? 1 : 0" :data-last="on(sub)" :data-parent="sub ? parent : null" :data-drop="dropMark">
  <td class="tt-new-title tt-cell-title"><div class="tt-new-cell tt-titlecell"><span class="tt-toggle-slot tt-new-mark" aria-hidden="true">+</span><input ref="title" class="tt-new-input tt-grow" type="text" v-model="draft.title" :placeholder="placeholder" :aria-label="placeholder" :aria-describedby="hintId" maxlength="200" @keydown.enter.prevent="add" @keydown.esc="onEscape($event, 'title')"><kbd class="tt-key tt-key-enter" :data-armed="on(armed)" aria-hidden="true" @click="add">{{ t('key.enter') }}</kbd><select v-if="boardPicker && !withBoard && !sub" v-model="draft.board" class="tt-new-select tt-new-board-inline" :data-empty="on(!draft.board)" :aria-label="t('new.board')"><option value="">{{ t('new.board') }}</option><option v-for="b in store.boards" :key="b.slug" :value="b.slug">{{ b.name }}</option></select><span class="tt-sr" :id="hintId">{{ hintText }}</span></div></td>
  <td class="tt-new-status">{{ t('status.' + DEFAULT_STATUS) }}</td>
  <td class="tt-cell-people" :data-open="on(menuOpen('people', menuKey))" data-menu-anchor @click.stop="togglePicker">
    <div class="tt-fold" tabindex="0" role="button" aria-haspopup="listbox" :aria-expanded="menuOpen('people', menuKey) ? 'true' : 'false'" :aria-label="peopleLabel"
      @keydown.enter.prevent="togglePicker" @keydown.space.prevent="togglePicker" @keydown.esc="onEscape($event, 'assignees')"><People v-if="picked.length" :people="picked"/><span v-else class="tt-muted">{{ t('new.assign') }}</span></div>
    <PeopleMenu v-if="menuOpen('people', menuKey)" :selected="people" :board="boardSlug" @toggle="togglePick"/>
  </td>
  <td v-if="withAuthor" class="tt-cell-author"></td>
  <td class="tt-cell-date" :data-open="on(menuOpen('date', menuKey))" data-menu-anchor @click.stop="toggleDate">
    <div ref="dateTrigger" class="tt-fold" tabindex="0" role="button" aria-haspopup="dialog" :aria-expanded="menuOpen('date', menuKey) ? 'true' : 'false'" :aria-label="dateLabel" :title="dateTip"
      @keydown="onDateKey"><span v-if="draft.deadline" class="tt-date">{{ formatDate(draft.deadline) }}</span><span v-else class="tt-muted">{{ t('new.date') }}</span></div>
    <DateMenu v-if="menuOpen('date', menuKey)" :value="draft.deadline" @pick="setDate" @close="closeDate"/>
  </td>
  <td v-if="withLabel" class="tt-cell-label" :data-open="on(labelOpen)" data-menu-anchor><input class="tt-new-input" type="text" v-model="draft.label" :placeholder="t('new.label')" :aria-label="t('new.label')" maxlength="60" autocomplete="off" @focus="openLabels" @input="openLabels" @blur="closeLabels" @keydown="onLabelKey"><LabelMenu v-if="labelOpen && labelList.length" :options="labelList" :active="labelIndex" @pick="pickLabel"/></td>
  <td v-if="withBoard"><select v-if="!sub" v-model="draft.board" class="tt-new-select" :data-empty="on(!draft.board)" :aria-label="t('new.board')"><option value="">{{ t('new.board') }}</option><option v-for="b in store.boards" :key="b.slug" :value="b.slug">{{ b.name }}</option></select></td>
</tr>`,
};
