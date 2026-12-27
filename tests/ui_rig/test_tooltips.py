"""Tooltips: two short lines in Insights, none in the compact widget, and answer failures said on the page."""
import os
import re

import pytest
if os.environ.get("TOKEN_TRACKER_UI_RIG") == "1":
    from playwright.sync_api import expect

import ui_selectors as ui
from test_insights_page import SELECTIONS, TIPBOX, open_insights, patch_breakdown, pick_metric
from test_trees import prepare

pytestmark = pytest.mark.ui_rig

# A browser shows a tooltip for a title attribute and for an SVG <title> child.
TITLES = """scope => [...document.querySelectorAll(scope)].flatMap(root =>
  [root, ...root.querySelectorAll('*')].filter(e => e.getAttribute('title') || e.localName === 'title')
    .map(e => e.outerHTML.slice(0, 120)))"""
# The compact widget, closed and open, has no tooltip of either kind: the browser's, or the page's own data-tip.
# Insights and Settings live inside it on the page and keep theirs.
ANY_TIPS = TITLES.replace("e.getAttribute('title') || e.localName === 'title'",
                          "!e.closest('#dashboard-view') && (e.getAttribute('title') || e.hasAttribute('data-tip') || e.localName === 'title')")

# The tooltip's box against its item, its page and its own two lines.
TIP = """item => {
  const tip = [...document.querySelectorAll('.i-tip, #dash-tooltip')].find(e => !e.hidden && e.offsetWidth);
  const page = tip.closest('.iw, #dashboard-view'), a = tip.getBoundingClientRect(), b = page.getBoundingClientRect(),
    r = item.getBoundingClientRect();
  return {lines: [...tip.children].map(line => line.offsetHeight), width: tip.offsetWidth,
    inside: a.left >= b.left - 1 && a.right <= b.right + 1 && a.top >= b.top - 1 && a.bottom <= b.bottom + 1,
    covers: a.left < r.right - .5 && a.right > r.left + .5 && a.top < r.bottom - .5 && a.bottom > r.top + .5,
    cutLine: [...tip.querySelectorAll('.t2')].some(e => e.scrollWidth > e.clientWidth),
    cut: [...tip.querySelectorAll('.tn, .t2')].filter(e => e.scrollWidth > e.clientWidth).map(e => e.textContent)};
}"""


def check_tip(item, what, *, whole=False):
    item.dispatch_event("pointerover", {"pointerType": "mouse"})
    found = item.evaluate(TIP)
    assert 1 <= len(found["lines"]) <= 2 and all(height <= 18 for height in found["lines"]), (what, found)
    # 288 is the approved width: at 264 long chat names lost up to 20 px, and at 200 the second line ("14% of total, $8.11 extra for long prompts") was cut.
    assert found["width"] <= 288 and found["inside"] and not found["cutLine"], (what, found)
    # A result line spans half a panel: its tooltip goes by the pointer, which a synthetic event does not have.
    assert not found["covers"], (what, found)
    if whole:
        assert not found["cut"], (what, found)


def test_the_compact_widget_has_no_tooltip_closed_or_open_before_or_after_an_update(page):
    expect(page.locator("#r0-fiveHour-row")).to_have_attribute("aria-description", re.compile("."))
    expect(page.locator("#toolbar-clock")).to_have_attribute("aria-description", re.compile("."))
    assert page.evaluate(ANY_TIPS, "body") == []
    prepare(page)
    page.evaluate("""() => {
      const chats = window.__trees.chats, by = id => chats.find(c => c.id === id);
      const now = new Date().toISOString();
      Object.assign(by('a'), {contextTokens: 250000, contextWindow: 272000, contextModel: by('a').model, contextObservedAt: now, retainedRun: true, filesEdited: 3, lastRequest: {input: 100000, cached: 90000},
        workspaceKind: 'chat', title: 'x'.repeat(120)});
      Object.assign(by('a1'), {model: 'claude-haiku-5-5', contextTokens: 120000, contextWindow: 200000, agentName: 'An agent with a very long name '.repeat(4)});
      Object.assign(by('b1'), {status: 'needs input', executionStatus: 'waiting', pendingQuestion: 'Which one?', pendingOptions: ['First', 'Second'], pendingQuestionAt: new Date().toISOString()});
      Object.assign(by('c'), {status: 'failed', executionStatus: 'failed'});
      Object.assign(by('d'), {status: 'compacting', executionStatus: 'compacting', compactionStartedAt: now});
      window.__renderTrees();
    }""")
    page.clock.run_for(1000)
    assert page.locator("#chat-list .runway-context-used").count() and page.locator('#chat-list [data-action="runway-question"]').count()
    assert page.locator("#notch-counts .runway-count, #compact-counts .runway-count").count()
    assert page.evaluate(ANY_TIPS, "body") == []
    for key in ("Claude:a", "Claude:b", "Claude:d"):
        page.evaluate("key => window.__tokenTrackerTest.setTree(key)", key)
        page.clock.run_for(1000)
        assert page.locator(f'#chat-list > .chat[data-key="{key}"]:not(.is-folded) .ag').count(), key
        assert page.evaluate(ANY_TIPS, "body") == [], key
    page.locator('#chat-list [data-action="runway-question"]').first.dispatch_event("click")
    expect(page.locator("#popover")).to_be_visible()
    assert page.evaluate(ANY_TIPS, "body") == []
    page.evaluate("""() => { const chats = window.__trees.chats;
      for (const c of chats) Object.assign(c, {tokens: 900000, toolCalls: 40, updatedAt: new Date().toISOString()});
      chats.push(window.__trees.chat('late', 'a', 0)); window.__renderTrees(); }""")
    page.clock.run_for(2000)
    assert page.evaluate(ANY_TIPS, "body") == []
    page.evaluate("""() => { const node = document.querySelector('#analytics'); node.hidden = false;
      node.innerHTML = window.__tokenTrackerTest.analyticsHTML({}); }""")
    assert page.evaluate(ANY_TIPS, "body") == []


def test_insights_has_no_native_title_and_every_tooltip_fits(page):
    def gaps(data):
        data["coverage"].update(status="partial", gapCount=6, unknownUsageRecords=13, omissions=2, readFailures=1)

    patch_breakdown(page, gaps)
    open_insights(page)
    pick_metric(page, "cost")
    assert page.evaluate(TITLES, ui.DASHBOARD) == []
    for selection in SELECTIONS:
        items = page.locator(f"{ui.INSIGHTS} {selection}")
        for item in (items.first, items.last):
            if selection.startswith('g[data-s^="r:"]'):
                item.dispatch_event("pointerover", {"pointerType": "mouse"})
                expect(page.locator(TIPBOX)).to_be_visible()
                continue
            # The last chat is below the edge of its list: a pointer reaches it only once it is scrolled into view.
            # Scrolling closes a tooltip, so its event has to pass first.
            item.scroll_into_view_if_needed()
            page.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
            check_tip(item, selection)
            assert page.evaluate(TITLES, ui.DASHBOARD) == []
    notes = page.locator(f"{ui.INSIGHTS} [data-tip]")
    assert notes.count()
    for i in range(notes.count()):
        check_tip(notes.nth(i), notes.nth(i).get_attribute("data-tip"), whole=True)
    page.locator(f"{ui.INSIGHTS} .i-hl").dispatch_event("pointerover", {"pointerType": "mouse"})
    for button in ("#dashboard-refresh", "#dashboard-close"):
        check_tip(page.locator(button), button, whole=True)
    page.locator(ui.SETTINGS_TAB).click()
    expect(page.locator(ui.SETTINGS)).to_be_visible()
    # Settings is drawn again once its values have loaded.
    page.wait_for_function("() => { const s = window.TokenTrackerDashboard.state; return s.settingsLoaded && !s.settingsBusy; }")
    assert page.evaluate(TITLES, ui.DASHBOARD) == []
    hints = page.locator(f"{ui.SETTINGS} [data-tip]")
    assert hints.count()
    for i in range(hints.count()):
        hint = hints.nth(i)
        hint.scroll_into_view_if_needed()
        check_tip(hint, hint.get_attribute("data-tip"), whole=True)


@pytest.mark.parametrize("width", (360, 280))
def test_a_chat_tooltip_stays_inside_a_narrow_page(page, width):
    page.set_viewport_size({"width": 720, "height": 608})
    open_insights(page)
    page.add_style_tag(content=f"#dashboard-view:not([hidden]){{width:{width}px!important;min-width:0!important;max-width:{width}px!important}}")
    expect(page.locator(".iw.nar")).to_have_count(1)
    chat = page.locator('.iw .li[data-s^="c:"]').first
    chat.scroll_into_view_if_needed()
    page.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
    check_tip(chat, width)


def test_a_long_hostile_name_stays_text_on_one_line(page):
    name = '<img src=x onerror="window.__injected=true">' + "y" * 120

    def rename(data):
        data["models"] = [[provider, name] for provider, _ in data["models"]]
        for chat in data["chats"]:
            if chat["id"]:
                chat["title"] = name

    patch_breakdown(page, rename)
    open_insights(page)
    for selection in ('.li[data-s^="c:"]', '.lb[data-s^="m:"]'):
        check_tip(page.locator(f"{ui.INSIGHTS} {selection}").first, selection)
        assert page.locator(f"{TIPBOX} .tn").text_content().startswith(name)
        assert page.locator(f"{TIPBOX} b").text_content()
    assert page.locator(f"{ui.INSIGHTS} img").count() == 0 and not page.evaluate("window.__injected || false")


def test_an_unpriced_row_has_no_tooltip_that_only_repeats_it(page):
    def unprice(data):
        at = {column: i for i, column in enumerate(data["columns"])}
        for row in data["rows"]:
            if row[at["model"]] == 0:
                row[at["costOut"]] = row[at["costNew"]] = row[at["costRead"]] = None
                row[at["flags"]] = 1

    patch_breakdown(page, unprice)
    open_insights(page)
    pick_metric(page, "cost")
    page.locator(f"{ui.INSIGHTS} .lb[data-s='m:Opus 5.6']").dispatch_event("pointerover", {"pointerType": "mouse"})
    # The row already says "Opus 5.6 unpriced", so there is nothing to add.
    expect(page.locator(TIPBOX)).to_be_hidden()


def test_a_failed_answer_says_why_in_one_line(page):
    page.evaluate("""() => { window.tokenTrackerInspect(); const api = window.pywebview.api;
      api.open_thread = async () => ({ok: false}); api.queue_message = async () => { throw new Error('bridge'); }; }""")
    # A click on a Codex question goes to Codex, so the sheet with the choices is opened directly.
    page.evaluate("""() => { const t = window.__tokenTrackerTest, chat = t.state.forest.rows.find(c => c.key === 'Codex:question');
      t.openQuestion(chat, document.querySelector('#chat-list [data-action="runway-question"]')); }""")
    options = page.locator("#popover .q-opts")
    expect(options).to_be_visible()
    failure, tall = page.locator("#popover .q-fail"), lambda: options.evaluate("e => e.offsetHeight")
    expect(failure).to_have_count(0)
    before = tall()
    page.locator('#popover [data-action="answer"]').first.dispatch_event("click")
    expect(failure).to_have_text("Could not open Codex. Open the task to choose.")
    expect(failure).to_be_visible()
    expect(failure).to_have_attribute("role", "alert")
    assert tall() - before <= 26, (before, tall())
    page.locator('#popover [data-action="queue-answer"]').last.dispatch_event("click")
    expect(failure).to_have_text("Queue status unknown. Check Codex before retrying.")
    expect(failure).to_have_count(1)
    assert failure.evaluate("e => e.scrollWidth <= e.clientWidth && e.offsetHeight <= 20"), "one line, whole"
    assert tall() - before <= 26, (before, tall())
    page.evaluate("() => { window.pywebview.api.queue_message = async () => ({ok: false, error: 'Refused ' + 'z'.repeat(200)}); }")
    page.locator('#popover [data-action="queue-answer"]').first.dispatch_event("click")
    expect(failure).to_have_text("Refused " + "z" * 51 + "…")
