from __future__ import annotations

from html import escape

from mlops_readiness.agent_workflow import format_call


STYLE = """
* { box-sizing:border-box }
body { margin:0; color:#172f46; background:#fff; font:16px/1.5 system-ui,sans-serif;
       font-variant-numeric:tabular-nums }
main { max-width:1020px; margin:auto; padding:3rem 4% }
header, h2 { display:flex; align-items:center; justify-content:space-between; gap:1rem }
h1 { margin:0; font-size:clamp(1.7rem,4vw,2.4rem); line-height:1.15; letter-spacing:-.04em }
h2 { font-size:1.35rem; margin:2rem 0 .75rem }
p, small { color:#465f74; font-size:.9rem; font-weight:400; margin:.5rem 0 }
.pass { color:#006451; background:#e2f6ee }
.fail { color:#a41f39; background:#ffebed }
strong { display:inline-block; padding:.15rem .55rem; border-radius:.35rem; font-size:.8rem }
header strong { padding:.45rem 1rem; font-size:1.15rem }
.scroll { overflow:auto }
table { width:100%; border-collapse:collapse; text-align:right; white-space:nowrap; margin:1.5rem 0 .5rem }
th, td { padding:.85rem .75rem; border-bottom:1px solid #dce5eb }
th:first-child { text-align:left }
thead, .labels { background:#edf3f7; color:#3e586d; font-size:.85rem }
thead th, .labels { font-weight:600 }
.grid { display:grid; grid-template-columns: minmax(0,1fr) 15% 13% 14% 12%;
        text-align:right; align-items:center; padding:.8rem .75rem }
.grid > :first-child { text-align:left; overflow-wrap:anywhere }
summary { cursor:pointer; list-style:none }
summary::-webkit-details-marker { display:none }
summary:hover, details[open] { background:#f6f9fc }
summary b { font-weight:600 }
summary b::before { content:"▸"; color:#225da1; display:inline-block; width:1.3rem }
details[open] summary b::before { content:"▾" }
details { border-bottom:1px solid #dce5eb }
.trace { padding:0 1rem .75rem 2rem; overflow-wrap:anywhere }
ol { padding-left:1.4rem; margin:.5rem 0 }
code { font-size:.88rem; white-space:pre-wrap }
.bar { display:block; height:5px; background:#dce5eb; margin-top:.3rem; border-radius:3px }
.bar i { display:block; height:100%; background:#3675b5; border-radius:3px }
.bad { color:#a41f39; font-weight:600 }
@media (max-width:700px) {
  main { padding:1.5rem 3% }
  header { gap:.4rem }
  .labels, thead { display:none }
  table, tbody { display:block }
  tr { display:grid; grid-template-columns:repeat(4,1fr); align-items:center;
       background:#edf3f7; border-bottom:1px solid #dce5eb }
  th, td { padding:.4rem .1rem; text-align:center; font-size:clamp(.75rem,3.5vw,.9rem); border:0 }
  th { grid-column:1/4; padding-left:.6rem; font-size:.95rem }
  td:last-child { grid-column:4; grid-row:1; text-align:right; padding-right:.6rem }
  td[data-label] { background:white }
  td[data-label]::before { display:block; content:attr(data-label); color:#465f74; font-size:.78rem }
  summary.grid { grid-template-columns:repeat(3,1fr); gap:.5rem; text-align:left; font-size:.9rem }
  summary > :first-child { grid-column:1/3 }
  summary > :last-child { grid-column:3; grid-row:1; text-align:right }
  summary > :nth-child(3)::before { content:"Tokens " }
  summary > :nth-child(4)::before { content:"Cost " }
  .trace { padding-left:.75rem }
}
"""


def _badge(passed: bool) -> str:
    return '<strong class="pass">PASS</strong>' if passed else '<strong class="fail">FAIL</strong>'


def _metrics(report: dict) -> str:
    gate = report["gate"]
    rows = []
    for key, title, unit, direction in (
        ("accuracy", "Accuracy", "%", "≥"),
        ("p95_latency_ms", "p95 latency", " ms", "≤"),
        ("cost_microusd", "Cost", " µUSD", "≤"),
    ):
        def value(number, delta=False):
            sign = "+" if delta and number > 0 else ""
            if key == "accuracy":
                return f"{sign}{number * 100:.2f}{' pp' if delta else unit}"
            return f"{sign}{number}{unit}"

        rows.append(f"""<tr><th scope="row">{title}</th>
<td data-label="Baseline">{value(report['baseline'][key])}</td>
<td data-label="Candidate">{value(report['summary'][key])}</td>
<td data-label="Delta">{value(gate['deltas'][key], True)}</td>
<td data-label="Limit">{direction} {value(gate['limits'][key])}</td>
<td>{_badge(key not in gate['failed_metrics'])}</td></tr>""")
    return "".join(rows)


def _case(result: dict, slowest: int) -> str:
    failed = [name for name, passed in result["checks"].items() if not passed]
    reason = f'<p class="bad">Checks failed for {", ".join(failed)}</p>' if failed else ""
    steps = "".join(
        f"<li><code>{escape(format_call(step))}</code> → {escape(step.get('error', step['result']))}"
        f" <small>({step['latency_ms']} ms)</small></li>" for step in result["calls"]
    )
    expected = " → ".join(
        escape(format_call(step)) + (f" [{escape(step['error'])}]" if "error" in step else "")
        for step in result["expected_calls"]
    )
    width = 100 * result["latency_ms"] / slowest
    return f"""<details{'' if result['passed'] else ' open'}>
<summary class="grid"><span><b>{escape(result['id'])}</b></span>
<span>{result['latency_ms']} ms<span class="bar"><i style="width:{width:.1f}%"></i></span></span>
<span>{result['tokens']} / {result['max_tokens']}</span>
<span>{result['cost_microusd']} / {result['max_cost_microusd']}</span>
<span>{_badge(result['passed'])}</span></summary>
<div class="trace">{reason}{escape(result['input'])}<ol>{steps}</ol>
<p>Expected <code>{expected}</code></p>
<p>Returned <b>{escape(result['answer'])}</b> (expected {escape(result['expected_answer'])})</p>
</div></details>"""


def render_html(report: dict) -> str:
    results = report["results"]
    passed = sum(result["passed"] for result in results)
    slowest = max(1, max(result["latency_ms"] for result in results))
    summary = report["summary"]
    source = "Latency and costs come from the recording." if report["candidate"] == "replay" else "Latency and costs are simulated."
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Agent regression gate | {escape(report['candidate'])}</title><style>{STYLE}</style></head>
<body><main><header><div><h1>Agent regression gate</h1>
<p>Release assistant, <b>{escape(report['candidate'])}</b> candidate</p></div>
{_badge(report['gate']['passed'])}</header>
<div class="scroll"><table aria-label="Regression checks">
<thead><tr><th>Metric</th><th>Baseline</th><th>Candidate</th><th>Delta</th><th>Limit</th><th>Result</th></tr></thead>
<tbody>{_metrics(report)}</tbody></table></div>
<p>Accuracy covers tools, arguments, expected errors and answers. The delta uses percentage points (pp).
Final answers alone scored {summary['answer_accuracy']:.2%}.</p>
<h2>Case results <small>{passed} of {len(results)} passed</small></h2>
<div class="grid labels"><span>Request</span><span>Latency</span><span>Tokens / max</span>
<span>Cost / max</span><span>Result</span></div>
{''.join(_case(result, slowest) for result in results)}
<p>{source} The run used {summary['tokens']} tokens.
Costs are in millionths of a US dollar (µUSD). Exceeding any case budget blocks the gate.</p>
</main></body></html>
"""
