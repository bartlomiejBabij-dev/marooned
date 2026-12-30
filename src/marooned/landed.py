"""Has this branch already landed, even though its commits have not?

"Squash and merge" and "Rebase and merge" put your changes on the main branch as new
commits. The old branch then looks as if it was never pushed. Counting it would be a
false alarm, and after a hundred pull requests nobody would read the report any more.

Every check here errs on the side of "not landed": a false alarm is annoying, but
calling lost work safe would be worse.
"""

from __future__ import annotations

import os
import tempfile
from typing import Dict, List, NamedTuple, Optional, Set

from marooned.git import Git, GitError, object_store

TIMEOUT = 20
MOST_FILES = 200

_DIFF = ("--no-ext-diff", "--no-textconv", "--no-renames", "--no-color", "--submodule=short")


class Main(NamedTuple):
    """A branch that work lands on, such as origin/main."""

    remote: str
    branch: str
    sha: str

    @property
    def label(self) -> str:
        return f"{self.remote}/{self.branch}"


def where(git: Git, objects: str, tip: str, mains: List[Main]) -> str:
    """The label of the main branch that already has the changes of *tip*, or ''."""
    for main in mains:
        try:
            if _landed(git, objects, tip, main.sha):
                return main.label
        except GitError:
            continue
    return ""


def _landed(git: Git, objects: str, tip: str, main: str) -> bool:
    base = git.lines("merge-base", main, tip, ok=(0, 1), timeout=TIMEOUT)
    if not base:
        return False
    files = _changed_files(git, base[0], tip)
    if not files:
        # Nothing is different in the end, but the steps in between (work that was
        # added and reverted, say) exist only here.
        return False
    return (
        _merging_changes_nothing(git, objects, tip, main)
        or _every_commit_has_a_twin(git, tip, main)
        or _one_commit_did_it_all(git, base[0], tip, main, files)
    )


def _changed_files(git: Git, base: str, tip: str) -> List[bytes]:
    out = git("diff", "--name-only", "-z", *_DIFF, base, tip, timeout=TIMEOUT)
    return [name for name in out.split(b"\0") if name]


def _merging_changes_nothing(git: Git, objects: str, tip: str, main: str) -> bool:
    """Would merging the branch leave main exactly as it is? Needs git 2.38."""
    with tempfile.TemporaryDirectory(prefix="marooned-") as scratch:
        try:
            out = git.lines(
                "merge-tree", "--write-tree", "--no-messages", main, tip,
                env=object_store(scratch, objects), timeout=TIMEOUT,
            )  # fmt: skip
        except GitError:  # a conflict, or a git that is too old
            return False
    return bool(out) and out[0] == git.lines("rev-parse", f"{main}^{{tree}}")[0]


def _every_commit_has_a_twin(git: Git, tip: str, main: str) -> bool:
    """A rebase merge: each commit is on main too, under another name."""
    options = ("--count", "--cherry-pick", "--right-only", "--no-merges")
    try:
        left = git.lines("rev-list", *options, f"{main}...{tip}", timeout=TIMEOUT)
    except GitError:
        return False
    return left == ["0"]


def _one_commit_did_it_all(git: Git, base: str, tip: str, main: str, files: List[bytes]) -> bool:
    """A squash merge: one commit on main makes the same change as the whole branch."""
    if len(files) > MOST_FILES:
        return False
    names = [os.fsdecode(name) for name in files]
    whole = git("diff", *_DIFF, base, tip, "--", *names, timeout=TIMEOUT)
    if b"\nBinary files " in whole:  # their content is not part of a patch id
        return False
    wanted = _patch_ids(git, whole)
    if len(wanted) != 1:
        return False
    history = git(
        "log", "-p", "--format=commit %H", "--no-merges", *_DIFF, f"{base}..{main}", "--", *names,
        timeout=TIMEOUT,
    )  # fmt: skip
    return bool(wanted & _patch_ids(git, history))


def _patch_ids(git: Git, patches: bytes) -> Set[str]:
    """Fingerprints of changes that ignore line numbers and whitespace."""
    if not patches.strip():
        return set()
    lines = git.lines("patch-id", "--stable", stdin=patches, timeout=TIMEOUT)
    return {line.split(" ", 1)[0] for line in lines if line}


def pick_mains(
    tracking: Dict[str, Dict[str, str]], defaults: Dict[str, Optional[str]]
) -> List[Main]:
    """The branches to compare with: each remote's default branch first.

    *tracking* maps a remote to {branch: commit}, *defaults* to its default branch.
    """
    mains: List[Main] = []
    for remote, branches in tracking.items():
        names = [defaults.get(remote), "main", "master", "trunk", "develop", "dev"]
        for name in dict.fromkeys(name for name in names if name):
            if name in branches:
                mains.append(Main(remote, name, branches[name]))
    return mains
