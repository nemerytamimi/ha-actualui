"""Binary sensors for ActualUI: salary arrived, late payments, over budget, alerts, cheques and installments."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .alerts import alert_message, language_for
from .coordinator import ActualUIConfigEntry, ActualUICoordinator, ActualUIData
from .entity import ActualUIEntity

PARALLEL_UPDATES = 0

# Same window as ActualUI's "cheque due" alert
CHEQUE_DUE_SOON_DAYS = 3


def _overdue(data: ActualUIData) -> list[dict[str, Any]]:
    """Payments I am late on (money coming to me that is late is not my payment)."""
    return [
        o
        for o in data.overview.get("obligations") or []
        if o.get("overdue") and not o.get("done") and not o.get("incoming") and o.get("type") != "rosca_payout"
    ]


def _cheques_due_soon(data: ActualUIData) -> list[dict[str, Any]]:
    """Pending cheques due within a few days, or already past due."""
    items = [
        c
        for c in data.cheques.values()
        if isinstance(c.get("daysToDue"), int) and c["daysToDue"] <= CHEQUE_DUE_SOON_DAYS
    ]
    return sorted(items, key=lambda c: str(c.get("dueDate") or ""))


def _overdue_plans(data: ActualUIData) -> list[dict[str, Any]]:
    return [p for p in data.plans.values() if (p.get("overdueCount") or 0) > 0]


def _attention(data: ActualUIData) -> list[dict[str, Any]]:
    return [a for a in data.overview.get("alerts") or [] if a.get("severity") in ("warning", "danger")]


@dataclass(frozen=True, kw_only=True)
class ActualUIBinarySensorDescription(BinarySensorEntityDescription):
    is_on_fn: Callable[[ActualUIData], bool]
    attrs_fn: Callable[[ActualUIData, str], dict[str, Any]] | None = None
    # only on ActualUI servers that track installment plans and cheques
    credit: bool = False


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


CREDIT_BINARY_SENSORS: tuple[ActualUIBinarySensorDescription, ...] = (
    ActualUIBinarySensorDescription(
        key="cheque_due_soon",
        translation_key="cheque_due_soon",
        is_on_fn=lambda d: bool(_cheques_due_soon(d)),
        attrs_fn=lambda d, _l: {
            "cheques": [
                {
                    "direction": c.get("direction"),
                    "number": c.get("number"),
                    "party": c.get("party"),
                    "amount": c.get("amount"),
                    "currency": c.get("currency"),
                    "due_date": c.get("dueDate"),
                    "days_to_due": c.get("daysToDue"),
                    "account": c.get("accountName"),
                }
                for c in _cheques_due_soon(d)
            ]
        },
        credit=True,
    ),
    ActualUIBinarySensorDescription(
        key="overdue_installments",
        translation_key="overdue_installments",
        device_class=BinarySensorDeviceClass.PROBLEM,
        is_on_fn=lambda d: bool(_overdue_plans(d)),
        attrs_fn=lambda d, _l: {
            "plans": [
                {
                    "name": p.get("name"),
                    "person": p.get("person"),
                    "direction": p.get("direction"),
                    "overdue_count": p.get("overdueCount"),
                    "currency": p.get("currency"),
                }
                for p in _overdue_plans(d)
            ]
        },
        credit=True,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ActualUIConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities(ActualUIBinarySensor(coordinator, description) for description in BINARY_SENSORS)

    added = False

    @callback
    def _add_credit() -> None:
        """Add the cheque and installment sensors once the server is known to track them."""
        nonlocal added
        if added or coordinator.data is None or not coordinator.data.has_credit:
            return
        added = True
        async_add_entities(ActualUIBinarySensor(coordinator, description) for description in CREDIT_BINARY_SENSORS)

    _add_credit()
    entry.async_on_unload(coordinator.async_add_listener(_add_credit))


class ActualUIBinarySensor(ActualUIEntity, BinarySensorEntity):
    entity_description: ActualUIBinarySensorDescription

    def __init__(self, coordinator: ActualUICoordinator, description: ActualUIBinarySensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        if self.entity_description.credit and not self.coordinator.data.has_credit:
            return False
        return super().available

    @property
    def is_on(self) -> bool:
        return self.entity_description.is_on_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator.data, language_for(self.hass.config.language))
