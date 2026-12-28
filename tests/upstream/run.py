#!/usr/bin/env python3
"""Run every upstream Git shell and C unit test, keeping per-case TAP evidence."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time

ROOT = Path("/upstream")
TESTS = ROOT / "t"
STOCK = Path("/opt/git/bin/git")
CANDIDATE = Path("/client/build/git")
OUT = Path("/results")


def command(test, env, destination):
    name = test.name
    t0 = time.monotonic()
    argv = ["/bin/sh", "./" + name] if name.endswith(".sh") else [str(test)]
    with (destination / (name + ".tap")).open("wb") as log:
        proc = subprocess.Popen(argv, env=env, stdout=log, stderr=subprocess.STDOUT,
                                cwd=TESTS, start_new_session=True)
        try:
            rc = proc.wait(timeout=1800)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            rc = 124
    row = read_tap(destination / (name + ".tap"))
    row.update(suite=name, seconds=round(time.monotonic()-t0, 3), rc=rc)
    (destination / (name + ".json")).write_text(json.dumps(row, ensure_ascii=True))
    return row


def read_tap(path):
    output = path.read_text(errors="replace")
    cases = []
    skipped = None
    plan = None
    for line in output.splitlines():
        match = re.match(r"^1\.\.(\d+)\s*(?:#\s*(?:SKIP|skip)\s*(.*))?", line)
        if match:
            plan = int(match[1])
            if not plan:
                skipped = match[2] or "whole suite skipped"
        item = re.match(r"^(not ok|ok)\s+(\d+)\b(.*)", line)
        if item:
            status = "pass" if item[1] == "ok" else "fail"
            desc = item[3].strip()
            if re.search(r"#\s*skip\b", desc, re.I):
                status = "skip"
            elif re.search(r"#\s*TODO\b", desc, re.I):
                status = "known" if status == "fail" else "fixed"
            cases.append([int(item[2]), status, desc])
    row = dict(plan=plan, skipped_suite=skipped, cases=cases,
               complete=plan is not None and len(cases) == plan)
    row["counts"] = {key: sum(c[1] == key for c in cases) for key in ("pass","fail","skip","known","fixed")}
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("stock", "client"))
    parser.add_argument("--jobs", type=int, default=6)
    parser.add_argument("--only", nargs="+")
    parser.add_argument("--run", default="all")
    parser.add_argument("--prepare", action="store_true", help="set up and verify the test PATH only")
    parser.add_argument("--standard", action="store_true",
                        help="omit the opt-in expensive and 2 GiB prerequisites")
    a = parser.parse_args()
    binary = CANDIDATE if a.mode == "client" else STOCK
    target = OUT / a.run
    target.mkdir(exist_ok=True)
    installed = OUT / "bin"
    installed.mkdir(exist_ok=True)
    overlay = OUT / "exec"
    overlay.mkdir(exist_ok=True)
    # Include dashed helpers for nested Git subcommands and make every
    # ordinary git invocation in this directory point to the chosen binary.
    for folder in (Path("/opt/git/libexec/git-core"), STOCK.parent):
        for path in folder.iterdir():
            to = overlay / path.name
            if path.name != "git" and not to.is_symlink():
                to.symlink_to(path)
    if not (overlay / "git").is_symlink():
        (overlay / "git").symlink_to(binary)
    if not (installed / "git").is_symlink():
        (installed / "git").symlink_to(binary)
    assert (installed / "git").samefile(binary) and (overlay / "git").samefile(binary)
    env = dict(os.environ, PATH=f"{installed}:/opt/git/bin:" + os.environ["PATH"],
               GIT_TEST_INSTALLED=str(installed), GIT_TEST_EXEC_PATH=str(overlay),
               TACHYON_GIT=str(STOCK), LC_ALL="C", GIT_TEST_LONG="1",
               GIT_TEST_CLONE_2GB="true", GIT_TEST_SVNSERVE="true",
               GIT_TEST_GIT_DAEMON="true", GIT_TEST_HTTPD="true",
               GIT_TEST_EXT_CHAIN_LINT="0",
               TEST_OUTPUT_DIRECTORY=str(target))
    if a.standard:
        env.pop("GIT_TEST_LONG")
        env.pop("GIT_TEST_CLONE_2GB")
    probe = subprocess.run(["git", "--version"], env=dict(env, TACHYON_TRACE="1"),
                           text=True, capture_output=True, check=True)
    assert probe.stdout.strip() == "git version 2.54.0", probe
    assert ("delegating to Git" in probe.stderr) == (a.mode == "client"), probe
    minimal = subprocess.check_output([str(binary), "version"],
                                      env={"PATH": "/usr/bin:/bin"}, text=True)
    if minimal != probe.stdout or not Path("/usr/bin/git").samefile(STOCK):
        raise RuntimeError("Git version or path differs in a clean server environment")
    if a.prepare:
        return 0
    scripts = sorted(TESTS.glob("t[0-9][0-9][0-9][0-9]-*.sh"))
    units = [f for f in (TESTS / "unit-tests/bin").iterdir() if f.is_file() and os.access(f, os.X_OK)]
    assert len(scripts) == 1042 and units
    tests = units + scripts
    if a.only:
        tests = [f for f in tests if f.name in a.only]
        assert len(tests) == len(set(a.only))
    info = dict(mode=a.mode, git=probe.stdout.strip(), selected=str(binary.resolve()),
                candidate_digest=hashlib.sha256(binary.read_bytes()).hexdigest(),
                scripts=len(scripts), units=[f.name for f in units], scheduled=len(tests),
                jobs=a.jobs, overrides={k:v for k,v in env.items() if k.startswith("GIT_TEST_")})
    (target / "manifest.json").write_text(json.dumps(info, indent=2))
    print(json.dumps(info), flush=True)
    bad = []
    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=a.jobs) as pool:
        jobs = [pool.submit(command, t, env, target) for t in tests]
        for n, future in enumerate(as_completed(jobs), 1):
            r = future.result()
            if r["rc"] or r["counts"]["fail"] or not r["complete"]:
                bad.append(r["suite"])
                print("CHECK", r["suite"], r["rc"], r["counts"], "plan", r["plan"], flush=True)
            if n % 25 == 0 or n == len(tests):
                print(f"{a.mode} {n}/{len(tests)} complete at {time.monotonic()-t0:.1f}s, {len(bad)} to review", flush=True)
    return int(bool(bad))


if __name__ == "__main__":
    raise SystemExit(main())
