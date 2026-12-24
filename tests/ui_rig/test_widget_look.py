"""Spacing, clock and card light of the widget, on the fixed page Windows shows."""
import pytest

ROWS = """([count, limits]) => {
  const t = window.__tokenTrackerTest, data = t.state.snapshot, ago = minutes => new Date(Date.now() - minutes * 60000).toISOString();
  const chats = [...Array(count)].map((_, i) => ({id: 'look' + i, key: 'Claude:look' + i, parentKey: null, title: 'Fictional task ' + i,
    model: 'claude-sonnet-5-6', status: 'running', statusSource: 'transcript', executionStatus: 'running', executionSource: 'transcript',
    executionObservedAt: ago(0), executionSince: ago(i + 1), activeRunStartedAt: ago(i + 1), updatedAt: ago(i / 10),
    executionActivity: {kind: 'thinking', observedAt: ago(0)}, workspace: 'C:/fictional/project', workspaceKind: 'project'}));
  data.generatedAt = ago(0);
  data.graph = {revision: (data.graph?.revision || 0) + 1, edges: Object.fromEntries(chats.map(c => [c.key, null]))};
  if (limits === 1) {
    data.providers = data.providers.filter(p => p.name === 'Claude');
    data.enabledProviders = ['Claude'];
    const policy = {...data.providerPolicies, providers: data.providerPolicies.providers.map(p => p.name === 'Claude' ? p : {...p, show: false, collect: false})};
    data.providerPolicies = t.state.providerPolicy = policy;
  }
  for (const provider of data.providers) provider.chats = provider.name === 'Claude' ? chats : [];
  t.render(data);
  t.notch.autoExpanded = false;
  window.tokenTrackerCloseInspection();
}"""

# Distances in page pixels. `sheet` is a card; `.chat` adds the gap under it.
PLACES = """() => {
  const box = element => element.getBoundingClientRect(), one = selector => box(document.querySelector(selector));
  const widget = one('.widget'), bar = one('.titlebar');
  const icons = [...document.querySelectorAll('.titlebar .icon-btn .ic, .titlebar .window-controls .ic')].map(box).filter(r => r.width);
  const cards = [...document.querySelectorAll('#chat-list > .chat > .row')].map(box);
  const clock = document.createRange(); clock.selectNodeContents(document.querySelector('#toolbar-clock'));
  const time = clock.getBoundingClientRect(), layout = one('.layout');
  return {
    above: Math.min(...icons.map(r => r.top)) - bar.top, below: bar.bottom - Math.max(...icons.map(r => r.bottom)),
    underBar: widget.bottom - bar.bottom, underContent: widget.bottom - Math.max(...[...document.querySelectorAll('.resets, .weekly-resets, .titlebar')].map(e => box(e).bottom)),
    icons: icons.map(r => Math.round(r.left - widget.left - widget.width / 2)),
    clockText: document.querySelector('#toolbar-clock').textContent, clockRoom: time.left - Math.max(...icons.map(r => r.right)), clockEnd: widget.right - time.right,
    top: cards.length ? cards[0].top - Math.max(...icons.map(r => r.bottom)) : null,
    between: cards.length > 1 ? cards[1].top - cards[0].bottom : null,
    bottom: cards.length ? layout.bottom - cards[cards.length - 1].bottom : null,
  };
}"""


def box(page, width, height):
    page.evaluate("([w, h]) => window.tokenTrackerPageBox(w, h, 0)", [width, height])
    page.wait_for_timeout(100)


def closed(page, count, limits):
    page.set_viewport_size({"width": 840, "height": 1000})
    page.wait_for_function("window.__tokenTrackerTest.state.snapshot")
    page.evaluate(ROWS, [count, limits])
    page.wait_for_function("document.body.dataset.notchMode === 'controls'")
    page.wait_for_timeout(500)
    box(page, 600, page.evaluate("window.__tokenTrackerTest.notchHeight('controls')"))


def opened(page):
    box(page, 600, 500)
    page.evaluate("window.tokenTrackerInspect()")
    page.wait_for_function("document.body.dataset.notchMode === 'inspect'")
    page.wait_for_timeout(500)
    box(page, 600, page.evaluate("window.__tokenTrackerTest.notchHeight('inspect')"))


@pytest.mark.parametrize("limits", (1, 2))
@pytest.mark.parametrize("count", (1, 3, 5, 8))
def test_the_open_list_has_the_same_gap_above_between_and_below(page, count, limits):
    closed(page, count, limits)
    opened(page)
    page.evaluate("() => { const list = document.querySelector('#chat-list'); list.scrollTop = 0; }")
    places = page.evaluate(PLACES)
    assert places["top"] == pytest.approx(8, abs=0.6)
    if count > 1:
        assert places["between"] == pytest.approx(8, abs=0.6)
    page.evaluate("() => { const list = document.querySelector('#chat-list'); list.scrollTop = list.scrollHeight; }")
    assert page.evaluate(PLACES)["bottom"] == pytest.approx(8, abs=0.6)


@pytest.mark.parametrize("limits", (1, 2))
def test_the_collapsed_widget_is_whole_and_its_icons_do_not_move_on_opening(page, limits):
    closed(page, 3, limits)
    small = page.evaluate(PLACES)
    assert small["above"] == pytest.approx(small["below"], abs=0.6)
    assert small["underContent"] >= 2, "nothing reaches past the bottom of the window"
    opened(page)
    assert page.evaluate(PLACES)["icons"] == small["icons"]


def test_the_clock_is_whole_in_every_state_and_clear_of_the_icons(page):
    closed(page, 3, 1)
    for _state in ("controls", "inspect"):
        assert page.evaluate(PLACES)["clockText"].endswith(("AM", "PM"))
        page.evaluate("document.querySelector('#toolbar-clock').textContent = '12:59 PM'")
        places = page.evaluate(PLACES)
        assert places["clockRoom"] >= 4 and places["clockEnd"] >= 8
        if _state == "controls":
            opened(page)


def lights(page):
    return page.evaluate("""() => document.getAnimations().filter(a => a.animationName === 'runway-orbit' && a.playState === 'running')
      .map(a => { const t = a.effect.getTiming(); return [t.duration, t.delay, t.direction]; })""")


def test_the_light_runs_only_while_the_list_is_open_visible_and_motion_is_allowed(page):
    page.emulate_media(reduced_motion="no-preference")
    closed(page, 5, 1)
    assert lights(page) == []
    opened(page)
    running = lights(page)
    # Two layers a card, a wash and an edge, in step with each other and with no other card.
    assert len(running) == 10 and len({tuple(light) for light in running}) == 5
    page.evaluate("""() => { Object.defineProperty(document, 'hidden', {configurable: true, get: () => true});
      document.dispatchEvent(new Event('visibilitychange')); }""")
    assert lights(page) == []
    page.evaluate("""() => { delete document.hidden; document.dispatchEvent(new Event('visibilitychange')); }""")
    assert len(lights(page)) == 10
    page.emulate_media(reduced_motion="reduce")
    assert lights(page) == []
    page.emulate_media(reduced_motion="no-preference")
    page.evaluate("window.tokenTrackerCloseInspection()")
    page.wait_for_function("document.body.dataset.notchMode === 'controls'")
    assert lights(page) == []


def test_the_light_rests_when_the_list_is_left_open_and_moves_on_from_there(page):
    page.emulate_media(reduced_motion="no-preference")
    page.mouse.move(839, 999)
    closed(page, 5, 1)
    opened(page)
    assert len(lights(page)) == 10
    page.wait_for_function("document.body.classList.contains('glow-resting')", timeout=15000)
    assert lights(page) == []
    held = "() => getComputedStyle(document.querySelector('#chat-list .runway-lamp.is-live > b')).transform"
    place = page.evaluate(held)
    assert place not in ("none", "")
    page.wait_for_timeout(300)
    assert page.evaluate(held) == place
    area = page.locator("#chat-list > .chat > .row").first.bounding_box()
    page.mouse.move(area["x"] + 40, area["y"] + 20)
    page.wait_for_timeout(100)
    assert len(lights(page)) == 10


def test_the_pointer_does_not_drive_the_light(page):
    page.emulate_media(reduced_motion="no-preference")
    closed(page, 3, 1)
    opened(page)
    state = """() => [...document.querySelectorAll('#chat-list .runway-lamp')].map(lamp =>
      [lamp.getAttribute('style'), lamp.querySelector('b').getAttribute('style'), lamp.className, lamp.closest('.row').className])"""
    before = page.evaluate(state)
    for card in page.locator("#chat-list > .chat > .row").all():
        area = card.bounding_box()
        for across in (0.1, 0.5, 0.9):
            page.mouse.move(area["x"] + area["width"] * across, area["y"] + area["height"] / 2)
            page.wait_for_timeout(60)
    assert page.evaluate(state) == before
    assert page.locator(".runway-hot, .runway-lit").count() == 0


def test_nothing_in_the_header_moves_when_the_list_opens(page):
    places = """() => Object.fromEntries([...document.querySelectorAll('.compact-toolbar :is(button,svg,.updated-marker,.compact-clock),.rr,.rr *')]
      .map((el, index) => [index, el.getBoundingClientRect()]).filter(([, box]) => box.width)
      .map(([index, box]) => [index, [box.x, box.y, box.width, box.height].map(value => Math.round(value * 10) / 10)]))"""
    closed(page, 5, 2)
    page.wait_for_timeout(400)
    before = page.evaluate(places)
    opened(page)
    page.wait_for_timeout(400)
    after = page.evaluate(places)
    assert len(before) > 10
    # The weekly limits sit under the list, so they go down with it. Nothing goes sideways or changes size.
    assert {key: after[key][::2] for key in before} == {key: box[::2] for key, box in before.items()}
    bar = page.locator(".compact-toolbar").bounding_box()
    above = [key for key, box in before.items() if box[1] < bar["y"] + bar["height"]]
    assert len(above) > 10
    assert {key: after[key] for key in above} == {key: before[key] for key in above}
