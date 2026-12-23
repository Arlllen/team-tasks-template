"""The English texts, the reference dictionary (the keys the code asks for)."""

from __future__ import annotations

from typing import Final

from app.bot.i18n.glyphs import PIG

EN: Final[dict[str, str]] = {
    # --- the language question and /language ---
    "language.question": "Choose your language",
    "language.done": "Got it: English from now on. /language changes it.",
    # --- the "/" menu ---
    "menu.agents": "Connect an AI assistant",
    "menu.language": "Change the language",
    "menu.login": "Get a sign-in link",
    "menu.name": "Change your name",
    "menu.new": "Create a task",
    "menu.notify_settings": "Set up notifications",
    "menu.tasks": "Tasks assigned to me",
    "menu.token": "Get a key for the assistant",
    # --- /start and the gatekeeper ---
    "start.greeting": (
        "Hi! This is {app}, {team} task tracker. There are "
        'no passwords here: I recognise you by Telegram.\nPress "Share my phone number" at the '
        "bottom of the chat. I will check your number against the team list. If you are on "
        "it, you are in at once; if not, I will ask the tracker's admin and message you here."
    ),
    "start.in": (
        'Hi {name}! You are on the team. Press the button below, then "Sign in" in the '
        "browser. No password needed. This browser will remember you for {days} days.\nThe "
        "button works for {minutes} minutes. For a new link, send /login here. /tasks lists "
        "your tasks, /new creates one."
    ),
    "start.admin": " You are an admin: /approve, /allow and /admins work for you.",
    # TT-60: the greeting's line for a person with open tasks (assigned before /start too)
    "start.open_tasks": "Open tasks waiting for you: {count}. /tasks lists them.",
    "access.pending": (
        "The tracker's admin ({admins}) has not let you in yet. You need not do anything: I "
        "will message you here as soon as it happens."
    ),
    "access.disabled": "Your access is disabled. Ask an admin if this is a mistake.",
    "access.unknown": "Send /start first: I need to know who you are before I let you in.",
    "access.not_admin": "This command is for admins.",
    "access.not_active": "Your access is not active.",
    "access.approved": (
        "You now have access to {app}. Press the button below and I will send"
        " your sign-in link. No password or email needed: Telegram is the sign-in."
    ),
    "contact.not_own": "Please share your own contact: use the button below.",
    "contact.bad_phone": (
        "I could not read that phone number. Ask the tracker's admin to add you by hand."
    ),
    "contact.conflict": (
        "This phone number belongs to another account here. Write to the tracker's "
        "admin - they will sort it out."
    ),
    "contact.in": (
        "You are on the team, {name}. Your sign-in link is in the next message. No "
        "password needed: Telegram is the sign-in."
    ),
    "contact.thanks": (
        "Thanks, {name}. Your number is not on the team list yet, so I have asked the "
        "tracker's admin ({admins}). You need not do anything. Once you have access, I will "
        'send you a "Get my sign-in link" button here.'
    ),
    "admin.request": "{who} asked for access; /approve {phone}",
    "admin.request_ms": "{who} asked for access with Microsoft; /approve {email}",
    # --- buttons outside the wizard ---
    "button.get_link": "Get my sign-in link",
    "button.share_phone": "Share my phone number",
    "button.open_tasks": "Open tasks in browser",
    "button.open_task": "Open task",
    "button.open_task_n": "Open {id}: {title}",
    # --- /login, /token ---
    "login.hint": (
        "This link is your sign-in, no password. Open it and press {button}; the browser "
        "remembers you for {days} days.\nIt works for {minutes} minutes on every device. On "
        "the computer, open the same link from this chat. Do not forward it to others."
    ),
    "login.sign_in": "Sign in: {url}",
    # --- the sign-in pages (app/pages.py); informal like the bot (owner, 2026-09-24) ---
    "page.continue": "Sign in",
    "page.sign_in.title": "Sign in",
    "page.sign_in.text": (
        "Press {button} and this browser will remember you for {days} days. No password needed."
    ),
    "page.expired.title": "Link no longer works",
    "page.expired.text": (
        "Sign-in links are short-lived, and this one has run out - nothing is broken."
    ),
    "page.expired.press": (
        "Press the button below. If no new link arrives, send /login to the bot."
    ),
    "page.expired.button": "Get a new link in Telegram",
    "page.no_bot": "The team's Telegram bot is not connected yet: ask your admin.",
    "page.not_approved.title": "Not approved yet",
    "page.not_approved.text": (
        "The tracker's admin has not opened your access yet. You need not do anything now. "
        'When the bot messages you in Telegram, press "Get my sign-in link".'
    ),
    "page.not_approved.button": "Open the bot",
    "page.ms.back": "Back to sign-in",
    "page.ms.failed.title": "Sign-in did not finish",
    "page.ms.failed.text": (
        "The Microsoft sign-in was interrupted or took too long. Start it again from the "
        "sign-in page."
    ),
    "page.ms.domain.title": "Not a company account",
    "page.ms.domain.text": (
        "This account's domain is not the company's. Sign in with your work Microsoft account."
    ),
    "page.ms.taken.title": "Another Microsoft account is connected",
    "page.ms.taken.text": (
        "Your profile already has a different Microsoft account. Sign in with that one, or "
        "ask the admin to change it."
    ),
    "page.ms.waiting.text": (
        "The tracker's admin has not opened your access yet. You need not do anything now: "
        "once they do, sign in with Microsoft again."
    ),
    "token.text": (
        "Your key for the AI assistant and the command line (an API token). To sign in to "
        "the site, send /login, not this key. It is shown only this once: store it now. "
        "Anyone who has it acts as you.\n"
        "\n"
        "<code>{token}</code>\n"
        "\n"
        "The two lines for the CLI, ready to paste:\n"
        "<pre>TASKS_URL={url}\n"
        "TASKS_TOKEN={token}</pre>\n"
        "Label: {label}. Lost it? Send /token again for a new one."
    ),
    # --- /tasks ---
    "tasks.empty": "No open tasks on you right now. Enjoy the quiet.",
    "tasks.header_one": "Your open tasks on {board} ({total}):",
    "tasks.header": "Your open tasks ({total}):",
    "tasks.more": "...and {count} more on the site: {url}/",
    # TT-39: who asked (a line of someone else's task), the reader's own orders, the Open button
    "tasks.from": "from {name}",
    "tasks.asked_header": "You asked ({total}):",
    "tasks.asked_more": "...and {count} more: {url}",
    "tasks.nobody": "Unassigned",
    # --- /whoami ---
    "whoami.id": "Telegram id: {id}",
    "whoami.unknown": "Not registered yet: send /start.",
    "whoami.name": "Name: {name}",
    "whoami.state": "Access: {state}",
    "whoami.role": "Role: {role}",
    "whoami.notify": "Notifications: {mode}",
    "whoami.lang": "Language: {lang}",
    "whoami.outlets": "Where: {outlets}",  # TT-67: only with Teams connected
    "state.pending": "waiting for approval",
    "state.active": "open",
    "state.disabled": "disabled",
    "role.admin": "admin",
    "role.member": "member",
    "lang.en": "English",
    "lang.uk": "Ukrainian",
    "lang.ru": PIG,  # never named (owner, 2026-09-24)
    # --- /agents ---
    # TT-41: the key is inside, nothing to set up (owner: "Claude, they told me to
    # give you this, it should work").
    "agents.caption": (
        "Your agent kit, with your key to the tracker and the MCP inside.\n"
        "1. Unzip it anywhere.\n"
        "2. Give the folder to your Claude agent and say: use this kit. "
        "Nothing to set up.\n"
        "Keep it private: anyone who has it acts as you. If it leaks, tell the admin."
    ),
    "agents.missing": "The agent kit is missing on this server. Please tell an admin.",
    # --- /notify_settings ---
    "notify.label.mine": "Mine and created by me",
    "notify.label.all": "All tasks",
    "notify.label.off": "Off",
    # TT-28 (UX round 1, F20: "a 5-line essay before the buttons"): the current
    # mode and the three modes, four lines; the "My tasks" sentence lives in /help.
    "notify.text": (
        "Notifications: {current}.\n"
        "{mine} - tasks where you are among the assignees, and tasks you created.\n"
        "{all} - every new task, assignment, status change and comment on every board.\n"
        "{off} - the bot sends nothing."
    ),
    "notify.usage": (
        "Pick a mode with a button or a command: /notify_settings mine, "
        "/notify_settings all or /notify_settings off."
    ),
    "notify.answer": "Notifications: {label}",
    # TT-67: where the notifications go (the second group of /notify_settings, only
    # for someone whose Teams is connected), the same words as the site's gear
    "notify.outlet.telegram": "Telegram",
    "notify.outlet.teams": "Teams",
    "notify.outlet.both": "Telegram and Teams",
    "notify.where": "Where they go: {current}.",
    "notify.where_answer": "Notifications go to: {label}",
    "notify.where_gone": "Teams is not connected: your notifications go to Telegram.",
    # --- /name (TT-52): the name the team sees, the website's rule (app/users.py) ---
    "name.current": (
        "Your name in the tracker: {name}.\n"
        "To change it, send /name and the new name: 2 to 40 characters on one line, "
        "with at least one letter."
    ),
    "name.done": "Done: the team sees you as {name} now.",
    "name.bad": "A name is 2 to 40 characters on one line, with at least one letter.",
    # --- help ---
    "help.public": (
        "Commands: /agents /attach /language /login /name /new /notify_settings /tasks /token\n"
        "I understand commands only. Send /login for a sign-in link, no password. /tasks "
        "lists your tasks, /new creates one. The other commands, each described, are in the "
        '"/" menu.\n'
        '"My tasks" in the bot and on the site are the tasks assigned to you; notifications '
        'in the "Mine and created by me" mode also cover tasks you created.'
    ),
    "help.admin": " | admins: /approve /allow /admins",
    # --- admin commands ---
    "approve.usage": (
        "Usage: /approve +380501234567, /approve @username, /approve <telegram id> or "
        "/approve name@company.com (a Microsoft sign-in)"
    ),
    "allow.usage": "Usage: /allow +380501234567 or /allow @username",
    "approve.added": (
        "Added {entry} to the allowlist. They haven't written to me yet; I'll let them "
        "in when they do."
    ),
    "approve.no_user": "No user with Telegram id {id} has written to me yet.",
    "approve.already": "{name} is already in.",
    "approve.done": "{name} is in now; I told them.",
    "approve.done_ms": "{name} is in now; they sign in with Microsoft.",
    "approve.no_email": "Nobody has signed in with Microsoft as {email} yet.",
    "allow.added": "Added {entry} to the allowlist.",
    "allow.already": "{entry} is already on the allowlist.",
    "allow.waiting": (
        " {name} is still waiting for approval. Send /approve {entry} to grant access now. "
        "I'll let them know."
    ),
    "admins.header": "Admins:",
    "admins.env_id": "- tg {id} (ADMIN_TELEGRAM_IDS; has not written to me yet)",
    "admins.env_name": "- @{name} (ADMIN_USERNAMES; has not written to me yet)",
    # --- the /new wizard ---
    "wizard.board.prompt": "Which board?",
    "wizard.now_board": "Now: {value}.",
    "wizard.now": "Now: {value}",
    "wizard.title.prompt": "Title?",
    "wizard.title.hint": "Send it as a message, up to {max} characters.",
    "wizard.title.change": "Send a new name or tap {keep}.",
    "wizard.description.prompt": "Description?",
    "wizard.description.prompt_skip": "Description? (or {skip})",
    "wizard.description.hint": "Several lines are fine.",
    "wizard.description.change": "Send a new one, {keep} it or {clear} it.",
    "wizard.assignees.prompt": "Who is on it?",
    "wizard.assignees.hint": "Tap people to select them, then {next}.",
    "wizard.assignees.selected": "Selected: {names}",
    "wizard.deadline.prompt": "Deadline?",
    "wizard.deadline.hint": (
        "Tap a button or type a date with its year: DD.MM.YYYY, YYYY-MM-DD or a weekday (Friday)."
    ),
    "wizard.card.title": "New task, check it:",
    "wizard.card.board": "Board: {value}",
    "wizard.card.name": "Title: {value}",
    "wizard.card.description": "Description: {value}",
    "wizard.card.assignees": "Assignees: {value}",
    "wizard.card.deadline": "Deadline: {value}",
    "wizard.nobody": "nobody",
    "wizard.no_date": "none",
    "wizard.resume": "You have an unfinished task draft{what}. Continue it or start over?",
    "wizard.cancelled": "Cancelled. Nothing was created.",
    "wizard.nothing_to_cancel": "There is no task draft to cancel.",
    "wizard.expired": (
        "Your task draft sat untouched for 24 hours, so I dropped it. /new starts again."
    ),
    "wizard.draft_over": "This draft is over. /new starts a new one.",
    "wizard.stale": "That button belongs to an earlier step.",
    "wizard.use_buttons": "Please tap one of the buttons.",
    "wizard.text_only": "Please send the answer as text.",
    "wizard.empty_title": "The task name cannot be empty. Send it as text.",
    "wizard.too_long": (
        "That name is {length} characters long; the limit is {limit}. Send a shorter one."
    ),
    "wizard.bad_date": (
        "I could not read that date. Type it with its year as DD.MM.YYYY (30.09.2026) or "
        "YYYY-MM-DD (2026-09-30), or a weekday (Friday), or tap a button."
    ),
    "wizard.past": "That date has passed: {when}. Keep it?",
    "wizard.no_board": "That board is gone. Pick another one.",
    "wizard.not_active_person": "That person is not active any more.",
    "wizard.create_failed": (
        "Could not create the task: {why}. Tap {edit} to change it, or {cancel}."
    ),
    "wizard.create_error": "Could not create the task right now. Tap {create} again.",
    "wizard.created": "Created #{id} {title}",
    "wizard.reason.unknown_assignee": "one of the chosen people is not active any more",
    "wizard.reason.bad_board": "that board does not exist any more",
    "wizard.reason.title_required": "the task has no name",
    "wizard.reason.title_too_long": "the name is longer than {max} characters",
    "wizard.reason.other": "the server refused it ({code})",
    # "Continue" (button.next), never "Done": Done is a task status (owner, 2026-09-23).
    "button.cancel": "Cancel",
    "button.keep": "Keep",
    "button.clear": "Clear",
    "button.skip": "Skip",
    "button.nobody": "Nobody",
    "button.next": "Continue",
    "button.continue": "Continue",
    "button.start_over": "Start over",
    "button.today": "Today",
    "button.tomorrow": "Tomorrow",
    "button.in_3_days": "In 3 days",
    "button.next_week": "Next week",
    "button.no_deadline": "No date",
    "button.change": "Change",
    "button.create": "Create",
    "button.edit": "Edit",
    "weekday.0": "Mon",
    "weekday.1": "Tue",
    "weekday.2": "Wed",
    "weekday.3": "Thu",
    "weekday.4": "Fri",
    "weekday.5": "Sat",
    "weekday.6": "Sun",
    # --- statuses: stored English, shown translated (as the dashboard) ---
    "status.Not Started": "Not Started",
    "status.Working on it": "Working on it",
    "status.Stuck": "Stuck",
    "status.Done": "Closed",
    "status.Repeating": "Repeating",
    # The team's own status "Готово" (work finished, not yet closed) reads "Done" in English.
    "status.Готово": "Done",
    # --- notifications (app/events.py) ---
    # TT-28 (F20): the assignment names who assigned ("does not say who assigned it").
    "notification.assigned_to_you": "Assigned to you: {ref}{by}",
    # TT-71: an assignee change, a create with its people and a deadline move tell it
    # with the site's history sentence (app/static/i18n/en.js `event.*`), the task
    # named in it; the names are the ones the board shows.
    "notification.created_for": "{actor} created the task {ref} for {names}",
    "notification.created_self": "{actor} created the task {ref} and took it",
    "notification.created_self_and": "{actor} created the task {ref}, took it and added {names}",
    "notification.added": "{actor} added {names} to the task {ref}",
    "notification.joined": "{actor} joined the task {ref}",
    "notification.removed": "{actor} removed {names} from the task {ref}",
    "notification.left": "{actor} stepped off the task {ref}",
    "notification.hand_over": "{actor} stepped off and handed the task {ref} to {names}",
    "notification.take_over": "{actor} took the task {ref} over from {names}",
    "notification.reassigned": "{actor} handed the task {ref} from {removed} to {added}",
    "notification.deadline": "{actor} changed the deadline of {ref} to {date}",
    "notification.deadline_cleared": "{actor} removed the deadline of {ref}",
    "notification.and": "and",
    "notification.status": "Status of {ref}: {old} -> {new}{by}",
    "notification.comment": "New comment on {ref}{who}: {body}",
    "notification.created": "New task {ref}{by}",
    "notification.updated": "Updated: {ref}",
    # TT-35: `@username` in a comment or a description (the line quoted).
    "notification.mentioned": "{name} mentioned you in {ref}: {line}",
    "notification.by": " (by {name})",
    "notification.from": " from {name}",
    # TT-20a: files sent to a task (at most three names, then "+N"); a comment with files
    # ends with how many ("(+2 files)").
    "notification.file_added": "New file on {ref}{who}: {names}",
    "notification.files_added": "New files on {ref}{who}: {names}",
    "notification.comment_files": " (+{files})",
    "notification.files_one": "{n} file",
    "notification.files_few": "{n} files",
    "notification.files_many": "{n} files",
    # TT-79: the head of one person's list of one actor's burst (app/events.py
    # `list_header`): the name as the board shows it, how many tasks, " (1/3)" on a long
    # list's parts; each task's lines follow.
    "notification.digest_one": "{name} changed {n} task{part}:",
    "notification.digest_few": "{name} changed {n} tasks{part}:",
    "notification.digest_many": "{name} changed {n} tasks{part}:",
    # --- TT-20c: files sent to the bot (/attach, a photo or a document as a reply) ---
    "menu.attach": "Attach a file to a task",
    "attach.usage": "Send /attach and the task's number: /attach 12.",
    "attach.prompt": "Send the photo or the file for {ref} as a reply to this message.",
    "attach.placeholder": "A photo or a file for #{id}",
    "attach.not_found": "There is no task #{id}: it was deleted or never existed.",
    "attach.no_target": (
        "Which task is it for? Send it as a reply to the task's notification, "
        "or send /attach 12 first."
    ),
    "attach.added": "Added to {ref}",
    "attach.already": "Already attached to {ref}",
    "attach.too_large": (
        "This file is over 15 MB. I cannot take it. Compress it or attach a link to it instead."
    ),
    "attach.bump": "Our server is weak: sure you want to send a file over 5 MB?",
    "attach.bump_button": "Attach anyway, {size} MB",
    "attach.bad_type": (
        "This type of file is not taken. Pictures (png, jpeg, gif, webp), pdf, zip, "
        "docx, xlsx, pptx, mp4, mov, heic, html, txt, csv and md go in."
    ),
    "attach.task_gone": "Task #{id} is gone: nothing is saved.",
    "attach.space_full": "The team's file space is full: nothing is saved. Tell an admin.",
    "attach.lost": (
        "That file is no longer here (10 minutes have passed, or the bot restarted). Send it again."
    ),
    "attach.failed": "The file did not save. Send it again as a reply to this message.",
    "wizard.card.photo": "+ 1 photo",
    "wizard.description.photo_hint": "Or send one photo: its caption becomes the description.",
    "wizard.photo_only": (
        "This step takes text or one photo. A file goes onto the task once it exists: "
        "send it as a reply to the task's message."
    ),
    "wizard.photo_failed": (
        "Task #{id} is created, but the photo did not save. "
        "Send it again as a reply to this message."
    ),
}
