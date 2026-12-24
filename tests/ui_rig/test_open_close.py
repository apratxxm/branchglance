"""The widget closes once the pointer has gone, and opens by itself only now and then."""
import pytest

from test_trees import A, born, point, prepare

pytestmark = pytest.mark.ui_rig

OUTSIDE = (300, 1090)


def ready(page):
    """A closed widget in a page tall enough to have somewhere outside it."""
    prepare(page)
    page.evaluate("""() => { const t = window.__tokenTrackerTest, w = document.querySelector('.widget');
      w.style.setProperty('height', '700px', 'important');
      Object.assign(t.notch, {manual: false, inspecting: false, autoExpanded: false}); t.setNotch(false); }""")
    page.mouse.move(*OUTSIDE)
    page.clock.run_for(600)
    assert mode(page) == "controls"
    return page


def mode(page):
    return page.evaluate("window.__tokenTrackerTest.notch.mode")


def enter(page):
    page.mouse.move(200, 20)
    page.mouse.move(220, 30, steps=4)
    page.clock.run_for(400)
    assert mode(page) == "inspect"


def forget_last_look(page):
    page.evaluate("window.__tokenTrackerTest.notch.revealedAt = -Infinity")


def leave(page):
    page.mouse.move(*OUTSIDE)
    page.clock.run_for(600)


def test_leaving_closes(page):
    ready(page)
    enter(page)
    leave(page)
    assert mode(page) == "controls"


def test_a_leave_the_browser_missed_is_noticed(page):
    ready(page)
    page.evaluate("window.pywebview = {api: {pointer_over: async () => window.__over}}; window.__over = true")
    enter(page)
    page.clock.run_for(3000)
    assert mode(page) == "inspect"
    page.evaluate("window.__over = null")
    page.clock.run_for(3000)
    assert mode(page) == "inspect", "an unknown position is not a leave"
    page.evaluate("window.__over = false")
    for _ in range(4):
        page.clock.run_for(500)
    assert mode(page) == "controls"
    # The browser never saw it leave, so coming back is only a move.
    page.evaluate("window.__over = true")
    page.mouse.move(260, 40, steps=6)
    page.clock.run_for(1500)
    assert mode(page) == "inspect"
    page.clock.run_for(12000)
    assert not page.evaluate("document.body.classList.contains('glow-resting')"), "the lights stay on under the pointer"


def test_a_running_chat_without_a_start_time_shows_one_word(page):
    ready(page)
    enter(page)
    page.clock.run_for(3000)
    row = page.evaluate("""() => { const t = window.__tokenTrackerTest, now = new Date(Date.now()).toISOString();
      const box = document.querySelector('#chat-list > .chat > .row');
      box.innerHTML = t.rowHTML({id: 'x', key: 'Claude:x', provider: 'Claude', title: 'No start', model: 'claude-opus-5-6', status: 'running',
        statusSource: 'transcript', executionStatus: 'running', executionSource: 'transcript', executionObservedAt: now, updatedAt: now,
        executionActivity: {kind: 'reading', observedAt: now}});
      const word = box.querySelector('.runway-state-word'), act = box.querySelector('.runway-refined-activity');
      return {word: word?.textContent, wide: word?.closest('.sr-only')?.getBoundingClientRect().width, act: act?.textContent.trim()}; }""")
    assert row["act"] and row["word"] == "Running", row
    assert row["wide"] is not None and row["wide"] <= 2, row


def test_a_question_closed_after_the_pointer_left_closes_the_widget_too(page):
    ready(page)
    enter(page)
    page.evaluate("""() => { const t = window.__tokenTrackerTest, pop = document.querySelector('#popover');
      const row = document.querySelector('#chat-list .chat'); pop.hidden = false;
      const anchor = document.createElement('button'); anchor.dataset.action = 'runway-question'; row.append(anchor);
      t.state.popover = anchor; }""")
    leave(page)
    assert mode(page) == "inspect", "an open question holds the widget"
    forget_last_look(page)
    page.evaluate("window.__tokenTrackerTest.closePopover()")
    page.clock.run_for(600)
    assert mode(page) == "controls"
    born(page, "b2", "b")
    assert mode(page) == "controls", "it was open a moment ago"


def test_a_list_opened_by_a_click_and_held_by_search_closes_after_the_search(page):
    ready(page)
    enter(page)
    page.evaluate("() => { const t = window.__tokenTrackerTest; t.notch.manual = true; t.state.searchOpen = true; }")
    leave(page)
    assert mode(page) == "inspect"
    page.evaluate("() => { const t = window.__tokenTrackerTest; t.state.searchOpen = false; t.setNotch(false); }")
    assert mode(page) == "controls"


def test_focus_left_behind_in_a_window_that_is_no_longer_in_use_does_not_hold_it_open(page):
    ready(page)
    enter(page)
    page.keyboard.press("Tab")
    page.evaluate("document.querySelector('#dashboard-open').focus()")
    leave(page)
    assert mode(page) == "inspect", "keyboard focus holds the widget"
    page.evaluate("() => { document.hasFocus = () => false; document.activeElement.dispatchEvent(new FocusEvent('focusout', {bubbles: true})); }")
    page.clock.run_for(600)
    assert mode(page) == "controls"


def test_opening_by_itself_under_a_resting_pointer_still_closes(page):
    ready(page)
    enter(page)
    leave(page)
    forget_last_look(page)
    # The window grows under a pointer that was already there: the browser reports an entry, not a move.
    born(page, "b2", "b")
    assert mode(page) == "inspect"
    page.evaluate("""() => { const w = document.querySelector('.widget');
      for (const type of ['pointerenter', 'pointermove'])
        w.dispatchEvent(new PointerEvent(type, {bubbles: type === 'pointermove', clientX: 300, clientY: 400, screenX: 300, screenY: 400})); }""")
    page.clock.run_for(4000)
    assert mode(page) == "controls"


def test_agent_changes_open_it_briefly_and_not_again_within_a_minute(page):
    ready(page)
    forget_last_look(page)
    born(page, "b2", "b")
    assert mode(page) == "inspect"
    page.clock.run_for(1900)
    assert mode(page) == "inspect"
    page.clock.run_for(300)
    assert mode(page) == "controls"
    born(page, "d2", "d")
    assert mode(page) == "controls", "a second change within a minute stays quiet"
    page.evaluate("window.__tokenTrackerTest.notch.revealedAt -= 60000")
    born(page, "d3", "d")
    assert mode(page) == "inspect"


def test_an_agent_change_just_after_leaving_does_not_reopen_it(page):
    ready(page)
    enter(page)
    leave(page)
    born(page, "b2", "b")
    assert mode(page) == "controls"


def test_a_question_opens_it_at_once_and_for_longer(page):
    ready(page)
    enter(page)
    leave(page)
    page.evaluate("""() => { const c = window.__trees.chats.find(c => c.id === 'c');
      Object.assign(c, {status: 'needs_input', executionStatus: 'needs_input', waiting: true, waitingSince: new Date().toISOString()});
      window.__renderTrees(); }""")
    assert mode(page) == "inspect"
    page.clock.run_for(2500)
    assert mode(page) == "inspect"
    page.clock.run_for(700)
    assert mode(page) == "controls"
