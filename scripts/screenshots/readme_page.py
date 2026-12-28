"""Render the README's pictures below and above the opening animation: the headline, the button, and what Insights answers.

Needs Playwright, Pillow and Microsoft Edge. The panels are the real Insights page on one fictional month with its date
fixed, so every run gives the same numbers. The flow chart is drawn from that same month. Writes to docs/images.
"""

import collections
import datetime as dt
import functools
import json
import math
import re
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

import readme_images as base
from readme_images import drawn, opened, save, webp_uri

NOW = dt.datetime(2026, 12, 27, 19, 52).astimezone()
# Days a limit was hit. Every other day has a reading below it, which the app needs before it compares them.
HIT = {"2026-12-01": "Claude", "2026-12-08": "Codex", "2026-12-15": "Claude", "2026-12-16": "Claude", "2026-12-22": "Claude", "2026-12-25": "Codex"}
VIOLET, ORANGE = "#8a6cff", "#e8813f"  # Codex and Claude, as in the app
WIDE, PHONE = 838, 326  # how wide GitHub shows a README
TITLE = {WIDE: 28, PHONE: 24}

# What the release changed: value, what it was, what it is. MEASURED says whether these come from the release's own runs.
MEASURED = False
NUMBERS = (("7%", "was 27% in 0.6.0", "of one core, chat list open"),
           ("322 MB", "was 475 in 0.6.0", "memory, the whole app"),
           ("&lt;1%", "was 17% in 0.5.0", "of one core, widget closed"))
CHANGES = ("Insights for This 5h and This week", "The time you run out at this pace", "What was different on limit days")


# The app's own panels

# On a phone the days panel is narrower than the app makes it: every other date goes, and the words the caption already says.
NARROW = """() => { const panel = document.querySelector('#dashboard-insights [data-id=days]'), chosen = panel.textContent.includes('Limit days');
  const walk = document.createTreeWalker(panel, NodeFilter.SHOW_TEXT), hide = [];
  while (walk.nextNode()) hide.push(walk.currentNode.parentElement);
  for (const el of hide) { const text = el.textContent.trim();
    if (/^Dec (8|22)$/.test(text)) el.style.visibility = 'hidden';
    if (text === 'Brighter = more spent' || (text === 'Each day' && chosen)) el.style.display = 'none'; }
  const note = panel.querySelector('.red');
  if (note) for (const node of [...note.parentElement.childNodes]) if (node !== note) { if (node.nodeType === 3) node.data = ''; else node.style.display = 'none'; } }"""
UNROLL = """() => { for (let el = document.querySelector('#dashboard-insights .iw'); el && el !== document.body; el = el.parentElement)
  for (const [name, value] of [['height', 'auto'], ['max-height', 'none'], ['overflow', 'visible']]) el.style.setProperty(name, value, 'important'); }"""


def sample():
    """One month of made-up use, and the server's answers built on it."""
    month = base.month(now=NOW.timestamp())
    data = base.payloads(insights=lambda range_name="30d": json.loads(json.dumps(month)) if range_name == "30d" else base.month(range_name, NOW.timestamp()))
    days = [(NOW.date() - dt.timedelta(days=ago)).isoformat() for ago in range(30)]
    data["/api/insights"]["limitDays"] = [{"date": day, "provider": HIT.get(day, "Claude"), "fiveHour": 100.0 if day in HIT else 40.0 + ago * 7 % 45,
                                           "weekly": None, "hit": day in HIT} for ago, day in enumerate(days)]
    return month, data


def panels(browser, url, wide, ratio):
    """The panels at rest, after a click on the limit days, and with one model chosen; and where that click lands."""
    page, errors = base.open_page(browser, url, "tree", max(wide, 300), 1700, ratio, NOW)
    page.set_default_timeout(5000)
    page.add_style_tag(content=f"#dashboard-view:not([hidden]){{width:{wide}px!important;min-width:0!important;max-width:{wide}px!important}}")
    page.evaluate(base.OPEN_INSIGHTS)
    page.locator("#dashboard-insights .iw:not(.loading)").wait_for()
    page.evaluate(UNROLL)
    panel = lambda name: page.locator(f"#dashboard-insights [data-id={name}]").first
    shoot = lambda name: opened(panel(name).screenshot(animations="disabled", omit_background=True))

    def settle():
        page.mouse.move(1, 1)
        page.wait_for_timeout(700)
        page.evaluate(base.SET_CLOCK)
        page.evaluate(base.WHOLE_LISTS, True)
        if wide < 300:
            page.evaluate(NARROW)
        page.wait_for_timeout(200)

    settle()
    shots = {("rest", name): shoot(name) for name in ("days", "chats")}
    note, days = page.locator("#dashboard-insights .red").first, panel("days").bounding_box()
    box = note.bounding_box()
    target = ((box["x"] - days["x"] + box["width"] * .62) / wide, (box["y"] - days["y"] + box["height"] * .82) / wide)
    note.click()
    settle()
    shots.update({("limit", name): shoot(name) for name in ("days", "chats")})
    said = re.search(r"Limit days\s*(\$\d+),\s*others\s*(\$\d+)", panel("days").inner_text())
    if not said:
        raise RuntimeError("the days panel doesn't compare limit days: " + panel("days").inner_text()[:200])
    page.get_by_text("Clear", exact=True).first.click()
    settle()
    panel("work").get_by_text("Opus 5.6", exact=True).first.click()
    settle()
    shots["work"] = shoot("work")
    if errors:
        raise RuntimeError("\n".join(errors))
    page.context.close()
    return shots, target, said.groups()


# Words and pictures side by side

def title(words, under, size):
    return (f"<div style='font-weight:600;font-size:{size}px;letter-spacing:-.025em;line-height:1.2'>{words}</div>"
            f"<div style='font-size:18px;line-height:1.4;color:var(--sub);margin:6px 0 14px'>{under}</div>")


def shown(image):
    return f"<img style='display:block;width:100%;border-radius:18px' src='{webp_uri(image, 100)}'>"


def both_themes(browser, name, html, wide, ratio=2):
    for theme in base.TEXT:
        save(drawn(browser, html(theme) if callable(html) else html, wide, theme, ratio), f"{name}-{theme}")


def limit_days(shots, target):
    """Each day and the chats side by side; the pointer clicks the red note and only the days that hit a limit stay lit."""
    wide, gap = 1676, 36
    half = (wide - gap) // 2
    scenes = {}
    for scene in ("rest", "limit"):
        pair = [shots[scene, name] for name in ("days", "chats")]
        pair = [image.resize((half, round(image.height * half / image.width)), Image.LANCZOS) for image in pair]
        tall = max(image.height for image in pair)
        scenes[scene] = Image.new("RGB", (wide, tall), "#050507")
        for at, image in zip((0, half + gap), pair):
            scenes[scene].paste(image, (at, 0), image)
    rest, limit = scenes["rest"], scenes["limit"]
    mask = Image.new("L", (wide * 2, tall * 2), 0)
    for at in (0, half + gap):
        ImageDraw.Draw(mask).rounded_rectangle((at * 2, 0, (at + half) * 2 - 1, tall * 2 - 1), 72, fill=255)
    mask = mask.resize((wide, tall), Image.LANCZOS)
    x, y = (at * half for at in target)

    def pointed(left, top, press=1.0):
        arrow = Image.new("RGBA", (400, 560))
        points = [(px * 20, py * 20) for px, py in ((2, 2), (2, 22), (7, 17.4), (10.6, 25.4), (14.2, 23.8), (10.6, 16), (17.6, 16))]
        pen = ImageDraw.Draw(arrow)
        pen.polygon(points, fill="#fff")
        pen.line(points + points[:2], fill="#000", width=30, joint="curve")
        size = int(52 * press)
        arrow, frame = arrow.resize((size, int(size * 1.4)), Image.LANCZOS), rest.copy()
        frame.paste(arrow, (int(left), int(top)), arrow)
        return frame

    def cut(image, to=wide):
        image = image.convert("RGBA")
        image.putalpha(mask)
        return image if to == wide else image.resize((to, round(tall * to / wide)), Image.LANCZOS)

    save(cut(limit), "limit")
    # Straight cuts: any fade between the two garbles the words.
    frames = [(limit, 4200), (rest, 900)]
    for step in range(1, 17):
        left = (1 - step / 16) ** 3 * 330
        frames.append((pointed(x + left, y + left), 40))
    frames += [(pointed(x, y), 350), (pointed(x, y, .86), 110), (pointed(x, y), 110)]
    images = [cut(image, 1257) for image, _ in frames]
    images[0].save(base.OUT / "limit-play.webp", save_all=True, append_images=images[1:], duration=[time for _, time in frames], loop=0, quality=82, method=6)


# Where the money went

def spend(month):
    """Dollars for each model and kind of work."""
    at, dollars = month["columns"].index, collections.Counter()
    for row in month["rows"]:
        dollars[row[1], row[2]] += sum(row[at(name)] or 0 for name in ("costOut", "costNew", "costRead")) / 1e6
    return dollars


def flow(month):
    """The desktop and the phone drawing, and the total they add up to."""
    dollars, names = spend(month), {}
    known = {"gpt-6.2-sol": "GPT-6.2 Sol", "gpt-6.1-terra": "GPT-6.1 Terra", "claude-opus-5-6": "Opus 5.6", "claude-sonnet-5-6": "Sonnet 5.6", "claude-haiku-5-5": "Haiku 5.5"}
    used = {model for model, _ in dollars}
    for number, model in enumerate(month["models"]):
        if number in used:
            names[number] = known[model[1]]  # a new model in the fixture needs a name and a place here
    order = sorted(names, key=lambda number: list(known.values()).index(names[number]))
    kinds = sorted({kind for _, kind in dollars}, key=lambda kind: -sum(dollars[model, kind] for model in order))
    codex = [model for model in order if names[model].startswith("GPT")]
    colour = lambda model: VIOLET if model in codex else ORANGE
    pale = {VIOLET: "#b3a8ff", ORANGE: "#f0a06e"}
    usd = lambda value: f"${value:,.0f}"
    by_model = {model: sum(dollars[model, kind] for kind in kinds) for model in order}
    by_kind = {kind: sum(dollars[model, kind] for model in order) for kind in kinds}
    sides = [sum(value for model, value in by_model.items() if (model in codex) == first) for first in (True, False)]
    total, kind_name = sum(sides), lambda kind: month["kinds"][kind].capitalize()

    def slots(values, scale, least, start, span):
        """Where each amount starts, its middle and its size, spread over the span with room for its label."""
        rooms = [max(value * scale, room) for value, room in zip(values, least)]
        gap, places = (span - sum(rooms)) / (len(rooms) - 1), []
        if gap < 0:
            raise RuntimeError("the flow chart's labels don't fit")
        for room, value in zip(rooms, values):
            places.append((start + (room - value * scale) / 2, start + room / 2, value * scale))
            start += room + gap
        return places

    def ribbon(flip, from0, from1, y0, to0, to1, y1, fill, opacity):
        middle, line = (y0 + y1) / 2, .8 if min(abs(from1 - from0), abs(to1 - to0)) > 5 else 0
        at = (lambda x, y: f"{y:.1f} {x:.1f}") if flip else (lambda x, y: f"{x:.1f} {y:.1f}")
        return (f"<path d='M{at(from0, y0)}C{at(from0, middle)} {at(to0, middle)} {at(to0, y1)}L{at(to1, y1)}C{at(to1, middle)} {at(from1, middle)} {at(from1, y0)}Z' "
                f"fill='{fill}' fill-opacity='{opacity}' stroke='#07090e' stroke-width='{line}'/>")

    def text(x, y, words, size, fill="#f2f0ea", weight=600, anchor="middle"):
        return f"<text x='{x:.1f}' y='{y:.1f}' font-family='G' font-size='{size}' font-weight='{weight}' fill='{fill}' text-anchor='{anchor}' letter-spacing='-.02em'>{words}</text>"

    def bar(x, y, wide, tall, fill="#f2f0ea"):
        return f"<rect x='{x:.1f}' y='{y:.1f}' width='{wide:.1f}' height='{tall:.1f}' rx='2' fill='{fill}'/>"

    def frame(wide, tall, body):
        return f"<svg width='{wide}' height='{tall}' viewBox='0 0 {wide} {tall}' style='display:block;border-radius:18px'><rect width='{wide}' height='{tall}' fill='#07090e'/>{body}</svg>"

    def flows(flip, scale, models, works, y0, y1):
        start = {model: models[i][0] for i, model in enumerate(order)}
        end = {kind: works[i][0] for i, kind in enumerate(kinds)}
        parts = []
        for model in order:
            for kind in kinds:
                size = dollars[model, kind] * scale
                parts.append((size, ribbon(flip, start[model], start[model] + size, y0, end[kind], end[kind] + size, y1, colour(model), .85 if size > 12 else .95)))
                start[model] += size
                end[kind] += size
        return "".join(part for _, part in sorted(parts, key=lambda part: -part[0]))  # thin ones on top

    room = {"GPT-6.1 Terra": 118, "Sonnet 5.6": 98, "Haiku 5.5": 92}
    wide, margin, scale, y = WIDE, 32, .44, (66, 138, 208, 372)
    span = wide - 2 * margin
    top_scale = span / total * .985
    models = slots([by_model[model] for model in order], scale, [room.get(names[model], 0) for model in order], margin, span)
    works = slots([by_kind[kind] for kind in kinds], scale, [80 if kind_name(kind) == "Check" else 64 if kind_name(kind) == "Other" else 0 for kind in kinds], margin, span)
    body = ""
    for (x, _, size), side, who, fill in zip(slots(sides, top_scale, [0, 0], margin, span), sides, ("Codex", "Claude"), (VIOLET, ORANGE)):
        body += (f"<text x='{x:.1f}' y='44' font-family='G' font-size='22' font-weight='600' letter-spacing='-.02em' fill='{pale[fill]}'>{who} "
                 f"<tspan fill='#f2f0ea'>{usd(side)}</tspan></text>") + bar(x, 58, size, 10, fill)
        for place, model in zip(models, order):
            if colour(model) == fill:
                part = by_model[model] * top_scale
                body += ribbon(False, x, x + part, y[0], place[0], place[0] + place[2], y[1], fill, .85)
                x += part
    for (x, middle, size), model in zip(models, order):
        body += (bar(x, y[1], size, 5, colour(model)) + text(middle, y[1] + 31, names[model], 18, pale[colour(model)])
                 + text(middle, y[1] + 56, usd(by_model[model]), 18) + bar(x, y[2], size, 5, colour(model)))
    body += flows(False, scale, models, works, y[2] + 5, y[3])
    for (x, middle, size), kind in zip(works, kinds):
        body += bar(x, y[3], size, 6) + text(middle, y[3] + 36, usd(by_kind[kind]), 22) + text(middle, y[3] + 61, kind_name(kind), 18, "#c3c8d2", 500)
    desktop = frame(wide, y[3] + 88, body)

    # The same on its side for a phone.
    wide, margin, scale, left, right = PHONE, 14, .29, 136, 226
    models = slots([by_model[model] for model in order], scale, [50] * len(order), 64, 470)
    works = slots([by_kind[kind] for kind in kinds], scale, [50] * len(kinds), 64, 470)
    body = "".join(f"<text x='{x}' y='38' text-anchor='{anchor}' font-family='G' font-size='18' font-weight='600' fill='{pale[fill]}'>{who} <tspan fill='#f2f0ea'>{usd(side)}</tspan></text>"
                   for x, anchor, who, side, fill in ((margin, "start", "Codex", sides[0], VIOLET), (wide - margin, "end", "Claude", sides[1], ORANGE)))
    body += flows(True, scale, models, works, left + 5, right)
    for (x, middle, size), model in zip(models, order):
        body += (bar(left, x, 5, size, colour(model)) + text(margin, middle - 3, names[model], 18, pale[colour(model)], anchor="start")
                 + text(margin, middle + 18, usd(by_model[model]), 18, anchor="start"))
    for (x, middle, size), kind in zip(works, kinds):
        body += (bar(right, x, 5, size) + text(right + 12, middle - 3, kind_name(kind), 18, "#c3c8d2", 500, "start")
                 + text(right + 12, middle + 18, usd(by_kind[kind]), 18, anchor="start"))
    return {WIDE: desktop, PHONE: frame(wide, 558, body)}, usd(total)


# The headline

def headline_words(size):
    """The three lines. "agents" sits on a chat card with its agents' sheet under it, as in the widget."""
    edge = max(1.5, size * .03)
    sheet = (f"<i style='position:absolute;z-index:-1;left:{size * .12:.1f}px;right:{size * .12:.1f}px;top:30%;bottom:{-size * .11:.1f}px;"
             f"border-radius:{size * .2:.0f}px;background:#08080c;border:1px solid #2b2d38;border-bottom:{edge:.1f}px solid {VIOLET}'></i>")
    card = (f"<span id=card style='position:relative;display:inline-block;line-height:1;padding:{size * .17:.1f}px {size * .3:.1f}px {size * .27:.1f}px;"
            f"margin:0 {size * .12:.1f}px;color:#fff;isolation:isolate'>{sheet}<i style='position:absolute;z-index:0;inset:0;border-radius:{size * .24:.0f}px;"
            f"background:radial-gradient(ellipse at 50% 120%,{ORANGE}55,transparent 60%),#050507;border:1px solid #2b2d38;border-bottom:{edge:.1f}px solid {ORANGE}'></i>"
            "<b style='position:relative;font-weight:600'>agents</b></span>")
    return (f"<div style='text-align:center;font-weight:600;font-size:{size}px;line-height:1.6;letter-spacing:-.035em;padding:0 0 {size * .3:.0f}px;white-space:nowrap'>"
            f"Know what your<br>{card}<br>are up to.</div>")


# Edge and mark colours. The marks are their owners', drawn upright and unaltered. Large: read by Branchglance. Small: not yet.
LOGOS = {"claude": (ORANGE, "#D97757"), "openai": (VIOLET, "#ffffff"), "gemini": ("#3a3d49", "#8ab4f8"), "grok": ("#3a3d49", "#ffffff")}
# Which side of the word, how far from its edge, how far below its middle, and how big.
SPOTS = {WIDE: {"claude": (-1, 58, 2, 72), "openai": (1, 58, 2, 72), "gemini": (-1, 134, 14, 48), "grok": (1, 134, 14, 48)},
         PHONE: {"claude": (-1, 32, 1, 44), "openai": (1, 32, 1, 44), "gemini": (-1, 77, 9, 30), "grok": (1, 77, 9, 30)}}


def logo_card(name, number, x, y, size):
    edge, fill = LOGOS[name]
    svg = (Path(__file__).parent / "agent-logos" / f"{name}.svg").read_text(encoding="utf-8")
    box = float(re.search(r'viewBox="0 0 (\d+)', svg)[1])
    mark = svg[svg.index("</title>") + 8:svg.index("</svg>")]
    half, corner, scale = size / 2, size * .25, size * .54 / box
    seconds = (7, 8.5, 6.5, 9)[number]
    underline = (f"M{-half + corner * .35:.1f} {half - corner * .35:.1f}Q{-half + corner * .6:.1f} {half} {-half + corner:.1f} {half}"
                 f"H{half - corner:.1f}Q{half - corner * .6:.1f} {half} {half - corner * .35:.1f} {half - corner * .35:.1f}")
    return (f"<g transform='translate({x:.1f} {y:.1f})'><g class='f' style='--u:-{max(3, size * .07):.1f}px;animation-duration:{seconds}s;animation-delay:-{number * 1.7:.1f}s'>"
            f"<rect x='{-half}' y='{-half}' width='{size}' height='{size}' rx='{corner}' fill='#050507' stroke='#2b2d38'/>"
            f"<path d='{underline}' fill='none' stroke='{edge}' stroke-width='2' stroke-linecap='round'/>"
            f"<g transform='scale({scale:.4f}) translate({-box / 2} {-box / 2})' fill='{fill}' color='{fill}'>{mark}</g></g></g>")


def headline(browser, wide, theme):
    words, (left, right, middle) = drawn(browser, headline_words(56 if wide == WIDE else 36), wide, theme, 2 if wide == WIDE else 3,
                                         "(() => { const box = document.querySelector('#card').getBoundingClientRect(); return [box.left, box.right, (box.top + box.bottom) / 2]; })()")
    tall = round(words.height * wide / words.width)
    cards = "".join(logo_card(name, number, (right if side > 0 else left) + side * away, middle + down, size)
                    for number, (name, (side, away, down, size)) in enumerate(SPOTS[wide].items()))
    svg = (f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {wide} {tall}' width='{wide}' height='{tall}'><style>.f{{animation:f 7s ease-in-out infinite}}"
           "@keyframes f{50%{transform:translateY(var(--u))}}@media(prefers-reduced-motion:reduce){.f{animation:none}}</style>"
           f"<image href='{webp_uri(words)}' width='{wide}' height='{tall}'/>{cards}</svg>")
    (base.OUT / f"headline{'-phone' if wide == PHONE else ''}-{theme}.svg").write_text(svg, encoding="utf-8", newline="\n")


BUTTON = ("<div style='display:flex;justify-content:center'><div style='background:#b9adf5;color:#0b0b0d;font:600 22px G;white-space:nowrap;"
          "padding:15px 34px;border-radius:14px'>Download for Windows</div></div>")


def whats_new(tall=None):
    rows = "".join(f"<div><div style='display:flex;align-items:baseline;gap:10px'><span style='font-size:28px;line-height:1.15;font-weight:600;letter-spacing:-.03em;color:#f2f0ea'>{value}</span>"
                   f"<span style='font-size:18px;color:#9aa1ae'>{was}</span></div><div style='font-size:18px;line-height:1.3;color:#c3c8d2'>{what}</div></div>" for value, was, what in NUMBERS)
    lines = "".join(f"<div style='font-size:18px;line-height:1.3;color:#f2f0ea;text-wrap:balance'>{line}</div>" for line in CHANGES)
    height = f"height:{tall}px;" if tall else ""
    return (f"<div style='background:#050507;border:1px solid #1d2130;border-radius:18px;padding:18px;{height}display:flex;flex-direction:column;justify-content:space-between;gap:16px'>"
            f"{rows}<div style='border-top:1px solid #2b2d38;padding-top:16px;display:grid;gap:10px'>{lines}</div></div>")


def main():
    month, data = sample()
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(base.Handler, responses=data))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge")
            shots, target, (limit, other) = panels(browser, url, 320, 3)
            narrow, _, _ = panels(browser, url, 264, 4)
            charts, total = flow(month)
            limit_days(shots, target)
            both = shown(narrow["limit", "days"]) + "<div style='height:12px'></div>" + shown(narrow["limit", "chats"])
            save(drawn(browser, both, PHONE, ratio=3), "limit-phone")
            save(drawn(browser, BUTTON, 330), "download")
            work = shown(shots["work"])
            level = round(407 * shots["work"].height / shots["work"].width)  # What's new ends where Work ends
            new = "Measured on the same PC." if MEASURED else "<span style='color:%s'>Placeholders, to be re-measured.</span>"
            for wide, suffix, ratio in ((WIDE, "", 2), (PHONE, "-phone", 3)):
                size = TITLE[wide]
                for theme in base.TEXT:
                    headline(browser, wide, theme)
                both_themes(browser, f"asktitle{suffix}", title("What eats your limits?", f"One click on the red note: limit days average {limit}, other days {other}.", size), wide, ratio)
                both_themes(browser, f"river{suffix}", title(f"Where did {total} go?", "30 days, by model and kind of work.", size) + charts[wide], wide, ratio)
                asked = title("Which model works where?", "Click one. This is Opus 5.6.", size)
                news = lambda theme: title("What's new in 0.7.0", new if MEASURED else new % ("#ffd84d" if theme == "dark" else "#8a5a00"), size)
                if wide == WIDE:
                    both_themes(browser, "work", f"<div style='padding-right:9px'>{asked}{work}</div>", 416)
                    both_themes(browser, "new", lambda theme: f"<div style='padding-left:9px'>{news(theme)}{whats_new(level)}</div>", 416)
                else:
                    both_themes(browser, "work-phone", f"{asked}{work}<div style='height:32px'></div>", wide, ratio)
                    both_themes(browser, "new-phone", lambda theme: news(theme) + whats_new(), wide, ratio)
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
    # The page repeats these for readers who can't see the pictures.
    readme = (base.ROOT / "README.md").read_text(encoding="utf-8")
    missing = [words for words in (f"Limit days average {limit}, other days {other}", f"Where did {total} go?") if words not in readme]
    if missing:
        sys.exit(f"README.md's picture descriptions don't say: {missing}")


if __name__ == "__main__":
    main()
