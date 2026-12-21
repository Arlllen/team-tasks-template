"""Commands and messages: one Telegram update in, a list of actions out.

`handle_update()` is synchronous and only touches the database; it returns
what to send (`SendMessage`, `SendDocument`, `AnswerCallback`, `EditMessage`,
`SetChatCommands`) and which task events to notify about (`DispatchEvents`,
after a task was created from the bot). `process_update()` runs it in a worker
thread with its own connection and then performs the actions through a
`BotApi`, one by one, so one failed send (a user who blocked the bot) never
stops the others. The webhook and `scripts/bot_poll.py` both call
`process_update()`.

The `/new` wizard lives in app/bot/wizard/; this package routes its
command, its buttons (`new:...`) and, while a draft is open, plain text to it.

Language (TT-24): every reply is in the language of the person writing
(app/bot/language.py), every text comes from app/bot/i18n/. `/start` of a
stranger or a pending person begins with the language question (three
buttons, `lang:<purpose>:<code>`); the gatekeeper goes on after the tap, in
the chosen language. An existing user without a choice sees the question on
their next `/start`, once. `/language` asks again at any time; every choice
also sets the chat's own "/" menu in that language.

Photos (TT-14): after any private message from an active user, the person's
Telegram profile photo is fetched when due (at most once a day; a
`FetchAvatar` action, performed last, app/bot/avatars.py).

Only private chats are served: a login link must never land in a group.

The package, one module per command group (TT-49): `dispatch.py` (the update
router, the inline buttons, the command tables and the "/" menu),
`start_login.py` (/start, /login, the phone gate, the language question),
`tasks.py` (/tasks), `new.py` (/new, /cancel, the wizard's buttons),
`agents.py` (/agents, /token), `notify.py` (/notify_settings), `name.py`
(/name, TT-52), `admin.py` (/approve, /allow, /admins), `attach.py` (/attach,
a photo or a document sent to the bot, the speed bump, the save: TT-20c),
`help.py` (the help line, /whoami) and
`common.py` (the private chat, the active-user gate, the login offer). This
module re-exports what the webhook, the scripts and the tests import.
"""

from __future__ import annotations

from app.bot.actions import Action, DispatchEvents, SendMessage
from app.bot.handlers.admin import cmd_admins, cmd_allow, cmd_approve, require_admin
from app.bot.handlers.agents import TOKEN_LABEL_DEFAULT, TOKEN_LABEL_MAX, cmd_agents, cmd_token
from app.bot.handlers.common import login_offer, require_active
from app.bot.handlers.dispatch import (
    ADMIN_COMMANDS,
    BOT_COMMANDS,
    COMMANDS,
    Handler,
    handle_callback,
    handle_message,
    handle_update,
    make_ctx,
    parse_command,
    perform,
    photo_if_due,
    process_update,
    unblock_sender,
)
from app.bot.handlers.help import cmd_whoami, help_line
from app.bot.handlers.name import cmd_name
from app.bot.handlers.new import cmd_cancel, cmd_new
from app.bot.handlers.notify import cmd_notify_settings, notify_text
from app.bot.handlers.start_login import (
    ask_language,
    cmd_language,
    cmd_login,
    cmd_start,
    on_contact,
    start_reply,
)
from app.bot.handlers.tasks import (
    ASKED_LIMIT,
    BUTTON_TITLE_MAX,
    PARENT_MAX_IN_LIST,
    TASKS_LIMIT,
    TITLE_MAX_IN_LIST,
    cmd_tasks,
)

__all__ = [
    "ADMIN_COMMANDS",
    "ASKED_LIMIT",
    "Action",
    "BOT_COMMANDS",
    "BUTTON_TITLE_MAX",
    "COMMANDS",
    "DispatchEvents",
    "Handler",
    "PARENT_MAX_IN_LIST",
    "SendMessage",
    "TASKS_LIMIT",
    "TITLE_MAX_IN_LIST",
    "TOKEN_LABEL_DEFAULT",
    "TOKEN_LABEL_MAX",
    "ask_language",
    "cmd_admins",
    "cmd_agents",
    "cmd_allow",
    "cmd_approve",
    "cmd_cancel",
    "cmd_language",
    "cmd_login",
    "cmd_name",
    "cmd_new",
    "cmd_notify_settings",
    "cmd_start",
    "cmd_tasks",
    "cmd_token",
    "cmd_whoami",
    "handle_callback",
    "handle_message",
    "handle_update",
    "help_line",
    "login_offer",
    "make_ctx",
    "notify_text",
    "on_contact",
    "parse_command",
    "perform",
    "photo_if_due",
    "process_update",
    "require_active",
    "require_admin",
    "start_reply",
    "unblock_sender",
]
