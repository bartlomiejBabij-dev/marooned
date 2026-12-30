"""Save everything, throw the machine away, and get everything back."""

import json
import os
import re
import subprocess
import sys
import unittest
from unittest import mock

from marooned.rescue import BUILT, SECRET, TOO_BIG, Options, RescueError, rescue
from marooned.restore import restore
from tests.world import SERVER, Folder, WorldTest, git_version


class RescueTest(WorldTest):
    def setUp(self):
        super().setUp()
        self.usb = os.path.join(self.base, "usb")
        os.makedirs(self.usb)
        self.new = os.path.join(self.base, "new-machine")

    def rescue(self, *paths, **options):
        result = rescue(self.scan(*paths), self.usb, Options(**options))
        self.assertEqual([entry.error for entry in result.failed], [])
        return result

    def restore(self, result):
        """Restore to an empty folder. Returns a function that gives the restored folders."""
        restored = restore(result.folder, self.new)
        self.assertEqual([each.error for each in restored if each.error], [])
        self.notes = [note for each in restored for note in each.notes]
        return lambda path: Folder(os.path.join(self.new, *path.split("/")))

    def left_out(self, result):
        """What was not saved, as {path: reason}."""
        everything = [item for entry in result.entries for item in entry.left_out]
        return {path.replace(os.sep, "/"): reason for path, reason in everything}


class RoundTripTest(RescueTest):
    def test_branches_and_changes(self):
        api = self.clone("api")
        api.commit("kept.txt")
        api.commit("deleted.txt")
        api.git("push", "--quiet")
        api.git("checkout", "--quiet", "-b", "fix/login")
        api.commit("a.txt")
        api.git("checkout", "--quiet", "-b", "next/step")
        api.commit("b c.txt", "ünï côdé\n", "Sëcond step")
        api.write("README.md", "edited\r\nwith two\nkinds of line\r\n")
        api.write("new/ünï côdé.txt")
        os.remove(api.join("deleted.txt"))
        result = self.rescue()
        back = self.restore(result)("code/api")
        self.assertEqual(back.files(), api.files())
        self.assertEqual(back.changes(), api.changes())
        self.assertEqual(back.git("log", "--oneline", "HEAD"), api.git("log", "--oneline", "HEAD"))
        self.assertEqual(back.sha("fix/login"), api.sha("fix/login"))
        self.assertEqual(back.git("symbolic-ref", "HEAD"), "refs/heads/next/step")
        self.assertEqual(back.git("config", "remote.origin.url"), SERVER + "api.git")
        self.assertEqual(back.git("for-each-ref", "refs/marooned"), "")
        self.assertEqual(back.git("fsck", "--no-dangling", "--no-progress"), "")

    def test_repository_without_a_remote(self):
        solo = self.repo("code/solo")
        solo.commit("a.txt")
        solo.git("tag", "-a", "v1", "-m", "Release")
        solo.git("checkout", "--quiet", "-b", "other")
        solo.commit("b.txt")
        solo.git("notes", "add", "-m", "remember this")
        solo.git("checkout", "--quiet", "--detach")
        solo.commit("c.txt")
        back = self.restore(self.rescue())("code/solo")
        for name in ("HEAD", "main", "other", "refs/tags/v1", "refs/notes/commits"):
            self.assertEqual(back.sha(name), solo.sha(name), name)
        self.assertEqual(back.git("rev-parse", "--abbrev-ref", "HEAD"), "HEAD")
        self.assertEqual(back.files(), solo.files())

    def test_repository_without_a_commit(self):
        new = self.repo("code/new")
        new.write("main.py")
        new.git("add", ".")
        new.write("other.py")
        back = self.restore(self.rescue())("code/new")
        self.assertEqual(back.files(), new.files())
        self.assertEqual(back.changes(), ["main.py", "other.py"])
        self.assertEqual(back.git("symbolic-ref", "HEAD"), "refs/heads/main")

    def test_stashes(self):
        api = self.clone("api")
        for text in ("one", "two"):
            api.write("README.md", text + "\n")
            api.write(f"{text}.txt")
            api.git("stash", "push", "--quiet", "--include-untracked", "-m", f"idea: {text}")
        back = self.restore(self.rescue())("code/api")
        self.assertEqual(back.git("stash", "list"), api.git("stash", "list"))
        back.git("stash", "pop", "--quiet")
        self.assertEqual((back.read("README.md"), back.read("two.txt")), ("two\n", "content\n"))

    def test_project_that_was_not_in_git(self):
        tool = self.folder("code/my tool")
        tool.write("main.py", "print(1)\r\n")
        tool.write("package.json", "{}\n")
        tool.write(".gitattributes", "* text eol=crlf\n")
        tool.write("node_modules/x/index.js")
        result = self.rescue()
        back = self.restore(result)("code/my tool")
        expected = {name: v for name, v in tool.files().items() if "node_modules" not in name}
        self.assertEqual(back.files(), expected)
        self.assertFalse(os.path.exists(back.join(".git")))

    def test_worktrees(self):
        api = self.clone("api")
        side = Folder(os.path.join(self.home, "code", "side trip"))
        api.git("worktree", "add", "--quiet", "-b", "side", side.path)
        side.commit("a.txt")
        side.write("new.txt", "from the side\n")
        back = self.restore(self.rescue())("code/api")
        self.assertEqual(back.sha("side"), api.sha("side"))
        self.assertEqual(back.changes(), [])
        self.assertEqual(back.git("show", "rescued/changes-1-side-trip:new.txt"), "from the side")
        self.assertEqual(self.notes, ["on branch rescued/changes-1-side-trip"])

    def test_detached_head_of_a_worktree(self):
        api = self.clone("api")
        side = Folder(os.path.join(self.home, "side"))
        api.git("worktree", "add", "--quiet", "--detach", side.path)
        side.commit("a.txt")
        back = self.restore(self.rescue())("code/api")
        self.assertEqual(back.sha("rescued/detached-0"), side.sha())

    def test_changes_that_git_was_told_to_overlook(self):
        api = self.clone("api")
        api.git("update-index", "--skip-worktree", "README.md")
        api.write("README.md", "my own settings\n")
        back = self.restore(self.rescue())("code/api")
        self.assertEqual(back.read("README.md"), "my own settings\n")

    @unittest.skipIf(sys.platform == "win32", "Windows has no such modes, links and names")
    def test_modes_links_and_strange_names(self):
        for make in (self.repo, self.folder):
            path = "code/" + make.__name__
            with self.subTest(path):
                folder = make(path)
                folder.write("main.py")
                os.chmod(folder.write("Makefile"), 0o755)
                os.symlink("main.py", folder.join("link"))
                os.symlink("missing", folder.join("broken"))
                os.symlink("..", folder.join("up"))
                for name in ('quo"te', "new\nline", "-dash", " space ", "*", "[a]"):
                    folder.write(name)
        back = self.restore(self.rescue())
        for path in ("code/repo", "code/folder"):
            self.assertEqual(back(path).files(), Folder(os.path.join(self.home, path)).files())

    def test_repository_inside_a_repository(self):
        outer = self.repo("code/outer")
        outer.commit("a.txt")
        inner = self.repo("code/outer/a/inner")
        inner.commit("b.txt")
        tool = self.folder("code/tool")
        tool.write("main.py")
        tool.write("Makefile")
        self.repo("code/tool/lib").commit("c.txt")
        back = self.restore(self.rescue())
        for path in ("code/outer", "code/outer/a/inner", "code/tool", "code/tool/lib"):
            self.assertEqual(back(path).files(), Folder(os.path.join(self.home, path)).files())

    def test_submodule(self):
        api = self.clone("api")
        api.git("submodule", "--quiet", "add", self.remote("lib"), "lib")
        api.git("commit", "--quiet", "-m", "Add lib")
        api.git("push", "--quiet")
        lib = Folder(api.join("lib"))
        lib.commit("a.txt")
        lib.write("new.txt")
        api.write("README.md", "edited\n")
        back = self.restore(self.rescue())
        self.assertEqual(back("code/api/lib").files(), lib.files())
        self.assertEqual(back("code/api").read("README.md"), "edited\n")

    def test_shallow_and_partial_clones(self):
        self.remote("api")
        theirs = self.on_server("api")
        for name in ("one.txt", "two.txt", "three.txt"):
            theirs.commit(name)
        theirs.git("push", "--quiet")
        Folder(os.path.join(self.server, "api.git")).git("config", "uploadpack.allowFilter", "true")
        shallow = self.clone("api", "code/shallow", "--depth", "1")
        partial = self.clone("api", "code/partial", "--filter=blob:none", "--no-checkout")
        partial.git("checkout", "--quiet", "main")
        for clone in (shallow, partial):
            clone.commit("mine.txt")
            clone.write("new.txt")
        back = self.restore(self.rescue())
        for path, clone in (("code/shallow", shallow), ("code/partial", partial)):
            self.assertEqual(back(path).files(), clone.files())
            self.assertEqual(back(path).sha(), clone.sha())

    def test_line_endings(self):
        api = self.clone("api")
        api.git("config", "core.autocrlf", "true")
        api.write("README.md", "hello\r\nworld\r\n")
        api.write("new.txt", "a\r\nb\r\n")
        entry = self.rescue().saved[0]
        bundle = os.path.join(self.usb, os.listdir(self.usb)[0], entry.folder, "repo.bundle")
        api.git("fetch", "--quiet", bundle, "refs/marooned/changes/0")
        self.assertEqual(api.git("cat-file", "-p", "FETCH_HEAD:new.txt"), "a\nb")

    def test_sha256(self):
        if git_version() < (2, 29):
            self.skipTest("this git cannot make one")
        solo = self.folder("code/solo")
        solo.git("init", "--quiet", "--object-format=sha256")
        solo.commit("a.txt")
        solo.write("new.txt")
        back = self.restore(self.rescue())("code/solo")
        self.assertEqual((back.sha(), back.files()), (solo.sha(), solo.files()))

    def test_git_lfs(self):
        content = b"a big picture\n"
        oid = "a" * 64
        pointer = f"version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize 14\n"
        api = self.clone("api")
        api.commit("picture.psd", pointer)
        store = os.path.join(".git", "lfs", "objects", "aa", "aa", oid)
        os.makedirs(os.path.dirname(api.join(store)))
        with open(api.join(store), "wb") as file:
            file.write(content)
        back = self.restore(self.rescue())("code/api")
        with open(back.join(store), "rb") as file:
            self.assertEqual(file.read(), content)

    def test_files_are_saved_as_they_are_on_disk(self):
        """A new Git LFS file has to be in the bundle itself: its pointer saves nothing."""
        api = self.clone("api")
        api.commit(".gitattributes", "*.psd filter=lfs\n")
        api.git("push", "--quiet")
        self.write_config('[filter "lfs"]\n\tclean = sed s/.*/pointer/\n\tsmudge = cat\n')
        api.write("picture.psd", "a big picture\n")
        back = self.restore(self.rescue())("code/api")
        self.assertEqual(back.read("picture.psd"), "a big picture\n")

    def test_without_a_name_in_the_git_configuration(self):
        api = self.clone("api")
        api.write("new.txt")
        path = os.path.join(self.home, ".gitconfig")
        with open(path, encoding="utf-8") as file:
            text = file.read()
        with open(path, "w", encoding="utf-8") as file:
            file.write(re.sub(r"\[user\]\n.*\n.*\n", "[user]\n\tuseConfigOnly = true\n", text))
        back = self.restore(self.rescue())("code/api")
        self.assertEqual(back.changes(), ["new.txt"])


class ByHandTest(RescueTest):
    @unittest.skipIf(sys.platform == "win32", "the commands are for a POSIX shell")
    def test_the_commands_in_the_readme_work(self):
        api = self.clone("api")
        api.git("checkout", "--quiet", "-b", "it's-here")
        api.commit("a.txt")
        api.write("README.md", "stashed\n")
        api.git("stash", "push", "--quiet", "-m", "it's an idea")
        api.write("README.md", "edited\n")
        api.write("new.txt")
        side = Folder(os.path.join(self.home, "side"))
        api.git("worktree", "add", "--quiet", "--detach", side.path)
        side.commit("side.txt")
        side.write("side-new.txt")
        solo = self.repo("code/solo repo")
        solo.commit("b.txt")
        solo.write("c.txt")
        new = self.repo("code/new")
        new.write("d.txt")
        tool = self.folder("code/tool")
        tool.write("main.py")
        tool.write("Makefile")

        result = self.rescue()
        with open(os.path.join(result.folder, "README.md"), encoding="utf-8") as file:
            commands = [line[4:] for line in file if line.startswith("    ")][1:]
        done = subprocess.run(
            ["sh", "-e", "-c", "".join(commands)], cwd=result.folder, capture_output=True, text=True
        )
        self.assertEqual(done.returncode, 0, done.stderr)

        def back(name):
            return Folder(os.path.join(result.folder, "restored", name))

        self.assertEqual(back("api").files(), api.files())
        self.assertEqual(back("api").changes(), api.changes())
        self.assertEqual(back("api").git("symbolic-ref", "--short", "HEAD"), "it's-here")
        self.assertEqual(back("api").git("stash", "list"), api.git("stash", "list"))
        self.assertEqual(back("api").sha("rescued/detached-0"), side.sha())
        self.assertIn(
            "side-new.txt", back("api").git("ls-tree", "--name-only", "rescued/changes-1-side")
        )
        self.assertEqual(back("solo-repo").files(), solo.files())
        self.assertEqual(back("solo-repo").changes(), ["c.txt"])
        self.assertEqual(back("new").files(), new.files())
        self.assertEqual(back("tool").files(), tool.files())


class LeftOutTest(RescueTest):
    def test_secrets_stay_behind_unless_you_ask_for_them(self):
        api = self.clone_with("api", ".env", "certs")
        api.write(".env", "TOKEN=1\n")
        api.write("certs/server.pem")
        api.write("prod.env", "TOKEN=2\n")  # new, and not ignored
        api.write("README.md", "edited\n")
        tool = self.folder("code/tool")
        tool.write("main.py")
        tool.write("Makefile")
        tool.write(".env", "TOKEN=3\n")
        secrets = ["~/code/api/.env", "~/code/api/certs", "~/code/api/prod.env", "~/code/tool/.env"]
        result = self.rescue()
        self.assertEqual(self.left_out(result), dict.fromkeys(secrets, SECRET))
        for path, _, names in os.walk(result.folder):
            for name in names:
                with open(os.path.join(path, name), "rb") as file:
                    self.assertNotIn(b"TOKEN=", file.read())

        result = self.rescue(secrets=True)
        self.assertEqual(self.left_out(result), {})
        back = self.restore(result)
        self.assertEqual(back("code/api").files(), api.files())
        self.assertEqual(back("code/tool").files(), tool.files())

    def test_password_in_the_address_of_a_remote(self):
        api = self.clone("api")
        self.write_config(
            f'[url "{self.server.replace(os.sep, "/")}/"]\n'
            "\tinsteadOf = https://ada:t0ken@git.example/\n"
        )
        api.git("remote", "set-url", "origin", "https://ada:t0ken@git.example/api.git")
        api.commit("a.txt")
        result = self.rescue()
        self.assertEqual(self.left_out(result), {"~/code/api/.git/config": SECRET})
        for name in ("manifest.json", "README.md"):
            with open(os.path.join(result.folder, name), encoding="utf-8") as file:
                self.assertNotIn("t0ken", file.read())
        self.assertEqual(self.restore(result)("code/api").sha(), api.sha())

    def test_big_files(self):
        api = self.clone("api")
        api.write("big.bin", "x" * 2000)
        api.write("small.txt")
        result = self.rescue(max_size=1000)
        self.assertEqual(self.left_out(result), {"~/code/api/big.bin": TOO_BIG})
        self.assertEqual(self.restore(result)("code/api").changes(), ["small.txt"])

    def test_build_output_of_a_project(self):
        tool = self.folder("code/tool")
        for name in ("main.py", "Makefile", "build/out.o"):
            tool.write(name)
        self.assertEqual(self.left_out(self.rescue()), {"~/code/tool/build": BUILT})

    def test_nothing_but_a_secret(self):
        self.clone_with("api", ".env").write(".env", "TOKEN=1\n")
        result = self.rescue()
        self.assertEqual(result.saved, [])
        self.assertEqual(sorted(os.listdir(result.folder)), ["README.md", "manifest.json"])
        self.assertEqual(restore(result.folder, self.new), [])

    def test_encrypted_files_are_secrets(self):
        api = self.clone("api")
        api.commit(".gitattributes", "keys.txt filter=git-crypt\n")
        api.git("push", "--quiet")
        self.write_config('[filter "git-crypt"]\n\tclean = cat\n\tsmudge = cat\n')
        api.write("keys.txt", "readable on disk\n")
        api.write("other.txt")
        self.assertEqual(self.left_out(self.rescue()), {"~/code/api/keys.txt": SECRET})


class FolderTest(RescueTest):
    def test_only_what_the_remote_lacks_is_saved(self):
        api = self.clone("api")
        api.commit("big.bin", "".join(f"{number}\n" for number in range(100_000)))
        api.git("push", "--quiet")
        api.commit("small.txt")
        thin, full = self.rescue(), self.rescue(full=True)
        self.assertLess(thin.size * 10, full.size)
        entry = full.entries[0]
        self.assertEqual((thin.entries[0].clone, entry.clone), ("origin", ""))
        os.rename(os.path.join(self.server, "api.git"), os.path.join(self.server, "moved.git"))
        self.assertEqual(self.restore(full)("code/api").files(), api.files())

    def test_names_of_the_folders(self):
        for path in ("a/api", "b/API", "c d/api", "../elsewhere/api"):
            self.repo(path).commit("x")
        folders = sorted(entry.folder for entry in self.rescue(".", "../elsewhere").entries)
        self.assertEqual(folders, ["a-api", "api", "b-API", "c-d-api"])

    def test_two_rescues_in_the_same_minute(self):
        self.repo("code/solo").commit("a")
        folders = {self.rescue().folder for _ in range(3)}
        self.assertEqual(len(folders), 3)
        self.assertEqual(
            {os.path.basename(folder) for folder in folders}, set(os.listdir(self.usb))
        )

    def test_one_failure_does_not_stop_the_others(self):
        self.repo("code/good").commit("a")
        bad = self.repo("code/bad")
        bad.commit("a", "unique content\n")
        blob = bad.sha("HEAD:a")
        path = bad.join(".git", "objects", blob[:2], blob[2:])
        os.chmod(path, 0o600)
        os.remove(path)
        result = rescue(self.scan(), self.usb)
        self.assertEqual([entry.folder for entry in result.saved], ["good"])
        self.assertEqual([entry.folder for entry in result.failed], ["bad"])
        restored = {
            self.shorter(each.path): bool(each.error) for each in restore(result.folder, self.new)
        }
        self.assertEqual(restored, {"code/bad": True, "code/good": False})

    def shorter(self, path):
        return os.path.relpath(path, self.new).replace(os.sep, "/")

    def test_nothing_is_left_behind_when_the_disk_is_full(self):
        self.repo("code/solo").commit("a")
        full = mock.patch("marooned.rescue.json.dump", side_effect=OSError(28, "No space left"))
        with full, self.assertRaisesRegex(RescueError, "No space left"):
            rescue(self.scan(), self.usb)
        self.assertEqual(os.listdir(self.usb), [])

    @unittest.skipIf(sys.platform == "win32", "Windows has no such modes")
    def test_nobody_else_can_read_the_folder(self):
        self.repo("code/solo").commit("a")
        self.assertEqual(os.stat(self.rescue().folder).st_mode & 0o077, 0)


class RestoreTest(RescueTest):
    def test_existing_work_is_never_overwritten(self):
        self.repo("code/solo").commit("a")
        result = self.rescue()
        there = Folder(self.new)
        there.write("code/solo/precious.txt")
        restored = restore(result.folder, self.new)
        self.assertIn("left alone", restored[0].error)
        self.assertEqual(os.listdir(there.join("code", "solo")), ["precious.txt"])

    def test_manifest_that_points_outside_of_the_folder(self):
        self.repo("code/solo").commit("a")
        result = self.rescue()
        path = os.path.join(result.folder, "manifest.json")
        with open(path, encoding="utf-8") as file:
            manifest = json.load(file)
        for key, value in (("path", "../../evil"), ("folder", "../evil")):
            with self.subTest(key):
                changed = {**manifest, "entries": [{**manifest["entries"][0], key: value}]}
                with open(path, "w", encoding="utf-8") as file:
                    json.dump(changed, file)
                self.assertIn("left alone", restore(result.folder, self.new)[0].error)
        self.assertFalse(os.path.exists(os.path.join(self.base, "evil")))

    def test_not_a_rescue_folder(self):
        with self.assertRaisesRegex(RescueError, "not a rescue folder"):
            restore(self.usb, self.new)
        for text in ("", "[]", "{}", '{"format": 99, "entries": []}'):
            with self.subTest(text), self.assertRaises(RescueError):
                Folder(self.usb).write("manifest.json", text)
                restore(self.usb, self.new)

    def test_only_an_ignored_file(self):
        api = self.clone_with("api", ".env")
        api.write(".env", "TOKEN=1\n")
        back = self.restore(self.rescue(secrets=True))("code/api")
        self.assertEqual(back.files(), api.files())
        self.assertEqual(back.git("config", "remote.origin.url"), SERVER + "api.git")
