// This 5h and This week in Insights: rows cut per provider, limit words, and what makes the page redraw.
// Run: node tests/test_insights_windows.mjs
process.env.TZ = "Asia/Kolkata"; // half-hour zone: usage hours begin at :30
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import { readCss } from "./css_text.mjs";

const source = fs.readFileSync(new URL("../token_tracker/static/dashboard.js", import.meta.url), "utf8");
const css = readCss(new URL("../token_tracker/static/dashboard.css", import.meta.url));
const core = source.slice(source.indexOf("/* insights-core:start */"), source.indexOf("/* insights-core:end */"));
const IC = new Function(core + ";return InsightsCore;")();

const MS = (d, h = 0, mi = 0, mo = 12) => new Date(2026, mo - 1, d, h, mi).getTime(); // local time in 2026
const HOUR = 3600000, NOW = MS(23, 12, 20);
const COLS = ["h", "model", "kind", "chat", "past", "requests", "tokOut", "tokNew", "tokRead", "costOut", "costNew", "costRead", "flags"];
const JCOLS = ["h", "provider", "model", "kind", "chat", "result", "high", "medium", "low"];
// uses: [model index (0 Claude, 1 Codex), local time in ms, dollars]
function payload(name, uses, { end = NOW, observed = "2026-11-01T00:00:00Z", jobs = [] } = {}) {
  const ls = end / 1000 - (name === "24h" ? 1 : 30) * 86400, start = Math.floor(ls / 3600) * 3600;
  const h = ms => Math.floor((ms / 1000 - start) / 3600);
  return {
    schemaVersion: 1, ledgerRevision: 1, generatedAt: new Date(end).toISOString(), range: { name, start, localStart: ls, end: end / 1000 },
    coverage: { status: "complete", observedFrom: observed, gapCount: 0 }, pricingVersion: "p", service: { state: "live" }, tagged: true,
    models: [["Claude", "claude-opus-5-6"], ["Codex", "gpt-6.2-sol"]], kinds: ["build", "review"],
    chats: [{ id: null, provider: null, title: null, group: "other" }, { id: "a", provider: "Claude", title: "One", group: null }, { id: "b", provider: "Codex", title: "Two", group: null }],
    columns: COLS, rows: uses.map(([m, ms, usd]) => [h(ms), m, 0, m + 1, 0, 1, 10, 20, 30, Math.round(usd * 1e6), 0, 0, 0]),
    jobColumns: JCOLS, jobs,
  };
}
const FLOOR = ms => Math.floor(ms / HOUR) * HOUR;
const entry = (name, key, start, o = {}) => ({ name, key, state: "live", start, countedFrom: start == null ? null : FLOOR(start), reset: start == null ? null : start + (key === "weekly" ? 168 : 5) * HOUR,
  used: 40, sampledAt: NOW - 60000, ratio: 1, verdict: "lasts", runsOutAt: null, soon: false, weekBackAt: null, unverified: false, otherLimit: "read", dropped: false, ...o });
const five = (name, start, o) => entry(name, "fiveHour", start, o), week = (name, start, o) => entry(name, "weekly", start, o);
const cutOf = (range, uses, limits, o) => IC.cut(IC.decode(payload(range === "5h" ? "24h" : "30d", uses, o)), range, limits);
const usd = (M, p) => M.facts.filter(f => !p || f.p === p).reduce((s, f) => s + (f.usd || 0), 0);
const names = (M, h24 = false) => M.buckets.map(b => IC.clockText(b.date, h24));

// ---- cut: each provider from its own start, on whole hours
{
  const uses = [[0, MS(23, 8, 40), 1], [0, MS(23, 9, 40), 2], [1, MS(23, 8, 40), 4], [1, MS(23, 7, 10), 8]];
  const M = cutOf("5h", uses, [five("Codex", MS(23, 8, 45)), five("Claude", MS(23, 9, 50))]);
  assert.equal(usd(M, "Claude"), 2, "Claude's hour before its window is left out");
  assert.equal(usd(M, "Codex"), 4, "Codex keeps the same hour, its window began earlier");
  assert.deepEqual(names(M), ["8:30 AM", "9:30 AM", "10:30 AM", "11:30 AM"], "half-hour zone: columns begin with the first counted hour");
  assert.deepEqual(M.facts.map(f => [f.p, f.i]).sort().join("|"), "Claude,1|Codex,0", "rows stand in their own column");
  assert.equal(M.range, "5h", "the cut carries its own range, not the fetched one");
  assert.equal(M.previous, null, "a window has nothing before it to compare with");
  const one = cutOf("5h", uses, [five("Codex", MS(23, 8, 45)), five("Claude", null, { state: "unknown" })]);
  assert.equal(usd(one, "Claude"), 0, "a provider without a window is not counted");
  assert.ok(one.users.has("Claude"), "but the page can still tell that it has usage");
  assert.equal(cutOf("5h", uses, []).facts.length, 0, "no windows, nothing counted");
}
// ---- six columns, and their names at phone width
{
  const end = MS(23, 16, 45), M = cutOf("5h", [[1, MS(23, 11, 50), 1], [1, MS(23, 16, 40), 1]], [five("Codex", MS(23, 11, 50))], { end });
  assert.equal(M.n, 6, "five hours can touch six whole hours");
  const dates = M.buckets.map(b => b.date);
  assert.deepEqual(IC.hourTicks(dates, 80, false).map(t => t[1]), ["11:30 AM", "12:30 PM", "1:30", "2:30", "3:30", "4:30"], "AM and PM only where they change");
  assert.deepEqual(IC.hourTicks(dates, 47, false).map(t => t[0]), [0, 2, 4], "every second name when they would touch");
  assert.equal(IC.hourTicks(dates, 47, true).length, 6, "24-hour names are short enough for all six");
}
// ---- clock words, in both settings
for (const [h, mi, a, b] of [[0, 0, "12 AM", "00:00"], [10, 30, "10:30 AM", "10:30"], [12, 0, "12 PM", "12:00"], [14, 30, "2:30 PM", "14:30"]]) {
  assert.equal(IC.clockText(new Date(2026, 11, 23, h, mi), false), a);
  assert.equal(IC.clockText(new Date(2026, 11, 23, h, mi), true), b);
}
// ---- week: eight dates, and history that began inside it
{
  const start = MS(16, 14, 0), limits = [week("Claude", start)];
  const M = cutOf("week", [[0, MS(16, 13, 0), 1], [0, MS(16, 15, 0), 2], [0, MS(23, 9, 0), 4]], limits);
  assert.equal(M.n, 8, "a week from the afternoon touches eight dates");
  assert.equal(usd(M), 6, "usage earlier on the first date is left out");
  assert.deepEqual([...new Set(M.facts.map(f => f.i))], [0, 7]);
  assert.equal(M.since, null, "history older than the week needs no note");
  assert.ok(cutOf("week", [[0, MS(20, 15), 1]], limits, { observed: new Date(MS(19)).toISOString() }).since, "history that began inside the week is said");
  assert.equal(cutOf("week", [[0, MS(20, 15), 1]], limits, { observed: new Date(MS(16, 9)).toISOString() }).since, null, "history that began the same day, before the week, is not");
}
// ---- a clock change inside the week
{
  process.env.TZ = "America/New_York";
  const end = new Date(2026, 10, 4, 12).getTime(), start = new Date(2026, 9, 29, 12).getTime(); // clocks go back Nov 1
  const M = cutOf("week", [[0, new Date(2026, 10, 1, 23, 10).getTime(), 1], [0, new Date(2026, 10, 2, 0, 10).getTime(), 2]], [week("Claude", start)], { end, observed: "2026-01-01T00:00:00Z" });
  assert.deepEqual(M.buckets.map(b => b.date.getDate()), [29, 30, 31, 1, 2, 3, 4], "each date once");
  assert.deepEqual(M.facts.map(f => M.buckets[f.i].date.getDate()), [1, 2], "usage on each side of midnight keeps its date");
  process.env.TZ = "Asia/Kolkata";
}
// ---- limit days
{
  const days = ["2026-12-15", "2026-12-16", "2026-12-17"].map(date => ({ date, provider: "Claude", window: "fiveHour" }));
  const dates = (start, range = "week") => IC.windowDays(days, range, [week("Claude", start)]).map(d => d.date);
  assert.deepEqual(dates(MS(16, 14)), ["2026-12-17"], "a hit on the start date may be from before the week");
  assert.deepEqual(dates(MS(16)), ["2026-12-16", "2026-12-17"], "unless the week began at midnight");
  assert.deepEqual(dates(MS(16), "5h"), [], "hours have no limit marks");
  assert.deepEqual(IC.windowDays(days, "week", [week("Codex", MS(1))]), [], "another provider's hits don't count");
  assert.deepEqual(IC.windowDays(null, "week", []), []);
}
// ---- every state in words
{
  const start = MS(23, 10, 30), say = (e, h24) => IC.limitLine(e, NOW, h24), text = (o, make = five, s = start) => say(make("Codex", s, o)).text;
  assert.deepEqual(say(five("Codex", start)), { text: "40% used, lasts until it resets at 3:30 PM", tone: "", from: "10:30 AM" });
  assert.deepEqual(say(five("Codex", start), true), { text: "40% used, lasts until it resets at 15:30", tone: "", from: "10:30" });
  assert.deepEqual(say(five("Codex", start, { verdict: "fast", runsOutAt: MS(23, 14) })), { text: "40% used, at this pace you run out at 2 PM", tone: "red", from: "10:30 AM" });
  assert.deepEqual(say(five("Codex", start, { verdict: "close", runsOutAt: MS(23, 15, 10) })), { text: "40% used, may run out early, about 3:10 PM", tone: "", from: "10:30 AM" });
  assert.equal(text({ verdict: "fast", soon: true, runsOutAt: NOW }), "40% used, about to run out", "never a time that has passed");
  assert.equal(text({ verdict: null }), "40% used, resets 3:30 PM", "too early: no forecast");
  assert.equal(text({ used: 99.6 }), "99% used, lasts until it resets at 3:30 PM", "100% only when it is used up");
  assert.equal(text({ state: "usedUp", used: 100 }), "100% used, back at 3:30 PM");
  assert.equal(text({ state: "old", sampledAt: NOW - 42 * 60000 }), "40% used 42m ago, resets 3:30 PM");
  assert.equal(text({ state: "old", sampledAt: NOW - 42 * 60000, unverified: true }), "40% used 42m ago, resets 3:30 PM, account unverified");
  assert.equal(text({ state: "ended", reset: MS(23, 12, 10) }), "Those 5 hours ended at 12:10 PM, waiting for a new reading");
  assert.equal(text({ state: "ended", reset: MS(23, 12, 10) }, week), "That week ended at 12:10 PM, waiting for a new reading");
  assert.equal(text({ state: "notStarted" }, five, null), "Not started, begins with your next message");
  assert.equal(text({ state: "none" }, five, null), "No 5-hour limit on this plan, so not counted");
  assert.equal(text({ state: "none" }, week, null), "No weekly limit on this plan, so not counted");
  assert.equal(text({ state: "unknown" }, five, null), "No 5-hour reading, only weekly, so not counted");
  assert.equal(text({ state: "unknown" }, week, null), "No weekly reading, only 5-hour, so not counted");
  assert.equal(text({ state: "unknown", otherLimit: "none" }, five, null), "No limit reading, so not counted");
  assert.equal(text({ state: "unknown", otherLimit: "unread" }, five, null), "No limit reading, so not counted");
  for (const state of ["live", "ended", "notStarted"]) assert.deepEqual(say(five("Codex", start, { state, weekBackAt: MS(27, 9, 20) })).text, "Weekly limit used up, back Sun 9:20 AM", `a used-up week comes first (${state})`);
  const day = (d, h = 18) => say(week("Claude", MS(d, h) - 168 * HOUR)).text.replace("40% used, lasts until it resets ", "");
  assert.equal(day(28), "Mon 6 PM");
  assert.equal(day(29), "Dec 29, 6 PM", "six days ahead is a date: a weekday could be read as today's or last week's");
  assert.equal(say(week("Claude", MS(16, 14, 10))).from, "Dec 16, 1:30 PM", "a week says its date");
}

// ---- the page: requests, stored choice, redraws
function page({ stored = null, now = NOW } = {}) {
  const values = new Map(stored == null ? [] : [["branchglanceInsightsRange", stored]]), urls = [], nodes = new Map(), clock = { now };
  class TestDate extends Date { constructor(...a) { super(...(a.length ? a : [clock.now])); } static now() { return clock.now; } }
  const segment = range => ({ dataset: { dashboardRange: range }, hidden: false, disabled: false, title: "", classList: { toggle() {} }, setAttribute() {}, removeAttribute() {} });
  const buttons = ["5h", "week", "24h", "7d", "30d"].map(segment);
  const document = { activeElement: null, querySelector: s => { const m = /data-dashboard-range="(\w+)"/.exec(s); return m ? buttons.find(b => b.dataset.dashboardRange === m[1]) : nodes.get(s) || null; }, querySelectorAll: s => /data-dashboard-range/.test(s) ? buttons : [], addEventListener() {} };
  const frames = [], window = { __TOKEN_TRACKER_DASHBOARD_TEST__: true, addEventListener() {}, dispatchEvent() {}, TokenTrackerFormatModel: ({ model }) => String(model) };
  const context = { window, document, Intl, Date: TestDate, Math, Number, JSON, Map, Set, Array, Promise, AbortSignal: { timeout: ms => ({ ms }) }, location: { origin: "http://127.0.0.1" },
    localStorage: { getItem: k => values.get(k) ?? null, setItem: (k, v) => values.set(k, String(v)), removeItem: k => values.delete(k) },
    requestAnimationFrame: f => { frames.push(f); }, cancelAnimationFrame() {}, setInterval: () => 1, clearInterval() {}, setTimeout: () => 1, clearTimeout() {},
    fetch: async url => { urls.push(String(url)); return { ok: false, status: 503, json: async () => ({}) }; } };
  vm.createContext(context); vm.runInContext(source, context);
  const d = window.__tokenTrackerDashboardTest;
  return { d, state: d.state, values, urls, buttons, clock, flush: () => frames.splice(0).forEach(f => f()),
    show(range, value, limits) { Object.assign(d.state, { range, metric: "cost", history: "ok", ledgerVersion: 1, breakdown: { range: value.range.name, value }, limits, insights: { range: value.range.name, providers: [] }, resultRange: value.range.name, loading: false, open: true, tab: "insights", lastView: null }); return d.pageView(); } };
}
const settle = async () => { for (let i = 0; i < 20; i++) await null; };
const day = payload("24h", [[0, MS(23, 9, 40), 1], [1, MS(23, 8, 40), 2]]);
const limits = (o = {}) => ({ fiveHour: [five("Codex", MS(23, 8, 45), o), five("Claude", MS(23, 9, 50))], weekly: [week("Codex", MS(20, 8)), week("Claude", MS(16, 14))] });
{
  const p = page(), first = p.show("5h", day, limits());
  assert.equal(first.mode, "full"); assert.equal(first.M.range, "5h"); assert.deepEqual([...first.wins].map(e => e.name), ["Codex", "Claude"]);
  p.d.setSnapshot(null, limits({ used: 47, sampledAt: NOW }));
  const next = p.d.pageView();
  assert.equal(next.M, first.M, "a new percentage does not decode or cut again");
  assert.equal(next.wins[0].used, 47, "but its line has the new reading");
  p.d.setSnapshot(null, limits({ state: "ended" }));
  assert.notEqual(p.d.pageView().M, first.M, "a new state draws again, with the ledger unchanged");
  const ended = p.d.pageView().M; p.d.setSnapshot(null, { ...limits({ state: "ended" }), fiveHour: [five("Codex", MS(23, 9, 45), { state: "ended" }), five("Claude", MS(23, 9, 50))] });
  assert.notEqual(p.d.pageView().M, ended, "and so does another counted hour");
}
{ // a provider with neither limit: a line only when its usage is being left out
  const dropped = { fiveHour: [five("Codex", MS(23, 8, 45)), five("Claude", null, { state: "none", otherLimit: "none", dropped: true })], weekly: [] };
  assert.equal(page().show("5h", day, dropped).wins.length, 2);
  assert.equal(page().show("5h", payload("24h", [[1, MS(23, 8, 40), 2]]), dropped).wins.length, 1);
}
{ // history that can't be shown says why, with the lines kept
  for (const history of ["off", "starting", "unavailable"]) {
    const p = page(); p.show("5h", day, limits()); Object.assign(p.state, { history, breakdown: null });
    const v = p.d.pageView(); assert.equal(v.needs, history); assert.equal(v.M.range, "5h"); assert.equal(v.M.facts.length, 0); assert.equal(v.wins.length, 2);
    assert.match(source, new RegExp(`NEEDS=\\{[^}]*\\b${history}:`), `${history} has its own sentence`);
  }
  const p = page(); p.show("5h", day, limits()); p.state.history = "paused";
  assert.equal(p.d.pageView().mode, "full"); assert.ok(p.d.pageView().notes.some(n => n.text === "Usage history paused"));
}
{ // both ranges ask for a range the server already has
  for (const [range, fetched] of [["5h", "24h"], ["week", "30d"]]) {
    const p = page(); p.state.open = true; p.state.range = range; p.state.limits = limits(); await p.d.loadInsights(); await settle();
    assert.ok(p.urls.length, range); assert.ok(p.urls.every(u => !/range=(5h|week)\b/.test(u)), p.urls.join()); assert.ok(p.urls.some(u => u.includes(`range=${fetched}`)), p.urls.join());
  }
}
{ // the stored choice
  for (const range of ["5h", "week", "24h", "7d", "30d"]) assert.equal(page({ stored: range }).d.storedRange(), range);
  for (const bad of ["fortnight", "", "constructor"]) assert.equal(page({ stored: bad }).d.storedRange(), "30d", "an unknown stored range falls back to 30 days");
  const none = { fiveHour: ["Codex", "Claude"].map(n => five(n, null, { state: "none" })), weekly: limits().weekly };
  const p = page({ stored: "5h" }); p.show("5h", day, limits());
  p.d.setSnapshot(null, none); await settle();
  assert.equal(p.state.range, "30d", "without any 5-hour limit the page shows 30 days");
  assert.equal(p.buttons[0].hidden, true, "and This 5h is not offered");
  assert.equal(p.values.get("branchglanceInsightsRange"), "5h", "the choice is kept for when the limit is back");
  p.d.setRange("30d");
  assert.equal(p.values.get("branchglanceInsightsRange"), "30d", "clicking 30d saves it although it was already showing");
  p.d.setSnapshot(null, limits());
  assert.equal(p.buttons[0].hidden, false, "the button is back with the limit");
}
// ---- narrow header: ranges get their own row before they would reach the tabs
assert.match(css, /@container page \(max-width:719px\)\{[^@]*grid-template-rows:40px 32px[^@]*\.dash-segment\[aria-label="Date range"\]\{grid-row:2/);
assert.match(css, /#dashboard-view\[data-tab="settings"\] \.dashboard-header\{grid-template-rows:40px;height:40px/, "Settings has no ranges, so one row");
assert.match(css, /#dashboard-replay span\{position:absolute;width:1px/, "Replay keeps its name for screen readers when only the icon shows");
console.log("insights windows: ok");
