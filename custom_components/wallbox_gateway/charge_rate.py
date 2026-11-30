"""Learn the charger's real full-speed power from its own readings.

The charger reports its live power at the wall (before charging losses).
Samples are kept for a rolling two weeks; the learned power is the median of
the full-speed ones (within 15% of the fastest seen), so solar-throttled or
low-current charging doesn't drag it down. Until there are enough full-speed
minutes it returns None and callers use the configured figure.

A car or a fault can draw less than the charger offers (30 Nov 2026: the car
took a flat 12 A / 2.9 kW from a Wallbox offering 32 A). The fastest reading
is then still the old 7 kW for two weeks, and every timed charge starts far
too late. So each sample also records whether the full current was on offer
at the time ("full offer": our own grid charge, or the sun down so Eco-Smart
can't be holding back for solar). When the recent full-offer readings sit
well below the learned power, the recent rate is what the car really takes
and the planner uses that (``effective_kw``). It looks at the most recent
charging run only (older full-speed nights would dilute a new limit), and
takes the upper quartile of its last two hours, so the slow top-end taper of
a charge to 100% doesn't read as a limit. The first full-speed charge after the
limit lifts brings it straight back.

Battery-side power (what the time-to-charge sums need) is the wall power
times the charging efficiency.

Pure, HA-free; charge_assistant.py does the I/O.
"""

from __future__ import annotations

KEEP_SECS = 14 * 86400
MAX_SAMPLES = 3000
MIN_KW = 1.0            # below this it isn't really charging
SAMPLE_EVERY_SECS = 60
FULL_SPEED_SHARE = 0.85
MIN_FULL_SAMPLES = 30   # about half an hour of full-speed charging

LIMIT_WINDOW = 120      # the last two hours of full-offer charging
MIN_LIMIT_SAMPLES = 20  # 20 minutes of it before believing a limit
LIMIT_SHARE = 0.85      # below 85% of the learned power counts as limited
LIMIT_MAX_AGE_SECS = 7 * 86400   # older full-offer evidence is stale
RUN_GAP_SECS = 15 * 60           # a longer gap starts a new charging run


def _valid(s) -> bool:
    return isinstance(s, (list, tuple)) and len(s) >= 2


def _is_full(s) -> bool:
    return _valid(s) and len(s) >= 3 and bool(s[2])


def add_sample(samples: list, now_ts: float, kw: float | None,
               full_offer: bool = False) -> bool:
    """Add one reading ``[ts, kw, full_offer]`` (at most one a minute, only
    while charging) and drop old ones. True when a sample was added."""
    if kw is None or kw < MIN_KW:
        return False
    if samples and now_ts - samples[-1][0] < SAMPLE_EVERY_SECS:
        return False
    samples.append([round(now_ts), round(float(kw), 3), 1 if full_offer else 0])
    cutoff = now_ts - KEEP_SECS
    while samples and samples[0][0] < cutoff:
        samples.pop(0)
    del samples[:-MAX_SAMPLES]
    return True


def backfill_full_offer(samples: list, is_full_offer) -> int:
    """Give older two-field samples their full-offer flag from
    ``is_full_offer(ts)`` (e.g. "was the sun down"). Returns how many."""
    n = 0
    for s in samples:
        if _valid(s) and len(s) == 2:
            s.append(1 if is_full_offer(s[0]) else 0)
            n += 1
    return n


def learned_kw(samples: list) -> float | None:
    """Median wall-side kW of the full-speed samples, or None while learning."""
    vals = [s[1] for s in samples if _valid(s)]
    if not vals:
        return None
    top = max(vals)
    full = sorted(v for v in vals if v >= FULL_SPEED_SHARE * top)
    if len(full) < MIN_FULL_SAMPLES:
        return None
    n = len(full)
    mid = full[n // 2] if n % 2 else (full[n // 2 - 1] + full[n // 2]) / 2
    return round(mid, 2)


def _latest_run(full: list) -> list:
    """The most recent charging run (no gap over RUN_GAP_SECS) that has at
    least MIN_LIMIT_SAMPLES readings, so older full-speed nights don't dilute
    a new limit and a short resume doesn't stand on its own."""
    runs, cur = [], []
    for s in full:
        if cur and s[0] - cur[-1][0] > RUN_GAP_SECS:
            runs.append(cur)
            cur = []
        cur.append(s)
    if cur:
        runs.append(cur)
    for run in reversed(runs):
        if len(run) >= MIN_LIMIT_SAMPLES:
            return run
    return []


def limited_kw(samples: list, now_ts: float) -> float | None:
    """The rate the car really takes when it's drawing well below the learned
    power with the full current on offer, else None."""
    potential = learned_kw(samples)
    if not potential:
        return None
    recent = _latest_run([s for s in samples if _is_full(s)])[-LIMIT_WINDOW:]
    if len(recent) < MIN_LIMIT_SAMPLES or now_ts - recent[-1][0] > LIMIT_MAX_AGE_SECS:
        return None
    vals = sorted(s[1] for s in recent)
    upper = vals[int(0.75 * (len(vals) - 1))]
    return round(upper, 2) if upper < LIMIT_SHARE * potential else None


def effective_kw(samples: list, now_ts: float) -> float | None:
    """The wall power to plan with: the limited rate when the car is drawing
    less than the charger offers, else the learned full-speed power."""
    return limited_kw(samples, now_ts) or learned_kw(samples)


def battery_kw(wall_kw: float, efficiency: float) -> float:
    """Power that reaches the battery: wall power times efficiency (0.5..1,
    anything else falls back to 0.9)."""
    eff = efficiency if 0.5 <= efficiency <= 1.0 else 0.9
    return wall_kw * eff
