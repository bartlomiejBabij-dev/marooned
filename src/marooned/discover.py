"""Walking the disk to find repositories, and projects that are not in git at all."""

from __future__ import annotations

import fnmatch
import os
import re
import stat
import sys
from typing import Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Set

from marooned.audit import is_repo
from marooned.model import Project
from marooned.names import (
    BUILD_OUTPUT,
    HIDDEN_HOMES,
    HIDDEN_PATHS,
    NOT_CODE,
    is_build_output,
    is_code_file,
    is_junk,
    is_litter,
    is_project_file,
    is_source_file,
    is_synced,
)

MOST_FILES = 50_000

# Folders of a Linux desktop to skip, by the name that does not get translated.
_NOT_CODE_KINDS = ("MUSIC", "PICTURES", "VIDEOS", "TEMPLATES", "PUBLICSHARE")

# What surrounds the folder that is being visited.
NOTHING, REPO, PROJECT, REPOS_ONLY = "nothing", "repo", "project", "repos-only"


class Step(NamedTuple):
    path: str
    inside: str
    levels: int = -1  # how much deeper to go, or -1 for no limit


class Excludes:
    """``archive`` matches a folder name, ``~/code/forks/*`` matches a path."""

    def __init__(self, patterns: Iterable[str]):
        self.names: List[str] = []
        self.paths: List[str] = []
        for pattern in patterns:
            pattern = pattern.rstrip("/" + os.sep)
            if "/" in pattern or os.sep in pattern:
                full = os.path.abspath(os.path.expanduser(pattern))
                self.paths.append(os.path.normcase(full))
            elif pattern:
                self.names.append(os.path.normcase(pattern))

    def match(self, path: str) -> bool:
        path = os.path.normcase(path)
        name = os.path.basename(path)
        return any(fnmatch.fnmatchcase(name, pattern) for pattern in self.names) or any(
            fnmatch.fnmatchcase(path, pattern) for pattern in self.paths
        )


def enclosing_repo(folder: str) -> Optional[str]:
    """The repository that *folder* belongs to: itself, or one further up.

    Some people keep their settings in a repository that covers all of ~. A folder in
    there is not part of that repository just because of where it is.
    """
    home = os.path.expanduser("~")
    while not is_repo(folder):
        parent = os.path.dirname(folder)
        if parent in (folder, home):
            return None
        folder = parent
    return folder


def _desktop_folders(home: str) -> Dict[str, str]:
    """Linux desktops translate folder names: Downloads can be called Pobrane."""
    folders = {}
    try:
        with open(os.path.join(home, ".config", "user-dirs.dirs"), encoding="utf-8") as file:
            for kind, path in re.findall(r'^XDG_(\w+)_DIR="\$HOME/([^"]+)"', file.read(), re.M):
                folders[os.path.join(home, path.rstrip("/"))] = kind
    except (OSError, UnicodeDecodeError):
        pass
    return folders


class Walk:
    """One walk over the disk. Calls *found* for each repository as soon as it sees it."""

    def __init__(
        self,
        found: Callable[[str], None],
        *,
        exclude: Sequence[str] = (),
        hidden: bool = False,
        tick: Callable[[str], None] = lambda path: None,
    ):
        self.found = found
        self.excludes = Excludes(exclude)
        self.hidden = hidden
        self.tick = tick
        self.home = os.path.expanduser("~")
        self.desktop = _desktop_folders(self.home)
        self.synced: List[str] = []
        self.unreadable: List[str] = []
        self._roots: Sequence[str] = ()
        self._repos: Set[str] = set()
        self._projects: Dict[str, bool] = {}  # path, and whether there is code right in it
        self._loose: Set[str] = set()
        self._followed: Set[str] = set()

    def run(self, roots: Sequence[str]) -> None:
        self._roots = roots
        for root in roots:
            outer = enclosing_repo(root) if root != self.home else None
            if outer:
                self._add_repo(outer)
            todo = [Step(root, REPO if outer else NOTHING)]
            if root == self.home:
                hidden = (os.path.join(root, *path.split("/")) for path in HIDDEN_PATHS)
                todo += [Step(path, REPOS_ONLY, 0) for path in hidden if os.path.isdir(path)]
            while todo:
                todo.extend(self._visit(todo.pop(), root))

    def _add_repo(self, path: str) -> None:
        self._repos.add(path)
        self.found(path)

    def _visit(self, step: Step, root: str) -> List[Step]:
        path, inside, levels = step
        self.tick(path)
        try:
            with os.scandir(path) as listing:
                entries = list(listing)
        except OSError:
            self.unreadable.append(path)
            return []
        names = {entry.name for entry in entries}
        if ".git" in names and is_repo(path):
            self._add_repo(path)
            inside = NOTHING if path == self.home else REPO
        elif {"HEAD", "objects", "refs"} <= names and os.path.isfile(os.path.join(path, "HEAD")):
            self._add_repo(path)  # a bare repository
            return []
        elif inside in (NOTHING, PROJECT) and path != self.home:
            has_code = any(is_code_file(name) for name in names)
            if any(is_project_file(name) for name in names):
                self._projects[path] = has_code
                inside = PROJECT
            elif has_code:
                self._loose.add(path)
        if levels == 0:
            return []
        steps = []
        for entry in entries:
            if self._is_folder(entry, at_root=path == root):
                child = self._enter(entry.path, entry.name, path, inside, levels)
                if child:
                    steps.append(child)
        return steps

    def _is_folder(self, entry: os.DirEntry[str], at_root: bool) -> bool:
        try:
            if entry.is_dir(follow_symlinks=False):
                return not _is_junction(entry)
            # ~/code is often a link to a bigger disk, so links right under the root count.
            if at_root and entry.is_symlink() and entry.is_dir():
                target = os.path.realpath(entry.path)
                seen = target in self._followed or any(
                    _is_inside(target, root) or _is_inside(root, target) or root == target
                    for root in map(os.path.realpath, self._roots)
                )
                self._followed.add(target)
                return not seen
        except OSError:
            pass
        return False

    def _enter(self, path: str, name: str, parent: str, inside: str, levels: int) -> Optional[Step]:
        """How to go into the folder *path*, or None to leave it alone."""
        if is_junk(name, os.path.basename(parent)) or self.excludes.match(path):
            return None
        if inside in (REPO, PROJECT) and name in BUILD_OUTPUT:
            return None
        if name.startswith(".") and not self.hidden:
            if name not in HIDDEN_HOMES:
                return None
            return Step(path, REPOS_ONLY, 1 if name == ".config" else 4)
        if parent == self.home:
            kind = self.desktop.get(path, name.upper())
            if name in NOT_CODE or kind in _NOT_CODE_KINDS:
                return None
            if is_synced(path):
                self.synced.append(path)
                return None
            if kind in ("DOWNLOAD", "DOWNLOADS"):  # somebody else's projects, mostly
                return Step(path, REPOS_ONLY)
        return Step(path, inside, levels - 1 if levels > 0 else levels)

    def projects(self) -> List[str]:
        """Folders that look like a project and are not in git, outermost ones only."""
        candidates = []
        for path, has_code in self._projects.items():
            # A folder with repositories somewhere below it is a place where projects are
            # kept, not a project, unless somebody programmed right in it.
            if has_code or not any(_is_inside(repo, path) for repo in self._repos):
                candidates.append(path)
        # Code without a project file only counts next to a repository, or where you
        # pointed us to. Elsewhere it is mostly part of some program you installed.
        places = {os.path.dirname(repo) for repo in self._repos} | set(self._roots)
        places.discard(self.home)
        for path in self._loose:
            if path in self._roots or os.path.dirname(path) in places:
                candidates.append(path)
        kept: List[str] = []
        for path in sorted(candidates, key=lambda path: (len(path), path)):
            if not any(_is_inside(path, other) for other in kept):
                kept.append(path)
        return kept


def _is_junction(entry: os.DirEntry[str]) -> bool:
    """Windows has a second kind of link. Your home folder is full of ones you cannot open."""
    if sys.platform != "win32":
        return False
    return entry.stat(follow_symlinks=False).st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT


def _is_inside(path: str, folder: str) -> bool:
    return path.startswith(folder.rstrip(os.sep) + os.sep)


def project_files(folder: str, skipped: Optional[List[str]] = None) -> Iterable[str]:
    """Files of a project that is not in git, without what a tool can create again.

    Folders that look like build output are added to *skipped*. Repositories inside of the
    project are reported on their own, so they are left out too.
    """
    for path, folders, names in os.walk(folder):
        inner = []
        for name in sorted(folders):
            full = os.path.join(path, name)
            if is_junk(name, os.path.basename(path)):
                continue
            if os.path.islink(full):  # os.walk does not go in, so this is about the link
                yield full
            elif is_build_output(name, folders):
                if skipped is not None:
                    skipped.append(full)
            elif not is_repo(full):
                inner.append(name)
        folders[:] = inner
        for name in sorted(names):
            if not is_litter(name):
                yield os.path.join(path, name)


def measure_project(folder: str) -> Optional[Project]:
    """Size and age of a project, or None if there is no source file in it."""
    project = Project(folder, files=0, size=0, when=0)
    has_source = False
    for path in project_files(folder):
        try:
            info = os.lstat(path)
        except OSError:
            continue
        has_source = has_source or is_source_file(os.path.basename(path))
        project.files += 1
        project.size += info.st_size
        project.when = max(project.when, int(info.st_mtime))
        if project.files >= MOST_FILES:
            break
    return project if has_source else None
