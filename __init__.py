"""Daikin DTA116 Pro Integration Initializer."""
import logging
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.components.persistent_notification import async_create

from .const import (
    DOMAIN, CONF_DEMAND_WINDOW, DEFAULT_DEMAND_WINDOW,
    CONF_DEBUG_ENABLED, CONF_DEBUG_UNIT_IDS,
)
from .gateway import DaikinGateway

_LOGGER = logging.getLogger(__name__)


def _parse_ids(raw):
    """將 options 中的 debug_unit_ids（字串或列表）轉成乾淨的列表。"""
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    return [x.strip() for x in str(raw).split(",") if x.strip()]


def _iter_entities(hass):
    """展平所有網關下的內機實體。"""
    entities = []
    for ents in hass.data[DOMAIN]["entities"].values():
        entities.extend(ents)
    return entities


async def _safe_dump(entity):
    """安全傾印單一實體，失敗也回傳錯誤資訊而非拋例外。"""
    try:
        return await entity.async_debug_dump()
    except Exception as err:  # noqa: BLE001
        return {"error": str(err), "unit_id": getattr(entity, "_unit_id", "?")}


def _format_debug(entity, d):
    head = f"\n## {entity.entity_id} ({d.get('unit_id', '?')})"
    if "error" in d:
        return f"{head}\n- error: {d['error']}"
    parts = [head]
    if "caps_raw" in d:
        parts.append(f"- caps raw (31001-31003): {d['caps_raw']}")
        parts.append(f"- caps parsed: {d['caps_parsed']}")
    if "status_raw" in d:
        parts.append(f"- status raw (32001-32006): {d['status_raw']}")
        parts.append(f"- status parsed: {d['status_parsed']}")
    return "\n".join(parts)


async def async_setup(hass: HomeAssistant, config: dict):
    """Set up the Daikin DTA116 Pro component (config-flow based)."""
    hass.data.setdefault(DOMAIN, {
        "gateways": {},
        "entry_gw": {},
        "entities": {},
    })

    # 廣播全關服務 (Broadcast Off)
    async def handle_broadcast_off(call):
        gateway_name = call.data.get("gateway_name")
        gateway = hass.data[DOMAIN]["gateways"].get(gateway_name)
        if gateway:
            _LOGGER.info("Sending Broadcast OFF to gateway: %s", gateway_name)
            await gateway.broadcast_off()
        else:
            _LOGGER.warning("broadcast_off: gateway '%s' not found", gateway_name)

    # 除錯傾印服務 (Debug Dump)
    async def handle_debug_dump(call):
        entity_id = call.data.get("entity_id")
        dump_all = call.data.get("all", False)
        entities = _iter_entities(hass)

        if dump_all:
            matched = entities
        elif entity_id:
            ids = entity_id if isinstance(entity_id, list) else [entity_id]
            matched = [e for e in entities if e.entity_id in ids]
        else:
            return {"error": "specify entity_id or all=true"}

        results = []
        lines = [f"# Daikin DTA116 Debug ({len(matched)} units)"]
        for e in matched:
            d = await _safe_dump(e)
            results.append(d)
            lines.append(_format_debug(e, d))

        await async_create(
            hass,
            "\n".join(lines),
            title="Daikin DTA116 Debug",
            notification_id="daikin_dta116_debug",
        )
        return {"units": results}

    hass.services.async_register(DOMAIN, "broadcast_off", handle_broadcast_off)
    hass.services.async_register(DOMAIN, "debug_dump", handle_debug_dump)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry):
    """Set up a single gateway from a config entry."""
    data = entry.data
    options = entry.options
    host = data["host"]
    port = data.get("port", 502)
    name = data["name"]
    demand_window = options.get(CONF_DEMAND_WINDOW, DEFAULT_DEMAND_WINDOW)
    debug_enabled = options.get("debug_enabled", False)
    debug_unit_ids = _parse_ids(options.get(CONF_DEBUG_UNIT_IDS, []))

    gateway = DaikinGateway(
        hass, host, name, port=port,
        debug_enabled=debug_enabled, debug_unit_ids=debug_unit_ids,
        demand_window=demand_window,
    )
    hass.data[DOMAIN]["gateways"][name] = gateway
    hass.data[DOMAIN]["entry_gw"][entry.entry_id] = gateway

    # 轉發到 climate 平台（內機實體在 climate.async_setup_entry 內背景探索後加入）
    await hass.config_entries.async_forward_entry_setups(entry, ["climate"])
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry):
    """Unload a config entry and close its Modbus client."""
    # 取消背景探索 task，避免 unload 後仍呼叫 async_add_entities
    task = hass.data[DOMAIN].get("tasks", {}).pop(entry.entry_id, None)
    if task is not None and not task.done():
        task.cancel()
    hass.data[DOMAIN]["entities"].pop(entry.entry_id, None)
    gateway = hass.data[DOMAIN]["entry_gw"].pop(entry.entry_id, None)
    if gateway:
        gateway.close()
        hass.data[DOMAIN]["gateways"].pop(gateway.name, None)
    return await hass.config_entries.async_forward_entry_unload(entry, "climate")


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry):
    """Migrate config entries across versions (no-op for now)."""
    return True


async def async_get_diagnostics(hass: HomeAssistant, entry: ConfigEntry):
    """Provide a diagnostics dump for the integration's download button."""
    name = entry.data.get("name")
    gateway = hass.data[DOMAIN]["gateways"].get(name)
    units = []
    for e in _iter_entities(hass):
        if e._gateway is gateway:
            units.append(await _safe_dump(e))
    return {
        "gateway": name,
        "host": entry.data.get("host"),
        "port": entry.data.get("port", 502),
        "demand_window": entry.options.get(CONF_DEMAND_WINDOW, DEFAULT_DEMAND_WINDOW),
        "units": units,
    }
