# Framing this as a measurable question

Marcus asked three things: can Serverless Inference handle this, what will it cost,
and what happens when we double. Each of those needs to be translated before it can
be measured. This document is that translation, written down so it can be checked,
argued with, and defended.

## 1. What does "response time" actually mean here?

Marcus's number — "average response time under two seconds" — is underspecified in
two ways that matter.

**(a) Average vs. tail.** A mean can hide a lot. If 95% of requests come back in
1.2s and 5% take 6s, the average can still land under 2s while one in twenty agents
has a visibly broken experience. For a UX commitment, the metric that predicts
complaints is a high percentile (p95 or p99), not the mean. I'm reporting mean,
p50, p90, p95, and p99, and I'm treating p95 — not the mean — as the number that
should anchor a launch decision. **This is a place I'm pushing back on Marcus's
framing, not just answering his question as asked.**

**(b) Time-to-first-token vs. full completion.** Draft Assist is a UI: an agent
clicks "Draft reply" and gets text back into an editable box. Two very different
things could be meant by "response time":
  - **Full completion latency**: time until the entire draft (paragraph or two,
    occasionally a full email) has been generated.
  - **Time to first token (TTFT)**: time until the first token arrives, which is
    what matters if the UI streams the draft in as it's generated (most modern
    "AI drafting" UX does this, because it makes the wait feel shorter even when
    total generation time is unchanged).

Marcus's note doesn't say whether Draft Assist streams. This is exactly the kind
of unstated assumption the brief warns about, so: **I'm measuring both**, and I'm
flagging in the recommendation that this is a question for Marcus, not something
I should have silently picked an answer to. If they don't stream today, streaming
is probably the single highest-leverage UX change available to them, independent
of anything DigitalOcean does.

## 2. Turning the workload description into numbers

Given: ~100,000 seats, ~10% daily active on Draft Assist, "a few times each,"
mostly business hours, heaviest Monday mornings.

Stated assumptions (each is a place I picked a number where Marcus didn't give one):

- **"A few times each" → 3 requests/user/day** (central estimate; "a few"
  could reasonably mean anywhere from 1 to 6, and I don't have data to pin
  it tighter — flagged here rather than hidden behind a single number).
- **10,000 DAU × 3 = 30,000 requests/day**, all synthetic in this exercise.
- **"Business hours" → 9 hours/day, 5 days/week.** Uniform spread would be
  30,000 / 9h / 3600s ≈ 0.9 req/s average — but that number is close to useless
  for capacity planning, because Marcus already told us it's not uniform:
  "heaviest Monday mornings."
- **Monday-morning peak concentration**: I assume Monday carries 25% of weekly
  volume (vs. an even 20% baseline for a 5-day week) and that half of Monday's
  volume lands in a 2-hour opening window. That's a real assumption, not a
  measurement — it's not in Marcus's note, and Larkfield's actual support-ticket
  seasonality could easily be sharper or flatter than this. I'm stating it because
  the peak-to-average ratio it implies is the number that actually determines
  whether DigitalOcean's rate limits are ever in play at all.
  - Monday volume: 30,000/day × 7 days/week × 0.25 ÷ 1 day = 52,500 req on Monday
    (using 7-day week total = 30,000×7 = 210,000; Monday = 25% = 52,500).
  - Half of that (26,250 req) in a 2-hour window = 3.65 req/s sustained — about
    10.5x the 24-hour uniform average (0.35 req/s), or ~3.9x the 9-hour
    business-day average (0.93 req/s). I originally planned to test concurrency
    only up to where this peak estimate would meet DigitalOcean's Tier 4 rate
    limit (~10 req/s); once real API access was available I tested well past
    that instead (up to 120 concurrent, ~12.5 req/s achieved) so the ceiling
    claim would be measured, not inferred from the estimate alone — see #6.
- **This estimate is soft.** I'd want real ticket-volume timeseries from Larkfield's
  existing support tooling before committing a number to Marcus's CTO. That's in
  the "what I'd do before Oct 14" section of the recommendation.

## 3. Request shape (what's actually in the payload)

- **Input**: last 3-4 ticket messages (I generate short/medium/long variants,
  since Marcus said "sometimes a long one") + a static tone-and-style guide
  (~2 pages, ~900 words ≈ 1,200 tokens) sent with *every* request.
- **Output**: "a paragraph or two, occasionally a full email" → I generate a
  target-length distribution (short/medium/long) rather than a single number,
  because output length directly drives both latency and cost, and a single
  synthetic length would understate the spread.
- **The style guide is static and repeated on every call.** That's a direct match
  for DigitalOcean's prompt caching (cached input tokens are priced at ~20% of
  standard input on Kimi K2.6: $0.19 vs $0.95 per 1M tokens). I'm testing cached
  vs. uncached explicitly, because it's probably the single biggest cost lever
  available and it costs nothing to test.

## 4. On the CTO's "just turn up the concurrency" line

This is worth stating plainly because I think it's wrong, and the brief invites
disagreement: **raising concurrency does not reduce per-request latency.** It
raises throughput (requests/second the system can absorb). If Serverless
Inference's *per-request* latency is too slow, sending more requests at once
doesn't fix that — it can make it worse, if the service queues or throttles
under load. The concurrency ramp test in the harness exists specifically to
check whether p95 latency holds steady, degrades gracefully, or falls off a
cliff as concurrent load rises toward the Tier 4 ceiling (10 req/s). Whichever
of those it is is itself part of the answer to "can it handle this," and it's
an empirical question, not something to assert either way.

## 5. Kimi K2.6 is a reasoning model — found empirically, not assumed

This was the single biggest thing the brief's "establish rather than assume"
warning was pointing at, and it wasn't visible until real requests were sent.

Kimi K2.6 streams an invisible `reasoning_content` field (chain-of-thought)
*before* any user-visible `content`. With the default configuration (no
`reasoning_effort` parameter) and `max_tokens` sized for "a paragraph or two"
(150-700, matching Marcus's description of the output), **100% of a 12-request
sample returned zero visible content** — the model spent the entire token
budget on invisible reasoning and hit `finish_reason="length"` before writing
a single character of the actual draft. This is not a slow response; it is a
silently broken one. An agent would click "Draft reply" and get nothing.

I found and verified a fix empirically: `reasoning_effort="none"` is an
OpenAI-compatible parameter this endpoint honors (I also confirmed
`chat_template_kwargs.thinking=False` works, but `reasoning_effort` is the
one I standardized on since it maps to a documented OpenAI-SDK convention
rather than a vendor-specific extra_body hack). With it set, the same
workload returns real drafts, fast: mean TTFT 1.18s, and reasoning-tied
completion-token consumption drops from ~1,780 tokens (in an uncapped test)
to under 110 on average.

**This is arguably the most important finding in this exercise** — more
consequential than the raw latency number, because it changes "is this fast
enough" into "is this configured correctly." All benchmark numbers in this
recommendation use `reasoning_effort="none"`. The default-reasoning failure
mode is measured and reported separately as its own finding, not folded into
or hidden behind the "corrected" numbers.

## 6. The Tier 4 rate limit is a rolling average, not an instantaneous cap

DigitalOcean's docs state Tier 4 = 600 requests/minute (~10 req/s). I tested
this literally: bursts of 80 and 120 simultaneous requests sustained 10.4 and
12.5 req/s respectively for several seconds with zero errors and zero
latency degradation. That means the limit is enforced as a rolling per-minute
budget, not an instantaneous per-second ceiling — short bursts above 10 req/s
are fine as long as the *per-minute* total doesn't cross 600. This matters
for Marcus's "what happens when we double": a sharp few-second spike (e.g.
several agents clicking "Draft reply" within the same moment on Monday
morning) is not, by itself, something this measurement shows would fail —
what would matter is *sustained* per-minute volume, which I did not test long
enough to fully characterize (see confidence section in the recommendation).

## 7. What I am *not* trying to establish

Per the brief's own scope note: this is not a model-selection exercise (Kimi
K2.6 is fixed), and it's not meant to consume a full day on workload realism.
The synthetic ticket threads and style guide are illustrative, not a scrape of
real Larkfield data (which doesn't exist — Larkfield is fictional). Whether
synthetic tickets are representative enough for Marcus to act on is itself an
honesty question I address directly in the write-up's confidence section,
rather than pretending synthetic data is equivalent to production traffic.
