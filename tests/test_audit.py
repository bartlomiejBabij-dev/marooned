"""What does marooned say about a repository in a certain state?"""

import os
import shutil
import sys
import unittest

from marooned import model
from marooned.audit import audit
from tests.world import SERVER, Folder, WorldTest, git_version


class AuditTest(WorldTest):
    def lost(self, folder, **options):
        """Branches with commits that no remote has, as {name: number of commits}."""
        repo = audit(folder.path, **options)
        self.assertEqual(repo.errors, [])
        return {branch.name: branch.commits for branch in repo.branches}

    def assert_nothing_to_lose(self, folder, **options):
        repo = audit(folder.path, **options)
        self.assertEqual(repo.errors, [])
        self.assertFalse(repo.at_risk, repo)
        self.assertTrue(repo.verified, repo)


class CommitsTest(AuditTest):
    def test_clean_clone(self):
        self.assert_nothing_to_lose(self.clone("api"))

    def test_unpushed_commits(self):
        api = self.clone("api")
        api.commit("a")
        api.commit("b")
        self.assertEqual(self.lost(api), {"main": 2})

    def test_branch_that_never_had_an_upstream(self):
        api = self.clone("api")
        api.git("checkout", "--quiet", "-b", "fix/login")
        api.commit("a")
        api.git("checkout", "--quiet", "main")
        self.assertEqual(self.lost(api), {"fix/login": 1})

    def test_commits_on_two_branches_count_once(self):
        api = self.clone("api")
        api.git("checkout", "--quiet", "-b", "one")
        api.commit("a")
        api.git("checkout", "--quiet", "-b", "two")
        api.commit("b")
        self.assertEqual(self.lost(api), {"one": 1, "two": 2})
        self.assertEqual(audit(api.path).commits, 2)

    def test_detached_head(self):
        api = self.clone("api")
        api.git("checkout", "--quiet", "--detach")
        api.commit("a")
        self.assertEqual(self.lost(api), {"": 1})

    def test_detached_head_on_a_branch_is_not_counted_twice(self):
        api = self.clone("api")
        api.commit("a")
        api.git("checkout", "--quiet", "--detach")
        self.assertEqual(self.lost(api), {"main": 1})

    def test_upstream_that_was_deleted(self):
        api = self.clone("api")
        api.git("checkout", "--quiet", "-b", "fix")
        api.git("push", "--quiet", "--set-upstream", "origin", "fix")
        api.commit("a")
        self.on_server("api").git("push", "--quiet", "origin", "--delete", "fix")
        api.git("fetch", "--quiet", "--prune")
        self.assertTrue(audit(api.path).branches[0].upstream_gone)

    def test_pushed_to_any_remote_is_enough(self):
        api = self.clone("api")
        api.git("remote", "add", "fork", self.remote("fork"))
        api.commit("a")
        api.git("push", "--quiet", "fork", "main:mine")
        self.assert_nothing_to_lose(api)

    def test_no_remote(self):
        solo = self.repo("code/solo")
        solo.commit("a")
        solo.commit("b")
        repo = audit(solo.path)
        self.assertEqual((repo.standing, repo.commits, repo.alone), (model.NO_REMOTE, 2, True))

    def test_never_pushed(self):
        solo = self.repo("code/solo")
        solo.commit("a")
        solo.git("remote", "add", "origin", SERVER + "solo.git")
        self.assertEqual(audit(solo.path).standing, model.NEVER_PUSHED)

    def test_new_repository(self):
        new = self.repo("code/new")
        self.assertFalse(audit(new.path).at_risk)
        new.write("main.py")
        repo = audit(new.path)
        self.assertEqual((repo.at_risk, repo.alone, repo.changes), (True, False, 1))

    def test_remote_on_the_same_disk_is_no_backup(self):
        original = self.repo("code/original")
        original.commit("a")
        copy = Folder(os.path.join(self.home, "code", "copy"))
        Folder(self.home).git("clone", "--quiet", original.path, copy.path)
        repo = audit(copy.path)
        self.assertEqual((repo.standing, repo.commits), (model.LOCAL_REMOTE, 1))

    def test_clone_of_a_clone(self):
        original = self.clone("api")
        copy = Folder(os.path.join(self.home, "code", "copy"))
        Folder(self.home).git("clone", "--quiet", original.path, copy.path)
        self.assert_nothing_to_lose(copy)
        copy.commit("a")
        self.assertEqual(self.lost(copy), {"main": 1})
        copy.git("push", "--quiet", "origin", "main:from-copy")
        self.assertEqual(self.lost(copy), {"main": 1})

    def test_repository_that_uses_sha256(self):
        if git_version() < (2, 29):
            self.skipTest("this git cannot make one")
        solo = self.folder("code/solo")
        solo.git("init", "--quiet", "--object-format=sha256")
        solo.commit("a")
        self.assertEqual(audit(solo.path).commits, 1)

    def test_ignore_setting(self):
        api = self.clone("api")
        api.commit("a")
        api.git("config", "marooned.ignore", "true")
        repo = audit(api.path)
        self.assertEqual((repo.skip, repo.at_risk, repo.verified), (True, False, False))

    def test_broken_repository_is_an_error_and_not_a_crash(self):
        broken = self.folder("code/broken")
        broken.write(".git/HEAD", "ref: refs/heads/main\n")
        self.assertEqual(len(audit(broken.path).errors), 1)


class OtherPeoplesWorkTest(AuditTest):
    """Commits that are here and not on a remote-tracking branch, but not yours either."""

    def test_shallow_clone(self):
        self.remote("api")
        theirs = self.on_server("api")
        for name in "abc":
            theirs.commit(name)
        theirs.git("push", "--quiet")
        self.assert_nothing_to_lose(self.clone("api", "", "--depth", "2"))

    def test_clone_of_a_tag(self):
        self.remote("api")
        theirs = self.on_server("api")
        theirs.commit("a")
        theirs.git("tag", "v1")
        theirs.git("push", "--quiet", "origin", "main", "v1")
        for name, options in (("single", ["--single-branch"]), ("shallow", ["--depth", "1"])):
            with self.subTest(name):
                self.assert_nothing_to_lose(
                    self.clone("api", f"code/{name}", "--branch", "v1", *options)
                )

    def test_release_that_you_only_looked_at(self):
        api = self.clone("api")
        theirs = self.on_server("api")
        theirs.git("checkout", "--quiet", "--detach")
        theirs.commit("a")
        theirs.git("tag", "v1")
        theirs.git("push", "--quiet", "origin", "v1")
        api.git("fetch", "--quiet", "--tags")
        api.git("checkout", "--quiet", "v1")
        self.assertEqual(self.lost(api), {})

    def pull_request(self):
        api = self.clone("api")
        theirs = self.on_server("api")
        theirs.commit("a")
        theirs.git("push", "--quiet", "origin", "HEAD:refs/pull/1/head")
        return api

    def test_pull_request_that_you_just_fetched(self):
        api = self.pull_request()
        api.git("fetch", "--quiet", "origin", "refs/pull/1/head")
        api.git("checkout", "--quiet", "-b", "pr-1", "FETCH_HEAD")
        server = self.server.replace(os.sep, "/") + "/"  # insteadOf shows through in here
        api.write(".git/FETCH_HEAD", api.read(".git/FETCH_HEAD").replace(server, SERVER))
        self.assertEqual(self.lost(api), {})
        api.commit("b")
        self.assertEqual(self.lost(api), {"pr-1": 1})

    def test_pull_request_that_you_checked_out_long_ago(self):
        api = self.pull_request()
        api.git("fetch", "--quiet", "origin", "refs/pull/1/head:feature/x", "--no-tags")
        api.git("fetch", "--quiet")
        self.assertEqual(self.lost(api), {})
        self.assertEqual(self.lost(api, online=True), {})
        api.git("checkout", "--quiet", "feature/x")
        api.commit("b")
        self.assertEqual(self.lost(api), {"feature/x": 1})

    def test_pull_request_from_a_folder_on_this_machine(self):
        api = self.pull_request()
        api.git("fetch", "--quiet", self.server + "/api.git", "refs/pull/1/head:pr-1")
        self.assertEqual(self.lost(api), {"pr-1": 1})


class BareTest(AuditTest):
    def test_bare_clone(self):
        bare = self.clone("api", "srv/api.git", "--bare")
        self.assertEqual(audit(bare.path).standing, model.UNKNOWN)
        self.assert_nothing_to_lose(bare, online=True)

    def test_mirror(self):
        self.assert_nothing_to_lose(self.clone("api", "srv/api.git", "--mirror"))

    def test_bare_repository_without_remote(self):
        self.repo("code/solo").commit("a")
        bare = Folder(os.path.join(self.home, "srv.git"))
        Folder(self.home).git("clone", "--quiet", "--bare", "code/solo", bare.path)
        bare.git("remote", "remove", "origin")
        self.assertEqual(self.lost(bare), {"main": 0})
        self.assertEqual(audit(bare.path).commits, 1)


class WorktreeTest(AuditTest):
    def test_same_answer_from_every_worktree(self):
        api = self.clone("api")
        side = Folder(os.path.join(self.home, "side"))
        api.git("worktree", "add", "--quiet", "-b", "side", side.path)
        side.commit("a")
        side.write("new.txt")
        for folder in (api, side):
            repo = audit(folder.path)
            self.assertEqual(repo.path, api.path)
            self.assertEqual([(b.name, b.worktree) for b in repo.branches], [("side", side.path)])
            self.assertEqual([c.untracked for c in repo.checkouts], [[], ["new.txt"]])

    def test_worktree_inside_the_repository_is_not_a_new_file(self):
        api = self.clone("api")
        api.git("worktree", "add", "--quiet", "-b", "side", api.join("trees", "side"))
        self.assert_nothing_to_lose(api)
        Folder(api.join("trees", "side")).write("new.txt")
        self.assertEqual([c.untracked for c in audit(api.path).checkouts], [[], ["new.txt"]])

    def test_worktree_that_was_deleted_by_hand(self):
        api = self.clone("api")
        side = os.path.join(self.home, "side")
        api.git("worktree", "add", "--quiet", "-b", "side", side)
        shutil.rmtree(side)
        self.assert_nothing_to_lose(api)

    def test_repository_without_a_main_checkout(self):
        self.remote("api")
        Folder(self.folder("code/api").path).git(
            "clone", "-q", "--bare", SERVER + "api.git", ".bare"
        )
        bare = Folder(self.home + "/code/api/.bare")
        bare.git("config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")
        bare.git("fetch", "--quiet")
        bare.git("worktree", "add", "--quiet", "../main", "main")
        main = Folder(self.home + "/code/api/main")
        main.commit("a")
        repo = audit(main.path)
        self.assertEqual(self.short(repo.path), "code/api")
        self.assertEqual({b.name: b.commits for b in repo.branches}, {"main": 1})


class TagTest(AuditTest):
    """A tag can be the last thing that keeps your commits alive."""

    def tagged(self):
        api = self.clone("api")
        api.commit("a")
        api.commit("b")
        api.git("tag", "before-rebase")
        api.git("reset", "--quiet", "--hard", "origin/main")
        return api

    def test_offline_nobody_can_tell_whose_it_is(self):
        repo = audit(self.tagged().path)
        self.assertEqual((repo.at_risk, repo.unclear), (False, ["refs/tags/before-rebase"]))

    def test_online(self):
        api = self.tagged()
        repo = audit(api.path, online=True)
        self.assertEqual(
            [(b.name, b.tag, b.commits) for b in repo.branches], [("before-rebase", True, 2)]
        )
        self.assertEqual((repo.commits, repo.unclear), (2, []))
        api.git("push", "--quiet", "origin", "before-rebase")
        self.assert_nothing_to_lose(api, online=True)

    def test_new_tag_on_a_commit_that_is_safe(self):
        api = self.clone("api")
        api.git("tag", "-a", "v1", "-m", "Release notes")
        self.assertEqual(audit(api.path).unclear, [])
        self.assertEqual(audit(api.path, online=True).unclear, ["refs/tags/v1"])

    def test_notes(self):
        api = self.clone("api")
        api.git("notes", "add", "-m", "remember this")
        self.assertEqual(audit(api.path).unclear, ["refs/notes/commits"])


class OnlineTest(AuditTest):
    def test_branch_that_is_gone_from_the_remote(self):
        api = self.clone("api")
        api.git("checkout", "--quiet", "-b", "fix")
        api.commit("a")
        api.git("push", "--quiet", "origin", "fix")
        self.on_server("api").git("push", "--quiet", "origin", "--delete", "fix")
        self.assertEqual(self.lost(api), {})
        self.assertEqual(self.lost(api, online=True), {"fix": 1})

    def test_remote_that_is_gone(self):
        api = self.clone("api")
        self.assertFalse(audit(api.path).at_risk)
        os.rename(os.path.join(self.server, "api.git"), os.path.join(self.server, "moved.git"))
        repo = audit(api.path, online=True)
        self.assertEqual((repo.standing, repo.commits), (model.REMOTE_GONE, 1))

    def test_remote_that_does_not_answer(self):
        api = self.clone("api")
        api.git("remote", "add", "broken", "nonsense://git.example/api")
        repo = audit(api.path, online=True)
        self.assertEqual([bool(r.unreachable) for r in repo.remotes], [False, True])
        self.assertEqual((repo.at_risk, repo.verified), (False, False))

    def test_commit_that_somebody_else_fetched_for_you(self):
        api = self.clone("api")
        api.commit("a")
        api.git("push", "--quiet")
        api.git("update-ref", "-d", "refs/remotes/origin/main")  # git has forgotten about it
        self.assertEqual(self.lost(api, online=True), {})


class StashTest(AuditTest):
    def test_stashes(self):
        api = self.clone("api")
        api.write("README.md", "one\n")
        api.git("stash", "push", "--quiet", "-m", "half an idea")
        api.write("README.md", "two\n")
        api.git("stash", "push", "--quiet", "-m", "strange: with ünï")
        repo = audit(api.path)
        self.assertEqual(
            [stash.message for stash in repo.stashes],
            ["On main: strange: with ünï", "On main: half an idea"],
        )
        self.assertTrue(repo.at_risk)
        self.assertEqual((repo.commits, repo.changes, repo.unclear), (0, 0, []))


class FilesTest(AuditTest):
    def test_every_kind_of_change(self):
        api = self.clone("api")
        for name in ("edited", "staged", "deleted", "moved"):
            api.commit(name)
        api.git("push", "--quiet")
        api.write("edited", "other\n")
        api.write("staged", "other\n")
        api.git("add", "staged")
        os.remove(api.join("deleted"))
        api.git("mv", "moved", "moved-away")
        api.write("new/folder/a.txt")
        api.write("new/folder/b.txt")
        api.write(".DS_Store")
        checkout = audit(api.path).checkouts[0]
        self.assertEqual(
            sorted(checkout.changed), ["deleted", "edited", "moved", "moved-away", "staged"]
        )
        self.assertEqual(checkout.untracked, ["new/folder/a.txt", "new/folder/b.txt"])

    def test_ignored_files(self):
        api = self.clone_with("api", ".env*", "node_modules/", "data/", "*.log", "secrets/", "/x")
        api.write(".env", "TOKEN=1\n")
        api.write(".env.empty", "")
        api.write(".env.example", "TOKEN=\n")
        api.write("web/.env.local", "TOKEN=1\n")
        api.write("node_modules/left-pad/.env", "TOKEN=1\n")
        api.write("secrets/key.txt")
        api.write("data/measurements.csv")
        api.write("app.log")
        os.makedirs(api.join("x", "empty"))
        checkout = audit(api.path).checkouts[0]
        self.assertEqual(sorted(checkout.precious), [".env", "secrets/", "web/.env.local"])
        self.assertEqual(sorted(checkout.ignored), [".env.example", "data/"])

    def test_changes_that_git_was_told_to_overlook(self):
        api = self.clone("api")
        for name in ("skipped", "assumed", "same"):
            api.commit(name)
        api.git("push", "--quiet")
        api.git("update-index", "--skip-worktree", "skipped", "same")
        api.git("update-index", "--assume-unchanged", "assumed")
        self.assert_nothing_to_lose(api)
        api.write("skipped", "my own settings\n")
        api.write("assumed", "my own settings\n")
        self.assertEqual(sorted(audit(api.path).checkouts[0].hidden), ["assumed", "skipped"])

    def test_sparse_checkout(self):
        api = self.clone("api")
        api.commit("docs/a.md")
        api.commit("src/a.py")
        api.git("push", "--quiet")
        api.git("sparse-checkout", "set", "src")
        self.assertFalse(os.path.exists(api.join("docs")))
        self.assert_nothing_to_lose(api)

    def test_repository_that_hides_untracked_files_on_purpose(self):
        api = self.clone("api")
        api.write("new.txt")
        api.git("config", "status.showUntrackedFiles", "no")
        self.assert_nothing_to_lose(api)

    def test_operation_in_progress(self):
        api = self.clone("api")
        api.git("checkout", "--quiet", "-b", "other")
        api.commit("README.md", "one\n")
        api.git("checkout", "--quiet", "main")
        api.commit("README.md", "two\n")
        with self.assertRaises(AssertionError):
            api.git("merge", "other")
        checkout = audit(api.path).checkouts[0]
        self.assertEqual((checkout.busy, checkout.changed), ("merge", ["README.md"]))

    @unittest.skipIf(sys.platform == "win32", "Windows does not allow such names")
    def test_strange_names(self):
        api = self.clone("api")
        names = ['quo"te', "new\nline", "-dash", "ünï côdé", " space ", "*", "tab\t"]
        for name in names:
            api.write(name)
        self.assertEqual(sorted(audit(api.path).checkouts[0].untracked), sorted(names))

    def test_size_and_age(self):
        api = self.clone("api")
        path = api.write("new.txt", "x" * 1000)
        os.utime(path, (1_600_000_000, 1_600_000_000))
        repo = audit(api.path)
        self.assertEqual((repo.size, repo.when), (1000, 1_600_000_000))


class NestedTest(AuditTest):
    def test_repository_inside_a_repository(self):
        api = self.clone("api")
        self.clone("inner", "code/api/inner").commit("a")
        self.assert_nothing_to_lose(api)
        self.assertEqual(audit(api.path).checkouts[0].nested, ["inner/"])

    def test_submodule(self):
        api = self.clone("api")
        api.git("submodule", "--quiet", "add", self.remote("lib"), "lib")
        api.git("commit", "--quiet", "-m", "Add lib")
        api.git("push", "--quiet")
        self.assert_nothing_to_lose(api)
        lib = Folder(api.join("lib"))
        self.assert_nothing_to_lose(lib)
        lib.write("README.md", "edited\n")
        self.assert_nothing_to_lose(api)  # the change belongs to lib
        self.assertEqual(audit(lib.path).changes, 1)
        lib.commit("a")
        self.assertEqual(self.lost(lib), {"main": 1})
        self.assertEqual(audit(api.path).checkouts[0].changed, ["lib"])
        self.assertEqual(self.short(audit(lib.path).checkouts[0].path), "code/api/lib")
