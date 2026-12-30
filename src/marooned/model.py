"""What a scan finds. Plain data: nothing here runs git or prints."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List

# How a repository as a whole relates to the outside world (``Repo.standing``).
BACKED_UP = "backed-up"  # a remote elsewhere has at least part of the history
NO_REMOTE = "no-remote"  # no remote is configured
LOCAL_REMOTE = "local-remote"  # every remote is a folder on this machine
NEVER_PUSHED = "never-pushed"  # a remote is configured, but nothing ever reached it
REMOTE_GONE = "remote-gone"  # --online: the remote says the repository does not exist
UNKNOWN = "unknown"  # a bare clone keeps no record of what the remote has

ALONE = frozenset({NO_REMOTE, LOCAL_REMOTE, NEVER_PUSHED, REMOTE_GONE})


@dataclass
class Remote:
    name: str
    url: str
    off_machine: bool
    gone: bool = False
    unreachable: str = ""


@dataclass
class Branch:
    """A line of commits that no remote has: a branch, a tag or a detached HEAD."""

    name: str  # empty for a detached HEAD
    tip: str
    commits: int
    when: int
    tag: bool = False
    worktree: str = ""
    upstream_gone: bool = False
    landed_on: str = ""


@dataclass
class Stash:
    sha: str
    message: str
    when: int


@dataclass
class Checkout:
    """A working folder: the main one, or one added with ``git worktree``."""

    path: str
    head: str = ""
    branch: str = ""
    main: bool = True
    changed: List[str] = field(default_factory=list)
    hidden: List[str] = field(default_factory=list)  # changed, but git was told to overlook it
    untracked: List[str] = field(default_factory=list)
    precious: List[str] = field(default_factory=list)  # ignored, and only you have it
    ignored: List[str] = field(default_factory=list)  # ignored, and nobody knows what it is
    nested: List[str] = field(default_factory=list)  # other repositories inside of this one
    busy: str = ""

    @property
    def changes(self) -> int:
        return len(self.changed) + len(self.hidden) + len(self.untracked)


@dataclass
class Repo:
    path: str
    git_dir: str
    standing: str = BACKED_UP
    remotes: List[Remote] = field(default_factory=list)
    commits: int = 0
    branches: List[Branch] = field(default_factory=list)
    landed: List[Branch] = field(default_factory=list)
    unclear: List[str] = field(default_factory=list)  # refs that a remote may or may not have
    stashes: List[Stash] = field(default_factory=list)
    checkouts: List[Checkout] = field(default_factory=list)
    borrows: List[str] = field(default_factory=list)  # object stores of other repositories
    base: str = ""  # newest commit of the default branch that a remote has
    base_remote: str = ""  # the name of that remote
    when: int = 0
    size: int = 0
    skip: bool = False
    errors: List[str] = field(default_factory=list)

    @property
    def alone(self) -> bool:
        """True when no other machine is known to have any of the history."""
        return self.standing in ALONE and self.commits > 0

    @property
    def changes(self) -> int:
        return sum(checkout.changes for checkout in self.checkouts)

    @property
    def precious(self) -> List[str]:
        return [name for checkout in self.checkouts for name in checkout.precious]

    @property
    def at_risk(self) -> bool:
        return bool(self.commits or self.changes or self.stashes or self.precious)

    @property
    def unchecked(self) -> bool:
        """True when something kept us from finding out."""
        silent = any(remote.unreachable for remote in self.remotes)
        return bool(self.errors) or silent or self.standing == UNKNOWN

    @property
    def verified(self) -> bool:
        """True when a remote has the history, and nothing was left unchecked."""
        return self.standing == BACKED_UP and not (self.unchecked or self.skip)


@dataclass
class Project:
    """A folder that looks like a project but is not in git at all."""

    path: str
    files: int
    size: int
    when: int


@dataclass
class Scan:
    roots: List[str]
    repos: List[Repo] = field(default_factory=list)
    projects: List[Project] = field(default_factory=list)
    synced: List[str] = field(default_factory=list)
    unreadable: List[str] = field(default_factory=list)
    online: bool = False
    seconds: float = 0.0

    @property
    def risky(self) -> List[Repo]:
        return [repo for repo in self.repos if repo.at_risk]

    @property
    def at_risk(self) -> bool:
        return bool(self.risky or self.projects)

    @property
    def size(self) -> int:
        return sum(r.size for r in self.risky) + sum(p.size for p in self.projects)
