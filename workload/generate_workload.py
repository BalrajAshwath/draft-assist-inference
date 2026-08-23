#!/usr/bin/env python3
"""
Generates a reproducible synthetic workload of support-ticket threads for the
Draft Assist latency/cost benchmark.

Why synthetic: Larkfield is fictional, there is no real ticket data. The brief
explicitly allows this ("Synthetic ticket threads and a synthetic style guide
are completely fine") and asks us to be explicit about representativeness,
which is addressed in docs/ASSUMPTIONS.md and the recommendation write-up.

Design choices (see ASSUMPTIONS.md #2-3 for the reasoning):
  - Three input-length categories (short/medium/long), because Marcus said
    "usually the last three or four messages, sometimes a long one" -- a
    single fixed length would hide exactly the variance that matters for p95.
  - Deterministic given --seed, so a raw-results file can be traced back to
    the exact workload that produced it (reproducibility requirement).

Usage:
    python generate_workload.py --n 60 --seed 42 --out workload_v1.jsonl
"""
import argparse
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from style_guide import STYLE_GUIDE  # noqa: E402

# --- Vocabulary pools used to assemble synthetic ticket threads -----------

CUSTOMER_NAMES = [
    "Priya", "Daniel", "Wei", "Fatima", "Connor", "Ines", "Tobias", "Amara",
    "Leah", "Sam", "Noor", "Kenji", "Grace", "Mateo", "Yuki", "Owen",
]

TOPICS = [
    ("billing", "I was charged twice this month for my Larkfield subscription. Can you look into it?"),
    ("export_failure", "My CSV export keeps failing at around 80% with no error message. Tried three times now."),
    ("sso_login", "Our team can't log in via SSO since this morning. Getting a redirect loop on Okta."),
    ("api_rate_limit", "We're hitting 429s on the /tickets endpoint way below the documented rate limit."),
    ("seat_management", "Need to remove 12 seats from our plan before renewal, wasn't sure if that's self-serve."),
    ("data_deletion", "GDPR request came in from a customer -- need their data purged from our workspace by Friday."),
    ("integration_broken", "The Zendesk integration stopped syncing new tickets as of yesterday around 3pm UTC."),
    ("feature_request", "Any timeline on adding custom fields to the ticket view? It's blocking a workflow for us."),
    ("performance", "The dashboard has been extremely slow to load for the last two days, sometimes 15+ seconds."),
    ("refund", "Requesting a refund for last month -- we cancelled but got billed anyway."),
    ("permissions", "A former employee still shows as having admin access after being removed from the workspace."),
    ("mobile_bug", "Push notifications aren't coming through on iOS since the last app update."),
]

FOLLOWUPS_SHORT = [
    "Any update on this?",
    "Still happening, for what it's worth.",
    "Bumping this -- kind of urgent on our end.",
]

FOLLOWUPS_LONG = [
    (
        "Following up -- happened again this morning, same behavior. Our team lead escalated "
        "internally because it's now affected three separate reports this week and leadership "
        "is asking questions. I also noticed it seems to correlate with times when our export "
        "volume is higher, if that's useful context. Let me know what else you need from us -- "
        "happy to hop on a call if that's faster than back-and-forth over email."
    ),
    (
        "Wanted to add more detail in case it helps: this started right after we added the new "
        "custom domain last week, so I'm wondering if that's related. We've also got two other "
        "workspaces on the same plan that don't seem to have the issue, which is what made me "
        "think it might be config-specific rather than a platform-wide bug. Screenshots attached "
        "to the original ticket if you didn't see them."
    ),
]

AGENT_ACK = [
    "Thanks for flagging -- looking into this now.",
    "Got it, checking on our end.",
    "Appreciate the detail, pulling up your account.",
]

CLOSING_ASKS = [
    "Can you confirm the workspace ID and roughly when this started?",
    "Could you send a screenshot of the exact error if you see it again?",
    "What browser/OS are you on, and does it happen in incognito too?",
]


def _thread_short(rng: random.Random, topic_key: str, opener: str, name: str) -> list[dict]:
    return [
        {"role": "customer", "content": f"Hi, {opener}"},
        {"role": "agent", "content": rng.choice(AGENT_ACK) + " " + rng.choice(CLOSING_ASKS)},
        {"role": "customer", "content": rng.choice(FOLLOWUPS_SHORT)},
    ]


def _thread_medium(rng: random.Random, topic_key: str, opener: str, name: str) -> list[dict]:
    thread = _thread_short(rng, topic_key, opener, name)
    thread.append({
        "role": "agent",
        "content": "Still digging into this -- want to make sure I give you an accurate answer rather than a guess.",
    })
    thread.append({"role": "customer", "content": rng.choice(FOLLOWUPS_SHORT)})
    return thread


def _thread_long(rng: random.Random, topic_key: str, opener: str, name: str) -> list[dict]:
    thread = _thread_medium(rng, topic_key, opener, name)
    thread.append({"role": "customer", "content": rng.choice(FOLLOWUPS_LONG)})
    return thread


LENGTH_BUILDERS = {"short": _thread_short, "medium": _thread_medium, "long": _thread_long}

# Weighted per ASSUMPTIONS.md: most tickets are 3-4 messages (short/medium);
# "sometimes a long one" -> long is the minority tail, not a third each.
LENGTH_WEIGHTS = {"short": 0.45, "medium": 0.35, "long": 0.20}

# Target *output* length category -- informs max_tokens per request and is
# reported alongside latency, since output length is a real driver of both
# latency and cost. Mirrors Marcus's "a paragraph or two, occasionally a full
# email."
OUTPUT_LENGTH_WEIGHTS = {"short": 0.55, "medium": 0.30, "long": 0.15}
OUTPUT_MAX_TOKENS = {"short": 150, "medium": 350, "long": 700}


def weighted_choice(rng: random.Random, weights: dict) -> str:
    keys, probs = zip(*weights.items())
    return rng.choices(keys, weights=probs, k=1)[0]


def build_request(rng: random.Random, idx: int) -> dict:
    topic_key, opener = rng.choice(TOPICS)
    name = rng.choice(CUSTOMER_NAMES)
    length_cat = weighted_choice(rng, LENGTH_WEIGHTS)
    thread = LENGTH_BUILDERS[length_cat](rng, topic_key, opener, name)

    output_len_cat = weighted_choice(rng, OUTPUT_LENGTH_WEIGHTS)

    # Assemble the actual prompt sent to the model. The style guide is placed
    # in the system message because it's static/repeated on every call --
    # that's also what makes it a candidate for prompt caching (see harness).
    system_msg = (
        "You are Draft Assist, an internal tool that drafts a support-reply "
        "for a human agent to review and edit before sending. Follow the "
        "style guide exactly. Write ONLY the draft reply body -- no subject "
        "line, no meta-commentary about the draft itself.\n\n"
        f"{STYLE_GUIDE}"
    )
    thread_text = "\n\n".join(f"[{m['role']}] {m['content']}" for m in thread)
    user_msg = (
        f"Customer: {name}\nTopic: {topic_key}\n\nTicket thread (most recent last):\n"
        f"{thread_text}\n\nDraft the agent's next reply."
    )

    return {
        "id": f"req-{idx:04d}",
        "topic": topic_key,
        "customer_name": name,
        "input_length_category": length_cat,
        "target_output_category": output_len_cat,
        "max_tokens": OUTPUT_MAX_TOKENS[output_len_cat],
        "messages": [
            {"role": "system", "content": system_msg},
            {"role": "user", "content": user_msg},
        ],
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--n", type=int, default=60, help="number of synthetic requests to generate")
    ap.add_argument("--seed", type=int, default=42, help="RNG seed, for reproducibility")
    ap.add_argument("--out", type=str, default="workload_v1.jsonl")
    args = ap.parse_args()

    rng = random.Random(args.seed)
    out_path = Path(__file__).parent / args.out
    with out_path.open("w") as f:
        for i in range(args.n):
            req = build_request(rng, i)
            f.write(json.dumps(req) + "\n")

    print(f"Wrote {args.n} synthetic requests (seed={args.seed}) to {out_path}")
    # quick distribution sanity print
    import collections
    with out_path.open() as f:
        rows = [json.loads(line) for line in f]
    dist_in = collections.Counter(r["input_length_category"] for r in rows)
    dist_out = collections.Counter(r["target_output_category"] for r in rows)
    print("Input length distribution:", dict(dist_in))
    print("Output length distribution:", dict(dist_out))


if __name__ == "__main__":
    main()
