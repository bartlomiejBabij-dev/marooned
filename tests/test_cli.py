"""The command line as you use it."""

import json
import os
import subprocess
import sys
import unittest

from marooned import __version__
from tests.world import Folder, WorldTest

SOURCE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")


class ReportTest(WorldTest):
    def furnish(self):
        api = self.clone("api")
        api.commit("a")
        api.git("checkout", "--quiet", "-b", "fix/login")
        api.commit("b")
        api.write("README.md", "edited\n")
        solo = self.repo("code/solo")
        solo.commit("a")
        solo.write("README.md", "x\n")
        solo.git("add", ".")
        solo.git("stash", "--quiet")
        self.clone_with("web", ".env").write(".env", "TOKEN=1\n")
        tool = self.folder("code/tool")
        tool.write("main.py")
        self.clone("clean")

    def test_everything_there_is_to_lose(self):
        self.furnish()
        code, output = self.marooned()
        self.assertEqual(code, 1)
        for text in (
            "1  repository no other machine has (1 commit)",
            "1  project that is not in git",
            "2  commits on 2 branches that no remote has",
            "1  uncommitted file in 1 repository",
            "1  stash from just now",
            "1  ignored file that only you have: .env",
            "~/code/solo  just now        no remote, 1 commit · 1 stash",
            "~/code/tool  just now        not in git · 1 file",
            "~/code/api  ",
            "fix/login +2 · main +1 · 1 uncommitted file",
            "marooned rescue ",
            "Checked 4 repositories in",
            "You could delete 1 of them and lose nothing: marooned safe",
            "Add --online to ask the remotes",
        ):
            with self.subTest(text):
                self.assertIn(text.replace("/", os.sep) if "~" in text else text, output)
        self.assertNotIn("\033", output)

    def test_quiet(self):
        self.assertEqual(self.marooned("--quiet"), (0, ""))
        self.furnish()
        code, output = self.marooned("--quiet")
        self.assertEqual((code, output.count("\n")), (1, 1))
        self.assertIn("2 commits on 2 branches that no remote has; 1 uncommitted file", output)

    def test_silence_is_only_an_answer_when_everything_was_checked(self):
        api = self.clone("api")
        api.git("remote", "add", "broken", "nonsense://git.example/api")
        self.assertEqual(self.marooned("--quiet"), (0, ""))
        code, output = self.marooned("--quiet", "--online")
        self.assertEqual(code, 2)
        self.assertIn("could not check 1 repository", output)
        code, output = self.marooned("--online")
        self.assertEqual(code, 2)
        self.assertIn("but see below", output)
        self.assertIn("No answer: ~", output)

    def test_one_repository_is_shown_in_detail(self):
        self.furnish()
        code, output = self.marooned(os.path.join(self.home, "code", "api"))
        self.assertEqual(code, 1)
        for text in ("fix/login  2 commits, just now", "Change b", "M README.md"):
            self.assertIn(text, output)

    def test_details(self):
        self.furnish()
        api = Folder(os.path.join(self.home, "code", "api"))
        os.remove(api.join("a"))
        api.write("new.txt")
        api.git("update-index", "--skip-worktree", "b")
        api.write("b", "hidden\n")
        _, output = self.marooned("--details")
        for text in (
            "D a",
            "M README.md",
            "? new.txt",
            "M b, hidden from git status",
            ".env",
            "Not in git at all",
            "just now: WIP on main",
        ):
            self.assertIn(text, output)

    def test_nothing_to_lose(self):
        self.clone("api")
        code, output = self.marooned()
        self.assertEqual(code, 0)
        self.assertIn("This repository has nothing that exists only on this machine", output)

    def test_empty_folder(self):
        code, output = self.marooned()
        self.assertEqual((code, output.strip()), (0, "No git repositories or projects found in ~"))

    def test_long_lists_are_cut_unless_you_want_everything(self):
        for number in range(15):
            self.repo(f"code/r{number:02}").commit("a")
        _, output = self.marooned()
        self.assertIn("and 5 more. See them all with --all", output)
        self.assertEqual(output.count("no remote, 1 commit"), 10)
        self.assertEqual(self.marooned("--all")[1].count("no remote, 1 commit"), 15)

    def test_nothing_is_skipped_in_silence(self):
        self.clone("ignored").git("config", "marooned.ignore", "true")
        tagged = self.clone("tagged")
        tagged.git("checkout", "--quiet", "--detach")
        tagged.commit("a")
        tagged.git("tag", "backup")
        tagged.git("checkout", "--quiet", "main")
        self.clone_with("data", "data").write("data/a.csv")
        self.clone("bare", "srv/bare.git", "--bare")
        broken = self.folder("code/broken")
        broken.write(".git/HEAD", "ref: refs/heads/main\n")
        self.repo("Dropbox/x")
        code, output = self.marooned()
        self.assertEqual(code, 2)
        for text in (
            "Not checked: 1 repository with marooned.ignore set",
            "Not counted: 1 tag in 1 repository that may exist only here",
            "ignored files that may be yours in 1 repository, such as ~/code/data/data/",
            "Not checked: ~/srv/bare.git: a bare clone. Add --online",
            "Not checked: ~/code/broken: ",
            "Not checked: ~/Dropbox, because a sync client copies it",
            "but see below",
        ):
            with self.subTest(text):
                self.assertIn(text, output.replace(os.sep, "/"))

    def test_next_command_looks_at_the_same_things(self):
        self.repo("my code/solo").commit("a")
        self.repo("my code/other").commit("a")
        folder = os.path.join(self.home, "my code")
        _, output = self.marooned(folder, "--exclude", "x*", "--hidden")
        rest = output.split("marooned rescue ")[1].split("\n")[0]
        self.assertIn("my code", rest)
        self.assertTrue(rest.endswith("--hidden --exclude 'x*'") or os.name == "nt", rest)

    def test_dropbox_is_only_suggested_when_there_is_one(self):
        self.repo("code/solo").commit("a")
        self.assertNotIn("Dropbox", self.marooned()[1])
        self.folder("Dropbox")
        self.assertIn(f"marooned rescue ~{os.sep}Dropbox\n", self.marooned()[1])


class JsonTest(WorldTest):
    def test_scan(self):
        self.clone("api").commit("a")
        self.clone("clean")
        self.clone("web").git("remote", "set-url", "origin", "https://ada:t0ken@git.example/web")
        code, output = self.marooned("--json")
        result = json.loads(output)
        self.assertEqual((code, result["marooned"], result["at_risk"]), (1, __version__, True))
        repos = {os.path.basename(repo["path"]): repo for repo in result["repos"]}
        self.assertEqual(repos["api"]["branches"][0]["commits"], 1)
        self.assertEqual(
            [repos[name]["safe_to_delete"] for name in ("api", "clean")], [False, True]
        )
        self.assertNotIn("t0ken", output)

    def test_safe(self):
        self.clone_with("data", "data").write("data/a.csv")
        code, output = self.marooned("safe", "--json")
        clone = json.loads(output)["clones"][0]
        self.assertEqual(
            (code, os.path.basename(clone["path"]), clone["doubts"]), (0, "data", ["data/"])
        )
        self.assertGreater(clone["bytes"], 0)


class SafeCommandTest(WorldTest):
    def test_safe(self):
        self.clone("api")
        self.clone_with("data", "data").write("data/a.csv")
        code, output = self.marooned("safe")
        self.assertEqual(code, 0)
        self.assertIn("You could delete this clone and lose nothing", output)
        self.assertIn("run this again with --online", output)
        self.assertIn("data/\n", output)
        self.assertNotIn("run this again", self.marooned("safe", "--online")[1])

    def test_nothing(self):
        self.assertIn("no clone that you can delete", self.marooned("safe")[1])


class RescueCommandTest(WorldTest):
    def test_there_and_back(self):
        solo = self.repo("code/solo")
        solo.commit("a")
        solo.write("b")
        code, output = self.marooned("rescue", os.path.join(self.home, "usb"))
        self.assertEqual(code, 0, output)
        self.assertIn("1 commit, 1 uncommitted file from 1 folder", output)
        self.assertIn("on the same disk as your code", output)
        folder = os.path.join(self.home, "usb", os.listdir(os.path.join(self.home, "usb"))[0])
        code, output = self.marooned("restore", folder, os.path.join(self.home, "new"))
        self.assertEqual(code, 0, output)
        self.assertEqual(
            Folder(os.path.join(self.home, "new", "code", "solo")).files(), solo.files()
        )
        self.assertEqual(self.marooned("restore", folder, os.path.join(self.home, "new"))[0], 1)

    def test_nothing_to_rescue(self):
        self.clone("api")
        code, output = self.marooned("rescue", os.path.join(self.home, "usb"))
        self.assertEqual((code, os.path.exists(os.path.join(self.home, "usb"))), (0, False))
        self.assertIn("nothing that exists only on this machine", output)

    def test_rescue_folder_is_not_found_by_the_next_scan(self):
        self.repo("code/solo").commit("a")
        before = len(self.scan().repos) + len(self.scan().projects)
        self.marooned("rescue", os.path.join(self.home, "usb"))
        self.assertEqual(len(self.scan().repos) + len(self.scan().projects), before)


class ArgumentsTest(WorldTest):
    def test_mistakes(self):
        file = Folder(self.home).write("file")
        for args, message in (
            (["nowhere"], "no such folder: nowhere"),
            ([file], "not a folder: "),
            (["rescue"], "required: DEST"),
            (["rescue", os.path.join(self.home, "no", "such")], "no such folder: "),
            (["rescue", self.home, "--max-size", "lots"], "must be a whole number of megabytes"),
            (["rescue", self.home, "--max-size", "0"], "at least 1"),
            (["restore", self.home, self.home], "not a rescue folder"),
            (["--no-such-option"], "unrecognized arguments"),
        ):
            with self.subTest(args):
                code, output = self.marooned(*args)
                self.assertEqual(code, 2)
                self.assertIn(message, output)
                self.assertNotIn("Traceback", output)

    def test_rescue_to_a_file(self):
        self.repo("code/solo").commit("a")
        code, output = self.marooned("rescue", Folder(self.home).write("file"))
        self.assertEqual(code, 2)
        self.assertIn("is a file, not a folder", output)

    def test_help_and_version(self):
        self.assertEqual(self.marooned("--version"), (0, f"marooned {__version__}\n"))
        for command in ([], ["safe"], ["rescue"], ["restore"]):
            code, output = self.marooned(*command, "--help")
            self.assertEqual(code, 0)
            self.assertIn("usage: marooned", output)

    def test_settings(self):
        for path in ("code/api", "code/forks/x", "other/y"):
            self.repo(path).commit("a")
        home = Folder(self.home)
        home.git("config", "--global", "--add", "marooned.root", "~/code")
        home.git("config", "--global", "--add", "marooned.exclude", "forks")
        repos = json.loads(self.marooned("--json")[1])["repos"]
        self.assertEqual([self.short(repo["path"]) for repo in repos], ["code/api"])

    def test_as_a_program(self):
        self.repo("code/solo").commit("a")
        env = {**os.environ, "PYTHONPATH": SOURCE}
        command = [sys.executable, "-m", "marooned"]
        done = subprocess.run([*command, "--quiet"], env=env, capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stderr), (1, ""))
        env["PYTHONIOENCODING"] = "ascii"  # an old terminal
        done = subprocess.run(command, env=env, capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stderr), (1, ""))
        self.assertIn("~", done.stdout)

    def test_color(self):
        self.repo("code/solo").commit("a")
        os.environ["FORCE_COLOR"] = "1"
        self.assertIn("\033[", self.marooned()[1])
        self.assertNotIn("\033[", self.marooned("--no-color")[1])

    @unittest.skipIf(sys.platform == "win32", "Windows has another error for this")
    def test_reader_that_stops_early(self):
        self.repo("code/solo").commit("a")
        env = {**os.environ, "PYTHONPATH": SOURCE}
        process = subprocess.Popen(
            [sys.executable, "-m", "marooned"],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )  # fmt: skip
        process.stdout.close()
        self.assertEqual(process.stderr.read(), b"")
        process.stderr.close()
        self.assertEqual(process.wait(), 2)
