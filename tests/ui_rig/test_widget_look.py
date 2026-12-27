"""Spacing, clock and card light of the widget, on the fixed page Windows shows."""
import pytest

ROWS = """([count, limits, extra = {}]) => {
  const t = window.__tokenTrackerTest, data = t.state.snapshot, ago = minutes => new Date(Date.now() - minutes * 60000).toISOString();
  const chats = [...Array(count)].map((_, i) => ({id: 'look' + i, key: 'Claude:look' + i, parentKey: null, title: 'Fictional task ' + i,
    model: 'claude-sonnet-5-6', status: 'running', statusSource: 'transcript', executionStatus: 'running', executionSource: 'transcript',
    executionObservedAt: ago(0), executionSince: ago(i + 1), activeRunStartedAt: ago(i + 1), updatedAt: ago(i / 10),
    executionActivity: {kind: 'thinking', observedAt: ago(0)}, workspace: 'C:/fictional/project', workspaceKind: 'project',
    ...(extra.context ? {contextTokens: 52000, contextWindow: 200000, contextObservedAt: ago(0), contextModel: 'claude-sonnet-5-6'} : {}),
    ...(extra.branch ? {branch: extra.branch} : {})}));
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


def closed(page, count, limits, extra=None):
    page.set_viewport_size({"width": 840, "height": 1000})
    page.wait_for_function("window.__tokenTrackerTest.state.snapshot")
    page.evaluate(ROWS, [count, limits, extra or {}])
    page.wait_for_function("document.body.dataset.notchMode === 'controls'")
    page.wait_for_timeout(500)
    box(page, 540, page.evaluate("window.__tokenTrackerTest.notchHeight('controls')"))


def opened(page):
    box(page, 540, 500)
    page.evaluate("window.tokenTrackerInspect()")
    page.wait_for_function("document.body.dataset.notchMode === 'inspect'")
    page.wait_for_timeout(500)
    box(page, 540, page.evaluate("window.__tokenTrackerTest.notchHeight('inspect')"))


@pytest.mark.parametrize("limits", (1, 2))
@pytest.mark.parametrize("count", (1, 3, 5, 8))
def test_the_open_list_has_the_same_gap_above_between_and_below(page, count, limits):
    closed(page, count, limits)
    opened(page)
    page.evaluate("() => { const list = document.querySelector('#chat-list'); list.scrollTop = 0; }")
    places = page.evaluate(PLACES)
    # From the icons: 4px of toolbar under them, then the same 4px gap as between chats.
    assert places["top"] == pytest.approx(8, abs=0.6)
    if count > 1:
        assert places["between"] == pytest.approx(4, abs=0.6)
    page.evaluate("() => { const list = document.querySelector('#chat-list'); list.scrollTop = list.scrollHeight; }")
    assert page.evaluate(PLACES)["bottom"] == pytest.approx(4, abs=0.6)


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
    """The lights that really move: their own clock advances while we watch."""
    return page.evaluate("""async () => {
      const seen = document.getAnimations().filter(a => a.animationName === 'runway-orbit').map(a => [a, a.currentTime]);
      await new Promise(done => setTimeout(done, 350));
      return seen.filter(([a, was]) => a.currentTime > was)
        .map(([a]) => { const t = a.effect.getTiming(); return [t.duration, t.delay, t.direction]; }); }""")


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


def test_everything_that_moves_moves_together_ten_times_a_second(page):
    page.emulate_media(reduced_motion="no-preference")
    closed(page, 5, 1)
    opened(page)
    area = page.locator("#chat-list > .chat > .row").first.bounding_box()
    page.mouse.move(area["x"] + 40, area["y"] + 20)
    seen = page.evaluate("""async () => {
      const all = document.getAnimations().filter(a => ['runway-orbit', 'compact-edge-drift'].includes(a.animationName));
      const first = all.map(a => a.currentTime), start = performance.now(); let frames = 0, moves = 0, apart = 0, last = first[0];
      while (performance.now() - start < 2000) {
        await new Promise(requestAnimationFrame); frames++;
        if (all[0].currentTime !== last) { last = all[0].currentTime; moves++; }
        if (new Set(all.map((a, i) => Math.round(a.currentTime - first[i]))).size > 1) apart++;
      }
      return {names: [...new Set(all.map(a => a.animationName))].sort(), states: [...new Set(all.map(a => a.playState))],
              frames, moves, apart, gone: last - first[0]}; }""")
    assert seen["names"] == ["compact-edge-drift", "runway-orbit"] and seen["states"] == ["paused"]
    assert 5 <= seen["moves"] <= 21 and seen["apart"] == 0, seen
    assert 1600 <= seen["gone"] <= 2300, seen  # the pace is the same as before, only the steps are bigger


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


CONTEXT_AND_TIME = """() => {
  const time = document.querySelector('#chat-list .runway-refined-elapsed'), context = document.querySelector('#chat-list .runway-context-used');
  const counts = {elapsed: document.querySelectorAll('#chat-list .runway-refined-elapsed').length, used: document.querySelectorAll('#chat-list .runway-context-used').length};
  if (!time || !context) return {missing: counts};
  const t = time.getBoundingClientRect(), c = context.getBoundingClientRect();
  return {timeCentre: t.left + t.width / 2, contextCentre: c.left + c.width / 2, timeBottom: t.bottom, contextTop: c.top};
}"""

BRANCH_FIT = """() => {
  const leaf = document.querySelector('#chat-list .runway-path-leaf'), card = document.querySelector('#chat-list > .chat > .row');
  const r = leaf.getBoundingClientRect(), c = card.getBoundingClientRect();
  return {
    text: leaf.textContent, overflow: leaf.scrollHeight - leaf.clientHeight,
    inside: r.left >= c.left - 0.6 && r.right <= c.right + 0.6 && r.top >= c.top - 0.6 && r.bottom <= c.bottom + 0.6,
  };
}"""

LIMIT_ROW_METER = """() => {
  const offset = id => { const meter = document.querySelector(id + ' .meter'), row = meter.closest('.rr'); return meter.getBoundingClientRect().top - row.getBoundingClientRect().top; };
  return {fiveHour: offset('#resets'), weekly: offset('.weekly-resets')};
}"""


def test_the_time_and_the_context_share_a_centre_with_the_context_below(page):
    closed(page, 1, 1, {"context": True})
    opened(page)
    places = page.evaluate(CONTEXT_AND_TIME)
    assert "missing" not in places, places
    assert places["timeCentre"] == pytest.approx(places["contextCentre"], abs=0.6)
    assert places["contextTop"] >= places["timeBottom"] - 0.6


def test_a_forty_character_branch_shows_whole_inside_its_card(page):
    branch = "feature/agent_rows.branch-names-wrapping"
    assert len(branch) == 40
    closed(page, 1, 1, {"branch": branch})
    opened(page)
    places = page.evaluate(BRANCH_FIT)
    assert places["text"] == branch
    assert places["overflow"] <= 1
    assert places["inside"]


def test_the_expected_use_tick_sits_at_the_share_of_the_window_gone(page):
    closed(page, 3, 2)
    opened(page)
    ticks = page.evaluate("""() => [...document.querySelectorAll('.rr .meter.has-expected')].map(m => {
      const tick = getComputedStyle(m, '::after'), wide = m.clientWidth;
      return {at: 100 * (parseFloat(tick.left) + 1) / wide, gone: parseFloat(m.style.getPropertyValue('--gone')), step: 100 / wide};
    })""")
    assert ticks
    for tick in ticks:
        assert tick["at"] == pytest.approx(tick["gone"], abs=2 * tick["step"])


def test_the_meter_sits_as_high_in_the_weekly_row_as_in_the_five_hour_row(page):
    closed(page, 3, 2)
    opened(page)
    places = page.evaluate(LIMIT_ROW_METER)
    assert places["weekly"] == pytest.approx(places["fiveHour"], abs=0.6)
