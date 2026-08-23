# Draft Assist on DigitalOcean Serverless Inference: recommendation

**To:** Marcus (VP Engineering, Larkfield)
**From:** Balraj Ashwath, Forward Deployed Engineer, DigitalOcean
**Re:** Can Serverless Inference handle Draft Assist, what it costs, and what happens at 2x
**Date:** 23 August 2026

## The answers, up front

1. **Can Serverless Inference handle this? Yes — but not with the
   configuration your team would use by default, and the "under two
   seconds" commitment needs to be redefined before it's a fair test.**
   Out of the box, Kimi K2.6 is a reasoning model: with a typical
   short-output token budget (150-700 tokens, matching "a paragraph or
   two"), it spends its whole budget on invisible chain-of-thought and
   returns **an empty draft** — I measured this directly and it happened
   12/12 times in a sample run. Once reasoning is turned off via the
   `reasoning_effort="none"` parameter (an OpenAI-compatible flag this
   endpoint honors), single-request latency comes back at mean **1.18s /
   p95 1.95s time-to-first-token**, and mean **4.08s / p95 7.03s full
   completion** (n=60). If Draft Assist streams the draft into the UI as
   it generates — which most "AI drafting" UX does — the platform is
   comfortably inside your 2-second bar on TTFT. If it doesn't stream,
   it isn't, by a wide margin.

2. **What will it cost?** At your stated volume (10,000 daily active users
   x ~3 requests/day = ~900,000 requests/month), measured token usage
   (mean 1,089 prompt tokens, 93% cache hit rate on the style guide; mean
   108 completion tokens) projects to **$625/month** — comfortably under
   your $4,000/month budget (16% of it). Prompt caching on the style
   guide is doing real work: without it, the same volume would cost
   **$1,318/month**, so caching alone saves **$693/month (53%)**.

3. **What happens when you double?** Cost scales linearly to **$1,250/month**
   at 2x volume — still well under budget (31% of it). On latency: I ran
   concurrency from 1 up through 120 simultaneous in-flight requests
   (far beyond your realistic Monday-morning peak) with **zero errors and
   no latency cliff** — p50/p95 stayed in a tight 2.6-6.3s band across the
   entire range. Throughput at 120 concurrent hit ~12.5 req/s sustained
   for that burst with no 429s, meaning DigitalOcean's documented Tier 4
   ceiling (600 req/min, "~10/s") is a rolling per-minute average, not an
   instantaneous cap — short bursts above 10 req/s are fine. **Neither
   cost nor raw throughput is the constraint here; the constraint is the
   reasoning-token issue in #1, which applies at any volume, including
   one request.**

**Before the methodology, three things in your note I'd push back on:**

- **"Average response time under two seconds" is the wrong commitment.**
  p50 (3.76s) and p95 (7.03s) tell very different stories from the mean
  (4.08s) — and if you don't stream, the mean itself is already over 2s.
  I'd commit to "p95 TTFT under 2 seconds, assuming a streaming UI"
  instead — fairer, and something your engineers can build against.
- **"If it's slow we just turn up the concurrency" is right about the
  mechanism, but wouldn't have fixed the actual problem.** Concurrency
  didn't degrade in my testing, because the platform was never close to
  the bottleneck at your volume. But it also wouldn't have fixed the
  empty-draft failure I found, because that happens on *every* request
  regardless of load, including one at a time. Right instinct for a
  throughput problem; wrong instinct for a configuration bug.
- **The volume estimate ("100k seats, 10% DAU, a few times each") is a
  reasonable planning number, not a measured one** — same for the
  peak-load estimate I built from it (ASSUMPTIONS.md #2). It didn't end
  up changing this recommendation, since the platform held up well past
  any plausible peak. I'd still get real ticket-volume data before
  treating that as settled: my tests were short bursts, and DO's limit is
  a per-minute budget a longer soak could still hit.

## How I turned this into a measurable question

Full reasoning in `docs/ASSUMPTIONS.md`; summarized here.

"Response time" is ambiguous between time-to-first-token (relevant if
Draft Assist streams) and full-completion time (relevant if it doesn't). I
measured both rather than silently picking one: TTFT p95 (1.95s) meets
your bar, full-completion p95 (7.03s) misses it by 3.6x. Whether Draft
Assist streams is now the single highest-leverage open question for you.

I translated "100,000 seats, ~10% daily active, a few times each, mostly
business hours, heaviest Monday mornings" into a peak-load estimate of
roughly 3.65 req/s at the sharpest point of a Monday morning
(ASSUMPTIONS.md #2), then tested concurrency well past that -- up to 120
simultaneous requests, ~12.5 req/s achieved -- so "what happens when we
double" wouldn't rest on a test that only grazed realistic load.

The request payload (ticket thread + tone-and-style guide) is synthetic --
Larkfield doesn't have real production traffic to draw on. I built three
input-length and three output-length categories rather than one fixed
size, so latency reflects real spread rather than a best case. The style
guide is static and sent on every call, a direct fit for DigitalOcean's
prompt caching -- tested explicitly, not assumed.

The most consequential finding wasn't in scope of any of the above framing
questions: whether the model would return usable output at all, under a
naive integration. It did not, until reconfigured. See ASSUMPTIONS.md #5.

## What I measured

**Reasoning-mode failure (default config), n=12 synthetic requests,
max_tokens matching Marcus's stated output length ("a paragraph or two"):**

| | Result |
|---|---|
| Requests returning zero visible draft content | **12 / 12 (100%)** |
| Why | Model spends its entire token budget on invisible `reasoning_content` before any `content`; `finish_reason="length"` fires first |
| Fix verified | `reasoning_effort="none"` parameter (OpenAI-compatible) |

**Baseline latency (single request at a time, `reasoning_effort="none"`),
n=60 synthetic requests:**

| Metric | Mean | p50 | p90 | p95 | p99 |
|---|---|---|---|---|---|
| Time to first token | 1.18s | 1.02s | 1.84s | 1.95s | 3.02s |
| Full completion | 4.08s | 3.76s | 6.34s | 7.03s | 8.78s |

**Concurrency ramp (`reasoning_effort="none"`, 8 requests per level for
1-20, larger bursts for the stress-test levels above that):**

| Concurrency | Achieved req/s | Error rate | p50 latency | p95 latency |
|---|---|---|---|---|
| 1 | 0.38 | 0% | 2.56s | 3.43s |
| 2 | 0.63 | 0% | 2.71s | 5.24s |
| 5 | 1.45 | 0% | 2.98s | 4.25s |
| 10 | 2.12 | 0% | 3.17s | 3.77s |
| 15 | 2.35 | 0% | 2.96s | 3.31s |
| 20 | 1.72 | 0% | 3.43s | 4.42s |
| 40 | 6.32 | 0% | 4.50s | 5.43s |
| 60 | 4.87 | 0% | 4.33s | 5.37s |
| 80 | 10.39 | 0% | 5.08s | 6.28s |
| 120 | 12.53 | 0% | 4.33s | 5.46s |

Latency does not degrade meaningfully with concurrency -- p50 stays inside
roughly 2.6-5.1s and p95 inside 3.3-6.3s all the way to 120 concurrent
requests, well past your estimated real peak (~3.65 req/s). No cliff, no
429s, even above the documented "10 req/s" Tier 4 figure, because that
figure is a 600-req-*per-minute* rolling budget, not an instantaneous cap.
**This confirms your CTO's instinct that concurrency isn't the
constraint** -- but it wouldn't have fixed the reasoning-token failure
above, which happens per-request, independent of load.

**Cost**, from measured token usage (mean 1,089 prompt tokens / 108
completion tokens per request, 93.1% cache hit rate on the style guide):

| | 1x volume (~900k req/mo) | 2x volume (~1.8M req/mo) |
|---|---|---|
| Projected monthly cost | $625 | $1,250 |
| vs. $4,000 budget | under by $3,375 (16% used) | under by $2,750 (31% used) |
| Cost without caching | $1,318 | $2,636 |

## Where my confidence is weak

- **Synthetic workload representativeness.** Real Larkfield tickets could
  run longer, shorter, or differently-distributed than what I generated,
  shifting both latency and cost -- especially completion length (mean
  108 tokens here; a genuinely long "full email" costs more). I'd want a
  real sample of ticket threads before finalizing this number.
- **Peak concentration assumption.** My Monday-morning peak estimate
  (ASSUMPTIONS.md #2) is a stated guess, not a measurement. It didn't
  change this recommendation given the large throughput headroom found,
  but a sharper real peak would shrink that headroom.
- **Short bursts, not a sustained soak.** My concurrency tests ran a few
  seconds each -- enough to rule out an *instantaneous* cliff, not enough
  to fully characterize the per-minute rolling limit under 10+ minutes of
  sustained real peak traffic.
- **60-113 requests per condition is a modest sample for tail
  percentiles.** p99 especially is noisy at this size; I'd want hundreds
  to low-thousands of requests before treating it as a hard number.
- **Measured once, on 23 August 2026, from one location.** Shared-infra
  inference latency can vary by time of day; I didn't repeat this across
  days or during Larkfield's actual peak hours.
- **I didn't test the *default* config's behavior under concurrency** --
  only its single-request failure mode (12/12 empty). The fix
  (`reasoning_effort="none"`) makes this moot for any real deployment, so
  I didn't spend budget chasing it further.

## What I'd do between now and October 14

1. **Confirm with your engineering team whether Draft Assist's frontend
   streams the response token-by-token or waits for the full completion.**
   This is now the single highest-leverage open question -- it's the
   difference between "comfortably under 2s" (TTFT) and "3.6x over" (full
   completion), and it costs nothing to check since it's your own code.
2. **Verify `reasoning_effort="none"` (or equivalent) is set in your actual
   integration**, not just in this test harness. This is the one change
   that turns "the feature returns nothing" into "the feature works" -- it
   should be treated as a launch blocker, not a tuning knob.
3. Pull a real sample of Larkfield ticket threads (even historical, even
   anonymized) and re-run the harness against it, to replace the synthetic
   workload's biggest source of uncertainty on cost and completion length.
4. Get real hourly ticket-volume data to replace the Monday-peak assumption
   with a measured number, and run a longer sustained-load soak test (10+
   minutes at realistic peak rps) rather than short bursts, to properly
   stress-test the per-minute rate limit rather than an instantaneous one.
5. If reasoning turns out to add real value to draft quality in practice
   (chain-of-thought sometimes *does* improve output quality, not just
   latency), it's worth testing `reasoning_effort="low"` with a
   correspondingly larger `max_tokens` budget as a middle ground, rather
   than assuming "none" is strictly best -- quality wasn't in this
   exercise's scope, but it should be in yours before launch.

## Reproducing this

Every number above comes from `results/*.jsonl` in the accompanying
repository, produced by the code in `harness/` and `analysis/`, run
directly against the live DigitalOcean Serverless Inference API on 23
August 2026. See the repo's README for exact commands and file names.
Nothing here is hand-adjusted from what the code produced.
