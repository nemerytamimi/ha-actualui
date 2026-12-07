"""Setup, entities, and how the integration handles the open budget and sign-in problems."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.actualui.api import ActualUIAuthError, ActualUIConnectionError
from custom_components.actualui.const import CONF_REOPEN_BUDGET, DOMAIN, ISSUE_BUDGET_NOT_OPEN
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, issue_registry as ir

from .conftest import UNIQUE_ID, load_json


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _state(hass: HomeAssistant, platform: str, key: str):
    entity_id = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{UNIQUE_ID}_{key}")
    assert entity_id, f"no {platform} entity for {key}"
    return hass.states.get(entity_id)


def _other_budget_open() -> dict[str, Any]:
    status = load_json("status.json")
    status["connection"]["budgetSyncId"] = "budget-family"
    status["connection"]["budgetName"] = "Family"
    return status


async def test_dashboard_sensors(hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry) -> None:
    await _setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED

    net_worth = _state(hass, "sensor", "net_worth")
    assert float(net_worth.state) == 48250.5
    assert net_worth.attributes[ATTR_UNIT_OF_MEASUREMENT] == "ILS"
    assert net_worth.attributes["liabilities_debts"] == 2500

    assert float(_state(hass, "sensor", "income").state) == 12000
    living = _state(hass, "sensor", "living_costs")
    assert float(living.state) == 4200.75
    assert living.attributes["change_vs_previous_month_pct"] == 20
    assert living.attributes["month"] == "2026-12"
    assert float(_state(hass, "sensor", "salary_left").state) == 3749.25
    assert float(_state(hass, "sensor", "savings").state) == 28000
    assert float(_state(hass, "sensor", "to_budget").state) == 500
    assert float(_state(hass, "sensor", "budget_remaining").state) == 799.5
    assert _state(hass, "sensor", "overspent_categories").state == "1"
    assert float(_state(hass, "sensor", "average_living_costs").state) == 3780

    assert _state(hass, "sensor", "salary").state == "received"
    assert _state(hass, "sensor", "payments_due").state == "3"
    next_payment = _state(hass, "sensor", "next_payment")
    assert next_payment.state == "2026-12-05"
    assert next_payment.attributes["name"] == "إنترنت"
    assert _state(hass, "sensor", "top_spending_category").state == "طعام"

    rate = _state(hass, "sensor", "usd_rate")
    assert float(rate.state) == 3.65
    assert rate.attributes[ATTR_UNIT_OF_MEASUREMENT] == "ILS/USD"

    alerts = _state(hass, "sensor", "alerts")
    assert alerts.state == "4"
    messages = [a["message"] for a in alerts.attributes["alerts"]]
    assert messages[0] == "Monthly payment “إنترنت” (250 ILS) not confirmed yet — due 5 December 2026"
    assert messages[1] == "سامي is late repaying 821.92 USD (due 30 November 2026)"
    assert messages[3] == "500 ILS not yet budgeted"

    # disabled by default
    assert er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{UNIQUE_ID}_savings_estimated")
    assert _state(hass, "sensor", "savings_estimated") is None


async def test_binary_sensors(hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry) -> None:
    await _setup(hass, config_entry)
    assert _state(hass, "binary_sensor", "salary_received").state == STATE_ON
    assert _state(hass, "binary_sensor", "salary_late").state == STATE_OFF
    overdue = _state(hass, "binary_sensor", "overdue_payments")
    assert overdue.state == STATE_ON
    assert [p["name"] for p in overdue.attributes["payments"]] == ["إنترنت"]
    assert _state(hass, "binary_sensor", "over_budget").state == STATE_ON
    attention = _state(hass, "binary_sensor", "needs_attention")
    assert attention.state == STATE_ON
    assert len(attention.attributes["alerts"]) == 3


async def test_item_sensors(hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry) -> None:
    await _setup(hass, config_entry)
    usd = _state(hass, "sensor", "account_acc-usd")
    assert float(usd.state) == 5479.45
    assert usd.attributes[ATTR_UNIT_OF_MEASUREMENT] == "USD"
    assert usd.attributes["balance_in_base_currency"] == 20000

    goal = _state(hass, "sensor", "goal_1")
    assert float(goal.state) == 20
    assert goal.attributes["target"] == 40000
    # archived goals are left out
    assert er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{UNIQUE_ID}_goal_2") is None

    debt = _state(hass, "sensor", "debt_2")
    assert float(debt.state) == 821.92
    assert debt.attributes["direction"] == "owed_to_me"
    assert "phone" not in debt.attributes

    fuel = _state(hass, "sensor", "budget_category_cat-fuel")
    assert float(fuel.state) == -100
    assert fuel.attributes["used_pct"] == 112.5


async def test_new_account_appears(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    await _setup(hass, config_entry)
    overview = load_json("overview.json")
    overview["accounts"].append(
        {
            "id": "acc-new",
            "name": "محفظة",
            "offbudget": False,
            "closed": False,
            "currency": "ILS",
            "role": "spending",
            "balance": 50,
            "balanceBase": 50,
        }
    )
    overview["accounts"] = [a for a in overview["accounts"] if a["id"] != "acc-bank"]
    mock_client.overview.side_effect = lambda *a, **k: overview
    freezer.tick(timedelta(minutes=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert float(_state(hass, "sensor", "account_acc-new").state) == 50
    assert _state(hass, "sensor", "account_acc-bank").state == STATE_UNAVAILABLE


async def test_other_budget_open_raises_issue(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    mock_client.status.side_effect = _other_budget_open
    await _setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    mock_client.select_budget.assert_not_called()
    mock_client.overview.assert_not_called()
    issue = ir.async_get(hass).async_get_issue(DOMAIN, f"{ISSUE_BUDGET_NOT_OPEN}_{config_entry.entry_id}")
    assert issue is not None
    assert issue.translation_placeholders["open_budget"] == "Family"


async def test_other_budget_open_reopens_when_allowed(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    statuses = [_other_budget_open(), load_json("status.json")]
    mock_client.status.side_effect = lambda: statuses.pop(0) if statuses else load_json("status.json")
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(config_entry, options={CONF_REOPEN_BUDGET: True})
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED
    mock_client.select_budget.assert_awaited_once_with("budget-main", None)
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"{ISSUE_BUDGET_NOT_OPEN}_{config_entry.entry_id}") is None


async def test_nothing_open_opens_the_budget(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    status = load_json("status.json")
    status["connection"]["budgetSyncId"] = None
    statuses = [status]
    mock_client.status.side_effect = lambda: statuses.pop(0) if statuses else load_json("status.json")
    await _setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED
    mock_client.select_budget.assert_awaited_once()


async def test_auth_failure_starts_reauth(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    mock_client.status.side_effect = ActualUIAuthError("bad", code="invalid_login")
    await _setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert any(f["context"]["source"] == SOURCE_REAUTH for f in flows)


async def test_connection_error_retries(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    mock_client.status.side_effect = ActualUIConnectionError("down", code="cannot_connect")
    await _setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_unavailable_after_failed_update(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    await _setup(hass, config_entry)
    mock_client.status.side_effect = ActualUIConnectionError("down", code="cannot_connect")
    freezer.tick(timedelta(minutes=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _state(hass, "sensor", "net_worth").state == STATE_UNAVAILABLE


async def test_sync_button(hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry) -> None:
    await _setup(hass, config_entry)
    entity_id = er.async_get(hass).async_get_entity_id("button", DOMAIN, f"{UNIQUE_ID}_sync")
    await hass.services.async_call("button", "press", {"entity_id": entity_id}, blocking=True)
    mock_client.sync.assert_awaited_once()


async def test_remove_signs_out(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry, hass_storage: dict[str, Any]
) -> None:
    # no saved session yet: the first call signs in, and the session is saved for the next start
    mock_client.token = None

    def status() -> dict[str, Any]:
        mock_client.token = "token-1"
        return load_json("status.json")

    mock_client.status.side_effect = status
    await _setup(hass, config_entry)
    assert hass_storage[f"{DOMAIN}.{config_entry.entry_id}"]["data"] == {"token": "token-1"}
    assert await hass.config_entries.async_remove(config_entry.entry_id)
    await hass.async_block_till_done()
    mock_client.logout.assert_awaited()


async def test_arabic_alerts(hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry) -> None:
    hass.config.language = "ar"
    await _setup(hass, config_entry)
    messages = [a["message"] for a in _state(hass, "sensor", "alerts").attributes["alerts"]]
    assert messages[2] == "تجاوزت ميزانية «وقود» بمبلغ 100 ILS"
