"""A small world to test in: a home folder, and a "server" that needs no network.

Remotes get addresses such as https://git.example/api.git. The git configuration of the
fake home folder maps them to a folder in the same temporary place, so they look like
remotes on another machine to marooned, and still work when there is no internet.
"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from typing import Dict, List, Optional, Tuple
from unittest import mock

from marooned.cli import main
from marooned.model import Scan
from marooned.scan import scan

SERVER = "https://git.example/"


def git_version() -> Tuple[int, int]:
    text = subprocess.run(["git", "version"], capture_output=True, encoding="utf-8").stdout
    major, minor = text.split()[2].split(".")[:2]
    return int(major), int(minor)


def remove_tree(path: str) -> None:
    def make_writable(function, name, _error):  # git marks its objects read-only
        os.chmod(name, stat.S_IRWXU)
        function(name)

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=make_writable)
    else:
        shutil.rmtree(path, onerror=make_writable)


class Folder:
    """A folder with git commands."""

    def __init__(self, path: str):
        self.path = path

    def git(self, *args: str, stdin: Optional[str] = None) -> str:
        done = subprocess.run(
            ["git", *args], cwd=self.path, input=stdin, capture_output=True, encoding="utf-8"
        )
        if done.returncode:
            raise AssertionError(f"git {' '.join(args)}: {done.stderr}")
        return done.stdout.rstrip("\n")

    def join(self, *names: str) -> str:
        return os.path.join(self.path, *names)

    def write(self, name: str, content: str = "content\n") -> str:
        path = self.join(*name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as file:
            file.write(content)
        return path

    def read(self, name: str) -> str:
        with open(self.join(*name.split("/")), encoding="utf-8", newline="") as file:
            return file.read()

    def commit(self, name: str, content: str = "content\n", message: str = "") -> str:
        self.write(name, content)
        self.git("add", "--force", "--", name)
        self.git("commit", "--quiet", "-m", message or f"Change {name}")
        return self.sha()

    def sha(self, name: str = "HEAD") -> str:
        return self.git("rev-parse", name)

    def changes(self) -> List[str]:
        """Names of the changed and new files, whether they are staged or not."""
        out = self.git("status", "--porcelain", "--untracked-files=all", "--no-renames", "-z")
        return sorted(line[3:] for line in out.split("\0") if line)

    def files(self, *, git: bool = False) -> Dict[str, object]:
        """Content and mode of every file, to compare two folders. *git* includes .git."""
        found: Dict[str, object] = {}
        for path, folders, names in os.walk(self.path):
            if not git and ".git" in folders:
                folders.remove(".git")
            for name in names + [n for n in folders if os.path.islink(os.path.join(path, n))]:
                full = os.path.join(path, name)
                key = os.path.relpath(full, self.path).replace(os.sep, "/")
                if os.path.islink(full):
                    found[key] = "link to " + os.readlink(full)
                elif key != ".git":  # the file in a worktree or a submodule
                    with open(full, "rb") as file:
                        found[key] = (file.read(), bool(os.stat(full).st_mode & stat.S_IXUSR))
        return found


class WorldTest(unittest.TestCase):
    """Base class that gives every test a fresh home folder."""

    maxDiff = None

    def setUp(self) -> None:
        self.base = os.path.realpath(tempfile.mkdtemp(prefix="marooned-test-"))
        self.addCleanup(remove_tree, self.base)
        self.home = os.path.join(self.base, "home")
        self.server = os.path.join(self.base, "server")
        os.makedirs(self.home)
        os.makedirs(self.server)
        # GIT_DEFAULT_HASH and GIT_DEFAULT_REF_FORMAT stay, to try what git 3 will do.
        kept = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("GIT_", "XDG_")) or key.startswith("GIT_DEFAULT_")
        }
        kept.update(HOME=self.home, USERPROFILE=self.home, GIT_CONFIG_NOSYSTEM="1", COLUMNS="100")
        kept.pop("FORCE_COLOR", None)
        patcher = mock.patch.dict(os.environ, kept, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.write_config()

    def write_config(self, more: str = "") -> None:
        with open(os.path.join(self.home, ".gitconfig"), "w", encoding="utf-8") as file:
            file.write(
                "[user]\n\tname = Ada\n\temail = ada@git.example\n"
                "[init]\n\tdefaultBranch = main\n"
                '[protocol "file"]\n\tallow = always\n'
                f'[url "{self.server.replace(os.sep, "/")}/"]\n\tinsteadOf = {SERVER}\n{more}'
            )

    # -- making things -----------------------------------------------------------

    def folder(self, path: str) -> Folder:
        full = os.path.normpath(os.path.join(self.home, *path.split("/")))
        os.makedirs(full, exist_ok=True)
        return Folder(full)

    def repo(self, path: str) -> Folder:
        """A new repository without a remote."""
        folder = self.folder(path)
        folder.git("init", "--quiet")
        folder.git("symbolic-ref", "HEAD", "refs/heads/main")  # git before 2.28
        return folder

    def remote(self, name: str, files: Optional[Dict[str, str]] = None) -> str:
        """A repository on the server with one commit. Returns its address."""
        bare = os.path.join(self.server, name + ".git")
        os.makedirs(bare)
        Folder(bare).git("init", "--quiet", "--bare")
        Folder(bare).git("symbolic-ref", "HEAD", "refs/heads/main")
        seed = Folder(os.path.join(self.base, "seed-" + name))
        os.makedirs(seed.path)
        seed.git("init", "--quiet")
        for file, content in (files or {"README.md": "hello\n"}).items():
            seed.commit(file, content)
        seed.git("push", "--quiet", bare, "HEAD:refs/heads/main")
        return SERVER + name + ".git"

    def clone(self, name: str, path: str = "", *options: str) -> Folder:
        """A clone in the home folder. Creates the remote when it does not exist yet."""
        path = path or f"code/{name}"
        if not os.path.exists(os.path.join(self.server, name + ".git")):
            self.remote(name)
        full = os.path.join(self.home, *path.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        Folder(self.home).git("clone", "--quiet", *options, SERVER + name + ".git", full)
        return Folder(full)

    def clone_with(self, name: str, *ignored: str) -> Folder:
        """A clone in which git ignores the given patterns, with everything pushed."""
        folder = self.clone(name)
        folder.commit(".gitignore", "".join(pattern + "\n" for pattern in ignored))
        folder.git("push", "--quiet")
        return folder

    def on_server(self, name: str) -> Folder:
        """Somebody else's clone, to change the remote behind our back."""
        path = os.path.join(self.base, "colleague-" + name)
        if not os.path.exists(path):
            Folder(self.base).git("clone", "--quiet", SERVER + name + ".git", path)
        colleague = Folder(path)
        colleague.git("fetch", "--quiet", "--prune")
        return colleague

    # -- running marooned ----------------------------------------------------------

    def scan(self, *paths: str, **options) -> Scan:
        roots = [os.path.normpath(os.path.join(self.home, *path.split("/"))) for path in paths]
        return scan(roots or [self.home], **options)

    def marooned(self, *args: str) -> Tuple[int, str]:
        """Run the command line. Returns the exit code and everything that was printed."""
        out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", newline="\n", write_through=True)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = main(args)
            except SystemExit as stop:  # argparse stops this way
                code = int(stop.code or 0)
        return code, out.buffer.getvalue().decode()

    def short(self, path: str) -> str:
        """*path* relative to the home folder, with forward slashes."""
        return os.path.relpath(path, self.home).replace(os.sep, "/")
