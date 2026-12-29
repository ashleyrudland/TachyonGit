"""Validate hosted pinned trials and retain only measurements and public revisions."""
import argparse
import json
import math
from pathlib import Path
from statistics import median

from actions_report import require, summarize
from actions_trial import SMOKE
from large import REPOS

METRICS = ("init", "fetch-and-index", "refs", "connectivity", "checkout", "publish",
           "requests", "bytes", "native_checkout", "index_replays", "retries",
           "tree_wants", "blobs", "after_last_response", "longest_http", "overlap",
           "plan-ready", "verify-and-publish", "fused", "conversions",
           "single_pack", "packet_indexes", "early_blobs", "connections")


def report(folder, run_id, samples, projects=REPOS):
    url = f"https://github.com/ashleyrudland/TachyonGit/actions/runs/{run_id}"
    result = summarize(folder, projects, samples, url)
    require(not result["exclusions"] and result["valid_pairs"] == len(projects) * samples,
            f"Incomplete run or rejected pair: {result['exclusions']}")
    trials = {(r["repo"], r["sample"]): r for r in result["measurements"]}
    for name in projects:
        rows = [trials[name, i + 1] for i in range(samples)]
        require(len({r["sha"] for r in rows}) == 1, "target changed between samples")
        for earlier, later in zip(rows, rows[1:]):
            require(earlier["order"] == later["order"][::-1], "unbalanced order")
    for path in folder.rglob("pair*.json"):
        if path.is_symlink() or not path.is_file():
            continue
        raw = json.loads(path.read_text())
        row = trials[raw["repo"], raw["sample"]]
        require(raw.get("verified") is True and row["mode"] == "native" and row["fsck_checks"] == 2
                and "refs" in raw["stock"] and "origin" in raw["stock"], "missing verified native pair")
        require(isinstance(raw.get("phases"), dict) and isinstance(raw.get("build"), dict)
                and {"checkout", "fetch-and-index"} <= raw["phases"].keys()
                and {"compile", "bootstrap"} <= raw["build"].keys(), "missing phase measurements")
        phase = {k: raw["phases"][k] for k in METRICS if k in raw["phases"]}
        build = {k: raw["build"][k] for k in ("compile", "bootstrap")}
        for key, value in {**build, **phase}.items():
            if key in ("native_checkout", "fused", "conversions", "single_pack"):
                require(type(value) is bool, "invalid checkout method")
            elif key in ("requests", "connections", "packet_indexes", "early_blobs"):
                require(type(value) is int and value >= 0, "invalid request or object count")
            else:
                require(type(value) in (int, float) and math.isfinite(value) and value >= 0,
                        "invalid phase measurement")
        require(phase["fetch-and-index"] + phase["checkout"] <= row["tgit_seconds"] + 0.001,
                "overlapping phases must be counted only once")
        require(phase.get("overlap", 0) <= phase["fetch-and-index"], "overlap exceeds fetch duration")
        if "single_pack" in phase:
            require({"requests", "connections", "packet_indexes", "early_blobs"} <= phase.keys(),
                    "incomplete packet measurement")
            require(phase["packet_indexes"] < phase["requests"] and
                    (phase["packet_indexes"] or not phase["early_blobs"]), "impossible packet count")
            if phase["single_pack"]:
                require(not phase["packet_indexes"] and phase["requests"] == 1 + phase.get("retries", 0),
                        "unexpected single-pack transfer")
        row.update(phases=phase, build=build)
    s = result["observed"]
    for key in ("fetch-and-index", "checkout", "bootstrap", "compile"):
        group = "build" if key in ("bootstrap", "compile") else "phases"
        s[key] = math.fsum(r[group][key] for r in trials.values())
    s["other"] = s["tgit_seconds"] - s["fetch-and-index"] - s["checkout"]
    s["including_build"] = s["tgit_seconds"] + s["compile"] + s["bootstrap"]
    s["median_with_build"] = median(r["stock_seconds"] / (r["tgit_seconds"] + sum(r["build"].values()))
                                    for r in trials.values())
    s["tenfold"] = sum(r["speedup"] >= 10 for r in trials.values())
    # These are bundled-client experiments. Avoid applying release pricing.
    result.pop("private_scenario")
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("pairs", type=Path)
    cli.add_argument("--run-id", type=int, required=True)
    cli.add_argument("--samples", type=int, choices=(1, 2, 3), default=2)
    scope = cli.add_mutually_exclusive_group()
    scope.add_argument("--smoke", action="store_true")
    scope.add_argument("--project", choices=REPOS)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    projects = [args.project] if args.project else SMOKE if args.smoke else REPOS
    data = report(args.pairs, args.run_id, args.samples, projects)
    args.output.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    print(json.dumps(data["observed"], indent=2))
