#!/usr/bin/env python3
"""Offline regression tests for Actions timing validation and per-job billing."""
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "benchmarks" / "actions_report.py"
sys.path.insert(0, str(SCRIPT.parent))
import actions_report as report
import ftlc_report
import packet_chart


def pair(name="org/one", sample=1, stock=30, tgit=10, mode="native"):
    common = dict(head="1"*40, tree="2"*40, index="3"*64, clean=True, files=123, shallow=True)
    return dict(repo=name, sample=sample, sha=common["head"], runner="ubuntu-24.04",
                order=["stock", "tgit"] if sample % 2 else ["tgit", "stock"],
                stock=dict(common, seconds=stock), tgit=dict(common, seconds=tgit, mode=mode))


class ActionsReport(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def put(self, name, data):
        dest = self.root / name / "pair-report.json"
        dest.parent.mkdir()
        dest.write_text(json.dumps(data))

    def test_ftlc_setup_and_overlap(self):
        raw = pair()
        raw.update(verified=True, build=dict(compile=1, bootstrap=1),
                   phases={"fetch-and-index": 6, "checkout": 3, "overlap": 4, "private": "ignore"})
        for client in ("stock", "tgit"):
            raw[client].update(fsck=True, refs="4"*64, origin="https://github.com/org/one")
        self.put("first", raw)

        def summarize():
            return ftlc_report.report(self.root, 1234, 1, ["org/one"])

        results = summarize()
        self.assertEqual(results["observed"]["other"], 1)
        self.assertEqual(results["observed"]["including_build"], 12)
        self.assertEqual(results["observed"]["median_with_build"], 2.5)
        self.assertNotIn("private", results["measurements"][0]["phases"])
        for changes in ({"overlap": 7}, {"checkout": 5}, {"retries": -1}, {"checkout": True}):
            changed = dict(raw, phases={**raw["phases"], **changes})
            (self.root / "first/pair-report.json").write_text(json.dumps(changed))
            with self.assertRaises(ValueError):
                summarize()

    def test_packet_chart(self):
        for i, name in enumerate(packet_chart.REPOS):
            raw = pair(name, stock=5 if i == 0 else 30)
            for client in ("stock", "tgit"):
                raw[client].update(fsck=True, refs="4"*64, origin=f"https://github.com/{name}")
            raw.update(verified=True, build=dict(compile=1, bootstrap=1),
                       phases={"fetch-and-index": 6, "checkout": 3, "single_pack": i == 0,
                               "connections": 1 if not i else 9, "requests": 1 if not i else 9,
                               "packet_indexes": 0 if not i else 8, "early_blobs": i})
            self.put(str(i), raw)
        data = ftlc_report.report(self.root, 1234, 1)
        svg = packet_chart.chart(data)
        self.assertIn("0.50×", svg)
        self.assertIn("19 of 20", svg)
        self.assertTrue(all(name in svg for name in packet_chart.REPOS))
        data["projects"].pop(packet_chart.REPOS[-1])
        with self.assertRaises(ValueError):
            packet_chart.chart(data)
        raw["phases"]["packet_indexes"] = 10
        (self.root / str(i) / "pair-report.json").write_text(json.dumps(raw))
        with self.assertRaises(ValueError):
            ftlc_report.report(self.root, 1234, 1)

    def test_round_per_job_and_incremental_spend(self):
        self.assertEqual([report.bill(t) for t in (0, 0.01, 59.999, 60, 60.000001, 120)], [2, 3, 3, 3, 4, 4])
        self.put("first", pair(stock=60.001, tgit=1))
        self.put("second", pair(sample=2, stock=1, tgit=1))
        result = report.summarize(self.root)
        cost = result["private_scenario"]
        self.assertEqual(cost["stock"]["job_minutes"], 7)
        self.assertEqual(cost["stock"]["incremental_minutes"], 3)
        self.assertEqual(cost["tgit"]["job_minutes"], 6)
        self.assertEqual(cost["minutes_saved"], 1)
        self.assertEqual(cost["usd_saved"], 0.006)
        self.assertEqual(cost["usd_saved_per_1000_jobs"], 3)
        self.assertEqual(cost["public_runner_charge_usd"], 0)
        self.assertIn("$0.006 per standard", report.markdown(result))
        self.assertAlmostEqual(cost["stock"]["modeled_job_seconds"], 301.001)

    def test_observed_statistics_and_rounding_can_disagree(self):
        self.put("a", pair(stock=59, tgit=1))
        self.put("b", pair(sample=2, stock=60, tgit=61, mode="fallback"))
        self.put("c", pair(name="org/two", stock=11, tgit=11))
        data = report.summarize(self.root)
        obs = data["observed"]
        self.assertEqual([obs[k] for k in ("faster", "slower", "tied")], [1, 1, 1])
        self.assertEqual((obs["native"], obs["fallback"], obs["stock_first"]), (2, 1, 2))
        self.assertEqual(obs["seconds_saved"], 57)
        self.assertEqual(obs["median_speedup"], 1)
        self.assertEqual(obs["ratio_of_medians"], 59 / 11)
        self.assertAlmostEqual(obs["geometric_mean_speedup"], math.pow(59*60/61, 1/3))
        self.assertAlmostEqual(obs["aggregate_speedup"], 130/73)
        self.assertEqual(data["private_scenario"]["minutes_saved"], -1)
        md = report.markdown(data)
        self.assertIn("43.8% less time", md)
        self.assertIn("$0.006 higher", md)
        self.assertIn("sample 2 (fallback)", md)

    def test_slowdown_and_tie_use_the_stock_total(self):
        self.put("a", pair(stock=10, tgit=15))
        self.assertIn("50.0% more time", report.markdown(report.summarize(self.root)))
        self.put("b", pair(sample=2, stock=15, tgit=10))
        self.assertIn("same total time", report.markdown(report.summarize(self.root)))

    def test_equivalence_and_malformed_inputs(self):
        for field, value in (("head", "b"*40), ("tree", "b"*40), ("index", "b"*64),
                             ("clean", False), ("shallow", False), ("files", 124), ("files", True),
                             ("fsck", False), ("fsck", 1), ("fsck", "failed"), ("mode", "unknown"),
                             ("seconds", 0), ("seconds", -1), ("seconds", True),
                             ("seconds", float("inf")), ("seconds", float("nan"))):
            with self.subTest(field=field, value=value):
                data = pair()
                data["tgit"][field] = value
                with self.assertRaises(ValueError):
                    report.verify(data)
        for key, value in (("runner", "macos-15"), ("sha", "f"*40), ("order", ["tgit", "tgit"])):
            data = pair()
            data[key] = value
            with self.assertRaises(ValueError):
                report.verify(data)
        data = pair()
        data["stock"]["fsck"], data["tgit"]["fsck"] = True, "ok"
        self.assertEqual(report.verify(data)["fsck_checks"], 2)

    def test_missing_failed_duplicate_and_secret_artifacts(self):
        secret = "/private/scratch/credential-marker"
        self.put("duplicate-A", pair())
        self.put("duplicate-B", pair())
        self.put("ok", dict(pair(sample=2), trace=secret))
        self.put("failed", dict(pair(name="org/two"), error=secret))
        self.put("bad", dict(pair(), repo=secret))
        self.put("irrelevant", pair(name="unknown/private"))
        (self.root / "pair-malformed.json").write_text("{" + secret)
        data = report.summarize(self.root, ["org/one", "org/two"], 2)
        self.assertEqual(data["expected_pairs"], 4)
        self.assertEqual(data["valid_pairs"], 1)
        self.assertEqual(data["exclusions"]["duplicate sample ID"], 2)
        self.assertIsNone(data["projects"]["org/two"])
        for output in (report.markdown(data), json.dumps(data)):
            self.assertNotIn(secret, output)
            self.assertNotIn("unknown/private", output)
        with self.assertRaises(ValueError):
            report.summarize(self.root, run_url="https://github.com/org/repo/actions/runs/123?token=secret")

    def test_cli_partial_and_empty_report(self):
        expected = self.root / "repos.txt"
        expected.write_text("org/one\norg/two\n")
        output, summary = self.root / "summary.md", self.root / "summary.json"
        url = "https://github.com/org/project/actions/runs/123"
        cmd = [sys.executable, "-B", SCRIPT, "--input", self.root, "--expected-repos", expected,
               "--samples", "2", "--run-url", url, "--release", "v0.2.0", "--output", output, "--json", summary]
        subprocess.run(cmd, check=True)
        self.assertIsNone(json.loads(summary.read_text())["observed"])
        self.assertIn("0 of 4", output.read_text())
        self.put("only", pair())
        subprocess.run(cmd, check=True)
        text = output.read_text()
        self.assertIn("1 of 4", text)
        self.assertIn("[v0.2.0 benchmark]", text)
        self.assertEqual(json.loads(summary.read_text())["release"], "v0.2.0")
        self.assertIn(url, text)
        self.assertIn("same number of rounded minutes", text)
        self.assertNotIn(str(self.root), text)


if __name__ == "__main__":
    unittest.main()
