// TT-20b: the lightbox, the open task's pictures shown large (one on the page, app.js): a
// modal dialog over everything, Escape closes it and the focus goes back to the thumbnail that
// opened it; Left / Right step through the task's pictures (its own first, then each comment's,
// files.js `taskImages`) with "2 / 5"; Tab stays inside. On the phone it fills the screen and
// its previous / next / close are 44 px targets (app.css). A picture whose bytes are gone says so.
import { imageCounter, imageStep, taskImages } from '../files.js';
import { closeLightbox, store, t } from '../store.js';

const STEP_KEYS = ['ArrowLeft', 'ArrowRight', 'Home', 'End'];

export const Lightbox = {
  name: 'Lightbox',
  setup() {
    return { t };
  },
  data() {
    return { failed: {} };
  },
  computed: {
    images() {
      return taskImages(store.detail);
    },
    index() {
      return Math.min(Math.max(store.lightbox.index, 0), Math.max(0, this.images.length - 1));
    },
    image() {
      return this.images[this.index] || null;
    },
    counter() {
      return imageCounter(this.index, this.images.length);
    },
    first() {
      return this.index <= 0;
    },
    last() {
      return this.index >= this.images.length - 1;
    },
    src() {
      return this.image ? this.image.url || `/files/${this.image.id}` : '';
    },
  },
  watch: {
    // The pictures changed under it (a poll, a delete): none left closes it.
    'images.length'(n) {
      if (!n) closeLightbox();
    },
  },
  mounted() {
    this.$nextTick(() => this.$refs.close && this.$refs.close.focus({ preventScroll: true }));
  },
  methods: {
    close() {
      closeLightbox();
    },
    // A step button that turns disabled at the end hands the focus to the other one.
    step(key) {
      const next = imageStep(this.index, key, this.images.length);
      if (next === null) return;
      store.lightbox.index = next;
      this.$nextTick(() => {
        const active = document.activeElement;
        if (active && active !== document.body && !active.disabled) return;
        const other = this.$el.querySelector('.tt-lightbox-step:not(:disabled)') || this.$refs.close;
        if (other) other.focus({ preventScroll: true });
      });
    },
    // Its own keys; Escape never reaches the page (which would close the drawer under it).
    onKey(event) {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        this.close();
      } else if (STEP_KEYS.includes(event.key)) {
        event.preventDefault();
        this.step(event.key);
      } else if (event.key === 'Tab') {
        this.keepFocus(event);
      }
    },
    keepFocus(event) {
      const stops = [...this.$el.querySelectorAll('button:not(:disabled), a[href]')];
      if (!stops.length) return;
      const at = stops.indexOf(document.activeElement);
      const next = event.shiftKey ? (at <= 0 ? stops.length - 1 : at - 1) : at === stops.length - 1 ? 0 : at + 1;
      event.preventDefault();
      stops[next].focus();
    },
  },
  template: `<div class="tt-lightbox" role="dialog" aria-modal="true" :aria-label="t('lightbox.label')" @keydown="onKey" @click.self="close">
  <div v-if="image" class="tt-lightbox-bar">
    <span class="tt-lightbox-count" aria-live="polite">{{ counter }}</span>
    <span class="tt-lightbox-name" :title="image.filename">{{ image.filename }}</span>
    <a class="tt-lightbox-dl" :href="src" :download="image.filename">{{ t('lightbox.download') }}</a>
    <button ref="close" type="button" class="tt-lightbox-close" :aria-label="t('lightbox.close')" :title="t('lightbox.close')" @click="close"><span aria-hidden="true">×</span></button>
  </div>
  <div v-if="image" class="tt-lightbox-stage" @click.self="close">
    <button type="button" class="tt-lightbox-step" data-dir="prev" :disabled="first" :aria-label="t('lightbox.prev')" :title="t('lightbox.prev')" @click="step('ArrowLeft')"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M10 3 5 8l5 5"/></svg></button>
    <img v-if="!failed[image.id]" :key="image.id" class="tt-lightbox-img" :src="src" :alt="image.filename" decoding="async" @error="failed[image.id] = true">
    <p v-else class="tt-lightbox-missing">{{ image.filename }}: {{ t('files.missing') }}</p>
    <button type="button" class="tt-lightbox-step" data-dir="next" :disabled="last" :aria-label="t('lightbox.next')" :title="t('lightbox.next')" @click="step('ArrowRight')"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M6 3l5 5-5 5"/></svg></button>
  </div>
</div>`,
};
