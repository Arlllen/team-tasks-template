// TT-107: the admin's Team page window, opened by the gear's "Team page" row: the Boards
// window's frame (the scrim, the dock, the title and the lead, Close and the accent Save at the
// foot). One text area with the page as markdown in plain text, a line saying where the text
// comes from (stored in the tracker, the server's team file, or nothing yet) and its size
// against the cap, the line on who reads it (the team's agents, at their next kit or contract
// read), and for a stored page who saved it last and when. "Back to the file" (or "Clear"
// without a file) asks first, as the Boards window's delete does, then drops the stored text;
// Save stores it.
// Escape and a click beside it close; the focus stays inside and goes back to the gear.
// State and writes: store/team.js.
import { formatStamp } from '../format.js';
import { closeTeamDialog, saveTeam, store, t } from '../store.js';

const bytes = (text) => new TextEncoder().encode(text).length;

export const TeamDialog = {
  name: 'TeamDialog',
  setup() {
    return { t, store };
  },
  data() {
    return { draft: null, error: '', busy: false, asking: false };
  },
  computed: {
    page() {
      return store.teamDialog ? store.teamDialog.page : null;
    },
    text() {
      return this.draft ?? (this.page ? this.page.text : '');
    },
    size() {
      return bytes(this.text.replace(/\r\n/g, '\n'));
    },
    max() {
      return (this.page && this.page.max_bytes) || 4096;
    },
    over() {
      return this.size > this.max;
    },
    source() {
      const page = this.page;
      if (!page) return store.teamDialog && store.teamDialog.error ? '' : t('team.loading');
      if (page.source === 'stored') {
        return page.updated_by ? t('team.storedBy', { name: page.updated_by.name, when: formatStamp(page.updated_at) }) : t('team.stored');
      }
      if (page.source === 'file') return t('team.file', { file: page.file });
      return t('team.none');
    },
    stored() {
      return Boolean(this.page && this.page.source === 'stored');
    },
    loadError() {
      return store.teamDialog ? store.teamDialog.error : '';
    },
  },
  watch: {
    page(now, before) {
      if (now && !before) this.$nextTick(() => this.$refs.area && this.$refs.area.focus({ preventScroll: true }));
    },
  },
  mounted() {
    this.$nextTick(() => this.$refs.area && this.$refs.area.focus({ preventScroll: true }));
  },
  methods: {
    close() {
      closeTeamDialog();
    },
    edit(event) {
      this.draft = event.target.value;
      if (this.error) this.error = '';
    },
    ask() {
      this.asking = true;
      this.$nextTick(() => {
        const first = this.$el.querySelector('.tt-team-ask button');
        if (first) first.focus({ preventScroll: true });
      });
    },
    cancelAsk() {
      this.asking = false;
      this.$nextTick(() => this.$refs.box.querySelector('.tt-team-clear')?.focus({ preventScroll: true }));
    },
    async save(text) {
      if (this.busy || !this.page) return;
      this.asking = false;
      this.busy = true;
      this.error = '';
      const result = await saveTeam(text, this.page.revision);
      this.busy = false;
      if (result.ok) this.draft = null;
      else if (result.error) this.error = result.error;
      this.$nextTick(() => this.$refs.area && this.$refs.area.focus({ preventScroll: true }));
    },
    trap(event) {
      const stops = [...this.$refs.box.querySelectorAll('textarea, button:not(:disabled)')];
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
  template: `<div class="tt-scrim tt-statuses-scrim" @click.self="close"><div class="tt-dialog-dock" @click.self="close">
  <div ref="box" class="tt-dialog tt-statuses-dialog tt-team-dialog" role="dialog" aria-modal="true" aria-labelledby="tt-team-title" aria-describedby="tt-team-lead" @keydown.tab="trap" @keydown.esc.stop.prevent="asking ? cancelAsk() : close()">
    <h2 id="tt-team-title" class="tt-statuses-title">{{ t('team.title') }}</h2>
    <p id="tt-team-lead" class="tt-statuses-lead">{{ t('team.lead') }}</p>
    <textarea ref="area" class="tt-statuses-input tt-team-text" :value="text" rows="14" spellcheck="false" :disabled="!page" :aria-label="t('team.title')" :aria-invalid="error || over ? 'true' : 'false'" :aria-describedby="'tt-team-source' + (error ? ' tt-team-error' : '')" :placeholder="t('team.placeholder')" @input="edit"></textarea>
    <p id="tt-team-source" class="tt-team-source"><span>{{ source }}</span><span class="tt-team-size" :data-over="over ? '' : null">{{ t('team.size', { n: size, max }) }}</span></p>
    <p v-if="error || loadError" id="tt-team-error" class="tt-statuses-error" role="alert">{{ error || loadError }}</p>
    <div v-if="asking" class="tt-statuses-ask tt-team-ask" role="group" :aria-label="page.file ? t('team.toFile') : t('team.clear')">
      <p class="tt-statuses-sure">{{ page.file ? t('team.askFile', { file: page.file }) : t('team.askClear') }}</p>
      <div class="tt-dialog-actions"><button type="button" class="tt-btn-text" @click="cancelAsk">{{ t('statuses.cancel') }}</button><button type="button" data-destructive :disabled="busy" @click="save(null)">{{ page.file ? t('team.toFile') : t('team.clear') }}</button></div>
    </div>
    <div class="tt-dialog-actions"><button type="button" class="tt-btn-text tt-team-clear" v-if="stored" :disabled="busy || asking" :aria-expanded="asking ? 'true' : 'false'" @click="ask">{{ page.file ? t('team.toFile') : t('team.clear') }}</button><button type="button" class="tt-btn-text" @click="close">{{ t('statuses.close') }}</button><button type="button" class="tt-statuses-save" :disabled="busy || !page || over || !text.trim()" @click="save(text)">{{ t('statuses.save') }}</button></div>
  </div>
</div></div>`,
};
