"""Polls ActualUI for the dashboard data of one budget."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    ActualUIAuthError,
    ActualUIBudgetError,
    ActualUIClient,
    ActualUIConnectionError,
    ActualUIError,
)
from .const import (
    CONF_BUDGET_ID,
    CONF_BUDGET_NAME,
    CONF_BUDGET_PASSWORD,
    CONF_REOPEN_BUDGET,
    CONF_TREND_MONTHS,
    DEFAULT_REOPEN_BUDGET,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DEFAULT_TREND_MONTHS,
    DOMAIN,
    ISSUE_BUDGET_NOT_OPEN,
)

_LOGGER = logging.getLogger(__name__)

type ActualUIConfigEntry = ConfigEntry[ActualUIRuntimeData]

# Installment plans and cheques came in a later ActualUI version; older servers don't have these tools.
CREDIT_TOOLS = ("list_installment_plans", "list_cheques")
# How often to look again whether the server has them (e.g. after ActualUI is updated).
TOOLS_RECHECK = timedelta(hours=1)


@dataclass(slots=True)
class ActualUICredit:
    """Installment plans and pending cheques, as returned by ActualUI."""

    plans: dict[str, Any]
    cheques: dict[str, Any]


@dataclass(slots=True)
class ActualUIData:
    """One snapshot of the budget, as the ActualUI dashboard shows it."""

    status: dict[str, Any]
    overview: dict[str, Any]
    trend: list[dict[str, Any]]
    accounts: dict[str, dict[str, Any]] = field(default_factory=dict)
    goals: dict[str, dict[str, Any]] = field(default_factory=dict)
    debts: dict[str, dict[str, Any]] = field(default_factory=dict)
    budget_categories: dict[str, dict[str, Any]] = field(default_factory=dict)
    # None when the ActualUI server has no installment plans and cheques (an older version)
    credit: ActualUICredit | None = None
    plans: dict[str, dict[str, Any]] = field(default_factory=dict)
    cheques: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def build(
        cls,
        status: dict[str, Any],
        overview: dict[str, Any],
        trend: dict[str, Any] | None,
        credit: ActualUICredit | None = None,
    ) -> ActualUIData:
        budget = overview.get("budget") or {}
        return cls(
            status=status,
            overview=overview,
            trend=list((trend or {}).get("months") or []),
            accounts={str(a["id"]): a for a in overview.get("accounts") or [] if a.get("id") is not None},
            goals={
                str(g["id"]): g
                for g in overview.get("goals") or []
                if g.get("id") is not None and not g.get("archived")
            },
            debts={str(d["id"]): d for d in overview.get("debts") or [] if d.get("id") is not None},
            budget_categories={str(c["categoryId"]): c for c in budget.get("categories") or [] if c.get("categoryId")},
            credit=credit,
            plans={
                str(p["id"]): p
                for p in (credit.plans.get("plans") if credit else None) or []
                if p.get("id") is not None and not p.get("archived")
            },
            cheques={
                str(c["id"]): c
                for c in (credit.cheques.get("cheques") if credit else None) or []
                if c.get("id") is not None and c.get("status") == "pending"
            },
        )

    @property
    def has_credit(self) -> bool:
        """The server tracks installment plans and cheques."""
        return self.credit is not None

    @property
    def connection(self) -> dict[str, Any]:
        return self.status.get("connection") or {}

    @property
    def base_currency(self) -> str:
        return str(self.overview.get("baseCurrency") or self.connection.get("baseCurrency") or "")

    @property
    def budget_name(self) -> str | None:
        return self.overview.get("budgetName") or self.connection.get("budgetName")


@dataclass(slots=True)
class ActualUIRuntimeData:
    """What the integration keeps for a config entry while it is loaded."""

    client: ActualUIClient
    coordinator: ActualUICoordinator


class ActualUICoordinator(DataUpdateCoordinator[ActualUIData]):
    """Fetches the overview and the monthly trend of the configured budget."""

    config_entry: ActualUIConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ActualUIConfigEntry,
        client: ActualUIClient,
        token_store: Store[dict[str, Any]],
    ) -> None:
        minutes = int(entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_MINUTES))
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.title}",
            update_interval=timedelta(minutes=minutes),
        )
        self.client = client
        self._token_store = token_store
        self._saved_token = client.token
        self._credit_supported: bool | None = None
        self._tools_checked_at: datetime | None = None

    @property
    def budget_id(self) -> str:
        return self.config_entry.data[CONF_BUDGET_ID]

    @property
    def budget_label(self) -> str:
        return self.config_entry.data.get(CONF_BUDGET_NAME) or self.config_entry.title

    @property
    def _issue_id(self) -> str:
        return f"{ISSUE_BUDGET_NOT_OPEN}_{self.config_entry.entry_id}"

    async def _async_update_data(self) -> ActualUIData:
        try:
            status = await self._ensure_budget_open()
            overview, trend = await asyncio.gather(
                self.client.overview(),
                self.client.monthly_trend(int(self.config_entry.options.get(CONF_TREND_MONTHS, DEFAULT_TREND_MONTHS))),
            )
            credit = await self._fetch_credit()
        except ActualUIAuthError as err:
            raise ConfigEntryAuthFailed(f"ActualUI rejected the sign-in: {err}") from err
        except ActualUIBudgetError as err:
            raise UpdateFailed(
                f"The budget “{self.budget_label}” is no longer available to this ActualUI user: {err}"
            ) from err
        except ActualUIError as err:
            raise UpdateFailed(f"Error talking to ActualUI: {err}") from err
        finally:
            await self._save_token()
        return ActualUIData.build(status, overview, trend, credit)

    async def _fetch_credit(self) -> ActualUICredit | None:
        """Installment plans and pending cheques, when the server has them.

        A failure here keeps the last values instead of failing the whole update,
        unless ActualUI can't be reached or the sign-in is rejected.
        """
        if not await self._credit_available():
            return None
        try:
            plans, cheques = await asyncio.gather(self.client.installment_plans(), self.client.pending_cheques())
        except (ActualUIAuthError, ActualUIConnectionError, ActualUIBudgetError):
            raise
        except ActualUIError as err:
            _LOGGER.warning("Could not read installment plans and cheques from ActualUI: %s", err)
            return self.data.credit if self.data else None
        return ActualUICredit(plans=plans or {}, cheques=cheques or {})

    async def _credit_available(self) -> bool:
        now = dt_util.utcnow()
        if self._tools_checked_at is not None and now - self._tools_checked_at < TOOLS_RECHECK:
            return bool(self._credit_supported)
        try:
            names = await self.client.tools()
        except (ActualUIAuthError, ActualUIConnectionError):
            raise
        except ActualUIError as err:
            _LOGGER.debug("Could not list ActualUI's tools: %s", err)
        else:
            supported = all(name in names for name in CREDIT_TOOLS)
            if supported != self._credit_supported:
                _LOGGER.info(
                    "This ActualUI server %s installment plans and cheques",
                    "tracks" if supported else "does not track (update ActualUI to get them)",
                )
            self._credit_supported = supported
        self._tools_checked_at = now
        return bool(self._credit_supported)

    async def _ensure_budget_open(self) -> dict[str, Any]:
        """Make sure ActualUI has this entry's budget open before reading it.

        ActualUI keeps one open budget per user, shared by the web app and every
        other client. When the user has another budget open, the budget is opened
        again only if the user allowed it in the options (or nothing is open).
        """
        status = await self.client.status()
        conn = status.get("connection") or {}
        if conn.get("state") == "error":
            raise UpdateFailed(f"ActualUI cannot use its Actual server: {conn.get('error') or 'unknown error'}")
        if not conn.get("configured"):
            raise UpdateFailed("This ActualUI user is not connected to an Actual server")

        open_id = conn.get("budgetSyncId")
        if open_id == self.budget_id:
            ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
            return status

        reopen = self.config_entry.options.get(CONF_REOPEN_BUDGET, DEFAULT_REOPEN_BUDGET)
        if open_id and not reopen:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                self._issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_BUDGET_NOT_OPEN,
                translation_placeholders={
                    "budget": self.budget_label,
                    "open_budget": str(conn.get("budgetName") or open_id),
                    "entry_title": self.config_entry.title,
                },
            )
            raise UpdateFailed(
                f"ActualUI has the budget “{conn.get('budgetName') or open_id}” open, not “{self.budget_label}”. "
                "Open it again in ActualUI, or allow reopening it in the integration options"
            )

        _LOGGER.info("Opening the budget “%s” in ActualUI", self.budget_label)
        await self.client.select_budget(self.budget_id, self.config_entry.data.get(CONF_BUDGET_PASSWORD))
        status = await self.client.status()
        conn = status.get("connection") or {}
        if conn.get("budgetSyncId") != self.budget_id:
            raise UpdateFailed(
                f"ActualUI could not open the budget “{self.budget_label}”: {conn.get('error') or 'unknown error'}"
            )
        ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
        return status

    async def _save_token(self) -> None:
        """Keep the session across restarts, so each restart does not add a signed-in device."""
        token = self.client.token
        if token and token != self._saved_token:
            self._saved_token = token
            await self._token_store.async_save({"token": token})
