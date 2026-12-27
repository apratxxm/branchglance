import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import { test } from "node:test";

const app = fs.readFileSync(new URL("../token_tracker/static/app.js", import.meta.url), "utf8");
const baseNow = Date.parse("2026-10-21T10:00:00.000Z");
assert.match(app,/renderLoading\(\);void loadProviderPolicy\(\);void loadQuota\(\);refresh\(\)/,"desktop startup loads policy and quota before the full-stat refresh");

function harness(fetchImpl = async () => ({ ok: true, json: async () => ({ providers: {} }) }), fakeTimers = false) {
  let now = baseNow, fetcher = fetchImpl;
  let nextTimer=1;const timers=new Map();
  const nodes = new Map();
  const node = selector => {
    if (!nodes.has(selector)) nodes.set(selector, { selector, innerHTML: "", textContent: "", value: "", hidden: false, title: "", dataset: {}, attributes: {},
      style: { setProperty() {} }, classList: { add() {}, remove() {}, toggle() {} }, setAttribute(name, value) { this.attributes[name] = String(value); },
      getAttribute(name) { return this.attributes[name] ?? null; }, removeAttribute(name) { delete this.attributes[name]; }, querySelectorAll() { return []; },
      querySelector() { return null; }, addEventListener() {}, removeEventListener() {}, contains() { return false; }, focus() {}, blur() {} });
    return nodes.get(selector);
  };
  class TestDate extends Date { constructor(...args) { super(...(args.length ? args : [now])); } static now() { return now; } }
  const document = { hidden: false, activeElement: null, querySelector: node, querySelectorAll: () => [], addEventListener() {},
    body: { dataset: {}, classList: { toggle() {} } } };
  const context = { window: { __TOKEN_TRACKER_TEST__: true, __TOKEN_TRACKER_RUNWAY__: true, __TOKEN_TRACKER_REFINED__: true, __TOKEN_TRACKER_COMPACT__: true }, document,
    localStorage: { getItem(key) { return key === "tokenTrackerRunwayHiddenSeedV1" ? "1" : null; }, setItem() {} },
    fetch: (...args) => fetcher(...args), Intl, structuredClone, Date: TestDate, Math, Number, JSON, AbortController, AbortSignal,
    setTimeout(fn,delay) { const id=nextTimer++;if(fakeTimers)timers.set(id,{fn,delay});return id; }, clearTimeout(id) { timers.delete(id); }, setInterval() { return 1; } };
  vm.createContext(context); vm.runInContext(app, context);
  return { T: context.window.__tokenTrackerTest, nodes, timers, fireTimer(id) { const timer=timers.get(id);timers.delete(id);now+=timer.delay;timer.fn(); }, setNow(value) { now = value; }, setFetch(value) { fetcher = value; } };
}

const iso = value => new Date(value).toISOString();
const emptySnapshot = (limitsUpdatedAt = null, cache = undefined) => {
  const snapshot = { generatedAt: iso(baseNow - 2000), enabledProviders: ["Codex"], providers: [{ name: "Codex", connected: true, chats: [],
    limitsUpdatedAt, fiveHour: { percent: 20, resetAt: 1_800_000_000 }, weekly: { percent: 30, resetAt: 1_900_000_000 } }] };
  if (cache !== undefined) snapshot.snapshotCache = cache;
  return snapshot;
};

const norm = value => JSON.parse(JSON.stringify(value));
const liveSample = (chats, extra = {}) => ({ generatedAt: iso(baseNow), hostOverlay: null, structureStamp: "s1", graph: { edges: {} }, complete: true, pendingChats: 0, providerPolicies: {}, ...extra, chats });
const chat = (key, title) => ({ key, title, status: "idle" });
const REV = "0123456789abcdef0123456789abcdef";
const REV2 = "fedcba9876543210fedcba9876543210";

test("rebuild from a pristine base reproduces the next full sample (hand-written cases)", () => {
  const { T } = harness();
  const prev = liveSample([chat("a", "A"), chat("b", "B"), chat("c", "C")]);
  const base = T.liveSplitSample(prev);
  const next = liveSample([chat("c", "C2"), chat("a", "A"), chat("d", "D")], { structureStamp: "s2", pendingChats: 1 });
  const body = { delta: true, base: REV, rev: REV2, top: { generatedAt: next.generatedAt, structureStamp: "s2", pendingChats: 1 },
    topRemoved: ["hostOverlay"].filter(() => false), chats: [chat("c", "C2"), chat("d", "D")], removed: ["b"], order: ["c", "a", "d"] };
  const rebuilt = T.liveRebuildDelta(base, body);
  assert.ok(rebuilt, "delta applies");
  assert.deepEqual(norm(rebuilt.sample), norm({ ...next, chats: next.chats }));
});

test("delta rebuild rejects invalid structure without mutating the base", () => {
  const { T } = harness();
  const base = T.liveSplitSample(liveSample([chat("a", "A")]));
  const before = JSON.stringify([...base.chats.entries()]);
  assert.equal(T.liveRebuildDelta(base, { delta: true, base: REV, rev: REV2, top: {}, chats: [chat("a", "A")], order: ["a", "a"] }), null, "duplicate order key");
  assert.equal(T.liveRebuildDelta(base, { delta: true, base: REV, rev: REV2, top: {}, chats: [], order: ["missing"] }), null, "order key not in map");
  assert.equal(T.liveRebuildDelta(base, { delta: true, base: REV, rev: REV2, top: {}, chats: [chat("x", "X")], order: ["a"] }), null, "body chat outside order");
  assert.equal(JSON.stringify([...base.chats.entries()]), before, "base untouched");
});

test("pollLive sends since after a full sample with X-Live-Rev and applies the delta", async () => {
  const calls = [];
  const full = liveSample([chat("a", "A")]);
  const delta = { delta: true, base: REV, rev: REV2, top: { generatedAt: iso(baseNow) }, chats: [chat("a", "A2")], order: ["a"] };
  const { T } = harness(async (url) => {
    calls.push(url);
    if (url === "/api/live" && !calls.some(u => u.startsWith("/api/live?since="))) return { ok: true, headers: { get: n => n === "X-Live-Rev" ? REV : null }, json: async () => full };
    if (url.startsWith("/api/live?since=")) return { ok: true, headers: { get: n => n === "X-Live-Rev" ? REV2 : null }, json: async () => delta };
    return { ok: true, headers: { get: () => null }, json: async () => emptySnapshot() };
  });
  T.state.loading = false; T.state.snapshot = emptySnapshot();
  await T.pollLive();
  assert.equal(T.liveBase.rev, REV);
  T.state.failSince = null;
  await T.pollLive();
  assert.equal(calls.filter(u => u.startsWith("/api/live")).at(-1), "/api/live?since=" + REV, "second poll carries since");
  assert.equal(T.state.live.chats[0].title, "A2", "page sample is the rebuilt delta");
  assert.equal(T.liveBase.rev, REV2);
  assert.equal(T.liveBase.polls, 1);
  assert.ok(!T.state.failSince, "no markFail on a successful delta");
});

test("a waiting chat that live no longer lists stops asking for full refreshes", async () => {
  let chats = [{ ...chat("Codex:kept", "Kept"), id: "kept", provider: "Codex" }];
  const forced = [];
  const { T } = harness(async (url) => {
    if (url.startsWith("/api/live")) return { ok: true, headers: { get: () => null }, json: async () => liveSample(chats) };
    if (url.startsWith("/api/stats") && /refresh=1|force=1/.test(url)) forced.push(url);
    return { ok: true, headers: { get: () => null }, json: async () => ({ ...emptySnapshot(), structureStamp: "s1" }) };
  });
  for (let i = 0; i < 20; i++) await new Promise(resolve => setImmediate(resolve));
  T.state.loading = false; T.state.snapshot = { ...emptySnapshot(), structureStamp: "s1" };
  T.state.pendingOutside.set("Codex:kept", 1);
  T.state.pendingOutside.set("Codex:archived", 1);
  T.state.structuralRefreshAt = baseNow; // no refresh can start, so only the drop rule acts
  await T.pollLive();
  assert.deepEqual([...T.state.pendingOutside.keys()], ["Codex:kept"], "only the chat live still lists keeps waiting");
  chats = [];
  T.state.structuralRefreshAt = 0;
  await T.pollLive();
  assert.equal(T.state.pendingOutside.size, 0);
  assert.deepEqual(forced, [], "nothing is waiting, so no full refresh is asked for");
});

test("a busy chat that full refreshes never include asks for only one of them", async () => {
  let step = 0, forced = 0;
  const { T } = harness(async (url) => {
    if (url.startsWith("/api/live")) return { ok: true, headers: { get: () => null }, json: async () => liveSample([{ ...chat("Codex:busy", "Busy"), id: "busy", provider: "Codex", activityAt: iso(baseNow - 1000 + ++step) }]) };
    if (url.startsWith("/api/stats") && url.includes("refresh=1")) forced++;
    return { ok: true, headers: { get: () => null }, json: async () => ({ ...emptySnapshot(), structureStamp: "s1" }) };
  });
  for (let i = 0; i < 20; i++) await new Promise(resolve => setImmediate(resolve));
  T.state.loading = false; T.state.live = null; T.state.snapshot = { ...emptySnapshot(), structureStamp: "s1" }; forced = 0;
  for (let poll = 0; poll < 6; poll++) {
    T.state.structuralRefreshAt = 0; // lift the throttle: every poll may ask
    await T.pollLive();
    for (let i = 0; i < 20; i++) await new Promise(resolve => setImmediate(resolve));
  }
  assert.ok(step >= 6, "every poll reached live");
  assert.equal(forced, 1, "a new chat asks once, then stops");
  assert.equal(T.state.pendingOutside.size, 0);
});

test("delta mismatch refetches the full sample once and does not markFail", async () => {
  const calls = [];
  const full = liveSample([chat("a", "A")]);
  const { T } = harness(async (url) => {
    calls.push(url);
    if (url.startsWith("/api/live?since=")) return { ok: true, headers: { get: n => n === "X-Live-Rev" ? "ffffffffffffffffffffffffffffffff" : null }, json: async () => ({ delta: true, base: REV, rev: REV2, top: {}, chats: [], order: [] }) };
    if (url === "/api/live") return { ok: true, headers: { get: n => n === "X-Live-Rev" ? REV : null }, json: async () => full };
    return { ok: true, headers: { get: () => null }, json: async () => emptySnapshot() };
  });
  for (let i = 0; i < 20; i++) await new Promise(resolve => setImmediate(resolve));  // let the startup refresh settle
  T.state.loading = false; T.state.snapshot = emptySnapshot();
  await T.pollLive();
  calls.length = 0;
  T.liveBase.rev = REV; T.liveBase.top = {}; T.liveBase.chats = new Map(); T.liveBase.order = []; T.liveBase.polls = 0;
  T.state.failSince = null;
  await T.pollLive();
  assert.deepEqual(calls.filter(u => u.startsWith("/api/live")), [`/api/live?since=${REV}`, "/api/live"], "one full refetch in the same poll");
  assert.ok(!T.state.failSince, "mismatch is not a transport failure");
  assert.equal(T.liveBase.rev, REV);
});

test("full sample without X-Live-Rev resets the base, so the next poll is plain", async () => {
  const calls = [];
  const { T } = harness(async (url) => {
    calls.push(url);
    return { ok: true, headers: { get: () => null }, json: async () => liveSample([chat("a", "A")]) };
  });
  T.state.loading = false; T.state.snapshot = emptySnapshot();
  T.liveBase.rev = REV; T.liveBase.top = {}; T.liveBase.chats = new Map(); T.liveBase.order = []; T.liveBase.polls = 3;
  await T.pollLive();
  assert.equal(T.liveBase.rev, null, "no header, no base");
  await T.pollLive();
  assert.equal(calls.filter(u => u.startsWith("/api/live")).pop(), "/api/live", "next poll is plain");
});

test("every 30th poll omits since and forces a full sample", async () => {
  const calls = [];
  const { T } = harness(async (url) => {
    calls.push(url);
    return { ok: true, headers: { get: n => n === "X-Live-Rev" ? REV : null }, json: async () => liveSample([chat("a", "A")]) };
  });
  T.state.loading = false; T.state.snapshot = emptySnapshot();
  T.liveBase.rev = REV; T.liveBase.top = { generatedAt: "x" }; T.liveBase.chats = new Map([["a", chat("a", "A")]]); T.liveBase.order = ["a"]; T.liveBase.polls = 30;
  await T.pollLive();
  assert.equal(calls.filter(u => u.startsWith("/api/live")).pop(), "/api/live", "polls>=30 is a plain full request");
  assert.equal(T.liveBase.polls, 0);
});

async function until(condition) { for (let i = 0; i < 100; i++) { if (condition()) return; await new Promise(resolve => setImmediate(resolve)); } throw new Error("condition timed out"); }

test("page rebuild reproduces next_full for every server-generated fixture case", () => {
  const cases = JSON.parse(fs.readFileSync(new URL("./fixtures/live_delta_cases.json", import.meta.url), "utf8"));
  assert.ok(cases.length >= 40, "fixture has at least 40 revisions");
  const { T } = harness();
  cases.forEach((c, index) => {
    const base = T.liveSplitSample(c.prev_full);
    assert.ok(base, `case ${index}: pristine base`);
    const rebuilt = T.liveRebuildDelta(base, c.delta_body);
    assert.ok(rebuilt, `case ${index}: delta applies`);
    assert.deepEqual(norm(rebuilt.sample), c.next_full, `case ${index}`);
  });
});

test("delta rebuild rejects an order that drops a base chat without listing it as removed", () => {
  const { T } = harness();
  const base = T.liveSplitSample(liveSample([chat("a", "A"), chat("b", "B")]));
  assert.equal(T.liveRebuildDelta(base, { delta: true, base: REV, rev: REV2, top: {}, chats: [], order: ["a"] }), null);
});

test("the pristine base is isolated from the sample handed to the page", async () => {
  const full = liveSample([chat("a", "A"), chat("b", "B")]);
  const unchanged = { delta: true, base: REV, rev: REV };
  let polls = 0;
  const { T } = harness(async (url) => {
    if (url.startsWith("/api/live")) {
      polls++;
      return polls === 1 ? { ok: true, headers: { get: n => n === "X-Live-Rev" ? REV : null }, json: async () => structuredClone(full) }
        : { ok: true, headers: { get: n => n === "X-Live-Rev" ? REV : null }, json: async () => unchanged };
    }
    return { ok: true, headers: { get: () => null }, json: async () => emptySnapshot() };
  });
  T.state.loading = false; T.state.snapshot = emptySnapshot();
  await T.pollLive();
  T.state.live.chats[0].title = "mutated by the page";
  T.state.live.chats[0].nested = { x: 1 };
  T.state.live.structureStamp = "mutated";
  await T.pollLive();
  assert.equal(polls, 2, "the unchanged revision applied without a refetch");
  assert.deepEqual(norm(T.state.live), norm(full), "rebuild comes from the pristine base, not the handed-out sample");
  T.state.live.chats[1].title = "mutated again";
  await T.pollLive();
  assert.deepEqual(norm(T.state.live), norm(full));
});

test("a full sample is forced once the last full one is a minute old, even before 30 deltas", async () => {
  const calls = [];
  const unchanged = { delta: true, base: REV, rev: REV };
  const h = harness(async (url) => {
    calls.push(url);
    if (url.startsWith("/api/live?since=")) return { ok: true, headers: { get: n => n === "X-Live-Rev" ? REV : null }, json: async () => unchanged };
    if (url === "/api/live") return { ok: true, headers: { get: n => n === "X-Live-Rev" ? REV : null }, json: async () => liveSample([chat("a", "A")]) };
    return { ok: true, headers: { get: () => null }, json: async () => emptySnapshot() };
  });
  const { T } = h;
  for (let i = 0; i < 20; i++) await new Promise(resolve => setImmediate(resolve));
  T.state.loading = false; T.state.snapshot = emptySnapshot();
  await T.pollLive();
  const live = () => calls.filter(u => u.startsWith("/api/live"));
  assert.equal(live().pop(), "/api/live");
  h.setNow(baseNow + 59_000);
  await T.pollLive();
  assert.equal(live().pop(), `/api/live?since=${REV}`, "under a minute: delta");
  assert.ok(T.liveBase.polls < 30);
  h.setNow(baseNow + 60_000);
  await T.pollLive();
  assert.equal(live().pop(), "/api/live", "a minute after the last full sample: full");
});
