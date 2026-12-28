#!/usr/bin/env python3
"""Run Git v2.54.0's offline clone tests with our binary on the test PATH."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

SUITES = (5600, 5601, 5602, 5603, 5604, 5605, 5606, 5607, 5609, 5610, 5611, 5612,
          5614, 5616, 5617, 5619, 5621)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Git v2.54.0 tree with test helpers built")
    parser.add_argument("binary", type=Path, help="candidate Git command")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    root = args.source.resolve(strict=True)
    for item in ["GIT-BUILD-OPTIONS", "templates/blt", "t/helper/test-tool", "t/helper/test-fake-ssh"]:
        if not (root / item).exists():
            parser.error(f"missing {item}, see the build commands in README.md")
    tests = [next((root / "t").glob(f"t{i}-*.sh")) for i in SUITES]
    results = []
    with tempfile.TemporaryDirectory(prefix="tachyon-upstream-") as tmp:
        command = Path(tmp) / "git"
        command.symlink_to(args.binary.resolve(strict=True))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "TACHYON_"))}
        env.update(GIT_TEST_INSTALLED=tmp, TEST_OUTPUT_DIRECTORY=tmp, LC_ALL="C")
        version = subprocess.check_output([command, "--version"], env=env, text=True).strip()
        for test in tests:
            run = subprocess.run(["sh", "./" + test.name, "--no-chain-lint"], cwd=root / "t",
                                 env=env, text=True, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, timeout=180)
            lines = run.stdout.splitlines()
            ok = [s for s in lines if re.match(r"^ok \d+ ", s)]
            skipped = [s for s in ok if "# skip" in s.lower()]
            known = [s for s in lines if s.startswith("not ok ") and "# TODO" in s]
            failures = [s for s in lines if s.startswith("not ok ") and s not in known]
            suite_skip = next((s.partition("# ")[2] for s in lines
                               if s.lower().startswith("1..0 # skip")), None)
            row = dict(suite=test.name, passed=len(ok) - len(skipped), skipped=len(skipped),
                       expected_failures=len(known), failed=len(failures), returncode=run.returncode)
            if suite_skip:
                row["suite_skip"] = suite_skip
            if known:
                row["known_breakages"] = known
            results.append(row)
            print(test.name, suite_skip or (f"{row['passed']} passed, {row['skipped']} skipped, "
                  f"{len(known)} expected failures, {row['failed']} failed"), flush=True)
            if run.returncode:
                print("\n".join(failures or lines[-8:]), flush=True)
    totals = {k: sum(row[k] for row in results)
              for k in ("passed", "skipped", "expected_failures", "failed")}
    totals["skipped_suites"] = sum("suite_skip" in row for row in results)
    print(totals)
    if args.output:
        args.output.write_text(json.dumps(dict(git=version, upstream="v2.54.0",
                                               suites=results, totals=totals), indent=2) + "\n")
    return int(any(row["returncode"] or row["failed"] or
                   not (row["passed"] or row.get("suite_skip")) for row in results))


if __name__ == "__main__":
    raise SystemExit(main())
