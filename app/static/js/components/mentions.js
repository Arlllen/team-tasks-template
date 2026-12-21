// Mentions in the drawer (TT-35): the typeahead that opens on `@` in the comment
// box and in the description editor, and the chips of a rendered text. The pure
// part (the handle's edges, the filter, the insert, the chip's markup) is
// mention.js; this file is the menu, the caret it opens at and the drawer's mixin.
import { insertMention, mentionChips, mentionOptions, mentionQuery } from '../mention.js';
import { boardOf, personName, store, t } from '../store.js';
import { boardPeople } from '../views.js';
import { Disc } from './faces.js';
import { menuOpen, on } from './popover.js';

// The caret's place inside a textarea, in px from the textarea's border box (a
// hidden copy of the field lays the text out the same way up to the caret), and
// the height of one line there.
const MIRRORED = [
  'boxSizing', 'width', 'borderTopWidth', 'borderRightWidth', 'borderBottomWidth', 'borderLeftWidth',
  'paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft', 'fontStyle', 'fontVariant', 'fontWeight',
  'fontStretch', 'fontSize', 'fontFamily', 'lineHeight', 'letterSpacing', 'wordSpacing', 'textIndent',
  'textTransform', 'tabSize',
];

function caretPoint(el, index) {
  const style = window.getComputedStyle(el);
  const mirror = document.createElement('div');
  for (const name of MIRRORED) mirror.style[name] = style[name];
  Object.assign(mirror.style, { position: 'absolute', visibility: 'hidden', top: '0', left: '-9999px', whiteSpace: 'pre-wrap', overflowWrap: 'break-word', height: 'auto', overflow: 'hidden' });
  mirror.textContent = el.value.slice(0, index);
  const mark = document.createElement('span');
  mark.textContent = el.value.slice(index, index + 1) || '.';
  mirror.appendChild(mark);
  document.body.appendChild(mirror);
  const border = parseFloat(style.borderTopWidth) || 0;
  const left = (parseFloat(style.borderLeftWidth) || 0) + mark.offsetLeft;
  const top = border + mark.offsetTop - el.scrollTop;
  const line = parseFloat(style.lineHeight) || (parseFloat(style.fontSize) || 14) * 1.3;
  mirror.remove();
  return { x: left, y: top, line };
}

// The list: the people who match what follows the `@`, the highlighted one
// taken with Enter (or Tab); a click takes one too. The options never take the
// focus (mousedown is prevented), so the field keeps it and the caret stays.
// Opened under the caret, above it when the room below runs out, and kept
// inside the field's width.
export const MentionMenu = {
  name: 'MentionMenu',
  components: { Disc },
  props: {
    people: { type: Array, default: () => [] },
    active: { type: Number, default: 0 },
    at: { type: Object, required: true }, // { x, y, line }: the caret in the anchor's px
  },
  emits: ['pick', 'hover'],
  setup() {
    return { t, on, personName };
  },
  data() {
    return { left: 0, top: 0 };
  },
  watch: {
    at: {
      handler() {
        this.$nextTick(this.place);
      },
      deep: true,
    },
    people() {
      this.$nextTick(this.place);
    },
  },
  mounted() {
    this.place();
  },
  methods: {
    place() {
      const el = this.$el;
      const anchor = el && el.parentElement;
      if (!anchor) return;
      const gap = 4;
      const width = el.offsetWidth;
      const height = el.offsetHeight;
      const room = anchor.clientWidth;
      const left = Math.max(0, Math.min(this.at.x, room - width));
      let top = this.at.y + this.at.line + gap;
      // The visible part of the drawer (it scrolls) or of the window, in the anchor's px.
      const box = anchor.getBoundingClientRect();
      const scroller = anchor.closest('.tt-drawer-body, .tt-msheet');
      const floor = scroller ? scroller.getBoundingClientRect().bottom : window.innerHeight;
      const ceiling = scroller ? scroller.getBoundingClientRect().top : 0;
      if (box.top + top + height > floor && box.top + this.at.y - gap - height >= ceiling) top = this.at.y - gap - height;
      this.left = Math.round(left);
      this.top = Math.round(top);
    },
    activeId() {
      const person = this.people[this.active];
      return person ? `tt-mention-${person.id}` : null;
    },
  },
  template: `<div class="tt-pop tt-pop-mention" role="listbox" :aria-label="t('mention.list')" :style="{ left: left + 'px', top: top + 'px' }" @mousedown.prevent.stop @click.stop><div v-for="(u, i) in people" :id="'tt-mention-' + u.id" :key="u.id" class="tt-opt" role="option" :aria-selected="i === active ? 'true' : 'false'" :data-selected="on(i === active)" :data-pending="on(u.state === 'pending')" @click="$emit('pick', u)" @mousemove="i !== active && $emit('hover', i)"><Disc :person="u"/><span class="tt-opt-name">{{ personName(u) }}<span class="tt-opt-hint">@{{ u.username }}<template v-if="u.state === 'pending'"> · {{ t('people.pending') }}</template></span></span></div></div>`,
};

// The drawer's side (TaskPanel): `mention` is the handle being typed in one of
// its two fields ({ field, start, query, index, at }), `mentionChips(people)`
// the chips of a rendered text. A field wires `@input` / `@click` / `@keyup`
// to `readMention(field, $event)`, `@blur` to `closeMention()`, and its keydown
// first to `mentionKey(field, $event)`, which takes Up / Down / Enter / Tab /
// Escape while the list is open (and stops them there, so Escape does not
// cancel the edit or close the drawer, and Enter does not start a new line).
export const mentionTyping = {
  data() {
    return { mention: null };
  },
  computed: {
    mentionPeople() {
      // TT-93: on a private board's task its people only
      const people = boardPeople(store.users, boardOf(this.task ? this.task.board : ''));
      return this.mention ? mentionOptions(people, this.mention.query, personName) : [];
    },
  },
  methods: {
    mentionChips(people) {
      return mentionChips(people, { label: personName, known: (person) => store.avatars[person.id] });
    },
    mentionOpen(field) {
      return Boolean(this.mention && this.mention.field === field && menuOpen('mention', field) && this.mentionPeople.length);
    },
    mentionField(field) {
      return field === 'comment' ? this.$refs.composer : this.$refs.editor;
    },
    readMention(field, event) {
      if (event && event.type === 'keyup' && ['ArrowDown', 'ArrowUp', 'Enter', 'Tab', 'Escape'].includes(event.key)) return;
      const el = this.mentionField(field);
      if (!el) return;
      const found = el.selectionStart === el.selectionEnd ? mentionQuery(el.value, el.selectionStart) : null;
      if (!found) {
        this.closeMention();
        return;
      }
      const same = this.mention && this.mention.field === field && this.mention.start === found.start && this.mention.query === found.query;
      this.mention = { field, ...found, index: same ? this.mention.index : 0, at: caretPoint(el, found.start) };
      const offset = { x: el.offsetLeft, y: el.offsetTop };
      this.mention.at = { ...this.mention.at, x: this.mention.at.x + offset.x, y: this.mention.at.y + offset.y };
      store.menu = { kind: 'mention', key: field };
    },
    closeMention() {
      if (!this.mention) return;
      const { field } = this.mention;
      this.mention = null;
      if (menuOpen('mention', field)) store.menu = null;
    },
    // Whether the key was the list's (then nothing else hears it).
    mentionKey(field, event) {
      if (!this.mentionOpen(field) || event.isComposing) return false;
      const n = this.mentionPeople.length;
      const plain = !event.ctrlKey && !event.metaKey && !event.altKey && !event.shiftKey;
      let taken = true;
      if (event.key === 'ArrowDown') this.mention.index = (this.mention.index + 1) % n;
      else if (event.key === 'ArrowUp') this.mention.index = (this.mention.index - 1 + n) % n;
      else if ((event.key === 'Enter' || event.key === 'Tab') && plain) this.pickMention(this.mentionPeople[Math.min(this.mention.index, n - 1)]);
      else if (event.key === 'Escape') this.closeMention();
      else taken = false;
      if (taken) {
        event.preventDefault();
        event.stopImmediatePropagation();
      }
      return taken;
    },
    pickMention(person) {
      if (!this.mention || !person) return;
      const { field, start } = this.mention;
      const el = this.mentionField(field);
      if (!el) return;
      const next = insertMention(el.value, start, el.selectionStart, person.username);
      if (field === 'comment') this.comment = next.text;
      else this.draft = next.text;
      this.closeMention();
      this.$nextTick(() => {
        el.focus();
        el.setSelectionRange(next.caret, next.caret);
      });
    },
  },
};
