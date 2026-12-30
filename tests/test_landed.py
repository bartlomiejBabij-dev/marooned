"""Branches that were merged with "Squash and merge" or "Rebase and merge"."""

from marooned.audit import audit
from tests.world import WorldTest


class LandedTest(WorldTest):
    def setUp(self):
        super().setUp()
        self.api = self.clone("api")
        self.api.git("checkout", "--quiet", "-b", "feature")

    def squash(self, message="feature (#1)"):
        self.api.git("checkout", "--quiet", "main")
        self.api.git("merge", "--quiet", "--squash", "feature")
        self.api.git("commit", "--quiet", "-m", message)
        self.api.git("push", "--quiet")

    def assert_landed(self, expected):
        repo = audit(self.api.path)
        self.assertEqual(repo.errors, [])
        self.assertEqual([branch.name for branch in repo.landed], ["feature"] if expected else [])
        self.assertEqual([branch.name for branch in repo.branches], [] if expected else ["feature"])
        self.assertEqual(repo.at_risk, not expected)

    def test_squash_merge(self):
        self.api.commit("a", "1\n")
        self.api.commit("b", "2\n")
        self.squash()
        self.assert_landed(True)
        self.assertEqual(audit(self.api.path).landed[0].landed_on, "origin/main")

    def test_squash_merge_that_was_edited_later(self):
        self.api.commit("a", "1\n")
        self.api.commit("b", "2\n")
        self.squash()
        self.api.commit("a", "somebody changed this\n")
        self.api.git("push", "--quiet")
        self.assert_landed(True)

    def test_squash_merge_after_which_you_went_on(self):
        self.api.commit("a", "1\n")
        self.squash()
        self.api.git("checkout", "--quiet", "feature")
        self.api.commit("b", "2\n")
        self.assert_landed(False)

    def test_squash_merge_without_one_of_the_files(self):
        self.api.commit("a", "1\n")
        self.api.commit("b", "2\n")
        self.api.git("checkout", "--quiet", "main")
        self.api.commit("a", "1\n")
        self.api.git("push", "--quiet")
        self.assert_landed(False)

    def test_same_file_with_other_content(self):
        self.api.commit("a", "mine\n")
        self.api.git("checkout", "--quiet", "main")
        self.api.commit("a", "theirs\n")
        self.api.git("push", "--quiet")
        self.assert_landed(False)

    def test_rebase_merge(self):
        self.api.commit("a", "1\n")
        self.api.commit("b", "2\n")
        self.api.git("checkout", "--quiet", "main")
        self.api.commit("other")
        self.api.git("cherry-pick", "feature~1", "feature")
        self.api.commit("a", "somebody changed this\n")
        self.api.git("push", "--quiet")
        self.assert_landed(True)

    def test_work_that_was_added_and_removed_again(self):
        self.api.commit("a", "an idea\n")
        self.api.git("revert", "--no-edit", "HEAD")
        self.assert_landed(False)

    def test_branch_that_is_not_related_to_main(self):
        self.api.git("checkout", "--quiet", "--orphan", "feature-2")
        self.api.commit("a")
        self.api.git("branch", "--quiet", "-M", "feature-2", "feature")
        self.assert_landed(False)

    def test_binary_file(self):
        self.api.commit("a.bin", "\0one\n")
        self.api.git("checkout", "--quiet", "main")
        self.api.commit("a.bin", "\0two\n")
        self.api.git("push", "--quiet")
        self.assert_landed(False)

    def test_landed_on_a_remote_that_is_on_this_machine(self):
        self.api.commit("a", "1\n")
        self.api.git("checkout", "--quiet", "main")
        self.api.git("merge", "--quiet", "--squash", "feature")
        self.api.git("commit", "--quiet", "-m", "feature (#1)")
        self.api.git("remote", "add", "disk", self.server + "/api.git")
        self.api.git("push", "--quiet", "disk", "main")
        self.assertEqual({b.name for b in audit(self.api.path).branches}, {"main", "feature"})
