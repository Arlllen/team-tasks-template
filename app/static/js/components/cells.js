// The Done check and the small helpers the rows, the blocks, the create rows and
// the drawer share (TT-48: part of components.js).
import { titleStep } from '../format.js';
import { describeDate, lateWords } from '../i18n.js';
import { DONE, isClosed } from '../statuses.js';
import { store, t } from '../store.js';

// The Done celebration's check mark (draws itself in; see app.css).
export const Check = {
  name: 'Check',
  template: `<svg class="tt-check" viewBox="0 0 16 16" aria-hidden="true"><path pathLength="1" d="M3 8.6l3.2 3.2L13 4.8"/></svg>`,
};

function toggleId(ids, id) {
  return ids.includes(id) ? ids.filter((item) => item !== id) : [...ids, id];
}

const DOUBLE_CLICK_MS = 500;

function isPlainClick(event) {
  return !(event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button === 1);
}

// The date tooltip (TT-28, F17) in the UI's language, or null for no date.
function dateTip(iso) {
  return iso ? describeDate(store.lang, iso) : null;
}

// The Done tab's date (TT-28, UX round 1 F16), one rule for the table and the
// phone (review S3): the cell shows the day the task was closed; the tooltip
// names the deadline without a distance (a finished task is not "overdue by 5
// days" any more); a missed deadline is said in words after the closing day
// (TT-56, round 2 fork B: Monday's struck date read as "cancelled"), "3 days
// late", '' when it was met.
function doneTip(task) {
  const deadline = task.deadline ? describeDate(store.lang, task.deadline, new Date(), { distance: false }) : t('value.noDate');
  return `${t('col.deadline')}: ${deadline}`;
}

// A task's date tooltip wherever it is shown (TT-63, R5, the peer review: a Done piece under
// an open parent on the Open tab said "overdue by 9 days", N growing every day): a Done task
// (TT-38b: any closed one) gets the Done tab's tip (the deadline without a distance), whatever
// tab lists it; the Done tab's rows keep it too (a row reopened there is still in that list for
// a moment); every other task the distance from today.
function taskDateTip(task, doneTab = false) {
  return doneTab || isClosed(task.status) ? doneTip(task) : dateTip(task.deadline);
}

// The words after the closing day on the Done tab: "3 days late" for the built-in Done alone
// (the contract's Common rules, as the drawer's `doneWords`: a cancelled task is not "done
// late"); another status that closes the task shows its closing day, no lateness, no red
// (the review of TT-38b).
function lateText(task, closedOn) {
  return closedOn && task.status === DONE ? lateWords(store.lang, task.deadline, closedOn) : '';
}

// TT-69 (UX round 3, F5b): Up / Down (no modifier) on a row's title move the focus to
// the previous / next row's title in screen order, nested rows and context rows
// included (the table's, or the phone list's cards); Down from the last row goes to
// the create row's title, Up from the first stays (format.js `titleStep`). Alt+Up /
// Alt+Down keep moving the row (TT-26). True when the key was taken.
function stepTitle(event) {
  if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return false;
  if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return false;
  const from = event.currentTarget && event.currentTarget.classList && event.currentTarget.classList.contains('tt-title') ? event.currentTarget : event.target;
  if (!from || !from.classList || !from.classList.contains('tt-title') || store.menu) return false;
  const phone = Boolean(from.closest('.tt-list'));
  const titles = [...document.querySelectorAll(phone ? '.tt-list .tt-block-head .tt-title' : '.tt-table tbody.tt-rows tr .tt-title')];
  const next = titleStep(titles.length, titles.indexOf(from), event.key === 'ArrowDown' ? 1 : -1);
  event.preventDefault();
  const target = next === 'create' ? document.querySelector(phone ? '.tt-mnew .tt-mnew-title' : '.tt-new-tr .tt-new-title input') : titles[next];
  if (target) target.focus();
  return true;
}

export { dateTip, doneTip, DOUBLE_CLICK_MS, isPlainClick, lateText, stepTitle, taskDateTip, toggleId };
