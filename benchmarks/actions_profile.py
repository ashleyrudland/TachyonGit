#!/usr/bin/env python3
"""Split timed checkouts into fetch, working tree checkout and remaining time.

gh run view "$RUN_ID" --log | python3 -B benchmarks/actions_profile.py \
    --results benchmarks/actions-results.json --output build/profile.json

A saved text log or GitHub workflow logs ZIP is also accepted. Group timestamps
come from the runner log. The total comes from the benchmark's monotonic timer,
so it excludes verification. Fetch includes any client download and indexing.
"""
import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import re
import sys
import zipfile

from actions_report import public_repo, require, valid_time

CLIENTS = ("stock", "tgit")
PHASES = {"##[group]Fetching the repository": "fetch", "##[group]Checking out the ref": "checkout"}
STAMP = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?Z\s+(.*)")
START = re.compile(r"##\[group\]Run python3 benchmarks/actions_trial\.py start (stock|tgit)")
TOTAL = re.compile(r"(stock|tgit) checkout took (\d+\.\d+) seconds")


def logs(path):
    if not path:
        yield from sys.stdin.buffer
    elif zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            # Each top-level job log also appears as nested per-step files.
            for item in archive.infolist():
                if "/" not in item.filename and item.filename.endswith(".txt"):
                    with archive.open(item) as job:
                        yield from job
    else:
        with path.open("rb") as stream:
            yield from stream


def trials(lines):
    client = None
    for raw in lines:
        # gh prefixes each line with job and step names. Read the matrix
        # identifiers from the start step instead of parsing display names.
        line = STAMP.search(raw.decode("utf-8", "replace"))
        if not line:
            continue
        msg = line[3].strip()
        start = START.fullmatch(msg)
        if start:
            require(client is None, "incomplete checkout trial")
            client = start[1]
            fields, times = {}, {}
            phase = None
            continue
        if not client:
            continue
        if msg.startswith("TRIAL_"):
            key, _, value = msg.partition(": ")
            if key in ("TRIAL_REPO", "TRIAL_SAMPLE", "TRIAL_FIRST"):
                require(fields.setdefault(key, value) == value, "matrix identity changed")
        name = PHASES.get(msg)
        if name:
            require(not phase and name not in times, "overlapping or duplicate checkout phase")
            phase = name
            began = timestamp(line)
        elif phase and msg == "##[endgroup]":
            elapsed = (timestamp(line) - began).total_seconds()
            require(elapsed >= 0, "invalid log timestamps")
            times[phase] = elapsed
            phase = None
        end = TOTAL.fullmatch(msg)
        if end:
            require(end[1] == client and len(times) == 2 and not phase, "missing checkout phases")
            repo, sample = fields.get("TRIAL_REPO", ""), fields.get("TRIAL_SAMPLE", "")
            require(public_repo(repo) and re.fullmatch(r"[1-9]\d{0,3}", sample), "invalid matrix identity")
            yield (repo, int(sample)), fields.get("TRIAL_FIRST"), client, times, float(end[2])
            client = None
    require(client is None, "unfinished trial log")


def timestamp(match):
    # Actions emits seven fractional digits. Python 3.9 accepts six.
    return datetime.fromisoformat(match[1] + "." + ((match[2] or "") + "000000")[:6])


def profile(lines, results=None):
    expected = {}
    if results is not None:
        expected = {(r["repo"], r["sample"]): r for r in results["measurements"]}
        require(len(expected) == len(results["measurements"]), "duplicate benchmark pairs")
    pairs = {}
    for key, first, client, times, total in trials(lines):
        pair = pairs.setdefault(key, {"repo": key[0], "sample": key[1], "order": []})
        require(first in CLIENTS and client not in pair, "invalid or duplicate checkout")
        pair["order"].append(client)
        require(pair["order"][0] == first, "unexpected checkout order")
        if results is not None:
            require(key in expected, "trial missing from benchmark report")
            row = expected[key]
            precise = row[client + "_seconds"]
            require(valid_time(precise) and abs(precise - total) <= 0.000501
                    and row["order"][0] == first, "timing or order differs from benchmark report")
            total = precise
        other = total - times["fetch"] - times["checkout"]
        require(valid_time(total) and other >= 0, "phases exceed checkout duration")
        pair[client] = dict(times, other=round(other, 9), total=total)
    require(pairs and all(len(p["order"]) == 2 for p in pairs.values()), "expected complete pairs")
    require(results is None or pairs.keys() == expected.keys(), "trial and report coverage differ")
    totals = {c: {k: round(math.fsum(p[c][k] for p in pairs.values()), 9)
                  for k in ("fetch", "checkout", "other", "total")} for c in CLIENTS}
    return {"unit": "seconds", "totals": totals, "pairs": [pairs[key] for key in sorted(pairs)]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", nargs="?", type=Path, help="text log or ZIP, default stdin")
    parser.add_argument("--results", type=Path, help="verify order, durations and coverage against actions_report JSON")
    parser.add_argument("--output", type=Path, help="profile JSON, default stdout")
    args = parser.parse_args()
    try:
        data = profile(logs(args.log), json.loads(args.results.read_bytes()) if args.results else None)
    except (KeyError, ValueError, zipfile.BadZipFile) as exc:
        parser.error(str(exc))
    output = json.dumps(data, indent=2, allow_nan=False)
    if args.output:
        args.output.write_text(output + "\n")
    else:
        print(output)


if __name__ == "__main__":
    main()
