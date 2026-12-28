#!/usr/bin/env python3
"""Run Git 2.54's unmodified t/interop on ARM64 Linux, entirely offline.

Build the image in tests/upstream/Dockerfile and provide a local checkout
of git/git with the four historical tags, e.g.

    python3 tests/upstream/interop.py /path/to/git --output benchmarks/interop-results.json

Only the source archives and this script enter Docker.
The source checkout is never mounted. No historical binaries leave Docker.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile

TREES = {
    "v1.0.0": "08ffe5b40e062d596deee47f3869278f4661a858",
    "v1.6.6.3": "765c8424399d79902351f3fefc68b4dcfc57b53b",
    "v2.0.0": "55aeb4d32091e0e6062759958c30d316f77a570e",
    "v2.11.1": "aeef90b5ddf7cb6c0aaabeafc946e4fd9e53816f",
}
IMAGE = "tachyongit-upstream:v254-arm64"
SUITE = Path("/upstream/t/interop")
STOCK = "/opt/git/bin/git"
CANDIDATE = "/client/build/git"
FLAGS = ["NO_CURL=1", "NO_OPENSSL=1", "NO_EXPAT=1", "NO_TCLTK=1",
         "NO_GETTEXT=1", "NO_PERL=1", "NO_PYTHON=1", "CFLAGS=-O0 -fcommon"]


def output(*args, **kwargs):
    return subprocess.check_output(args, text=True, **kwargs).strip()


def export_versions(repo, tmp):
    git = ["git", "--no-optional-locks", "-C", str(repo)]
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="")
    for tag, tree in TREES.items():
        if output(*git, "rev-parse", "--verify", f"refs/tags/{tag}^{{tree}}", env=env) != tree:
            raise RuntimeError(f"unexpected Git tree for {tag}")
        path = tmp / f"{tag}.tar"
        with path.open("wb") as f:
            subprocess.run([*git, "archive", "--format=tar", tree], stdout=f, check=True, env=env)
        path.chmod(0o644)


def prepare(jobs):
    if platform.machine() != "aarch64" or os.getuid() == 0:
        raise RuntimeError("expected an unprivileged ARM64 Linux container")
    os.chdir("/upstream")
    if Path(".git").exists() or output(STOCK, "--version") != "git version 2.54.0":
        raise RuntimeError("expected the upstream v2.54.0 Dockerfile image")
    subprocess.run([STOCK, "init", "-q"], check=True)
    for tag, tree in TREES.items():
        print(f"Building {tag}", file=sys.stderr, flush=True)
        target = SUITE / "build" / tree
        target.mkdir(parents=True)
        subprocess.run(["tar", "-xf", f"/inputs/{tag}.tar", "-C", target], check=True)
        # interop-lib.sh uses rev-parse <tag>^{tree} as its build cache key.
        # Recreate each complete tree from the archive and verify its ID before
        # compiling. The temporary index and Git repository stay in Docker.
        git = [STOCK, "-C", target, "--git-dir=/upstream/.git", f"--work-tree={target}"]
        env = dict(os.environ, GIT_INDEX_FILE=f"/tmp/{tag}.index")
        subprocess.run([*git, "add", "-f", "."], env=env, check=True)
        if output(*git, "write-tree", env=env) != tree:
            raise RuntimeError(f"archive did not reproduce the source tree for {tag}")
        subprocess.run([STOCK, "update-ref", f"refs/tags/{tag}", tree], check=True)
        build = subprocess.run(["make", f"-j{jobs}", *FLAGS], cwd=target, timeout=600,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if build.returncode:
            print(build.stdout[-5000:], file=sys.stderr)
            raise RuntimeError(f"failed to compile {tag}")
        (target / ".built").touch()


def run_suite(binary):
    # For VERSION_A=., git.a invokes <toplevel>/git with the build tree's
    # dashed helpers. Replace only this one directory entry, never a hardlink's
    # contents. i0000 intentionally tests two historic binaries instead.
    root_git = Path("/upstream/git")
    root_git.unlink()
    root_git.symlink_to(binary)
    env = dict(os.environ, TACHYON_GIT=STOCK, GIT_TEST_GIT_DAEMON="true",
               PATH="/opt/git/bin:" + os.environ["PATH"])
    if not root_git.samefile(binary) or output(root_git, "--version", env=env) != "git version 2.54.0":
        raise RuntimeError(f"wrong Git executable for {binary}")
    scripts = []
    for path in sorted(SUITE.glob("i[0-9][0-9][0-9][0-9]-*.sh")):
        print(f"{binary} {path.name}", file=sys.stderr, flush=True)
        proc = subprocess.run(["sh", path.name], cwd=SUITE, env=env, timeout=180,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        lines = proc.stdout.splitlines()
        cases = [s for s in lines if re.match(r"^(?:not )?ok [0-9]+\b", s)]
        plan = re.findall(r"^1\.\.(\d+)\b", proc.stdout, re.M)
        if proc.returncode or not plan or len(cases) != int(plan[-1]):
            print(proc.stdout, file=sys.stderr)
        if len(plan) != 1 or len(cases) != int(plan[0]):
            raise RuntimeError(f"incomplete TAP from {path.name}")
        scripts.append({"script": path.name, "exit_code": proc.returncode, "tap": cases})
    cases = [line for s in scripts for line in s["tap"]]
    failed = sum(line.startswith("not ok") for line in cases)
    skipped = sum("# skip" in line.lower() for line in cases)
    return {"binary": binary, "scripts": scripts, "passed": len(cases)-failed-skipped,
            "failed": failed, "skipped": skipped}


def in_container(jobs):
    prepare(jobs)
    results = {"upstream": "git v2.54.0 t/interop", "system": "Linux ARM64",
               "network": "Docker --network none (local loopback only)",
               "historical_trees": TREES, "historical_make_flags": FLAGS,
               "candidate_sha256": hashlib.sha256(Path(CANDIDATE).read_bytes()).hexdigest(),
               "scope": "i0000 uses only historical versions. i5500 and i5700 use the "
                        "selected executable for the current version. TachyonGit can delegate to stock Git.",
               "stock": run_suite(STOCK), "candidate": run_suite(CANDIDATE)}
    print(json.dumps(results))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path, help="local git/git checkout with historical tags")
    parser.add_argument("--image", default=IMAGE)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    with tempfile.TemporaryDirectory(prefix="git-interop-") as tmp:
        inputs = Path(tmp).resolve()
        inputs.chmod(0o755)
        export_versions(args.repo, inputs)
        shutil.copyfile(__file__, inputs / "interop.py")
        (inputs / "interop.py").chmod(0o644)
        report = output("docker", "run", "--rm", "--pull=never", "--network", "none",
                        "--platform", "linux/arm64", "--mount", f"type=bind,src={inputs},dst=/inputs,readonly",
                        args.image, "python3", "/inputs/interop.py", "--inside", str(args.jobs))
    result = json.loads(report)
    text = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(text)
    print(text, end="")
    for run in (result["stock"], result["candidate"]):
        if len(run["scripts"]) != 3 or run["passed"] != 12 or run["failed"] or run["skipped"] or any(
                s["exit_code"] for s in run["scripts"]):
            return 1
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--inside"]:
        in_container(int(sys.argv[2]))
    else:
        sys.exit(main())
