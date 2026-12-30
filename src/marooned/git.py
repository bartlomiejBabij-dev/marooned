"""Running git. No other module starts git.

marooned visits every repository it can find, including ones you downloaded once
and never looked at. A repository can carry settings that make git start a program,
so those are switched off here: hooks, fsmonitor, pagers, and any filter or merge
driver that the repository itself defines. git may not use the network either, unless
the caller asks for it.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

MINIMUM = (2, 26)
TIMEOUT = 60

# These would point git at another repository than the one we ask about. They are
# set, for example, when marooned is started from a git hook or a git alias.
_REDIRECTS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_NAMESPACE",
    "GIT_PREFIX",
    "GIT_SHALLOW_FILE",
    "GIT_IMPLICIT_WORK_TREE",
)

_SWITCHES = (
    "--no-pager",
    "--no-optional-locks",
    "-c", "core.fsmonitor=",
    "-c", "core.hooksPath=" + os.devnull,
    "-c", "core.quotePath=false",
    "-c", "log.showSignature=false",
    "-c", "submodule.recurse=false",
    "-c", "core.splitIndex=false",
    "-c", "core.safecrlf=false",
    "-c", "advice.detachedHead=false",
    "-c", "gc.auto=0",
    "-c", "maintenance.auto=false",
)  # fmt: skip

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
if sys.platform == "win32":  # never start a git.exe that lies in the current folder
    os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")

# What "git lfs install --local" writes. Anything else is a program we do not know.
_LFS = re.compile(r"git-lfs (clean|smudge)( --skip)? -- %f|git-lfs filter-process( --skip)?")


class GitError(RuntimeError):
    """git failed. The message is one line for a person, ``details`` is all git said."""

    def __init__(self, message: str, details: str = ""):
        super().__init__(message)
        self.details = details or message


class GitMissing(GitError):
    """git is not installed, or is too old."""


def _environment(extra: Optional[Mapping[str, str]], network: bool) -> Dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key not in _REDIRECTS}
    env.update(
        LC_ALL="C",  # we read some of git's messages, so they must be in English
        GIT_TERMINAL_PROMPT="0",
        GIT_LITERAL_PATHSPECS="1",  # a file called "*" is a file, not a pattern
        GIT_NO_REPLACE_OBJECTS="1",  # look at the real history
    )
    if not network:
        # A partial clone would download what it lacks, with a program of its choice.
        env.update(GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="none")
    env.update(extra or {})
    return env


def _first_line(stderr: str) -> str:
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    for line in lines:
        if line.startswith(("fatal: ", "error: ")):
            return line.split(": ", 1)[1]
    return lines[0] if lines else "no error message"


def run(
    args: Sequence[str],
    *,
    stdin: Optional[bytes] = None,
    env: Optional[Mapping[str, str]] = None,
    timeout: Optional[float] = TIMEOUT,
    ok: Sequence[int] = (0,),
    network: bool = False,
) -> bytes:
    """Run git and return what it printed. Raises GitError for any other exit code."""
    try:
        done = subprocess.run(
            ["git", *_SWITCHES, *args],
            input=stdin or b"",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_environment(env, network),
            timeout=timeout,
            creationflags=_NO_WINDOW,
        )
    except FileNotFoundError:
        raise GitMissing("git is not installed, or not on your PATH") from None
    except subprocess.TimeoutExpired:
        raise GitError(f"git took longer than {timeout:.0f} s and was stopped") from None
    except OSError as error:
        raise GitError(f"git could not be started: {error}") from None
    if done.returncode not in ok:
        said = os.fsdecode(done.stderr)
        raise GitError(_first_line(said), said)
    return done.stdout


def check_version() -> None:
    """Raise GitMissing unless a recent enough git is installed."""
    text = os.fsdecode(run(["version"])).strip()
    match = re.search(r"(\d+)\.(\d+)", text)
    if match and (int(match.group(1)), int(match.group(2))) < MINIMUM:
        needed = ".".join(str(part) for part in MINIMUM)
        raise GitMissing(f"marooned needs git {needed} or newer, this is {text}")


class Setting(NamedTuple):
    scope: str
    key: str
    value: str


class Config:
    """The git configuration that applies to one repository."""

    def __init__(self, settings: List[Setting]):
        self.settings = settings

    @classmethod
    def read(cls, git: Git) -> Config:
        fields = os.fsdecode(git("config", "--list", "--show-scope", "-z")).split("\0")
        settings = []
        for scope, entry in zip(fields[0::2], fields[1::2]):
            key, _, value = entry.partition("\n")
            settings.append(Setting(scope, key, value))
        return cls(settings)

    def get(self, key: str, default: str = "") -> str:
        """The value git would use: the last one set."""
        for setting in reversed(self.settings):
            if setting.key == key:
                return setting.value
        return default

    def get_all(self, key: str) -> List[str]:
        return [setting.value for setting in self.settings if setting.key == key]

    def own(self, key: str) -> str:
        """The value set by the repository itself, ignoring your global settings."""
        for setting in reversed(self.settings):
            if setting.key == key and setting.scope in ("local", "worktree"):
                return setting.value
        return ""

    def sections(self, prefix: str, suffix: str) -> List[Tuple[str, str]]:
        """``sections("remote.", ".url")`` gives [("origin", "https://..."), ...]."""
        return [
            (setting.key[len(prefix) : -len(suffix)], setting.value)
            for setting in self.settings
            if setting.key.startswith(prefix)
            and setting.key.endswith(suffix)
            and len(setting.key) > len(prefix) + len(suffix)
        ]

    def disarm(self) -> List[str]:
        """Settings that stop the repository's own filters and drivers from running.

        Filters from your global configuration (Git LFS, usually) keep working.
        """
        off: List[str] = []
        values: Tuple[str, ...]
        no_filter = ("clean=", "smudge=", "process=", "required=false")
        for setting in self.settings:
            if setting.scope not in ("local", "worktree"):
                continue
            section, _, rest = setting.key.partition(".")
            name, _, variable = rest.rpartition(".")
            if section == "filter" and variable in ("clean", "smudge", "process"):
                if name == "lfs" and _LFS.fullmatch(setting.value):
                    continue
                values = no_filter
            elif setting.key.startswith("lfs.extension."):  # programs that Git LFS starts
                section, name, values = "filter", "lfs", no_filter
            elif section == "merge" and variable == "driver":
                values = ("driver=",)
            else:
                continue
            if "=" in name:
                raise GitError(f"its own configuration defines a {section} we cannot switch off")
            off += [f"{section}.{name}.{value}" for value in values]
        return off

    def runs_programs_online(self) -> bool:
        """True if talking to a remote could start a program chosen by the repository."""
        risky = re.compile(
            r"(core\.(askpass|gitproxy)|credential\.(.+\.)?helper"
            r"|remote\..+\.(uploadpack|vcs)|protocol\.(.+\.)?allow)"
        )
        return any(
            setting.scope in ("local", "worktree") and risky.fullmatch(setting.key)
            for setting in self.settings
        )


class Git:
    """git, bound to one repository."""

    def __init__(self, path: str, *, bare: bool = False, settings: Sequence[str] = ()):
        self.path = path
        self.bare = bare
        self._args = ["--git-dir", path] if bare else ["-C", path]
        for setting in settings:
            self._args += ["-c", setting]

    def __call__(
        self,
        *args: str,
        stdin: Optional[bytes] = None,
        env: Optional[Mapping[str, str]] = None,
        timeout: Optional[float] = TIMEOUT,
        ok: Sequence[int] = (0,),
        network: bool = False,
    ) -> bytes:
        args = (*self._args, *args)
        return run(args, stdin=stdin, env=env, timeout=timeout, ok=ok, network=network)

    def lines(self, *args: str, **options: Any) -> List[str]:
        """Run git and return its output as a list of lines."""
        text = os.fsdecode(self(*args, **options))
        return text[:-1].split("\n") if text.endswith("\n") else text.split("\n") if text else []


def object_store(folder: str, borrow_from: str) -> Dict[str, str]:
    """Environment that makes git write new objects to *folder* instead of the repository.

    Objects that already exist are still read from *borrow_from*. This is how marooned
    can build a merge or a snapshot without adding a single byte to your repository.
    """
    if os.pathsep in borrow_from or '"' in borrow_from:
        escaped = borrow_from.replace("\\", "\\\\").replace('"', '\\"')
        borrow_from = f'"{escaped}"'
    return {"GIT_OBJECT_DIRECTORY": folder, "GIT_ALTERNATE_OBJECT_DIRECTORIES": borrow_from}
