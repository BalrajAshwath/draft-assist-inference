# Review-session prep (NOT for submission)

This file is for you, not for DigitalOcean. Delete it or leave it out of
whatever you actually send — it's a cheat sheet for the ~1hr live session
where they play Marcus and his CTO and push on your numbers. Read this
end-to-end once before the call; it's written so 15-20 minutes gets you to
"I can defend every line," not just "I skimmed it."

## The one thing to internalize before anything else

They told you directly what they're grading: not the numbers, the
*judgment*. Every section below maps to a decision point where a different
person could have made a different reasonable call. If they ask "why did
you do X and not Y," the honest answer is almost always in ASSUMPTIONS.md —
go re-read your own reasoning there, in your own words, before the call.

## Judgment calls you made (and why) — be ready to restate each in one breath

0. **(Add this first, it's the headline.) Finding that Kimi K2.6 silently
   returns empty drafts under the config a naive integration would use.**
   This wasn't something you went looking for — it fell out of the very
   first real run (`ttft` was `None` for all 60 requests; investigating why
   led to discovering `reasoning_content` was consuming the entire
   `max_tokens` budget before any visible `content`). Be ready to walk the
   causal chain out loud: reasoning model → invisible chain-of-thought
   tokens counted against `max_tokens` → short output budget (matching
   Marcus's own "a paragraph or two") → budget exhausted before real
   content starts → `finish_reason="length"` → empty draft, 100% of the
   time in your sample. Then the fix: `reasoning_effort="none"`, found by
   testing several candidate parameter names empirically rather than
   guessing one. If asked "how did you know to test that" — honest answer:
   OpenAI's reasoning-model API convention, tried first because it's the
   most standard; you also verified `chat_template_kwargs.thinking=False`
   works as a fallback, in case `reasoning_effort` isn't honored by every
   client library the same way.

1. **Percentile over average.** Marcus said "average," you're reporting p95
   as the number that matters. Be ready to explain *why* an average is a bad
   SLA metric in one sentence: it hides exactly the tail latency that
   produces visible complaints. If pushed — "what if I want the average
   anyway" — the honest answer is: report both, but don't let the average be
   the thing you promise externally.

2. **TTFT vs. full-completion.** You measured both because the brief didn't
   say whether Draft Assist streams. If they say "we don't stream" — that's
   fine, say full-completion latency is then the number that matters, and
   pivot to: "which is also why I'd recommend you start streaming, here's
   the gap between the two numbers." If they say "we do stream" — TTFT is
   your headline number.

3. **The volume model (10,000 DAU x 3/day, Monday-peak concentration).**
   This is the softest number in the whole exercise and you should say so
   unprompted, not wait to be caught. If pushed on "why 3 requests, why not
   5" — the honest answer is "there's no data to pin it down tighter than
   'a few,' so I picked a central estimate and it's exactly the kind of
   thing I'd confirm with real usage data before finalizing a launch
   decision." That's a fine answer. "I made it up and didn't think about it"
   is not — but you didn't do that, so don't undersell it under pressure.

4. **Concurrency ramp test design (levels, requests per level).** Be ready
   to say why you chose the levels you chose (bracketing the Tier 4 10rps
   ceiling) and why 8 requests/level rather than more — the honest answer
   there is time-boxing (the brief itself says 4-5 hours is enough), and
   that a real launch decision would want a longer soak, which you say
   explicitly in the write-up's confidence section.

5. **Prompt caching.** You tested it because the style guide is static and
   it's a real cost lever, not because it was asked for. Know the actual
   savings number cold (from cost_summary_*.json) and be ready to explain
   the mechanism in one sentence: repeated prefix tokens are billed at a
   fraction of the standard input price.

6. **Pushing back on "just turn up the concurrency."** Your data: latency
   held flat (p50 ~2.6-5.1s, p95 ~3.3-6.3s) all the way to 120 simultaneous
   requests, ~12.5 req/s achieved, zero errors — well past the documented
   "10 req/s" Tier 4 figure, and well past Larkfield's estimated real peak
   (~3.65 req/s). So: the CTO's instinct about concurrency and throughput
   was *right*, and you should say that plainly, not hedge it away. The
   pushback is narrower and sharper than "concurrency doesn't work": it's
   that concurrency was never the actual constraint, so "turn up the
   concurrency" is solving a problem that doesn't exist here while missing
   the one that does (the reasoning-token empty-draft failure, which
   happens identically at concurrency 1 or 120). If pushed with "so was I
   right or wrong" — right about the mechanism, but the fix he offered
   doesn't address the failure you actually found.

## Questions they are likely to ask, and how to answer honestly

- **"What would your numbers look like at 5x, not 2x?"** Cost: linear, so
  ~$3,125/month — still under the $4,000 budget, barely, and any workload
  drift (longer completions than measured) could push it over; that's the
  first place I'd re-check before committing to 5x. Latency: you tested up
  to 120 concurrent (~12.5 req/s, roughly 4x the estimated 2x-volume peak,
  or ~34x the 1x peak of 3.65 req/s) with zero degradation — so there's
  real headroom, but your test bursts were seconds long, not a sustained
  soak, and DO's rate limit is a per-*minute* budget. Don't claim 5x is
  proven fine; say the short-burst evidence is encouraging and a longer
  soak test is the specific next step to actually clear it.

- **"You found the model returns empty output by default — how confident
  are you that `reasoning_effort='none'` is the right fix, versus just a
  fix?"** Be honest here: you verified it eliminates the failure and
  produces fast, real drafts, but you did not evaluate whether *disabling*
  reasoning costs anything in draft *quality* — that was out of scope for
  a latency/cost exercise. Say plainly that "none" is the right fix for
  the problem you were asked to solve (speed, cost, reliability of getting
  any output at all) and that quality is a separate, real question
  Larkfield should answer before launch, not something you silently
  assumed away.

- **"How much of what you measured would you bet a launch on?"** This is
  the "confidence" question from the brief, asked directly. Don't hedge
  everything equally — say plainly which numbers you trust (baseline
  latency, probably) and which you don't (the volume/peak model, the exact
  p99 given small sample size), and why the difference.

- **"Your workload is synthetic — why should I believe any of this
  transfers to our real tickets?"** Be honest: length distribution and
  topic mix could differ from real Larkfield traffic; what *should*
  transfer is the qualitative finding (e.g. whether concurrency helps or
  hurts, whether caching saves real money), because those are about the
  platform's behavior, not the specific content. The absolute latency/cost
  numbers are more sensitive to workload realism than the shape of the
  findings is.

- **"Why Kimi K2.6 and not [some other model]?"** Not your call — the brief
  fixed the model. If they're testing whether you'd push back on a bad
  constraint: you wouldn't argue model choice here because it was
  explicitly out of scope, but you'd flag it as an open question if a real
  customer asked you to justify the model itself.

- **"What's the one thing you'd measure next if you had another day?"**
  Have a real answer ready, not a generic one. Strong candidates based on
  what's actually weak in this analysis: (a) a longer concurrency soak
  focused right around wherever the ramp test first showed stress, (b) real
  ticket data instead of synthetic, (c) latency variance across time of day
  rather than a single measurement window.

## Tone notes for the room

They explicitly said "come prepared to disagree with us." Don't soften the
two pushback points (average-vs-p95, concurrency-doesn't-fix-latency) if
they push back on your pushback — that's them testing whether you'll fold.
Restate the reasoning, don't just repeat the conclusion louder.

If a number comes up that you don't remember exactly, it is completely fine
to say "let me pull that up" and open the results file live — that's
consistent with "reproducible," and far better than guessing a number wrong
in the room.
