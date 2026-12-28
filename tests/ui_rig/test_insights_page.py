"""The Insights page: three panels with one selection, drawn from GET /api/ledger/breakdown."""
import datetime as dt
import os
import re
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
# An hour without usage cannot be chosen, and which hours are empty depends on the time of day.
SELECTIONS = ['.i-pv [data-s^="p:"]', '.i-px [data-s^="x:"]', '[data-id=days] g[data-s^="b:"]:has(.gh rect:not([height="0"]))',
              '[data-id=days] g[data-s^="s:"]', '[data-id=days] g[data-s^="q:"]', '.li[data-s^="c:"]',
              '.lb[data-s^="m:"]', '.lb[data-s^="k:"]', 'g[data-s^="r:"]']


def wait_loaded(page):
    expect(page.locator(PAGE)).to_be_visible()
    expect(page.locator(f"{PAGE}.loading")).to_have_count(0)
    page.wait_for_function("() => document.querySelector('#dashboard-refresh')?.getAttribute('aria-busy') !== 'true'")


def open_insights(page):
    page.locator(ui.OPEN).click()
    wait_loaded(page)
    # Opening moves focus to the tab a frame later. On a busy machine that can land after a test has moved it on.
    expect(page.locator("#dashboard-tab-insights")).to_be_focused()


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
    expect(page.locator(HERO_VALUE)).to_have_text(shown(cost_of(data, lambda row: row["kind"] == review and data["models"][row["model"]][0] == "Claude")))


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
                expect(page.locator(ui.HERO)).to_contain_text("Clear")
                assert not page.evaluate(OVERFLOW), (range_name, metric, selection)
                page.keyboard.press("Escape")


@pytest.mark.parametrize("codex", [True, False])
def test_a_tiny_share_past_100k_is_not_said_beside_the_title(page, codex):
    """What the last day holds depends on the clock, so the smallest share is set here."""
    def tiny(data):
        at = {name: i for i, name in enumerate(data["columns"])}
        data["rows"] = [row for row in data["rows"] if codex or data["models"][row[at["model"]]][0] == "Claude"]
        for row in data["rows"]:
            claude = data["models"][row[at["model"]]][0] == "Claude"
            times = (1 / 10000 if row[at["past"]] else 1) if claude else 20  # a Codex chat makes the list
            for name in ("tokOut", "tokNew", "tokRead", "costOut", "costNew", "costRead"):
                row[at[name]] = (row[at[name]] or 0) * times

    patch_breakdown(page, tiny)
    page.set_viewport_size({"width": 720, "height": 478})
    open_insights(page)
    for metric in ("tokens", "cost"):
        pick_metric(page, metric)
        expect(page.locator(f"{ui.INSIGHTS} [data-id=chats] .i-a")).to_have_text("")
        assert not page.evaluate(OVERFLOW), metric


@pytest.mark.parametrize("wide", [True, False])
def test_the_whole_of_a_selection_fits_beside_the_title(page, wide):
    """At some hours only Codex chats ran, so the newest hour with use is set to that here."""
    def codex_hour(data):
        chat = data["columns"].index("chat")
        first = min(row[0] for row in data["rows"])
        codex = next(i for i, c in enumerate(data["chats"]) if c["provider"] == "Codex")
        model, past = data["columns"].index("model"), data["columns"].index("past")
        used = next(i for i, m in enumerate(data["models"]) if m[0] == "Codex")
        for row in data["rows"]:
            if row[0] == first:
                row[chat], row[model], row[past] = codex, used, -1

    patch_breakdown(page, codex_hour)
    page.set_viewport_size({"width": 720, "height": 608})
    open_insights(page)
    pick_range(page, "24h")
    if not wide:  # the window keeps its width; this is the page at a phone's
        page.add_style_tag(content="#dashboard-view:not([hidden]){width:360px!important;min-width:0!important;max-width:360px!important}")
        expect(page.locator(f"{PAGE}.nar")).to_have_count(1)
    for metric, name in (("tokens", "use"), ("cost", "cost")):
        pick_metric(page, metric)
        click(page, SELECTIONS[2])
        expect(page.locator(f"{ui.INSIGHTS} [data-id=chats] .i-a")).to_have_text(f"All of this {name}")
        assert not page.evaluate(OVERFLOW), metric
        page.keyboard.press("Escape")


@pytest.mark.parametrize("others, small, said", [(0, 100, "All"), (1, 1, "All"), (40, 100, "All")],
                         ids=["every chat listed", "all but a sliver", "nearly all"])
def test_the_listed_share_of_a_chosen_hour_fits_beside_the_title(page, others, small, said):
    """Which chats an hour holds depends on the clock, so one hour of Codex chats is set here."""
    def one_hour(data):
        at = {name: i for i, name in enumerate(data["columns"])}
        row = next(row for row in data["rows"] if data["models"][row[at["model"]]][0] == "Codex" and row[at["costOut"]])
        big = len(data["chats"])
        data["chats"] = data["chats"] + [{**data["chats"][row[at["chat"]]], "id": f"hour-{i}"} for i in range(20 + others)]
        data["rows"] = []
        for i in range(20 + others if others else 1):
            copy = list(row)
            copy[at["chat"]] = big + i
            for name in ("tokOut", "tokNew", "tokRead", "costOut", "costNew", "costRead"):
                copy[at[name]] = 1_000_000 if i == 0 else small
            data["rows"].append(copy)

    patch_breakdown(page, one_hour)
    page.set_viewport_size({"width": 720, "height": 478})
    open_insights(page)
    pick_range(page, "24h")
    for metric in ("cost", "tokens"):
        pick_metric(page, metric)
        click(page, '[data-id=days] g[data-s^="b:"]:has(.gh rect:not([height="0"]))')
        expect(page.locator(ui.HERO)).to_contain_text("Clear")
        share = page.locator(f"{ui.INSIGHTS} [data-id=chats] .i-a")
        assert not page.evaluate(OVERFLOW), (metric, share.text_content())
        expect(share).to_have_text(f"{said} of this {'cost' if metric == 'cost' else 'use'}")
        page.keyboard.press("Escape")


def test_opening_leaves_focus_where_the_reader_moved_it(page):
    page.evaluate("""() => {
      const frame = window.requestAnimationFrame.bind(window);
      window.requestAnimationFrame = f => { return setTimeout(() => frame(f), 500); };
    }""")
    page.locator(ui.OPEN).click()
    page.locator(ui.SETTINGS_TAB).focus()
    # Queued after the opening's own frame with the same delay, so it runs once that one has.
    page.evaluate("() => { requestAnimationFrame(() => { window.openingDone = true; }); }")
    page.wait_for_function("() => window.openingDone")
    expect(page.locator(ui.SETTINGS_TAB)).to_be_focused()


def test_opening_puts_focus_on_the_tab(page):
    page.locator(ui.OPEN).click()
    expect(page.locator("#dashboard-tab-insights")).to_be_focused()


def many_models(data):
    data["models"] = data["models"] + [["Claude", f"claude-extra-model-{i}"] for i in range(8)]
    at = data["columns"].index("model")
    base = len(data["models"]) - 8
    for i, row in enumerate(data["rows"][:64]):
        copy = list(row)
        copy[at] = base + i % 8
        data["rows"].append(copy)


@pytest.mark.parametrize("height", [608, 478])
def test_every_name_fits_at_compact_width(page, height):
    patch_breakdown(page, many_models)
    page.set_viewport_size({"width": 720, "height": height})
    open_insights(page)
    assert page.locator(f"{ui.INSIGHTS} .lb[data-s^='m:']").count() > 8
    expect(page.locator(f"{ui.INSIGHTS} .lb[data-s='k:Review']")).to_have_count(1)
    expect(page.locator(f"{ui.INSIGHTS} [data-s$=':~']")).to_have_count(0)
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
    assert all(name in ("set-plan", "30d", "view-work", "view-agents", "view-runs") for name in known), known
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


def test_replay_plays_the_chosen_time_with_the_chosen_filters_and_gives_them_back(page):
    open_insights(page)
    page.emulate_media(reduced_motion="no-preference")
    pick_range(page, "7d")
    days = page.locator('[data-id=days] g[data-s^="b:"]:has(.gh rect:not([height="0"]))')
    picked = [days.nth(i).get_attribute("data-s") for i in (1, 3)]
    for day in picked:
        page.locator(f'[data-id=days] g[data-s="{day}"]').dispatch_event("click")
    click(page, '.i-pv [data-s^="p:"]')
    chips = page.locator(f"{ui.INSIGHTS} .i-chip").all_inner_texts()
    total = page.locator(f"{ui.INSIGHTS} .i-hl > b")
    page.wait_for_timeout(600)
    rest = total.inner_text()
    assert len(chips) == 3
    page.evaluate("""() => {
      window.__lit = new Set(); window.__names = new Set(); window.__providers = new Set();
      const look = () => {
        if (!document.querySelector('.iw.play')) { if (window.__names.size) return; return requestAnimationFrame(look); }
        document.querySelectorAll('[data-id=days] rect[data-b]').forEach(e => { if (parseFloat(e.style.height) > 0) { const [i, p] = e.dataset.b.split('|'); window.__lit.add(+i); window.__providers.add(p); } });
        window.__names.add(document.querySelector('.iw .nm').textContent);
        requestAnimationFrame(look);
      };
      requestAnimationFrame(look);
    }""")
    page.locator("#dashboard-replay").click()
    expect(page.locator(f"{PAGE}.play")).to_have_count(1)
    expect(page.locator(f"{PAGE}.play")).to_have_count(0, timeout=9000)
    seen = page.evaluate("() => [[...window.__lit].sort((a, b) => a - b), [...window.__providers], [...window.__names]]")
    assert seen[0] == sorted(int(day[2:]) for day in picked), "only the chosen days fill in"
    assert seen[1] == [chips[2]], "only the chosen provider fills in"
    assert [name.split("Up to ")[1] for name in seen[2] if "Up to" in name] == chips[:2] and all(name.startswith(chips[0]) for name in seen[2]), seen[2]
    assert page.locator(f"{ui.INSIGHTS} .i-chip").all_inner_texts() == chips
    assert total.inner_text() == rest
    # Escape ends a replay and leaves the selection; the next one clears it.
    page.locator("#dashboard-replay").click()
    page.keyboard.press("Escape")
    expect(page.locator(f"{PAGE}.play")).to_have_count(0)
    assert page.locator(f"{ui.INSIGHTS} .i-chip").all_inner_texts() == chips
    page.keyboard.press("Escape")
    expect(page.locator(f"{ui.INSIGHTS} .i-chip")).to_have_count(0)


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


TIP = "partly priced"


@pytest.mark.parametrize("flag", [1, 2], ids=["unpriced row", "lower bound"])
def test_a_partly_priced_item_is_marked_as_a_floor(page, flag):
    def part_price(data):  # one of the model's rows in every chat, so whichever chats are listed have one
        at = {name: i for i, name in enumerate(data["columns"])}
        first = {row[at["chat"]]: row for row in reversed(data["rows"]) if row[at["model"]] == 0}
        for row in first.values():
            if flag == 1:
                row[at["costOut"]] = row[at["costNew"]] = row[at["costRead"]] = None
            row[at["flags"]] = flag

    patch_breakdown(page, part_price)
    open_insights(page)
    pick_metric(page, "cost")
    model = page.locator(f"{ui.INSIGHTS} .lb[data-s='m:Opus 5.6']")
    expect(model.locator(".v")).to_have_text(re.compile(r"^\$[\d,.]+\+$"))
    tip = page.locator(f"{ui.INSIGHTS} .i-tip")
    model.dispatch_event("pointerover", {"pointerType": "mouse"})
    expect(tip).to_contain_text(TIP)
    expect(model).to_have_attribute("aria-label", re.compile(r"^Opus 5\.6, at least \$[\d,.]+\. Some usage could not be fully priced\.$"))
    other = page.locator(f"{ui.INSIGHTS} .lb[data-s^='m:']:not([data-s='m:Opus 5.6'])").first
    expect(other.locator(".v")).not_to_contain_text("+")
    other.dispatch_event("pointerover", {"pointerType": "mouse"})
    expect(tip).not_to_contain_text(TIP)
    assert page.locator(f"{ui.INSIGHTS} .li[aria-label*='could not be fully priced']").count() >= 1
    expect(page.locator(HERO_VALUE)).to_have_text(re.compile(r"\+$"))
    assert not page.locator(f"{ui.INSIGHTS} [title]").count()
    for text in page.locator(f"{ui.INSIGHTS} .li b").all_inner_texts():
        assert text.startswith("$"), text

    note = page.locator(f"{ui.INSIGHTS} .i-hl .i-part")
    said = "priced part" if flag == 1 else "or more"
    for width in (720, 360):
        page.set_viewport_size({"width": width, "height": 608})
        if width == 360:  # the window keeps its width; this is the page at a phone's
            page.add_style_tag(content="#dashboard-view:not([hidden]){width:360px!important;min-width:0!important;max-width:360px!important}")
            expect(page.locator(f"{PAGE}.nar")).to_have_count(1)
        wait_loaded(page)
        if not page.locator(f"{ui.INSIGHTS} .i-hl .nm").count():
            click(page, ".lb[data-s='m:Opus 5.6']")
        expect(note).to_be_visible()
        expect(note).to_contain_text(said)
        assert page.locator(f"{ui.INSIGHTS} .i-hl").evaluate(
            "e => [...e.children].every(c => c.getBoundingClientRect().right <= e.getBoundingClientRect().right + .5)")
        assert page.locator(f"{ui.INSIGHTS} .i-hl .nm").evaluate("e => e.scrollWidth <= e.clientWidth"), width
    click(page, ".lb[data-s='m:Opus 5.6']")
    expect(note).to_have_count(0)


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
    model = page.locator(f"{ui.INSIGHTS} .lb[data-s^='m:']").first
    assert hostile[0] in model.get_attribute("aria-label")
    model.dispatch_event("pointerover", {"pointerType": "mouse"})
    assert hostile[0] in page.locator(f"{ui.INSIGHTS} .i-tip .tn").text_content()
    assert page.locator(f"{ui.INSIGHTS} img").count() == 0


WORK = f"{ui.INSIGHTS} [data-id=work]"
LIGHT = f"{WORK} .i-fl path"


def test_lines_join_plain_names_and_follow_the_spend(page):
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/ledger/breakdown") as response:
        open_insights(page)
    data = response.value.json()
    pick_metric(page, "cost")
    # Names sit on the panel itself: nothing visible is drawn behind them.
    assert page.locator(f"{WORK} .lb rect").evaluate_all(
        "els => els.length && els.every(e => { const s = getComputedStyle(e); return [s.fill, s.stroke].every(c => c === 'none' || c === 'rgba(0, 0, 0, 0)'); })")
    names = page.locator(f"{WORK} .lb").evaluate_all("els => els.map(e => e.dataset.s)")
    lines = page.locator(f"{WORK} g[data-s^='r:']").evaluate_all(
        "els => els.map(e => ({pair: e.dataset.s.slice(2), width: +e.querySelector('.gh').getAttribute('stroke-width')}))")
    assert lines and all({f"m:{line['pair'].split('|')[0]}", f"k:{line['pair'].split('|')[1]}"} <= set(names) for line in lines)
    at = {name: i for i, name in enumerate(data["columns"])}
    spend = {}
    for row in data["rows"]:
        pair = (row[at["model"]], row[at["kind"]])
        spend[pair] = spend.get(pair, 0) + sum(row[at[part]] or 0 for part in ("costOut", "costNew", "costRead"))
    widths = [line["width"] for line in lines]
    # Drawn smallest first, and the thickest line is the largest flow.
    assert widths == sorted(widths) and widths[-1] == 3 and min(widths) >= .9
    assert len(lines) <= sum(value > 0 for value in spend.values())


def test_results_are_figures_under_named_columns_and_the_head_says_what_reviews_found(page):
    jobs = []

    def keep(data):
        at = {name: i for i, name in enumerate(data["jobColumns"])}
        jobs.extend({name: row[i] for name, i in at.items()} for row in data["jobs"])

    patch_breakdown(page, keep)
    open_insights(page)
    assert page.locator(f"{WORK} svg > text.x").all_text_contents() == ["Model", "Work", "Per job", "Done", "Partial", "Blocked", "Jobs with a result"]
    shown = page.locator(f"{WORK} .rs").evaluate_all("els => els.map(e => [...e.querySelectorAll('b')].map(b => +b.textContent))")
    # A review that asked for changes did its job: it counts as done, not as partial.
    asked = sum(job["high"] is not None and job["result"] == "mid" for job in jobs)
    want = [sum(job["result"] == result for job in jobs) for result in ("ok", "mid", "bad")]
    want = [want[0] + asked, want[1] - asked, want[2]]
    assert asked
    assert [sum(column) for column in zip(*shown)] == want and all(want), shown
    # Each figure ends under its column's name.
    edges = page.evaluate("""work => { const right = e => e.getBoundingClientRect().right, all = q => [...document.querySelectorAll(work + ' ' + q)];
      const names = all('svg > text.x').slice(3, 6).map(right);
      return all('.rs').flatMap(row => [...row.querySelectorAll('b')].map((b, i) => Math.abs(right(b) - names[i]))); }""", WORK)
    assert max(edges) < 1.5, edges
    head = page.locator(f"{WORK} .i-a")
    serious = sum(job["high"] or 0 for job in jobs)
    rest = head.inner_text()
    told = sum(job["high"] is not None for job in jobs)
    assert rest == f"{asked} of {told} reviews asked for changes, {serious} serious"
    lead = page.locator(f"{WORK} .lb[data-s='k:Lead']")
    lead.dispatch_event("pointerover", {"pointerType": "mouse"})
    expect(page.locator(f"{ui.INSIGHTS} .i-tip .tn")).to_have_text("Lead")
    assert head.inner_text() == rest


def test_light_runs_on_opening_pointer_and_click_and_stops_at_rest(page):
    page.emulate_media(reduced_motion="no-preference")
    open_insights(page)
    expect(page.locator(LIGHT).first).to_be_attached()
    expect(page.locator(LIGHT)).to_have_count(0, timeout=9000)
    page.locator(f"{WORK} .i-h").hover()
    expect(page.locator(LIGHT).first).to_be_attached()
    page.wait_for_timeout(4500)
    assert page.locator(LIGHT).count(), "the light keeps running while the pointer is on the panel"
    page.mouse.move(2, 2)
    expect(page.locator(LIGHT)).to_have_count(0, timeout=9000)
    click(page, '.lb[data-s="k:Review"]')
    expect(page.locator(LIGHT).first).to_be_attached()
    expect(page.locator(LIGHT)).to_have_count(0, timeout=9000)


def test_light_never_runs_under_reduced_motion(page):
    page.emulate_media(reduced_motion="reduce")
    open_insights(page)
    page.locator(f"{WORK} .i-h").hover()
    click(page, '.lb[data-s="k:Review"]')
    for _ in range(6):
        assert page.locator(LIGHT).count() == 0
        page.wait_for_timeout(150)


LABELS = f"{ui.INSIGHTS} .i-px div"


def test_the_page_is_loading_until_history_arrives(page):
    held = []
    page.route("**/api/ledger/breakdown?*", lambda route: held.append(route))
    page.locator(ui.OPEN).click()
    page.wait_for_function("() => document.querySelector('#dashboard-refresh')?.getAttribute('aria-busy') !== 'true'")
    expect(page.locator(f"{PAGE}.loading [data-id=work]")).to_have_count(1)
    held.pop().continue_()
    wait_loaded(page)
    expect(page.locator(f"{WORK} .lb").first).to_be_attached()


def test_data_landing_during_the_opening_does_not_end_it(page):
    page.emulate_media(reduced_motion="no-preference")
    held = []
    page.route("**/api/insights?*", lambda route: held.append(route))
    page.locator(ui.OPEN).click()
    expect(page.locator(f"{PAGE}:not(.loading) [data-id=work]")).to_have_count(1)
    held.pop().continue_()
    page.wait_for_function("() => document.querySelector('#dashboard-refresh')?.getAttribute('aria-busy') !== 'true'")
    running = page.evaluate("""() => document.getAnimations().filter(a => a.effect?.target?.closest('.iw')
      && a.playState === 'running').length""")
    assert running > 10, running
    expect(page.locator(LIGHT).first).to_be_attached()


def test_a_refresh_with_the_same_figures_keeps_the_page_and_its_light(page):
    page.emulate_media(reduced_motion="no-preference")
    seen = []

    def stamped(route):
        data = route.fetch().json()
        seen.append(1)
        data["rigStamp"] = len(seen)
        route.fulfill(json=data)

    ends = []

    def later(route):
        data = route.fetch().json()
        ends.append(data["previous"]["end"] + 60 * len(ends))  # the window before follows the clock
        data["previous"]["end"] = ends[-1]
        route.fulfill(json=data)

    page.route("**/api/insights?*", stamped)
    page.route("**/api/ledger/breakdown?*", later)
    open_insights(page)
    page.locator(f"{WORK} .i-h").hover()
    expect(page.locator(LIGHT).first).to_be_attached()
    page.evaluate("() => { window.__drawn = document.querySelector('#dashboard-insights .iw'); }")
    before, reads = len(seen), len(ends)
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/ledger/breakdown") as response:
        page.locator("#dashboard-refresh").dispatch_event("click")
    response.value.finished()
    page.wait_for_function("() => document.querySelector('#dashboard-refresh')?.getAttribute('aria-busy') !== 'true'")
    page.wait_for_timeout(300)  # the page takes the ledger reply in after its own request is done
    assert len(seen) > before and len(ends) > reads
    assert page.evaluate("() => window.__drawn === document.querySelector('#dashboard-insights .iw')")
    assert page.locator(LIGHT).count()


def test_leaving_for_settings_stops_the_light(page):
    page.emulate_media(reduced_motion="no-preference")
    open_insights(page)
    page.locator(f"{WORK} .i-h").hover()
    expect(page.locator(LIGHT).first).to_be_attached()
    page.locator("#dashboard-tab-settings").click()
    expect(page.locator(LIGHT)).to_have_count(0)


@pytest.mark.parametrize("width", [720, 480, 360])
def test_cost_part_labels_follow_their_segment_without_overlapping(page, width):
    page.set_viewport_size({"width": width, "height": 608})
    open_insights(page)
    pick_metric(page, "cost")
    shown = page.locator(LABELS).evaluate_all("""els => els.map(e => {
      const span = e.firstElementChild, box = span.getBoundingClientRect(), own = e.getBoundingClientRect();
      return {size: parseFloat(getComputedStyle(span).fontSize), text: span.innerText, left: box.left, right: box.right,
              own: [own.left, own.right], hidden: getComputedStyle(span).visibility === 'hidden'};
    })""")
    assert len(shown) == 3
    # A label may run on a little over the next bar, but it stays over most of its own and clear of the other labels.
    for label in shown:
        assert label["size"] == 12, shown
        over = max(label["own"][0] - label["left"], label["right"] - label["own"][1])
        assert label["hidden"] or over <= 12, shown
    seen = [label for label in shown if not label["hidden"]]
    assert all(b["left"] - a["right"] >= 7 for a, b in zip(seen, seen[1:])), shown
    assert seen[0]["left"] >= shown[0]["own"][0] - .5 and seen[-1]["right"] <= shown[2]["own"][1] + .5, shown
    if width == 720:
        assert "of cost" in shown[0]["text"], shown


def test_a_narrow_page_still_names_every_cost_part(page):
    page.set_viewport_size({"width": 720, "height": 608})
    open_insights(page)
    pick_metric(page, "cost")
    page.add_style_tag(content="#dashboard-view:not([hidden]){width:360px!important;min-width:0!important;max-width:360px!important}")
    expect(page.locator(f"{PAGE}.nar")).to_have_count(1)
    texts = page.locator(LABELS).all_inner_texts()
    assert [text.split()[0] for text in texts] == ["Output", "New", "Cached"], texts
    assert [" ".join(text.split()[:-1]) for text in texts] == ["Output", "New input", "Cached"], texts


def test_the_time_grid_key_follows_the_metric_and_the_page_still_fits(page):
    page.set_viewport_size({"width": 720, "height": 608})
    open_insights(page)
    for metric, words in (("cost", "Brighter = more spent"), ("tokens", "Brighter = more tokens")):
        pick_metric(page, metric)
        expect(page.locator(f"{ui.INSIGHTS} [data-id=days] text.key")).to_have_text(words)
        head = page.locator(f"{ui.INSIGHTS} [data-id=chats] .i-a")
        expect(head).to_have_text("")
        assert head.evaluate("e => e.scrollWidth <= e.clientWidth"), metric
        assert page.locator(ui.INSIGHTS).evaluate("e => e.scrollHeight <= e.clientHeight"), metric


@pytest.mark.parametrize("lines", [1, 2])
def test_the_haiku_line_is_clear_of_the_fade_and_a_sixth_chat_peeks_in(page, lines):
    def only_haiku(data):
        at = {name: i for i, name in enumerate(data["columns"])}
        for row in data["rows"]:
            if data["models"][row[at["model"]]][0] == "Codex":
                row[at["extra"]] = 0

    if lines == 1:
        patch_breakdown(page, only_haiku)
    page.set_viewport_size({"width": 720, "height": 608})
    open_insights(page)
    pick_metric(page, "cost")
    expect(page.locator(f"{WORK} .hp")).to_have_count(lines)
    if lines == 2:  # more than fits: the list scrolls, and its end is clear
        page.locator(f"{WORK} .sc[data-sc=flow]").evaluate("e => { e.scrollTop = e.scrollHeight; }")
    room = page.evaluate("""() => { const q = s => document.querySelector('#dashboard-insights ' + s);
      const flow = q('.sc[data-sc=flow]').getBoundingClientRect(), chats = q('.sc[data-sc=chats]').getBoundingClientRect();
      return {haiku: flow.bottom - 8 - Math.max(...[...document.querySelectorAll('#dashboard-insights .hp')].filter(e => e.textContent).map(e => e.getBoundingClientRect().bottom)),
              sixth: chats.bottom - document.querySelectorAll('#dashboard-insights .li')[5].getBoundingClientRect().top}; }""")
    assert room["haiku"] >= 0, room  # the 8 px fade starts below the words
    assert room["sixth"] >= 14, room


# Everything on the page except the tooltip: what the pointer must leave alone.
PAGE_STATE = """() => { const page = document.querySelector('#dashboard-insights .iw').cloneNode(true);
  page.querySelector('.i-tip').remove(); page.querySelectorAll('.i-fl').forEach(e => e.replaceChildren());
  return page.innerHTML; }"""
CHIPS = f"{ui.INSIGHTS} .i-chip"
TIPBOX = f"{ui.INSIGHTS} .i-tip"


def settle(page):
    page.emulate_media(reduced_motion="reduce")
    open_insights(page)
    pick_metric(page, "cost")


@pytest.mark.parametrize("kept", [False, True])
def test_hover_and_focus_change_only_the_tooltip(page, kept):
    settle(page)
    if kept:
        click(page, '.lb[data-s="m:Opus 5.6"]')
    before = page.evaluate(PAGE_STATE)
    for selection in SELECTIONS:
        item = page.locator(f"{ui.INSIGHTS} {selection}").first
        item.dispatch_event("pointerover", {"pointerType": "mouse"})
        page.wait_for_timeout(120)
        # Filtered to Opus, Codex reads "Codex none", which leaves a tooltip nothing to add.
        if kept and '"p:"' in selection:
            expect(page.locator(TIPBOX)).to_be_hidden()
        else:
            expect(page.locator(TIPBOX)).to_be_visible()
        assert page.evaluate(PAGE_STATE) == before, selection
    page.locator(f"{ui.INSIGHTS} .i-hero").dispatch_event("pointerover", {"pointerType": "mouse"})
    expect(page.locator(TIPBOX)).to_be_hidden()
    page.mouse.move(2, 2)  # a resting pointer would take the tooltip back
    page.locator(f'{ui.INSIGHTS} [data-id=days] [data-s="b:0"]').focus()
    plain = lambda: re.sub(r' tabindex="-?\d"', "", page.evaluate(PAGE_STATE))
    before = plain()
    page.keyboard.press("ArrowRight")  # keyboard focus: the same rule as the pointer
    name = page.evaluate("document.activeElement.getAttribute('aria-label')")
    expect(page.locator(f"{TIPBOX} .tn")).to_have_text(name)
    assert plain() == before
    page.keyboard.press("Enter")
    expect(page.locator(CHIPS)).to_have_count(2 if kept else 1)


def test_the_tooltip_stays_on_the_page(page):
    settle(page)
    for selection in SELECTIONS:
        item = page.locator(f"{ui.INSIGHTS} {selection}")
        for one in (item.first, item.last):
            # A pointer only reaches a row that is in view; a scroll hides the tooltip, so let it settle first.
            one.scroll_into_view_if_needed()
            page.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
            one.dispatch_event("pointerover", {"pointerType": "mouse"})
            assert page.evaluate("""() => { const a = document.querySelector('#dashboard-insights .i-tip').getBoundingClientRect(),
              b = document.querySelector('#dashboard-insights .iw').getBoundingClientRect();
              return a.left >= b.left - 1 && a.right <= b.right + 1 && a.top >= b.top - 1 && a.bottom <= b.bottom + 1; }"""), selection


def test_selections_add_within_a_type_narrow_across_and_come_off_one_at_a_time(page):
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/ledger/breakdown") as response:
        settle(page)
    data = response.value.json()
    model = lambda row: data["models"][row["model"]][1]
    review = data["kinds"].index("review")
    opus, sonnet = "claude-opus-5-6", "claude-sonnet-5-6"
    assert {opus, sonnet} <= {name for _, name in data["models"]}
    hero = page.locator(HERO_VALUE)
    click(page, '.lb[data-s="m:Opus 5.6"]')
    expect(hero).to_have_text(shown(cost_of(data, lambda row: model(row) == opus)))
    click(page, '.lb[data-s="m:Sonnet 5.6"]')
    expect(hero).to_have_text(shown(cost_of(data, lambda row: model(row) in (opus, sonnet))))
    expect(page.locator(CHIPS)).to_have_text(["Opus 5.6", "Sonnet 5.6"])
    click(page, '.lb[data-s="k:Review"]')
    expect(hero).to_have_text(shown(cost_of(data, lambda row: model(row) in (opus, sonnet) and row["kind"] == review)))
    expect(page.locator(f"{ui.INSIGHTS} .i-hl .nm em")).to_have_text(["or", "only"])
    # Clicking a selected item removes it; so does its chip.
    click(page, '.lb[data-s="m:Sonnet 5.6"]')
    expect(hero).to_have_text(shown(cost_of(data, lambda row: model(row) == opus and row["kind"] == review)))
    page.locator(CHIPS).filter(has_text="Opus 5.6").click()
    expect(hero).to_have_text(shown(cost_of(data, lambda row: row["kind"] == review)))
    expect(page.locator(CHIPS)).to_have_text(["Review"])
    clear = page.locator(SHOW_ALL)
    expect(clear).to_have_text("Clear")
    assert clear.bounding_box()["height"] >= 24 and clear.bounding_box()["width"] < 60
    clear.click()
    expect(page.locator(CHIPS)).to_have_count(0)
    expect(hero).to_have_text(shown(cost_of(data)))


def test_a_combination_with_nothing_in_it_says_so(page):
    settle(page)
    click(page, '.i-pv [data-s="p:Codex"]')
    click(page, '.lb[data-s="m:Opus 5.6"]')
    expect(page.locator(HERO_VALUE)).to_have_text("No match")
    expect(page.locator(f"{ui.INSIGHTS} .i-hl")).to_contain_text("No usage has all of these")
    expect(page.locator(f"{ui.INSIGHTS} .i-a")).to_have_text(["Nothing", "Nothing", "Nothing"])
    expect(page.locator(CHIPS)).to_have_count(2)
    page.keyboard.press("Escape")
    expect(page.locator(HERO_VALUE)).to_contain_text("$")


def test_a_reload_keeps_selections_and_drops_one_that_has_gone(page):
    gone = []

    def change(data):
        if not gone:
            return
        at = {name: i for i, name in enumerate(data["columns"])}
        data["rows"] = [row for row in data["rows"] if data["models"][row[at["model"]]][1] != "claude-sonnet-5-6"]

    patch_breakdown(page, change)
    settle(page)
    for selection in ('.lb[data-s="m:Opus 5.6"]', '.lb[data-s="m:Sonnet 5.6"]', '.lb[data-s="k:Review"]'):
        click(page, selection)

    def reload():
        with page.expect_response(lambda r: urlsplit(r.url).path == "/api/ledger/breakdown"):
            page.locator("#dashboard-refresh").dispatch_event("click")
        wait_loaded(page)

    reload()
    expect(page.locator(CHIPS)).to_have_text(["Opus 5.6", "Sonnet 5.6", "Review"])
    gone.append(1)
    reload()
    expect(page.locator(CHIPS)).to_have_text(["Opus 5.6", "Review"])


@pytest.mark.parametrize("name", ["chats", "flow"])
def test_a_whole_list_is_reached_by_wheel_and_keyboard(page, name):
    patch_breakdown(page, many_models)
    settle(page)
    box = page.locator(f"{ui.INSIGHTS} .sc[data-sc={name}]")
    assert box.evaluate("e => e.scrollHeight > e.clientHeight + 20 && e.offsetWidth === e.clientWidth && getComputedStyle(e).scrollbarWidth === 'none'")
    ends = """e => { const v = e.getBoundingClientRect(), of = q => [...e.querySelectorAll(q)].pop()?.getBoundingClientRect().bottom - v.bottom;
      return e.dataset.sc === 'chats' ? [of('.li')] : [of('.lb[data-s^="m:"]'), of('.lb[data-s^="k:"]')]; }"""
    assert max(box.evaluate(ends)) > 20
    box.hover()
    expect(page.locator(TIPBOX)).to_be_visible()
    page.mouse.wheel(0, 5000)
    expect(box).to_have_class(re.compile(r"\bend\b"))
    assert all(-20 < end <= 1 for end in box.evaluate(ends)), "each side ends with the scroll"
    page.mouse.move(2, 2)
    box.evaluate("e => { e.scrollTop = 0; }")
    expect(box).not_to_have_class(re.compile(r"\bend\b"))
    items = box.locator("[data-s]:not(.rs)")
    count = items.count()
    items.first.focus()
    for step in range(1, count):
        page.keyboard.press("ArrowDown")
        seen = page.evaluate("""() => { const e = document.activeElement, box = e.closest('.sc'), a = box.getBoundingClientRect(), b = e.getBoundingClientRect();
          return {s: e.dataset.s, top: b.top - a.top, bottom: a.bottom - (box.classList.contains('end') ? 0 : 12) - b.bottom}; }""")
        assert seen["s"] == items.nth(step).get_attribute("data-s")
        assert seen["s"].startswith("r:") or (seen["top"] >= -1 and seen["bottom"] >= -1), seen
    assert box.evaluate("e => e.classList.contains('end')")
    page.wait_for_timeout(100)
    expect(page.locator(TIPBOX)).to_be_visible()
    assert not page.evaluate(OVERFLOW)


def test_lines_stay_with_their_rows_while_scrolling(page):
    patch_breakdown(page, many_models)
    settle(page)
    box = page.locator(f"{WORK} .sc")
    off = """e => { const mid = s => { const r = [...e.querySelectorAll('.lb')].find(x => x.dataset.s === s).querySelector('.hit').getBoundingClientRect(); return [r.top - 1, r.bottom + 1]; };
      const bad = [], top = e.querySelector('svg').getBoundingClientRect().top;
      for (const g of e.querySelectorAll('g[data-s^="r:"]')) { const [m, k] = g.dataset.s.slice(2).split('|'), n = g.querySelector('.rb').getAttribute('d').match(/[\\d.]+/g).map(Number);
        for (const [y, s] of [[n[1], 'm:' + m], [n[7], 'k:' + k]]) { const [a, b] = mid(s); if (top + y < a || top + y > b) bad.push(s); } }
      for (const r of e.querySelectorAll('.rs')) { const [a, b] = mid(r.dataset.s), c = r.getBoundingClientRect(); if (c.top < a - 1 || c.top > b) bad.push('rs ' + r.dataset.s); }
      return bad; }"""
    assert box.evaluate(off) == []
    for part in (.4, 1):
        box.evaluate("(e, part) => { e.scrollTop = (e.scrollHeight - e.clientHeight) * part; }", part)
        page.wait_for_timeout(100)
        assert box.evaluate(off) == []


def test_a_refresh_keeps_the_scroll_and_another_range_starts_at_the_top(page):
    grown = []
    def change(data):
        many_models(data)
        if grown:
            data["rows"].append(list(data["rows"][0]))

    patch_breakdown(page, change)
    settle(page)
    tops = lambda: page.locator(f"{ui.INSIGHTS} .sc").evaluate_all("els => els.map(e => Math.round(e.scrollTop))")
    scroll = lambda: page.locator(f"{ui.INSIGHTS} .sc").evaluate_all("els => els.forEach(e => { e.scrollTop = 40; })")
    scroll()
    grown.append(1)
    total = page.locator(HERO_VALUE).inner_text()
    page.locator("#dashboard-refresh").dispatch_event("click")
    expect(page.locator(HERO_VALUE)).not_to_have_text(total)
    assert tops() == [40, 40]
    pick_metric(page, "tokens")
    assert tops() == [0, 0]
    scroll()
    pick_range(page, "7d")
    assert tops() == [0, 0]


def test_the_page_itself_does_not_scroll_at_its_usual_size(page):
    page.set_viewport_size({"width": 720, "height": 608})
    open_insights(page)
    pick_range(page, "30d")
    for metric in ("tokens", "cost"):
        pick_metric(page, metric)
        assert page.locator(ui.INSIGHTS).evaluate("e => e.scrollHeight - e.clientHeight") <= 0


# The sample's amounts follow the clock, and wider ones once ran past the row on GitHub only. So two totals are set here:
# one in wide digits, and one whose share of a selection ("$9.84") is longer than itself ("$12").
@pytest.mark.parametrize("width,total", ((720, None), (360, None), (360, 44444), (360, 12)))
def test_what_long_prompts_added_has_its_own_line(page, width, total):
    if total:
        def set_total(data):
            model, extra, *costs = map(data["columns"].index, ("model", "extra", "costOut", "costNew", "costRead"))
            for each in {row[model] for row in data["rows"] if row[extra]}:
                rows = [row for row in data["rows"] if row[model] == each]
                times = total * 1e6 / sum(row[extra] or 0 for row in rows)
                for row in rows:
                    for part in (extra, *costs):
                        row[part] = row[part] and row[part] * times
        patch_breakdown(page, set_total)
    if width == 360:
        page.add_style_tag(content="#dashboard-view:not([hidden]){width:360px!important;min-width:0!important;max-width:360px!important}")
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/ledger/breakdown") as response:
        settle(page)
    data = response.value.json()
    at = {name: i for i, name in enumerate(data["columns"])}

    def said(model, kind=None):
        return sum(row[at["extra"]] or 0 for row in data["rows"] if data["models"][row[at["model"]]][1] == model
                   and kind in (None, data["kinds"][row[at["kind"]]])) / 1e6

    def wanted(value, over):
        words = shown(value)
        return f"{words} extra over {over}" if value >= .005 else ""

    lines = {"Haiku 5.5": ("claude-haiku-5-5", "100K"), "GPT-6.1 Terra": ("gpt-6.1-terra", "272K")}
    assert {name for name, (model, _) in lines.items() if said(model)} == set(lines), "the sample has both"
    expect(page.locator(f"{WORK} .hp")).to_have_count(len(lines))

    def check(kind=None):
        for name, (model, over) in lines.items():
            line = page.locator(f"{WORK} .lb[data-s='m:{name}'] .hp")
            assert (line.text_content() or "").replace("+", "") == wanted(said(model, kind), over), name

    check()
    for name, (_, over) in lines.items():
        assert "long prompts cost more" in hover_tip(page, f"m:{name}")
        expect(page.locator(f"{WORK} .lb[data-s='m:{name}']")).to_have_attribute("aria-label", re.compile(f"of it extra, for prompts over {over} tokens"))
    # Each line sits under its own amount, inside its row and clear of the next name.
    find = ("""() => { const rows = [...document.querySelectorAll('#dashboard-insights .lb[data-s^="m:"]')];
      const box = (row, part) => row?.querySelector(part)?.getBoundingClientRect();
      return rows.map((row, i) => { const line = box(row, '.hp'), hit = box(row, '.hit'), next = box(rows[i + 1], '.nn');
        return line && {name: row.dataset.s, past: line.right - hit.right, under: line.top - box(row, '.v').bottom, over: next ? line.bottom - next.top : null}; }).filter(Boolean); }""")

    def placed():
        places = page.evaluate(find)
        for at_row in places:
            assert at_row["past"] <= 1 and at_row["under"] >= -4 and (at_row["over"] is None or at_row["over"] <= 1), places

    placed()
    click(page, '.lb[data-s="k:Review"]')
    check("review")
    placed()
    # A part of the price can't be split into its extra, so none is said.
    click(page, '.lb[data-s="k:Review"]')
    click(page, '[data-s="x:0"]')
    assert not "".join(page.locator(f"{WORK} .hp").all_text_contents())


def test_the_extra_is_for_the_cost_view_only(page):
    settle(page)
    assert page.locator(f"{WORK} .hp").count()
    pick_metric(page, "tokens")
    expect(page.locator(f"{WORK} .hp")).to_have_count(0)
    assert "long prompts" not in hover_tip(page, "m:Haiku 5.5")


def test_a_model_without_extra_has_no_line(page):
    def short(data):
        at = data["columns"].index("extra")
        for row in data["rows"]:
            row[at] = 0

    patch_breakdown(page, short)
    settle(page)
    expect(page.locator(f"{WORK} .lb[data-s='m:Haiku 5.5']")).to_have_count(1)
    expect(page.locator(f"{WORK} .hp")).to_have_count(0)


@pytest.mark.parametrize("range_name", ["24h", "7d", "30d"])
@pytest.mark.parametrize("times", [1, 14])
def test_a_large_reread_part_is_drawn_shorter_and_said(page, range_name, times):
    seen = {}

    def change(data):
        at = data["columns"].index("costRead")
        for row in data["rows"]:
            if row[at] is not None:
                row[at] *= times
        seen[data["range"]["name"]] = data

    patch_breakdown(page, change)
    settle(page)
    pick_range(page, range_name)
    data = seen[range_name]
    at = {name: i for i, name in enumerate(data["columns"])}
    parts = [sum(row[at[c]] or 0 for row in data["rows"]) for c in ("costOut", "costNew", "costRead")]
    share = parts[2] / sum(parts)
    assert (share > .5) == (times > 1), share
    widths = page.locator(f"{ui.INSIGHTS} .i-sp2 i").evaluate_all("els => els.map(e => e.getBoundingClientRect().width)")
    drawn = widths[2] / sum(widths)
    assert abs(drawn - min(share, .5)) < .02, (drawn, share)
    assert abs(widths[0] / widths[1] - parts[0] / parts[1]) < .05, widths
    printed = [int(text.rstrip("%")) for text in page.locator(f"{ui.INSIGHTS} .i-px b").all_inner_texts()]
    assert sum(printed) == 100 and abs(printed[2] - share * 100) <= 1, printed
    expect(page.locator(f"{ui.INSIGHTS} .i-sp2 .brk")).to_have_count(1 if times > 1 else 0)
    expect(page.locator(f"{ui.INSIGHTS} .i-px .sh")).to_have_count(1 if times > 1 else 0)
    assert not page.evaluate(OVERFLOW)


def agents_of(data, kind, keep=lambda model: True):
    k = data["kinds"].index(kind)
    ids = {agent for agent, _, model, got, *_ in data["agents"] if got == k and keep(data["models"][model][1])}
    return f"{len(ids)} {'chat' if kind == 'lead' else 'agent'}{'' if len(ids) == 1 else 's'}"


def test_each_kind_of_work_says_how_many_agents_did_it(page):
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/ledger/breakdown") as response:
        settle(page)
    data = response.value.json()
    lead, review = (page.locator(f"{WORK} .lb[data-s='k:{name}']") for name in ("Lead", "Review"))
    expect(lead.locator(".ct")).to_have_text(agents_of(data, "lead"))
    expect(review.locator(".ct")).to_have_text(agents_of(data, "review"))
    assert review.locator(".ct").evaluate("e => parseFloat(getComputedStyle(e).fontSize)") >= 12
    click(page, '.lb[data-s="m:Opus 5.6"]')
    opus = agents_of(data, "review", lambda model: model == "claude-opus-5-6")
    expect(review.locator(".ct")).to_have_text(opus)
    expect(review).to_have_attribute("aria-label", re.compile(f"^Review, {opus}"))
    # The row already says the count, so its tooltip does not say it again.
    review.dispatch_event("pointerover", {"pointerType": "mouse"})
    expect(page.locator(TIPBOX)).to_contain_text("Review")
    expect(page.locator(TIPBOX)).not_to_contain_text("agent")
    # A part of an answer has no count.
    click(page, '.i-px [data-s="x:0"]')
    expect(review.locator(".ct")).to_have_text("")
    expect(review).to_have_attribute("aria-label", re.compile(r"^Review, (\S+ per finished job, )?\d+ finished, \d+ not(, \d+ no result)?$"))


def test_a_response_without_agents_shows_no_count(page):
    patch_breakdown(page, lambda data: data.pop("agents"))
    settle(page)
    expect(page.locator(f"{WORK} .lb[data-s='k:Review']")).to_have_count(1)
    expect(page.locator(f"{WORK} .ct")).to_have_count(0)


@pytest.mark.parametrize("width", [720, 360])
def test_the_history_line_is_quiet_focusable_and_explains_what_is_missing(page, width):
    def lasting(data):
        data["coverage"].update(status="partial", gapCount=6, unknownUsageRecords=13)

    patch_breakdown(page, lasting)
    open_insights(page)
    if width == 360:
        page.add_style_tag(content="#dashboard-view:not([hidden]){width:360px!important;min-width:0!important;max-width:360px!important}")
        expect(page.locator(f"{PAGE}.nar")).to_have_count(1)
    line = page.locator(f"{ui.INSIGHTS} .i-hist")
    expect(line).to_contain_text(re.compile(r"^History to .*, some missing"))
    assert line.evaluate("""e => { const a = e.getBoundingClientRect(), b = e.closest('.i-note').getBoundingClientRect(),
      range = document.createRange(); range.selectNodeContents(e.firstChild);
      return !e.closest('[role=status]') && range.getBoundingClientRect().right <= b.right + 1 && a.width > 0; }"""), "not clipped"
    expect(page.locator(TIPBOX)).to_be_hidden()
    page.keyboard.press("Shift")  # focus from here on counts as keyboard focus
    line.focus()
    expect(page.locator(TIPBOX)).to_contain_text("6 gaps")
    expect(page.locator(TIPBOX)).to_contain_text("13 turns without usage")
    assert not page.evaluate(OVERFLOW)


def hover_tip(page, selection):
    page.locator(f"{ui.INSIGHTS} [data-s='{selection}']").first.dispatch_event("pointerover", {"pointerType": "mouse"})
    return page.locator(TIPBOX).inner_text()


def test_a_chats_extra_follows_the_selections(page):
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/ledger/breakdown") as response:
        settle(page)
    data = response.value.json()
    at = {name: i for i, name in enumerate(data["columns"])}

    def extra(chat, model=None):
        return sum(row[at["extra"]] or 0 for row in data["rows"] if data["chats"][row[at["chat"]]]["id"] == chat
                   and model in (None, data["models"][row[at["model"]]][1])) / 1e6

    listed = page.locator(".li[data-s^='c:']").evaluate_all("els => els.map(e => e.dataset.s)")
    chats = {s: chat["id"] for s in listed for chat in data["chats"] if chat["id"] and chat["id"] in s}
    checked = 0
    for name, model in ((None, None), ("Haiku 5.5", "claude-haiku-5-5"), ("Opus 5.6", "claude-opus-5-6")):
        if name:
            click(page, f'.lb[data-s="m:{name}"]')
        for selection, chat in chats.items():
            if page.locator(f"{ui.INSIGHTS} .li[data-s='{selection}']").count() == 0:
                continue
            value, tip = extra(chat, model), hover_tip(page, selection).replace("+", "")
            said = re.search(r"(\S+) extra", tip)
            assert (said[1] if said else None) == (shown(value) if value >= .005 else None), (name, chat, tip)
            checked += bool(said)
        if name:
            click(page, f'.lb[data-s="m:{name}"]')
    assert checked


def test_a_chosen_part_counts_its_share_once(page):
    open_insights(page)
    plain = [hover_tip(page, f"x:{part}") for part in range(3)]
    click(page, '[data-s="x:0"]')
    assert [hover_tip(page, f"x:{part}") for part in range(3)] == plain


def test_a_title_without_spaces_wraps_inside_the_tooltip(page):
    patch_breakdown(page, lambda data: [chat.update(title="x" * 90) for chat in data["chats"] if chat["id"]])
    open_insights(page)
    hover_tip(page, page.locator(f'{ui.INSIGHTS} [data-s^="c:"]').first.get_attribute("data-s"))
    assert page.locator(TIPBOX).evaluate("e => e.scrollWidth <= e.clientWidth")


def test_a_kinds_results_follow_a_chosen_line(page):
    settle(page)
    # Beside a price the tooltip says how many jobs finished, of how many that ended.
    ended = r"(\d+) of (\d+) finished"
    lines = page.locator(f"{WORK} g[data-s^='r:']").evaluate_all("els => els.map(e => e.dataset.s)")
    checked = 0
    for line in lines:
        kind = "k:" + line.split("|")[1]
        if kind in ("k:~", "k:Lead"):
            continue
        whole = re.search(ended, hover_tip(page, kind))
        page.locator(f"{WORK} g[data-s='{line}']").dispatch_event("click")
        expect(page.locator(CHIPS)).to_have_count(1)
        part, alone = re.search(ended, hover_tip(page, kind)), sum(1 for other in lines if other.endswith("|" + line.split("|")[1])) == 1
        if whole and not alone:
            assert not part or all(int(part[i]) <= int(whole[i]) for i in (1, 2)), (line, whole[0], part[0])
            checked += not part or part[0] != whole[0]
        page.locator(CHIPS).first.dispatch_event("click")
        expect(page.locator(CHIPS)).to_have_count(0)
    assert checked


def test_a_provider_with_only_unpriced_usage_chosen_says_unpriced(page):
    def unprice(data):
        at = {name: i for i, name in enumerate(data["columns"])}
        for row in data["rows"]:
            if data["models"][row[at["model"]]][1] == "claude-sonnet-5-6":
                row[at["costOut"]] = row[at["costNew"]] = row[at["costRead"]] = None
                row[at["flags"]] = 1

    patch_breakdown(page, unprice)
    settle(page)
    click(page, '.lb[data-s="m:Sonnet 5.6"]')
    expect(page.locator(f"{ui.INSIGHTS} .i-pv [data-s='p:Claude'] b")).to_have_text("unpriced")
    expect(page.locator(f"{ui.INSIGHTS} .i-pv [data-s='p:Codex'] b")).to_have_text("none")


def test_an_unpriced_provider_stays_unpriced_with_a_token_part_chosen(page):
    def unprice(data):
        at = {name: i for i, name in enumerate(data["columns"])}
        for row in data["rows"]:
            if data["models"][row[at["model"]]][0] == "Claude":
                row[at["costOut"]] = row[at["costNew"]] = row[at["costRead"]] = None
                row[at["flags"]] = 1

    patch_breakdown(page, unprice)
    settle(page)
    click(page, '.i-px [data-s="x:0"]')
    expect(page.locator(f"{ui.INSIGHTS} .i-pv [data-s='p:Claude'] b")).to_have_text("unpriced")


def test_the_multiple_names_the_plan_it_counted_when_another_has_no_price(page):
    def only_claude(data):
        at = data["columns"].index("model")
        data["rows"] = [row for row in data["rows"] if data["models"][row[at]][0] == "Claude"]
        data["coverage"].update(status="partial", gapCount=6)

    page.evaluate("() => localStorage.setItem('branchglancePlanPrice.Claude', '20')")
    patch_breakdown(page, only_claude)
    settle(page)
    expect(page.locator(f"{ui.INSIGHTS} .i-hl .xp")).to_have_text(re.compile(r"^at least [\d,]+× your Claude plan$"))


def test_a_chosen_midnight_hour_never_turns_into_its_day(browser, server):
    from conftest import _rig_context
    used = f"{ui.INSIGHTS} [data-id=days] g[data-s^='b:']:has(.gh rect:not([height='0']))"

    def last_24_hours(zone):
        context, page, errors = _rig_context(browser, server, {"width": 720, "height": 608}, timezone_id=zone)
        page.goto(server + "/runway.html?review=1&capture=tree")
        page.wait_for_function("window.__tokenTrackerTest && document.querySelector('#dashboard-open')")
        page.evaluate("() => { const t = window.__tokenTrackerTest; document.addEventListener('click', t.handleClick); document.addEventListener('keydown', t.handleKey); }")
        settle(page)
        pick_range(page, "24h")
        return context, page, errors

    # Midnight starts both an hour and a day, but which hours have usage depends on the time of day. So
    # find an hour with usage in UTC, then use the whole-hour zone where that hour is midnight.
    context, page, _ = last_24_hours("UTC")
    try:
        clock, half = page.locator(used).first.get_attribute("aria-label").split()[:2]
    finally:
        context.close()
    hour = int(clock) % 12 + (12 if half.startswith("PM") else 0)
    zone = "UTC" if not hour else f"Etc/GMT+{hour}" if hour <= 12 else f"Etc/GMT-{24 - hour}"
    context, page, errors = last_24_hours(zone)
    try:
        midnight = [s for s, name in page.locator(used).evaluate_all("els => els.map(e => [e.dataset.s, e.getAttribute('aria-label') || ''])") if name.startswith("12 AM")]
        assert midnight, zone
        page.locator(f"{ui.INSIGHTS} g[data-s='{midnight[0]}']").first.dispatch_event("click")
        expect(page.locator(CHIPS)).to_have_count(1)
        pick_range(page, "7d")
        expect(page.locator(CHIPS)).to_have_count(0)
        assert not errors, errors
    finally:
        context.close()


def test_every_model_is_listed_with_history_off_and_says_when_it_has_no_price(page):
    def unprice(route):
        data = route.fetch().json()
        claude = next(p for p in data["providers"] if p["name"] == "Claude")
        claude["models"] = claude["models"][:1] + [{"name": f"claude-extra-{i}", "tokens": 10, "apiEquivalentCost": None, "unpriced": True} for i in range(8)]
        for other in data["providers"]:
            if other is not claude:
                other["models"] = []
        route.fulfill(json=data)

    page.route("**/api/insights?*", unprice)
    page.route("**/api/ledger/breakdown?*", lambda route: route.fulfill(json={"available": False, "reason": "Usage history is off"}))
    page.locator(ui.OPEN).click()
    pick_metric(page, "cost")
    rows = page.locator(f"{ui.INSIGHTS} .i-totals > div")
    expect(rows).to_have_count(9)
    expect(rows.last.locator("b")).to_have_text("unpriced")
    box = page.locator(f"{ui.INSIGHTS} .sc[data-sc=models]")
    box.focus()
    page.keyboard.press("End")
    expect(box).to_have_class(re.compile(r"\bend\b"))


def test_a_moving_history_time_leaves_focus_on_replay(page):
    open_insights(page)
    page.emulate_media(reduced_motion="no-preference")
    pick_range(page, "7d")
    page.wait_for_load_state("networkidle")
    line = page.locator(f"{ui.INSIGHTS} .i-hist")
    expect(line).to_contain_text("History to")
    page.locator("#dashboard-replay").focus()
    page.evaluate("""() => { const d = window.TokenTrackerDashboard;
      d.state.breakdown.value.coverage.lastIngestedAt = '2026-01-01T10:07:00Z'; d.state.renderKey = ''; d.render(); }""")
    expect(line).to_contain_text("Jan 1")
    expect(page.locator("#dashboard-replay")).to_be_focused()


TIP_BOX = f"{ui.INSIGHTS} .i-tip"
PARTS = f"{ui.INSIGHTS} .i-px [data-s]"
WHOLE = "els => els.every(e => e.scrollWidth <= e.clientWidth)"


def named(data, columns, rows):
    return [dict(zip(data[columns], row)) for row in data[rows]]


def test_a_finished_job_costs_what_its_kind_spent_over_what_it_finished(page):
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/ledger/breakdown") as response:
        page.locator(ui.OPEN).click()
    wait_loaded(page)
    data = response.value.json()
    pick_metric(page, "cost")
    kind = data["kinds"].index("review")
    ended = [job for job in named(data, "jobColumns", "jobs") if job["kind"] == kind and job["end"] and job["tokens"] is not None]
    done = sum(job["end"] == "finished" for job in ended)
    want = shown(sum(job["cost"] for job in ended) / 1e6 / done)
    slot = page.locator(f"{WORK} .rs[data-s='k:Review'] .pj")
    expect(slot).to_have_text(want)
    slot.hover()
    expect(page.locator(f"{TIP_BOX} .tn")).to_have_text(f"{want} per finished job")
    expect(page.locator(f"{TIP_BOX} .t2")).to_contain_text(f"{done} finished, {len(ended) - done} not")
    assert page.locator(f"{TIP_BOX} .tn, {TIP_BOX} .t2").evaluate_all(WHOLE)


def test_many_jobs_without_a_result_are_said_beside_what_reviews_found(page):
    from fixture_server import breakdown

    seen = {}

    def answer(route):
        data = breakdown(parse_qs(urlsplit(route.request.url).query)["range"][0], "noresult")
        at, kinds = {name: i for i, name in enumerate(data["jobColumns"])}, data["kinds"]
        # Nothing of this kind has finished yet, and one job is a lead, which never reports a result.
        research = [job for job in data["jobs"] if job[at["kind"]] == kinds.index("research")]
        for job in research[1:]:
            job[at["result"]] = job[at["end"]] = None
        research[0][at["result"]], research[0][at["end"]] = "bad", "unfinished"
        extra = list(research[1])
        extra[at["kind"]] = kinds.index("lead")
        data["jobs"].append(extra)
        seen["none"] = sum(job[at["end"]] is None for job in data["jobs"]) - 1
        seen["research"] = len(research) - 1
        seen["asked"] = sum(job[at["high"]] is not None and job[at["result"]] == "mid" for job in data["jobs"])
        seen["told"] = sum(job[at["high"]] is not None for job in data["jobs"])
        seen["serious"] = sum(job[at["high"]] or 0 for job in data["jobs"])
        route.fulfill(json=data)

    page.route("**/api/ledger/breakdown?*", answer)
    open_insights(page)
    assert seen["research"] and seen["none"] > seen["research"] and seen["serious"], seen
    head = page.locator(f"{WORK} .i-a")
    expect(head).to_have_text(f"{seen['asked']} of {seen['told']} reviews want changes, {seen['serious']} serious, {seen['none']} jobs have no result")
    assert head.evaluate("e => e.scrollWidth <= e.clientWidth")
    expect(page.locator(f"{WORK} .pj.part")).to_have_count(1)
    expect(page.locator(f"{WORK} .rs[data-s='k:Research'] .pj")).to_have_text("")
    for spot in (f"{WORK} [data-i=open-jobs]", f"{WORK} .pj.part"):
        page.locator(spot).hover()
        expect(page.locator(f"{TIP_BOX} .t2")).to_be_visible()
        assert page.locator(f"{TIP_BOX} .tn, {TIP_BOX} .t2").evaluate_all(WHOLE), spot
    # The pointer stays on a price that is emptied at the end: its tooltip goes, and the page has no error (checked by the fixture).
    page.locator(f"{WORK} .lb[data-s='k:Research']").dispatch_event("click")
    expect(head).to_have_text(f"{seen['research']} jobs have no result")
    # The other kinds keep their results beside the chosen one; a single day leaves too few for a price.
    expect(page.locator(TIP_BOX)).to_contain_text("per finished job")
    page.locator(f"{ui.INSIGHTS} [data-id=days] g[data-s='b:20']").dispatch_event("click")
    expect(page.locator(TIP_BOX)).not_to_contain_text("per finished job")


def test_jobs_without_a_result_are_said_when_none_has_one(page):
    seen = {}

    def unfinished(data):
        at = {name: i for i, name in enumerate(data["jobColumns"])}
        for job in data["jobs"]:
            for name in ("result", "end", "high", "medium", "low"):
                job[at[name]] = None
        seen["jobs"] = len(data["jobs"])

    patch_breakdown(page, unfinished)
    open_insights(page)
    note = page.locator(f"{WORK} [data-i=open-jobs]")
    expect(note).to_have_text(f"{seen['jobs']} jobs have no result")
    note.hover()
    assert page.locator(f"{TIP_BOX} .tn, {TIP_BOX} .t2").evaluate_all(WHOLE)


def test_breaks_stay_visible_and_say_when_their_price_is_a_floor(page):
    def mostly_output(data):
        at = {name: i for i, name in enumerate(data["columns"])}
        for row in data["rows"]:
            if row[at["costOut"]] is not None:
                row[at["costOut"]] *= 40
            row[at["flags"]] |= 2

    patch_breakdown(page, mostly_output)
    open_insights(page)
    pick_metric(page, "cost")
    hover_tip(page, "x:1")
    expect(page.locator(f"{TIP_BOX} .t2")).to_have_text(re.compile(r"^\$[\d,.]+\+ after breaks over 1h$"))
    assert page.locator(f"{TIP_BOX} .tn, {TIP_BOX} .t2").evaluate_all(WHOLE)


def test_large_review_counts_fit_beside_jobs_without_a_result(page):
    def crowd(data):
        at, review = {name: i for i, name in enumerate(data["jobColumns"])}, data["kinds"].index("review")
        jobs = [job for job in data["jobs"] if job[at["kind"]] == review]
        for number, job in enumerate(jobs):
            if number % 2:
                job[at["result"]] = job[at["end"]] = job[at["high"]] = job[at["medium"]] = job[at["low"]] = None
            else:
                job[at["high"]], job[at["medium"]], job[at["low"]] = 14, 44, 58

    patch_breakdown(page, crowd)
    open_insights(page)
    click(page, '.lb[data-s="k:Review"]')
    head = page.locator(f"{WORK} .i-a")
    expect(head).to_have_text(re.compile(r"^\d+ serious, \d+ medium, \d+ minor, \d+ jobs have no result$"))
    assert head.evaluate("e => e.scrollWidth <= e.clientWidth")


def test_what_a_finished_job_cost_is_said_from_the_keyboard(page):
    open_insights(page)
    pick_metric(page, "cost")
    price = page.locator(f"{WORK} .rs[data-s='k:Build'] .pj")
    figure = price.inner_text()
    lost = re.search(r"\n(\S+ of the total went to (\d+) that didn't finish)$", price.get_attribute("data-tip"))
    build = page.locator(f"{WORK} .lb[data-s='k:Build']")
    said = re.search(re.escape(f"{figure} per finished job, ") + r"(\d+) finished, (\d+) not", build.get_attribute("aria-label"))
    done, failed = said.groups()
    assert 3 <= int(lost[2]) <= int(failed) and lost[1] in build.get_attribute("aria-label")
    page.locator(f"{WORK} [data-s][tabindex='0']").first.focus()
    for _ in range(40):
        if build.evaluate("e => e === document.activeElement"):
            break
        page.keyboard.press("ArrowDown")
    expect(build).to_be_focused()
    expect(page.locator(f"{TIP_BOX} .t2")).to_contain_text(f"{done} of {int(done) + int(failed)} finished")
    assert page.locator(f"{TIP_BOX} .tn, {TIP_BOX} .t2").evaluate_all(WHOLE)


@pytest.mark.parametrize("note", ("change", "open-jobs"))
def test_a_note_keeps_focus_when_its_figures_move(page, note):
    from fixture_server import breakdown

    grown = []

    def answer(route):
        data = breakdown(parse_qs(urlsplit(route.request.url).query)["range"][0], "noresult")
        if grown:
            for row in data["previous"]["byProvider"]:
                row[1:3] = [row[1] * 2, row[2] * 2]
            for row in data["breaks"]["rows"]:
                row[-1] += 1
                row[-2] = None if row[-2] is None else row[-2] * 2
            column = data["jobColumns"].index("end")
            next(job for job in data["jobs"] if job[column] and job[3] == data["kinds"].index("build"))[column] = None
        route.fulfill(json=data)

    page.route("**/api/ledger/breakdown?*", answer)
    open_insights(page)
    spot = page.locator(f"{ui.INSIGHTS} [data-i={note}]")
    before = spot.inner_text() + spot.get_attribute("data-tip")
    spot.focus()
    # A repaint of the same data, then new data with other words in the note.
    page.evaluate("""() => { const d = window.TokenTrackerDashboard;
      d.state.breakdown.value.coverage.lastIngestedAt = '2026-01-01T10:07:00Z'; d.state.renderKey = ''; d.render(); }""")
    expect(page.locator(f"{ui.INSIGHTS} .i-hist")).to_contain_text("Jan 1")
    expect(spot).to_be_focused()
    grown.append(True)
    page.locator("#dashboard-refresh").dispatch_event("click")
    page.wait_for_function("([q, old]) => { const e = document.querySelector(q); return e.innerText + e.dataset.tip !== old; }",
                           arg=[f"{ui.INSIGHTS} [data-i={note}]", before])
    expect(spot).to_be_focused()


def test_an_older_payload_shows_none_of_the_newer_figures(page):
    def older(data):
        for name, rows, keep in (("columns", "rows", 13), ("jobColumns", "jobs", 9)):
            data[name] = data[name][:keep]
            data[rows] = [row[:keep] for row in data[rows]]
        del data["breaks"]

    patch_breakdown(page, older)
    open_insights(page)
    for part in ("x:0", "x:1"):
        assert not re.search("thinking|breaks", hover_tip(page, part))
    assert not re.search("thinking|breaks", "".join(page.locator(PARTS).evaluate_all("els => els.map(e => e.ariaLabel)")))
    expect(page.locator(f"{WORK} .hp")).to_have_count(0)
    assert not "".join(page.locator(f"{WORK} .pj").all_text_contents()).strip()
    assert page.locator(f"{WORK} .rs b").count(), "how jobs ended still shows"


@pytest.mark.parametrize("width", (720, 360))
def test_the_parts_say_thinking_and_breaks_in_their_tooltips(page, width):
    if width == 360:
        page.add_style_tag(content="#dashboard-view:not([hidden]){width:360px!important;min-width:0!important;max-width:360px!important}")
    open_insights(page)
    for metric, money in (("cost", r"\$[\d,.]+"), ("tokens", r"[\d.]+[KMB]")):
        pick_metric(page, metric)
        for part, said, full in (("x:0", r"\d+% thinking(, known for (under )?\d+%)?", r"\d+% thinking"),
                                 ("x:1", money + r"\+? after breaks over 1h", r"after breaks over 1 hour, old text re-sent [\d,]+ times?, Claude only, \d+% checked")):
            hover_tip(page, part)
            expect(page.locator(f"{TIP_BOX} .t2")).to_have_text(re.compile(f"^{said}$"))
            assert page.locator(f"{TIP_BOX} .tn, {TIP_BOX} .t2").evaluate_all(WHOLE)
            expect(page.locator(f"{ui.INSIGHTS} .i-px [data-s='{part}']")).to_have_attribute("aria-label", re.compile(full))
    # Codex has no break data, so its own view leaves the note out.
    click(page, '.i-pv [data-s="p:Codex"]')
    assert "breaks" not in hover_tip(page, "x:1")


def test_a_partly_known_thinking_share_says_how_much_is_known(page):
    def half(data):
        at = {name: i for i, name in enumerate(data["columns"])}
        for row in data["rows"]:
            row[at["thinkTok"]], row[at["thinkOf"]] = row[at["thinkTok"]] // 2, row[at["thinkOf"]] // 2

    patch_breakdown(page, half)
    open_insights(page)
    hover_tip(page, "x:0")
    expect(page.locator(f"{TIP_BOX} .t2")).to_have_text(re.compile(r"^\d+% thinking, known for \d+%$"))
    assert page.locator(f"{TIP_BOX} .t2").evaluate_all(WHOLE)


# ---- the change from the 30 days before, limit days, agents and runs, and their switches
CHANGE = f"{ui.INSIGHTS} [data-i=change]"
LIMITS = f"{ui.INSIGHTS} [data-i=limits]"
TABS = f"{WORK} .i-tab"


def test_agents_without_a_kind_have_plain_labels(page):
    def own(data):
        data["kinds"][data["kinds"].index("lead")] = "~own"
        data["kinds"][data["kinds"].index("check")] = "~none"

    patch_breakdown(page, own)
    settle(page)
    for name in ("Your chats", "No label"):
        expect(page.locator(f"{WORK} .lb[data-s='k:{name}']")).to_have_count(1)
    assert "~own" not in page.locator(ui.INSIGHTS).inner_text() and "~none" not in page.locator(ui.INSIGHTS).inner_text()


def set_previous(tokens, usd, **more):
    """The 30 days before, as a share of what each provider has now."""
    def change(data):
        if not data["previous"]:
            return
        at = {name: i for i, name in enumerate(data["columns"])}
        now = {}
        for row in data["rows"]:
            sums = now.setdefault(data["models"][row[at["model"]]][0], [0, 0])
            sums[0] += sum(row[at[part]] or 0 for part in ("tokOut", "tokNew", "tokRead"))
            sums[1] += sum(row[at[part]] or 0 for part in ("costOut", "costNew", "costRead"))
        data["previous"]["byProvider"] = [[name, round(t * tokens), None if usd is None else round(c * usd), 0] for name, (t, c) in now.items()]
        data["previous"].update(more)
    return change


@pytest.mark.parametrize("tokens, usd, metric, said", [
    (.8, .8, "cost", ", up 25%, mostly more tokens"),
    (1.25, 1.25, "cost", ", down 20%, mostly fewer tokens"),
    (1.1, .8, "cost", ", up 25%"),
    (.8, .5, "tokens", ", up 25%"),
    (.8, None, "cost", ", up 25% in tokens"),
    (1, 1, "cost", ", level with before"),
], ids=["up", "down", "opposite signs", "tokens", "no full price", "level"])
def test_the_total_says_its_change_from_the_30_days_before(page, tokens, usd, metric, said):
    patch_breakdown(page, set_previous(tokens, usd))
    settle(page)
    pick_metric(page, metric)
    note = page.locator(CHANGE)
    expect(note).to_have_text(said)
    note.hover()
    expect(page.locator(TIPBOX)).to_contain_text("30 days before: ")
    pick_range(page, "7d")
    expect(note).to_have_count(0)


@pytest.mark.parametrize("more", [{"activeDays": 4}, {"complete": False}], ids=["four active days", "history has a gap"])
def test_no_change_is_said_without_a_full_period_before(page, more):
    patch_breakdown(page, set_previous(.8, .8, **more))
    settle(page)
    expect(page.locator(CHANGE)).to_have_count(0)


def test_a_new_period_before_is_shown_after_a_refresh(page):
    share = [.8]
    patch_breakdown(page, lambda data: set_previous(share[0], share[0])(data))
    settle(page)
    expect(page.locator(CHANGE)).to_contain_text("25%")
    share[0] = .5
    page.locator("#dashboard-refresh").dispatch_event("click")
    expect(page.locator(CHANGE)).to_contain_text("100%")


def with_limit_readings(page, hits=(3, 8, 13, 18, 22)):
    """A reading on each of the 30 days, some of them at the limit."""
    import datetime as dt

    today = dt.date.today()
    days = [{"date": (today - dt.timedelta(days=ago)).isoformat(), "provider": "Claude", "fiveHour": 100.0 if ago in hits else 60.0,
             "weekly": 80.0 * ((29 - ago) % 7 + 1) / 7, "hit": ago in hits} for ago in range(29, -1, -1)]

    def route(route):
        data = route.fetch().json()
        data["limitDays"] = days
        route.fulfill(json=data)

    page.route("**/api/insights?*", route)


@pytest.mark.parametrize("key", [None, "Enter", "Space"])
def test_the_limit_note_picks_the_limit_days(page, key):
    with_limit_readings(page)
    settle(page)
    note = page.locator(LIMITS)
    expect(note).to_contain_text("hit a limit on 5 days")
    note.hover()
    expect(page.locator(TIPBOX)).to_contain_text("5 days, weeks ~80%")
    assert page.locator(f"{ui.INSIGHTS} [data-id=days] [data-s][tabindex='0']").count() == 1, "one tab stop for the days"
    if key:
        note.focus()
        page.keyboard.press(key)
    else:
        note.click()
    expect(page.locator(CHIPS)).to_have_count(1)
    expect(page.locator(CHIPS)).to_contain_text("5 limit days")
    expect(page.locator(LIMITS)).to_have_text(re.compile(r"^Limit days \S+, other days \S+$"))
    if key:
        assert page.evaluate("document.activeElement.classList.contains('i-chip')")
    # An hour has no limit days, so another range lets the selection go.
    pick_range(page, "24h")
    expect(page.locator(CHIPS)).to_have_count(0)


@pytest.mark.parametrize("hits, noted", [((3,), False), ((3, 8), False), ((3, 8, 13), True)])
def test_the_limit_note_waits_for_three_days(page, hits, noted):
    with_limit_readings(page, hits)
    settle(page)
    note = page.locator(LIMITS)
    if noted:
        expect(note).to_contain_text(f"hit a limit on {len(hits)} days")
        expect(note).to_have_attribute("role", "button")
    else:
        expect(note).to_contain_text("weeks reach about 80%")
        expect(note).not_to_have_attribute("role", "button")


def test_agents_and_runs_have_their_own_views(page):
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/ledger/breakdown") as response:
        settle(page)
    data = response.value.json()
    assert page.locator(TABS).all_text_contents() == ["Work", "Agents", "Runs"]
    page.locator(TABS).nth(1).click()
    expect(page.locator(TABS).nth(1)).to_have_attribute("aria-pressed", "true")
    expect(page.locator(f"{WORK} .lb[data-s='y:Reviewer']")).to_have_count(1)
    total = page.locator(HERO_VALUE).inner_text()
    click(page, ".lb[data-s='y:Reviewer']")
    expect(page.locator(HERO_VALUE)).not_to_have_text(total)
    page.locator(TABS).nth(2).click()
    at = {name: i for i, name in enumerate(data["runs"]["columns"])}
    reviewer = next(i for i, row in enumerate(data["agentTypes"]) if row[1] == "Reviewer")
    mine = [row for row in data["runs"]["rows"] if row[at["type"]] == reviewer]
    assert mine
    first = page.locator(f"{WORK} [data-i=run-0]")
    expect(first).to_contain_text(shown(max(row[at["cost"]] or 0 for row in mine) / 1e6))
    page.keyboard.press("Escape")
    page.locator(TABS).nth(0).click()
    expect(page.locator(HERO_VALUE)).to_have_text(total)
    expect(page.locator(f"{WORK} .lb[data-s='k:Review']")).to_have_count(1)


def test_the_agents_view_scrolls_its_agent_column(page):
    def one_model_many_agents(data):
        first = len(data["agentTypes"])
        data["agentTypes"] += [["Claude", f"Helper {i}", False] for i in range(12)]
        at = {name: i for i, name in enumerate(data["columns"])}
        row = data["rows"][0]
        data["rows"] = [[*row[:at["type"]], first + i, *row[at["type"] + 1:]] for i in range(12)]
        data.pop("agents")

    patch_breakdown(page, one_model_many_agents)
    settle(page)
    page.locator(TABS).nth(1).click()
    box = page.locator(f"{WORK} .sc")
    assert box.evaluate("e => e.scrollHeight > e.clientHeight + 20")
    box.evaluate("e => { e.scrollTop = e.scrollHeight; }")
    page.wait_for_timeout(100)
    under = """e => [...e.querySelectorAll('.lb[data-s^="y:"]')].pop().getBoundingClientRect().bottom - e.getBoundingClientRect().bottom"""
    assert box.evaluate(under) <= 1, "the last agent is scrolled into view"


def test_without_agent_types_there_are_no_tabs(page):
    def older(data):
        for name in ("agentTypes", "runs", "previous"):
            data.pop(name, None)

    patch_breakdown(page, older)
    settle(page)
    expect(page.locator(TABS)).to_have_count(0)
    expect(page.locator(CHANGE)).to_have_count(0)
    expect(page.locator(f"{WORK} .lb[data-s='k:Review']")).to_have_count(1)


SWITCHED = {"change": lambda page: page.locator(CHANGE).count(),
            "limits": lambda page: page.locator(f"{LIMITS}[role=button]").count(),
            "weeks": lambda page: (page.locator(LIMITS).get_attribute("data-tip") or "").count("weeks"),
            "extra": lambda page: page.locator(f"{WORK} .hp").count(),
            "jobs": lambda page: page.locator(f"{WORK} .pj[data-tip*='of the total went to']").count()}


@pytest.mark.parametrize("blocked", [False, True])
@pytest.mark.parametrize("name", SWITCHED)
def test_each_insight_can_be_switched_off(page, name, blocked):
    with_limit_readings(page)
    patch_breakdown(page, set_previous(.8, .8))
    settle(page)
    assert all(seen(page) for seen in SWITCHED.values()), {key: seen(page) for key, seen in SWITCHED.items()}
    if blocked:
        page.evaluate("() => { Storage.prototype.setItem = () => { throw new Error('blocked'); }; }")
    for value in ("off", "on"):
        page.locator("#dashboard-tab-settings").click()
        button = page.locator(f"[data-dashboard-insight={name}][data-value={value}]")
        button.click()
        expect(button).to_have_attribute("aria-pressed", "true")
        page.locator("#dashboard-tab-insights").click()
        wait_loaded(page)
        assert {key: bool(seen(page)) for key, seen in SWITCHED.items()} == {key: key != name or value == "on" for key in SWITCHED}
