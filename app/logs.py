"""Log hygiene: login-link tokens never reach the logs in clear.

The link is valid for LOGIN_LINK_TTL_MIN (60) minutes and `GET` does not consume
it, so a token in uvicorn's access log would be a usable credential for anyone
reading the logs. TT-102: the Microsoft callback's `code` and `state` are redacted the
same way (`/auth/microsoft/callback?code=<redacted>&state=<redacted>`).
"""

from __future__ import annotations

import logging
import re

_LOGIN_PATH_RE = re.compile(r"(/auth/login/)[^\s/?#\"']+")
_MS_CALLBACK_RE = re.compile(r"/auth/microsoft/callback\?[^\s\"']*")
_MS_SECRET_PARAM_RE = re.compile(r"(\b(?:code|state)=)[^&#]*")


def redact_login_tokens(text: str) -> str:
    text = _LOGIN_PATH_RE.sub(r"\1<redacted>", text)
    return _MS_CALLBACK_RE.sub(
        lambda found: _MS_SECRET_PARAM_RE.sub(r"\1<redacted>", found.group(0)), text
    )


class RedactLoginTokens(logging.Filter):
    """Rewrites `/auth/login/<token>` in a record's message and string args."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_login_tokens(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(
                redact_login_tokens(arg) if isinstance(arg, str) else arg for arg in record.args
            )
        return True


def install_log_redaction() -> None:
    """Attach the filter to uvicorn's access and error loggers (idempotent).

    Called from the app lifespan, i.e. after uvicorn has applied its logging
    config, so the filter is not dropped by that config.
    """
    for name in ("uvicorn.access", "uvicorn.error"):
        logger = logging.getLogger(name)
        if not any(isinstance(f, RedactLoginTokens) for f in logger.filters):
            logger.addFilter(RedactLoginTokens())
