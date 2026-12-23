"""The widget bar: clickables hold their place when it opens, and every part of it drags."""
import pytest

pytestmark = pytest.mark.ui_rig

PLACES = """() => { const w = document.querySelector('.widget').getBoundingClientRect(), centre = w.left + w.width / 2;
  return Object.fromEntries([...document.querySelectorAll('.compact-toolbar button, .compact-toolbar [role=button]')]
    .filter(e => e.offsetParent && e.getBoundingClientRect().width > 2)
    .map(e => [e.id || e.dataset.action, Math.round((e.getBoundingClientRect().left - centre) * 10) / 10])); }"""
BRIDGE = """locked => { window.__calls = []; window.__clicks = 0; widgetLock.known = true; widgetLock.locked = locked; window.__tokenTrackerTest.setupWindowDrag();
  window.pywebview = {api: {begin_drag: async () => { window.__calls.push('begin'); return {accepted: true, generation: 1}; },
                            end_drag: async (generation, commit) => { window.__calls.push('end:' + commit); return true; }}};
  document.querySelector('#dashboard-open').addEventListener('click', () => window.__clicks++); }"""


def bar(page, locked=False):
    page.set_viewport_size({"width": 560, "height": 478})
    page.evaluate("() => window.tokenTrackerInspect()")
    page.evaluate(BRIDGE, locked)
    box = page.locator("#dashboard-open").bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def seen(page):
    page.wait_for_timeout(100)
    return page.evaluate("() => [window.__calls, window.__clicks]")


def test_clickables_hold_their_place_when_the_widget_opens(page):
    places = {}
    for width in (328, 560):
        bar(page)
        page.set_viewport_size({"width": width, "height": 478})
        places[width] = page.evaluate(PLACES)
    assert len(places[328]) >= 8
    assert places[328] == places[560]


def test_drag_from_an_icon_moves_without_pressing_it(page):
    x, y = bar(page)
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 6, y)
    page.mouse.up()
    assert seen(page) == [["begin", "end:true"], 0]


def test_small_movement_on_an_icon_is_a_click(page):
    x, y = bar(page)
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 2, y)
    page.mouse.up()
    assert seen(page) == [[], 1]


def test_locked_widget_does_not_drag(page):
    x, y = bar(page, locked=True)
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 6, y)
    page.mouse.up()
    assert seen(page)[0] == []


@pytest.mark.parametrize("start", ["icon", "bare"])
def test_release_outside_the_window_ends_the_drag(page, start):
    x, y = bar(page)
    if start == "bare":
        box = page.locator("#toolbar-clock").bounding_box()
        x = box["x"] - 20
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(-40, -40, steps=3)
    page.mouse.up()
    assert seen(page) == [["begin", "end:true"], 0]


def test_an_elements_blur_does_not_end_the_drag(page):
    x, y = bar(page)
    page.evaluate("() => document.querySelector('#widget-keep-open').focus()")
    page.mouse.move(x, y)
    page.mouse.down()
    page.evaluate("() => document.querySelector('#widget-keep-open').blur()")
    page.mouse.move(x + 6, y)
    page.mouse.up()
    assert seen(page) == [["begin", "end:true"], 0]
