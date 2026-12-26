"""On Windows the page is wider than the window, which only uncovers its middle (app.js tokenTrackerPageBox)."""
import os

import pytest

PAGE = {"width": 840, "height": 1000}


def box(page, width, height, ms=0):
    page.evaluate("([w, h, ms]) => window.tokenTrackerPageBox(w, h, ms)", [width, height, ms])


def inside(page, selector):
    """Visible elements of ``selector`` that reach outside the box the window shows. Inert panes are off-view (opacity 0, clipped by the stage) and are skipped."""
    return page.locator(selector).evaluate_all("""els => {
      const box = document.querySelector('.widget').getBoundingClientRect();
      return els.filter(e => { if (e.closest('[inert]')) return false; const r = e.getBoundingClientRect(); return r.width && r.height && (r.left < box.left - 1 || r.right > box.right + 1); }).map(e => e.outerHTML.slice(0, 160));
    }""")


def shot(page, name):
    folder = os.environ.get("UI_RIG_SHOTS")
    if folder:
        view = page.locator(".widget").bounding_box()
        page.screenshot(path=f"{folder}/{name}.png", clip=view)


@pytest.fixture
def fixed(page):
    page.set_viewport_size(PAGE)
    # The capture fixture pins the list to its box once the sample data lands; the app never does.
    page.wait_for_function("document.querySelector('.layout').style.minWidth === '100%'")
    page.evaluate("() => { for (const name of ['width', 'min-width']) document.querySelector('.layout').style.removeProperty(name); }")
    box(page, 328, 110)
    return page


def test_collapsed_box_is_centred_and_contains_its_controls(fixed):
    view = fixed.locator(".widget").bounding_box()
    assert (view["x"], view["y"], view["width"], view["height"]) == (256, 0, 328, 110)
    assert not inside(fixed, ".titlebar button, .rr")
    shot(fixed, "controls")


@pytest.mark.parametrize("wait", [0, 60, 150, 400])
def test_a_width_measured_before_the_page_was_fixed_never_reaches_the_list(page, wait):
    page.set_viewport_size(PAGE)
    page.wait_for_function("document.querySelector('.layout').style.minWidth === '100%'")
    page.evaluate("() => { for (const name of ['width', 'min-width']) document.querySelector('.layout').style.removeProperty(name); }")
    page.evaluate("window.tokenTrackerInspect()")
    page.wait_for_timeout(wait)
    box(page, 540, 431)
    page.wait_for_timeout(400)  # the measurement waits 180 ms
    assert page.locator(".layout").bounding_box()["width"] == 536


def test_opening_moves_nothing_sideways_in_the_list(fixed):
    assert fixed.evaluate("window.tokenTrackerInspect()")
    fixed.wait_for_function("document.body.dataset.notchMode === 'inspect'")
    left = []
    for width, height in ((328, 110), (390, 250), (540, 431)):
        box(fixed, width, height)
        left.append(fixed.locator(".chat").first.bounding_box()["x"])
    assert len(set(left)) == 1, left
    assert fixed.locator(".layout").bounding_box()["width"] == 536
    assert not inside(fixed, ".titlebar button, .rr, .chat")
    shot(fixed, "inspect")


def test_a_running_chat_can_start_waiting(fixed):
    # Its timer turns into a button, the first time a slot changes element while the row is being patched in place.
    seen = fixed.evaluate("""async () => {
      // One row either way, holding a button only while the chat waits.
      const shown = () => { const rows = document.querySelectorAll('#chat-list .runway-agent[data-key="Codex:question"]');
        return [rows.length, rows[0]?.querySelectorAll('[data-action="runway-question"]').length, rows[0]?.querySelectorAll('[data-runway-slot="elapsed"]').length]; }, seen = [];
      const t = window.__tokenTrackerTest, data = await (await fetch('/api/stats')).json();
      const ask = data.providers[0].chats.find(chat => chat.id === 'question');
      const question = {...ask};
      Object.assign(ask, {status: 'running', executionStatus: 'running', pendingQuestion: null, pendingQuestionAt: null});
      t.render(data); seen.push(shown());
      Object.assign(ask, question);
      t.render(data); seen.push(shown());
      Object.assign(ask, {status: 'running', executionStatus: 'running', pendingQuestion: null, pendingQuestionAt: null});
      t.render(data); seen.push(shown());
      return seen;
    }""")
    assert seen == [[1, 0, 1], [1, 1, 1], [1, 0, 1]]


def test_a_named_part_of_a_row_can_change_element(page):
    # No sample chat swaps one of these today, so the row patcher is called directly.
    swaps = page.evaluate("""() => {
      const row = document.createElement('div');
      const part = tag => `<${tag} data-runway-slot="fold">x</${tag}><span data-runway-slot="title">Title</span>`;
      runwayPatchContent(row, part('span'));
      const title = row.lastElementChild, seen = [];
      for (const tag of ['button', 'span']) { runwayPatchContent(row, part(tag)); seen.push(row.innerHTML === part(tag) && row.lastElementChild === title); }
      return seen;
    }""")
    assert swaps == [True, True], "the new element takes the old one's place and the rest of the row stays"


def test_closing_keeps_the_list_in_place_until_the_window_is_small(fixed):
    fixed.emulate_media(reduced_motion="no-preference")
    fixed.evaluate("window.tokenTrackerInspect()")
    fixed.wait_for_function("document.body.dataset.notchMode === 'inspect'")
    box(fixed, 540, 431)
    fixed.evaluate("window.tokenTrackerCloseInspection()")
    assert fixed.evaluate("window.__tokenTrackerTest.notch.mode") == "controls"
    assert fixed.evaluate("[document.body.dataset.notchMode, document.body.classList.contains('notch-closing')]") == ["inspect", True]
    fixed.wait_for_function("document.body.dataset.notchMode === 'controls' && !document.body.classList.contains('notch-closing')")


@pytest.mark.parametrize("tab,width,height", [("insights", 806, 676), ("settings", 540, 0)])
def test_dashboard_fills_its_box(fixed, tab, width, height):
    sent = fixed.evaluate("""tab => { window.__sent = []; window.pywebview.api.set_notch = async (...args) => { window.__sent.push(args); }; window.tokenTrackerOpenDashboard(tab); }""", tab)
    fixed.wait_for_function("() => { const s = window.TokenTrackerDashboard.state; return s.tab !== 'settings' || s.settingsLoaded && !s.settingsBusy; }")
    fixed.wait_for_timeout(400)
    sent = fixed.evaluate("window.__sent.at(-1)")
    assert sent[3] == ("settings" if tab == "settings" else "dashboard"), sent
    if not height:
        height = sent[1]
        assert 'Loading' not in fixed.locator('#dashboard-settings').inner_text()
        # It must not resize as it loads (470 is the size asked for before the first measurement).
        assert {args[1] for args in fixed.evaluate("window.__sent") if args[3] == "settings"} <= {470, height}
        # Five switches for Insights took this from under 560 to 716. A lower screen scrolls: see the next test.
        assert 240 <= height <= 720, "Settings asks only for what it needs"
    box(fixed, width, height)
    fixed.wait_for_timeout(300)
    view = fixed.locator("#dashboard-view").bounding_box()
    assert abs(view["width"] - width) < 1 and abs(view["height"] - height) < 1
    assert not inside(fixed, "#dashboard-view button, #dashboard-view input, #dashboard-view .dash-hero")
    if tab == "settings":
        assert fixed.locator("#dashboard-settings").evaluate("el => el.scrollHeight <= el.clientHeight + 1"), "Settings fits without scrolling"
    shot(fixed, tab)


@pytest.mark.parametrize("height", [672, 560, 420])
def test_settings_scrolls_to_its_last_row_on_a_low_screen(fixed, height):
    fixed.evaluate("()=>{window.pywebview.api.set_notch=async()=>{};window.tokenTrackerOpenDashboard('settings')}")
    fixed.wait_for_function("() => { const s = window.TokenTrackerDashboard.state; return s.settingsLoaded && !s.settingsBusy; }")
    box(fixed, 540, height)
    fixed.wait_for_timeout(500)
    panel = fixed.locator("#dashboard-settings")
    seen = """el => { const box = el.getBoundingClientRect(), page = document.querySelector('#dashboard-view').getBoundingClientRect(),
      rows = [...el.querySelectorAll('button, input, a, h2, h3')].map(e => e.getBoundingClientRect()).filter(r => r.width && r.height);
      return {over: el.scrollHeight - el.clientHeight, top: Math.min(...rows.map(r => r.top)) - box.top,
        bottom: box.bottom - Math.max(...rows.map(r => r.bottom)), inside: page.bottom - box.bottom}; }"""
    start = panel.evaluate(seen)
    assert start["over"] > 0 and start["top"] >= 0 and start["bottom"] < 0 and start["inside"] >= -1, start
    shot(fixed, f"settings-low-{height}")
    view = panel.bounding_box()
    fixed.mouse.move(view["x"] + view["width"] / 2, view["y"] + view["height"] / 2)
    fixed.mouse.wheel(0, 2000)
    fixed.wait_for_timeout(300)
    end = panel.evaluate(seen)
    assert end["bottom"] >= 0 and end["inside"] >= -1, end
    shot(fixed, f"settings-low-{height}-end")


@pytest.mark.parametrize("height", [648, 554, 478])
def test_every_insights_panel_is_whole_or_reachable(fixed, height):
    fixed.evaluate("()=>{window.pywebview.api.set_notch=async()=>{};window.tokenTrackerOpenDashboard('insights')}")
    fixed.wait_for_selector("#dashboard-insights .iw:not(.loading) .i-p")
    box(fixed, 806, height)
    fixed.wait_for_timeout(500)
    assert not inside(fixed, "#dashboard-insights .i-hero, #dashboard-insights .i-p")
    result = fixed.evaluate("""() => {
      const panel=document.querySelector('#dashboard-insights'), over=panel.scrollHeight-panel.clientHeight;
      panel.scrollTop=panel.scrollHeight;
      const parts=[...panel.querySelectorAll('.i-p')], bottom=Math.max(...parts.map(e=>e.getBoundingClientRect().bottom));
      // Each panel's own content is inside it, not cut off.
      const cut=parts.filter(e=>{const r=e.getBoundingClientRect(), b=e.querySelector('.i-b').getBoundingClientRect(); return b.bottom>r.bottom+1;}).map(e=>e.dataset.id);
      return {count:parts.length, over, hidden:bottom-panel.getBoundingClientRect().bottom, cut};
    }""")
    assert result["count"] == 3 and result["hidden"] <= 1 and not result["cut"], result
    # 648 is the window the page asks for: 40 of header and the rest at 1.12. A shorter screen scrolls.
    if height == 648:
        assert result["over"] <= 1, result
