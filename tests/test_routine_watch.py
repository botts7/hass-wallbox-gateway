"""Unit tests for the Car use suggestions (routine changes). HA-free.
Run:  py tests/test_routine_watch.py
"""

import os
import sys
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "custom_components", "wallbox_gateway"))
import routine_watch as R  # noqa: E402

CASES = []
def case(fn):
    CASES.append(fn); return fn

OUT = [1] * 15 + [0] * 23 + [1] * 10        # out 07:30 to 19:00
HOME = [1] * 48
ERRAND = [1] * 24 + [0] * 4 + [1] * 20      # 2 h out at noon


def build(first: date, kinds) -> dict:
    """kinds: one row per day from ``first``."""
    return {(first + timedelta(days=i)).isoformat(): list(r) for i, r in enumerate(kinds)}


def commuter_then(first: date, weeks: int, tail) -> dict:
    """Mon-Fri out, weekends home, for ``weeks``, then the ``tail`` rows."""
    rows = []
    d = first
    for _ in range(weeks * 7):
        rows.append(OUT if d.weekday() < 5 else HOME)
        d += timedelta(days=1)
    return build(first, rows + list(tail))


MON = date(2026, 11, 23)   # a Monday


@case
def test_day_kind():
    assert R.day_kind(OUT) == "out"
    assert R.day_kind(HOME) == "home"
    assert R.day_kind(ERRAND) == "home"            # errands still count as home
    assert R.day_kind([None] * 48) is None
    assert R.day_kind(None) is None
    assert R.day_kind(OUT, upto_slot=20) is None   # today, only morning seen


@case
def test_home_more_after_two_usual_work_days_at_home():
    days = commuter_then(MON, 3, [HOME, ERRAND])   # Mon, Tue of week 4 at home
    now = datetime(2026, 12, 15, 19, 0)            # Tue evening
    assert R.suggest("normal", days, now, R.SOURCE_LOCATION) == (
        "home", "The car stayed home on Mon, Tue, days it's usually out.")
    # one day isn't enough
    days = commuter_then(MON, 3, [HOME])
    assert R.suggest("normal", days, datetime(2026, 12, 14, 19, 0), R.SOURCE_LOCATION) is None


@case
def test_weekends_and_usual_home_days_do_not_count():
    # Sat/Sun at home are normal for a commuter: no suggestion on Sunday night
    days = commuter_then(MON, 3, [OUT, OUT, OUT, OUT, OUT, HOME, HOME])
    assert R.suggest("normal", days, datetime(2026, 12, 20, 19, 0), R.SOURCE_LOCATION) is None


@case
def test_shift_worker_pattern_uses_their_own_weekdays():
    # out Thu-Sun, home Mon-Wed: home on Mon/Tue is normal, home Thu/Fri is a change
    rows = []
    d = MON
    for _ in range(21):
        rows.append(OUT if d.weekday() >= 3 else HOME)
        d += timedelta(days=1)
    days = build(MON, rows + [HOME, HOME, HOME, HOME, HOME])   # Mon..Fri wk 4 all home
    assert R.suggest("normal", days, datetime(2026, 12, 16, 19, 0), R.SOURCE_PLUG) is None  # Wed
    assert R.suggest("normal", days, datetime(2026, 12, 18, 19, 0), R.SOURCE_PLUG)[0] == "home"  # Fri


@case
def test_back_to_normal_after_one_routine_day_since_the_switch():
    days = commuter_then(MON, 3, [HOME, HOME, OUT, OUT])   # leave Mon/Tue, work Wed/Thu
    since = datetime(2026, 12, 14, 9, 0)                    # Home more set Mon
    got = R.suggest("home", days, datetime(2026, 12, 16, 19, 0), R.SOURCE_LOCATION, since)
    assert got == ("normal", "The car left at its usual time today and was out most of the day."), got
    # out days from before the switch don't count
    since = datetime(2026, 12, 17, 9, 0)
    assert R.suggest("home", days, datetime(2026, 12, 17, 19, 0), R.SOURCE_LOCATION, since) is None


@case
def test_home_more_ignores_days_before_switching_back_to_normal():
    days = commuter_then(MON, 3, [HOME, HOME, HOME])
    since = datetime(2026, 12, 16, 8, 0)   # user went back to Normal on Wed morning
    assert R.suggest("normal", days, datetime(2026, 12, 16, 19, 0), R.SOURCE_LOCATION, since) is None


@case
def test_away_only_from_a_location_sensor():
    days = commuter_then(MON, 3, [[0] * 48, [0] * 48])
    now = datetime(2026, 12, 15, 19, 0)
    assert R.suggest("normal", days, now, R.SOURCE_LOCATION)[0] == "away"
    # unplugged for two days is not away
    got = R.suggest("normal", days, now, R.SOURCE_PLUG)
    assert got is None or got[0] != "away", got


@case
def test_back_home_from_away():
    days = commuter_then(MON, 3, [[0] * 48, [0] * 36 + [1] * 12])
    since = datetime(2026, 12, 14, 8, 0)
    assert R.suggest("away", days, datetime(2026, 12, 15, 20, 0), R.SOURCE_LOCATION, since) == (
        "normal", "The car is back home.")
    assert R.suggest("away", days, datetime(2026, 12, 15, 20, 0), R.SOURCE_PLUG, since) == (
        "normal", "The car is plugged in again.")       # 18 h unplugged, then back
    # just set Away while still home: not "back"
    since = datetime(2026, 12, 15, 19, 0)
    assert R.suggest("away", days, datetime(2026, 12, 15, 20, 0), R.SOURCE_LOCATION, since) is None


@case
def test_aware_times_are_fine():
    from datetime import timezone
    days = commuter_then(MON, 3, [HOME, ERRAND])
    now = datetime(2026, 12, 15, 19, 0, tzinfo=timezone(timedelta(hours=11)))
    assert R.suggest("normal", days, now, R.SOURCE_LOCATION)[0] == "home"


@case
def test_cooldown():
    t = date(2026, 12, 18)
    assert R.may_suggest(None, "home", t)
    assert not R.may_suggest({"kind": "home", "date": "2026-12-17"}, "home", t)
    assert R.may_suggest({"kind": "home", "date": "2026-12-15"}, "home", t)
    assert R.may_suggest({"kind": "away", "date": "2026-12-18"}, "home", t)
    assert R.may_suggest({"kind": "home", "date": "junk"}, "home", t)


@case
def test_message():
    assert R.message("home", "X.").startswith("X. Switch Car use to Home more?")


TRIP = [1] * 20 + [0] * 16 + [1] * 12       # day trip: left 10:00, back 18:00


@case
def test_a_random_day_trip_on_leave_is_not_a_routine_day():
    days = commuter_then(MON, 3, [HOME, TRIP])
    since = datetime(2026, 12, 14, 9, 0)
    assert R.suggest("home", days, datetime(2026, 12, 15, 19, 0), R.SOURCE_LOCATION, since) is None
    # two trips in a row still ask (out most of two days)
    days = commuter_then(MON, 3, [HOME, TRIP, TRIP])
    got = R.suggest("home", days, datetime(2026, 12, 16, 19, 0), R.SOURCE_LOCATION, since)
    assert got == ("normal", "The car was out most of the day on Tue and Wed."), got


@case
def test_routine_place_visit_is_the_clearest_sign():
    days = commuter_then(MON, 3, [HOME, TRIP])
    since = datetime(2026, 12, 14, 9, 0)
    got = R.suggest("home", days, datetime(2026, 12, 15, 19, 0), R.SOURCE_LOCATION, since,
                    visits={"2026-12-15": "Work"})
    assert got == ("normal", "The car went to Work today."), got
    # a visit before the switch doesn't count
    assert R.suggest("home", days, datetime(2026, 12, 15, 19, 0), R.SOURCE_LOCATION, since,
                     visits={"2026-12-11": "Work"}) is None


@case
def test_usual_departure_and_routine_day():
    days = commuter_then(MON, 3, [OUT])
    assert R.usual_departure(days, date(2026, 12, 14)) == 15
    assert R.routine_day(days, date(2026, 12, 14))
    days = commuter_then(MON, 3, [TRIP])
    assert not R.routine_day(days, date(2026, 12, 14))


@case
def test_out_today():
    assert R.out_today(OUT, 30) == 15          # 07:30 to 15:00
    assert R.out_today(HOME, 30) == 0
    assert R.out_today(None, 30) == 0


@case
def test_away_while_parked_at_home_never_says_back_home():
    days = commuter_then(MON, 3, [HOME, HOME])           # flew out, car stayed home
    since = datetime(2026, 12, 14, 8, 0)
    assert R.suggest("away", days, datetime(2026, 12, 15, 20, 0), R.SOURCE_LOCATION, since) is None


@case
def test_back_from_away_from_the_plug_in_history():
    since = datetime(2026, 12, 14, 8, 0)
    days = commuter_then(MON, 3, [[1] * 16 + [0] * 32, [0] * 36 + [1] * 12])
    assert R.suggest("away", days, datetime(2026, 12, 15, 20, 0), R.SOURCE_PLUG, since) == (
        "normal", "The car is plugged in again.")
    # a short unplug isn't a trip away
    days = commuter_then(MON, 3, [HOME, [1] * 30 + [0] * 4 + [1] * 14])
    assert R.suggest("away", days, datetime(2026, 12, 15, 20, 0), R.SOURCE_PLUG, since) is None


@case
def test_leave_day_trips_never_become_the_usual_departure():
    # leave from Mon 7 Dec; Tue trips at 09:00 on 8 and 15 Dec, then 22 Dec 09:30
    trip9 = [1] * 18 + [0] * 16 + [1] * 14
    rows = []
    d = MON
    while d < date(2026, 12, 7):
        rows.append(OUT if d.weekday() < 5 else HOME); d += timedelta(days=1)
    while d <= date(2026, 12, 22):
        rows.append(trip9 if d.weekday() == 1 else HOME); d += timedelta(days=1)
    days = build(MON, rows)
    since = datetime(2026, 12, 7, 8, 0)
    assert R.usual_departure(days, date(2026, 12, 22), since.date()) == 15   # the pre-leave 07:30
    assert R.suggest("home", days, datetime(2026, 12, 22, 19, 0), R.SOURCE_LOCATION, since) is None


@case
def test_already_out_at_dawn_is_not_a_departure():
    assert R._first_out([0] * 48) is None
    assert R._first_out([1] * 8 + [0] * 40) == 8
    assert R._first_out(OUT) == 15


@case
def test_plug_source_needs_two_routine_days_and_no_plain_streak():
    since = datetime(2026, 12, 14, 9, 0)
    days = commuter_then(MON, 3, [HOME, HOME, OUT])          # one routine-looking unplug
    assert R.suggest("home", days, datetime(2026, 12, 16, 19, 0), R.SOURCE_PLUG, since) is None
    days = commuter_then(MON, 3, [HOME, OUT, OUT])
    assert R.suggest("home", days, datetime(2026, 12, 16, 19, 0), R.SOURCE_PLUG, since)[0] == "normal"
    days = commuter_then(MON, 3, [HOME, TRIP, TRIP])         # unplugged at odd times: no
    assert R.suggest("home", days, datetime(2026, 12, 16, 19, 0), R.SOURCE_PLUG, since) is None


@case
def test_asked_or_dismissed_needs_new_evidence():
    days = commuter_then(MON, 3, [HOME, TRIP])
    since = datetime(2026, 12, 14, 9, 0)
    visits = {"2026-12-15": "Work"}
    now = datetime(2026, 12, 18, 19, 0)
    assert R.suggest("home", days, now, R.SOURCE_LOCATION, since, visits)[0] == "normal"
    asked = {"normal": datetime(2026, 12, 15, 19, 5)}
    assert R.suggest("home", days, now, R.SOURCE_LOCATION, since, visits, asked) is None
    visits["2026-12-18"] = "Work"                              # a new visit asks again
    assert R.suggest("home", days, now, R.SOURCE_LOCATION, since, visits, asked)[0] == "normal"


@case
def test_airport_drop_off_does_not_end_away():
    since = datetime(2026, 12, 14, 8, 0)
    days = commuter_then(MON, 3, [[1] * 20 + [0] * 2 + [1] * 26])   # 1 h out, home again
    assert R.suggest("away", days, datetime(2026, 12, 14, 20, 0), R.SOURCE_LOCATION, since) is None


def main():
    for fn in CASES:
        fn(); print(f"  ok  {fn.__name__}")
    print(f"\n{len(CASES)}/{len(CASES)} passed")


if __name__ == "__main__":
    main()
