"""The limit reset button and panel, against a fake bridge. Nothing here can reach a real account."""
import datetime as dt
import os

import pytest
if os.environ.get("TOKEN_TRACKER_UI_RIG") == "1":
    from playwright.sync_api import expect

pytestmark = pytest.mark.ui_rig

ICON = "button.rr-banked[data-provider='{}']"
PANEL = "#reset-panel"

# A queue of replies per operation. "hang" never answers until the test releases it, "throw" fails the call.
FAKE = """() => {
  const fake = window.__reset = {calls: [], replies: {reset_offer: [], reset_use: [], reset_manage: []}, held: {}};
  for (const name of Object.keys(fake.replies)) window.pywebview.api[name] = value => {
    fake.calls.push([name, value]);
    const queue = fake.replies[name];
    const reply = queue.length > 1 ? queue.shift() : queue[0];
    if (reply === 'hang') return new Promise(resolve => { fake.held[name] = resolve; });
    if (reply === 'throw') return Promise.reject(new Error('gone'));
    return Promise.resolve(reply === undefined ? {ok: true, status: 'acknowledged', message: ''} : structuredClone(reply));
  };
}"""

BANKED = """banked => {
  const t = window.__tokenTrackerTest, s = t.state.snapshot;
  s.generatedAt = new Date().toISOString();
  for (const p of s.providers) p.bankedResets = banked[p.name] ?? null;
  t.render(s);
}"""


def counted(available=2, **extra):
    return {"available": available, "items": [{"title": "5-hour reset", "expiresAt": 4102444800}],
            "canUse": True, "pending": False, **extra}


def row(kind="fiveHour", token="t1", title="5-hour reset", **extra):
    return {"token": token, "kind": kind, "title": title, "text": "Refills your 5-hour limit.", "left": 2,
            "expiresAt": 4102444800, "resume": False, **extra}


def ready(*rows, **extra):
    return {"ok": True, "provider": "claude", "status": "ready", "message": "", "resets": list(rows or [row()]),
            "count": 2, "usage": {"fiveHour": 43, "weekly": 12}, "continues": 0, "notice": None, **extra}


def reply(status, message, **extra):
    return {"ok": True, "provider": "claude", "status": status, "message": message, **extra}


def resume_row():
    return row(left=None, resume=True,
               resumeText="Your last try wasn't confirmed. This repeats the same request, so it shouldn't use a second reset.",
               stopWarning="It may already have been used. A new try could use another reset.")


def prepare(page, banked=None, *, open_list=False, **replies):
    page.clock.install()
    page.clock.pause_at(dt.datetime.now() + dt.timedelta(seconds=2))
    page.set_viewport_size({"width": 540, "height": 900})
    page.evaluate(FAKE)
    page.evaluate("replies => Object.assign(window.__reset.replies, replies)",
                  {"reset_offer": [ready()], "reset_use": [reply("reset", "Limit reset used.")], **replies})
    page.evaluate("""open => { const t = window.__tokenTrackerTest, n = t.notch;
      t.setupNotch(); clearTimeout(n.autoTimer); n.autoTimer = null; n.autoExpanded = false;
      n.manual = n.inspecting = open; t.setNotch(open); }""", open_list)
    page.evaluate(BANKED, {"Claude": counted(), "Codex": counted(1)} if banked is None else banked)
    page.clock.run_for(500)


def calls(page, name):
    return page.evaluate("name => window.__reset.calls.filter(c => c[0] === name).map(c => c[1])", name)


def open_panel(page, provider="claude"):
    page.locator(ICON.format(provider)).click()
    page.clock.run_for(100)
    expect(page.locator(PANEL)).to_be_visible()


def use(page, index=0):
    page.clock.run_for(600)
    page.locator(f"{PANEL} .rp-use").nth(index).click()
    page.clock.run_for(100)


@pytest.mark.parametrize("provider,name", [("claude", "Claude"), ("codex", "Codex")])
def test_the_icon_is_a_button_only_when_it_can_be_used(page, provider, name):
    prepare(page, {name: counted()})
    icon = page.locator(ICON.format(provider))
    expect(icon).to_have_text("2")
    assert icon.get_attribute("aria-label").startswith(f"Use a {name} reset. 2 banked resets")
    assert icon.get_attribute("title") is None
    page.evaluate(BANKED, {name: counted(canUse=False)})
    expect(icon).to_have_count(0)
    expect(page.locator("span.rr-banked:visible")).to_have_text("2")
    page.evaluate(BANKED, {name: counted(0, canUse=False)})
    expect(page.locator(".rr-banked:visible")).to_have_count(0)
    page.evaluate(BANKED, {})
    expect(page.locator(".rr-banked:visible")).to_have_count(0)
    # An unfinished try or unread notice keeps the icon, with no count to show.
    page.evaluate(BANKED, {name: counted(0, pending=True)})
    expect(icon).to_be_visible()
    assert icon.get_attribute("aria-label") == f"Check your {name} reset"


def test_the_button_moves_nothing_and_has_a_target_of_32_page_pixels(page):
    prepare(page, {"Claude": counted(canUse=False), "Codex": counted(canUse=False)})
    measure = """() => [...document.querySelectorAll('#weekly-resets .rr *')].filter(n => n.getClientRects().length)
      .map(n => { const r = n.getBoundingClientRect(); return [n.id || n.className.toString(), r.x, r.y, r.width, r.height]; })"""
    plain = page.evaluate(measure)
    page.evaluate(BANKED, {"Claude": counted(), "Codex": counted()})
    assert page.evaluate(measure) == plain
    box = page.locator(ICON.format("claude")).bounding_box()
    centre = (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    for dx, dy in ((0, -15), (0, 15), (-15, 0), (15, 0)):
        hit = page.evaluate("([x, y]) => document.elementFromPoint(x, y)?.dataset.provider", [centre[0] + dx, centre[1] + dy])
        assert hit == "claude", (dx, dy, box, centre, hit)


@pytest.mark.parametrize("open_list", [False, True])
def test_the_panel_opens_from_the_closed_and_the_open_widget_and_holds_it(page, open_list):
    prepare(page, open_list=open_list)
    mode = "inspect" if open_list else "controls"
    assert page.evaluate("window.__tokenTrackerTest.notch.mode") == mode
    before = page.evaluate("m => window.__tokenTrackerTest.notchHeight(m)", mode)
    sent = "window.__notched"
    page.evaluate("window.__notched = []; window.pywebview.api.set_notch = async (...a) => { window.__notched.push(a); }")
    open_panel(page)
    expect(page.locator(f"{PANEL} .rp-cancel")).to_be_focused()
    panel = page.locator(PANEL).bounding_box()
    grown = page.evaluate("m => window.__tokenTrackerTest.notchHeight(m)", mode)
    assert grown >= before + panel["height"]
    if not open_list:
        expect(page.locator(".layout")).to_be_hidden()
        # The window has no upper limit for this mode, so it can grow past the closed height.
        assert page.evaluate(sent)[-1][1] == grown and page.evaluate(sent)[-1][3] == "inspect"
    page.set_viewport_size({"width": 540, "height": int(grown)})
    assert page.locator(PANEL).evaluate("n => n.scrollHeight - n.clientHeight") == 0
    assert page.locator("#weekly-resets").bounding_box()["y"] + 30 < page.locator(PANEL).bounding_box()["y"]
    # Leaving and waiting changes nothing while the question is up.
    page.mouse.move(300, 899)
    page.clock.run_for(5000)
    expect(page.locator(PANEL)).to_be_visible()
    assert page.evaluate("window.__tokenTrackerTest.notch.mode") == mode
    page.keyboard.press("Escape")
    page.clock.run_for(100)
    expect(page.locator(PANEL)).to_be_hidden()
    expect(page.locator(ICON.format("claude"))).to_be_focused()


def test_rows_show_each_kind_usage_and_the_chats_that_continue(page):
    prepare(page, reset_offer=[ready(row(), row("weekly", "t2", "Weekly reset"), continues=3)])
    open_panel(page)
    panel = page.locator(PANEL)
    expect(panel.locator(".rp-title")).to_have_text("Use a Claude reset?")
    expect(panel.locator(".rp-row")).to_have_count(2)
    expect(panel.locator(".rp-row").first).to_contain_text("2 left, expires")
    expect(panel.locator(".rp-quiet")).to_have_text("5-hour 43%, weekly 12% used. This will also continue 3 chats")
    assert page.evaluate("document.querySelectorAll('.widget [title]').length") == 0
    use(page, 1)
    assert calls(page, "reset_use") == ["t2"]
    expect(panel).to_contain_text("Limit reset used.")
    expect(panel.locator(".rp-cancel")).to_have_text("Close")
    panel.locator(".rp-cancel").click()
    expect(panel).to_be_hidden()
    expect(page.locator(ICON.format("claude"))).to_be_focused()


def test_nothing_that_opened_the_panel_can_confirm(page):
    prepare(page)
    icon = page.locator(ICON.format("claude"))
    icon.dblclick()
    page.clock.run_for(100)
    expect(page.locator(PANEL)).to_be_visible()
    # A click right after the rows appear counts for nothing.
    page.locator(f"{PANEL} .rp-use").click()
    assert calls(page, "reset_use") == []
    page.keyboard.press("Escape")
    # Enter held on the icon: the repeats neither close the panel nor reach a button.
    icon.focus()
    page.keyboard.down("Enter")
    page.clock.run_for(100)
    for _ in range(5):
        page.keyboard.down("Enter")
        page.clock.run_for(200)
    page.keyboard.up("Enter")
    expect(page.locator(PANEL)).to_be_visible()
    expect(page.locator(f"{PANEL} .rp-cancel")).to_be_focused()
    page.locator(f"{PANEL} .rp-use").focus()
    page.keyboard.down("Enter")
    page.keyboard.down("Enter")
    page.keyboard.up("Enter")
    assert len(calls(page, "reset_use")) == 1  # the deliberate first press only, well after the rows appeared


def test_two_clicks_send_one_use_and_the_buttons_lock_in_place(page):
    prepare(page, open_list=True, reset_use=["hang"])
    open_panel(page)
    page.clock.run_for(600)
    before = page.locator(PANEL).bounding_box()
    page.locator(f"{PANEL} .rp-use").dblclick()
    page.locator(f"{PANEL} .rp-use").click(force=True)
    page.clock.run_for(100)
    assert calls(page, "reset_use") == ["t1"]
    expect(page.locator(f"{PANEL} .rp-quiet")).to_have_text("Using the reset\u2026")
    assert page.locator(f"{PANEL} button:not(:disabled)").count() == 0
    assert page.locator(PANEL).bounding_box() == before
    # Closing does not cancel it; reopening shows where it is, then its result.
    page.keyboard.press("Escape")
    expect(page.locator(ICON.format("claude"))).to_be_focused()
    open_panel(page)
    expect(page.locator(f"{PANEL} .rp-quiet")).to_have_text("Using the reset\u2026")
    assert page.locator(PANEL).bounding_box() == before
    page.keyboard.press("Escape")
    page.evaluate("window.__reset.held.reset_use({ok: true, status: 'reset', message: 'Limit reset used.'})")
    page.clock.run_for(100)
    open_panel(page)
    expect(page.locator(PANEL)).to_contain_text("Limit reset used.")
    assert calls(page, "reset_use") == ["t1"] and len(calls(page, "reset_offer")) == 1


@pytest.mark.parametrize("failure", ["hang", "throw"])
def test_a_lost_reply_is_recovered_through_status(page, failure):
    prepare(page, reset_use=[failure], reset_manage=[reply("working", "Still working."),
                                                    reply("went_through", "Your earlier try went through.")])
    open_panel(page)
    use(page)
    page.clock.run_for(70000)
    expect(page.locator(PANEL)).to_contain_text("Your earlier try went through.")
    assert len(calls(page, "reset_use")) == 1
    assert [c["action"] for c in calls(page, "reset_manage")] == ["status", "status"]


def test_after_a_reload_a_running_use_is_asked_about_not_repeated(page):
    prepare(page, reset_offer=[reply("working", "Still working.")],
            reset_manage=[reply("working", "Still working."), reply("unconfirmed",
                          "Couldn't confirm it. The reset may have been used.", resumable=True)])
    open_panel(page)
    expect(page.locator(PANEL)).to_contain_text("Still working.")
    page.clock.run_for(5000)
    expect(page.locator(PANEL)).to_contain_text("Couldn't confirm it.")
    assert calls(page, "reset_use") == []
    page.evaluate("offer => window.__reset.replies.reset_offer = [offer]", ready(resume_row()))
    page.get_by_role("button", name="Check again").click()
    page.clock.run_for(100)
    expect(page.locator(PANEL)).to_contain_text("so it shouldn't use a second reset.")


def test_stopping_a_retry_warns_first(page):
    prepare(page, reset_offer=[ready(resume_row())],
            reset_manage=[reply("stopped", "Stopped retrying. The reset may already have been used.", notice="n1")])
    open_panel(page)
    page.get_by_role("button", name="Stop retrying this one").click()
    expect(page.locator(PANEL)).to_contain_text("A new try could use another reset.")
    assert calls(page, "reset_manage") == []
    page.clock.run_for(600)
    page.get_by_role("button", name="Stop retrying", exact=True).click()
    page.clock.run_for(100)
    assert calls(page, "reset_manage") == [{"action": "stop", "token": "t1"}]
    expect(page.locator(PANEL)).to_contain_text("Stopped retrying.")


@pytest.mark.parametrize("status,message,extra", [
    ("none", "No resets you can use right now.", {"count": 3}),
    ("cooldown", "Try again at 14:05.", {"retryAt": 4102444800}),
    ("busy", "Another Branchglance window is checking or using a reset.", {}),
    ("unavailable", "Couldn't read resets right now.", {}),
    ("off", "This is turned off, so nothing was sent.", {}),
    ("sign_in", "Open Claude Code to refresh your sign-in.", {}),
    ("codex_sign_in", "Sign in to Codex with ChatGPT to use resets here.", {}),
])
def test_offer_statuses_show_their_words_and_no_use_button(page, status, message, extra):
    prepare(page, reset_offer=[reply(status, message, **extra)])
    open_panel(page)
    expect(page.locator(PANEL)).to_contain_text(message)
    expect(page.locator(f"{PANEL} .rp-use")).to_have_count(0)
    if status == "none":
        expect(page.locator(PANEL)).to_contain_text("3 resets on your account.")
    if status in ("sign_in", "codex_sign_in"):
        expect(page.locator(PANEL).get_by_role("button", name="Check again")).to_have_count(1)


@pytest.mark.parametrize("status,message", [
    ("already_used", "This reset was already used."), ("not_sent", "Not sent. Nothing was used."),
    ("not_saved", "Couldn't save the request, so nothing was sent."),
    ("unreachable", "Couldn't check your account with Claude, so nothing was sent."),
    ("credit_gone", "That reset is no longer available. Nothing was sent."),
    ("refused", "Claude refused the request. Nothing was used."),
    ("nothing_to_reset", "There's nothing to reset right now."),
    ("server_cooldown", "Claude says to wait before using a reset."),
    ("update_codex", "Update Codex to use resets here."), ("ineligible", "This reset isn't available to your account."),
    ("no_credit", "Codex says this reset isn't available."), ("may_have_used", "It may already have been used."),
    ("account_changed", "Your account changed. Check the resets again."),
    ("expired_offer", "That took too long. Check the resets again."),
])
def test_use_statuses_show_their_words(page, status, message):
    prepare(page, reset_use=[reply(status, message)])
    open_panel(page)
    use(page)
    expect(page.locator(PANEL)).to_contain_text(message)
    expect(page.locator(f"{PANEL} .rp-use")).to_have_count(0)


def test_a_stale_offer_is_redrawn_and_needs_a_new_confirmation(page):
    prepare(page, reset_use=[reply("stale", "Something changed. Check the resets again.",
                                   offer=ready(row(token="t9")))])
    open_panel(page)
    use(page)
    expect(page.locator(PANEL)).to_contain_text("Something changed.")
    page.locator(f"{PANEL} .rp-use").click()
    assert calls(page, "reset_use") == ["t1"]
    use(page)
    assert calls(page, "reset_use") == ["t1", "t9"]


def test_a_refused_bridge_call_shows_its_error(page):
    prepare(page, reset_use=[{"ok": False, "status": "retryable", "error": "The widget is busy. Try again."}])
    open_panel(page)
    use(page)
    expect(page.locator(PANEL)).to_contain_text("The widget is busy. Try again.")
    assert len(calls(page, "reset_use")) == 1


def test_an_unreadable_record_warns_before_clearing(page):
    warning = "Clearing it forgets any unfinished try. A new try could use another reset."
    prepare(page, reset_offer=[reply("unreadable", "The saved reset record can't be read, so resets are paused.",
                                     clearWarning=warning)],
            reset_manage=[reply("cleared", "Cleared.")])
    open_panel(page)
    expect(page.locator(PANEL)).to_contain_text(warning)
    page.clock.run_for(600)
    page.get_by_role("button", name="Clear", exact=True).click()
    page.clock.run_for(100)
    assert calls(page, "reset_manage") == [{"action": "clear", "provider": "claude"}]
    expect(page.locator(PANEL)).to_contain_text("Cleared.")


def test_a_notice_is_acknowledged_only_after_it_was_on_screen(page):
    notice = {"id": "n7", "code": "expired", "message": "Your last try was never confirmed. It may have been used."}
    prepare(page, reset_offer=[ready(notice=notice)])
    open_panel(page)
    expect(page.locator(PANEL)).to_contain_text(notice["message"])
    page.keyboard.press("Escape")  # gone before it could be read
    assert calls(page, "reset_manage") == []
    open_panel(page)
    page.clock.run_for(800)
    assert calls(page, "reset_manage") == []  # forgetting it now would make the buttons beside it stale
    page.keyboard.press("Escape")
    assert calls(page, "reset_manage") == [{"action": "acknowledge", "provider": "claude", "notice": "n7"}]


def test_outside_text_is_shown_as_text(page):
    hostile = '<img src=x onerror="window.__pwned=1">'
    notice = {"id": "n1", "code": "x", "message": hostile}
    prepare(page, reset_offer=[ready(row(title=hostile, text=hostile), notice=notice)])
    open_panel(page)
    expect(page.locator(f"{PANEL} .rp-kind")).to_have_text(hostile)
    expect(page.locator(f"{PANEL} img")).to_have_count(0)
    assert page.evaluate("window.__pwned === undefined")


def test_a_very_long_list_scrolls_and_keeps_the_footer_in_reach(page):
    prepare(page, reset_offer=[ready(*[row(token=f"t{i}") for i in range(20)])])
    open_panel(page)
    rows = page.locator(f"{PANEL} .rp-rows")
    assert rows.evaluate("e => e.clientHeight <= 440 && e.scrollHeight > e.clientHeight")
    expect(page.locator(f"{PANEL} .rp-cancel")).to_be_in_viewport()
    use(page, 19)
    assert calls(page, "reset_use") == ["t19"]
