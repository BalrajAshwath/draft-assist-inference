#!/usr/bin/env python3
"""
Turns measured token usage into a monthly cost projection, and checks it
against Marcus's $4,000/month budget at 1x and 2x his stated volume.

Pricing constants below are DigitalOcean's published Serverless Inference
prices for Kimi K2.6 as of Aug 2026 (source: docs.digitalocean.com/products/
inference/details/pricing/). These are NOT measured -- they're looked up --
and are kept as named constants specifically so they're easy to check against
the current pricing page and update if DO changes them before the review.

Volume assumptions come from docs/ASSUMPTIONS.md #2 and are passed in as
CLI args (with those defaults) rather than hardcoded, so a different set of
assumptions can be tried without editing this file.

Usage:
    python cost_model.py --results ../results/single_<timestamp>.jsonl
    python cost_model.py --results ../results/single_<timestamp>.jsonl \\
        --requests-per-day 30000 --days-per-month 30
"""
import argparse
import json
import statistics
from pathlib import Path

# --- DigitalOcean Serverless Inference pricing: Kimi K2.6 -----------------
# $ per 1,000,000 tokens. Source: docs.digitalocean.com/products/inference/
# details/pricing/ (checked 2026-08-23). RE-CHECK before the review session
# in case pricing has changed.
PRICE_INPUT_PER_M = 0.95
PRICE_OUTPUT_PER_M = 4.00
PRICE_CACHED_INPUT_PER_M = 0.19


def load_results(path: str) -> list[dict]:
    with open(path) as f:
        return [json.loads(line) for line in f]


def per_request_cost(prompt_tokens: int, completion_tokens: int, cached_tokens: int | None) -> float:
    cached = cached_tokens or 0
    uncached_input = max(0, prompt_tokens - cached)
    cost = (
        uncached_input * PRICE_INPUT_PER_M
        + cached * PRICE_CACHED_INPUT_PER_M
        + completion_tokens * PRICE_OUTPUT_PER_M
    ) / 1_000_000
    return cost


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--results", required=True, help="path to a `single` mode results JSONL (real run, not DRYRUN)")
    ap.add_argument("--requests-per-day", type=float, default=30_000,
                     help="from ASSUMPTIONS.md: 10,000 DAU x 3 requests/user/day")
    ap.add_argument("--days-per-month", type=float, default=30.0)
    ap.add_argument("--budget-per-month", type=float, default=4000.0)
    args = ap.parse_args()

    if "DRYRUN" in args.results:
        print("!! WARNING: this is simulated dry-run data, not a real measurement. "
              "Do not use this output in the recommendation. !!\n")

    rows = load_results(args.results)
    ok = [r for r in rows if r.get("ok") and r.get("prompt_tokens") and r.get("completion_tokens")]
    if not ok:
        raise SystemExit(f"No successful, usage-tagged rows in {args.results} -- nothing to cost.")

    costs = [per_request_cost(r["prompt_tokens"], r["completion_tokens"], r.get("cached_tokens")) for r in ok]
    prompt_toks = [r["prompt_tokens"] for r in ok]
    completion_toks = [r["completion_tokens"] for r in ok]
    cached_toks = [r.get("cached_tokens") or 0 for r in ok]
    cache_hit_rate = (sum(cached_toks) / sum(prompt_toks)) if sum(prompt_toks) else 0.0

    mean_cost = statistics.mean(costs)
    median_cost = statistics.median(costs)

    monthly_requests_1x = args.requests_per_day * args.days_per_month
    monthly_requests_2x = monthly_requests_1x * 2

    monthly_cost_1x = mean_cost * monthly_requests_1x
    monthly_cost_2x = mean_cost * monthly_requests_2x

    print(f"Requests costed: {len(ok)} (of {len(rows)} rows in file)")
    print(f"Mean prompt_tokens: {statistics.mean(prompt_toks):.0f}  "
          f"mean completion_tokens: {statistics.mean(completion_toks):.0f}")
    print(f"Observed cache hit rate (cached_tokens / prompt_tokens): {cache_hit_rate:.1%}")
    print(f"Per-request cost: mean=${mean_cost:.5f}  median=${median_cost:.5f}")
    print()
    print(f"Assumed volume: {args.requests_per_day:,.0f} req/day x {args.days_per_month:.0f} days "
          f"= {monthly_requests_1x:,.0f} req/month")
    print(f"Projected monthly cost at 1x volume: ${monthly_cost_1x:,.2f}  "
          f"({'WITHIN' if monthly_cost_1x <= args.budget_per_month else 'OVER'} the "
          f"${args.budget_per_month:,.0f}/mo budget)")
    print(f"Projected monthly cost at 2x volume: ${monthly_cost_2x:,.2f}  "
          f"({'WITHIN' if monthly_cost_2x <= args.budget_per_month else 'OVER'} the "
          f"${args.budget_per_month:,.0f}/mo budget)")

    # Also report cost WITHOUT caching, to show how much caching is actually buying --
    # useful for the "what would you do before Oct 14" section.
    costs_no_cache = [per_request_cost(r["prompt_tokens"], r["completion_tokens"], 0) for r in ok]
    mean_cost_no_cache = statistics.mean(costs_no_cache)
    monthly_no_cache_1x = mean_cost_no_cache * monthly_requests_1x
    print(f"\nFor comparison, cost at 1x volume WITHOUT prompt caching: ${monthly_no_cache_1x:,.2f} "
          f"(caching saves ${monthly_no_cache_1x - monthly_cost_1x:,.2f}/mo at this volume, "
          f"~{(1 - monthly_cost_1x/monthly_no_cache_1x):.0%})")

    out = {
        "source_file": args.results,
        "n_requests_costed": len(ok),
        "mean_prompt_tokens": statistics.mean(prompt_toks),
        "mean_completion_tokens": statistics.mean(completion_toks),
        "cache_hit_rate": cache_hit_rate,
        "mean_cost_per_request_usd": mean_cost,
        "median_cost_per_request_usd": median_cost,
        "assumed_requests_per_day": args.requests_per_day,
        "assumed_days_per_month": args.days_per_month,
        "monthly_cost_1x_usd": monthly_cost_1x,
        "monthly_cost_2x_usd": monthly_cost_2x,
        "budget_usd": args.budget_per_month,
        "monthly_cost_1x_no_caching_usd": monthly_no_cache_1x,
    }
    out_path = Path(args.results).with_suffix("").name
    out_path = Path(__file__).parent.parent / "results" / f"cost_summary_{out_path}.json"
    out_path.write_text(json.dumps(out, indent=2))
    print(f"\nWrote {out_path}")


if __name__ == "__main__":
    main()
