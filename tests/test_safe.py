"""``marooned safe`` may miss a clone that you could delete, but never the other way round."""

import os
import shutil

from marooned.safe import deletable, disk_usage
from tests.world import Folder, WorldTest


class SafeTest(WorldTest):
    def safe(self, *paths, **options):
        """Clones that can go, as {path: doubts}."""
        clones = deletable(self.scan(*paths, **options))
        return {self.short(clone.repo.path): clone.doubts for clone in clones}

    def test_only_clean_clones_can_go(self):
        self.clone("clean")
        self.clone("commit").commit("a")
        self.clone("changed").write("README.md", "edited\n")
        self.clone("new").write("new.txt")
        self.clone_with("dotenv", ".env").write(".env", "TOKEN=1\n")
        stash = self.clone("stash")
        stash.write("README.md", "edited\n")
        stash.git("stash", "--quiet")
        self.repo("code/empty")
        self.repo("code/solo").commit("a")
        self.assertEqual(self.safe(), {"code/clean": []})

    def test_ignored_files_that_nobody_knows(self):
        folder = self.clone_with("api", "data", "notes.txt", "node_modules", "*.log")
        for name in ("data/a.csv", "notes.txt", "node_modules/x/index.js", "debug.log"):
            folder.write(name)
        self.assertEqual(self.safe(), {"code/api": ["data/", "notes.txt"]})

    def test_hidden_change(self):
        folder = self.clone("api")
        folder.git("update-index", "--skip-worktree", "README.md")
        folder.write("README.md", "my own settings\n")
        self.assertEqual(self.safe(), {})

    def test_tag(self):
        folder = self.clone("api")
        folder.commit("a")
        folder.git("tag", "backup")
        folder.git("reset", "--quiet", "--hard", "origin/main")
        self.assertEqual(self.safe(), {"code/api": ["tag backup"]})
        self.assertEqual(self.safe(online=True), {})

    def test_repository_inside(self):
        outer = self.clone_with("outer", "inner")
        inner = self.clone("inner", "code/outer/inner")
        self.assertEqual(self.safe(), {"code/outer": []})
        inner.commit("a")
        self.assertEqual(self.safe(), {})
        self.assertEqual(self.safe(exclude=["inner"]), {"code/outer": ["inner/"]})
        outer.write(".gitignore", "")
        outer.git("commit", "--quiet", "-am", "Do not ignore it")
        outer.git("push", "--quiet")
        self.assertEqual(self.safe(), {})

    def test_submodule_is_a_part_of_its_parent(self):
        api = self.clone("api")
        api.git("submodule", "--quiet", "add", self.remote("lib"), "lib")
        api.git("commit", "--quiet", "-m", "Add lib")
        api.git("push", "--quiet")
        self.assertEqual(self.safe(), {"code/api": []})
        Folder(api.join("lib")).write("new.txt")
        self.assertEqual(self.safe(), {})

    def test_worktree(self):
        api = self.clone("api")
        side = Folder(os.path.join(self.home, "side"))
        api.git("worktree", "add", "--quiet", "-b", "side", side.path)
        self.assertEqual(self.safe(), {"code/api": []})
        side.write("new.txt")
        self.assertEqual(self.safe(), {})

    def test_clone_that_another_one_needs(self):
        api = self.clone("api")
        self.folder("other")
        Folder(self.home).git("clone", "--quiet", "--shared", api.path, "other/api")
        copy = Folder(os.path.join(self.home, "other", "api"))
        copy.git("remote", "set-url", "origin", "https://git.example/api.git")
        self.assertEqual(self.safe(), {"other/api": []})

    def test_home_folder(self):
        self.remote("dots")
        home = Folder(self.home)
        home.git("init", "--quiet")
        home.git("remote", "add", "origin", "https://git.example/dots.git")
        home.write(".gitignore", "*\n")
        home.git("fetch", "--quiet")
        home.git("reset", "--quiet", "--hard", "origin/main")
        self.assertEqual(self.safe(), {})

    def test_hidden_folders_belong_to_some_program(self):
        self.clone("dotfiles", ".dotfiles")
        self.clone("nvim", ".config/nvim")
        self.assertEqual(self.safe(), {})

    def test_operation_in_progress(self):
        self.clone("api").git("bisect", "start")
        self.assertEqual(self.safe(), {})

    def test_remote_that_does_not_answer(self):
        self.clone("api").git("remote", "add", "x", "nonsense://git.example/x")
        self.assertEqual(self.safe(), {"code/api": []})
        self.assertEqual(self.safe(online=True), {})

    def test_remote_that_is_gone(self):
        self.clone("api")
        shutil.move(os.path.join(self.server, "api.git"), os.path.join(self.server, "moved.git"))
        self.assertEqual(self.safe(), {"code/api": []})
        self.assertEqual(self.safe(online=True), {})

    def test_marooned_ignore(self):
        self.clone("api").git("config", "marooned.ignore", "true")
        self.assertEqual(self.safe(), {})

    def test_disk_usage(self):
        api = self.clone("api")
        before = disk_usage(api.path)
        api.write("big.bin", "x" * 1_000_000)
        self.assertGreater(disk_usage(api.path), before + 900_000)
