"""The HTTP client against a stand-in ActualUI server (real HTTP on localhost)."""

from __future__ import annotations

from collections.abc import AsyncGenerator

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from custom_components.actualui.api import (
    ActualUIAuthError,
    ActualUIBudgetError,
    ActualUIClient,
    ActualUIConnectionError,
    ActualUIError,
    normalize_url,
)

from .fake_actualui import FakeActualUI


@pytest.fixture
async def server(socket_enabled: None) -> AsyncGenerator[tuple[FakeActualUI, TestServer]]:
    fake = FakeActualUI()
    srv = TestServer(fake.app, host="127.0.0.1")
    await srv.start_server()
    yield fake, srv
    await srv.close()


@pytest.fixture
async def session() -> AsyncGenerator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as s:
        yield s


def _url(srv: TestServer) -> str:
    return str(srv.make_url("")).rstrip("/")


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("10.10.0.142:3000", "http://10.10.0.142:3000"),
        ("https://money.example.com/", "https://money.example.com"),
        (" http://host:3000/app/?x=1#y ", "http://host:3000/app"),
    ],
)
def test_normalize_url(given: str, expected: str) -> None:
    assert normalize_url(given) == expected


@pytest.mark.parametrize("bad", ["ftp://host", "http://", ""])
def test_normalize_url_rejects(bad: str) -> None:
    with pytest.raises(ValueError):
        normalize_url(bad)


async def test_login_and_read(server: tuple[FakeActualUI, TestServer], session: aiohttp.ClientSession) -> None:
    fake, srv = server
    client = ActualUIClient(session, _url(srv), "demo", "demo-password")
    user = await client.login()
    assert user.id == 7
    assert client.token in fake.sessions

    status = await client.status()
    assert status["connection"]["budgetSyncId"] == "budget-main"
    assert [b["groupId"] for b in await client.budgets()] == ["budget-main", "budget-family"]
    assert (await client.overview())["netWorth"] == 48250.5
    assert len((await client.monthly_trend(6))["months"]) == 6


async def test_reads_plans_and_cheques(server: tuple[FakeActualUI, TestServer], session: aiohttp.ClientSession) -> None:
    fake, srv = server
    client = ActualUIClient(session, _url(srv), "demo", "demo-password")
    assert {"list_installment_plans", "list_cheques"} <= await client.tools()
    plans = await client.installment_plans()
    assert [p["name"] for p in plans["plans"]] == ["اشتراك الجيم", "سلفة خالد"]
    fake.cheques["cheques"][0]["status"] = "cleared"
    cheques = await client.pending_cheques()
    assert [c["id"] for c in cheques["cheques"]] == [2, 3, 4]


async def test_signs_in_on_first_call(server: tuple[FakeActualUI, TestServer], session: aiohttp.ClientSession) -> None:
    fake, srv = server
    client = ActualUIClient(session, _url(srv), "demo", "demo-password")
    await client.status()
    assert fake.login_count == 1


async def test_expired_session_signs_in_again(
    server: tuple[FakeActualUI, TestServer], session: aiohttp.ClientSession
) -> None:
    fake, srv = server
    client = ActualUIClient(session, _url(srv), "demo", "demo-password", token="stale-token")
    status = await client.status()
    assert status["connection"]["state"] == "ready"
    assert fake.login_count == 1
    assert client.token != "stale-token"


async def test_wrong_password(server: tuple[FakeActualUI, TestServer], session: aiohttp.ClientSession) -> None:
    _, srv = server
    client = ActualUIClient(session, _url(srv), "demo", "nope")
    with pytest.raises(ActualUIAuthError) as err:
        await client.login()
    assert err.value.code == "invalid_login"


async def test_password_changed_while_session_expired(
    server: tuple[FakeActualUI, TestServer], session: aiohttp.ClientSession
) -> None:
    _, srv = server
    client = ActualUIClient(session, _url(srv), "demo", "old-password", token="stale-token")
    with pytest.raises(ActualUIAuthError):
        await client.status()


async def test_select_budget(server: tuple[FakeActualUI, TestServer], session: aiohttp.ClientSession) -> None:
    fake, srv = server
    client = ActualUIClient(session, _url(srv), "demo", "demo-password")
    with pytest.raises(ActualUIError) as err:
        await client.select_budget("budget-family")
    assert err.value.code == "invalid"
    await client.select_budget("budget-family", "secret")
    assert fake.open_budget == "budget-family"
    with pytest.raises(ActualUIBudgetError):
        await client.select_budget("someone-elses")


async def test_logout(server: tuple[FakeActualUI, TestServer], session: aiohttp.ClientSession) -> None:
    fake, srv = server
    client = ActualUIClient(session, _url(srv), "demo", "demo-password")
    await client.login()
    token = client.token
    await client.logout()
    assert token not in fake.sessions
    assert client.token is None


async def test_not_actualui(socket_enabled: None, session: aiohttp.ClientSession) -> None:
    app = web.Application()

    async def html(_: web.Request) -> web.Response:
        return web.Response(text="<html>router login</html>", content_type="text/html")

    app.router.add_route("*", "/{tail:.*}", html)
    srv = TestServer(app, host="127.0.0.1")
    await srv.start_server()
    try:
        client = ActualUIClient(session, _url(srv), "demo", "demo-password")
        with pytest.raises(ActualUIConnectionError) as err:
            await client.login()
        assert err.value.code == "not_actualui"
    finally:
        await srv.close()


async def test_cannot_connect(socket_enabled: None, session: aiohttp.ClientSession) -> None:
    client = ActualUIClient(session, "http://127.0.0.1:9", "demo", "demo-password")
    with pytest.raises(ActualUIConnectionError) as err:
        await client.login()
    assert err.value.code == "cannot_connect"
