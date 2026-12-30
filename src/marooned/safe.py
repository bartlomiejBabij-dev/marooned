"""Which clones can be deleted without losing anything?

The report may overlook something and still be useful. This list may not, so everything
in here looks for a reason to say no.
"""

from __future__ import annotations

import os
import subprocess
from typing import List, NamedTuple

from marooned.model import Repo, Scan


class Clone(NamedTuple):
    """A clone whose remote has everything. *doubts* is what else is in there."""

    repo: Repo
    doubts: List[str]


def deletable(scan: Scan) -> List[Clone]:
    """Clones that you can delete, if you can do without their *doubts*."""
    lent = {store for repo in scan.repos for store in repo.borrows}
    folders = {checkout.path for repo in scan.repos for checkout in repo.checkouts}
    clones = []
    for repo in scan.repos:
        inner = [other for other in scan.repos if _is_below(other.path, repo.path)]
        if (
            _can_go(repo)
            and all(_can_go(other) for other in inner)
            and not _is_needed(repo, scan)
            and os.path.join(repo.git_dir, "objects") not in lent
        ):
            doubts = [doubt for each in (repo, *inner) for doubt in _doubts(each, folders)]
            clones.append(Clone(repo, doubts))
    return clones


def _can_go(repo: Repo) -> bool:
    busy = any(checkout.busy for checkout in repo.checkouts)
    return repo.verified and not repo.at_risk and not busy


def _is_needed(repo: Repo, scan: Scan) -> bool:
    """Is it a part of another repository, or a folder that you or some program live in?"""
    home = os.path.expanduser("~")
    if repo.path == home or _is_below(home, repo.path):
        return True
    if any(_is_below(repo.path, other.path) for other in scan.repos):
        return True
    inner = os.path.relpath(repo.path, home) if _is_below(repo.path, home) else ""
    return any(part.startswith(".") for part in inner.split(os.sep))


def _doubts(repo: Repo, folders: set[str]) -> List[str]:
    """What may be yours in a repository that has nothing that certainly is."""
    doubts = []
    for checkout in repo.checkouts:
        doubts += checkout.ignored
        for name in checkout.nested:
            path = os.path.join(checkout.path, *name.rstrip("/").split("/"))
            if path not in folders:  # you excluded it, so we did not look
                doubts.append(name)
    for ref in repo.unclear:
        kind, _, name = ref[len("refs/") :].partition("/")
        doubts.append(f"tag {name}" if kind == "tags" else ref)
    return doubts


def _is_below(path: str, folder: str) -> bool:
    return path.startswith(folder.rstrip(os.sep) + os.sep)


def disk_usage(folder: str) -> int:
    """Size of everything in *folder*. Uses du where there is one, because it is faster."""
    try:
        done = subprocess.run(
            ["du", "-sk", folder], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False
        )
        return int(done.stdout.split()[0]) * 1024
    except (OSError, IndexError, ValueError):
        pass
    total = 0
    for path, _, names in os.walk(folder):
        for name in names:
            try:
                total += os.lstat(os.path.join(path, name)).st_size
            except OSError:
                continue
    return total
