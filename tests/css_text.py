"""Canonical text of a static CSS file, for matching in tests only.

The app's CSS files are not changed. Canonical form: LF newlines, no whitespace after a
declaration colon, lower-case hex colours in declaration values. Selectors, strings,
url(...) values and at-rule preludes (e.g. media queries) are copied unchanged.
Node twin: tests/css_text.mjs. Keep the two in step.
"""

from __future__ import annotations

import re
from pathlib import Path

_CONTAINER = re.compile(r"^@(media|supports|container|layer|document|scope)\b", re.I)
_HEX = re.compile(r"#[0-9A-Fa-f]{3,8}(?![\w-])")
_URL_END = re.compile(r"url$", re.I)


def _skip_string(css: str, i: int) -> int:
    """Index of the quote that closes the string opened at i."""
    quote = css[i]
    j = i + 1
    while j < len(css):
        if css[j] == "\\":
            j += 1
        elif css[j] == quote:
            return j
        j += 1
    return len(css) - 1


def _close_paren(css: str, i: int) -> int:
    """Index of the ")" that closes the "(" at i (quotes respected)."""
    j = i + 1
    while j < len(css):
        if css[j] in "\"'":
            j = _skip_string(css, j)
        elif css[j] == ")":
            return j
        j += 1
    return len(css) - 1


def _classify(css: str, start: int) -> str:
    """'prelude' if the next '{' comes before any ';' or '}', else 'decl'."""
    depth = 0
    n = len(css)
    j = start
    while j < n:
        ch = css[j]
        if ch in "\"'":
            j = _skip_string(css, j)
        elif ch == "/" and j + 1 < n and css[j + 1] == "*":
            e = css.find("*/", j + 2)
            j = n if e < 0 else e + 1
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth <= 0 and ch == "{":
            return "prelude"
        elif depth <= 0 and ch in ";}":
            return "decl"
        j += 1
    return "decl"


def canon_css(text: str) -> str:
    css = text.replace("\r\n", "\n").replace("\r", "\n")
    n = len(css)
    out: list[str] = []
    stack = ["container"]
    i = 0
    stmt_start = True
    stmt_begin = 0
    mode = ""
    depth = 0
    value_started = False

    while i < n:
        c = css[i]
        if c == "/" and i + 1 < n and css[i + 1] == "*":
            e = css.find("*/", i + 2)
            end = n if e < 0 else e + 2
            out.append(css[i:end])
            i = end
            continue
        if c.isspace():
            out.append(c)
            i += 1
            continue
        if stmt_start:
            stmt_start = False
            stmt_begin = i
            depth = 0
            value_started = False
            mode = _classify(css, i) if stack[-1] == "decl" else ""
        if c in "\"'":
            e = _skip_string(css, i)
            out.append(css[i : e + 1])
            i = e + 1
            continue
        if c == "(":
            if _URL_END.search(css[max(0, i - 3) : i]):
                e = _close_paren(css, i)
                out.append(css[i : e + 1])
                i = e + 1
                continue
            depth += 1
            out.append(c)
            i += 1
            continue
        if c == ")":
            depth -= 1
            out.append(c)
            i += 1
            continue
        if c == "{":
            prelude = css[stmt_begin:i].strip()
            stack.append("container" if _CONTAINER.match(prelude) else "decl")
            out.append(c)
            i += 1
            stmt_start = True
            continue
        if c == "}":
            if len(stack) > 1:
                stack.pop()
            out.append(c)
            i += 1
            stmt_start = True
            continue
        if c == ";":
            out.append(c)
            i += 1
            stmt_start = True
            continue
        if mode == "decl" and stack[-1] == "decl":
            if c == ":" and depth == 0:
                out.append(":")
                i += 1
                while i < n and css[i].isspace():
                    i += 1
                value_started = True
                continue
            if c == "#" and value_started:
                m = _HEX.match(css[i : i + 9])
                if m:
                    out.append(m.group(0).lower())
                    i += len(m.group(0))
                    continue
        out.append(c)
        i += 1
    return "".join(out)


def read_css(path: str | Path) -> str:
    """Canonical text of a CSS file."""
    return canon_css(Path(path).read_bytes().decode("utf-8"))
