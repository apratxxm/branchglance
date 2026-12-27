import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import { test } from "node:test";

const app = fs.readFileSync(new URL("../token_tracker/static/app.js", import.meta.url), "utf8");
const now = Date.now();

function harness(reply) {
  const nodes = new Map(), calls = [], stored = new Map();
  const node = selector => {
    if (!nodes.has(selector)) nodes.set(selector, { innerHTML: "", textContent: "", value: "", hidden: true, dataset: {}, style: { setProperty() {}, removeProperty() {} },
      classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } }, setAttribute() {}, getAttribute() { return null; }, removeAttribute() {},
      querySelectorAll() { return []; }, querySelector() { return null; }, addEventListener() {}, contains() { return false; }, focus() {}, blur() {} });
    return nodes.get(selector);
  };
  const document = { hidden: false, activeElement: null, querySelector: node, querySelectorAll: () => [], addEventListener() {}, body: { dataset: {}, classList: { toggle() {} } } };
  const context = { window: { __TOKEN_TRACKER_TEST__: true, __TOKEN_TRACKER_RUNWAY__: true, __TOKEN_TRACKER_REFINED__: true, __TOKEN_TRACKER_COMPACT__: true }, document,
    localStorage: { getItem: key => stored.get(key) ?? null, setItem(key, value) { stored.set(key, value); }, removeItem(key) { stored.delete(key); } },
    fetch: async (url, options) => { calls.push([url, options?.method || "GET"]); return reply(); },
    Intl, Date, Math, Number, JSON, AbortController, AbortSignal, setTimeout() { return 1; }, clearTimeout() {}, setInterval() { return 1; } };
  vm.createContext(context); vm.runInContext(app, context);
  const T = context.window.__tokenTrackerTest;
  T.state.snapshot = { generatedAt: new Date(now).toISOString(), providers: [] };
  T.notch.counts = { roots: 0, total: 0, waiting: 0 }; T.notch.active = 0;
  return { T, calls, stored, window: context.window, document, hint: node("#track-claude") };
}
const answer = (body, ok = true) => async () => ({ ok, json: async () => body });
const off = answer({ ok: true, state: "off", reason: null });

test("the hint shows only for a clear off with no active chats", async () => {
  const h = harness(off);
  h.T.syncTrackHint(); assert.equal(h.hint.hidden, true, "nothing is offered before the state is known");
  await h.T.loadClaudeTracking(); assert.equal(h.hint.hidden, false);
  h.T.notch.active = 1; h.T.syncTrackHint(); assert.equal(h.hint.hidden, true);
  h.T.notch.active = 0; h.T.notch.counts = { roots: 1, total: 0, waiting: 0 }; h.T.syncTrackHint(); assert.equal(h.hint.hidden, true);
  h.T.notch.counts = { roots: 0, total: 0, waiting: 0 }; h.T.syncTrackHint(); assert.equal(h.hint.hidden, false);
  h.T.state.snapshot.generatedAt = new Date(now - 3600000).toISOString(); h.T.syncTrackHint(); assert.equal(h.hint.hidden, true, "a stale list can't say there are no chats");
});

test("missing, unknown, refused, failed and on states show nothing", async () => {
  const replies = [answer({ ok: true }), answer({ ok: false, state: "off" }), answer({ ok: true, state: "off", reason: null }, false), answer({ ok: true, state: "off", reason: "Too old." }),
    ...["on", "partial", "blocked", "vetoed", "unavailable", "OFF"].map(state => answer({ ok: true, state })), async () => { throw new Error("offline"); }];
  for (const reply of replies) { const h = harness(reply); h.T.claudeTracking.state = "off"; await h.T.loadClaudeTracking(); assert.equal(h.hint.hidden, true); }
});

test("the state is asked for at most once a minute, and not while chats run or the page is hidden", () => {
  const h = harness(off);
  h.T.notch.active = 1; h.T.pollClaudeTracking(); h.T.notch.active = 0;
  h.document.hidden = true; h.T.pollClaudeTracking(); h.document.hidden = false;
  assert.equal(h.calls.length, 0);
  h.T.pollClaudeTracking(); h.T.pollClaudeTracking(); assert.equal(h.calls.length, 1);
});

test("a click opens the settings window at the switch and changes nothing", async () => {
  const h = harness(off); let opened = 0;
  h.window.pywebview = { api: { open_reset_actions: async () => { opened++; return true; } } };
  await h.T.openClaudeTracking();
  assert.equal(opened, 1); assert.match(h.stored.get("branchglanceSettingsGoto"), /^claude:\d+$/);
  assert.equal(h.T.dashboardState.open, false); assert.ok(h.calls.every(([, method]) => method === "GET"));
});
