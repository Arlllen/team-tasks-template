// TT-38b: the Statuses window, opened by "New status", the last line of every status menu
// (the owner's answer to fork 2, 2026-09-26). The name dialog's frame (components/name.js:
// the scrim, the dock, `.tt-dialog`, the focus kept inside, Escape, the focus back to what
// opened it). The statuses in the list's order: the block (the whole name here), the words
// "closes the task" only for a status of the team's own that does (never on Done: the site
// cannot make one, so on Done alone they would explain nothing), the number of tasks in it
// (left out on the five that stand in when the list could not be read: no count is known).
// The add row is for everyone: the name, Asana's 16 hues as a radiogroup (the arrows move the
// choice), Add; Enter adds, in the field or on a hue; the server's refusal shows under the
// field in the person's language. An admin also has Rename (inline: Enter saves, Escape
// cancels) and Delete (with tasks: "N tasks use it. Move them to: [status]"; with none:
// "Delete X?") on each status of the team's own. No "closes the task" switch (the owner finds
// the closing kind strange: it stays an agent's tool), no order or colour change (the CLI).
// State and writes: store/statuses.js.
import { translatePlural } from '../i18n.js';
import { deleteAsk, isAdmin, isChosenRow, PALETTE, rowActions, showsClosing, statusColor, statusKind, statusList, suggestColor } from '../statuses.js';
import { addStatus, closeStatusesDialog, deleteStatus, flashSaved, renameStatus, store, t } from '../store.js';
import { on } from './popover.js';

export const StatusesDialog = {
  name: 'StatusesDialog',
  setup() {
    return { t, store, on, PALETTE, statusKind, statusColor, showsClosing };
  },
  data() {
    return {
      name: '',
      color: suggestColor(),
      error: '',
      busy: false,
      renaming: null, // the id of the status whose name is being edited (a row matches a set id alone)
      draft: '',
      deleting: null, // the id of the status whose Delete asks
      into: '', // the name of the status its tasks go to
      rowError: '',
      gone: '', // a delete refused because the status went meanwhile: its row is gone, the words go under the field
      saved: {}, // status id -> the "saved" flash of a row just added or renamed
    };
  },
  computed: {
    list() {
      return statusList();
    },
    admin() {
      return isAdmin(store.me);
    },
    ask() {
      const status = this.list.find((item) => isChosenRow(this.deleting, item));
      return status ? deleteAsk(status, this.list) : null;
    },
  },
  watch: {
    // The list is read again on every poll: a status chosen for the move that went meanwhile
    // gives way to the first one left, so the select never shows a choice Delete cannot send.
    ask(now) {
      if (now && now.move && !now.targets.some((item) => item.name === this.into)) this.into = now.targets[0].name;
    },
  },
  mounted() {
    this.focusName();
  },
  methods: {
    label(status) {
      return t('status.' + status.name);
    },
    count(status) {
      return translatePlural(store.lang, 'statuses.tasks', Number(status.tasks) || 0);
    },
    actions(status) {
      return rowActions(status, store.me);
    },
    isRenaming(status) {
      return isChosenRow(this.renaming, status);
    },
    isDeleting(status) {
      return isChosenRow(this.deleting, status);
    },
    // "3 tasks use it. Move them to:" (the select follows)
    moveWords(n) {
      return translatePlural(store.lang, 'statuses.moveAsk', n);
    },
    focusName() {
      this.$nextTick(() => this.$refs.input && this.$refs.input.focus({ preventScroll: true }));
    },
    close() {
      closeStatusesDialog();
    },
    // Escape undoes the innermost thing: the rename, then the delete question, then the window.
    onEscape() {
      if (this.renaming !== null) this.cancelRename();
      else if (this.deleting !== null) this.cancelDelete();
      else this.close();
    },
    // Tab and Shift+Tab stay inside the window.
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
    // ---- add (anyone)
    async add() {
      if (this.busy) return;
      this.busy = true;
      this.error = '';
      this.gone = '';
      const result = await addStatus(this.name, this.color);
      this.busy = false;
      if (result.ok) {
        this.name = '';
        this.color = suggestColor();
        if (result.status && result.status.id !== undefined) flashSaved(this.saved, result.status.id);
      } else if (result.error) {
        this.error = result.error;
      }
      this.focusName();
    },
    // Enter adds; not while an input method is still composing a word.
    enter(event) {
      if (event.isComposing) return;
      event.preventDefault();
      this.add();
    },
    pickColor(hue) {
      this.color = hue;
    },
    // The radiogroup's keys: Left / Up the previous hue, Right / Down the next (with wrap),
    // Home / End the first and the last; the choice follows the focus, so Space keeps it and
    // Enter adds, as in the field.
    swatchKey(event) {
      const steps = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 };
      let next = null;
      const at = PALETTE.indexOf(this.color);
      if (event.key in steps) next = (at + steps[event.key] + PALETTE.length) % PALETTE.length;
      else if (event.key === 'Home') next = 0;
      else if (event.key === 'End') next = PALETTE.length - 1;
      else if (event.key === ' ' || event.key === 'Enter') {
        event.preventDefault();
        if (event.key === 'Enter') this.add();
        return;
      }
      if (next === null) return;
      event.preventDefault();
      this.color = PALETTE[next];
      this.$nextTick(() => {
        const swatch = this.$el.querySelector(`.tt-swatch[data-color="${PALETTE[next]}"]`);
        if (swatch) swatch.focus();
      });
    },
    // ---- rename (admin)
    startRename(status) {
      this.deleting = null;
      this.rowError = '';
      this.gone = '';
      this.renaming = status.id;
      this.draft = status.name;
      this.$nextTick(() => {
        const input = this.$el.querySelector('.tt-statuses-rename');
        if (input) {
          input.focus({ preventScroll: true });
          input.select();
        }
      });
    },
    cancelRename() {
      const id = this.renaming;
      this.renaming = null;
      this.rowError = '';
      this.focusRow(id, '.tt-statuses-act[data-act="rename"]');
    },
    async saveRename(status, event) {
      if (event && event.isComposing) return;
      if (this.busy) return;
      this.busy = true;
      this.rowError = '';
      const result = await renameStatus(status, this.draft);
      this.busy = false;
      if (!result.ok) {
        if (result.error) this.rowError = result.error;
        this.$nextTick(() => {
          const input = this.$el.querySelector('.tt-statuses-rename');
          if (input) input.focus({ preventScroll: true });
        });
        return;
      }
      this.renaming = null;
      flashSaved(this.saved, status.id);
      this.focusRow(status.id, '.tt-statuses-act[data-act="rename"]');
    },
    // ---- delete (admin)
    askDelete(status) {
      this.renaming = null;
      this.rowError = '';
      this.gone = '';
      this.deleting = status.id;
      const ask = deleteAsk(status, this.list);
      this.into = ask.move ? ask.targets[0].name : '';
      this.$nextTick(() => {
        const first = this.$el.querySelector('.tt-statuses-ask select, .tt-statuses-ask button');
        if (first) first.focus({ preventScroll: true });
      });
    },
    cancelDelete() {
      const id = this.deleting;
      this.deleting = null;
      this.rowError = '';
      this.focusRow(id, '.tt-statuses-act[data-act="delete"]');
    },
    async confirmDelete(status) {
      if (this.busy) return;
      const ask = deleteAsk(status, this.list);
      const target = ask.move ? ask.targets.find((item) => item.name === this.into) : null;
      if (ask.move && !target) return;
      this.busy = true;
      this.rowError = '';
      const result = await deleteStatus(status, target ? target.id : null);
      this.busy = false;
      if (!result.ok) {
        if (result.error) this.rowError = result.error;
        // tasks came to it meanwhile: the question now asks where they go (the list was read again)
        const now = this.list.find((item) => item.id === status.id);
        if (now && result.code === 'status_in_use') {
          const again = deleteAsk(now, this.list);
          if (again.move && !again.targets.some((item) => item.name === this.into)) this.into = again.targets[0].name;
        }
        // the status went meanwhile (404, the list read again): its row and the question go with it,
        // so the words show under the field and the focus goes there, never to the page
        if (!now) {
          this.deleting = null;
          this.rowError = '';
          this.gone = result.error;
          this.focusName();
        }
        return;
      }
      this.deleting = null;
      this.focusName();
    },
    focusRow(id, selector) {
      this.$nextTick(() => {
        const row = this.$el.querySelector(`.tt-statuses-row[data-id="${id}"]`);
        const target = row && row.querySelector(selector);
        if (target) target.focus({ preventScroll: true });
        else this.focusName();
      });
    },
  },
  template: `<div class="tt-scrim tt-statuses-scrim" @click.self="close"><div class="tt-dialog-dock" @click.self="close">
  <div ref="box" class="tt-dialog tt-statuses-dialog" role="dialog" aria-modal="true" aria-labelledby="tt-statuses-title" aria-describedby="tt-statuses-lead" @keydown.tab="trap" @keydown.esc.stop.prevent="onEscape">
    <h2 id="tt-statuses-title" class="tt-statuses-title">{{ t('statuses.title') }}</h2>
    <p id="tt-statuses-lead" class="tt-statuses-lead">{{ t('statuses.lead') }}</p>
    <ul class="tt-statuses-list">
      <li v-for="s in list" :key="s.id === null ? s.name : s.id" class="tt-statuses-row" :data-id="s.id" :data-saved="on(saved[s.id])">
        <template v-if="isRenaming(s)">
          <input class="tt-statuses-rename" v-model="draft" type="text" maxlength="64" autocomplete="off" spellcheck="false" :aria-label="t('statuses.renameLabel', { name: s.name })" :aria-invalid="rowError ? 'true' : 'false'" :aria-describedby="rowError ? 'tt-statuses-row-error' : null" @keydown.enter.prevent="saveRename(s, $event)">
          <span class="tt-statuses-acts"><button type="button" class="tt-btn-text tt-statuses-act" @click="cancelRename">{{ t('statuses.cancel') }}</button><button type="button" class="tt-statuses-save tt-statuses-act" :disabled="busy" @click="saveRename(s)">{{ t('statuses.save') }}</button></span>
        </template>
        <template v-else>
          <span class="tt-status-block" :data-status="statusKind(s.name)" :data-color="statusColor(s.name)"><span class="tt-status-name">{{ label(s) }}</span></span>
          <span class="tt-statuses-meta"><span v-if="showsClosing(s)" class="tt-statuses-kind">{{ t('statuses.closes') }}</span><span v-if="s.tasks != null" class="tt-statuses-count">{{ count(s) }}</span></span>
          <span v-if="actions(s).length" class="tt-statuses-acts"><button type="button" class="tt-btn-text tt-statuses-act" data-act="rename" :aria-label="t('statuses.renameLabel', { name: s.name })" @click="startRename(s)">{{ t('statuses.rename') }}</button><button type="button" class="tt-btn-text tt-statuses-act" data-act="delete" :aria-label="t('statuses.deleteLabel', { name: s.name })" :aria-expanded="isDeleting(s) ? 'true' : 'false'" @click="askDelete(s)">{{ t('statuses.delete') }}</button></span>
        </template>
        <p v-if="isRenaming(s) && rowError" id="tt-statuses-row-error" class="tt-statuses-error" role="alert">{{ rowError }}</p>
        <div v-if="isDeleting(s) && ask" class="tt-statuses-ask" role="group" :aria-label="t('statuses.deleteLabel', { name: s.name })">
          <label v-if="ask.move" class="tt-statuses-move"><span>{{ moveWords(ask.tasks) }}</span><select v-model="into" :aria-label="t('statuses.moveTo')"><option v-for="o in ask.targets" :key="o.name" :value="o.name">{{ label(o) }}</option></select></label>
          <p v-else class="tt-statuses-sure">{{ t('statuses.deleteAsk', { name: s.name }) }}</p>
          <p v-if="rowError" class="tt-statuses-error" role="alert">{{ rowError }}</p>
          <div class="tt-dialog-actions"><button type="button" class="tt-btn-text" @click="cancelDelete">{{ t('statuses.cancel') }}</button><button type="button" data-destructive :disabled="busy" @click="confirmDelete(s)">{{ t('statuses.delete') }}</button></div>
        </div>
      </li>
    </ul>
    <div class="tt-statuses-add">
      <label class="tt-statuses-label" for="tt-statuses-name">{{ t('statuses.new') }}</label>
      <input id="tt-statuses-name" ref="input" v-model="name" class="tt-statuses-input" type="text" maxlength="64" autocomplete="off" spellcheck="false" :placeholder="t('statuses.name')" :aria-invalid="error ? 'true' : 'false'" :aria-describedby="error ? 'tt-statuses-error' : null" @keydown.enter="enter">
      <p v-if="error || gone" id="tt-statuses-error" class="tt-statuses-error" role="alert">{{ error || gone }}</p>
      <div class="tt-swatches" role="radiogroup" :aria-label="t('statuses.color')" @keydown="swatchKey"><span v-for="hue in PALETTE" :key="hue" class="tt-swatch" role="radio" :data-color="hue" :aria-checked="hue === color ? 'true' : 'false'" :tabindex="hue === color ? 0 : -1" :aria-label="t('color.' + hue)" :title="t('color.' + hue)" @click="pickColor(hue)"><svg v-if="hue === color" class="tt-swatch-tick" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8.6l3.2 3.2L13 4.8"/></svg></span></div>
    </div>
    <div class="tt-dialog-actions"><button type="button" class="tt-btn-text" @click="close">{{ t('statuses.close') }}</button><button type="button" class="tt-statuses-save" :disabled="busy" @click="add">{{ t('statuses.add') }}</button></div>
  </div>
</div></div>`,
};
