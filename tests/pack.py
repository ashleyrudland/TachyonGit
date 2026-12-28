#!/usr/bin/env python3
"""Offline pack-v2 regression tests and optional process-level index benchmark.

    python3 tests/pack.py build/tachyon-io [path/to/file.pack] [--trials 3]

Each index goes to a new temporary directory. The input pack isn't changed.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
from statistics import median
import struct
import subprocess
import tempfile
import time
import zlib


def pack(data, count=1, version=2):
    body = b"PACK" + struct.pack(">II", version, count) + data
    return body + hashlib.sha1(body).digest()


def header(kind, size):
    current = (kind << 4) | (size & 15)
    size >>= 4
    encoded = bytearray()
    while size:
        encoded.append(current | 128)
        current = size & 127
        size >>= 7
    encoded.append(current)
    return bytes(encoded)


def entry(kind, data):
    return header(kind, len(data)) + zlib.compress(data)


def ofs(distance, instructions):
    # OFS_DELTA encodes the backwards distance in biased big-endian groups.
    groups = [distance & 127]
    while distance >= 128:
        distance = (distance >> 7) - 1
        groups.append(128 | (distance & 127))
    return header(6, len(instructions)) + bytes(reversed(groups)) + zlib.compress(instructions)


def fixtures():
    blob = entry(3, b"abc")
    yield "empty pack", pack(b"", 0), True
    yield "empty blob", pack(entry(3, b"")), True
    yield "v2", pack(blob), True
    yield "v3", pack(blob, version=3), True
    delta = ofs(len(blob), b"\x03\x04\x90\x03\x01!")
    yield "OFS copy and insert", pack(blob + delta, 2), True
    yield "nested OFS", pack(blob + delta + ofs(len(delta), b"\x04\x05\x90\x04\x01!"), 3), True
    # Zero length in a copy instruction means 65,536 bytes.
    large = entry(3, b"a" * 65536)
    yield "64KiB copy", pack(large + ofs(len(large), b"\x80\x80\x04\x81\x80\x04\x80\x01!"), 2), True
    rng = random.Random(19)
    # Enough incompressible data for multiple scan segments and a cross-segment delta.
    bodies = b"".join(entry(3, rng.randbytes(32768)) for _ in range(100))
    yield "parallel scan", pack(blob + bodies + ofs(len(blob) + len(bodies),
                                                   b"\x03\x04\x90\x03\x01!"), 102), True
    yield "truncated", pack(blob)[:-1], False
    yield "wrong SHA-1", pack(blob)[:-1] + bytes([pack(blob)[-1] ^ 1]), False
    yield "bogus version", pack(blob, version=4), False
    yield "oversized count", pack(blob, 0xffffffff), False
    yield "too few entries", pack(blob, 2), False
    yield "unexpected data", pack(blob, 0), False
    yield "trailing byte", pack(blob + b"\0"), False
    yield "invalid type", pack(entry(0, b"")), False
    yield "reserved type", pack(entry(5, b"")), False
    yield "overflow size", pack(header(3, 2**40) + zlib.compress(b"")), False
    yield "oversized object", pack(header(3, 2**27) + zlib.compress(b"")), False
    yield "long declaration", pack(header(3, 16) + zlib.compress(b"abc")), False
    yield "short declaration", pack(header(3, 1) + zlib.compress(b"abc")), False
    yield "REF_DELTA", pack(header(7, 1) + bytes(20) + zlib.compress(b"x")), False
    yield "duplicate ID", pack(blob + blob, 2), False
    for name, distance, instructions in (
        ("self delta", 0, b"\x03\x04\x90\x03\x01!"),
        ("bad base offset", len(blob) - 1, b"\x03\x04\x90\x03\x01!"),
        ("base before pack entries", len(blob) + 1, b"\x03\x04\x90\x03\x01!"),
        ("invalid copy", len(blob), b"\x03\x04\x90\x04"),
        ("reserved instruction", len(blob), b"\x03\x04\x00"),
        ("bad base size", len(blob), b"\x04\x04\x01!"),
        ("insert overflow", len(blob), b"\x03\x01\x04ABCD"),
        ("incomplete copy", len(blob), b"\x03\x01\x91"),
    ):
        yield name, pack(blob + ofs(distance, instructions), 2), False


def stock(git, src, dst):
    return [git, "index-pack", "--no-rev-index", "-o", dst, src]


def regressions(helper, git):
    total = 0
    for name, payload, valid in fixtures():
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            src, dst = directory / "input.pack", directory / "native.idx"
            src.write_bytes(payload)
            command = [helper, "index", src, dst]
            run = subprocess.run(command, capture_output=True)
            if run.returncode != (0 if valid else 1):
                raise AssertionError((name, run.returncode, run.stderr))
            expected = {src, dst} if valid else {src}
            if src.read_bytes() != payload or set(directory.iterdir()) != expected:
                raise AssertionError(f"{name} changed input or left artifacts")
            if valid:
                reference = directory / "stock.idx"
                subprocess.run(stock(git, src, reference), capture_output=True, check=True)
                if dst.read_bytes() != reference.read_bytes():
                    raise AssertionError(f"{name} differs from stock index")
                dst.unlink()
                dst.write_bytes(b"existing")
                rerun = subprocess.run(command, capture_output=True)
                if rerun.returncode != 1 or dst.read_bytes() != b"existing":
                    raise AssertionError(f"{name} overwrote an existing file")
                if set(directory.iterdir()) != {src, dst, reference}:
                    raise AssertionError(f"{name} left temporary files")
            total += 1
    return total


def benchmark(helper, git, src, trials):
    results = {"git": [], "native": []}
    with src.open("rb") as inp:
        signature, version, count = struct.unpack(">4sII", inp.read(12))
    if signature != b"PACK" or version not in (2, 3):
        raise ValueError("expected a complete SHA-1 Git pack")
    for trial in range(trials):
        with tempfile.TemporaryDirectory() as tmp:
            ref, candidate = Path(tmp) / "git.idx", Path(tmp) / "native.idx"
            commands = [("git", stock(git, src, ref)),
                        ("native", [helper, "index", src, candidate])]
            if trial % 2:
                commands.reverse()
            for label, cmd in commands:
                started = time.perf_counter()
                subprocess.run(cmd, capture_output=True, check=True)
                results[label].append(time.perf_counter() - started)
            if ref.read_bytes() != candidate.read_bytes():
                raise AssertionError(f"index mismatch, trial {trial + 1}")
    return {"pack": src.name, "bytes": src.stat().st_size, "objects": count,
            "seconds": results, "byte_identical": True,
            "index_speedup": median(results["git"]) / median(results["native"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("helper", type=Path)
    parser.add_argument("pack", type=Path, nargs="?")
    parser.add_argument("--git", default=os.environ.get("TACHYON_GIT", "git"))
    parser.add_argument("--trials", type=int, default=3)
    args = parser.parse_args()
    if args.trials < 1:
        parser.error("--trials must be positive")
    helper = args.helper.resolve(strict=True)
    result = {"regressions_passed": regressions(helper, args.git)}
    if args.pack:
        result["index_benchmark"] = benchmark(helper, args.git, args.pack.resolve(strict=True), args.trials)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
