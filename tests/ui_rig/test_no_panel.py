"""With no panel behind the widget: what is painted, what a pointer in a gap does, where the weekly row sits."""
import pytest

import test_trees as trees

pytestmark = pytest.mark.ui_rig

PAINT = """selector => getComputedStyle(document.querySelector(selector)).backgroundColor"""
CLEAR = "rgba(0, 0, 0, 0)"


def see_through(page):
    page.evaluate("document.body.classList.add('see-through')")
    trees.settle(page)


def box(page, selector):
    return page.evaluate("s => document.querySelector(s).getBoundingClientRect().toJSON()", selector)


def test_the_weekly_row_follows_the_cards_when_a_long_tree_closes_above_a_resting_pointer(page, monkeypatch):
    for agent in ("a6", "a7", "a8"):
        monkeypatch.setitem(trees.AGENTS, agent, "a")
    closed, _, y = trees.rest_below_a_closing_tree(page)
    trees.assert_held(page, closed, y)
    cards = page.evaluate("""() => Math.max(...[...document.querySelectorAll('#chat-list .chat')]
        .map(c => c.getBoundingClientRect()).filter(r => r.height).map(r => r.bottom))""")
    # Before, the list stretched to the held height and left an empty panel between the last card and this row.
    assert box(page, ".widget>.weekly-resets")["top"] - cards <= 14


def test_only_the_solid_look_paints_a_panel_behind_the_widget(page):
    trees.hosted(page)
    panels = ["html", "body", ".widget", ".widget>.layout", "#chat-list"]
    assert page.evaluate(PAINT, ".widget") != CLEAR  # the fallback: no class, the panel stays
    see_through(page)
    assert [page.evaluate(PAINT, s) for s in panels] == [CLEAR] * len(panels)
    for row in (".widget>.resets", ".widget>.weekly-resets"):
        assert page.evaluate(PAINT, row) == "rgb(0, 0, 0)"
    shadow = page.evaluate("getComputedStyle(document.querySelector('.titlebar.compact-toolbar')).boxShadow")
    assert shadow.count("inset") == 4  # the middle bar is closed on all four sides


def test_crossing_every_gap_keeps_the_list_open(page):
    trees.hosted(page)
    see_through(page)
    x, _ = trees.card(page, trees.A)
    top, end = box(page, ".widget>.resets")["top"] + 2, box(page, ".widget>.weekly-resets")["bottom"] - 2
    page.mouse.move(x, top)
    page.mouse.move(x, end, steps=int(end - top))
    trees.settle(page)
    page.mouse.move(x, top, steps=int(end - top) // 3)
    trees.settle(page)
    assert trees.mode(page) == "inspect"
    assert trees.leaves(page) == 0
