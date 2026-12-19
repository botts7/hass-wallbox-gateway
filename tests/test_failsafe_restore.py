"""Failsafe restore (opt-in): remember the charger current while the
failsafe is not tripped, put it back after a trip. Fake coordinator/client,
no running Home Assistant. Run:  py tests/test_failsafe_restore.py
"""

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "custom_components"))

try:
    import wallbox_gateway.failsafe_restore as fr
    import wallbox_gateway.failsafe_heartbeat as hb
    from wallbox_gateway.const import CONF_FAILSAFE_RESTORE
    _HA_OK = True
except Exception as e:  # pragma: no cover - environment without HA
    print(f"--- test_failsafe_restore: SKIPPED (HA not importable: {e})")
    _HA_OK = False

CASES = []
def case(fn):
    CASES.append(fn); return fn


def _data(active=False, cur=32, amps=8, timeout_s=180):
    return {
        "raw_status": {"failsafe": {"enabled": True, "active": active,
                                    "amps": amps, "timeout_s": timeout_s}},
        "charger_status": {"cur": cur},
    }


class FakeStore:
    def __init__(self, stored=None):
        self.stored = stored
        self.saved = None
    async def async_load(self):
        return self.stored
    def async_delay_save(self, fn, delay):
        self.saved = fn()


class FakeClient:
    def __init__(self):
        self.gets, self.posts = [], []
        self.fail_get = False
    async def get(self, path, timeout=6.0):
        self.gets.append(path)
        if self.fail_get:
            raise TimeoutError("timeout on /api/command")
        return {}
    async def post(self, path, timeout=6.0):
        self.posts.append(path)
        return {"enabled": True, "active": False}


class FakeCoord:
    def __init__(self, data):
        self.data = data
        self.client = FakeClient()
        self.refreshes = 0
    async def async_request_refresh(self):
        self.refreshes += 1


class FakeEntry:
    def __init__(self, restore=True):
        self.entry_id = "e1"
        self.options = {CONF_FAILSAFE_RESTORE: restore}


def _mk(restore=True, data=None, stored=None):
    coord = FakeCoord(data or _data())
    r = fr.FailsafeRestore(None, FakeEntry(restore), coord, store=FakeStore(stored))
    asyncio.run(r.async_load())
    return r, coord


def _sets(coord):
    return [g for g in coord.client.gets if "action=current" in g]


# ── pure helpers ────────────────────────────────────────────────────
@case
def test_charger_max_current():
    assert fr.charger_max_current({"charger_status": {"cur": 32}}) == 32
    assert fr.charger_max_current({"charger_status": {"cm": 16}}) == 16
    assert fr.charger_max_current({"charger_status": {"cur": 0}}) is None
    assert fr.charger_max_current({"charger_status": {"cur": True}}) is None
    assert fr.charger_max_current({"charger_status": None}) is None
    assert fr.charger_max_current(None) is None


@case
def test_restore_amps_only_when_trip_lowered_it():
    assert fr.restore_amps(32, 8) == 32
    assert fr.restore_amps(8, 8) is None     # already at the failsafe current
    assert fr.restore_amps(6, 8) is None
    assert fr.restore_amps(None, 8) is None
    assert fr.restore_amps(16, None) == 16


# ── remember / restore ──────────────────────────────────────────────
@case
def test_remembers_current_and_persists():
    r, coord = _mk()
    r.observe(_data(cur=24))
    assert r.saved_amps == 24 and r._store.saved == {"amps": 24}


@case
def test_does_not_remember_while_tripped():
    r, coord = _mk()
    r.observe(_data(cur=32))
    r.observe(_data(active=True, cur=8))
    assert r.saved_amps == 32 and r.pending


@case
def test_ha_restart_trip_restores_saved_current():
    # Saved 32 A before the restart; first poll after it shows the trip.
    r, coord = _mk(data=_data(active=True, cur=8), stored={"amps": 32})
    r.observe(coord.data)
    asyncio.run(r.after_heartbeat(100.0, coord.data))
    assert _sets(coord) == ["/api/command?action=current&value=32&wait=5000"]
    assert not r.pending and coord.refreshes == 1
    # The same (stale) poll data must not trigger a second restore.
    r.observe(coord.data)
    asyncio.run(r.after_heartbeat(120.0, coord.data))
    assert len(_sets(coord)) == 1


@case
def test_restore_off_leaves_current_alone():
    r, coord = _mk(restore=False, data=_data(active=True, cur=8), stored={"amps": 32})
    r.observe(coord.data)
    asyncio.run(r.after_heartbeat(100.0, coord.data))
    assert _sets(coord) == [] and not r.pending


@case
def test_heartbeat_gap_longer_than_timeout_counts_as_trip():
    r, coord = _mk(data=_data(timeout_s=60))
    r.observe(coord.data)                       # remembers 32
    asyncio.run(r.after_heartbeat(0.0, coord.data))
    asyncio.run(r.after_heartbeat(20.0, coord.data))
    assert _sets(coord) == []                   # normal spacing
    asyncio.run(r.after_heartbeat(100.0, coord.data))   # 80 s gap > 60 s
    assert _sets(coord) == ["/api/command?action=current&value=32&wait=5000"]


@case
def test_gap_shorter_than_timeout_is_not_a_trip():
    r, coord = _mk(data=_data(timeout_s=180))
    r.observe(coord.data)
    asyncio.run(r.after_heartbeat(0.0, coord.data))
    asyncio.run(r.after_heartbeat(150.0, coord.data))
    assert _sets(coord) == []


@case
def test_nothing_to_restore_when_saved_at_failsafe_current():
    r, coord = _mk(data=_data(active=True, cur=8), stored={"amps": 8})
    r.observe(coord.data)
    asyncio.run(r.after_heartbeat(0.0, coord.data))
    assert _sets(coord) == [] and not r.pending


@case
def test_failed_restore_retries_then_gives_up():
    r, coord = _mk(data=_data(active=True, cur=8), stored={"amps": 32})
    coord.client.fail_get = True
    r.observe(coord.data)
    for t in (0.0, 20.0):
        asyncio.run(r.after_heartbeat(t, coord.data))
        assert r.pending
    asyncio.run(r.after_heartbeat(40.0, coord.data))
    assert not r.pending and len(_sets(coord)) == fr.MAX_TRIES


@case
def test_new_poll_after_restore_remembers_again():
    r, coord = _mk(data=_data(active=True, cur=8), stored={"amps": 32})
    r.observe(coord.data)
    asyncio.run(r.after_heartbeat(0.0, coord.data))
    r.observe(_data(cur=32))
    r.observe(_data(cur=20))
    assert r.saved_amps == 20


@case
def test_wired_into_heartbeat_tick():
    data = _data(active=True, cur=8)
    coord = FakeCoord(data)
    entry = FakeEntry()
    restore = fr.FailsafeRestore(None, entry, coord, store=FakeStore({"amps": 32}))
    asyncio.run(restore.async_load())
    h = hb.FailsafeHeartbeat(hass=None, entry=entry, coordinator=coord, restore=restore)
    orig = hb.time.monotonic
    hb.time.monotonic = lambda: 1000.0
    try:
        asyncio.run(h.async_tick())
    finally:
        hb.time.monotonic = orig
    assert coord.client.posts == ["/api/heartbeat"]
    assert _sets(coord) == ["/api/command?action=current&value=32&wait=5000"]


def main():
    if not _HA_OK:
        CASES.clear()
        return
    for fn in CASES:
        fn(); print(f"  ok  {fn.__name__}")
    print(f"\n{len(CASES)}/{len(CASES)} passed")


if __name__ == "__main__":
    main()
