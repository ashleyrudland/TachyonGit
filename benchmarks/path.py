#!/usr/bin/env python3
"""Alternate fresh Linux partial clones and time reading the complete README.

Both clients receive the same clone arguments. --on-demand gives both clients
the path only at show time. Without it, Tachyon gets an explicit prefetch hint
and Git must serve the file it requested with lazy fetching disabled.
"""
import argparse
import json
import os
from pathlib import Path
import signal
from statistics import median
import subprocess
import tempfile
import time

from bench import build_info, digest, machine, utc, write_results

GIT = "/usr/bin/git"
URL = "https://github.com/torvalds/linux.git"
OPTIONS = ["clone", "--quiet", "--depth=1", "--no-checkout", "--filter=tree:0", URL]
SHOW = ["show", "HEAD:README"]


def invoke(command, env, timeout=90):
    process = subprocess.Popen(command, env=env, start_new_session=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        out, err = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.communicate()
        raise
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, command, out, err)
    return out, err


def verify(dest, output, env):
    def text(*args):
        return invoke([GIT, "-C", str(dest), *args], env)[0].decode().strip()

    state = {
        "readme_sha256": digest(output),
        "readme_bytes": len(output),
        "head": text("rev-parse", "HEAD"),
        "origin": text("config", "remote.origin.url"),
        "shallow": text("rev-parse", "--is-shallow-repository") == "true",
        "boundaries": sorted((dest / ".git/shallow").read_text().splitlines()),
        "promisor": text("config", "--bool", "remote.origin.promisor") == "true",
        "filter": text("config", "remote.origin.partialclonefilter"),
    }
    if (not output or state["origin"] != URL or not state["shallow"]
            or state["boundaries"] != [state["head"]] or not state["promisor"]
            or state["filter"] != "tree:0"):
        raise ValueError("unexpected content or partial clone metadata")
    if (dest / ".git/index").exists() or any(p.name != ".git" for p in dest.iterdir()):
        raise ValueError("--no-checkout created an index or worktree files")
    text("fsck", "--connectivity-only")
    return state


def measure(args, candidate, sample, expected):
    label = "tachyon" if candidate else "stock"
    hint = candidate and not args.on_demand
    row = {"label": label, "sample": sample, "started": utc(), "show_offline": hint}
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("TACHYON_") and k != "GIT_NO_LAZY_FETCH"}
    offline = dict(env, GIT_NO_LAZY_FETCH="1")
    clone_env = dict(env, TACHYON_TRACE="1") if candidate else env
    if hint:
        clone_env["TACHYON_PREFETCH"] = "README"
    with tempfile.TemporaryDirectory(prefix="tachyon-file-") as tmp:
        dest = Path(tmp) / "repo"
        clone = [args.binary if candidate else GIT, *OPTIONS, str(dest)]
        show = [args.binary if candidate and args.on_demand else GIT, "-C", str(dest), *SHOW]
        phase = "clone"
        try:
            start = time.perf_counter()
            _, clone_log = invoke(clone, clone_env)
            split = time.perf_counter()
            phase = "show"
            output, show_log = invoke(show, offline if hint else clone_env)
            finished = time.perf_counter()
            row.update(clone_seconds=split - start, show_seconds=finished - split,
                       first_file_seconds=finished - start,
                       clone_log=clone_log.decode(errors="replace")[-3000:].replace(tmp, "$TMP"),
                       show_log=show_log.decode(errors="replace")[-1000:].replace(tmp, "$TMP"))
            phase = "verification"
            if candidate and "tachyon: delegating to Git" in row["clone_log"]:
                raise ValueError("candidate delegated this clone to stock Git")
            if candidate and "prefetched file" not in (row["clone_log"] + row["show_log"]):
                raise ValueError("candidate did not project the file")
            if invoke([GIT, "-C", str(dest), *SHOW], offline)[0] != output:
                raise ValueError("offline Git read returned different data")
            row["state"] = verify(dest, output, offline)
            row["connectivity"] = "ok"
            packs = list((dest / ".git/objects/pack").glob("*.pack"))
            row.update(pack_bytes=sum(p.stat().st_size for p in packs), pack_count=len(packs))
            if expected and row["state"] != expected:
                raise ValueError("README or repository state differs from the first stock sample")
        except (subprocess.SubprocessError, ValueError, OSError) as exc:
            row["error"] = (phase + " failed: " + str(exc)).replace(tmp, "$TMP")
            if isinstance(exc, subprocess.CalledProcessError):
                row["stderr"] = exc.stderr.decode(errors="replace")[-1500:].replace(tmp, "$TMP")
    return row


def reference(path):
    expected = ["git", "clone", "--quiet", "--depth=1", "--no-checkout", URL, "$DEST"]
    for row in json.loads(path.read_text())["runs"]:
        if (row["label"] == "stock" and row["command"] == expected and "error" not in row
                and row.get("connectivity") == "ok" and row["state"]["worktree_empty"]):
            return {
                "note": "Separate single clone without a filter or a timed show. This transfers the "
                        "entire shallow snapshot. It is excluded from the same-argument comparison.",
                "head": row["state"]["head"],
                **{k: row[k] for k in ("started", "command", "seconds", "pack_bytes")},
            }
    raise ValueError("no verified unfiltered Linux --no-checkout reference")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=os.path.abspath)
    parser.add_argument("--output", type=Path, required=True, help="new JSON results file")
    parser.add_argument("--on-demand", action="store_true", help="no hint, run show with each client")
    parser.add_argument("--reference", type=Path, help="optional bench.py results.json")
    parser.add_argument("--runs", type=int, default=3, help="pairs of alternating trials")
    args = parser.parse_args()
    if not os.path.isfile(args.binary) or not os.access(args.binary, os.X_OK) or args.runs < 1:
        parser.error("an executable candidate and a positive run count are required")
    if args.output.exists():
        parser.error("choose a new output file")
    data = {
        "machine": machine(GIT), "candidate": build_info(args.binary),
        "clone_args": [*OPTIONS, "$DEST"], "show_command": [GIT, "-C", "$DEST", *SHOW],
        "method": "Each pair starts with stock Git. Every clone has a fresh destination. "
                  "Only Tachyon receives TACHYON_PREFETCH=README and TACHYON_TRACE=1. "
                  "Stock show can fetch on demand. Candidate show uses GIT_NO_LAZY_FETCH=1. "
                  "Time includes clone and complete README output. Offline verification and cleanup "
                  "are outside the timer. Pack bytes measure stored .pack files after show.",
        "runs": [],
    }
    if args.on_demand:
        data["show_command"] = ["$CLIENT", "-C", "$DEST", *SHOW]
        data["method"] = ("Each pair starts with stock Git and uses fresh destinations. The clone and show "
                          "arguments are identical. Neither clone receives advance knowledge of the file. "
                          "Tachyon has TACHYON_TRACE=1. Time includes both commands through the entire "
                          "README output, excluding offline re-read by stock Git, validation and cleanup. "
                          "Pack bytes count stored .pack files after show.")
    if args.reference:
        data["unfiltered_reference"] = reference(args.reference)
    for sample in range(1, args.runs + 1):
        for candidate in (False, True):
            expected = data["runs"][0]["state"] if data["runs"] else None
            row = measure(args, candidate, sample, expected)
            data["runs"].append(row)
            write_results(args.output, data)
            if "error" in row:
                raise SystemExit(row["error"] + "\n" + row.get("stderr", ""))
            print("%s #%d clone %.3fs + show %.3fs = %.3fs, %d pack bytes, verified" %
                  (row["label"], sample, row["clone_seconds"], row["show_seconds"],
                   row["first_file_seconds"], row["pack_bytes"]), flush=True)
    data["medians"] = {
        label: {k: median(r[k] for r in data["runs"] if r["label"] == label)
                for k in ("clone_seconds", "show_seconds", "first_file_seconds", "pack_bytes")}
        for label in ("stock", "tachyon")
    }
    data["first_file_speedup"] = (data["medians"]["stock"]["first_file_seconds"]
                                  / data["medians"]["tachyon"]["first_file_seconds"])
    write_results(args.output, data)
    print("Median time-to-file speedup %.3fx" % data["first_file_speedup"])


if __name__ == "__main__":
    main()
