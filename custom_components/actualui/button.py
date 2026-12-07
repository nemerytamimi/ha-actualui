"""Button to sync the budget with the Actual server."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import ActualUIError
from .coordinator import ActualUIConfigEntry, ActualUICoordinator
from .entity import ActualUIEntity

PARALLEL_UPDATES = 1

SYNC = ButtonEntityDescription(key="sync", translation_key="sync")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ActualUIConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([ActualUISyncButton(entry.runtime_data.coordinator)])


class ActualUISyncButton(ActualUIEntity, ButtonEntity):
    """Ask ActualUI to sync the open budget with Actual, then refresh."""

    entity_description = SYNC

    def __init__(self, coordinator: ActualUICoordinator) -> None:
        super().__init__(coordinator, SYNC.key)

    async def async_press(self) -> None:
        try:
            status = await self.coordinator.client.status()
            if (status.get("connection") or {}).get("budgetSyncId") != self.coordinator.budget_id:
                raise HomeAssistantError(
                    f"“{self.coordinator.budget_label}” is not the budget open in ActualUI right now"
                )
            await self.coordinator.client.sync()
        except ActualUIError as err:
            raise HomeAssistantError(f"ActualUI could not sync: {err}") from err
        await self.coordinator.async_request_refresh()
