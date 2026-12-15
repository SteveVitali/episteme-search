"""An RFC 9651 List parser for the tests (§4.2, §4.2.1 to §4.2.3, §4.2.6 to §4.2.8), written apart from the product's
``Episteme-Quota`` builder so the header is checked by an independent reading of the standard. It parses Lists of
Items and Inner Lists with Parameters, and the bare item types Integer, Decimal, String, Token and Boolean (Byte
Sequences, Dates and Display Strings are refused, as no ``Episteme-Quota`` member uses them). A malformed field raises
``ValueError``, as §4.2 requires ("fail parsing").
"""

from __future__ import annotations

import re
import string
from dataclasses import dataclass
from typing import Any

__all__ = ["Item", "parse_list"]

_TCHAR = set("!#$%&'*+-.^_`|~" + string.digits + string.ascii_letters + ":/")
_KEY_FIRST = set(string.ascii_lowercase + "*")
_KEY_CHAR = set(string.ascii_lowercase + string.digits + "_-.*")


@dataclass(frozen=True)
class Item:
    value: Any
    params: dict[str, Any]


class _Parser:
    def __init__(self, text: str) -> None:
        if any(ord(c) > 0x7E for c in text):
            raise ValueError("a Structured Field is ASCII")
        self.s, self.i = text, 0

    def peek(self) -> str:
        return self.s[self.i] if self.i < len(self.s) else ""

    def ows(self) -> None:
        while self.peek() in (" ", "\t"):
            self.i += 1

    def sp(self) -> None:
        while self.peek() == " ":
            self.i += 1

    def parse_list(self) -> list[Item]:
        self.sp()
        members: list[Item] = []
        while self.i < len(self.s):
            members.append(self.inner_list() if self.peek() == "(" else self.item())
            self.ows()
            if self.i >= len(self.s):
                return members
            if self.peek() != ",":
                raise ValueError(f"expected ',' at {self.i}")
            self.i += 1
            self.ows()
            if self.i >= len(self.s):
                raise ValueError("a trailing comma")
        return members

    def inner_list(self) -> Item:
        self.i += 1
        values: list[Item] = []
        while self.i < len(self.s):
            self.sp()
            if self.peek() == ")":
                self.i += 1
                return Item(values, self.params())
            values.append(self.item())
            if self.peek() not in (" ", ")"):
                raise ValueError(f"bad inner list at {self.i}")
        raise ValueError("an unterminated inner list")

    def item(self) -> Item:
        return Item(self.bare(), self.params())

    def params(self) -> dict[str, Any]:
        found: dict[str, Any] = {}
        while self.peek() == ";":
            self.i += 1
            self.sp()
            key = self.key()
            value: Any = True
            if self.peek() == "=":
                self.i += 1
                value = self.bare()
            found[key] = value
        return found

    def key(self) -> str:
        if self.peek() not in _KEY_FIRST or not self.peek():
            raise ValueError(f"bad key at {self.i}")
        start = self.i
        while self.peek() and self.peek() in _KEY_CHAR:
            self.i += 1
        return self.s[start : self.i]

    def bare(self) -> Any:
        c = self.peek()
        if c == "-" or c.isdigit():
            return self.number()
        if c == '"':
            return self.string()
        if c == "?":
            self.i += 1
            if self.peek() not in ("0", "1"):
                raise ValueError("bad boolean")
            self.i += 1
            return self.s[self.i - 1] == "1"
        if c and (c.isalpha() or c == "*"):
            start = self.i
            self.i += 1
            while self.peek() and self.peek() in _TCHAR:
                self.i += 1
            return ("token", self.s[start : self.i])
        raise ValueError(f"unsupported or bad item at {self.i}")

    def number(self) -> int | float:
        m = re.compile(r"-?\d+(\.\d+)?").match(self.s, self.i)
        if m is None:
            raise ValueError(f"bad number at {self.i}")
        text, self.i = m.group(0), m.end()
        if m.group(1) is None:
            if len(text.lstrip("-")) > 15:
                raise ValueError("an integer longer than 15 digits")
            return int(text)
        whole, frac = text.lstrip("-").split(".")
        if len(whole) > 12 or len(frac) > 3:
            raise ValueError("a decimal out of range")
        return float(text)

    def string(self) -> str:
        self.i += 1
        out = []
        while self.i < len(self.s):
            c = self.s[self.i]
            self.i += 1
            if c == "\\":
                nxt = self.peek()
                if nxt not in ('"', "\\"):
                    raise ValueError("bad escape")
                out.append(nxt)
                self.i += 1
            elif c == '"':
                return "".join(out)
            elif not 0x20 <= ord(c) <= 0x7E:
                raise ValueError("a control character in a string")
            else:
                out.append(c)
        raise ValueError("an unterminated string")


def parse_list(text: str) -> list[Item]:
    """RFC 9651 §4.2 with field type List: the members, or ``ValueError``."""
    return _Parser(text).parse_list()
