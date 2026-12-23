"""The Insights page: three panels with one selection, drawn from GET /api/ledger/breakdown."""
import datetime as dt
import os
from urllib.parse import parse_qs, urlsplit

import pytest
if os.environ.get("TOKEN_TRACKER_UI_RIG") == "1":
    from playwright.sync_api import expect

import ui_selectors as ui

pytestmark = pytest.mark.ui_rig

PAGE = f"{ui.INSIGHTS} .iw"
HERO_VALUE = f"{ui.INSIGHTS} .i-hl > b"
SHOW_ALL = f"{ui.INSIGHTS} [data-i=all]"
RANGE_NAME = {"24h": "24 hours", "7d": "7 days", "30d": "30 days"}
# One of each kind of selection.
SELECTIONS = ['.i-pv [data-s^="p:"]', '.i-px [data-s^="x:"]', '[data-id=days] g[data-s^="b:"]',
              '[data-id=days] g[data-s^="s:"]', '[data-id=days] g[data-s^="q:"]', '.li[data-s^="c:"]',
              '.lb[data-s^="m:"]', '.lb[data-s^="k:"]', 'g[data-s^="r:"]']


def wait_loaded(page):
    expect(page.locator(PAGE)).to_be_visible()
    expect(page.locator(f"{PAGE}.loading")).to_have_count(0)
    page.wait_for_function("() => document.querySelector('#dashboard-refresh')?.getAttribute('aria-busy') !== 'true'")


def open_insights(page):
    page.locator(ui.OPEN).click()
    wait_loaded(page)


def pick_range(page, value):
    page.locator(f'{ui.RANGE}[data-dashboard-range="{value}"]').click()
    expect(page.locator(f"{ui.HERO} h2")).to_contain_text(RANGE_NAME[value])
    wait_loaded(page)


def pick_metric(page, value):
    button = page.locator(f'{ui.METRIC}[data-dashboard-metric="{value}"]')
    button.click()
    expect(button).to_have_attribute("aria-pressed", "true")


def patch_breakdown(page, change):
    def route(route):
        data = route.fetch().json()
        change(data)
        route.fulfill(json=data)

    page.route("**/api/ledger/breakdown?*", route)


def dollars(text):
    return float(text.replace("$", "").replace(",", ""))


def cost_of(data, keep=lambda row: True):
    at = {name: i for i, name in enumerate(data["columns"])}
    return sum((row[at[part]] or 0) for row in data["rows"] if keep(dict(zip(data["columns"], row)))
               for part in ("costOut", "costNew", "costRead")) / 1e6


def shown(value):
    """A dollar figure as the page writes it: whole dollars from $10."""
    return f"${int(value + .5):,}" if value >= 10 else f"${value:.2f}"


def click(page, selector):
    # A ribbon's box centre can sit on another ribbon; the event goes to the item itself.
    page.locator(f"{ui.INSIGHTS} {selector}").first.dispatch_event("click")


def test_three_panels_and_totals_match_the_payload(page):
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/ledger/breakdown") as response:
        page.locator(ui.OPEN).click()
    wait_loaded(page)
    data = response.value.json()
    assert page.locator(f"{ui.INSIGHTS} .i-p").evaluate_all("els => els.map(e => e.dataset.id)") == ["days", "chats", "work"]
    pick_metric(page, "cost")
    expect(page.locator(HERO_VALUE)).to_have_text(shown(cost_of(data)))
    claude = cost_of(data, lambda row: data["models"][row["model"]][0] == "Claude")
    click(page, '.i-pv [data-s="p:Claude"]')
    expect(page.locator(f"{ui.INSIGHTS} .i-hl .nm")).to_have_text("Claude")
    expect(page.locator(HERO_VALUE)).to_have_text(shown(claude))
    review = data["kinds"].index("review")
    click(page, '.lb[data-s="k:Review"]')
    expect(page.locator(HERO_VALUE)).to_have_text(shown(cost_of(data, lambda row: row["kind"] == review)))


@pytest.mark.parametrize("selection", SELECTIONS)
def test_a_click_keeps_a_selection_that_filters_everything(page, selection):
    open_insights(page)
    pick_metric(page, "cost")
    state = """() => ({hero: document.querySelector('#dashboard-insights .i-hl > b').textContent,
      heads: [...document.querySelectorAll('#dashboard-insights .i-a')].map(e => e.textContent)})"""
    rest = page.evaluate(state)
    click(page, selection)
    expect(page.locator(f"{PAGE}.kept")).to_have_count(1)
    kept = page.evaluate(state)
    assert kept["heads"] != rest["heads"], (selection, kept)
    assert dollars(kept["hero"]) <= dollars(rest["hero"])
    page.locator(SHOW_ALL).click()
    expect(page.locator(f"{PAGE}.kept")).to_have_count(0)
    assert page.locator(HERO_VALUE).inner_text() == rest["hero"]
    click(page, selection)
    page.keyboard.press("Escape")
    expect(page.locator(f"{PAGE}.kept")).to_have_count(0)
    expect(page.locator(ui.DASHBOARD)).to_be_visible()


def test_keyboard_moves_picks_and_clears_with_visible_focus(page):
    open_insights(page)
    first = page.locator(f'{ui.INSIGHTS} [data-id=days] [data-s][tabindex="0"]')
    expect(first).to_have_count(1)
    first.focus()
    page.keyboard.press("ArrowRight")
    focused = page.evaluate("() => ({s: document.activeElement.dataset.s, label: document.activeElement.getAttribute('aria-label')})")
    assert focused["s"] == "b:1" and focused["label"], focused
    page.keyboard.press("Enter")
    expect(page.locator(f"{PAGE}.kept")).to_have_count(1)
    assert page.evaluate("document.activeElement.dataset.s") == "b:1"
    page.keyboard.press("Escape")
    expect(page.locator(f"{PAGE}.kept")).to_have_count(0)
    # HTML items are picked once by Enter or Space, not once by the page and again by the window's button handler.
    for selector, key in (('.li[data-s][tabindex="0"]', "Enter"), ('.i-pv [data-s][tabindex="0"]', "Space")):
        item = page.locator(f"{ui.INSIGHTS} {selector}")
        if not item.count():
            continue
        item.focus()
        page.keyboard.press(key)
        expect(page.locator(f"{PAGE}.kept")).to_have_count(1)
        page.keyboard.press("Escape")
        expect(page.locator(f"{PAGE}.kept")).to_have_count(0)


def test_ranges_load_once_each_and_metrics_change_the_units(page):
    open_insights(page)
    for value in ("24h", "7d"):
        with page.expect_response(lambda r: urlsplit(r.url).path == "/api/ledger/breakdown" and parse_qs(urlsplit(r.url).query).get("range") == [value]):
            page.locator(f'{ui.RANGE}[data-dashboard-range="{value}"]').click()
        expect(page.locator(f"{ui.HERO} h2")).to_contain_text(RANGE_NAME[value])
    pick_range(page, "30d")
    pick_metric(page, "tokens")
    expect(page.locator(f"{ui.HERO} h2")).to_contain_text("Tokens over")
    expect(page.locator(f"{ui.INSIGHTS} .i-hl")).to_contain_text("tokens")
    pick_metric(page, "cost")
    expect(page.locator(HERO_VALUE)).to_contain_text("$")
    expect(page.locator(f"{ui.INSIGHTS} .i-hl")).to_contain_text("at API prices")


@pytest.mark.parametrize("height", [608, 478])
@pytest.mark.parametrize("range_name", ["24h", "7d", "30d"])
@pytest.mark.parametrize("metric", ["tokens", "cost"])
def test_freshness_stamp_stays_clear_of_the_panels(page, height, range_name, metric):
    def fresh(route):
        data = route.fetch().json()
        data["generatedAt"] = dt.datetime.now(dt.timezone.utc).isoformat()
        route.fulfill(json=data)

    page.route("**/api/insights?*", fresh)
    page.set_viewport_size({"width": 720, "height": height})
    open_insights(page)
    pick_range(page, range_name)
    pick_metric(page, metric)
    # The stamp is attached to the panel and clipped to 1px by dashboard.css, so it is checked as attached rather than visible.
    expect(page.locator(f"{ui.INSIGHTS} > .dash-status-line.is-freshness")).to_be_attached()
    layout = page.evaluate("""() => {
      const stamp=document.querySelector('#dashboard-insights > .dash-status-line.is-freshness'), a=stamp.getBoundingClientRect();
      const overlaps=b=>a.left<b.right-.5&&a.right>b.left+.5&&a.top<b.bottom-.5&&a.bottom>b.top+.5;
      return {panels:[...document.querySelectorAll('#dashboard-insights .i-p')].map(e=>overlaps(e.getBoundingClientRect())),text:stamp.textContent};
    }""")
    assert not any(layout["panels"]), layout
    assert "Updated" in layout["text"], layout


# Text that leaves the box it belongs to, and panel heads too long for their line.
OVERFLOW = """() => {
  const bad = [];
  for (const box of document.querySelectorAll('#dashboard-insights .i-hero, #dashboard-insights .i-p')) {
    const bounds = box.getBoundingClientRect(), walker = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
    for (let node; (node = walker.nextNode());) {
      if (!node.textContent.trim() || node.parentElement.closest('.sr-only')) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      for (const r of range.getClientRects()) {
        let left = r.left, right = r.right;
        // A long chat name ends in an ellipsis inside its row.
        for (let e = node.parentElement; e !== box; e = e.parentElement) {
          if (e.namespaceURI.includes('svg') || getComputedStyle(e).textOverflow !== 'ellipsis') continue;
          const clip = e.getBoundingClientRect();
          left = Math.max(left, clip.left); right = Math.min(right, clip.right);
        }
        if (r.width && (left < bounds.left - 1 || right > bounds.right + 1)) bad.push(node.textContent.trim());
      }
    }
  }
  for (const head of document.querySelectorAll('#dashboard-insights .i-a')) if (head.scrollWidth > head.clientWidth + 1) bad.push('head: ' + head.textContent);
  return bad;
}"""


@pytest.mark.parametrize("height", [608, 478])
def test_text_fits_every_selection_range_and_metric(page, height):
    page.set_viewport_size({"width": 720, "height": height})
    open_insights(page)
    for range_name in ("24h", "7d", "30d"):
        pick_range(page, range_name)
        for metric in ("tokens", "cost"):
            pick_metric(page, metric)
            assert not page.evaluate(OVERFLOW), (range_name, metric)
            for selection in SELECTIONS:
                if not page.locator(f"{ui.INSIGHTS} {selection}").count():
                    continue
                click(page, selection)
                assert not page.evaluate(OVERFLOW), (range_name, metric, selection)
                page.keyboard.press("Escape")


def many_models(data):
    data["models"] = data["models"] + [["Claude", f"claude-extra-model-{i}"] for i in range(8)]
    at = data["columns"].index("model")
    base = len(data["models"]) - 8
    for i, row in enumerate(data["rows"][:64]):
        copy = list(row)
        copy[at] = base + i % 8
        data["rows"].append(copy)


@pytest.mark.parametrize("height", [608, 478])
def test_folded_names_fit_at_compact_width(page, height):
    patch_breakdown(page, many_models)
    page.set_viewport_size({"width": 720, "height": height})
    open_insights(page)
    expect(page.locator(f'{ui.INSIGHTS} .lb[data-s="m:~"] .nn')).to_have_text("Other models")
    assert page.locator(f"{ui.INSIGHTS} .lb[data-s^='m:']").count() == 5
    expect(page.locator(f"{ui.INSIGHTS} .lb[data-s='k:~'] .nn")).to_have_text("Other work")
    expect(page.locator(f"{ui.INSIGHTS} .lb[data-s='k:Review']")).to_have_count(1)
    assert not page.evaluate(OVERFLOW)
    # A name never reaches the amount beside it.
    assert page.locator(f"{ui.INSIGHTS} .lb").evaluate_all("""els => els.filter(e => {
      const a = e.querySelector('.nn').getBoundingClientRect(), b = e.querySelector('.v').getBoundingClientRect();
      return b.width && a.right > b.left + 1 && a.top < b.bottom - 1 && a.bottom > b.top + 1;
    }).map(e => e.textContent)""") == []


def test_provider_figures_share_one_line_with_their_names(page):
    open_insights(page)
    for height in (608, 478):
        page.set_viewport_size({"width": 720, "height": height})
        for range_name in ("24h", "7d", "30d"):
            pick_range(page, range_name)
            rows = page.locator(f"{ui.INSIGHTS} .i-pv > div").evaluate_all("""els => els.map(e => {
              const [name, figure] = e.children, range = document.createRange();
              range.selectNodeContents(name);
              return {name: name.textContent, lines: range.getClientRects().length,
                      off: Math.abs(name.getBoundingClientRect().bottom - figure.getBoundingClientRect().bottom)};
            })""")
            assert len(rows) == 2, rows
            assert all(row["lines"] == 1 and row["off"] <= 3 for row in rows), rows


def test_every_visible_button_is_known_and_works(page):
    open_insights(page)
    known = page.locator(f"{ui.INSIGHTS} button:visible").evaluate_all(
        "els => els.map(e => e.getAttribute('data-dashboard-action') || e.getAttribute('data-dashboard-range') || e.getAttribute('data-i'))")
    assert all(name in ("set-plan", "30d") for name in known), known
    click(page, '.li[data-s^="c:"]')
    expect(page.locator(SHOW_ALL)).to_be_visible()
    page.locator(SHOW_ALL).click()
    expect(page.locator(SHOW_ALL)).to_have_count(0)


def test_replay_is_offered_only_with_motion_and_can_be_stopped(page):
    open_insights(page)
    expect(page.locator("#dashboard-replay")).to_be_hidden()
    page.emulate_media(reduced_motion="no-preference")
    pick_range(page, "7d")
    replay = page.locator("#dashboard-replay")
    expect(replay).to_be_visible()
    replay.click()
    expect(page.locator(f"{PAGE}.play")).to_have_count(1)
    expect(replay).to_contain_text("Stop")
    page.keyboard.press("Escape")
    expect(page.locator(f"{PAGE}.play")).to_have_count(0)
    expect(replay).to_contain_text("Replay")


def test_resting_layout_does_not_move_on_selection(page):
    open_insights(page)
    boxes = lambda: page.locator(f"{ui.INSIGHTS} .i-hero, {ui.INSIGHTS} .i-p").evaluate_all(
        "els => els.map(e => { const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map(Math.round); })")
    rest = boxes()
    for selection in SELECTIONS:
        click(page, selection)
        assert boxes() == rest, selection
        page.keyboard.press("Escape")
        assert boxes() == rest, selection


def test_page_scrolls_to_everything_at_compact_height(page):
    page.set_viewport_size({"width": 720, "height": 478})
    open_insights(page)
    layout = page.evaluate("""() => {
      const panel = document.querySelector('#dashboard-insights');
      panel.scrollTop = panel.scrollHeight;
      const last = panel.querySelector('[data-id=work]').getBoundingClientRect();
      return {overflow: getComputedStyle(panel).overflowY, below: last.bottom - panel.getBoundingClientRect().bottom,
              headerOutside: !panel.contains(document.querySelector('.dashboard-header'))};
    }""")
    assert layout["overflow"] == "auto" and layout["below"] <= 1 and layout["headerOutside"], layout


def test_unpriced_usage_is_never_shown_as_zero(page):
    def unprice(data):
        at = {name: i for i, name in enumerate(data["columns"])}
        for row in data["rows"]:
            if row[at["model"]] == 0:
                row[at["costOut"]] = row[at["costNew"]] = row[at["costRead"]] = None
                row[at["flags"]] = 1

    patch_breakdown(page, unprice)
    open_insights(page)
    pick_metric(page, "cost")
    model = page.locator(f"{ui.INSIGHTS} .lb[data-s='m:Opus 5.6']")
    expect(model.locator(".v")).to_have_text("unpriced")
    assert "$0.00" not in page.locator(f"{ui.INSIGHTS}").inner_text()
    expect(page.locator(f"{ui.INSIGHTS} .i-hl")).to_contain_text("priced part")


def test_an_all_unpriced_chat_left_off_the_cost_list_is_still_announced(page):
    chat = []

    def unprice(data):
        at = {name: i for i, name in enumerate(data["columns"])}
        chat.append(data["rows"][0][at["chat"]])
        for row in data["rows"]:
            if row[at["chat"]] == chat[0]:
                row[at["costOut"]] = row[at["costNew"]] = row[at["costRead"]] = None
                row[at["flags"]] = 1

    patch_breakdown(page, unprice)
    open_insights(page)
    pick_metric(page, "cost")
    assert "$0.00" not in page.locator(f"{ui.INSIGHTS}").inner_text()
    expect(page.locator(f"{ui.INSIGHTS} .i-hl")).to_contain_text("priced part")


def test_empty_range_offers_the_longer_one(page):
    def empty(data):
        if data["range"]["name"] == "24h":
            data["rows"], data["jobs"] = [], []

    patch_breakdown(page, empty)
    open_insights(page)
    page.locator(f'{ui.RANGE}[data-dashboard-range="24h"]').click()
    expect(page.locator(f"{ui.INSIGHTS} .i-empty")).to_contain_text("No usage in this range.")
    page.locator(f"{ui.INSIGHTS} .i-empty button").click()
    expect(page.locator(f"{ui.HERO} h2")).to_contain_text("30 days")


def test_untrusted_model_and_chat_names_stay_text(page):
    hostile = ['<img src="/__probe__" onerror="window.__injected=true">', '<svg onload="window.__injected=true">&"quoted"</svg>']

    def rename(data):
        data["models"] = [[provider, f"{hostile[0]} {i}"] for i, (provider, _) in enumerate(data["models"])]
        for chat in data["chats"]:
            if chat["title"]:
                chat["title"] = f'{hostile[1]} {chat["id"]}'

    patch_breakdown(page, rename)
    page.evaluate("window.__injected=false")
    open_insights(page)
    expect(page.locator(f"{ui.INSIGHTS} .lb .nn").first).to_be_visible()
    for selection in ('.li[data-s^="c:"]', '.lb[data-s^="m:"]', 'g[data-s^="r:"]'):
        item = page.locator(f"{ui.INSIGHTS} {selection}").first
        item.dispatch_event("pointerover", {"pointerType": "mouse"})
        item.dispatch_event("click")
        page.wait_for_timeout(200)
        assert page.locator(f"{ui.INSIGHTS} img").count() == 0
        assert page.locator(f"{ui.INSIGHTS} [onload], {ui.INSIGHTS} [onerror]").count() == 0
        assert page.evaluate("window.__injected") is False, selection
        page.keyboard.press("Escape")
    assert hostile[1] in page.locator(f"{ui.INSIGHTS} .li span").first.text_content()
    assert hostile[0] in page.locator(f"{ui.INSIGHTS} .lb[data-s^='m:'] title").first.text_content()
