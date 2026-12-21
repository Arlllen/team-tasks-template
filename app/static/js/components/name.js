// TT-52: the "Your name" dialog (the owner, 2026-09-24: "a click on your own name at the top
// right, or in the settings"). One input prefilled with the name, Save and Cancel; Enter
// saves, Escape and a click beside it cancel; the server's refusal (400 `bad_name`: the rule)
// shows under the field in the person's language and the field keeps what was typed. The
// delete dialog's frame (the scrim, the sticky dock, `.tt-dialog`); the focus stays inside it
// and goes back to what opened it (the bar's name, or the gear). State and save: store/me.js.
import { closeNameDialog, saveName, store, t } from '../store.js';

export const NameDialog = {
  name: 'NameDialog',
  setup() {
    return { t, store };
  },
  data() {
    return { value: store.me ? store.me.name : '', error: '', busy: false };
  },
  mounted() {
    const input = this.$refs.input;
    if (input) {
      input.focus({ preventScroll: true });
      input.select();
    }
  },
  methods: {
    async save() {
      if (this.busy) return;
      this.busy = true;
      this.error = '';
      const result = await saveName(this.value);
      this.busy = false;
      if (result.ok || !result.error) return; // saved and closed, or signed out
      this.error = result.error;
      this.$nextTick(() => this.$refs.input && this.$refs.input.focus({ preventScroll: true }));
    },
    // Enter saves; not while an input method is still composing a word.
    enter(event) {
      if (event.isComposing) return;
      event.preventDefault();
      this.save();
    },
    cancel() {
      closeNameDialog();
    },
    // Tab and Shift+Tab stay among the field and the two buttons.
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
  <div ref="box" class="tt-dialog tt-name-dialog" role="dialog" aria-modal="true" aria-labelledby="tt-name-title" aria-describedby="tt-name-lead" @keydown.tab="trap" @keydown.esc.stop.prevent="cancel">
    <h2 id="tt-name-title" class="tt-name-title">{{ t('name.title') }}</h2>
    <p id="tt-name-lead" class="tt-name-lead">{{ t('name.lead') }}</p>
    <input ref="input" v-model="value" class="tt-name-input" type="text" autocomplete="name" spellcheck="false" aria-labelledby="tt-name-title" :aria-invalid="error ? 'true' : 'false'" :aria-describedby="error ? 'tt-name-error' : null" @keydown.enter="enter">
    <p v-if="error" id="tt-name-error" class="tt-name-error" role="alert">{{ error }}</p>
    <div class="tt-dialog-actions"><button class="tt-btn-text" type="button" @click="cancel">{{ t('name.cancel') }}</button><button class="tt-name-save" type="button" :disabled="busy" @click="save">{{ t('name.save') }}</button></div>
  </div>
</div></div>`,
};
