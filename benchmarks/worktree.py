#!/usr/bin/env python3
"""Time an opt-in worktree-first clone and verify final parity with full.py.

Use a different output file for each mode. Completed repositories are skipped
when resuming an interrupted invocation with the same build and baseline.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from bench import build_info, digest, machine, successful, utc, write_results
from full import pack_size, verify

GIT = "/usr/bin/git"
STATUS = ["-C", "repo", "status", "--porcelain"]
LOG = ["-C", "repo", "log", "-1", "--format=%H"]
SUITE = "worktree-first-v1"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def compare(actual, expected, phase):
    different = sorted(k for k in actual.keys() | expected.keys() if actual.get(k) != expected.get(k))
    require(not different, f"{phase} differs from stock: {', '.join(different)}")


def snapshot(dest, expected, env, timeout, *, independent=False):
    """Independently prove that the shallow HEAD, index and worktree are complete."""
    offline = dict(env, GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1")

    def git(*args, stdout=subprocess.PIPE):
        return subprocess.run([GIT, "-C", dest, *args], env=offline, stdout=stdout,
                              stderr=subprocess.PIPE, check=True, timeout=timeout).stdout

    def text(*args):
        return git(*args).decode().strip()

    db = dest / ".git"
    objects = db / "objects"
    keys = git("config", "--local", "--name-only", "--null", "--list").lower().split(b"\0")
    require(not db.is_symlink() and objects.is_dir() and not objects.is_symlink() and
            not any((objects / "info" / name).exists() for name in ("alternates", "http-alternates")),
            "snapshot references an external object database")
    require(not any((objects / "pack").glob("*.promisor")) and
            not any(k.endswith((b".promisor", b".partialclonefilter", b"extensions.partialclone"))
                    for k in keys), "snapshot contains promisor configuration or packs")
    require(text("rev-parse", "--is-shallow-repository") == "true" and
            (db / "shallow").read_text().splitlines() == [expected["head"]] and
            text("rev-list", "--count", "HEAD") == "1", "expected depth-one boundary at HEAD")
    require(not git("status", "--porcelain=v1", "-z", "--untracked-files=all"), "dirty snapshot")
    require(all(p.startswith(b"H ") for p in git("ls-files", "-v", "-z").split(b"\0") if p),
            "snapshot contains skipped or assumed-unchanged paths")
    index = git("ls-files", "-s", "-z")
    state = {
        "head": text("rev-parse", "HEAD"), "tree": text("rev-parse", "HEAD^{tree}"),
        "branch": text("symbolic-ref", "HEAD"),
        "origin_head": text("symbolic-ref", "refs/remotes/origin/HEAD"),
        "origin": text("config", "--get", "remote.origin.url"),
        "upstream": text("rev-parse", "--symbolic-full-name", "@{upstream}"),
        "tracked": index.count(b"\0"), "index_sha256": digest(index), "clean": True,
    }
    if not independent:
        compare(state, {k: expected[k] for k in state}, "snapshot")
    require(state["tree"] == text("write-tree"), "snapshot index does not match the root tree")
    git("rev-list", "--objects", "--missing=error", "HEAD", stdout=subprocess.DEVNULL)
    git("fsck", "--full", "--no-dangling", stdout=subprocess.DEVNULL)
    return dict(state, shallow=True, boundaries=[state["head"]], promisor=False,
                alternates=False, fsck_full="ok")


def trial(args, repo, stock):
    url = stock["state"]["origin"]
    background = args.mode != "lazy"
    root = Path(tempfile.mkdtemp(prefix="tachyon-worktree-")).resolve()
    dest = root / "repo"
    marker, shallow = dest / ".git/tachyon-history", dest / ".git/shallow"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "TACHYON_"))}
    env.update(HOME=str(root), XDG_CONFIG_HOME=str(root), GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0", LC_ALL="C")
    normal = dict(env, TACHYON_GIT=GIT, TACHYON_TRACE="1")
    opt_in = dict(normal, TACHYON_WORKTREE_FIRST=args.mode if background else "1")
    row = {"repo": repo, "mode": args.mode, "started": utc(), "stock_seconds": stock["seconds"],
           "stock_started": stock["started"], "stock_state": stock["state"],
           "commands": {}, "verified": False}

    def invoke(name, command, environment):
        row["commands"][name] = [Path(args.binary).name, *command]
        # A background fetch can inherit descriptors after the foreground exits.
        # Real files let us time waitpid without waiting for pipe EOF.
        with (root / (name + ".out")).open("wb") as out, (root / (name + ".err")).open("wb") as err:
            start = time.perf_counter()
            proc = subprocess.Popen([args.binary, *command], cwd=root, env=environment,
                                    start_new_session=True, stdout=out, stderr=err)

            def timeout(_signum, _frame):
                raise subprocess.TimeoutExpired(command, args.timeout)

            # Popen.wait(timeout=...) polls, which can add tens of ms to a
            # short command. Use a blocking wait and a POSIX deadline instead.
            old = signal.signal(signal.SIGALRM, timeout)
            signal.alarm(args.timeout)
            try:
                rc = proc.wait()
                end = time.perf_counter()
            except (subprocess.TimeoutExpired, KeyboardInterrupt):
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
                raise
            finally:
                signal.alarm(0)
                signal.signal(signal.SIGALRM, old)
        row[name + "_seconds"] = end - start
        require(rc == 0, f"{name} exited {rc}")
        return start, end

    def trace(name):
        path = root / (name + ".err")
        with path.open("rb") as logs:
            logs.seek(max(0, path.stat().st_size - 16000))
            return logs.read().decode(errors="replace").replace(str(root), "$TRIAL")

    try:
        start, ready = invoke("clone", ["clone", url, "repo"], opt_in)
        row.update(observed_shallow=shallow.is_file(), marker_on_return=marker.exists(),
                   ready_pack_bytes=pack_size(root))
        ready_event = ("tachyon: worktree ready, background download started" if background
                       else "tachyon: worktree ready, history deferred")
        require(ready_event in trace("clone"), "native worktree-first clone did not complete")
        row["ready_speedup"] = stock["seconds"] / row["clone_seconds"]
        print(f"{repo}: foreground returned in {row['clone_seconds']:.3f}s", flush=True)
        if not background:
            require(row["marker_on_return"], "missing history marker")
            row["snapshot"] = snapshot(dest, stock["state"], env, args.timeout)
            packs = sorted(p.name for p in (dest / ".git/objects/pack").glob("*.pack"))

        invoke("status", STATUS, normal)
        require(not (root / "status.out").read_bytes(), "status reported worktree changes")
        row.update(shallow_after_status=shallow.is_file(), marker_after_status=marker.exists(),
                   status_pack_bytes=pack_size(root))
        if not background:
            require(row["shallow_after_status"] and row["marker_after_status"] and
                    shallow.read_text().splitlines() == [stock["state"]["head"]] and
                    sorted(p.name for p in (dest / ".git/objects/pack").glob("*.pack")) == packs and
                    row["status_pack_bytes"] == row["ready_pack_bytes"],
                    "status unexpectedly changed the shallow repository")

        if not background or row["marker_after_status"]:
            _, finished = invoke("log", LOG, normal)
            require((root / "log.out").read_bytes() == stock["state"]["head"].encode() + b"\n",
                    "history command did not print the expected HEAD")
        else:
            finished = time.perf_counter()
        require(not marker.exists() and not shallow.exists(), "history completion did not finish")
        if background:
            # Completion can race status. Report a caller-observed upper bound,
            # never add concurrently running fetch time to foreground time.
            row["hydration_seconds"] = finished - ready
            row["total_seconds"] = finished - start
        else:
            row["hydration_seconds"] = row["log_seconds"]
            row["total_seconds"] = row["clone_seconds"] + row["log_seconds"]
        row["total_speedup"] = stock["seconds"] / row["total_seconds"]
        if background:
            report = dest / ".git/tachyon-history.log"
            if report.exists():
                row["background_trace"] = report.read_text(errors="replace")[-16000:].replace(str(root), "$TRIAL")
        row["final_pack_bytes"] = pack_size(root)
        print(f"  total {row['total_seconds']:.3f}s, checking complete history offline", flush=True)
        row["state"] = verify(GIT, dest, url, env)
        compare(row["state"], stock["state"], "completed repository")
        row["verified"] = True
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        row["error"] = str(exc).replace(str(root), "$TRIAL")
        if isinstance(exc, subprocess.CalledProcessError) and exc.stderr:
            row["validation_stderr"] = exc.stderr.decode(errors="replace")[-2000:].replace(str(root), "$TRIAL")
    finally:
        for name in row["commands"]:
            if (root / (name + ".err")).exists():
                row[name + "_trace"] = trace(name)
        if background and marker.exists():
            print(f"Pending background work, preserving {root}", file=sys.stderr)
        else:
            shutil.rmtree(root)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--binary", type=os.path.abspath, default="build/git")
    parser.add_argument("--repo", action="append", required=True)
    parser.add_argument("--mode", choices=("lazy", "background", "parallel"), default="lazy")
    parser.add_argument("--timeout", type=int, default=3600)
    args = parser.parse_args()
    if args.timeout < 1 or not os.path.isfile(args.binary) or not os.access(args.binary, os.X_OK):
        parser.error("expected a positive timeout and an executable --binary")
    baseline = json.loads(args.baseline.read_text())
    host = machine(GIT)
    required = ("arch", "system", "git", "release")
    if baseline.get("suite") != "full-v1" or any(baseline["machine"][k] != host[k] for k in required):
        parser.error("expected a full.py baseline from this host and stock Git version")
    build = {k: v for k, v in build_info(args.binary).items() if k.endswith("_sha256")}
    references = {}
    for repo in args.repo:
        if not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_-][A-Za-z0-9_.-]*", repo):
            parser.error("expected --repo owner/repo")
        url = f"https://github.com/{repo}.git"
        candidates = [r for r in successful(baseline, repo, "stock")
                      if r["command"] == ["git", "clone", url, "repo"] and r["state"]["origin"] == url]
        if not candidates:
            parser.error("missing verified stock clone for " + repo)
        references[repo] = candidates[0]
    if args.output.exists():
        data = json.loads(args.output.read_text())
        if (data.get("suite") != SUITE or data["mode"] != args.mode or data["candidate"] != build or
                any(data["machine"][k] != host[k] for k in required)):
            parser.error("different suite, mode, binary or machine; choose a new output file")
    else:
        method = ("Unpaired single stock clone from full.py. Fresh worktree-first clone with "
                  "TACHYON_WORKTREE_FIRST set only for clone. Full offline verification is untimed. ")
        method += ("Total is elapsed time through status and, if needed, the log barrier. "
                   "Foreground shallow and pack observations race the background worker."
                   if args.mode != "lazy" else
                   "Total is clone plus first log wall time, excluding snapshot validation and status.")
        data = {"suite": SUITE, "mode": args.mode, "candidate": build, "machine": host,
                "method": method, "runs": []}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    for repo, stock in references.items():
        done = next((r for r in data["runs"] if r["repo"] == repo and r["verified"]), None)
        if done:
            if done["stock_state"] != stock["state"] or done["stock_started"] != stock["started"]:
                parser.error(f"stock reference changed for {repo}, use a new output file")
            print(f"{repo}: already verified", flush=True)
            continue
        row = trial(args, repo, stock)
        data["runs"].append(row)
        write_results(args.output, data)
        if not row["verified"]:
            raise SystemExit(row["error"] + "\n" + row.get("log_trace", row.get("clone_trace", "")))
        print(f"  verified. Stock {row['stock_seconds']:.3f}s, foreground {row['ready_speedup']:.2f}x, "
              f"including history {row['total_speedup']:.2f}x", flush=True)


if __name__ == "__main__":
    main()
