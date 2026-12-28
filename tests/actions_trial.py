#!/usr/bin/env python3
"""Exercise hosted timing and validation with only local Git file transports."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

BENCHMARKS = Path(__file__).resolve().parents[1] / "benchmarks"
sys.path.insert(0, str(BENCHMARKS))
import actions_trial as trial
import actions_report as report


class ActionsTrial(unittest.TestCase):
    def test_plan(self):
        with patch.object(trial, "resolve", return_value="a" * 40) as resolve:
            jobs = trial.matrix("all", 3)["include"]
            self.assertEqual((resolve.call_count, len(jobs)), (20, 60))
            self.assertEqual(len({(r["key"], r["sample"]) for r in jobs}), 60)
            self.assertEqual(sum(r["first"] == "stock" for r in jobs), 30)
            smoke = trial.matrix("smoke", 2)["include"]
            self.assertEqual([r["repo"] for r in smoke], list(trial.SMOKE) * 2)
            self.assertEqual([r["first"] for r in smoke], ["stock", "tgit", "tgit", "stock"])
            retry = trial.matrix("all", 3, "llvm/llvm-project")["include"]
            self.assertEqual(retry, [r for r in jobs if r["repo"] == "llvm/llvm-project"])
            with self.assertRaises(ValueError):
                trial.matrix("all", 1, "not/in-suite")

    def test_remote_head_suffix(self):
        sibling = b"b" * 40 + b"\trefs/remotes/example/HEAD\n"
        with patch.object(subprocess, "check_output", return_value=sibling + b"a" * 40 + b"\tHEAD\n"):
            self.assertEqual(trial.resolve("llvm/llvm-project"), "a" * 40)
        with patch.object(subprocess, "check_output", return_value=sibling):
            self.assertEqual(trial.resolve("llvm/llvm-project"), "")

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.workspace, self.dest = root / "workspace", root / "workspace/trial"
        self.workspace.mkdir()
        self.source, self.repo = root / "source", "git/git"
        self.env = dict(PATH="/usr/bin:/bin", HOME=str(root), GIT_CONFIG_NOSYSTEM="1",
                        GIT_ALLOW_PROTOCOL="file", GITHUB_WORKSPACE=str(self.workspace),
                        RUNNER_TEMP=str(root), TRIAL_REPO=self.repo, TRIAL_SAMPLE="1",
                        TRIAL_FIRST="stock", TRIAL_MODE="native", TRIAL_OUTCOME="success")
        self.git("init", "-q", self.source)
        (self.source / "ordinary").write_text("hello\n")
        (self.source / "symlink").symlink_to("ordinary")
        self.git("-C", self.source, "add", ".")
        self.git("-C", self.source, "-c", "user.name=test", "-c", "user.email=t@example.org",
                 "commit", "-qm", "initial")
        self.env["TRIAL_COMMIT"] = self.env["TRIAL_SHA"] = self.git("-C", self.source, "rev-parse", "HEAD")
        self.artifact = root / "pair-git-git-1.json"

    def git(self, *args):
        return subprocess.check_output([trial.GIT, *args], env=self.env, text=True,
                                       stderr=subprocess.PIPE).strip()

    def step(self, command, client, ok=True):
        p = subprocess.run([sys.executable, "-B", trial.__file__, command, client],
                           env=self.env, cwd=self.workspace, text=True, capture_output=True)
        self.assertEqual(p.returncode == 0, ok, p.stderr)

    def checkout(self, client):
        self.step("start", client)
        self.git("init", "-q", self.dest)
        self.git("-C", self.dest, "remote", "add", "origin", "https://github.com/" + self.repo)
        self.git("-C", self.dest, "fetch", "-q", "--depth=1", self.source.as_uri(), self.env["TRIAL_SHA"])
        self.git("-C", self.dest, "checkout", "-q", "--detach", "FETCH_HEAD")

    def test_pair(self):
        self.env.update(TRIAL_FIRST="tgit", TRIAL_MODE="fallback")
        for client in ("tgit", "stock"):
            self.checkout(client)
            self.step("finish", client)
            self.assertFalse(self.dest.exists())
        raw = json.loads(self.artifact.read_text())
        self.assertNotIn(str(self.workspace), json.dumps(raw))
        verified = report.verify(raw)
        self.assertEqual((verified["mode"], verified["files"], verified["fsck_checks"]), ("fallback", 2, 2))
        self.assertEqual(verified["order"], ["tgit", "stock"])

    def test_extra_ref_disqualifies_pair(self):
        self.checkout("stock")
        self.step("finish", "stock")
        self.checkout("tgit")
        self.git("-C", self.dest, "update-ref", "refs/heads/extra", "HEAD")
        self.step("finish", "tgit", ok=False)
        self.assertFalse(json.loads(self.artifact.read_text())["verified"])
        self.assertFalse(self.dest.exists())

    def test_credentials_included_by_checkout(self):
        self.checkout("stock")
        auth = self.artifact.parent / "git-credentials-test.config"
        auth.write_text('[http "https://github.com/"]\n\textraheader = AUTHORIZATION: fixture-only\n')
        self.git("-C", self.dest, "config", "--local", "include.path", auth)
        with self.assertRaisesRegex(ValueError, "credentials persisted"):
            trial.inspect(self.dest, self.repo, self.env["TRIAL_SHA"])

        # Conditional entries for a container or worktree are inactive here.
        # Even a dangling reference must fail persist-credentials: false.
        self.git("-C", self.dest, "config", "--local", "--unset", "include.path")
        auth.unlink()
        self.git("-C", self.dest, "config", "--local",
                 "includeIf.gitdir:/__w/project/project/trial/.git/worktrees/*.path", auth)
        self.step("finish", "stock", ok=False)
        self.assertFalse(json.loads(self.artifact.read_text())["verified"])
        self.assertNotIn(auth.name, self.artifact.read_text())
        self.assertFalse(self.dest.exists())

    def test_dirty_or_preexisting_checkout(self):
        self.checkout("stock")
        (self.dest / "ordinary").write_text("modified\n")
        self.step("finish", "stock", ok=False)
        self.assertFalse(self.dest.exists())
        self.dest.mkdir()
        marker = self.dest / "untouched"
        marker.touch()
        self.env["TRIAL_SAMPLE"] = "2"
        self.step("start", "stock", ok=False)
        self.step("finish", "stock", ok=False)
        self.assertTrue(marker.exists())


if __name__ == "__main__":
    unittest.main()
