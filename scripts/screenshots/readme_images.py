"""Render the README animations: the real pages on fictional data, centred on one plain backdrop.

Needs Playwright, Pillow and Microsoft Edge. For each of widget and insights it writes an .svg that
moves pictures of the page about with CSS, so every screen plays it at its own rate, and a still .png
(for readers who turn motion off) to docs/images.
"""

import base64
import copy
import datetime as dt
import functools
import io
import re
from pathlib import Path
import threading
from http.server import ThreadingHTTPServer

from PIL import Image, ImageChops, ImageDraw
from playwright.sync_api import sync_playwright

from fixture_server import Handler, fixtures

OUT = Path(__file__).resolve().parents[2] / "docs" / "images"
SCALE = 1.75
# Share of each provider's tokens by model, then of each model's tokens by kind of work.
MODELS = {"Codex": [("gpt-6.2-sol", .46), ("gpt-6-luna", .38), ("gpt-6.1-terra", .16)],
          "Claude": [("claude-opus-5-5", .71), ("claude-haiku-5-5", .21), ("claude-sonnet-5-5", .08)]}
KINDS = {"gpt-6.2-sol": {"review": .72, "research": .28}, "gpt-6-luna": {"build": .66, "check": .34},
         "gpt-6.1-terra": {"build": .7, "chore": .3}, "claude-opus-5-5": {"lead": .68, "review": .2, "design": .12},
         "claude-haiku-5-5": {"check": .55, "chore": .45}, "claude-sonnet-5-5": {"design": 1}}
# Dollars for a million tokens, after caching.
RATE = {"gpt-6.2-sol": .9, "gpt-6-luna": .35, "gpt-6.1-terra": .5,
        "claude-opus-5-5": 1.1, "claude-haiku-5-5": .18, "claude-sonnet-5-5": .6}


def payloads():
    data = fixtures()
    for provider in data["/api/stats"]["providers"]:
        for chat in provider["chats"]:
            chat["model"] = {"gpt-6.1-terra": "gpt-6-luna", "gpt-6.1-sol": "gpt-6.2-sol"}.get(chat["model"], chat["model"])
            chat["contextModel"] = chat["model"]
    rows = []
    for provider in data["/api/insights"]["providers"]:
        split = MODELS[provider["name"]]
        rate = sum(share * RATE[model] for model, share in split)
        for point in provider["series"]:
            point["tokens"] *= 55
            point["apiEquivalentCost"] = round(point["tokens"] * rate / 1e6, 2)
        total = sum(point["tokens"] for point in provider["series"])
        provider["totals"].update(tokens=total, apiEquivalentCost=round(total * rate / 1e6, 2), costPartial=False,
                                  unpricedModels=[], sessions=112, subagentsActive=87, activeHours=94, cacheHitRate=91)
        provider["models"] = [{"name": model, "tokens": round(total * share),
                               "apiEquivalentCost": round(total * share * RATE[model] / 1e6, 2)} for model, share in split]
        rows += [{"provider": provider["name"], "modelId": model, "kind": kind,
                  "totalTokens": round(total * share * part), "costComplete": True, "unpricedTokens": 0,
                  "knownCostUsd": round(total * share * part * RATE[model] / 1e6, 2)}
                 for model, share in split for kind, part in KINDS[model].items()]
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    data["/api/insights"]["generatedAt"] = now
    data["/api/ledger"] = {"range": "30d", "rows": rows, "coverage": {"status": "complete"}, "service": {"state": "ready"}}
    return data


def open_page(browser, base, mode, width, height):
    page = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=SCALE)
    page.goto(f"{base}/runway.html?review=1&capture={mode}")
    page.add_style_tag(content="#dashboard-view{max-width:none!important;width:100%!important;}")
    page.wait_for_function("window.__tokenTrackerTest && document.querySelector('#dashboard-open')")
    page.evaluate("""() => {
      const t = window.__tokenTrackerTest;
      document.addEventListener('click', t.handleClick); document.addEventListener('keydown', t.handleKey);
    }""")
    page.wait_for_timeout(1500)
    return page


# A working session: the clock, the limits used, and the chats with (minutes running, what it is doing,
# context used). "ask" is a chat waiting for an answer.
SESSION = [
    ("10:51 AM", (33, 23), {"lead": (12, "checking_data", 78), "worker": (10, "testing", 66), "question": (8, "thinking", 39),
                            "review": (8, "checking_data", 28), "docs": (15, "testing", 63), "docs-review": (1, "thinking", 9)}),
    ("10:52 AM", (33, 23), {"lead": (13, "thinking", 83), "worker": (11, "testing", 79), "question": (9, "thinking", 44),
                            "review": (9, "checking_data", 31), "docs": (16, "editing", 65), "docs-review": (2, "thinking", 14)}),
    ("10:54 AM", (34, 24), {"lead": (15, "thinking", 89), "worker": (13, "editing", 108), "question": (11, "editing", 52),
                            "review": (11, "testing", 34), "docs": (18, "editing", 68), "docs-review": (4, "checking_data", 18)}),
    ("10:56 AM", (35, 24), {"lead": (17, "thinking", 94), "worker": (15, "editing", 131), "question": (13, "ask", 58),
                            "review": (13, "testing", 36), "docs": (20, "editing", 70), "docs-review": (5, "checking_data", 21)}),
    ("10:57 AM", (36, 24), {"lead": (18, "checking_data", 97), "worker": (16, "testing", 136), "question": (14, "editing", 61),
                            "review": (14, "thinking", 39), "docs": (21, "testing", 73), "docs-review": (6, "testing", 24)}),
    ("10:58 AM", (37, 25), {"lead": (19, "checking_data", 103), "worker": (17, "testing", 142), "question": (15, "editing", 67),
                            "review": (15, "thinking", 43), "docs": (22, "testing", 78), "docs-review": (7, "testing", 28)}),
]
ASKING = 3
CURSOR = """<path d="M2 2v18.5l4.6-4.2 3 7 3.2-1.4-3-6.8h6.2z" fill="#fff" stroke="#111" stroke-width="1.4" stroke-linejoin="round"/>"""


def snapshot(base, limits, chats):
    """The fixture's live data with only these chats, at this point of the session."""
    now = dt.datetime.now(dt.timezone.utc)
    ago = lambda minutes: (now - dt.timedelta(minutes=minutes)).isoformat()
    data = copy.deepcopy(base)
    data["generatedAt"] = ago(0)
    for provider, used in zip(data["providers"], limits):
        provider["fiveHour"]["percent"] = used
        provider["limitsUpdatedAt"] = ago(0)
        kept = []
        for chat in provider["chats"]:
            if chat["id"] not in chats:
                continue
            minutes, doing, context = chats[chat["id"]]
            ask = doing == "ask"
            chat.update(status="needs input" if ask else "running", executionStatus="waiting" if ask else "running",
                        executionSince=ago(minutes), activeRunStartedAt=ago(minutes), executionObservedAt=ago(0),
                        updatedAt=ago(0), usageUpdatedAt=ago(0), contextObservedAt=ago(0),
                        executionActivity={"kind": "thinking" if ask else doing, "observedAt": ago(0)},
                        contextTokens=context * 1000, contextPercent=round(context * 1e5 / chat["contextWindow"]),
                        pendingQuestion="Which session expiry should I use?" if ask else None,
                        pendingQuestionAt=ago(.2) if ask else None)
            kept.append(chat)
        provider["chats"] = kept
    started = chats["lead"][0]
    for provider in data["providers"]:
        for window in ("fiveHour", "weekly"):
            provider[window]["resetAt"] -= (started - SESSION[0][2]["lead"][0]) * 60
    shown = {chat["key"] for provider in data["providers"] for chat in provider["chats"]}
    data["graph"]["edges"] = {key: parent for key, parent in data["graph"]["edges"].items() if key in shown}
    return data


def smooth(t):
    return t * t * (3 - 2 * t)


MARGIN = 24
EASE = "cubic-bezier(.4,0,.2,1)"


class Film:
    """An SVG whose parts follow CSS keyframes, all on one loop of the same length."""

    def __init__(self, width, height, seconds):
        self.width, self.height, self.seconds = width, height, seconds
        self.rules, self.body = [], []

    def moves(self, *stops):
        """A class that takes its element through (seconds, declarations), eased from each stop to the next."""
        name = f"m{len(self.rules)}"
        stops = [(0, stops[0][1]), *[stop for stop in stops if 0 < stop[0] < self.seconds], (self.seconds, stops[-1][1])]
        frames = "".join(f"{at / self.seconds * 100:.3f}%{{{style}}}" for at, style in stops)
        self.rules.append(f"@keyframes {name}{{{frames}}}.{name}{{animation:{name} {self.seconds}s {EASE} infinite}}")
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
    """Part of a screenshot (left, top, right, bottom in page pixels) as an SVG image in its own place."""
    left, top, right, bottom = box or (0, 0, image.width / SCALE, image.height / SCALE)
    piece, out = image.crop(tuple(round(edge * SCALE) for edge in (left, top, right, bottom))), io.BytesIO()
    piece.save(out, "webp", quality=92, method=6)
    return (f'<image {style} x="{left:g}" y="{top:g}" width="{right - left:g}" height="{bottom - top:g}" preserveAspectRatio="none" '
            f'href="data:image/webp;base64,{base64.b64encode(out.getvalue()).decode()}"/>')


def changed(before, after, box):
    """The part of box where two screenshots differ, in page pixels, or None."""
    crop = tuple(round(edge * SCALE) for edge in box)
    found = ImageChops.difference(before.convert("RGB").crop(crop), after.convert("RGB").crop(crop)).getbbox()
    if not found:
        return None
    left, top, right, bottom = (edge / SCALE for edge in found)
    # Whole multiples of four page pixels are whole screenshot pixels at this scale, so nothing is resampled.
    down, up = (lambda v: int(v // 4) * 4), (lambda v: -int(-v // 4) * 4)
    return (max(box[0], down(box[0] + left)), max(box[1], down(box[1] + top)),
            min(box[2], up(box[0] + right)), min(box[3], up(box[1] + bottom)))


def opened(png):
    return Image.open(io.BytesIO(png)).convert("RGBA")


def widget(browser, base, stats):
    """Pictures of the tree at each line of the session, one with no chats, the alert's and the close button's places, and its size."""
    page = open_page(browser, base, "tree", 840, 1000)
    page.evaluate("""() => {
      window.__sent = []; window.pywebview.api.set_notch = async (...args) => { window.__sent.push(args); return true; };
      window.tokenTrackerCloseInspection();
    }""")

    def box(width, height):
        page.evaluate("([w, h]) => window.tokenTrackerPageBox(w * devicePixelRatio, h * devicePixelRatio, 0)", [width, height])
        page.wait_for_timeout(450)

    def update(row):
        page.evaluate("data => window.__tokenTrackerTest.render(data)", snapshot(stats, *row[1:]))
        page.wait_for_timeout(700)
        page.evaluate("time => document.querySelectorAll('.compact-clock').forEach(el => { el.textContent = time; })", row[0])

    def shoot():
        return rounded(opened(page.screenshot(clip=page.locator(".widget").bounding_box())))

    box(600, 126)
    update(SESSION[0])
    page.evaluate("window.tokenTrackerInspect()")
    page.wait_for_timeout(600)
    for _ in range(3):
        # The widget asks for a height, and may ask again once it has it.
        box(600, page.evaluate("window.__sent.filter(a => a[3] === 'inspect').at(-1)[1]"))
    shots = []
    for index, row in enumerate(SESSION):
        update(row)
        shots.append(shoot())
        if index == ASKING:
            view, count = page.locator(".widget").bounding_box(), page.locator("[data-action='jump-waiting']:visible").first.bounding_box()
            alert = count["x"] + count["width"] / 2 - view["x"], count["y"] + count["height"] / 2 - view["y"]
            x = page.locator("#window-close").bounding_box()
            shut = x["x"] + x["width"] / 2 - view["x"], x["y"] + x["height"] / 2 - view["y"]
    edges = page.evaluate("""() => { const box = document.querySelector('.widget').getBoundingClientRect();
      return [...document.querySelectorAll('.runway-refined-row,.runway-agent')].map(el => el.getBoundingClientRect().top - box.top).concat(
        document.querySelector('.weekly-resets').getBoundingClientRect().top - box.top); }""")
    update(SESSION[0])
    page.add_style_tag(content=".chat{visibility:hidden!important}")
    page.wait_for_timeout(300)
    return shots, shoot(), (alert, shut), sorted({edge for edge in edges if edge > 72})


def widget_film(shots, empty, spots, edges, icon):
    """The icon opens into the tree, a chat asks for an answer, and the widget closes into the icon again."""
    wide, tall = 600, round(shots[0].height / SCALE)
    alert, cross = spots
    film = Film(wide + 2 * MARGIN, tall + 2 * MARGIN, 7.2)
    middle = film.width / 2, film.height / 2
    click, open_at, done, shut = .45, .65, 1.15, 6.0
    # Cut between rows on whole multiples of four page pixels.
    rows = [round(edge / 4) * 4 for edge in edges]
    top, foot = 72, rows[-1] - rows[-1] % 4
    folded, fold = (film.height - top - (tall - foot)) / 2, foot - top

    def unfolds(closed, opened_):
        return film.moves((0, closed), (open_at, closed), (done, opened_), (shut, opened_), (shut + .45, closed))

    film.add(f'<g class="{film.moves((0, "opacity:0"), (open_at, "opacity:0"), (open_at + .2, "opacity:1"), (shut + .3, "opacity:1"), (shut + .55, "opacity:0"))}">',
             f'<g class="{unfolds(f"transform:translate({MARGIN}px,{folded}px)", f"transform:translate({MARGIN}px,{MARGIN}px)")}">')
    film.add(f'<g transform="translate(0 {top})"><g class="{unfolds("transform:scaleY(0)", "transform:scaleY(1)")}"><g transform="translate(0 {-top})">{picture(empty, (0, top, wide, foot))}</g></g></g>')
    starts = [0, 2.1, 2.6, 3.1, 4.75, 5.3]
    parts = {"head": (0, 0, wide, top), "rows": (0, top, wide, foot), "foot": (0, foot, wide, tall)}

    def later(box):
        for index in range(1, len(shots)):
            spot = changed(shots[0], shots[index], box)
            if spot:
                # It stays until the one after has faded in over it.
                end = starts[index + 1] + .2 if index + 1 < len(shots) else None
                film.add(f'<g class="{film.shown(starts[index], end, .18)}">{picture(shots[index], spot)}</g>')

    film.add(picture(shots[0], parts["head"]))
    later(parts["head"])
    film.add(f'<g class="{film.moves((0, "opacity:1"), (shut - .25, "opacity:1"), (shut - .02, "opacity:0"), (film.seconds - .02, "opacity:0"), (film.seconds - .01, "opacity:1"))}">')
    for index, (above, below) in enumerate(zip([top, *rows[1:-1]], [*rows[1:-1], foot])):
        at = done - .2 + index * .1
        film.add(f'<g class="{film.moves((0, "opacity:0;transform:translateY(10px)"), (at, "opacity:0;transform:translateY(10px)"), (at + .35, "opacity:1;transform:translateY(0px)"))}">{picture(shots[0], (0, above, wide, below))}</g>')
    later(parts["rows"])
    film.add("</g>")
    film.add(f'<g class="{unfolds(f"transform:translateY({-fold}px)", "transform:translateY(0px)")}">{picture(shots[0], parts["foot"])}')
    later(parts["foot"])
    film.add("</g></g></g>")
    size = icon.width / SCALE
    film.add(f'<g transform="translate({middle[0]} {middle[1]})"><g class="', film.moves(
        (0, "opacity:1;transform:scale(1)"), (click - .1, "opacity:1;transform:scale(1)"), (click, "opacity:1;transform:scale(.92)"), (click + .12, "opacity:1;transform:scale(1)"),
        (open_at + .08, "opacity:0;transform:scale(1.12)"), (shut + .4, "opacity:0;transform:scale(.8)"), (shut + .75, "opacity:1;transform:scale(1)")),
             f'"><g transform="translate({-size / 2} {-size / 2})">{picture(icon)}</g></g></g>')
    rest, home = (middle[0] + 150, middle[1] + 120), (middle[0] + 12, middle[1] + 22)
    bell, close = (MARGIN + alert[0], MARGIN + alert[1] + 3), (MARGIN + cross[0], MARGIN + cross[1] + 3)
    film.pointer([(0, *home), (open_at + .5, *home), (open_at + 1.2, *rest), (3.3, *rest), (3.95, *bell), (4.8, *bell), (shut - .55, *close), (shut, *close), (shut + .75, *home)],
                 [(click, *home), (4.1, *bell), (shut - .3, *close)])
    film.save("widget")


BARE = """() => {
  // Leave only the graph, on nothing, so that graphs can slide past each other.
  for (let el = document.querySelector('.dash-stage'); el; el = el.parentElement) {
    el.style.setProperty('background', 'transparent', 'important');
    for (const other of el.parentElement?.children || []) if (other !== el && !other.matches('head,style,script,#dash-tooltip') && !other.querySelector('#dash-tooltip')) other.style.setProperty('visibility', 'hidden', 'important');
  }
  const style = document.createElement('style');
  style.textContent = 'html::before,html::after,body::before,body::after,.widget::before,.widget::after,#dashboard-view::before,#dashboard-view::after{display:none!important}';
  document.head.append(style);
}"""


def insights(browser, base):
    """The page itself, then each graph on nothing, with what the pointer rests on; and where those places are."""
    page = open_page(browser, base, "collapsed", 806, 548)
    page.evaluate("localStorage.setItem('branchglanceInsightsMetric', 'cost'); for (const name of ['Codex', 'Claude']) localStorage.setItem('branchglancePlanPrice.' + name, '20'); window.__tokenTrackerTest.openDashboard()")
    page.wait_for_selector(".dash-point")
    page.wait_for_timeout(1500)
    spots, heads, panes = {}, [], []

    def middle(selector, index=0):
        spot = page.locator(selector).nth(index).bounding_box()
        return spot["x"] + spot["width"] / 2, spot["y"] + spot["height"] / 2

    def step():
        page.evaluate("document.querySelector('.dash-arrow[data-dashboard-step=\"1\"]').click()")
        page.mouse.move(150, 30)
        page.wait_for_timeout(700)

    spots["arrow"] = middle('.dash-arrow[data-dashboard-step="1"]')
    page.mouse.move(150, 30)
    for _ in range(3):
        page.wait_for_timeout(400)
        heads.append(opened(page.screenshot()))
        step()
    page.add_style_tag(content=".dash-stage{visibility:hidden!important}.dash-stage *{visibility:hidden!important}")
    page.wait_for_timeout(300)
    heads.append(opened(page.screenshot()))
    page.evaluate("document.head.lastElementChild.remove()")
    page.evaluate(BARE)
    stage = page.locator(".dash-stage").bounding_box()
    for name, selector, picks in (("usage", ".dash-point .dash-hit", (9, 14, 25)), ("models", '.dash-pane[data-pane="models"] .dash-slice-row', (1, 2)),
                                  ("work", '.dash-pane[data-pane="work"] .dash-slice-row', (1, 2))):
        shots = [opened(page.screenshot(omit_background=True))]
        for pick in picks:
            x, y = middle(selector, pick)
            if name == "usage":
                y = 420
            spots[name, pick] = x, y
            page.mouse.move(x, y)
            page.wait_for_timeout(500)
            shots.append(opened(page.screenshot(omit_background=True)))
        panes.append(shots)
        step()
    return heads, panes, spots, stage


def insights_film(heads, panes, spots, stage):
    """The pointer reads a few bars, then goes through models and kinds of work and back to the start."""
    wide, tall = 806, 548
    film = Film(wide + 2 * MARGIN, tall + 2 * MARGIN, 9.6)
    top = int(stage["y"] // 4) * 4
    area = (0, top, wide, tall)
    clicks = [3.0, 5.6, 8.2]
    slides = [at + .1 for at in clicks]
    film.add(f'<defs><clipPath id="window"><rect width="{wide}" height="{tall}" rx="8"/></clipPath><clipPath id="stage"><rect x="12" y="{top}" width="782" height="{tall - top}"/></clipPath></defs>')
    film.add(f'<g transform="translate({MARGIN} {MARGIN})"><g clip-path="url(#window)">{picture(heads[0], (0, 0, wide, top))}')
    # The page under the graphs: its own colours, with no graph on them.
    film.add(picture(heads[3], area))
    for index, head in enumerate(heads[1:3]):
        film.add(f'<g class="{film.shown(slides[index], slides[index + 1] + (.2 if index == 0 else 0), .2)}">{picture(head, (0, 176, wide, top))}</g>')
    shift = lambda count: f"transform:translateX({-782 * count}px)"
    film.add(f'<g clip-path="url(#stage)"><g class="{film.moves((0, shift(0)), *[stop for n, at in enumerate(slides) for stop in ((at, shift(n)), (at + .5, shift(n + 1)))])}">')
    looks = [[(.75, 1.4), (1.4, 1.95), (1.95, 2.55)], [(3.95, 4.5), (4.5, 5.1)], [(6.55, 7.1), (7.1, 7.7)]]
    for index, (shots, times) in enumerate(zip(panes, looks)):
        film.add(f'<g transform="translate({782 * index} 0)">')
        # One look gives way to the next at the same moment, so the graph never dims in between.
        film.add(f'<g class="{film.moves((0, "opacity:1"), (times[0][0], "opacity:1"), (times[0][0] + .16, "opacity:0"), (times[-1][1], "opacity:0"), (times[-1][1] + .16, "opacity:1"))}">{picture(shots[0], area)}</g>')
        for shot, (start, end) in zip(shots[1:], times):
            film.add(f'<g class="{film.shown(start, end)}">{picture(shot, area)}</g>')
        film.add("</g>")
    film.add(f'<g transform="translate({782 * 3} 0)">{picture(panes[0][0], area)}</g></g></g></g></g>')
    place = lambda key: (spots[key][0] + MARGIN, spots[key][1] + MARGIN)
    home, arrow = (330, 330), place("arrow")
    path = [(0, *home), (.2, *home), (.75, *place(("usage", 9))), (1.0, *place(("usage", 9))), (1.4, *place(("usage", 14))), (1.6, *place(("usage", 14))), (1.95, *place(("usage", 25))), (2.3, *place(("usage", 25))),
            (2.9, *arrow), (3.3, *arrow), (3.95, *place(("models", 1))), (4.35, *place(("models", 1))), (4.55, *place(("models", 2))), (4.95, *place(("models", 2))),
            (5.5, *arrow), (5.9, *arrow), (6.55, *place(("work", 1))), (6.95, *place(("work", 1))), (7.15, *place(("work", 2))), (7.55, *place(("work", 2))),
            (8.1, *arrow), (8.5, *arrow), (9.3, *home)]
    film.pointer(path, [(at, *arrow) for at in clicks])
    film.save("insights")


def stage(page, width, height):
    """The plain backdrop every picture shares: the same margin on all four sides."""
    page.set_viewport_size({"width": width, "height": height})
    page.set_content(f"""<style>html,body{{margin:0;background:transparent}}
      div{{width:{width}px;height:{height}px;box-sizing:border-box;border:1px solid #ffffff1f;border-radius:14px;background:#10131c}}</style><div></div>""")
    return opened(page.screenshot(omit_background=True))


def app_icon(page):
    page.set_viewport_size({"width": 144, "height": 144})
    svg = (OUT.parents[1] / "assets" / "brand" / "icon-tile.svg").read_text(encoding="utf-8")
    svg = re.sub(r'width="512" height="512"', 'width="136" height="136"', svg, count=1)
    page.set_content(f"<style>html,body{{margin:0;background:transparent}}body>svg{{display:block}}</style>{svg}")
    return opened(page.screenshot(omit_background=True, clip={"x": 0, "y": 0, "width": 136, "height": 136}))


def rounded(image):
    """Round the window's corners, as Windows does."""
    mask = Image.new("L", (image.width * 2, image.height * 2), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, mask.width - 1, mask.height - 1), round(16 * SCALE), fill=255)
    image.putalpha(mask.resize(image.size, Image.LANCZOS))
    return image


def still(page, name, window):
    frame = stage(page, round(window.width / SCALE) + 2 * MARGIN, round(window.height / SCALE) + 2 * MARGIN)
    frame.alpha_composite(window, (round(MARGIN * SCALE), round(MARGIN * SCALE)))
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
            shots, empty, spots, edges = widget(browser, base, data["/api/stats"])
            widget_film(shots, empty, spots, edges, app_icon(page))
            still(page, "widget", shots[ASKING])
            heads, panes, spots, area = insights(browser, base)
            insights_film(heads, panes, spots, area)
            still(page, "insights", rounded(heads[0].copy()))
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
