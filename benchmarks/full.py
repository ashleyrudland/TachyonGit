#!/usr/bin/env python3
"""Compare complete, unfiltered HTTPS clones into empty, isolated directories.

Run --phase baseline first, then --phase candidate with --binary and --label,
or use --phase all for interleaved pairs. --runs is the target number of
successful samples per label. Use a fresh --workdir if upstream refs change.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shutil
import signal
from statistics import median
import subprocess
import tempfile
import threading
import time

from bench import build_info, digest, machine, successful, utc, write_results

INTERVAL = 0.25


def pack_size(root):
    # Tachyon builds a sibling staging repository and publishes it by rename.
    # Its incoming file and final pack can briefly refer to the same inode.
    seen = {}
    for directory in root.glob("*/.git/objects/pack"):
        try:
            for path in directory.iterdir():
                if path.suffix == ".pack" or path.name.startswith(("tmp_pack", "incoming")):
                    st = path.stat()
                    seen[st.st_dev, st.st_ino] = st.st_size
        except FileNotFoundError:
            continue  # raced a rename; sample again on the next tick
    return sum(seen.values())


def stock_trace(path):
    # Keep phase timestamps only. Trace2 also records arguments and local paths.
    events = []
    if path.exists():
        with path.open() as f:
            for line in f:
                try:
                    e = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if e.get("event") in ("cmd_name", "exit") or (
                    e.get("event") in ("region_enter", "region_leave")
                    and e.get("category") in ("fetch-pack", "index-pack", "checkout",
                                              "unpack_trees", "progress", "index")):
                    events.append({k: e[k] for k in ("time", "event", "name", "category",
                                                      "label", "t_abs", "t_rel") if k in e})
    return events


def timed(row, cmd, root, env, timeout):
    samples = []
    stop = threading.Event()

    def monitor():
        while not stop.wait(INTERVAL):
            samples.append([round(time.perf_counter() - start, 4), pack_size(root)])

    watcher = threading.Thread(target=monitor, daemon=True)
    cpu = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.perf_counter()
    child = subprocess.Popen(cmd, env=env, cwd=root, start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    watcher.start()
    try:
        _, err = child.communicate(timeout=timeout)
    except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        _, err = child.communicate()
        if isinstance(exc, KeyboardInterrupt):
            raise
        row["error"] = "clone timeout"
    finally:
        end = time.perf_counter()
        stop.set()
        watcher.join()
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    elapsed = end - start
    final = pack_size(root)
    samples.append([round(elapsed, 4), final])
    first = next((t for t, n in samples if n), None)
    complete = next((t for t, n in samples if final and n >= final), None)
    row.update(seconds=elapsed, returncode=child.returncode,
               user_seconds=usage.ru_utime - cpu.ru_utime,
               system_seconds=usage.ru_stime - cpu.ru_stime,
               stderr=err.decode(errors="replace").replace(str(root), "$TRIAL")[-16000:],
               pack_bytes=final, pack_samples=samples, first_pack_seconds=first,
               final_size_seen_seconds=complete,
               observed_growth_seconds=round(complete - first, 4) if complete and first else None)
    if child.returncode:
        row.setdefault("error", "clone failed")


def verify(git, dest, url, env):
    # All verification uses the independently selected stock executable.
    offline = dict(env, GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", LC_ALL="C")
    base = [git, "-C", str(dest)]

    def run(*args, stdout=subprocess.PIPE):
        p = subprocess.run([*base, *args], env=offline, stdout=stdout,
                           stderr=subprocess.PIPE, check=True, timeout=3600)
        return p.stdout

    def text(*args):
        return run(*args).decode().strip()

    db = dest / ".git"
    objects = db / "objects"
    keys = run("config", "--local", "--name-only", "--null", "--list").lower().split(b"\0")
    if (db.is_symlink() or objects.is_symlink() or not objects.is_dir()
            or (db / "shallow").exists() or text("rev-parse", "--is-shallow-repository") != "false"
            or any((objects / "info" / key).exists() for key in ("alternates", "http-alternates"))
            or any((objects / "pack").glob("*.promisor"))
            or any(k.endswith((b".promisor", b".partialclonefilter", b"extensions.partialclone")) for k in keys)):
        raise ValueError("clone is shallow, partial, or references a separate object database")
    if text("config", "--get", "remote.origin.url") != url:
        raise ValueError("unexpected origin")
    if run("status", "--porcelain=v1", "-z", "--untracked-files=all"):
        raise ValueError("dirty checkout")
    run("fsck", "--full", "--no-dangling", stdout=subprocess.DEVNULL)
    refs = run("for-each-ref", "--sort=refname", "--format=%(refname) %(objectname) %(symref)")
    index = run("ls-files", "-s", "-z")
    tree = text("rev-parse", "HEAD^{tree}")
    if tree != text("write-tree"):
        raise ValueError("index does not match HEAD")
    # Sort externally for large histories; object packing and enumeration order
    # may vary even when the complete reachable object sets are identical.
    checksum = hashlib.sha256()
    count = 0
    with tempfile.TemporaryFile(dir=dest.parent) as ids, tempfile.TemporaryFile(dir=dest.parent) as sorted_ids:
        run("rev-list", "--objects", "--all", "--no-object-names", "--missing=error", stdout=ids)
        ids.seek(0)
        subprocess.run(["sort", "-u"], env=dict(offline, TMPDIR=str(dest.parent)),
                       stdin=ids, stdout=sorted_ids, check=True, timeout=3600)
        sorted_ids.seek(0)
        for chunk in iter(lambda: sorted_ids.read(1024 * 1024), b""):
            checksum.update(chunk)
            count += chunk.count(b"\n")
    return {
        "head": text("rev-parse", "HEAD"), "branch": text("symbolic-ref", "HEAD"),
        "origin_head": text("symbolic-ref", "refs/remotes/origin/HEAD"),
        "upstream": text("rev-parse", "--symbolic-full-name", "@{upstream}"),
        "origin": url, "refspec": text("config", "--get-all", "remote.origin.fetch"),
        "ref_count": len(refs.splitlines()), "refs_sha256": digest(refs),
        "tracked": index.count(b"\0"), "index_sha256": digest(index), "tree": tree,
        "reachable_objects": count, "reachable_sha256": checksum.hexdigest(),
        "clean": True, "fsck_full": "ok", "shallow": False, "promisor": False, "alternates": False,
    }


def trial(args, repo, label, number, expected):
    stock = label == "stock"
    binary = args.git if stock else args.binary
    url = "https://github.com/" + repo + ".git"
    cmd = [binary, "clone", url, "repo"]
    row = {"repo": repo, "label": label, "sample": number, "started": utc(),
           "command": [Path(binary).name, *cmd[1:]]}
    print("%s %s #%d starting" % (repo, label, number), flush=True)
    with tempfile.TemporaryDirectory(prefix="trial-", dir=args.workdir) as scratch:
        root = Path(scratch)
        trace = root / "trace.json"
        # Prevent inherited Git or XDG configuration, URL rewrites, alternates
        # and repository caches from affecting these public-network trials.
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "TACHYON_"))}
        env.update(HOME=scratch, XDG_CONFIG_HOME=scratch, GIT_CONFIG_NOSYSTEM="1",
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0", LC_ALL="C")
        clone_env = env.copy()
        if stock:
            clone_env["GIT_TRACE2_EVENT"] = str(trace)
        else:
            clone_env.update(TACHYON_GIT=args.git, TACHYON_TRACE="1", **args.tuning)
            row.update(build_info(binary), tuning=args.tuning)
        try:
            timed(row, cmd, root, clone_env, args.timeout)
            if stock:
                row["trace2"] = stock_trace(trace)
            else:
                row["native_complete"] = ("tachyon: clone complete" in row["stderr"]
                                          and "delegating to Git" not in row["stderr"])
                if not row["native_complete"]:
                    row.setdefault("error", "native clone did not complete")
            if "error" not in row:
                print("  %.3fs, %d pack bytes, verifying offline" %
                      (row["seconds"], row["pack_bytes"]), flush=True)
                row["state"] = verify(args.git, root / "repo", url, env)
                if expected and row["state"] != expected:
                    changed = [k for k in expected if row["state"].get(k) != expected[k]]
                    row["error"] = "different from baseline: " + ", ".join(changed)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            row["error"] = str(exc).replace(scratch, "$TRIAL")
            if isinstance(exc, subprocess.CalledProcessError) and exc.stderr:
                row["validation_stderr"] = exc.stderr.decode(errors="replace")[-2000:].replace(scratch, "$TRIAL")
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--git", default=shutil.which("git"))
    parser.add_argument("--binary", help="candidate executable")
    parser.add_argument("--label", default="tachyon")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--timeout", type=int, default=3600)
    parser.add_argument("--repo", action="append", required=True, help="owner/repo, repeatable")
    parser.add_argument("--phase", choices=("baseline", "candidate", "all"), default="all")
    args = parser.parse_args()
    if args.runs < 1 or args.timeout < 1 or not args.label or args.label == "stock":
        parser.error("use positive runs and timeout and a candidate label other than stock")
    if any(not re.fullmatch(r"[a-zA-Z0-9_-]+/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", r) for r in args.repo):
        parser.error("expected --repo owner/repo")
    if not args.git or not shutil.which(args.git):
        parser.error("provide an executable --git")
    args.git = os.path.abspath(shutil.which(args.git))
    if args.phase != "baseline":
        if not args.binary or not os.access(args.binary, os.X_OK) or not os.path.isfile(args.binary):
            parser.error("provide an executable --binary")
        args.binary = os.path.abspath(args.binary)
    args.tuning = {k: os.environ[k] for k in ("TACHYON_LANES", "TACHYON_GIT_INDEX",
                                              "TACHYON_GIT_CHECKOUT", "TACHYON_RANGES",
                                              "TACHYON_HISTORY") if k in os.environ}
    args.workdir = args.workdir.resolve()
    args.workdir.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = (args.workdir / ".full.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    path = args.workdir / "results.json"
    host = machine(args.git)
    if path.exists():
        data = json.loads(path.read_text())
        if data.get("suite") != "full-v1" or any(
                data["machine"][key] != host[key] for key in ("arch", "system", "git", "release")):
            parser.error("unrelated suite or different host or Git version, use a new --workdir")
    else:
        data = {"suite": "full-v1", "machine": host, "runs": [],
                "method": "Wall and child CPU time cover clone through process exit. Offline checks "
                          "are excluded. Samples are [elapsed seconds, observed pack bytes] every "
                          "0.25 s plus exit. On-disk growth approximates transfer, and can include "
                          "buffering and pack replay. These are not network byte or latency counters."}
    labels = {"all": ["stock", args.label], "baseline": ["stock"], "candidate": [args.label]}[args.phase]
    for repo in args.repo:
        baseline = successful(data, repo, "stock")
        if not baseline and args.phase == "candidate":
            parser.error("run --phase baseline first for " + repo)
        expected = baseline[0]["state"] if baseline else None
        if args.phase != "baseline":
            info = build_info(args.binary)
            for r in successful(data, repo, args.label):
                if r["tuning"] != args.tuning or any(r.get(k) != info.get(k) for k in
                                                    ("binary_sha256", "helper_sha256")):
                    parser.error("candidate or settings changed, choose a new --label")
        for number in range(1, args.runs + 1):
            for label in labels:
                if len(successful(data, repo, label)) >= number:
                    continue
                row = trial(args, repo, label, number, expected)
                data["runs"].append(row)
                write_results(path, data)
                if "error" in row:
                    raise SystemExit("Excluded run: " + row["error"] + "\n" + row.get("stderr", ""))
                expected = row["state"]
                print("  verified %d reachable objects" % expected["reachable_objects"], flush=True)
        stock = median(r["seconds"] for r in successful(data, repo, "stock"))
        trials = successful(data, repo, args.label)
        if trials:
            after = median(r["seconds"] for r in trials)
            print("%s stock %.3fs, %s %.3fs, %.3fx" % (repo, stock, args.label, after, stock / after))


if __name__ == "__main__":
    main()
