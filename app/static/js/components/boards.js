// TT-104: the admin's Boards window, opened by the gear's "Boards" row, and the empty page.
// The window is the Statuses window's twin (components/statuses.js: the same frame, the same
// row grid and classes, the same keys): the boards in their order, each with its open count,
// a "Team load" box (the board shows the team's load), Up / Down, Rename (inline: Enter saves,
// Escape cancels) and Delete (asks "Delete X?"; a board with tasks is refused by the server and
// the window says how many). A private board has no Delete (it stays). The add row creates a
// board at the bottom. The empty page (no board at all): the admin gets one field and one
// button that create the first board and open it; anyone else one sentence.
// State and writes: store/boards.js.
import { boardAfter } from '../boards.js';
import { translatePlural } from '../i18n.js';
import { addBoard, addFirstBoard, closeBoardsDialog, deleteBoard, flashSaved, moveBoard, renameBoard, setBoardLoad, store, t } from '../store.js';
import { LockMark } from './board.js';
import { on } from './popover.js';

export const BoardsDialog = {
  name: 'BoardsDialog',
  components: { LockMark },
  setup() {
    return { t, store, on };
  },
  data() {
    return { name: '', error: '', busy: false, renaming: null, draft: '', deleting: null, rowError: '', rowOf: null, saved: {} };
  },
  computed: {
    list() {
      return store.boards;
    },
  },
  mounted() {
    this.focusName();
  },
  methods: {
    count(board) {
      return translatePlural(store.lang, 'boards.open', Number(board.open_count) || 0);
    },
    focusName() {
      this.$nextTick(() => this.$refs.input && this.$refs.input.focus({ preventScroll: true }));
    },
    close() {
      closeBoardsDialog();
    },
    onEscape() {
      if (this.renaming !== null) this.cancelRename();
      else if (this.deleting !== null) this.cancelDelete();
      else this.close();
    },
    trap(event) {
      const stops = [...this.$refs.box.querySelectorAll('input, select, button:not(:disabled), [tabindex="0"]')];
      if (!stops.length) return;
      const first = stops[0];
      const last = stops[stops.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    },
    rowFail(board, result) {
      this.rowOf = board.slug;
      this.rowError = result.error || '';
    },
    clearRow() {
      this.rowOf = null;
      this.rowError = '';
    },
    // ---- add
    async add() {
      if (this.busy) return;
      this.busy = true;
      this.error = '';
      const result = await addBoard(this.name);
      this.busy = false;
      if (result.ok) {
        this.name = '';
        flashSaved(this.saved, result.board.slug);
      } else if (result.error) {
        this.error = result.error;
      }
      this.focusName();
    },
    enter(event) {
      if (event.isComposing) return;
      event.preventDefault();
      this.add();
    },
    // ---- move, load
    canMove(index, step) {
      return boardAfter(this.list, index, step) !== undefined;
    },
    async move(board, index, step) {
      const after = boardAfter(this.list, index, step);
      if (after === undefined || this.busy) return;
      this.busy = true;
      this.clearRow();
      const result = await moveBoard(board, after);
      this.busy = false;
      if (!result.ok) return this.rowFail(board, result);
      flashSaved(this.saved, board.slug);
      const act = step < 0 ? 'up' : 'down';
      this.$nextTick(() => {
        const row = this.$el.querySelector(`.tt-statuses-row[data-slug="${CSS.escape(board.slug)}"]`);
        const target = row && (row.querySelector(`[data-act="${act}"]:not(:disabled)`) || row.querySelector('[data-act="up"], [data-act="down"]'));
        if (target) target.focus({ preventScroll: true });
      });
    },
    async toggleLoad(board, event) {
      if (this.busy) return;
      this.busy = true;
      this.clearRow();
      const result = await setBoardLoad(board, event.target.checked);
      this.busy = false;
      if (!result.ok) {
        event.target.checked = Boolean(board.load);
        this.rowFail(board, result);
      }
    },
    // ---- rename
    startRename(board) {
      this.deleting = null;
      this.clearRow();
      this.renaming = board.slug;
      this.draft = board.name;
      this.$nextTick(() => {
        const input = this.$el.querySelector('.tt-statuses-rename');
        if (input) {
          input.focus({ preventScroll: true });
          input.select();
        }
      });
    },
    cancelRename() {
      const slug = this.renaming;
      this.renaming = null;
      this.clearRow();
      this.focusRow(slug, '[data-act="rename"]');
    },
    async saveRename(board, event) {
      if ((event && event.isComposing) || this.busy) return;
      this.busy = true;
      this.clearRow();
      const result = await renameBoard(board, this.draft);
      this.busy = false;
      if (!result.ok) {
        this.rowFail(board, result);
        this.$nextTick(() => {
          const input = this.$el.querySelector('.tt-statuses-rename');
          if (input) input.focus({ preventScroll: true });
        });
        return;
      }
      this.renaming = null;
      flashSaved(this.saved, board.slug);
      this.focusRow(board.slug, '[data-act="rename"]');
    },
    // ---- delete
    askDelete(board) {
      this.renaming = null;
      this.clearRow();
      this.deleting = board.slug;
      this.$nextTick(() => {
        const first = this.$el.querySelector('.tt-statuses-ask button');
        if (first) first.focus({ preventScroll: true });
      });
    },
    cancelDelete() {
      const slug = this.deleting;
      this.deleting = null;
      this.clearRow();
      this.focusRow(slug, '[data-act="delete"]');
    },
    async confirmDelete(board) {
      if (this.busy) return;
      this.busy = true;
      this.clearRow();
      const result = await deleteBoard(board);
      this.busy = false;
      if (!result.ok) return this.rowFail(board, result);
      this.deleting = null;
      this.focusName();
    },
    focusRow(slug, selector) {
      this.$nextTick(() => {
        const row = slug && this.$el.querySelector(`.tt-statuses-row[data-slug="${CSS.escape(slug)}"]`);
        const target = row && row.querySelector(selector);
        if (target) target.focus({ preventScroll: true });
        else this.focusName();
      });
    },
  },
  template: `<div class="tt-scrim tt-statuses-scrim" @click.self="close"><div class="tt-dialog-dock" @click.self="close">
  <div ref="box" class="tt-dialog tt-statuses-dialog tt-boards-dialog" role="dialog" aria-modal="true" aria-labelledby="tt-boards-title" aria-describedby="tt-boards-lead" @keydown.tab="trap" @keydown.esc.stop.prevent="onEscape">
    <h2 id="tt-boards-title" class="tt-statuses-title">{{ t('boards.title') }}</h2>
    <p id="tt-boards-lead" class="tt-statuses-lead">{{ t('boards.lead') }}</p>
    <ul class="tt-statuses-list tt-boards-list">
      <li v-for="(b, index) in list" :key="b.slug" class="tt-statuses-row" :data-slug="b.slug" :data-saved="on(saved[b.slug])">
        <template v-if="renaming === b.slug">
          <input class="tt-statuses-rename" v-model="draft" type="text" maxlength="100" autocomplete="off" spellcheck="false" :aria-label="t('boards.renameLabel', { name: b.name })" :aria-invalid="rowOf === b.slug && rowError ? 'true' : 'false'" @keydown.enter.prevent="saveRename(b, $event)">
          <span class="tt-statuses-acts"><button type="button" class="tt-btn-text tt-statuses-act" @click="cancelRename">{{ t('statuses.cancel') }}</button><button type="button" class="tt-statuses-save tt-statuses-act" :disabled="busy" @click="saveRename(b)">{{ t('statuses.save') }}</button></span>
        </template>
        <template v-else>
          <span class="tt-boards-name" :title="b.name"><LockMark v-if="b.private"/><span class="tt-boards-text">{{ b.name }}</span></span>
          <span class="tt-statuses-meta tt-boards-meta"><span class="tt-statuses-count">{{ count(b) }}</span><label class="tt-boards-load"><input type="checkbox" :checked="Boolean(b.load)" :disabled="busy" @change="toggleLoad(b, $event)"><span>{{ t('boards.load') }}</span></label></span>
          <span class="tt-statuses-acts"><button type="button" class="tt-btn-text tt-statuses-act tt-boards-arrow" data-act="up" :disabled="busy || !canMove(index, -1)" :aria-label="t('boards.up', { name: b.name })" :title="t('boards.up', { name: b.name })" @click="move(b, index, -1)"><svg class="tt-boards-glyph" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 13V3M3.5 7.5L8 3l4.5 4.5"/></svg></button><button type="button" class="tt-btn-text tt-statuses-act tt-boards-arrow" data-act="down" :disabled="busy || !canMove(index, 1)" :aria-label="t('boards.down', { name: b.name })" :title="t('boards.down', { name: b.name })" @click="move(b, index, 1)"><svg class="tt-boards-glyph" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 3v10M3.5 8.5L8 13l4.5-4.5"/></svg></button><button type="button" class="tt-btn-text tt-statuses-act" data-act="rename" :aria-label="t('boards.renameLabel', { name: b.name })" @click="startRename(b)">{{ t('statuses.rename') }}</button><button v-if="!b.private" type="button" class="tt-btn-text tt-statuses-act" data-act="delete" :aria-label="t('boards.deleteLabel', { name: b.name })" :aria-expanded="deleting === b.slug ? 'true' : 'false'" @click="askDelete(b)">{{ t('statuses.delete') }}</button><button v-else type="button" class="tt-btn-text tt-statuses-act tt-boards-slot" aria-hidden="true" tabindex="-1" disabled>{{ t('statuses.delete') }}</button></span>
        </template>
        <p v-if="rowOf === b.slug && rowError && deleting !== b.slug" class="tt-statuses-error" role="alert">{{ rowError }}</p>
        <div v-if="deleting === b.slug" class="tt-statuses-ask" role="group" :aria-label="t('boards.deleteLabel', { name: b.name })">
          <p class="tt-statuses-sure">{{ t('boards.deleteAsk', { name: b.name }) }}</p>
          <p v-if="rowOf === b.slug && rowError" class="tt-statuses-error" role="alert">{{ rowError }}</p>
          <div class="tt-dialog-actions"><button type="button" class="tt-btn-text" @click="cancelDelete">{{ t('statuses.cancel') }}</button><button type="button" data-destructive :disabled="busy" @click="confirmDelete(b)">{{ t('statuses.delete') }}</button></div>
        </div>
      </li>
    </ul>
    <div class="tt-statuses-add">
      <label class="tt-statuses-label" for="tt-boards-name">{{ t('boards.new') }}</label>
      <input id="tt-boards-name" ref="input" v-model="name" class="tt-statuses-input" type="text" maxlength="100" autocomplete="off" spellcheck="false" :placeholder="t('boards.name')" :aria-invalid="error ? 'true' : 'false'" :aria-describedby="error ? 'tt-boards-error' : null" @keydown.enter="enter">
      <p v-if="error" id="tt-boards-error" class="tt-statuses-error" role="alert">{{ error }}</p>
    </div>
    <div class="tt-dialog-actions"><button type="button" class="tt-btn-text" @click="close">{{ t('statuses.close') }}</button><button type="button" class="tt-statuses-save" :disabled="busy" @click="add">{{ t('statuses.add') }}</button></div>
  </div>
</div></div>`,
};

// The page with no board: the admin creates the first one right here; anyone else waits.
export const FirstBoard = {
  name: 'FirstBoard',
  setup() {
    return { t, store };
  },
  data() {
    return { name: '', error: '', busy: false };
  },
  computed: {
    admin() {
      return Boolean(store.me && store.me.role === 'admin');
    },
  },
  mounted() {
    if (this.admin) this.$nextTick(() => this.$refs.input && this.$refs.input.focus({ preventScroll: true }));
  },
  methods: {
    async create(event) {
      if ((event && event.isComposing) || this.busy) return;
      this.busy = true;
      this.error = '';
      const result = await addFirstBoard(this.name);
      this.busy = false;
      if (!result.ok && result.error) this.error = result.error;
    },
  },
  template: `<div class="tt-card tt-first-board" data-empty-instance>
  <template v-if="admin">
    <h1>{{ t('boards.firstTitle') }}</h1>
    <p>{{ t('boards.firstLead') }}</p>
    <form class="tt-first-form" @submit.prevent="create"><input ref="input" v-model="name" class="tt-statuses-input" type="text" maxlength="100" autocomplete="off" spellcheck="false" :aria-label="t('boards.name')" :placeholder="t('boards.firstPlaceholder')" :aria-invalid="error ? 'true' : 'false'" :aria-describedby="error ? 'tt-first-error' : null"><button type="submit" class="tt-statuses-save" :disabled="busy">{{ t('boards.firstButton') }}</button></form>
    <p v-if="error" id="tt-first-error" class="tt-statuses-error" role="alert">{{ error }}</p>
  </template>
  <p v-else class="tt-first-wait">{{ t('boards.none') }}</p>
</div>`,
};
