// TT-104: the admin's Boards window, pure: the words of a refusal, where a board moves,
// whether the page has boards at all. The writes are store/boards.js, the window
// components/boards.js.

// The dictionary key of a refusal the server gave (`bad_board` covers several rules: its
// message tells them apart; the page shows the rule in the person's language).
export function boardRefusalKey(code, message = '') {
  if (code === 'bad_board') {
    if (/exists/.test(message)) return 'boards.exists';
    if (/Latin/.test(message)) return 'boards.latin';
    if (/longer/.test(message)) return 'boards.long';
    return 'boards.required';
  }
  return (
    {
      board_in_use: 'boards.inUse',
      board_private: 'boards.private',
      forbidden: 'boards.forbidden',
      not_found: 'boards.gone',
    }[code] || null
  );
}

// `after` for a move of the board at `index` one step up (-1) or down (+1) in `boards` (the
// list as shown): the slug of the board it lands behind, null for the top; undefined when it
// cannot move that way.
export function boardAfter(boards, index, step) {
  const to = index + step;
  if (index < 0 || index >= boards.length || to < 0 || to >= boards.length) return undefined;
  if (to === 0) return null;
  const rest = boards.filter((_, at) => at !== index);
  return rest[to - 1].slug;
}

// The page signed in with no board to show (a new team's first hour): the empty state. The
// sign-in reads the boards before it says 'in' (store/session.js), so 'in' has the list.
export function noBoards(auth, boards) {
  return auth === 'in' && Array.isArray(boards) && boards.length === 0;
}
