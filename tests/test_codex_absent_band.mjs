import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

// A Codex band the plan does not report (free plan has no 5-hour window) is an absent reading.
// It must replace a saved last-known value, an older absent must not erase a newer real reading,
// and a failed read is not absent. Claude carries no absent flags and is unchanged.
const app = fs.readFileSync(new URL("../token_tracker/static/app.js", import.meta.url), "utf8");
const fixedNow = Date.UTC(2026, 11, 10, 12, 0, 0);
const iso = (ms) => new Date(ms).toISOString();

function boot() {
  const nodes = new Map();
  const node = (selector) => {
    if (!nodes.has(selector)) nodes.set(selector, {
      innerHTML: "", textContent: "", value: "", hidden: false, title: "", className: "", dataset: {}, attributes: {},
      offsetHeight: 0, style: { setProperty() {} }, contains() { return false; }, querySelectorAll() { return []; },
      setAttribute(k, v) { this.attributes[k] = String(v); }, getAttribute(k) { return this.attributes[k] ?? null; },
      classList: { toggle() {}, add() {}, remove() {} }, addEventListener() {}, removeEventListener() {},
      hasAttribute() { return true; }, focus() {},
    });
    return nodes.get(selector);
  };
  class TestDate extends Date { constructor(...args) { super(...(args.length ? args : [fixedNow])); } static now() { return fixedNow; } }
  const saved = new Map();
  const context = {
    window: { __TOKEN_TRACKER_TEST__: true, __TOKEN_TRACKER_RUNWAY__: true, __TOKEN_TRACKER_REFINED__: true, __TOKEN_TRACKER_COMPACT__: true },
    document: {
      body: { dataset: {}, classList: { toggle() {}, add() {}, remove() {} } },
      querySelector: (selector) => (selector === "#source-switch" ? null : node(selector)),
      querySelectorAll() { return []; }, documentElement: { style: { setProperty() {} } }, hidden: false, activeElement: null,
      addEventListener() {},
    },
    localStorage: { getItem: (key) => saved.get(key) ?? null, setItem: (key, value) => saved.set(key, String(value)) },
    fetch: async () => ({ ok: true, json: async () => ({ ok: true }) }), Intl, Date: TestDate, Math, Number, JSON, AbortController, AbortSignal,
    setTimeout: () => 0, clearTimeout() {}, setInterval() { return 0; },
  };
  context.window.addEventListener = () => {};
  vm.createContext(context);
  vm.runInContext(app, context);
  return { T: context.window.__tokenTrackerTest, node };
}

const ago = (minutes) => fixedNow - minutes * 60000;
const future = (hours) => fixedNow / 1000 + hours * 3600;
const codexWith = (fiveHour, weekly, extra = {}) => ({
  name: "Codex", connected: true, fiveHour, weekly, limitsUpdatedAt: iso(ago(1)),
  _quotaWindowObservedAt: { fiveHour: iso(ago(1)), weekly: iso(ago(1)) }, ...extra,
});
const sampleFree = (checkedMinutesAgo, extra = {}) => ({
  Codex: { lastStatus: { checkedAt: iso(ago(checkedMinutesAgo)), observed_at: fixedNow / 1000 - 1,
    weekly_percent: 20, weekly_reset_at: future(24 * 20), five_hour_absent: true, ...extra } },
});

// 1. A newer absent 5-hour band replaces a saved last-known value and shows the plan dash.
{
  const { T, node } = boot();
  const provider = codexWith({ percent: 92, resetAt: future(2), lastKnown: true }, { percent: 10, resetAt: future(72) });
  assert.equal(T.applyQuotaSamples(sampleFree(0), 5, [provider], { requireDated: true }), true);
  assert.equal(provider.fiveHour.absent, true);
  assert.equal(provider.fiveHour.percent, null);
  assert.equal(provider.fiveHour.lastKnown, undefined);
  assert.equal(provider.weekly.percent, 20, "the weekly band in the same reply still files");
  const view = T.resetView(provider, "fiveHour");
  assert.equal(view.hasValue, false);
  assert.equal(view.absent, true);
  T.renderResets([provider]);
  assert.equal(node("#r0-fiveHour-left").getAttribute('aria-description'), "No 5-hour limit on this plan");
  assert.doesNotMatch(node("#r0-fiveHour-left").getAttribute('aria-description'), /No live reading/);
}

// 2. A failed read (no absent flag, no percent) keeps the saved last-known value.
{
  const { T, node } = boot();
  const provider = codexWith({ percent: 92, resetAt: future(2), lastKnown: true }, { percent: 10, resetAt: future(72) });
  assert.equal(T.applyQuotaSamples({ Codex: { lastStatus: { checkedAt: iso(ago(0)), observed_at: fixedNow / 1000 - 1, weekly_percent: 20, weekly_reset_at: future(72) } } }, 5, [provider], { requireDated: true }), true);
  assert.equal(provider.fiveHour.percent, 92);
  assert.equal(provider.fiveHour.lastKnown, true);
  assert.notEqual(provider.fiveHour.absent, true);
}

// 3. An older absent reading does not erase a newer real reading.
{
  const { T, node } = boot();
  const provider = codexWith({ percent: 40, resetAt: future(3) }, { percent: 10, resetAt: future(72) }, { limitsUpdatedAt: iso(ago(1)), _quotaWindowObservedAt: { fiveHour: iso(ago(1)), weekly: iso(ago(1)) } });
  T.applyQuotaSamples(sampleFree(10), 6, [provider], { requireDated: true });
  assert.equal(provider.fiveHour.percent, 40, "a 10-minute-old absent sample loses to a 1-minute-old real reading");
  assert.notEqual(provider.fiveHour.absent, true);
}

// 4. Reconciling a snapshot: a newer absent band beats the saved last-known value.
{
  const { T, node } = boot();
  const current = codexWith({ percent: null, absent: true }, { percent: 20, resetAt: future(72) }, { _quotaWindowObservedAt: { fiveHour: iso(ago(0)), weekly: iso(ago(1)) } });
  const incomingSaved = codexWith({ percent: 92, resetAt: future(2), lastKnown: true }, { percent: 20, resetAt: future(72) }, { _quotaWindowObservedAt: { fiveHour: iso(ago(5)), weekly: iso(ago(1)) } });
  T.state.snapshot = { providers: [current] };
  const incoming = { providers: [incomingSaved] };
  T.reconcileSnapshotQuotas(incoming, fixedNow);
  assert.equal(incoming.providers[0].fiveHour.absent, true);
  assert.equal(incoming.providers[0].fiveHour.lastKnown, undefined);
  T.state.snapshot = null;
}

// 5. Watcher tone: an absent 5-hour band is muted, a sign-in or poll error stays red.
{
  const { T, node } = boot();
  const absentWatcher = { enabled: true, running: true, providers: { Codex: { phase: "keepalive_scheduled", lastStatus: { five_hour_absent: true } } } };
  assert.deepEqual({ tone: T.watcherTone(absentWatcher, "Codex").tone, tip: T.watcherTone(absentWatcher, "Codex").tip }, { tone: "mute", tip: "No 5-hour limit on this plan" });
  const pollError = { enabled: true, running: true, providers: { Codex: { phase: "keepalive_scheduled", lastStatus: { five_hour_absent: true }, lastPollError: "Codex quota request timed out" } } };
  assert.equal(T.watcherTone(pollError, "Codex").tone, "err");
  const signIn = { enabled: true, running: true, providers: { Codex: { phase: "needs_login", needsLogin: true, lastStatus: { five_hour_absent: true } } } };
  assert.equal(T.watcherTone(signIn, "Codex").tone, "err");
  const plus = { enabled: true, running: true, providers: { Codex: { phase: "keepalive_scheduled", lastStatus: { five_hour_absent: false } } } };
  assert.notEqual(T.watcherTone(plus, "Codex").tip, "No 5-hour limit on this plan");
}

// 6. Claude: a sample without absent flags never produces an absent band.
{
  const { T, node } = boot();
  const claude = { name: "Claude", identityVerified: true, identityGeneration: "gen-a", connected: true, fiveHour: { percent: 60, resetAt: future(2) }, weekly: null, limitsUpdatedAt: iso(ago(1)), _quotaWindowObservedAt: { fiveHour: iso(ago(1)), weekly: null } };
  T.applyQuotaSamples({ Claude: { lastStatus: { checkedAt: iso(ago(0)), identity_generation: "gen-a", five_hour_percent: 70 } } }, 7, [claude], { requireDated: true });
  assert.equal(claude.fiveHour.percent, 70);
  assert.equal(claude.fiveHour.absent, undefined);
}

// 7. Plus returning through a sample alone: the real reading removes the absent flag.
{
  const { T } = boot();
  const provider = codexWith({ percent: null, resetAt: null, absent: true }, { percent: 10, resetAt: future(72) });
  T.applyQuotaSamples({ Codex: { lastStatus: { checkedAt: iso(ago(0)), observed_at: fixedNow / 1000 - 1, five_hour_percent: 5, reset_at: future(4) } } }, 9, [provider], { requireDated: true });
  assert.equal(provider.fiveHour.percent, 5);
  assert.equal(provider.fiveHour.absent, undefined);
}

// 8. A row whose two bands are both absent is a reading: it beats the startup reading and keeps its place for the next sample.
{
  const { T } = boot();
  const both = codexWith({ percent: null, absent: true }, { percent: null, absent: true });
  T.state.snapshot = { providers: [both] };
  const limits = T.limitProvidersFor(T.state.snapshot);
  assert.equal(limits.length, 1);
  assert.equal(limits[0], both);
  T.state.snapshot = null;
}

console.log("test_codex_absent_band: ok");
