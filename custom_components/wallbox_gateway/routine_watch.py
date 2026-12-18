"""Notice when the car's routine changes and suggest a Car use mode.

The user taps to switch (nothing changes on its own). Works from whatever
presence the assistant already learns, per half hour (home_pattern rows,
``{"YYYY-MM-DD": [48 x 1 home / 0 out / None unknown]}``):

- the car location entity when one is set (any device_tracker / person /
  binary_sensor: any car brand or phone), else
- the charger's own "car connected" history (plugged in = home).

Suggestions:
- Normal -> Home more: the last CHANGED_DAYS days that are usually out days
  (by this user's own history for that weekday, so shift workers and
  part-timers work too) were all spent at home.
- Home more -> Normal, the first that fits:
  - the car went to a routine place (a zone the user picked, e.g. Work) on a
    day after the switch: the clearest "back at work" sign;
  - one day out that matches the old routine (left within ROUTINE_SLACK of
    its usual time for that weekday and out most of the day); a random day
    trip on leave doesn't match;
  - OUT_STREAK days in a row out most of the day.
- Normal -> Away (location only): the car hasn't been home for AWAY_HOURS.
  Unplugged is not "away", so the plug-in history never suggests this.
- Away -> Normal: the car was seen out after Away was set, then home again for
  BACK_SLOTS (so a car left parked at home while flying out never triggers
  it). From the plug-in history "out" must last BACK_OUT_PLUG first.

Only what happened after the last Car use change counts (``since``): days
before the user switched say nothing about the new routine. Each suggestion
is made at most once per COOLDOWN_DAYS.

Pure, HA-free; charge_assistant.py does the I/O and the notification.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

SOURCE_LOCATION = "location"
SOURCE_PLUG = "plug"

DAY_FIRST, DAY_LAST = 14, 37      # 07:00 to 19:00, the part of the day that says "out"
OUT_MIN_SLOTS = 12                # 6 h out in that span = an out day
HOME_MAX_OUT_SLOTS = 6            # at most 3 h out = a home day (errands allowed)
MIN_KNOWN_SLOTS = 18              # enough of the span seen to judge the day
HISTORY_WEEKS = 3                 # same weekday in the weeks before
CHANGED_DAYS = 2                  # usual out days spent home before suggesting
OUT_STREAK = 2                    # out days in a row before suggesting Normal again
AWAY_HOURS = 36
BACK_SLOTS = 4                    # 2 h home in a row after being away
BACK_OUT_SLOTS = 24               # 12 h out (or unplugged) first: an airport drop-off isn't a trip
DEPART_FROM = 8                   # departures counted from 04:00
DEPART_WEEKS = 8                  # look this far back for pre-switch departures
ROUTINE_SLACK = 2                 # left within 1 h of the usual time
ROUTINE_OUT_SLOTS = 12            # and out at least 6 h
ASSUME_OUT_SLOTS = 6              # Home more: 3 h unplugged / out today = don't assume home
COOLDOWN_DAYS = 3

_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _row(days: dict, d: date):
    row = days.get(d.isoformat()) if isinstance(days, dict) else None
    return row if isinstance(row, list) and len(row) == 48 else None


def day_kind(row, upto_slot: int | None = None) -> str | None:
    """"out", "home" or None (not enough seen) for one day's daytime span.
    upto_slot limits today to the half hours already over."""
    if row is None:
        return None
    last = DAY_LAST if upto_slot is None else min(DAY_LAST, upto_slot - 1)
    span = [row[i] for i in range(DAY_FIRST, last + 1)]
    known = [v for v in span if v is not None]
    out = sum(1 for v in known if v == 0)
    if out >= OUT_MIN_SLOTS:
        return "out"
    if len(known) >= MIN_KNOWN_SLOTS and out <= HOME_MAX_OUT_SLOTS:
        return "home"
    return None


def usually_out(days: dict, d: date) -> bool:
    """Was this weekday mostly an out day in the HISTORY_WEEKS before?"""
    kinds = [day_kind(_row(days, d - timedelta(weeks=w))) for w in range(1, HISTORY_WEEKS + 1)]
    seen = [k for k in kinds if k is not None]
    return len(seen) >= 2 and sum(1 for k in seen if k == "out") * 2 > len(seen)


def _after(d: date, since: datetime | None) -> bool:
    """Is the whole day after the change? (The change day itself is mixed.)"""
    return since is None or d > since.date()


def _home_more(days: dict, today: date, slot: int,
               since: datetime | None = None) -> list[date] | None:
    """The recent usual-out days spent at home, newest first, or None."""
    found: list[date] = []
    for back in range(0, 8):
        d = today - timedelta(days=back)
        if not _after(d, since):
            if back == 0:
                continue      # changed today: judge from the next day on
            return None
        if not usually_out(days, d):
            continue
        kind = day_kind(_row(days, d), slot if back == 0 else None)
        if back == 0 and kind is None:
            continue          # today isn't over enough to judge: skip, don't fail
        if kind != "home":
            return None       # a usual out day that was out (or unseen): no change
        found.append(d)
        if len(found) >= CHANGED_DAYS:
            return found
    return None


def _first_out(row) -> int | None:
    """When the car left: the first home -> out change from 04:00 to 19:00.
    A car already out (or unplugged) at dawn has no departure: None."""
    if row is None:
        return None
    for i in range(DEPART_FROM, DAY_LAST + 1):
        if row[i] == 0 and row[i - 1] == 1:
            return i
    return None


def usual_departure(days: dict, d: date, before: date | None = None) -> int | None:
    """The slot the car usually leaves on this weekday: the median of up to
    HISTORY_WEEKS out days, looking back DEPART_WEEKS, only from days before
    ``before`` (the Car use change), so leave-time trips never become the
    "usual" time. None with fewer than 2."""
    starts = []
    for w in range(1, DEPART_WEEKS + 1):
        day = d - timedelta(weeks=w)
        if before is not None and day >= before:
            continue
        row = _row(days, day)
        if day_kind(row) == "out":
            f = _first_out(row)
            if f is not None:
                starts.append(f)
                if len(starts) >= HISTORY_WEEKS:
                    break
    if len(starts) < 2:
        return None
    starts.sort()
    return starts[(len(starts) - 1) // 2]


def routine_day(days: dict, d: date, upto_slot: int | None = None,
                before: date | None = None) -> bool:
    """Out most of the day, having left at about its usual (pre-switch) time
    for that weekday."""
    row = _row(days, d)
    if row is None:
        return False
    usual = usual_departure(days, d, before)
    first = _first_out(row)
    if usual is None or first is None or abs(first - usual) > ROUTINE_SLACK:
        return False
    last = DAY_LAST if upto_slot is None else min(DAY_LAST, upto_slot - 1)
    out = sum(1 for i in range(first, last + 1) if row[i] == 0)
    return out >= ROUTINE_OUT_SLOTS


def out_today(row, upto_slot: int) -> int:
    """Half hours out (or unplugged) in today's daytime span so far."""
    if row is None:
        return 0
    last = min(DAY_LAST, upto_slot - 1)
    return sum(1 for i in range(DAY_FIRST, last + 1) if row[i] == 0)


def _routine_back(days: dict, today: date, slot: int, since: datetime | None,
                  need: int = 1, before: date | None = None) -> date | None:
    """``need`` days in a row up to today (after the switch) that looked like
    the old routine; the newest of them, or None."""
    found = []
    for back in range(0, need + 1):
        d = today - timedelta(days=back)
        if not _after(d, since):
            break
        if routine_day(days, d, slot if back == 0 else None, before):
            found.append(d)
            if len(found) >= need:
                return found[0]
        elif back > 0:
            break             # the run is broken
    return None


def _visit_since(visits, today: date, since: datetime | None) -> tuple[date, str] | None:
    """The latest routine-place visit after the switch: (day, place)."""
    best = None
    for k, place in (visits or {}).items():
        try:
            d = date.fromisoformat(k)
        except ValueError:
            continue
        if d > today or not _after(d, since):
            continue
        if best is None or d > best[0]:
            best = (d, str(place))
    return best


def _out_streak(days: dict, today: date, slot: int,
                since: datetime | None = None) -> list[date] | None:
    found: list[date] = []
    for back in range(0, OUT_STREAK + 1):
        d = today - timedelta(days=back)
        if not _after(d, since):
            return None
        kind = day_kind(_row(days, d), slot if back == 0 else None)
        if back == 0 and kind != "out":
            continue          # today may still be young: count from yesterday
        if kind != "out":
            return None
        found.append(d)
        if len(found) >= OUT_STREAK:
            return found
    return None


def _slots_back(days: dict, now: datetime, since: datetime | None = None):
    """Recorded half hours, newest first, from the one before ``now``, back to
    the change (``since``)."""
    t = now.replace(minute=30 if now.minute >= 30 else 0, second=0, microsecond=0)
    for _ in range(48 * 4):
        t -= timedelta(minutes=30)
        if since is not None and t < since:
            return
        row = _row(days, t.date())
        yield row[t.hour * 2 + t.minute // 30] if row else None


def _away_long(days: dict, now: datetime, since: datetime | None = None) -> bool:
    need = AWAY_HOURS * 2
    seen_out = 0
    for v in _slots_back(days, now, since):
        if v == 1:
            return False
        if v == 0:
            seen_out += 1
        if seen_out >= need:
            return True
    return False


def _back_home(days: dict, now: datetime, since: datetime | None = None,
               need_out: int = 1) -> bool:
    """Home for the last BACK_SLOTS, after at least ``need_out`` half hours out
    since the switch."""
    vals = list(_slots_back(days, now, since))
    recent = vals[:BACK_SLOTS]
    if len(recent) < BACK_SLOTS or not all(v == 1 for v in recent):
        return False
    return sum(1 for v in vals[BACK_SLOTS:] if v == 0) >= need_out


def _naive(t):
    return t.replace(tzinfo=None) if isinstance(t, datetime) else None


def _later(a, b):
    a, b = _naive(a), _naive(b)
    if a is None:
        return b
    if b is None:
        return a
    return max(a, b)


def suggest(mode: str, days: dict, now: datetime, source: str,
            since: datetime | None = None, visits: dict | None = None,
            asked: dict | None = None) -> tuple[str, str] | None:
    """(mode to suggest, why) or None. ``now`` and ``since`` (the last Car use
    change, None if never) are local times. ``visits``: {"YYYY-MM-DD": place}
    for days the car went to a routine place. ``asked``: {kind: datetime} when
    that suggestion was last made or dismissed; only newer evidence asks again."""
    now = now.replace(tzinfo=None)
    changed = _naive(since)
    before = changed.date() if changed is not None else None
    asked = asked or {}
    today = now.date()
    slot = now.hour * 2 + (1 if now.minute >= 30 else 0)
    loc = source == SOURCE_LOCATION
    if mode == "normal":
        if loc and _away_long(days, now, _later(changed, asked.get("away"))):
            return "away", f"The car hasn't been home for over {AWAY_HOURS} hours."
        hm = _home_more(days, today, slot, _later(changed, asked.get("home")))
        if hm:
            when = ", ".join(_NAMES[d.weekday()] for d in reversed(hm))
            return "home", f"The car stayed home on {when}, days it's usually out."
    elif mode == "home":
        since = _later(changed, asked.get("normal"))
        v = _visit_since(visits, today, since)
        if v:
            when = "today" if v[0] == today else f"on {_NAMES[v[0].weekday()]}"
            return "normal", f"The car went to {v[1]} {when}."
        # Unplugged isn't out: from the plug-in history a day at home unplugged
        # looks like a day out, so it takes two routine-looking days in a row
        # (and no plain out streak).
        r = _routine_back(days, today, slot, since, 1 if loc else 2, before)
        if r:
            when = "today" if r == today else f"on {_NAMES[r.weekday()]}"
            return "normal", f"The car left at its usual time {when} and was out most of the day."
        if not loc:
            return None
        st = _out_streak(days, today, slot, since)
        if st:
            when = " and ".join(_NAMES[d.weekday()] for d in reversed(st))
            return "normal", f"The car was out most of the day on {when}."
    elif mode == "away":
        if _back_home(days, now, _later(changed, asked.get("normal")), BACK_OUT_SLOTS):
            return "normal", ("The car is back home." if loc
                              else "The car is plugged in again.")
    return None


def may_suggest(last: dict | None, kind: str, today: date) -> bool:
    """Cooldown: the same suggestion at most once per COOLDOWN_DAYS.
    ``last`` is {"kind": ..., "date": "YYYY-MM-DD"}."""
    if not isinstance(last, dict) or last.get("kind") != kind:
        return True
    try:
        made = date.fromisoformat(str(last.get("date")))
    except ValueError:
        return True
    return (today - made).days >= COOLDOWN_DAYS


def message(kind: str, why: str) -> str:
    q = {"home": "Switch Car use to Home more? Nights then charge only what the sun won't.",
         "normal": "Switch Car use back to Normal?",
         "away": "Set Car use to Away? No grid charging, balance or reminders until it's back."}[kind]
    return f"{why} {q}"
