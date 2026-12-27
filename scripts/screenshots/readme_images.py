"""Render the README animations: the real pages on fictional data, centred on one plain backdrop.

Needs Playwright, Pillow and Microsoft Edge. For each of widget and insights it writes an .svg that
moves pictures of the page about with CSS, so every screen plays it at its own rate, and a still .png
(for readers who turn motion off) to docs/images.

No size of the app is written here. The films are drawn on a canvas of fixed width, the page is
captured at whatever pixel ratio fills it, and every position is read from the page.
"""

import ast
import base64
import copy
import datetime as dt
import functools
import io
from pathlib import Path
import threading
from http.server import ThreadingHTTPServer

from PIL import Image, ImageChops, ImageDraw
from playwright.sync_api import sync_playwright

from fixture_server import Handler, breakdown, fixtures

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "images"
SCALE = 1.75  # screenshot pixels for one unit of a film's canvas
WIDGET_WIDE, INSIGHTS_WIDE = 600, 720  # how wide each window is drawn, in canvas units, whatever its size in the app
# The stats fixture's models, renamed to the ones the Insights fixture uses, so both pictures agree.
MODELS = {"claude-opus-5-5": "claude-opus-5-6", "gpt-6.1-sol": "gpt-6.2-sol"}
CLOCK = "10:52 AM"
# The chats as (minutes running, what it is doing, context used in thousands). "ask" is waiting for an answer.
SESSION = {"lead": (13, "thinking", 83), "worker": (11, "testing", 79), "question": (9, "thinking", 44),
           "review": (9, "thinking", 31), "docs": (16, "editing", 65), "docs-review": (2, "thinking", 14)}
ASKS = {**SESSION, "question": (9, "ask", 44)}
CHAT = "Claude:lead"  # the chat the pointer rests on; it is the first in the list
CURSOR = """<path d="M2 2v18.5l4.6-4.2 3 7 3.2-1.4-3-6.8h6.2z" fill="#fff" stroke="#111" stroke-width="1.4" stroke-linejoin="round"/>"""


def app_sizes():
    """The window sizes widget.py asks for, read without importing the desktop app."""
    wanted, found = {"COMPACT_NOTCH_SIZES", "PAGE_WIDTH"}, {}
    for node in ast.parse((ROOT / "token_tracker" / "widget.py").read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and node.targets[0].id in wanted:
            found[node.targets[0].id] = ast.literal_eval(node.value)
    return found


# The shared fixture spends $25,000 a month and its longest chats outgrow their models. These pictures use a smaller month.
SHRINK = 20
NAMES = {"Spike 22": "Search ranking", "Spike 29": "Session cleanup", "Spike 07": "Queue backlog"}
# Opens Insights on cost, with a $100 plan for each provider.
OPEN_INSIGHTS = """() => { localStorage.setItem('branchglanceInsightsMetric', 'cost');
  for (const name of ['Codex', 'Claude']) localStorage.setItem('branchglancePlanPrice.' + name, '100');
  window.__tokenTrackerTest.openDashboard(); }"""

# Insights says when it last read your history. Like the widget's clock, it shows one fixed time here.
SET_CLOCK = """() => { const walk = document.createTreeWalker(document.querySelector('#dashboard-insights'), NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) walk.currentNode.data = walk.currentNode.data.replace(/\\d+:\\d\\d [AP]M/, '10:50 AM'); }"""


def month(range_name="30d"):
    """The fixture's Insights data at a believable size: every amount of tokens and money divided by the same number."""
    data = breakdown(range_name)
    for chat in data["chats"]:
        chat["title"] = NAMES.get(chat["title"], chat["title"])
    row_at, job_at = data["columns"].index, data["jobColumns"].index
    lead, claude = data["kinds"].index("lead"), [i for i, model in enumerate(data["models"]) if model[0] == "Claude"]
    for rows, fields in ((data["rows"], [row_at(name) for name in ("requests", "tokOut", "tokNew", "tokRead", "costOut", "costNew", "costRead", "thinkTok", "thinkOf")]),
                         (data["jobs"], [job_at(name) for name in ("cost", "tokens")])):
        for row in rows:
            for at in fields:
                row[at] = None if row[at] is None else round(row[at] / SHRINK)
    run_at = data["runs"]["columns"].index
    for row in data["runs"]["rows"]:
        for at in (run_at("cost"), run_at("tokens")):
            row[at] = None if row[at] is None else round(row[at] / SHRINK)
    if data["previous"]:
        data["previous"]["byProvider"] = [[name, round(tokens / SHRINK), None if cost is None else round(cost / SHRINK), flags]
                                          for name, tokens, cost, flags in data["previous"]["byProvider"]]
    peak = row_at("peak")
    for row in data["rows"]:
        if row[peak] and row[peak] > 100_000:
            row[peak] = round(100_000 + (row[peak] - 100_000) * .25)
    # Claude's main chats had a break now and then, and sent part of their old text again as new input.
    data["breaks"]["rows"] = [[*row[:5], round(row[row_at("tokNew")] * .6), round(row[row_at("costNew")] * .6), 1]
                              for row in data["rows"] if row[1] in claude and row[2] == lead]
    return data


def released(range_name="30d"):
    """The same month without what 0.6.0 doesn't show: thinking, breaks, chat sizes and the cost of a job."""
    data = month(range_name)
    for columns, rows, keep in (("columns", "rows", 13), ("jobColumns", "jobs", 9)):
        data[columns], data[rows] = data[columns][:keep], [row[:keep] for row in data[rows]]
    del data["breaks"]
    return data


def payloads(insights=released):
    data = fixtures()
    data["/api/ledger/breakdown"] = insights
    for provider in data["/api/stats"]["providers"]:
        for chat in provider["chats"]:
            chat["model"] = chat["contextModel"] = MODELS.get(chat["model"], chat["model"])
    data.update({"/api/ledger": {"ok": True}, "/api/features": {"ok": True, "features": {}},
                 "/api/statusline": {"ok": True, "connected": False},
                 "/api/ledger/status": {"ok": True, "state": "live", "pendingBytes": 0, "purging": [], "lastPurge": None, "collect": {}}})
    return data


def open_page(browser, base, mode, width, height, ratio):
    context = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=ratio, reduced_motion="reduce")
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(f"{base}/runway.html?review=1&capture={mode}")
    page.wait_for_function("window.__tokenTrackerTest && document.querySelector('#dashboard-open')")
    page.evaluate("""() => {
      const t = window.__tokenTrackerTest;
      document.addEventListener('click', t.handleClick); document.addEventListener('keydown', t.handleKey);
    }""")
    page.wait_for_timeout(1500)
    return page, errors


def snapshot(base, chats):
    """The fixture's live data with only these chats, doing this."""
    now = dt.datetime.now(dt.timezone.utc)
    ago = lambda minutes: (now - dt.timedelta(minutes=minutes)).isoformat()
    data = copy.deepcopy(base)
    data["generatedAt"] = ago(0)
    for provider in data["providers"]:
        provider["limitsUpdatedAt"] = ago(0)
        provider["chats"] = [chat for chat in provider["chats"] if chat["id"] in chats]
        for chat in provider["chats"]:
            minutes, doing, context = chats[chat["id"]]
            ask = doing == "ask"
            chat.update(status="needs input" if ask else "running", executionStatus="waiting" if ask else "running",
                        executionSince=ago(minutes), activeRunStartedAt=ago(minutes), executionObservedAt=ago(0),
                        updatedAt=ago(0), usageUpdatedAt=ago(0), contextObservedAt=ago(0),
                        executionActivity={"kind": "thinking" if ask else doing, "observedAt": ago(0)},
                        contextTokens=context * 1000, contextPercent=round(context * 1e5 / chat["contextWindow"]),
                        pendingQuestion="Which session expiry should I use?" if ask else None,
                        pendingQuestionAt=ago(.2) if ask else None)
    return data


MARGIN = 24
EASE = "cubic-bezier(.4,0,.2,1)"


class Film:
    """An SVG whose parts follow CSS keyframes, all on one loop of the same length."""

    def __init__(self, width, height, seconds, start=0):
        """start is the moment of the loop a reader sees first, so the first frame can be the best one."""
        self.width, self.height, self.seconds, self.start = width, height, seconds, start
        self.rules, self.body = [], []

    def moves(self, *stops):
        """A class that takes its element through (seconds, declarations), eased from each stop to the next."""
        name = f"m{len(self.rules)}"
        stops = [(0, stops[0][1]), *[stop for stop in stops if 0 < stop[0] < self.seconds], (self.seconds, stops[-1][1])]
        frames = "".join(f"{at / self.seconds * 100:.3f}%{{{style}}}" for at, style in stops)
        self.rules.append(f"@keyframes {name}{{{frames}}}.{name}{{animation:{name} {self.seconds}s {EASE} -{self.start}s infinite}}")
        return name

    def shown(self, start, end, fade=.16):
        """Visible between two times; with no end, until the loop starts again."""
        if end is None:
            return self.moves((0, "opacity:0"), (start, "opacity:0"), (start + fade, "opacity:1"))
        if start <= 0:
            return self.moves((0, "opacity:1"), (end, "opacity:1"), (end + fade, "opacity:0"), (self.seconds - .02, "opacity:0"), (self.seconds - .01, "opacity:1"))
        return self.moves((0, "opacity:0"), (start, "opacity:0"), (start + fade, "opacity:1"), (end, "opacity:1"), (end + fade, "opacity:0"))

    def add(self, *parts):
        self.body += parts

    def pointer(self, path, clicks):
        """The pointer along (seconds, x, y), with a ring where it clicks."""
        for at, x, y in clicks:
            ring = self.moves((0, "opacity:0;transform:scale(.2)"), (at, "opacity:0;transform:scale(.2)"), (at + .05, "opacity:.9;transform:scale(.4)"),
                              (at + .5, "opacity:0;transform:scale(1)"), (at + .51, "opacity:0;transform:scale(.2)"))
            self.add(f'<g transform="translate({x:.1f} {y:.1f})"><circle class="{ring}" r="22" fill="#b9adf5" fill-opacity=".25" stroke="#b9adf5" stroke-width="2"/></g>')
        at = lambda x, y: f"transform:translate({x:.1f}px,{y:.1f}px)"
        press = [stop for moment, _, _ in clicks for stop in ((moment - .1, "transform:scale(1)"), (moment, "transform:scale(.82)"), (moment + .16, "transform:scale(1)"))]
        self.add(f'<g class="{self.moves(*[(when, at(x, y)) for when, x, y in path])}"><g class="{self.moves((0, "transform:scale(1)"), *press, (self.seconds, "transform:scale(1)"))}">',
                 f'<g transform="scale(1.25) translate(-2 -2)">{CURSOR}</g></g></g>')

    def save(self, name):
        text = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.width}" height="{self.height}" viewBox="0 0 {self.width} {self.height}">'
                f'<style>{"".join(self.rules)}</style>'
                f'<rect x=".5" y=".5" width="{self.width - 1}" height="{self.height - 1}" rx="14" fill="#10131c" stroke="#fff" stroke-opacity=".12"/>'
                f'{"".join(self.body)}</svg>\n')
        (OUT / f"{name}.svg").write_text(text, encoding="utf-8", newline="\n")
        print(name, round(len(text) / 1024), "KB", self.seconds, "s")


def picture(image, box=None, style=""):
    """Part of a screenshot (left, top, right, bottom in canvas units) as an SVG image in its own place."""
    left, top, right, bottom = box or (0, 0, image.width / SCALE, image.height / SCALE)
    piece, out = image.crop(tuple(round(edge * SCALE) for edge in (left, top, right, bottom))), io.BytesIO()
    piece.save(out, "webp", quality=92, method=6)
    return (f'<image {style} x="{left:g}" y="{top:g}" width="{right - left:g}" height="{bottom - top:g}" preserveAspectRatio="none" '
            f'href="data:image/webp;base64,{base64.b64encode(out.getvalue()).decode()}"/>')


# Whole multiples of four units are whole screenshot pixels at this scale, so pieces are never resampled.
def down(value):
    return int(value // 4) * 4


def up(value):
    return -int(-value // 4) * 4


def changed(before, after, box=None):
    """The part of box where two screenshots differ, in canvas units, or None."""
    box = box or (0, 0, before.width / SCALE, before.height / SCALE)
    crop = tuple(round(edge * SCALE) for edge in box)
    found = ImageChops.difference(before.convert("RGB").crop(crop), after.convert("RGB").crop(crop)).getbbox()
    if not found:
        return None
    left, top, right, bottom = (edge / SCALE for edge in found)
    return (max(box[0], down(box[0] + left)), max(box[1], down(box[1] + top)),
            min(box[2], up(box[0] + right)), min(box[3], up(box[1] + bottom)))


def opened(png):
    return Image.open(io.BytesIO(png)).convert("RGBA")


class Window:
    """One window of the app on the page, photographed and measured in canvas units."""

    def __init__(self, page, selector, wide):
        self.page, self.selector, self.wide = page, selector, wide

    def box(self, selector=None):
        """(left, top, right, bottom) of an element inside the window, or of the window itself."""
        frame = self.page.locator(self.selector).bounding_box()
        spot = self.page.locator(selector).first.bounding_box() if selector else frame
        unit = self.wide / frame["width"]
        left, top = (spot["x"] - frame["x"]) * unit, (spot["y"] - frame["y"]) * unit
        return left, top, left + spot["width"] * unit, top + spot["height"] * unit

    def point(self, x, y):
        """Where a point of the window, in canvas units, is on the page."""
        frame = self.page.locator(self.selector).bounding_box()
        unit = frame["width"] / self.wide
        return frame["x"] + x * unit, frame["y"] + y * unit

    def shoot(self):
        self.page.wait_for_timeout(200)
        if self.page.locator(".runway-jobs-stale:visible").count():
            raise RuntimeError("the page says its jobs are stale: run this again while the computer is less busy")
        return rounded(opened(self.page.screenshot(clip=self.page.locator(self.selector).bounding_box(), animations="disabled", omit_background=True)))


def widget(browser, base, stats):
    """The closed strip, the list with its agents folded and open, before and after one asks, and their places."""
    sizes = app_sizes()
    width, viewport = sizes["COMPACT_NOTCH_SIZES"]["rest"][0], sizes["PAGE_WIDTH"]

    def start(ratio):
        page, errors = open_page(browser, base, "tree", viewport, 1000, ratio)
        page.evaluate("""() => {
          window.__sent = []; window.pywebview.api.set_notch = async (...args) => { window.__sent.push(args); return true; };
          document.body.classList.add('see-through');  // as the Windows app draws it: no panel behind the cards
          window.tokenTrackerCloseInspection();
        }""")
        return page, errors

    def resize(height):
        page.evaluate("([w, h]) => window.tokenTrackerPageBox(w * devicePixelRatio, h * devicePixelRatio, 0)", [width, height])
        page.wait_for_timeout(450)

    def fit():
        # The list asks for a height, and may ask again once it has it.
        for _ in range(3):
            resize(page.evaluate("window.__sent.filter(a => a[3] === 'inspect').at(-1)[1]"))

    def update(chats):
        page.evaluate("data => window.__tokenTrackerTest.render(data)", snapshot(stats, chats))
        page.wait_for_timeout(700)
        page.evaluate("time => document.querySelectorAll('#compact-clock, #toolbar-clock').forEach(el => { el.textContent = time; })", CLOCK)

    def arrange():
        update(SESSION)
        # The height the page last asked the window to have while closed.
        resize(page.evaluate("window.__sent.filter(a => a[3] !== 'inspect').at(-1)[1]"))

    # A first look only to learn how wide the window is drawn.
    page, errors = start(1)
    arrange()
    ratio = WIDGET_WIDE * SCALE / page.locator(".widget").bounding_box()["width"]
    page.context.close()
    page, errors = start(ratio)
    arrange()
    window = Window(page, ".widget", WIDGET_WIDE)
    shots = {"closed": window.shoot()}
    page.evaluate("window.tokenTrackerInspect()")
    page.wait_for_timeout(600)
    fit()
    card, row = f'#chat-list > .chat[data-key="{CHAT}"]', f'#chat-list > .chat[data-key="{CHAT}"] > .row'
    second = "#chat-list > .chat:nth-child(2)"
    page.mouse.move(2, 990)
    places = {"toolbar": window.box(".compact-toolbar")[1], "head": window.box(".chats")[1], "split": window.box(second)[1]}
    update(SESSION)  # each look is taken on fresh data, or the page says its jobs are stale
    shots["folded"] = window.shoot()

    def rest_on_chat():
        left, top, right, bottom = window.box(row)
        x, y = left + (right - left) * .3, (top + bottom) / 2
        page.mouse.move(*window.point(x - 8, y))
        page.mouse.move(*window.point(x, y))
        page.locator(f"{card}:not(.is-folded)").wait_for()
        page.wait_for_timeout(600)
        fit()
        return x, y

    def leave():
        page.mouse.move(2, 990)
        page.locator(f"{card}.is-folded").wait_for()
        page.wait_for_timeout(600)
        fit()

    places["chat"] = rest_on_chat()
    places["opened"] = window.box(second)[1]
    update(SESSION)
    places["end"] = window.box("#chat-list > .chat:last-child")[3]
    shots["open"] = window.shoot()
    update(ASKS)
    fit()
    shots["asking"] = window.shoot()
    leave()
    update(ASKS)
    shots["folded-asking"] = window.shoot()
    update(SESSION)
    rest_on_chat()
    page.add_style_tag(content="#chat-list .chat{visibility:hidden!important}")
    shots["empty"] = window.shoot()
    if errors:
        raise RuntimeError("\n".join(errors))
    page.context.close()
    return shots, places


def widget_film(shots, places):
    """The strip opens, the pointer rests on a chat, its agents open, one asks, and everything closes again."""
    wide = WIDGET_WIDE
    closed, folded, open_ = (round(shots[name].height / SCALE) for name in ("closed", "folded", "open"))
    film = Film(wide + 2 * MARGIN, open_ + 2 * MARGIN, 7.6, start=2.8)
    head, split = down(places["head"]), down(places["split"])
    foot = open_ - (closed - head)  # where the weekly line starts in the open window
    delta = open_ - folded  # how much the agents add
    opened_split = split + delta
    grew = places["opened"] - places["split"]
    if delta <= 0 or abs(grew - delta) > 4:
        raise RuntimeError(f"the open chat grew by {grew} but the window by {delta}")
    low = foot - delta  # where the weekly line starts while the agents are folded
    unfold, unfolded, rest_at, spread, ask, leave, fold, shut = .9, 1.4, 1.85, 2.25, 3.6, 5.2, 5.6, 6.35
    move = lambda y: f"transform:translateY({y}px)"
    # The chats below make room before the agents show, and close up only once they are gone, so no card covers another.
    room, shown_at, gone, closing = spread + .3, spread + .5, fold + .15, fold + .45
    fades = lambda *stops: film.moves(*[(at, f"opacity:{value}") for at, value in stops])

    film.add(f'<g transform="translate({MARGIN} {MARGIN})">')
    # The list's own background, as tall as the list.
    part = (low - head) / (foot - head)
    scale = lambda value: f"transform:scaleY({value:.4f})"
    film.add(f'<g transform="translate(0 {head})"><g class="{film.moves((unfold, scale(0)), (unfolded, scale(part)), (spread, scale(part)), (room, scale(1)), (gone, scale(1)), (closing, scale(part)), (shut, scale(part)), (shut + .45, scale(0)))}">',
             f'<g transform="translate(0 {-head})">{picture(shots["empty"], (0, head, wide, foot))}</g></g></g>')

    # The cards come once there is room for them and leave before the list closes.
    film.add(f'<g class="{fades((unfolded - .1, 0), (unfolded + .2, 1), (shut - .25, 1), (shut - .02, 0))}">')
    lead, agents = (0, head, wide, split), (0, split, wide, opened_split)
    for box, stops in ((lead, ((spread - .1, 0), (spread, 1), (closing, 1), (closing + .1, 0))), (agents, ((room, 0), (shown_at, 1), (fold, 1), (gone, 0)))):
        film.add(f'<g class="{fades(*stops)}">{picture(shots["open"], box)}',
                 f'<g class="{film.shown(ask, None, .12)}">{picture(shots["asking"], box)}</g></g>')
    # The folded card lies over the open one until the agents show, and again once they have gone.
    film.add(f'<g class="{fades((room, 1), (shown_at, 0), (fold, 0), (gone, 1))}">',
             picture(shots["folded"], lead),
             f'<g class="{film.shown(ask, None, .12)}">{picture(shots["folded-asking"], lead)}</g></g>')
    film.add(f'<g class="{film.moves((spread, move(0)), (room, move(delta)), (gone, move(delta)), (closing, move(0)))}">{picture(shots["folded"], (0, split, wide, low))}</g></g>')

    # The limits above the list, and the weekly line that the list pushes down.
    film.add(picture(shots["open"], (0, 0, wide, head)))
    spot = changed(shots["open"], shots["asking"], (0, 0, wide, head))
    if spot:
        film.add(f'<g class="{film.shown(ask, None, .12)}">{picture(shots["asking"], spot)}</g>')
    film.add(f'<g class="{film.moves((unfold, move(head - foot)), (unfolded, move(-delta)), (spread, move(-delta)), (room, move(0)), (gone, move(0)), (closing, move(-delta)), (shut, move(-delta)), (shut + .45, move(head - foot)))}">',
             f'{picture(shots["open"], (0, foot, wide, open_))}</g>')
    # The strip at rest covers all of it at both ends of the loop.
    film.add(f'<g class="{fades((unfold - .1, 1), (unfold, 0), (shut + .5, 0), (shut + .55, 1))}">{picture(shots["closed"])}</g></g>')

    home = (MARGIN + wide * .72, MARGIN + closed + (open_ - closed) * .55)
    strip = (MARGIN + wide * .36, MARGIN + head * .72)
    chat = (MARGIN + places["chat"][0], MARGIN + places["chat"][1])
    away = (film.width - MARGIN * .8, MARGIN + opened_split)
    film.pointer([(0, *home), (.25, *home), (unfold - .15, *strip), (unfolded, *strip), (rest_at, *chat), (leave - .4, *chat),
                  (leave + .2, *away), (shut + .55, *away), (film.seconds - .15, *home)], [])
    film.save("widget")


PHONE_WIDE, PHONE_MARGIN = 414, 12  # a phone picture stops after a row's status, so no word is cut


def widget_phone(shots, places):
    """The hero on a phone, where the whole widget would be too small to read: the cards alone, and one asking."""
    top, end = down(places["toolbar"]), up(places["end"] + 4)
    box = (0, top, PHONE_WIDE - PHONE_MARGIN, end)
    film = Film(PHONE_WIDE, end - top + 2 * PHONE_MARGIN, 7)
    film.add(f'<g transform="translate({PHONE_MARGIN} {PHONE_MARGIN - top})">{picture(shots["open"], box)}',
             f'<g class="{film.shown(2, 6, .3)}">{picture(shots["asking"], box)}</g></g>')
    film.save("widget-phone")


def insights(browser, base):
    """The three panels at rest, with a day pointed at, chosen, and seen with the pointer away, and their places."""
    view = "#dashboard-view"

    def start(ratio, width, height):
        page, errors = open_page(browser, base, "tree", width, height, ratio)
        page.evaluate(OPEN_INSIGHTS)
        page.locator("#dashboard-insights .iw:not(.loading)").wait_for()
        page.add_style_tag(content='#dashboard-insights [data-i=longest] { display: none }')  # not in 0.6.0
        page.wait_for_timeout(1500)
        page.evaluate(SET_CLOCK)
        return page, errors

    # A first look only to learn how big the window is drawn.
    viewport = app_sizes()["PAGE_WIDTH"]
    page, errors = start(1, viewport, 1000)
    size = page.locator(view).bounding_box()
    page.context.close()
    page, errors = start(INSIGHTS_WIDE * SCALE / size["width"], viewport, 1000)
    window = Window(page, view, INSIGHTS_WIDE)
    days = page.locator("#dashboard-insights [data-id=days] g[data-s^='b:']")
    day = f"#dashboard-insights [data-id=days] g[data-s='b:{round((days.count() - 1) * .75)}']"
    left, top, right, bottom = window.box(day)
    spots = {"day": ((left + right) / 2, top + (bottom - top) * .8)}
    # Somewhere nothing answers the pointer: the margin beside the panels.
    spots["aside"] = (6, window.box("#dashboard-insights .i-g")[1])

    def point(name):
        page.mouse.move(*window.point(*spots[name]))
        page.wait_for_timeout(500)

    point("aside")
    shots = {"rest": window.shoot()}
    point("day")
    shots["pointed"] = window.shoot()
    page.mouse.down()
    page.mouse.up()
    page.locator("#dashboard-insights .iw.kept").wait_for()
    page.wait_for_timeout(600)
    shots["chosen"] = window.shoot()
    point("aside")
    shots["filtered"] = window.shoot()
    clear = window.box("#dashboard-insights [data-i=all]")
    spots["clear"] = ((clear[0] + clear[2]) / 2, (clear[1] + clear[3]) / 2)
    point("clear")
    shots["clearing"] = window.shoot()
    if errors:
        raise RuntimeError("\n".join(errors))
    page.context.close()
    return shots, spots


def insights_film(shots, spots):
    """The pointer picks one day, the other panels follow, and the choice is cleared again."""
    rest = shots["rest"]
    wide, tall = INSIGHTS_WIDE, round(rest.height / SCALE)
    film = Film(wide + 2 * MARGIN, tall + 2 * MARGIN, 8.4)
    reach, click, away, at_clear, clear = 1.4, 2.1, 3.3, 5.6, 6.2
    film.add(f'<g transform="translate({MARGIN} {MARGIN})">', picture(rest))
    # Each look lies over the last and leaves only once the page at rest is wanted again.
    for name, start, end in (("pointed", reach, clear), ("chosen", click, clear), ("filtered", away + .2, clear), ("clearing", at_clear - .1, clear)):
        film.add(f'<g class="{film.shown(start, end, .18)}">{picture(shots[name])}</g>')
    film.add("</g>")
    place = lambda name: (MARGIN + spots[name][0], MARGIN + spots[name][1])
    home = (MARGIN + wide * .42, MARGIN + tall * .86)
    film.pointer([(0, *home), (.4, *home), (reach, *place("day")), (away, *place("day")), (away + .7, *home),
                  (at_clear - .8, *home), (at_clear, *place("clear")), (clear + .5, *place("clear")), (film.seconds - .3, *home)],
                 [(click, *place("day")), (clear, *place("clear"))])
    film.save("insights")


def stage(page, width, height):
    """The plain backdrop every picture shares: the same margin on all four sides."""
    page.set_viewport_size({"width": width, "height": height})
    page.set_content(f"""<style>html,body{{margin:0;background:transparent}}
      div{{width:{width}px;height:{height}px;box-sizing:border-box;border:1px solid #ffffff1f;border-radius:14px;background:#10131c}}</style><div></div>""")
    return opened(page.screenshot(omit_background=True))


def rounded(image):
    """Round the window's corners, as Windows does."""
    mask = Image.new("L", (image.width * 2, image.height * 2), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, mask.width - 1, mask.height - 1), round(16 * SCALE), fill=255)
    image.putalpha(ImageChops.multiply(image.getchannel("A"), mask.resize(image.size, Image.LANCZOS)))
    return image


def still(page, name, window, margin=MARGIN, wide=None):
    frame = stage(page, wide or round(window.width / SCALE) + 2 * margin, round(window.height / SCALE) + 2 * margin)
    frame.alpha_composite(window, (round(margin * SCALE), round(margin * SCALE)))
    frame.save(OUT / f"{name}.png", optimize=True)


def main():
    data = payloads()
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, responses=data))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge")
            page = browser.new_page(device_scale_factor=SCALE)
            shots, places = widget(browser, base, data["/api/stats"])
            widget_film(shots, places)
            still(page, "widget", shots["asking"])
            widget_phone(shots, places)
            box = (0, down(places["toolbar"]), PHONE_WIDE - PHONE_MARGIN, up(places["end"] + 4))
            still(page, "widget-phone", shots["asking"].crop(tuple(round(edge * SCALE) for edge in box)), PHONE_MARGIN, PHONE_WIDE)
            shots["closed"].save(OUT / "widget-collapsed.png", optimize=True)  # for the guide, without the backdrop
            shots, spots = insights(browser, base)
            insights_film(shots, spots)
            still(page, "insights", shots["rest"])
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
