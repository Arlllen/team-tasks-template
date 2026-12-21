"""The /new wizard's screens: how people are named, the summary card, one screen per
step with its buttons, and asking a step's question."""

from __future__ import annotations

import sqlite3
from typing import Any

from app.boards import Seen, board_label, seen_sql, sees_board, visible_board_ids
from app.bot.actions import Action, Ctx, SendMessage
from app.bot.i18n import DEFAULT_LANG, t
from app.bot.keyboards import CURRENT_MARK, WIZARD_CALLBACK_PREFIX, inline_keyboard
from app.bot.wizard.dates import show_date
from app.bot.wizard.draft import Draft, _selected, _text, draft_photo, new_draft, save_draft
from app.tasks import TITLE_MAX
from app.users import User, display_names, get_user, list_assignable_users

ANY = "any"  # the callback scope that works at every step of its draft
CHECK = CURRENT_MARK  # marks the chosen board and the selected people
EXCERPT_MAX = 300  # the description on the summary card

# The deadline buttons: callback arg -> (the label's key, days from today).
DEADLINE_PRESETS: dict[str, tuple[str, int]] = {
    "today": ("button.today", 0),
    "tomorrow": ("button.tomorrow", 1),
    "3d": ("button.in_3_days", 3),
    "week": ("button.next_week", 7),
}


def _excerpt(value: str | None, limit: int = EXCERPT_MAX) -> str:
    if not value:
        return "-"
    flat = " ".join(value.split())
    return flat if len(flat) <= limit else flat[: limit - 3].rstrip() + "..."


def _board_name(conn: sqlite3.Connection, slug: str | None) -> str:
    row = conn.execute("SELECT name, private FROM boards WHERE slug = ?", (slug,)).fetchone()
    return board_label(row["name"], row["private"]) if row else (slug or "-")


def _names(conn: sqlite3.Connection, user_ids: list[int], lang: str) -> str:
    """The people of `user_ids`, labelled as on the buttons."""
    labels = display_names(list_assignable_users(conn))
    names: list[str] = []
    for user_id in user_ids:
        if user_id in labels:
            names.append(labels[user_id])
        else:
            user = get_user(conn, user_id)
            names.append(user.name if user else f"#{user_id}")
    return ", ".join(names) or t(lang, "wizard.nobody")


def card_text(conn: sqlite3.Connection, data: dict[str, Any], lang: str = DEFAULT_LANG) -> str:
    """The summary card of the last step (TT-20c: "+ 1 photo" under the description
    when the description step took one)."""
    lines = [
        t(lang, "wizard.card.title"),
        t(lang, "wizard.card.board", value=_board_name(conn, _text(data, "board"))),
        t(lang, "wizard.card.name", value=_text(data, "title") or "-"),
        t(lang, "wizard.card.description", value=_excerpt(_text(data, "description"))),
        t(lang, "wizard.card.assignees", value=_names(conn, _selected(data), lang)),
        t(lang, "wizard.card.deadline", value=show_date(_text(data, "deadline"), lang)),
    ]
    if draft_photo(data) is not None:
        lines.insert(4, t(lang, "wizard.card.photo"))
    return "\n".join(lines)


# --- one screen per step -------------------------------------------------------------

Rows = list[list[tuple[str, str]]]


def _cb(draft: Draft, scope: str, arg: str) -> str:
    return f"{WIZARD_CALLBACK_PREFIX}{draft.draft_id}:{scope}:{arg}"


def _button(ctx: Ctx, key: str, draft: Draft, scope: str, arg: str) -> tuple[str, str]:
    """A wizard button: its label (an i18n key) and its callback data."""
    return (ctx.t(key), _cb(draft, scope, arg))


def _cancel(ctx: Ctx, draft: Draft) -> tuple[str, str]:
    return _button(ctx, "button.cancel", draft, ANY, "cancel")


def wizard_boards(ctx: Ctx) -> Seen:
    """TT-93: the boards the person in the chat sees (the bot is a session, as the site)."""
    return visible_board_ids(ctx.conn, ctx.user, bearer=False)


def _board_screen(ctx: Ctx, draft: Draft) -> tuple[str, Rows]:
    current = _text(draft.data, "board")
    rows: Rows = []
    shown = f"SELECT id, slug, name, private FROM boards WHERE {seen_sql('id', wizard_boards(ctx))}"
    for board in ctx.conn.execute(f"{shown} ORDER BY position, id").fetchall():
        name = board_label(board["name"], board["private"])
        label = f"{CHECK} {name}" if board["slug"] == current else name
        rows.append([(label, _cb(draft, "board", str(board["id"])))])
    rows.append([_cancel(ctx, draft)])
    text = ctx.t("wizard.board.prompt")
    if current:
        text += "\n" + ctx.t("wizard.now_board", value=_board_name(ctx.conn, current))
    return text, rows


def _title_screen(ctx: Ctx, draft: Draft) -> tuple[str, Rows]:
    prompt = ctx.t("wizard.title.prompt")
    title = _text(draft.data, "title")
    if title:
        change = ctx.t("wizard.title.change", keep=ctx.t("button.keep"))
        text = "\n".join([prompt, ctx.t("wizard.now", value=title), change])
        keep = _button(ctx, "button.keep", draft, "title", "keep")
        return text, [[keep, _cancel(ctx, draft)]]
    hint = ctx.t("wizard.title.hint", max=TITLE_MAX)
    return f"{prompt}\n{hint}", [[_cancel(ctx, draft)]]


def _description_screen(ctx: Ctx, draft: Draft) -> tuple[str, Rows]:
    value = _text(draft.data, "description")
    photo = draft_photo(draft.data) is not None  # TT-20c: the step takes one photo too
    hint = "\n".join([ctx.t("wizard.description.hint"), ctx.t("wizard.description.photo_hint")])
    if value or photo:
        change = ctx.t(
            "wizard.description.change", keep=ctx.t("button.keep"), clear=ctx.t("button.clear")
        )
        lines = [ctx.t("wizard.description.prompt"), ctx.t("wizard.now", value=_excerpt(value))]
        if photo:
            lines.append(ctx.t("wizard.card.photo"))
        text = "\n".join([*lines, change, hint])
        keep = _button(ctx, "button.keep", draft, "description", "keep")
        clear = _button(ctx, "button.clear", draft, "description", "clear")
        return text, [[keep, clear], [_cancel(ctx, draft)]]
    skip = _button(ctx, "button.skip", draft, "description", "keep")
    prompt = ctx.t("wizard.description.prompt_skip", skip=ctx.t("button.skip"))
    return f"{prompt}\n{hint}", [[skip, _cancel(ctx, draft)]]


def wizard_people(ctx: Ctx, draft: Draft) -> list[User]:
    """The people the wizard offers (TT-60: pending teammates too); TT-93: on a private
    board its viewers and the admin only."""
    people = list_assignable_users(ctx.conn)
    row = ctx.conn.execute(
        "SELECT id, private FROM boards WHERE slug = ?", (_text(draft.data, "board"),)
    ).fetchone()
    if row is None or not row["private"]:
        return people
    return [person for person in people if sees_board(ctx.conn, person.id, int(row["id"]))]


def _assignees_screen(ctx: Ctx, draft: Draft) -> tuple[str, Rows]:
    people = wizard_people(ctx, draft)
    active = {person.id for person in people}
    selected = [user_id for user_id in _selected(draft.data) if user_id in active]
    lines = [
        ctx.t("wizard.assignees.prompt"),
        ctx.t("wizard.assignees.hint", next=ctx.t("button.next")),
    ]
    if selected:
        names_text = _names(ctx.conn, selected, ctx.lang)
        lines.append(ctx.t("wizard.assignees.selected", names=names_text))
    names = display_names(people)
    buttons: list[tuple[str, str]] = []
    for person in people:
        label = names[person.id]
        if person.id in selected:
            label = f"{CHECK} {label}"
        buttons.append((label, _cb(draft, "assignees", str(person.id))))
    rows: Rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    rows.append(
        [
            _button(ctx, "button.nobody", draft, "assignees", "nobody"),
            _button(ctx, "button.next", draft, "assignees", "next"),
        ]
    )
    rows.append([_cancel(ctx, draft)])
    return "\n".join(lines), rows


def _deadline_screen(ctx: Ctx, draft: Draft) -> tuple[str, Rows]:
    current = _text(draft.data, "deadline")
    lines = [ctx.t("wizard.deadline.prompt")]
    if current:
        lines.append(ctx.t("wizard.now", value=show_date(current, ctx.lang)))
    lines.append(ctx.t("wizard.deadline.hint"))
    presets = [
        _button(ctx, label_key, draft, "deadline", key)
        for key, (label_key, _) in DEADLINE_PRESETS.items()
    ]
    last = [_button(ctx, "button.no_deadline", draft, "deadline", "none"), _cancel(ctx, draft)]
    if current:
        last.insert(0, _button(ctx, "button.keep", draft, "deadline", "keep"))
    return "\n".join(lines), [presets[:2], presets[2:], last]


def _screen(ctx: Ctx, draft: Draft) -> tuple[str, dict[str, Any]]:
    """The text and the buttons of the draft's current step."""
    step = draft.step
    if step == "board":
        text, rows = _board_screen(ctx, draft)
    elif step == "title":
        text, rows = _title_screen(ctx, draft)
    elif step == "description":
        text, rows = _description_screen(ctx, draft)
    elif step == "assignees":
        text, rows = _assignees_screen(ctx, draft)
    elif step == "deadline":
        text, rows = _deadline_screen(ctx, draft)
    elif step == "past":
        text = ctx.t("wizard.past", when=show_date(_text(draft.data, "past"), ctx.lang))
        keep = _button(ctx, "button.keep", draft, "past", "keep")
        change = _button(ctx, "button.change", draft, "past", "change")
        rows = [[keep, change], [_cancel(ctx, draft)]]
    else:
        text = card_text(ctx.conn, draft.data, ctx.lang)
        create = _button(ctx, "button.create", draft, "confirm", "create")
        edit = _button(ctx, "button.edit", draft, "confirm", "edit")
        rows = [[create, edit, _cancel(ctx, draft)]]
    return text, inline_keyboard(rows)


def _prompt(ctx: Ctx, draft: Draft, lead: str | None = None) -> SendMessage:
    text, markup = _screen(ctx, draft)
    return ctx.reply(f"{lead}\n\n{text}" if lead else text, reply_markup=markup)


def _go(ctx: Ctx, draft: Draft, step: str) -> list[Action]:
    """Move the draft to `step`, store it, ask that step's question."""
    draft.step = step
    save_draft(ctx.conn, draft)
    return [_prompt(ctx, draft)]


def _begin(ctx: Ctx, user: User) -> list[Action]:
    return _go(ctx, new_draft(user.id), "board")
