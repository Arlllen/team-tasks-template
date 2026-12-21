// TT-93: who sees a private board, the admin's list (the gear's "Who sees <board>", one
// item per private board, for the admin only). The team as ticks, Save and Cancel, in the
// name dialog's frame (the scrim, the dock, `.tt-dialog`); Escape and a click beside it
// cancel. It reads and writes `GET` / `PUT /api/boards/{slug}/viewers` (the admin's
// session; docs/API.md, Boards); after a save the boards are read again.
import { api, ApiError } from '../api.js';
import { personName, showError, store, t } from '../store.js';
import { loadBoards } from '../store/poll.js';
import { LockMark } from './board.js';

let seq = 0;

export function openViewers(slug) {
  if (!store.me || store.viewers) return;
  store.menu = null;
  seq += 1;
  store.viewers = { slug, seq };
}

export function closeViewers() {
  store.viewers = null;
  window.setTimeout(() => {
    const gear = document.querySelector('.tt-gear');
    if (gear) gear.focus({ preventScroll: true });
  }, 0);
}

export const ViewersDialog = {
  name: 'ViewersDialog',
  components: { LockMark },
  setup() {
    return { t, store, personName };
  },
  data() {
    return { chosen: [], ready: false, busy: false, error: '' };
  },
  computed: {
    board() {
      return store.boards.find((item) => item.slug === store.viewers.slug) || { name: store.viewers.slug };
    },
    // The team as the people picker lists it, the admin left out (the admin always sees it).
    people() {
      const meId = store.me ? store.me.id : null;
      return store.users.filter((user) => user.id !== meId);
    },
  },
  async mounted() {
    try {
      const body = await api('GET', `/api/boards/${encodeURIComponent(store.viewers.slug)}/viewers`);
      this.chosen = body.viewers.map((viewer) => viewer.id);
      this.ready = true;
      this.$nextTick(() => {
        const first = this.$refs.box && this.$refs.box.querySelector('input');
        if (first) first.focus({ preventScroll: true });
      });
    } catch (err) {
      closeViewers();
      showError('error.load', { message: err instanceof ApiError ? err.message : String(err) });
    }
  },
  methods: {
    async save() {
      if (this.busy) return;
      this.busy = true;
      this.error = '';
      try {
        await api('PUT', `/api/boards/${encodeURIComponent(store.viewers.slug)}/viewers`, { user_ids: this.chosen });
        await loadBoards();
        closeViewers();
      } catch (err) {
        this.error = err instanceof ApiError ? err.message : String(err);
      } finally {
        this.busy = false;
      }
    },
    cancel() {
      closeViewers();
    },
    // Tab and Shift+Tab stay among the ticks and the two buttons.
    trap(event) {
      const stops = [...this.$refs.box.querySelectorAll('input, button:not(:disabled)')];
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
  },
  template: `<div class="tt-scrim tt-name-scrim" @click.self="cancel"><div class="tt-dialog-dock" @click.self="cancel">
  <div ref="box" class="tt-dialog tt-name-dialog tt-viewers-dialog" role="dialog" aria-modal="true" aria-labelledby="tt-viewers-title" aria-describedby="tt-viewers-lead" @keydown.tab="trap" @keydown.esc.stop.prevent="cancel">
    <h2 id="tt-viewers-title" class="tt-name-title"><LockMark/>{{ t('viewers.gear', { board: board.name }) }}</h2>
    <p id="tt-viewers-lead" class="tt-name-lead">{{ t('viewers.lead') }}</p>
    <ul v-if="ready" class="tt-viewers-list"><li v-for="person in people" :key="person.id"><label class="tt-viewers-person"><input v-model="chosen" type="checkbox" :value="person.id"><span>{{ personName(person) }}</span></label></li></ul>
    <p v-if="error" class="tt-name-error" role="alert">{{ error }}</p>
    <div class="tt-dialog-actions"><button class="tt-btn-text" type="button" @click="cancel">{{ t('viewers.cancel') }}</button><button class="tt-name-save" type="button" data-action="save-viewers" :disabled="busy || !ready" @click="save">{{ t('viewers.save') }}</button></div>
  </div>
</div></div>`,
};
