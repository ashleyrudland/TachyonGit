#!/usr/bin/env python3
"""Benchmark cold GitHub clones, then independently verify results with stock Git.

Example: python3 benchmarks/bench.py --workdir /tmp/clone-01 --binary build/tachyon
Use --phase baseline and --phase candidate to run separately. Reuse the same
directory to resume, or give a new --label to compare another implementation.
Each measured cold clone starts without a checkout or local repository cache.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from statistics import median

SHALLOW = ("--depth=1",)
NO_CHECKOUT = ("--depth=1", "--no-checkout")
SPARSE = ("--sparse", "--depth=1", "--filter=tree:0")
REPOS = {
    "git": ("git/git", ()),
    "vscode": ("microsoft/vscode", SHALLOW),
    "rust": ("rust-lang/rust", SHALLOW),
    "linux": ("torvalds/linux", SHALLOW),
    "linux-no-checkout": ("torvalds/linux", NO_CHECKOUT),
    "git-tree": ("git/git", SPARSE),
    "vscode-tree": ("microsoft/vscode", SPARSE),
    "linux-tree": ("torvalds/linux", SPARSE),
}


def trace_counts(path):
    # Trace2 shows Git subcommands, not HTTP request counts. Never retain
    # the raw command lines, environment, IDs, or filesystem paths.
    commands = {"remote-curl": 0, "index-pack": 0}
    fetches = []
    if path.is_file():
        with path.open() as trace:
            for line in trace:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:  # e.g. a timeout mid-write
                    continue
                if event["event"] == "cmd_name" and event["name"] in commands:
                    commands[event["name"]] += 1
                if event.get("category") == "promisor" and event.get("key") == "fetch_count":
                    fetches.append(int(event["value"]))
    return {"git_commands": commands, "promisor_fetch_sizes": fetches}


def utc():
    return datetime.now(timezone.utc).isoformat()


def timed_clone(cmd, env, timeout):
    row = {"started": utc(), "command": [Path(cmd[0]).name, *cmd[1:-1], "$DEST"]}
    start = time.perf_counter()
    proc = subprocess.Popen(cmd, env=env, start_new_session=True, stderr=subprocess.PIPE,
                            stdout=subprocess.DEVNULL)
    try:
        _, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        _, stderr = proc.communicate()
        row["error"] = "clone exceeded %d s timeout" % timeout
    row.update(seconds=time.perf_counter() - start, returncode=proc.returncode,
               stderr=stderr.decode("utf-8", "replace")[-4000:])
    if proc.returncode:
        row.setdefault("error", "clone failed")
    return row


def digest(data):
    return hashlib.sha256(data).hexdigest()


def build_info(binary):
    info = {"binary_sha256": digest(Path(binary).read_bytes())}
    helper = Path(binary).resolve().with_name("tachyon-io")
    if helper.is_file():
        info["helper_sha256"] = digest(helper.read_bytes())
    if os.environ.get("TACHYON_LANES"):
        info["lanes"] = os.environ["TACHYON_LANES"]
    return info


def machine(git):
    info = {"system": platform.system(), "release": platform.release(),
            "arch": platform.machine(), "cpus": os.cpu_count(),
            "git": subprocess.check_output([git, "--version"], text=True).strip()}
    if platform.system() == "Darwin":
        info["macOS"] = platform.mac_ver()[0]
        for key in ("machdep.cpu.brand_string", "hw.memsize"):
            p = subprocess.run(["sysctl", "-n", key], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, text=True)
            if p.returncode == 0:
                info[key] = p.stdout.strip()
    return info


def inspect(git, dest, options):
    def run(*args):
        return subprocess.run([git, "-C", str(dest), *args], capture_output=True,
                              timeout=300, check=True, env=dict(os.environ, GIT_NO_LAZY_FETCH="1")).stdout

    def value(*args):
        return run(*args).decode("utf-8", "replace").strip()

    refs = run("for-each-ref", "--sort=refname", "--format=%(refname) %(objectname) %(symref)")
    index = run("ls-files", "-s", "-z")
    shallow = dest / ".git/shallow"
    state = {
        "head": value("rev-parse", "HEAD"),
        "branch": value("symbolic-ref", "HEAD"),
        "upstream": value("rev-parse", "--symbolic-full-name", "@{upstream}"),
        "origin": value("config", "remote.origin.url"),
        "refspec": value("config", "--get-all", "remote.origin.fetch"),
        "ref_count": len(refs.splitlines()), "refs_sha256": digest(refs),
        "tracked": index.count(b"\0"), "index_sha256": digest(index),
        "shallow": value("rev-parse", "--is-shallow-repository") == "true",
        "boundaries": sorted(shallow.read_text().splitlines()) if shallow.is_file() else [],
    }
    if options == SPARSE:
        paths = run("ls-files", "-t", "-z").split(b"\0")[:-1]
        state.update({
            "promisor": value("config", "--bool", "remote.origin.promisor"),
            "filter": value("config", "remote.origin.partialclonefilter"),
            "sparse_checkout": value("config", "--bool", "core.sparseCheckout"),
            "cone": value("config", "--bool", "core.sparseCheckoutCone"),
            "patterns": (dest / ".git/info/sparse-checkout").read_text(),
            "materialized": sum(p.startswith(b"H ") for p in paths),
            "skip_worktree_sha256": digest(b"\0".join(paths)),
        })
    if options == NO_CHECKOUT:
        # No index is the expected state. A plain status here would report
        # every entry as staged for deletion, even for a correct stock clone.
        state["head_paths"] = run("ls-tree", "-r", "--name-only", "-z", "HEAD").count(b"\0")
        state["index_present"] = (dest / ".git/index").exists()
        state["worktree_empty"] = all(p.name == ".git" for p in dest.iterdir())
        if state["index_present"] or not state["worktree_empty"]:
            raise ValueError("--no-checkout populated the index or working directory")
        status = b""
    else:
        status = run("status", "--porcelain=v1", "-z", "--untracked-files=all")
    run("fsck", "--connectivity-only")
    packs = list((dest / ".git/objects/pack").glob("*.pack"))
    return {"state": state, "pack_bytes": sum(f.stat().st_size for f in packs),
            "connectivity": "ok", "clean": None if options == NO_CHECKOUT else not status,
            "status_excerpt": status[:300].decode("utf-8", "replace")}


def validate(row, git, dest, options, expected):
    if "error" in row:
        return
    try:
        row.update(inspect(git, dest, options))
        if row["clean"] is False:
            row["error"] = "dirty checkout"
        elif row["state"]["shallow"] != ("--depth=1" in options):
            row["error"] = "unexpected shallow state"
        elif options == SPARSE and (row["state"]["sparse_checkout"] != "true" or
                                    row["state"]["promisor"] != "true" or
                                    row["state"]["filter"] != "tree:0"):
            row["error"] = "clone lacks sparse or partial-clone configuration"
        elif expected:
            fields = [k for k, value in expected.items() if row["state"].get(k) != value]
            if fields:
                row["error"] = "differs from baseline in " + ", ".join(fields)
    except subprocess.CalledProcessError as exc:
        row["error"] = "git %s failed: %s" % (exc.cmd[3], exc.stderr.decode("utf-8", "replace")[-500:])
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        row["error"] = "validation failed: " + str(exc)


def write_results(path, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as out:
        json.dump(data, out, sort_keys=True, indent=2)
        out.write("\n")
    os.replace(out.name, path)


def capture(args, name, label, sample, expected):
    slug, options = REPOS[name]
    if shutil.disk_usage(args.workdir).free < 12 * 2**30:
        raise SystemExit("Less than 12 GiB free in benchmark directory")
    env = os.environ.copy()
    exe = args.git if label == "stock" else args.binary
    with tempfile.TemporaryDirectory(prefix=name + "-", dir=args.workdir) as tmp:
        dest = Path(tmp) / "repo"
        trace = Path(tmp) / "events"
        if options == SPARSE:
            env["GIT_TRACE2_EVENT"] = str(trace)
        if label != "stock":
            env["TACHYON_TRACE"] = "1"
            env["TACHYON_GIT"] = os.path.abspath(args.git)
        cmd = [exe, "clone", "--quiet", *options, "https://github.com/" + slug + ".git", str(dest)]
        print("%s %s #%d cloning..." % (name, label, sample), flush=True)
        row = timed_clone(cmd, env, args.timeout)
        row.update(repo=name, label=label, sample=sample)
        if label != "stock":
            row.update(args.build)
            row["delegated_clone"] = "tachyon: delegating to Git" in row["stderr"]
        if trace.exists():
            row["trace2"] = trace_counts(trace)
        row["stderr"] = row["stderr"].replace(str(dest), "$DEST")
        validate(row, args.git, dest, options, expected)
        return row


def successful(data, name, label):
    return [r for r in data["runs"] if r["repo"] == name and r["label"] == label
            and "error" not in r]


def suite(args, data, path, name):
    baseline = successful(data, name, "stock")
    expected = baseline[0]["state"] if baseline else None

    def take(label, sample):
        row = capture(args, name, label, sample, expected)
        data["runs"].append(row)
        write_results(path, data)
        print("%s %s #%d %.3fs  %s" % (name, label, sample, row["seconds"],
                                       row.get("error", "verified")), flush=True)
        if "error" in row and row["stderr"]:
            print(row["stderr"], file=sys.stderr, flush=True)
        return row

    if args.phase in ("baseline", "all"):
        for i in range(len(baseline) + 1, args.runs + 1):
            row = take("stock", i)
            if "error" in row:
                return False
            expected = row["state"]
    if not expected:
        print("No valid stock baseline for " + name, file=sys.stderr)
        return False
    if args.phase == "baseline":
        return True
    prior = successful(data, name, args.label)
    if any(r.get(k) != args.build.get(k) for r in prior
           for k in ("binary_sha256", "helper_sha256", "lanes")):
        raise SystemExit("Candidate or options changed. Supply a new --label")
    for i in range(len(prior) + 1, args.runs + 1):
        if "error" in take(args.label, i):
            return False
    return True


def report(data, names):
    labels = list(dict.fromkeys(r["label"] for r in data["runs"]))
    print("Repository         Variant                Runs    Median (s)    Stock / variant")
    for name in names:
        baseline = successful(data, name, "stock")
        if not baseline:
            print("%-18s no verified stock clone" % name)
            for row in data["runs"]:
                if row["repo"] == name and "error" in row:
                    print("  excluded %s #%s (%s)" % (row["label"], row["sample"], row["error"]))
            continue
        before = median(r["seconds"] for r in baseline)
        for label in labels:
            trials = successful(data, name, label)
            if trials:
                elapsed = median(r["seconds"] for r in trials)
                fallback = sum(r.get("delegated_clone", False) for r in trials)
                suffix = " (%d delegated to Git)" % fallback if fallback else ""
                print("%-18s %-22s %4d %13.3f %17.3fx%s" %
                      (name, label, len(trials), elapsed, before / elapsed, suffix))
        for r in data["runs"]:
            if r["repo"] == name and "error" in r:
                print("  excluded %s #%s (%s)" % (r["label"], r["sample"], r["error"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, required=True, help="dedicated results directory")
    parser.add_argument("--phase", choices=("all", "baseline", "candidate", "report"), default="all")
    parser.add_argument("--repo", action="append", choices=REPOS, help="repeat for multiple repositories")
    parser.add_argument("--git", default=shutil.which("git"), help="stock Git used for baselines and checks")
    parser.add_argument("--binary", help="path to the candidate executable")
    parser.add_argument("--label", default="tachyon", help="candidate identifier in results")
    parser.add_argument("--runs", type=int, default=1, help="number of cold clones per phase")
    parser.add_argument("--timeout", type=int, default=900, help="seconds per clone")
    args = parser.parse_args()
    if args.runs < 1 or args.timeout < 1:
        parser.error("runs and timeout must be positive")
    if not args.label or args.label == "stock":
        parser.error("choose a candidate label other than 'stock'")
    if args.phase in ("all", "candidate"):
        if not args.binary or not os.path.isfile(args.binary) or not os.access(args.binary, os.X_OK):
            parser.error("provide an executable --binary")
        args.binary = os.path.abspath(args.binary)
        args.build = build_info(args.binary)
    if args.git:
        args.git = shutil.which(args.git)
    if not args.git and args.phase != "report":
        parser.error("stock git is required")
    args.workdir = args.workdir.resolve()
    args.workdir.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = args.workdir / "results.json"
    names = args.repo or list(REPOS)
    if args.phase != "report":
        # Serialize writes to prevent lost observations on simultaneous runs.
        lock = (args.workdir / ".bench.lock").open("a")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("another benchmark is already using this workdir")
        if not args.repo:
            with tempfile.TemporaryDirectory(dir=args.workdir) as tmp:
                (Path(tmp) / "probe").touch()
                if (Path(tmp) / "PROBE").exists():
                    print("Skipping full Linux worktree on case-insensitive volume (use --repo linux to override)")
                    names.remove("linux")
    if path.exists():
        data = json.loads(path.read_text())
    elif args.phase in ("report", "candidate"):
        parser.error("no results.json, run --phase baseline first")
    else:
        data = {"machine": machine(args.git), "runs": []}
    if args.phase == "report":
        report(data, names)
        return 0
    current = machine(args.git)
    if any(data["machine"][k] != current[k] for k in ("system", "release", "arch", "git")):
        parser.error("host or Git version differs from baseline, use a fresh --workdir")
    successes = [suite(args, data, path, name) for name in names]
    report(data, names)
    return 0 if all(successes) else 1


if __name__ == "__main__":
    sys.exit(main())
