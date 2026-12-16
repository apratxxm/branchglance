"""Generate tests/fixtures/live_delta_cases.json from the real server delta builder.

Each case is one revision step: {prev_full, delta_body, next_full}. The cases come from
LiveCache._refresh (real record build) and server._live_delta_body (real delta text), driven
by a seeded random sequence of chat add/change/remove/reorder, top-level field change,
top-level field removal and re-add. Time-based refresh and ring pruning are pinned so the
output is deterministic.

Regenerate with:  python tests/make_live_delta_cases.py
"""
from __future__ import annotations

import copy
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from token_tracker import server  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "live_delta_cases.json"
SEED = 20261216
STEPS = 48
TOP_FIELDS = ("graph", "hostOverlay", "pendingChats", "structureStamp", "providerPolicies", "complete")
PINNED = {"LIVE_REFRESH_TTL_SECONDS": 1e9, "LIVE_MAX_AGE_SECONDS": 1e9, "LIVE_DELTA_RING_SECONDS": 1e9}


def _chat(rng: random.Random, key: str) -> dict:
    return {"key": key, "title": f"chat {key} {rng.randint(0, 9)}",
            "status": rng.choice(["idle", "running", "waiting"]), "tokens": rng.randint(0, 5000)}


def _initial(rng: random.Random) -> dict:
    return {"chats": [_chat(rng, f"c{i}") for i in range(6)], "graph": {"edges": {"a": 1}},
            "hostOverlay": None, "pendingChats": 0, "structureStamp": "s0", "complete": True}


def _mutate(rng: random.Random, state: dict, step: int, next_id: list[int]) -> None:
    # Fixed first steps guarantee each operation kind appears; the rest are random.
    ops = ["add", "remove", "reorder", "top", "drop_top", "readd_top"] if step < 6 else \
        rng.sample(["add", "remove", "change", "reorder", "top", "drop_top", "readd_top"], k=rng.randint(1, 3))
    for op in ops:
        chats = state["chats"]
        if op == "add":
            key = f"c{next_id[0]}"
            next_id[0] += 1
            chats.insert(rng.randint(0, len(chats)), _chat(rng, key))
        elif op == "remove" and len(chats) > 1:
            chats.pop(rng.randrange(len(chats)))
        elif op == "change" and chats:
            chat = rng.choice(chats)
            chat["status"] = rng.choice(["idle", "running", "waiting"])
            chat["tokens"] = rng.randint(0, 5000)
        elif op == "reorder" and len(chats) > 1:
            rng.shuffle(chats)
        elif op == "top":
            field = rng.choice(["graph", "pendingChats", "structureStamp"])
            state[field] = {"edges": {"v": rng.randint(0, 9)}} if field == "graph" else (
                rng.randint(0, 9) if field == "pendingChats" else f"s{rng.randint(0, 9)}")
        elif op == "drop_top":
            state.pop("hostOverlay", None)
        elif op == "readd_top":
            state.setdefault("hostOverlay", {"layer": step})


def generate() -> list[dict]:
    rng = random.Random(SEED)
    state = _initial(rng)
    next_id = [6]
    clock = [1_800_000_000]
    cases = []
    saved = {name: getattr(server, name) for name in PINNED}
    original_live_state = server.live_state
    try:
        for name, value in PINNED.items():
            setattr(server, name, value)
        cache = server.LiveCache()

        def publish() -> dict:
            clock[0] += 2
            value = copy.deepcopy(state)
            value["generatedAt"] = f"2026-12-16T10:{clock[0] % 3600 // 60:02d}:{clock[0] % 60:02d}Z"
            server.live_state = lambda *_a, **_k: copy.deepcopy(value)
            cache._refresh()
            return value

        publish()
        for step in range(STEPS):
            prev_rev = cache._rev
            prev_plain = cache._plain
            _mutate(rng, state, step, next_id)
            publish()
            cur_rev = cache._rev
            value, plain, _gz, rev, base, current = cache.get_revision(prev_rev)
            assert rev == cur_rev and base is not None and current is not None, f"step {step}: no delta records"
            delta = server._live_delta_body(base, current, prev_rev)
            cases.append({"prev_full": json.loads(prev_plain), "delta_body": json.loads(delta),
                          "next_full": json.loads(plain)})
    finally:
        server.live_state = original_live_state
        for name, value in saved.items():
            setattr(server, name, value)
    return cases


def main() -> None:
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(json.dumps(generate(), indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {FIXTURE}")


if __name__ == "__main__":
    main()
