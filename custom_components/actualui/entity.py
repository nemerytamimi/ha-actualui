"""Base entity for ActualUI."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import ActualUICoordinator


class ActualUIEntity(CoordinatorEntity[ActualUICoordinator]):
    """An entity of one ActualUI budget (one device per config entry)."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: ActualUICoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        base_id = entry.unique_id or entry.entry_id
        self._attr_unique_id = f"{base_id}_{key}"
        connection = coordinator.data.connection if coordinator.data else {}
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, base_id)},
            name=coordinator.budget_label,
            manufacturer=MANUFACTURER,
            model="Budget",
            sw_version=connection.get("serverVersion"),
            configuration_url=coordinator.client.url,
            entry_type=DeviceEntryType.SERVICE,
        )
