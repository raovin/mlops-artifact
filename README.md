# MLOps Readiness Scaffold

[![tests](https://github.com/raovin/mlops-artifact/actions/workflows/tests.yml/badge.svg)](https://github.com/raovin/mlops-artifact/actions/workflows/tests.yml)

A small, practical QA-to-MLOps artifact: deterministic evaluation cases, a swappable model/provider boundary, deployment-readiness gating, JSON reporting, and CI-ready tests.

The scaffold is intentionally offline and dependency-light. It uses only the Python standard library by default: no paid APIs, no secrets, no network calls, and no large model downloads.

## Case study

The [agent case study](PORTFOLIO_BRIEF.md) shows how a fallback returned the right contact after an invalid tool call. It includes screenshots of the passing, blocked and recovery reports.

A personal showcase project that maps QA automation patterns onto ML and data-system release checks. Write-up: [glyphknit.com/work/mlops-readiness-scaffold](https://glyphknit.com/work/mlops-readiness-scaffold/).

**Problem.** Model behavior can drift into subjective review. The useful engineering shape is a repeatable gate: versioned cases, provider boundaries, deterministic assertions, thresholds, and report evidence.

**Approach.** Expected behavior is written as JSONL eval cases. Outputs are routed through a swappable provider, checked against text (`contains`, `exact`) and structured JSON (`json_contains`) expectations, and summarized into a CI-friendly pass/fail readiness result with a JSON report.

**How the readiness gate works.**

1. `cases.py` loads and validates the JSONL cases; malformed expectations fail fast.
2. `providers.py` returns a model behind a `predict(text) -> str` boundary: a deterministic `rule-based` stand-in and an intentionally weak `echo` baseline.
3. `metrics.py` scores each case, rolls up pass rates per tag, and compares the overall pass rate with `--min-pass-rate`.
4. `runner.py` prints the JSON report (and writes it with `--output`, e.g. `reports/readiness-report.json`), then exits `0` when the gate passes or `1` when it is blocked.
5. `make eval-fail` runs the weak `echo` baseline and succeeds only if the gate blocks it with exit `1`, so CI proves the gate can fail, not just pass.

**Constraints.** No paid APIs, secrets, network calls, or model downloads; small enough for reviewers to run locally; clear extension points for real providers and stricter production gates.

**Limits.** The five sample cases demonstrate the release-gate shape. They are not a production model benchmark, and `rule-based` is a deterministic stand-in, not an LLM.

**Run it.**

```bash
make verify   # unit tests, readiness and agent gates, both blocked-gate demos
```

CI ([`.github/workflows/tests.yml`](.github/workflows/tests.yml)) runs the same `make verify` on every push and pull request. The `agent-eval-report` artifact collects the standard, resilience and replay HTML reports generated before the job finishes, including when a gate blocks the candidate.

## Agent Eval & Regression Gate

Run from the repository root with Python 3.11 or later. These targets use only the standard library.

```bash
make agent-eval       # writes reports/agent-eval.json and reports/agent-eval.html
make agent-eval-fail  # verifies exit 1 and writes separate agent-eval-fail reports
make agent-resilience # tests recovery, retry limits and malformed responses
make agent-replay     # records the standard run, then scores the recording offline
```

The [six cases](data/agent_cases.jsonl) ask a local release assistant for status, rollback targets and on-call contacts. The assistant looks up the latest release, then uses that result in the next tool call. The broken candidate mistakes a release status for a team name and retries with a default team. Open the HTML report to inspect the calls and see why even a correct final answer can fail.

The gate compares a run with the [saved baseline](data/agent_baseline.json) for the same case IDs. The default allows **zero regression** on each metric.

| Metric | How it is scored | Optional tolerance |
| --- | --- | --- |
| Workflow accuracy | Fraction with the correct tool sequence, arguments, error outcomes and exact answer | `--max-accuracy-drop-pp` in percentage points |
| p95 latency | Nearest-rank p95 of summed simulated tool durations per case | `--max-latency-increase-pct` in percent |
| Total cost | Sum of all case costs in millionths of a US dollar (µUSD) | `--max-cost-increase-pct` in percent |

Each case also has hard token and cost limits. The simulator counts words and punctuation in prompts, calls, tool responses and answers. It charges 1 µUSD per input token and 3 µUSD per output token. All timings and prices are synthetic.

To run a candidate directly, use the following command. The CLI exits `0` on pass, `1` on regression or budget breach, and `2` for invalid inputs. Both pass and fail runs write JSON and a sibling HTML file.

```bash
PYTHONPATH=src python3 -m mlops_readiness.agent_eval \
  --candidate regressed --baseline data/agent_baseline.json \
  --output reports/agent-eval-fail.json
```

Use `--cases` for another JSONL suite. A reviewed JSON run can serve as the next `--baseline`. Keep it separate from the output path so CI always compares against a fixed reference.

### Recovery scenarios

The [five recovery cases](data/agent_resilience.jsonl) have a [separate baseline](data/agent_resilience_baseline.json). Each case can inject a list of faults per tool in call order. Each timeout costs 120 simulated milliseconds. The assistant retries once, then returns `unavailable` after a second timeout. A malformed response stops the workflow immediately. The expected trace specifies which calls should fail, so an unexpected error fails the check even if the answer matches.

### Replay a recorded workflow

Use an existing report or convert an external trace to a JSON object with a `results` array. The following example replays the intentionally broken candidate and exits `1`.

```bash
make agent-eval-fail
PYTHONPATH=src python3 -m mlops_readiness.agent_eval \
  --replay reports/agent-eval-fail.json --output reports/agent-replay.json
```

Include one row per case with its exact `id` and `input`, a string `answer`, an ordered `calls` array, and nonnegative integer `tokens` and `cost_microusd`. Each call contains a `tool` name, an `arguments` object, integer `latency_ms` and either a string `result` or a string `error`. For example, a successful call looks like this.

```json
{"tool":"latest_release","arguments":{"service":"checkout"},"latency_ms":30,"result":"r42"}
```

Replay skips the assistant and tools. It sums call durations and scores the trace against the selected cases, ignoring saved verdicts and expectations. Token usage and cost are supplied by the recording. Use matching units and budgets. Remove sensitive values before exporting traces, since reports include prompts, arguments and results.

## Why this is useful

This project demonstrates how QA automation skills map directly to MLOps work:

- versioned acceptance/eval cases for model behavior
- deterministic checks for text and structured JSON outputs
- a model provider boundary that can be replaced by a real model or API
- deployment-readiness thresholds with CI-friendly exit codes
- machine-readable reports for debugging and audit evidence

## Project structure

```text
mlops-artifact/
├── .github/workflows/tests.yml       # CI example: offline verification
├── config/readiness.example.json     # repeatable eval run config
├── data/agent_cases.jsonl            # release assistant requests, expected calls and budgets
├── data/agent_baseline.json          # saved reference metrics
├── data/agent_resilience.jsonl       # faults and expected recovery behavior
├── data/agent_resilience_baseline.json
├── data/sample_cases.jsonl           # deterministic eval fixtures
├── docs/architecture.md              # concise architecture notes
├── docs/reviewer-checklist.md        # portfolio/reviewer checklist
├── reports/                          # generated and review reports
├── src/mlops_readiness/
│   ├── agent_workflow.py             # local release assistant and simulated tools
│   ├── agent_eval.py                 # workflow scoring, regression gate and CLI
│   ├── agent_replay.py               # recorded tool calls and usage
│   ├── agent_report.py               # standalone HTML rendering
│   ├── cases.py                      # JSONL eval case loading/validation
│   ├── metrics.py                    # assertions, summaries, readiness gate
│   ├── providers.py                  # local deterministic providers
│   └── runner.py                     # CLI runner
├── tests/                            # readiness, agent gate and CLI tests
├── Makefile
├── PORTFOLIO_BRIEF.md
└── pyproject.toml
```

## Quick start

From this directory:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
```

Run the passing readiness gate:

```bash
make eval
```

This writes `reports/readiness-report.json` and exits `0` when the readiness threshold is met.

Run all offline verification steps:

```bash
make verify
```

Expected behavior:

- unit tests pass
- `rule-based` provider passes the readiness gate
- config-driven eval works
- weak `echo` provider is blocked with exit `1` in the intentional failure demo
- the standard agent passes and the regressed agent is blocked with exit `1`

## Direct CLI usage

```bash
PYTHONPATH=src python -m mlops_readiness.runner \
  --cases data/sample_cases.jsonl \
  --model rule-based \
  --min-pass-rate 1.0 \
  --output reports/readiness-report.json
```

Run from config:

```bash
PYTHONPATH=src python -m mlops_readiness.runner --config config/readiness.example.json
```

Demonstrate a blocked gate:

```bash
PYTHONPATH=src python -m mlops_readiness.runner --model echo --min-pass-rate 0.8
```

## Tests

```bash
make test
# or
PYTHONPATH=src python -m unittest discover -s tests -v
```

## Adapting to a real model or API

1. Add a provider in `src/mlops_readiness/providers.py` with a `predict(text: str) -> str` method and a `name`.
2. Register it in `get_model()`.
3. Add representative JSONL cases in `data/sample_cases.jsonl` or a new file.
4. Tune `--min-pass-rate` or `config/readiness.example.json` for your release gate.
5. Keep secrets out of the repo; use environment variables or CI secret stores for real endpoints.

## Portfolio next steps

- Add a small local FastAPI inference endpoint and evaluate it through the same provider boundary.
- Expand cases by risk area: support, privacy, JSON contracts, safety, and edge cases.
