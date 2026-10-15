"""Tests for scripts/change_scope.py against throwaway git repositories."""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import tempfile
import unittest

from fixtures import GIT_ENV, commit_all, git, remote_and_clone, write_files

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location(
    "change_scope", os.path.join(SKILL_DIR, "scripts", "change_scope.py"))
change_scope = importlib.util.module_from_spec(spec)
spec.loader.exec_module(change_scope)


@contextlib.contextmanager
def isolated_git_env():
    """Hide the user's git configuration from in-process change_scope calls."""
    saved = {k: os.environ.get(k) for k in GIT_ENV}
    os.environ.update(GIT_ENV)
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class ChangeScope(unittest.TestCase):
    def setUp(self):
        self.env = isolated_git_env()
        self.env.__enter__()
        self.tmp = tempfile.mkdtemp(prefix="finish-task-scope-")
        self.remote, self.work = remote_and_clone(self.tmp, {"a.txt": "a\n"})
        self.main = git(self.work, "rev-parse", "HEAD")

    def tearDown(self):
        shutil.rmtree(self.tmp)
        self.env.__exit__(None, None, None)

    def commit(self, name, repo=None):
        repo = repo or self.work
        write_files(repo, {name: name + "\n"})
        return commit_all(repo, "Add " + name)

    def feature(self, name="feature", commits=("f1.txt", "f2.txt"), push=True):
        git(self.work, "checkout", "-q", "-b", name)
        for c in commits:
            self.commit(c)
        if push:
            git(self.work, "push", "-q", "-u", "origin", name)

    def other_clone_pushes_to_main(self, filename="m2.txt"):
        other = os.path.join(self.tmp, "other")
        git(self.tmp, "clone", "-q", self.remote, other)
        self.commit(filename, other)
        git(other, "push", "-q", "origin", "main")
        git(self.work, "fetch", "-q")

    def test_pushed_branch_tracking_itself_keeps_its_commits_in_scope(self):
        self.feature()
        self.assertEqual(git(self.work, "merge-base", "HEAD", "@{upstream}"),
                         git(self.work, "rev-parse", "HEAD"))  # the old rule's blind spot
        scope = change_scope.resolve(self.work)
        self.assertTrue(scope["upstream_is_own_branch"])
        self.assertEqual((scope["base_ref"], scope["base_source"]), ("origin/main", "origin/HEAD"))
        self.assertEqual(scope["merge_base"], self.main)
        self.assertEqual(scope["commit_count"], 2)

    def test_unpushed_branch_without_upstream(self):
        self.feature(push=False)
        scope = change_scope.resolve(self.work)
        self.assertIsNone(scope["upstream"])
        self.assertEqual((scope["base_ref"], scope["commit_count"]), ("origin/main", 2))

    def test_base_is_the_fork_point_when_main_moved_on(self):
        self.feature()
        self.other_clone_pushes_to_main()
        scope = change_scope.resolve(self.work)
        self.assertEqual(scope["merge_base"], self.main)
        self.assertEqual(scope["commit_count"], 2)

    def test_master_as_default_branch(self):
        tmp = os.path.join(self.tmp, "m")
        os.makedirs(tmp)
        _, work = remote_and_clone(tmp, {"a.txt": "a\n"}, default="master")
        git(work, "checkout", "-q", "-b", "feature")
        self.commit("f.txt", work)
        git(work, "push", "-q", "-u", "origin", "feature")
        scope = change_scope.resolve(work)
        self.assertEqual((scope["base_ref"], scope["commit_count"]), ("origin/master", 1))

    def test_missing_origin_head_falls_back_to_origin_main(self):
        self.feature()
        git(self.work, "remote", "set-head", "origin", "-d")
        scope = change_scope.resolve(self.work)
        self.assertEqual((scope["base_ref"], scope["base_source"]), ("origin/main", "fallback"))
        self.assertEqual(scope["commit_count"], 2)

    def test_stale_origin_head_is_reported_and_skipped(self):
        self.feature()
        git(self.work, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/gone")
        scope = change_scope.resolve(self.work)
        self.assertEqual(scope["base_ref"], "origin/main")
        self.assertTrue(any("origin/gone" in n for n in scope["notes"]))

    def test_ambiguous_fallback_is_reported(self):
        git(self.work, "push", "-q", "origin", "main:develop")
        git(self.work, "fetch", "-q")
        self.feature()
        git(self.work, "remote", "set-head", "origin", "-d")
        scope = change_scope.resolve(self.work)
        self.assertEqual(scope["base_ref"], "origin/main")
        self.assertTrue(any("origin/develop" in n for n in scope["notes"]))

    def test_stacked_branch_uses_its_different_upstream(self):
        self.feature("feature1", commits=("a1.txt",))
        git(self.work, "checkout", "-q", "-b", "feature2", "--track", "origin/feature1")
        self.commit("b1.txt")
        scope = change_scope.resolve(self.work)
        self.assertFalse(scope["upstream_is_own_branch"])
        self.assertEqual((scope["base_ref"], scope["base_source"]), ("origin/feature1", "upstream"))
        self.assertEqual(scope["commit_count"], 1)

    def test_default_branch_itself_reviews_unpushed_commits_only(self):
        self.commit("local.txt")
        scope = change_scope.resolve(self.work)
        self.assertEqual((scope["base_ref"], scope["base_source"]), ("origin/main", "upstream"))
        self.assertEqual(scope["commit_count"], 1)

    def test_integration_branch_other_than_the_default(self):
        git(self.work, "push", "-q", "origin", "main:develop")
        git(self.work, "fetch", "-q")
        git(self.work, "remote", "set-head", "origin", "develop")
        self.other_clone_pushes_to_main()
        git(self.work, "merge", "-q", "--ff-only", "origin/main")
        scope = change_scope.resolve(self.work)
        self.assertEqual(scope["default_branch"], "origin/develop")
        self.assertEqual((scope["base_ref"], scope["commit_count"]), ("origin/main", 0))
        self.assertTrue(any("integration branch" in n for n in scope["notes"]))

    def test_explicit_base_overrides_detection(self):
        self.feature()
        scope = change_scope.resolve(self.work, "HEAD~1")
        self.assertEqual((scope["base_source"], scope["commit_count"]), ("explicit", 1))

    def test_explicit_base_that_is_not_an_ancestor(self):
        self.feature()
        self.other_clone_pushes_to_main()
        scope = change_scope.resolve(self.work, "origin/main")
        self.assertEqual(scope["merge_base"], self.main)
        self.assertTrue(any("not an ancestor" in n for n in scope["notes"]))

    def test_unknown_explicit_base_is_an_error(self):
        with self.assertRaises(change_scope.ScopeError):
            change_scope.resolve(self.work, "no-such-ref")

    def test_detached_head_uses_the_default_branch(self):
        self.feature()
        git(self.work, "checkout", "-q", "--detach")
        scope = change_scope.resolve(self.work)
        self.assertIsNone(scope["branch"])
        self.assertEqual((scope["base_ref"], scope["commit_count"]), ("origin/main", 2))

    def test_local_repository_without_remote(self):
        repo = os.path.join(self.tmp, "local")
        os.makedirs(repo)
        git(repo, "init", "-q", "-b", "main")
        self.commit("a.txt", repo)
        git(repo, "checkout", "-q", "-b", "feature")
        self.commit("b.txt", repo)
        scope = change_scope.resolve(repo)
        self.assertEqual((scope["base_ref"], scope["base_source"], scope["commit_count"]),
                         ("main", "fallback", 1))

    def test_no_base_found_is_an_error(self):
        repo = os.path.join(self.tmp, "nobase")
        os.makedirs(repo)
        git(repo, "init", "-q", "-b", "work")
        self.commit("a.txt", repo)
        with self.assertRaises(change_scope.ScopeError):
            change_scope.resolve(repo)

    def test_repository_without_commits_is_an_error(self):
        repo = os.path.join(self.tmp, "empty")
        os.makedirs(repo)
        git(repo, "init", "-q", "-b", "main")
        with self.assertRaises(change_scope.ScopeError):
            change_scope.resolve(repo)

    def test_cli_prints_json_and_exit_codes(self):
        self.feature()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(change_scope.main(["-C", self.work]), 0)
        self.assertEqual(json.loads(out.getvalue())["commit_count"], 2)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(change_scope.main(["-C", self.work, "--base", "nope"]), 1)
        self.assertIn("error", json.loads(out.getvalue()))


if __name__ == "__main__":
    unittest.main()
