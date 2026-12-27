# When the right answer should still block a release

A release assistant has to find the on-call engineer for checkout. It answers **Mira**, which is correct. The trace shows that it looked up release health, passed `healthy` as a team name, then fell back to the payments team. That fallback happened to work for checkout. For catalog, the same mistake returned Mira instead of Nia.

I built a small Python gate to catch that failure in CI. The assistant sees the request and local tool responses. The evaluator separately checks the sequence of calls, their arguments, expected errors and the final answer. It also checks each case's token and cost budgets.

## What the gate caught

I ran both candidates against the [same six requests](data/agent_cases.jsonl) and a [fixed reference](data/agent_baseline.json). The broken candidate got five answers right. Checking the calls exposed a second failure.

| Measure | Standard | Broken | Change |
| --- | ---: | ---: | ---: |
| Correct final answers | 6 of 6 | 5 of 6 | 1 fewer |
| Correct workflows | 6 of 6 | 4 of 6 | −33.33 percentage points |
| p95 tool latency | 110 ms | 185 ms | +75 ms |
| Total cost | 326 µUSD | 364 µUSD | +38 µUSD |
| Cases over budget | 0 | 2 | +2 |
| Process exit | 0 | 1 | Release blocked |

All inputs are synthetic. Each tool has a fixed duration. The simulator prices tokens in millionths of a US dollar. With six cases, the nearest-rank p95 is the slowest case. This small suite demonstrates a release decision. It cannot estimate production latency or model quality.

![The regression report shows both failed on-call lookups. The first returns the expected answer despite using the wrong tool.](docs/images/agent-blocked.png)

## Engineering decisions

**Make the comparison repeatable.** The default gate allows no regression in workflow accuracy, p95 latency or total cost. Each limit can be adjusted independently. Token and cost caps apply per request so a cheap run cannot conceal a single expensive failure.

**Test recovery separately.** Five [fault scenarios](data/agent_resilience.jsonl) use their own baseline. A timeout allows one retry. A second timeout or a malformed response stops the lookup with `unavailable`. All five cases passed. In the example below, the first status lookup timed out and the second returned `degraded`.

![The recovery report shows a 120 ms timeout followed by a successful 45 ms retry.](docs/images/agent-recovery.png)

**Keep the evidence inspectable.** Every gate writes an HTML report and the JSON behind it. The [replay reader](src/mlops_readiness/agent_replay.py) can score a recorded workflow without contacting any tool. It matches requests by ID and prompt, sums the recorded tool durations and recomputes the verdict using the current expectations. Token counts and cost come from the recording.

## Reproduce the decision

Run `make verify` from the repository root with Python 3.11 or later. No API keys, package installation or network connection are required. The original model-output harness also checks five text and structured JSON cases.

| Command | What to inspect |
| --- | --- |
| `make agent-eval` | [Passing report](docs/images/agent-pass.png) with all six workflows within budget |
| `make agent-eval-fail` | [Blocked report](docs/images/agent-blocked.png) with both failed traces expanded. The target verifies the gate returned 1. |
| `make agent-resilience` | [Recovery report](docs/images/agent-recovery.png) with the retry and safe failure paths |
| `make agent-replay` | A fresh scoring of the standard run, saved separately in `reports/agent-replay.html` |

See the [CLI and recording format](README.md#replay-a-recorded-workflow) to evaluate another trace.
