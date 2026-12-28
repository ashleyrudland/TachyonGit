"""Supply a pinned shallow fetch to actions/checkout on a fresh hosted runner.

The official action owns inputs, access checks, auth, working files and post-job
cleanup. Only the empty object store and a validated fetch ref are populated here.
"""
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

GIT = "/usr/bin/git"
RELEASE = "https://github.com/ashleyrudland/TachyonGit/releases/download/v0.1.0"
ASSET = "TachyonGit-Linux-x86_64.tar.gz"
DIGEST = "c618ca64016f78f2165dc76e939c3c3a0752b21cc9ffd27bac1d7b8114f64870"
PREFIX = ["-c", "protocol.version=2", "fetch", "--no-tags", "--prune", "--no-recurse-submodules"]
TRANSPORT_ENV = {
    "GIT_ALLOW_PROTOCOL", "GIT_PROTOCOL_FROM_USER", "GIT_PROXY_COMMAND",
    "HTTPS_PROXY", "ALL_PROXY", "CURL_CA_BUNDLE", "SSL_CERT_FILE", "SSL_CERT_DIR",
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
    package = tmp / ASSET
    subprocess.run(["/usr/bin/curl", "-qfsSL", "--proto", "=https", "--proto-redir", "=https",
                    "--max-time", "15", "--max-filesize", "8388608", "-o", package,
                    f"{RELEASE}/{ASSET}"], check=True, env=env)
    if hashlib.sha256(package.read_bytes()).hexdigest() != DIGEST:
        raise ValueError("release digest mismatch")
    subprocess.run(["/usr/bin/tar", "-xzf", package, "-C", tmp,
                    "TachyonGit/tachyon", "TachyonGit/tachyon-io"], check=True, env=env)
    return tmp / "TachyonGit/tachyon"


def fetch(args):
    pin = target(args)
    if not pin or any(key.upper() in TRANSPORT_ENV or key.startswith("GIT_SSL_") for key in os.environ):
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
    if (not db.is_dir() or db.is_symlink() or git("rev-parse", "--show-object-format") != "sha1"
            or git("for-each-ref", "--count=1") or any(pack.iterdir())
            or any((db / f).exists() for f in ("shallow", "index", "FETCH_HEAD", "objects/info/alternates"))):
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
        subprocess.run([client, "clone", "-q", "--depth=1", "--no-tags", "--no-checkout",
                        url + ".git", stage], cwd=tmp, check=True, stderr=subprocess.PIPE,
                       env=dict(env, TACHYON_ACTION_SHA=sha, TACHYON_LANES="8"))
        source = stage / ".git"
        if (source / "HEAD").read_text().strip() != sha or (source / "shallow").read_text() != sha + "\n":
            raise ValueError("wrong pinned revision")
        # Hard links never overwrite an existing file. Roll back only entries
        # created by this attempt if publication fails before the ref update.
        head = tmp / "FETCH_HEAD"
        head.write_text(f"{sha}\t\t'{sha}' of {url}\n")
        linked = []
        try:
            for item in [*(source / "objects/pack").iterdir(), source / "shallow", head]:
                dest = (db if item.name in ("shallow", "FETCH_HEAD") else pack) / item.name
                os.link(item, dest)
                linked.append(dest)
            if ref:
                git("update-ref", "-m", "fetch origin", ref, sha, "0" * 40)
        except (OSError, subprocess.SubprocessError):
            for item in reversed(linked):
                item.unlink()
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


if __name__ == "__main__":
    main(sys.argv[1:])
