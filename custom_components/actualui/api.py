"""Async client for the ActualUI web API (the app's own REST API).

ActualUI signs users in with a username and password and keeps the session in
an `aai_session` cookie. Budget data comes from the app's MCP tools, which the
web API exposes as `POST /api/tool/<name>`. Every call works on the budget the
user currently has open in ActualUI.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json as jsonlib
import logging
from typing import Any

import aiohttp
from yarl import URL

_LOGGER = logging.getLogger(__name__)

SESSION_COOKIE = "aai_session"
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=90)


class ActualUIError(Exception):
    """An error reported by ActualUI or while talking to it."""

    def __init__(self, message: str, *, code: str | None = None, status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


class ActualUIConnectionError(ActualUIError):
    """ActualUI could not be reached, or the address is not an ActualUI server."""


class ActualUIAuthError(ActualUIError):
    """The username or password is wrong, or the account is disabled."""


class ActualUIRateLimitError(ActualUIError):
    """Too many failed sign-ins; ActualUI asks to wait before trying again."""


class ActualUIBudgetError(ActualUIError):
    """The budget is not available to this user (deleted, or no longer shared)."""


@dataclass(slots=True, frozen=True)
class ActualUIUser:
    """The signed-in ActualUI user."""

    id: int
    username: str
    display_name: str | None
    role: str

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> ActualUIUser:
        return cls(
            id=int(data["id"]),
            username=str(data.get("username") or ""),
            display_name=data.get("displayName"),
            role=str(data.get("role") or "user"),
        )


def normalize_url(url: str) -> str:
    """Base URL without a trailing slash, query or fragment; http:// is added when no scheme was typed."""
    url = url.strip()
    if "://" not in url:
        url = f"http://{url}"
    parsed = URL(url)
    if parsed.scheme not in ("http", "https") or not parsed.host:
        raise ValueError("invalid url")
    return str(parsed.with_query(None).with_fragment(None)).rstrip("/")


class ActualUIClient:
    """Talks to ActualUI as one user.

    The session token is sent as a cookie header and never stored in the HTTP
    session's cookie jar, so two accounts on the same server never mix.
    """

    def __init__(
        self,
        session: aiohttp.ClientSession,
        url: str,
        username: str,
        password: str,
        *,
        token: str | None = None,
    ) -> None:
        self._session = session
        self._base = normalize_url(url)
        self._username = username
        self._password = password
        self._token = token
        self._login_lock = asyncio.Lock()
        self.user: ActualUIUser | None = None

    @property
    def url(self) -> str:
        return self._base

    @property
    def token(self) -> str | None:
        """The current session token (None until signed in)."""
        return self._token

    # ------------------------------------------------------------------ auth
    async def login(self) -> ActualUIUser:
        """Sign in with the username and password and keep the session."""
        async with self._login_lock:
            return await self._login()

    async def _login(self) -> ActualUIUser:
        resp, data = await self._request(
            "POST",
            "/api/auth/login",
            body={"username": self._username, "password": self._password},
            authenticated=False,
        )
        morsel = resp.cookies.get(SESSION_COOKIE)
        if morsel is None or not morsel.value:
            raise ActualUIConnectionError("ActualUI did not return a session cookie", code="no_session")
        if not isinstance(data, dict) or not isinstance(data.get("user"), dict):
            raise ActualUIConnectionError("Unexpected sign-in response", code="bad_response")
        self._token = morsel.value
        self.user = ActualUIUser.from_api(data["user"])
        return self.user

    async def logout(self) -> None:
        """End the session on the server (best effort)."""
        if not self._token:
            return
        try:
            await self._request("POST", "/api/auth/logout", body={}, retry_auth=False)
        except ActualUIError as err:
            _LOGGER.debug("Sign-out failed: %s", err)
        finally:
            self._token = None

    async def account(self) -> ActualUIUser:
        """The signed-in user (signs in first when there is no session)."""
        data = await self._call("GET", "/api/account")
        self.user = ActualUIUser.from_api(data["user"])
        return self.user

    # ------------------------------------------------------------------ connection & budgets
    async def status(self) -> dict[str, Any]:
        """The user's Actual connection and which budget is open."""
        return await self._call("GET", "/api/status")

    async def budgets(self) -> list[dict[str, Any]]:
        """Budget files this user may open."""
        data = await self._call("GET", "/api/setup/budgets")
        return [b for b in data or [] if isinstance(b, dict) and b.get("groupId")]

    async def select_budget(self, sync_id: str, budget_password: str | None = None) -> dict[str, Any]:
        """Open a budget for this user. The web app shows that budget from then on too."""
        body: dict[str, Any] = {"syncId": sync_id}
        if budget_password:
            body["budgetPassword"] = budget_password
        return await self._call("POST", "/api/setup/budget/select", body=body)

    async def sync(self) -> dict[str, Any]:
        """Sync the open budget with the Actual server."""
        return await self._call("POST", "/api/setup/sync", body={})

    # ------------------------------------------------------------------ data (MCP tools)
    async def tool(self, name: str, args: dict[str, Any] | None = None) -> Any:
        """Run one of ActualUI's tools on the open budget."""
        return await self._call("POST", f"/api/tool/{name}", body=args or {})

    async def overview(self, month: str | None = None) -> dict[str, Any]:
        """Everything the dashboard shows for a month (default: the current month)."""
        return await self.tool("get_overview", {"month": month} if month else {})

    async def monthly_trend(self, months: int = 6) -> dict[str, Any]:
        """Income and spending for the last few months."""
        return await self.tool("monthly_trend", {"months": months})

    async def tools(self) -> set[str]:
        """Names of the tools this ActualUI server offers (older servers lack the newer ones)."""
        data = await self._call("GET", "/api/tools")
        return {str(t["name"]) for t in data or [] if isinstance(t, dict) and t.get("name")}

    async def installment_plans(self) -> dict[str, Any]:
        """Installment plans (أقساط) that are not archived, with their schedules."""
        return await self.tool("list_installment_plans", {})

    async def pending_cheques(self) -> dict[str, Any]:
        """Cheques (شيكات) written or received that have not cleared yet, with the pending totals."""
        return await self.tool("list_cheques", {"status": "pending"})

    # ------------------------------------------------------------------ plumbing
    async def _call(self, method: str, path: str, *, body: Any = None) -> Any:
        if not self._token:
            async with self._login_lock:
                if not self._token:
                    await self._login()
        _, data = await self._request(method, path, body=body)
        return data

    async def _request(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        authenticated: bool = True,
        retry_auth: bool = True,
    ) -> tuple[aiohttp.ClientResponse, Any]:
        headers = {"Accept": "application/json"}
        token = self._token if authenticated else None
        if token:
            headers["Cookie"] = f"{SESSION_COOKIE}={token}"
        try:
            async with self._session.request(
                method,
                f"{self._base}{path}",
                json=body,
                headers=headers,
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
            ) as resp:
                text = await resp.text()
                data = _parse_json(text, resp.content_type)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise ActualUIConnectionError(f"Cannot reach ActualUI: {err}", code="cannot_connect") from err

        if resp.status < 400:
            if data is _NOT_JSON or (300 <= resp.status < 400):
                raise ActualUIConnectionError(
                    "The address did not answer like an ActualUI server", code="not_actualui", status=resp.status
                )
            return resp, data

        err = data if isinstance(data, dict) else {}
        code = str(err.get("error") or "error")
        message = str(err.get("message") or resp.reason or "error")

        # The session expired or was signed out from "My account": sign in again, once.
        if resp.status == 401 and code == "unauthenticated" and token and retry_auth:
            async with self._login_lock:
                if self._token == token:
                    self._token = None
                    await self._login()
            return await self._request(method, path, body=body, retry_auth=False)

        if data is _NOT_JSON:
            raise ActualUIConnectionError(
                f"The address did not answer like an ActualUI server (HTTP {resp.status})",
                code="not_actualui",
                status=resp.status,
            )
        raise _error_for(resp.status, code, message)


_NOT_JSON: Any = object()


def _parse_json(text: str, content_type: str | None) -> Any:
    if not text:
        return None
    if "json" not in (content_type or "") and not text.lstrip().startswith(("{", "[")):
        return _NOT_JSON
    try:
        return jsonlib.loads(text)
    except ValueError:
        return _NOT_JSON


def _error_for(status: int, code: str, message: str) -> ActualUIError:
    if code in ("invalid_login", "disabled", "unauthenticated"):
        return ActualUIAuthError(message, code=code, status=status)
    if code == "blocked" or status == 429:
        return ActualUIRateLimitError(message, code=code, status=status)
    if code == "budget_forbidden":
        return ActualUIBudgetError(message, code=code, status=status)
    if code == "not_found" and status == 404:
        return ActualUIConnectionError(message, code="not_actualui", status=status)
    if status >= 502 and code == "error":
        return ActualUIConnectionError(message, code="cannot_connect", status=status)
    return ActualUIError(message, code=code, status=status)
