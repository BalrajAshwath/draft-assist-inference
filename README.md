# Draft Assist / DigitalOcean Serverless Inference -- measurement repo

Evidence and code for the recommendation in `docs/RECOMMENDATION.md`, written
for the DigitalOcean FDE take-home exercise (Larkfield / Draft Assist / Kimi
K2.6). Read `docs/ASSUMPTIONS.md` first -- it explains *why* the measurements
below are shaped the way they are, and documents the two empirical findings
(reasoning-token failure mode, rolling-window rate limit) that changed the
recommendation from what a naive read of the brief would have produced.

## Status: run against the live API

This harness was written in a sandboxed environment with no network access
to `inference.do-ai.run`, then run for real from a machine with internet
access and a valid model access key. Every file in `results/` is a real,
unedited output of the commands below -- nothing in this repo is simulated
data used as evidence. (The harness also has a `--dry-run` mode, used only
to validate control flow before the real run; its output is prefixed
`DRYRUN_` and was deleted before submission, not included here.)

**Key finding that isn't optional context: Kimi K2.6 is a reasoning model.**
By default it burns its `max_tokens` budget on invisible chain-of-thought
before writing any visible output, which means a naive integration with a
short output budget (matching Marcus's "a paragraph or two") gets back an
**empty draft**, 100% of the time in a 12-request sample
(`results/single_default_20260823T050527Z.jsonl`,
`results/single_default_FULL60_20260823T045507Z.jsonl`). All of the
recommendation's real numbers use `reasoning_effort="none"`, which fixes
this. See `docs/ASSUMPTIONS.md` #5-6 and `docs/RECOMMENDATION.md`.

## Setup (5 minutes)

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt

# In DO control panel: Inference -> Manage -> Create model access key
# (scope it to Kimi K2.6; Member role can do this)
export DO_MODEL_ACCESS_KEY=your_key_here
```

## Step 1 -- confirm the model slug and platform behavior (don't assume)

```bash
cd harness
python3 run_benchmark.py discover
```

Confirms the exact model identifier for Kimi K2.6 on this account/tier
before spending any request budget on the wrong slug. On this account, the
available Kimi slugs were `kimi-k2.5`, `kimi-k2.6`, `kimi-k3` -- `kimi-k2.6`
matched exactly as specified in the brief.

## Step 2 -- baseline latency (concurrency = 1)

```bash
python3 run_benchmark.py single --workload ../workload/workload_v1.jsonl
# reasoning_effort defaults to "none" -- see the finding above for why.
# To reproduce the *broken* default-reasoning behavior instead:
#   python3 run_benchmark.py single --workload ../workload/workload_v1.jsonl --reasoning-effort default
```

60 sequential requests, streamed, recording both time-to-first-token and
full-completion time, plus token usage (including cached-token counts).
Writes `results/single_<mode>_<timestamp>.jsonl`.

## Step 3 -- concurrency ramp (the load test)

```bash
python3 run_benchmark.py concurrency \
    --workload ../workload/workload_v1.jsonl \
    --levels 1,2,5,10,15,20 --per-level 8

# Stress-test levels used in the recommendation to find the real ceiling
# (per-level must be >= level, or the burst never actually reaches that
# many simultaneous in-flight requests):
python3 run_benchmark.py concurrency --workload ../workload/workload_v1.jsonl --levels 40,60 --per-level 40
python3 run_benchmark.py concurrency --workload ../workload/workload_v1.jsonl --levels 80,120 --per-level 80
```

Runs batches of N requests at each concurrency level, reports p50/p95 and
error rate per level. This is the evidence for "what happens when we
double" and for checking the CTO's "just turn up the concurrency" claim
directly (see ASSUMPTIONS.md #4 and #6). Zero errors were observed even at
120 simultaneous requests (~12.5 req/s achieved), which is above the
documented "10 req/s" Tier 4 figure -- see ASSUMPTIONS.md #6 for why.

## Step 4 -- cost model

```bash
cd ../analysis
python3 cost_model.py --results ../results/single_none_20260823T050412Z.jsonl
```

Projects monthly cost at Marcus's stated volume (30,000 req/day, adjustable
via `--requests-per-day`) and at 2x, against the $4,000/month budget, using
actually-measured token counts and DigitalOcean's published Kimi K2.6
pricing. Also reports what caching is saving, since the style guide is
static and cache-eligible. Output: `results/cost_summary_single_none_20260823T050412Z.json`.

## Repo layout

```
docs/
  ASSUMPTIONS.md         -- how the vague brief became a measurable question,
                             plus the two empirical findings (reasoning-token
                             failure, rolling rate-limit window)
  RECOMMENDATION.md      -- the actual deliverable, written for Marcus
  REVIEW_PREP.md         -- private prep notes for the review session (not for submission)
workload/
  style_guide.py         -- synthetic tone-and-style guide (sent with every request)
  generate_workload.py   -- builds workload_v1.jsonl (60 synthetic ticket threads)
harness/
  client.py              -- OpenAI-compatible client + timing/reasoning-detection logic
  run_benchmark.py       -- discover / single / concurrency CLI
analysis/
  cost_model.py           -- turns measured token usage into $/month projections
results/
  single_none_*.jsonl              -- baseline latency, reasoning disabled (the real recommendation numbers)
  single_default_*.jsonl           -- baseline latency, default config (documents the empty-draft failure)
  concurrency_none_*.jsonl         -- concurrency ramp, reasoning disabled, 4 separate runs
                                       (1-20 primary ramp; 40-60 and 80-120 stress tests)
  cost_summary_single_none_*.json  -- cost_model.py output
```

## Reproducibility

`workload_v1.jsonl` is deterministic (seed=42) -- regenerate it with:

```bash
cd workload && python3 generate_workload.py --n 60 --seed 42 --out workload_v1.jsonl
```

Every number in `docs/RECOMMENDATION.md` traces back to a specific
`results/*.jsonl` file produced by the commands above, run against the real
API on 23 August 2026. Re-running will land in the same neighborhood but not
identical numbers -- inference latency on shared infrastructure varies run
to run; that variance is itself discussed in the recommendation's confidence
section.
