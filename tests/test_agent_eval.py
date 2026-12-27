import json
import unittest
from unittest.mock import patch

from mlops_readiness.agent_eval import (
    DATA,
    DEFAULT_BASELINE,
    DEFAULT_CASES,
    load_cases,
    regression_gate,
    run_benchmark,
    score_case,
    summarize,
)
from mlops_readiness.agent_report import render_html
from mlops_readiness.agent_workflow import TOOLS, run_agent


class AgentEvalTests(unittest.TestCase):
    def setUp(self):
        self.baseline = json.loads(DEFAULT_BASELINE.read_text(encoding="utf-8"))["summary"]

    def test_standard_workflow_passes_saved_baseline(self):
        report = run_benchmark(DEFAULT_CASES, "standard")
        gate = regression_gate(report["summary"], self.baseline)
        self.assertTrue(gate["passed"])
        self.assertEqual(gate["failed_metrics"], [])
        self.assertTrue(all(result["passed"] for result in report["results"]))

    def test_each_metric_can_block_the_gate_alone(self):
        for metric, value in (("accuracy", 0.9), ("p95_latency_ms", 111), ("cost_microusd", 327)):
            with self.subTest(metric=metric):
                summary = {**self.baseline, metric: value}
                gate = regression_gate(summary, self.baseline)
                self.assertFalse(gate["passed"])
                self.assertEqual(gate["failed_metrics"], [metric])
                self.assertAlmostEqual(gate["deltas"][metric], value - self.baseline[metric])

    def test_tolerances_are_inclusive_and_use_the_correct_units(self):
        baseline = {**self.baseline, "accuracy": 0.8, "p95_latency_ms": 200, "cost_microusd": 500}
        limits = dict(max_accuracy_drop_pp=10, max_latency_increase_pct=5, max_cost_increase_pct=1)
        at_limit = {**baseline, "accuracy": 0.7, "p95_latency_ms": 210, "cost_microusd": 505}
        self.assertTrue(regression_gate(at_limit, baseline, **limits)["passed"])
        beyond = {**baseline, "accuracy": 0.69, "p95_latency_ms": 211, "cost_microusd": 506}
        self.assertEqual(
            regression_gate(beyond, baseline, **limits)["failed_metrics"],
            ["accuracy", "p95_latency_ms", "cost_microusd"],
        )

    def test_fractional_accuracy_at_exact_drop_limit_passes(self):
        baseline = {**self.baseline, "accuracy": 5 / 6}
        candidate = {**self.baseline, "accuracy": 2 / 6}
        gate = regression_gate(candidate, baseline, max_accuracy_drop_pp=50)
        self.assertEqual(gate["limits"]["accuracy"], 2 / 6)
        self.assertTrue(gate["passed"])
        self.assertFalse(regression_gate(candidate, baseline, max_accuracy_drop_pp=49)["passed"])

    def test_malformed_or_incomparable_baseline_is_rejected(self):
        for invalid in ({"case_ids": []}, {"accuracy": float("nan")}, {"cost_microusd": -1}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                regression_gate(self.baseline, {**self.baseline, **invalid})

    def test_nearest_rank_p95_excludes_one_outlier_in_twenty(self):
        case = run_benchmark(DEFAULT_CASES, "standard")["results"][0]
        results = [dict(case, id=str(i), latency_ms=i) for i in range(20, 0, -1)]
        self.assertEqual(summarize(results)["p95_latency_ms"], 19)

    def test_wrong_tool_arguments_or_answer_each_lower_workflow_accuracy(self):
        case = load_cases(DEFAULT_CASES)[0]
        for check in ("tools", "arguments", "answer"):
            with self.subTest(check=check):
                run = run_agent(case["input"], "standard")
                if check == "tools":
                    run["calls"][1]["tool"] = "rollback_target"
                elif check == "arguments":
                    run["calls"][1]["arguments"] = {"release": "r17"}
                else:
                    run["answer"] = "wrong"
                result = score_case(case, run)
                self.assertEqual([k for k, ok in result["checks"].items() if not ok], [check])
                self.assertEqual(summarize([result])["accuracy"], 0)

    def test_unavailable_tool_is_reported_as_a_failed_case(self):
        with patch.dict(TOOLS):
            del TOOLS["release_status"]
            report = run_benchmark(DEFAULT_CASES, "standard")
        report["baseline"] = self.baseline
        report["gate"] = regression_gate(report["summary"], self.baseline)
        self.assertIn("accuracy", report["gate"]["failed_metrics"])
        self.assertFalse(report["results"][0]["checks"]["tools"])
        self.assertTrue(report["results"][0]["checks"]["arguments"])
        self.assertIn("unknown tool", render_html(report))

    def test_recovery_retries_once_and_stops_on_bad_data(self):
        cases = DATA / "agent_resilience.jsonl"
        report = run_benchmark(cases, "standard")
        self.assertEqual(report, run_benchmark(cases, "standard"))
        results = {r["id"]: r for r in report["results"]}
        self.assertTrue(all(r["passed"] for r in results.values()))
        self.assertEqual(results["status-recovery"]["answer"], "degraded")
        self.assertEqual(results["status-recovery"]["latency_ms"], 195)
        exhausted = results["rollback-retry-limit"]
        self.assertEqual([c.get("error") for c in exhausted["calls"]], [None, "timeout", "timeout"])
        self.assertEqual(exhausted["answer"], "unavailable")
        self.assertEqual(len(results["bad-team-response"]["calls"]), 2)
        self.assertEqual(results["bad-contact-response"]["answer"], "unavailable")

    def test_bad_initial_lookup_stops_before_a_dependent_call(self):
        case = next(c for c in load_cases(DATA / "agent_resilience.jsonl") if c["id"] == "bad-release-response")
        run = run_agent(case["input"], "standard", case["faults"])
        self.assertEqual(len(run["calls"]), 1)
        self.assertEqual(run["calls"][0]["error"], "malformed response")
        self.assertEqual(run["answer"], "unavailable")
        self.assertTrue(score_case(case, run)["passed"])

    def test_unexpected_error_fails_even_with_matching_calls_and_answer(self):
        case = load_cases(DEFAULT_CASES)[0]
        run = run_agent(case["input"], "standard")
        run["calls"][-1].update(error="timeout", result=None)
        result = score_case(case, run)
        self.assertFalse(result["checks"]["outcomes"])
        self.assertTrue(result["checks"]["answer"])
        self.assertEqual(summarize([result])["accuracy"], 0)

    def test_each_case_budget_is_a_hard_limit_even_with_equal_aggregate_metrics(self):
        case = load_cases(DEFAULT_CASES)[0]
        run = run_agent(case["input"], "standard")
        baseline = summarize([score_case(case, run)])
        for budget, metric in (("max_tokens", "tokens"), ("max_cost_microusd", "cost_microusd")):
            with self.subTest(budget=budget):
                result = score_case({**case, budget: run[metric] - 1}, run)
                summary = summarize([result])
                self.assertEqual(summary["over_budget"], [case["id"]])
                self.assertEqual(summary["accuracy"], 1.0)
                self.assertFalse(regression_gate(summary, baseline)["passed"])

    def test_html_escapes_text_and_explains_a_failed_trace(self):
        report = run_benchmark(DEFAULT_CASES, "regressed")
        report["baseline"] = self.baseline
        report["gate"] = regression_gate(report["summary"], self.baseline)
        report["results"][0]["input"] = "<script>alert(1)</script>"
        html = render_html(report)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertNotIn("<script", html)
        self.assertNotIn("https://", html)
        self.assertIn("invalid argument", html)
        self.assertIn("+75 ms", html)
        self.assertIn("-33.33 pp", html)


if __name__ == "__main__":
    unittest.main()
