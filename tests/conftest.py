"""Shared fixtures for the ActualUI tests."""

from __future__ import annotations

from collections.abc import Generator
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.actualui.api import ActualUIUser
from custom_components.actualui.const import (
    CONF_BUDGET_ID,
    CONF_BUDGET_NAME,
    CONF_BUDGET_PASSWORD,
    CONF_USER_ID,
    DOMAIN,
)
from homeassistant.const import CONF_PASSWORD, CONF_URL, CONF_USERNAME, CONF_VERIFY_SSL

FIXTURES = Path(__file__).parent / "fixtures"

URL = "http://actualui.test:3000"
UNIQUE_ID = f"{URL}#7"

# tools of an ActualUI server that tracks installment plans and cheques
TOOLS = ("get_overview", "monthly_trend", "list_installment_plans", "list_cheques")


def load_json(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> Generator[None]:
    yield


@pytest.fixture
def mock_client() -> Generator[MagicMock]:
    """An ActualUI client that answers with the fixture data."""
    client = MagicMock()
    client.token = "token-1"
    client.url = URL
    client.login = AsyncMock(return_value=ActualUIUser(id=7, username="demo", display_name="Demo", role="user"))
    client.status = AsyncMock(side_effect=lambda: load_json("status.json"))
    client.budgets = AsyncMock(side_effect=lambda: load_json("budgets.json"))
    client.overview = AsyncMock(side_effect=lambda *a, **k: load_json("overview.json"))
    client.monthly_trend = AsyncMock(side_effect=lambda *a, **k: load_json("trend.json"))
    client.tools = AsyncMock(return_value=set(TOOLS))
    client.installment_plans = AsyncMock(side_effect=lambda *a, **k: load_json("installment_plans.json"))
    client.pending_cheques = AsyncMock(side_effect=lambda *a, **k: load_json("cheques.json"))
    client.select_budget = AsyncMock(side_effect=lambda *a, **k: load_json("status.json"))
    client.sync = AsyncMock(return_value={})
    client.logout = AsyncMock()
    with patch("custom_components.actualui.ActualUIClient", return_value=client):
        yield client


@pytest.fixture
def config_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="ميزانيتي",
        unique_id=UNIQUE_ID,
        data={
            CONF_URL: URL,
            CONF_USERNAME: "demo",
            CONF_PASSWORD: "demo-password",
            CONF_VERIFY_SSL: True,
            CONF_USER_ID: 7,
            CONF_BUDGET_ID: "budget-main",
            CONF_BUDGET_NAME: "ميزانيتي",
            CONF_BUDGET_PASSWORD: None,
        },
    )
