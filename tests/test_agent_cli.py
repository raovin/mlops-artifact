import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class AgentCliTests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "mlops_readiness.agent_eval", *map(str, args)],
            cwd=ROOT,
            env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
            capture_output=True,
            text=True,
            check=False,
        )

    def test_pass_and_fail_write_deterministic_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            for candidate, status, passed in (
                (None, 0, True), ("standard", 0, True), ("regressed", 1, False)
            ):
                with self.subTest(candidate=candidate):
                    output = Path(tmp) / f"{candidate or 'default'}.json"
                    html = output.with_suffix(".html")
                    args = ["--output", output]
                    if candidate:
                        args.extend(["--candidate", candidate])

                    result = self.run_cli(*args)
                    self.assertEqual(result.returncode, status, result.stderr)
                    report_bytes = output.read_bytes()
                    html_bytes = html.read_bytes()
                    report = json.loads(report_bytes)
                    self.assertEqual(report["candidate"], candidate or "standard")
                    self.assertIn("summary", report)
                    self.assertTrue(report["results"])
                    self.assertIs(report["gate"]["passed"], passed)
                    self.assertEqual(
                        report["gate"]["failed_metrics"],
                        [] if passed else ["accuracy", "p95_latency_ms", "cost_microusd"],
                    )

                    rendered = html_bytes.decode("utf-8")
                    for label in ("PASS" if passed else "FAIL", "Delta", "p95 latency", "Cost", "Accuracy"):
                        self.assertIn(label.lower(), rendered.lower())
                    for case in report["results"]:
                        self.assertIn(case["id"], rendered)

                    output.unlink()
                    html.unlink()
                    repeated = self.run_cli(*args)
                    self.assertEqual(repeated.returncode, status, repeated.stderr)
                    self.assertEqual(output.read_bytes(), report_bytes)
                    self.assertEqual(html.read_bytes(), html_bytes)

    def test_missing_baseline_is_an_input_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.run_cli(
                "--output", Path(tmp) / "report.json", "--baseline", Path(tmp) / "missing.json"
            )
            self.assertEqual(result.returncode, 2, result.stderr)

    def test_replay_rescores_calls_and_preserves_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            recording = Path(tmp) / "recording.json"
            output = Path(tmp) / "replay.json"
            self.assertEqual(self.run_cli("--output", recording).returncode, 0)
            trace = json.loads(recording.read_bytes())
            trace["results"][0]["calls"][0]["latency_ms"] += 100
            recording.write_text(json.dumps(trace), encoding="utf-8")
            original = recording.read_bytes()
            result = self.run_cli("--replay", recording, "--output", output)
            self.assertEqual(result.returncode, 1, result.stderr)
            replay = json.loads(output.read_bytes())
            self.assertEqual(replay["candidate"], "replay")
            self.assertEqual(replay["gate"]["failed_metrics"], ["p95_latency_ms"])
            self.assertEqual(replay["summary"]["p95_latency_ms"], 175)
            self.assertIn("from the recording", output.with_suffix(".html").read_text())
            self.assertEqual(self.run_cli("--replay", recording, "--output", recording).returncode, 2)
            self.assertEqual(recording.read_bytes(), original)

    def test_linked_reports_cannot_overwrite_each_other_or_the_baseline(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "report.json"
            html = output.with_suffix(".html")
            output.symlink_to(html)
            self.assertEqual(self.run_cli("--output", output).returncode, 2)
            self.assertFalse(html.exists())

            baseline = Path(tmp) / "baseline.json"
            original = (ROOT / "data/agent_baseline.json").read_bytes()
            baseline.write_bytes(original)
            output.unlink()
            output.hardlink_to(baseline)
            self.assertEqual(self.run_cli("--baseline", baseline, "--output", output).returncode, 2)
            self.assertEqual(baseline.read_bytes(), original)

    def test_invalid_expected_call_is_an_input_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            cases = Path(tmp) / "cases.jsonl"
            records = [json.loads(line) for line in (ROOT / "data/agent_cases.jsonl").read_text().splitlines()]
            records[0]["calls"][0] = {"tool": " ", "arguments": {}}
            cases.write_text("\n".join(map(json.dumps, records)), encoding="utf-8")
            result = self.run_cli("--cases", cases, "--output", Path(tmp) / "report.json")
            self.assertEqual(result.returncode, 2, result.stderr)


if __name__ == "__main__":
    unittest.main()
