"""Render the README's opening animation: a whole desktop with the closed widget on it at its true size, then a slow move in while the widget opens.

Needs Playwright, Pillow and Microsoft Edge. Writes widget.svg and widget-phone.svg to docs/images, each with a .webp still. The widget is the real page
on fictional data; the desktop behind it is desktop.html. Only transforms and opacity move, so every screen plays it at its own rate.
A reader who has motion turned off sees one still moment of the same film, the open widget.
"""

import functools
import io
import threading
from http.server import ThreadingHTTPServer

from PIL import Image, ImageEnhance, ImageFilter
from playwright.sync_api import sync_playwright

import readme_images as base
from readme_images import down, picture, up

SCREEN = (1920, 1200)  # the made-up desktop, at 100% scaling
GAP = 8  # screen pixels between the top of the screen and the widget
SECONDS, STILL = 10, 5.6  # the loop, and the moment shown to readers without motion
IN, NEAR = .9, 2.9  # the camera moves in between these
OPEN, OPENED = 2.75, 3.4
REST, SPREAD = 3.9, 4.15  # the pointer rests on a chat, then its agents show
TICK = 5.3  # the numbers move on once
LEAVE, FOLD, SHUT = 6.7, 6.9, 7.65
OUT, FAR = 7.8, 9.6
# Nobody is waiting here: yellow is kept for the picture about it.
CHATS = {name: doing for name, doing in base.SESSION.items() if name != "question"}
LATER = {**CHATS, "lead": (13, "editing", 85), "worker": (11, "testing", 82), "docs": (16, "testing", 67)}


def calm(stats):
    """The same limits, all of them on pace."""
    stats = base.copy.deepcopy(stats)
    for provider, percent, days in zip(stats["providers"], (44, 26), (4, 5.1)):
        provider["weekly"] = {**provider["weekly"], "percent": percent, "resetAt": (base.dt.datetime.now().timestamp() + days * 86400)}
    return stats


def desktop(browser):
    """The made-up desktop, sharp for the far view and dimmed out of focus for the near one."""
    page = browser.new_page(viewport={"width": SCREEN[0], "height": SCREEN[1]})
    page.goto((base.Path(__file__).parent / "desktop.html").as_uri())
    page.wait_for_timeout(400)
    sharp = Image.open(io.BytesIO(page.screenshot())).convert("RGB")
    page.close()
    soft = sharp.resize((480, 300), Image.LANCZOS).filter(ImageFilter.GaussianBlur(6))
    return sharp, ImageEnhance.Brightness(soft).enhance(.82)


def whole(image, width, height, quality):
    out = io.BytesIO()
    image.save(out, "webp", quality=quality, method=6)
    data = base.base64.b64encode(out.getvalue()).decode()
    return f'<image width="{width:.1f}" height="{height:.1f}" preserveAspectRatio="none" href="data:image/webp;base64,{data}"/>'


def camera(film, far, near):
    """A class that takes (x, y, scale) from far to near and back. Equal steps of time are equal steps of zoom, so it never lurches."""
    def between(part):
        part = part ** 3 * (part * (part * 6 - 15) + 10)
        size = far[2] * (near[2] / far[2]) ** part
        share = (size - far[2]) / (near[2] - far[2])
        return tuple(a + (b - a) * share for a, b in zip(far, near))
    steps, stops = 36, [(0, 0)]
    for start, end, back in ((IN, NEAR, False), (OUT, FAR, True)):
        stops += [(start + (end - start) * i / steps, 1 - i / steps if back else i / steps) for i in range(steps + 1)]
    stops.append((film.seconds, 0))
    style = lambda part: "transform:translate({:.2f}px,{:.2f}px) scale({:.5f})".format(*between(part))
    film.rules.append("@keyframes cam{" + "".join(f"{at / film.seconds * 100:.3f}%{{{style(part)}}}" for at, part in stops)
                      + f"}}.cam{{{style(1)};animation:cam {film.seconds}s linear infinite}}")
    return "cam"


def hero(name, size, far, near, shots, places, screens):
    """far and near are where the camera stands, as (x, y, scale) of a world whose unit is one unit of the widget picture."""
    wide = base.WIDGET_WIDE
    unit = wide / (base.app_sizes()["COMPACT_NOTCH_SIZES"]["rest"][0] * UI)
    world = tuple(edge * unit for edge in SCREEN)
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

    film.add(f'<g class="{camera(film, far, near)}">', whole(screens[0], *world, 82),
             f'<g class="{fades((IN + .3, 0), (NEAR, 1), (OUT, 1), (FAR - .3, 0))}">{whole(screens[1], *world, 80)}</g>')
    film.add(f'<g transform="translate({(world[0] - wide) / 2:.2f} {GAP * unit:.2f})">')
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
    film.pointer([(0, *home), (.5, *home), (OPEN - .2, *strip), (OPENED, *strip), (REST, *chat), (LEAVE - .3, *chat), (SHUT, *away), (OUT + .3, *away), (FAR, *home)], [])
    film.add("</g></g>")
    film.save(name)


UI = .75  # UI_SCALE in widget.py
EDGE = 5  # above and below the cards on a phone, so nothing of the limits shows


def films(shots, places, screens):
    unit = base.WIDGET_WIDE / (base.app_sizes()["COMPACT_NOTCH_SIZES"]["rest"][0] * UI)
    world = (SCREEN[0] * unit, SCREEN[1] * unit)
    # On a page the widget fills the picture. The top of the screen never leaves the top of the picture.
    width, height = 860, 538
    zoom = min((width - 60) / base.WIDGET_WIDE, (height - 12) / (shots["open"].height / base.SCALE + 2 * GAP * unit))
    hero("widget", (width, height), (0, 0, width / world[0]), (width / 2 - world[0] / 2 * zoom, 0, zoom), shots, places, screens)
    # On a phone it goes on to the cards, cut after a row's status, or their words would be too small.
    width, top = base.PHONE_WIDE, down(places["toolbar"])
    height = up(places["end"]) - top + 2 * EDGE
    far = max(width / world[0], height / world[1])
    hero("widget-phone", (width, height), (width / 2 - world[0] / 2 * far, 0, far),
         (base.PHONE_MARGIN - (world[0] - base.WIDGET_WIDE) / 2, EDGE - top - GAP * unit, 1), shots, places, screens)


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
            screens = desktop(browser)
            shots, places = base.widget(browser, f"http://127.0.0.1:{server.server_port}", calm(data["/api/stats"]), CHATS, LATER)
            films(shots, places, screens)
            for name in ("widget", "widget-phone"):
                still(browser, name)
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
