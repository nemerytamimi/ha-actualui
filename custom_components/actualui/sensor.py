"""Sensors for the ActualUI dashboard: net worth, this month, budget, salary, alerts, accounts, goals and debts."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .alerts import alert_message, language_for
from .coordinator import ActualUIConfigEntry, ActualUICoordinator, ActualUIData
from .entity import ActualUIEntity

PARALLEL_UPDATES = 0

SALARY_STATES = ["received", "late", "pending", "not_configured"]


# ---------------------------------------------------------------------- value helpers
def _num(value: Any) -> float | None:
    return round(float(value), 2) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _ov(data: ActualUIData, *path: str) -> Any:
    value: Any = data.overview
    for key in path:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def _month_start(data: ActualUIData) -> datetime | None:
    month = data.overview.get("month")
    try:
        year, mon = str(month).split("-")[:2]
        return dt_util.start_of_local_day(date(int(year), int(mon), 1))
    except (ValueError, TypeError):
        return None


def _parse_date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    return dt_util.parse_date(value[:10])


# ---------------------------------------------------------------------- attribute helpers
def _assets_attrs(data: ActualUIData) -> dict[str, Any]:
    a = _ov(data, "balanceSheet", "assets") or {}
    return {
        "cash": a.get("cash"),
        "savings_accounts": a.get("savings"),
        "goals": a.get("goals"),
        "investments": a.get("investments"),
        "owed_to_me": a.get("receivables"),
        "rosca_payouts_to_come": a.get("roscaReceivable"),
    }


def _liabilities_attrs(data: ActualUIData) -> dict[str, Any]:
    li = _ov(data, "balanceSheet", "liabilities") or {}
    return {
        "debts": li.get("debts"),
        "rosca_installments_left": li.get("roscaRemaining"),
        "unpaid_monthly_payments": li.get("unpaidFixed"),
        "negative_accounts": li.get("negativeAccounts"),
    }


def _net_worth_attrs(data: ActualUIData, _lang: str) -> dict[str, Any]:
    return {
        "assets": data.overview.get("assets"),
        "liabilities": data.overview.get("liabilities"),
        **{f"assets_{k}": v for k, v in _assets_attrs(data).items()},
        **{f"liabilities_{k}": v for k, v in _liabilities_attrs(data).items()},
    }


def _debt_item(d: dict[str, Any]) -> dict[str, Any]:
    return {
        "person": d.get("person"),
        "amount": d.get("amount"),
        "currency": d.get("currency"),
        "amount_base": abs(d.get("balanceBase") or 0),
        "due_date": d.get("dueDate"),
        "overdue": d.get("overdue"),
    }


def _debts_attrs(direction: str) -> Callable[[ActualUIData, str], dict[str, Any]]:
    def attrs(data: ActualUIData, _lang: str) -> dict[str, Any]:
        return {"debts": [_debt_item(d) for d in data.debts.values() if d.get("direction") == direction]}

    return attrs


def _obligation_item(o: dict[str, Any]) -> dict[str, Any]:
    item = {
        "type": o.get("type"),
        "name": o.get("name"),
        "amount": o.get("amount"),
        "currency": o.get("currency"),
        "amount_base": o.get("amountBase"),
        "due_date": o.get("dueDate"),
        "done": o.get("done"),
        "overdue": o.get("overdue"),
    }
    if o.get("skipped"):
        item["skipped"] = True
    return item


def _open_obligations(data: ActualUIData) -> list[dict[str, Any]]:
    """Payments still to make this month (a جمعية payout is money coming in, not a payment)."""
    return [o for o in data.overview.get("obligations") or [] if not o.get("done") and o.get("type") != "rosca_payout"]


def _next_payment(data: ActualUIData) -> dict[str, Any] | None:
    items = sorted(_open_obligations(data), key=lambda o: str(o.get("dueDate") or ""))
    return items[0] if items else None


def _salary_state(data: ActualUIData) -> str:
    s = data.overview.get("salary") or {}
    if s.get("received"):
        return "received"
    if s.get("late"):
        return "late"
    if not s.get("configured"):
        return "not_configured"
    return "pending"


def _salary_attrs(data: ActualUIData, _lang: str) -> dict[str, Any]:
    s = data.overview.get("salary") or {}
    return {
        "salary_month": s.get("month"),
        "received": s.get("received"),
        "amount": s.get("amount"),
        "currency": s.get("currency"),
        "date": s.get("date"),
        "account": s.get("accountName"),
        "days_early": s.get("daysEarly"),
        "expected_amount": s.get("expectedAmount"),
        "expected_currency": s.get("expectedCurrency"),
        "expected_date": s.get("expectedDate"),
    }


def _salary_plan_attrs(data: ActualUIData, _lang: str) -> dict[str, Any]:
    p = data.overview.get("salaryPlan") or {}
    return {
        "salary": p.get("salary"),
        "salary_received": p.get("salaryReceived"),
        "living_costs": p.get("living"),
        "other_saving_and_obligations": p.get("otherObligations"),
        "monthly_payments_paid": p.get("scheduledPaid"),
        "still_due_this_month": p.get("duesRemaining"),
    }


def _alerts_attrs(data: ActualUIData, lang: str) -> dict[str, Any]:
    base = data.base_currency
    return {
        "alerts": [
            {"code": a.get("code"), "severity": a.get("severity"), "message": alert_message(a, lang, base)}
            for a in data.overview.get("alerts") or []
        ]
    }


def _living_attrs(data: ActualUIData, _lang: str) -> dict[str, Any]:
    cur, prev = data.overview.get("livingSpending"), data.overview.get("prevLivingSpending")
    change = (
        round((cur - prev) / prev * 100)
        if isinstance(cur, (int, float)) and isinstance(prev, (int, float)) and prev > 0
        else None
    )
    return {"previous_month": prev, "change_vs_previous_month_pct": change}


def _budget_attrs(data: ActualUIData, _lang: str) -> dict[str, Any]:
    return {
        "categories": [
            {
                "name": c.get("name"),
                "budgeted": c.get("budgeted"),
                "spent": c.get("spent"),
                "remaining": c.get("remaining"),
            }
            for c in _ov(data, "budget", "categories") or []
        ]
    }


def _overspent_attrs(data: ActualUIData, _lang: str) -> dict[str, Any]:
    return {
        "categories": [
            {"name": c.get("name"), "over_by": _num(-(c.get("balance") or 0))}
            for c in _ov(data, "budget", "overspent") or []
        ]
    }


def _top_categories(data: ActualUIData) -> list[dict[str, Any]]:
    return [c for c in data.overview.get("topCategories") or [] if (c.get("amount") or 0) > 0]


def _top_category_attrs(data: ActualUIData, _lang: str) -> dict[str, Any]:
    cats = _top_categories(data)
    return {
        "categories": [{"name": c.get("name"), "amount": c.get("amount")} for c in cats],
        "total": _num(sum(c.get("amount") or 0 for c in cats)),
        "currency": data.base_currency,
    }


def _past_months(data: ActualUIData) -> list[dict[str, Any]]:
    current = data.overview.get("month")
    return [m for m in data.trend if m.get("month") != current]


def _average_living(data: ActualUIData) -> float | None:
    months = _past_months(data)
    if not months:
        return None
    return _num(sum(m.get("living") or 0 for m in months) / len(months))


def _trend_attrs(data: ActualUIData, _lang: str) -> dict[str, Any]:
    return {
        "months": [
            {
                "month": m.get("month"),
                "income": m.get("income"),
                "living": m.get("living"),
                "obligations": m.get("obligations"),
                "net": m.get("net"),
            }
            for m in data.trend
        ]
    }


def _rate(data: ActualUIData) -> float | None:
    per_usd = _ov(data, "rates", "perUsd") or {}
    value = per_usd.get(data.base_currency)
    return round(float(value), 4) if isinstance(value, (int, float)) else None


def _rate_attrs(data: ActualUIData, _lang: str) -> dict[str, Any]:
    rates = data.overview.get("rates") or {}
    return {
        "source": rates.get("source"),
        "updated_at": rates.get("updatedAt"),
        "overridden": rates.get("overridden"),
        "per_usd": rates.get("perUsd"),
        "last_exchange": rates.get("lastExchangeRate"),
    }


# ---------------------------------------------------------------------- descriptions
@dataclass(frozen=True, kw_only=True)
class ActualUISensorDescription(SensorEntityDescription):
    """A sensor fed from the dashboard overview."""

    value_fn: Callable[[ActualUIData], Any]
    attrs_fn: Callable[[ActualUIData, str], dict[str, Any]] | None = None
    # money in the budget's base currency
    money: bool = False
    # a month-to-date total that starts again each month
    monthly: bool = False
    unit_fn: Callable[[ActualUIData], str | None] | None = None


def _money(key: str, value_fn: Callable[[ActualUIData], Any], **kwargs: Any) -> ActualUISensorDescription:
    return ActualUISensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=2,
        money=True,
        value_fn=value_fn,
        **kwargs,
    )


SENSORS: tuple[ActualUISensorDescription, ...] = (
    # -- net worth (balance sheet)
    _money("net_worth", lambda d: _num(d.overview.get("netWorth")), attrs_fn=_net_worth_attrs),
    _money("assets", lambda d: _num(d.overview.get("assets")), attrs_fn=lambda d, _l: _assets_attrs(d)),
    _money("liabilities", lambda d: _num(d.overview.get("liabilities")), attrs_fn=lambda d, _l: _liabilities_attrs(d)),
    _money(
        "savings",
        lambda d: _num(d.overview.get("savingsActual")),
        attrs_fn=lambda d, _l: {
            "estimated": d.overview.get("savingsEstimated"),
            "savings_accounts": _ov(d, "balanceSheet", "assets", "savings"),
            "goals": _ov(d, "balanceSheet", "assets", "goals"),
        },
    ),
    _money(
        "savings_estimated", lambda d: _num(d.overview.get("savingsEstimated")), entity_registry_enabled_default=False
    ),
    _money("cash", lambda d: _num(_ov(d, "balanceSheet", "assets", "cash"))),
    _money("investments", lambda d: _num(d.overview.get("investmentsTotal"))),
    _money("goals_total", lambda d: _num(d.overview.get("goalsTotal"))),
    _money("owed_to_me", lambda d: _num(d.overview.get("debtsOwedToMe")), attrs_fn=_debts_attrs("owed_to_me")),
    _money("i_owe", lambda d: _num(d.overview.get("debtsIOwe")), attrs_fn=_debts_attrs("i_owe")),
    _money("rosca_position", lambda d: _num(d.overview.get("roscaPosition")), entity_registry_enabled_default=False),
    _money(
        "rosca_payouts_to_come",
        lambda d: _num(_ov(d, "balanceSheet", "assets", "roscaReceivable")),
        entity_registry_enabled_default=False,
    ),
    _money(
        "rosca_installments_left",
        lambda d: _num(_ov(d, "balanceSheet", "liabilities", "roscaRemaining")),
        entity_registry_enabled_default=False,
    ),
    _money(
        "unpaid_monthly_payments",
        lambda d: _num(_ov(d, "balanceSheet", "liabilities", "unpaidFixed")),
        entity_registry_enabled_default=False,
    ),
    _money(
        "negative_accounts",
        lambda d: _num(_ov(d, "balanceSheet", "liabilities", "negativeAccounts")),
        entity_registry_enabled_default=False,
    ),
    # -- this month
    _money("income", lambda d: _num(d.overview.get("income")), monthly=True),
    _money("living_costs", lambda d: _num(d.overview.get("livingSpending")), monthly=True, attrs_fn=_living_attrs),
    _money("obligations_and_saving", lambda d: _num(d.overview.get("obligationsSpending")), monthly=True),
    _money("net_this_month", lambda d: _num(d.overview.get("net")), monthly=True),
    _money("salary_left", lambda d: _num(d.overview.get("remainingAfterObligations")), attrs_fn=_salary_plan_attrs),
    _money("still_due_this_month", lambda d: _num(_ov(d, "salaryPlan", "duesRemaining"))),
    _money("expected_income", lambda d: _num(d.overview.get("expectedIncome"))),
    _money(
        "rosca_installments_this_month",
        lambda d: _num(d.overview.get("monthlyRoscaInstallments")),
        entity_registry_enabled_default=False,
    ),
    _money("average_living_costs", _average_living, attrs_fn=_trend_attrs),
    # -- envelope budget
    _money("to_budget", lambda d: _num(_ov(d, "budget", "toBudget"))),
    _money("budgeted", lambda d: _num(_ov(d, "budget", "budgeted"))),
    _money("budget_spent", lambda d: _num(_ov(d, "budget", "spent"))),
    _money("budget_remaining", lambda d: _num(_ov(d, "budget", "remaining")), attrs_fn=_budget_attrs),
    ActualUISensorDescription(
        key="overspent_categories",
        translation_key="overspent_categories",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(_ov(d, "budget", "overspent") or []),
        attrs_fn=_overspent_attrs,
    ),
    # -- salary
    ActualUISensorDescription(
        key="salary",
        translation_key="salary",
        device_class=SensorDeviceClass.ENUM,
        options=SALARY_STATES,
        value_fn=_salary_state,
        attrs_fn=_salary_attrs,
    ),
    # -- dues and alerts
    ActualUISensorDescription(
        key="payments_due",
        translation_key="payments_due",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(_open_obligations(d)),
        attrs_fn=lambda d, _l: {"items": [_obligation_item(o) for o in d.overview.get("obligations") or []]},
    ),
    ActualUISensorDescription(
        key="next_payment",
        translation_key="next_payment",
        device_class=SensorDeviceClass.DATE,
        value_fn=lambda d: _parse_date((_next_payment(d) or {}).get("dueDate")),
        attrs_fn=lambda d, _l: _obligation_item(o) if (o := _next_payment(d)) else {},
    ),
    ActualUISensorDescription(
        key="alerts",
        translation_key="alerts",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(d.overview.get("alerts") or []),
        attrs_fn=_alerts_attrs,
    ),
    # -- spending
    ActualUISensorDescription(
        key="top_spending_category",
        translation_key="top_spending_category",
        value_fn=lambda d: cats[0].get("name") if (cats := _top_categories(d)) else None,
        attrs_fn=_top_category_attrs,
    ),
    # -- exchange rate
    ActualUISensorDescription(
        key="usd_rate",
        translation_key="usd_rate",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=3,
        value_fn=_rate,
        attrs_fn=_rate_attrs,
        unit_fn=lambda d: f"{d.base_currency}/USD" if d.base_currency else None,
    ),
    # -- diagnostics
    ActualUISensorDescription(
        key="last_sync",
        translation_key="last_sync",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: dt_util.parse_datetime(d.connection.get("lastSyncAt") or ""),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ActualUIConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the sensors; accounts, goals, debts and budget categories are added as they appear."""
    coordinator = entry.runtime_data.coordinator
    async_add_entities(ActualUISensor(coordinator, description) for description in SENSORS)

    known: set[str] = set()

    @callback
    def _add_items() -> None:
        data = coordinator.data
        if data is None:
            return
        new: list[SensorEntity] = []
        for item_id in data.accounts:
            if (key := f"account_{item_id}") not in known:
                known.add(key)
                new.append(AccountSensor(coordinator, item_id))
        for item_id in data.goals:
            if (key := f"goal_{item_id}") not in known:
                known.add(key)
                new.append(GoalSensor(coordinator, item_id))
        for item_id in data.debts:
            if (key := f"debt_{item_id}") not in known:
                known.add(key)
                new.append(DebtSensor(coordinator, item_id))
        for item_id in data.budget_categories:
            if (key := f"budget_category_{item_id}") not in known:
                known.add(key)
                new.append(BudgetCategorySensor(coordinator, item_id))
        if new:
            async_add_entities(new)

    _add_items()
    entry.async_on_unload(coordinator.async_add_listener(_add_items))


class ActualUISensor(ActualUIEntity, SensorEntity):
    """A dashboard figure."""

    entity_description: ActualUISensorDescription

    def __init__(self, coordinator: ActualUICoordinator, description: ActualUISensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def native_unit_of_measurement(self) -> str | None:
        if self.entity_description.money:
            return self.coordinator.data.base_currency or None
        if self.entity_description.unit_fn:
            return self.entity_description.unit_fn(self.coordinator.data)
        return self.entity_description.native_unit_of_measurement

    @property
    def last_reset(self) -> datetime | None:
        if self.entity_description.monthly:
            return _month_start(self.coordinator.data)
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        attrs: dict[str, Any] = {}
        if self.entity_description.monthly:
            attrs["month"] = self.coordinator.data.overview.get("month")
        if self.entity_description.attrs_fn:
            attrs.update(
                self.entity_description.attrs_fn(self.coordinator.data, language_for(self.hass.config.language))
            )
        return attrs or None


# ---------------------------------------------------------------------- per-item sensors
class _ItemSensor(ActualUIEntity, SensorEntity):
    """A sensor for one account, goal, debt or budget category."""

    _collection: str

    def __init__(self, coordinator: ActualUICoordinator, item_id: str, key: str) -> None:
        super().__init__(coordinator, key)
        self._item_id = item_id

    @property
    def _item(self) -> dict[str, Any]:
        return getattr(self.coordinator.data, self._collection).get(self._item_id) or {}

    @property
    def available(self) -> bool:
        return super().available and self._item_id in getattr(self.coordinator.data, self._collection)


ROLE_ICONS = {
    "spending": "mdi:wallet",
    "savings": "mdi:piggy-bank",
    "goal": "mdi:target",
    "debt": "mdi:account-cash",
    "rosca": "mdi:account-group",
    "investment": "mdi:chart-line",
}


class AccountSensor(_ItemSensor):
    """Balance of one account, in the account's own currency."""

    _collection = "accounts"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2
    _attr_translation_key = "account"

    def __init__(self, coordinator: ActualUICoordinator, item_id: str) -> None:
        super().__init__(coordinator, item_id, f"account_{item_id}")
        self._attr_translation_placeholders = {"name": str(self._item.get("name") or item_id)}

    @property
    def native_value(self) -> float | None:
        return _num(self._item.get("balance"))

    @property
    def native_unit_of_measurement(self) -> str | None:
        return self._item.get("currency") or self.coordinator.data.base_currency or None

    @property
    def icon(self) -> str | None:
        return ROLE_ICONS.get(str(self._item.get("role")), "mdi:bank")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        a = self._item
        return {
            "balance_in_base_currency": a.get("balanceBase"),
            "base_currency": self.coordinator.data.base_currency,
            "role": a.get("role"),
            "off_budget": a.get("offbudget"),
            "closed": a.get("closed"),
        }


class GoalSensor(_ItemSensor):
    """Progress of one savings goal (أهداف التحويش), in percent."""

    _collection = "goals"
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1
    _attr_translation_key = "goal"

    def __init__(self, coordinator: ActualUICoordinator, item_id: str) -> None:
        super().__init__(coordinator, item_id, f"goal_{item_id}")
        self._attr_translation_placeholders = {"name": str(self._item.get("name") or item_id)}

    @property
    def native_value(self) -> float | None:
        return _num(self._item.get("pct"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        g = self._item
        return {
            "balance": g.get("balance"),
            "target": g.get("target"),
            "remaining": g.get("remaining"),
            "currency": g.get("currency"),
            "target_date": g.get("targetDate"),
            "months_left": g.get("monthsLeft"),
            "monthly_needed": g.get("monthlyNeeded"),
            "average_monthly": g.get("avgMonthly"),
            "expected_month": g.get("etaMonth"),
        }


class DebtSensor(_ItemSensor):
    """One debt (ديون): above zero the person owes you, below zero you owe them."""

    _collection = "debts"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2
    _attr_translation_key = "debt"

    def __init__(self, coordinator: ActualUICoordinator, item_id: str) -> None:
        super().__init__(coordinator, item_id, f"debt_{item_id}")
        self._attr_translation_placeholders = {"name": str(self._item.get("person") or item_id)}

    @property
    def native_value(self) -> float | None:
        return _num(self._item.get("balance"))

    @property
    def native_unit_of_measurement(self) -> str | None:
        return self._item.get("currency") or self.coordinator.data.base_currency or None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self._item
        return {
            "direction": d.get("direction"),
            "amount": d.get("amount"),
            "balance_in_base_currency": d.get("balanceBase"),
            "due_date": d.get("dueDate"),
            "overdue": d.get("overdue"),
            "last_activity": d.get("lastActivity"),
        }


class BudgetCategorySensor(_ItemSensor):
    """What is left this month in one budget category that has an amount budgeted."""

    _collection = "budget_categories"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2
    _attr_translation_key = "budget_category"

    def __init__(self, coordinator: ActualUICoordinator, item_id: str) -> None:
        super().__init__(coordinator, item_id, f"budget_category_{item_id}")
        self._attr_translation_placeholders = {"name": str(self._item.get("name") or item_id)}

    @property
    def native_value(self) -> float | None:
        return _num(self._item.get("remaining"))

    @property
    def native_unit_of_measurement(self) -> str | None:
        return self.coordinator.data.base_currency or None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        c = self._item
        budgeted, spent = c.get("budgeted"), c.get("spent")
        used = (
            round(spent / budgeted * 100, 1)
            if isinstance(budgeted, (int, float)) and budgeted and isinstance(spent, (int, float))
            else None
        )
        return {
            "budgeted": budgeted,
            "spent": spent,
            "used_pct": used,
            "month": self.coordinator.data.overview.get("month"),
        }
