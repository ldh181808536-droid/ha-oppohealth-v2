"""The OPPO Health (OPPO 健康) integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .coordinator import OppoHealthDataUpdateCoordinator

PLATFORMS = [Platform.SENSOR]
SERVICE_REFRESH_NOW = "refresh_now"


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up OPPO Health from a config entry."""
    coordinator = OppoHealthDataUpdateCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    if not hass.services.has_service(DOMAIN, SERVICE_REFRESH_NOW):
        async def _async_refresh_now(call) -> None:
            for coord in list(hass.data.get(DOMAIN, {}).values()):
                await coord.async_force_refresh()

        hass.services.async_register(DOMAIN, SERVICE_REFRESH_NOW, _async_refresh_now)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return unload_ok


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload only when options change (e.g. scan interval).

    Token auto-refresh writes back entry.data via async_update_entry; that must not
    trigger a reload, only an options change should.
    """
    coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if coordinator is not None and coordinator.options_snapshot == dict(entry.options):
        return
    await hass.config_entries.async_reload(entry.entry_id)
