"""Learned charger power (charge_rate.py).

Run:  py tests/test_charge_rate.py
"""

import os
import sys

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "custom_components", "wallbox_gateway"))
import charge_rate as CR  # noqa: E402

CASES = []
def case(fn):
    CASES.append(fn); return fn


def _fill(samples, start, minutes, kw):
    for m in range(minutes):
        CR.add_sample(samples, start + m * 60, kw)


@case
def test_learns_full_speed_and_ignores_slow_charging():
    """17 Nov: full speed reads 7.03 to 7.05 kW at the wall; solar mornings
    run 1.5 to 3 kW and must not drag it down."""
    s = []
    assert CR.learned_kw(s) is None
    _fill(s, 0, 20, 7.04)
    assert CR.learned_kw(s) is None                       # not enough yet
    _fill(s, 3600, 40, 7.05)
    _fill(s, 7200, 90, 2.2)                               # solar-throttled
    assert CR.learned_kw(s) == 7.05


@case
def test_one_sample_a_minute_while_charging_only():
    s = []
    assert CR.add_sample(s, 0, 7.0)
    assert not CR.add_sample(s, 30, 7.0)                  # too soon
    assert not CR.add_sample(s, 120, 0.4)                 # not charging
    assert not CR.add_sample(s, 180, None)
    assert CR.add_sample(s, 240, 7.0) and len(s) == 2


@case
def test_old_samples_drop_off():
    s = []
    _fill(s, 0, 40, 11.0)                                 # an old, faster charger
    _fill(s, CR.KEEP_SECS + 3600, 40, 7.0)
    assert CR.learned_kw(s) == 7.0


@case
def test_three_phase_rate():
    s = []
    _fill(s, 0, 60, 21.8)
    assert CR.learned_kw(s) == 21.8


@case
def test_battery_side_power():
    assert abs(CR.battery_kw(7.05, 0.88) - 6.204) < 1e-9
    assert CR.battery_kw(7.0, 3) == 7.0 * 0.9             # bad efficiency falls back


# --- The car draws less than the charger offers (30 Nov 2026) ---------------

DAY = 86400


def _fill_full(samples, start, minutes, kw, full=True):
    for m in range(minutes):
        CR.add_sample(samples, start + m * 60, kw, full)


def _night_of_30_nov():
    """Weeks of 7.03 kW nights, then a car that only takes 2.9 kW (12 A) with
    the Wallbox offering 32 A."""
    s = []
    for night in range(5):
        _fill_full(s, night * DAY, 180, 7.03)
    _fill_full(s, 6 * DAY, 106, 2.89)                    # 04:14 to 06:00
    return s, 6 * DAY + 106 * 60


@case
def test_plans_at_the_rate_the_car_takes():
    s, now = _night_of_30_nov()
    assert CR.learned_kw(s) == 7.03                       # the old top rate stays
    assert CR.limited_kw(s, now) == 2.89
    assert CR.effective_kw(s, now) == 2.89                # what the planner uses


@case
def test_slow_solar_by_day_is_not_a_limit():
    """Solar-throttled daytime charging isn't a full offer."""
    s = []
    _fill_full(s, 0, 180, 7.03)
    _fill_full(s, DAY, 240, 2.4, full=False)
    now = DAY + 240 * 60
    assert CR.limited_kw(s, now) is None
    assert CR.effective_kw(s, now) == 7.03


@case
def test_top_end_taper_is_not_a_limit():
    """A charge to 100% tapers for its last half hour; the upper quartile of
    the last two hours still reads full speed."""
    s = []
    _fill_full(s, 0, 180, 7.03)
    _fill_full(s, DAY, 90, 7.03)
    _fill_full(s, DAY + 90 * 60, 30, 3.1)
    assert CR.limited_kw(s, DAY + 120 * 60) is None


@case
def test_back_to_full_speed_after_a_fix():
    s, now = _night_of_30_nov()
    _fill_full(s, 7 * DAY, 120, 7.04)                     # fixed: full speed again
    now = 7 * DAY + 120 * 60
    assert CR.limited_kw(s, now) is None
    assert CR.effective_kw(s, now) == 7.03


@case
def test_needs_twenty_minutes_before_believing_a_limit():
    s = []
    _fill_full(s, 0, 180, 7.03)
    _fill_full(s, DAY, 19, 2.89)
    assert CR.limited_kw(s, DAY + 19 * 60) is None
    CR.add_sample(s, DAY + 19 * 60, 2.89, True)
    assert CR.limited_kw(s, DAY + 20 * 60) == 2.89


@case
def test_first_slow_night_is_caught_within_half_an_hour():
    """Older full-speed nights don't dilute a new limit: only the latest run
    counts."""
    s = []
    for night in range(5):
        _fill_full(s, night * DAY, 180, 7.03)
    _fill_full(s, 6 * DAY, 25, 2.89)
    assert CR.limited_kw(s, 6 * DAY + 25 * 60) == 2.89


@case
def test_a_short_resume_does_not_stand_on_its_own():
    """A 10-minute top-up at the end (e.g. tapering after a pause) is too short;
    the last real run decides."""
    s = []
    _fill_full(s, 0, 180, 7.03)
    _fill_full(s, DAY, 120, 7.03)
    _fill_full(s, DAY + 150 * 60, 10, 2.5)               # 30 min gap, then a short run
    assert CR.limited_kw(s, DAY + 160 * 60) is None


@case
def test_old_limit_evidence_goes_stale():
    s, now = _night_of_30_nov()
    assert CR.limited_kw(s, now + 6 * DAY) == 2.89
    assert CR.limited_kw(s, now + 8 * DAY) is None


@case
def test_older_samples_get_their_flag_from_the_clock():
    """Samples saved before the flag (two fields) are marked by a predicate,
    e.g. sun down; learning still reads them."""
    s = [[0, 7.03], [60, 2.89], [120, 2.9, 1]]
    n = CR.backfill_full_offer(s, lambda ts: ts == 60)
    assert n == 2 and s[0] == [0, 7.03, 0] and s[1] == [60, 2.89, 1] and s[2] == [120, 2.9, 1]
    legacy = [[i * 60, 7.03] for i in range(40)]
    assert CR.learned_kw(legacy) == 7.03


@case
def test_samples_record_the_offer():
    s = []
    CR.add_sample(s, 0, 2.89, True)
    CR.add_sample(s, 60, 2.4)
    assert s == [[0, 2.89, 1], [60, 2.4, 0]]


def main():
    for fn in CASES:
        fn(); print(f"  ok  {fn.__name__}")
    print(f"\n{len(CASES)}/{len(CASES)} passed")


if __name__ == "__main__":
    main()
