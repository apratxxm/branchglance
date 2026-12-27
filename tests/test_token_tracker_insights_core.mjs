// Pure Insights data functions (InsightsCore) from token_tracker/static/dashboard.js.
// Run: INSIGHTS_CORE_SRC=<file> node tests/test_token_tracker_insights_core.mjs
process.env.TZ = "Asia/Kolkata"; // half-hour zone: day boundaries fall inside UTC hours
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const srcPath = process.env.INSIGHTS_CORE_SRC || path.join(here, "..", "token_tracker", "static", "dashboard.js");
const OPEN = "/* insights-core:start */", CLOSE = "/* insights-core:end */";
const full = fs.readFileSync(srcPath, "utf8");
const a = full.indexOf(OPEN), b = full.indexOf(CLOSE);
assert.ok(a >= 0 && b > a, "insights-core markers are present");
const src = full.slice(a + OPEN.length, b);
assert.doesNotMatch(src, /\u00b7|\u2022/, "no middle dots or bullets in the source");
const IC = new Function(src + ";return InsightsCore;")();

// ---- helpers
const EP = (y, mo, d, h = 0, mi = 0) => Math.floor(new Date(y, mo - 1, d, h, mi).getTime() / 1000); // local time
const pad = n => String(n).padStart(2, "0");
const ymd = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const dump = M => JSON.stringify(M, (k, v) => (v instanceof Map ? [...v.entries()] : v));
const COLS = ["h", "model", "kind", "chat", "past", "requests", "tokOut", "tokNew", "tokRead", "costOut", "costNew", "costRead", "flags"];
const JCOLS = ["h", "provider", "model", "kind", "chat", "result", "high", "medium", "low"];
const MODELS = [["Claude", "claude-opus-5-6"], ["Codex", "gpt:6.2"], ["Claude", "shared"], ["Codex", "shared"]];
const CHATS = [
  { id: null, provider: null, title: null, group: "other" },        // 0
  { id: "a1", provider: "Claude", title: "Fix parser", group: null }, // 1
  { id: "b2", provider: "Codex", title: "Visible", group: null },    // 2
  { id: null, provider: "Claude", title: null, group: "agents" },    // 3
  { id: "c3", provider: "Claude", title: null, group: null },        // 4 unnamed
  { id: "d4", provider: "Claude", title: "Same", group: null },      // 5
  { id: "e5", provider: "Codex", title: "Same", group: null },       // 6
];
function windowFor(name) {
  if (name === "30d") { const ls = EP(2026, 11, 24), end = EP(2026, 12, 24); return { ls, end, start: Math.floor(ls / 3600) * 3600 }; }
  if (name === "7d") { const ls = EP(2026, 12, 17), end = EP(2026, 12, 24); return { ls, end, start: Math.floor(ls / 3600) * 3600 }; }
  const end = EP(2026, 12, 23, 12, 20), ls = end - 86400;
  return { ls, end, start: Math.floor(ls / 3600) * 3600 };
}
// row: [h, model, kind, chat, past, requests, tokOut, tokNew, tokRead, costOut, costNew, costRead, flags]
function R(h, m, k, c, o = {}) {
  const cost = o.cost === undefined ? [1e6, 2e6, 3e6] : o.cost;
  return [h, m, k, c, o.past ?? 0, o.req ?? 1, ...(o.tok || [1, 2, 3]), ...(cost || [null, null, null]), o.flags ?? 0];
}
function payloadFor(name, { rows = [], jobs = [], chats = CHATS, models = MODELS, kinds = ["build", "lead", "review"], tagged = true, coverage, observed = "2026-11-01T00:00:00Z" } = {}) {
  const w = windowFor(name);
  return {
    schemaVersion: 1, ledgerRevision: 1, generatedAt: "2026-12-23T09:00:00Z",
    range: { name, start: w.start, localStart: w.ls, end: w.end },
    coverage: coverage ?? { status: "complete", observedFrom: observed, gapCount: 0 },
    pricingVersion: "p-test", service: { state: "live" }, tagged, models, kinds, chats,
    columns: COLS, rows, jobColumns: JCOLS, jobs,
  };
}
// first whole hour (from start) that is local y-mo-d at hour:30
function hourFor(name, y, mo, d, hour) {
  const w = windowFor(name);
  for (let h = 0; h <= 800; h++) {
    const dt = new Date((w.start + h * 3600) * 1000);
    if (ymd(dt) === `${y}-${pad(mo)}-${pad(d)}` && dt.getHours() === hour) return h;
  }
  throw new Error("no hour");
}
let seed = 7;
const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
function randomPayload(name, count) {
  const maxH = Math.floor((windowFor(name).end - 1 - windowFor(name).start) / 3600);
  const rows = [];
  for (let i = 0; i < count; i++) {
    const unpriced = i % 11 === 0;
    rows.push(R(Math.floor(rnd() * (maxH + 1)), Math.floor(rnd() * 4), Math.floor(rnd() * 3), Math.floor(rnd() * 7),
      { past: rnd() < 0.3 ? 1 : 0, req: 1 + Math.floor(rnd() * 3), tok: [Math.floor(rnd() * 1e5), Math.floor(rnd() * 1e5), Math.floor(rnd() * 1e6)],
        cost: unpriced ? null : [Math.floor(rnd() * 1e6), Math.floor(rnd() * 1e6), Math.floor(rnd() * 1e6)], flags: unpriced ? 1 : 0 }));
  }
  const jobs = [];
  for (let i = 0; i < 8; i++) {
    const v = i % 3 === 0 ? null : [i % 2, 1 + (i % 3), i % 4];
    jobs.push([Math.floor(rnd() * (maxH + 1)), i % 2 ? "Claude" : "Codex", i % 4 === 3 ? null : i % 4, i % 3, i % 7, ["ok", "mid", "bad"][i % 3],
      v ? v[0] : null, v ? v[1] : null, v ? v[2] : null]);
  }
  return payloadFor(name, { rows, jobs });
}

// ---- decode: buckets, clamping, half-hour zone
{
  const rows = [R(0, 0, 0, 0, { tok: [1, 1, 1] }), R(47, 0, 0, 0), R(48, 0, 0, 0), R(49, 0, 0, 0)];
  const M = IC.decode(payloadFor("7d", { rows }));
  assert.equal(M.range, "7d");
  assert.equal(M.hourly, false);
  assert.equal(M.n, 7);
  assert.deepEqual(M.buckets.map(b => ymd(b.date)), ["2026-12-17", "2026-12-18", "2026-12-19", "2026-12-20", "2026-12-21", "2026-12-22", "2026-12-23"]);
  // the first row is 23:30 on the day before localStart, so it clamps into Dec 17
  assert.deepEqual(M.facts.map(f => f.i), [0, 1, 1, 2]);
  assert.equal(M.facts[0].h, 0);
  assert.equal(M.facts[1].h, 22); // 22:30 IST on Dec 18
  assert.equal(M.facts[1].q, 3);
  assert.equal(M.facts[1].at, windowFor("7d").start + 47 * 3600);
  assert.equal(M.facts[0].tok.length, 3);
  assert.equal(M.facts[0].t, 3);
  assert.equal(M.facts[0].usd, 6);
  assert.equal(M.since, null);
  assert.equal(M.hasKind, true);
}
{
  const w = windowFor("24h"), hl = Math.floor((w.end - 1 - w.start) / 3600);
  const M = IC.decode(payloadFor("24h", { rows: [R(hl, 0, 0, 0), R(hl - 23, 0, 0, 0), R(hl - 30, 0, 0, 0)] }));
  assert.equal(M.hourly, true);
  assert.equal(M.buckets.length, 24);
  const last = +M.buckets[23].date;
  assert.ok(last <= (w.end - 1) * 1000 && (w.end - 1) * 1000 < last + 3600e3, "last bucket holds end-1");
  assert.deepEqual(M.facts.map(f => f.i), [23, 0, 0]);
}
{
  // the first hour of the window is 23:30 on the day before localStart: it clamps to bucket 0
  const M = IC.decode(payloadFor("30d", { rows: [R(0, 0, 0, 0)] }));
  assert.equal(M.facts[0].i, 0);
  assert.equal(M.buckets.length, 30);
  assert.equal(ymd(M.buckets[0].date), "2026-11-24");
  assert.equal(ymd(M.buckets[29].date), "2026-12-23");
}

// ---- chats, models, kinds
{
  const w = windowFor("30d");
  const rows = [
    R(hourFor("30d", 2026, 12, 3, 12), 0, 0, 4),      // unnamed chat, first row Dec 3
    R(hourFor("30d", 2026, 12, 5, 9), 0, 0, 4),
    R(hourFor("30d", 2026, 12, 1, 8), 0, 0, 1),       // named chat
    R(hourFor("30d", 2026, 12, 4, 8), 1, 0, 3),       // agents group (Claude-named) on a Codex row
    R(hourFor("30d", 2026, 12, 6, 8), 2, 0, 5),
    R(hourFor("30d", 2026, 12, 6, 9), 3, 0, 6),       // same title, other provider
    R(hourFor("30d", 2026, 12, 7, 9), 3, 0, 2),
    R(hourFor("30d", 2026, 12, 8, 9), 0, 0, 0),
  ];
  const M = IC.decode(payloadFor("30d", { rows }));
  assert.equal(M.chats.get("Claude:c3").name, "Unnamed, Dec 3");
  assert.equal(M.chats.get("Claude:a1").name, "Fix parser");
  assert.equal(M.chats.get("agents:Claude").name, "Older agents");
  assert.equal(M.chats.get("agents:Claude").group, "agents");
  assert.equal(M.chats.get("other").name, "Other chats");
  assert.equal(M.chats.get("other").provider, null);
  assert.equal(M.chats.get("Claude:d4").name, "Same");
  assert.equal(M.chats.get("Codex:e5").name, "Same");
  assert.ok(M.chats.get("Claude:c3").first instanceof Date);
  assert.equal(ymd(M.chats.get("Claude:c3").first), "2026-12-03");
  // model keys: shared names gain the provider; key contains ':' and stays whole
  assert.ok(M.models.has("shared (Claude)") && M.models.has("shared (Codex)"));
  assert.equal(M.models.get("shared (Codex)").provider, "Codex");
  assert.ok(M.models.has("gpt:6.2"));
  assert.ok(M.models.has("claude-opus-5-6"));
  assert.ok(IC.decode(payloadFor("30d", { rows }), { modelName: s => "M-" + s }).models.has("M-shared (Claude)"));
  assert.ok(IC.decode(payloadFor("30d", { rows }), { modelName: s => "M-" + s }).models.has("M-claude-opus-5-6"));
}
{
  // hidden chats fold into "other" and their titles appear nowhere in M
  const rows = [R(hourFor("30d", 2026, 12, 2, 10), 0, 0, 1), R(hourFor("30d", 2026, 12, 2, 11), 0, 0, 2)];
  const M = IC.decode(payloadFor("30d", { rows }), { hiddenChats: new Set(["Claude:a1"]) });
  assert.deepEqual(M.facts.map(f => f.c), ["other", "Codex:b2"]);
  assert.equal(M.chats.has("Claude:a1"), false);
  assert.equal(M.chats.get("other").name, "Other chats");
  assert.doesNotMatch(dump(M), /Fix parser/);
}
{
  const rows = [R(5, 0, 0, 0), R(6, 0, 1, 0), R(7, 0, 2, 0), R(8, 0, 3, 0), R(9, 0, 4, 0), R(10, 0, 5, 0)];
  const M = IC.decode(payloadFor("30d", { rows, kinds: ["lead", "research", "check", "review", "build", "chore"], tagged: false }));
  assert.deepEqual(M.facts.map(f => f.k), ["Your chats", "Research", "Check", "Review", "General", "Other"]);
  const T = IC.decode(payloadFor("30d", { rows, kinds: ["build", "lead", "chore", "zzz"], tagged: true }));
  assert.equal(T.tagged, true);
  assert.deepEqual(T.facts.slice(0, 4).map(f => f.k), ["Build", "Lead", "Chore", "Other"]);
}

// ---- jobs
{
  const jobs = [[0, "Claude", 0, 0, 0, "ok", null, null, null], [1, "Codex", null, 1, 1, "mid", 2, 0, 1], [2, "Claude", 2, 2, 0, "bad", null, 0, null]];
  const M = IC.decode(payloadFor("30d", { jobs }));
  assert.equal(M.jobs.length, 3);
  assert.equal(M.jobs[0].m, "claude-opus-5-6");
  assert.equal(M.jobs[0].v, null);
  assert.equal(M.jobs[0].r, "ok");
  assert.equal(M.jobs[1].m, null);
  assert.deepEqual(M.jobs[1].v, [2, 0, 1]);
  assert.equal(M.jobs[1].k, "Lead");
  assert.deepEqual(M.jobs[2].v, [0, 0, 0]);
  assert.equal(M.jobs[2].m, "shared (Claude)");
  assert.equal(M.jobs[2].p, "Claude");
  assert.equal(M.jobs[2].r, "bad");
}

// ---- unknown cost is not zero; flags
{
  const rows = [R(10, 0, 0, 0, { cost: null, flags: 1 }), R(11, 1, 0, 0, { cost: [1e6, 1e6, 1e6] })];
  const M = IC.decode(payloadFor("30d", { rows }));
  assert.equal(M.facts[0].usd, null);
  const c = IC.totals(M.facts, true);
  assert.equal(c.missing, true);
  assert.equal(c.value, 3);
  assert.equal(IC.totals(M.facts, false).missing, false);
  assert.equal(IC.totals(M.facts, false).value, 12); // tokens still known: 6 per row
  const low = IC.decode(payloadFor("30d", { rows: [R(3, 0, 0, 0, { flags: 2 }), R(4, 0, 0, 0, { flags: 4 })] }));
  const t = IC.totals(low.facts, true);
  assert.equal(t.atLeast, true);
  assert.equal(t.incomplete, true);
  assert.equal(IC.totals([], true).value, 0);
}

// ---- selections on a random month
const bigPayload = randomPayload("30d", 400);
const big = IC.decode(bigPayload);
const val = (f, c) => IC.value(f, c);
{
  const all = big.facts;
  const sumW = (sel, c) => { const w = IC.weight(sel, c); return all.reduce((s, f) => s + val(f, c) * w(f), 0); };
  assert.equal(IC.weight(null, false)(all[0]), 1);
  assert.equal(all.filter(IC.weight("b:3", false)).length, all.filter(f => f.i === 3).length);
  assert.equal(all.filter(IC.weight("q:2", false)).length, all.filter(f => f.q === 2).length);
  assert.equal(all.filter(IC.weight("m:gpt:6.2", false)).length, all.filter(f => f.m === "gpt:6.2").length);
  assert.ok(all.some(f => f.m === "gpt:6.2"));
  assert.equal(all.filter(IC.weight("k:Review", false)).length, all.filter(f => f.k === "Review").length);
  assert.equal(all.filter(IC.weight("r:shared (Codex)|Lead", false)).length, all.filter(f => f.m === "shared (Codex)" && f.k === "Lead").length);
  assert.equal(all.filter(IC.weight("c:Claude:a1", false)).length, all.filter(f => f.c === "Claude:a1").length);
  assert.equal(all.filter(IC.weight("s:" + all[0].i + "_" + all[0].q, false)).length, all.filter(f => f.i === all[0].i && f.q === all[0].q).length);
  assert.equal(sumW("t:" + (windowFor("30d").start + 100 * 3600), false), all.filter(f => f.at <= windowFor("30d").start + 100 * 3600).reduce((s, f) => s + f.t, 0));
  // part shares: x:0 + x:1 + x:2 gives back the whole value, in both views
  for (const c of [false, true]) {
    const parts = [0, 1, 2].map(j => sumW("x:" + j, c));
    assert.ok(Math.abs(parts.reduce((x, y) => x + y, 0) - IC.totals(all, c).value) < 1e-9, `x shares sum (useCost ${c})`);
  }
  // hand-summed totals and provider selections
  let expTok = 0, expCost = 0, expCostKnown = 0;
  const perProv = { Claude: 0, Codex: 0 };
  for (const r of bigPayload.rows) {
    const tk = r[6] + r[7] + r[8];
    expTok += tk;
    perProv[MODELS[r[1]][0]] += tk;
    if (r[9] != null) { expCost += (r[9] + r[10] + r[11]) / 1e6; expCostKnown++; }
  }
  assert.equal(IC.totals(all, false).value, expTok);
  assert.ok(Math.abs(IC.totals(all, true).value - expCost) < 1e-9);
  assert.ok(expCostKnown > 0 && expCostKnown < all.length);
  assert.equal(sumW("p:Claude", false) + sumW("p:Codex", false), expTok);
  assert.equal(sumW("p:Claude", false), perProv.Claude);
  assert.equal(sumW("p:Codex", false), perProv.Codex);
  assert.ok(Math.abs(sumW("p:Claude", true) + sumW("p:Codex", true) - expCost) < 1e-9);
  // selections that match nothing are invalid; hourly ranges have no day or part-of-day selections
  assert.equal(IC.selectionValid(big, "p:Nobody"), false);
  assert.equal(IC.selectionValid(big, null), true);
  assert.equal(IC.selectionValid(big, "p:Codex"), true);
  assert.equal(IC.selectionValid(big, "x:0", true), true);
  const H = IC.decode(payloadFor("24h", { rows: [R(0, 0, 0, 0)] }));
  assert.equal(IC.selectionValid(H, "q:0"), false);
  assert.equal(IC.selectionValid(H, "s:0_0"), false);
}
// jobs match the same selections; x always matches
{
  const j = big.jobs[0];
  assert.equal(IC.jobMatches(j, "x:1"), true);
  assert.equal(IC.jobMatches(j, null), true);
  assert.equal(IC.jobMatches(j, "p:" + j.p), true);
  assert.equal(IC.jobMatches(j, "p:Nobody"), false);
  assert.equal(IC.jobMatches(j, "t:" + (j.at - 1)), false);
  assert.equal(IC.jobMatches(j, "t:" + j.at), true);
}

// ---- planMultiple
{
  const rows = [R(10, 0, 0, 0), R(11, 1, 0, 0)];
  const ok = IC.decode(payloadFor("30d", { rows }));
  const total = ok.facts.reduce((s, f) => s + f.usd, 0);
  assert.deepEqual(IC.planMultiple(ok, { Claude: 20, Codex: 30 }), { times: total / 50, atLeast: false });
  assert.equal(IC.planMultiple(ok, { Claude: 20 }), null, "Codex has usage but no price");
  assert.equal(IC.planMultiple(ok, { Claude: 20, Codex: 0 }), null);
  assert.equal(IC.planMultiple(IC.decode(payloadFor("7d", { rows })), { Claude: 20, Codex: 30 }), null, "not 30d");
  assert.equal(IC.planMultiple(IC.decode(payloadFor("30d", { rows: [R(10, 0, 0, 0, { cost: null, flags: 1 })] })), { Claude: 20 }), null, "nothing priced");
  assert.deepEqual(IC.planMultiple(IC.decode(payloadFor("30d", { rows: [R(10, 0, 0, 0), R(11, 0, 0, 0, { cost: null, flags: 1 })] })), { Claude: 20 }), { times: 6 / 20, atLeast: true }, "unpriced row");
  assert.deepEqual(IC.planMultiple(IC.decode(payloadFor("30d", { rows: [R(10, 0, 0, 0, { flags: 2 })] })), { Claude: 20 }), { times: 6 / 20, atLeast: true }, "lower bound");
  assert.deepEqual(IC.planMultiple(IC.decode(payloadFor("30d", { rows: [R(10, 0, 0, 0), R(11, 1, 0, 0, { flags: 4 })] })), { Claude: 20, Codex: 30 }), { times: 6 / 50, atLeast: true }, "Codex input without its cached count is priced too high to count");
  assert.deepEqual(IC.planMultiple(IC.decode(payloadFor("30d", { rows: [R(10, 0, 0, 0, { flags: 2 })] })), { Claude: 20, Codex: null }), { times: 6 / 20, atLeast: true, only: ["Claude"] }, "a plan without a price is not counted, so the counted one is named");
  assert.deepEqual(IC.planMultiple(IC.decode(payloadFor("30d", { rows: [R(10, 0, 0, 0, { flags: 2 })] })), { Claude: 20, Codex: 30 }), { times: 6 / 50, atLeast: true }, "a plan with unread usage still counts");
  assert.deepEqual(IC.planMultiple(IC.decode(payloadFor("30d", { rows, coverage: { status: "catching-up", observedFrom: "2026-11-01T00:00:00Z", gapCount: 0 } })), { Claude: 20, Codex: 30 }), { times: total / 50, atLeast: true }, "coverage incomplete");
  assert.deepEqual(IC.planMultiple(IC.decode(payloadFor("30d", { rows, observed: "2026-12-01T00:00:00Z" })), { Claude: 20, Codex: 30 }), { times: total / 50, atLeast: true }, "history starts after range");
  assert.deepEqual(IC.planMultiple(IC.decode(payloadFor("30d", { rows: [R(10, 0, 0, 0)] })), { Claude: 20 }), { times: 6 / 20, atLeast: false });
}

// ---- formatting and small maths
{
  assert.deepEqual(IC.r100([1, 1, 1]), [34, 33, 33]);
  assert.deepEqual(IC.r100([0, 0]), [0, 0]);
  assert.deepEqual(IC.r100([5, 0, 0]), [100, 0, 0]);
  assert.deepEqual(IC.r100([2, 1]), [67, 33]);
  for (let k = 0; k < 300; k++) {
    const arr = Array.from({ length: 1 + (k % 6) }, () => Math.floor(rnd() * 50));
    const out = IC.r100(arr);
    if (arr.every(v => v === 0)) assert.ok(out.every(v => v === 0));
    else { assert.equal(out.reduce((x, y) => x + y, 0), 100); assert.ok(out.every(Number.isInteger) && out.every(v => v >= 0)); }
  }
  assert.equal(IC.usd(3.5), "$3.50");
  assert.equal(IC.usd(10), "$10");
  assert.equal(IC.usd(1234.4), "$1,234");
  assert.equal(IC.tokens(120), "120");
  assert.equal(IC.tokens(950e3), "950K");
  assert.equal(IC.tokens(45e6), "45M");
  assert.equal(IC.tokens(1.23e9), "1.23B");
  assert.equal(IC.pct(0), "0%");
  assert.equal(IC.pct(0.004), "under 1%");
  assert.equal(IC.pct(0.42), "42%");
  assert.equal(IC.nice(0), 1);
  assert.equal(IC.nice(7), 8);
  assert.equal(IC.nice(1234), 1600);
  const sorted = Array.from({ length: 100 }, (_, i) => i + 1);
  assert.equal(IC.heatLevel(100, sorted), 5);
  assert.equal(IC.heatLevel(1, sorted), 0);
  assert.equal(IC.heatLevel(50, sorted), 1);
  assert.equal(IC.heatLevel(5, []), 0);
  assert.equal(IC.sum(new Map([["a", 2], ["b", 3]])), 5);
  assert.deepEqual(IC.rank(new Map([["a", 2], ["b", 3]])), [["b", 3], ["a", 2]]);
  assert.deepEqual([...IC.group(big.facts.slice(0, 3), () => "k", f => 0)], []);
}

// ---- history off: decodeUsage, limitBuckets
{
  const ins = {
    providers: [
      { name: "Claude", series: [{ date: "2026-12-22", tokens: 100, apiEquivalentCost: 1.5 }, { date: "2026-12-23", tokens: 50, apiEquivalentCost: null }],
        models: [{ name: "opus", tokens: 150, apiEquivalentCost: 1.5, unpriced: false, lowerBound: false }, { name: "mystery", tokens: 50, apiEquivalentCost: null, unpriced: true, lowerBound: false }] },
      { name: "Codex", series: [{ date: "2026-12-22", tokens: 7, apiEquivalentCost: null }],
        models: [{ name: "opus", tokens: 7, apiEquivalentCost: null, unpriced: true, lowerBound: false }] },
      { name: "Hidden", series: [{ date: "2026-12-22", tokens: 999, apiEquivalentCost: 5 }], models: [{ name: "secret-model", tokens: 999, apiEquivalentCost: 5 }] },
    ],
    limitDays: [{ date: "2026-12-22", provider: "Claude", fiveHour: 100, weekly: 50, hit: true }, { date: "2026-12-23", provider: "Codex", fiveHour: 20, weekly: 30, hit: false }],
  };
  const U = IC.decodeUsage(ins, "7d", { hidden: new Set(["Hidden"]) });
  assert.equal(U.hasKind, false);
  assert.equal(U.tagged, false);
  assert.equal(U.hourly, false);
  assert.equal(U.buckets.length, 2);
  assert.equal(U.facts.length, 4);
  assert.ok(U.facts.every(f => f.p !== "Hidden"));
  assert.doesNotMatch(dump(U), /secret-model|Hidden/);
  const claudeDay1 = U.facts.find(f => f.p === "Claude" && f.i === 0);
  assert.equal(claudeDay1.t, 100);
  assert.equal(claudeDay1.usd, 1.5);
  assert.equal(U.facts.find(f => f.p === "Claude" && f.i === 1).usd, null);
  assert.equal(U.facts.find(f => f.p === "Codex" && f.i === 0).usd, null);
  assert.deepEqual(U.modelTotals.map(m => [m.name, m.provider, m.t, m.usd, m.partial]), [
    ["opus (Claude)", "Claude", 150, 1.5, false],
    ["mystery", "Claude", 50, null, true],
    ["opus (Codex)", "Codex", 7, null, true],
  ]);
  assert.equal(IC.planMultiple(U, { Claude: 1, Codex: 1 }), null);
  assert.deepEqual([...IC.limitBuckets(ins.limitDays, U).entries()], [[0, ["Claude"]]]);
  // history off, hourly: series dates carry an offset; no limit marks on hourly
  const hourly = { providers: [{ name: "Claude", series: [{ date: "2026-12-23T10:00:00+05:30", tokens: 5, apiEquivalentCost: 0.1 }, { date: "2026-12-23T11:00:00+05:30", tokens: 6, apiEquivalentCost: 0.2 }], models: [] }],
    limitDays: [{ date: "2026-12-23", provider: "Claude", hit: true }] };
  const HU = IC.decodeUsage(hourly, "24h");
  assert.equal(HU.hourly, true);
  assert.equal(HU.buckets.length, 2);
  assert.equal(IC.limitBuckets(hourly.limitDays, HU).size, 0);
}
// The daily fallback: today for 24 hours, and no day from before the range
{
  const now = new Date(2026, 11, 23, 9), day = (date, tokens) => ({ date, tokens, apiEquivalentCost: null });
  const fallback = { fallback: true, providers: [{ name: "Claude", series: [day("2026-12-10", 1000), day("2026-12-17", 10), day("2026-12-22", 200), day("2026-12-23", 3)], models: [] }] };
  const total = range => IC.decodeUsage(fallback, range, { now }).facts.reduce((a, f) => a + f.t, 0);
  assert.deepEqual([total("24h"), total("7d"), total("30d")], [3, 213, 1213]);
  assert.equal(IC.decodeUsage(fallback, "24h", { now }).hourly, false);
}
// Two ids with one name are one model; a missing price makes the sum a floor
{
  const models = (...costs) => IC.decodeUsage({ providers: [{ name: "Codex", series: [], models: costs.map((c, i) => ({ name: "gpt" + (i ? " long" : ""), tokens: 10, apiEquivalentCost: c })) }] },
    "7d", { modelName: id => id.replace(" long", "") }).modelTotals.map(m => [m.name, m.t, m.usd, m.partial]);
  assert.equal(JSON.stringify(models(1, 2)), '[["gpt",20,3,false]]');
  assert.equal(JSON.stringify(models(1, null)), '[["gpt",20,1,true]]');
  assert.equal(JSON.stringify(models(null, null)), '[["gpt",20,null,false]]');
}
// limitBuckets on history-on data
{
  const M = IC.decode(payloadFor("7d", { rows: [R(0, 0, 0, 0)] }));
  const m = IC.limitBuckets([
    { date: "2026-12-19", provider: "Claude", fiveHour: 100, weekly: 40, hit: true },
    { date: "2026-12-20", provider: "Codex", fiveHour: 10, weekly: 10, hit: false },
    { date: "2026-12-01", provider: "Claude", fiveHour: 100, weekly: 40, hit: true },
  ], M);
  assert.deepEqual([...m.entries()], [[2, ["Claude"]]]);
  assert.equal(IC.limitBuckets([{ date: "2026-12-19", provider: "Claude", hit: true }], IC.decode(payloadFor("24h", { rows: [] }))).size, 0);
}

// ---- payload that does not parse as expected throws, never guesses
assert.throws(() => IC.decode(payloadFor("30d", { rows: [R(1, 9, 0, 0)] })), /bad model index/);
assert.throws(() => IC.decode({ ...payloadFor("30d"), range: { name: "all", start: 0, localStart: 0, end: 1 } }), /unknown range/);

// ---- several selections: same type adds, different types narrow, a second click removes
{
  const facts = [{ m: "a", k: "x", p: "Claude", i: 0 }, { m: "b", k: "x", p: "Claude", i: 1 }, { m: "a", k: "y", p: "Codex", i: 1 }];
  const of = s => f => ({ m: f.m, k: f.k, p: f.p, b: String(f.i), s: f.i + "_0" })[s[0]] === s.slice(2) ? 1 : 0;
  const lit = sels => facts.map(IC.combine(sels, of));
  assert.deepEqual(lit([]), [1, 1, 1]);
  assert.deepEqual(lit(["m:a", "m:b"]), [1, 1, 1]);
  assert.deepEqual(lit(["m:a", "k:x"]), [1, 0, 0]);
  assert.deepEqual(lit(["m:a", "m:b", "k:x"]), [1, 1, 0]);
  assert.deepEqual(lit(["p:Codex", "m:b"]), [0, 0, 0]);
  assert.deepEqual(lit(["b:0", "s:1_0"]), [1, 1, 1], "days and day parts add together");
  // parts of an answer are disjoint shares, so two of them sum and never pass the whole
  const half = IC.combine(["x:0", "x:1", "m:a"], s => s[0] === "x" ? () => (s === "x:0" ? 0.25 : 0.5) : of(s));
  assert.deepEqual(facts.map(half), [0.75, 0, 0.75]);
  let sels = IC.toggle([], "m:a");
  sels = IC.toggle(sels, "k:x");
  assert.deepEqual(sels, ["m:a", "k:x"]);
  assert.deepEqual(IC.toggle(sels, "m:a"), ["k:x"]);
}
// ---- a part above the cap is drawn at the cap, the others in true proportion
{
  const over = IC.drawnShares([6, 4, 90]);
  assert.equal(over.cut, true);
  assert.equal(over.widths[2], 0.5);
  assert.ok(Math.abs(over.widths[0] - 0.3) < 1e-9 && Math.abs(over.widths[1] - 0.2) < 1e-9);
  assert.deepEqual(IC.drawnShares([30, 30, 40]), { widths: [0.3, 0.3, 0.4], cut: false });
  assert.deepEqual(IC.drawnShares([25, 25, 50]).cut, false, "exactly at the cap is drawn true");
  assert.deepEqual(IC.drawnShares([0, 0, 10]), { widths: [0, 0, 1], cut: false }, "nothing else to make room for");
  assert.deepEqual(IC.drawnShares([0, 0, 0]), { widths: [0, 0, 0], cut: false });
}

// ---- the columns added for job cost, context size, thinking and breaks
{
  const h = hourFor("30d", 2026, 12, 20, 10);
  const p = payloadFor("30d", { rows: [R(h, 0, 0, 1), R(h, 0, 0, 1), R(h, 1, 0, 2)], jobs: [[h, "Claude", 0, 0, 1, "ok", null, null, null]] });
  // An older payload has none of them: everything is unknown, nothing is zero.
  const old = IC.decode(p);
  assert.equal(old.breaks, null);
  assert.equal(IC.thinking(old.facts), null);
  assert.ok(old.facts.every(f => f.peak === null));
  assert.equal(old.jobs[0].end, null);
  assert.equal(IC.perJob(old.jobs, true).value, null);

  p.columns = [...COLS, "peak", "thinkTok", "thinkOf"];
  p.rows = [[...p.rows[0], 150000, 40, 100], [...p.rows[1], 720000, 0, 0], [...p.rows[2], null, 10, 100]];
  p.jobColumns = [...JCOLS, "cost", "tokens", "flags", "end"];
  p.jobs = [[...p.jobs[0], 3e6, 900, 0, "finished"]];
  p.breaks = { columns: ["h", "model", "kind", "chat", "past", "tokens", "cost", "count"], tracked: 9, requests: 10,
    rows: [[h, 0, 0, 1, 1, 5000, 2e6, 3], [h, 2, 1, 0, 0, 70, null, 1]] };
  const M = IC.decode(p);
  assert.equal(IC.thinking(M.facts), 0.25, "of the output that says so");
  assert.deepEqual(M.facts.map(f => f.peak), [150000, 720000, null], "Codex has none");
  assert.deepEqual([M.jobs[0].usd, M.jobs[0].t, M.jobs[0].end], [3, 900, "finished"]);
  assert.deepEqual([M.breaks.tracked, M.breaks.requests], [9, 10]);
  const [one, two] = M.breaks.rows;
  assert.deepEqual([one.i, one.m, one.k, one.c, one.t, one.usd, one.n], [M.facts[0].i, M.facts[0].m, M.facts[0].k, M.facts[0].c, 5000, 2, 3]);
  assert.equal(two.usd, null, "an unpriced break has no cost");
  assert.throws(() => IC.decode({ ...p, breaks: { ...p.breaks, rows: [[h, 99, 0, 1, 0, 1, 1, 1]] } }), /bad model index/);
}
// ---- cost per finished job
{
  const job = (end, usd, t = 100, flags = 0) => ({ end, usd, t, flags });
  assert.equal(IC.perJob([], true).value, null);
  assert.deepEqual(IC.perJob([job("unfinished", 5, 100, 1), job(null, 1)], true),
    { value: null, done: 0, failed: 1, none: 1, atLeast: false }, "nothing finished, so no figure, but what has no result still counts");
  assert.deepEqual(IC.perJob([job("finished", 2), job("finished", 4), job("unfinished", 6), job(null, 50)], true),
    { value: 6, done: 2, failed: 1, none: 1, atLeast: false }, "a failed try is paid for by the finished ones; no result is left out");
  assert.equal(IC.perJob([job("finished", 2), job("finished", 4), job("unfinished", 6)], false).value, 150);
  assert.deepEqual(IC.perJob([job("finished", 2), job("finished", null, null)], true),
    { value: 2, done: 2, failed: 0, none: 0, atLeast: false }, "a job without recorded use is counted but adds nothing to the average");
  assert.deepEqual(IC.perJob([job("finished", 2), job("finished", null)], true), { value: 1, done: 2, failed: 0, none: 0, atLeast: true });
  assert.equal(IC.perJob([job("finished", 2, 100, 1)], true).atLeast, true, "partly priced is a floor");
  assert.deepEqual(IC.perJob([job("finished", null)], true), { value: null, done: 1, failed: 0, none: 0, atLeast: false }, "unpriced is never $0");
}

console.log("insights core: ok");
// ---- a review that asked for changes did its job
assert.equal(IC.ended({ r: "mid", end: null, v: [0, 1, 0] }), "ok");
assert.equal(IC.ended({ r: "mid", end: null, v: null }), "mid");
assert.equal(IC.ended({ r: "mid", end: "unfinished", v: [0, 1, 0] }), "mid", "a review that did not finish is partial");
// ---- the change from the 30 days before
{
  const now = (t, usd, flags = 0, p = "Claude") => ({ p, t, usd, flags });
  const M = (facts, by, more = {}) => ({ range: "30d", facts, previous: { complete: true, activeDays: 5, by, ...more } });
  const round = c => c && [Math.round(c.by * 100), c.tokens, c.cause];
  assert.deepEqual(round(IC.change(M([now(120, 12)], [now(100, 10)]), true)), [20, false, "more tokens"]);
  assert.deepEqual(round(IC.change(M([now(102, 12)], [now(100, 10)]), true)), [20, false, "a costlier mix"]);
  assert.deepEqual(round(IC.change(M([now(98, 8)], [now(100, 10)]), true)), [-20, false, "a cheaper mix"]);
  assert.deepEqual(round(IC.change(M([now(110, 12)], [now(100, 10)]), true)), [20, false, ""], "half and half has no single cause");
  assert.deepEqual(round(IC.change(M([now(90, 12)], [now(100, 10)]), true)), [20, false, ""], "opposite signs have no single cause");
  assert.deepEqual(round(IC.change(M([now(120, 12)], [now(100, 10)]), false)), [20, true, ""]);
  assert.deepEqual(round(IC.change(M([now(120, null)], [now(100, 10)]), true)), [20, true, ""], "unpriced use now falls back to tokens");
  assert.deepEqual(round(IC.change(M([now(120, 12)], [now(100, null)]), true)), [20, true, ""], "unpriced use before falls back to tokens");
  assert.equal(IC.change(M([now(120, 12)], [now(100, 10)], { activeDays: 4 }), true), null);
  assert.equal(IC.change(M([now(120, 12)], [now(100, 10)], { complete: false }), true), null);
  assert.equal(IC.change({ ...M([now(120, 12)], [now(100, 10)]), range: "7d" }, true), null);
  assert.equal(IC.change({ range: "30d", facts: [], previous: null }, true), null);
}
// ---- how full finished plan weeks got
{
  const day = (d, weekly) => ({ date: `2026-12-${pad(d)}`, provider: "Claude", fiveHour: 10, weekly });
  const week = (from, top, n = 7) => Array.from({ length: n }, (_, i) => day(from + i, top * (i + 1) / n));
  assert.equal(IC.weekPeak([...week(1, 80), ...week(8, 60), ...week(15, 20)], "Claude"), 70, "the running week does not count");
  assert.equal(IC.weekPeak([...week(1, 80), ...week(8, 20)], "Claude"), null, "one finished week is not a habit");
  assert.equal(IC.weekPeak([...week(1, 80), ...week(8, 90, 3), ...week(15, 20)], "Claude"), null, "a week with under four readings does not count");
  assert.equal(IC.weekPeak([...week(1, 80), ...week(8, 60), ...week(15, 20)], "Codex"), null);
  assert.equal(IC.weekPeak(null, "Claude"), null);
}
// ---- what unfinished jobs took, and the average run
{
  const job = (end, usd, t = 100, flags = 0) => ({ end, usd, t, flags });
  assert.deepEqual(IC.unfinished([job("finished", 5), job("unfinished", 2), job("blocked", 3, 100, 1), job("unfinished", null), job(null, 9)], true),
    { value: 5, n: 2, atLeast: true });
  assert.deepEqual(IC.unfinished([job("unfinished", null, 50)], false), { value: 50, n: 1, atLeast: false });
  assert.deepEqual(IC.perRun([job(null, 2), job(null, 4), job(null, null)], true), { value: 3, n: 2, of: 3, atLeast: false });
  assert.equal(IC.perRun([], true).value, null);
}
