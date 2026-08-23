#!/usr/bin/env python3
"""
Benchmark harness for Marcus's three questions (see docs/ASSUMPTIONS.md for
how each mode below maps back to those questions).

Modes:
  discover     Confirm the real model slug / availability on this account+tier.
               ("establish rather than assume" -- per the brief.)
  single       Sequential pass through the workload at concurrency=1. This is
               the "can a single request meet the bar" baseline -- necessary
               but NOT sufficient to answer "can it handle this," since it
               says nothing about behavior under Larkfield's actual load.
  concurrency  Ramp test: fixed request batches at increasing concurrency
               (default 1,2,5,10,15,20), to see how p50/p95/error-rate move
               as load rises toward the Tier 4 ceiling (600 rpm = 10 rps).
               This is what actually tests the CTO's "just turn up the
               concurrency" claim, and what "what happens when we double"
               needs as evidence.

All modes write raw, timestamped JSONL to results/ -- one line per request,
nothing aggregated away -- so every number in the write-up traces back to a
specific line here.

Usage:
    export DO_MODEL_ACCESS_KEY=your_key_here
    python run_benchmark.py discover
    python run_benchmark.py single --workload ../workload/workload_v1.jsonl
    python run_benchmark.py concurrency --workload ../workload/workload_v1.jsonl \\
        --levels 1,2,5,10,15,20 --per-level 8

    # to sanity-check the harness itself without hitting the network:
    python run_benchmark.py single --dry-run
    python run_benchmark.py concurrency --dry-run
"""
import argparse
import concurrent.futures as cf
import dataclasses
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from client import (  # noqa: E402
    DEFAULT_MODEL,
    DummyClient,
    RequestResult,
    list_models,
    make_real_client,
    run_one_dry,
    run_one_streaming,
)

RESULTS_DIR = Path(__file__).parent.parent / "results"
RESULTS_DIR.mkdir(exist_ok=True)


def load_workload(path: str) -> list[dict]:
    with open(path) as f:
        return [json.loads(line) for line in f]


def write_results(results: list[RequestResult], name: str) -> Path:
    ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    out_path = RESULTS_DIR / f"{name}_{ts}.jsonl"
    with out_path.open("w") as f:
        for r in results:
            f.write(json.dumps(dataclasses.asdict(r)) + "\n")
    print(f"Wrote {len(results)} results to {out_path}")
    return out_path


def cmd_discover(args):
    client = make_real_client()
    models = list_models(client)
    kimi = [m for m in models if "kimi" in m.lower()]
    print(f"Total models available on this key: {len(models)}")
    print("Kimi-family models found:", kimi if kimi else "(none matched 'kimi' -- print full list below)")
    if not kimi:
        print(json.dumps(models, indent=2))
    print(f"\nUsing model slug for this benchmark: {args.model}")
    print("(Confirm this matches one of the slugs above before running `single`/`concurrency`.)")


def _normalize_effort(v):
    return None if v in (None, "", "default") else v


def cmd_single(args):
    args.reasoning_effort = _normalize_effort(args.reasoning_effort)
    workload = load_workload(args.workload) if not args.dry_run else _dummy_workload(args.n)
    client = DummyClient(seed=1) if args.dry_run else make_real_client()
    run_fn = run_one_dry if args.dry_run else run_one_streaming

    results = []
    for i, req in enumerate(workload):
        kwargs = {} if args.dry_run else {"reasoning_effort": args.reasoning_effort}
        r = run_fn(client, args.model, req, concurrency_level=1, **kwargs)
        results.append(r)
        status = "OK" if r.ok else f"ERR({r.error})"
        flag = " [TRUNCATED-NO-CONTENT]" if r.truncated_no_content else ""
        print(f"[{i+1}/{len(workload)}] {req['id']} ttft={r.ttft_s} total={r.total_s} {status}{flag}")
        if not args.dry_run and args.sleep_between:
            time.sleep(args.sleep_between)

    prefix = "DRYRUN_single" if args.dry_run else f"single_{args.reasoning_effort or 'default'}"
    write_results(results, prefix)
    _print_summary(results, "single (concurrency=1)")


def cmd_concurrency(args):
    args.reasoning_effort = _normalize_effort(args.reasoning_effort)
    workload = load_workload(args.workload) if not args.dry_run else _dummy_workload(200)
    client = DummyClient(seed=2) if args.dry_run else make_real_client()
    run_fn = run_one_dry if args.dry_run else run_one_streaming
    levels = [int(x) for x in args.levels.split(",")]

    all_results = []
    wi = 0  # cycles through workload across levels so every level uses varied requests
    for level in levels:
        batch = []
        for _ in range(args.per_level):
            batch.append(workload[wi % len(workload)])
            wi += 1

        kwargs = {} if args.dry_run else {"reasoning_effort": args.reasoning_effort}
        t0 = time.perf_counter()
        with cf.ThreadPoolExecutor(max_workers=level) as ex:
            futs = [ex.submit(run_fn, client, args.model, req, level, **kwargs) for req in batch]
            level_results = [f.result() for f in futs]
        wall_s = time.perf_counter() - t0

        ok = [r for r in level_results if r.ok]
        achieved_rps = len(batch) / wall_s if wall_s > 0 else float("nan")
        err_rate = 1 - (len(ok) / len(batch)) if batch else float("nan")
        p95 = _percentile([r.total_s for r in ok], 95) if ok else float("nan")
        print(
            f"concurrency={level:<3} wall={wall_s:6.2f}s achieved_rps={achieved_rps:5.2f} "
            f"err_rate={err_rate:5.2%} p50={_percentile([r.total_s for r in ok], 50) if ok else float('nan'):.2f}s "
            f"p95={p95:.2f}s"
        )
        all_results.extend(level_results)

    prefix = "DRYRUN_concurrency" if args.dry_run else f"concurrency_{args.reasoning_effort or 'default'}"
    write_results(all_results, prefix)


def _dummy_workload(n: int) -> list[dict]:
    return [
        {"id": f"dry-{i:04d}", "messages": [], "max_tokens": 300,
         "input_length_category": ["short", "medium", "long"][i % 3],
         "target_output_category": ["short", "medium", "long"][i % 3]}
        for i in range(n)
    ]


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return float("nan")
    s = sorted(values)
    k = (len(s) - 1) * (pct / 100)
    f, c = int(k), min(int(k) + 1, len(s) - 1)
    if f == c:
        return s[f]
    return s[f] + (s[c] - s[f]) * (k - f)


def _print_summary(results: list[RequestResult], label: str):
    ok = [r for r in results if r.ok]
    print(f"\n--- {label}: {len(ok)}/{len(results)} succeeded ---")
    if not ok:
        return
    truncated = [r for r in ok if r.truncated_no_content]
    if truncated:
        print(f"!! {len(truncated)}/{len(ok)} 'successful' requests returned ZERO visible "
              f"content (truncated mid-reasoning before any content token) !!")
    for metric_name, values in [
        ("ttft_s", [r.ttft_s for r in ok if r.ttft_s is not None]),
        ("total_s", [r.total_s for r in ok if r.total_s is not None]),
    ]:
        if not values:
            continue
        mean = sum(values) / len(values)
        print(
            f"{metric_name}: mean={mean:.3f}s p50={_percentile(values,50):.3f}s "
            f"p90={_percentile(values,90):.3f}s p95={_percentile(values,95):.3f}s "
            f"p99={_percentile(values,99):.3f}s max={max(values):.3f}s"
        )


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_disc = sub.add_parser("discover")
    p_disc.set_defaults(func=cmd_discover)

    p_single = sub.add_parser("single")
    p_single.add_argument("--workload", default=str(Path(__file__).parent.parent / "workload" / "workload_v1.jsonl"))
    p_single.add_argument("--dry-run", action="store_true")
    p_single.add_argument("--n", type=int, default=60, help="only used with --dry-run")
    p_single.add_argument("--sleep-between", type=float, default=0.0)
    p_single.add_argument("--reasoning-effort", default="none",
                           help="Passed through to the API. 'none' disables Kimi K2.6's "
                                "reasoning pass (see client.py docstring on run_one_streaming "
                                "for why this matters -- empirical finding, not a default "
                                "guess). Pass '' or 'default' to test with reasoning ON.")
    p_single.set_defaults(func=cmd_single)

    p_conc = sub.add_parser("concurrency")
    p_conc.add_argument("--workload", default=str(Path(__file__).parent.parent / "workload" / "workload_v1.jsonl"))
    p_conc.add_argument("--dry-run", action="store_true")
    p_conc.add_argument("--levels", default="1,2,5,10,15,20")
    p_conc.add_argument("--per-level", type=int, default=8)
    p_conc.add_argument("--reasoning-effort", default="none")
    p_conc.set_defaults(func=cmd_concurrency)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
