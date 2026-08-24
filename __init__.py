"""Daikin DTA116 Pro Integration Initializer."""
import logging
from homeassistant.core import HomeAssistant
from homeassistant.helpers.discovery import async_load_platform
from .const import DOMAIN, CONF_GATEWAYS, CONF_DEBUG_ENABLED, CONF_DEBUG_UNIT_IDS, CONF_DEMAND_WINDOW, DEFAULT_DEMAND_WINDOW
from .gateway import DaikinGateway

_LOGGER = logging.getLogger(__name__)

async def async_setup(hass: HomeAssistant, config: dict):
    """Set up the Daikin DTA116 Pro component."""
    hass.data.setdefault(DOMAIN, {})
    
    if DOMAIN not in config:
        return True

    for gw_conf in config[DOMAIN].get(CONF_GATEWAYS, []):
        host = gw_conf["host"]
        name = gw_conf.get("name", host)
        # 核心修正：從設定檔讀取端口，若無則預設為 502
        port = gw_conf.get("port", 502)
        
        _LOGGER.info("Initializing Daikin Gateway '%s' at %s:%s", name, host, port)
        
        # 將 port 傳遞給 DaikinGateway 類別
        debug_enabled = config[DOMAIN].get(CONF_DEBUG_ENABLED, False)
        debug_unit_ids = config[DOMAIN].get(CONF_DEBUG_UNIT_IDS, [])
        demand_window = config[DOMAIN].get(CONF_DEMAND_WINDOW, DEFAULT_DEMAND_WINDOW)
        gateway = DaikinGateway(
            hass, host, name, port=port,
            debug_enabled=debug_enabled, debug_unit_ids=debug_unit_ids,
            demand_window=demand_window,
        )
        
        # 嘗試發現內機
        units = await gateway.discover_units()
        if units:
            _LOGGER.info("Gateway '%s' discovered %s units.", name, len(units))
            hass.data[DOMAIN][name] = gateway
            # 負載至 climate 平台
            hass.async_create_task(
                async_load_platform(
                    hass, 
                    "climate", 
                    DOMAIN, 
                    {"gateway": gateway, "units": units}, 
                    config
                )
            )
        else:
            _LOGGER.warning("Gateway '%s' (%s:%s) responded but no units were discovered.", name, host, port)

    # 註冊廣播全關服務 (Broadcast Off)
    async def handle_broadcast_off(call):
        gateway_name = call.data.get("gateway_name")
        gateway = hass.data[DOMAIN].get(gateway_name)
        if gateway:
            _LOGGER.info("Sending Broadcast OFF to gateway: %s", gateway_name)
            await gateway.broadcast_off()

    hass.services.async_register(DOMAIN, "broadcast_off", handle_broadcast_off)
    
    return True