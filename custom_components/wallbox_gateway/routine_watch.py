"""Notice when the car's routine changes and suggest a Car use mode.

The user taps to switch (nothing changes on its own). Works from whatever
presence the assistant already learns, per half hour (home_pattern rows,
``{"YYYY-MM-DD": [48 x 1 home / 0 out / None unknown]}``):

- the car location entity when one is set (any device_tracker / person /
  binary_sensor: any car brand or phone), else
- the charger's own "car connected" history (plugged in = home).

Each car's own pattern decides, so any job or roster fits:
- "the day" is the 12 hours this car is usually out (learned; 07:00 to 19:00
  until there's enough history), so night and evening shifts work too;
- "its usual break" is how many days in a row it normally stays home (the
  weekend, days off between shifts, a rostered off week), so any cadence
  works without knowing weekdays;
- "its usual departure times" are every time of day it regularly left on a
  real trip, so rotating shifts (06:00 one week, 14:00 the next) all match.

Suggestions:
- Normal -> Home more: home CHANGED_DAYS days longer than its usual break
  (whole days: work outside the usual hours is still a day out). After an
  ask it waits REASK_EXTRA_DAYS more before asking again.
- Home more -> Normal, the first that fits:
  - the car went to a routine place (any of the zones the user picked, e.g.
    Work or several job sites) after the switch: the clearest sign;
  - it left at one of its usual departure times (seen on that weekday too)
    and was out most of the next 12 hours; a day trip at another time, or a
    weekend outing at commute time, doesn't match;
  - OUT_STREAK days in a row out most of the day (works for a different
    site every day).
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

from datetime import date, datetime, time, timedelta

SOURCE_LOCATION = "location"
SOURCE_PLUG = "plug"

DAY_FIRST, DAY_LAST = 14, 37      # 07:00 to 19:00: the default "day", and daylight for home_assumed
SPAN_SLOTS = 24                   # a learned "day" is 12 h from its first half hour
SPAN_WEEKS = 6                    # history used to learn the span, breaks and departures
SPAN_MIN_DAYS = 10                # days of history before learning a span
SPAN_KEEP_DEFAULT = 0.9           # keep 07:00 to 19:00 unless another span fits clearly better
OUT_MIN_SLOTS = 12                # 6 h out in that span = an out day
HOME_MAX_OUT_SLOTS = 6            # at most 3 h out = a home day (errands allowed)
MIN_KNOWN_SLOTS = 18              # enough of the span seen to judge the day
BREAK_MIN_DAYS = 14               # judged days before trusting the usual break
BREAK_MIN_OUT_SHARE = 0.25        # a car that's rarely out has no routine to break
CHANGED_DAYS = 3                  # home this many days past its usual break (a 4-day long weekend isn't a change)
REASK_EXTRA_DAYS = 5              # after an ask (or a "Not now"), this many more before asking again
DAY_SLOTS = 48                    # a day is judged over the 24 h from its span start
DAY_HOME_MAX_OUT = 8              # at most 4 h out in those 24 h = a home day
DAY_MIN_KNOWN = 36
OUT_STREAK = 2                    # out days in a row before suggesting Normal again
AWAY_HOURS = 36
BACK_SLOTS = 4                    # 2 h home in a row after being away
BACK_OUT_SLOTS = 24               # 12 h out (or unplugged) first: an airport drop-off isn't a trip
DEPART_MIN_SEEN = 3               # left at about this time on 3+ trips = a usual time
ROUTINE_SLACK = 2                 # left within 1 h of a usual time
ROUTINE_OUT_SLOTS = 12            # and out at least 6 h of the next 12
ASSUME_OUT_SLOTS = 6              # Home more: 3 h unplugged / out today = don't assume home
COOLDOWN_DAYS = 3

_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_HALF = timedelta(minutes=30)


def _row(days: dict, d: date):
    row = days.get(d.isoformat()) if isinstance(days, dict) else None
    return row if isinstance(row, list) and len(row) == 48 else None


def _kind(vals) -> str | None:
    known = [v for v in vals if v is not None]
    out = sum(1 for v in known if v == 0)
    if out >= OUT_MIN_SLOTS:
        return "out"
    if len(known) >= MIN_KNOWN_SLOTS and out <= HOME_MAX_OUT_SLOTS:
        return "home"
    return None


def day_kind(row, upto_slot: int | None = None) -> str | None:
    """"out", "home" or None (not enough seen) for one day's 07:00 to 19:00.
    upto_slot limits today to the half hours already over."""
    if row is None:
        return None
    last = DAY_LAST if upto_slot is None else min(DAY_LAST, upto_slot - 1)
    return _kind([row[i] for i in range(DAY_FIRST, last + 1)])


def _at(d: date, slot: int) -> datetime:
    """Local start of half hour ``slot`` of day ``d`` (slot may pass 47)."""
    return datetime.combine(d, time()) + slot * _HALF


def _value(days: dict, t: datetime):
    row = _row(days, t.date())
    return row[t.hour * 2 + t.minute // 30] if row else None


def full_kind(days: dict, d: date, first: int, upto: datetime | None = None) -> str | None:
    """"out", "home" or None for the 24 h from the span start on ``d``.
    The whole day counts, so work outside the usual span (a rotating or a new
    shift) is never read as a day at home. A day still under way (cut at
    ``upto``) reads as home on its span part alone, once enough is seen."""
    start = _at(d, first)
    vals = []
    for i in range(DAY_SLOTS):
        t = start + i * _HALF
        if upto is not None and t + _HALF > upto:
            break
        vals.append(_value(days, t))
    known = [v for v in vals if v is not None]
    out = sum(1 for v in known if v == 0)
    if out >= OUT_MIN_SLOTS:
        return "out"
    if len(vals) < DAY_SLOTS:
        if len(known) >= MIN_KNOWN_SLOTS and out <= HOME_MAX_OUT_SLOTS:
            return "home"
        return None
    if len(known) >= DAY_MIN_KNOWN and out <= DAY_HOME_MAX_OUT:
        return "home"
    return None


def learn_span(days: dict, cutoff: datetime) -> int:
    """The first half hour of the 12 h this car is usually out, from the
    SPAN_WEEKS before ``cutoff``. 07:00 to 19:00 unless another span clearly
    fits better (night and evening shifts), or there's too little history."""
    end = cutoff.date()
    first_day = end - timedelta(weeks=SPAN_WEEKS)
    n = (end - first_day).days
    if sum(1 for i in range(n) if _row(days, first_day + timedelta(days=i))) < SPAN_MIN_DAYS:
        return DAY_FIRST
    flat = []
    for i in range(n + 1):
        d = first_day + timedelta(days=i)
        row = _row(days, d)
        for s in range(48):
            v = row[s] if row else None
            flat.append(1 if v == 0 and _at(d, s) + _HALF <= cutoff else 0)
    pre = [0]
    for v in flat:
        pre.append(pre[-1] + v)
    scores = []
    for first in range(48):
        scores.append(sum(pre[k * 48 + first + SPAN_SLOTS] - pre[k * 48 + first]
                          for k in range(n)))
    best = max(scores)
    if best < 3 * OUT_MIN_SLOTS or scores[DAY_FIRST] >= SPAN_KEEP_DEFAULT * best:
        return DAY_FIRST
    tops = [f for f in range(48) if scores[f] == best]
    return tops[len(tops) // 2]


def _current(now: datetime, first: int) -> date:
    """The span-day under way (or last begun) at ``now``."""
    d = now.date()
    return d if _at(d, first) <= now else d - timedelta(days=1)


def _home_run(days: dict, now: datetime, first: int,
              since: datetime | None = None) -> list[date]:
    """Span-days at home in a row up to now (newest first), only those that
    began after the switch. The day under way counts once it reads as home."""
    run: list[date] = []
    cur = _current(now, first)
    for back in range(0, 7 * SPAN_WEEKS):
        d = cur - timedelta(days=back)
        if since is not None and _at(d, first) < since:
            break
        k = full_kind(days, d, first, now)
        if back == 0 and k is None:
            continue          # the day under way isn't judged yet: skip, don't fail
        if k != "home":
            break
        run.append(d)
    return run


def usual_break(days: dict, first: int, before: date) -> int | None:
    """How many days in a row the car usually stays home (the second longest
    break in the SPAN_WEEKS before ``before``, so one holiday week doesn't
    count), or None without enough history or a routine of going out."""
    kinds = [full_kind(days, before - timedelta(days=i), first)
             for i in range(7 * SPAN_WEEKS, 0, -1)]
    judged = [k for k in kinds if k is not None]
    if len(judged) < BREAK_MIN_DAYS:
        return None
    if sum(1 for k in judged if k == "out") < BREAK_MIN_OUT_SHARE * len(judged):
        return None
    runs, cur = [], 0
    for k in kinds:
        if k == "home":
            cur += 1
        elif k == "out":
            if cur:
                runs.append(cur)
            cur = 0
        # an unseen day neither breaks nor adds to a run
    if cur:
        runs.append(cur)
    runs.sort(reverse=True)
    if not runs:
        return 0
    return runs[1] if len(runs) >= 3 else runs[0]


def _home_more(days: dict, now: datetime, first: int,
               since: datetime | None = None,
               extra: int = 0) -> tuple[list[date], int] | None:
    """(the home days in a row, newest first; the usual break) when the car
    has stayed home CHANGED_DAYS (+ ``extra``) longer than its usual break,
    else None."""
    run = _home_run(days, now, first, since)
    if not run:
        return None
    usual = usual_break(days, first, run[-1])
    if usual is None or len(run) < usual + CHANGED_DAYS + extra:
        return None
    return run, usual


def _departures(days: dict, start: datetime, end: datetime, upto: datetime):
    """Real trips that began in [start, end): a home -> out change followed by
    at least ROUTINE_OUT_SLOTS out in the next 12 h (counted up to ``upto``).
    Yields the local start of the first half hour out."""
    t = start.replace(minute=30 if start.minute >= 30 else 0, second=0, microsecond=0)
    prev = _value(days, t - _HALF)
    while t < end:
        v = _value(days, t)
        if prev == 1 and v == 0:
            out = 0
            for i in range(SPAN_SLOTS):
                u = t + i * _HALF
                if u + _HALF > upto:
                    break
                if _value(days, u) == 0:
                    out += 1
            if out >= ROUTINE_OUT_SLOTS:
                yield t
        prev = v
        t += _HALF


def _slot(t: datetime) -> int:
    return t.hour * 2 + t.minute // 30


def _near(a: int, b: int) -> bool:
    d = abs(a - b) % 48
    return min(d, 48 - d) <= ROUTINE_SLACK


def usual_departures(days: dict, before: datetime) -> list[tuple[int, int]]:
    """(time of day slot, weekday) of every real trip in the SPAN_WEEKS before
    ``before`` (the Car use change), so leave-time trips never become usual."""
    start = before - timedelta(weeks=SPAN_WEEKS)
    return [(_slot(t), t.weekday()) for t in _departures(days, start, before, before)]


def is_usual_time(slot: int, weekday: int, usual: list) -> bool:
    """Left within ROUTINE_SLACK of a time it left at on DEPART_MIN_SEEN or
    more trips (any of several shift start times counts), at least one of
    them on this weekday (a Saturday outing at a weekday commute time isn't
    the routine)."""
    near = [w for s, w in usual if _near(slot, s)]
    return len(near) >= DEPART_MIN_SEEN and weekday in near


def out_today(row, upto_slot: int) -> int:
    """Half hours out (or unplugged) in today's daytime span so far."""
    if row is None:
        return 0
    last = min(DAY_LAST, upto_slot - 1)
    return sum(1 for i in range(DAY_FIRST, last + 1) if row[i] == 0)


def _routine_back(days: dict, now: datetime, since: datetime | None,
                  need: int = 1, before: datetime | None = None) -> date | None:
    """``need`` days in a row (the newest today or yesterday, all after the
    switch) when the car left at one of its usual times for a real trip; the
    newest of them, or None."""
    usual = usual_departures(days, before or now)
    if not usual:
        return None
    start = now - timedelta(days=need + 1)
    if since is not None and since > start:
        start = since
    dates = {t.date() for t in _departures(days, start, now, now)
             if (since is None or t >= since) and is_usual_time(_slot(t), t.weekday(), usual)}
    for newest in (now.date(), now.date() - timedelta(days=1)):
        if all(newest - timedelta(days=i) in dates for i in range(need)):
            return newest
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


def _after(d: date, since: datetime | None) -> bool:
    """Is the whole day after the change? (The change day itself is mixed.)"""
    return since is None or d > since.date()


def _out_streak(days: dict, now: datetime, first: int,
                since: datetime | None = None) -> list[date] | None:
    """OUT_STREAK span-days in a row out most of the span, newest first."""
    found: list[date] = []
    cur = _current(now, first)
    for back in range(0, OUT_STREAK + 1):
        d = cur - timedelta(days=back)
        if since is not None and _at(d, first) < since:
            return None
        kind = full_kind(days, d, first, now)
        if back == 0 and kind != "out":
            continue          # the day under way may still be young: count from the one before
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
    asked = asked or {}
    today = now.date()
    loc = source == SOURCE_LOCATION
    if mode == "normal":
        if loc and _away_long(days, now, _later(changed, asked.get("away"))):
            return "away", f"The car hasn't been home for over {AWAY_HOURS} hours."
        first = learn_span(days, now)
        last_ask = _naive(asked.get("home"))
        reasked = last_ask is not None and (changed is None or last_ask > changed)
        hm = _home_more(days, now, first, _later(changed, last_ask),
                        REASK_EXTRA_DAYS if reasked else 0)
        if hm:
            run, usual = hm
            span = f"{_NAMES[run[-1].weekday()]} to {_NAMES[run[0].weekday()]}"
            brk = (f"longer than its usual {usual}-day break" if usual
                   else "and it's usually out every day")
            return "home", f"The car has stayed home {len(run)} days in a row ({span}), {brk}."
    elif mode == "home":
        # The old routine is the one before the switch to Home more.
        before = changed or now
        since = _later(changed, asked.get("normal"))
        v = _visit_since(visits, today, since)
        if v:
            when = "today" if v[0] == today else f"on {_NAMES[v[0].weekday()]}"
            return "normal", f"The car went to {v[1]} {when}."
        # Unplugged isn't out: from the plug-in history a day at home unplugged
        # looks like a day out, so it takes two routine-looking days in a row
        # (and no plain out streak).
        r = _routine_back(days, now, since, 1 if loc else 2, before)
        if r:
            when = "today" if r == today else f"on {_NAMES[r.weekday()]}"
            return "normal", f"The car left at its usual time {when} and was out most of the day."
        if not loc:
            return None
        st = _out_streak(days, now, learn_span(days, before), since)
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
