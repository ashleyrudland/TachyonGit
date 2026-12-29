"""Experimental depth-one checkout for the anonymous, pinned Actions benchmark."""
from binascii import unhexlify
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from itertools import chain
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
from time import monotonic, sleep

GIT = "/usr/bin/git"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def installed(packs, transfer):
    # The native indexer installs .idx first. Git's fallback can publish the
    # other way round. Neither half alone means objects are ready to read.
    seen = set()
    while True:
        finished = transfer.done()
        if finished:
            transfer.result()  # reject a failed transfer before the final scan
        for index in packs.glob("pack-*.idx"):
            if index not in seen and index.with_suffix(".pack").is_file():
                seen.add(index)
                yield index
        if finished:
            return
        sleep(0.01)


def object_names(index):
    # Standard v2 SHA-1 pack index. Use only the fanout count and sorted OIDs
    # for scheduling. Git still checks all reachable objects before publication.
    data = index.read_bytes()
    count = int.from_bytes(data[1028:1032], "big")
    require(data[:8] == b"\xfftOc\0\0\0\2" and len(data) >= 1032 + count * 28 + 40,
            "invalid pack index")
    for offset in range(1032, 1032 + count * 20, 20):
        yield data[offset:offset + 20]


def materialize(git, command, env, db, sha, transfer):
    indexes = installed(db / "objects/pack", transfer)
    first = next(indexes, None)
    require(first and git("cat-file", "-t", sha) == b"commit\n", "missing pinned commit")
    git("read-tree", sha)
    paths, attributes, ready = defaultdict(list), set(), []
    for entry in git("ls-files", "--stage", "-z").split(b"\0"):
        if not entry:
            continue
        header, path = entry.split(b"\t", 1)
        mode, name, stage = header.split()
        require(stage == b"0", "unmerged tree entry")
        if mode == b"160000":
            ready.append(path)  # a gitlink is a directory, not a wanted blob
            continue
        oid = unhexlify(name)
        paths[oid].append(path)
        if path.rsplit(b"/", 1)[-1] == b".gitattributes":
            attributes.add(oid)
    planned = monotonic()

    # Git caches missing attributes for the lifetime of checkout-index. Hold
    # back *all* paths until even nested rules are readable from the index.
    # The single writer streams paths immediately. Parallel checkout defers
    # ordinary files until EOF and multiple -u writers contend on index.lock.
    started = None
    with ExitStack() as stack:
        checkout = None
        for index in chain((first,), indexes):
            for oid in object_names(index):
                attributes.discard(oid)
                ready.extend(paths.pop(oid, ()))
            if attributes or not ready:
                continue
            if checkout is None:
                started = monotonic()
                checkout = stack.enter_context(subprocess.Popen(
                    [*command, "-c", "checkout.workers=1", "checkout-index", "-u", "-z", "--stdin"],
                    env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL))
            checkout.stdin.write(b"\0".join(ready) + b"\0")
            checkout.stdin.flush()
            ready.clear()
        require(not paths and not ready, "missing paths after pack transfer")
        if checkout:
            checkout.stdin.close()
            require(checkout.wait() == 0, "checkout-index failed")
    return planned, started, monotonic()


def stream(binary, url, sha, env):
    require(re.fullmatch(r"https://github\.com/[\w-]+/[\w-][\w.-]*", url, re.ASCII)
            and re.fullmatch("[a-f0-9]{40}", sha) and not os.path.lexists("trial"),
            "invalid streaming benchmark target")
    helper = binary.with_name("tachyon-io").absolute()
    env = dict(env, TACHYON_ACTION_SHA=sha, TACHYON_ACTION_STREAM="1", TACHYON_ACTION_FRONTIER="0",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
               GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="")
    with tempfile.TemporaryDirectory(dir=Path.cwd(), prefix=".stream-") as temp:
        root = Path(temp) / "snapshot"
        db = root / ".git"
        command = [GIT, "-C", root, "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false"]

        def git(*args):
            return subprocess.check_output([*command, *args], env=env)

        root.mkdir()
        git("init", "-q")
        git("remote", "add", "origin", url)
        start = monotonic()
        with ThreadPoolExecutor(max_workers=1) as pool, subprocess.Popen(
                [helper, "fetch-pin", GIT, root, url + ".git", sha], env=env, start_new_session=True,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE) as fetch:
            def collect():
                # Drain both pipes and record completion even while checkout
                # is blocking on filesystem I/O or the stdin pipe.
                records, log = fetch.communicate()
                require(fetch.returncode == 0 and records == f"{sha} pinned\n{sha} shallow\n".encode(),
                        "incomplete pinned fetch")
                return monotonic(), log

            transfer = pool.submit(collect)
            try:
                planned, writing, complete = materialize(git, command, env, db, sha, transfer)
                fetched, log = transfer.result()
            finally:
                if fetch.poll() is None:
                    try:
                        os.killpg(fetch.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass

        (db / "shallow").write_text(sha + "\n")
        git("update-ref", "--no-deref", "HEAD", sha)
        require(git("rev-list", "-1", "--parents", "HEAD") == (sha + "\n").encode()
                and git("rev-parse", "--is-shallow-repository") == b"true\n", "invalid shallow HEAD")
        git("rev-list", "--objects", "HEAD", "--quiet", "--missing=error")
        require(git("write-tree") == git("rev-parse", "HEAD^{tree}")
                and not git("status", "--porcelain=v1", "-z", "--untracked-files=all",
                            "--ignore-submodules=none"), "pinned checkout mismatch")
        with (db / "FETCH_HEAD").open("x") as dest:
            dest.write(f"{sha}\t\t'{sha}' of {url}\n")
        requests = [json.loads(line) for line in log.splitlines() if line.startswith(b'{"event":"tachyon_http"')]
        profile = {
            "fetch-and-index": fetched - start, "checkout": complete - fetched,
            "overlap": max(0, fetched - writing) if writing is not None else 0,
            "plan-ready": planned - start, "requests": len(requests),
            "bytes": sum(x["response_bytes"] for x in requests),
            "index_replays": log.count(b"replaying pack"), "retries": log.count(b"retrying interrupted pack"),
        }
        if requests:
            profile["longest_http"] = max(x["total_s"] for x in requests)
            profile["after_last_response"] = max(0, fetched - start - max(x["elapsed_s"] for x in requests))
        subprocess.run([helper, "publish", root, "trial"], env=env, check=True)
        profile["verify-and-publish"] = monotonic() - complete
        return profile
