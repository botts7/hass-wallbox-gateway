"""Run all pure-logic unit tests for the integration (no Home Assistant needed).

These cover the charger-agnostic cores: the cheapest-window planner, the
charger-control adapter, and (added by later phases) the charge guards. The
HA-coupled controller paths are validated separately (on-hardware + a future
pytest-homeassistant harness). Run:  py tests/run_all.py
"""

import importlib
import os
import sys

# Preload stdlib that the integration package would shadow once its dir is on
# sys.path: it ships select.py / number.py (HA platforms) that otherwise mask
# the stdlib `select` asyncio imports lazily. Importing here keeps them cached.
import asyncio  # noqa: F401,E402
import select   # noqa: F401,E402

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)

MODULES = [
    "test_config_bridge",          # set_config allow-list contract (HA-free)
    "test_price_planner",
    "test_charger_control",
    "test_charge_guards",
    "test_resilience",             # partial updates + unmapped status codes (#8/#9)
    "test_cost_engine",
    "test_charge_window",          # allowed-window + composable normalize
    "test_balance_schedule",       # periodic LFP balance-charge schedule
    "test_next_charge",            # charger-local next-charge (UTC-vs-local day)
    "test_schedule_arbiter",       # coexistence schedule scoping (#152); self-skips w/o HA
    "test_current_limits",         # charger current ceiling (US 40/48 A, #39)
    "test_night_skip",             # skip the overnight grid charge on chosen nights
    "test_solar_cap",              # stop free solar past a cap (hand back to solar)
    "test_power_split",            # live solar / grid charging split (fw discussion #10)
    "test_manual_balance",         # one-off balance request (Balance tonight / now)
    "test_usage_mode",             # car use: normal / home more / away
    "test_routine_watch",          # suggest a car use when the routine changes
    "test_notify_tap",             # where a notification tap goes
    "test_floor_guard",            # keep the car at or above the floor at any time
    "test_start_watch",            # start watcher: never interrupt the handshake (28 Oct)
    "test_solar_plan",             # plan around tomorrow's solar (pure modules)
    "test_charge_rate",            # learned charger power (wall side)
    "test_car_use",                # will the car be needed before the cheap window
    "test_topup_matrix",           # every floor / critical top-up combination
    "test_home_schedule",          # manual home schedule for the solar planner
    "test_own_charge",             # our charge survives an HA restart (29 Oct)
    "test_pulsar_schedule",        # original Pulsar schedules, snoop replay (#68)
    "test_legacy_schedule",        # pre-6.11 Plus w_sch fallback (#13)
    "test_schedule_days",          # set_schedule Sunday-first day encoding (#11); self-skips w/o HA
    "test_update_asset",           # firmware Update asset picker (board=ota fallback); self-skips
    "test_controller_decisions",   # needs HA importable; self-skips if not
    "test_solar_switch",           # Solar-charging switch; needs HA; self-skips
    "test_scenarios_e2e",          # exhaustive per-mode scenario matrix; self-skips
    "test_entity_descriptions",    # device_class/state_class validity; needs HA; self-skips
    "test_car_connected",          # plug state across a gateway boot (fw #93); needs HA; self-skips
    "test_device_key",             # entities keep the serial key across a gateway boot
    "test_own_entity",             # CA picks its live entities over a stale duplicate; self-skips
    "test_release_default",        # release-default enforcer gating; needs HA; self-skips
    "test_failsafe_heartbeat",     # gateway failsafe heartbeat (fw #101); needs HA; self-skips
    "test_failsafe_restore",       # opt-in current restore after a failsafe trip; self-skips
]


def main():
    total = 0
    for name in MODULES:
        try:
            mod = importlib.import_module(name)
        except ModuleNotFoundError:
            print(f"--- {name}: (not present yet, skipped)")
            continue
        print(f"--- {name}")
        before = len(getattr(mod, "CASES", []))
        mod.main()
        total += before
    print(f"\nALL SUITES PASSED ({total} cases)")


if __name__ == "__main__":
    main()
