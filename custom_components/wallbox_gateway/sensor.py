"""Sensor platform for the Wallbox Gateway integration.

Six entities for the MVP (v0.1.0):
  - charger_status      (enum, mapped from /api/charger -> realtime.charger_status)
  - charging_power_kw   (kW, from /api/charger -> status.cp)
  - session_energy_kwh  (kWh, from /api/charger -> status.en / 100)
  - house_power_w       (W, sum of p1+p2+p3 from BAPI r_dca cached in /api/status if available)
  - mains_voltage_v     (V, from BAPI r_dca)
  - ble_rssi            (dBm signal-strength, from /api/status -> rssi)
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfInformation,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

import logging
import time

from . import cost_engine
from .const import (
    DOMAIN,
    ISSUE_URL,
    STATUS_CODES,
    ZENTRI_STATUS_CODES,
)
from .coordinator import GatewayCoordinator
from .entity import GatewayEntity
from .resilience import resolve_status_label

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class GatewaySensorEntityDescription(SensorEntityDescription):
    """Describes a sensor + a callable that pulls its value from the coordinator data."""

    value_fn: Callable[[GatewayEntity], Any]
    # #129: sensors sourced from the BAPI power meter (r_dca). When the
    # charger has no Power Boost / Power Meter accessory, /api/status reports
    # "meter": false and these go unavailable instead of showing 0 — mirrors
    # the dashboard hiding the voltage / house-power cells.
    requires_meter: bool = False
    # Optional extra state attributes (e.g. the next-start sensor's status +
    # human-readable reason alongside its timestamp value).
    attrs_fn: Callable[[GatewayEntity], dict | None] | None = None


# Disambiguated label for Wallbox status 4 when it's idle (gen == 0), not an
# active override. Added to the enum option set below.
STATUS_NOT_CHARGING = "Connected — not charging"


def _status_label(entity: GatewayEntity) -> str | None:
    """Enum label for the live charger status, or None if unmapped.

    Returning None (→ `unknown`) rather than a free-text "Code N" is the whole
    point: an ENUM sensor raises ValueError on any state outside `options`, and
    because that raise happens in async_write_ha_state it fired on every single
    coordinator tick — 3,659 tracebacks in 12 hours for one user, with the
    sensor unusable for the entire charging session (#9).
    """
    label, unknown = resolve_status_label(
        entity._charger_status_code(),
        zentri=entity._is_zentri(),
        gen=entity._status().get("gen"),
        status_codes=STATUS_CODES,
        zentri_codes=ZENTRI_STATUS_CODES,
        not_charging_label=STATUS_NOT_CHARGING,
    )
    if unknown is not None and entity.coordinator.unknown_status_codes.is_new(unknown):
        LOGGER.warning(
            "Wallbox charger reported status code %s, which this integration "
            "does not map yet. Charger status will read 'unknown' while that "
            "code is active; the raw value is on the sensor's status_code "
            "attribute. Please report it at %s so it can be added. "
            "(Logged once per code per restart.)",
            unknown,
            ISSUE_URL,
        )
    return label


def _status_attrs(entity: GatewayEntity) -> dict | None:
    """Expose the raw numeric status code alongside the label.

    Keeps unmapped codes visible to the user (and reportable) even when the
    state itself has degraded to `unknown` (#9).
    """
    code = entity._charger_status_code()
    return None if code is None else {"status_code": code}


def _charging_power(entity: GatewayEntity) -> float | None:
    cp = entity._charger_status().get("cp")
    return float(cp) if isinstance(cp, (int, float)) else None


def _session_energy(entity: GatewayEntity) -> float | None:
    en = entity._charger_status().get("en")
    # Gateway returns kWh*100 as an integer; divide for display.
    return (en / 100.0) if isinstance(en, (int, float)) else None


def _ble_rssi(entity: GatewayEntity) -> int | None:
    rssi = entity._status().get("rssi")
    return int(rssi) if isinstance(rssi, (int, float)) else None


def _mains_voltage(entity: GatewayEntity) -> int | None:
    # L1 voltage from the BAPI r_dca power-meter call — the coordinator
    # polls r_dca alongside the HTTP endpoints and stuffs the parsed
    # values into the meter dict. /api/status doesn't carry these.
    v = entity._meter().get("voltage_v")
    return int(v) if isinstance(v, (int, float)) else None


def _next_charge(entity: GatewayEntity) -> datetime | None:
    # Charge-reminder engine (#127). Prefer the coordinator's charger-local
    # computation — the firmware's next_scheduled_charge is computed in UTC, so a
    # local-midnight schedule (14:00 UTC = 00:00 local next day) lands a day late.
    # Fall back to the firmware epoch until the schedules + timezone are read.
    # A timestamp sensor needs a tz-aware datetime; 0/absent means no upcoming
    # schedule (or NTP not synced).
    epoch = entity.coordinator.data.get("next_scheduled_charge_local")
    if not isinstance(epoch, (int, float)) or epoch <= 0:
        epoch = entity._status().get("next_scheduled_charge")
    if not isinstance(epoch, (int, float)) or epoch <= 0:
        return None
    return datetime.fromtimestamp(epoch, tz=timezone.utc)


def _assistant(entity: GatewayEntity):
    """This entry's Charge Assistant controller (set up after the platforms),
    or None if it isn't ready yet."""
    try:
        return (entity.hass.data.get(DOMAIN, {}).get("_assistants", {})
                .get(entity.coordinator.entry.entry_id))
    except Exception:  # noqa: BLE001
        return None


def _next_charge_start(entity: GatewayEntity) -> datetime | None:
    """When the Charge Assistant will next START charging (a future clock time),
    or None when it's charging / due now / has no time-based plan."""
    a = _assistant(entity)
    if a is None:
        return None
    return a.next_start_estimate().get("time")


def _next_charge_start_attrs(entity: GatewayEntity) -> dict | None:
    """Status + human reason for the next-start sensor, so the UI can show a
    friendly label ('Charging now', 'Ready to start', 'At target', …) even when
    there's no future timestamp."""
    a = _assistant(entity)
    if a is None:
        return None
    est = a.next_start_estimate()
    return {"status": est.get("state"), "reason": est.get("reason")}


def _daily_use_avg(entity: GatewayEntity) -> float | None:
    """Learned average daily energy use (kWh/day) from the charge-log — the basis
    for the commute-based adaptive target."""
    a = _assistant(entity)
    if a is None:
        return None
    v = a._avg_daily_use_kwh()
    return round(v, 2) if v is not None else None


def _commute_target(entity: GatewayEntity) -> float | None:
    """The adaptive charge target (%) the commute feature charges to
    (reserve + learned use + margin, capped). Unavailable when commute mode is
    off for the active car, so it always matches what's actually enforced."""
    a = _assistant(entity)
    if a is None:
        return None
    v = a._commute_target()
    return round(v) if v is not None else None


def _projected_soc(entity: GatewayEntity) -> float | None:
    """Where SOC lands after one day's typical driving with no charging —
    a forward-looking 'will I make it?' insight."""
    a = _assistant(entity)
    if a is None:
        return None
    v = a._projected_soc_after_days(1.0)
    return round(v) if v is not None else None


def _projected_soc_attrs(entity: GatewayEntity) -> dict | None:
    """Context for the projected-SOC sensor: days until the reserve floor, the
    learned daily use %, and whether tomorrow lands below reserve."""
    a = _assistant(entity)
    if a is None:
        return None
    use_pct = a._daily_use_pct()
    days = a._days_until_reserve()
    proj = a._projected_soc_after_days(1.0)
    # The active car's reserve, lowered by car use "home more" (the same
    # figure days_until_reserve uses).
    reserve = a._reserve_pct(a._active_car())
    out: dict = {}
    if use_pct is not None:
        out["daily_use_pct"] = round(use_pct, 1)
    if days is not None:
        out["days_until_reserve"] = round(days, 1)
    if proj is not None:
        out["below_reserve_tomorrow"] = proj < reserve
    return out or None


def _active_vehicle(entity: GatewayEntity) -> str | None:
    """Which mapped car is on the cable right now (multi-vehicle). None for
    single-car setups, where identity isn't meaningful."""
    a = _assistant(entity)
    if a is None:
        return None
    return a.active_vehicle_name()


def _recommended_plug_in(entity: GatewayEntity) -> str | None:
    """Which mapped car to plug in next (most urgent that needs charge and isn't
    already on the cable). None when nothing needs it / single-car."""
    a = _assistant(entity)
    if a is None:
        return None
    return a.recommended_plug_in()


def _recommended_plug_in_attrs(entity: GatewayEntity) -> dict | None:
    a = _assistant(entity)
    if a is None or len(a._cars()) < 2:
        return None
    return a.recommended_plug_in_detail()


def _effective_target(entity: GatewayEntity) -> float | None:
    """The SOC target the Charge Assistant is actually charging toward right now
    — the fixed/commute/trip/unknown-hold hierarchy resolved to one number.
    Unavailable when the active strategy doesn't charge to a target (off /
    pure-solar / reminder-only), so it always matches what's enforced."""
    a = _assistant(entity)
    if a is None:
        return None
    st = a.target_status()
    return st.get("target_pct") if st else None


def _effective_target_attrs(entity: GatewayEntity) -> dict | None:
    """What set the effective target (source), the active car it applies to, and
    the departure deadline that can raise it to a trip target."""
    a = _assistant(entity)
    if a is None:
        return None
    st = a.target_status()
    if not st:
        return None
    out: dict = {"source": st.get("source")}
    if st.get("active_car"):
        out["active_car"] = st["active_car"]
    if st.get("departure"):
        out["departure"] = st["departure"]
    return out


def _solar_plan(entity: GatewayEntity) -> float | None:
    """Tonight's planned grid charge (kWh) from the solar planner. Unavailable
    while the planner is off or can't work out a plan."""
    a = _assistant(entity)
    r = a.planner_result() if a is not None else None
    return r.get("tonight_kwh") if r else None


def _solar_plan_attrs(entity: GatewayEntity) -> dict | None:
    """Why: tomorrow's usable solar, the hours counted, the source, the
    correction and how much home-pattern history there is."""
    a = _assistant(entity)
    r = a.planner_result() if a is not None else None
    if not r:
        return None
    return {k: v for k, v in r.items() if k != "tonight_kwh"}


def _control_owner(entity: GatewayEntity) -> str | None:
    # Charge-control arbitration: who may autonomously drive charging.
    o = entity._status().get("control_owner")
    return str(o) if o else None


def _house_power(entity: GatewayEntity) -> int | None:
    # p1+p2+p3 summed in the coordinator's _parse_dca. Positive = the
    # house is importing from grid; negative = exporting (typically
    # solar overproduction).
    p = entity._meter().get("house_power_w")
    return int(p) if isinstance(p, (int, float)) else None


def _cost_summary(entity: GatewayEntity) -> dict[str, Any] | None:
    """Week/month charging cost from the firmware charge-log + the tariff the
    add-on mirrors into entry.options['tariff']. None until a tariff is set."""
    coord = entity.coordinator
    tariff = (coord.entry.options or {}).get("tariff")
    if not tariff:
        return None
    intervals = (coord.data or {}).get("charge_log") or []
    tz = entity.hass.config.time_zone or "UTC"
    return cost_engine.summarize_cost(tariff, intervals, tz, time.time())


def _week_cost(entity: GatewayEntity) -> float | None:
    s = _cost_summary(entity)
    return round(s["week_cost"], 2) if s else None


def _month_cost(entity: GatewayEntity) -> float | None:
    s = _cost_summary(entity)
    return round(s["month_cost"], 2) if s else None


def _savings_summary(entity: GatewayEntity) -> dict[str, Any] | None:
    """Week/month savings (time-shift + solar self-consumption) from the
    charge-log + tariff, using the baseline the add-on mirrors into
    entry.options['baseline']. Defaults to the flat-average baseline, which
    gives meaningful per-burst time-shift savings. Solar savings are net of the
    feed-in/export rate in the tariff (0 by default). None until a tariff set."""
    coord = entity.coordinator
    tariff = (coord.entry.options or {}).get("tariff")
    if not tariff:
        return None
    baseline = (coord.entry.options or {}).get("baseline") or {"mode": "flat_avg"}
    intervals = (coord.data or {}).get("charge_log") or []
    tz = entity.hass.config.time_zone or "UTC"
    return cost_engine.summarize_savings(tariff, intervals, tz, time.time(), baseline)


def _week_savings(entity: GatewayEntity) -> float | None:
    s = _savings_summary(entity)
    return round(s["week_saved"], 2) if s else None


def _month_savings(entity: GatewayEntity) -> float | None:
    s = _savings_summary(entity)
    return round(s["month_saved"], 2) if s else None


def _month_solar_saved(entity: GatewayEntity) -> float | None:
    s = _savings_summary(entity)
    return round(s["month_solar"], 2) if s else None


def _month_shift_saved(entity: GatewayEntity) -> float | None:
    s = _savings_summary(entity)
    return round(s["month_shift"], 2) if s else None


SENSORS: tuple[GatewaySensorEntityDescription, ...] = (
    GatewaySensorEntityDescription(
        key="charger_status",
        translation_key="charger_status",
        name="Charger status",
        device_class=SensorDeviceClass.ENUM,
        options=sorted(set(STATUS_CODES.values()) | {STATUS_NOT_CHARGING}),
        value_fn=_status_label,
        attrs_fn=_status_attrs,
    ),
    GatewaySensorEntityDescription(
        key="charging_power",
        translation_key="charging_power",
        name="Charging power",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        suggested_display_precision=2,
        value_fn=_charging_power,
    ),
    GatewaySensorEntityDescription(
        key="session_energy",
        translation_key="session_energy",
        name="Session energy",
        device_class=SensorDeviceClass.ENERGY,
        # TOTAL_INCREASING: energy device_class can't be MEASUREMENT (HA
        # rejects it). The per-session value resets each session, which
        # total_increasing models correctly (HA detects the reset).
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value_fn=_session_energy,
    ),
    GatewaySensorEntityDescription(
        key="house_power",
        translation_key="house_power",
        name="House power",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=_house_power,
        requires_meter=True,
    ),
    GatewaySensorEntityDescription(
        key="mains_voltage",
        translation_key="mains_voltage",
        name="Mains voltage",
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        value_fn=_mains_voltage,
        requires_meter=True,
    ),
    GatewaySensorEntityDescription(
        key="ble_rssi",
        translation_key="ble_rssi",
        name="BLE RSSI",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        entity_registry_enabled_default=False,  # diagnostic — off by default
        value_fn=_ble_rssi,
    ),
    # ------------------------------------------------------------------
    # v0.3.0 parity additions (task #110). Most are diagnostic and
    # disabled by default; users enable per device if they want them.
    # ------------------------------------------------------------------
    # NOTE: the old grid_energy / green_energy sensors were removed — they
    # read charger-status gen/grid, but `gen` is the schedule-paused flag
    # (not energy) so they always read ~0, and they duplicated the names of
    # the r_lse-backed grid_energy_session / green_energy_session sensors
    # below. Use those for per-session solar/grid split.
    GatewaySensorEntityDescription(
        key="discharge_energy",
        translation_key="discharge_energy",
        name="Discharge energy (V2H)",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        entity_registry_enabled_default=False,
        value_fn=lambda e: _opt_float(e._charger_status().get("den"), divisor=100),
    ),
    GatewaySensorEntityDescription(
        key="lifetime_energy",
        translation_key="lifetime_energy",
        name="Lifetime energy",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value_fn=lambda e: e._meter().get("lifetime_kwh"),
        requires_meter=True,
    ),
    GatewaySensorEntityDescription(
        key="house_current",
        translation_key="house_current",
        name="House current",
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        suggested_display_precision=1,
        value_fn=lambda e: e._meter().get("house_current_a"),
        requires_meter=True,
    ),
    # Per-phase grid power (EM340 / 3-phase Power Boost). Diagnostic category
    # but enabled by default to match the MQTT discovery entities (so they
    # appear in HACS too, not just MQTT). On single-phase, L2/L3 read 0.
    GatewaySensorEntityDescription(
        key="grid_power_l1",
        translation_key="grid_power_l1",
        name="Grid power L1",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: e._meter().get("power_l1_w"),
        requires_meter=True,
    ),
    GatewaySensorEntityDescription(
        key="grid_power_l2",
        translation_key="grid_power_l2",
        name="Grid power L2",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: e._meter().get("power_l2_w"),
        requires_meter=True,
    ),
    GatewaySensorEntityDescription(
        key="grid_power_l3",
        translation_key="grid_power_l3",
        name="Grid power L3",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: e._meter().get("power_l3_w"),
        requires_meter=True,
    ),
    # Per-phase mains voltage + house current (EM340 / 3-phase Power Boost).
    # Diagnostic category, enabled by default to match the MQTT discovery
    # entities. L1 is the existing mains_voltage / house_current above; these
    # add L2/L3. On single-phase, L2/L3 read 0.
    GatewaySensorEntityDescription(
        key="mains_voltage_l2",
        translation_key="mains_voltage_l2",
        name="Mains voltage L2",
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: e._meter().get("voltage_l2_v"),
        requires_meter=True,
    ),
    GatewaySensorEntityDescription(
        key="mains_voltage_l3",
        translation_key="mains_voltage_l3",
        name="Mains voltage L3",
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: e._meter().get("voltage_l3_v"),
        requires_meter=True,
    ),
    GatewaySensorEntityDescription(
        key="house_current_l2",
        translation_key="house_current_l2",
        name="House current L2",
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: e._meter().get("house_current_l2_a"),
        requires_meter=True,
    ),
    GatewaySensorEntityDescription(
        key="house_current_l3",
        translation_key="house_current_l3",
        name="House current L3",
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: e._meter().get("house_current_l3_a"),
        requires_meter=True,
    ),
    # Live charger status (numeric counterparts of the existing enum)
    GatewaySensorEntityDescription(
        key="max_available_current",
        translation_key="max_available_current",
        name="Max available current",
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        entity_registry_enabled_default=False,
        value_fn=lambda e: _opt_int(e._realtime().get("max_available_current")),
    ),
    GatewaySensorEntityDescription(
        key="max_charging_current",
        translation_key="max_charging_current",
        name="Max charging current",
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        # Enabled by default for parity with the dashboard + MQTT discovery,
        # which both surface the active max charge current. (andypnz, forum #75)
        # r_sta.max_charging_current is absent on some chargers (e.g. Pulsar
        # Plus firmware); fall back to r_dat.cur — the same value the dashboard
        # shows — so the sensor populates everywhere. (andypnz, forum #75)
        value_fn=lambda e: _opt_int(
            e._realtime().get("max_charging_current")
            if e._realtime().get("max_charging_current") is not None
            else e._charger_status().get("cur")
        ),
    ),
    # Charge-interval capture (#141): the gateway records each real charge
    # burst (cp>0). last_burst_wh = the most recent completed burst's energy;
    # charge_log_count = how many bursts are stored. Both from /api/status.
    GatewaySensorEntityDescription(
        key="last_burst_energy",
        translation_key="last_burst_energy",
        name="Last charge burst",
        device_class=SensorDeviceClass.ENERGY,
        # No state_class: this is a snapshot of the last completed burst, not a
        # cumulative total — TOTAL_INCREASING would misread a smaller next burst
        # as a rollover, and MEASUREMENT is invalid for the energy device_class.
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=3,
        entity_registry_enabled_default=False,
        value_fn=lambda e: _opt_float(e._status().get("last_burst_wh"), divisor=1000),
    ),
    GatewaySensorEntityDescription(
        key="charge_log_count",
        translation_key="charge_log_count",
        name="Recorded charge bursts",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: _opt_int(e._status().get("charge_log_count")),
    ),
    GatewaySensorEntityDescription(
        key="ocpp_status",
        translation_key="ocpp_status",
        name="OCPP status",
        entity_registry_enabled_default=False,
        value_fn=lambda e: _ocpp_label(e._realtime().get("ocpp_status")),
    ),
    # Notifications
    GatewaySensorEntityDescription(
        key="notification_count",
        translation_key="notification_count",
        name="Active notifications",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda e: e._notifications().get("count"),
    ),
    GatewaySensorEntityDescription(
        key="notification_latest",
        translation_key="notification_latest",
        name="Latest notification",
        entity_registry_enabled_default=False,
        value_fn=lambda e: e._notifications().get("latest") or "None",
    ),
    # Charger identity (diagnostic)
    GatewaySensorEntityDescription(
        key="chg_app_fw",
        translation_key="chg_app_fw",
        name="Charger firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: e._status().get("chg_app_fw") or None,
    ),
    GatewaySensorEntityDescription(
        key="chg_project",
        translation_key="chg_project",
        name="Charger project",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: e._status().get("chg_project") or None,
    ),
    GatewaySensorEntityDescription(
        key="chg_sessions",
        translation_key="chg_sessions",
        name="Total charging sessions",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: _opt_int(e._status().get("chg_sessions")),
    ),
    GatewaySensorEntityDescription(
        key="chg_power_boost",
        translation_key="chg_power_boost",
        name="Power Boost limit",
        device_class=SensorDeviceClass.CURRENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: _opt_int(e._status().get("chg_power_boost")),
    ),
    GatewaySensorEntityDescription(
        key="chg_lock_state",
        translation_key="chg_lock_state",
        name="Lock state",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: "Locked" if e._status().get("chg_lock_state") == 1 else "Unlocked",
    ),
    GatewaySensorEntityDescription(
        key="chg_net_ssid",
        translation_key="chg_net_ssid",
        name="Charger WiFi SSID",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: e._status().get("chg_net_ssid") or None,
    ),
    GatewaySensorEntityDescription(
        key="chg_net_ip",
        translation_key="chg_net_ip",
        name="Charger IP",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: e._status().get("chg_net_ip") or None,
    ),
    GatewaySensorEntityDescription(
        key="chg_net_signal",
        translation_key="chg_net_signal",
        name="Charger WiFi signal",
        native_unit_of_measurement=PERCENTAGE,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: _opt_int(e._status().get("chg_net_signal")),
    ),
    GatewaySensorEntityDescription(
        key="chg_grounding",
        translation_key="chg_grounding",
        name="Charger grounding",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: e._status().get("chg_grounding") or None,
    ),
    # Gateway identity (diagnostic)
    GatewaySensorEntityDescription(
        key="gateway_ip",
        translation_key="gateway_ip",
        name="Gateway IP",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: e._status().get("ip") or None,
    ),
    GatewaySensorEntityDescription(
        key="gateway_fw",
        translation_key="gateway_fw",
        name="Gateway firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: e._boot().get("current_fw") or None,
    ),
    GatewaySensorEntityDescription(
        key="dev_name",
        translation_key="dev_name",
        name="Charger name",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: e._status().get("dev_name") or None,
    ),
    GatewaySensorEntityDescription(
        key="dev_mfg",
        translation_key="dev_mfg",
        name="Charger manufacturer",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: e._status().get("dev_mfg") or None,
    ),
    GatewaySensorEntityDescription(
        key="dev_model",
        translation_key="dev_model",
        name="BLE radio model",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: e._status().get("dev_model") or None,
    ),
    GatewaySensorEntityDescription(
        key="dev_fw",
        translation_key="dev_fw",
        name="BLE module FW",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: e._status().get("dev_fw") or None,
    ),
    GatewaySensorEntityDescription(
        key="timezone",
        translation_key="timezone",
        name="Timezone",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: e._timezone(),
    ),
    # Gateway runtime diagnostics (from /api/health)
    GatewaySensorEntityDescription(
        key="boot_reason",
        translation_key="boot_reason",
        name="Last boot reason",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: e._boot().get("current") or None,
    ),
    GatewaySensorEntityDescription(
        key="max_reentry",
        translation_key="max_reentry",
        name="Reentry tripwire",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: _opt_int(e._health().get("max_reentry")),
    ),
    GatewaySensorEntityDescription(
        key="tokens",
        translation_key="tokens",
        name="Rate-limit tokens",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: _opt_int(e._health().get("tokens")),
    ),
    GatewaySensorEntityDescription(
        key="loop_max_ms",
        translation_key="loop_max_ms",
        name="Loop max ms",
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTime.MILLISECONDS,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: _opt_int(e._health().get("loop_max_ms")),
    ),
    GatewaySensorEntityDescription(
        key="heap_min_ever",
        translation_key="heap_min_ever",
        name="Heap min watermark",
        device_class=SensorDeviceClass.DATA_SIZE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: _opt_int(e._health().get("heap_min_ever")),
    ),
    GatewaySensorEntityDescription(
        key="heap_free",
        translation_key="heap_free",
        name="Heap free",
        device_class=SensorDeviceClass.DATA_SIZE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: _opt_int(e._health().get("heap_free")),
    ),
    GatewaySensorEntityDescription(
        key="gw_uptime",
        translation_key="gw_uptime",
        name="Gateway uptime",
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: _opt_int(e._health().get("uptime")),
    ),
    GatewaySensorEntityDescription(
        key="wifi_rssi",
        translation_key="wifi_rssi",
        name="WiFi signal",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: _opt_int(e._status().get("wifi_rssi")),
    ),
    # ESP32-S3 internal die temperature (°C) — diagnostic. Reads warmer than the
    # enclosure air; useful for spotting thermal stress (e.g. a hot garage box)
    # and correlating crashes with heat. Mirrors the MQTT "Gateway Temperature"
    # entity (#162). Requires gateway fw with chip_temp in /api/status (v3.2.0+).
    GatewaySensorEntityDescription(
        key="gateway_temperature",
        translation_key="gateway_temperature",
        name="Gateway temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: _opt_float(e._status().get("chip_temp")),
    ),
    # ---- Live-session feed (r_lse), v0.3.1 ----------------------------
    # Per-session solar/grid energy split + live solar surplus. TOTAL_INCREASING
    # (NOT MEASUREMENT): HA rejects MEASUREMENT for the energy device_class, and
    # total_increasing is exactly right for a value that accumulates during a
    # session and resets to 0 on a new session (HA detects the reset) — same as
    # session_energy above and the MQTT discovery side (#14). user_id from r_lse
    # is dropped in the coordinator — never here.
    GatewaySensorEntityDescription(
        key="green_energy_session",
        translation_key="green_energy_session",
        name="Green energy (session)",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value_fn=lambda e: e._lse().get("green_energy_kwh"),
    ),
    GatewaySensorEntityDescription(
        key="grid_energy_session",
        translation_key="grid_energy_session",
        name="Grid energy (session)",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value_fn=lambda e: e._lse().get("grid_energy_kwh"),
    ),
    GatewaySensorEntityDescription(
        key="surplus_power",
        translation_key="surplus_power",
        name="Solar surplus power",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        suggested_display_precision=2,
        value_fn=lambda e: e._lse().get("surplus_power_kw"),
    ),
    # Live solar / grid split of the car's draw (fw discussion #10): solar
    # covers the car up to the surplus, the grid supplies the rest.
    GatewaySensorEntityDescription(
        key="solar_charging_power",
        translation_key="solar_charging_power",
        name="Solar charging power",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        suggested_display_precision=2,
        value_fn=lambda e: e._lse().get("solar_charging_kw"),
    ),
    GatewaySensorEntityDescription(
        key="grid_charging_power",
        translation_key="grid_charging_power",
        name="Grid charging power",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        suggested_display_precision=2,
        value_fn=lambda e: e._lse().get("grid_charging_kw"),
    ),
    GatewaySensorEntityDescription(
        key="active_feature",
        translation_key="active_feature",
        name="Active feature",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: _opt_int(e._lse().get("active_feature")),
    ),
    GatewaySensorEntityDescription(
        key="control_mode",
        translation_key="control_mode",
        name="Control mode",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda e: _opt_int(e._lse().get("control_mode")),
    ),
    # ---- Charge reminder (#127) ----------------------------------------
    # Gateway-computed next enabled schedule start. device_class TIMESTAMP
    # so HA renders it as a tz-aware time and blueprints can do time math.
    GatewaySensorEntityDescription(
        key="next_scheduled_charge",
        translation_key="next_scheduled_charge",
        name="Next scheduled charge",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=_next_charge,
    ),
    # ---- Charge Assistant: next start estimate -------------------------
    # When the assistant will next START charging — so a just-in-time / cheap-
    # window charge that's deliberately waiting doesn't look "broken". TIMESTAMP
    # value when there's a future clock time; the `status` + `reason` attributes
    # carry a friendly label for charging-now / due / at-target / solar / off.
    GatewaySensorEntityDescription(
        key="next_charge_start",
        translation_key="next_charge_start",
        name="Next charge start",
        icon="mdi:clock-start",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=_next_charge_start,
        attrs_fn=_next_charge_start_attrs,
    ),
    # ---- Commute-based adaptive target (learned daily use) -------------
    GatewaySensorEntityDescription(
        key="daily_use_avg",
        translation_key="daily_use_avg",
        name="Daily use (average)",
        icon="mdi:car-electric",
        native_unit_of_measurement="kWh",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=_daily_use_avg,
    ),
    GatewaySensorEntityDescription(
        key="commute_target",
        translation_key="commute_target",
        name="Commute charge target",
        icon="mdi:battery-charging-medium",
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_commute_target,
    ),
    # ---- Effective charge target (resolved acting target) --------------
    # The single number the assistant is charging toward *now*, after folding
    # in the fixed/commute/trip/unknown-hold hierarchy. `source` + `active_car`
    # + `departure` attributes explain which input won. Unavailable unless the
    # active strategy actually charges to a target (target_soc / smart_solar).
    GatewaySensorEntityDescription(
        key="effective_target",
        translation_key="effective_target",
        name="Effective charge target",
        icon="mdi:battery-heart-variant",
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_effective_target,
        attrs_fn=_effective_target_attrs,
    ),
    # ---- Plan around tomorrow's solar -----------------------------------
    # Tonight's planned grid charge; attributes explain it (solar_planner.py).
    GatewaySensorEntityDescription(
        key="solar_plan",
        translation_key="solar_plan",
        name="Tonight's planned charge",
        icon="mdi:solar-power-variant",
        native_unit_of_measurement="kWh",
        value_fn=_solar_plan,
        attrs_fn=_solar_plan_attrs,
    ),
    GatewaySensorEntityDescription(
        key="projected_soc",
        translation_key="projected_soc",
        name="Projected SOC after a day's driving",
        icon="mdi:battery-clock",
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_projected_soc,
        attrs_fn=_projected_soc_attrs,
    ),
    GatewaySensorEntityDescription(
        key="active_vehicle",
        translation_key="active_vehicle",
        name="Active vehicle",
        icon="mdi:car-connected",
        value_fn=_active_vehicle,
    ),
    GatewaySensorEntityDescription(
        key="recommended_plug_in",
        translation_key="recommended_plug_in",
        name="Plug in next",
        icon="mdi:ev-plug-type2",
        value_fn=_recommended_plug_in,
        attrs_fn=_recommended_plug_in_attrs,
    ),
    # ---- Charge-control owner (arbitration) ----------------------------
    # Who is allowed to autonomously drive charging (set on the gateway's
    # /config page). Diagnostic so the user can see why the Charge Assistant
    # is or isn't acting. See esp32-wallbox docs/control-owner.md.
    GatewaySensorEntityDescription(
        key="control_owner",
        translation_key="control_owner",
        name="Charge control owner",
        icon="mdi:account-key",
        device_class=SensorDeviceClass.ENUM,
        options=["wallbox_schedule", "integration", "addon", "none"],
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_control_owner,
    ),
    # ---- Charging cost (computed from the charge-log + the add-on tariff) ----
    # Only populated once a tariff is set (in the add-on); None/unknown until
    # then. MEASUREMENT so HA records long-term statistics it can graph.
    GatewaySensorEntityDescription(
        key="cost_week",
        translation_key="cost_week",
        name="Charging cost (7 days)",
        icon="mdi:cash-clock",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=_week_cost,
    ),
    GatewaySensorEntityDescription(
        key="cost_month",
        translation_key="cost_month",
        name="Charging cost (this month)",
        icon="mdi:cash-multiple",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=_month_cost,
    ),
    # Savings vs the counterfactual baseline (time-shift) + solar self-
    # consumption, net of any feed-in/export rate. Only populated once a tariff
    # is set in the add-on; None/unknown until then. MEASUREMENT for statistics.
    GatewaySensorEntityDescription(
        key="savings_week",
        translation_key="savings_week",
        name="Charging savings (7 days)",
        icon="mdi:piggy-bank",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=_week_savings,
    ),
    GatewaySensorEntityDescription(
        key="savings_month",
        translation_key="savings_month",
        name="Charging savings (this month)",
        icon="mdi:piggy-bank-outline",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=_month_savings,
    ),
    GatewaySensorEntityDescription(
        key="solar_saved_month",
        translation_key="solar_saved_month",
        name="Solar savings (this month)",
        icon="mdi:solar-power",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=_month_solar_saved,
    ),
    GatewaySensorEntityDescription(
        key="shift_saved_month",
        translation_key="shift_saved_month",
        name="Off-peak savings (this month)",
        icon="mdi:clock-time-four-outline",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=_month_shift_saved,
    ),
)


def _opt_int(v: Any) -> int | None:
    return int(v) if isinstance(v, (int, float)) else None


def _opt_float(v: Any, divisor: float = 1.0) -> float | None:
    if isinstance(v, (int, float)):
        return float(v) / divisor if divisor != 1.0 else float(v)
    return None


OCPP_STATUS_LABELS = {
    0: "Not available",
    1: "Not configured",
    2: "Connected",
    3: "Charging",
}


def _ocpp_label(code: Any) -> str | None:
    if not isinstance(code, (int, float)):
        return None
    return OCPP_STATUS_LABELS.get(int(code), f"Code {int(code)}")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: GatewayCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        GatewaySensor(coordinator, description) for description in SENSORS
    )


class GatewaySensor(GatewayEntity, SensorEntity):
    """Coordinator-backed sensor with a description-driven value_fn."""

    entity_description: GatewaySensorEntityDescription

    def __init__(
        self,
        coordinator: GatewayCoordinator,
        description: GatewaySensorEntityDescription,
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        # #129: hide meter-sourced sensors when the charger has no power meter.
        # `meter` is absent on older firmware -> treat as present (don't hide).
        if self.entity_description.requires_meter and self._status().get("meter") is False:
            return False
        return super().available

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self)

    @property
    def extra_state_attributes(self) -> dict | None:
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self)
