import copy
import json
import tempfile
import unittest
from pathlib import Path

from mlops_readiness.agent_eval import score_case, summarize
from mlops_readiness.agent_replay import load_replay


class AgentReplayTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "replay.json"
        self.cases = [
            {
                "id": "status", "input": "Check checkout", "answer": "healthy",
                "calls": [{"tool": "status", "arguments": {"service": "checkout"}}],
                "max_tokens": 10, "max_cost_microusd": 20,
            },
            {
                "id": "owner", "input": "Find owner", "answer": "Mira",
                "calls": [{"tool": "owner", "arguments": {"team": "payments"}}],
                "max_tokens": 10, "max_cost_microusd": 20,
            },
        ]
        self.recording = {
            "results": [
                {
                    "id": "status", "input": "Check checkout", "answer": "healthy",
                    "calls": [{"tool": "status", "arguments": {"service": "checkout"},
                               "result": "healthy", "latency_ms": 7}],
                    "tokens": 8, "cost_microusd": 12,
                },
                {
                    "id": "owner", "input": "Find owner", "answer": "Mira",
                    "calls": [{"tool": "owner", "arguments": {"team": "payments"},
                               "result": "Mira", "latency_ms": 11}],
                    "tokens": 6, "cost_microusd": 9,
                },
            ],
        }

    def load(self, recording):
        self.path.write_text(json.dumps(recording), encoding="utf-8")
        return load_replay(self.path, self.cases)

    def test_maps_calls_in_case_order_and_recomputes_latency(self):
        result = self.recording["results"][0]
        result["calls"].append({"tool": "lookup", "arguments": {"key": [1, None]},
                                "error": "invalid argument", "latency_ms": 3})
        result["latency_ms"] = 999
        self.recording["results"].reverse()
        runs = self.load(self.recording)
        self.assertEqual(list(runs), ["status", "owner"])
        self.assertEqual(runs["status"]["latency_ms"], 10)
        self.assertEqual(runs["status"]["calls"][1], {
            "tool": "lookup", "arguments": {"key": [1, None]}, "result": None,
            "error": "invalid argument", "latency_ms": 3,
        })
        self.assertEqual(set(runs["status"]), {"calls", "answer", "latency_ms", "tokens", "cost_microusd"})

    def test_scores_ignore_forged_report_fields(self):
        self.recording.update(summary={"accuracy": 1}, gate={"passed": True})
        result = self.recording["results"][0]
        result.update(answer="wrong", tokens=11, latency_ms=0, passed=True,
                      checks={"tools": True, "arguments": True, "answer": True},
                      expected_answer="wrong", max_tokens=999, expected_calls=[])
        result["calls"][0]["arguments"] = {"service": 42}
        runs = self.load(self.recording)
        scores = [score_case(case, runs[case["id"]]) for case in self.cases]
        self.assertEqual(scores[0]["checks"], {
            "tools": True, "arguments": False, "outcomes": True,
            "answer": False, "tokens": False, "cost": True,
        })
        self.assertFalse(scores[0]["passed"])
        self.assertEqual(summarize(scores)["accuracy"], 0.5)
        self.assertEqual(summarize(scores)["p95_latency_ms"], 11)

    def test_empty_calls_and_answer_are_scored_as_failures(self):
        self.recording["results"][0].update(calls=[], answer="")
        run = self.load(self.recording)["status"]
        self.assertEqual(run["latency_ms"], 0)
        checks = score_case(self.cases[0], run)["checks"]
        self.assertFalse(checks["tools"])
        self.assertFalse(checks["arguments"])
        self.assertFalse(checks["answer"])

    def test_rejects_mismatched_suites(self):
        for change in ("missing", "duplicate", "unexpected", "prompt"):
            with self.subTest(change=change):
                recording = copy.deepcopy(self.recording)
                results = recording["results"]
                if change == "missing":
                    results.pop()
                elif change == "duplicate":
                    results.append(copy.deepcopy(results[0]))
                elif change == "unexpected":
                    results[0]["id"] = "other"
                else:
                    results[0]["input"] = "Different prompt"
                with self.assertRaises(ValueError):
                    self.load(recording)

    def test_rejects_malformed_recordings(self):
        for recording in (None, [], {}, {"results": {}}, {"results": [None]}, {"results": [{"id": 7}]}):
            with self.subTest(recording=recording), self.assertRaises(ValueError):
                self.load(recording)
        self.path.write_text("{invalid", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Invalid replay JSON"):
            load_replay(self.path, self.cases)
        self.path.write_text('{"results": [], "unused": NaN}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Invalid replay JSON"):
            load_replay(self.path, self.cases)

    def test_rejects_malformed_results_and_calls(self):
        for field, value in (("calls", None), ("answer", None), ("tokens", True),
                             ("tokens", -1), ("cost_microusd", 1.5), ("cost_microusd", -1)):
            with self.subTest(field=field, value=value):
                recording = copy.deepcopy(self.recording)
                recording["results"][0][field] = value
                with self.assertRaises(ValueError):
                    self.load(recording)
        for change in (None, {"tool": " "}, {"arguments": []}, {"latency_ms": True},
                       {"latency_ms": -1}, {"latency_ms": 0.5}, {"result": None},
                       {"result": ""}, {"error": "invalid argument"},
                       {"result": None, "error": ""}, {"result": None, "error": 7}):
            with self.subTest(change=change):
                recording = copy.deepcopy(self.recording)
                calls = recording["results"][0]["calls"]
                if change is None:
                    calls[0] = None
                else:
                    calls[0].update(change)
                with self.assertRaises(ValueError):
                    self.load(recording)


if __name__ == "__main__":
    unittest.main()
