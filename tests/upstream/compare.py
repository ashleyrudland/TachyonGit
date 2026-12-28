#!/usr/bin/env python3
"""Compare two complete exports from run.py and check Git's own accounting."""
import argparse
from collections import Counter
import json
from pathlib import Path
from run import read_tap

STATUS = {"pass": "P", "fail": "F", "skip": "S", "known": "K", "fixed": "X"}


def verified(tap, *, record=False, counts=False):
    row = read_tap(tap)
    cases = row["cases"]
    if not row["complete"] or [c[0] for c in cases] != list(range(1, len(cases) + 1)):
        raise ValueError(f"{tap}: incomplete or misnumbered TAP")
    if record:
        original = json.loads(tap.with_suffix(".json").read_text())
        for key, value in row.items():
            if original[key] != value:
                raise ValueError(f"{tap}: saved {key} disagrees with TAP")
        if original["suite"] != tap.stem:
            raise ValueError(f"{tap}: wrong script")
        row["rc"] = original["rc"]
    if counts:
        path = tap.parent / "test-results" / (Path(tap.stem).stem + ".counts")
        expected = {"total": row["plan"], "success": row["counts"]["pass"],
                    "broken": row["counts"]["known"], "failed": row["counts"]["fail"],
                    "fixed": row["counts"]["fixed"]}
        actual = {k: int(v) for line in path.read_text().splitlines() if line.strip()
                  for k, v in [line.split(" ", 1)] if k in expected}
        if expected != actual:
            raise ValueError(f"{tap}: Git counted {actual}, TAP counted {expected}")
    return row


def load(root, mode):
    folder = root / "all"
    manifest = json.loads((folder / "manifest.json").read_text())
    files = sorted(folder.glob("t[0-9][0-9][0-9][0-9]-*.sh.tap"))
    if (manifest["mode"] != mode or len(files) != 1042 or manifest["scripts"] != len(files)
            or manifest["scheduled"] != len(files) + len(manifest["units"])):
        raise ValueError(f"{folder}: wrong binary or missing suites")
    shells = {f.stem: verified(f, record=True, counts=True) for f in files}
    units = {name: verified(folder / (name + ".tap"), record=True) for name in manifest["units"]}
    extras = {f.stem: verified(f) for f in sorted((root / "extras").glob("*.sh.tap"))}
    if set(extras) != {"t7900-subtree.sh", "t9400-diff-highlight.sh"}:
        raise ValueError(f"{root}: expected both contrib scripts")
    return manifest, shells, units, extras


def summarize(rows):
    counts = Counter()
    for r in rows.values():
        counts.update(r["counts"])
    return dict(suites=len(rows), cases=sum(counts.values()), **counts,
                skipped_suites={name: r["skipped_suite"] for name, r in rows.items() if r["skipped_suite"]},
                nonzero={name: r["rc"] for name, r in rows.items() if r.get("rc")},
                failures={name: [c for c in r["cases"] if c[1] == "fail"]
                          for name, r in rows.items() if r["counts"]["fail"]})


def compare(a, b):
    if a.keys() != b.keys():
        raise ValueError("suite sets differ")
    pairs, differences = {}, []
    for name in sorted(a):
        x, y = a[name], b[name]
        for key in ("plan", "rc", "skipped_suite"):
            if x.get(key) != y.get(key):
                differences.append(dict(suite=name, field=key, client=x.get(key), stock=y.get(key)))
        for left, right in zip(x["cases"], y["cases"]):
            if left != right:
                differences.append(dict(suite=name, field="case", client=left, stock=right))
        def signature(r):
            return "".join(STATUS[s] for _, s, _ in r["cases"])
        pairs[name] = [signature(x), signature(y)]
    return dict(client=summarize(a), stock=summarize(b), differences=differences,
                outcomes=pairs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("client", "stock", "extra-unit", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--mac", type=Path, help="optional macOS supplemental TAP directories")
    args = parser.parse_args()
    cm, cs, cu, ce = load(args.client, "client")
    sm, ss, su, se = load(args.stock, "stock")
    if cm["git"] != sm["git"] or cm["overrides"] != sm["overrides"] or cm["candidate_digest"] == sm["candidate_digest"]:
        raise ValueError("expected distinct executables, identical upstream Git versions and test flags")
    result = dict(upstream="Git v2.54.0", platform="Linux arm64", manifests=[cm, sm],
                  legend=STATUS, format="Each suite lists client then stock. Character 1 is case 1.",
                  shell=compare(cs, ss), unit=compare(cu, su), contrib=compare(ce, se),
                  extra_reftable_unit=verified(args.extra_unit))
    if args.mac:
        def mac(mode):
            return {suite: verified(args.mac / (label + "-" + mode) / (label + ".tap"))
                    for suite, label in [("t3910-mac-os-precompose.sh", "nfc"),
                                         ("t6419-merge-ignorecase.sh", "ignorecase"),
                                         ("t7527-builtin-fsmonitor.sh", "monitor"),
                                         ("t5608-clone-2gb.sh", "t5608"),
                                         ("t5613-info-alternate.sh", "t5613"),
                                         ("t5615-alternate-env.sh", "t5615"),
                                         ("t5618-alternate-refs.sh", "t5618"),
                                         ("t5620-backfill.sh", "t5620"),
                                         ("t4205-log-pretty-formats.sh", "huge")]}
        result["mac_supplement"] = compare(mac("candidate"), mac("stock"))
    for run in ("repeat", "standard", "isolated", "smart"):
        if (args.client / run).is_dir() or (args.stock / run).is_dir():
            def subset(folder, main):
                manifest = json.loads((folder / run / "manifest.json").read_text())
                rows = {f.stem: verified(f, record=True, counts=True)
                        for f in sorted((folder / run).glob("*.sh.tap"))}
                if (not rows or len(rows) != manifest["scheduled"]
                        or manifest["candidate_digest"] != main["candidate_digest"]
                        or manifest["mode"] != main["mode"]):
                    raise ValueError(f"{folder / run}: incomplete retry or wrong binary")
                return manifest, rows
            left, a = subset(args.client, cm)
            right, b = subset(args.stock, sm)
            if left["overrides"] != right["overrides"]:
                raise ValueError(f"{run}: different prerequisites")
            result[run] = compare(a, b)
            result[run]["manifests"] = [left, right]
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    for name, block in result.items():
        if isinstance(block, dict) and "differences" in block:
            print(name, "differences", len(block["differences"]))
            for m in ["client", "stock"]:
                print(m, {k: v for k, v in block[m].items() if isinstance(v, int)})
    # Exit 1 also when both runs have the same unexpected failures.
    return int(any(v["differences"] or v["client"]["nonzero"] or v["client"]["fail"]
                   for v in result.values() if isinstance(v, dict) and "differences" in v)
               or result["extra_reftable_unit"]["counts"]["fail"] != 0)


if __name__ == "__main__":
    raise SystemExit(main())
