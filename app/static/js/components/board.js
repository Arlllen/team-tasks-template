// TT-93: a private board looks private wherever its name shows (the owner: "it will look
// different"; then "only the lock, in the orange already used"): the switcher's pill, a
// row's Board cell, the phone card's board line and the drawer's Board row show the name as
// a public board's plus one stroked padlock in the house accent (`--accent-line`); the
// phone's picker wears the same SVG over its left edge (app.js). The bot's board line
// carries the padlock as a character (app/boards.py `board_label`).
import { store, t } from '../store.js';

// A stroked padlock in the house accent, drawn as the gear's icons (never a brand mark).
export const LockMark = {
  name: 'LockMark',
  template: `<svg class="tt-lock" viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="10.5" width="14" height="10" rx="2"/><path d="M8.5 10.5V7.5a3.5 3.5 0 0 1 7 0v3"/></svg>`,
};

// A board's name by its slug: the padlock and the accent when the board is private.
export const BoardTag = {
  name: 'BoardTag',
  components: { LockMark },
  props: { slug: { type: String, default: '' } },
  setup() {
    return { t };
  },
  computed: {
    board() {
      return store.boards.find((item) => item.slug === this.slug) || null;
    },
    locked() {
      return Boolean(this.board && this.board.private);
    },
  },
  template: `<span class="tt-board-tag" :data-private="locked ? '' : null" :title="locked ? t('board.private') : null"><LockMark v-if="locked"/><span class="tt-sr" v-if="locked">{{ t('board.private') + ': ' }}</span>{{ board ? board.name : slug }}</span>`,
};
