"""Unit tests for car use (normal / home more / away). HA-free.
Run:  py tests/test_usage_mode.py
"""

import os
import sys
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "custom_components", "wallbox_gateway"))
import usage_mode as U  # noqa: E402

CASES = []
def case(fn):
    CASES.append(fn); return fn

D = date(2026, 12, 18)


@case
def test_make_state():
    assert U.make_state("home", None, D) == {"mode": "home", "until": None}
    assert U.make_state("away", "2027-01-05", D) == {"mode": "away", "until": "2027-01-05"}
    assert U.make_state("home", date(2026, 12, 18), D) == {"mode": "home", "until": "2026-12-18"}
    assert U.make_state("normal", "2027-01-05", D) == {"mode": "normal", "until": None}
    assert U.make_state("home", "", D) == {"mode": "home", "until": None}
    assert U.make_state("holiday", None, D) is None
    assert U.make_state("home", "junk", D) is None
    assert U.make_state("home", "2026-12-17", D) is None      # already past


@case
def test_ends_at_3pm_on_the_until_day():
    st = U.make_state("home", "2026-12-20", D)
    assert U.current(st, D) == "home"
    assert U.current(st, datetime(2026, 12, 20, 14, 59)) == "home"
    assert not U.expired(st, datetime(2026, 12, 20, 14, 59))
    assert U.expired(st, datetime(2026, 12, 20, 15, 0))      # before the evening plan
    assert U.current(st, datetime(2026, 12, 20, 22, 0)) == "normal"
    assert U.current(st, date(2026, 12, 21)) == "normal"
    assert U.current(U.make_state("away", None, D), date(2030, 1, 1)) == "away"


@case
def test_until_today_after_3pm_is_already_over():
    assert U.make_state("home", "2026-12-18", datetime(2026, 12, 18, 10, 0)) is not None
    assert U.make_state("home", "2026-12-18", datetime(2026, 12, 18, 16, 0)) is None


@case
def test_aware_datetimes_are_read_as_local_wall_time():
    st = U.make_state("away", "2026-12-20", D)
    aware = datetime(2026, 12, 20, 16, 0, tzinfo=timezone(timedelta(hours=11)))
    assert U.expired(st, aware)


@case
def test_current_on_junk_is_normal():
    for bad in (None, {}, {"mode": "x"}, "home", {"mode": None}):
        assert U.current(bad, D) == "normal", bad
        assert not U.expired(bad, D)


@case
def test_home_reserve_only_lowers():
    assert U.reserve_for("home", 60, 30) == 30
    assert U.reserve_for("home", 20, 30) == 20       # already lower: kept
    assert U.reserve_for("normal", 60, 30) == 60
    assert U.reserve_for("away", 60, 30) == 60
    assert U.reserve_for("home", 60, None) == U.DEFAULT_HOME_RESERVE_PCT
    assert U.reserve_for("home", 60, 2) == U.MIN_HOME_RESERVE_PCT
    assert U.reserve_for("home", 95, 99) == U.MAX_HOME_RESERVE_PCT


@case
def test_away_target_never_raises():
    assert U.away_target(85, 60) == 60
    assert U.away_target(85, 91) == 85
    assert U.away_target(85, None) == 85


@case
def test_quiet_only_reminders_when_away():
    assert U.quiet("away", "reminder") and U.quiet("away", "balance-reminder")
    assert not U.quiet("away", "target")
    assert not U.quiet("home", "reminder") and not U.quiet("normal", "reminder")


@case
def test_label():
    assert U.label(U.make_state("home", "2027-01-05", D), D) == "Home more until 5 Jan, 3 pm"
    assert U.label(U.make_state("away", None, D), D) == "Away"
    assert U.label(None, D) == "Normal"
    assert U.label(U.make_state("home", "2026-12-19", D), datetime(2026, 12, 19, 15, 1)) == "Normal"


def main():
    for fn in CASES:
        fn(); print(f"  ok  {fn.__name__}")
    print(f"\n{len(CASES)}/{len(CASES)} passed")


if __name__ == "__main__":
    main()
