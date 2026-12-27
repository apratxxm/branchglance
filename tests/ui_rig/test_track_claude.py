"""The "+ Track Claude" hint: shown only with tracking off and no chats, in place, and it only ever opens Settings."""
import json

import pytest

pytestmark = pytest.mark.ui_rig

EMPTY = """chats => { const t = window.__tokenTrackerTest, data = t.state.snapshot; data.generatedAt = new Date().toISOString();
  if (!chats) for (const p of data.providers) p.chats = [];
  t.render(data); t.notch.autoExpanded = false; window.tokenTrackerCloseInspection(); }"""
PLACES = """() => Object.fromEntries([...document.querySelectorAll('.compact-toolbar button:not(#track-claude), #toolbar-clock, #resets, #weekly-resets, .widget')]
  .filter(e => e.offsetParent).map(e => { const r = e.getBoundingClientRect(); return [e.id || e.className, [r.left, r.top, r.width, r.height]]; }))"""
FIT = """() => { const hint = document.querySelector('#track-claude'), box = e => e.getBoundingClientRect(), r = box(hint);
  const row = document.querySelector('#weekly-resets'), label = box(row).left + parseFloat(getComputedStyle(row, '::before').left);
  return {ink: Math.min(...[...hint.children].map(e => box(e)).filter(b => b.width).map(b => b.left)), label, right: r.right, textRight: box(hint.querySelector('span')).right,
    next: box(document.querySelector('#dashboard-open')).left, inside: hint.scrollWidth <= hint.clientWidth}; }"""


def closed(page, state, *, chats=False, width=540):
    """The closed widget with Claude tracking in `state`; a string is the state, anything else the whole reply."""
    reply = {"ok": True, "state": state, "reason": None} if isinstance(state, str) else state
    page.route("**/api/claude-collection", lambda route: route.fulfill(
        status=200, content_type="application/json", body=json.dumps(reply)))
    page.set_viewport_size({"width": width, "height": 126})
    page.evaluate(EMPTY, chats)
    page.wait_for_function("document.body.dataset.notchMode === 'controls'")
    page.evaluate("() => window.__tokenTrackerTest.loadClaudeTracking()")
    return page.locator("#track-claude")


def test_it_shows_with_tracking_off_and_no_chats(page):
    hint = closed(page, "off")
    assert hint.is_visible() and hint.inner_text() == "Track Claude"
    assert page.get_by_role("button", name="Track Claude").count() == 1


@pytest.mark.parametrize("reply", ("on", "partial", "blocked", "vetoed", "unavailable", "surprise",
                                   {"ok": True}, {"ok": False, "state": "off"},
                                   {"ok": True, "state": "off", "reason": "Claude Code is too old to be tracked."}))
def test_it_stays_away_in_every_other_state(page, reply):
    assert closed(page, reply).is_hidden()


def test_it_stays_away_with_active_chats(page):
    assert closed(page, "off", chats=True).is_hidden()
    page.evaluate(EMPTY, False)
    assert page.locator("#track-claude").is_visible()


@pytest.mark.parametrize("width", (300, 328, 405, 540))
def test_it_lines_up_and_moves_nothing(page, width):
    hint = closed(page, "on", width=width)
    before = page.evaluate(PLACES)
    page.evaluate("() => { const t = window.__tokenTrackerTest; t.claudeTracking.state = 'off'; t.syncTrackHint(); }")
    assert hint.is_visible() and page.evaluate(PLACES) == before
    fit = page.evaluate(FIT)
    assert abs(fit["ink"] - fit["label"]) <= 1 and fit["textRight"] <= fit["next"] and fit["inside"], fit


def test_a_click_or_enter_opens_settings_and_never_turns_tracking_on(page):
    posts = []
    page.on("request", lambda request: posts.append(request.url) if request.method == "POST" and "claude" in request.url else None)
    hint = closed(page, "off")
    hint.click()
    hint.focus()
    page.keyboard.press("Enter")
    page.wait_for_function("window.__rigCalls.filter(c => c[0] === 'open-settings').length === 2")
    assert page.evaluate("localStorage.getItem('branchglanceSettingsGoto')").startswith("claude:")
    assert not posts and page.evaluate("document.body.dataset.notchMode") == "controls"


def test_without_the_settings_window_it_opens_settings_in_the_widget(page):
    page.evaluate("() => { window.__rigOpenSettingsResult = false; }")
    closed(page, "off").click()
    page.wait_for_function("document.querySelector('#dashboard-tab-settings').getAttribute('aria-selected') === 'true'")
    assert page.evaluate("localStorage.getItem('branchglanceSettingsGoto')") is None


def test_pressing_it_does_not_drag_the_window(page):
    hint = closed(page, "off")
    page.evaluate("""() => { window.__drags = 0; widgetLock.known = true; widgetLock.locked = false;
      window.pywebview.api.begin_drag = async () => { window.__drags++; return {accepted: true, generation: 1}; };
      window.pywebview.api.end_drag = async () => true; window.__tokenTrackerTest.setupWindowDrag(); }""")
    box = hint.bounding_box()
    page.mouse.move(box["x"] + 20, box["y"] + 10)
    page.mouse.down()
    page.mouse.move(box["x"] + 40, box["y"] + 10)
    page.mouse.up()
    page.wait_for_timeout(100)
    assert page.evaluate("window.__drags") == 0


@pytest.mark.parametrize("age,goes", ((0, True), (60000, False)))
def test_settings_goes_to_the_claude_section_once(page, server, age, goes):
    """The settings window starts at the Claude section when the hint opened it, and not later for a note left behind."""
    page.set_viewport_size({"width": 440, "height": 360})
    page.evaluate("age => localStorage.setItem('branchglanceSettingsGoto', 'claude:' + (Date.now() - age))", age)
    page.goto(server + "/reset_actions.html#t=fictional")
    page.wait_for_function("localStorage.getItem('branchglanceSettingsGoto') === null")
    top, scrolled, focused = page.evaluate("""() => [document.querySelector('#claude-toggle').getBoundingClientRect().bottom <= innerHeight,
      scrollY + (document.querySelector('.settings').scrollTop || 0) > 0, document.activeElement.id]""")
    assert (top and scrolled) is goes and (focused == "claude-heading") is goes
