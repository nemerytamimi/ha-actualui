"""Installment plans (أقساط) and cheques (شيكات), and servers that don't have them yet."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.actualui.alerts import alert_message
from custom_components.actualui.api import ActualUIError
from custom_components.actualui.const import DOMAIN
from custom_components.actualui.diagnostics import async_get_config_entry_diagnostics
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .conftest import TOOLS, UNIQUE_ID, load_json
from .test_init import _setup, _state

OLD_SERVER_TOOLS = {"get_overview", "monthly_trend"}


def _entity_id(hass: HomeAssistant, platform: str, key: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{UNIQUE_ID}_{key}")


async def _refresh(hass: HomeAssistant, freezer: FrozenDateTimeFactory, minutes: int = 11) -> None:
    freezer.tick(timedelta(minutes=minutes))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_plan_sensors(hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry) -> None:
    await _setup(hass, config_entry)

    i_owe = _state(hass, "sensor", "installments_i_owe")
    assert float(i_owe.state) == 1900
    assert i_owe.attributes[ATTR_UNIT_OF_MEASUREMENT] == "ILS"
    assert i_owe.attributes["due_this_month"] == 0
    [gym] = i_owe.attributes["plans"]
    assert gym["name"] == "اشتراك الجيم"
    assert gym["covered_by_cheques"] == 1900
    assert gym["next_due_date"] == "2027-01-08"
    assert gym["next_cheque_number"] == "000231"

    owed = _state(hass, "sensor", "installments_owed_to_me")
    assert float(owed.state) == 1500
    assert [p["person"] for p in owed.attributes["plans"]] == ["خالد"]

    # Khaled's overdue installment comes before the gym's first cheque
    nxt = _state(hass, "sensor", "next_installment")
    assert nxt.state == "2026-11-15"
    assert nxt.attributes["plan"] == "سلفة خالد"
    assert nxt.attributes["status"] == "overdue"
    assert nxt.attributes["direction"] == "owed_to_me"

    plan = _state(hass, "sensor", "plan_1")
    assert float(plan.state) == 1900
    assert plan.attributes[ATTR_UNIT_OF_MEASUREMENT] == "ILS"
    assert plan.attributes["total"] == 2400
    assert plan.attributes["down_payment"] == 500
    assert [i["cheque_number"] for i in plan.attributes["installments"]] == ["000231", "000232"]
    assert float(_state(hass, "sensor", "plan_2").state) == 1500
    # archived plans are left out
    assert _entity_id(hass, "sensor", "plan_3") is None

    overdue = _state(hass, "binary_sensor", "overdue_installments")
    assert overdue.state == STATE_ON
    assert [p["name"] for p in overdue.attributes["plans"]] == ["سلفة خالد"]


async def test_cheque_sensors(hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry) -> None:
    await _setup(hass, config_entry)
    mock_client.pending_cheques.assert_awaited()

    to_clear = _state(hass, "sensor", "cheques_to_clear")
    assert float(to_clear.state) == 2900
    assert [c["number"] for c in to_clear.attributes["cheques"]] == ["000231", "000232", "000240"]
    assert to_clear.attributes["cheques"][2]["purpose"] == "loan"
    assert to_clear.attributes["cheques"][2]["due_date"] == "2027-03-10"

    to_collect = _state(hass, "sensor", "cheques_to_collect")
    assert float(to_collect.state) == 1000
    assert [c["party"] for c in to_collect.attributes["cheques"]] == ["سامي"]

    nxt = _state(hass, "sensor", "next_cheque")
    assert nxt.state == "2026-12-10"
    assert nxt.attributes["direction"] == "received"

    soon = _state(hass, "binary_sensor", "cheque_due_soon")
    assert soon.state == STATE_ON
    assert [c["party"] for c in soon.attributes["cheques"]] == ["سامي"]


async def test_cheques_cleared(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    await _setup(hass, config_entry)
    cheques = load_json("cheques.json")
    cheques["cheques"] = [c for c in cheques["cheques"] if c["direction"] == "issued"]
    cheques["receivedPendingBase"] = 0
    mock_client.pending_cheques.side_effect = lambda *a, **k: cheques
    await _refresh(hass, freezer)

    assert float(_state(hass, "sensor", "cheques_to_collect").state) == 0
    assert _state(hass, "sensor", "next_cheque").state == "2027-01-08"
    assert _state(hass, "binary_sensor", "cheque_due_soon").state == STATE_OFF


async def test_old_server_has_no_credit_entities(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    mock_client.tools.return_value = OLD_SERVER_TOOLS
    await _setup(hass, config_entry)
    assert float(_state(hass, "sensor", "net_worth").state) == 48250.5
    for platform, key in (
        ("sensor", "installments_i_owe"),
        ("sensor", "cheques_to_clear"),
        ("sensor", "plan_1"),
        ("binary_sensor", "cheque_due_soon"),
        ("binary_sensor", "overdue_installments"),
    ):
        assert _entity_id(hass, platform, key) is None, key
    mock_client.installment_plans.assert_not_called()
    mock_client.pending_cheques.assert_not_called()


async def test_credit_appears_after_server_update(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    mock_client.tools.return_value = OLD_SERVER_TOOLS
    await _setup(hass, config_entry)
    assert _entity_id(hass, "sensor", "installments_i_owe") is None

    mock_client.tools.return_value = set(TOOLS)
    # the tool list is checked again only after an hour
    await _refresh(hass, freezer)
    assert _entity_id(hass, "sensor", "installments_i_owe") is None
    assert mock_client.tools.await_count == 1

    await _refresh(hass, freezer, minutes=61)
    assert float(_state(hass, "sensor", "installments_i_owe").state) == 1900
    assert float(_state(hass, "sensor", "plan_1").state) == 1900
    assert _state(hass, "binary_sensor", "cheque_due_soon").state == STATE_ON


async def test_credit_error_keeps_last_values(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    await _setup(hass, config_entry)
    mock_client.pending_cheques.side_effect = ActualUIError("boom", code="internal", status=500)
    living = load_json("overview.json")
    living["livingSpending"] = 5000
    mock_client.overview.side_effect = lambda *a, **k: living
    await _refresh(hass, freezer)

    # the rest of the dashboard updates; cheques keep their last values
    assert float(_state(hass, "sensor", "living_costs").state) == 5000
    assert float(_state(hass, "sensor", "cheques_to_clear").state) == 2900


async def test_incoming_dues_are_not_payments(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    overview = load_json("overview.json")
    overview["obligations"] += [
        {
            "type": "installment",
            "refId": 2,
            "name": "سلفة خالد",
            "amount": 500,
            "currency": "ILS",
            "amountBase": 500,
            "dueDate": "2026-12-01",
            "done": False,
            "overdue": True,
            "incoming": True,
            "seq": 3,
        },
        {
            "type": "cheque",
            "refId": 5,
            "name": "الجيم",
            "amount": 1000,
            "currency": "ILS",
            "amountBase": 1000,
            "dueDate": "2026-12-03",
            "done": False,
            "overdue": False,
            "chequeNumber": "000231",
        },
    ]
    overview["balanceSheet"]["assets"]["cheques"] = 1000
    overview["balanceSheet"]["liabilities"]["cheques"] = 1000
    mock_client.overview.side_effect = lambda *a, **k: overview
    await _setup(hass, config_entry)

    due = _state(hass, "sensor", "payments_due")
    assert due.state == "4"  # the cheque, not Khaled's installment coming in
    cheque = next(i for i in due.attributes["items"] if i["type"] == "cheque")
    assert cheque["cheque_number"] == "000231"
    assert next(i for i in due.attributes["items"] if i["type"] == "installment")["incoming"] is True
    assert _state(hass, "sensor", "next_payment").attributes["name"] == "الجيم"
    assert [p["name"] for p in _state(hass, "binary_sensor", "overdue_payments").attributes["payments"]] == ["إنترنت"]

    net_worth = _state(hass, "sensor", "net_worth")
    assert net_worth.attributes["assets_cheques_to_collect"] == 1000
    assert net_worth.attributes["liabilities_cheques_to_clear"] == 1000


async def test_old_balance_sheet_has_no_cheque_attributes(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    assert "assets_cheques_to_collect" not in _state(hass, "sensor", "net_worth").attributes


def test_cheque_and_installment_alerts() -> None:
    due = {
        "code": "cheque_due",
        "severity": "warning",
        "params": {
            "party": "الجيم",
            "number": "000231",
            "amount": 1000,
            "currency": "ILS",
            "date": "2027-01-08",
            "days": 2,
            "direction": "issued",
        },
    }
    assert alert_message(due, "en", "ILS") == (
        "Cheque 000231 to الجيم (1,000 ILS) is due 8 January 2027 — make sure the bank balance covers it"
    )
    assert alert_message(due, "ar", "ILS") == (
        "شيك 000231 لـ الجيم (1,000 ILS) يستحق 8 يناير 2027 — تأكد أن الرصيد يكفي في البنك"
    )

    received = {
        "code": "cheque_overdue",
        "severity": "warning",
        "params": {"party": "سامي", "number": "", "amount": 50, "date": "2026-12-01", "direction": "received"},
    }
    assert alert_message(received, "en", "ILS") == (
        "Cheque from سامي (50 ILS) was due 1 December 2026 and is not collected yet"
    )

    late = {
        "code": "installment_overdue",
        "severity": "warning",
        "params": {
            "name": "سلفة خالد",
            "person": "خالد",
            "count": 1,
            "amount": 500,
            "currency": "ILS",
            "date": "2026-11-15",
            "direction": "owed_to_me",
        },
    }
    assert alert_message(late, "en", "ILS") == "خالد is late on “سلفة خالد” (500 ILS, due 15 November 2026)"
    assert alert_message(late, "ar", "ILS") == "تأخر خالد في قسط «سلفة خالد» (500 ILS، كان مستحقاً 15 نوفمبر 2026)"
    # the alert's own parameters are left as they were
    assert late["params"]["direction"] == "owed_to_me"
    assert received["params"]["number"] == ""


async def test_diagnostics_redact_cheques(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    diag = await async_get_config_entry_diagnostics(hass, config_entry)
    cheque = diag["cheques"]["cheques"][0]
    assert cheque["party"] == "**REDACTED**"
    assert cheque["number"] == "**REDACTED**"
    assert cheque["amount"] == 1000
    plan = diag["installment_plans"]["plans"][0]
    assert plan["name"] == "**REDACTED**"
    assert plan["person"] == "**REDACTED**"
    assert plan["remaining"] == 1900
