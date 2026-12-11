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


# A working session, one line for each update: the clock, the limits used, and the chats with
# (minutes running, what it is doing, context used). "ask" is a chat waiting for an answer.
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
STEPPED = """at => document.getAnimations().forEach(a => {
  const end = a.effect.getComputedTiming().endTime;
  if (end <= 1000) { a.pause(); a.currentTime = Math.min(at, end); }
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


def widget(browser, base, stats):
    """The widget through a session, from the app icon and back: one dict for each frame."""
    page = open_page(browser, base, "tree", 840, 1000)
    page.evaluate("""() => {
      window.__sent = []; window.pywebview.api.set_notch = async (...args) => { window.__sent.push(args); return true; };
      window.tokenTrackerCloseInspection();
    }""")
    frames, at = [], {"size": (328, 110), "pointer": (0, 20), "clock": ""}

    def box(width, height):
        page.evaluate("([w, h]) => window.tokenTrackerPageBox(w * devicePixelRatio, h * devicePixelRatio, 0)", [width, height])
        at["size"] = (width, height)

    def hold(ms):
        page.evaluate("time => document.querySelectorAll('.compact-clock').forEach(el => { el.textContent = time; })", at["clock"])
        frames.append({"window": page.screenshot(clip=page.locator(".widget").bounding_box()), "ms": ms, "pointer": at["pointer"], "icon": 0})

    def wanted():
        # The widget asks for a height, and asks again until nothing in the tree is cut off.
        height = page.evaluate("window.__sent.filter(a => a[3] === 'inspect').at(-1)[1]")
        hidden = page.evaluate("Math.max(0, ...[...document.querySelectorAll('.widget, .widget *')].filter(el => /auto|scroll/.test(getComputedStyle(el).overflowY)).map(el => el.scrollHeight - el.clientHeight))")
        return height, hidden

    def fitted():
        start = at["size"]
        for _ in range(6):
            page.wait_for_timeout(450)
            height, hidden = wanted()
            target = max(height, at["size"][1] + hidden) if hidden else height
            if at["size"] == (560, target):
                break
            box(560, target)
        size = at["size"]
        box(*start)
        return size

    def resize(width, height, steps=20):
        (from_w, from_h) = at["size"]
        for step in range(1, steps + 1):
            eased = 1 - (1 - step / steps) ** 3
            box(*(round((a + (b - a) * eased) / 2) * 2 for a, b in ((from_w, width), (from_h, height))))
            page.evaluate(STEPPED, step * FRAME)
            hold(FRAME)
        box(width, height)
        page.evaluate(FINISH)

    def move(x, y, steps=30):
        (from_x, from_y) = at["pointer"]
        for step in range(1, steps + 1):
            eased = smooth(step / steps)
            at["pointer"] = (from_x + (x - from_x) * eased, from_y + (y - from_y) * eased)
            hold(FRAME)

    def update(row):
        at["clock"], limits, chats = row
        # Start the motion of the new rows and bars paused, for resize() to walk through.
        page.evaluate("data => { window.__tokenTrackerTest.render(data); document.body.offsetWidth; (" + STEPPED + ")(0); }",
                      snapshot(stats, limits, chats))

    box(328, 110)
    update(SESSION[0])
    page.wait_for_timeout(600)
    page.evaluate(FINISH)
    strip = len(frames)
    hold(500)
    move(-60, 0, 14)
    page.evaluate("window.tokenTrackerInspect()")
    page.wait_for_timeout(600)
    page.evaluate(FINISH)
    resize(*fitted())
    hold(900)
    for row in SESSION[1:]:
        update(row)
        resize(*fitted())
        hold(900)
    still = frames[-1]["window"]
    count = page.locator("[data-action='jump-waiting']:visible").first.bounding_box()
    view = page.locator(".widget").bounding_box()
    move(count["x"] + count["width"] / 2 - view["x"] - view["width"] / 2, count["y"] + count["height"] / 2 - view["y"] - view["height"] / 2)
    hold(700)
    update(AFTER)
    resize(*fitted())
    hold(900)
    move(0, 20)
    update(AFTER)
    page.evaluate("window.tokenTrackerCloseInspection()")
    page.wait_for_timeout(300)
    page.evaluate(FINISH)
    resize(328, 110)
    hold(400)

    # The app icon at both ends: it gives way to the widget, and the widget to it, so the loop has no seam.
    def blend(frame, shown):
        return [{**frame, "ms": FRAME, "icon": step / 30, "pointer": (0, 20)} for step in shown]

    first, last = frames[strip], frames[-1]
    opening = [{**first, "ms": 700, "icon": 1, "pointer": (0, 20)}] + blend(first, range(29, -1, -1))
    closing = blend(last, range(1, 31))
    return opening + frames + closing, still


def insights(browser, base):
    """Frames of (image, milliseconds): usage, models and work, with the real motion between them."""
    page = open_page(browser, base, "collapsed", 806, 548)
    page.evaluate("localStorage.setItem('branchglanceInsightsMetric', 'cost'); for (const name of ['Codex', 'Claude']) localStorage.setItem('branchglancePlanPrice.' + name, '20'); window.__tokenTrackerTest.openDashboard()")
    page.wait_for_selector(".dash-point")
    page.wait_for_timeout(1500)
    frames = []

    def hold(ms):
        frames.append((page.screenshot(), ms))

    def do(action, ms, rest):
        # Pause what the action set off and walk through it, so the frames do not depend on how fast this computer is.
        action()
        for step in range(round(ms / FRAME) + 1):
            page.evaluate(STEPPED, step * FRAME)
            hold(FRAME)
        page.evaluate(FINISH)
        hold(rest)

    def slide():
        do(lambda: page.locator('.dash-arrow[data-dashboard-step="1"]').click(), 340, 700)
        page.mouse.move(400, 130)

    def point(selector, index, rest=500):
        do(lambda: page.locator(selector).nth(index).hover(), 190, rest)

    hold(900)
    for index in (9, 14, 22):
        point(".dash-point", index, 350)
    do(lambda: page.mouse.move(400, 130), 190, 250)
    slide()
    for index in (1, 2):
        point('.dash-pane[data-pane="models"] .dash-slice-row', index)
    slide()
    for index in (1, 2):
        point('.dash-pane[data-pane="work"] .dash-slice-row', index)
    slide()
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
    # Few whole frames: the rest hold only what changed, which keeps playback smooth on a phone.
    images[0].save(OUT / f"{name}.webp", save_all=True, append_images=images[1:], loop=0, quality=88, method=4,
                   duration=[after - before for before, after in zip(ends, ends[1:])], kmin=60, kmax=120)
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
            save("widget", [(place_session(backdrop, frame, icon, cursor), frame["ms"]) for frame in frames], place(backdrop, still))
            frames = insights(browser, base)
            backdrop = stage(page, 806 + 2 * MARGIN, 548 + 2 * MARGIN)
            save("insights", [(place(backdrop, image), ms) for image, ms in frames], place(backdrop, frames[0][0]))
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
