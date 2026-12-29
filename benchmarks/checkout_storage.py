"""Offline diagnostic on the verified packed objects. Excluded from checkout timings."""
import json
import os
from pathlib import Path
import resource
import shutil
import subprocess
import tempfile
import time


def profile(dest, repo):
    if repo not in ("torvalds/linux", "llvm/llvm-project"):
        raise ValueError("storage profile requires Linux or LLVM")
    disk, ram = Path(os.environ["RUNNER_TEMP"]), Path("/dev/shm")
    env = dict(PATH="/usr/bin:/bin", GIT_DIR=str(dest.resolve() / ".git"),
               GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    git = ["/usr/bin/git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false"]

    def measure(name, *args):
        previous = resource.getrusage(resource.RUSAGE_CHILDREN)
        start = time.monotonic()
        subprocess.run([*git, *args], env=env, stdout=subprocess.DEVNULL, check=True)
        elapsed = time.monotonic() - start
        current = resource.getrusage(resource.RUSAGE_CHILDREN)
        print("storage", json.dumps(dict(repo=repo, task=name, wall=elapsed,
              user=current.ru_utime - previous.ru_utime, system=current.ru_stime - previous.ru_stime)))

    # Estimate the CPU cost of reading and expanding the existing packs once.
    # This is a different access order from checkout, not an additive phase.
    measure("unpack-to-null", "cat-file", "--batch-all-objects", "--unordered", "--batch")
    # Keep the object store fixed. Reverse the first destination between repos.
    sequence = [disk, ram] if repo == "torvalds/linux" else [ram, disk]
    for base in sequence + sequence[::-1]:
        if base == ram and shutil.disk_usage(base).free < 3 * 1024**3:
            print("Insufficient shared memory for a complete worktree")
            continue
        with tempfile.TemporaryDirectory(dir=base) as scratch:
            tree = Path(scratch) / "worktree"
            tree.mkdir()
            env.update(GIT_WORK_TREE=str(tree), GIT_INDEX_FILE=str(Path(scratch) / "index"))
            measure("tmpfs" if base == ram else "disk", "-c", "checkout.workers=4",
                    "read-tree", "--reset", "-u", "HEAD")
            subprocess.run([*git, "diff-index", "--quiet", "HEAD", "--"], env=env, check=True)
