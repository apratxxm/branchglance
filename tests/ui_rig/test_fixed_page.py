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


def test_a_running_chat_can_start_waiting(fixed):
    # Its timer turns into a button, the first time a slot changes element while the row is being patched in place.
    fixed.evaluate("""async () => {
      const t = window.__tokenTrackerTest, data = await (await fetch('/api/stats')).json();
      const ask = data.providers[0].chats.find(chat => chat.id === 'question');
      const question = {...ask};
      Object.assign(ask, {status: 'running', executionStatus: 'running', pendingQuestion: null, pendingQuestionAt: null});
      t.render(data);
      Object.assign(ask, question);
      t.render(data);
      Object.assign(ask, {status: 'running', executionStatus: 'running', pendingQuestion: null, pendingQuestionAt: null});
      t.render(data);
    }""")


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
    assert not inside(fixed, "#dashboard-view button, #dashboard-view input, #dashboard-view .dash-hero")
    if tab == "settings":
        assert fixed.locator("#dashboard-settings").evaluate("el => el.scrollHeight <= el.clientHeight + 1"), "Settings fits without scrolling"
    shot(fixed, tab)


@pytest.mark.parametrize("height", [609, 548, 478])
@pytest.mark.parametrize("view", ["usage", "models", "work"])
def test_every_graph_is_whole_or_reachable(fixed, height, view):
    fixed.evaluate("()=>{window.pywebview.api.set_notch=async()=>{};window.tokenTrackerOpenDashboard('insights')}")
    fixed.wait_for_timeout(400)
    box(fixed, 806, height)
    fixed.evaluate("""() => {
      const s=TokenTrackerDashboard.state, kinds=['build','review','research','check','chore','lead','design'];
      s.insights.providers.forEach(p => ['a','b','c','d'].forEach((x,i) => p.models.push({name:p.name==='Codex'?`gpt-5.${i}-codex`:`claude-${x}-5-5`,tokens:1e6*(i+2),apiEquivalentCost:i+1})));
      const models=s.insights.providers.flatMap(p=>p.models.map(m=>[p.name,m.name,m.tokens]));
      s.ledger={rows:models.flatMap(([provider,modelId,t],i)=>kinds.map((kind,j)=>({provider,modelId,kind,totalTokens:Math.round(t/(1+(i+j)%5)),knownCostUsd:1,costComplete:true}))),coverage:{},service:{}};
      s.ledgerRange=s.range; s.renderKey=''; TokenTrackerDashboard.render();
    }""")
    fixed.locator(f'[data-dashboard-view="{view}"]').click()
    fixed.wait_for_timeout(500)
    result = fixed.evaluate("""view => {
      const stage=document.querySelector('.dash-stage').getBoundingClientRect(), pane=document.querySelector(`.dash-pane[data-pane="${view}"]`);
      const panel=document.querySelector('#dashboard-insights');
      const parts=[...pane.querySelectorAll('.dash-chart,.dash-date,.dash-slice-row,.dash-slice-detail.is-on > *')].map(el=>el.getBoundingClientRect());
      const bottom=Math.max(...parts.map(r=>r.bottom));
      panel.scrollTop=panel.scrollHeight;
      return {count:parts.length, below:bottom-stage.bottom, hidden:document.querySelector('.dash-stage').getBoundingClientRect().bottom-panel.getBoundingClientRect().bottom,
        chart:pane.querySelector('.dash-chart')?.getBoundingClientRect().height ?? null};
    }""", view)
    assert result["count"] > 1, result
    assert result["below"] <= 1 and result["hidden"] <= 1, result
    if view == "usage":
        assert result["chart"] >= 150, result
