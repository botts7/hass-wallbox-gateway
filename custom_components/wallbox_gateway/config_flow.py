"""Config flow for the Wallbox BLE Gateway.

User pastes the gateway's local IP, optionally a username + password
(if web auth is enabled). We probe /api/health to confirm and pull
the firmware version + charger serial as the device identifier.
"""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from aiohttp import ClientSession

from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import (
    ClientConfig,
    GatewayAuthError,
    GatewayClient,
    GatewayUnreachable,
)
from .ca_config import remove_car, upsert_car
from .current_limits import current_ceiling
from .const import (
    CA_ACTIONABLE,
    CA_ARRIVAL_ENTITY,
    CA_ESCALATE_MIN,
    CA_KEY,
    CA_LEAD_HOURS,
    CA_MESSAGE,
    CA_MODE,
    CA_NIGHTLY_TIME,
    CA_NOTIFY_SERVICE,
    CA_ONLY_IF_SCHEDULED,
    CA_QUIET_END,
    CA_QUIET_START,
    CA_SCHEDULED_WITHIN_H,
    CA_SKIP_ABOVE,
    CA_SOC_ENTITY,
    CA_SOC_MAX_AGE,
    CA_TAP_PATH,
    CA_BATTERY_KWH,
    CA_BALANCE_ENABLED,
    CA_BALANCE_FINISH,
    CA_BALANCE_INTERVAL_DAYS,
    CA_BALANCE_MODE,
    CA_BALANCE_REMIND,
    CA_BALANCE_START_PCT,
    CA_BALANCE_TARGET_PCT,
    CA_CARS,
    CA_CAR_NAME,
    CA_CHARGE_POWER_KW,
    CA_CHEAPEST,
    CA_HANDBACK_SOLAR,
    DEFAULT_BALANCE_INTERVAL_DAYS,
    DEFAULT_BALANCE_TARGET_PCT,
    CA_COMMUTE_ENABLED,
    CA_COMMUTE_RESERVE,
    CA_COMMUTE_MARGIN,
    CA_COMMUTE_COVER_DAYS,
    CA_COMMUTE_WINDOW_DAYS,
    CA_COMMUTE_SOURCE,
    CA_COMMUTE_ODOMETER_ENTITY,
    CA_COMMUTE_EFFICIENCY,
    CA_COMMUTE_SOURCE_CHARGER,
    CA_COMMUTE_SOURCE_ODOMETER,
    CA_COMMUTE_SOURCE_SOC,
    CA_UNKNOWN_CAR,
    CA_UNKNOWN_CONSERVATIVE,
    CA_UNKNOWN_ASK,
    CA_UNKNOWN_ASSUME,
    CA_DEPARTURE,
    CA_GRID_ENTITY,
    CA_GRID_EXPORT_NEGATIVE,
    CA_LOAD_ENTITY,
    CA_LOAD_LIMIT_W,
    CA_LOAD_POWER_ENTITY,
    CA_MAX_CURRENT,
    CA_MIN_CURRENT,
    CA_PRICE_CAP,
    CA_PRICE_ENTITY,
    CA_SOLAR_DYNAMIC,
    CA_SOLAR_USE_NATIVE,
    CA_RESUME_ECO_MODE,
    CA_SOLAR_ENTITY,
    CA_SURPLUS_SOURCE,
    CA_SUPPLY_PHASES,
    CA_SUPPLY_VOLTAGE,
    CA_SURPLUS_DEBOUNCE,
    CA_SURPLUS_ENTITY,
    CA_SURPLUS_START,
    CA_SURPLUS_STOP,
    CA_SOLAR_MAX_SOC,
    CA_TRIP_TARGET,
    CA_SKIP_NIGHT_ABOVE,
    CA_SKIP_NIGHT_DAYS,
    CA_SOLAR_CAP_PCT,
    CA_TRIP_UNTIL,
    CA_AUTOSTART_GRACE_MIN,
    CA_TARGET_AUTOSTART,
    CA_TARGET_PCT,
    CA_TARIFF_BELOW,
    CA_TARIFF_ENTITY,
    CA_TITLE,
    CA_TRIGGERS,
    CONF_FAILSAFE_RESTORE,
    CONF_POLL_INTERVAL,
    CONF_UPDATE_CHANNEL,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_UPDATE_CHANNEL,
    DEFAULT_USERNAME,
    DOMAIN,
    MODE_OFF,
    MODE_REMINDER,
    MODE_SMART_SOLAR,
    MODE_SOLAR,
    MODE_TARGET,
    UPDATE_CHANNEL_BETA,
    UPDATE_CHANNEL_STABLE,
    CA_REMINDER,
    CA_REMINDER_ENABLED,
    CA_WINDOW_ENABLED,
    CA_WINDOW_START,
    CA_WINDOW_END,
    CA_KEEP_SCHEDULE,
    CA_WINDOW_OVERRUN,
    CA_WINDOW_PRESTART,
    CA_WINDOW_COST_WARN,
    CA_WINDOW_FINISH_BUFFER,
    CA_WINDOW_EDGE_MARGIN,
    CA_WINDOW_TIMING,
    DEFAULT_WINDOW_FINISH_BUFFER_MIN,
    TRIG_ARRIVAL,
    TRIG_LEAD,
    TRIG_NIGHTLY,
    TRIG_TARIFF,
    TRIG_SOLAR,
    CA_SOLAR_REMIND_KW,
    CA_HOME_ENTITY,
)

_LOGGER = logging.getLogger(__name__)


async def _probe(
    session: ClientSession, host: str, username: str, password: str
) -> dict[str, Any]:
    """Confirm the gateway answers + return a brief metadata bundle."""
    client = GatewayClient(
        session, ClientConfig(host=host, username=username, password=password)
    )
    health = await client.get("/api/health", timeout=5)
    status = await client.get("/api/status", timeout=5)
    return {
        "uptime": health.get("uptime"),
        "chg_sn": status.get("chg_sn"),
        "chg_app_fw": status.get("chg_app_fw"),
    }


SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Optional(CONF_USERNAME, default=DEFAULT_USERNAME): str,
        vol.Optional(CONF_PASSWORD, default=""): str,
        vol.Optional(CONF_POLL_INTERVAL, default=DEFAULT_POLL_INTERVAL): vol.All(
            int, vol.Range(min=5, max=300)
        ),
    }
)


def _conn_schema(defaults: dict[str, Any] | None = None) -> vol.Schema:
    """Connection form, optionally pre-filled for reconfigure.

    Password is deliberately never pre-filled (it would expose the stored
    secret in the form); left blank on reconfigure it keeps the stored one.
    """
    d = defaults or {}
    return vol.Schema(
        {
            vol.Required(CONF_HOST, default=d.get(CONF_HOST, vol.UNDEFINED)): str,
            vol.Optional(
                CONF_USERNAME, default=d.get(CONF_USERNAME, DEFAULT_USERNAME)
            ): str,
            vol.Optional(CONF_PASSWORD, default=""): str,
            vol.Optional(
                CONF_POLL_INTERVAL,
                default=d.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL),
            ): vol.All(int, vol.Range(min=5, max=300)),
        }
    )


class WallboxGatewayConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Single-step config flow: gather connection info + probe."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Guided Charge Assistant setup lives in the options flow."""
        return WallboxGatewayOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            session = async_get_clientsession(self.hass)
            try:
                meta = await _probe(
                    session,
                    user_input[CONF_HOST],
                    user_input.get(CONF_USERNAME, DEFAULT_USERNAME),
                    user_input.get(CONF_PASSWORD, ""),
                )
            except GatewayUnreachable:
                errors["base"] = "cannot_connect"
            except GatewayAuthError:
                errors["base"] = "invalid_auth"
            except Exception:  # noqa: BLE001 — config-flow surface
                _LOGGER.exception("unexpected config-flow probe failure")
                errors["base"] = "unknown"
            else:
                # Use charger SN as the unique-id so re-runs from a
                # different IP don't create duplicates. Falls back to
                # host if SN is unavailable.
                unique = meta.get("chg_sn") or user_input[CONF_HOST]
                await self.async_set_unique_id(unique)
                self._abort_if_unique_id_configured(updates=user_input)
                title = (
                    f"Wallbox {meta['chg_sn']}"
                    if meta.get("chg_sn")
                    else f"Wallbox @ {user_input[CONF_HOST]}"
                )
                return self.async_create_entry(title=title, data=user_input)

        return self.async_show_form(
            step_id="user",
            data_schema=SCHEMA,
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Change host / credentials / poll interval without re-adding.

        Re-probes the gateway and refuses to point an existing entry at a
        different charger (unique-id mismatch).
        """
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            # Blank password keeps the stored one.
            password = user_input.get(CONF_PASSWORD) or entry.data.get(
                CONF_PASSWORD, ""
            )
            username = user_input.get(CONF_USERNAME, DEFAULT_USERNAME)
            session = async_get_clientsession(self.hass)
            try:
                meta = await _probe(
                    session, user_input[CONF_HOST], username, password
                )
            except GatewayUnreachable:
                errors["base"] = "cannot_connect"
            except GatewayAuthError:
                errors["base"] = "invalid_auth"
            except Exception:  # noqa: BLE001 — config-flow surface
                _LOGGER.exception("unexpected reconfigure probe failure")
                errors["base"] = "unknown"
            else:
                if (
                    meta.get("chg_sn")
                    and entry.unique_id
                    and meta["chg_sn"] != entry.unique_id
                ):
                    errors["base"] = "wrong_device"
                else:
                    return self.async_update_reload_and_abort(
                        entry,
                        data={
                            **entry.data,
                            CONF_HOST: user_input[CONF_HOST],
                            CONF_USERNAME: username,
                            CONF_PASSWORD: password,
                            CONF_POLL_INTERVAL: user_input.get(
                                CONF_POLL_INTERVAL,
                                entry.data.get(
                                    CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL
                                ),
                            ),
                        },
                    )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_conn_schema(entry.data),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: dict[str, Any]
    ) -> config_entries.ConfigFlowResult:
        """Triggered when the gateway starts rejecting our credentials."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Collect new credentials and validate them against the gateway."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            username = user_input.get(CONF_USERNAME, DEFAULT_USERNAME)
            password = user_input.get(CONF_PASSWORD, "")
            session = async_get_clientsession(self.hass)
            try:
                await _probe(session, entry.data[CONF_HOST], username, password)
            except GatewayUnreachable:
                errors["base"] = "cannot_connect"
            except GatewayAuthError:
                errors["base"] = "invalid_auth"
            except Exception:  # noqa: BLE001 — config-flow surface
                _LOGGER.exception("unexpected reauth probe failure")
                errors["base"] = "unknown"
            else:
                return self.async_update_reload_and_abort(
                    entry,
                    data={
                        **entry.data,
                        CONF_USERNAME: username,
                        CONF_PASSWORD: password,
                    },
                )

        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_USERNAME,
                    default=entry.data.get(CONF_USERNAME, DEFAULT_USERNAME),
                ): str,
                vol.Optional(CONF_PASSWORD, default=""): str,
            }
        )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=schema,
            errors=errors,
            description_placeholders={"host": entry.data.get(CONF_HOST, "")},
        )


_NIGHTS = (("mon", "Monday"), ("tue", "Tuesday"), ("wed", "Wednesday"),
           ("thu", "Thursday"), ("fri", "Friday"), ("sat", "Saturday"), ("sun", "Sunday"))


def _night_skip_fields(cur: dict) -> dict:
    """Form fields to skip the overnight grid charge on chosen nights when the
    car already has enough (night_skip.py), shared by Smart charge and Smart +
    Solar. Empty level = off; no nights picked = every night."""
    return {
        vol.Optional(
            CA_SKIP_NIGHT_ABOVE,
            description={"suggested_value": cur.get(CA_SKIP_NIGHT_ABOVE)},
        ): selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=1, max=100, unit_of_measurement="%",
                mode=selector.NumberSelectorMode.BOX,
            )
        ),
        vol.Optional(
            CA_SKIP_NIGHT_DAYS,
            description={"suggested_value": cur.get(CA_SKIP_NIGHT_DAYS) or []},
        ): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=[selector.SelectOptionDict(value=d, label=f"{n} night") for d, n in _NIGHTS],
                multiple=True,
                mode=selector.SelectSelectorMode.LIST,
            )
        ),
    }


def _drop_cleared_night_skip(ca: dict, user_input: dict) -> None:
    """The form merges into the saved settings: a cleared skip level or no
    nights picked must remove the saved value, not keep it."""
    _drop_cleared(ca, user_input, (CA_SKIP_NIGHT_ABOVE, CA_SKIP_NIGHT_DAYS))


def _drop_cleared(ca: dict, user_input: dict, keys) -> None:
    """Remove each optional setting the form left empty (it would otherwise
    keep its old saved value)."""
    for key in keys:
        if not user_input.get(key):
            ca.pop(key, None)


class WallboxGatewayOptionsFlow(config_entries.OptionsFlow):
    """Guided Charge Assistant wizard — choose-your-own-adventure.

    Reminder mode is a multi-step, conditional flow: pick triggers, then
    only the steps/fields those triggers need, then shared conditions, then
    the notification. The Integration runs the behaviour itself
    (charge_assistant.ChargeAssistant) — no automation is generated.
    """

    def _cur(self) -> dict:
        """The currently-saved Charge Assistant config (for defaults)."""
        return dict(self.config_entry.options.get(CA_KEY) or {})

    def _ceiling(self) -> int:
        """The charger's reported current ceiling (32 A if not known yet)."""
        coord = self.hass.data.get(DOMAIN, {}).get(self.config_entry.entry_id)
        return current_ceiling(getattr(coord, "data", None))

    # ---- options menu ----
    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Top-level options menu: Charge Assistant, Vehicles, Firmware,
        Failsafe."""
        return self.async_show_menu(
            step_id="init",
            menu_options=["charge_assistant", "vehicles", "firmware", "failsafe"],
        )

    # ---- Gateway heartbeat failsafe ----
    async def async_step_failsafe(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                title="",
                data={
                    **self.config_entry.options,
                    CONF_FAILSAFE_RESTORE: bool(user_input[CONF_FAILSAFE_RESTORE]),
                },
            )
        cur = bool(self.config_entry.options.get(CONF_FAILSAFE_RESTORE, False))
        schema = vol.Schema(
            {vol.Required(CONF_FAILSAFE_RESTORE, default=cur): selector.BooleanSelector()}
        )
        return self.async_show_form(step_id="failsafe", data_schema=schema)

    # ---- Firmware update channel ----
    async def async_step_firmware(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            # Merge into existing options (don't wipe CA config / poll_interval).
            return self.async_create_entry(
                title="",
                data={
                    **self.config_entry.options,
                    CONF_UPDATE_CHANNEL: user_input[CONF_UPDATE_CHANNEL],
                },
            )
        cur = self.config_entry.options.get(
            CONF_UPDATE_CHANNEL, DEFAULT_UPDATE_CHANNEL
        )
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_UPDATE_CHANNEL, default=cur
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            {"value": UPDATE_CHANNEL_STABLE, "label": "Stable only"},
                            {
                                "value": UPDATE_CHANNEL_BETA,
                                "label": "Beta (include pre-releases)",
                            },
                        ],
                        mode=selector.SelectSelectorMode.LIST,
                    )
                )
            }
        )
        return self.async_show_form(step_id="firmware", data_schema=schema)

    # ---- Vehicles (multi-car mapping) ----
    _VEHICLE_ADD = "__add__"

    async def async_step_vehicles(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Pick a mapped vehicle to edit, add one, or remove one.

        The Add-on stays the richer editor; this is the self-serve native path
        for users who don't run it. Edits touch ONLY the ``cars`` list — the
        rest of the Charge Assistant config is preserved (merged, not replaced).
        """
        cars = list(self._cur().get(CA_CARS) or [])

        # No cars yet → skip the picker, straight to the add form.
        if not cars and user_input is None:
            self._car_idx: int | None = None
            return await self.async_step_vehicle_edit()

        if user_input is not None:
            sel = user_input["vehicle"]
            if sel == self._VEHICLE_ADD:
                self._car_idx = None
                return await self.async_step_vehicle_edit()
            idx = int(sel)
            if user_input.get("remove"):
                ca = {**self._cur(), CA_CARS: remove_car(cars, idx)}
                return self.async_create_entry(
                    title="", data={**self.config_entry.options, CA_KEY: ca}
                )
            self._car_idx = idx
            return await self.async_step_vehicle_edit()

        options = [
            {"value": str(i), "label": c.get(CA_CAR_NAME) or f"Vehicle {i + 1}"}
            for i, c in enumerate(cars)
        ]
        options.append({"value": self._VEHICLE_ADD, "label": "➕ Add a vehicle"})
        schema = vol.Schema(
            {
                vol.Required(
                    "vehicle", default=self._VEHICLE_ADD
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=options, mode=selector.SelectSelectorMode.LIST
                    )
                ),
                vol.Optional("remove", default=False): selector.BooleanSelector(),
            }
        )
        return self.async_show_form(step_id="vehicles", data_schema=schema)

    async def async_step_vehicle_edit(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Add or edit one vehicle profile (name, battery, SOC, commute source)."""
        cars = list(self._cur().get(CA_CARS) or [])
        idx = getattr(self, "_car_idx", None)
        car = dict(cars[idx]) if idx is not None and idx < len(cars) else {}

        if user_input is not None:
            new = dict(car)
            new[CA_CAR_NAME] = user_input[CA_CAR_NAME].strip()
            new[CA_BATTERY_KWH] = user_input[CA_BATTERY_KWH]
            new[CA_COMMUTE_ENABLED] = user_input[CA_COMMUTE_ENABLED]
            new[CA_COMMUTE_SOURCE] = user_input[CA_COMMUTE_SOURCE]
            # Optional entity fields: store when picked, clear when blanked.
            for key in (CA_SOC_ENTITY, CA_COMMUTE_ODOMETER_ENTITY):
                if user_input.get(key):
                    new[key] = user_input[key]
                else:
                    new.pop(key, None)
            ca = {**self._cur(), CA_CARS: upsert_car(cars, idx, new)}
            return self.async_create_entry(
                title="", data={**self.config_entry.options, CA_KEY: ca}
            )

        schema = vol.Schema(
            {
                vol.Required(
                    CA_CAR_NAME, default=car.get(CA_CAR_NAME, vol.UNDEFINED)
                ): str,
                vol.Required(
                    CA_BATTERY_KWH, default=car.get(CA_BATTERY_KWH, 60)
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=10, max=250, step=1, unit_of_measurement="kWh",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(
                    CA_SOC_ENTITY, default=car.get(CA_SOC_ENTITY, vol.UNDEFINED)
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(
                        domain="sensor", device_class="battery"
                    )
                ),
                vol.Required(
                    CA_COMMUTE_ENABLED,
                    default=car.get(CA_COMMUTE_ENABLED, False),
                ): selector.BooleanSelector(),
                vol.Required(
                    CA_COMMUTE_SOURCE,
                    default=car.get(CA_COMMUTE_SOURCE, CA_COMMUTE_SOURCE_CHARGER),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            {"value": CA_COMMUTE_SOURCE_CHARGER,
                             "label": "Charger energy log"},
                            {"value": CA_COMMUTE_SOURCE_ODOMETER,
                             "label": "Odometer sensor"},
                            {"value": CA_COMMUTE_SOURCE_SOC,
                             "label": "Battery SOC drop"},
                        ],
                        mode=selector.SelectSelectorMode.LIST,
                    )
                ),
                vol.Optional(
                    CA_COMMUTE_ODOMETER_ENTITY,
                    default=car.get(CA_COMMUTE_ODOMETER_ENTITY, vol.UNDEFINED),
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
            }
        )
        return self.async_show_form(step_id="vehicle_edit", data_schema=schema)

    # ---- Charge Assistant · step 1: mode ----
    async def async_step_charge_assistant(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            mode = user_input[CA_MODE]
            if mode == MODE_REMINDER:
                # Start a fresh accumulator for this run-through.
                self._ca: dict[str, Any] = {CA_MODE: MODE_REMINDER}
                return await self.async_step_triggers()
            # Acting modes: seed the accumulator from the CURRENT config so the
            # mode step preserves everything its form doesn't cover (car profiles,
            # the charging window, and any other keys the Add-on set). The mode's
            # sub-step then overrides only the fields the user submits. Without
            # this, a quick re-run of a mode step would silently drop cars/window.
            if mode == MODE_TARGET:
                self._ca = {**self._cur(), CA_MODE: MODE_TARGET}
                return await self.async_step_target()
            if mode == MODE_SOLAR:
                self._ca = {**self._cur(), CA_MODE: MODE_SOLAR}
                return await self.async_step_solar()
            if mode == MODE_SMART_SOLAR:
                self._ca = {**self._cur(), CA_MODE: MODE_SMART_SOLAR}
                return await self.async_step_smart_solar()
            # "Off" (and not-yet-built modes) — store mode only.
            # Merge into existing options (don't replace the whole dict) so the
            # native flow doesn't wipe poll_interval / tariff / other keys the
            # Add-on set. async_create_entry(data=…) replaces entry.options
            # wholesale, so we spread the current options in first.
            return self.async_create_entry(
                title="", data={**self.config_entry.options, CA_KEY: {CA_MODE: mode}}
            )

        schema = vol.Schema(
            {
                vol.Required(CA_MODE, default=self._cur().get(CA_MODE, MODE_OFF)): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            {"value": MODE_OFF, "label": "Off"},
                            {
                                "value": MODE_REMINDER,
                                "label": "Reminder — nudge me to plug the car in",
                            },
                            {
                                "value": MODE_TARGET,
                                "label": "Smart charge — charge to a target % then stop",
                            },
                            {
                                "value": MODE_SOLAR,
                                "label": "Solar charge — charge from excess solar",
                            },
                            {
                                "value": MODE_SMART_SOLAR,
                                "label": "Smart + Solar — solar first, grid to finish",
                            },
                        ],
                        mode=selector.SelectSelectorMode.LIST,
                    )
                )
            }
        )
        return self.async_show_form(step_id="charge_assistant", data_schema=schema)

    # ---- Solar-surplus ----
    async def async_step_solar(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            user_input = self._apply_acting_extra(user_input)
            self._ca.update(user_input)
            # A cleared Max current leaves the form without the key; drop the
            # saved one too, so empty really means the charger's full ceiling
            # (the below-ceiling Repair tells people to clear it).
            if CA_MAX_CURRENT not in user_input:
                self._ca.pop(CA_MAX_CURRENT, None)
            return self.async_create_entry(
                title="", data={**self.config_entry.options, CA_KEY: self._ca}
            )

        cur = self._cur()
        notify_opts = [
            f"notify.{name}"
            for name in sorted(self.hass.services.async_services().get("notify", {}))
        ]
        schema = vol.Schema(
            {
                # Surplus source — direct sensor, or derive from grid / solar+load.
                vol.Optional(
                    CA_SURPLUS_SOURCE, default=cur.get(CA_SURPLUS_SOURCE, "entity")
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            {"value": "entity", "label": "I have a surplus sensor"},
                            {"value": "grid", "label": "Compute from grid power"},
                            {"value": "solar_load", "label": "Compute from solar − house load"},
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(
                    CA_SURPLUS_ENTITY, default=cur.get(CA_SURPLUS_ENTITY, vol.UNDEFINED)
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="power")
                ),
                vol.Optional(
                    CA_GRID_ENTITY, default=cur.get(CA_GRID_ENTITY, vol.UNDEFINED)
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="power")
                ),
                vol.Optional(
                    CA_GRID_EXPORT_NEGATIVE, default=cur.get(CA_GRID_EXPORT_NEGATIVE, True)
                ): selector.BooleanSelector(),
                vol.Optional(
                    CA_SOLAR_ENTITY, default=cur.get(CA_SOLAR_ENTITY, vol.UNDEFINED)
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="power")
                ),
                vol.Optional(
                    CA_LOAD_ENTITY, default=cur.get(CA_LOAD_ENTITY, vol.UNDEFINED)
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="power")
                ),
                vol.Required(CA_SURPLUS_START, default=cur.get(CA_SURPLUS_START, 1.4)): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0, max=100000, step=0.1, mode=selector.NumberSelectorMode.BOX
                    )
                ),
                vol.Required(CA_SURPLUS_STOP, default=cur.get(CA_SURPLUS_STOP, 0)): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0, max=100000, step=0.1, mode=selector.NumberSelectorMode.BOX
                    )
                ),
                vol.Optional(CA_SURPLUS_DEBOUNCE, default=cur.get(CA_SURPLUS_DEBOUNCE, 3)): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0, max=30, unit_of_measurement="min",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                # Capability-aware solar: defer to the charger's built-in
                # Eco-Smart when it has one; otherwise HA emulates it.
                vol.Optional(
                    CA_SOLAR_USE_NATIVE, default=cur.get(CA_SOLAR_USE_NATIVE, True)
                ): selector.BooleanSelector(),
                # When a managed charge finishes, optionally force a specific
                # native Eco-Smart mode (else "keep" leaves whatever was set).
                vol.Optional(
                    CA_RESUME_ECO_MODE,
                    default=cur.get(CA_RESUME_ECO_MODE, "keep"),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(value="keep", label="Keep current mode (default)"),
                            selector.SelectOptionDict(value="full_green", label="Full Green (solar only)"),
                            selector.SelectOptionDict(value="eco_smart", label="Eco Smart (solar + grid top-up)"),
                            selector.SelectOptionDict(value="disabled", label="Disabled (grid, no solar gating)"),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                # Phase 2 — dynamic current follow + house-load limit (advanced;
                # bounded by the charger's own reported ceiling, e.g. 40 A on a
                # US Pulsar Plus; the original Pulsar ignores live current).
                vol.Optional(
                    CA_SOLAR_DYNAMIC, default=cur.get(CA_SOLAR_DYNAMIC, False)
                ): selector.BooleanSelector(),
                vol.Optional(CA_MIN_CURRENT, default=cur.get(CA_MIN_CURRENT, 6)): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=6, max=self._ceiling(), unit_of_measurement="A",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                # Empty = the charger's full ceiling. Only a value the user typed
                # is shown and saved (this used to default to the ceiling, and
                # to 32 A before the ceiling had loaded, saving a limit nobody
                # chose). The selector's max never hides a saved value.
                vol.Optional(
                    CA_MAX_CURRENT,
                    description={"suggested_value": cur.get(CA_MAX_CURRENT)},
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=6, max=max(self._ceiling(), int(cur.get(CA_MAX_CURRENT) or 0)),
                        unit_of_measurement="A",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(CA_SUPPLY_VOLTAGE, default=cur.get(CA_SUPPLY_VOLTAGE, 230)): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=100, max=500, unit_of_measurement="V",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(CA_SUPPLY_PHASES, default=cur.get(CA_SUPPLY_PHASES, 1)): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1, max=3, mode=selector.NumberSelectorMode.BOX
                    )
                ),
                vol.Optional(CA_LOAD_LIMIT_W, default=cur.get(CA_LOAD_LIMIT_W, 0)): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0, max=30000, step=100, unit_of_measurement="W",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(
                    CA_LOAD_POWER_ENTITY, default=cur.get(CA_LOAD_POWER_ENTITY, vol.UNDEFINED)
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="power")
                ),
                # Coexistence (#152): keep the charger's OWN off-peak schedule
                # running at night while HA does daytime solar. The daytime
                # window tells the arbiter which native schedules are "day"
                # (disabled while we control) vs "night" (left to run). Outside
                # the window the solar loop stands down so it never stops the
                # native night charge.
                vol.Optional(
                    CA_KEEP_SCHEDULE, default=cur.get(CA_KEEP_SCHEDULE, False)
                ): selector.BooleanSelector(),
                vol.Optional(
                    CA_WINDOW_ENABLED, default=cur.get(CA_WINDOW_ENABLED, False)
                ): selector.BooleanSelector(),
                vol.Optional(
                    CA_WINDOW_START, default=cur.get(CA_WINDOW_START, vol.UNDEFINED)
                ): selector.TimeSelector(),
                vol.Optional(
                    CA_WINDOW_END, default=cur.get(CA_WINDOW_END, vol.UNDEFINED)
                ): selector.TimeSelector(),
                vol.Optional(
                    CA_NOTIFY_SERVICE, default=cur.get(CA_NOTIFY_SERVICE, vol.UNDEFINED)
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=notify_opts,
                        custom_value=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                **self._acting_extra_schema(cur, with_window=False),
            }
        )
        return self.async_show_form(step_id="solar", data_schema=schema)

    # ---- shared acting-strategy extras: charging window + reminder layer ----
    def _acting_extra_schema(self, cur: dict, with_window: bool = True) -> dict:
        """vol fields for the allowed charging window + a compact plug-in
        reminder layer, shared by the target / solar / smart_solar steps. The
        Add-on offers the full reminder trigger set; the native flow keeps a
        nightly reminder for simplicity.

        ``with_window`` is False for pure Solar: the grace period + charging
        window only gate GRID charging (Smart charge / Smart+Solar), so they
        don't apply when charging purely from surplus — omit them there.
        """
        notify_opts = [
            f"notify.{name}"
            for name in sorted(self.hass.services.async_services().get("notify", {}))
        ]
        rem = cur.get(CA_REMINDER) or {}
        rl_on = bool(rem.get(CA_REMINDER_ENABLED) and rem.get(CA_TRIGGERS))
        fields: dict = {}
        if with_window:
            fields.update({
                vol.Optional(
                    CA_AUTOSTART_GRACE_MIN, default=cur.get(CA_AUTOSTART_GRACE_MIN, 0)
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0, max=60, step=1, unit_of_measurement="min",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(CA_WINDOW_ENABLED, default=cur.get(CA_WINDOW_ENABLED, False)): selector.BooleanSelector(),
                vol.Optional(CA_WINDOW_START, default=cur.get(CA_WINDOW_START, vol.UNDEFINED)): selector.TimeSelector(),
                vol.Optional(CA_WINDOW_END, default=cur.get(CA_WINDOW_END, vol.UNDEFINED)): selector.TimeSelector(),
                vol.Optional(
                    CA_WINDOW_FINISH_BUFFER,
                    default=cur.get(CA_WINDOW_FINISH_BUFFER, DEFAULT_WINDOW_FINISH_BUFFER_MIN),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0, max=180, step=5, unit_of_measurement="min",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(
                    CA_WINDOW_TIMING, default=cur.get(CA_WINDOW_TIMING, "late"),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(value="late", label="As late as possible (finish at the end)"),
                            selector.SelectOptionDict(value="middle", label="Centred in the window"),
                            selector.SelectOptionDict(value="early", label="As early as possible (start when it opens)"),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(
                    CA_WINDOW_EDGE_MARGIN, default=cur.get(CA_WINDOW_EDGE_MARGIN, 3),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0, max=30, step=1, unit_of_measurement="min",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(CA_WINDOW_OVERRUN, default=cur.get(CA_WINDOW_OVERRUN, False)): selector.BooleanSelector(),
                vol.Optional(CA_WINDOW_PRESTART, default=cur.get(CA_WINDOW_PRESTART, False)): selector.BooleanSelector(),
                vol.Optional(CA_WINDOW_COST_WARN, default=cur.get(CA_WINDOW_COST_WARN, False)): selector.BooleanSelector(),
            })
        fields.update({
            vol.Optional("rl_enabled", default=rl_on): selector.BooleanSelector(),
            vol.Optional("rl_nightly_time", default=rem.get(CA_NIGHTLY_TIME, vol.UNDEFINED)): selector.TimeSelector(),
            vol.Optional("rl_notify", default=rem.get(CA_NOTIFY_SERVICE, vol.UNDEFINED)): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=notify_opts, custom_value=True, mode=selector.SelectSelectorMode.DROPDOWN
                )
            ),
        })
        return fields

    def _apply_acting_extra(self, user_input: dict) -> dict:
        """Pop the reminder-layer temp keys and store them as a nested
        `reminder` sub-dict on self._ca. Window keys stay flat (returned in the
        cleaned dict for the caller's self._ca.update)."""
        ui = dict(user_input)
        rl_enabled = ui.pop("rl_enabled", False)
        rl_nightly = ui.pop("rl_nightly_time", None)
        rl_notify = ui.pop("rl_notify", None)
        if rl_enabled:
            rem = {CA_REMINDER_ENABLED: True, CA_TRIGGERS: [TRIG_NIGHTLY]}
            if rl_nightly:
                rem[CA_NIGHTLY_TIME] = rl_nightly
            if rl_notify:
                rem[CA_NOTIFY_SERVICE] = rl_notify
            self._ca[CA_REMINDER] = rem
        else:
            self._ca[CA_REMINDER] = {CA_REMINDER_ENABLED: False}
        return ui

    # ---- Smart + Solar (combined: solar-first, grid to finish) ----
    async def async_step_smart_solar(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            user_input = self._apply_acting_extra(user_input)
            self._ca.update(user_input)
            _drop_cleared_night_skip(self._ca, user_input)
            return self.async_create_entry(
                title="", data={**self.config_entry.options, CA_KEY: self._ca}
            )

        cur = self._cur()
        notify_opts = [
            f"notify.{name}"
            for name in sorted(self.hass.services.async_services().get("notify", {}))
        ]
        schema = vol.Schema(
            {
                vol.Required(CA_SOC_ENTITY, default=cur.get(CA_SOC_ENTITY, vol.UNDEFINED)): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="battery")
                ),
                vol.Required(CA_TARGET_PCT, default=cur.get(CA_TARGET_PCT, 80)): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=1, max=100, unit_of_measurement="%", mode=selector.NumberSelectorMode.SLIDER)
                ),
                # The target caps GRID top-up; free solar keeps charging past it
                # up to this ceiling (default 100% — grab all available surplus).
                vol.Optional(CA_SOLAR_MAX_SOC, default=cur.get(CA_SOLAR_MAX_SOC, 100)): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=1, max=100, unit_of_measurement="%", mode=selector.NumberSelectorMode.SLIDER)
                ),
                **_night_skip_fields(cur),
                vol.Optional(CA_DEPARTURE, default=cur.get(CA_DEPARTURE, vol.UNDEFINED)): selector.TimeSelector(),
                vol.Optional(CA_BATTERY_KWH, default=cur.get(CA_BATTERY_KWH, vol.UNDEFINED)): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=1, max=200, step=0.1, unit_of_measurement="kWh", mode=selector.NumberSelectorMode.BOX)
                ),
                vol.Optional(CA_CHARGE_POWER_KW, default=cur.get(CA_CHARGE_POWER_KW, 7.4)): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=1, max=50, step=0.1, unit_of_measurement="kW", mode=selector.NumberSelectorMode.BOX)
                ),
                vol.Optional(CA_SURPLUS_SOURCE, default=cur.get(CA_SURPLUS_SOURCE, "entity")): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            {"value": "entity", "label": "I have a surplus sensor"},
                            {"value": "grid", "label": "Compute from grid power"},
                            {"value": "solar_load", "label": "Compute from solar − house load"},
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(CA_SURPLUS_ENTITY, default=cur.get(CA_SURPLUS_ENTITY, vol.UNDEFINED)): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="power")
                ),
                vol.Optional(CA_GRID_ENTITY, default=cur.get(CA_GRID_ENTITY, vol.UNDEFINED)): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="power")
                ),
                vol.Optional(CA_GRID_EXPORT_NEGATIVE, default=cur.get(CA_GRID_EXPORT_NEGATIVE, True)): selector.BooleanSelector(),
                vol.Optional(CA_SOLAR_ENTITY, default=cur.get(CA_SOLAR_ENTITY, vol.UNDEFINED)): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="power")
                ),
                vol.Optional(CA_LOAD_ENTITY, default=cur.get(CA_LOAD_ENTITY, vol.UNDEFINED)): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="power")
                ),
                vol.Required(CA_SURPLUS_START, default=cur.get(CA_SURPLUS_START, 1.4)): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=100000, step=0.1, mode=selector.NumberSelectorMode.BOX)
                ),
                # Capability-aware solar: defer to the charger's built-in
                # Eco-Smart when it has one; otherwise HA emulates it.
                vol.Optional(
                    CA_SOLAR_USE_NATIVE, default=cur.get(CA_SOLAR_USE_NATIVE, True)
                ): selector.BooleanSelector(),
                # When a managed charge finishes, optionally force a specific
                # native Eco-Smart mode (else "keep" leaves whatever was set).
                vol.Optional(
                    CA_RESUME_ECO_MODE,
                    default=cur.get(CA_RESUME_ECO_MODE, "keep"),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(value="keep", label="Keep current mode (default)"),
                            selector.SelectOptionDict(value="full_green", label="Full Green (solar only)"),
                            selector.SelectOptionDict(value="eco_smart", label="Eco Smart (solar + grid top-up)"),
                            selector.SelectOptionDict(value="disabled", label="Disabled (grid, no solar gating)"),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(CA_NOTIFY_SERVICE, default=cur.get(CA_NOTIFY_SERVICE, vol.UNDEFINED)): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=notify_opts, custom_value=True, mode=selector.SelectSelectorMode.DROPDOWN)
                ),
                **self._acting_extra_schema(cur),
            }
        )
        return self.async_show_form(step_id="smart_solar", data_schema=schema)

    # ---- Smart charge (target-SOC) ----
    async def async_step_target(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            user_input = self._apply_acting_extra(user_input)
            self._ca.update(user_input)
            _drop_cleared_night_skip(self._ca, user_input)
            _drop_cleared(self._ca, user_input, (CA_SOLAR_CAP_PCT,))
            return self.async_create_entry(
                title="", data={**self.config_entry.options, CA_KEY: self._ca}
            )

        cur = self._cur()
        notify_opts = [
            f"notify.{name}"
            for name in sorted(self.hass.services.async_services().get("notify", {}))
        ]
        schema = vol.Schema(
            {
                vol.Required(
                    CA_SOC_ENTITY, default=cur.get(CA_SOC_ENTITY, vol.UNDEFINED)
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="battery")
                ),
                vol.Required(CA_TARGET_PCT, default=cur.get(CA_TARGET_PCT, 80)): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1, max=100, unit_of_measurement="%",
                        mode=selector.NumberSelectorMode.SLIDER,
                    )
                ),
                vol.Optional(
                    CA_TARGET_AUTOSTART, default=cur.get(CA_TARGET_AUTOSTART, False)
                ): selector.BooleanSelector(),
                vol.Optional(
                    CA_DEPARTURE, default=cur.get(CA_DEPARTURE, vol.UNDEFINED)
                ): selector.TimeSelector(),
                vol.Optional(
                    CA_BATTERY_KWH, default=cur.get(CA_BATTERY_KWH, vol.UNDEFINED)
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1, max=200, step=0.1, unit_of_measurement="kWh",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(
                    CA_CHARGE_POWER_KW, default=cur.get(CA_CHARGE_POWER_KW, 7.4)
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1, max=50, step=0.1, unit_of_measurement="kW",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                # Hand back to native solar: treat the target as an overnight
                # GRID FLOOR, then let the charger's own Eco-Smart solar top up
                # past it for free (needs a charger with native Eco-Smart).
                vol.Optional(
                    CA_HANDBACK_SOLAR, default=cur.get(CA_HANDBACK_SOLAR, False)
                ): selector.BooleanSelector(),
                # With hand back on: stop that solar filling the car past this
                # level (solar_cap.py). Empty = no cap (solar fills to 100 %).
                vol.Optional(
                    CA_SOLAR_CAP_PCT,
                    description={"suggested_value": cur.get(CA_SOLAR_CAP_PCT)},
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=50, max=99, unit_of_measurement="%",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                # Periodic battery-balance charge — lift the target to 100% (for
                # LFP cell rebalancing) once every N days.
                vol.Optional(
                    CA_BALANCE_ENABLED, default=cur.get(CA_BALANCE_ENABLED, False)
                ): selector.BooleanSelector(),
                vol.Optional(
                    CA_BALANCE_TARGET_PCT,
                    default=cur.get(CA_BALANCE_TARGET_PCT, DEFAULT_BALANCE_TARGET_PCT),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=50, max=100, unit_of_measurement="%",
                        mode=selector.NumberSelectorMode.SLIDER,
                    )
                ),
                vol.Optional(
                    CA_BALANCE_INTERVAL_DAYS,
                    default=cur.get(CA_BALANCE_INTERVAL_DAYS, DEFAULT_BALANCE_INTERVAL_DAYS),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1, max=90, step=1, unit_of_measurement="days",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                # How a balance runs: from any level (default), or from low
                # (BYD: about 30% to 100%); finish in cheap hours + solar or
                # overnight; remind when overdue (balance_schedule.py).
                vol.Optional(
                    CA_BALANCE_MODE, default=cur.get(CA_BALANCE_MODE, "any"),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(value="any", label="Top up from any level"),
                            selector.SelectOptionDict(value="from_low", label="From low (start at or below the start level)"),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(
                    CA_BALANCE_START_PCT, default=cur.get(CA_BALANCE_START_PCT, 30),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=5, max=90, step=1, unit_of_measurement="%",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(
                    CA_BALANCE_FINISH, default=cur.get(CA_BALANCE_FINISH, "cheap"),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(value="cheap", label="Cheap hours and solar (can take a few nights)"),
                            selector.SelectOptionDict(value="overnight", label="Finish overnight (may start before the cheap window)"),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(
                    CA_BALANCE_REMIND, default=cur.get(CA_BALANCE_REMIND, True),
                ): selector.BooleanSelector(),
                # Phase 3 — cheapest-window (needs a forecast-capable price entity).
                vol.Optional(
                    CA_CHEAPEST, default=cur.get(CA_CHEAPEST, False)
                ): selector.BooleanSelector(),
                vol.Optional(
                    CA_PRICE_ENTITY, default=cur.get(CA_PRICE_ENTITY, vol.UNDEFINED)
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
                # Phase 4 — battery care (trip target until a deadline) + price cap.
                vol.Optional(
                    CA_TRIP_TARGET, default=cur.get(CA_TRIP_TARGET, vol.UNDEFINED)
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1, max=100, unit_of_measurement="%",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(
                    CA_TRIP_UNTIL, default=cur.get(CA_TRIP_UNTIL, vol.UNDEFINED)
                ): selector.DateTimeSelector(),
                vol.Optional(
                    CA_PRICE_CAP, default=cur.get(CA_PRICE_CAP, vol.UNDEFINED)
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0, step=0.01, mode=selector.NumberSelectorMode.BOX
                    )
                ),
                **_night_skip_fields(cur),
                # Commute-based adaptive target — learn daily use from charge
                # history and size the target to it (capped at CA_TARGET_PCT).
                vol.Optional(
                    CA_COMMUTE_ENABLED, default=cur.get(CA_COMMUTE_ENABLED, False)
                ): selector.BooleanSelector(),
                vol.Optional(
                    CA_COMMUTE_RESERVE, default=cur.get(CA_COMMUTE_RESERVE, 20)
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0, max=100, unit_of_measurement="%",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(
                    CA_COMMUTE_MARGIN, default=cur.get(CA_COMMUTE_MARGIN, 10)
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0, max=100, unit_of_measurement="%",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(
                    CA_COMMUTE_COVER_DAYS, default=cur.get(CA_COMMUTE_COVER_DAYS, 1)
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1, max=14, step=1, unit_of_measurement="days",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(
                    CA_COMMUTE_WINDOW_DAYS,
                    default=cur.get(CA_COMMUTE_WINDOW_DAYS, 7),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1, max=60, step=1, unit_of_measurement="days",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                # Where the learner gets daily use from. "charger" needs no car
                # integration; "odometer"/"soc" read the car's history.
                vol.Optional(
                    CA_COMMUTE_SOURCE,
                    default=cur.get(CA_COMMUTE_SOURCE, CA_COMMUTE_SOURCE_CHARGER),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(value=CA_COMMUTE_SOURCE_CHARGER, label="Charger energy delivered"),
                            selector.SelectOptionDict(value=CA_COMMUTE_SOURCE_ODOMETER, label="Car odometer (km) + efficiency"),
                            selector.SelectOptionDict(value=CA_COMMUTE_SOURCE_SOC, label="Car battery-level drop (SOC)"),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(
                    CA_COMMUTE_ODOMETER_ENTITY,
                    default=cur.get(CA_COMMUTE_ODOMETER_ENTITY, vol.UNDEFINED),
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
                vol.Optional(
                    CA_COMMUTE_EFFICIENCY,
                    default=cur.get(CA_COMMUTE_EFFICIENCY, 18),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=5, max=50, step=0.5, unit_of_measurement="kWh/100km",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                # Multi-vehicle: what to do while the plugged-in car is a guess.
                vol.Optional(
                    CA_UNKNOWN_CAR,
                    default=cur.get(CA_UNKNOWN_CAR, CA_UNKNOWN_CONSERVATIVE),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(value=CA_UNKNOWN_CONSERVATIVE, label="Conservative — charge only to the lowest target until confirmed"),
                            selector.SelectOptionDict(value=CA_UNKNOWN_ASK, label="Ask — don't auto-start on a guess; wait for confirmation"),
                            selector.SelectOptionDict(value=CA_UNKNOWN_ASSUME, label="Assume — act on the best guess immediately"),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(
                    CA_NOTIFY_SERVICE, default=cur.get(CA_NOTIFY_SERVICE, vol.UNDEFINED)
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=notify_opts,
                        custom_value=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                **self._acting_extra_schema(cur),
            }
        )
        return self.async_show_form(step_id="target", data_schema=schema)

    # ---- step 2: which triggers ----
    async def async_step_triggers(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            self._ca[CA_TRIGGERS] = user_input.get(CA_TRIGGERS, [])
            return await self.async_step_setup()

        default = self._cur().get(CA_TRIGGERS, [TRIG_ARRIVAL])
        schema = vol.Schema(
            {
                vol.Required(CA_TRIGGERS, default=default): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            {"value": TRIG_ARRIVAL, "label": "When I get home (presence turns home)"},
                            {"value": TRIG_NIGHTLY, "label": "Each evening at a set time"},
                            {"value": TRIG_LEAD, "label": "Before a scheduled charge"},
                            {"value": TRIG_TARIFF, "label": "When electricity price drops (e.g. Amber)"},
                            {"value": TRIG_SOLAR, "label": "When solar is available (plug in for free solar)"},
                        ],
                        multiple=True,
                        mode=selector.SelectSelectorMode.LIST,
                    )
                )
            }
        )
        return self.async_show_form(step_id="triggers", data_schema=schema)

    # ---- step 3: per-trigger settings (only the chosen ones) ----
    async def async_step_setup(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            self._ca.update(user_input)
            return await self.async_step_conditions()

        cur = self._cur()
        triggers = self._ca.get(CA_TRIGGERS, [])
        fields: dict[Any, Any] = {}
        if TRIG_ARRIVAL in triggers:
            fields[
                vol.Required(CA_ARRIVAL_ENTITY, default=cur.get(CA_ARRIVAL_ENTITY, vol.UNDEFINED))
            ] = selector.EntitySelector(
                selector.EntitySelectorConfig(domain=["person", "device_tracker"])
            )
        if TRIG_NIGHTLY in triggers:
            fields[
                vol.Required(CA_NIGHTLY_TIME, default=cur.get(CA_NIGHTLY_TIME, "20:00:00"))
            ] = selector.TimeSelector()
        if TRIG_LEAD in triggers:
            fields[
                vol.Required(CA_LEAD_HOURS, default=cur.get(CA_LEAD_HOURS, 2))
            ] = selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=0, max=24, step=0.5, unit_of_measurement="h",
                    mode=selector.NumberSelectorMode.BOX,
                )
            )
        if TRIG_TARIFF in triggers:
            fields[
                vol.Required(CA_TARIFF_ENTITY, default=cur.get(CA_TARIFF_ENTITY, vol.UNDEFINED))
            ] = selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor"))
            fields[
                vol.Required(CA_TARIFF_BELOW, default=cur.get(CA_TARIFF_BELOW, 0.15))
            ] = selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=0, max=100, step=0.01, mode=selector.NumberSelectorMode.BOX
                )
            )
        if TRIG_SOLAR in triggers:
            # Surplus level (in the solar source's units) to nudge at. Uses the
            # strategy's surplus source; defaults to its charge-start level.
            fields[
                vol.Optional(CA_SOLAR_REMIND_KW, default=cur.get(CA_SOLAR_REMIND_KW, 1.4))
            ] = selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=0, max=100000, step=0.1, mode=selector.NumberSelectorMode.BOX
                )
            )

        if not fields:  # no per-trigger setup needed — skip ahead
            return await self.async_step_conditions()
        return self.async_show_form(step_id="setup", data_schema=vol.Schema(fields))

    # ---- step 4: shared conditions ----
    async def async_step_conditions(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            self._ca.update(user_input)
            return await self.async_step_notify()

        cur = self._cur()
        schema = vol.Schema(
            {
                vol.Optional(
                    CA_SOC_ENTITY, default=cur.get(CA_SOC_ENTITY, vol.UNDEFINED)
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="battery")
                ),
                vol.Optional(CA_SKIP_ABOVE, default=cur.get(CA_SKIP_ABOVE, 80)): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1, max=100, unit_of_measurement="%",
                        mode=selector.NumberSelectorMode.SLIDER,
                    )
                ),
                vol.Optional(CA_SOC_MAX_AGE, default=cur.get(CA_SOC_MAX_AGE, 60)): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0, max=1440, unit_of_measurement="min",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(
                    CA_ONLY_IF_SCHEDULED, default=cur.get(CA_ONLY_IF_SCHEDULED, False)
                ): selector.BooleanSelector(),
                vol.Optional(
                    CA_SCHEDULED_WITHIN_H, default=cur.get(CA_SCHEDULED_WITHIN_H, 12)
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1, max=48, unit_of_measurement="h",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(
                    CA_QUIET_START, default=cur.get(CA_QUIET_START, "00:00:00")
                ): selector.TimeSelector(),
                vol.Optional(
                    CA_QUIET_END, default=cur.get(CA_QUIET_END, "00:00:00")
                ): selector.TimeSelector(),
                # "Only when home": reminders fire only when this presence entity
                # is home. Empty = no home gate.
                vol.Optional(
                    CA_HOME_ENTITY, default=cur.get(CA_HOME_ENTITY, vol.UNDEFINED)
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain=["person", "device_tracker"])
                ),
            }
        )
        return self.async_show_form(step_id="conditions", data_schema=schema)

    # ---- step 5: notification ----
    async def async_step_notify(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            self._ca.update(user_input)
            return self.async_create_entry(
                title="", data={**self.config_entry.options, CA_KEY: self._ca}
            )

        cur = self._cur()
        notify_opts = [
            f"notify.{name}"
            for name in sorted(self.hass.services.async_services().get("notify", {}))
        ]
        page_opts = await self._page_path_options()
        schema = vol.Schema(
            {
                vol.Required(
                    CA_NOTIFY_SERVICE, default=cur.get(CA_NOTIFY_SERVICE, vol.UNDEFINED)
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=notify_opts,
                        custom_value=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(CA_TITLE, default=cur.get(CA_TITLE, "Wallbox")): str,
                vol.Optional(
                    CA_MESSAGE,
                    default=cur.get(
                        CA_MESSAGE,
                        "Your car isn't plugged in — plug it in to charge.",
                    ),
                ): str,
                vol.Optional(
                    CA_ACTIONABLE, default=cur.get(CA_ACTIONABLE, True)
                ): selector.BooleanSelector(),
                vol.Optional(CA_ESCALATE_MIN, default=cur.get(CA_ESCALATE_MIN, 0)): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0, max=120, unit_of_measurement="min",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(
                    CA_TAP_PATH, default=cur.get(CA_TAP_PATH, "")
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=page_opts, custom_value=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="notify", data_schema=schema)

    async def _page_path_options(self) -> list[str]:
        """Best-effort Lovelace dashboard/view paths for the tap-path dropdown.
        Reads hass.data['lovelace'] internals; any failure returns just the
        default so the field (custom_value=True) still works as free-text."""
        paths: list[str] = ["/lovelace"]
        try:
            data = self.hass.data.get("lovelace")
            dashboards = getattr(data, "dashboards", None) or {}
            for url, dash in dashboards.items():
                root = "/lovelace" if url is None else f"/{url}"
                if url and root not in paths:
                    paths.append(root)
                try:
                    conf = await dash.async_load(False)
                except Exception:  # noqa: BLE001 — YAML/auto dashboards may not load
                    conf = None
                for idx, v in enumerate((conf or {}).get("views") or []):
                    p = f"{root}/{v.get('path') or idx}"
                    if p not in paths:
                        paths.append(p)
        except Exception:  # noqa: BLE001 — lovelace internals are version-sensitive
            pass
        return paths
