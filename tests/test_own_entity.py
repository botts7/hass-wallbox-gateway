"""Charge Assistant finds its own live entities, not a stale duplicate.

An install that once started before the gateway knew the serial holds two
entity sets: "<serial>_<key>" (live) and "<entry_id>_<key>" (stale "_2"). The
Charge Assistant must pick the one under the live key, whatever the registry
order. Needs Home Assistant importable; self-skips.
"""

import os
import sys
from types import SimpleNamespace

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

try:
    from custom_components.wallbox_gateway import charge_assistant as ca

    _HA = True
except Exception:  # noqa: BLE001 - any import failure => skip in bare envs
    _HA = False

ENTRY = "01KVFXTFRZE57787GYC2450SCK"


def _fake(entries, chg_sn, unique_id="01124332"):
    entry = SimpleNamespace(entry_id=ENTRY, unique_id=unique_id,
                            data={"host": "192.0.2.10"})
    coord = SimpleNamespace(entry=entry, data={"raw_status": {"chg_sn": chg_sn}})
    self = SimpleNamespace(hass=None, entry=entry, _coordinator=lambda: coord)
    reg_entries = [SimpleNamespace(domain=d, unique_id=u, entity_id=e) for d, u, e in entries]
    return self, reg_entries


def _run(self, reg_entries, key, domain):
    orig_get, orig_for = ca.er.async_get, ca.er.async_entries_for_config_entry
    ca.er.async_get = lambda hass: None
    ca.er.async_entries_for_config_entry = lambda reg, eid: reg_entries
    try:
        return ca.ChargeAssistant._own_entity(self, key, domain)
    finally:
        ca.er.async_get, ca.er.async_entries_for_config_entry = orig_get, orig_for


STALE_FIRST = [
    ("binary_sensor", f"{ENTRY}_car_connected", "binary_sensor.wb_car_connected_2"),
    ("binary_sensor", "01124332_car_connected", "binary_sensor.wb_car_connected"),
    ("switch", "01124332_charging", "switch.wb_charging"),
]


def _check_live_wins_over_stale_first():
    self, reg = _fake(STALE_FIRST, "01124332")
    assert _run(self, reg, "car_connected", "binary_sensor") == "binary_sensor.wb_car_connected"


def _check_live_wins_during_boot_window():
    # No chg_sn yet: the saved serial on the entry is still the live key.
    self, reg = _fake(STALE_FIRST, None)
    assert _run(self, reg, "car_connected", "binary_sensor") == "binary_sensor.wb_car_connected"


def _check_single_set_unchanged():
    self, reg = _fake(STALE_FIRST[1:], "01124332")
    assert _run(self, reg, "charging", "switch") == "switch.wb_charging"
    assert _run(self, reg, "missing", "switch") is None


def _check_falls_back_to_any_match():
    # Only the entry-id-keyed set exists (never saw a serial): still found.
    self, reg = _fake(STALE_FIRST[:1], None, unique_id="192.0.2.10")
    assert _run(self, reg, "car_connected", "binary_sensor") == "binary_sensor.wb_car_connected_2"


CASES = [
    _check_live_wins_over_stale_first,
    _check_live_wins_during_boot_window,
    _check_single_set_unchanged,
    _check_falls_back_to_any_match,
] if _HA else []


def main():
    if not _HA:
        print("  (HA not importable — skipped)")
        return
    for case in CASES:
        case()
        print(f"  ok  {case.__name__}")


if __name__ == "__main__":
    main()
