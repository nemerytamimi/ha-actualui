"""Binary sensors for ActualUI: salary arrived, late payments, over budget, alerts."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .alerts import alert_message, language_for
from .coordinator import ActualUIConfigEntry, ActualUICoordinator, ActualUIData
from .entity import ActualUIEntity

PARALLEL_UPDATES = 0


def _overdue(data: ActualUIData) -> list[dict[str, Any]]:
    return [
        o
        for o in data.overview.get("obligations") or []
        if o.get("overdue") and not o.get("done") and o.get("type") != "rosca_payout"
    ]


def _attention(data: ActualUIData) -> list[dict[str, Any]]:
    return [a for a in data.overview.get("alerts") or [] if a.get("severity") in ("warning", "danger")]


@dataclass(frozen=True, kw_only=True)
class ActualUIBinarySensorDescription(BinarySensorEntityDescription):
    is_on_fn: Callable[[ActualUIData], bool]
    attrs_fn: Callable[[ActualUIData, str], dict[str, Any]] | None = None


BINARY_SENSORS: tuple[ActualUIBinarySensorDescription, ...] = (
    ActualUIBinarySensorDescription(
        key="salary_received",
        translation_key="salary_received",
        is_on_fn=lambda d: bool((d.overview.get("salary") or {}).get("received")),
        attrs_fn=lambda d, _l: {
            "salary_month": (d.overview.get("salary") or {}).get("month"),
            "amount": (d.overview.get("salary") or {}).get("amount"),
            "currency": (d.overview.get("salary") or {}).get("currency"),
            "date": (d.overview.get("salary") or {}).get("date"),
        },
    ),
    ActualUIBinarySensorDescription(
        key="salary_late",
        translation_key="salary_late",
        device_class=BinarySensorDeviceClass.PROBLEM,
        is_on_fn=lambda d: bool((d.overview.get("salary") or {}).get("late")),
        attrs_fn=lambda d, _l: {"expected_date": (d.overview.get("salary") or {}).get("expectedDate")},
    ),
    ActualUIBinarySensorDescription(
        key="overdue_payments",
        translation_key="overdue_payments",
        device_class=BinarySensorDeviceClass.PROBLEM,
        is_on_fn=lambda d: bool(_overdue(d)),
        attrs_fn=lambda d, _l: {
            "payments": [
                {
                    "name": o.get("name"),
                    "type": o.get("type"),
                    "amount": o.get("amount"),
                    "currency": o.get("currency"),
                    "due_date": o.get("dueDate"),
                }
                for o in _overdue(d)
            ]
        },
    ),
    ActualUIBinarySensorDescription(
        key="over_budget",
        translation_key="over_budget",
        device_class=BinarySensorDeviceClass.PROBLEM,
        is_on_fn=lambda d: bool((d.overview.get("budget") or {}).get("overspent")),
        attrs_fn=lambda d, _l: {
            "categories": [c.get("name") for c in (d.overview.get("budget") or {}).get("overspent") or []]
        },
    ),
    ActualUIBinarySensorDescription(
        key="needs_attention",
        translation_key="needs_attention",
        device_class=BinarySensorDeviceClass.PROBLEM,
        is_on_fn=lambda d: bool(_attention(d)),
        attrs_fn=lambda d, lang: {
            "alerts": [
                {
                    "code": a.get("code"),
                    "severity": a.get("severity"),
                    "message": alert_message(a, lang, d.base_currency),
                }
                for a in _attention(d)
            ]
        },
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ActualUIConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities(ActualUIBinarySensor(coordinator, description) for description in BINARY_SENSORS)


class ActualUIBinarySensor(ActualUIEntity, BinarySensorEntity):
    entity_description: ActualUIBinarySensorDescription

    def __init__(self, coordinator: ActualUICoordinator, description: ActualUIBinarySensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool:
        return self.entity_description.is_on_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator.data, language_for(self.hass.config.language))
