"""On Windows the page is wider than the window, which only uncovers its middle (app.js tokenTrackerPageBox)."""
import os

import pytest

PAGE = {"width": 840, "height": 1000}


def box(page, width, height, ms=0):
    page.evaluate("([w, h, ms]) => window.tokenTrackerPageBox(w, h, ms)", [width, height, ms])


def inside(page, selector):
    """Visible elements of ``selector`` that reach outside the box the window shows."""
    return page.locator(selector).evaluate_all("""els => {
      const box = document.querySelector('.widget').getBoundingClientRect();
      return els.filter(e => { const r = e.getBoundingClientRect(); return r.width && r.height && (r.left < box.left - 1 || r.right > box.right + 1); }).map(e => e.outerHTML.slice(0, 160));
    }""")


def shot(page, name):
    folder = os.environ.get("UI_RIG_SHOTS")
    if folder:
        view = page.locator(".widget").bounding_box()
        page.screenshot(path=f"{folder}/{name}.png", clip=view)


@pytest.fixture
def fixed(page):
    page.set_viewport_size(PAGE)
    box(page, 328, 110)
    return page


def test_collapsed_box_is_centred_and_contains_its_controls(fixed):
    view = fixed.locator(".widget").bounding_box()
    assert (view["x"], view["y"], view["width"], view["height"]) == (256, 0, 328, 110)
    assert not inside(fixed, ".titlebar button, .rr")
    shot(fixed, "controls")


def test_opening_moves_nothing_sideways_in_the_list(fixed):
    assert fixed.evaluate("window.tokenTrackerInspect()")
    fixed.wait_for_function("document.body.dataset.notchMode === 'inspect'")
    left = []
    for width, height in ((328, 110), (390, 250), (560, 431)):
        box(fixed, width, height)
        left.append(fixed.locator(".chat").first.bounding_box()["x"])
    assert len(set(left)) == 1, left
    assert fixed.locator(".layout").bounding_box()["width"] == 556
    assert not inside(fixed, ".titlebar button, .rr, .chat")
    shot(fixed, "inspect")


def test_closing_keeps_the_list_in_place_until_the_window_is_small(fixed):
    fixed.emulate_media(reduced_motion="no-preference")
    fixed.evaluate("window.tokenTrackerInspect()")
    fixed.wait_for_function("document.body.dataset.notchMode === 'inspect'")
    box(fixed, 560, 431)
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
        assert 240 <= height <= 560, "Settings asks only for what it needs"
    box(fixed, width, height)
    fixed.wait_for_timeout(300)
    view = fixed.locator("#dashboard-view").bounding_box()
    assert abs(view["width"] - width) < 1 and abs(view["height"] - height) < 1
    assert not inside(fixed, "#dashboard-view button, #dashboard-view input, #dashboard-view .dash-hero, #dashboard-view .dash-lower")
    if tab == "settings":
        assert fixed.locator("#dashboard-settings").evaluate("el => el.scrollHeight <= el.clientHeight + 1"), "Settings fits without scrolling"
    shot(fixed, tab)
