"""A thin async client for the Telegram Bot API (plain httpx, no framework).

Every call is a POST to `https://api.telegram.org/bot<TOKEN>/<method>`. A 5xx
answer (or a connection that never reached Telegram) is retried once; a 4xx
never is. Failures raise `TelegramError` carrying Telegram's own description;
the token is never logged: it is part of every URL, so httpx's request log
line is filtered and our own messages never include a URL.

`download_file()` (TT-14, profile photos) is the one GET: the file itself from
`https://api.telegram.org/file/bot<TOKEN>/<file_path>`. The same rules hold:
no URL and no file path in an error, one attempt (the caller tries again
tomorrow), and a size cap so a surprise cannot fill the volume.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Protocol

import httpx

log = logging.getLogger(__name__)

API_BASE = "https://api.telegram.org"
DEFAULT_TIMEOUT = 15.0

_TOKEN_RE = re.compile(r"bot\d+:[A-Za-z0-9_-]+")
# TT-20c: a download URL (`/file/bot<TOKEN>/<file_path>`) loses its file path too: the
# file of a task is the team's, and the path names it for an hour.
_FILE_URL_RE = re.compile(r"/file/bot\d+:[A-Za-z0-9_-]+/[^\s\"'<>]+")
# A `getFile` path as Telegram gives it ("photos/file_12.jpg"): plain segments only,
# so nothing in it can steer the download URL elsewhere.
_FILE_PATH_RE = re.compile(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_.-]+)*")


def redact_bot_token(text: str) -> str:
    text = _FILE_URL_RE.sub("/file/bot<redacted>/<redacted>", text)
    return _TOKEN_RE.sub("bot<redacted>", text)


class RedactBotToken(logging.Filter):
    """Rewrites `bot<id>:<secret>` in a record (httpx logs every request URL at INFO),
    and a file download's path after it (TT-20c)."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = redact_bot_token(message)
        if redacted != message:
            record.msg = redacted
            record.args = None
        return True


def install_token_redaction() -> None:
    """Attach the filter to the httpx logger (idempotent)."""
    logger = logging.getLogger("httpx")
    if not any(isinstance(f, RedactBotToken) for f in logger.filters):
        logger.addFilter(RedactBotToken())


class TelegramError(Exception):
    """A Bot API call failed. `status` is None for network errors.

    `maybe_sent` (TT-42 review): the request may have reached Telegram and been
    carried out, only its answer was lost (a read timeout, a dropped
    connection after the request was written). A message sent that way is
    never sent again (docs/OPERATIONS.md, Notification outbox).
    """

    def __init__(
        self, method: str, status: int | None, description: str, *, maybe_sent: bool = False
    ) -> None:
        super().__init__(f"Telegram {method} failed ({status or 'network'}): {description}")
        self.method = method
        self.status = status
        self.description = description
        self.maybe_sent = maybe_sent

    @property
    def too_large(self) -> bool:
        """TT-20c: the file is over what the caller takes: `download_file` stopped past
        its cap (the only error it raises with a 200), or `getFile` refused a file over
        Telegram's own 20 MB ("file is too big")."""
        if self.method == "downloadFile":
            return self.status == 200
        return self.method == "getFile" and self.status == 400 and "too big" in self.description


class BotApi(Protocol):
    """The calls the bot makes; `BotClient` does them over HTTP, tests fake them."""

    async def send_message(
        self,
        chat_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
        disable_preview: bool = True,
        parse_mode: str | None = None,
    ) -> dict[str, Any]: ...

    async def send_document(
        self, chat_id: int, filename: str, content: bytes, caption: str | None = None
    ) -> dict[str, Any]: ...

    async def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> Any: ...

    async def answer_callback_query(
        self, callback_query_id: str, text: str | None = None
    ) -> bool: ...

    async def set_webhook(self, url: str, secret: str) -> bool: ...

    async def delete_webhook(self) -> bool: ...

    async def get_webhook_info(self) -> dict[str, Any]: ...

    async def get_me(self) -> dict[str, Any]: ...

    async def set_my_commands(
        self,
        commands: list[dict[str, str]],
        scope: dict[str, Any] | None = None,
        language_code: str | None = None,
    ) -> bool: ...

    async def get_updates(self, offset: int | None, timeout: int) -> list[dict[str, Any]]: ...

    async def get_user_profile_photos(self, user_id: int, limit: int = 1) -> dict[str, Any]: ...

    async def get_file(self, file_id: str) -> dict[str, Any]: ...

    async def download_file(self, file_path: str, max_bytes: int) -> bytes: ...


# Update types the bot handles; everything else Telegram is told not to send.
ALLOWED_UPDATES: list[str] = ["message", "callback_query"]


class BotClient:
    """`BotApi` over HTTP. A fresh `httpx.AsyncClient` per call keeps it usable
    from any event loop (the notifier runs its own loop in a worker thread)."""

    def __init__(
        self,
        token: str,
        *,
        base_url: str = API_BASE,
        timeout: float = DEFAULT_TIMEOUT,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not token:
            raise ValueError("a bot token is required")
        self._token = token
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._transport = transport
        install_token_redaction()

    async def _call(
        self,
        method: str,
        payload: dict[str, Any] | None = None,
        *,
        files: dict[str, tuple[str, bytes, str]] | None = None,
        timeout: float | None = None,
    ) -> Any:
        url = f"{self._base_url}/bot{self._token}/{method}"
        for attempt in (1, 2):
            try:
                async with httpx.AsyncClient(
                    transport=self._transport, timeout=timeout or self._timeout
                ) as http:
                    if files is not None:
                        form = {k: str(v) for k, v in (payload or {}).items() if v is not None}
                        response = await http.post(url, data=form, files=files)
                    else:
                        response = await http.post(url, json=payload or {})
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                # Never reached Telegram: safe to try once more.
                if attempt == 1:
                    log.warning("Telegram %s: %s, retrying once", method, type(exc).__name__)
                    continue
                raise TelegramError(method, None, type(exc).__name__) from None
            except httpx.HTTPError as exc:
                # A read/write timeout may mean Telegram got it: do not send twice.
                raise TelegramError(method, None, type(exc).__name__, maybe_sent=True) from None
            if response.status_code >= 500 and attempt == 1:
                log.warning("Telegram %s answered %d, retrying once", method, response.status_code)
                continue
            try:
                body = response.json()
            except ValueError:
                body = {}
            if not isinstance(body, dict):
                body = {}
            if response.status_code == 200 and body.get("ok") is True:
                return body.get("result")
            description = str(body.get("description") or f"HTTP {response.status_code}")
            log.error("Telegram %s failed (%d): %s", method, response.status_code, description)
            raise TelegramError(method, response.status_code, description)
        raise AssertionError("unreachable")  # pragma: no cover

    async def send_message(
        self,
        chat_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
        disable_preview: bool = True,
        parse_mode: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text}
        if disable_preview:
            payload["link_preview_options"] = {"is_disabled": True}
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        if parse_mode is not None:
            payload["parse_mode"] = parse_mode
        result: dict[str, Any] = await self._call("sendMessage", payload)
        return result

    async def send_document(
        self, chat_id: int, filename: str, content: bytes, caption: str | None = None
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"chat_id": chat_id, "caption": caption}
        files = {"document": (filename, content, "application/zip")}
        result: dict[str, Any] = await self._call(
            "sendDocument", payload, files=files, timeout=60.0
        )
        return result

    async def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> Any:
        payload: dict[str, Any] = {"chat_id": chat_id, "message_id": message_id, "text": text}
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        return await self._call("editMessageText", payload)

    async def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> bool:
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text
        return bool(await self._call("answerCallbackQuery", payload))

    async def set_webhook(self, url: str, secret: str) -> bool:
        payload = {"url": url, "secret_token": secret, "allowed_updates": ALLOWED_UPDATES}
        return bool(await self._call("setWebhook", payload))

    async def delete_webhook(self) -> bool:
        return bool(await self._call("deleteWebhook", {"drop_pending_updates": False}))

    async def get_webhook_info(self) -> dict[str, Any]:
        result: dict[str, Any] = await self._call("getWebhookInfo")
        return result

    async def get_me(self) -> dict[str, Any]:
        result: dict[str, Any] = await self._call("getMe")
        return result

    async def set_my_commands(
        self,
        commands: list[dict[str, str]],
        scope: dict[str, Any] | None = None,
        language_code: str | None = None,
    ) -> bool:
        """The "/" menu: the default one, or one per `language_code` (the language of
        the person's Telegram app), or one chat's (`scope` `{"type": "chat", ...}`)."""
        payload: dict[str, Any] = {"commands": commands}
        if scope is not None:
            payload["scope"] = scope
        if language_code is not None:
            payload["language_code"] = language_code
        return bool(await self._call("setMyCommands", payload))

    async def get_updates(self, offset: int | None, timeout: int) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {"timeout": timeout, "allowed_updates": ALLOWED_UPDATES}
        if offset is not None:
            payload["offset"] = offset
        result: list[dict[str, Any]] = await self._call(
            "getUpdates", payload, timeout=timeout + 10.0
        )
        return result

    async def get_user_profile_photos(self, user_id: int, limit: int = 1) -> dict[str, Any]:
        """`UserProfilePhotos`: `{total_count, photos: [[PhotoSize, ...], ...]}`, newest
        first; what a person's privacy settings let bots see."""
        result = await self._call("getUserProfilePhotos", {"user_id": user_id, "limit": limit})
        return result if isinstance(result, dict) else {}

    async def get_file(self, file_id: str) -> dict[str, Any]:
        """`File`: `{file_id, file_unique_id, file_size?, file_path?}`; the path is valid
        for an hour."""
        result = await self._call("getFile", {"file_id": file_id})
        return result if isinstance(result, dict) else {}

    async def download_file(self, file_path: str, max_bytes: int) -> bytes:
        """The bytes of a `getFile` result; `TelegramError` for anything but a 200 of at
        most `max_bytes`. The URL carries the token: it never reaches a log or an error
        (httpx's own request line is filtered like every call's)."""
        if not _FILE_PATH_RE.fullmatch(file_path) or ".." in file_path.split("/"):
            raise TelegramError("downloadFile", None, "unexpected file path")
        url = f"{self._base_url}/file/bot{self._token}/{file_path}"
        too_large = f"file larger than {max_bytes} bytes"
        try:
            async with (
                httpx.AsyncClient(transport=self._transport, timeout=self._timeout) as http,
                http.stream("GET", url) as response,
            ):
                if response.status_code != 200:
                    status = response.status_code
                    raise TelegramError("downloadFile", status, f"HTTP {status}")
                declared = response.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > max_bytes:
                    raise TelegramError("downloadFile", 200, too_large)
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content) > max_bytes:
                        raise TelegramError("downloadFile", 200, too_large)
                return bytes(content)
        except httpx.HTTPError as exc:
            # Some httpx errors quote the URL: only the type goes on.
            raise TelegramError("downloadFile", None, type(exc).__name__) from None
