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
    days = commuter_then(MON, 3, [HOME, ERRAND, HOME])   # Mon to Wed of week 4 at home
    now = datetime(2026, 12, 16, 19, 0)                  # Wed evening
    assert R.suggest("normal", days, now, R.SOURCE_LOCATION) == (
        "home", "The car has stayed home 5 days in a row (Sat to Wed), longer than its usual 2-day break.")
    # a long weekend (even 4 days) isn't enough
    days = commuter_then(MON, 3, [HOME, HOME])
    assert R.suggest("normal", days, datetime(2026, 12, 15, 19, 0), R.SOURCE_LOCATION) is None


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
    days = build(MON, rows + [HOME] * 6)                    # Mon..Sat wk 4 all home
    assert R.suggest("normal", days, datetime(2026, 12, 16, 19, 0), R.SOURCE_PLUG) is None  # Wed
    assert R.suggest("normal", days, datetime(2026, 12, 19, 19, 0), R.SOURCE_PLUG)[0] == "home"  # Sat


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
    days = commuter_then(MON, 3, [HOME, ERRAND, HOME])
    now = datetime(2026, 12, 16, 19, 0, tzinfo=timezone(timedelta(hours=11)))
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
def test_usual_departures_and_matching():
    days = commuter_then(MON, 3, [OUT])
    usual = R.usual_departures(days, datetime(2026, 12, 14, 0, 0))
    assert usual and {s for s, _ in usual} == {15}, usual
    assert R.is_usual_time(15, 0, usual) and R.is_usual_time(17, 0, usual)
    assert not R.is_usual_time(20, 0, usual)               # TRIP's 10:00
    assert not R.is_usual_time(15, 5, usual)               # never left on a Saturday
    assert not R.is_usual_time(15, 0, [(15, 0), (15, 0)])  # needs 3 trips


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
    usual = R.usual_departures(days, since)
    assert {s for s, _ in usual} == {15}, usual                     # the pre-leave 07:30
    assert not R.is_usual_time(18, 1, usual)
    assert R.suggest("home", days, datetime(2026, 12, 22, 19, 0), R.SOURCE_LOCATION, since) is None


@case
def test_already_out_at_dawn_is_not_a_departure():
    days = build(MON, [[0] * 48] * 10)
    assert R.usual_departures(days, datetime(2026, 12, 3)) == []
    days = build(MON, [HOME, [1] * 8 + [0] * 40])
    assert R.usual_departures(days, datetime(2026, 11, 25)) == [(8, 1)]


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


# ---- any job or roster ----

NIGHT_AM = [0] * 14 + [1] * 34                 # back home 07:00
NIGHT_PM = [1] * 42 + [0] * 6                  # left 21:00


def night_rows(first: date, upto: date, last_shift: date) -> dict:
    """Night shifts Mon-Fri 21:00 to 07:00 until ``last_shift`` night."""
    rows, d = [], first
    while d <= upto:
        works = d.weekday() < 5 and d <= last_shift
        worked = (d - timedelta(days=1)).weekday() < 5 and d - timedelta(days=1) <= last_shift and d > first
        row = [1] * 48
        if worked:
            row[:14] = [0] * 14
        if works:
            row[42:] = [0] * 6
        rows.append(row)
        d += timedelta(days=1)
    return build(first, rows)


@case
def test_night_shift_learns_its_own_hours():
    days = night_rows(MON, date(2026, 12, 16), date(2026, 12, 11))
    first = R.learn_span(days, datetime(2026, 12, 11, 12, 0))
    assert 38 <= first <= 42, first                      # about 20:00, not 07:00
    # a normal work week never looks like "home all day"
    days = night_rows(MON, date(2026, 12, 9), date(2026, 12, 31))
    assert R.suggest("normal", days, datetime(2026, 12, 9, 19, 5), R.SOURCE_LOCATION) is None
    # on leave from Sat 12: Sat to Wed nights at home
    days = night_rows(MON, date(2026, 12, 17), date(2026, 12, 11))
    assert R.suggest("normal", days, datetime(2026, 12, 16, 10, 5), R.SOURCE_LOCATION) is None
    got = R.suggest("normal", days, datetime(2026, 12, 17, 10, 5), R.SOURCE_LOCATION)
    assert got and got[0] == "home" and "(Sat to Wed)" in got[1], got


EARLY = [1] * 12 + [0] * 17 + [1] * 19         # 06:00 to 14:30
LATE = [1] * 28 + [0] * 17 + [1] * 3           # 14:00 to 22:30


@case
def test_rotating_shifts_match_any_usual_start():
    rows, d = [], MON
    for w in range(4):                           # alternate weeks, Mon-Fri
        for i in range(7):
            rows.append((EARLY if w % 2 == 0 else LATE) if i < 5 else HOME)
    since = datetime(2026, 12, 21, 9, 0)         # Home more from Mon 21 Dec
    late_back = rows + [HOME, LATE, LATE]        # back on lates Tue 22, Wed 23
    days = build(MON, late_back)
    # a late shift is only 5 h in at the 19:05 check: caught at 10:05 next day
    assert R.suggest("home", days, datetime(2026, 12, 23, 19, 5), R.SOURCE_PLUG, since) is None
    got = R.suggest("home", days, datetime(2026, 12, 24, 10, 5), R.SOURCE_PLUG, since)
    assert got == ("normal", "The car left at its usual time on Wed and was out most of the day."), got
    early_back = build(MON, rows + [HOME, HOME, EARLY])
    got = R.suggest("home", early_back, datetime(2026, 12, 23, 19, 5), R.SOURCE_LOCATION, since)
    assert got and got[0] == "normal", got
    # a day trip at 10:00 still isn't a shift
    days = build(MON, rows + [HOME, HOME, TRIP])
    assert R.suggest("home", days, datetime(2026, 12, 23, 19, 5), R.SOURCE_LOCATION, since) is None


def roster(first: date, n: int, on: int, off: int) -> list:
    return [OUT if i % (on + off) < on else HOME for i in range(n)]


@case
def test_four_on_four_off_roster():
    rows = roster(MON, 38, 4, 4)                 # ends 2 days into an off block
    # finish that off block normally (4 days home): no suggestion
    days = build(MON, rows + [HOME, HOME])
    end = MON + timedelta(days=39)
    assert R.suggest("normal", days, datetime.combine(end, datetime.min.time()).replace(hour=19, minute=5),
                     R.SOURCE_LOCATION) is None
    # two days past the usual 4: suggest
    days = build(MON, rows + [HOME] * 5)          # 7 days: 3 past the usual 4
    end = MON + timedelta(days=42)
    got = R.suggest("normal", days, datetime.combine(end, datetime.min.time()).replace(hour=19, minute=5),
                    R.SOURCE_LOCATION)
    assert got and got[0] == "home" and "usual 4-day break" in got[1], got


@case
def test_one_holiday_week_does_not_stretch_the_usual_break():
    rows, d = [], MON
    for i in range(35):
        d = MON + timedelta(days=i)
        holiday = 7 <= i < 14
        rows.append(HOME if holiday or d.weekday() >= 5 else OUT)
    days = build(MON, rows + [HOME] * 3)         # 35 days end on a Sunday; Mon to Wed home
    got = R.suggest("normal", days, datetime(2026, 12, 30, 19, 5), R.SOURCE_LOCATION)
    assert got and "usual 2-day break" in got[1], got


@case
def test_a_car_that_is_rarely_out_gets_no_home_more():
    rows = [OUT if i % 7 == 2 else HOME for i in range(35)] + [HOME] * 10
    days = build(MON, rows)
    assert R.suggest("normal", days, datetime(2027, 1, 6, 19, 5), R.SOURCE_LOCATION) is None


# ---- review 18 Dec 2026 ----

DAY_SHIFT = [1] * 12 + [0] * 24 + [1] * 12      # 06:00 to 18:00
NIGHT_A = [0] * 12 + [1] * 36                   # home 06:00 after a night
NIGHT_B = [1] * 36 + [0] * 12                   # left 18:00


def checks(days: dict, mode: str, start: date, n: int, source=R.SOURCE_LOCATION):
    """Run the two daily checks for ``n`` days, asking like the assistant does;
    returns the suggestions made."""
    made, asked, last = [], {}, None
    for i in range(n):
        for hh in (10, 19):
            now = datetime.combine(start + timedelta(days=i), datetime.min.time()).replace(hour=hh, minute=5)
            cut = {k: v for k, v in days.items() if k <= now.date().isoformat()}
            got = R.suggest(mode, cut, now, source, None, None, asked)
            if got and R.may_suggest(last, got[0], now.date()):
                made.append((now, got))
                last = {"kind": got[0], "date": now.date().isoformat()}
                asked[got[0]] = now
    return made


@case
def test_day_night_rotation_is_not_home():
    rows = {}
    for i in range(70):
        d = MON + timedelta(days=i)
        nights = (i // 14) % 2 == 1
        row = [1] * 48
        if d.weekday() < 5:
            if nights:
                row[36:] = [0] * 12
            else:
                row = list(DAY_SHIFT)
        prev = d - timedelta(days=1)
        if ((i - 1) // 14) % 2 == 1 and prev.weekday() < 5 and i > 0:
            row[:12] = [0] * 12
        rows[d.isoformat()] = row
    made = checks(rows, "normal", MON + timedelta(days=28), 42)
    assert made == [], made


@case
def test_night_job_then_day_job_is_not_home():
    rows = {}
    for i in range(70):
        d = MON + timedelta(days=i)
        row = [1] * 48
        if i < 35:
            if d.weekday() < 5:
                row[40:] = [0] * 8
            if (d - timedelta(days=1)).weekday() < 5 and i > 0:
                row[:16] = [0] * 16
        elif d.weekday() < 5:
            row = [1] * 14 + [0] * 22 + [1] * 12
        rows[d.isoformat()] = row
    made = checks(rows, "normal", MON + timedelta(days=35), 30)
    assert made == [], made


@case
def test_saturday_trip_at_commute_time_is_not_routine():
    sat_trip = [1] * 16 + [0] * 14 + [1] * 18      # 08:00 to 15:00
    days = commuter_then(MON, 3, [HOME] * 5 + [HOME, HOME, HOME, HOME, HOME, sat_trip])
    since = datetime(2026, 12, 12, 9, 0)            # Home more from Sat 12
    assert R.suggest("home", days, datetime(2026, 12, 19, 19, 5), R.SOURCE_LOCATION, since) is None


@case
def test_a_dismissed_home_more_waits_longer():
    days = commuter_then(MON, 3, [HOME] * 14)
    made = checks(days, "normal", date(2026, 12, 14), 14)
    gaps = [(b[0] - a[0]).days for a, b in zip(made, made[1:])]
    assert made and all(g >= 7 for g in gaps), [m[0] for m in made]


def main():
    for fn in CASES:
        fn(); print(f"  ok  {fn.__name__}")
    print(f"\n{len(CASES)}/{len(CASES)} passed")


if __name__ == "__main__":
    main()
