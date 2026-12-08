"""Diagnostics for ActualUI, with credentials and personal details removed."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD, CONF_URL, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .const import CONF_BUDGET_PASSWORD
from .coordinator import ActualUIConfigEntry

TO_REDACT = {
    CONF_PASSWORD,
    CONF_USERNAME,
    CONF_URL,
    CONF_BUDGET_PASSWORD,
    "serverURL",
    "localServerURL",
    "person",
    "phone",
    "note",
    "notes",
    "recipient",
    "members",
    "accountName",
    "payeeName",
    "ownerName",
    "unique_id",
    "party",
    "endorsedTo",
    "number",
    "chequeNumber",
}
# installment plans are often named after the person or company
CREDIT_REDACT = TO_REDACT | {"name", "planName"}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ActualUIConfigEntry) -> dict[str, Any]:
    coordinator = entry.runtime_data.coordinator
    data = coordinator.data
    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "last_update_success": coordinator.last_update_success,
        "status": async_redact_data(data.status, TO_REDACT) if data else None,
        "overview": async_redact_data(data.overview, TO_REDACT) if data else None,
        "trend": data.trend if data else None,
        "installment_plans": async_redact_data(data.credit.plans, CREDIT_REDACT) if data and data.credit else None,
        "cheques": async_redact_data(data.credit.cheques, CREDIT_REDACT) if data and data.credit else None,
    }
