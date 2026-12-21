// Faces: the disc, the people cell, the author, the tick (TT-48: part of
// components.js).
import { avatarSrc, discOf, initials, peopleSummary } from '../format.js';
import { personName, store, t } from '../store.js';

// ---------------------------------------------------------------- faces

export const Disc = {
  name: 'Disc',
  props: { person: { type: Object, default: null } },
  computed: {
    n() {
      return discOf(this.person && this.person.id);
    },
    text() {
      return initials(this.person && this.person.name);
    },
    photo() {
      return avatarSrc(this.person, this.person ? store.avatars[this.person.id] : undefined);
    },
  },
  methods: {
    broken() {
      // A photo that does not load (removed a moment ago): the initials, for every disc of them.
      store.avatars[this.person.id] = 'broken';
    },
  },
  template: `<span class="tt-disc" :data-disc="n" :title="person ? person.name : ''"><img v-if="photo" class="tt-disc-img" :src="photo" alt="" @error="broken"><template v-else>{{ text }}</template></span>`,
};

export const People = {
  name: 'People',
  components: { Disc },
  props: { people: { type: Array, default: () => [] } },
  setup() {
    return { t };
  },
  computed: {
    summary() {
      return peopleSummary(this.people, personName);
    },
  },
  template: `<span v-if="!people || !people.length" class="tt-muted">{{ t('value.unassigned') }}</span><span v-else class="tt-people"><span class="tt-discs"><Disc v-for="p in summary.discs" :key="p.id" :person="p"/></span><span>{{ summary.names }} <span v-if="summary.more" class="tt-more">+{{ summary.more }}</span></span></span>`,
};

// TT-39: who asked for the task (the Author column): the requester's disc and
// the name the board calls them by ("Anna Kh." for the two Annas,
// docs/TEAM.md); the cell's tooltip carries the full name.
export const Author = {
  name: 'Author',
  components: { Disc },
  props: { person: { type: Object, default: null } },
  setup() {
    return { personName };
  },
  template: `<span v-if="person" class="tt-people tt-author"><span class="tt-discs"><Disc :person="person"/></span><span>{{ personName(person) }}</span></span>`,
};

// The check glyph on a selected option (TT-28, UX round 1 F9: "chosen people
// are marked only by a faint background, with no tick").
export const Tick = {
  name: 'Tick',
  template: `<svg class="tt-tick" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8.6l3.2 3.2L13 4.8"/></svg>`,
};
