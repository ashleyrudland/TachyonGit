#!/usr/bin/env python3
"""Measure complete, editable default-branch snapshots before history arrives.

The command is a plain clone. The explicit lazy policy keeps the repository
shallow and still while the independent verifier runs. No worker outlives a
trial. The stock clone can be timed separately on another fresh directory.
"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from bench import build_info, machine, utc, write_results
from full import pack_size
from worktree import GIT, require, snapshot

REPOS = (
    "nginx/nginx", "vuejs/core", "Homebrew/brew", "redis/redis", "denoland/deno",
    "ruby/ruby", "react/react", "oven-sh/bun", "microsoft/TypeScript", "python/cpython",
    "rust-lang/rust", "nodejs/node", "microsoft/vscode", "kubernetes/kubernetes",
    "torvalds/linux", "llvm/llvm-project", "chromium/chromium", "git/git", "curl/curl", "golang/go",
)
# A separate history-heavy test for Homebrew's package catalog. It is
# deliberately excluded from the twenty-project summary statistics.
CHALLENGE = "Homebrew/homebrew-core"


def check_snapshot(dest, url, env, timeout):
    offline = dict(env, GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1")
    def git(*args):
        return subprocess.check_output([GIT, "-C", dest, *args], env=offline, timeout=timeout).strip()
    head = git("rev-parse", "HEAD").decode()
    require((dest / ".git/tachyon-history").read_text() == url + "\n", "unmarked snapshot")
    state = snapshot(dest, {"head": head}, offline, timeout, independent=True)
    require(state["origin"] == url and state["branch"].startswith("refs/heads/")
            and state["upstream"] == state["origin_head"] == "refs/remotes/origin/" + state["branch"][11:]
            and git("rev-parse", "@{upstream}").decode() == head, "bad tracking configuration")
    return state


def trial(args, repo):
    url = f"https://github.com/{repo}.git"
    row = dict(repo=repo, started=utc(), command=["git", "clone", url, "repo"], verified=False)
    with tempfile.TemporaryDirectory(dir=args.workdir, prefix="ready-") as temp:
        root = Path(temp)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "TACHYON_"))}
        env.update(HOME=temp, XDG_CONFIG_HOME=temp, GIT_CONFIG_NOSYSTEM="1",
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0", LC_ALL="C")
        # The harness disallows a transparent full-clone retry. Otherwise
        # failed snapshots can turn into hours of unplanned duplicate traffic.
        guard = root / "guard"
        guard.write_text('#!/bin/sh\nif test "$1" = clone; then exit 96; fi\nexec /usr/bin/git "$@"\n')
        guard.chmod(0o700)
        opts = dict(env, TACHYON_WORKTREE_FIRST="lazy", TACHYON_GIT=str(guard), TACHYON_TRACE="1")
        if args.lanes:
            opts.update(TACHYON_LANES=str(args.lanes))
        try:
            start = time.perf_counter()
            p = subprocess.run([args.binary, *row["command"][1:]], cwd=root, env=opts,
                               capture_output=True, timeout=args.timeout)
            row.update(seconds=time.perf_counter()-start, returncode=p.returncode, pack_bytes=pack_size(root),
                       trace=p.stderr.decode(errors="replace").replace(temp, "$TRIAL")[-16000:])
            require(not p.returncode and "worktree ready, history deferred" in row["trace"],
                    "native clone did not complete")
            print(f"  {repo} files available in {row['seconds']:.3f}s, checking offline", flush=True)
            row["state"] = check_snapshot(root / "repo", url, env, args.timeout)
            row["verified"] = True
        except (ValueError, OSError, subprocess.SubprocessError) as e:
            row["error"] = str(e).replace(temp, "$TRIAL")
            if getattr(e, "stderr", None):
                row["detail"] = e.stderr.decode(errors="replace").replace(temp, "$TRIAL")[-500:]
    return row


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--binary", type=os.path.abspath, default=os.path.abspath("build/git"))
    p.add_argument("--repo", action="append", choices=(*REPOS, CHALLENGE))
    p.add_argument("--workdir", type=Path, required=True)
    p.add_argument("--lanes", type=int, choices=range(1,9))
    p.add_argument("--timeout", type=int, default=10800)
    args = p.parse_args()
    args.workdir = args.workdir.resolve()
    args.workdir.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = (args.workdir / ".lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    data = dict(suite="editable-v1", candidate=build_info(args.binary), machine=machine(GIT),
                mode="lazy", lanes=args.lanes or 4, runs=[])
    path = args.workdir / "results.json"
    if path.exists():
        prev = json.loads(path.read_text())
        require(all(data[k] == prev[k] for k in ["candidate", "mode", "lanes", "suite"]),
                "changed build or options")
        data = prev
    for repo in args.repo or REPOS:
        if any(r["repo"] == repo and r["verified"] for r in data["runs"]):
            continue
        print(f"{repo} starting at {utc()}", flush=True)
        require(build_info(args.binary) == data["candidate"], "changed binary")
        row = trial(args, repo)
        data["runs"].append(row)
        write_results(path, data)
        print("  verified" if row["verified"] else "  failed: " + row["error"], flush=True)


if __name__ == "__main__":
    main()
