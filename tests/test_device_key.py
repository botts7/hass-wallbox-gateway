"""device_key: entities keep the serial key across a gateway boot (29 Nov 2026).

Straight after a gateway boot /api/status has no chg_sn yet. HA starting then
used to key every entity by the config entry id, a duplicate device with a
"_2" entity set. The saved serial on the entry (its unique id) now wins.

Pure module; runs without Home Assistant.
"""

import importlib.util
import os

_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "custom_components", "wallbox_gateway", "device_key.py")
_spec = importlib.util.spec_from_file_location("device_key", _PATH)
dk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dk)

ENTRY = "01KVFXTFRZE57787GYC2450SCK"


def _check_live_serial_wins():
    assert dk.device_key("01124332", "01124332", "192.0.2.10", ENTRY) == "01124332"
    # A different live serial than the saved one (shouldn't happen; reconfigure
    # refuses it) still follows the live charger.
    assert dk.device_key("09999999", "01124332", "192.0.2.10", ENTRY) == "09999999"


def _check_boot_window_uses_saved_serial():
    # The 29 Nov case: no chg_sn yet, the entry saved the serial at setup.
    assert dk.device_key(None, "01124332", "192.0.2.10", ENTRY) == "01124332"
    assert dk.device_key("", "01124332", "192.0.2.10", ENTRY) == "01124332"


def _check_host_unique_id_is_not_a_serial():
    # Set up while the serial wasn't readable: the flow saved the host instead.
    assert dk.device_key(None, "192.0.2.10", "192.0.2.10", ENTRY) == ENTRY
    assert dk.device_key("01124332", "192.0.2.10", "192.0.2.10", ENTRY) == "01124332"


def _check_nothing_known_uses_entry_id():
    assert dk.device_key(None, None, "192.0.2.10", ENTRY) == ENTRY
    assert dk.device_key(None, "", None, ENTRY) == ENTRY


CASES = [
    _check_live_serial_wins,
    _check_boot_window_uses_saved_serial,
    _check_host_unique_id_is_not_a_serial,
    _check_nothing_known_uses_entry_id,
]


def main():
    for case in CASES:
        case()
        print(f"  ok  {case.__name__}")


if __name__ == "__main__":
    main()
