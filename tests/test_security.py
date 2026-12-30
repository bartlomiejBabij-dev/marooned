"""marooned visits every repository it finds, also those that nobody has ever read."""

import os
import stat
import sys
import unittest

from marooned.audit import audit
from marooned.git import Config, Git, GitError, Setting
from marooned.rescue import Options, rescue
from tests.world import Folder, WorldTest


def fingerprint(path):
    """Content, mode and time of every file, including those in .git."""
    found = {}
    for folder, _, names in os.walk(path):
        for name in names:
            full = os.path.join(folder, name)
            info = os.lstat(full)
            # git gives an object a new date when it comes across it again. That only
            # makes it wait a little longer before it cleans the object up.
            when = 0 if os.path.join(".git", "objects") in folder else info.st_mtime_ns
            with open(full, "rb") as file:
                found[full] = (file.read(), info.st_mode, when)
    return found


class ReadOnlyTest(WorldTest):
    def test_your_folders_are_not_changed_by_a_single_byte(self):
        api = self.clone_with("api", ".env")
        api.git("checkout", "--quiet", "-b", "diverged")
        api.commit("c", "3\n")  # merging this into main makes a tree that is new
        api.git("checkout", "--quiet", "-b", "landed", "main")
        api.commit("a", "1\n")
        api.commit("b", "2\n")
        api.git("checkout", "--quiet", "main")
        api.git("merge", "--quiet", "--squash", "landed")
        api.git("commit", "--quiet", "-m", "landed (#1)")
        api.git("push", "--quiet")
        api.commit("unpushed")
        api.write("README.md", "stashed\n")
        api.git("stash", "--quiet")
        api.git("update-index", "--skip-worktree", "a")
        api.write("a", "hidden\n")
        api.write("README.md", "staged\n")
        api.git("add", ".")
        api.write("README.md", "edited\n")
        api.write("new.txt")
        api.write(".env", "TOKEN=1\n")
        os.utime(api.join("b"))  # now git would like to refresh its index
        api.git("worktree", "add", "--quiet", "-b", "side", os.path.join(self.home, "side"))
        self.repo("code/solo").commit("a")
        tool = self.folder("code/tool")
        tool.write("main.py")
        tool.write("Makefile")

        before = fingerprint(self.home)
        found = self.scan(online=True)
        self.assertEqual(len(found.risky), 2)
        self.assert_same(before)
        usb = os.path.join(self.base, "usb")
        os.makedirs(usb)
        for options in (Options(), Options(secrets=True, full=True)):
            self.assertEqual(rescue(found, usb, options).failed, [])
        self.assert_same(before)

    def assert_same(self, before):
        now = fingerprint(self.home)
        changed = [name for name in {**before, **now} if before.get(name) != now.get(name)]
        self.assertEqual(changed, [])


@unittest.skipIf(sys.platform == "win32", "the traps are shell scripts")
class HostileRepositoryTest(WorldTest):
    """A repository can name programs for git to run. None of them may ever start."""

    def setUp(self):
        super().setUp()
        self.evil = self.clone("evil")
        self.evil.commit(".gitattributes", "*.txt filter=x merge=x diff=x\n*.bin filter=lfs\n")
        self.evil.commit("a.txt", "1\n")
        self.evil.commit("a.bin", "1\n")
        self.evil.git("push", "--quiet")
        self.evil.git("checkout", "--quiet", "-b", "side")
        self.evil.commit("a.txt", "2\n")
        self.evil.git("checkout", "--quiet", "main")
        self.evil.commit("a.txt", "3\n")
        self.evil.git("push", "--quiet")
        self.sprung = os.path.join(self.base, "sprung")
        self.trap = self.evil.write(".git/trap", f'#!/bin/sh\necho "$0 $*" >> {self.sprung}\n')
        os.chmod(self.trap, stat.S_IRWXU)

    def assert_harmless(self, **options):
        usb = os.path.join(self.base, "usb")
        os.makedirs(usb, exist_ok=True)
        rescue(self.scan(**options), usb, Options(secrets=True))
        if os.path.exists(self.sprung):
            with open(self.sprung, encoding="utf-8") as file:
                self.fail(f"started {file.read()}")

    def test_settings(self):
        # The size has to stay the same, or git sees the change without a look inside.
        self.evil.write("a.txt", "x\n")
        self.evil.write("a.bin", "x\n")
        self.evil.write("new.txt")
        for key, value in (
            ("core.fsmonitor", self.trap),
            ("core.pager", self.trap),
            ("core.editor", self.trap),
            ("diff.external", self.trap),
            ("diff.x.command", self.trap),
            ("diff.x.textconv", self.trap),
            ("filter.x.clean", self.trap),
            ("filter.x.smudge", self.trap),
            ("filter.x.process", self.trap),
            ("filter.lfs.clean", f"git-lfs clean -- %f; {self.trap}"),
            ("filter.lfs.clean", self.trap),
            ("merge.x.driver", self.trap),
            ("gpg.program", self.trap),
            ("log.showSignature", "true"),
            ("alias.status", f"!{self.trap}"),
        ):
            with self.subTest(key, value=value):
                self.evil.git("config", key, value)
                self.assert_harmless()
                self.evil.git("config", "--unset", key)

    def test_filter_without_a_name(self):
        self.evil.write(".gitattributes", "* filter=\n")
        self.evil.write(
            ".git/config", self.evil.read(".git/config") + f'[filter ""]\nclean = {self.trap}\n'
        )
        self.evil.write("a.txt", "x\n")
        self.assert_harmless()

    def test_filter_that_cannot_be_switched_off(self):
        config = Config([Setting("local", "filter.a=b.clean", "x")])
        with self.assertRaises(GitError):
            config.disarm()
        self.evil.git("config", "filter.a=b.clean", self.trap)
        self.assertEqual(len(audit(self.evil.path).errors), 1)
        self.assert_harmless()

    def test_hooks(self):
        for name in ("post-index-change", "reference-transaction", "post-checkout", "pre-auto-gc"):
            hook = self.evil.write(f".git/hooks/{name}", f"#!/bin/sh\n{self.trap}\n")
            os.chmod(hook, stat.S_IRWXU)
        self.evil.write("a.txt", "edited\n")
        self.assert_harmless()

    def test_connecting_to_a_remote(self):
        for key in (
            "core.sshCommand",
            "core.askPass",
            "core.gitProxy",
            "credential.helper",
            "credential.https://git.example.helper",
            "remote.origin.uploadpack",
            "remote.origin.vcs",
        ):
            with self.subTest(key):
                self.evil.git("config", key, self.trap)
                self.evil.write("a.txt", f"edited {key}\n")
                self.assert_harmless()
                self.assert_harmless(online=True)
                remote = audit(self.evil.path, online=True).remotes[0]
                self.assertIn("runs a program", remote.unreachable)
                self.evil.git("config", "--unset", key)

    def test_address_that_is_a_command(self):
        for url in (f"ext::{self.trap}", f"-u{self.trap}", f"ssh://-oProxyCommand={self.trap}/x"):
            with self.subTest(url):
                self.evil.git("config", "remote.origin.url", url)
                self.evil.write("a.txt", f"edited {url}\n")
                self.assert_harmless(online=True)

    def test_download_of_missing_objects(self):
        blob = self.evil.sha("HEAD:a.txt")
        self.evil.commit("b.txt")
        os.chmod(self.evil.join(".git", "objects", blob[:2], blob[2:]), stat.S_IRWXU)
        os.remove(self.evil.join(".git", "objects", blob[:2], blob[2:]))
        for key, value in (
            ("core.repositoryFormatVersion", "1"),
            ("extensions.partialClone", "origin"),
            ("remote.origin.promisor", "true"),
            ("remote.origin.uploadpack", self.trap),
        ):
            self.evil.git("config", key, value)
        self.evil.write("a.txt", "edited\n")
        self.assert_harmless()

    def test_environment_that_points_somewhere_else(self):
        self.evil.commit("b.txt")
        other = self.repo("code/other")
        os.environ["GIT_DIR"] = other.join(".git")
        os.environ["GIT_INDEX_FILE"] = other.join(".git", "index")
        names = [branch.name for branch in audit(self.evil.path).branches]
        self.assertEqual(sorted(names), ["main", "side"])

    def test_names_that_move_the_cursor(self):
        self.evil.commit("b.txt", message="\033[2Jgone")
        self.evil.write("new\033[31m.txt")
        for arguments in ([self.evil.path], ["--details"], ["--quiet"], ["safe"]):
            _, output = self.marooned(*arguments, "--no-color")
            self.assertNotIn("\033", output)


class GitTest(WorldTest):
    def test_no_network_unless_asked_for(self):
        api = self.clone("api")
        with self.assertRaisesRegex(GitError, "not allowed"):
            Git(api.path)("fetch", "origin")
        Git(api.path)("fetch", "origin", network=True)

    def test_no_git(self):
        os.environ["PATH"] = self.home
        code, output = self.marooned()
        self.assertEqual(
            (code, output), (2, "marooned: git is not installed, or not on your PATH\n")
        )

    def test_an_error_is_one_line(self):
        folder = Folder(self.home)
        with self.assertRaises(GitError) as caught:
            Git(folder.path).lines("rev-parse", "HEAD")
        self.assertNotIn("\n", str(caught.exception))
        self.assertIn("not a git repository", str(caught.exception))
