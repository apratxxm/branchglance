"""Render the README's still pictures: one close crop of the real app per feature, and the chart of what got lighter.

Needs Playwright, Pillow and Microsoft Edge. Every picture is written to docs/images twice, as <name>.webp for a
desktop page and <name>-phone.webp for a phone, where a README is only about 326 px wide. All data is fictional.
The chart's numbers are measurements; each says its release and how it was measured.
"""

import base64
import contextlib
import functools
import threading
from http.server import ThreadingHTTPServer

from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

import readme_images as base

OUT = base.OUT
FONT = base.ROOT / "token_tracker" / "static" / "fonts" / "inter" / "Inter-latin.woff2"
SHARP = 2.5  # screenshot pixels for one unit of a picture's canvas
WIDGET = 600  # how wide the widget is drawn, in canvas units
# Where a phone picture stops, in the widget's units, so that no word is cut: after a row's status, or after one provider's limits.
AFTER_STATUS, AFTER_LIMIT = 402, 346
MARGIN = 20  # around the widget
GAP = 12  # around and between parts of Insights
RESUMABLE = "5f0c2f6e-1111-4222-8333-444455556666"


def frame(browser, parts, width, height):
    """Paste (image, x, y) on the backdrop every picture shares. Sizes are in canvas units."""
    page = browser.new_page(device_scale_factor=SHARP)
    page.set_viewport_size({"width": round(width), "height": round(height)})
    page.set_content("""<style>html,body{margin:0;background:transparent}
      div{height:100vh;box-sizing:border-box;border:1px solid #ffffff1f;border-radius:14px;background:#10131c}</style><div></div>""")
    out = base.opened(page.screenshot(omit_background=True))
    page.close()
    edge = out.getchannel("A")
    for image, x, y in parts:
        out.alpha_composite(image.crop((0, 0, min(image.width, out.width - round(x * SHARP)), image.height)), (round(x * SHARP), round(y * SHARP)))
    out.putalpha(edge)
    return out


def save(image, name):
    image.save(OUT / f"{name}.webp", quality=90, method=6)
    print(name, image.size, round((OUT / f"{name}.webp").stat().st_size / 1024), "KB")


def cut(image, left, top, right, bottom):
    return image.crop(tuple(round(edge * SHARP) for edge in (left, top, right, bottom)))


# ---------- the widget ----------

def open_widget(browser, address):
    """The widget as the Windows app draws it, and the scale that makes it WIDGET units wide."""
    width = base.app_sizes()["PAGE_WIDTH"]

    def start(ratio):
        page, errors = base.open_page(browser, address, "tree", width, 1000, ratio)
        page.evaluate("""() => {
          window.__sent = []; window.pywebview.api.set_notch = async (...args) => { window.__sent.push(args); return true; };
          document.body.classList.add('see-through');
          window.tokenTrackerCloseInspection();
        }""")
        page.wait_for_timeout(300)
        rest = base.app_sizes()["COMPACT_NOTCH_SIZES"]["rest"][0]
        page.evaluate("w => window.tokenTrackerPageBox(w * devicePixelRatio, 900 * devicePixelRatio, 0)", rest)
        page.wait_for_timeout(450)
        return page, errors

    page, _ = start(1)
    ratio = WIDGET * SHARP / page.locator(".widget").bounding_box()["width"]
    page.context.close()
    return start(ratio)


def show(page, snapshot):
    page.evaluate("data => window.__tokenTrackerTest.render(data)", snapshot)
    page.wait_for_timeout(800)
    page.evaluate("time => document.querySelectorAll('#compact-clock, #toolbar-clock').forEach(el => { el.textContent = time; })", base.CLOCK)


def shoot(page, top, bottom):
    """The widget from the top of one element to the bottom of another."""
    page.wait_for_timeout(300)
    box = page.locator(".widget").bounding_box()
    first, last = page.locator(top).first.bounding_box(), page.locator(bottom).last.bounding_box()
    clip = {"x": box["x"], "y": first["y"], "width": box["width"], "height": last["y"] + last["height"] - first["y"]}
    return base.opened(page.screenshot(clip=clip, animations="disabled", omit_background=True))


def widget_picture(browser, image, name, phone, small=None):
    """The picture, and its phone version: the same one (or another), cut off at the right."""
    small = small or image
    save(frame(browser, [(image, MARGIN, MARGIN)], WIDGET + 2 * MARGIN, image.height / SHARP + 2 * MARGIN), name)
    save(frame(browser, [(small, MARGIN - 8, MARGIN)], phone + MARGIN - 8, small.height / SHARP + 2 * MARGIN), f"{name}-phone")


def chats(browser, address, stats):
    """A chat with its agents nested under it. One is a Haiku agent close to its price jump."""
    page, errors = open_widget(browser, address)
    page.evaluate("window.tokenTrackerInspect()")
    data = base.snapshot(stats, {**{k: v for k, v in base.SESSION.items() if k != "question"}, "docs": (16, "editing", 65)})
    claude = next(p for p in data["providers"] if p["name"] == "Claude")
    lead = claude["chats"][0]
    claude["chats"].append({**lead, "id": "tests", "key": "Claude:tests", "parentKey": lead["key"], "title": "Run the tests",
                            "agentName": "Test runner", "model": "claude-haiku-5-5", "contextModel": "claude-haiku-5-5",
                            "contextTokens": 88000, "contextWindow": 200000, "contextPercent": 44,
                            "executionActivity": {**lead["executionActivity"], "kind": "testing"}})
    nested = next(chat for provider in data["providers"] for chat in provider["chats"] if chat["id"] == "review")
    nested["executionActivity"]["kind"] = "thinking"  # short enough for the phone picture
    show(page, data)
    page.locator('#chat-list > .chat[data-key="Claude:lead"] > .row').hover(position={"x": 120, "y": 20})
    page.wait_for_timeout(900)
    image = shoot(page, "#chat-list > .chat", "#chat-list > .chat:first-child .ag.runway-agent")
    finish(page, errors)
    widget_picture(browser, image, "chats", AFTER_STATUS)


def question(browser, address, stats):
    """A Claude chat turns yellow and its question opens under its row."""
    page, errors = open_widget(browser, address)
    page.evaluate("window.tokenTrackerInspect()")
    data = base.snapshot(stats, {"lead": (13, "ask", 83), "docs": (16, "editing", 65)})
    lead = next(p for p in data["providers"] if p["name"] == "Claude")["chats"][0]
    lead.update(pendingQuestion="How long should a session last?", pendingOptions=["Thirty minutes", "One hour"],
                pendingQuestionId="q1", sessionId=RESUMABLE, resumable=True)
    show(page, data)
    page.locator('[data-action="runway-question"][data-key="Claude:lead"]').first.click()
    page.locator(".runway-question-panel").wait_for()
    page.mouse.move(2, 990)
    page.evaluate("document.activeElement?.blur()")
    page.wait_for_timeout(500)
    image = shoot(page, ".compact-toolbar", "#chat-list > .chat")
    finish(page, errors)
    widget_picture(browser, image, "question", AFTER_STATUS)


def limits(browser, address, stats):
    """The limits with their pace arrows, and the panel that uses a banked reset."""
    page, errors = open_widget(browser, address)
    left = {"fiveHour": ("5-hour reset", "Refills your 5-hour limit."), "weekly": ("Weekly reset", "Refills your weekly limit.")}
    soon = base.dt.datetime.now().timestamp() + 21 * 86400
    offer = {"ok": True, "provider": "claude", "status": "ready", "message": "", "count": 2, "continues": 0, "notice": None,
             "usage": {"fiveHour": 24, "weekly": 41},
             "resets": [{"token": kind, "kind": kind, "title": title, "text": text, "left": 1, "expiresAt": soon, "resume": False}
                        for kind, (title, text) in left.items()]}
    page.evaluate("offer => { window.pywebview.api.reset_offer = async () => structuredClone(offer); }", offer)
    data = base.snapshot(stats, base.SESSION)
    for provider, count in zip(data["providers"], (1, 2)):
        provider["bankedResets"] = {"available": count, "items": [{"title": "Reset", "expiresAt": soon}], "canUse": True, "pending": False}
    show(page, data)
    page.evaluate("""() => { const t = window.__tokenTrackerTest, n = t.notch;
      clearTimeout(n.autoTimer); n.autoTimer = null; n.autoExpanded = n.manual = n.inspecting = false; t.setNotch(false); }""")
    page.wait_for_timeout(600)
    page.locator("button.rr-banked[data-provider='claude']").click()
    page.locator("#reset-panel .rp-use").first.wait_for()
    page.mouse.move(2, 990)
    page.evaluate("document.activeElement?.blur()")
    page.wait_for_timeout(900)
    image = shoot(page, ".widget", "#reset-panel")
    # On a phone the panel is as wide as the picture, so its buttons stay in view.
    unit = page.locator(".widget").bounding_box()["width"] / WIDGET
    page.evaluate("wide => { const panel = document.querySelector('#reset-panel'); panel.style.setProperty('width', wide + 'px', 'important'); panel.style.setProperty('right', 'auto', 'important'); }", (AFTER_LIMIT - 6) * unit)
    small = shoot(page, ".widget", "#reset-panel")
    finish(page, errors)
    widget_picture(browser, image, "limits", AFTER_LIMIT, small)


def finish(page, errors):
    if errors:
        raise RuntimeError("\n".join(errors))
    page.context.close()


# ---------- Insights ----------

NARROW = "#dashboard-view:not([hidden]){width:360px!important;min-width:0!important;max-width:360px!important}"


def open_insights(browser, address, *, narrow, style=""):
    page, errors = base.open_page(browser, address, "tree", 720, 1100, SHARP)
    if narrow or style:
        page.add_style_tag(content=(NARROW if narrow else "") + style)
    page.evaluate(base.OPEN_INSIGHTS)
    page.locator("#dashboard-insights .iw:not(.loading)").wait_for()
    page.evaluate(base.SET_CLOCK)
    # Nothing scrolls, so every panel can be photographed whole.
    page.evaluate("""() => { for (let el = document.querySelector('#dashboard-insights .iw'); el && el !== document.body; el = el.parentElement)
      for (const [name, value] of [['height', 'auto'], ['max-height', 'none'], ['overflow', 'visible']]) el.style.setProperty(name, value, 'important'); }""")
    page.wait_for_timeout(1500)
    return page, errors


def region(page, *selectors, pad=0, left_of=None, without=""):
    """One picture around these elements of Insights, or only what lies right of another element's left edge.

    What matches without is not drawn, so no half of a neighbour shows in the padding."""
    if without:
        page.evaluate("""hide => { for (const el of document.querySelectorAll(hide)) el.style.visibility = 'hidden'; }""", without)
    boxes = [page.locator(f"#dashboard-insights {each}").first.bounding_box() for each in selectors]
    left, top = min(b["x"] for b in boxes) - pad, min(b["y"] for b in boxes) - pad
    right, bottom = max(b["x"] + b["width"] for b in boxes) + pad, max(b["y"] + b["height"] for b in boxes) + pad
    if left_of:
        left = page.locator(f"#dashboard-insights {left_of}").first.bounding_box()["x"] - 14
    image = corners(base.opened(page.screenshot(clip={"x": left, "y": top, "width": right - left, "height": bottom - top}, animations="disabled")))
    if without:
        page.evaluate("""hide => { for (const el of document.querySelectorAll(hide)) el.style.visibility = ''; }""", without)
    return image


def corners(image, radius=14):
    mask = Image.new("L", (image.width * 2, image.height * 2), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, mask.width - 1, mask.height - 1), radius * SHARP * 2, fill=255)
    image.putalpha(mask.resize(image.size, Image.LANCZOS))
    return image


def column(images, gap):
    """These pictures under one another, all as wide as the widest."""
    wide = max(image.width for image in images)
    images = [image if image.width == wide else image.resize((wide, round(image.height * wide / image.width)), Image.LANCZOS) for image in images]
    out = Image.new("RGBA", (wide, sum(image.height for image in images) + round(gap * SHARP) * (len(images) - 1)))
    top = 0
    for image in images:
        out.paste(image, (0, top))
        top += image.height + round(gap * SHARP)
    return out


NEIGHBOURS = ".dashboard-header, .dashboard-header *, #dashboard-insights .i-p"


def insights_phone(browser, address):
    """What a phone shows in place of the Insights film: the month's total and each day, in the app's narrow layout."""
    page, errors = open_insights(browser, address, narrow=True)
    page.mouse.move(2, 2)
    parts = "#dashboard-insights .i-px, #dashboard-insights .i-sp2, #dashboard-insights .i-under"
    total = region(page, ".i-hl", ".i-sp", pad=14, without=f"{NEIGHBOURS}, {parts}")
    picture = column([total, region(page, "[data-id=days]")], GAP)
    finish(page, errors)
    save(frame(browser, [(picture, GAP, GAP)], picture.width / SHARP + 2 * GAP, picture.height / SHARP + 2 * GAP), "insights-phone")


def longest_chats(page):
    page.locator("#dashboard-insights [data-i=longest]").click()
    page.mouse.move(2, 2)
    page.wait_for_timeout(500)
    return region(page, "[data-id=chats]")


def waste(browser, address):
    """What was sent again or spent on thinking, the longest chats, and what a finished job cost."""
    others = "#dashboard-insights .i-hl, #dashboard-insights .i-pv, #dashboard-insights .i-sp"
    page, errors = open_insights(browser, address, narrow=False)
    longest = longest_chats(page)
    parts = region(page, ".i-px", ".i-sp2", ".i-under", pad=14, without=f"{NEIGHBOURS}, {others}")
    # The work half of the last panel, as tall as the chats beside it.
    page.evaluate("tall => document.querySelector('#dashboard-insights [data-id=work]').style.setProperty('height', tall + 'px', 'important')", longest.height / SHARP)
    names = ".lb[data-s^='k:']"
    models = "#dashboard-insights [data-id=work] svg path, #dashboard-insights .lb[data-s^='m:'], #dashboard-insights .lb[data-s^='m:'] *"
    work = region(page, "[data-id=work]", left_of=names, without=models)
    plain = region(page, "[data-id=work]", left_of=names, without=models + ", #dashboard-insights [data-id=work] :is(.i-h, .i-h *, .glo, .glo *)")
    # For a phone, the same table without its amount and agent columns, from its column names down.
    place = page.evaluate("""() => { const at = q => [...document.querySelectorAll('#dashboard-insights [data-id=work] ' + q)].map(el => el.getBoundingClientRect());
      const panel = at('')[0] || document.querySelector('#dashboard-insights [data-id=work]').getBoundingClientRect(), rows = at(".lb[data-s^='k:']"), names = at(".lb[data-s^='k:'] .nn"), costs = at('.rs .pj');
      const x = rows[0].left - 14;
      return {name: Math.max(...names.map(b => b.right)) - x + 14, cost: Math.min(...costs.map(b => b.left)) - x, first: rows[0].top - panel.top, last: rows.at(-1).bottom - panel.top}; }""")
    finish(page, errors)
    # The parts bar across the whole picture, as wide as the page allows it.
    page, errors = open_insights(browser, address, narrow=False, style="#dashboard-insights :is(.i-pv,.i-sp){display:none!important} #dashboard-insights :is(.i-px,.i-sp2,.i-under){grid-column:1/-1!important}")
    wide_parts = region(page, ".i-px", ".i-sp2", ".i-under", pad=14, without=f"{NEIGHBOURS}, {others}")
    finish(page, errors)
    row = Image.new("RGBA", (work.width + round(GAP * SHARP) + longest.width, longest.height))
    row.paste(work, (0, 0))
    row.paste(longest, (row.width - longest.width, 0))
    picture = column([wide_parts, row], GAP)
    save(frame(browser, [(picture, GAP, GAP)], picture.width / SHARP + 2 * GAP, picture.height / SHARP + 2 * GAP), "waste")

    top, bottom = place["first"] - 30, place["last"] + 12
    halves = [cut(plain, 0, top, place["name"], bottom), cut(plain, place["cost"], top, plain.width / SHARP, bottom)]
    table = Image.new("RGBA", (sum(half.width for half in halves), halves[0].height))
    table.paste(halves[0], (0, 0))
    table.paste(halves[1], (halves[0].width, 0))
    page, errors = open_insights(browser, address, narrow=True)
    picture = column([parts, longest_chats(page), corners(table)], GAP)
    finish(page, errors)
    save(frame(browser, [(picture, GAP, GAP)], picture.width / SHARP + 2 * GAP, picture.height / SHARP + 2 * GAP), "waste-phone")


# ---------- what got lighter ----------

# (what, how it was measured, (release, value, label) before and after)
LIGHTER = [
    ("Memory its window holds", "Test window, 40 minutes, same data", ("Before 0.3.1", 482, "482 MB"), ("0.3.1", 240, "240 MB")),
    ("Data sent to stay live", "Every 2 seconds, with 109 chats", ("Before 0.3.1", 218, "218 KB"), ("0.3.1", 2, "about 2 KB")),
    ("Processor use, closed and idle", "Share of one core. Browser test with fictional chats, left alone", ("0.5.0", 17, "about 17%"), ("0.6.0", 1, "under 1%")),
]


def lighter(browser):
    """Before and after for the three things that shrank, in the app's own type. Grey is before, white is after."""
    font = base64.b64encode(FONT.read_bytes()).decode()
    for name, wide, edge in (("lighter", 720, 32), ("lighter-phone", 350, 18)):
        groups = "".join(
            f"<section><h3>{what}</h3><p>{how}</p>" + "".join(
                f'<div class="{kind}"><span>{release}</span><i style="width:calc((100% - {{room}}px) * {value / before[1]:.4f})"></i><b>{label}</b></div>'
                for kind, (release, value, label) in (("was", before), ("now", after))) + "</section>"
            for what, how, before, after in LIGHTER).replace("{room}", "250" if edge > 20 else "216")
        page = browser.new_page(device_scale_factor=SHARP, viewport={"width": wide, "height": 900})
        page.set_content(f"""<style>@font-face{{font-family:App;src:url(data:font/woff2;base64,{font});font-weight:100 900}}
          html,body{{margin:0;background:transparent}} main{{box-sizing:border-box;padding:{edge - 4}px {edge}px;border:1px solid #ffffff1f;border-radius:14px;background:#10131c;color:#fff;font:18px/1.35 App;display:grid;gap:30px}}
          h3{{margin:0;font:600 {20 if edge > 20 else 18}px/1.35 App}} p{{margin:0 0 10px;color:#c3c9dc}} div{{display:flex;align-items:center;height:30px;white-space:nowrap}}
          span{{width:{124 if edge > 20 else 112}px;flex:none;color:#c3c9dc}} i{{height:12px;min-width:4px;border-radius:4px;background:#7d86a3;margin-right:12px;flex:none}} b{{font-weight:600}}
          .was b{{color:#c3c9dc}} .now i{{background:#fff}} .now span{{color:#fff}}</style><main>{groups}</main>""")
        page.evaluate("document.fonts.ready")
        page.wait_for_timeout(300)
        save(base.opened(page.locator("main").screenshot(omit_background=True)), name)
        page.close()


@contextlib.contextmanager
def served(data):
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(base.Handler, responses=data))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


def main():
    released, current = base.payloads(), base.payloads(base.month)
    with served(released) as address, served(current) as newer, sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge")
        for picture in (chats, question, limits):
            picture(browser, address, released["/api/stats"])
        insights_phone(browser, address)
        waste(browser, newer)
        lighter(browser)
        browser.close()


if __name__ == "__main__":
    main()
