"""Constants for the Wallbox BLE Gateway integration."""

from __future__ import annotations

DOMAIN = "wallbox_gateway"

# Config-entry keys
CONF_HOST = "host"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"
CONF_POLL_INTERVAL = "poll_interval"
# Put the charger current back after a gateway failsafe trip (off by default).
CONF_FAILSAFE_RESTORE = "failsafe_restore_current"

DEFAULT_USERNAME = "admin"
DEFAULT_POLL_INTERVAL = 10  # seconds

# ---- Firmware Update entity ----
# The Update entity compares the running gateway firmware (gw_fw) against the
# latest GitHub release and OTA-installs the matching .bin. HA is the middleman:
# it downloads the release and uploads it to the gateway over the LAN.
CONF_UPDATE_CHANNEL = "update_channel"
UPDATE_CHANNEL_STABLE = "stable"
UPDATE_CHANNEL_BETA = "beta"
# Default to beta while the 3.2 line is in pre-release; users can pin to stable.
DEFAULT_UPDATE_CHANNEL = UPDATE_CHANNEL_BETA
# Fallback board when /api/status has no `board` field (firmware older than the
# one that added it). esp32s3 is the only shipping target today.
DEFAULT_BOARD = "esp32s3"
GITHUB_FW_REPO = "botts7/esp32-wallbox"
GITHUB_RELEASES_URL = f"https://api.github.com/repos/{GITHUB_FW_REPO}/releases"

# ---- Guided Charge Assistant (Options flow + native controller) ----
# Config lives under entry.options[CA_KEY] as a flat dict. See
# docs/design/guided-charge-assistant.md. Phase 1 = Reminder mode.
CA_KEY = "charge_assistant"
CA_MODE = "mode"
# Auto-resume Eco-Smart / native schedule after a manual charge. A manual/owner
# start pauses Eco-Smart (r_dat.gen != 0). When the charge later stops and the
# charger is left paused + idle, clear the override (action=resume) so the
# charger's own Solar + schedule loops take back over. Top-level option (applies
# in every mode, incl. off); default ON.
CA_AUTO_RESUME = "auto_resume_eco"
MODE_OFF = "off"
MODE_REMINDER = "reminder"
MODE_TARGET = "target_soc"    # Phase 2: charge to a target % then stop
MODE_SOLAR = "solar"          # Phase 3: charge from excess solar (surplus follow)
MODE_SMART_SOLAR = "smart_solar"  # composable: solar-first, grid only to finish
MODE_SCHEDULED = "scheduled"  # future phases
MODE_PROMPT = "prompt"        # future phases

# ── Composable model (v2) ────────────────────────────────────────────────
# The acting "mode" above is the charging STRATEGY (off / target_soc / solar /
# smart_solar). Plug-in reminders become an independent LAYER stored under a
# nested dict so they can run on top of any strategy. The reminder sub-dict
# reuses the same field keys as the flat reminder config (CA_TRIGGERS, etc.).
# Legacy mode=="reminder" is migrated to mode==off + this layer enabled.
CA_REMINDER = "reminder"            # nested dict: {enabled, triggers, ...}
CA_REMINDER_ENABLED = "enabled"     # bool inside the reminder sub-dict

# Allowed charging window — restrict charging to cheap hours (e.g. 00:00-06:00)
# so the assistant never charges during expensive periods. Times are local
# "HH:MM"; the window may wrap past midnight. Policies relax it (see
# charge_window.py); charging outside the window raises a cost warning.
CA_WINDOW_ENABLED = "window_enabled"      # bool
CA_WINDOW_START = "window_start"          # local "HH:MM"
CA_WINDOW_END = "window_end"              # local "HH:MM"
CA_WINDOW_OVERRUN = "window_overrun"      # keep charging past end until target met
CA_WINDOW_PRESTART = "window_prestart"    # start before window to be ready by departure
CA_WINDOW_COST_WARN = "window_cost_warn"  # notify when a charge runs outside the window
# Aim to FINISH this many minutes before the window ends, not exactly at it, so
# a late start, a slower real charge rate (charging losses) or the BMS taper
# still lands inside the cheap window.
CA_WINDOW_FINISH_BUFFER = "window_finish_buffer_min"
DEFAULT_WINDOW_FINISH_BUFFER_MIN = 30
# Pull the window in by this many minutes at both edges, so a start or stop
# never lands on the tariff boundary (charge_window.with_margin; default 3).
CA_WINDOW_EDGE_MARGIN = "window_edge_margin_min"
# Where the charge sits in the window: "late" (default, finish at the end),
# "middle", or "early" (start as the window opens). charge_window.start_due.
CA_WINDOW_TIMING = "window_timing"

# Coexistence (#152): solar-by-day + native-schedule-by-night. When on (Solar /
# Smart+Solar only, and only meaningful with a charge window set), the schedule
# arbiter disables ONLY native schedules that overlap the integration's daytime
# window — a night off-peak schedule keeps running on the charger itself (even
# if HA is offline). Off => the arbiter disables all schedules (legacy).
CA_KEEP_SCHEDULE = "keep_native_schedule"  # bool

# Snapshot of the charger's native schedules, imported into HA so they're
# preserved/visible even while the integration is the control owner (which
# pauses them on the charger). Written by the import_native_schedules service;
# lives at entry.options[CA_IMPORTED_SCHEDULES] = {"at": iso, "schedules": [...]}.
CA_IMPORTED_SCHEDULES = "imported_schedules"

# Target-SOC (smart charge) mode fields. Reuses CA_SOC_ENTITY (now
# required), CA_CHARGE_SWITCH (auto-resolved), CA_NOTIFY_SERVICE (optional).
CA_TARGET_PCT = "target_soc_pct"          # stop charging at/above this %
CA_TARGET_AUTOSTART = "target_autostart"  # also START when below target + plugged in
# Grace period (minutes) between deciding to auto-start and actually starting:
# the assistant notifies "charging will start in N min — tap to cancel" so the
# user can override. 0 = start immediately (default; opt-in delay).
CA_AUTOSTART_GRACE_MIN = "autostart_grace_min"
DEFAULT_AUTOSTART_GRACE_MIN = 0
# Phase 2b — departure-time targeting ("ready by HH:MM"). When set, charging
# starts just-in-time: now >= departure - (target-soc)% * battery / power.
CA_DEPARTURE = "departure_time"           # local "HH:MM"
CA_BATTERY_KWH = "battery_kwh"            # capacity, for the duration estimate
CA_CHARGE_POWER_KW = "charge_power_kw"    # typical charge power, for the estimate

# Phase 3 — cheapest-window charging (sub-option of target/smart mode). When
# on, charge only during the cheapest forecast hours that still reach target by
# departure; the departure just-in-time logic is the safety floor so the car is
# always ready in time even if cheap hours run short. Needs a price entity that
# publishes a forecast (Nordpool raw_today/tomorrow, Amber forecasts, etc).
CA_CHEAPEST = "cheapest_window"           # bool
CA_PRICE_ENTITY = "price_entity"          # forecast-capable price sensor

# Phase 4 — battery care + cost cap.
# CA_TARGET_PCT is the everyday "battery care" ceiling; the trip target raises
# it only until CA_TRIP_UNTIL (then auto-reverts by time — no one-shot state).
CA_TRIP_TARGET = "trip_target_pct"        # higher target for an upcoming trip
CA_TRIP_UNTIL = "trip_until"              # local "YYYY-MM-DDTHH:MM" — trip target applies until then
# Skip the overnight grid charge on chosen nights when the car is at or above
# this level, leaving the day to solar (night_skip.py). Off when unset or 0.
CA_SKIP_NIGHT_ABOVE = "skip_night_above_pct"
CA_SKIP_NIGHT_DAYS = "skip_night_days"    # ["fri", "sat", ...]; empty = every night
# Smart charge with hand back to solar: stop the charger's own solar filling the
# car past this level (solar_cap.py). Off when unset.
CA_SOLAR_CAP_PCT = "solar_cap_pct"
# Hard cost ceiling: never charge above this price (departure floor overrides).
CA_PRICE_CAP = "price_cap"                # in the price entity's own units

# ---- Hand back to native solar between top-ups (target mode) ----
# By default the SOC target is a HARD cap: at/above it the assistant stops any
# charge and holds. With this on, the target becomes just an overnight GRID
# FLOOR — once the assistant's own top-up reaches it, control hands straight
# back to the charger's native Eco-Smart solar so free surplus keeps filling the
# pack (to 100%) through the day. It never STOPS a charge it didn't start, so
# native solar is left to run. Needs a charger with native Eco-Smart. Pairs
# naturally with the commute floor (grid to the commute minimum overnight, solar
# for everything else) and with auto_resume_eco / resume_eco_mode.
CA_HANDBACK_SOLAR = "handback_solar"      # bool (default False)

# ---- Periodic battery-balance charge (target mode) ----
# LFP (and, less often, NMC) packs benefit from a periodic full charge so the
# BMS can rebalance cells and recalibrate SOC. Rather than top to 100% nightly
# (bad for ageing), charge only to the everyday floor on normal nights and lift
# the target to balance_target_pct once every balance_interval_days. The last
# time the pack actually reached the balance target is persisted out-of-band
# (helpers.storage.Store), NOT in options (options writes reload the entry).
CA_BALANCE_ENABLED = "balance_enabled"            # bool (default False)
CA_BALANCE_TARGET_PCT = "balance_target_pct"      # SOC to hit on a balance night (default 100)
CA_BALANCE_INTERVAL_DAYS = "balance_interval_days"  # days between balances (default 7)
# How a balance runs (balance_schedule.py): "any" (default, charge to the target
# from any level) or "from_low" (wait for a night at/below balance_start_pct);
# finish "cheap" (window + solar, can take a few nights) or "overnight" (start
# before the window if needed); remind after twice the interval with no balance.
CA_BALANCE_MODE = "balance_mode"
CA_BALANCE_START_PCT = "balance_start_pct"
CA_BALANCE_FINISH = "balance_finish"
CA_BALANCE_REMIND = "balance_remind"              # bool (default True)
# Notify when the car draws well below what the charger offers, and when it's
# back to full speed (charge_rate.limited_kw). bool, default True.
CA_RATE_LIMIT_NOTIFY = "rate_limit_notify"
DEFAULT_BALANCE_TARGET_PCT = 100
DEFAULT_BALANCE_INTERVAL_DAYS = 7

# ---- Plan the night around tomorrow's solar (target mode) ----
# On a night when tomorrow looks sunny and the car is usually home and plugged
# in then, charge less overnight and leave the rest to solar, never below the
# morning floor. "preview" works it out and shows it (sensor + evening note)
# without changing anything; "on" lowers the night's target. Sources are all
# optional: any forecast integration (Forecast.Solar, Solcast, Open-Meteo,
# via HA's energy forecast hook) with a correction learned from a production
# sensor, or a sensor that publishes an hourly spare-solar outlook (e.g. Solar
# Comfort's). See solar_planner.py.
CA_SOLAR_PLAN = "solar_plan"                       # off | preview | on (default off)
SOLAR_PLAN_OFF, SOLAR_PLAN_PREVIEW, SOLAR_PLAN_ON = "off", "preview", "on"
CA_SOLAR_SOURCE = "solar_source"                   # auto | forecast | sensor (default auto)
SOLAR_SOURCE_AUTO, SOLAR_SOURCE_FORECAST, SOLAR_SOURCE_SENSOR = "auto", "forecast", "sensor"
CA_SOLAR_FORECAST_ENTRIES = "solar_forecast_entries"   # config entry ids (default: all)
CA_SOLAR_OUTLOOK_ENTITY = "solar_outlook_entity"   # sensor with an hourly list attribute
CA_SOLAR_PRODUCTION_ENTITY = "solar_production_entity"  # energy sensor, kWh (learns the correction)
CA_SOLAR_BASELINE_KW = "solar_baseline_kw"         # house daytime load taken off (forecast path)
CA_SOLAR_FLOOR_PCT = "solar_floor_pct"             # always charged overnight
CA_ROUTINE_ZONES = "routine_zones"                 # zone entity ids the car goes to on a normal routine (Work, ...)
CA_CAR_USE_SUGGEST = "car_use_suggest"             # bool: suggest a Car use when the routine changes (default on)
CA_HOME_RESERVE = "home_reserve_pct"               # car use "home more": reserve (and floor) cap
CA_CRITICAL_PCT = "critical_floor_pct"             # optional: below it, grid-charge to it now
CA_TOPUP_WAIT_CHEAP = "topup_wait_cheap"           # bool: critical/floor top-ups wait for the cheap window
CA_CAR_LOCATION_ENTITY = "car_location_entity"     # optional: device_tracker/person/binary_sensor, car home
CA_DEPARTURE_ENTITY = "departure_entity"           # optional: timestamp sensor / input_datetime / calendar, next departure
CA_DEPARTURE_KEYWORD = "departure_keyword"         # optional: only calendar events containing this count
CA_SOLAR_HOME_THRESHOLD = "solar_home_threshold_pct"  # count an hour from this home chance
CA_SOLAR_EFFICIENCY = "solar_efficiency_pct"       # charging efficiency
CA_SOLAR_MIN_HISTORY_DAYS = "solar_min_history_days"  # pattern history before trusting it
CA_SOLAR_INVERTER_KW = "solar_inverter_kw"       # optional AC rating; caps a solar hour (else learned)
CA_SOLAR_HOME_SCHEDULE = "solar_home_schedule"   # optional text; replaces the learned pattern
CA_SOLAR_NOTIFY = "solar_plan_notify"              # bool: evening note (default True)
DEFAULT_SOLAR_BASELINE_KW = 0.5
DEFAULT_SOLAR_FLOOR_PCT = 50
DEFAULT_SOLAR_HOME_THRESHOLD = 70
DEFAULT_SOLAR_EFFICIENCY = 90
DEFAULT_SOLAR_MIN_HISTORY_DAYS = 14

# Solar-surplus mode fields. Start when surplus >= start for `debounce`
# minutes; stop when surplus <= stop for `debounce` minutes (hysteresis +
# debounce ride out passing clouds). Thresholds are in the surplus sensor's
# own units (kW or W). Reuses CA_NOTIFY_SERVICE (optional).
# Surplus source — how to obtain "power available to divert" for users who
# don't have a ready-made surplus sensor:
#   entity      — a single surplus sensor (default)
#   grid        — derive from a grid-power sensor (export = surplus)
#   solar_load  — derive from solar production minus house load
CA_SURPLUS_SOURCE = "surplus_source"
CA_GRID_ENTITY = "grid_entity"              # grid power (for source=grid)
CA_GRID_EXPORT_NEGATIVE = "grid_export_negative"  # bool: grid reads negative when exporting
CA_SOLAR_ENTITY = "solar_entity"            # solar production (for source=solar_load)
CA_LOAD_ENTITY = "load_entity"              # house load (for source=solar_load)

CA_SURPLUS_ENTITY = "surplus_entity"
CA_SURPLUS_START = "surplus_start"          # start charging at/above this
CA_SURPLUS_STOP = "surplus_stop"            # stop charging at/below this
CA_SURPLUS_DEBOUNCE = "surplus_debounce_min"  # must hold this long before acting
# Free solar should keep filling the battery PAST the (grid) SOC target — the
# target only caps grid top-up. This is the absolute ceiling for solar charging
# (default 100% = grab all available surplus).
CA_SOLAR_MAX_SOC = "solar_max_soc"

# ---- Commute-based adaptive target ----
# Learn average daily consumption (from the firmware charge-log: energy added per
# day ≈ energy used) and charge only as much as tomorrow needs + a reserve, in the
# cheap window. Replaces the fixed target with target = reserve + avg_use*cover +
# margin, clamped to [30%, CA_TARGET_PCT]. So you always have enough without
# topping to 80% every night (saves cost + battery wear).
CA_COMMUTE_ENABLED = "commute_enabled"       # bool — use the adaptive target
CA_COMMUTE_RESERVE = "commute_reserve_pct"   # SOC floor to always keep (default 20)
CA_COMMUTE_MARGIN = "commute_margin_pct"     # buffer over the average (default 10)
CA_COMMUTE_COVER_DAYS = "commute_cover_days"  # days of use to cover per charge (default 1)
CA_COMMUTE_WINDOW_DAYS = "commute_window_days"  # rolling learning window (default 7)
# Where the learner gets "energy used per day" from:
#   "charger"  — energy the wallbox delivered/day (charge-log; default, no car
#                integration needed). Proxy: what you charged ≈ what you drove.
#   "odometer" — distance/day from a car odometer (km) × efficiency (kWh/100km).
#                Distance-true; survives charging elsewhere. Reads recorder history.
#   "soc"      — SOC drop/day from the battery-level sensor × battery_kwh.
#                Most direct; reads recorder history.
CA_COMMUTE_SOURCE = "commute_source"               # "charger" | "odometer" | "soc"
CA_COMMUTE_ODOMETER_ENTITY = "commute_odometer_entity"  # total-km sensor (odometer source)
CA_COMMUTE_EFFICIENCY = "commute_efficiency"       # kWh/100km (odometer source, fixed default 18)
# Where the odometer source's kWh/100km efficiency comes from:
CA_COMMUTE_EFFICIENCY_SOURCE = "commute_efficiency_source"   # "fixed" | "sensor" | "auto"
CA_COMMUTE_EFFICIENCY_ENTITY = "commute_efficiency_entity"   # kWh/100km sensor (sensor source)
EFFICIENCY_FIXED = "fixed"      # use the manually entered kWh/100km
EFFICIENCY_SENSOR = "sensor"    # read a car consumption/efficiency sensor
EFFICIENCY_AUTO = "auto"        # learn it from odometer distance vs SOC-drop x battery
CA_COMMUTE_SOURCE_CHARGER = "charger"
CA_COMMUTE_SOURCE_ODOMETER = "odometer"
CA_COMMUTE_SOURCE_SOC = "soc"

# ---- Multi-vehicle (P1) ----
# One wallbox charges one car at a time, so this is a list of car PROFILES plus
# a pointer to which one is currently on the cable. Each profile is a dict that
# may carry the same per-car keys used at the top level (soc_entity, battery_kwh,
# target_soc_pct, departure, the commute_* keys) PLUS a "name". When CA_CARS is
# absent/empty the assistant runs single-car off the top-level keys (legacy), so
# existing configs are unchanged. CA_ACTIVE_CAR is the name of the car currently
# plugged in (set by the confirm-on-plug identity flow); defaults to the first.
CA_CARS = "cars"                 # list[dict] — car profiles
CA_ACTIVE_CAR = "active_car"     # str — name of the car on the cable now
CA_CAR_NAME = "name"             # per-profile display name

# ---- Dynamic current control (Phase 2) ----
# Shared current bounds the assistant stays within when it sets the charge
# current. The gateway clamps to 6-32 A regardless; these let the user narrow
# it (e.g. don't dip below 8 A on a particular car).
CA_MIN_CURRENT = "min_current_a"            # default MIN_CURRENT_A
CA_MAX_CURRENT = "max_current_a"            # default MAX_CURRENT_A
# Solar-follow: modulate the charge current to track surplus instead of plain
# start/stop. When off, solar mode keeps the original hysteresis behaviour.
CA_SOLAR_DYNAMIC = "solar_dynamic"          # bool
# Capability-aware solar: when the charger has a native Eco-Smart feature
# (BAPI g_ecos/s_ecos), defer to it (Full Green / Eco Smart) instead of driving
# solar from HA. When the charger lacks it, HA emulates it by following surplus
# and modulating the charge current. Default True ("use native when available").
CA_SOLAR_USE_NATIVE = "solar_use_native"    # bool
# After a managed charge finishes and native Eco/schedule control hands back,
# optionally force a specific native Eco-Smart mode instead of leaving whatever
# was already set. "keep" (default) preserves today's behaviour (just un-pause).
CA_RESUME_ECO_MODE = "resume_eco_mode"      # keep|full_green|eco_smart|disabled
# What the charger should return to when the integration/add-on has been the
# control owner but is NOT actively managing charging (an acting mode was turned
# off, or a stray/leftover start left it charging with nothing watching it). Only
# ever acts while the gateway still credits US (integration/addon) as owner — a
# manual or native-schedule charge is never touched. Prevents a charge being
# left running outside any window when nothing is managing it.
CA_RELEASE_DEFAULT = "release_default"       # keep|stop|resume_schedule|resume_eco
RELEASE_KEEP = "keep"                        # leave as-is (today's behaviour)
RELEASE_STOP = "stop"                        # stop charging + hand control back
RELEASE_RESUME_SCHEDULE = "resume_schedule"  # un-pause the charger's own schedule
RELEASE_RESUME_ECO = "resume_eco"            # un-pause + restore chosen Eco-Smart
# Supply geometry, used to convert a surplus *power* figure to a current.
# amps ~= power_w / (voltage * phases). Surplus values in kW are auto-scaled.
CA_SUPPLY_VOLTAGE = "supply_voltage"        # default 230 V
CA_SUPPLY_PHASES = "supply_phases"          # default 1
# House-load balancing: trim charge current so total house draw stays at/below
# this. 0/unset = off.
CA_LOAD_LIMIT_W = "load_limit_w"            # whole-house import cap in W
# Where to read total house/grid power for the load limit. Optional — when set,
# the user's own HA power sensor is used (works without the charger's Power
# Boost accessory); when empty, falls back to the charger's own meter.
CA_LOAD_POWER_ENTITY = "load_power_entity"
# mobile_app notification action ids
CA_START_ACTION = "WB_CA_START"
CA_SNOOZE_ACTION = "WB_CA_SNOOZE"
CA_SKIP_ACTION = "WB_CA_SKIP"
# Identity: confirm-on-plug "which car?" actions are "WB_CA_CAR|<name>".
CA_CAR_ACTION_PREFIX = "WB_CA_CAR|"
CA_USE_ACTION_PREFIX = "WB_CA_USE|"   # + "<entry_id>|<mode or no>"

# Multi-vehicle policy while the plugged-in car is still a GUESS (before the user
# confirms / SOC-rise settles it):
#   "conservative" (default) — charge only to the LOWEST target across cars, so an
#                  unknown car is never over-charged; full target once confirmed.
#   "ask"        — don't auto-start on a guess (hold until confirmed); native
#                  schedule + manual still work.
#   "assume_last" — act on the best guess immediately (the guessed car's target).
CA_UNKNOWN_CAR = "unknown_car"
CA_UNKNOWN_CONSERVATIVE = "conservative"
CA_UNKNOWN_ASK = "ask"
CA_UNKNOWN_ASSUME = "assume_last"

# Field keys (shared across modes)
CA_REMINDER_ENTITY = "reminder_entity"
CA_NOTIFY_SERVICE = "notify_service"
CA_CHARGE_SWITCH = "charge_switch"
CA_SOC_ENTITY = "soc_entity"
CA_SKIP_ABOVE = "skip_above_pct"
CA_SOC_MAX_AGE = "soc_max_age_min"
CA_QUIET_START = "quiet_start"
CA_QUIET_END = "quiet_end"
CA_MESSAGE = "message"
CA_TITLE = "title"
CA_TAP_PATH = "tap_path"

# Reminder triggers (choose-your-own-adventure). CA_TRIGGERS holds the
# list of enabled trigger ids; each enabled trigger reads its own
# settings key below. All triggers share the conditions + notification.
CA_TRIGGERS = "triggers"
TRIG_ARRIVAL = "arrival"   # presence entity -> home
TRIG_NIGHTLY = "nightly"   # daily at a set time
TRIG_LEAD = "lead"         # N hours before the next scheduled charge
TRIG_TARIFF = "tariff"     # electricity price drops below a threshold
TRIG_SOLAR = "solar"       # solar surplus available + car unplugged -> "plug in for free solar"

CA_ARRIVAL_ENTITY = "arrival_entity"      # person / device_tracker
CA_NIGHTLY_TIME = "nightly_time"          # "HH:MM:SS"
CA_LEAD_HOURS = "lead_hours"              # float hours before charge
CA_TARIFF_ENTITY = "tariff_entity"        # price sensor (e.g. Amber)
CA_TARIFF_BELOW = "tariff_below"          # notify when price <= this
# Solar-available reminder: uses the strategy's surplus source (_surplus_value).
# Nudges once when surplus rises to/above this level (kW or the surplus sensor's
# units) while the car is unplugged + you're home, then re-arms when it drops.
CA_SOLAR_REMIND_KW = "solar_remind_kw"

# Conditions
CA_ONLY_IF_SCHEDULED = "only_if_scheduled"      # bool
CA_SCHEDULED_WITHIN_H = "scheduled_within_h"    # hours window for "scheduled"
# "Only when home": optional presence entity (person/device_tracker/group) that
# must be `home` for any reminder to fire. Empty = no home gate.
CA_HOME_ENTITY = "home_entity"

# Notification behaviour
CA_ACTIONABLE = "actionable"        # bool — add Start/Snooze/Skip buttons
CA_ESCALATE_MIN = "escalate_min"    # re-remind after N min if still unplugged (0 = off)

# BAPI status code -> human label. Mirrors STATUS_CODES from the BLE
# protocol; same numbering jagheterfredrik/wallbox-ble documents.
STATUS_CODES = {
    0: "Ready",
    1: "Charging",
    2: "Connected — waiting for car",
    3: "Connected — waiting for schedule",
    4: "Paused",
    5: "Schedule end",
    6: "Locked",
    7: "Error",
    8: "Connected — waiting for current allocation",
    9: "Power sharing not configured",
    10: "Queued by Power Boost",
    11: "Discharging",
    12: "Connected — waiting for admin auth (MID)",
    13: "MID safety margin exceeded",
    14: "OCPP unavailable",
    15: "OCPP charge finishing",
    16: "OCPP reserved",
    17: "Updating",
    18: "Queued by Eco-Smart",
    # Cable connected, no current flowing — a transient precursor the charger
    # reports before it settles into charging / waiting. Confirmed by two users
    # (hass-wallbox-gateway #9): 19 always coincided with car-connected + not-
    # charging, resolving into the real state moments later.
    19: "Connected — no current",
}

# Original/Zentri Pulsar (#12) reports a small status enum that does NOT match
# the MAX 0-18 set. st4 is a paused/open session after w_cha 0 (seen on an
# original Pulsar, esp32-wallbox#68), not a charge ramp. Labels are
# reused from STATUS_CODES above so the charger_status enum option set is
# unchanged. Selected when /api/status reports zentri:true.
ZENTRI_STATUS_CODES = {
    0: "Ready",
    1: "Charging",
    2: "Connected — waiting for car",
    3: "Connected — waiting for schedule",
    4: "Paused",
}

# Endpoints the coordinator polls on every refresh tick.
ENDPOINT_STATUS = "/api/status"
ENDPOINT_CHARGER = "/api/charger"
ENDPOINT_DIAG = "/api/diag/disconnects"
ENDPOINT_HEALTH = "/api/health"
ENDPOINT_BOOT = "/api/boot/history"
ENDPOINT_CHARGE_LOG = "/api/charge_log"

# Per-endpoint HTTP timeouts. Most endpoints answer from the gateway's cache in
# well under a second. /api/charge_log is different: the gateway assembles it
# over BLE, so it normally costs ~1.3 s and occasionally far more when the BLE
# transaction is slow. A shared 4 s budget made those slow reads fail roughly
# hourly and, before #8, took every entity down with them.
HTTP_TIMEOUT = 4
CHARGE_LOG_TIMEOUT = 12
# Diagnostics pages (disconnects, health, boot): once a minute, 8 s budget.
DIAG_INTERVAL = 60
DIAG_TIMEOUT = 8

# Target wall-clock interval between /api/charge_log reads. A charge log does
# not need the 10 s tick the live sensors use; polling it every ~5 minutes
# removes most of the timeout window without any user-visible staleness. The
# coordinator converts this to a cycle count against the configured poll
# interval, so it holds at any tick rate.
CHARGE_LOG_INTERVAL = 300  # seconds

# Where users should report an unmapped charger status code (#9).
ISSUE_URL = "https://github.com/botts7/hass-wallbox-gateway/issues"

# Eco-Smart mode integer -> HA select option key. Keys must match
# [a-z0-9-_]+ per HA's translation spec (hassfest fail otherwise).
# User-facing labels come from translations/en.json under
# entity.select.eco_smart_mode.state.{key}.
ECO_MODES = {
    0: "disabled",
    1: "full_green",
    2: "eco_smart",
}
ECO_MODE_TO_INT = {v: k for k, v in ECO_MODES.items()}

# Eco-Smart mode ints, named for reuse by the platforms (switch/select) and the
# Charge Assistant. Mirror charger_control.ECO_* (kept in sync — same values).
ECO_DISABLED = 0
ECO_FULL_GREEN = 1
ECO_SMART = 2

# Max current limits supported by the BAPI passthrough (matches the
# dashboard slider). Real-world charger range is 6 – 32 A on a Pulsar.
MIN_CURRENT_A = 6
MAX_CURRENT_A = 32

# Default auto-lock window we write when the switch is toggled on but
# no specific minutes value has been configured. Mirrors the dashboard
# default of 60 s.
DEFAULT_AUTOLOCK_SECONDS = 60
