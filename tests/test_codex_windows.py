from __future__ import annotations

import pytest

from token_tracker.providers import codex_windows

PLUS = {"primary": {"usedPercent": 40, "windowDurationMins": 300, "resetsAt": 2_000_000_000},
        "secondary": {"usedPercent": 10, "windowDurationMins": 10080, "resetsAt": 2_000_500_000}}
FREE = {"primary": {"usedPercent": 12, "windowDurationMins": 43200, "resetsAt": 2_100_000_000},
        "secondary": None}


def test_plus_shape_files_by_length():
    out = codex_windows(PLUS)
    assert out["fiveHour"] is PLUS["primary"]
    assert out["weekly"] is PLUS["secondary"]
    assert out["complete"] is True


def test_free_shape_files_30_day_window_in_neither_band():
    out = codex_windows(FREE)
    assert out["fiveHour"] is None
    assert out["weekly"] is None
    assert out["complete"] is True


def test_swapped_positions_still_file_by_length():
    swapped = {"primary": PLUS["secondary"], "secondary": PLUS["primary"]}
    out = codex_windows(swapped)
    assert out["fiveHour"] is PLUS["primary"]
    assert out["weekly"] is PLUS["secondary"]


def test_only_weekly_length_present_leaves_five_hour_unfiled():
    only_weekly = {"primary": {"usedPercent": 5, "windowDurationMins": 10080}, "secondary": None}
    out = codex_windows(only_weekly)
    assert out["fiveHour"] is None
    assert out["weekly"] is only_weekly["primary"]


def test_only_five_hour_length_present_leaves_weekly_unfiled():
    only_five = {"primary": {"usedPercent": 5, "windowDurationMins": 300}, "secondary": {"usedPercent": 9}}
    out = codex_windows(only_five)
    assert out["fiveHour"] is only_five["primary"]
    assert out["weekly"] is None


def test_all_lengths_missing_keeps_today_positions():
    primary = {"usedPercent": 7}
    secondary = {"usedPercent": 3}
    out = codex_windows({"primary": primary, "secondary": secondary})
    assert out == {"fiveHour": primary, "weekly": secondary, "complete": False}


def test_missing_rate_keeps_today_positions_as_none():
    assert codex_windows(None) == {"fiveHour": None, "weekly": None, "complete": False}


@pytest.mark.parametrize("bad", [None, 0, -300, True, False, "300", float("nan"), float("inf"), [], {}])
def test_invalid_lengths_count_as_missing(bad):
    rate = {"primary": {"usedPercent": 1, "windowDurationMins": bad},
            "secondary": {"usedPercent": 2, "windowDurationMins": 10080}}
    out = codex_windows(rate)
    assert out["weekly"] is rate["secondary"]
    assert out["fiveHour"] is None
    assert out["complete"] is False


def test_invalid_length_on_both_falls_back_to_positions():
    rate = {"primary": {"windowDurationMins": "300"}, "secondary": {"windowDurationMins": True}}
    out = codex_windows(rate)
    assert out == {"fiveHour": rate["primary"], "weekly": rate["secondary"], "complete": False}


def test_local_session_field_name_is_read():
    rate = {"primary": {"used_percent": 4, "window_minutes": 300},
            "secondary": {"used_percent": 2, "window_minutes": 10080}}
    out = codex_windows(rate)
    assert out["fiveHour"] is rate["primary"]
    assert out["weekly"] is rate["secondary"]


def test_length_bands_edges():
    assert codex_windows({"primary": {"windowDurationMins": 240}})["fiveHour"] is not None
    assert codex_windows({"primary": {"windowDurationMins": 360}})["fiveHour"] is not None
    assert codex_windows({"primary": {"windowDurationMins": 361}})["fiveHour"] is None
    assert codex_windows({"primary": {"windowDurationMins": 8640}})["weekly"] is not None
    assert codex_windows({"primary": {"windowDurationMins": 11520}})["weekly"] is not None
    assert codex_windows({"primary": {"windowDurationMins": 8639}})["weekly"] is None


def test_two_windows_in_same_band_file_first_only():
    rate = {"primary": {"windowDurationMins": 300, "usedPercent": 1},
            "secondary": {"windowDurationMins": 300, "usedPercent": 2}}
    out = codex_windows(rate)
    assert out["fiveHour"] is rate["primary"]
    assert out["weekly"] is None
