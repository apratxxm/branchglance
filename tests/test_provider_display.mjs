import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

// Settings > Providers: Auto, Show and Hide, and the one-limit layout.
const app = fs.readFileSync(new URL("../token_tracker/static/app.js", import.meta.url), "utf8");
let fixedNow = Date.UTC(2026, 11, 10, 12, 0, 0);
const iso = (ms) => new Date(ms).toISOString();

function boot(saved = new Map()) {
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
  const classes = new Set();
  const context = {
    window: { __TOKEN_TRACKER_TEST__: true, __TOKEN_TRACKER_RUNWAY__: true, __TOKEN_TRACKER_REFINED__: true, __TOKEN_TRACKER_COMPACT__: true },
    document: {
      body: { dataset: {}, classList: { contains: (n) => classes.has(n), toggle: (n) => classes.has(n) ? classes.delete(n) : classes.add(n), add: (n) => classes.add(n), remove: (n) => classes.delete(n) } },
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
  return { T: context.window.__tokenTrackerTest, node, saved, classes, window: context.window };
}

const ago = (minutes) => fixedNow - minutes * 60000;
const future = (hours) => fixedNow / 1000 + hours * 3600;

const policy = (codexShow = true, claudeShow = true) => ({ schemaVersion: 1, generation: "g" + codexShow + claudeShow, providers: [
  { name: "Codex", collect: true, show: codexShow }, { name: "Claude", collect: true, show: claudeShow }] });
const band = (percent) => ({ percent, resetAt: future(2) });
const codex = (extra = {}) => ({ name: "Codex", connected: true, fiveHour: band(10), weekly: band(20), limitsUpdatedAt: iso(ago(1)), chats: [], ...extra });
const claude = (extra = {}) => ({ name: "Claude", connected: true, identityVerified: true, identityGeneration: "g", fiveHour: band(30), weekly: band(40), limitsUpdatedAt: iso(ago(1)), chats: [], ...extra });
const chat = (provider, id, extra = {}) => ({ id, key: provider + ":" + id, title: id, status: "running", statusSource: "app-server", statusObservedAt: iso(ago(0)), updatedAt: iso(ago(0)), ...extra });
const absent = { percent: null, resetAt: null, absent: true };
const snap = (providers, policies = policy()) => ({ generatedAt: iso(ago(0)), providerPolicies: policies, graph: { edges: {} }, providers });
const names = (list) => Array.from(list, (item) => item.name);
const columns = (T, snapshot) => names(T.shownLimits(snapshot, T.limitProvidersFor(snapshot, { includeUnavailable: true })));

// Default: both providers show, exactly as before this setting existed.
{
  const { T, classes } = boot();
  T.render(snap([codex(), claude()]));
  assert.deepEqual(Array.from(T.sourceNames(T.state.snapshot)), ["Codex", "Claude"]);
  assert.deepEqual(columns(T, T.state.snapshot), ["Codex", "Claude"]);
  assert.equal(classes.has("one-limit"), false);
  T.notch.mode = "controls"; assert.equal(T.notchHeight(), 110);
  T.notch.mode = "idle"; assert.equal(T.notchHeight(), 100);
}

// Auto drops a limit column only on definite absence; the provider's chats stay.
{
  const { T, classes } = boot();
  T.render(snap([codex({ fiveHour: absent, weekly: absent }), claude()]));
  assert.deepEqual(columns(T, T.state.snapshot), ["Claude"]);
  assert.deepEqual(Array.from(T.sourceNames(T.state.snapshot)), ["Codex", "Claude"]);
  assert.equal(classes.has("one-limit"), true);
  T.notch.mode = "controls"; assert.equal(T.notchHeight(), 76);
  T.notch.mode = "idle"; assert.equal(T.notchHeight(), 66);
  T.notch.mode = "dashboard"; assert.equal(T.notchHeight("controls"), 76, "closing Settings uses the size of the mode it returns to");
  // Show keeps the empty column.
  T.setProviderDisplay("Codex", "show");
  assert.deepEqual(columns(T, T.state.snapshot), ["Codex", "Claude"]);
  assert.equal(classes.has("one-limit"), false);
  T.setProviderDisplay("Codex", "auto");
  // Plus returns through a watcher sample alone.
  assert.equal(T.applyWatcherLimits({ providers: { Codex: { lastStatus: { checkedAt: iso(ago(0)), five_hour_percent: 5, reset_at: future(4), weekly_percent: 6, weekly_reset_at: future(90) } } } }, 3), true);
  T.renderLimits(T.state.snapshot);
  assert.deepEqual(columns(T, T.state.snapshot), ["Codex", "Claude"]);
  assert.equal(classes.has("one-limit"), false);
}

// Errors, missing readings and one absent band keep the column; not installed drops it only with no reading at all.
{
  const { T } = boot();
  const check = (provider, expected) => assert.deepEqual(columns(T, snap([provider, claude()])), expected);
  T.state.providerPolicy = policy();
  check(codex({ connected: false, fiveHour: { percent: null }, weekly: { percent: null } }), ["Codex", "Claude"]);
  check(codex({ fiveHour: absent }), ["Codex", "Claude"]);
  check(codex({ notInstalled: true }), ["Codex", "Claude"]);
  check(codex({ notInstalled: true, fiveHour: { percent: null }, weekly: { percent: null } }), ["Claude"]);
}

// Hide removes limits, chats and counts, but readings still arrive; it never hides the last provider or widens policy.
{
  const { T, saved, window } = boot();
  T.render(snap([codex({ chats: [chat("Codex", "a")] }), claude({ chats: [chat("Claude", "b")] })]));
  assert.equal(T.state.forest.rows.length, 2);
  assert.equal(T.setProviderDisplay("Codex", "hide"), true);
  assert.deepEqual(JSON.parse(saved.get("branchglanceProviders")), { Codex: "hide" });
  assert.deepEqual(Array.from(T.sourceNames(T.state.snapshot)), ["Claude"]);
  assert.deepEqual(columns(T, T.state.snapshot), ["Claude"]);
  assert.deepEqual(Array.from(T.state.forest.rows, (row) => row.provider), ["Claude"]);
  assert.deepEqual(names(window.tokenTrackerQuotaNow()), ["Codex", "Claude"], "Insights keeps the hidden provider's quota");
  assert.equal(T.state.snapshot.providers.length, 2);
  T.applyWatcherLimits({ providers: { Codex: { lastStatus: { checkedAt: iso(ago(0)), five_hour_percent: 77, reset_at: future(2) } } } }, 3);
  assert.equal(T.state.snapshot.providers[0].fiveHour.percent, 77);
  assert.ok(names(T.quotaBootstrapTargets()).includes("Codex"));
  T.setProviderDisplay("Claude", "hide");
  assert.deepEqual(Array.from(T.sourceNames(T.state.snapshot)), ["Codex", "Claude"], "hiding both shows both");
  T.setProviderDisplay("Claude", "show");
  T.setProviderDisplay("Codex", "show");
  assert.deepEqual(Array.from(T.sourceNames(snap([codex(), claude()], policy(false, true)))), ["Claude"], "Show never widens policy");
  assert.equal(T.setProviderDisplay("Gemini", "hide"), false);
  assert.equal(T.setProviderDisplay("Codex", "nope"), false);
}

// Saved choices load at start; unreadable ones fall back to Auto.
{
  const { T } = boot(new Map([["branchglanceProviders", JSON.stringify({ Codex: "hide", Claude: 4 })]]));
  assert.equal(T.providerDisplayOf("Codex"), "hide"); assert.equal(T.providerDisplayOf("Claude"), "auto");
  assert.equal(boot(new Map([["branchglanceProviders", "{"]])).T.providerDisplayOf("Codex"), "auto");
}

// Mixed trees: visible rows move to their nearest visible ancestor; hidden rows go with their questions.
{
  const { T } = boot();
  const providers = [
    { name: "Claude", chats: [chat("Claude", "root"), chat("Claude", "leaf", { parentKey: "Codex:mid" })] },
    { name: "Codex", chats: [chat("Codex", "mid", { parentKey: "Claude:root", pendingQuestion: "ok?" }), chat("Codex", "own")] },
  ];
  const edges = { edges: { "Codex:mid": "Claude:root", "Claude:leaf": "Codex:mid" } };
  const tree = (hidden) => { const forest = T.buildForest(providers, edges, undefined, hidden); return Object.fromEntries(Array.from(forest.rows, (row) => [row.key, row.treeParentKey])); };
  const full = tree([]);
  assert.equal(full["Codex:mid"], "Claude:root"); assert.equal(full["Claude:leaf"], "Codex:mid");
  assert.deepEqual(tree(["Codex"]), { "Claude:root": null, "Claude:leaf": "Claude:root" });
  assert.deepEqual(tree(["Claude"]), { "Codex:mid": null, "Codex:own": null });
}

// Showing a provider again is not news: no pop-up for its running or waiting chats, but a real event elsewhere still counts.
{
  const { T } = boot();
  const claudeChat = chat("Claude", "b");
  const waiting = chat("Codex", "q", { status: "waiting", pendingQuestion: "go?", pendingQuestionAt: iso(ago(0)) });
  const run = (extra = {}) => T.render(snap([codex({ chats: [chat("Codex", "a"), chat("Codex", "s", { parentId: "a" }), waiting], }), claude({ chats: [claudeChat], ...extra })]));
  run();
  T.setProviderDisplay("Codex", "hide");
  assert.equal([...T.notch.workStates.keys()].some((key) => key.startsWith("Codex:")), false);
  T.notch.autoExpanded = false; T.notch.autoTimer = null;
  const source = T.state.source;
  T.setProviderDisplay("Codex", "auto");
  run();
  assert.equal(T.notch.autoExpanded, false); assert.equal(T.notch.autoTimer, null);
  assert.equal(T.state.source, source);
  assert.equal(T.notch.quietProviders.size, 0);
}
// A hidden provider missing from the snapshot still gets its startup reading.
{
  const { T } = boot(new Map([["branchglanceProviders", JSON.stringify({ Codex: "hide" })]]));
  T.render(snap([claude()]));
  T.quotaBootstrap.providers.Codex = codex();
  assert.ok(names(T.quotaBootstrapTargets()).includes("Codex"));
}
// A saved absence from an earlier session does not hide the column.
{
  const { T } = boot();
  T.render(snap([codex({ stale: true, fiveHour: absent, weekly: absent, limitsUpdatedAt: null }), claude()]));
  assert.deepEqual(columns(T, T.state.snapshot), ["Codex", "Claude"]);
}

// Every redraw of the tree keeps the same shape while a provider is hidden, not just the timed ones.
{
  const { T } = boot(new Map([["branchglanceProviders", JSON.stringify({ Codex: "hide" })]]));
  const snapshot = snap([codex({ chats: [chat("Codex", "mid", { parentKey: "Claude:root" })] }),
    claude({ chats: [chat("Claude", "root"), chat("Claude", "leaf", { parentKey: "Codex:mid" })] })]);
  snapshot.graph = { edges: { "Codex:mid": "Claude:root", "Claude:leaf": "Codex:mid" } };
  T.render(snapshot);
  const roots = () => Array.from(T.state.forest.roots, (row) => row.key);
  assert.deepEqual(roots(), ["Claude:root"]);
  T.renderChats(T.treeProvidersFor(snapshot));
  assert.deepEqual(roots(), ["Claude:root"]);
  assert.doesNotMatch(app, /renderChats\(providersFor\(/, "no redraw leaves out hidden providers' links");
}

// A subagent that finished while its parent was hidden does not open the widget when the parent comes back.
{
  const { T } = boot(); const start = fixedNow;
  const run = (kid) => { const s = snap([codex({ chats: [chat("Codex", "kid", { parentKey: "Claude:root", ...kid }), chat("Codex", "busy")] }), claude({ chats: [chat("Claude", "root")] })]); s.graph = { edges: { "Codex:kid": "Claude:root" } }; T.render(s); };
  run({}); T.setProviderDisplay("Claude", "hide"); run({});
  const end = { status: "idle", executionStatus: "idle", executionTerminalAt: iso(fixedNow) };
  run(end); fixedNow += 20000; run(end);
  T.notch.autoExpanded = false; T.notch.autoTimer = null;
  T.setProviderDisplay("Claude", "auto"); run(end);
  assert.equal(T.notch.autoExpanded, false); assert.equal(T.notch.autoTimer, null);
  fixedNow = start;
}
console.log("test_provider_display: ok");
