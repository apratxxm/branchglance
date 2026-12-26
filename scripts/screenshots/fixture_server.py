"""Fictional screenshot payloads and HTTP handler shared with the UI rig."""

import datetime as dt
import json
import math
import random
import time
from pathlib import Path
from http.server import SimpleHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "token_tracker" / "static"
HERE = Path(__file__).resolve().parent

MODEL_NAMES = {"Codex": ["gpt-6.1-terra", "gpt-6.1-sol", "gpt-6.1-luna", "gpt-6-codex-mini"],
               "Claude": ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"]}
MODEL_SHARES = [.4, .3, .2, .1]

BREAKDOWN_RANGES = ("24h", "7d", "30d")
BREAKDOWN_VARIANTS = ("full", "untagged", "partial", "empty", "unpriced", "incomplete", "many", "one", "few",
                      "failed", "catching", "noresult")
BREAKDOWN_MODELS = [["Claude", "claude-opus-5-6"], ["Claude", "claude-sonnet-5-6"], ["Claude", "claude-haiku-5-5"],
                    ["Codex", "gpt-6.2-sol"], ["Codex", "gpt-6.1-terra"]]
BREAKDOWN_KINDS = ["lead", "build", "review", "research", "check", "other"]
BREAKDOWN_COLUMNS = ["h", "model", "kind", "chat", "past", "requests", "tokOut", "tokNew", "tokRead",
                     "costOut", "costNew", "costRead", "flags", "peak", "thinkTok", "thinkOf", "type", "extra"]
JOB_COLUMNS = ["h", "provider", "model", "kind", "chat", "result", "high", "medium", "low",
               "cost", "tokens", "flags", "end"]
BREAK_COLUMNS = ["h", "model", "kind", "chat", "past", "tokens", "cost", "count"]
RUN_COLUMNS = ["h", "provider", "model", "kind", "chat", "type", "cost", "tokens", "flags", "result", "end", "tagged"]
# Fictional prices in USD per million tokens: (output, new input, cached read).
BREAKDOWN_RATES = {"claude-opus-5-6": (75.0, 15.0, 1.5), "claude-sonnet-5-6": (15.0, 3.0, 0.3),
                   "claude-haiku-5-5": (5.0, 1.0, 0.1), "gpt-6.2-sol": (40.0, 5.0, 0.5),
                   "gpt-6.1-terra": (10.0, 1.25, 0.125)}
BREAKDOWN_MODEL_WEIGHTS = [.26, .24, .10, .16, .24]
BREAKDOWN_KIND_WEIGHTS = [.18, .30, .22, .14, .10, .06]
BREAKDOWN_JOB_RESULTS = {"build": (.72, .23), "research": (.62, .33), "review": (.40, .50)}  # (ok, mid); rest bad
HOUR_WEIGHTS = [5, 4, 2, 1, 0, 0, 0, 0, 0, 1, 2, 3, 3, 4, 6, 8, 7, 6, 8, 10, 8, 5, 4, 5]  # local hour of day
WEEKDAY_WEIGHTS = [.6, 1.5, 1.1, 1, 1.1, .9, .5]  # Monday first
BREAKDOWN_DRAWS = 1.6  # requests per weighted hour before grouping
BREAKDOWN_AGENT_SHARE = .05
BREAKDOWN_AGENT_IDS = {"Claude": "agent:Claude", "Codex": "agent:Codex"}
BREAKDOWN_USD_30D = 25000
CLAUDE_COST_SHARE = .7
BREAKDOWN_SEED = 20261223
PRICING_VERSION = "p-1a2b3c"
LONG_CODEX_TITLE = "Trace why the worker rereads the whole billing module on each retry pass"  # 72 characters
LIMIT_DAY_SAMPLES = [  # (days ago, provider, fiveHour, weekly, hit); hit means fiveHour reached 100
    (3, "Claude", 100.0, 62.0, True), (6, "Codex", 100.0, 84.0, True), (8, "Claude", 100.0, 71.0, True),
    (12, "Codex", 100.0, 58.0, True), (13, "Claude", 100.0, 66.0, True), (17, "Codex", 100.0, 90.0, True),
    (19, "Claude", 74.5, 48.0, False), (20, "Codex", 71.0, 58.0, False), (24, "Claude", 88.0, 55.0, False),
    (27, "Codex", 45.0, None, False)]


def _floor_hour(ts):
    return int(ts) - int(ts) % 3600


def _local_midnight(today, days_ago):
    return int(dt.datetime.combine(today - dt.timedelta(days=days_ago), dt.time()).timestamp())


def _iso(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _chat_pool():
    """Fictional chats: active days (0 to 29 of the 30-day window) and draw weights. Titles of None are unnamed."""
    rng = random.Random(BREAKDOWN_SEED)
    named = [
        ("Release 0.5.0", "Claude", 15, 29, 6.0), ("Fix login redirect", "Codex", 12, 29, 9.0),
        (LONG_CODEX_TITLE, "Codex", 0, 29, 9.5), ("Checkout redesign", "Claude", 2, 16, 5.0),
        ("Import speed", "Codex", 4, 19, 6.0), ("Docs rewrite", "Claude", 9, 27, 2.0),
        ("Payments retry bug", "Claude", 0, 9, 4.0), (None, "Claude", 10, 11, 5.0),
        (None, "Codex", 20, 29, 1.2), (None, "Claude", 0, 4, .9),
        ("Quick questions", "Claude", 0, 29, .6), ("Small fixes", "Codex", 0, 29, .8),
    ]
    for i, verb in enumerate(("Fix", "Review", "Explain", "Test", "Plan")):
        for j, noun in enumerate(("sign-in", "billing", "sidebar", "export", "cache", "icons", "emails", "charts")):
            first = rng.randrange(28)
            named.append((f"{verb} {noun}", "Codex" if (i + j) % 3 == 0 else "Claude",
                          first, min(29, first + 1 + rng.randrange(4)), .5 + rng.random()))
    for number in range(1, 31):
        named.append((f"Spike {number:02d}", "Codex" if number % 3 == 0 else "Claude", 0, 29, .25))
    chats, used = [], set()
    for title, provider, first, last, weight in named:
        ident = f"{rng.getrandbits(24):06x}"
        while ident in used:
            ident = f"{rng.getrandbits(24):06x}"
        used.add(ident)
        chats.append({"id": ident, "title": title, "provider": provider, "first": first, "last": last,
                      "weight": weight})
    return chats


def _pick_chat(rng, pool, provider, day, allow_agent=True):
    if allow_agent and rng.random() < BREAKDOWN_AGENT_SHARE:
        return BREAKDOWN_AGENT_IDS[provider]
    candidates = [chat for chat in pool if chat["provider"] == provider and chat["first"] <= day <= chat["last"]]
    return rng.choices(candidates, [chat["weight"] for chat in candidates])[0]["id"]


def _draws(start, end, today, pool):
    """Every fictional request in the 30-day window, one seed per UTC hour so the ranges agree."""
    first_day = today - dt.timedelta(days=29)
    draws = []
    for hour in range(start, end + 1, 3600):
        local = dt.datetime.fromtimestamp(hour)
        weight = HOUR_WEIGHTS[local.hour] * WEEKDAY_WEIGHTS[local.weekday()]
        rng = random.Random(BREAKDOWN_SEED * 1_000_003 + hour // 3600)
        if not weight or rng.random() < .2:
            continue
        day = min(29, max(0, (local.date() - first_day).days))
        for _ in range(max(1, round(weight * rng.uniform(.6, 1.4) * BREAKDOWN_DRAWS))):
            model = rng.choices(range(len(BREAKDOWN_MODELS)), BREAKDOWN_MODEL_WEIGHTS)[0]
            kind = rng.choices(range(len(BREAKDOWN_KINDS)), BREAKDOWN_KIND_WEIGHTS)[0]
            provider = BREAKDOWN_MODELS[model][0]
            chat = _pick_chat(rng, pool, provider, day)
            past = -1 if provider == "Codex" else int(rng.random() < .2)
            requests = rng.randint(1, 4)
            out = requests * rng.randint(350, 1400)
            new = requests * rng.randint(1500, 9000)
            read = requests * rng.randint(25000, 110000) * (3 if past == 1 else 2) // 2
            draws.append((hour, model, kind, chat, past, requests, out, new, read))
    return draws


def _usd(model, out, new, read):
    rates = BREAKDOWN_RATES[BREAKDOWN_MODELS[model][1]]
    return (out * rates[0] + new * rates[1] + read * rates[2]) / 1e6


def _scaled(draws):
    """Scale tokens so 30 days cost about BREAKDOWN_USD_30D, split by provider. Ranges reuse the same factors."""
    usd = {"Claude": 0.0, "Codex": 0.0}
    for draw in draws:
        usd[BREAKDOWN_MODELS[draw[1]][0]] += _usd(*draw[1:2], *draw[6:9])
    share = {"Claude": CLAUDE_COST_SHARE, "Codex": 1 - CLAUDE_COST_SHARE}
    factor = {provider: BREAKDOWN_USD_30D * share[provider] / usd[provider] for provider in usd}
    scaled = []
    for hour, model, kind, chat, past, requests, out, new, read in draws:
        f = factor[BREAKDOWN_MODELS[model][0]]
        scaled.append((hour, model, kind, chat, past, max(1, round(requests * f)), round(out * f),
                       round(new * f), round(read * f)))
    return scaled


def _jobs(start, end, today, pool):
    """Fictional segments: (hour, provider, model or None, kind index, chat id, result, findings or None)."""
    rng = random.Random(BREAKDOWN_SEED + 99)
    kinds = ["build"] * 24 + ["research"] * 19 + ["review"] * 22
    rng.shuffle(kinds)
    first_day = today - dt.timedelta(days=29)
    hours = (end - start) // 3600 + 1
    jobs = []
    for number, kind in enumerate(kinds):
        hour = start + rng.randrange(hours) * 3600
        day = min(29, max(0, (dt.datetime.fromtimestamp(hour).date() - first_day).days))
        model = rng.choices(range(len(BREAKDOWN_MODELS)), BREAKDOWN_MODEL_WEIGHTS)[0]
        provider = BREAKDOWN_MODELS[model][0]
        chat = _pick_chat(rng, pool, provider, day, allow_agent=False)
        ok, mid = BREAKDOWN_JOB_RESULTS[kind]
        draw = rng.random()
        result = "ok" if draw < ok else "mid" if draw < ok + mid else "bad"
        findings = None
        if kind == "review":
            findings = [0, 0, 0] if result == "ok" else [
                int(rng.random() < .22) + int(rng.random() < .08), 1 + rng.randrange(2), rng.randrange(4)]
        if number in (13, 40):
            model = None  # no facts carry this segment
        jobs.append((hour, provider, model, BREAKDOWN_KINDS.index(kind), chat, result, findings))
    return sorted(jobs, key=lambda job: job[0])


def breakdown(range_name="30d", variant="full", now=None):
    """Fictional GET /api/ledger/breakdown payload. Deterministic for a given now and variant."""
    if range_name not in BREAKDOWN_RANGES or variant not in BREAKDOWN_VARIANTS:
        raise ValueError((range_name, variant))
    now = time.time() if now is None else float(now)
    end = int(now)
    today = dt.datetime.fromtimestamp(now).date()
    midnight = {days: _local_midnight(today, days) for days in (6, 17, 29)}
    bounds = {"24h": (_floor_hour(end) - 23 * 3600, int(now - 86400)),
              "7d": (_floor_hour(midnight[6]), midnight[6]),
              "30d": (_floor_hour(midnight[29]), midnight[29])}
    start, local_start = bounds[range_name]
    observed = _floor_hour(midnight[17])  # partial coverage starts 12 days into the 30-day window
    pool = _chat_pool()
    draws = _scaled(_draws(_floor_hour(midnight[29]), end, today, pool))
    selected = []
    if variant != "empty":
        selected = [d for d in draws if d[0] >= start and (variant != "partial" or d[0] >= observed)
                    and (variant != "one" or d[1] < 3)]
    models = BREAKDOWN_MODELS[:3] if variant == "one" else BREAKDOWN_MODELS

    cost = {}
    for draw in selected:
        cost[draw[3]] = cost.get(draw[3], 0.0) + _usd(draw[1], *draw[6:9])
    agent_ids = set(BREAKDOWN_AGENT_IDS.values())
    named = sorted((ident for ident in cost if ident not in agent_ids), key=lambda ident: (-cost[ident], ident))
    listed = named[:64 if variant == "many" else 40]
    by_id = {chat["id"]: chat for chat in pool}
    chats = [{"id": None, "provider": None, "title": None, "group": "other"}]
    chat_index = {}
    for ident in listed:
        chat_index[ident] = len(chats)
        chats.append({"id": ident, "provider": by_id[ident]["provider"], "title": by_id[ident]["title"],
                      "group": None})
    for provider in ("Claude", "Codex"):
        if BREAKDOWN_AGENT_IDS[provider] in cost:
            chat_index[BREAKDOWN_AGENT_IDS[provider]] = len(chats)
            chats.append({"id": None, "provider": provider, "title": None, "group": "agents"})

    totals = {}
    for draw in selected:
        hour, model, kind, chat, past, requests, out, new, read = draw
        key = ((hour - start) // 3600, model, kind, chat_index.get(chat, 0), past)
        total = totals.setdefault(key, [0, 0, 0, 0])
        total[0] += requests
        total[1] += out
        total[2] += new
        total[3] += read
    def peaks(chat, kind, past):
        """The chat's biggest context, from its own thread only: Codex and subagents have none."""
        entry = chats[chat]
        if past < 0 or BREAKDOWN_KINDS[kind] != "lead" or entry["id"] is None:
            return None
        biggest = 40_000 + int(entry["id"], 16) % 700 * 1000
        return max(110_000, biggest) if past == 1 else min(95_000, biggest)

    rows, breaks, claude_requests = [], [], 0
    for key in sorted(totals):
        h, model, kind, chat, past = key
        requests, out, new, read = totals[key]
        flags = 0
        if variant == "incomplete" and (h + 3 * chat + model) % 23 == 0:
            flags, new, read = 4, new + read, 0  # cache field missing: the read is priced as new input
        elif variant == "incomplete" and (h * 7 + chat + model) % 9 == 0:
            flags = 2  # base rate only: a lower bound
        row = [h, model, kind, chat, past, requests, out, new, read]
        if variant == "unpriced" and model == 4:
            flags = 1
            row += [None, None, None]
        else:
            rates = BREAKDOWN_RATES[BREAKDOWN_MODELS[model][1]]
            row += [round(out * rates[0]), round(new * rates[1]), round(read * rates[2])]
        cost_new = row[10]
        thinking = {"Claude": .37, "Codex": .46}[BREAKDOWN_MODELS[model][0]]
        rows.append(row + [flags, peaks(chat, kind, past), round(out * thinking), out])
        if BREAKDOWN_MODELS[model][0] == "Claude":
            claude_requests += requests
            if BREAKDOWN_KINDS[kind] == "lead" and (h + chat) % 5 == 0:
                breaks.append([h, model, kind, chat, past, round(new * .6),
                               None if cost_new is None else round(cost_new * .6), 1])

    # [agent, chat, model, kind, hours]: a chat's lead work is one thread; other kinds run as several agents.
    threads = {}
    for h, model, kind, chat, *_ in (row[:4] for row in rows):
        slot = 0 if BREAKDOWN_KINDS[kind] == "lead" else (h // 7 + model) % 4
        threads.setdefault((chat, kind, slot), {}).setdefault(model, set()).add(h)
    agents = [[ordinal, chat, model, kind, sorted(hours)]
              for ordinal, ((chat, kind, _), models_used) in enumerate(sorted(threads.items()))
              for model, hours in sorted(models_used.items())]

    jobs = []
    if variant not in ("untagged", "empty"):
        for number, (hour, provider, model, kind, chat, result, findings) in enumerate(
                _jobs(_floor_hour(midnight[29]), end, today, pool)):
            if hour < start or (variant == "partial" and hour < observed) or (variant == "one" and provider != "Claude"):
                continue
            name = BREAKDOWN_KINDS[kind]
            if variant == "noresult" and name == "build" and number % 2:
                result, findings = None, None
            # A review that asked for changes did its work; any other job that fell short did not finish.
            ended = None if result is None else (
                "finished" if result == "ok" or (result == "mid" and name == "review") else "unfinished")
            usd = {"build": 31, "review": 19, "research": 8}[name] * (.5 + number % 7 / 6)
            tokens = None if model is None else round(usd * 700_000)
            priced = model is not None and not (variant == "unpriced" and model == 4)
            jobs.append([(hour - start) // 3600, provider, model, kind, chat_index.get(chat, 0), result,
                         *(findings or [None, None, None]), round(usd * 1e6) if priced else None, tokens,
                         0 if priced or model is None else 1, ended])
        if variant == "few":
            jobs = jobs[:3]

    # Agent types: the lead work of a chat is main; the rest is its agents, and Codex ones have no name.
    names = {"build": "Builder", "review": "Reviewer", "research": "Scout", "check": "Test runner"}

    def agent_type(provider, chat, kind):
        if BREAKDOWN_KINDS[kind] == "lead" and chats[chat]["group"] != "agents":
            return (provider, None, True)
        return (provider, names.get(BREAKDOWN_KINDS[kind]) if provider == "Claude" else None, False)

    # What the long prompts among a row's requests cost more than the model's own price: part of the row's cost.
    def extra(row):
        cost = row[9:12]
        if None in cost:
            return None
        if row[1] == 2:
            return round(sum(cost) * .8) if row[4] == 1 else 0
        return round(cost[0] / 3 + (cost[1] + cost[2]) / 2) if row[1] == 4 and row[0] % 5 == 0 else 0

    pairs = ({(BREAKDOWN_MODELS[row[1]][0], row[3], row[2]) for row in rows}
             | {(job[1], job[4], job[3]) for job in jobs})
    types = sorted({agent_type(*pair) for pair in pairs},
                   key=lambda value: (not value[2], value[0], value[1] or ""))
    type_index = {value: index for index, value in enumerate(types)}
    rows = [row + [type_index[agent_type(BREAKDOWN_MODELS[row[1]][0], row[3], row[2])], extra(row)] for row in rows]
    agents = [entry + [type_index[agent_type(BREAKDOWN_MODELS[entry[2]][0], entry[1], entry[3])]] for entry in agents]

    # Agent runs: each agent above once per provider, whole, in the hour it began. The recorded jobs give the first
    # runs of their kind a result.
    parts = {}
    for row in rows:
        if not types[row[16]][2]:
            slot = (row[0] // 7 + row[1]) % 4
            parts.setdefault((row[3], row[2], slot, row[16]), []).append(row)
    results = {}
    for job in jobs:
        if job[2] is not None and job[12] is not None:
            results.setdefault((job[1], job[3]), []).append((job[5], job[12]))
    runs = []
    for (chat, kind, _, type_), mine in sorted(parts.items()):
        biggest = max(mine, key=lambda row: sum(row[6:9]))
        provider, costs = types[type_][0], [value for row in mine for value in row[9:12]]
        waiting = results.get((provider, kind))
        result, ended = waiting.pop(0) if waiting else (None, None)
        runs.append([min(row[0] for row in mine), provider, biggest[1], kind, chat, type_,
                     None if None in costs else sum(costs), sum(sum(row[6:9]) for row in mine),
                     max(row[12] for row in mine), result, ended, ended is not None])
    runs.sort(key=lambda run: (run[0], run[1], run[2], run[3], run[4], run[5], run[11]))

    # The 30 days before a 30-day range: about 18% less cost and 19% fewer tokens (fictional).
    previous = None
    if range_name == "30d":
        by_provider = {}
        for row in rows:
            provider = BREAKDOWN_MODELS[row[1]][0]
            tokens, cost, unpriced = by_provider.get(provider, (0, 0, False))
            parts = row[9:12]
            unpriced = unpriced or None in parts
            by_provider[provider] = (tokens + row[6] + row[7] + row[8],
                                     None if unpriced else cost + sum(parts), unpriced)
        previous = {"start": _local_midnight(today, 59), "end": midnight[29], "complete": True, "activeDays": 24,
                    "byProvider": [[provider, round(tokens * .81), None if cost is None else round(cost * .82),
                                    1 if unpriced else 0]
                                   for provider, (tokens, cost, unpriced) in sorted(by_provider.items())]}

    default_observed = dt.datetime.fromtimestamp(now, dt.timezone.utc).date() - dt.timedelta(days=31)
    if variant == "partial":
        coverage = {"status": "partial", "observedFrom": _iso(observed), "gapCount": 3}
    else:
        coverage = {"status": "catching-up" if variant == "catching" else "complete",
                    "observedFrom": f"{default_observed.isoformat()}T00:00:00Z", "gapCount": 0}
    coverage.update(lastIngestedAt=_iso(end - 90), verifyingSince=None, lastReadFailureAt=None, omissions=0)
    return {
        "agents": agents,
        "schemaVersion": 1,
        "ledgerRevision": 812,
        "generatedAt": _iso(end),
        "range": {"name": range_name, "start": start, "localStart": local_start, "end": end},
        "coverage": coverage,
        "pricingVersion": PRICING_VERSION,
        "service": {"state": "error" if variant == "failed" else "live"},
        "tagged": variant != "untagged" and bool(rows),
        "models": [list(model) for model in models],
        "kinds": list(BREAKDOWN_KINDS),
        "chats": chats,
        "columns": list(BREAKDOWN_COLUMNS),
        "rows": rows,
        "jobColumns": list(JOB_COLUMNS),
        "jobs": jobs,
        "agentTypes": [list(value) for value in types],
        "runs": {"columns": list(RUN_COLUMNS), "rows": runs},
        "previous": previous,
        "breaks": {"columns": list(BREAK_COLUMNS), "rows": breaks,
                   "tracked": round(claude_requests * .93), "requests": claude_requests},
    }


def fixtures(models=2, reset_continue=False, tree_space=False):
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    iso = lambda minutes: (now - dt.timedelta(minutes=minutes)).isoformat()
    reset = lambda minutes: (now + dt.timedelta(minutes=minutes)).timestamp()
    policy = {"schemaVersion": 1, "generation": "synthetic", "providers": [
        {"name": name, "collect": True, "show": True, "send": False, "sendOrigin": "provider_env",
         "capabilities": {"greet": False, "continue": False}}
        for name in ("Codex", "Claude")
    ]}
    if reset_continue:
        # Codex may send: the reset frame offers Continue mode with a chat list longer than one page.
        policy["providers"][0].update({"send": True, "sendOrigin": "provider_env",
                                       "capabilities": {"greet": True, "continue": True}})

    def chat(provider, ident, title, model, parent=None, *, elapsed=12, context=68000,
             window=200000, cache=84, activity="thinking", **extra):
        return {"id": ident, "key": provider + ":" + ident, "parentKey": parent,
                "title": title, "model": model, "status": "running", "statusSource": "transcript",
                "executionStatus": "running", "executionSource": "transcript", "executionObservedAt": iso(0),
                "executionSince": iso(elapsed), "executionActivity": {"kind": activity, "observedAt": iso(0)},
                "activeRunStartedAt": iso(elapsed), "updatedAt": iso(0), "usageUpdatedAt": iso(0),
                "contextObservedAt": iso(0), "contextModel": model, "contextTokens": context,
                "contextWindow": window, "contextPercent": round(context * 100 / window), "tokens": 180000, "turns": 4,
                "toolCalls": 11, "filesEdited": 2, "workspace": "C:\\fictional\\acme-api", "workspaceKind": "project",
                "lastRequest": {"input": 100000, "cached": cache * 1000}, **extra}

    lead = chat("Claude", "lead", "Refactor auth", "claude-opus-5-5",
                elapsed=56, context=132000, window=272000, cache=93, activity="checking_data")
    worker = chat("Codex", "worker", "Implement token validation", "gpt-6.1-terra", "Claude:lead",
                  agentName="API worker", elapsed=47, context=188000, cache=76, activity="editing")
    nested = chat("Codex", "review", "Review edge cases", "gpt-6.1-sol", "Codex:worker",
                  agentName="Review worker", elapsed=18, context=41000, cache=97, activity="testing")
    waiting = chat("Codex", "question", "Check session expiry", "gpt-6.1-terra", "Claude:lead",
                   agentName="Test worker", context=79000, cache=61, status="needs input", executionStatus="waiting",
                   pendingQuestion="Which session expiry should I use?", pendingQuestionAt=iso(4.2),
                   pendingOptions=["Thirty minutes", "One hour"])
    other = chat("Codex", "docs", "Update API docs", "gpt-6.1-sol", workspace="C:\\fictional\\docs-site",
                 elapsed=18, context=86000, window=272000, cache=88, activity="editing", updatedAt=iso(1))
    docs_child = chat("Codex", "docs-review", "Check examples", "gpt-6.1-terra", "Codex:docs",
                      agentName="Docs reviewer", workspace="C:\\fictional\\billing-service", elapsed=4.2,
                      context=54000, cache=71, activity="testing", updatedAt=iso(1))
    if tree_space:
        # Six direct active children exercise the compact tree and its overflow control.
        extra = [chat("Codex", f"tree-{i}", f"Review compact tree layout {i}", "gpt-6.1-terra", "Claude:lead",
                      agentName=("Review a particularly long subagent name to check the single line truncation and full tooltip" if i == 0 else f"Compact tree reviewer {i}"), elapsed=i + 1, updatedAt=iso(i)) for i in range(6)]
        worker = extra[0]
        nested = extra[1]
        waiting = extra[2]
    providers = []
    for name, chats, five, weekly, minutes, weekly_minutes in (("Codex", [worker, nested, waiting, other, docs_child], 37, 52, 161, 4500),
                                                                ("Claude", [lead], 24, 41, 47, 7360)):
        providers.append({"name": name, "connected": True, "chats": chats, "activity": [],
                          "fiveHour": {"percent": five, "resetAt": reset(minutes)},
                          "weekly": {"percent": weekly, "resetAt": reset(weekly_minutes)},
                          "limitsUpdatedAt": iso(0)})
    providers[0]["bankedResets"] = {"available": 1, "items": [{"title": "Full reset (Weekly + 5 hr)", "expiresAt": reset(30 * 1440)}]}
    providers[1]["identityVerified"] = True
    if tree_space:
        providers[0]["chats"] = extra + [other, docs_child]
    snapshot = {"generatedAt": iso(0), "enabledProviders": ["Codex", "Claude"], "providerPolicies": policy,
                "providers": providers, "graph": {"revision": 1, "edges": {
                    "Claude:lead": None, "Codex:worker": "Claude:lead", "Codex:review": "Codex:worker",
                    "Codex:question": "Claude:lead", "Codex:docs": None, "Codex:docs-review": "Codex:docs"}}}
    if tree_space:
        snapshot["graph"]["edges"] = {"Claude:lead": None, "Codex:docs": None, "Codex:docs-review": "Codex:docs",
                                       **{item["key"]: "Claude:lead" for item in extra}}
    counts = {"Codex": math.ceil(models / 2), "Claude": models // 2}
    insights = []
    for name, base in (("Codex", 120000), ("Claude", 90000)):
        variation = [1.05, 1.32, .95, 1.27, 1.06, .86, 1.16, 1.45, 1.12, 1.0,
                     1.31, 1.12, .91, 1.22, 1.86, 1.14, 1.35, 1.05, 1.18, .96,
                     1.29, 1.07, 1.42, .94, 1.11, 1.82, 1.16, 1.37, .9, 1.24]
        series = []
        for index, factor in enumerate(variation):
            date = now.date() - dt.timedelta(days=29-index)
            tokens = round(base * factor * (.55 if date.weekday() >= 5 else 1) * (1.08 if name == "Claude" and index % 3 == 0 else 1))
            cost = round(tokens * .000008, 2) if name == "Claude" else None
            series.append({"date": date.isoformat(), "tokens": tokens, "apiEquivalentCost": cost})
        total = sum(point["tokens"] for point in series)
        cost = round(sum(point["apiEquivalentCost"] for point in series), 2) if name == "Claude" else None
        names = MODEL_NAMES[name][:counts[name]]
        weights = MODEL_SHARES[:len(names)]
        scale = sum(weights)
        model_rows = []
        for model, weight in zip(names, weights):
            share = weight / scale
            model_rows.append({"name": model, "tokens": round(total * share),
                               "apiEquivalentCost": round(cost * share, 2) if cost is not None else None})
        insights.append({"name": name, "totals": {"tokens": total, "apiEquivalentCost": cost,
                         "costPartial": name == "Codex", "unpricedModels": names if name == "Codex" else [],
                         "sessions": 24, "subagentsActive": 8, "activeHours": 35, "cacheHitRate": 78},
                         "series": series, "models": model_rows,
                         "limitPeaks": {"fiveHour": 68 if name == "Codex" else 83, "weekly": 52 if name == "Codex" else 37}})
    overflow_cells = [
        ("claude-custom-long-model-name-for-overflow-fixture", "build", 603400000),
        ("claude-custom-long-model-name-for-overflow-fixture", "review", 87100000),
        ("claude-custom-long-model-name-for-overflow-fixture", "check", 609500000),
        ("claude-research-model", "research", 455500000),
        ("claude-research-model", "design", 317300000),
        ("claude-research-model", "chore", 179500000),
        ("claude-research-model", "build", 15600000),
        ("claude-research-model", "lead", 100000),
        ("claude-check-model", "build", 680500000),
        *((f"claude-overflow-other-{index+1}", kind, 30000000 + (index+1)*1000000)
          for index, kind in enumerate(("explore", "lead", "design", "chore", "research", "check", "build"))),
    ]
    model_tokens = {}
    for model, _kind, tokens in overflow_cells:
        model_tokens[model] = model_tokens.get(model, 0) + tokens
    overflow_total = sum(model_tokens.values())
    overflow_series = [{"date": (now.date() - dt.timedelta(days=29-index)).isoformat(),
                        "tokens": round(overflow_total / 30), "apiEquivalentCost": None}
                       for index in range(30)]
    overflow_insights = {"range": "30d", "generatedAt": iso(0), "providers": [{
        "name": "Claude",
        "totals": {"tokens": overflow_total, "apiEquivalentCost": None, "sessions": 24,
                   "subagentsActive": 8, "activeHours": 35, "cacheHitRate": 78},
        "previous": None, "series": overflow_series,
        "models": [{"name": model, "tokens": tokens, "apiEquivalentCost": None}
                   for model, tokens in model_tokens.items()],
        "limitPeaks": {"fiveHour": 83, "weekly": 37},
    }]}
    overflow_ledger = {"range": "30d", "rows": [
        {"provider": "Claude", "modelId": model, "kind": kind, "totalTokens": tokens,
         "knownCostUsd": None, "costComplete": True, "unpricedTokens": 0}
        for model, kind, tokens in overflow_cells],
        "coverage": {"status": "partial", "gapCount": 3}, "service": {"state": "ready"}}
    limit_days = [{"date": (now.date() - dt.timedelta(days=days)).isoformat(), "provider": provider,
                   "fiveHour": five, "weekly": weekly, "hit": hit}
                  for days, provider, five, weekly, hit in LIMIT_DAY_SAMPLES]
    return {"/api/stats": snapshot, "/api/live": snapshot,
            "/api/insights": {"range": "30d", "providers": insights, "limitDays": limit_days},
            "/api/ledger/breakdown": breakdown,
            "/api/insights-work-overflow": overflow_insights,
            "/api/ledger-work-overflow": overflow_ledger,
            "/api/provider-policy": policy, "/api/identity": {}, "/api/quota": {}, "/api/today": {},
            "/api/limit-reset": {},
            "/api/claude-collection": {"ok": True, "state": "off", "reason": "Not collecting Claude Code activity.", "restartRequired": False, "hooks": {"installed": 0}},
            "/api/reset-action": reset_action(reset_continue, iso)}


def reset_action(reset_continue, iso):
    titles = ["Refactor auth", "Implement token validation", "Review edge cases", "Update API docs", "Check examples",
              "Plan the billing migration", "Fix flaky session tests", "Draft release notes", "Profile the runner"]
    thread_ids = [f"00000000-0000-4000-8000-{index + 1:012x}" for index in range(len(titles))]
    if not reset_continue:
        action = {"schemaVersion": 2, "mode": "greet", "armed": False, "threadIds": [],
                  "oneShot": True, "lastRun": None}
        return {"ok": True, "action": action, "threads": [], "threadsAvailable": True}
    threads = [{"id": thread_id, "title": title, "status": "idle" if index % 3 else "running"}
               for index, (thread_id, title) in enumerate(zip(thread_ids, titles))]
    selected = [thread_ids[0], thread_ids[2], thread_ids[4]]
    action = {"mode": "continue", "schemaVersion": 2, "armed": True, "threadIds": selected,
              "oneShot": True,
              "lastRun": {"at": iso(90), "targets": [{"threadId": selected[0], "status": "queued"},
                                                     {"threadId": selected[1], "status": "queued"},
                                                     {"threadId": selected[2], "status": "skipped", "reason": "chat archived"}]}}
    return {"ok": True, "action": action, "threads": threads, "threadsAvailable": True}


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, responses=None, live=None, capture=None, live_get=None, **kwargs):
        self.live_get = live_get
        self.responses = responses or {}
        self.live = live
        self.capture = capture
        super().__init__(*args, directory=str(STATIC), **kwargs)

    def do_GET(self):
        path = urlsplit(self.path).path
        print(f"page request {self.path} at {time.monotonic():.3f}", flush=True)
        if path == "/capture-ready":
            if self.capture is None or self.capture.get("payload") is None:
                self.send_error(400)
                return
            self.capture["ready"] = True
            print(f"live snapshot applied and rendered at {time.monotonic():.3f}", flush=True)
            data, content_type = b"ok", "text/plain"
        elif path.startswith("/api/"):
            if self.live is not None:
                data = self.live_get(self.live, self.path)
                if data is None:
                    self.send_error(404)
                    return
                content_type = "application/json"
            else:
                if path not in self.responses:
                    self.send_error(404)
                    return
                response = self.responses[path]
                requested = parse_qs(urlsplit(self.path).query).get("range", [None])[0]
                if callable(response):
                    # Generated payloads (ledger breakdown) answer the requested range; 400 on another or repeated one.
                    ranges = parse_qs(urlsplit(self.path).query).get("range", [])
                    if len(ranges) > 1 or (ranges and ranges[0] not in BREAKDOWN_RANGES):
                        self.send_error(400)
                        return
                    response = response(range_name=requested or "30d")
                if path in ("/api/insights", "/api/insights-work-overflow") and requested in ("7d", "30d", "all"):
                    response = {**response, "range": requested}
                if path == "/api/insights" and requested == "24h":
                    providers = []
                    for provider in response["providers"]:
                        current, previous = provider["series"][-1], provider["series"][-2]
                        totals = {**provider["totals"], "tokens": current["tokens"],
                                  "apiEquivalentCost": current["apiEquivalentCost"], "sessions": 12,
                                  "subagentsActive": 8, "activeHours": 7}
                        models = [{**model, "tokens": current["tokens"], "apiEquivalentCost": current["apiEquivalentCost"]}
                                  for model in provider["models"]]
                        # Hourly points, like build_insights(range=24h): date is the local hour start.
                        weights = [0.2 + abs(math.sin(hour / 3.0)) * (1.6 if 8 <= hour <= 20 else 0.4) for hour in range(24)]
                        total_weight = sum(weights)
                        start = dt.datetime.now().astimezone().replace(minute=0, second=0, microsecond=0) - dt.timedelta(hours=23)
                        hourly = [{"date": (start + dt.timedelta(hours=hour)).isoformat(),
                                   "tokens": round(current["tokens"] * weights[hour] / total_weight),
                                   "apiEquivalentCost": (round(current["apiEquivalentCost"] * weights[hour] / total_weight, 4)
                                                         if current["apiEquivalentCost"] is not None else None)}
                                  for hour in range(24)]
                        providers.append({**provider, "totals": totals, "models": models,
                                          "series": hourly, "previous": previous})
                    response = {"range": "24h", "providers": providers, "limitDays": response.get("limitDays", [])}
                data = json.dumps(response).encode()
                content_type = "application/json"
        elif path == "/screenshot-fixture.js":
            data = (HERE / "fixture.js").read_bytes()
            content_type = "application/javascript"
        elif path == "/reset-frame.html":
            data = (b'<!doctype html><style>html,body{margin:0;background:#0b0e15} '
                    b'iframe{display:block;width:316px;height:352px;border:0}</style>'
                    b'<iframe src="/reset_actions.html?embedded=1&amp;source=Codex"></iframe>')
            content_type = "text/html; charset=utf-8"
        elif path == "/capture.html":
            data = (b'<!doctype html><style>html,body{margin:0;background:#000} '
                    b'iframe{display:block;width:600px;height:126px;border:0}</style>'
                    b'<iframe src="/runway.html?review=1&amp;capture=collapsed' + (b'&amp;live=1' if self.live else b'') + b'"></iframe>')
            content_type = "text/html; charset=utf-8"
        elif path == "/runway.html":
            html = (STATIC / "runway.html").read_text(encoding="utf-8")
            payload = self.capture.get("payload") if self.capture else None
            inline = ("<script>window.__captureLive=" + json.dumps(payload).replace("<", "\\u003c") + ";</script>") if payload else ""
            data = html.replace("</body>", inline + '<script src="/screenshot-fixture.js"></script></body>').encode()
            content_type = "text/html; charset=utf-8"
        else:
            return super().do_GET()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        pass




