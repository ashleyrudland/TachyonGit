#!/usr/bin/env python3
"""Collect the 20 GitHub trials, verify pairings and write the public reports.

Run with --collect DIR while the harness uses DIR/volume for trials. Without
--collect, rebuild entirely offline from the published, sanitized data.
"""
import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
from statistics import median

from bench import write_results
from large import CHALLENGE, REPOS

HERE = Path(__file__).resolve().parent
TARGET = HERE / "large-results.json"
PREVIOUS = {"git/git", "golang/go", "curl/curl"}
MATCH = ["head", "tree", "origin", "branch", "origin_head", "upstream", "tracked", "index_sha256"]


def load(path, default=None):
    if not path.exists() and default is not None:
        return default
    return json.loads(path.read_text())


def check(value, detail):
    if not value:
        raise ValueError(detail)


def seconds(t):
    if t is None:
        return "—"
    if t < 60:
        return f"{t:.2f} s"
    h, rem = divmod(round(t), 3600)
    m, s = divmod(rem, 60)
    return f"{h}h {m:02d}m {s:02d}s" if h else f"{m}m {s:02d}s"


def timing(path):
    # Trace2 can contain identifying details. Only extract command, clock
    # and root exit time. Never publish local paths or child arguments.
    start = end = repo = sid = None
    try:
        with path.open() as f:
            for line in f:
                try:
                    evt = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not sid and evt.get("event") == "start":
                    args = evt["argv"]
                    if len(args) != 4 or args[1] != "clone":
                        break
                    repo = next((r for r in REPOS if args[2] == f"https://github.com/{r}.git"), None)
                    sid, start = evt["sid"], evt["time"]
                elif sid and evt.get("sid") == sid and evt["event"] == "exit":
                    if evt.get("code") == 0:
                        end = evt["t_abs"]
                    break
    except FileNotFoundError:
        pass
    if repo and start:
        elapsed = datetime.now(timezone.utc) - datetime.fromisoformat(start.replace("Z", "+00:00"))
        return dict(repo=repo, started=start, elapsed=elapsed.total_seconds() if end is None else None,
                    checking_seconds=end)


def collect(root):
    data = dict(suite="large-v1", as_of=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                stock=[], snapshots=[], workers=[], activity=[], settings={}, failures=[],
                stock_exceptions={})
    stopped = load(root / "before-stop.json", {})
    if stopped:
        observations = {r["repo"]: r for r in stopped["activity"]}
        for repo in ("torvalds/linux", "chromium/chromium"):
            recorded = observations[repo]
            check(recorded["elapsed"] > 0 and recorded["checking_seconds"] is None,
                  "missing stopped clone observation")
            data["stock_exceptions"][repo] = dict(
                kind="stopped", started=recorded["started"], observed_at=stopped["as_of"],
                lower_bound_seconds=recorded["elapsed"])
        ruby = load(root / "ruby-clock.json")
        check(ruby["repo"] == "ruby/ruby" and ruby["verified"] is False and ruby["seconds"] > 0
              and re.fullmatch("[0-9a-f]{40}", ruby["head"]), "invalid interrupted Ruby trial")
        data["stock_exceptions"][ruby["repo"]] = dict(
            kind="fsck_interrupted", started=observations[ruby["repo"]]["started"],
            head=ruby["head"], seconds=ruby["seconds"], verified=False)
    for group in ("popular", "giants", "chrome", "ready", "worker"):
        folder = root / "volume" / group
        file = root / "worker.json" if group == "worker" else folder / "results.json"
        source = load(file, {})
        if source:
            data["settings"][group] = {k: v for k, v in source.items() if k != "runs"}
        for row in source.get("runs", []):
            repo = row["repo"]
            check(repo in REPOS, "unrecognized repository")
            if "error" in row:
                data["failures"].append(dict(repo=repo, group=group, seconds=row.get("seconds"),
                                             reason=row["error"].splitlines()[0][:200]))
            elif group == "worker":
                data["workers"].append(row)
            elif group == "ready":
                data["snapshots"].append(row)
            else:
                # Publish endpoints rather than many hours of quarter-second samples.
                data["stock"].append({k: v for k, v in row.items()
                                      if k not in ("pack_samples", "trace2", "stderr")})
        if not stopped and group in ("giants", "popular", "chrome"):
            for f in folder.glob("trial-*/trace.json"):
                sample = timing(f)
                if sample:
                    data["activity"].append(sample)
    for key in ("catalog-ready", "catalog-full"):
        catalog = load(root / "volume" / key / "results.json", {})
        if catalog:
            data[key] = {**catalog, "runs": [
                {k: v for k, v in row.items() if k not in ("pack_samples", "trace2", "stderr")}
                for row in catalog["runs"]]}
    serialized = json.dumps(data)
    check(not re.search(r'/Users/|/private/tmp/|/var/folders/|[Aa]uthorization:', serialized),
          "private path or credentials in benchmark data")
    return data


def rows(data):
    popularity = load(HERE / "popularity-results.json")
    data["popularity_window"] = f"{popularity['start']} to {popularity['end']}"
    projects = {r["canonical"]: r for r in popularity["projects"]}
    check(set(projects) == set(REPOS) and len(projects) == 20, "unexpected corpus")
    old_stock = [r for r in load(HERE / "full-results.json")["runs"] if r["label"] == "stock"]
    old_workers = load(HERE / "parallel-results.json")["runs"]
    output = []
    for repo in REPOS:
        meta = projects[repo]
        previous = repo in PREVIOUS
        base = next((r for r in (old_stock if previous else data["stock"]) if r["repo"] == repo), None)
        fast = next((r for r in data["snapshots"] if r["repo"] == repo and r["verified"]), None)
        worker = next((r for r in (old_workers if previous else data["workers"])
                       if r["repo"] == repo and r["verified"]), None)
        exception = data.get("stock_exceptions", {}).get(repo)
        cmd = ["git", "clone", f"https://github.com/{repo}.git", "repo"]
        for r in (base, fast):
            if r:
                st = r["state"]
                check(r["command"] == cmd and not r["returncode"] and not r.get("error")
                      and math.isfinite(r["seconds"]) and r["seconds"] > 0 and st["clean"]
                      and st["fsck_full"] == "ok" and not st["alternates"] and not st["promisor"]
                      and st["shallow"] == (r is fast) and st["origin"] == cmd[2], repo + " invalid trial")
        if worker:
            check(base and worker["state"] == worker["stock_state"] == base["state"]
                  and worker["commands"]["clone"] == cmd and worker["stock_seconds"] == base["seconds"]
                  and 0 < worker["clone_seconds"] <= worker["total_seconds"], repo + " worker mismatch")
        if previous:
            check(base and worker, repo + " missing prior result")
        full = base["seconds"] if base else None
        ready = worker["clone_seconds"] if previous else fast["seconds"] if fast else None
        ready_bytes = worker["ready_pack_bytes"] if previous else fast["pack_bytes"] if fast else None
        status = "Stock not run"
        if base:
            status = "Full clone verified"
        elif any(r["repo"] == repo and r["group"] not in ("worker", "ready")
                 for r in data["failures"]):
            status = "Full trial failed"
        # A stop time cannot stand in for process exit. Keep a successful exit
        # with an interrupted integrity check out of the verified series too.
        lower_bound = unverified = None
        if exception:
            check(not base and not worker, repo + " conflicts with verified result")
            if exception["kind"] == "stopped":
                lower_bound = exception["lower_bound_seconds"]
                check(math.isfinite(lower_bound) and lower_bound > 0, "bad lower bound")
                status = "STOPPED · lower bound"
            else:
                unverified = exception["seconds"]
                check(exception["kind"] == "fsck_interrupted" and exception["verified"] is False
                      and math.isfinite(unverified) and unverified > 0, "bad unverified timing")
                status = "Stock fsck interrupted"
        speedup = None
        if full and ready:
            matching = previous or all(fast["state"][k] == base["state"][k] for k in MATCH)
            if matching:
                speedup, status = full / ready, "Verified"
            else:
                status = "Different revisions"
        if not ready and any(r["repo"] == repo and r["group"] == "ready" for r in data["failures"]):
            status = "Snapshot failed"
        npm = meta.get("npm") or {}
        output.append(dict(repo=repo, weekly_stars=meta["weekly_stars"], npm_downloads=npm.get("downloads"),
                           files=(fast or base or {}).get("state", {}).get("tracked"),
                           stock_seconds=full, ready_seconds=ready, speedup=speedup,
                           stock_bytes=base["pack_bytes"] if base else None, ready_bytes=ready_bytes,
                           worker_ready=worker["clone_seconds"] if worker else None,
                           worker_total=worker["total_seconds"] if worker else None,
                           status=status, source="earlier" if previous else "new",
                           stock_lower_bound_seconds=lower_bound, unverified_stock_seconds=unverified))
    return sorted(output, key=lambda x: -x["weekly_stars"])


def markdown(data):
    projects = data["rows"]
    matched = [r for r in projects if r["speedup"] is not None]
    above = [r for r in matched if r["speedup"] >= 100]
    ready = sum(r["ready_seconds"] is not None for r in projects)
    preamble = (f"Editable files were verified for **{ready} of 20** projects. "
                f"**{len(matched)} of 20** projects have matched, verified timings.")
    if matched:
        best = max(matched, key=lambda r: r["speedup"])
        preamble += (f" The median ratio of stock full-clone time to files-ready time was "
                     f"**{median(r['speedup'] for r in matched):.2f}×**. The largest ratio was **{best['speedup']:.2f}×** "
                     f"for {best['repo']}. **{len(above)}** reached 100×.")
    lines = [
        "# How soon can you edit a fresh GitHub clone?", "",
        f"Apple M2 Pro · 32 GiB · macOS 27.0.1 · Apple Git 2.54.0 · Updated {data['as_of'][:19].replace('T',' ')} UTC", "",
        preamble, "",
        "[Interactive comparison](large.html) · [Weekly activity and package downloads](POPULARITY.md) · [Trial data](large-results.json)", "",
        "## Current files versus full history", "",
        "The stock column times a complete Git clone. The files column ends when the entire default checkout and index are usable. It defers earlier history. Both use `git clone URL repo` in fresh directories. Ratios compare those two different milestones. A dash means no verified measurement for that cell.", "",
        "| Project | Weekly stars | Tracked paths | Stock full clone | Files ready | Earlier access | Check |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for r in projects:
        name = r["repo"]
        files = f"{r['files']:,}" if r["files"] is not None else "—"
        ratio = f"{r['speedup']:.2f}×" if r["speedup"] else "—"
        note = r["status"] + (" · earlier series" if r["source"] == "earlier" else "")
        stock = seconds(r["stock_seconds"])
        if r["stock_lower_bound_seconds"] is not None:
            stock = f"≥ {math.floor(r['stock_lower_bound_seconds'] * 100) / 100:,.2f} s"
        elif r["unverified_stock_seconds"] is not None:
            stock = f"{r['unverified_stock_seconds']:.3f} s (unverified)"
        lines.append(f"| [{name}](https://github.com/{name}) | {r['weekly_stars']:,} | {files} | "
                     f"{stock} | {seconds(r['ready_seconds'])} | {ratio} | {note} |")
    if data.get("stock_exceptions"):
        lines.extend(["", "Linux and Chromium stopped before the stock clone finished. "
                      "Their last observed elapsed times are lower bounds. Ruby’s stock clone returned "
                      "successfully, but the independent `git fsck` was interrupted. None of these three "
                      "observations enters a ratio or the median. The other missing stock trials were not run."])
    lines.extend(["", "## Background completion", "",
                  "Git, Go and curl use the same background-worker trials shown above. The other projects use separate worker trials. The full time includes the initial checkout. A ratio below 1 means the worker took longer to finish than ordinary Git. No worker time was inferred from the other trials.", "",
                  "| Project | Stock full | Worker files ready | Worker full | Full speedup |",
                  "| --- | ---: | ---: | ---: | ---: |"])
    for r in projects:
        if r["worker_total"]:
            lines.append(f"| {r['repo']} | {seconds(r['stock_seconds'])} | {seconds(r['worker_ready'])} | "
                         f"{seconds(r['worker_total'])} | {r['stock_seconds']/r['worker_total']:.2f}× |")
    if "catalog-ready" in data:
        lines.extend(["", "## Separate Homebrew catalog experiment", "",
                      "The Homebrew package catalog has many historical formula revisions relative to its current tree. We chose it in advance as a separate 100× test. It does not affect the 20-project ranking. This build requests only HEAD during the initial snapshot, leaving tag discovery for the history fetch.", ""])
        pair = []
        for key in ("catalog-ready", "catalog-full"):
            runs = data.get(key, {}).get("runs", [])
            r = next((r for r in runs if r["repo"] == CHALLENGE and not r.get("error")), None)
            if r:
                st = r["state"]
                check(st["clean"] and st["fsck_full"] == "ok" and st["shallow"] == (key == "catalog-ready")
                      and not st["alternates"] and not st["promisor"] and not r["returncode"]
                      and r["command"] == ["git", "clone", f"https://github.com/{CHALLENGE}.git", "repo"],
                      "invalid catalog experiment")
                pair.append(r)
                label = "Files ready" if key == "catalog-ready" else "Stock full clone"
                lines.append(f"- {label} in {r['seconds']:.2f} seconds with {r['pack_bytes']/2**20:.1f} MiB of packs and {st['tracked']:,} tracked paths.")
            elif runs:
                lines.append(f"- Excluded {key} because validation failed.")
        if len(pair) == 2:
            if all(pair[0]["state"][k] == pair[1]["state"][k] for k in MATCH):
                lines.append(f"- Stock full time divided by files-ready time was **{pair[1]['seconds']/pair[0]['seconds']:.2f}×**. Both runs matched at `{pair[0]['state']['head'][:12]}`.")
            else:
                lines.append("- No ratio is reported because the revisions or checkout state differed.")
    lines.extend(["", "## How to read the timings", "",
                  f"- This is a selected set of 20 recognizable projects, ordered by public weekly stars for {data['popularity_window']}. GitHub restricts [clone traffic](https://docs.github.com/en/rest/metrics/traffic#get-repository-clones) to authorized accounts. The [five npm counts](POPULARITY.md) measure package downloads. Neither measure counts clones.",
                  "- The 17 new trials used a temporary case-sensitive APFS volume, so case-distinct filenames can coexist. The files-only trial used the eight-connection limit and delayed history on demand. Git, Go and curl use our [earlier trials](FULL.md) on standard APFS, where the prompt returned with a background worker already running.",
                  "- Each cell represents one live trial. Queues overlapped on the same Mac and shared bandwidth. Server load, network conditions, validation and local builds varied. These exploratory timings have no confidence intervals. A large ratio is a reason to repeat an isolated pair before making a general performance claim.",
                  "- Every result is a fresh clone without a local mirror or shared Git object store. Independent Git verification disables lazy fetching and network protocols. It checks a clean worktree, index, HEAD tree and full object integrity within the requested history. A shallow snapshot has one reachable commit. A full clone must have neither a shallow boundary nor promisor packs or alternates.",
                  "- Ratios require matching commit, tree, index digest, tracked count, origin, local branch and upstream. A moving default branch can invalidate a pair. Completed worker runs also match all reachable object IDs and refs. Validation and cleanup are outside clone timing. The worker total includes status and the first history command.",
                  "- Tracked paths include gitlinks. A plain clone does not recursively download submodules, third-party dependency trees or build products. Pack sizes in the data are on-disk bytes, not GitHub storage estimates or HTTP traffic.",
                  "", "[Reproduction instructions](../GUIDE.md#large-repository-comparison) · [Earlier full-clone timings and raw data](FULL.md)"])
    if data["failures"]:
        lines.extend(["", "## Excluded trials", ""])
        lines.extend(f"- {r['repo']} ({r['group']}) — {r['reason']}" for r in data["failures"])
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--collect", type=Path, help="directory with volume/ subfolders and worker.json")
    args = ap.parse_args()
    data = collect(args.collect) if args.collect else load(TARGET)
    previous_rows = data.get("rows")
    data["rows"] = rows(data)
    if args.collect or data["rows"] != previous_rows:
        write_results(TARGET, data)
        TARGET.chmod(0o644)
    (HERE / "LARGE.md").write_text(markdown(data))
    if (HERE / "large_html.py").exists():
        from large_html import render
        (HERE / "large.html").write_text(render(data))
    print(markdown(data).splitlines()[4])


if __name__ == "__main__":
    main()
