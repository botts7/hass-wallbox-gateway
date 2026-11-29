"""Car-connected binary sensor: plug state across a gateway boot (fw #93).

Firmware from #93 reports /api/status car_connected = null until its first
status poll after a boot, instead of false. The sensor must then read unknown
(None), never "unplugged", and fall back to the live status code once one
arrives. The status-code set must match the firmware's carConnected().

Needs Home Assistant importable (binary_sensor.py imports HA); self-skips.
"""

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

try:
    from custom_components.wallbox_gateway.binary_sensor import (
        _CAR_CONNECTED_CODES,
        _car_connected,
    )

    _HA = True
except Exception:  # noqa: BLE001 - any import failure => skip in bare envs
    _HA = False


class _Fake:
    def __init__(self, status, code):
        self._s, self._c = status, code

    def _status(self):
        return self._s

    def _charger_status_code(self):
        return self._c


# The firmware's MAX/Plus plugged-in r_dat.st set (WallboxBLE::carConnectedFromCodes)
# plus 19 (r_sta locked-with-car), which the integration reads from r_sta.
_FIRMWARE_SET = {1, 2, 3, 4, 5, 8, 10, 11, 12, 13, 15, 18}


def _check_boot_null_is_unknown():
    assert _car_connected(_Fake({"car_connected": None}, None)) is None
    assert _car_connected(_Fake({}, None)) is None            # old firmware, no code yet


def _check_bool_flag_wins():
    assert _car_connected(_Fake({"car_connected": True}, 0)) is True
    assert _car_connected(_Fake({"car_connected": False}, 1)) is False


def _check_null_falls_back_to_code():
    assert _car_connected(_Fake({"car_connected": None}, 4)) is True     # paused, plugged
    assert _car_connected(_Fake({"car_connected": None}, 0)) is False    # ready, no car
    assert _car_connected(_Fake({"car_connected": None}, 15)) is True    # OCPP Finishing


def _check_codes_match_firmware():
    assert _FIRMWARE_SET <= _CAR_CONNECTED_CODES, sorted(_FIRMWARE_SET - _CAR_CONNECTED_CODES)
    assert _CAR_CONNECTED_CODES - _FIRMWARE_SET == {19}


CASES = [
    _check_boot_null_is_unknown,
    _check_bool_flag_wins,
    _check_null_falls_back_to_code,
    _check_codes_match_firmware,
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
