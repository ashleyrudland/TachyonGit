"""Compare separate curl invocations and sequential --next transfers per lane."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import tempfile
import time

from actions_trial import check
from replay_prepare import git, groups, layout


def verify(response, wants):
    """Check each sideband response independently after stopping the clock."""
    pack = response.with_suffix(".pack")
    with response.open("rb") as stream, pack.open("xb") as out:
        check(stream.read(13) == b"000dpackfile\n", "missing packfile")
        while True:
            prefix = stream.read(4)
            if prefix == b"0000":
                break
            length = int(prefix, 16)
            check(5 <= length <= 65520, "invalid packet")
            data = stream.read(length - 4)
            check(len(data) == length - 4 and data[0] in (1, 2), "unexpected sideband")
            if data[0] == 1:
                out.write(data[1:])
        check(not stream.read(1), "trailing data")
    git(pack.parent, "index-pack", "--threads=2", pack.name)
    index = pack.with_suffix(".idx")
    raw = index.read_bytes()
    count = int.from_bytes(raw[1028:1032], "big")
    check(raw[:8] == b"\xfftOc\0\0\0\2" and count == len(wants) and
          raw[1032:1032 + 20 * count] == bytes.fromhex(b"".join(wants).decode()), "unexpected pack objects")
    index.unlink()
    pack.unlink()


def profile(dest, repo, sha):
    check(repo in ("torvalds/linux", "llvm/llvm-project"), "unsupported connection experiment")
    _, blobs, _ = layout(dest, sha)
    batches = groups(blobs)
    check(len(batches) > 8 and len(batches) % 8 == 0, "need multiple full waves")
    url = f"https://github.com/{repo}.git/git-upload-pack"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        args = []
        for i, wants in enumerate(batches):
            body = b"0012command=fetch\n00010010no-progress\n000eofs-delta\n"
            body += b"".join(b"0032want " + oid + b"\n" for oid in wants) + b"0009done\n0000"
            (root / f"{i}.request").write_bytes(body)
            args.append(["--silent", "--fail", "--globoff", "--proto", "=https", "--max-time", "120",
                         "--user-agent", "TachyonGit/1", "-H", "Git-Protocol: version=2", "-H", "Expect:",
                         "-H", "Content-Type: application/x-git-upload-pack-request",
                         "-H", "Accept: application/x-git-upload-pack-result",
                         "--data-binary", f"@{i}.request", "--output", f"{i}.response",
                         "--write-out", "%{http_code} %{num_connects} %{content_type}\\n", "--url", url])

        def curl(options):
            rows = subprocess.check_output(["/usr/bin/curl", "-q", "--fail-early", *options], cwd=root,
                                           env={"PATH": "/usr/bin:/bin"}, timeout=480).splitlines()
            results = [row.split() for row in rows]
            check(all(len(r) == 3 and r[0] == b"200" and r[2] == b"application/x-git-upload-pack-result"
                      for r in results), "invalid HTTP result")
            return [int(r[1]) for r in results]

        def lane(i):
            options = args[i::8]
            if not reuse:
                return [n for request in options for n in curl(request)]
            command = []
            for request in options:
                if command:
                    command.append("--next")
                command.extend(request)
            return curl(command)

        trials = []
        # Reverse the order in the second pair, balancing both endpoints.
        for reuse in (False, True, True, False):
            start = time.monotonic()
            with ThreadPoolExecutor(max_workers=8) as pool:
                connections = [n for result in pool.map(lane, range(8)) for n in result]
            seconds = time.monotonic() - start
            check(len(connections) == len(args), "incomplete request schedule")
            size = 0
            for i, wants in enumerate(batches):
                path = root / f"{i}.response"
                size += path.stat().st_size
                verify(path, wants)
                path.unlink()
            trials.append(dict(reuse=reuse, requests=len(args), new_connections=sum(connections),
                               seconds=seconds, bytes=size, verified_packs=len(batches)))
        return trials
