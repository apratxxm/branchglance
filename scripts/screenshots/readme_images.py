"""Render the README images: the real pages on fictional data, set on a dark backdrop.

Needs Playwright, Pillow and Microsoft Edge. Writes widget.png, widget-strip.png, insights.webp and
insights.png (a still, for readers who turn motion off) to docs/images.
"""

import base64
import datetime as dt
import functools
import io
from pathlib import Path
import threading
from http.server import ThreadingHTTPServer

from PIL import Image
from playwright.sync_api import sync_playwright

from fixture_server import Handler, fixtures

OUT = Path(__file__).resolve().parents[2] / "docs" / "images"
SCALE = 2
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


def tree(browser, base):
    return open_page(browser, base, "tree", 560, 420).screenshot()


def insights(browser, base):
    """Frames of (image, milliseconds): usage, models and work, with the real slide between them."""
    page = open_page(browser, base, "collapsed", 806, 560)
    page.evaluate("localStorage.setItem('branchglanceInsightsMetric', 'cost'); for (const name of ['Codex', 'Claude']) localStorage.setItem('branchglancePlanPrice.' + name, '20'); window.__tokenTrackerTest.openDashboard()")
    page.wait_for_selector(".dash-point")
    page.wait_for_timeout(1500)
    frames = []

    def hold(ms):
        frames.append((page.screenshot(), ms))

    def step(action):
        # Pause every transition and walk through it, so the frames do not depend on how fast this computer is.
        action()
        for at in range(0, 361, 40):
            page.evaluate("at => document.getAnimations().forEach(a => { a.pause(); a.currentTime = Math.min(at, a.effect.getComputedTiming().endTime); })", at)
            hold(40)
        page.evaluate("document.getAnimations().forEach(a => a.finish())")
        page.mouse.move(2, 120)

    def slide():
        page.locator('.dash-arrow[data-dashboard-step="1"]').click()

    def point(selector, index, ms=900):
        step(lambda: page.locator(selector).nth(index).hover())
        page.wait_for_timeout(50)
        hold(ms)

    hold(1800)
    for index in (9, 14, 22):
        page.locator(".dash-point").nth(index).hover()
        page.wait_for_timeout(400)
        hold(700)
    step(slide)
    hold(1300)
    point('.dash-pane[data-pane="models"] .dash-slice-row', 1)
    point('.dash-pane[data-pane="models"] .dash-slice-row', 2)
    step(slide)
    hold(1300)
    point('.dash-pane[data-pane="work"] .dash-slice-row', 1)
    point('.dash-pane[data-pane="work"] .dash-slice-row', 2)
    step(slide)
    return frames


BACKDROP = """<!doctype html><style>
html,body{{margin:0;background:transparent}}
.screen{{position:relative;width:{width}px;height:{height}px;overflow:hidden;border-radius:16px;
 background:radial-gradient(60% 90% at 12% 0,#7040ff33,transparent 70%),radial-gradient(55% 80% at 92% 100%,#e8813f24,transparent 70%),
 radial-gradient(50% 70% at 80% 10%,#3b4bff1c,transparent 70%),linear-gradient(160deg,#100e1c,#0a0a12 55%,#120e11)}}
.screen::after{{content:"";position:absolute;inset:0;border-radius:16px;box-shadow:inset 0 0 0 1px #ffffff1a}}
img{{position:absolute;left:50%;top:{top}px;width:{shown}px;transform:translateX(-50%);border-radius:{radius};
 box-shadow:0 0 0 1px #ffffff14,0 24px 70px #000000b3,0 4px 18px #00000080}}
</style><div class="screen"><img src="data:image/png;base64,{image}"></div>"""


def compose(page, image, width, height, shown, top=0, radius="0 0 10px 10px"):
    page.set_viewport_size({"width": width, "height": height})
    page.set_content(BACKDROP.format(width=width, height=height, shown=shown, top=top, radius=radius,
                                     image=base64.b64encode(image).decode()))
    page.wait_for_function("document.images[0].complete")
    return page.locator(".screen").screenshot(omit_background=True)


def save(image, name):
    Image.open(io.BytesIO(image)).save(OUT / name, optimize=True)


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, responses=payloads()))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge")
            canvas = browser.new_page(device_scale_factor=SCALE)
            save(compose(canvas, tree(browser, base), 960, 620, 728), "widget.png")
            save(compose(canvas, (OUT / "widget-collapsed.png").read_bytes(), 960, 190, 426), "widget-strip.png")
            frames = [(Image.open(io.BytesIO(compose(canvas, image, 960, 680, 806, top=60, radius="10px"))), ms)
                      for image, ms in insights(browser, base)]
            frames[0][0].save(OUT / "insights.png", optimize=True)
            frames[0][0].save(OUT / "insights.webp", save_all=True, append_images=[image for image, _ in frames[1:]],
                              duration=[ms for _, ms in frames], loop=0, quality=80, method=6)
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
