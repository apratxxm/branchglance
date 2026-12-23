"""Agent trees open under a resting pointer. Real mouse moves; a paused clock makes the 200 ms exact."""
import datetime as dt
import os

import pytest
if os.environ.get("TOKEN_TRACKER_UI_RIG") == "1":
    from playwright.sync_api import expect

from conftest import _rig_context

pytestmark = pytest.mark.ui_rig

# A has the tallest tree (with a nested agent), B and D one agent each, C, E and F none.
A, B, C, D, E, F = ("Claude:a", "Claude:b", "Claude:c", "Claude:d", "Claude:e", "Claude:f")
AGENTS = {"a1": "a", "a2": "a", "a3": "a", "a4": "a1", "a5": "a", "b1": "b", "d1": "d"}
SIZE = {"width": 560, "height": 1100}

SETUP = """agents => {
  const t = window.__tokenTrackerTest, now = () => new Date().toISOString();
  const chat = (id, parent, minutes) => ({id, key: 'Claude:' + id, parentKey: parent ? 'Claude:' + parent : null,
    title: (parent ? 'Agent ' : 'Chat ') + id, model: 'claude-opus-5-6', status: 'running', statusSource: 'transcript',
    executionStatus: 'running', executionSource: 'transcript', executionObservedAt: now(), activeRunStartedAt: now(),
    updatedAt: new Date(Date.now() - (minutes + 1) * 60000).toISOString(), workspace: 'C:\\\\fictional\\\\acme', workspaceKind: 'project'});
  const chats = ['a', 'b', 'c', 'd', 'e', 'f'].map((id, i) => chat(id, null, i))
    .concat(Object.entries(agents).map(([id, parent]) => chat(id, parent, 20)));
  window.__trees = {chats, chat};
  window.__renderTrees = () => {
    const snapshot = t.state.snapshot, list = window.__trees.chats;
    snapshot.generatedAt = now();
    snapshot.graph = {revision: (snapshot.graph?.revision || 0) + 1, edges: Object.fromEntries(list.map(c => [c.key, c.parentKey]))};
    for (const provider of snapshot.providers) provider.chats = provider.name === 'Claude' ? list.map(c => ({...c})) : [];
    t.render(snapshot);
  };
  window.__renderTrees();
  t.notch.activeKeys = null; t.notch.workStates.clear(); window.__renderTrees();
  clearTimeout(t.notch.autoTimer); t.notch.autoTimer = null;  // the page load's own, from before the paused clock
  t.setupRunwayTrees(document.querySelector('.widget'));
  t.notch.manual = true; t.notch.inspecting = true; t.setTree(null); t.setNotch(true);
}"""


def prepare(page):
    page.clock.install()
    page.clock.pause_at(dt.datetime.now() + dt.timedelta(seconds=2))
    page.set_viewport_size(SIZE)
    page.evaluate(SETUP, AGENTS)
    page.clock.run_for(1000)
    expect(page.locator("#chat-list > .chat")).to_have_count(6)
    assert opened(page) == []
    return page


def opened(page):
    return page.evaluate("[...document.querySelectorAll('#chat-list > .chat.has-agents:not(.is-folded)')].map(c => c.dataset.key)")


def point(page, selector):
    box = page.locator(selector).bounding_box()
    return box["x"] + 60, box["y"] + box["height"] / 2


def card(page, key):
    return point(page, f'#chat-list > .chat[data-key="{key}"] > .row')


def agent(page, key):
    return point(page, f'#chat-list .ag[data-sub="{key}"]')


def rest(page, key, ms=250):
    page.mouse.move(*card(page, key))
    page.clock.run_for(ms)


def chat_under(page, x, y):
    return page.evaluate("([x, y]) => document.elementFromPoint(x, y)?.closest('#chat-list > .chat')?.dataset.key ?? null", [x, y])


def test_resting_opens_and_leaving_closes_after_the_delay(page):
    prepare(page)
    rest(page, A, 180)
    assert opened(page) == []
    page.clock.run_for(40)
    assert opened(page) == [A]
    expect(page.locator(f'.runway-fold[data-key="{A}"]')).to_have_attribute("aria-expanded", "true")
    page.mouse.move(540, 1080)
    page.clock.run_for(180)
    assert opened(page) == [A]
    page.clock.run_for(40)
    assert opened(page) == []


def test_crossing_and_returning_do_nothing(page):
    prepare(page)
    for key in (A, B, C, D):
        rest(page, key, 150)
    page.mouse.move(540, 1080)
    page.clock.run_for(600)
    assert opened(page) == []
    rest(page, A)
    page.mouse.move(540, 1080)
    page.clock.run_for(150)
    rest(page, A, 600)
    assert opened(page) == [A]


def test_the_zone_covers_the_card_its_agents_and_the_gaps(page):
    prepare(page)
    rest(page, A)
    for key in ("Claude:a1", "Claude:a4", "Claude:a5"):
        page.mouse.move(*agent(page, key), steps=8)
        page.clock.run_for(400)
        assert opened(page) == [A]
    page.mouse.move(*card(page, A), steps=20)
    page.clock.run_for(400)
    assert opened(page) == [A]


def test_moving_down_swaps_in_one_step_and_back_up(page):
    prepare(page)
    rest(page, A)
    rest(page, B, 180)
    assert opened(page) == [A]
    page.clock.run_for(40)
    assert opened(page) == [B]
    rest(page, A, 180)
    assert opened(page) == [B]
    page.clock.run_for(40)
    assert opened(page) == [A]


def test_passing_over_other_chats_does_not_keep_a_tree_open(page):
    prepare(page)
    rest(page, A)
    rest(page, C, 120)
    rest(page, E, 100)
    assert opened(page) == []


def test_a_list_that_moves_under_a_still_pointer_opens_nothing(page):
    prepare(page)
    rest(page, A)
    x, y = card(page, B)
    page.mouse.move(x, y)
    page.clock.run_for(250)
    assert opened(page) == [B]
    # A's tree was the taller one, so the list rose and something else is under the pointer now.
    assert chat_under(page, x, y) != B
    page.clock.run_for(2000)
    page.mouse.move(x, y)
    page.clock.run_for(2000)
    assert opened(page) == [B]
    page.evaluate("window.__renderTrees()")
    page.clock.run_for(2000)
    assert opened(page) == [B]
    # The next real move outside closes it, or opens what it rests on.
    page.mouse.move(x + 3, y)
    under = chat_under(page, x + 3, y)
    page.clock.run_for(180)
    assert opened(page) == [B]
    page.clock.run_for(40)
    assert opened(page) == ([under] if under == D else [])


def test_a_refresh_during_a_hover_changes_nothing(page):
    prepare(page)
    rest(page, A, 120)
    page.evaluate("window.__renderTrees()")
    assert opened(page) == []
    page.clock.run_for(100)
    assert opened(page) == [A]
    page.evaluate("window.__renderTrees()")
    page.clock.run_for(1000)
    assert opened(page) == [A]


def born(page, ident, parent):
    page.evaluate("([id, parent]) => { window.__trees.chats.push(window.__trees.chat(id, parent, 0)); window.__renderTrees(); }", [ident, parent])


def test_activity_opens_only_its_chat_and_closes_with_the_pop_up(page):
    prepare(page)
    born(page, "b2", "b")
    assert opened(page) == [B]
    born(page, "d2", "d")
    assert opened(page) == [D]
    born(page, "g", None)
    assert opened(page) == [D], "a new top-level chat is not a pop-up event"
    page.clock.run_for(3200)
    assert opened(page) == []


def test_activity_elsewhere_leaves_the_hovered_tree(page):
    prepare(page)
    rest(page, A)
    born(page, "b2", "b")
    assert opened(page) == [A]
    page.clock.run_for(3200)
    assert opened(page) == [A]


def test_keyboard_focus_opens_and_leaving_closes(page):
    prepare(page)
    button = page.locator(f'.runway-fold[data-key="{A}"]')
    for _ in range(60):
        page.keyboard.press("Tab")
        if button.evaluate("b => document.activeElement === b"):
            break
    expect(button).to_be_focused()
    assert opened(page) == [A]
    rest(page, B, 600)
    assert opened(page) == [A], "a focused control holds its tree"
    page.evaluate("document.activeElement.blur()")
    assert opened(page) == []


def test_a_mouse_click_does_not_toggle(page):
    prepare(page)
    page.locator(f'.runway-fold[data-key="{A}"]').click()
    assert opened(page) == []
    page.clock.run_for(250)
    assert opened(page) == [A]
    page.locator(f'.runway-fold[data-key="{A}"]').click()
    assert opened(page) == [A]


def test_a_tap_opens_and_closes(browser, server):
    context, page, errors = _rig_context(browser, server, SIZE, has_touch=True)
    try:
        page.goto(server + "/runway.html?review=1&capture=tree")
        page.wait_for_function("window.__tokenTrackerTest && document.querySelector('#dashboard-open')")
        page.evaluate("document.addEventListener('click', window.__tokenTrackerTest.handleClick)")
        prepare(page)
        row = f'#chat-list > .chat[data-key="{A}"] > .row'
        page.locator(row).tap(position={"x": 60, "y": 20})
        assert opened(page) == [A]
        page.clock.run_for(1000)
        assert opened(page) == [A]
        page.locator(row).tap(position={"x": 60, "y": 20})
        assert opened(page) == []
        assert not errors, "\n".join(errors)
    finally:
        context.close()


def test_sheets_slide_unless_motion_is_reduced(page):
    prepare(page)
    full = page.locator(f'#chat-list > .chat[data-key="{A}"] .tray-full')
    assert full.evaluate("e => getComputedStyle(e).transitionDuration") == "0s"
    page.emulate_media(reduced_motion="no-preference")
    assert "0.23s" in full.evaluate("e => getComputedStyle(e).transitionDuration")
    rest(page, A)
    assert "0.38s" in full.evaluate("e => getComputedStyle(e).transitionDuration")
