#!/usr/bin/env python3
"""Plan and time paired checkout action steps. Only the plan accesses GitHub."""
import time
# The start and stop steps are separate processes. Python 3.9 on macOS has
# a per-process monotonic_ns() epoch, so use the OS-wide clock explicitly.
STOP_NS = time.clock_gettime_ns(time.CLOCK_MONOTONIC)

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

GIT = "/usr/bin/git"
CLIENTS = ("stock", "tgit")
SMOKE = ("nginx/nginx", "git/git")


def check(ok, message):
    if not ok:
        raise ValueError(message)


def resolve(repo):
    try:
        line = subprocess.check_output(
            [GIT, "ls-remote", "--exit-code", f"https://github.com/{repo}.git", "HEAD"],
            env=dict(os.environ, GIT_TERMINAL_PROMPT="0"), stderr=subprocess.PIPE, timeout=45)
        # ls-remote matches suffixes too, including refs/remotes/*/HEAD.
        for entry in line.splitlines():
            match = re.fullmatch(rb"([0-9a-f]{40})\tHEAD", entry)
            if match:
                return match[1].decode("ascii")
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    # Fail only this project's jobs, before either action gets an empty ref.
    return ""


def matrix(suite, samples, project=""):
    from large import REPOS
    corpus = SMOKE if suite == "smoke" else REPOS
    check(not project or project in corpus, "project is outside the selected suite")
    repos = (project,) if project else corpus
    with ThreadPoolExecutor(max_workers=4) as pool:
        targets = list(pool.map(resolve, repos))
    return {"include": [
        dict(repo=repo, sha=targets[i], sample=n, key=repo.replace("/", "-"),
             first=CLIENTS[(corpus.index(repo) + n - 1) % 2])
        for n in range(1, samples + 1) for i, repo in enumerate(repos)
    ]}


def inspect(dest, repo, sha):
    """Use system Git offline. No repository programs, submodules or hooks."""
    env = dict(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0",
               LC_ALL="C", PATH="/usr/bin:/bin")

    def git(*args):
        return subprocess.check_output(
            [GIT, "-C", dest, "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", *args],
            stderr=subprocess.PIPE, timeout=300, env=env)

    db = dest / ".git"
    check(not dest.is_symlink() and db.is_dir() and not db.is_symlink(), "missing Git directory")
    objects = db / "objects"
    check(objects.is_dir() and not objects.is_symlink() and
          not any((objects / "info" / f).exists() for f in ("alternates", "http-alternates")) and
          not any((objects / "pack").glob("*.promisor")), "external or partial object store")
    # checkout v7 writes its HTTP header into git-credentials-*.config.
    # Follow active includes, and reject even dormant host/container/worktree
    # includeIf paths. A fresh checkout has no reason to retain any of them.
    keys = git("config", "--local", "--includes", "--name-only", "-z", "--list").lower().split(b"\0")
    check(not any(k.endswith((b".promisor", b".partialclonefilter", b".partialclone", b".extraheader"))
                  or (k.startswith(b"includeif.") and k.endswith(b".path"))
                  for k in keys), "partial clone or credentials persisted")
    check(git("rev-parse", "HEAD").strip() == sha.encode() and
          (db / "HEAD").read_text().strip() == sha, "expected detached target commit")
    check(git("rev-parse", "--is-shallow-repository").strip() == b"true" and
          (db / "shallow").read_text().splitlines() == [sha], "wrong shallow boundary")
    origin = f"https://github.com/{repo}"
    check(git("remote").splitlines() == [b"origin"] and
          git("remote", "get-url", "--all", "origin").decode().strip() in (origin, origin + ".git"),
          "unexpected origin")
    check(not git("status", "--porcelain=v1", "--untracked-files=all", "-z"), "dirty checkout")
    check(all(row.startswith(b"H ") for row in git("ls-files", "-v", "-z").split(b"\0") if row),
          "skipped or assumed-unchanged files")
    tree = git("rev-parse", "HEAD^{tree}").strip()
    check(git("write-tree").strip() == tree, "index does not match commit")
    index = git("ls-files", "--stage", "-z")
    refs = git("for-each-ref", "--format=%(refname)%00%(objectname)%00%(symref)")
    git("fsck", "--full", "--no-dangling")
    return dict(head=sha, tree=tree.decode(), index=hashlib.sha256(index).hexdigest(),
                files=index.count(b"\0"), refs=hashlib.sha256(refs).hexdigest(), origin=origin,
                shallow=True, clean=True, fsck=True)


def trial(command, client):
    repo, sha = os.environ["TRIAL_REPO"], os.environ["TRIAL_SHA"]
    sample, first = int(os.environ["TRIAL_SAMPLE"]), os.environ["TRIAL_FIRST"]
    check(first in CLIENTS and re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo), "invalid matrix")
    order = list(CLIENTS if first == CLIENTS[0] else reversed(CLIENTS))
    root = Path(os.environ["GITHUB_WORKSPACE"]).resolve()
    check(root == Path.cwd(), "unexpected working directory")
    dest = root / "trial"
    temp = Path(os.environ["RUNNER_TEMP"])
    pair = temp / f"pair-{repo.replace('/', '-')}-{sample}.json"
    timer = temp / "tachyon-checkout-timer"
    raw = dict(repo=repo, sha=sha, sample=sample, runner="ubuntu-24.04", order=order, verified=False,
               timing="adjacent steps including action setup and step transitions")

    def save():
        pair.write_text(json.dumps(raw, indent=2) + "\n")

    if command == "start" and client == first:
        check(not pair.exists(), "existing pair")
        save()
    else:
        raw = json.loads(pair.read_text())
    check(re.fullmatch("[0-9a-f]{40}", sha), "could not resolve public HEAD")
    check(client not in raw and (client == first or first in raw), "unexpected execution order")
    if command == "start":
        check(not os.path.lexists(dest), "trial path already exists")
        with timer.open("x") as f:
            f.write(f"{client} {time.clock_gettime_ns(time.CLOCK_MONOTONIC)}\n")
        return

    started, start_ns = timer.read_text().split()
    check(started == client, "timer mismatch")
    timer.unlink()
    try:
        check(os.environ.get("TRIAL_OUTCOME") == "success", "checkout action failed")
        check(os.environ.get("TRIAL_COMMIT") == sha, "unexpected action commit output")
        state = inspect(dest, repo, sha)
        if client != first:
            check(all(raw[first][k] == v for k, v in state.items()), "checkout states disagree")
        if client == "tgit":
            mode = os.environ.get("TRIAL_MODE")
            check(mode in ("native", "fallback"), "missing execution mode")
            state["mode"] = mode
            if (temp / "ftlc-build.json").exists():
                raw["build"] = json.loads((temp / "ftlc-build.json").read_text())
                raw["phases"] = json.loads((temp / "ftlc-phases.json").read_text())
                raw["timing"] = "bundled client, bootstrap and compilation recorded separately"
        state["seconds"] = (STOP_NS - int(start_ns)) / 1e9
        check(state["seconds"] > 0, "invalid elapsed interval")
        raw[client] = state
        raw["verified"] = client != first
        save()
        print(f"{client} checkout took {state['seconds']:.3f} seconds")
        if client == "tgit" and os.getenv("TRIAL_CONNECTIONS") == "1":
            from connection_trial import profile
            raw["connection_trials"] = profile(dest, repo, sha)
            save()
        if client == "tgit" and os.getenv("TRIAL_STORAGE") == "1":
            from checkout_storage import profile
            profile(dest, repo)
    finally:
        # Only a successful start on this runner can authorize removing trial.
        if dest.is_dir() and not dest.is_symlink():
            shutil.rmtree(dest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan")
    plan.add_argument("suite", choices=("all", "smoke"))
    plan.add_argument("samples", type=int, choices=(1, 2, 3))
    plan.add_argument("--project", default="")
    for c in ("start", "finish"):
        commands.add_parser(c).add_argument("client", choices=CLIENTS)
    args = parser.parse_args()
    if args.command == "plan":
        print("matrix=" + json.dumps(matrix(args.suite, args.samples, args.project), separators=(",", ":")))
    else:
        trial(args.command, args.client)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
        # Never echo command output, paths, or credentials from action inputs.
        sys.exit(str(e) if type(e) is ValueError else "Checkout trial or offline Git verification failed")
