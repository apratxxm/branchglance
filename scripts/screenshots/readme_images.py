"""Render the README animations: the real pages on fictional data, centred on one plain backdrop.

Needs Playwright, Pillow and Microsoft Edge. For each of widget and insights it writes an animated
.webp and a still .png (for readers who turn motion off) to docs/images.
"""

import copy
import datetime as dt
import functools
import io
from pathlib import Path
import threading
from http.server import ThreadingHTTPServer

from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

from fixture_server import Handler, fixtures

OUT = Path(__file__).resolve().parents[2] / "docs" / "images"
SCALE = 1.5
FRAME = 1000 / 60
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


def hold_motion(page):
    """Nearly stop the page's animations, so that ADVANCE sets their pace."""
    client = page.context.new_cdp_session(page)
    client.send("Animation.enable")
    client.send("Animation.setPlaybackRate", {"playbackRate": .001})


# A working session: the clock, the limits used, and the chats with (minutes running, what it is doing,
# context used). "ask" is a chat waiting for an answer. live() counts from one line towards the next.
SESSION = [
    ("10:44 AM", (31, 22), {"lead": (5, "thinking", 52), "worker": (3, "editing", 34), "question": (1, "checking_data", 18),
                            "review": (1, "thinking", 15), "docs": (8, "editing", 47)}),
    ("10:51 AM", (33, 23), {"lead": (12, "checking_data", 78), "worker": (10, "testing", 66), "question": (8, "thinking", 39),
                            "review": (8, "checking_data", 28), "docs": (15, "testing", 63), "docs-review": (.5, "thinking", 9)}),
    ("10:56 AM", (35, 24), {"lead": (17, "thinking", 94), "worker": (15, "editing", 131), "question": (13, "ask", 58),
                            "review": (13, "testing", 36), "docs": (20, "editing", 70), "docs-review": (5, "checking_data", 21)}),
]
AFTER = ("10:57 AM", (36, 24), {"lead": (18, "checking_data", 97), "worker": (16, "testing", 136), "question": (14, "editing", 61),
                                "review": (14, "thinking", 39), "docs": (21, "testing", 73), "docs-review": (6, "testing", 24)})
# The page's own motion, moved on by exactly one frame each time, however long a screenshot takes.
ADVANCE = """ms => document.getAnimations().forEach(a => {
  const seen = window.__seen ||= new WeakSet(), end = a.effect.getComputedTiming().endTime;
  if (!(end <= 1000)) return;
  if (!seen.has(a)) { seen.add(a); a.pause(); a.currentTime = 0; }
  else if (a.currentTime + ms >= end) a.finish();
  else a.currentTime += ms;
})"""
FINISH = "document.getAnimations().forEach(a => { if (a.effect.getComputedTiming().endTime <= 1000) a.finish(); })"
CURSOR = """<svg xmlns="http://www.w3.org/2000/svg" width="18" height="26" viewBox="0 0 18 26"><path d="M2 2v18.5l4.6-4.2 3 7 3.2-1.4-3-6.8h6.2z" fill="#fff" stroke="#111" stroke-width="1.4" stroke-linejoin="round"/></svg>"""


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


def between(start, end, t):
    """The session part of the way from one line to the next: the numbers move, the rest is the first line's."""
    number = lambda a, b: a + (b - a) * t
    chats = {name: (minutes, doing, round(number(context, end[2][name][2])))
             for name, (minutes, doing, context) in start[2].items()}
    return start[0], tuple(round(number(a, b)) for a, b in zip(start[1], end[1])), chats


def widget(browser, base, stats):
    """The widget through a session, from the app icon and back: one dict for each 60th of a second."""
    page = open_page(browser, base, "tree", 840, 1000)
    page.evaluate("""() => {
      window.__sent = []; window.pywebview.api.set_notch = async (...args) => { window.__sent.push(args); return true; };
      window.tokenTrackerCloseInspection();
    }""")
    frames, at = [], {"size": (328, 110), "clock": ""}

    def box(width, height):
        page.evaluate("([w, h]) => window.tokenTrackerPageBox(w * devicePixelRatio, h * devicePixelRatio, 0)", [width, height])
        at["size"] = (width, height)

    def shoot(icon=0):
        page.evaluate(ADVANCE, FRAME)
        page.evaluate("time => document.querySelectorAll('.compact-clock').forEach(el => { el.textContent = time; })", at["clock"])
        frames.append({"window": page.screenshot(clip=page.locator(".widget").bounding_box()), "icon": icon})

    def update(row):
        at["clock"], limits, chats = row
        page.evaluate("data => { window.__tokenTrackerTest.render(data); document.body.offsetWidth; }", snapshot(stats, limits, chats))

    def fitted():
        # The widget asks for a height, and asks again until nothing in the tree is cut off.
        start = at["size"]
        for _ in range(6):
            page.wait_for_timeout(450)
            height = page.evaluate("window.__sent.filter(a => a[3] === 'inspect').at(-1)[1]")
            hidden = page.evaluate("Math.max(0, ...[...document.querySelectorAll('.widget, .widget *')].filter(el => /auto|scroll/.test(getComputedStyle(el).overflowY)).map(el => el.scrollHeight - el.clientHeight))")
            target = max(height, at["size"][1] + hidden) if hidden else height
            if at["size"] == (560, target):
                break
            box(560, target)
        size = at["size"]
        box(*start)
        return size

    def resize(size, steps):
        start = at["size"]
        for step in range(1, steps + 1):
            eased = smooth(step / steps)
            box(*(round((a + (b - a) * eased) / 2) * 2 for a, b in zip(start, size)))
            shoot()

    def live(start, end, steps):
        for step in range(steps):
            if step % 5 == 0:
                update(between(start, end, step / steps))
            shoot()

    def change(row):
        # Mark where the next picture differs, so that it can be faded in.
        update(row)
        page.wait_for_timeout(60)
        at["fade"] = len(frames)

    def fade(steps=14):
        first, before = at["fade"], Image.open(io.BytesIO(frames[at["fade"] - 1]["window"]))
        for index in range(first, min(first + steps, len(frames))):
            after = Image.open(io.BytesIO(frames[index]["window"]))
            if after.size == before.size:
                blended, out = Image.blend(before, after, smooth((index - first + 1) / (steps + 1))), io.BytesIO()
                blended.save(out, "png")
                frames[index]["window"] = out.getvalue()

    hold_motion(page)
    early, busy, asking = SESSION
    box(328, 110)
    update(early)
    page.wait_for_timeout(600)
    page.evaluate(FINISH)
    for step in range(16):
        shoot(icon=1)
    for step in range(26, -1, -1):
        shoot(icon=step / 27)
    page.evaluate("window.tokenTrackerInspect()")
    page.wait_for_timeout(600)
    page.evaluate(FINISH)
    marks = {"open": len(frames)}
    resize(fitted(), 30)
    live(early, (*busy[:2], {name: busy[2][name] for name in early[2]}), 60)
    change(busy)
    resize(fitted(), 20)
    live(busy, asking, 60)
    change(asking)
    fitted()
    marks["ask"] = len(frames)
    live(asking, AFTER, 70)
    fade()
    still = frames[-1]["window"]
    count = page.locator("[data-action='jump-waiting']:visible").first.bounding_box()
    view = page.locator(".widget").bounding_box()
    bell = (count["x"] + count["width"] / 2 - view["x"] - view["width"] / 2, count["y"] + count["height"] / 2 - view["y"] - view["height"] / 2)
    change(AFTER)
    fitted()
    marks["answered"] = len(frames)
    later = ("10:58 AM", (37, 25), {name: (minutes, doing, context + 6) for name, (minutes, doing, context) in AFTER[2].items()})
    live(AFTER, later, 55)
    fade()
    # The window closes over the tree, which goes only once it is covered.
    marks["close"] = len(frames)
    resize((328, 110), 28)
    page.evaluate("window.tokenTrackerCloseInspection()")
    page.wait_for_timeout(300)
    box(328, 110)
    page.evaluate(FINISH)
    for step in range(1, 28):
        shoot(icon=step / 27)
    for step in range(10):
        shoot(icon=1)

    # One unbroken path for the pointer: (frame, position from the middle). It ends where it starts.
    path = [(0, (10, 30)), (16, (10, 30)), (marks["open"], (-40, 10)), (marks["ask"] - 30, (-120, 60)), (marks["ask"] + 45, bell),
            (marks["answered"] + 8, bell), (marks["close"], (-90, 40)), (len(frames) - 1, (10, 30))]
    for index, frame in enumerate(frames):
        (began, a), (ended, b) = next((one, two) for one, two in zip(path, path[1:]) if index <= two[0])
        t = smooth((index - began) / (ended - began))
        frame["pointer"] = tuple(p + (q - p) * t for p, q in zip(a, b))
    return frames, still


def insights(browser, base):
    """Usage, models and work under a moving pointer, with the page's real motion: one dict for each 60th of a second."""
    page = open_page(browser, base, "collapsed", 806, 548)
    page.evaluate("localStorage.setItem('branchglanceInsightsMetric', 'cost'); for (const name of ['Codex', 'Claude']) localStorage.setItem('branchglancePlanPrice.' + name, '20'); window.__tokenTrackerTest.openDashboard()")
    page.wait_for_selector(".dash-point")
    page.wait_for_timeout(1500)
    hold_motion(page)
    home = (150, 190)
    frames, at = [], {"pointer": home}
    page.mouse.move(*home)

    def shoot():
        page.evaluate(ADVANCE, FRAME)
        frames.append({"window": page.screenshot(), "icon": 0, "pointer": (at["pointer"][0] - 403, at["pointer"][1] - 274)})

    def glide(target, steps):
        start = at["pointer"]
        for step in range(1, steps + 1):
            eased = smooth(step / steps)
            at["pointer"] = tuple(a + (b - a) * eased for a, b in zip(start, target))
            page.mouse.move(*at["pointer"])
            shoot()

    def middle(selector, index=0):
        spot = page.locator(selector).nth(index).bounding_box()
        return spot["x"] + spot["width"] / 2, spot["y"] + spot["height"] / 2

    def slide():
        glide(middle('.dash-arrow[data-dashboard-step="1"]'), 26)
        page.mouse.down()
        page.mouse.up()
        for _ in range(23):
            shoot()

    def rows(pane):
        selector = f'.dash-pane[data-pane="{pane}"] .dash-slice-row'
        glide(middle(selector, 0), 20)
        glide(middle(selector, 4), 44)

    for _ in range(10):
        shoot()
    glide((middle(".dash-point", 5)[0], 400), 22)
    glide((middle(".dash-point", 25)[0], 380), 64)
    slide()
    rows("models")
    slide()
    rows("work")
    slide()
    glide(home, 24)
    for _ in range(14):
        shoot()
    return frames


MARGIN = 24


def stage(page, width, height):
    """The plain backdrop every picture shares: the same margin on all four sides."""
    page.set_viewport_size({"width": width, "height": height})
    page.set_content(f"""<style>html,body{{margin:0;background:transparent}}
      div{{width:{width}px;height:{height}px;box-sizing:border-box;border:1px solid #ffffff1f;border-radius:14px;background:#10131c}}</style><div></div>""")
    return Image.open(io.BytesIO(page.screenshot(omit_background=True))).convert("RGBA")


def pointer(page):
    page.set_content(f"<style>html,body{{margin:0;background:transparent}}</style>{CURSOR}")
    return Image.open(io.BytesIO(page.screenshot(omit_background=True, clip={"x": 0, "y": 0, "width": 18, "height": 26})))


def app_icon(page):
    page.set_viewport_size({"width": 152, "height": 152})
    svg = (OUT.parents[1] / "assets" / "brand" / "icon-tile.svg").read_text(encoding="utf-8")
    page.set_content(f"<style>html,body{{margin:0;background:transparent}}body>svg{{display:block;width:144px;height:144px}}</style>{svg}")
    return Image.open(io.BytesIO(page.screenshot(omit_background=True, clip={"x": 0, "y": 0, "width": 144, "height": 144}))).convert("RGBA")


def rounded(image):
    """Round the window's corners, as Windows does."""
    mask = Image.new("L", (image.width * 2, image.height * 2), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, mask.width - 1, mask.height - 1), round(16 * SCALE), fill=255)
    image = image.convert("RGBA")
    image.putalpha(mask.resize(image.size, Image.LANCZOS))
    return image


def place(backdrop, window):
    frame, window = backdrop.copy(), rounded(Image.open(io.BytesIO(window)))
    frame.alpha_composite(window, ((frame.width - window.width) // 2, (frame.height - window.height) // 2))
    return frame


def place_session(backdrop, frame, icon, cursor):
    """The window in the middle, under the pointer; "icon" is how far the app icon has replaced it."""
    shown = frame["icon"]
    # One fades out before the other fades in, so they never show through each other.
    faded, shown = smooth(min(1, shown * 2)), smooth(max(0, shown * 2 - 1))
    image = backdrop.copy() if faded == 1 else Image.blend(place(backdrop, frame["window"]), backdrop, faded)
    if shown:
        size = round(icon.width * (.7 + .3 * shown))
        small = icon.resize((size, size), Image.LANCZOS)
        small.putalpha(small.getchannel("A").point(lambda value: round(value * shown)))
        image.alpha_composite(small, ((image.width - size) // 2, (image.height - size) // 2))
    x, y = frame["pointer"]
    image.alpha_composite(cursor, (round(image.width / 2 + x * SCALE), round(image.height / 2 + y * SCALE)))
    return image


def save(name, frames, still):
    still.save(OUT / f"{name}.png", optimize=True)
    images, ends, clock = [], [], 0
    for image, ms in frames:
        clock += ms
        if images and image.tobytes() == images[-1].tobytes():
            ends[-1] = clock
        else:
            images.append(image)
            ends.append(clock)
    ends = [0] + [round(end) for end in ends]
    # A whole frame four times a second clears what faint traces the frames in between leave behind.
    images[0].save(OUT / f"{name}.webp", save_all=True, append_images=images[1:], loop=0, quality=90, method=4,
                   duration=[after - before for before, after in zip(ends, ends[1:])], kmin=7, kmax=14)
    print(name, len(images), "frames", ends[-1], "ms")


def main():
    data = payloads()
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, responses=data))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge")
            page = browser.new_page(device_scale_factor=SCALE)
            cursor = pointer(page)
            icon = app_icon(page)
            frames, still = widget(browser, base, data["/api/stats"])
            tallest = round(max(Image.open(io.BytesIO(frame["window"])).height for frame in frames) / SCALE)
            backdrop = stage(page, 560 + 2 * MARGIN, tallest + 2 * MARGIN)
            save("widget", [(place_session(backdrop, frame, icon, cursor), FRAME) for frame in frames], place(backdrop, still))
            frames = insights(browser, base)
            backdrop = stage(page, 806 + 2 * MARGIN, 548 + 2 * MARGIN)
            save("insights", [(place_session(backdrop, frame, icon, cursor), FRAME) for frame in frames], place(backdrop, frames[0]["window"]))
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
