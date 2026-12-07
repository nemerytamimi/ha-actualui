"""Config flow for ActualUI: sign in with ActualUI credentials, then pick a budget."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_PASSWORD, CONF_SCAN_INTERVAL, CONF_URL, CONF_USERNAME, CONF_VERIFY_SSL
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from . import create_client
from .api import (
    ActualUIAuthError,
    ActualUIClient,
    ActualUIConnectionError,
    ActualUIError,
    ActualUIRateLimitError,
    ActualUIUser,
    normalize_url,
)
from .const import (
    CONF_BUDGET_ID,
    CONF_BUDGET_NAME,
    CONF_BUDGET_PASSWORD,
    CONF_REOPEN_BUDGET,
    CONF_TREND_MONTHS,
    CONF_USER_ID,
    DEFAULT_REOPEN_BUDGET,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DEFAULT_TREND_MONTHS,
    DOMAIN,
    MAX_SCAN_INTERVAL_MINUTES,
    MIN_SCAN_INTERVAL_MINUTES,
)

_LOGGER = logging.getLogger(__name__)

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
URL_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.URL))

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_URL): URL_SELECTOR,
        vol.Required(CONF_USERNAME): TextSelector(TextSelectorConfig(autocomplete="username")),
        vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
        vol.Required(CONF_VERIFY_SSL, default=True): BooleanSelector(),
    }
)


def _unique_id(url: str, user_id: int) -> str:
    return f"{url.lower()}#{user_id}"


def _budget_label(budget: Mapping[str, Any]) -> str:
    label = str(budget.get("name") or budget.get("groupId"))
    notes = []
    if budget.get("access") == "shared" and budget.get("ownerName"):
        notes.append(f"shared by {budget['ownerName']}")
    if budget.get("encrypted"):
        notes.append("encrypted")
    return f"{label} ({', '.join(notes)})" if notes else label


class ActualUIConfigFlow(ConfigFlow, domain=DOMAIN):
    """Sign in to ActualUI and choose the budget to show in Home Assistant."""

    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._client: ActualUIClient | None = None
        self._user: ActualUIUser | None = None
        self._budgets: list[dict[str, Any]] = []
        self._open_budget: str | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> ActualUIOptionsFlow:
        return ActualUIOptionsFlow()

    @callback
    def async_remove(self) -> None:
        """The flow ended: sign its temporary session out of ActualUI."""
        if self._client is not None and self._client.token:
            self.hass.async_create_background_task(self._client.logout(), "actualui config flow sign-out")

    # ------------------------------------------------------------------ helpers
    async def _async_sign_in(self, data: dict[str, Any]) -> dict[str, str]:
        """Sign in and load the budget list. Returns form errors (empty on success)."""
        if self._client is not None and self._client.token:
            await self._client.logout()
        self._client = create_client(self.hass, data)
        try:
            self._user = await self._client.login()
            status = await self._client.status()
            conn = status.get("connection") or {}
            if not conn.get("configured") or conn.get("state") == "error":
                return {"base": "not_connected"}
            self._open_budget = conn.get("budgetSyncId")
            self._budgets = await self._client.budgets()
        except ActualUIRateLimitError:
            return {"base": "too_many_attempts"}
        except ActualUIAuthError as err:
            return {"base": "account_disabled" if err.code == "disabled" else "invalid_auth"}
        except ActualUIConnectionError as err:
            return {"base": "not_actualui" if err.code == "not_actualui" else "cannot_connect"}
        except ActualUIError:
            _LOGGER.exception("ActualUI returned an error while signing in")
            return {"base": "unknown"}
        if not self._budgets:
            return {"base": "no_budgets"}
        self._data = dict(data)
        self._data[CONF_USER_ID] = self._user.id
        return {}

    # ------------------------------------------------------------------ setup
    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Server address and ActualUI credentials."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                url = normalize_url(user_input[CONF_URL])
            except ValueError:
                errors[CONF_URL] = "invalid_url"
            else:
                user_input = {**user_input, CONF_URL: url, CONF_USERNAME: user_input[CONF_USERNAME].strip()}
                errors = await self._async_sign_in(user_input)
                if not errors:
                    assert self._user is not None
                    await self.async_set_unique_id(_unique_id(url, self._user.id))
                    self._abort_if_unique_id_configured()
                    return await self.async_step_budget()

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, _without_password(user_input)),
            errors=errors,
        )

    async def async_step_budget(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick one of the budgets this user can open in ActualUI."""
        assert self._client is not None
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {"error": ""}
        budgets = {b["groupId"]: b for b in self._budgets}

        if user_input is not None:
            budget = budgets.get(user_input[CONF_BUDGET_ID])
            budget_password = (user_input.get(CONF_BUDGET_PASSWORD) or "").strip() or None
            if budget is None:
                errors[CONF_BUDGET_ID] = "budget_not_found"
            else:
                try:
                    if budget["groupId"] != self._open_budget:
                        await self._client.select_budget(budget["groupId"], budget_password)
                        self._open_budget = budget["groupId"]
                    overview = await self._client.overview()
                except ActualUIAuthError:
                    errors["base"] = "invalid_auth"
                except ActualUIConnectionError:
                    errors["base"] = "cannot_connect"
                except ActualUIError as err:
                    errors["base"] = "cannot_open_budget"
                    placeholders["error"] = str(err)
                else:
                    name = str(overview.get("budgetName") or budget.get("name") or budget["groupId"])
                    data = {
                        **self._data,
                        CONF_BUDGET_ID: budget["groupId"],
                        CONF_BUDGET_NAME: name,
                        CONF_BUDGET_PASSWORD: budget_password,
                    }
                    if self.source == SOURCE_RECONFIGURE:
                        return self.async_update_reload_and_abort(self._get_reconfigure_entry(), title=name, data=data)
                    return self.async_create_entry(title=name, data=data)

        current = self._open_budget if self._open_budget in budgets else None
        if self.source == SOURCE_RECONFIGURE:
            current = self._get_reconfigure_entry().data.get(CONF_BUDGET_ID, current)
        options = [SelectOptionDict(value=b["groupId"], label=_budget_label(b)) for b in self._budgets]
        fields: dict[Any, Any] = {
            vol.Required(
                CONF_BUDGET_ID, default=current if current in budgets else options[0]["value"]
            ): SelectSelector(SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)),
        }
        if any(b.get("encrypted") for b in self._budgets):
            fields[vol.Optional(CONF_BUDGET_PASSWORD)] = PASSWORD_SELECTOR
        return self.async_show_form(
            step_id="budget",
            data_schema=vol.Schema(fields),
            errors=errors,
            description_placeholders=placeholders,
        )

    # ------------------------------------------------------------------ reauth
    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """ActualUI rejected the saved password."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {
                **entry.data,
                CONF_USERNAME: user_input[CONF_USERNAME].strip(),
                CONF_PASSWORD: user_input[CONF_PASSWORD],
            }
            errors = await self._async_sign_in(data)
            if not errors:
                assert self._user is not None
                if self._user.id != entry.data.get(CONF_USER_ID):
                    return self.async_abort(reason="wrong_account")
                return self.async_update_reload_and_abort(entry, data={**entry.data, **self._data})

        schema = vol.Schema(
            {
                vol.Required(CONF_USERNAME, default=entry.data[CONF_USERNAME]): str,
                vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
            }
        )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=schema,
            errors=errors,
            description_placeholders={"url": entry.data[CONF_URL]},
        )

    # ------------------------------------------------------------------ reconfigure
    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Change the address, the password or the budget."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                url = normalize_url(user_input[CONF_URL])
            except ValueError:
                errors[CONF_URL] = "invalid_url"
            else:
                data = {
                    **entry.data,
                    CONF_URL: url,
                    CONF_USERNAME: user_input[CONF_USERNAME].strip(),
                    CONF_PASSWORD: user_input.get(CONF_PASSWORD) or entry.data[CONF_PASSWORD],
                    CONF_VERIFY_SSL: user_input[CONF_VERIFY_SSL],
                }
                errors = await self._async_sign_in(data)
                if not errors:
                    assert self._user is not None
                    if self._user.id != entry.data.get(CONF_USER_ID):
                        return self.async_abort(reason="wrong_account")
                    return await self.async_step_budget()

        schema = vol.Schema(
            {
                vol.Required(CONF_URL): URL_SELECTOR,
                vol.Required(CONF_USERNAME): str,
                vol.Optional(CONF_PASSWORD): PASSWORD_SELECTOR,
                vol.Required(CONF_VERIFY_SSL): BooleanSelector(),
            }
        )
        suggested = _without_password(user_input) or {
            CONF_URL: entry.data[CONF_URL],
            CONF_USERNAME: entry.data[CONF_USERNAME],
            CONF_VERIFY_SSL: entry.data.get(CONF_VERIFY_SSL, True),
        }
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
        )


class ActualUIOptionsFlow(OptionsFlow):
    """Polling interval, trend length, and whether to reopen the budget."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                data={
                    CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                    CONF_TREND_MONTHS: int(user_input[CONF_TREND_MONTHS]),
                    CONF_REOPEN_BUDGET: bool(user_input[CONF_REOPEN_BUDGET]),
                }
            )

        options = self.config_entry.options
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SCAN_INTERVAL, default=options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_MINUTES)
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_SCAN_INTERVAL_MINUTES,
                        max=MAX_SCAN_INTERVAL_MINUTES,
                        step=1,
                        mode=NumberSelectorMode.BOX,
                        unit_of_measurement="min",
                    )
                ),
                vol.Required(
                    CONF_TREND_MONTHS, default=options.get(CONF_TREND_MONTHS, DEFAULT_TREND_MONTHS)
                ): NumberSelector(NumberSelectorConfig(min=2, max=24, step=1, mode=NumberSelectorMode.BOX)),
                vol.Required(
                    CONF_REOPEN_BUDGET, default=options.get(CONF_REOPEN_BUDGET, DEFAULT_REOPEN_BUDGET)
                ): BooleanSelector(),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)


def _without_password(user_input: dict[str, Any] | None) -> dict[str, Any] | None:
    if user_input is None:
        return None
    return {k: v for k, v in user_input.items() if k != CONF_PASSWORD}
