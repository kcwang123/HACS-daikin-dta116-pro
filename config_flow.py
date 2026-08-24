"""Config flow for the Daikin DTA116 Pro integration."""
import asyncio
import logging

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback

from .const import (
    DOMAIN, CONF_HOST, CONF_PORT, CONF_NAME, DEFAULT_PORT,
    CONF_DEMAND_WINDOW, DEFAULT_DEMAND_WINDOW,
    CONF_DEBUG_ENABLED, CONF_DEBUG_UNIT_IDS, gateway_key,
)
from .gateway import DaikinGateway

_LOGGER = logging.getLogger(__name__)


class DaikinConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Daikin DTA116 Pro."""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            # 以 host:port 作為唯一鍵，避免重複加入同一台網關
            unique_id = gateway_key(user_input[CONF_HOST], user_input[CONF_PORT])
            await self.async_set_unique_id(unique_id)
            self._abort_if_unique_id_configured()

            # 最佳努力連線測試：連不上也允許先建好 entry（離線亦可），由 setup 背景探索。
            # 以 wait_for 限制等待時間，避免離線時卡住 UI。
            gateway = DaikinGateway(
                self.hass, user_input[CONF_HOST], user_input[CONF_NAME],
                port=user_input[CONF_PORT],
            )
            try:
                await asyncio.wait_for(gateway.discover_units(), timeout=10)
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Pre-add discovery skipped: %s", err)
            finally:
                gateway.close()

            return self.async_create_entry(
                title=user_input[CONF_NAME],
                data=user_input,
                options={
                    CONF_DEMAND_WINDOW: DEFAULT_DEMAND_WINDOW,
                    CONF_DEBUG_ENABLED: False,
                    CONF_DEBUG_UNIT_IDS: "",
                },
            )

        data_schema = vol.Schema({
            vol.Required(CONF_HOST): str,
            vol.Optional(CONF_PORT, default=DEFAULT_PORT): int,
            vol.Required(CONF_NAME): str,
        })
        return self.async_show_form(step_id="user", data_schema=data_schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return DaikinOptionsFlow(config_entry)


class DaikinOptionsFlow(config_entries.OptionsFlow):
    """Handle options (advanced settings) for Daikin DTA116 Pro."""

    def __init__(self, config_entry):
        self.config_entry = config_entry

    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        current = self.config_entry.options
        data_schema = vol.Schema({
            vol.Optional(
                CONF_DEMAND_WINDOW,
                default=current.get(CONF_DEMAND_WINDOW, DEFAULT_DEMAND_WINDOW),
            ): int,
            vol.Optional(
                CONF_DEBUG_ENABLED,
                default=current.get(CONF_DEBUG_ENABLED, False),
            ): bool,
            vol.Optional(
                CONF_DEBUG_UNIT_IDS,
                default=current.get(CONF_DEBUG_UNIT_IDS, ""),
            ): str,
        })
        return self.async_show_form(step_id="init", data_schema=data_schema)
