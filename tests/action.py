"""Offline contract tests for the checkout v7 fetch adapter."""
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("fetch", ROOT / "actions/fetch.py")
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)
URL = "https://github.com/fixture/sample"


def git(*args):
    return subprocess.check_output(["/usr/bin/git", *args], text=True).strip()


class Adapter(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        here = Path.cwd()
        self.addCleanup(os.chdir, here)
        os.chdir(tmp.name)
        env = patch.dict(os.environ, {"HOME": tmp.name, "PATH": "/usr/bin:/bin",
                                     "GIT_CONFIG_NOSYSTEM": "1", "INPUT_TOKEN": "placeholder"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        git("init", "-q", "source")
        git("-C", "source", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "commit", "-qm", "fixture", "--allow-empty")
        self.sha = git("-C", "source", "rev-parse", "HEAD")
        git("init", "-q", "checkout")
        os.chdir("checkout")
        git("remote", "add", "origin", URL)
        self.source = Path("../source").resolve().as_uri()
        self.args = adapter.PREFIX + ["--depth=1", "origin", self.sha]

    def client(self, tmp, env):
        self.assertNotIn("INPUT_TOKEN", env)
        program = tmp / "fake"
        program.write_text('#!/bin/sh\nset -eu\ntest -z "${INPUT_TOKEN:-}"\n'
                           'test "$TACHYON_ACTION_SHA" = "' + self.sha + '"\n'
                           'test "$6" = "' + URL + '.git"\n'
                           'git clone -q --depth=1 --no-checkout "' + self.source + '" "$7"\n'
                           'git -C "$7" update-ref --no-deref HEAD "$TACHYON_ACTION_SHA"\n')
        program.chmod(0o700)
        return program

    def test_pinned_commit(self):
        with patch.object(adapter, "get_client", self.client):
            self.assertTrue(adapter.fetch(self.args))
        self.assertEqual(git("for-each-ref"), "")
        self.assertEqual(git("rev-parse", "FETCH_HEAD"), self.sha)
        git("checkout", "-q", "--force", self.sha)
        self.assertEqual(git("rev-parse", "HEAD"), self.sha)
        self.assertEqual(git("rev-parse", "--is-shallow-repository"), "true")
        self.assertFalse(adapter.fetch(self.args))

    def test_branch_ref(self):
        self.args[-1] = "+" + self.sha + ":refs/remotes/origin/feature/test"
        with patch.object(adapter, "get_client", self.client):
            self.assertTrue(adapter.fetch(self.args))
        self.assertEqual(git("rev-parse", "refs/remotes/origin/feature/test"), self.sha)
        self.assertFalse(list(Path(".git").glob("tgit-*")))

    def test_fallback_without_transfer(self):
        for bad in ["main", "HEAD", "+" + self.sha + ":refs/tags/x", self.sha + "0"]:
            self.assertFalse(adapter.fetch(self.args[:-1] + [bad]))
        self.assertFalse(adapter.fetch(adapter.PREFIX + ["--depth=2", "origin", self.sha]))
        git("remote", "set-url", "origin", "https://example.invalid/owner/repo")
        self.assertFalse(adapter.fetch(self.args))

    def test_transport_policies_use_git(self):
        with patch.object(adapter, "get_client") as download:
            for key in ("GIT_ALLOW_PROTOCOL", "https_proxy", "ALL_PROXY", "GIT_SSL_CAINFO", "SSL_CERT_DIR"):
                with patch.dict(os.environ, {key: "configured"}):
                    self.assertFalse(adapter.fetch(self.args))
            for key in ("protocol.allow", "protocol.https.allow", "http.https://github.com/.proxy"):
                git("config", key, "never")
                self.assertFalse(adapter.fetch(self.args))
                git("config", "--unset", key)
            download.assert_not_called()

    def test_failure_preserves_fresh_repository(self):
        with patch.object(adapter, "get_client", self.client):
            with patch.object(adapter.os, "link", side_effect=OSError("test rollback")):
                with self.assertRaises(OSError):
                    adapter.fetch(self.args)
        self.assertFalse(Path(".git/shallow").exists())
        self.assertFalse(Path(".git/FETCH_HEAD").exists())
        self.assertEqual(list(Path(".git/objects/pack").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
