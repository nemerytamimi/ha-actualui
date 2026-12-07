"""The ActualUI integration: an ActualUI (مصروفي) budget in Home Assistant."""

from __future__ import annotations

from typing import Any

import aiohttp

from homeassistant.const import CONF_PASSWORD, CONF_URL, CONF_USERNAME, CONF_VERIFY_SSL, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.storage import Store

from .api import ActualUIClient
from .const import DOMAIN, ISSUE_BUDGET_NOT_OPEN
from .coordinator import ActualUIConfigEntry, ActualUICoordinator, ActualUIRuntimeData

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.SENSOR]

STORAGE_VERSION = 1


def _token_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}", private=True)


def create_client(hass: HomeAssistant, data: dict[str, Any], token: str | None = None) -> ActualUIClient:
    """A client with its own cookie-less HTTP session."""
    session = async_create_clientsession(
        hass,
        verify_ssl=data.get(CONF_VERIFY_SSL, True),
        cookie_jar=aiohttp.DummyCookieJar(),
    )
    return ActualUIClient(session, data[CONF_URL], data[CONF_USERNAME], data[CONF_PASSWORD], token=token)


async def async_setup_entry(hass: HomeAssistant, entry: ActualUIConfigEntry) -> bool:
    """Set up ActualUI from a config entry."""
    store = _token_store(hass, entry.entry_id)
    stored = await store.async_load() or {}
    client = create_client(hass, dict(entry.data), token=stored.get("token"))
    coordinator = ActualUICoordinator(hass, entry, client, store)
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = ActualUIRuntimeData(client=client, coordinator=coordinator)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ActualUIConfigEntry) -> None:
    """Options changed: reload so the new interval and settings apply."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ActualUIConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ActualUIConfigEntry) -> None:
    """The entry was deleted: sign the session out of ActualUI and forget it."""
    ir.async_delete_issue(hass, DOMAIN, f"{ISSUE_BUDGET_NOT_OPEN}_{entry.entry_id}")
    store = _token_store(hass, entry.entry_id)
    stored = await store.async_load() or {}
    if token := stored.get("token"):
        await create_client(hass, dict(entry.data), token=token).logout()
    await store.async_remove()
