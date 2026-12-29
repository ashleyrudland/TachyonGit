#!/usr/bin/env python3
"""Summarize paired, independently verified standard GitHub-hosted Linux trials.

Only aggregate validation failures and allowlisted measurements are published.
CLI logs, artifact paths and arbitrary diagnostics remain outside the reports.
"""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_CEILING
import json
import math
from pathlib import Path
import re
from statistics import median

RUNNER = "ubuntu-24.04"
OTHER_SECONDS = 120
RATE = Decimal("0.006")
PRICING = "https://docs.github.com/en/billing/reference/actions-runner-pricing"
BILLING = "https://docs.github.com/en/billing/concepts/product-billing/github-actions"
RUNNERS = "https://docs.github.com/en/actions/reference/runners/github-hosted-runners"
SLUG = r"[A-Za-z0-9][A-Za-z0-9_-]*/[A-Za-z0-9_.-]+"
HASH = r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})"


def public_repo(value):
    return (isinstance(value, str) and re.fullmatch(SLUG, value) and
            value.split("/")[1] not in (".", "..") and
            not re.search(r"(?i)(?:github_pat_|gh[pousr]_|sk-)[a-z0-9_-]{12,}", value))


def require(ok, message):
    if not ok:
        raise ValueError(message)


def valid_time(value):
    return type(value) in (float, int) and 0 < value < math.inf and math.isfinite(value)


def verify(raw):
    """Return only fields needed for comparison. Never pass through raw input."""
    require("error" not in raw and raw.get("verified", True) is True, "reported failure")
    require(raw.get("runner") == RUNNER, "unexpected runner")
    require(raw.get("order") in (["stock", "tgit"], ["tgit", "stock"]), "invalid execution order")
    sha = raw.get("sha")
    require(isinstance(sha, str) and re.fullmatch(HASH, sha), "invalid target SHA")
    stock, tgit = raw.get("stock"), raw.get("tgit")
    fsck = 0
    for r in (stock, tgit):
        require(isinstance(r, dict) and "error" not in r and r.get("returncode", 0) == 0,
                "missing or failed clone")
        require(valid_time(r.get("seconds")), "invalid duration")
        require(r.get("head") == sha, "HEAD differs from target")
        require(r.get("clean") is True and r.get("shallow") is True, "dirty or non-shallow checkout")
        require(type(r.get("files")) is int and r["files"] >= 0, "invalid file count")
        for key in ("tree", "index"):
            require(isinstance(r.get(key), str) and re.fullmatch(HASH, r[key]), "missing or invalid digest")
        if "fsck" in r:
            status = r["fsck"]
            require(status is True or (type(status) is int and status == 0)
                    or status in ("ok", "passed"), "fsck failed")
            fsck += 1
    require(all(stock[k] == tgit[k] for k in ("tree", "index", "files")), "content mismatch")
    if "refs" in stock or "refs" in tgit:
        require(isinstance(stock.get("refs"), str) and re.fullmatch(HASH, stock["refs"]) and
                stock["refs"] == tgit.get("refs"), "refs differ")
    if "origin" in stock or "origin" in tgit:
        require(stock.get("origin") == tgit.get("origin") == "https://github.com/" + raw["repo"],
                "unexpected remote")
    require(tgit.get("mode") in ("native", "fallback"), "unknown client mode")
    speedup = stock["seconds"] / tgit["seconds"]
    require(valid_time(speedup), "invalid duration")
    return dict(repo=raw["repo"], sample=raw["sample"], sha=sha, order=raw["order"],
                files=stock["files"], mode=tgit["mode"], fsck_checks=fsck,
                stock_seconds=stock["seconds"], tgit_seconds=tgit["seconds"],
                speedup=speedup)


def load_pairs(directory, expected=None, samples=None, skip=None):
    """Quarantine duplicate sample IDs instead of selecting a favorable timing."""
    indexed, issues = defaultdict(list), Counter()
    for path in sorted(directory.rglob("pair*.json")):
        if path.is_symlink() or not path.is_file() or path.resolve() == skip:
            continue
        try:
            raw = json.loads(path.read_bytes())
        except (ValueError, OSError, RecursionError):
            issues["unreadable artifact"] += 1
            continue
        if not isinstance(raw, dict) or not public_repo(raw.get("repo")):
            issues["invalid repository"] += 1
            continue
        if expected is not None and raw["repo"] not in expected:
            issues["outside expected project list"] += 1
            continue
        number = raw.get("sample")
        if type(number) is not int or number < 1 or (samples and number > samples):
            issues["invalid sample number"] += 1
            continue
        indexed[raw["repo"], number].append(raw)
    pairs = []
    for key, records in sorted(indexed.items()):
        if len(records) > 1:
            issues["duplicate sample ID"] += len(records)
            continue
        try:
            pairs.append(verify(records[0]))
        except (ValueError, OverflowError, ZeroDivisionError) as e:
            issues[str(e) if isinstance(e, ValueError) else "invalid duration"] += 1
    repos = sorted(expected if expected is not None else {k[0] for k in indexed})
    repeats = samples or max((k[1] for k in indexed), default=1)
    return pairs, repos, repeats, dict(sorted(issues.items()))


def bill(seconds):
    # Round the entire job once, never round the sum across different jobs.
    return int(((Decimal(str(seconds)) + OTHER_SECONDS) / 60).to_integral_value(rounding=ROUND_CEILING))


def costs(pairs):
    n = len(pairs)
    result = dict(other_seconds_per_job=OTHER_SECONDS, rate_usd_per_minute=float(RATE),
                  other_only_minutes=n * bill(0), public_runner_charge_usd=0,
                  rates_checked="2026-12-29", pricing=PRICING, billing=BILLING, runners=RUNNERS)
    for client in ("stock", "tgit"):
        times = [r[client + "_seconds"] for r in pairs]
        minutes = sum(bill(t) for t in times)
        incremental = minutes - result["other_only_minutes"]
        result[client] = dict(
            measured_seconds=math.fsum(times), modeled_job_seconds=math.fsum(times) + n * OTHER_SECONDS,
            job_minutes=minutes, incremental_minutes=incremental,
            job_usd=float(minutes * RATE), incremental_usd=float(incremental * RATE),
            incremental_usd_per_1000_jobs=float(incremental * RATE * 1000 / n))
    saved = result["stock"]["job_minutes"] - result["tgit"]["job_minutes"]
    result.update(minutes_saved=saved, usd_saved=float(saved * RATE),
                  usd_saved_per_1000_jobs=float(saved * RATE * 1000 / n))
    return result


def stats(pairs):
    a, b = ([r[client + "_seconds"] for r in pairs] for client in ("stock", "tgit"))
    ratios = [r["speedup"] for r in pairs]
    modes = Counter(r["mode"] for r in pairs)
    return dict(pairs=len(pairs), stock_seconds=math.fsum(a), tgit_seconds=math.fsum(b),
                seconds_saved=math.fsum(a) - math.fsum(b),
                stock_median=median(a), tgit_median=median(b), median_speedup=median(ratios),
                ratio_of_medians=median(a) / median(b),
                geometric_mean_speedup=math.exp(math.fsum(map(math.log, ratios)) / len(pairs)),
                aggregate_speedup=math.fsum(a) / math.fsum(b),
                faster=sum(x > 1 for x in ratios), slower=sum(x < 1 for x in ratios),
                tied=ratios.count(1), native=modes["native"], fallback=modes["fallback"],
                stock_first=sum(r["order"][0] == "stock" for r in pairs),
                fsck_checks=sum(r["fsck_checks"] for r in pairs))


def summarize(directory, expected=None, samples=None, run_url=None, skip=None):
    if run_url:
        match = re.fullmatch(r"https://github\.com/(" + SLUG + r")/actions/runs/[0-9]+(?:/attempts/[0-9]+)?/?", run_url)
        require(match and public_repo(match[1]), "expected a public GitHub Actions run link")
    pairs, repos, repeats, issues = load_pairs(directory, expected, samples, skip)
    groups = defaultdict(list)
    for r in pairs:
        groups[r["repo"]].append(r)
    report = {
        "runner": RUNNER, "run_url": run_url, "expected_repos": len(repos),
        "samples_per_project": repeats, "expected_pairs": len(repos) * repeats,
        "valid_pairs": len(pairs), "covered_repos": len(groups), "exclusions": issues,
        "projects": {repo: stats(groups[repo]) if repo in groups else None for repo in repos},
        "measurements": pairs,
        "observed": stats(pairs) if pairs else None,
        "private_scenario": costs(pairs) if pairs else None,
    }
    return report


def markdown(data):
    lines = ["# GitHub Actions checkout comparison", ""]
    if data["run_url"]:
        label = f"{data['release']} benchmark" if data.get("release") else "GitHub Actions run"
        lines.extend([f"[{label}]({data['run_url']})", ""])
    n = data["valid_pairs"]
    lines.extend([f"**{n} of {data['expected_pairs']} pairs verified** across "
                  f"{data['covered_repos']} of {data['expected_repos']} projects on `{RUNNER}` x64.", ""])
    s = data["observed"]
    if s:
        seconds = abs(s["seconds_saved"])
        direction = "less" if s["seconds_saved"] > 0 else "more"
        comparison = (f"TachyonGit took **{seconds:.2f} seconds {direction}** across these trials "
                      f"(**{seconds/s['stock_seconds']:.1%} {direction} time**, {s['aggregate_speedup']:.2f}× overall). "
                      if seconds else "Both actions took the same total time. ")
        lines.extend([
            "## Measured checkout time", "",
            "Each pair compares `actions/checkout` v7.0.1 with the local TachyonGit action on one fresh "
            "hosted runner. Both request the same pinned commit at depth 1, in a fresh directory, with "
            "credential persistence disabled. Full history transfer is outside this CI checkout benchmark.", "",
            "| Across verified pairs | Stock Git | TachyonGit |",
            "| --- | ---: | ---: |",
            f"| Sum of checkout times | {s['stock_seconds']:.3f} s | {s['tgit_seconds']:.3f} s |",
            f"| Median checkout | {s['stock_median']:.3f} s | {s['tgit_median']:.3f} s |", "",
            comparison + f"The median paired speedup was **{s['median_speedup']:.2f}×** "
            f"and the geometric mean was **{s['geometric_mean_speedup']:.2f}×**.", "",
            f"**{s['faster']} faster · {s['slower']} slower · {s['tied']} tied.** "
            f"TachyonGit used its native fetch in {s['native']} pairs and the Git fallback in {s['fallback']}. "
            f"Both modes count. Stock ran first in {s['stock_first']} pairs.", "",
            "The median and geometric mean give each pair equal weight. Longer checkouts contribute more "
            "to the ratio of sums. Both actions produced clean shallow checkouts at the requested "
            "commit, with identical tree IDs, index digests and file counts. "
            f"Successful integrity checks were recorded for {s['fsck_checks']} of {2*n} checkouts. "
            "Each timer spans adjacent steps around the checkout action, including runtime setup, any "
            "TachyonGit binary download and runner step transitions. Offline verification, directory removal "
            "and post-job hooks are excluded. "
            "Timing sums do not represent pipeline wall time. "
            "Network conditions and run order can affect these observations.", "",
            "## Results by repository", "",
            "Times are medians. The ratio column divides the stock median by the TachyonGit median. "
            "Values below 1 indicate a slowdown.", "",
            "| Repository | Pairs | Stock | TachyonGit | Ratio | Native / fallback | Slower pairs |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ])
        for repo, r in data["projects"].items():
            name = f"[`{repo}`](https://github.com/{repo})"
            if not r:
                lines.append(f"| {name} | 0 | — | — | — | — | — |")
            else:
                lines.append(f"| {name} | {r['pairs']} | {r['stock_median']:.3f} s | {r['tgit_median']:.3f} s "
                             f"| {r['ratio_of_medians']:.3f}× | {r['native']} / {r['fallback']} | {r['slower']} |")
        slower = [r for r in data["measurements"] if r["speedup"] < 1]
        if slower:
            lines.extend(["", "### Slower trials", ""])
            for r in slower:
                lines.append(f"- `{r['repo']}` sample {r['sample']} ({r['mode']}) took "
                             f"{r['tgit_seconds']-r['stock_seconds']:.3f} s longer ({r['speedup']:.3f}×).")
        lines.append("")
    else:
        lines.extend(["No comparable measurements were available. No speed or private cost estimate is reported.", ""])
    if n < data["expected_pairs"] or data["exclusions"]:
        lines.extend(["## Coverage limits", "",
                      f"{data['expected_pairs'] - n} expected pairs lack a valid result. "
                      "Missing or invalid pairs contribute no timings or savings.", ""])
        for issue, count in data["exclusions"].items():
            lines.append(f"- {issue.capitalize()} · {count} artifact(s)")
        if data["exclusions"]:
            lines.append("")

    lines.extend(["## Runner cost", "",
                  f"**Public runner charge and savings are both $0.** [Standard public runners]({RUNNERS}) "
                  "are free for public repositories. This covers runner compute only.", ""])
    model = data["private_scenario"]
    if model:
        a, b = model["stock"], model["tgit"]
        lines.extend([
            "### Private-runner scenario applied to the observed times", "",
            f"Assume one checkout per job, {OTHER_SECONDS} seconds of other work and no remaining "
            f"[included compute usage]({BILLING}). [GitHub pricing]({PRICING}) lists "
            f"${RATE} per standard Linux x64 minute and rounds each job up to a whole minute. "
            f"Rates checked {model['rates_checked']}.", "",
            f"Each column models {n} alternative jobs. Incremental minutes subtract the two minutes of other work "
            "from each rounded job. The model reuses public four-core timings on a hypothetical private two-core "
            "runner. Actual private timings and charges can differ.", "",
            "| Modeled amount | Stock Git | TachyonGit |", "| --- | ---: | ---: |",
            f"| Total job time | {a['modeled_job_seconds']:.3f} s | {b['modeled_job_seconds']:.3f} s |",
            f"| Whole job minutes | {a['job_minutes']:,} | {b['job_minutes']:,} |",
            f"| Minutes added by checkout | {a['incremental_minutes']:,} | {b['incremental_minutes']:,} |",
            f"| Total job cost | ${a['job_usd']:.3f} | ${b['job_usd']:.3f} |",
            f"| Cost added by checkout | ${a['incremental_usd']:.3f} | ${b['incremental_usd']:.3f} |",
            f"| Checkout cost per 1,000 jobs at this mix | ${a['incremental_usd_per_1000_jobs']:.2f} "
            f"| ${b['incremental_usd_per_1000_jobs']:.2f} |", "",
        ])
        m = model["minutes_saved"]
        if m:
            change = "lower" if m > 0 else "higher"
            lines.append(f"Modeled TachyonGit charges are **${abs(model['usd_saved']):.3f} {change}** "
                         f"({abs(m)} {'minute' if abs(m) == 1 else 'minutes'}), or **${abs(model['usd_saved_per_1000_jobs']):.2f} {change} "
                         "per 1,000 jobs** with the same mix of observations.")
        else:
            lines.append("Both alternatives use the same number of rounded minutes. Modeled savings are $0.")
    return "\n".join(lines).rstrip() + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", nargs="?", type=Path)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path, help="Markdown report, default stdout")
    parser.add_argument("--json", type=Path, help="sanitized summary JSON")
    parser.add_argument("--run-url")
    parser.add_argument("--release", help="release tag used for this benchmark, e.g. v0.2.0")
    parser.add_argument("--expected-repos", type=Path, help="one owner/name per line")
    parser.add_argument("--samples", type=int, help="expected trials per project")
    args = parser.parse_args()
    root = args.input or args.directory
    if not root or not root.is_dir() or (args.input and args.directory):
        parser.error("specify one artifact directory")
    if args.samples is not None and args.samples < 1:
        parser.error("sample count must be positive")
    if args.release is not None and not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?", args.release):
        parser.error("expected a version tag such as v0.2.0")
    expected = None
    if args.expected_repos:
        expected = [s.strip() for s in args.expected_repos.read_text().splitlines()
                    if s.strip() and not s.lstrip().startswith("#")]
        if not expected or not all(map(public_repo, expected)) or len(set(expected)) != len(expected):
            parser.error("expected a unique owner/name on each non-empty line")
    try:
        report = summarize(root, expected, args.samples, args.run_url, args.json.resolve() if args.json else None)
    except ValueError as e:
        parser.error(str(e))
    if args.release:
        report["release"] = args.release
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(markdown(report))
    else:
        print(markdown(report), end="")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
