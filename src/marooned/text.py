"""Small helpers that turn values into words."""

from __future__ import annotations

import os
import re
import shlex
import time
from typing import Optional

_IRREGULAR = {"branch": "branches", "stash": "stashes", "repository": "repositories"}


def words(count: int, noun: str) -> str:
    """``words(2, "stash")`` gives "stashes"."""
    return noun if count == 1 else _IRREGULAR.get(noun, noun + "s")


def plural(count: int, noun: str) -> str:
    """``plural(2, "stash")`` gives "2 stashes"."""
    return f"{count:,} {words(count, noun)}"


def age(when: int, now: Optional[float] = None) -> str:
    """How long ago *when* was, in the words people use."""
    if not when:
        return "unknown"
    seconds = max(0, (time.time() if now is None else now) - when)
    days = int(seconds // 86400)
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return plural(int(seconds // 60), "minute") + " ago"
    if days < 1:
        return plural(int(seconds // 3600), "hour") + " ago"
    if days < 2:
        return "yesterday"
    if days < 14:
        return plural(days, "day") + " ago"
    if days < 61:
        return plural(days // 7, "week") + " ago"
    if days < 730:
        return plural(days // 30, "month") + " ago"
    return plural(days // 365, "year") + " ago"


def size(count: int) -> str:
    """``size(12_400_000)`` gives "12.4 MB"."""
    value = float(count)
    for unit in ("B", "kB", "MB", "GB"):
        if value < 999.5:
            return f"{value:.0f} {unit}" if unit == "B" or value >= 99.95 else f"{value:.1f} {unit}"
        value /= 1000
    return f"{value:.1f} TB"


def short_path(path: str) -> str:
    """*path* with the home folder written as ``~``."""
    home = os.path.expanduser("~")
    if path == home:
        return "~"
    if path.startswith(home.rstrip(os.sep) + os.sep):
        return "~" + path[len(home.rstrip(os.sep)) :]
    return path


def address(url: str) -> str:
    """The part of a remote's URL that a person cares about, without any password in it."""
    if "://" in url:  # everything up to the last @ before the first / can be a password
        short = re.sub(r"^[^/]*@", "", url.split("://", 1)[1])
    else:
        short = re.sub(r"^([\w.-]{2,}):", r"\1/", re.sub(r"^[^/@:]*@", "", url))
    return re.sub(r"(\.git)?/*$", "", short)


def quoted(word: str) -> str:
    """*word* the way you have to type it in a terminal."""
    if re.fullmatch(r"[\w@%+=:,./~\\-]+", word):
        return word
    return f'"{word}"' if os.name == "nt" else shlex.quote(word)


def printable(text: str) -> str:
    """*text* without characters that could move the cursor or change colors.

    File and branch names are not ours. Some come from repositories nobody has read.
    """
    return "".join(char if char.isprintable() else "?" for char in text)


def shorten(text: str, width: int, ellipsis: str = "…") -> str:
    """Cut *text* at the end so that it fits."""
    return text if len(text) <= width else text[: max(0, width - len(ellipsis))] + ellipsis


def shorten_path(path: str, width: int, ellipsis: str = "…") -> str:
    """Cut *path* in the middle, because both ends are what you recognise it by."""
    if len(path) <= width or width < 12:
        return path if len(path) <= width else shorten(path, width, ellipsis)
    keep = width - len(ellipsis)
    head = keep // 3
    return path[:head] + ellipsis + path[len(path) - (keep - head) :]
