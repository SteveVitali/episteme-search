"""Log redaction (spec Part 08 §8.4 "Log redaction"; REQ-C6-15; invariants I-8, I-9).

Before any log line or error report is written, ``redact`` rewrites its text:

- ``/auth/github/callback`` is logged without its query (the OAuth ``code`` and ``state``);
- the values of ``api_key``, ``apikey``, ``access_token``, ``token``, ``key``, ``code`` and ``state`` in a query are
  replaced by ``[redacted]``;
- ``Authorization`` and ``Cookie`` (and ``Set-Cookie``, ``Proxy-Authorization``) values are never logged: whatever
  follows the name, as a header line, a mapping entry or an ASGI header pair, is replaced;
- any match of the scanner regex (§8.3) is replaced by its display prefix, in URLs, headers and messages.

``RedactionFilter`` applies it to a record's message (its arguments merged in), its exception text and its stack text,
and is installed on every **handler** of the processes that log requests (``install_redaction``): a handler's filter
sees the records of every logger that propagates to it, which a logger's filter does not. ``configure_logging`` is the
API's and the worker's process setup; ``python -m es.api`` puts the same filter on uvicorn's own handlers, whose error
log carries the traceback of an unhandled exception (``es.api.__main__``). The proxy's logs carry no URI, query or
header at all (Part 09 §9.5; M4c.4a).
"""

from __future__ import annotations

import logging
import re
import sys
from typing import IO

from es.shell.keys import DISPLAY_PREFIX_LENGTH

__all__ = ["REDACTED", "RedactionFilter", "configure_logging", "install_redaction", "redact"]

REDACTED = "[redacted]"

_CALLBACK_QUERY = re.compile(r"(/auth/github/callback)\?[^\s\"'<>]*")
_NAMES = r"api_key|apikey|access_token|token|key|code|state"
# A credential parameter anywhere a query can be printed: after "?", "&", ";", a space, a quote or "=" (a bare query,
# ``QueryParams('code=…')``), never inside a longer name (``secret_key=`` and ``keys=`` are kept).
_QUERY_VALUE = re.compile(rf"(?i)(?<![\w.-])({_NAMES})=[^&#\s\"'<>]*")
# The same names as a mapping entry or a pair: ``{'code': 'abc'}``, ``('code', 'abc')``; the value to its closing quote.
_QUOTED_PARAM = re.compile(rf"(?i)(['\"])({_NAMES})\1(\s*[:,]\s*)(['\"])(?:\\.|(?!\4)[^\\\r\n])*\4")
_HEADERS = r"(?:proxy-)?authorization|(?:set-)?cookie"
# A header as a mapping entry or an ASGI pair (``'cookie': '…'``, ``(b'cookie', b'…')``): the whole quoted value, to the
# quote that closes it (a quote of the other kind inside it does not end it).
_QUOTED_HEADER = re.compile(rf"(?i)\b({_HEADERS})(['\"]\s*[:,=]\s*b?)(['\"])(?:\\.|(?!\3)[^\\\r\n])*\3")
# A header line or a bare ``name=value``: everything to the end of the line.
_HEADER_LINE = re.compile(rf"(?i)\b({_HEADERS})(\s*[:=]\s*)[^\r\n]*")
# A key anywhere: §8.3's scanner regex without its word boundaries, so a key glued to other text (``%20esk_…``,
# ``esk_…_tail``) or with a percent-encoded underscore is caught too; over-redacting a log line costs nothing.
_ANY_KEY = re.compile(r"esk(?:_|%5[fF])[0-9A-Za-z]{20,}")
_PREFIX_BODY = DISPLAY_PREFIX_LENGTH - len("esk_")


def _prefix(match: re.Match[str]) -> str:
    text = match.group()
    body = text[4:] if text[3] == "_" else text[6:]  # after "esk_" or "esk%5F"
    return "esk_" + body[:_PREFIX_BODY]


def redact(text: str) -> str:
    """``text`` with §8.4's redactions applied."""
    text = _CALLBACK_QUERY.sub(r"\1", text)
    text = _QUERY_VALUE.sub(lambda m: f"{m.group(1)}={REDACTED}", text)
    text = _QUOTED_PARAM.sub(lambda m: f"{m[1]}{m[2]}{m[1]}{m[3]}{m[4]}{REDACTED}{m[4]}", text)
    text = _QUOTED_HEADER.sub(lambda m: f"{m[1]}{m[2]}{m[3]}{REDACTED}{m[3]}", text)
    text = _HEADER_LINE.sub(lambda m: f"{m[1]}{m[2]}{REDACTED}", text)
    return _ANY_KEY.sub(_prefix, text)


_FORMATTER = logging.Formatter()


class RedactionFilter(logging.Filter):
    """Redacts a record in place before any handler formats it: the message with its arguments merged (so an argument's
    ``repr`` is redacted too; uvicorn's access records keep their argument tuple, each string redacted, because their
    formatter unpacks it), the exception text (formatted once here, so no formatter re-renders the raw exception) and
    the stack text."""

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, "es_redacted", False):
            return True
        if record.name == "uvicorn.access" and isinstance(record.args, tuple):
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
        else:
            try:
                message = record.getMessage()
            except TypeError, ValueError:  # arguments that do not fit the message: log both, redacted
                message = f"{record.msg!s} {record.args!r}"
            record.msg, record.args = redact(message), None
        if record.exc_info and not record.exc_text:
            record.exc_text = _FORMATTER.formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        if record.stack_info:
            record.stack_info = redact(record.stack_info)
        setattr(record, "es_redacted", True)  # noqa: B010 -- a LogRecord attribute of our own
        return True


def install_redaction(handler: logging.Handler) -> logging.Handler:
    """Put the filter on ``handler`` (once)."""
    if not any(isinstance(f, RedactionFilter) for f in handler.filters):
        handler.addFilter(RedactionFilter())
    return handler


def configure_logging(fmt: str, *, level: int = logging.WARNING, stream: IO[str] | None = None) -> logging.Handler:
    """A process's logging: one redacting handler on the root logger at ``level`` (libraries), INFO for ``es``."""
    handler = install_redaction(logging.StreamHandler(stream or sys.stderr))
    handler.setFormatter(logging.Formatter(fmt, defaults={"request_id": "-"}))
    logging.basicConfig(level=level, handlers=[handler])
    logging.getLogger("es").setLevel(logging.INFO)
    return handler
