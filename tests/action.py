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
AUTH = "http.https://github.com/.extraheader"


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
        self.source = Path("source").resolve()
        (self.source / "nested").mkdir()
        (self.source / "nested/note.txt").write_bytes(b"hello\n")
        (self.source / "link").symlink_to("nested/note.txt")
        (self.source / "run").write_text("#!/bin/sh\nexit 0\n")
        (self.source / "run").chmod(0o755)
        self.commit()
        git("init", "-q", "checkout")
        os.chdir("checkout")
        git("remote", "add", "origin", URL)
        git("config", AUTH, "X-Fixture: placeholder")
        self.config = Path(".git/config").read_bytes()
        self.head = Path(".git/HEAD").read_bytes()

    def commit(self):
        git("-C", self.source, "add", ".")
        git("-C", self.source, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "commit", "-qm", "fixture")
        self.sha = git("-C", self.source, "rev-parse", "HEAD")
        self.args = adapter.PREFIX + ["--depth=1", "origin", self.sha]

    def client(self, tmp, env):
        self.assertNotIn("INPUT_TOKEN", env)
        program = tmp / "fake"
        program.write_text('#!/bin/sh\nset -eu\ntest -z "${INPUT_TOKEN:-}"\n'
                           'test "$TACHYON_ACTION_SHA" = "' + self.sha + '"\n'
                           'test "$TACHYON_ACTION_TUNE" = 1\ntest "$TACHYON_LANES" = 8\n'
                           'test "$#" = 6\ntest "$1 $2 $3 $4" = "clone -q --depth=1 --no-tags"\n'
                           'test "$5" = "' + URL + '.git"\n'
                           'git clone -q --depth=1 --no-tags "' + self.source.as_uri() + '" "$6"\n'
                           'git -C "$6" update-ref --no-deref HEAD "$TACHYON_ACTION_SHA"\n')
        program.chmod(0o700)
        return program

    def publish(self):
        with patch.object(adapter, "get_client", self.client):
            self.assertTrue(adapter.fetch(self.args))
        self.assertEqual(Path(".git/HEAD").read_bytes(), self.head)
        self.assertEqual(Path(".git/config").read_bytes(), self.config)
        self.assertEqual(git("config", AUTH), "X-Fixture: placeholder")
        self.assertEqual(git("rev-parse", "FETCH_HEAD"), self.sha)
        self.assertEqual(git("rev-parse", "--is-shallow-repository"), "true")
        self.assertFalse(list(Path(".git").glob("tgit-*")))

    def checkout(self, *args):
        self.assertEqual(git("write-tree"), git("rev-parse", self.sha + "^{tree}"))
        self.assertTrue(os.access("run", os.X_OK))
        self.assertEqual(os.readlink("link"), "nested/note.txt")
        # Keep the descriptor open so a rewritten file cannot reuse the inode.
        with Path("nested/note.txt").open("rb") as before:
            self.assertEqual(before.read(), b"hello\n")
            git("checkout", "-q", "--force", *args)
            self.assertTrue(os.path.samestat(os.fstat(before.fileno()), os.stat("nested/note.txt")))
        self.assertEqual(git("rev-parse", "HEAD"), self.sha)
        self.assertEqual(git("status", "--porcelain", "--untracked-files=all"), "")
        self.assertEqual(git("config", AUTH), "X-Fixture: placeholder")
        self.assertEqual(git("remote", "get-url", "origin"), URL)
        self.assertFalse(adapter.fetch(self.args))

    def test_pinned_commit(self):
        self.publish()
        self.assertEqual(git("for-each-ref"), "")
        self.checkout(self.sha)
        self.assertEqual(Path(".git/HEAD").read_text().strip(), self.sha)

    def test_branch_ref(self):
        self.args[-1] = "+" + self.sha + ":refs/remotes/origin/feature/test"
        self.publish()
        self.assertEqual(git("rev-parse", "refs/remotes/origin/feature/test"), self.sha)
        self.checkout("-B", "feature/test", "refs/remotes/origin/feature/test")
        self.assertEqual(git("symbolic-ref", "HEAD"), "refs/heads/feature/test")

    def fetch_only(self):
        self.config = Path(".git/config").read_bytes()
        self.publish()
        self.assertEqual(list(Path.cwd().iterdir()), [Path.cwd() / ".git"])
        self.assertFalse(os.path.lexists(".git/index"))
        self.assertTrue(list(Path(".git/objects/pack").glob("*.pack")))
        git("checkout", "-q", "--force", self.sha)
        self.assertEqual(git("status", "--porcelain"), "")

    def test_line_endings_stay_with_checkout(self):
        git("config", "core.autocrlf", "true")
        self.fetch_only()
        self.assertEqual(Path("nested/note.txt").read_bytes(), b"hello\r\n")

    def test_filtered_files_stay_with_checkout(self):
        (self.source / ".gitattributes").write_text("*.txt filter=fixture\n")
        self.commit()
        git("config", "filter.fixture.smudge", "tr a-z A-Z")
        git("config", "filter.fixture.clean", "tr A-Z a-z")
        self.fetch_only()
        self.assertEqual(Path("nested/note.txt").read_bytes(), b"HELLO\n")

    def test_unexpected_worktree(self):
        with patch.object(adapter, "get_client") as download:
            with patch.dict(os.environ, {"GIT_WORK_TREE": os.getcwd()}):
                self.assertFalse(adapter.fetch(self.args))
            Path("run").write_text("keep")
            self.assertFalse(adapter.fetch(self.args))
            self.assertEqual(Path("run").read_text(), "keep")
            download.assert_not_called()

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

    def assert_rolled_back(self):
        self.assertEqual(Path(".git/HEAD").read_bytes(), self.head)
        self.assertEqual(Path(".git/config").read_bytes(), self.config)
        self.assertEqual(git("for-each-ref"), "")
        self.assertEqual(list(Path.cwd().iterdir()), [Path.cwd() / ".git"])
        for name in ("shallow", "FETCH_HEAD", "index", "index.lock"):
            self.assertFalse(os.path.lexists(Path(".git") / name))
        self.assertFalse(list(Path(".git").glob("tgit-*")))
        self.assertEqual(list(Path(".git/objects/pack").iterdir()), [])

    def test_existing_metadata_is_never_clobbered(self):
        link = os.link

        def collide(source, dest):
            if dest == Path(".git/FETCH_HEAD"):
                dest.write_text("preserve me")
            link(source, dest)

        with patch.object(adapter, "get_client", self.client), patch.object(adapter.os, "link", collide):
            with self.assertRaises(FileExistsError):
                adapter.fetch(self.args)
        self.assertEqual(Path(".git/FETCH_HEAD").read_text(), "preserve me")
        Path(".git/FETCH_HEAD").unlink()
        self.assert_rolled_back()

    def test_dangling_link_created_during_publication(self):
        move = adapter.move_exclusive

        def collide(source, dest):
            if dest == Path("run"):
                dest.symlink_to("absent")
            move(source, dest)

        with patch.object(adapter, "get_client", self.client), patch.object(adapter, "move_exclusive", collide):
            with self.assertRaises(FileExistsError):
                adapter.fetch(self.args)
        self.assertEqual(os.readlink("run"), "absent")
        self.assertFalse(Path("absent").exists())
        Path("run").unlink()
        self.assert_rolled_back()

    def test_partial_worktree_rollback(self):
        move = adapter.move_exclusive
        calls = []

        def fail_second(source, dest):
            calls.append((source, dest))
            if len(calls) == 2:
                raise OSError("simulated move failure")
            move(source, dest)

        with patch.object(adapter, "get_client", self.client), patch.object(adapter, "move_exclusive", fail_second):
            with self.assertRaisesRegex(OSError, "simulated move failure"):
                adapter.fetch(self.args)
        self.assertEqual(calls[-1], calls[0][::-1])
        self.assert_rolled_back()

    def test_ref_failure_rolls_back_worktree_and_index(self):
        self.args[-1] = "+" + self.sha + ":refs/remotes/origin/feature/test"

        def fail_update(*args):
            if args[0] == "update-ref":
                self.assertTrue(Path(".git/index").is_file())
                self.assertTrue(Path("nested/note.txt").is_file())
                raise subprocess.CalledProcessError(1, args)
            return git(*args)

        with patch.object(adapter, "get_client", self.client), patch.object(adapter, "git", fail_update):
            with self.assertRaises(subprocess.CalledProcessError):
                adapter.fetch(self.args)
        self.assert_rolled_back()


if __name__ == "__main__":
    unittest.main()
