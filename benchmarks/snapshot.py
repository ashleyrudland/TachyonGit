#!/usr/bin/env python3
"""Isolate the effect of parallel file requests with identical depth-one clones."""
import argparse
import json
import os
from pathlib import Path
import re
import tempfile

from bench import build_info, machine, timed_clone, write_results
from full import pack_size
from worktree import GIT, require, snapshot


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--baseline", type=Path, required=True)
    ap.add_argument("--binary", type=os.path.abspath, default=os.path.abspath("build/git"))
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--runs", type=int, default=3)
    args = ap.parse_args()
    if args.runs < 1 or args.output.exists():
        ap.error("choose a positive number of trials and a new output path")
    baseline = json.loads(args.baseline.read_text())
    refs = {r["repo"]: r["state"] for r in baseline["runs"]
            if r.get("label") == "stock" and "error" not in r}
    require(baseline["suite"] == "full-v1" and refs, "expected verified full.py trials")
    data = dict(suite="depth-one-v1", machine=machine(GIT), candidate=build_info(args.binary),
                method="Matched depth-one clones. Rotate the three clients after each trial. "
                       "Stock Git checks the index, worktree, tip and object database offline.", runs=[])
    modes = ["stock", "single", "parallel"]
    for n in range(args.runs):
        for repo, state in refs.items():
            require(re.fullmatch(r"[a-zA-Z0-9_-]+/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", repo) and
                    state["origin"] == f"https://github.com/{repo}.git", "expected public GitHub origin")
            for mode in modes:
                with tempfile.TemporaryDirectory(prefix="tachyon-snapshot-") as temp:
                    root = Path(temp).resolve()
                    dest = root / "repo"
                    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "TACHYON_"))}
                    env.update(HOME=str(root), XDG_CONFIG_HOME=str(root), GIT_CONFIG_NOSYSTEM="1",
                               GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0", LC_ALL="C")
                    stock = mode == "stock"
                    if not stock:
                        env.update(TACHYON_GIT=GIT, TACHYON_TRACE="1",
                                   TACHYON_LANES="1" if mode == "single" else "4")
                    cmd = [GIT if stock else args.binary, "clone", "--depth=1", state["origin"], str(dest)]
                    require(build_info(args.binary) == data["candidate"], "candidate build changed before clone")
                    row = timed_clone(cmd, env, 900)
                    require(build_info(args.binary) == data["candidate"], "candidate build changed during clone")
                    row.update(repo=repo, mode=mode, sample=n+1, pack_bytes=pack_size(root),
                               stderr=row["stderr"].replace(str(root), "$TRIAL"))
                    require(not row.get("error") and (stock or "tachyon: clone complete" in row["stderr"]),
                            row["stderr"])
                    row["state"] = snapshot(dest, state, env, 900)
                    data["runs"].append(row)
                    write_results(args.output, data)
                    print(f"{repo} #{n+1} {mode}: {row['seconds']:.3f}s, verified", flush=True)
        modes = modes[1:] + modes[:1]


if __name__ == "__main__":
    main()
