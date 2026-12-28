"""Render the README's opening animation: the closed widget opens, one chat shows its agents, and it closes again.

Needs Playwright, Pillow and Microsoft Edge. Writes widget.svg and widget-phone.svg to docs/images, each with a .webp still. The widget is the real page
on fictional data, on the app's own dark. Only transforms and opacity move, so every screen plays it at its own rate.
A reader who has motion turned off sees one still moment of the same film, the open widget.
"""

import functools
import threading
from http.server import ThreadingHTTPServer

from PIL import Image
from playwright.sync_api import sync_playwright

import readme_images as base
from readme_images import down, picture, up

SECONDS, STILL = 8.5, 4.35  # the loop, and the moment shown to readers without motion
OPEN, OPENED = 1.5, 2.15
REST, SPREAD = 2.65, 2.9  # the pointer rests on a chat, then its agents show
TICK = 4.05  # the numbers move on once
LEAVE, FOLD, SHUT = 5.45, 5.65, 6.4
HOME = 8  # the pointer is back where it started
CHATS = {name: doing for name, doing in base.SESSION.items() if name not in ("question", "docs-review")}
CHATS["docs"] = (16, "ask", 65)  # one chat needs you
LATER = {**CHATS, "lead": (13, "editing", 85), "worker": (11, "testing", 82), "docs": (16, "ask", 65)}


def calm(stats):
    """The same limits, all of them on pace."""
    stats = base.copy.deepcopy(stats)
    for provider, percent, days in zip(stats["providers"], (44, 26), (4, 5.1)):
        provider["weekly"] = {**provider["weekly"], "percent": percent, "resetAt": (base.dt.datetime.now().timestamp() + days * 86400)}
    return stats


def hero(name, size, at, shots, places, behind):
    """at is where the widget lies, as (x, y, scale)."""
    wide = base.WIDGET_WIDE
    film = base.Film(*size, SECONDS, still=STILL)
    move = lambda y: f"transform:translateY({y}px)"
    fades = lambda *stops: film.moves(*[(at, f"opacity:{value}") for at, value in stops])
    closed, folded, open_ = (round(shots[each].height / base.SCALE) for each in ("closed", "folded", "open"))
    head, split = down(places["head"]), down(places["split"])
    foot, delta = open_ - (closed - head), open_ - folded
    opened_split, low = split + delta, foot - delta
    if delta <= 0 or abs(places["opened"] - places["split"] - delta) > 4:
        raise RuntimeError(f"the open chat grew by {places['opened'] - places['split']} but the window by {delta}")
    room, gone, closing, shut_end = SPREAD + .5, FOLD + .2, FOLD + .65, SHUT + .6

    film.add('<g transform="translate({:.2f} {:.2f}) scale({:.5f})">'.format(*at))
    # Each card comes from under the one that moves down to make room, and is covered by it on the way back.
    first, second = [up(end) for end in places["agents"]]
    pieces = ((0, head, wide, first), (SPREAD - .05, SPREAD + .05), (closing - .05, closing + .05)), \
             ((0, first, wide, second), (SPREAD + .12, SPREAD + .36), (FOLD + .25, FOLD + .45)), \
             ((0, second, wide, opened_split), (SPREAD + .28, SPREAD + .52), (FOLD + .12, FOLD + .32))
    now_and_later = lambda name, later, box: f'{picture(shots[name], box)}<g class="{film.shown(TICK, None, .2)}">{picture(shots[later], box)}</g>'
    film.add(f'<g class="{fades((OPEN + .3, 0), (OPEN + .55, 1), (SHUT, 1), (SHUT + .2, 0))}">')
    film.add(f'<g class="{fades((SPREAD + .05, 1), (SPREAD + .25, 0), (closing - .2, 0), (closing - .05, 1))}">{now_and_later("folded", "folded-later", (0, head, wide, split))}</g>')
    for box, come, leave in pieces:
        film.add(f'<g class="{fades((come[0], 0), (come[1], 1), (leave[0], 1), (leave[1], 0))}">{now_and_later("open", "later", box)}</g>')
    film.add('</g>', f'<g class="{fades((OPEN + .55, 0), (OPEN + .8, 1), (SHUT - .25, 1), (SHUT, 0))}">',
             f'<g class="{film.moves((SPREAD, move(0)), (room, move(delta)), (gone, move(delta)), (closing, move(0)))}">{now_and_later("folded", "folded-later", (0, split, wide, low))}</g></g>')
    # The limits above the list, and the weekly line that the list pushes down.
    film.add(picture(shots["open"], (0, 0, wide, head)))
    film.add(f'<g class="{film.moves((OPEN, move(head - foot)), (OPENED, move(-delta)), (SPREAD, move(-delta)), (room, move(0)), (gone, move(0)), (closing, move(-delta)), (SHUT, move(-delta)), (shut_end, move(head - foot)))}">',
             f'{picture(shots["open"], (0, foot, wide, open_))}</g>')
    film.add(f'<g class="{fades((OPEN - .1, 1), (OPEN, 0), (shut_end, 0), (shut_end + .1, 1))}">{picture(shots["closed"])}</g>')
    chat = places["chat"]
    home, strip, away = (wide * .5, closed * 4.6), (wide * .22, head * .74), (chat[0] + 60, opened_split + 330)
    film.pointer([(0, *home), (.5, *home), (OPEN - .2, *strip), (OPENED, *strip), (REST, *chat), (LEAVE - .3, *chat), (SHUT, *away), (SHUT + .5, *away), (HOME, *home)], [])
    film.add("</g>")
    film.save(name, behind)


EDGE = 12  # above and below the widget on a phone
ROW = 90  # screenshot pixels one more row of limits takes: 40 canvas units


def two_rows(strip):
    """One strip of limits with Claude's half moved under Codex's, on the same left and right edges. Sizes are screenshot pixels."""
    black, wide, tall = (0, 0, 0, 255), strip.width, strip.height
    words, bar = strip.crop((0, 20, wide, 66)), strip.crop((825, 66, 1315, 98))
    label = strip.crop((20, 20, 225, 98))
    strip = strip.copy()
    strip.paste(black, (230, 97, 1330, 104))
    out = Image.new("RGBA", (wide, tall + ROW), (0, 0, 0, 0))
    out.paste(strip.crop((0, 0, wide, 98)), (0, 0))
    out.paste(strip.crop((0, 98, wide, 99)).resize((wide, ROW)), (0, 98))
    out.paste(strip.crop((0, 98, wide, tall)), (0, 98 + ROW))
    out.paste(black, (780, 15, 1330, 98))
    out.paste(words.crop((815, 0, 1100, 46)), (230, 20 + ROW))
    out.paste(words.crop((1100, 0, 1318, 46)), (545, 20 + ROW))
    out.paste(bar.resize((520, 32), Image.LANCZOS), (240, 66 + ROW))
    out.paste(black, (20, 20, 225, 98))
    out.paste(label, (20, 20 + ROW // 2))
    return out


def stacked(image):
    """The widget for a phone: each provider's limits on their own row, so the picture's edge cuts no number in half."""
    image, strip = image.convert("RGBA"), 110
    wide, tall = image.size
    out = Image.new("RGBA", (wide, tall + 2 * ROW), (0, 0, 0, 0))
    out.paste(image.crop((0, strip, wide, tall - strip)), (0, strip + ROW))
    out.paste(two_rows(image.crop((0, 0, wide, strip))), (0, 0))
    out.paste(two_rows(image.crop((0, tall - strip, wide, tall))), (0, tall - strip + ROW))
    return out


def lower(places):
    """The same places in the stacked picture, one row further down."""
    down = ROW / base.SCALE
    move = {"chat": lambda at: (at[0], at[1] + down), "agents": lambda ends: [end + down for end in ends]}
    return {name: move.get(name, lambda at: at + down)(value) for name, value in places.items()}


QUESTION = "Will your limits last?", "The white mark is an even pace."


def ask(browser, name, size, room, up, html):
    """Put the question under the widget's own weekly limits, inside the same picture."""
    wide, tall = size
    words = base.drawn(browser, html, wide, ratio=3)
    path = base.OUT / f"{name}.svg"
    svg = path.read_text(encoding="utf-8")
    edge = '<g clip-path="url(#edge)">'
    for old, new in ((f'width="{wide}" height="{tall}" viewBox="0 0 {wide} {tall}"', f'width="{wide}" height="{tall + room}" viewBox="0 0 {wide} {tall + room}"'),
                     (f'<rect width="{wide}" height="{tall}" rx="14"/>', f'<rect width="{wide}" height="{tall + room}" rx="14"/>'),
                     (edge, f'{edge}<rect width="{wide}" height="{tall + room}" fill="#070b11"/>')):
        if old not in svg:
            raise RuntimeError(f"{name}.svg has no {old}")
        svg = svg.replace(old, new, 1)
    end = svg.rindex("</g>")
    picture = f'<image x="0" y="{tall - up}" width="{wide}" height="{words.height * wide / words.width:.2f}" href="{base.webp_uri(words, 94)}"/>'
    path.write_text(svg[:end] + picture + svg[end:], encoding="utf-8", newline="\n")


def films(browser, shots, places):
    def backdrop(width, height):
        page = browser.new_page(device_scale_factor=base.SCALE)
        try:
            return base.stage(page, width, height)
        finally:
            page.close()

    margin, width = 24, 860
    zoom = (width - 2 * margin) / base.WIDGET_WIDE
    height = round(shots["open"].height / base.SCALE * zoom) + 2 * margin
    hero("widget", (width, height), (margin, margin, zoom), shots, places, backdrop(width, height))
    title = "font-weight:600;letter-spacing:-.025em;line-height:1.2;color:#f2f0ea"
    question, answer = QUESTION
    ask(browser, "widget", (width, height), 58, 6, f"""<div style='display:flex;justify-content:space-between;align-items:baseline;padding:4px 26px 0'>
      <span style='{title};font-size:28.7px'>{question}</span><span style='font-size:18.5px;color:#c3c8d2'>{answer}</span></div>""")
    # On a phone it stops after a row's status, or its words would be too small.
    shots, places = {name: stacked(image) for name, image in shots.items()}, lower(places)
    width, height = base.PHONE_WIDE, round(shots["open"].height / base.SCALE) + 2 * EDGE
    hero("widget-phone", (width, height), (base.PHONE_MARGIN, EDGE, 1), shots, places, backdrop(width, height))
    ask(browser, "widget-phone", (width, height), 84, 2, f"""<div style='padding:4px 14px 0'><div style='{title};font-size:30.5px'>{question}</div>
      <div style='font-size:23px;line-height:1.4;color:#c3c8d2;margin-top:4px'>{answer}</div></div>""")


def still(browser, name):
    """The film's still moment as a picture, for readers who turn motion off."""
    context = browser.new_context(device_scale_factor=2, reduced_motion="reduce")
    page = context.new_page()
    page.goto((base.OUT / f"{name}.svg").as_uri())
    page.wait_for_timeout(300)
    size = page.evaluate("[document.documentElement.width.baseVal.value, document.documentElement.height.baseVal.value]")
    page.set_viewport_size({"width": round(size[0]), "height": round(size[1])})
    base.opened(page.screenshot(omit_background=True)).save(base.OUT / f"{name}.webp", quality=88, method=6)
    context.close()


def main():
    base.SCALE = 2.25  # four units are nine screenshot pixels
    data = base.payloads()
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(base.Handler, responses=data))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge")
            shots, places = base.widget(browser, f"http://127.0.0.1:{server.server_port}", calm(data["/api/stats"]), CHATS, LATER)
            films(browser, shots, places)
            for name in ("widget", "widget-phone"):
                still(browser, name)
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
