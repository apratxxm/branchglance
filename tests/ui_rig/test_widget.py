import os
import re
from urllib.parse import parse_qs, urlsplit

import pytest
if os.environ.get("TOKEN_TRACKER_UI_RIG") == "1":
    from playwright.sync_api import expect

import ui_selectors as ui

pytestmark = pytest.mark.ui_rig


def open_insights(page):
    page.locator(ui.OPEN).click()
    expect(page.locator(ui.DASHBOARD)).to_be_visible()
    expect(page.locator(ui.HERO)).to_be_visible()
    # The first paint is a loading skeleton that also carries the hero class: wait for the loaded panel.
    expect(page.locator("#dashboard-insights .dash-hero-loading")).to_have_count(0)
    page.wait_for_function("() => document.querySelector('#dashboard-refresh')?.getAttribute('aria-busy') !== 'true'")


def open_settings(page):
    open_insights(page)
    page.locator(ui.SETTINGS_TAB).click()
    expect(page.locator(ui.SETTINGS)).to_be_visible()
    expect(page.locator(ui.SETTINGS).locator(ui.CLOCK).first).to_be_visible()
    # Controls are added when the settings load finishes; count them only after it settles.
    page.wait_for_function("() => { const s = window.TokenTrackerDashboard?.state; return !!s && s.settingsLoaded && !s.settingsBusy; }")


def exercise_provider_switches(page):
    # A hidden provider is offered back as a Show button (title and "hidden" figure). The last shown provider is aria-disabled and cannot be hidden.
    shown = page.locator(f'{ui.PROVIDERS}[aria-pressed="true"]')
    expect(shown).to_have_count(2)
    first = shown.first.get_attribute("data-dashboard-provider")
    last = shown.last.get_attribute("data-dashboard-provider")
    shown.first.click()
    hidden = page.locator(f'{ui.PROVIDERS}[data-dashboard-provider="{first}"]')
    expect(hidden).to_have_attribute("aria-pressed", "false")
    expect(hidden).to_have_attribute("title", f"Show {first}")
    expect(hidden).to_contain_text("hidden")
    lone = page.locator(f'{ui.PROVIDERS}[data-dashboard-provider="{last}"]')
    expect(lone).to_have_attribute("aria-pressed", "true")
    expect(lone).to_have_attribute("aria-disabled", "true")
    # aria-disabled is not Playwright-enabled, so force the click: the product must ignore it.
    lone.click(force=True)
    expect(page.locator(f'{ui.PROVIDERS}[aria-pressed="true"]')).to_have_count(1)
    hidden.click()
    expect(page.locator(f'{ui.PROVIDERS}[aria-pressed="true"]')).to_have_count(2)
    lone.click()
    expect(lone).to_have_attribute("aria-pressed", "false")
    expect(lone).to_have_attribute("title", f"Show {last}")
    lone.click()
    expect(page.locator(f'{ui.PROVIDERS}[aria-pressed="true"]')).to_have_count(2)


def test_tree_smoke(page):
    expect(page.locator(ui.OPEN)).to_be_visible()
    open_insights(page)


def test_ranges_metrics_and_providers(page):
    open_insights(page)
    for value in ("24h", "7d", "30d"):
        button = page.locator(f'{ui.RANGE}[data-dashboard-range="{value}"]')
        with page.expect_response(lambda response: urlsplit(response.url).path == "/api/insights" and parse_qs(urlsplit(response.url).query).get("range") == [value]):
            button.click()
        expect(button).to_have_attribute("aria-pressed", "true")
        expect(page.locator(ui.HERO)).to_contain_text({"24h": "24", "7d": "7", "30d": "30"}[value])
    for value in ("tokens", "cost"):
        page.locator(f'{ui.METRIC}[data-dashboard-metric="{value}"]').click()
        expect(page.locator(f'{ui.METRIC}[data-dashboard-metric="{value}"]')).to_have_attribute("aria-pressed", "true")
        if value == "tokens":
            expect(page.locator(ui.HERO)).to_contain_text("Tokens over")
        else:
            expect(page.locator(f"{ui.HERO} .dash-hero-number")).to_contain_text("$")
            expect(page.locator(ui.HERO)).to_contain_text("estimated")
    exercise_provider_switches(page)


@pytest.mark.parametrize("height", [608, 478])
@pytest.mark.parametrize("range_name", ["24h", "7d", "30d"])
@pytest.mark.parametrize("metric", ["tokens", "cost"])
def test_insights_freshness_stamp_stays_below_chart(page, height, range_name, metric):
    def fresh_insights(route):
        data = route.fetch().json()
        from datetime import datetime, timezone
        data["generatedAt"] = datetime.now(timezone.utc).isoformat()
        route.fulfill(json=data)

    page.route("**/api/insights?*", fresh_insights)
    page.set_viewport_size({"width": 720, "height": height})
    open_insights(page)
    providers = page.locator(ui.PROVIDERS)
    expect(providers).to_have_count(2)
    for index in range(2):
        expect(providers.nth(index)).to_have_attribute("aria-pressed", "true")
    page.locator(f'{ui.RANGE}[data-dashboard-range="{range_name}"]').click()
    page.locator(f'{ui.METRIC}[data-dashboard-metric="{metric}"]').click()
    # The stamp is attached to the panel and clipped to 1px by dashboard.css, so it is checked as attached rather than visible.
    stamp = page.locator("#dashboard-insights > .dash-status-line.is-freshness")
    expect(stamp).to_be_attached()
    layout = page.evaluate("""() => {
      const stamp=document.querySelector('#dashboard-insights > .dash-status-line.is-freshness');
      const rect=el=>{const r=el.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom};};
      const overlaps=(a,b)=>a.left<b.right-.5&&a.right>b.left+.5&&a.top<b.bottom-.5&&a.bottom>b.top+.5;
      const box=rect(stamp), plot=rect(document.querySelector('#dashboard-insights .dash-plot'));
      const labels=[...document.querySelectorAll('#dashboard-insights .dash-axis-value,#dashboard-insights .dash-date')].map(rect);
      return {plot:overlaps(box,plot),labels:labels.map(label=>overlaps(box,label)),text:stamp.textContent};
    }""")
    assert not layout["plot"], layout
    assert not any(layout["labels"]), layout
    assert "Updated" in layout["text"], layout


@pytest.mark.parametrize("height", [608, 478])
def test_insights_text_fits_all_filters_ranges_and_metrics(page, height):
    def priced_insights(route):
        data = route.fetch().json()
        for provider in data.get("providers", []):
            total = provider.get("totals", {}).get("tokens", 0)
            provider["totals"]["apiEquivalentCost"] = round(total / 1_000_000 * 0.02, 2)
            for point in provider.get("series", []):
                point["apiEquivalentCost"] = round(point.get("tokens", 0) / 1_000_000 * 0.02, 2)
        route.fulfill(json=data)

    page.route("**/api/insights?*", priced_insights)
    page.set_viewport_size({"width": 720, "height": height})
    open_insights(page)

    for filter_name in ("all", "Codex", "Claude"):
        for switch in page.locator(ui.PROVIDERS).all():
            if switch.get_attribute("aria-pressed") == "false":
                switch.click()
        if filter_name != "all":
            other = "Claude" if filter_name == "Codex" else "Codex"
            page.locator(f'{ui.PROVIDERS}[data-dashboard-provider="{other}"]').click()
        for range_name in ("24h", "7d", "30d"):
            range_button = page.locator(f'{ui.RANGE}[data-dashboard-range="{range_name}"]')
            range_button.click()
            expect(range_button).to_have_attribute("aria-pressed", "true")
            for metric in ("tokens", "cost"):
                metric_button = page.locator(f'{ui.METRIC}[data-dashboard-metric="{metric}"]')
                metric_button.click()
                expect(metric_button).to_have_attribute("aria-pressed", "true")
                layout = page.evaluate("""() => {
                  const panel = document.querySelector('#dashboard-insights');
                  const bounds = panel.getBoundingClientRect();
                  const walker = document.createTreeWalker(panel, NodeFilter.SHOW_TEXT);
                  const boxes = [];
                  for (let node; (node = walker.nextNode());) {
                    if (!node.textContent.trim() || node.parentElement.closest('.sr-only, [inert]')) continue;
                    const style = getComputedStyle(node.parentElement);
                    if (style.display === 'none' || style.visibility === 'hidden') continue;
                    const range = document.createRange();
                    range.selectNodeContents(node);
                    for (const rect of range.getClientRects()) {
                      if (!rect.width || !rect.height) continue;
                      boxes.push({text: node.textContent.trim(), right: rect.right});
                    }
                  }
                  return {right: bounds.right, overflow: boxes.filter(box => box.right > bounds.right + .5)};
                }""")
                assert not layout["overflow"], (height, filter_name, range_name, metric, layout)


@pytest.mark.parametrize("height", [608, 478])
def test_by_work_folded_name_fits_at_compact_width(page, height):
    # Models over six fold into the top five plus a "N more" row; that folded name must fit the compact width.
    def many_models(route):
        data = route.fetch().json()
        data["providers"][0]["models"] = [
            {"name": f"model-{i}", "tokens": 1000 - i, "apiEquivalentCost": 1} for i in range(10)
        ]
        route.fulfill(json=data)

    page.route("**/api/insights?*", many_models)
    page.set_viewport_size({"width": 720, "height": height})
    open_insights(page)
    page.locator(f'{ui.METRIC}[data-dashboard-metric="tokens"]').click()
    page.locator('[data-dashboard-view="models"]').click()
    folded = page.locator(f'{ui.INSIGHTS} .dash-slice-row[data-name$=" more"]')
    expect(folded).to_have_count(1)
    expect(folded).to_be_visible()
    metrics = folded.evaluate("el => { const label = el.firstElementChild; return {text: label.textContent.trim(), scrollWidth: label.scrollWidth, clientWidth: label.clientWidth}; }")
    assert re.fullmatch(r"\d+ more", metrics["text"]), metrics
    assert metrics["scrollWidth"] <= metrics["clientWidth"], metrics
    names = page.locator(f"{ui.INSIGHTS} .dash-pane:not([inert]) .dash-slice-row > span:first-child").evaluate_all(
        "els => els.map(el => ({name: el.textContent.trim(), scrollWidth: el.scrollWidth, clientWidth: el.clientWidth}))")
    assert names and all(row["scrollWidth"] <= row["clientWidth"] for row in names), names


def test_provider_legend_values_share_one_line_box_at_compact_and_default_sizes(page):
    open_insights(page)

    def assert_provider_rows_share_line():
        rows = page.locator(f"{ui.INSIGHTS} .dash-provider")
        # A metric or range click re-renders the hero; measure only after that render settles, or the nodes can be detached.
        page.wait_for_function("() => document.querySelector('#dashboard-refresh')?.getAttribute('aria-busy') !== 'true'")
        expect(rows.first).to_be_visible()
        expect(rows).to_have_count(2)
        boxes = rows.evaluate_all("""els => els.map(el => {
          const name = el.querySelector('.dash-provider-name');
          const range = document.createRange();
          range.selectNodeContents(name);
          const figure = el.children[1], n = name.getBoundingClientRect();
          const f = figure ? figure.getBoundingClientRect() : null;
          return {name: name.textContent.trim(), lineBoxes: range.getClientRects().length, nameY: n.y, figureY: f ? f.y : null};
        })""")
        assert len(boxes) == 2, f"expected provider name rows, got {boxes!r}"
        for row in boxes:
            assert row["lineBoxes"] == 1, f"provider name wrapped to multiple line boxes: {row!r}"
            if row["figureY"] is not None:
                assert abs(row["nameY"] - row["figureY"]) <= 2, f"provider name and figure must share one row: {row!r}"

    for height in (608, 478):
        page.set_viewport_size({"width": 720, "height": height})
        for value in ("24h", "7d", "30d"):
            button = page.locator(f'{ui.RANGE}[data-dashboard-range="{value}"]')
            # Ranges load once and are cached, so the second viewport pass makes no request; wait on the pressed state.
            button.click()
            expect(button).to_have_attribute("aria-pressed", "true")
            page.locator(f'{ui.METRIC}[data-dashboard-metric="cost"]').click()
            expect(page.locator(f'{ui.METRIC}[data-dashboard-metric="cost"]')).to_have_attribute("aria-pressed", "true")
            assert_provider_rows_share_line()
        page.locator(f'{ui.METRIC}[data-dashboard-metric="tokens"]').click()
        page.locator(f'{ui.RANGE}[data-dashboard-range="24h"]').click()
        expect(page.locator(f'{ui.RANGE}[data-dashboard-range="24h"]')).to_have_attribute("aria-pressed", "true")
        assert_provider_rows_share_line()


def test_insights_buttons_click(page):
    open_insights(page)
    # Iterate current control identities, because clicking redraws the panel. Inert (off-view) panes are skipped.
    buttons = page.locator(f"{ui.INSIGHTS} button:visible")
    identities = buttons.evaluate_all("""els => els.filter(e => !e.closest('[inert]')).map(e => ({
      provider: e.getAttribute('data-dashboard-provider'),
      range: e.getAttribute('data-dashboard-range'),
      metric: e.getAttribute('data-dashboard-metric'),
      view: e.getAttribute('data-dashboard-view'),
      step: e.getAttribute('data-dashboard-step'),
      action: e.getAttribute('data-dashboard-action'),
      label: e.getAttribute('aria-label') || e.textContent.trim()}))""")
    assert identities
    provider_chips = []
    for item in identities:
        if item["provider"] is not None:
            provider_chips.append(item["provider"])
            continue
        if item["action"] == "set-plan":
            # Navigates to Settings; its routing is covered by the Node dashboard tests.
            continue
        if item["step"] is not None:
            page.locator(f'[data-dashboard-step="{item["step"]}"]').click()
            continue
        if item["view"] is not None:
            button = page.locator(f'[data-dashboard-view="{item["view"]}"]')
            button.click()
            expect(button).to_have_attribute("aria-pressed", "true")
            continue
        attr, value = next(((name, val) for name, val in (("range", item["range"]), ("metric", item["metric"])) if val is not None), (None, None))
        assert attr is not None, f"Unexpected visible Insights button without a known control identity: {item['label']!r}"
        button = page.locator(f'[data-dashboard-{attr}="{value}"]')
        if button.get_attribute("aria-disabled") == "true":
            expect(button).to_have_attribute("aria-disabled", "true")
            assert button.get_attribute("title"), f"disabled {item['label']!r} control explains why it is unavailable"
            assert button.get_attribute("disabled") is None, "aria-disabled preserves keyboard focus so its reason can be discovered"
            button.focus()
            assert button.evaluate("el => document.activeElement === el"), "aria-disabled button remains keyboard focusable"
            for key in ("Enter", "Space"):
                button.press(key)
                expect(button).to_have_attribute("aria-pressed", "false")
            continue
        button.click()
    assert len(provider_chips) == 2
    exercise_provider_switches(page)


def test_settings_clock(page):
    open_settings(page)
    clocks = page.locator(ui.CLOCK)
    expect(clocks).to_have_count(2)
    expect(page.locator(f'{ui.CLOCK}[aria-pressed="true"]')).to_have_count(1)
    idle = page.locator(f'{ui.CLOCK}[aria-pressed="false"]')
    value = idle.get_attribute("data-dashboard-clock")
    idle.click()
    expect(page.locator(f'{ui.CLOCK}[data-dashboard-clock="{value}"]')).to_have_attribute("aria-pressed", "true")
    expect(page.locator(f'{ui.CLOCK}[aria-pressed="true"]')).to_have_count(1)


def test_settings_rerender_keeps_reset_form_loaded(page, settings_window):
    open_settings(page)
    expect(page.locator(ui.RESET_GROUP)).to_be_visible()
    summary = page.locator(ui.RESET_GROUP).inner_text()
    assert "Resets, Claude and history" in summary, summary
    page.locator(f'{ui.CLOCK}[aria-pressed="false"]').click()
    expect(page.locator(f'{ui.CLOCK}[aria-pressed="true"]')).to_have_count(1)
    # Settings re-renders keep the read-only reset summary intact (the editable form lives in the native window).
    expect(page.locator(ui.RESET_GROUP)).to_have_count(1)
    assert page.locator(ui.RESET_GROUP).inner_text() == summary
    page.evaluate("""() => {
      const action = document.createElement('button');
      action.dataset.action = 'reset-settings';
      document.body.append(action);
      action.click();
      action.remove();
    }""")
    assert page.evaluate("() => window.__rigCalls.some(call => call[0] === 'open-settings')")

    settings = settings_window()
    expect(settings.locator(ui.SETTINGS_MODE + ":checked")).to_have_count(1)


def test_settings_reachable(page):
    open_settings(page)
    content = page.locator(ui.SETTINGS_SCROLLER)
    # The widget retains a read-only reset summary; the editable Settings form is a native window.
    expect(page.locator(ui.RESET_GROUP)).to_be_visible()
    expect(page.locator(ui.ACTION.format("reset-settings-manage"))).to_be_visible()
    content.evaluate("el => new Promise(resolve => { let last = -1, stable = 0; const tick = () => { const h = el.scrollHeight; stable = h === last ? stable + 1 : 0; last = h; if (stable >= 3) resolve(); else requestAnimationFrame(tick); }; tick(); })")
    assert content.evaluate("el => ['auto', 'scroll'].includes(getComputedStyle(el).overflowY)")
    content.evaluate("el => el.scrollTop = el.scrollHeight")
    last = page.locator(ui.ACTION.format("debug-preview"))
    assert last.evaluate("el => { const r=el.getBoundingClientRect(), p=document.querySelector('#dashboard-content').getBoundingClientRect(); return r.bottom <= p.bottom && r.top >= p.top; }")


def test_settings_page_reachable(settings_window):
    settings = settings_window()
    expect(settings.locator(ui.SETTINGS_SAVED_STATE)).to_be_hidden()  # shown only while a continuation is scheduled
    footer = settings.locator(ui.SETTINGS_FOOTER)
    page_size = settings.evaluate("() => ({scroll: document.documentElement.scrollHeight, client: innerHeight})")
    if page_size["scroll"] > page_size["client"]:
        settings.evaluate("() => document.querySelector('.settings > footer').scrollIntoView({block: 'nearest'})")
    assert footer.evaluate("el => { const r=el.getBoundingClientRect(); return r.bottom <= innerHeight && r.top >= 0; }")


def test_tall_by_work_chart_scrolls_at_full_and_compact_heights(page):
    open_insights(page)
    # Let the insights loads that opening started finish first; their render would replace the injected fixture.
    page.wait_for_load_state("networkidle")
    page.wait_for_function("() => document.querySelector('#dashboard-refresh')?.getAttribute('aria-busy') !== 'true'")
    page.evaluate("""() => {
      const panel = document.querySelector('#dashboard-insights');
      // Height stand-in for the by-work table: tall enough that the compact panel must scroll.
      panel.innerHTML = `<section class="dash-hero"><div class="dash-hero-line"><h2 class="sr-only">Tokens over 30 days</h2><strong class="dash-hero-number">12.4M</strong></div></section>
        <dl class="dash-summary"><div><dt>sessions</dt><dd>12</dd></div><div><dt>active</dt><dd>34h</dd></div></dl>
        <section class="dash-views" data-view="usage" style="--view:0"><div class="dash-stage"><div class="dash-track"><div class="dash-pane" data-pane="usage"><div class="dash-plot"><div class="dash-axis"><span class="dash-axis-value">2M</span></div><svg class="dash-chart" viewBox="0 0 668 100" aria-label="Daily token chart"></svg></div><div class="dash-dates"><span class="dash-date is-first">Oct 17</span><span class="dash-date is-last">Nov 15</span></div></div></div></div></section>
        <div class="dash-work-filler" style="height:260px"></div>
        <p class="dash-status-line">Updated 1m ago</p>`;
    }""")
    for height in (608, 478):
        layout = page.evaluate("""height => {
          const view = document.querySelector('#dashboard-view');
          const panel = document.querySelector('#dashboard-insights');
          view.style.setProperty('--dashboard-height', `${height}px`);
          view.dataset.openCompact = String(height === 478);
          view.dataset.size = height === 478 ? 'compact' : 'full';
          const chart = panel.querySelector('.dash-plot'), views = panel.querySelector('.dash-views'), dates = panel.querySelector('.dash-dates');
          const c = chart.getBoundingClientRect(), v = views.getBoundingClientRect(), d = dates.getBoundingClientRect();
          const last=panel.lastElementChild, p=panel.getBoundingClientRect(), lastBox=last.getBoundingClientRect();
          return {chartHeight:c.height, datesInside:d.top >= v.top && d.bottom <= v.bottom,
            scrollHeight:panel.scrollHeight, clientHeight:panel.clientHeight,
            lastChildBottom:lastBox.bottom-p.top+panel.scrollTop,
            overflow:getComputedStyle(panel).overflowY,
            headerOutside:!panel.contains(document.querySelector('.dashboard-header'))};
        }""", height)
        assert layout["chartHeight"] >= 140, (height, layout)
        assert layout["datesInside"], (height, layout)
        assert layout["overflow"] == "auto", (height, layout)
        assert layout["lastChildBottom"] <= layout["scrollHeight"] + 0.5, (height, layout)
        assert layout["headerOutside"], (height, layout)
        # What does not fit is reached by scrolling, never clipped.
        assert layout["scrollHeight"] >= layout["lastChildBottom"] - 0.5, (height, layout)


def test_compact_quota_cells_do_not_overlap_at_328px(page):
    page.set_viewport_size({"width": 328, "height": 110})
    page.wait_for_function("window.__tokenTrackerTest && document.querySelector('#resets')")
    page.evaluate("""() => {
      const now = Date.now(), age = new Date(now - 12 * 60000).toISOString();
      window.__tokenTrackerTest.renderResets([
        {name:'Codex',connected:true,limitsUpdatedAt:age,fiveHour:{percent:42,resetAt:now/1000+3600},weekly:{percent:35,resetAt:now/1000+4*86400}},
        {name:'Claude',connected:true,limitsUpdatedAt:age,fiveHour:{percent:100,resetAt:now/1000+6*86400+23*3600},weekly:{percent:100,resetAt:now/1000+6*86400+23*3600}}
      ]);
    }""")
    assert page.locator(".widget").evaluate("el => el.offsetWidth") == 328
    left = page.locator("#r1-weekly-left")
    expect(left).to_contain_text("100%")
    expect(left).to_contain_text("12m ago")
    weekly_countdown = page.locator("#r1-weekly-cd")
    expect(weekly_countdown).to_have_text("")
    expect(left).to_have_attribute("title", re.compile(r"resets in 6d 23h", re.I))
    assert re.search(r"resets in 6d 23h", left.locator(".sr-only").inner_text(), re.I)
    layout = page.evaluate("""() => {
      const row=document.querySelector('#r1-weekly-row'), left=document.querySelector('#r1-weekly-left'), age=left.querySelector('i');
      const reset=document.querySelector('#r1-weekly-row .rr-moment'), l=left.getBoundingClientRect(), r=reset.getBoundingClientRect();
      const a=getComputedStyle(age), c=getComputedStyle(document.querySelector('#r1-weekly-cd'));
      return {gap:r.left-l.right, resetRight:r.right<=row.getBoundingClientRect().right+0.5,
        ageOverflow:age.scrollWidth>age.clientWidth, ageOverflowStyle:a.overflow, ageEllipsis:a.textOverflow,
        resetAlign:c.textAlign};
    }""")
    assert abs(layout["gap"] - 8) < 0.5, layout
    assert layout["resetRight"], layout
    # Decided (W-603): the stale cell shows its complete age; the countdown moved to title/aria.
    assert not layout["ageOverflow"], layout
    assert layout["ageOverflowStyle"] == "hidden", layout
    assert layout["ageEllipsis"] == "ellipsis", layout
    assert layout["resetAlign"] == "right", layout


@pytest.mark.parametrize("width", [328, 720])
@pytest.mark.parametrize("mode", ["controls", "inspect"])
def test_widget_quota_rows_and_elapsed_values_do_not_overlap(page, width, mode):
    page.set_viewport_size({"width": width, "height": 478})
    page.wait_for_function("window.__tokenTrackerTest && document.querySelector('#resets')")
    page.evaluate("""({mode}) => {
      document.body.classList.add('runway-compact');
      document.body.dataset.notchMode = mode;
      const now=Date.now();
      window.__tokenTrackerTest.renderResets([
        {name:'Codex',connected:true,limitsUpdatedAt:new Date(now).toISOString(),fiveHour:{percent:42,resetAt:now/1000+3600},weekly:{percent:35,resetAt:now/1000+4*86400}},
        {name:'Claude',connected:true,limitsUpdatedAt:new Date(now).toISOString(),fiveHour:{percent:67,resetAt:now/1000+7200},weekly:{percent:58,resetAt:now/1000+5*86400}}
      ]);
      const list=document.querySelector('#chat-list');
      const job='<div class="runway-refined-row"><span class="runway-refined-title"><span class="r-title"><span class="runway-agent-label">A job</span></span></span><span class="runway-refined-timing"><span class="runway-refined-elapsed">12m 37s</span></span><span class="runway-refined-status">Running</span><span class="runway-refined-activity"></span><span class="runway-refined-path"></span></div>';
      list.innerHTML='<div class="chat"><div class="row">'+job+'</div></div><div class="ag runway-agent"><div class="runway-agent-glance">'+job+'</div></div>';
    }""", {"mode": mode})
    for state in ("readings", "missing"):
        if state == "missing":
            page.evaluate("""() => window.__tokenTrackerTest.renderResets([
              {name:'Claude',connected:true}
            ])""")
        layout = page.evaluate("""() => {
          const intersects=(a,b)=>a.left<b.right-.5&&a.right>b.left+.5&&a.top<b.bottom-.5&&a.bottom>b.top+.5;
          const textRect=node=>{
            const range=document.createRange();range.selectNodeContents(node);
            const viewport={left:0,top:0,right:document.documentElement.clientWidth,bottom:document.documentElement.clientHeight};
            return [...range.getClientRects()].map(r=>{
              let box={left:Math.max(r.left,viewport.left),top:Math.max(r.top,viewport.top),right:Math.min(r.right,viewport.right),bottom:Math.min(r.bottom,viewport.bottom)};
              for(let el=node.parentElement;el;el=el.parentElement){
                const s=getComputedStyle(el),clipsX=s.overflowX!=='visible',clipsY=s.overflowY!=='visible';
                if(clipsX||clipsY){const clip=el.getBoundingClientRect();box={left:clipsX?Math.max(box.left,clip.left):box.left,top:clipsY?Math.max(box.top,clip.top):box.top,right:clipsX?Math.min(box.right,clip.right):box.right,bottom:clipsY?Math.min(box.bottom,clip.bottom):box.bottom};break;}
              }
              return box;
            }).filter(r=>r.right>r.left&&r.bottom>r.top);
          };
          const rendered=node=>{
            for(let el=node.parentElement;el;el=el.parentElement){
              const style=getComputedStyle(el);
              if(el.hidden||el.classList.contains('sr-only')||el.getAttribute('aria-hidden')==='true'||style.display==='none'||style.visibility!=='visible'||Number(style.opacity)<=0)return false;
            }
            return textRect(node).length>0;
          };
          const boxes=[], percentages=[], elapsed=[], hiddenText=[];
          const styleEvidence=node=>{const chain=[];for(let el=node.parentElement;el;el=el.parentElement){const s=getComputedStyle(el),r=el.getBoundingClientRect();chain.push({tag:el.tagName,className:String(el.className||''),display:s.display,visibility:s.visibility,opacity:s.opacity,hidden:el.hidden,ariaHidden:el.getAttribute('aria-hidden'),width:r.width,height:r.height});}return chain;};
          for(const row of document.querySelectorAll('.rr')) {
            const walker=document.createTreeWalker(row,NodeFilter.SHOW_TEXT);
            for(let node;(node=walker.nextNode());) if(node.textContent.trim()) {
              const rects=textRect(node);
              if(rendered(node)) for(const rect of rects) boxes.push({row,node,text:node.textContent.trim(),rect:{left:rect.left,right:rect.right,top:rect.top,bottom:rect.bottom},styles:styleEvidence(node)});
              else hiddenText.push({text:node.textContent.trim(),rects:rects.map(r=>({left:r.left,right:r.right,top:r.top,bottom:r.bottom})),styles:styleEvidence(node)});
            }
            const value=row.querySelector('.rr-left b');
            if(value&&value.textContent.includes('%')) {const r=value.getBoundingClientRect(); percentages.push({el:value,x:r.left+r.width/2,y:r.top+r.height/2,text:value.textContent});}
          }
          const overlaps=[];for(let i=0;i<boxes.length;i++)for(let j=i+1;j<boxes.length;j++)if(boxes[i].row===boxes[j].row&&boxes[i].node!==boxes[j].node&&intersects(boxes[i].rect,boxes[j].rect))overlaps.push({texts:[boxes[i].text,boxes[j].text],boxes:[boxes[i],boxes[j]]});
          const covered=percentages.filter(p=>document.elementFromPoint(p.x,p.y)!==p.el&&!p.el.contains(document.elementFromPoint(p.x,p.y))).map(p=>p.text);
          for(const el of document.querySelectorAll('.runway-refined-elapsed')) {
            const text=[...el.childNodes].find(node=>node.nodeType===Node.TEXT_NODE&&node.textContent.trim());
            if(text&&rendered(text)){const r=textRect(text)[0];elapsed.push({text:text.textContent.trim(),scrollWidth:el.scrollWidth,clientWidth:el.clientWidth,rect:{left:r.left,right:r.right,top:r.top,bottom:r.bottom}});}
          }
          return {overlaps,covered,elapsed,hiddenText};
        }""")
        assert not layout["overlaps"], (width, mode, state, layout)
        assert not layout["covered"], (width, mode, state, layout)
        assert all(item["scrollWidth"] <= item["clientWidth"] for item in layout["elapsed"]), (width, mode, state, layout)


def test_parent_and_child_job_titles_ellipsis_on_one_line(page):
    for width in (720, 328):
        page.set_viewport_size({"width": width, "height": 478})
        page.evaluate("""() => {
          document.body.classList.add('runway-compact');
          document.body.dataset.notchMode = 'inspect';
          const title = 'A long parent or child job title that must stay on one line and ellipsize';
          const row = (kind, titleText, branch = '') => `<div class="runway-refined-row">
            <span class="runway-refined-tree-anchor"></span>
            <span class="runway-refined-title"><span class="${kind}" title="${titleText}"><span class="runway-agent-label">${titleText}</span></span></span>
            <span class="runway-refined-timing"><span class="runway-refined-elapsed">1h 05m</span></span>
            <span class="runway-refined-status">Running</span><span class="runway-refined-activity"></span>
            <span class="runway-refined-path">${branch}</span><span class="runway-refined-tokens"></span>
          </div>`;
          // Production child markup: no timing column; the timer sits in the status column.
          const childRow = (titleText) => `<div class="runway-refined-row">
            <span class="runway-refined-tree-anchor"></span>
            <span class="runway-refined-title"><span class="runway-agent-name" title="${titleText}"><span class="runway-agent-label">${titleText}</span></span></span>
            <span class="runway-refined-status t-live"><span class="runway-status-timer" title="Running"><span class="runway-refined-elapsed">1h 05m</span></span></span><span class="runway-refined-activity"></span>
            <span class="runway-refined-path"></span><span class="runway-refined-tokens"></span>
          </div>`;
          document.querySelector('#chat-list').innerHTML = `<div class="chat"><div class="row">${row('r-title', title, 'feature/branch')}</div><div class="tray"><div class="tray-full"><div class="tray-clip"><div class="ag runway-agent" style="--agent-depth:0"><div class="runway-agent-glance">${childRow(title)}</div></div></div></div></div></div>`;
        }""")
        metrics = page.locator("#chat-list .runway-refined-title > span").evaluate_all("""els => els.map(el => {
          const label=el.querySelector('.runway-agent-label'), style=getComputedStyle(label), titleStyle=getComputedStyle(el), box=el.getBoundingClientRect();
          const row=el.closest('.runway-refined-row'), titleCell=el.parentElement.getBoundingClientRect(), branch=row.querySelector('.runway-refined-path').getBoundingClientRect();
          return {title:el.title, label:label.textContent, height:box.height, lineHeight:parseFloat(titleStyle.lineHeight), whiteSpace:style.whiteSpace, titleWidth:titleCell.width, titleTop:titleCell.top, titleBottom:titleCell.bottom, branchWidth:branch.width,
            timingMid:(row.querySelector('.runway-refined-elapsed').getBoundingClientRect().top+row.querySelector('.runway-refined-elapsed').getBoundingClientRect().bottom)/2, rowHeight:row.getBoundingClientRect().height,
            overflow:style.overflow, textOverflow:style.textOverflow, scrollWidth:label.scrollWidth, clientWidth:label.clientWidth};
        })""")
        assert len(metrics) == 2, (width, metrics)
        for item in metrics:
            assert item["title"].startswith("A long parent or child"), (width, item)
            assert item["height"] <= item["lineHeight"] + 1, (width, item)
            assert item["whiteSpace"] == "nowrap", (width, item)
            if item["scrollWidth"] > item["clientWidth"]:
                assert item["overflow"] == "hidden" and item["textOverflow"] == "ellipsis", (width, item)
        parent, child = metrics
        # The child keeps the parent's single band: its timer sits beside its title, not on a lower line.
        assert child["titleTop"] - 1 <= child["timingMid"] <= child["titleBottom"] + 1, (width, metrics)
        assert child["rowHeight"] <= parent["rowHeight"] + 1, (width, metrics)
        # A card has no separate timing column: a child name keeps its track, less only its sheet's inset.
        assert child["titleWidth"] >= parent["titleWidth"] - 24, (width, metrics)


def test_recent_standalone_failure_is_visible_with_muted_age(page):
    page.wait_for_function("window.__tokenTrackerTest && window.__tokenTrackerTest.state.snapshot")
    page.evaluate("""() => {
      const t=window.__tokenTrackerTest, now=new Date().toISOString(), source=t.state.snapshot;
      const provider=source.providers.find(item=>item.name==='Codex');
      const failed={id:'rig-failed',key:'Codex:rig-failed',parentKey:null,title:'Standalone failed job',status:'failed',stateDetail:'errored',updatedAt:now,model:'gpt-6.1-sol'};
      const snapshot={...source,generatedAt:now,graph:{revision:99,edges:{'Codex:rig-failed':null}},providers:[{...provider,chats:[failed]}]};
      t.render(snapshot);
    }""")
    row = page.locator('.chat[data-key="Codex:rig-failed"]')
    expect(row).to_be_visible()
    assert "t-mute" in row.locator('.runway-refined-status').get_attribute("class")
    expect(row.locator('.runway-refined-status')).to_contain_text("Failed")
    expect(row.locator('.runway-refined-elapsed')).not_to_be_empty()


def test_child_timer_takes_the_status_column_in_the_dot_tone(page):
    for width in (720, 560, 328):
        page.set_viewport_size({"width": width, "height": 478})
        page.evaluate("""() => {
          document.body.classList.add('runway-compact'); document.body.dataset.notchMode='inspect';
          const parent=`<div class="runway-refined-row"><span class="runway-refined-title"><span class="r-title"><span class="runway-agent-label">Job title</span></span></span><span class="runway-refined-timing"><span class="runway-refined-elapsed">2m 00s</span></span><span class="runway-refined-status t-live">Running</span><span class="runway-refined-activity"><span class="runway-activity">Reading app.js</span></span><span class="runway-refined-path">feature/branch</span><span class="runway-refined-tokens"></span></div>`;
          const child=`<div class="runway-refined-row"><span class="runway-refined-title"><span class="runway-agent-name"><span class="runway-agent-label">Child job</span></span></span><span class="runway-refined-status t-attn"><button class="runway-waiting-link runway-status-timer"><span class="runway-refined-elapsed">1m 00s</span></button></span><span class="runway-refined-activity"><span class="runway-activity">Waiting for input</span></span><span class="runway-refined-path"></span><span class="runway-refined-tokens"></span></div>`;
          document.querySelector('#chat-list').innerHTML=`<div class="chat"><div class="row">${parent}</div><div class="tray"><div class="tray-full"><div class="tray-clip"><div class="ag runway-agent" style="--agent-depth:0"><div class="runway-agent-glance">${child}</div></div></div></div></div></div>`;
        }""")
        cells = page.locator("#chat-list .runway-refined-status").evaluate_all("""els => els.map(el => {
          const r=el.getBoundingClientRect(), row=el.closest('.runway-refined-row'), timer=row.querySelector('.runway-refined-elapsed'), t=timer.getBoundingClientRect(), a=row.querySelector('.runway-activity').getBoundingClientRect();
          return {left:r.left, right:r.right, color:getComputedStyle(el).color, timerColor:getComputedStyle(timer).color, timerLeft:t.left, timerRight:t.right, timerBottom:t.bottom, activityTop:a.top, inStatus:el.contains(timer)};
        })""")
        assert len(cells) == 2, (width, cells)
        parent, child = cells
        # The child's timer sits in the parent's status column, above its activity, in the status dot's tone.
        assert abs(parent["left"] - child["left"]) <= 1 and abs(parent["right"] - child["right"]) <= 1, (width, cells)
        assert child["inStatus"] and child["timerLeft"] >= child["left"] - 1 and child["timerRight"] <= child["right"] + 1, (width, cells)
        assert child["timerBottom"] <= child["activityTop"] + 1, (width, cells)
        assert child["timerColor"] == child["color"], (width, cells)
        assert child["color"] != parent["color"], (width, cells)


def test_overflowing_job_list_stays_keyboard_scrollable_without_a_more_cue(page):
    page.set_viewport_size({"width": 560, "height": 478})
    page.evaluate("""() => {
      document.body.classList.add('runway-compact'); document.body.dataset.notchMode='inspect';
      const list=document.querySelector('#chat-list'); list.style.height='140px'; list.style.maxHeight='140px';
      list.innerHTML=Array.from({length:12},(_,i)=>`<div class="chat"><div class="row"><div class="runway-refined-row" style="height:50px">Job ${i}</div></div></div>`).join('');
    }""")
    content = page.locator("#chat-list")
    assert content.evaluate("el => el.scrollHeight > el.clientHeight")
    assert content.evaluate("el => getComputedStyle(el).scrollbarWidth === 'thin'")
    assert content.get_attribute("tabindex") == "0"
    content.focus()
    content.press("ArrowDown")
    page.wait_for_function("() => document.querySelector('#chat-list').scrollTop > 0", timeout=2000)
    assert content.evaluate("el => el.scrollTop > 0"), "a list past the window cap stays keyboard scrollable"
    assert page.evaluate("() => typeof window.__tokenTrackerTest.syncRunwayOverflowCue") == "undefined"
    expect(page.locator("#chat-list .runway-list-more")).to_have_count(0)
    expect(page.get_by_text(re.compile(r"\+\d+ more"))).to_have_count(0)


def test_locked_widget_dims_recenter_and_explains_why(page):
    page.evaluate("() => window.tokenTrackerInspect()")
    expect(page.locator("#widget-lock")).to_have_count(0)
    page.evaluate("() => window.tokenTrackerSetWidgetLock({locked: true, expanded: true, revision: 1000000})")
    recenter = page.locator("#window-recenter")
    expect(recenter).to_have_attribute("aria-disabled", "true")
    expect(recenter).to_have_attribute("title", "Position is held. Turn off Hold position in Settings to move the widget.")
    assert recenter.evaluate("el => el.disabled && Number.parseFloat(getComputedStyle(el).opacity) < 1")


def test_horizontal_layout(page):
    open_settings(page)
    bad = page.locator(ui.SETTINGS).locator(ui.INTERACTIVE).evaluate_all("els => els.filter(e => {const r=e.getBoundingClientRect(), p=document.querySelector('#dashboard-view').getBoundingClientRect(); return r.width && (r.left < p.left - 1 || r.right > p.right + 1)}).map(e => e.outerHTML)")
    assert not bad, bad


def test_settings_keyboard_reaches_controls(page, settings_window):
    open_settings(page)
    widget_controls = page.locator(ui.SETTINGS).locator(ui.INTERACTIVE).filter(visible=True)
    expected_widget = widget_controls.count()
    page.locator(ui.SETTINGS_TAB).focus()
    widget_seen = set()
    for _ in range(100):
        page.keyboard.press("Tab")
        index = widget_controls.evaluate_all("els => els.indexOf(document.activeElement)")
        if index >= 0:
            visible = page.evaluate("""() => {const r=document.activeElement.getBoundingClientRect(), p=document.querySelector('#dashboard-content').getBoundingClientRect(); return r.top >= p.top && r.bottom <= p.bottom;}""")
            if visible:
                widget_seen.add(index)
    assert len(widget_seen) == expected_widget, (len(widget_seen), expected_widget)

    page = settings_window(grant_all=True)
    controls = page.locator(ui.INTERACTIVE).filter(visible=True)
    expect(page.locator(ui.SETTINGS_MODE + ":checked")).to_have_count(1)
    loaded = page.locator(ui.SETTINGS_MODE + ":checked").get_attribute("value")
    expect(page.locator(ui.SETTINGS_MODE + ":not([disabled])")).to_have_count(3)
    radios = page.locator(ui.SETTINGS_MODE + ":not([disabled])")
    expected = controls.count() - radios.count() + 1

    off = page.locator(ui.SETTINGS_MODE + '[value="off"]')
    greet = page.locator(ui.SETTINGS_MODE + '[value="greet"]')
    continuation = page.locator(ui.SETTINGS_MODE + '[value="continue"]')
    off.focus()
    page.keyboard.press("ArrowDown")
    expect(greet).to_be_checked()
    page.keyboard.press("ArrowDown")
    expect(continuation).to_be_checked()
    page.keyboard.press("ArrowUp")
    expect(greet).to_be_checked()
    page.keyboard.press("ArrowUp")
    expect(off).to_be_checked()
    page.get_by_role("button", name="Discard changes").click()
    expect(page.locator("body")).to_be_visible()
    # Discard reverts the form and does not close the window; Back is the only close path.
    expect(page.locator(ui.SETTINGS_MODE + f'[value="{loaded}"]')).to_be_checked()
    assert not page.evaluate("() => window.__rigCalls.some(call => call[0] === 'close')")

    page.locator(ui.SETTINGS_MODE + '[value="off"]').focus()
    seen = set()
    for _ in range(60):
        page.keyboard.press("Tab")
        index = controls.evaluate_all("els => els.indexOf(document.activeElement)")
        if index >= 0:
            seen.add(index)
    assert len(seen) == expected, (len(seen), expected)


def test_debug_controls(page):
    open_settings(page)
    # Settings scrolls (test_settings_reachable); bring the About controls into view.
    page.locator(ui.SETTINGS_SCROLLER).evaluate("el => el.scrollTop = el.scrollHeight")
    with page.expect_response(lambda response: urlsplit(response.url).path == "/api/debug-report"):
        page.locator(ui.ACTION.format("debug-preview")).click()
    expect(page.get_by_role("textbox", name="Debug report text")).to_have_value("# Branchglance debug report\nFictional report")
    page.locator(ui.ACTION.format("debug-copy")).click()
    page.locator(ui.ACTION.format("debug-issue")).click()
    assert page.evaluate("window.__rigCalls.some(call => call[0] === 'open')")


def test_folded_model_tooltip_keeps_untrusted_names_as_text(page):
    hostile_names = [
        '<img src="/__tooltip_probe__" onerror="window.__tooltipInjected=true">',
        '<svg onload="window.__tooltipInjected=true">& "quoted"</svg>',
    ]

    def model_payload(route):
        data = route.fetch().json()
        data["providers"][0]["models"] = [
            {"name": f"safe-model-{i}", "tokens": 1000 - i, "apiEquivalentCost": 1}
            for i in range(5)
        ] + [{"name": name, "tokens": 1, "apiEquivalentCost": None}
             for name in hostile_names]
        route.fulfill(json=data)

    page.route("**/api/insights?*", model_payload)
    page.evaluate("window.__tooltipInjected=false")
    open_insights(page)
    page.locator('[data-dashboard-view="models"]').click()
    # Seven models fold: the top five stay and the rest become a "N more" row whose detail lists the folded names.
    other = page.locator(f'{ui.INSIGHTS} .dash-slice-row[data-name$=" more"]')
    expect(other).to_have_count(1)
    detail = page.locator(f"{ui.INSIGHTS} .dash-slice-detail.is-on")
    for activate in (other.focus, other.hover):
        activate()
        expect(detail).to_be_visible()
        for name in hostile_names:
            expect(detail).to_contain_text(name)
        assert detail.locator("img, svg").count() == 0
        assert page.evaluate("window.__tooltipInjected") is False
        expect(page.locator(ui.DASHBOARD)).to_be_visible()
        other.blur()


@pytest.mark.parametrize("native_settle", [True, False])
def test_close_crossfade_hides_controls_even_with_explicit_visibility(page, native_settle):
    page.emulate_media(reduced_motion="no-preference")
    open_insights(page)
    tab = page.locator(".dashboard-tab").first
    tab.evaluate("el => el.style.setProperty('visibility', 'visible', 'important')")
    page.evaluate("() => window.__tokenTrackerTest.closeDashboard()")
    page.wait_for_function("window.__tokenTrackerTest.dashboardState.finish !== null")
    page.wait_for_function("document.body.classList.contains('dashboard-closing') && getComputedStyle(document.querySelector('.dashboard-header')).opacity === '0'")
    expect(tab).to_have_css("visibility", "visible")
    if native_settle:
        page.evaluate("() => window.tokenTrackerNotchSettled('controls', false, window.__tokenTrackerTest.dashboardState.generation)")
    page.wait_for_function("document.body.classList.contains('dashboard-crossfade')")
    expect(page.locator(ui.DASHBOARD)).not_to_be_visible()
    expect(tab).not_to_be_visible()
    expect(page.locator(".widget")).to_have_css("animation-name", "dashboard-fade-in")
    page.wait_for_function("!window.__tokenTrackerTest.dashboardState.swapping")
    expect(page.locator(ui.DASHBOARD)).not_to_be_visible()
