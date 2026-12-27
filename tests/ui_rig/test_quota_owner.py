"""An old or missing limit still says whose it is, and the two limit rows line up."""
import pytest

QUOTA = """([state]) => {
  const t = window.__tokenTrackerTest, data = t.state.snapshot, now = Date.now(), ago = m => new Date(now - m * 60000).toISOString();
  data.generatedAt = ago(0);
  for (const p of data.providers) {
    p.connected = true; p.identityVerified = true; p.limitsUpdatedAt = ago(state === 'stale' ? 42 : 0); delete p._quotaWindowObservedAt;
    const band = (percent, seconds) => state === 'missing' ? {} : {percent, resetAt: now / 1000 + seconds, ...(state === 'stale' ? {lastKnown: true} : {})};
    p.fiveHour = band(42, 7800); p.weekly = band(58, 260000);
  }
  t.render(data); t.notch.autoExpanded = false; window.tokenTrackerCloseInspection();
}"""

ROWS = """() => { const paint = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
  const rgb = el => { paint.clearRect(0, 0, 1, 1); paint.fillStyle = getComputedStyle(el).backgroundColor; paint.fillRect(0, 0, 1, 1);
    return [...paint.getImageData(0, 0, 1, 1).data]; };
  return ['#resets', '#weekly-resets'].flatMap(id => [...document.querySelectorAll(id + ' .rr')].map(row => {
  const top = document.querySelector(id).getBoundingClientRect().top, place = s => row.querySelector(s).getBoundingClientRect();
  const name = row.querySelector('.rr-left .rr-provider');
  return {claude: row.classList.contains('provider-claude'), figure: place('.rr-left b').top - top, bar: place('.meter').top - top,
    colour: getComputedStyle(row.querySelector('.meter i')).backgroundColor, rgb: rgb(row.querySelector('.meter i')), name: name && name.getBoundingClientRect().width > 5 ? name.textContent : null};
})); }"""


def luminance(rgba):
    linear = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in (v / 255 for v in rgba[:3])]
    return .2126 * linear[0] + .7152 * linear[1] + .0722 * linear[2]


def rows(page, state):
    page.set_viewport_size({"width": 840, "height": 1000})
    page.wait_for_function("window.__tokenTrackerTest.state.snapshot")
    page.evaluate(QUOTA, [state])
    page.wait_for_function("document.body.dataset.notchMode === 'controls'")
    page.evaluate("() => window.tokenTrackerPageBox(540, window.__tokenTrackerTest.notchHeight('controls'), 0)")
    page.wait_for_timeout(400)
    found = page.evaluate(ROWS)
    assert len(found) == 4
    return found


@pytest.mark.parametrize("state", ("live", "stale"))
def test_each_provider_keeps_its_own_bar_colour(page, state):
    found = rows(page, state)
    codex, claude = ({r["colour"] for r in found if r["claude"] is side} for side in (False, True))
    assert len(codex) == len(claude) == 1 and codex != claude, found


def test_an_old_reading_is_dimmer_than_a_live_one(page):
    live, stale = rows(page, "live"), rows(page, "stale")
    assert all(a["rgb"][3] == b["rgb"][3] == 255 for a, b in zip(live, stale)), (live, stale)
    # The bars sit on a near-black panel, so less luminance is less contrast.
    assert all(luminance(b["rgb"]) < luminance(a["rgb"]) * .8 for a, b in zip(live, stale)), (live, stale)


def test_a_missing_reading_shows_the_provider_name(page):
    assert {r["name"] for r in rows(page, "missing")} == {"Codex", "Claude"}


def test_weekly_and_five_hour_rows_place_figure_and_bar_alike(page):
    found = rows(page, "live")
    for part in ("figure", "bar"):
        places = [r[part] for r in found]
        assert max(places) - min(places) < .5, found
