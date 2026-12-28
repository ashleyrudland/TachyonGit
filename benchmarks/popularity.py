#!/usr/bin/env python3
"""Read aggregate public data for the fixed corpus. Requires gh and curl.

A refresh uses one GitHub GraphQL query, one daily-star history request per
project, one bulk npm download query and five package metadata queries.
No profiles, traffic credentials, repository contents or clones are requested.
"""
import argparse
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import time

HERE = Path(__file__).resolve().parent
PROJECTS = (
    "torvalds/linux", "chromium/chromium", "llvm/llvm-project", "rust-lang/rust",
    "nodejs/node", "oven-sh/bun", "microsoft/TypeScript", "nginx/nginx",
    "Homebrew/brew", "ruby/ruby", "git/git", "curl/curl", "golang/go",
    "microsoft/vscode", "facebook/react", "vuejs/core", "denoland/deno",
    "redis/redis", "python/cpython", "kubernetes/kubernetes",
)
PACKAGES = {"microsoft/TypeScript": "typescript", "facebook/react": "react",
            "vuejs/core": "vue", "oven-sh/bun": "bun", "denoland/deno": "deno"}
VERSION = "2026-03-10"
NPM = "https://api.npmjs.org/downloads/point/"
DOCS = {
    "repositories": "https://docs.github.com/en/graphql/reference/repos",
    "stars": "https://docs.github.com/en/rest/activity/starring",
    "traffic": "https://docs.github.com/en/rest/metrics/traffic#get-repository-clones",
    "npm": "https://github.com/npm/registry/blob/main/docs/download-counts.md",
}


def read(*cmd):
    proc = subprocess.run(cmd, capture_output=True, timeout=35)
    if proc.returncode:
        # Do not copy potentially private CLI diagnostics into published output.
        raise RuntimeError(f"{cmd[0]} request failed with code {proc.returncode}")
    return json.loads(proc.stdout)


def registry(url):
    return read("curl", "-q", "--fail", "--silent", "--max-time", "30", "--compressed", url)


def github(*args):
    return read("gh", "api", "--hostname", "github.com", *args)


def metadata():
    fields = []
    for i, slug in enumerate(PROJECTS):
        owner, name = slug.split("/")
        fields.append(f'r{i}:repository(owner:"{owner}",name:"{name}")'
                      '{nameWithOwner isPrivate diskUsage stargazerCount defaultBranchRef{name}}')
    response = github("graphql", "-f", "query=query {" + " ".join(fields) + "}")
    result = {}
    for i, slug in enumerate(PROJECTS):
        r = response["data"][f"r{i}"]
        if r["isPrivate"] or r["diskUsage"] is None or r["stargazerCount"] is None:
            raise ValueError("missing public fields for " + slug)
        result[slug] = {"repo": slug, "canonical": r["nameWithOwner"],
                        "default_branch": r["defaultBranchRef"]["name"],
                        "size_kib": r["diskUsage"], "stars": r["stargazerCount"]}
    return result


def npm_package(package, row, stats):
    url = f"https://registry.npmjs.org/-/v1/search?text={package}&size=8"
    match = next(p["package"] for p in registry(url)["objects"] if p["package"]["name"] == package)
    origin = match["links"]["repository"].removeprefix("git+").removesuffix(".git")
    expected = {"https://github.com/" + row[key] for key in ("repo", "canonical")}
    if origin not in expected or stats["package"] != package or not isinstance(stats["downloads"], int):
        raise ValueError("unexpected npm mapping for " + package)
    return {"package": package, "downloads": stats["downloads"],
            "registry_version": match["version"], "published": match["date"],
            "metadata_url": url, "repository_url": origin,
            "downloads_url": NPM + stats["start"] + ":" + stats["end"] + "/" + package}


def stars(slug, dates):
    endpoint = f"repos/{slug}/stargazers/history?per_page=3"
    weeks = github("-H", "X-GitHub-Api-Version: " + VERSION, endpoint)
    daily = {}
    for w in weeks:
        # GitHub's first bucket is Sunday. Use its named calendar dates; GitHub
        # explicitly does not guarantee that bucket boundaries align with UTC.
        sunday = datetime.fromtimestamp(w["week"], timezone.utc).date()
        if sunday.weekday() != 6 or len(w["days"]) != 7 or sum(w["days"]) != w["total"]:
            raise ValueError("unexpected GitHub calendar for " + slug)
        for i, value in enumerate(w["days"]):
            daily[(sunday + timedelta(days=i)).isoformat()] = value
    if not all(d in daily for d in dates):
        raise ValueError("incomplete seven-day window for " + slug)
    counts = {d: daily[d] for d in dates}
    return {"weekly_stars": sum(counts.values()), "stars_by_date": counts,
            "history_url": "https://api.github.com/" + endpoint}


def collect():
    start = datetime.now(timezone.utc).isoformat(timespec="seconds")
    stats = registry(NPM + "last-week/" + ",".join(PACKAGES.values()))
    windows = {(stats[p]["start"], stats[p]["end"]) for p in PACKAGES.values()}
    if len(windows) != 1:
        raise ValueError("npm returned inconsistent windows")
    first, last = windows.pop()
    dates = [(date.fromisoformat(first) + timedelta(days=i)).isoformat() for i in range(7)]
    if dates[-1] != last:
        raise ValueError("expected seven npm dates")
    rows = metadata()
    for slug, row in rows.items():
        row.update(stars(row["canonical"], dates))
        row["npm"] = npm_package(PACKAGES[slug], row, stats[PACKAGES[slug]]) if slug in PACKAGES else None
        print(f'{slug}  {row["weekly_stars"]:,} weekly stars', flush=True)
        time.sleep(0.12)
    return {"started_utc": start, "collected_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "start": first, "end": last, "github_api_version": VERSION, "documentation": DOCS,
            "method": "GitHub diskUsage, defaultBranchRef and stargazerCount at collection. Weekly stars "
                      "sum GitHub calendar buckets over npm's seven named dates. Calendar boundaries can "
                      "differ by source. npm downloads cover all versions of each named package. Null "
                      "means no direct npm package was selected. No metric here measures Git clone traffic.",
            "projects": list(rows.values())}


def report(data):
    lines = [
        "# Weekly activity across 20 GitHub projects", "",
        f'**{data["start"]} to {data["end"]}, inclusive** · Retrieved {data["collected_utc"][:10]} UTC',
        "",
        "GitHub publishes [daily star counts](https://docs.github.com/en/rest/activity/starring) for all "
        "20 projects. Weekly stars count stars created over the seven named days. They do not measure "
        "downloads, active developers or changes in total stars. [GitHub clone traffic]"
        "(https://docs.github.com/en/rest/metrics/traffic#get-repository-clones) requires write access.",
        "",
        "The table is sorted by weekly stars. The last column counts downloads of an associated npm "
        "package across all its versions. A dash means no package was selected.",
        "",
        "| Project | Default branch | GitHub size (KiB) | Total stars | Weekly stars | npm downloads |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    rows = sorted(data["projects"], key=lambda r: -r["weekly_stars"])
    for row in rows:
        package = row["npm"]
        downloads = f'[{package["downloads"]:,}]({package["downloads_url"]})' if package else "—"
        lines.append(f'| [{row["repo"]}](https://github.com/{row["canonical"]}) | `{row["default_branch"]}` '
                     f'| {row["size_kib"]:,} | {row["stars"]:,} | {row["weekly_stars"]:,} | {downloads} |')
    lines.extend([
        "",
        "GitHub’s [repository metadata](https://docs.github.com/en/graphql/reference/repos) reports "
        "storage on GitHub via `diskUsage`. Actual clone transfers and checkout sizes can differ. "
        "The requested name `facebook/react` resolves to `react/react`.",
        "",
        "## npm package coverage", "",
        "The [npm download API](https://github.com/npm/registry/blob/main/docs/download-counts.md) "
        "defines last week as its last seven available days. GitHub’s daily buckets can differ from UTC. "
        "The two sources cover the same named dates and may have slightly different cutoffs. "
        "Automation and repeat installations can contribute to downloads. Bun and Deno also have "
        "distribution channels outside npm.",
        "",
        "Each npm registry record links to the corresponding project. The version and publication "
        "date below describe the registry search result at collection time. Weekly counts include "
        "other versions too.", "",
        "| Package | Registry version | Published (UTC) | Weekly downloads |",
        "| --- | --- | --- | ---: |",
    ])
    for row in rows:
        p = row["npm"]
        if p:
            lines.append(f'| [{p["package"]}](https://www.npmjs.com/package/{p["package"]}) '
                         f'| {p["registry_version"]} | {p["published"][:10]} | {p["downloads"]:,} |')
    lines.extend(["", "Run `python3 benchmarks/popularity.py` with an authenticated GitHub CLI and curl "
                  "to refresh the [public data](popularity-results.json) and this report. "
                  "The collector requests aggregates and performs no Git clones.", ""])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=HERE / "popularity-results.json")
    parser.add_argument("--markdown", type=Path, default=HERE / "POPULARITY.md")
    parser.add_argument("--render-only", action="store_true", help="rebuild the report offline from --output")
    args = parser.parse_args()
    if args.render_only:
        data = json.loads(args.output.read_text())
    else:
        data = collect()
        args.output.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    args.markdown.write_text(report(data))


if __name__ == "__main__":
    main()
