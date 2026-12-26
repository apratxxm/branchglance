"""Render the README's opening animation: the closed widget opens, one chat shows its agents, and it closes again.

Needs Playwright, Pillow and Microsoft Edge. Writes widget.svg and widget-phone.svg to docs/images, each with a .webp still. The widget is the real page
on fictional data, on the app's own dark. Only transforms and opacity move, so every screen plays it at its own rate.
A reader who has motion turned off sees one still moment of the same film, the open widget.
"""

import functools
import threading
from http.server import ThreadingHTTPServer

from playwright.sync_api import sync_playwright

import readme_images as base
from readme_images import down, picture, up

SECONDS, STILL = 8.5, 4.35  # the loop, and the moment shown to readers without motion
OPEN, OPENED = 1.5, 2.15
REST, SPREAD = 2.65, 2.9  # the pointer rests on a chat, then its agents show
TICK = 4.05  # the numbers move on once
LEAVE, FOLD, SHUT = 5.45, 5.65, 6.4
HOME = 8  # the pointer is back where it started
# Nobody is waiting here: yellow is kept for the picture about it.
CHATS = {name: doing for name, doing in base.SESSION.items() if name != "question"}
LATER = {**CHATS, "lead": (13, "editing", 85), "worker": (11, "testing", 82), "docs": (16, "testing", 67)}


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
ONE_LIMIT = 350  # between the two providers' limits, in canvas units


def one_limit(image, head, foot):
    """The widget with only the first provider's limits, so a phone picture cuts no number in half."""
    image = image.copy()
    end = image.height / base.SCALE
    for top, bottom in ((0, head), (end - foot, end)):
        box = [round(edge * base.SCALE) for edge in (ONE_LIMIT, top + 3, base.WIDGET_WIDE - 8, bottom - 3)]
        image.paste(image.getpixel((box[0], (box[1] + box[3]) // 2)), box)
    return image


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
    # On a phone it stops after a row's status, or its words would be too small.
    limit = down(places["toolbar"]) - 4
    shots = {name: one_limit(image, limit, limit) for name, image in shots.items()}
    width, height = base.PHONE_WIDE, round(shots["open"].height / base.SCALE) + 2 * EDGE
    hero("widget-phone", (width, height), (base.PHONE_MARGIN, EDGE, 1), shots, places, backdrop(width, height))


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
