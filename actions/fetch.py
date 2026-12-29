"""Prepare a verified snapshot while checkout v7 owns auth, HEAD and cleanup."""
import ctypes
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

GIT = "/usr/bin/git"
RELEASE = "https://github.com/ashleyrudland/TachyonGit/releases/download/v0.3.0"
PACKAGES = {
    "x86_64": ("TachyonGit-Linux-x86_64.tar.gz", "dfef5112990069f62201d5d3216dead2f1b21e393f1cd791cdd9091bd8b2ee2d"),
    "aarch64": ("TachyonGit-Linux-arm64.tar.gz", "05f67bf34f37294e603beb45fce21050119b2b4579fc71c9adad68febc37f838"),
}
PREFIX = ["-c", "protocol.version=2", "fetch", "--no-tags", "--prune", "--no-recurse-submodules"]
TRANSPORT_ENV = {
    "GIT_ALLOW_PROTOCOL", "GIT_PROTOCOL_FROM_USER", "GIT_PROXY_COMMAND",
    "HTTPS_PROXY", "ALL_PROXY", "CURL_CA_BUNDLE", "SSL_CERT_FILE", "SSL_CERT_DIR",
    "GIT_INDEX_FILE", "GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_ATTR_SOURCE",
    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_SHALLOW_FILE",
}


def target(args):
    if args[:len(PREFIX)] != PREFIX:
        return None
    tail = args[len(PREFIX):]
    if tail[:1] == ["--progress"]:
        tail = tail[1:]
    if len(tail) != 3 or tail[:2] != ["--depth=1", "origin"]:
        return None
    spec = tail[2]
    if re.fullmatch("[0-9a-f]{40}", spec):
        return spec, None
    match = re.fullmatch(r"\+([0-9a-f]{40}):(refs/remotes/(?:origin|pull)/.+)", spec)
    if match:
        subprocess.run([GIT, "check-ref-format", match[2]], check=True)
        return match[1], match[2]
    return None


def git(*args):
    return subprocess.check_output([GIT, *args], text=True).rstrip("\n")


def get_client(tmp, env):
    machine = os.uname().machine
    if machine not in PACKAGES:
        raise ValueError("unsupported architecture")
    asset, digest = PACKAGES[machine]
    package = tmp / asset
    subprocess.run(["/usr/bin/curl", "-qfsSL", "--proto", "=https", "--proto-redir", "=https",
                    "--max-time", "15", "--max-filesize", "8388608", "-o", package,
                    f"{RELEASE}/{asset}"], check=True, env=env)
    if hashlib.sha256(package.read_bytes()).hexdigest() != digest:
        raise ValueError("release digest mismatch")
    subprocess.run(["/usr/bin/tar", "-xzf", package, "-C", tmp,
                    "TachyonGit/tachyon", "TachyonGit/tachyon-io"], check=True, env=env)
    return tmp / "TachyonGit/tachyon"


def move_exclusive(source, dest):
    # Move top-level entries on the same filesystem, including symlinks.
    # Neither follow links nor replace a file created by a concurrent process.
    libc = ctypes.CDLL(None, use_errno=True)
    if hasattr(libc, "renameat2"):
        rc = libc.renameat2(-100, os.fsencode(source), -100, os.fsencode(dest), 1)  # RENAME_NOREPLACE
    elif sys.platform == "darwin":
        rc = libc.renamex_np(os.fsencode(source), os.fsencode(dest), 4)  # RENAME_EXCL
    else:
        raise OSError("no exclusive rename")
    if rc:
        raise OSError(ctypes.get_errno(), "cannot move checkout entry")


def compatible_worktree(stage, env):
    # The anonymous client deliberately has no access to runner settings.
    # Leave conversions to the official checkout if those settings matter.
    config = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    if any(os.path.lexists(path) for path in (".git/info/attributes", config / "git/attributes",
                                             "/etc/gitattributes", "/usr/local/etc/gitattributes")):
        return False
    settings = subprocess.run(
        [GIT, "config", "--name-only", "--get-regexp",
         r"^(core\.(autocrlf|eol|attributesfile|symlinks|sparsecheckout|worktree|fsmonitor)|index\..*)$"],
        stdout=subprocess.DEVNULL)
    if settings.returncode != 1:
        return False
    # Hosted runners can have LFS configured even when no paths use it.
    return not subprocess.check_output(
        [GIT, "-C", stage, "ls-files", "-z", "--", ".", ":(exclude,attr:!filter)"], env=env)


def fetch(args):
    pin = target(args)
    if not pin or os.getenv("TACHYON_DISABLE") == "1" or any(
            key.upper() in TRANSPORT_ENV or key.startswith("GIT_SSL_") for key in os.environ):
        return False
    # Let Git enforce explicit protocol, proxy and TLS policies. Never copy
    # the checkout token or an inherited credential helper into the client.
    policy = subprocess.run(
        [GIT, "config", "--name-only", "--get-regexp",
         r"^(protocol\.(https\.)?allow|http\.(.*\.)?(proxy|ssl.*|pinnedpubkey))$"],
        stdout=subprocess.DEVNULL)
    if policy.returncode != 1:  # 1 means no matching keys
        return False
    sha, ref = pin
    url = git("remote", "get-url", "origin")
    if not re.fullmatch(r"https://github\.com/[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", url):
        return False
    db = Path(".git")
    pack = db / "objects/pack"
    if (not db.is_dir() or db.is_symlink() or any(p != db for p in Path(".").iterdir())
            or git("rev-parse", "--show-object-format") != "sha1"
            or git("for-each-ref", "--count=1") or any(pack.iterdir())
            or any(os.path.lexists(db / f) for f in ("shallow", "index", "index.lock", "FETCH_HEAD",
                                                       "objects/info/alternates"))):
        return False
    # No inherited credentials, local checkout config or workflow variables.
    # An anonymous failure goes back through checkout's authenticated Git.
    with tempfile.TemporaryDirectory(dir=db.resolve(), prefix="tgit-") as work:
        tmp = Path(work)
        env = {"PATH": "/usr/bin:/bin", "HOME": work, "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_CEILING_DIRECTORIES": work, "GIT_TERMINAL_PROMPT": "0"}
        client = get_client(tmp, env)
        stage = tmp / "snapshot"
        # A failed attempt is recoverable. Let the authenticated Git fetch
        # report the final error, without a spurious runner annotation.
        subprocess.run([client, "clone", "-q", "--depth=1", "--no-tags",
                        url + ".git", stage], cwd=tmp, check=True, stderr=subprocess.PIPE,
                       env=dict(env, TACHYON_ACTION_SHA=sha, TACHYON_LANES="8", TACHYON_ACTION_TUNE="1"))
        source = stage / ".git"
        if (source / "HEAD").read_text().strip() != sha or (source / "shallow").read_text() != sha + "\n":
            raise ValueError("wrong pinned revision")
        # Reuse the prepared index and files, preserving the runner's config,
        # credentials and HEAD. Git still performs the final branch checkout.
        worktree = compatible_worktree(stage, env)
        if any(p != db for p in Path(".").iterdir()) or os.path.lexists(db / "index.lock"):
            return False
        head = tmp / "FETCH_HEAD"
        head.write_text(f"{sha}\t\t'{sha}' of {url}\n")
        linked, moved = [], []
        try:
            items = [*(source / "objects/pack").iterdir(), source / "shallow", head]
            if worktree:
                for item in list(stage.iterdir()):
                    if item != source:
                        dest = Path(item.name)
                        move_exclusive(item, dest)
                        moved.append((item, dest))
                items.append(source / "index")
            for item in items:
                dest = (db if item.name in ("shallow", "FETCH_HEAD", "index") else pack) / item.name
                os.link(item, dest)
                linked.append(dest)
            if ref:
                git("update-ref", "-m", "fetch origin", ref, sha, "0" * 40)
        except (OSError, subprocess.SubprocessError):
            try:
                for item in reversed(linked):
                    item.unlink()
                for item, dest in reversed(moved):
                    move_exclusive(dest, item)
            except OSError:
                raise SystemExit("tgit: could not roll back the checkout safely") from None
            raise
    return True


def main(args):
    try:
        done = fetch(args)
    except (OSError, ValueError, subprocess.SubprocessError):
        print("tgit: native fetch unavailable, using Git", file=sys.stderr)
        done = False
    if not done:
        os.execv(GIT, [GIT, *args])
    print("tgit: verified shallow fetch", file=sys.stderr)
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        output.write("tgit_mode=native\n")
        if Path(".git/index").is_file():
            output.write("tgit_worktree=native\n")


if __name__ == "__main__":
    main(sys.argv[1:])
