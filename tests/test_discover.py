"""Which folders are looked at, and which are left alone."""

import os
import sys
import unittest

from marooned.discover import Excludes, project_files
from tests.world import Folder, WorldTest


class DiscoverTest(WorldTest):
    def found(self, *paths, **options):
        """Paths of the repositories and of the projects that are not in git."""
        result = self.scan(*paths, **options)
        self.assertEqual([repo.errors for repo in result.repos if repo.errors], [])
        repos = sorted(self.short(repo.path) for repo in result.repos)
        return repos, sorted(self.short(project.path) for project in result.projects)

    def project(self, path):
        folder = self.folder(path)
        folder.write("pyproject.toml")
        folder.write("main.py")
        return folder

    # -- repositories ----------------------------------------------------------

    def test_repositories_everywhere(self):
        for path in ("api", "code/web", "a/b/c/d/deep", "code/web/inner"):
            self.repo(path)
        self.repo("srv").git("clone", "--quiet", "--bare", ".", "../srv.git")
        everything = ["a/b/c/d/deep", "api", "code/web", "code/web/inner", "srv", "srv.git"]
        self.assertEqual(self.found(), (everything, []))
        self.assertEqual(self.found("code"), (["code/web", "code/web/inner"], []))

    def test_folders_of_tools_are_skipped(self):
        self.repo("code/api").write(".gitignore", "node_modules\ndist\n")
        for path in (
            "code/api/node_modules/x",
            "code/api/dist/x",
            "go/pkg/mod/x",
            "Library/x",
            "Music/x",
            ".oh-my-zsh",
            ".cache/x",
            "code/.venv/src/x",
        ):
            self.repo(path)
        self.assertEqual(self.found(), (["code/api"], []))

    def test_build_is_a_fine_name_for_your_own_folder(self):
        self.repo("build/api")
        self.assertEqual(self.found(), (["build/api"], []))

    def test_hidden_folders(self):
        for path in (".dotfiles", ".config/nvim", ".local/share/chezmoi", ".secret/x"):
            self.repo(path)
        usual = [".config/nvim", ".dotfiles", ".local/share/chezmoi"]
        self.assertEqual(self.found(), (usual, []))
        self.assertEqual(self.found(hidden=True), (sorted([*usual, ".secret/x"]), []))

    def test_git_finds_what_hides_inside_of_a_repository(self):
        api = self.repo("code/api")
        self.repo("code/api/.agent/worktrees/deep/x")
        self.assertEqual(self.found(), (["code/api", "code/api/.agent/worktrees/deep/x"], []))
        api.write(".gitignore", ".agent\n")
        self.assertEqual(self.found(), (["code/api"], []))  # ignored, so only the user can tell

    def test_folder_inside_a_repository(self):
        api = self.repo("code/api")
        api.write("src/main.py")
        self.repo("code/web")
        self.assertEqual(self.found("code/api/src"), (["code/api"], []))

    def test_home_folder_that_is_a_repository(self):
        Folder(self.home).git("init", "--quiet")
        self.repo("code/api")
        self.project("code/loose")
        self.assertEqual(self.found(), ([".", "code/api"], ["code/loose"]))
        self.assertEqual(self.found("code/loose"), ([], ["code/loose"]))

    def test_worktrees_are_one_repository(self):
        api = self.repo("code/api")
        api.commit("a")
        api.git("worktree", "add", "--quiet", "-b", "x", os.path.join(self.home, "code", "x"))
        self.assertEqual(self.found(), (["code/api"], []))
        self.assertEqual(self.found("code/x"), (["code/api"], []))

    def test_folder_called_git_that_is_not_a_repository(self):
        self.folder("code/api/.git")
        self.assertEqual(self.found(), ([], []))

    # -- what the user wants --------------------------------------------------------

    def test_exclude(self):
        for path in ("code/api", "code/forks/x", "old/forks/y", "old/z"):
            self.repo(path)
        everything = ["code/api", "code/forks/x", "old/forks/y", "old/z"]
        for patterns, missing in (
            (["forks"], {"code/forks/x", "old/forks/y"}),
            (["~/code/forks"], {"code/forks/x"}),
            (["~/code/*"], {"code/api", "code/forks/x"}),
            (["old/"], {"old/forks/y", "old/z"}),
            ([""], set()),
        ):
            with self.subTest(patterns=patterns):
                expected = [path for path in everything if path not in missing]
                self.assertEqual(self.found(exclude=patterns), (expected, []))

    def test_exclude_applies_to_what_git_finds(self):
        self.repo("code/api")
        self.repo("code/api/.x/inner")
        self.assertEqual(self.found(exclude=["inner"]), (["code/api"], []))

    def test_exclude_a_path_relative_to_here(self):
        full = os.path.join(os.getcwd(), "x", "y")
        self.assertTrue(Excludes(["x/y"]).match(full))
        self.assertFalse(Excludes(["x/y"]).match(os.path.join(self.home, "x", "y")))

    def test_folder_of_a_sync_client(self):
        self.repo("Dropbox/api")
        result = self.scan()
        self.assertEqual(result.repos, [])
        self.assertEqual([self.short(path) for path in result.synced], ["Dropbox"])
        self.assertEqual(self.found("Dropbox"), (["Dropbox/api"], []))

    def test_desktop_folders_have_translated_names(self):
        self.folder(".config").write(
            "user-dirs.dirs",
            'XDG_MUSIC_DIR="$HOME/Muzyka"\nXDG_DOWNLOAD_DIR="$HOME/Pobrane"\n',
        )
        self.repo("Muzyka/x")
        self.repo("Pobrane/x")
        self.project("Pobrane/loose")
        self.assertEqual(self.found(), (["Pobrane/x"], []))

    @unittest.skipIf(sys.platform == "win32", "links need special rights on Windows")
    def test_links(self):
        disk = Folder(os.path.join(self.base, "disk"))
        os.makedirs(disk.join("api"))
        Folder(disk.join("api")).git("init", "--quiet")
        os.symlink(disk.path, os.path.join(self.home, "code"))
        os.symlink(disk.path, os.path.join(self.home, "again"))
        os.symlink(self.home, os.path.join(self.home, "loop"))
        os.symlink(disk.path, self.folder("deep/er").join("link"))
        repos, _ = self.found()
        self.assertEqual(len(repos), 1)
        self.assertIn(repos[0], ("code/api", "again/api"))

    @unittest.skipIf(sys.platform == "win32" or os.geteuid() == 0, "nothing is closed to root")
    def test_folder_without_permission(self):
        closed = self.folder("closed").path
        os.chmod(closed, 0)
        self.addCleanup(os.chmod, closed, 0o700)
        self.assertEqual(self.scan().unreadable, [closed])

    # -- projects ---------------------------------------------------------------------

    def test_project_that_is_not_in_git(self):
        self.project("code/scraper").write("node_modules/x/index.js")
        project = self.scan().projects[0]
        self.assertEqual((self.short(project.path), project.files), ("code/scraper", 2))

    def test_project_without_a_source_file(self):
        self.folder("code/x").write("package.json")
        self.assertEqual(self.found(), ([], []))

    def test_folder_full_of_projects(self):
        self.folder("code").write("Makefile")
        self.repo("code/api")
        self.project("code/loose")
        self.assertEqual(self.found(), (["code/api"], ["code/loose"]))

    def test_project_with_a_repository_in_it(self):
        self.project("code/app")
        self.repo("code/app/lib")
        self.assertEqual(self.found(), (["code/app/lib"], ["code/app"]))

    def test_script_without_a_project_file(self):
        for path in ("code/script", "Documents/script"):
            self.folder(path).write("main.py")
        self.assertEqual(self.found(), ([], []))
        self.repo("code/api")
        self.assertEqual(self.found(), (["code/api"], ["code/script"]))
        self.assertEqual(self.found("Documents/script"), ([], ["Documents/script"]))

    def test_only_the_outermost_folder_is_a_project(self):
        self.project("code/app")
        self.project("code/app/packages/one")
        self.assertEqual(self.found(), ([], ["code/app"]))

    def test_what_belongs_to_a_project(self):
        app = self.project("code/app")
        for name in ("bin/deploy.sh", "build/out.js", "node_modules/x.js", ".DS_Store", "a/b.py"):
            app.write(name)
        self.repo("code/app/lib")
        skipped = []
        names = [
            os.path.relpath(path, app.path).replace(os.sep, "/")
            for path in project_files(app.path, skipped)
        ]
        self.assertEqual(sorted(names), ["a/b.py", "bin/deploy.sh", "main.py", "pyproject.toml"])
        self.assertEqual(skipped, [app.join("build")])
