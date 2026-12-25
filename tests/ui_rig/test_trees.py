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
SIZE = {"width": 540, "height": 1100}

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
    page.wait_for_function("window.__tokenTrackerTest.state.snapshot")  # SETUP rewrites the page's first data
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


def test_a_folded_pile_ends_before_the_next_chat(page):
    prepare(page)
    # The room under each chat, measured from the lowest thing drawn: the pile's edge, or the card without agents.
    gaps = page.evaluate("""() => [...document.querySelectorAll('#chat-list > .chat')].slice(0, -1).map(c => {
      const pile = getComputedStyle(c, '::after'), folded = c.matches('.has-agents.is-folded');
      const end = folded ? c.getBoundingClientRect().top + parseFloat(pile.top) + parseFloat(pile.height)
        : c.querySelector(':scope > .row').getBoundingClientRect().bottom;
      return Math.round((c.nextElementSibling.getBoundingClientRect().top - end) * 10) / 10;
    })""")
    assert gaps == [4] * 5


def test_resting_opens_and_leaving_closes_after_the_delay(page):
    prepare(page)
    rest(page, A, 180)
    assert opened(page) == []
    page.clock.run_for(40)
    assert opened(page) == [A]
    expect(page.locator(f'.runway-fold[data-key="{A}"]')).to_have_attribute("aria-expanded", "true")
    page.mouse.move(530, 1080)
    page.clock.run_for(180)
    assert opened(page) == [A]
    page.clock.run_for(40)
    assert opened(page) == []


def test_crossing_and_returning_do_nothing(page):
    prepare(page)
    for key in (A, B, C, D):
        rest(page, key, 150)
    page.mouse.move(530, 1080)
    page.clock.run_for(600)
    assert opened(page) == []
    rest(page, A)
    page.mouse.move(530, 1080)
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


# The window follows what the page asks, so a shorter list can pull the widget out from under a still pointer.
HOST = """keepOpen => {
  window.__sent = []; window.__leaves = 0;
  window.runwayMaxNotchHeight = () => 1000;
  const api = window.pywebview.api;
  api.get_keep_open = async () => ({keepOpen, keepOpenRevision: 1});
  api.set_notch = async (expanded, height, reduced, mode) => {
    window.__sent.push([mode, height]);
    setTimeout(() => window.tokenTrackerPageBox(540, height, reduced ? 0 : 200), 0);
  };
  document.querySelector('.widget').addEventListener('pointerleave', () => window.__leaves++);
}"""
AWAY = (530, 1080)


def settle(page, ms=1200):
    """Fake time for the page's timers beside real time for its CSS transitions and boundary events."""
    for _ in range(ms // 50):
        page.clock.run_for(50)
        page.wait_for_timeout(50)


def hosted(page, keep_open=False):
    page.wait_for_function("window.__tokenTrackerTest.state.snapshot")  # SETUP rewrites the page's first data
    # The page load's pop-up timer is a real one, which the fake clock installed next could not clear.
    page.evaluate("() => { const n = window.__tokenTrackerTest.notch; clearTimeout(n.autoTimer); n.autoTimer = null; }")
    page.clock.install()
    page.clock.pause_at(dt.datetime.now() + dt.timedelta(seconds=2))
    page.set_viewport_size(SIZE)
    page.emulate_media(reduced_motion="no-preference")
    page.evaluate(HOST, keep_open)
    page.evaluate(SETUP.replace("t.setupRunwayTrees(document.querySelector('.widget'));", "t.setupNotch();"), AGENTS)
    page.evaluate("window.__tokenTrackerTest.notch.manual = false")
    settle(page)
    assert sent(page)[-1][0] == "inspect"
    return sent(page)[-1][1]


def sent(page):
    return page.evaluate("window.__sent")


def mode(page):
    return page.evaluate("window.__tokenTrackerTest.notch.mode")


def bottom(page):
    return page.evaluate("document.querySelector('.widget').getBoundingClientRect().bottom")


def leaves(page):
    return page.evaluate("window.__leaves")


def rest_below_a_closing_tree(page):
    """Open the tall tree, then stop on the last card: the tree closes and the list ends above the pointer."""
    closed = hosted(page)
    page.mouse.move(*card(page, A), steps=4)
    settle(page)
    assert opened(page) == [A]
    x, y = card(page, F)
    assert y > closed + 40
    page.mouse.move(x, y, steps=4)
    settle(page)
    assert opened(page) == []
    return closed, x, y


def assert_held(page, closed, y):
    assert mode(page) == "inspect"
    assert leaves(page) == 0
    assert bottom(page) >= y
    assert closed < sent(page)[-1][1] <= y + 13


def test_a_closing_tree_does_not_leave_a_resting_pointer_outside(page):
    closed, _, y = rest_below_a_closing_tree(page)
    assert_held(page, closed, y)
    page.evaluate("window.__renderTrees()")
    settle(page)
    assert_held(page, closed, y)


def test_moving_off_the_held_widget_collapses_it(page):
    _, x, _ = rest_below_a_closing_tree(page)
    page.mouse.move(x, AWAY[1], steps=6)
    settle(page)
    assert leaves(page) == 1
    assert mode(page) == "controls"
    assert sent(page)[-1][0] == "controls"


def test_moving_up_into_the_list_removes_the_strip(page):
    closed, _, _ = rest_below_a_closing_tree(page)
    page.mouse.move(*card(page, C), steps=6)
    settle(page)
    assert mode(page) == "inspect"
    assert sent(page)[-1][1] == closed


def test_a_shrink_never_grows_and_moving_in_the_strip_resends_nothing(page):
    closed, x, y = rest_below_a_closing_tree(page)
    heights = [height for _, height in sent(page)]
    top = heights.index(max(heights))
    assert heights[top:] == sorted(heights[top:], reverse=True)
    count, held = len(heights), heights[-1]
    for dx, dy in ((10, -8), (20, -20), (5, 6), (0, -30), (8, 0)):
        assert y + dy > closed
        page.mouse.move(x + dx, y + dy, steps=3)
        settle(page, 300)
    assert len(sent(page)) == count, sent(page)[count:]
    assert bottom(page) == held


def test_a_pointer_elsewhere_leaves_no_strip(page):
    closed = hosted(page)
    page.evaluate("window.__tokenTrackerTest.notch.manual = true")
    page.evaluate("key => window.__tokenTrackerTest.setTree(key)", A)
    settle(page)
    assert sent(page)[-1][1] > closed
    page.evaluate("window.__tokenTrackerTest.setTree(null)")
    settle(page)
    assert sent(page)[-1][1] == closed
    page.evaluate("window.__trees.chats = window.__trees.chats.filter(c => !['Claude:e', 'Claude:f'].includes(c.key)); window.__renderTrees()")
    settle(page)
    assert sent(page)[-1][0] == "inspect"
    assert sent(page)[-1][1] < closed


def test_keep_open_leaves_no_strip(page):
    closed = hosted(page, keep_open=True)
    page.mouse.move(*card(page, A), steps=4)
    settle(page)
    page.mouse.move(*card(page, F), steps=4)
    settle(page)
    assert opened(page) == []
    assert mode(page) == "inspect"
    assert sent(page)[-1][1] == closed


def test_the_pop_up_closing_its_tree_does_not_collapse_a_resting_pointer(page):
    closed = hosted(page)
    born(page, "b2", "b")
    assert opened(page) == [B]
    settle(page, 1500)  # the window has finished growing for the tree
    page.clock.run_for(400)
    x, y = card(page, F)
    assert bottom(page) > y
    page.mouse.move(x, y)
    assert opened(page) == [B], "the pointer comes to rest while the pop-up still shows the tree"
    # The pop-up's two seconds end before the pointer's own 200 ms would close the tree.
    page.clock.run_for(120)
    assert opened(page) == []
    settle(page)
    assert y > closed
    assert_held(page, closed, y)


def test_rows_leaving_do_not_collapse_a_resting_pointer(page):
    closed = hosted(page)
    x, y = card(page, F)
    page.mouse.move(x, y, steps=4)
    settle(page)
    page.evaluate("window.__trees.chats = window.__trees.chats.filter(c => c.key === 'Claude:f'); window.__renderTrees()")
    settle(page)
    assert sent(page)[-1][1] <= y + 13 < closed
    assert mode(page) == "inspect"
    assert leaves(page) == 0
    assert bottom(page) >= y
