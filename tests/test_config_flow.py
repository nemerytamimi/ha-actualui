"""Config, reauth, reconfigure and options flows."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.actualui.api import (
    ActualUIAuthError,
    ActualUIConnectionError,
    ActualUIError,
    ActualUIRateLimitError,
    ActualUIUser,
)
from custom_components.actualui.const import (
    CONF_BUDGET_ID,
    CONF_BUDGET_NAME,
    CONF_BUDGET_PASSWORD,
    CONF_REOPEN_BUDGET,
    CONF_TREND_MONTHS,
    CONF_USER_ID,
    DOMAIN,
)
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_PASSWORD, CONF_SCAN_INTERVAL, CONF_URL, CONF_USERNAME, CONF_VERIFY_SSL
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .conftest import UNIQUE_ID, URL, load_json

USER_INPUT = {
    CONF_URL: "actualui.test:3000/",
    CONF_USERNAME: " demo ",
    CONF_PASSWORD: "demo-password",
    CONF_VERIFY_SSL: True,
}


async def _start(hass: HomeAssistant) -> dict:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return result


async def test_full_flow(hass: HomeAssistant, mock_client: MagicMock) -> None:
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "budget"
    # the encrypted budget in the list adds the encryption password field
    assert CONF_BUDGET_PASSWORD in result["data_schema"].schema

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_BUDGET_ID: "budget-main"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "ميزانيتي"
    assert result["result"].unique_id == UNIQUE_ID
    assert result["data"] == {
        CONF_URL: URL,
        CONF_USERNAME: "demo",
        CONF_PASSWORD: "demo-password",
        CONF_VERIFY_SSL: True,
        CONF_USER_ID: 7,
        CONF_BUDGET_ID: "budget-main",
        CONF_BUDGET_NAME: "ميزانيتي",
        CONF_BUDGET_PASSWORD: None,
    }
    # the budget was already open: nothing was switched in ActualUI
    mock_client.select_budget.assert_not_called()
    await hass.async_block_till_done()
    # the flow's own session is signed out
    mock_client.logout.assert_called()


async def test_pick_another_budget(hass: HomeAssistant, mock_client: MagicMock) -> None:
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    mock_client.overview.side_effect = lambda *a, **k: {**load_json("overview.json"), "budgetName": "Family"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_BUDGET_ID: "budget-family", CONF_BUDGET_PASSWORD: "secret"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Family"
    assert result["data"][CONF_BUDGET_ID] == "budget-family"
    assert result["data"][CONF_BUDGET_PASSWORD] == "secret"
    mock_client.select_budget.assert_awaited_once_with("budget-family", "secret")


async def test_budget_cannot_open(hass: HomeAssistant, mock_client: MagicMock) -> None:
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    mock_client.select_budget.side_effect = ActualUIError("wrong encryption password", code="invalid")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_BUDGET_ID: "budget-family"})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_open_budget"}
    assert "wrong encryption password" in result["description_placeholders"]["error"]

    mock_client.select_budget.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_BUDGET_ID: "budget-family", CONF_BUDGET_PASSWORD: "secret"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(
    ("side_effect", "error"),
    [
        (ActualUIAuthError("bad", code="invalid_login"), "invalid_auth"),
        (ActualUIAuthError("off", code="disabled"), "account_disabled"),
        (ActualUIRateLimitError("wait", code="blocked"), "too_many_attempts"),
        (ActualUIConnectionError("down", code="cannot_connect"), "cannot_connect"),
        (ActualUIConnectionError("html", code="not_actualui"), "not_actualui"),
        (ActualUIError("boom", code="internal"), "unknown"),
    ],
)
async def test_sign_in_errors(hass: HomeAssistant, mock_client: MagicMock, side_effect: Exception, error: str) -> None:
    result = await _start(hass)
    mock_client.login.side_effect = side_effect
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    mock_client.login.side_effect = None
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["step_id"] == "budget"


async def test_not_connected(hass: HomeAssistant, mock_client: MagicMock) -> None:
    result = await _start(hass)
    mock_client.status.side_effect = lambda: {"connection": {"configured": False, "state": "unconfigured"}}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["errors"] == {"base": "not_connected"}


async def test_no_budgets(hass: HomeAssistant, mock_client: MagicMock) -> None:
    result = await _start(hass)
    mock_client.budgets.side_effect = None
    mock_client.budgets.return_value = []
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["errors"] == {"base": "no_budgets"}


async def test_invalid_url(hass: HomeAssistant, mock_client: MagicMock) -> None:
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**USER_INPUT, CONF_URL: "ftp://x"})
    assert result["errors"] == {CONF_URL: "invalid_url"}
    mock_client.login.assert_not_called()


async def test_already_configured(hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry) -> None:
    config_entry.add_to_hass(hass)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth(hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"

    mock_client.login.side_effect = ActualUIAuthError("bad", code="invalid_login")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: "demo", CONF_PASSWORD: "x"}
    )
    assert result["errors"] == {"base": "invalid_auth"}

    mock_client.login.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: "demo", CONF_PASSWORD: "new-password"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data[CONF_PASSWORD] == "new-password"
    assert config_entry.data[CONF_BUDGET_ID] == "budget-main"


async def test_reauth_wrong_account(hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reauth_flow(hass)
    mock_client.login.return_value = ActualUIUser(id=99, username="other", display_name=None, role="user")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: "other", CONF_PASSWORD: "pw"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
    assert config_entry.data[CONF_USERNAME] == "demo"


async def test_reconfigure_switches_budget(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"

    # empty password keeps the saved one
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: "https://money.example.com", CONF_USERNAME: "demo", CONF_VERIFY_SSL: False}
    )
    assert result["step_id"] == "budget"
    mock_client.overview.side_effect = lambda *a, **k: {**load_json("overview.json"), "budgetName": "Family"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_BUDGET_ID: "budget-family", CONF_BUDGET_PASSWORD: "secret"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert config_entry.title == "Family"
    assert config_entry.data[CONF_URL] == "https://money.example.com"
    assert config_entry.data[CONF_VERIFY_SSL] is False
    assert config_entry.data[CONF_PASSWORD] == "demo-password"
    assert config_entry.data[CONF_BUDGET_ID] == "budget-family"
    assert config_entry.unique_id == UNIQUE_ID


async def test_options(hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry) -> None:
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SCAN_INTERVAL: 5.0, CONF_TREND_MONTHS: 12.0, CONF_REOPEN_BUDGET: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options == {CONF_SCAN_INTERVAL: 5, CONF_TREND_MONTHS: 12, CONF_REOPEN_BUDGET: True}
    await hass.async_block_till_done()
    coordinator = config_entry.runtime_data.coordinator
    assert coordinator.update_interval.total_seconds() == 300
    mock_client.monthly_trend.assert_awaited_with(12)
