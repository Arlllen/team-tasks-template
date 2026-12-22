// tasks CLI: the command table (options, usage, help texts, the function each runs)
// and the help it prints. TT-68: the admin commands have their own table, ADMIN_COMMANDS,
// which the main help leaves out (a member's help names no door it cannot open). TT-38a:
// `statuses` (anyone) and the admin's `status` (commands_status.mjs).

import { cmdAllow, cmdApprove, cmdBoard, cmdPeople, cmdRemove, cmdRole, cmdTeam } from './commands_admin.mjs';
import { cmdAttach, cmdDownload } from './commands_files.mjs';
import { cmdFind, cmdLinks } from './commands_find.mjs';
import { cmdUpgrade } from './commands_kit.mjs';
import { cmdMove, cmdReorder } from './commands_order.mjs';
import { cmdBoards, cmdConfig, cmdLabels, cmdList, cmdLoad, cmdMe, cmdShow, cmdUsers } from './commands_read.mjs';
import { cmdStatus, cmdStatuses } from './commands_status.mjs';
import { cmdAdd, cmdComment, cmdDelete, cmdDone, cmdUpdate } from './commands_write.mjs';
import { CONFIG_BASENAME, KIT_CONFIG } from './config.mjs';
import { LIST_ASSIGNEES, out } from './format.mjs';

// ------------------------------------------------------------------ options

// parseArgs has no subcommands: every option of every command is parsed from
// one union table, then checked against the command's own list.
const OPTIONS = {
  url: { type: 'string' },
  token: { type: 'string' },
  json: { type: 'boolean' },
  help: { type: 'boolean', short: 'h' },
  board: { type: 'string' },
  mine: { type: 'boolean' },
  involved: { type: 'boolean' },
  asked: { type: 'boolean' },
  done: { type: 'boolean' },
  all: { type: 'boolean' },
  yes: { type: 'boolean' },
  shown: { type: 'string' }, // TT-86b: delete's S,C,F
  status: { type: 'string' },
  label: { type: 'string' },
  q: { type: 'string' },
  'q-file': { type: 'string' }, // TT-84: list's --q, find's words from a file
  title: { type: 'string' },
  'title-file': { type: 'string' }, // TT-84: add's TITLE, update's --title from a file
  'text-file': { type: 'string' }, // TT-92: comment's TEXT from a file
  description: { type: 'string' },
  'description-file': { type: 'string' },
  assignee: { type: 'string' },
  deadline: { type: 'string' },
  sort: { type: 'string' },
  desc: { type: 'boolean' },
  parent: { type: 'string' },
  subtasks: { type: 'boolean' },
  after: { type: 'string' },
  top: { type: 'boolean' },
  bottom: { type: 'boolean' },
  revision: { type: 'string' },
  'if-unchanged': { type: 'boolean' },
  'idempotency-key': { type: 'string' },
  user: { type: 'string' },
  // TT-64: the load's period
  week: { type: 'string' },
  from: { type: 'string' },
  to: { type: 'string' },
  // TT-21: find
  links: { type: 'boolean' },
  files: { type: 'boolean' },
  text: { type: 'boolean' },
  open: { type: 'boolean' },
  by: { type: 'string' },
  since: { type: 'string' },
  until: { type: 'string' },
  limit: { type: 'string' },
  // TT-68: the admin commands
  log: { type: 'boolean' },
  name: { type: 'string' },
  as: { type: 'string' }, // TT-102: approve's teammate
  // TT-20a: files (`--file` of comment, repeatable; not `--files` of find)
  file: { type: 'string', multiple: true },
  big: { type: 'boolean' },
  out: { type: 'string' },
  // TT-38a: the statuses (`statuses --add`, the admin's `status`)
  add: { type: 'string' },
  color: { type: 'string' },
  closes: { type: 'boolean' },
  rename: { type: 'string' },
  into: { type: 'string' },
  delete: { type: 'boolean' },
  // TT-77: dependencies, and list's filters of the REST API
  'blocked-by': { type: 'string' },
  blocked: { type: 'boolean' },
  overdue: { type: 'boolean' },
  'created-since': { type: 'string' },
  'updated-since': { type: 'string' },
  'closed-since': { type: 'string' },
  // TT-79b: update's several tasks from a file
  batch: { type: 'string' },
};

const GLOBAL_OPTIONS = ['url', 'token', 'json', 'help'];

const GLOBAL_HELP = `Global options:
  --url URL       server url  (else env TASKS_URL, else "url" in ${KIT_CONFIG} or ~/${CONFIG_BASENAME})
  --token TOKEN   api token   (else env TASKS_TOKEN, else "token" in ${KIT_CONFIG} or ~/${CONFIG_BASENAME})
  --json          print the raw API JSON instead of human output; an error is then
                  {"ok": false, "code", "message", "retryable", "result_unknown"}
                  on stdout (and the usual line on stderr)
  -h, --help      show help`;

const KEY_HELP = `  --idempotency-key K   the operation's key (1-64 visible ASCII characters);
                        every run makes a new one by itself and retries once
                        with it when the answer is lost; give K only to repeat
                        a run whose error said result_unknown (it names K)`;

const REORDER_DETAILS = `The tasks named go to the top in the order given; every other task of the
board keeps its place relative to the others, below them (Done ones too).
"beautify" is the same command: an agent composes a tidy order for a board when
its person asks for that, never on its own. Nobody is notified and the tasks'
history gets no entry. The output's second line is the board's link,
URL/?board=SLUG (with --parent: the parent's link, URL/?task=ID). --json
prints {"ids": [...]}, the whole new order; "tasks list --board SLUG" shows it.
  --board SLUG   the board's top-level tasks (slugs: tasks boards)
  --parent ID    instead: the subtasks of task ID
Example: tasks reorder --board general 12 7 15`;

const COMMANDS = {
  list: {
    usage: [
      'list [--board SLUG] [--mine] [--involved] [--asked] [--status S] [--label L]',
      '[--q TEXT | --q-file PATH] [--done | --all]',
      '[--subtasks | --parent ID]',
      '[--blocked] [--overdue] [--created-since DATE] [--updated-since DATE] [--closed-since DATE]',
      '[--sort title|status|deadline|assignee [--desc]]',
    ],
    summary: 'list tasks, Done (and every closing status) hidden unless --done or --all (--parent: all its subtasks)',
    positionals: [],
    options: [
      'board', 'mine', 'involved', 'asked', 'status', 'label', 'q', 'q-file', 'done', 'all', 'subtasks', 'parent', 'sort', 'desc',
      'blocked', 'overdue', 'created-since', 'updated-since', 'closed-since',
    ],
    details: `Rows come in board order: the boards as "tasks boards" lists them, then each
board's own order, the one people arrange by hand (reorder, beautify and move
change it); --done lists the most recently finished first, with a CLOSED column
(the day each task closed, Kyiv time).
ASSIGNEES names up to ${LIST_ASSIGNEES} people per task, then "+N" for the rest.
Subtasks: only top-level tasks are listed, unless --subtasks or --parent.
--subtasks adds the open subtasks (with --all the Done ones too, with --done
or --status those of that status); --parent ID lists every subtask of task
ID, Done ones too, like show; --mine, --involved and --asked always include
the subtasks that match. A parent's SUBTASKS column counts them all. In board
order a subtask stands indented under its parent; any other subtask (its
parent not listed, or the rows sorted by --sort or --done) names the parent
after its title: (in #12 Landing). A SUBTASKS column (done/total, e.g. 2/5)
appears when a listed task has subtasks. With --mine or --involved a BY
column names who asked for each task (its creator).
  --board SLUG  only this board (slugs: tasks boards); without it every
                board is listed and the table has a BOARD column
  --mine        only my own part: tasks assigned to me, but not a parent while
                I hold an open subtask of it (that subtask names the parent)
  --involved    only my own part (as --mine) or tasks created by me
  --asked       only tasks I created, on every board (what I asked others
                to do)
  --status S    only this status, e.g. "Working on it" (any name of "tasks
                statuses", in any case)
  --label L     only this label, e.g. "Design"
  --q TEXT      case-insensitive substring of the title
  --q-file PATH the TEXT from a UTF-8 file, one line ("-" = stdin): for a shell
                that garbles Cyrillic
  --done        only Done tasks, and those in a status that closes the task
  --all         open and Done tasks
  --subtasks    the open subtasks too, each under its parent (with --all:
                the Done ones too)
  --parent ID   only the subtasks of task ID, Done ones too (they live on
                its board)
  --blocked     only the tasks waiting for an open task (their blocked by;
                a finished one no longer blocks)
  --overdue     only open tasks due before today (Kyiv); not with --done
  --created-since DATE, --updated-since DATE (a comment is no update)
                only the tasks created / changed on or after that Kyiv day
                (DD.MM.YYYY or YYYY-MM-DD)
  --closed-since DATE
                only the tasks closed on or after that day, as --done lists them
  --sort KEY    sort the rows here, the board's order is not changed:
                title (alphabetical), status (in the statuses' order, as
                "tasks statuses" lists them), deadline (empty last), assignee
                (by the first assignee's name, unassigned last); ties keep the
                board order; --json prints the tasks in the same order
  --desc        with --sort: the other way round (empty and unassigned stay last)
Example: tasks list --board general --mine --json`,
    run: cmdList,
  },
  show: {
    usage: ['show ID'],
    summary: 'one task with its files, subtasks, comments and events',
    positionals: ['ID'],
    options: [],
    details: `The fields name what the task waits for ("blocked by: #961 Texts (Done)", each
with its status) and what waits for it ("blocks: #963 Launch"), when there is any.
After the task's fields and description come its files ("files (2): #31 shot.png
(1.2 MB), #32 brief.pdf (1.1 MB)"; "tasks download 31" saves one), then its subtasks,
in their order, with status and assignees; a subtask names its parent ("parent: #12
Landing"). A comment's files follow its text ("files: #33 a.png (412 KB)"). A Repeating
task's copy names the task it repeats ("repeat of: #12"), the done one its copy ("next
repeat: #13"), right after the status.
Example: tasks show 12`,
    run: cmdShow,
  },
  add: {
    usage: [
      'add (TITLE | --title-file PATH) (--board SLUG | --parent ID)',
      '[--description D | --description-file PATH]',
      '--assignee WHO[,WHO...] --deadline DATE [--status S] [--label L]',
      '[--blocked-by ID[,ID...]] [--idempotency-key K]',
    ],
    summary: 'create a task (or a subtask) and print it with its link',
    positionals: ['TITLE'],
    optional: 1, // TT-84: or --title-file, which the command itself checks
    options: [
      'title-file', 'board', 'parent', 'description', 'description-file', 'assignee', 'deadline', 'status', 'label',
      'blocked-by', 'idempotency-key',
    ],
    details: `TITLE is the task name people read in the table; the description holds the
details (markdown). The output's second line is the task's link, URL/?task=ID.
Subtasks are one level deep and live on their parent's board; the first line
names the parent: created task #15 (subtask of #12 Landing).
  --title-file PATH         instead of TITLE: the title from a UTF-8 file, one
                            line ("-" = stdin), for a shell that garbles Cyrillic
  --board SLUG              required: the board of the task (slugs: tasks boards)
  --parent ID               instead of --board: a subtask of task ID, which must
                            be top-level; --board, if given, must be its board
  --description D           the details, markdown
  --description-file PATH   read the description from a file ("-" = stdin)
  --assignee WHO[,WHO...]   the assignees, comma-separated; WHO is @username,
                            a user id, me, or the start of the name; a task
                            without them is refused (assignee_required)
  --deadline DATE           DD.MM.YYYY (30.01.2030) or YYYY-MM-DD (2030-01-30),
                            always with its year (30.01 is refused);
                            a task without one is refused (deadline_required)
  --blocked-by ID[,ID...]   the tasks to finish first (any board); show prints
                            them; nothing changes by itself when they are done
${KEY_HELP}
Examples: tasks add "Review draft" --board general --assignee @ann_example,@ivan_example --deadline 30.09.2026
          tasks add "Review draft" --parent 12 --assignee @ann_example --deadline 02.10.2026`,
    run: cmdAdd,
  },
  update: {
    usage: [
      'update ID [ID...] [--title T | --title-file PATH]',
      '[--description D|none | --description-file PATH]',
      '[--status S] [--assignee WHO[,WHO...]|none] [--deadline DATE|none] [--label L|none]',
      '[--blocked-by ID[,ID...]|none] [--parent ID|none] [--revision N | --if-unchanged]',
      'update --batch FILE',
    ],
    summary: 'change fields of a task (or several) and print it with its link',
    positionals: ['ID'],
    variadic: true,
    optional: 1,
    options: [
      'title', 'title-file', 'description', 'description-file', 'status', 'assignee', 'deadline', 'label', 'blocked-by',
      'parent', 'revision', 'if-unchanged', 'batch',
    ],
    details: `"none" clears --description, --assignee, --deadline and --label.
The output's second line is the task's link, URL/?task=ID.
Subtasks are updated like any task; --parent moves a task between the levels
of its board.
Several IDs get the same change, one PATCH each, every one tried, one line each:
  ok #955 revision 3 URL/?task=955
  stale #956: task #956 changed since you read it (...)
  error #957: not_found: task #957 not found
the exit is 1 when one was not updated; --json prints {"results": [{"id", "ok":
true, "task"} or {"id", "ok": false, "code", "message", ...}]}. --revision N is
one task's: with several IDs use --if-unchanged (each task's own).
  --batch FILE              a JSON list, one object per task: {"id",
                            "revision"?} and any of "title", "description",
                            "status", "assignees", "deadline", "label",
                            "parent_id", "blocked_by" (null clears; [] empties
                            a list; "parent_id": null makes a task top-level);
                            the whole file is checked before anything is
                            sent; one line per task as above; "-" = stdin
  --title-file PATH         the title from a UTF-8 file, one line ("-" = stdin),
                            for a shell that garbles Cyrillic
  --description-file PATH   read the description from a file ("-" = stdin)
  --assignee WHO[,WHO...]   the FULL new list of assignees, comma-separated: it
                            replaces the current one; WHO is @username, a user
                            id, me, or the start of the name
  --deadline DATE|none      DD.MM.YYYY (30.01.2030) or YYYY-MM-DD (2030-01-30),
                            always with its year (30.01 is refused)
  --blocked-by ID[,ID...]|none
                            the FULL new list of the tasks to finish first (any
                            board, at most 10; none clears it); a loop or the
                            task itself is refused; nobody is notified
  --parent ID|none          make the task a subtask of task ID (a top-level task
                            of the same board; a task with subtasks of its own
                            is refused), or with none a top-level task; it
                            lands at the bottom of its new level; nobody is
                            notified
  --revision N              the revision you read ("tasks show ID" prints it):
                            if someone changed the task since, nothing is
                            written and the error is "stale" (exit 1); read the
                            task again and redo the edit on the new text
  --if-unchanged            read the task first and send its revision: a change
                            landing between that read and this write is refused
Without either the change is applied whatever happened meanwhile: an agent that
rewrites a description it read earlier should always pass --revision.
Example: tasks update 12 --status "Working on it" --assignee @ann_example,ivan --deadline none
         tasks update 12 --description-file brief.md --revision 7
         tasks update 955 956 --status Stuck
         tasks update 15 --parent 12
         tasks update 15 --parent none
         tasks update --batch review.json`,
    run: cmdUpdate,
  },
  done: {
    usage: ['done ID'],
    summary: 'set status Done (same as: update ID --status Done)',
    positionals: ['ID'],
    options: [],
    details: "The output's second line is the task's link, URL/?task=ID.\nExample: tasks done 12",
    run: cmdDone,
  },
  delete: {
    usage: ['delete ID --yes [--shown S,C,F]'],
    summary: 'delete a task for good (Done is the normal way to finish one)',
    positionals: ['ID'],
    options: ['yes', 'shown'],
    details: `Permanent: the task and its comments, files and history go, there is no undo.
Its subtasks go with it, with their comments and history. The CLI reads the
task first; without --yes nothing is deleted, the command exits 2 and says
what would go, the next step and the open tasks waiting for it:
  nothing deleted: #12 "Landing", its 3 subtasks, 5 comments and 1 file would
  be gone for good; to delete: tasks delete 12 --yes --shown 3,5,1
  #14 "Launch" waits for it: deleting it unblocks it
The delete sends the numbers it read (--shown: the dry run's): if the family
changed since, nothing is deleted, exit 1 with the server's confirm_stale and
the new numbers.
Anyone in the team may delete any task: no role or owner is checked.
Example: tasks delete 12 --yes --shown 3,5,1`,
    run: cmdDelete,
  },
  reorder: {
    usage: ['reorder (--board SLUG | --parent ID) ID [ID...]'],
    summary: "put these tasks first, in this order (the board's own order)",
    positionals: ['ID'],
    variadic: true,
    options: ['board', 'parent'],
    details: REORDER_DETAILS,
    run: cmdReorder,
  },
  beautify: {
    usage: ['beautify (--board SLUG | --parent ID) ID [ID...]'],
    summary: 'the same as reorder: tidy a board by composing its order',
    positionals: ['ID'],
    variadic: true,
    options: ['board', 'parent'],
    details: REORDER_DETAILS,
    run: cmdReorder,
  },
  move: {
    usage: ['move ID (--after ID | --top | --bottom)'],
    summary: 'move one task within its board (a subtask: among its siblings)',
    positionals: ['ID'],
    options: ['after', 'top', 'bottom'],
    details: `The task keeps its board (a subtask its parent); --after names another task of
the same board and level. Nobody is notified and the task's history gets no entry.
  --after ID   right after that task
  --top        to the top of the board (a subtask: of its parent's subtasks)
  --bottom     to the bottom
Examples: tasks move 12 --after 7
          tasks move 12 --top`,
    run: cmdMove,
  },
  comment: {
    usage: ['comment ID [TEXT | --text-file PATH] [--file PATH ...]', '[--big] [--idempotency-key K]'],
    summary: 'add a comment to a task, with files if you like',
    positionals: ['ID', 'TEXT'],
    optional: 1, // or --text-file, which the command itself checks
    options: ['text-file', 'file', 'big', 'idempotency-key'],
    details: `The output's second line is the task's link, URL/?task=ID; a comment with files
ends with their line ("files: #33 shot.png (412 KB)").
Quote TEXT. Text that starts with "-" goes after "--":
  tasks comment 12 -- "-10% CPC after the fix"
  --text-file PATH      instead of TEXT: the text from a UTF-8 file, all its
                        lines ("-" = stdin), for a shell that garbles Cyrillic
  --file PATH           a file to send with the comment; give it once per file
                        (at most 10, 32 MB together); TEXT may be left out then
                        (a comment of files alone). The same limits and types
                        as attach
  --big                 send a file over 5 MB (the server is weak: over 5 MB
                        is refused here without it, over 15 MB always)
${KEY_HELP}
Examples: tasks comment 12 "Creatives uploaded"
          tasks comment 12 --text-file note.txt
          tasks comment 12 "Banner v2" --file banner.png --file brief.pdf`,
    run: cmdComment,
  },
  attach: {
    usage: ['attach ID PATH [PATH...] [--big] [--idempotency-key K]'],
    summary: "attach files to a task (the task's own files, not a comment's)",
    positionals: ['ID', 'PATH'],
    variadic: true,
    options: ['big', 'idempotency-key'],
    details: `Sends the files to the task: screenshots, banners, briefs. The server reads each
file's type from its bytes: png, jpeg, gif and webp show as pictures on the site; pdf,
zip, docx, xlsx, pptx, mp4, mov, heic, txt, csv, md and html are downloads; anything
else (svg, a program) is refused, naming the file. A file over 15 MB is refused; one
over 5 MB needs --big (the server is weak); at most 10 files and 32 MB in one run.
The CLI checks the sizes before sending: a file that is missing, empty or too big
exits 2 and nothing is sent. The same bytes the task already holds are not stored
twice: the line says "the task has it already". The task's people are told in
Telegram, as of a comment. One line per file follows the task's link:
  #31 shot.png (1.2 MB) URL/files/31
--json prints the API's answer, {"attachments": [...]}.
  --big         send a file over 5 MB
${KEY_HELP}
Examples: tasks attach 12 shot.png brief.pdf
          tasks attach 12 reel.mp4 --big`,
    run: cmdAttach,
  },
  download: {
    usage: ['download ATTACHMENT_ID [--out PATH]'],
    summary: 'save one file of a task (its id from show or find) to the disk',
    positionals: ['ATTACHMENT_ID'],
    options: ['out'],
    details: `ATTACHMENT_ID is a file's id as show prints it (#31) or its url (URL/files/31).
The file is saved under its name in the current folder, never over a file that is
there (exit 2, nothing written); the name is the server's, reduced to a plain file
name. An agent that wants to look at a screenshot downloads it and reads the file.
  --out PATH    save it as PATH, or into PATH when PATH is a folder
--json prints {"id", "path", "filename", "mime", "size"}.
Examples: tasks download 31
          tasks download 31 --out shots/`,
    run: cmdDownload,
  },
  boards: {
    usage: ['boards'],
    summary: 'list boards (slugs for --board) with their open top-level task counts',
    positionals: [],
    options: [],
    details: 'OPEN counts the top-level tasks that are not Done nor in another status that closes the task (subtasks are not counted).\nExample: tasks boards --json',
    run: cmdBoards,
  },
  statuses: {
    usage: ['statuses [--add NAME --color HUE [--closes]]'],
    summary: 'list the statuses in their order; --add adds one of the team\'s own',
    positionals: [],
    options: ['add', 'color', 'closes'],
    details: `One row per status, in the order the site's menus show them: NAME, KIND (open, or
closes: the task counts as finished, hidden like Done), COLOUR, TASKS (how many tasks
hold it, open and closed) and BUILT-IN (the five: Not Started, Repeating, Working on
it, Stuck, Done). Any NAME works in --status of add, update and list, in any case. A status the
team added has one name, shown as typed in every language; only Done is the "done" of
"tasks done". A new task starts Not Started whatever the order.
  --add NAME     add a status: 2 to 24 characters with a letter; not another status's
                 name in any case, not a built-in's word in another language, not
                 overdue, due-week or due-next. At most 8 of the team's own
  --color HUE    with --add: none, red, orange, yellow-orange, yellow, yellow-green,
                 green, blue-green, aqua, blue, indigo, purple, magenta, hot-pink,
                 pink or cool-gray
  --closes       with --add: the status closes the task, like Done (its tasks leave
                 the open lists)
The same --add again (the same name, colour and kind) changes nothing: "already there".
--json prints the API's answer, {"statuses": [...]} (with --add {"status", "created"}).
Examples: tasks statuses
          tasks statuses --add "Waiting for review" --color blue
          tasks statuses --add Cancelled --color cool-gray --closes`,
    run: cmdStatuses,
  },
  labels: {
    usage: ['labels [--board SLUG]'],
    summary: 'list the labels in use, spelled as on the tasks, per board',
    positionals: [],
    options: ['board'],
    details: `Every label on an open or Done task, with the number of tasks that carry it,
sorted by board, then label. Reuse a label exactly as it is spelled here.
  --board SLUG  only this board (slugs: tasks boards); without it the table
                has a BOARD column
--json prints {"labels": [{"board": SLUG, "label": L, "tasks": N}, ...]}.
Example: tasks labels --board general`,
    run: cmdLabels,
  },
  users: {
    usage: ['users'],
    summary: 'list the people you can assign (ids and usernames for --assignee)',
    positionals: [],
    options: [],
    details: `Everyone a task can go to: the active people and, STATE pending, the teammates
who have not opened the bot yet (they see their tasks once they start it).
--json prints {"users": [...], "unassignable": [...]}: the teammates who left,
each with the reason they cannot be given a task.
Example: tasks users --json`,
    run: cmdUsers,
  },
  load: {
    usage: ['load [--week DATE | --from DATE --to DATE | --all] [--user WHO]'],
    summary: "the team's load by week: who carries what (due, done, late, earlier per person and board)",
    positionals: [],
    options: ['week', 'from', 'to', 'all', 'user'],
    details: `Who is free and who is overloaded this week (Monday to Sunday, Kyiv time), across
every board. The first line names the period ("Week 21-27.09.2026 (this week)"), then
one row per teammate, the most still open first (then the most EARLIER, then the
name; a person with nothing too, at 0): OPEN, DONE and LATE of their tasks with a
deadline in the period (LATE: open and past the deadline on the team's day), EARLIER
(open, due before the period: the debt), NO-DATE (open, no deadline: in no week),
then one column per board (its slug) with open/done there. A person's tasks are
their own part, as their own "list --mine" shows them: the tasks assigned to
them, subtasks included, but not a parent while they hold an open subtask of it.
  --week DATE        the week of that day (DD.MM.YYYY or YYYY-MM-DD, any day of it)
  --from DATE --to DATE
                     any period instead, both days included, at most 366 days
  --all              every open task whatever its deadline (no period): OPEN,
                     OVERDUE and the open count per board
  --user WHO         that person's tasks instead, as list prints them, under a line
                     naming the person: the ones due in the period (by deadline),
                     the earlier ones and the undated ones; WHO is @username, a
                     user id, me, or the start of the name
--json prints the API's answer, {"today", "from", "to", "people": [...]} (with --all
{"today", "people"}); with --user {"today", "from", "to", "person": {..., "tasks",
"earlier_tasks", "undated_tasks"}}.
Examples: tasks load                       (who is overloaded this week)
          tasks load --week 28.09.2026
          tasks load --user @ann_example
          tasks load --all`,
    run: cmdLoad,
  },
  find: {
    usage: [
      'find [WORDS... | --q-file PATH] [--links | --files | --text] [--board SLUG]',
      '[--by WHO] [--since DATE] [--until DATE] [--open] [--limit N]',
    ],
    summary: 'search every task, Done ones too: words, links and file names, with who and when',
    positionals: [],
    variadic: true,
    options: ['q-file', 'links', 'files', 'text', 'board', 'by', 'since', 'until', 'open', 'limit'],
    details: `Every word must be found in the text of the hit or in its task's title, or name
one of the task's people (a word of a name, or @username), and one word at least in
the hit's own text. A word is found as a piece of a word, in any case: "landing"
finds "landings", "br" finds "BR". A hit is a task's text (its title and description),
a comment, a task's people (the words name them), a link or a Monday file name; Done
tasks and the Monday history are searched too. Newest first: a comment's time, a
task's creation, the time a link was added. Each hit prints its task, what it is
("task text", "comment", ...), who wrote it and the day (Kyiv; a link or file hit then
its own link or file name), then the task's link (URL/?task=ID), the words around the
match ("|" between a title and its description, and between a file's name and its
text) and the links of that text.
  --q-file PATH   the WORDS from a UTF-8 file, one line ("-" = stdin): for a shell
                  that garbles Cyrillic
  --links         one hit per link found in a text
  --files         one hit per file: a file attached to a task or a comment (its id
                  for "tasks download ID"), or a Monday file name found in a text
                  (no id: those bytes are not on the server)
  --text          titles, descriptions and comments only (no people hits)
  --board SLUG    only this board's tasks (slugs: tasks boards)
  --by WHO        written by WHO: @username, a user id, me, or the start of the
                  name (a teammate who left the team too)
  --since DATE    from this day on (DD.MM.YYYY or YYYY-MM-DD, a Kyiv day)
  --until DATE    up to this day, included
  --open          hits on open tasks only (Done tasks are searched by default)
  --limit N       at most N hits (1-200; the server's default is 50); the last
                  line says how many more there are
With no WORDS a filter is needed (--by, --since, --until, --links or --files): there
is no feed of everything. --json prints the API's answer, {"total", "hits": [...]}.
Examples: tasks find "landing texts" --links
          tasks find --by @ann_example --since 01.06.2026 --until 30.06.2026`,
    run: cmdFind,
  },
  links: {
    usage: ['links ID'],
    summary: "one task's links and file names, with who added each and when",
    positionals: ['ID'],
    options: [],
    details: `One line per link or Monday file name of the task's description and comments,
oldest first, with where it is and who added it when:
  https://docs.google.com/... (comment #88 by Ann Example, 12.06.2026)
  file: brief.pdf (description by Ivan Example, 10.05.2026)
A subtask's links are its own (tasks links on it). --json prints the API's answer,
{"task_id", "links": [{"kind", "url", "filename", "host", "where", "comment_id",
"author", "found_at"}]}.
Example: tasks links 12`,
    run: cmdLinks,
  },
  me: {
    usage: ['me'],
    summary: 'show the user the token belongs to',
    positionals: [],
    options: [],
    details: `Also says where the url and the token came from (the token masked) and, for a kit,
its version against the server's: "kit: 1 (latest 3, out of date)" or "kit: 3 (latest)".
Example: tasks me`,
    run: cmdMe,
  },
  config: {
    usage: ['config'],
    summary: 'show the resolved url and token and where each came from',
    positionals: [],
    options: [],
    details:
      'The token is masked to its last 4 characters; every config file looked at is listed. ' +
      'For a kit, also its version against the server\'s (asked from GET /health, no token sent). ' +
      'Exits 2 when url or token is missing.',
    run: cmdConfig,
  },
  upgrade: {
    usage: ['upgrade'],
    summary: 'refresh this kit in place from the server, keeping its key',
    positionals: [],
    options: [],
    details: `For the CLI of an agent kit (${KIT_CONFIG} next to it). The server says in every
answer which kit it hands out today; when this one is older, every run prints
one line on stderr saying so. upgrade fetches the current kit's files, writes
them into a temp folder inside the kit, then moves them over the old ones
(${KIT_CONFIG} last), so a failure leaves the old kit whole. A kit with a key
asks with its own url and key (${KIT_CONFIG} next to the CLI) and keeps both in
${KIT_CONFIG} and .mcp.json, whatever --url / --token and TASKS_URL /
TASKS_TOKEN say: they govern the other commands, never a keyed kit's files. A
kit without a key (fetched with an API token) takes the key from wherever the
CLI looks (the flags, TASKS_TOKEN, the current folder's ${KIT_CONFIG},
~/${CONFIG_BASENAME}), writes it into both files and carries it from then on.
The first line says which key went into the files ("the kit's own key kept",
"the key from env TASKS_TOKEN, now in the kit"). Every other server in
.mcp.json stays. Then it prints the two "claude mcp" lines that register the
team-tasks tools again with the new address (the key read from the kit's
.mcp.json; run them one at a time, never chained with &&) and the kit's new
version. A current kit that already carries its key writes nothing. When the CLI
itself does not start, the server's bootstrap does the same work, from the kit
folder:
  curl -sSO URL/agent-kit/bootstrap.mjs && node bootstrap.mjs
--json prints {"kit_before", "kit_after", "files_written", "reregister"}.
Example: tasks upgrade`,
    run: cmdUpgrade,
  },
};

// TT-68: the admin commands, for an admin's token (a member's gets the server's 403
// "admin role required", exit 1). Not in the main help; "tasks <command> --help" finds
// them, and so does the dispatch (cli/tasks.mjs, `findCommand`).
const ADMIN_COMMANDS = {
  people: {
    usage: ['people [--log [--limit N]]'],
    summary: 'admin: everyone in the tracker (strangers too) and the allowlist; --log: the admin acts',
    positionals: [],
    options: ['log', 'limit'],
    details: `For an admin's token (a member's gets "forbidden: admin role required", exit 1).
One row per person: ID, USERNAME, NAME, ROLE, STATE (active, pending, disabled), BOT
(they have written to the bot), LIST (their username or phone is on the allowlist). The
people waiting for an admin come first, each followed by the command that lets them in:
  waiting: tasks approve 14
Then the allowlist: each entry (a phone shows only its first and last four characters),
who added it and on which day.
  --log       the trail instead: one line per admin act, newest first, with the day and
              time (Kyiv), who did it and what:
              25.09.2026 15:20 Olena Admin allowed @a_lex7 (created Alex K #12)
  --limit N   with --log: at most N acts (1-200; the server's default is 50)
--json prints the API's answer, {"people", "allowlist"} (with --log {"log"}).
Examples: tasks people
          tasks people --log --limit 20`,
    run: cmdPeople,
  },
  allow: {
    usage: ['allow ENTRY [--name NAME]'],
    summary: 'admin: put @username or a +phone on the allowlist (live: no restart, no deploy)',
    positionals: ['ENTRY'],
    options: ['name'],
    details: `ENTRY is @username or a phone with + (or 00). The person gets in at their first
/start in the bot (a phone: when they share it there), with no redeploy; the allow
itself messages nobody. A person already waiting in the bot with that username or phone
is let in now and gets "You are in" in Telegram. A second allow of the same entry
changes nothing ("already on the allowlist"). An allow also brings back a removed
teammate who never opened the bot (pending again); someone removed after opening the
bot is not let in by an entry (the line says so): tasks approve ID is their way back.
Each act is recorded as your person's (tasks people --log).
  --name NAME   with a username nobody in the tracker has yet: the teammate is created
                as pending under that name, so tasks can be assigned to them before
                their first /start (the bot takes that row over then)
--json prints the API's answer, {"entry", "added", "person", "admitted", "created",
"restored", "told"}.
Examples: tasks allow @A_lex7 --name "Alex K"
          tasks allow "+380 67 123 45 67"`,
    run: cmdAllow,
  },
  approve: {
    usage: ['approve WHO [--as TEAMMATE]'],
    summary: 'admin: let in a person who waits (the bot or Microsoft), or one removed earlier',
    positionals: ['WHO'],
    options: ['as'],
    details: `WHO is a user id or @username (any case), as tasks people lists them. A person
waiting in the bot (tasks people shows "waiting: tasks approve ID") is in now and gets
"You are in" in Telegram; so is someone removed earlier who had opened the bot. A person
who signed in with Microsoft and waits is in now too (they sign in with Microsoft again).
A person who never wrote to the bot gets in through an allowlist entry instead (tasks allow).
  --as TEAMMATE  WHO signed in with Microsoft but is already TEAMMATE (met through
                 Telegram): the Microsoft account becomes TEAMMATE's and the waiting
                 row WHO is taken out, no duplicate
--json prints the API's answer, {"person", "changed", "told"} (with --as also "merged").
Examples: tasks approve 14
          tasks approve 15 --as @coo_name`,
    run: cmdApprove,
  },
  role: {
    usage: ['role WHO admin|member'],
    summary: 'admin: make an active person an admin or a member',
    positionals: ['WHO', 'ROLE'],
    options: [],
    details: `WHO is a user id or @username. An admin can export, create boards and use these
admin commands. Your own role does not change here, nor the role of someone who is not
active; a person the environment names an admin (a Telegram id in ADMIN_TELEGRAM_IDS,
a username in ADMIN_USERNAMES) stays an admin: the server refuses the demotion and
names the variable (exit 1).
Nobody is messaged. --json prints the API's answer, {"person", "changed"}.
Example: tasks role 14 admin`,
    run: cmdRole,
  },
  remove: {
    usage: ['remove WHO [--yes]'],
    summary: 'admin: take a person out of the team (access and keys stop, their tasks keep them)',
    positionals: ['WHO'],
    options: ['yes'],
    details: `WHO is a user id or @username. The person becomes disabled: their sign-ins and API
keys stop at once, their allowlist entries go, no task can be assigned to them and they
get no notifications; nobody is messaged. Their tasks keep them as history (assignee,
creator, comments). Without --yes nothing changes: the command exits 2 and says what
would happen, then the next step:
  nothing changed: Alex K (#12, @a_lex7) would be taken out: their access and keys stop
  now, @a_lex7 leaves the allowlist, their 3 open tasks keep them as an assignee; to do
  it: tasks remove 12 --yes
Your own account and a person the environment lets back in as an admin
(ADMIN_TELEGRAM_IDS, ADMIN_USERNAMES) are refused. When ALLOWED_USERNAMES or
ALLOWED_PHONES still holds them, the next deploy puts the entry back and they stay out
all the same (a line says so). The way back: tasks approve ID for someone who had opened
the bot, tasks allow @username for someone who never did.
--json prints the API's answer ({"would_change", ...} without --yes).
Example: tasks remove @a_lex7 --yes`,
    run: cmdRemove,
  },
  status: {
    usage: ['status NAME (--rename NEW | --color HUE | --top | --after NAME | --delete [--into NAME])'],
    summary: 'admin: rename, recolour, reorder or delete a status',
    positionals: ['NAME'],
    options: ['rename', 'color', 'top', 'after', 'delete', 'into'],
    details: `For an admin's token (a member's gets "forbidden: admin role required", exit 1).
NAME (and the NAME of --after and --into) is a status as "tasks statuses" lists it, in
any case. The five built-ins keep their names, colours and kinds and stay; any status
may move. --rename, --color, --top and --after may go together.
  --rename NEW     a status of the team's own gets a new name; its tasks keep it
                   (their history keeps the old name, nobody is notified)
  --color HUE      a palette colour (tasks statuses --help lists them)
  --top            first in the list
  --after NAME     right after that status
  --delete         delete a status of the team's own; when tasks hold it the command
                   exits 1 with their number and nothing is deleted: add --into NAME,
                   the status they move to (each task's history then names you;
                   nobody is notified)
Whether a status closes the task stays as it was added (the server refuses the change
while tasks hold it). --json prints the API's answer ({"status"}; the delete's
{"deleted", "moved", "into"}).
Examples: tasks status Stuck --top
          tasks status "Waiting for review" --rename "In review"
          tasks status Cancelled --delete --into Stuck`,
    run: cmdStatus,
  },
  board: {
    usage: ['board add NAME'],
    summary: 'admin: add a public board',
    positionals: ['ACTION', 'NAME'],
    options: [],
    details: `The slug (for --board) comes from NAME's Latin letters and digits and never changes;
a slug in use gets -2, -3. A name of a board you see, in any case, is refused (exit 1).
The output's second line is the board's link. --json prints {"slug", "name"}.
Example: tasks board add Design`,
    run: cmdBoard,
  },
  team: {
    usage: ['team show', 'team set --file PATH [--revision N]'],
    summary: "admin: the team page every kit and get_contract carry",
    positionals: ['ACTION'],
    options: ['file', 'revision'],
    details: `The team page says who owns which board and the house rules for agents (bullets
under "## Agent rules" become get_contract rules). It is stored in the tracker; while
nothing is stored, the server's team file is used. show prints where it comes from, then
the text. set replaces it with a UTF-8 markdown file ("-" = stdin; at most 4096 bytes);
the next kit download and the next get_contract carry it, a kit handed out keeps its text.
A key reads and writes the page from its first "## " heading on: a title and intro above
it stay as they are (the website edits them; set's text then starts at "## ").
  --file PATH    with set: the new page
  --revision N   with set: the revision show --json gave; another admin's save since is
                 refused (stale, exit 1). Without it set reads the revision right before
                 writing.
--json prints {"team": {"text", "source", "revision", "max_bytes", "file", ...}}.
Examples: tasks team show
          tasks team set --file team.md`,
    run: cmdTeam,
  },
};

// The command of that name, a member's or an admin's; undefined for any other word.
function findCommand(name) {
  if (typeof name !== 'string') return undefined;
  if (Object.hasOwn(COMMANDS, name)) return COMMANDS[name];
  return Object.hasOwn(ADMIN_COMMANDS, name) ? ADMIN_COMMANDS[name] : undefined;
}

// --------------------------------------------------------------------- help

function mainHelp() {
  const lines = [
    'tasks - command line client for team-tasks',
    '',
    'Usage: tasks COMMAND [ARGS] [OPTIONS]',
    '',
    'Commands:',
  ];
  for (const [name, cmd] of Object.entries(COMMANDS)) {
    const [first, ...rest] = cmd.usage;
    lines.push(`  ${name.padEnd(9)}${cmd.summary}`, `             tasks ${first}`);
    for (const line of rest) lines.push(`                 ${line}`);
  }
  lines.push(
    '',
    'WHO: @username, a user id, me (you), or a case-insensitive start of the name.',
    '--assignee WHO,WHO,... sets the full list of assignees (it replaces the current one).',
    '"none" clears --description, --assignee, --deadline and --label in update.',
    "add, update, done, comment and move print the task's link (URL/?task=ID) on the second line,",
    'reorder (beautify) the board\'s (URL/?board=SLUG).',
    'update --revision N (from show) refuses to overwrite a task changed since you read it: error stale.',
    '"update ID ID ..." makes the same change to each task, "update --batch FILE" a JSON list of changes;',
    'one PATCH and one line per task (ok, stale or error), none stopping the others.',
    'add, comment and attach are safe to retry: each run carries an idempotency key and retries once itself.',
    '"attach ID PATH..." sends files to a task (15 MB each; over 5 MB with --big), "comment ID --file PATH" with',
    'a comment; "show ID" lists them, "download ATTACHMENT_ID" saves one.',
    'DATE: DD.MM.YYYY (30.01.2030) or YYYY-MM-DD (2030-01-30), always with its year.',
    'Deadlines print as DD.MM.YYYY; --json keeps the API form YYYY-MM-DD.',
    'Done tasks are hidden: "list --done" shows only them, "list --all" shows everything.',
    '"add / update --blocked-by ID,ID" sets the tasks to finish first (the whole list; none clears it);',
    '"show" prints "blocked by" and "blocks", "list --blocked" the tasks still waiting. Nothing changes by itself.',
    'list --overdue, --created-since, --updated-since and --closed-since DATE filter as the API does (Kyiv days).',
    '"list --parent ID" is one task\'s checklist: all its subtasks, Done ones too.',
    "list prints each board's own order; reorder (beautify) and move change it, silently.",
    "Subtasks: one level, on the parent's board; add --parent ID creates one,",
    'list --subtasks shows the open ones under their parents, delete takes them along.',
    '"load" shows who carries what this week (Kyiv, Monday to Sunday): due, done, late and earlier',
    'per person and board; --week DATE or --from / --to for another period, --all for every open task.',
    '"find" searches every task (Done ones and the Monday history too) for words, links and file names,',
    'with who wrote them and when; "links ID" lists one task\'s links and file names.',
    '--title-file PATH (add, update), --text-file PATH (comment) and --q-file PATH (find, list)',
    "read a title, a comment's text or the words from a UTF-8 file.",
    '"statuses" lists the statuses in their order; "statuses --add NAME --color HUE" adds one;',
    'any of their names works in --status.',
    'A kit that is out of date says so on stderr; "upgrade" refreshes it, keeping its key.',
    '',
    GLOBAL_HELP,
    '',
    `Config: ${KIT_CONFIG} next to the CLI (the agent kit's, with the url and your token),`,
    `then ${KIT_CONFIG} in the current folder, then ~/${CONFIG_BASENAME}; env and flags win.`,
    'Exit codes: 0 ok, 1 API or network error, 2 usage or config error.',
    'Run "tasks COMMAND --help" for one command.',
  );
  return lines.join('\n');
}

function commandHelp(name) {
  const cmd = findCommand(name);
  const summary = cmd.summary.charAt(0).toUpperCase() + cmd.summary.slice(1);
  const [first, ...rest] = cmd.usage;
  const usage = [`Usage: tasks ${first}`, ...rest.map((line) => `         ${line}`)];
  return [...usage, '', `${summary}.`, cmd.details, '', GLOBAL_HELP].join('\n');
}

function printHelp(name) {
  if (findCommand(name) === undefined) out(mainHelp());
  else out(commandHelp(name));
  return 0;
}

export {
  ADMIN_COMMANDS,
  COMMANDS,
  findCommand,
  GLOBAL_OPTIONS,
  mainHelp,
  OPTIONS,
  printHelp,
};
