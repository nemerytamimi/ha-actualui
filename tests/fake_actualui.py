"""A small stand-in for the ActualUI web API, built from its route handlers.

It answers the routes the integration uses, with the same cookie, status codes
and error bodies (`{"error": code, "message": text}`). Run it on its own to
try the integration in a real Home Assistant:

    python tests/fake_actualui.py --port 3000   # user: demo / password: demo-password
"""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import secrets
from typing import Any

from aiohttp import web

FIXTURES = Path(__file__).parent / "fixtures"
COOKIE = "aai_session"


def load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FakeActualUI:
    def __init__(self, username: str = "demo", password: str = "demo-password", user_id: int = 7) -> None:
        self.username = username
        self.password = password
        self.user = {"id": user_id, "username": username, "displayName": "Demo", "email": None, "role": "user"}
        self.sessions: set[str] = set()
        self.status = load("status.json")
        self.budgets = load("budgets.json")
        self.overview = load("overview.json")
        self.trend = load("trend.json")
        self.plans = load("installment_plans.json")
        self.cheques = load("cheques.json")
        self.open_budget: str | None = self.status["connection"]["budgetSyncId"]
        self.calls: list[str] = []
        self.login_count = 0
        self.app = web.Application()
        r = self.app.router
        r.add_post("/api/auth/login", self.login)
        r.add_post("/api/auth/logout", self.logout)
        r.add_get("/api/account", self.account)
        r.add_get("/api/status", self.get_status)
        r.add_get("/api/setup/budgets", self.get_budgets)
        r.add_post("/api/setup/budget/select", self.select)
        r.add_post("/api/setup/sync", self.sync)
        r.add_get("/api/tools", self.list_tools)
        r.add_post("/api/tool/{name}", self.tool)

    # -- helpers
    @staticmethod
    def error(status: int, code: str, message: str) -> web.Response:
        return web.json_response({"error": code, "message": message}, status=status)

    def authed(self, request: web.Request) -> bool:
        return request.cookies.get(COOKIE) in self.sessions

    def budget_name(self, budget_id: str | None) -> str | None:
        return next((b["name"] for b in self.budgets if b["groupId"] == budget_id), None)

    # -- routes
    async def login(self, request: web.Request) -> web.Response:
        self.calls.append("login")
        body = await request.json()
        if body.get("username") != self.username or body.get("password") != self.password:
            return self.error(401, "invalid_login", "اسم المستخدم أو كلمة المرور غير صحيحة")
        self.login_count += 1
        token = secrets.token_urlsafe(32)
        self.sessions.add(token)
        resp = web.json_response({"ok": True, "user": self.user})
        resp.set_cookie(COOKIE, token, path="/", httponly=True, samesite="Lax")
        return resp

    async def logout(self, request: web.Request) -> web.Response:
        self.calls.append("logout")
        self.sessions.discard(request.cookies.get(COOKIE, ""))
        resp = web.json_response({"ok": True})
        resp.del_cookie(COOKIE, path="/")
        return resp

    async def _guard(self, request: web.Request) -> web.Response | None:
        if not self.authed(request):
            return self.error(401, "unauthenticated", "يجب تسجيل الدخول")
        return None

    async def account(self, request: web.Request) -> web.Response:
        if denied := await self._guard(request):
            return denied
        return web.json_response({"user": self.user, "hasPassword": True, "passkeys": [], "identities": []})

    async def get_status(self, request: web.Request) -> web.Response:
        self.calls.append("status")
        if denied := await self._guard(request):
            return denied
        status = copy.deepcopy(self.status)
        status["connection"]["budgetSyncId"] = self.open_budget
        status["connection"]["budgetName"] = self.budget_name(self.open_budget)
        return web.json_response(status)

    async def get_budgets(self, request: web.Request) -> web.Response:
        if denied := await self._guard(request):
            return denied
        return web.json_response(self.budgets)

    async def select(self, request: web.Request) -> web.Response:
        self.calls.append("select")
        if denied := await self._guard(request):
            return denied
        body = await request.json()
        budget = next((b for b in self.budgets if b["groupId"] == body.get("syncId")), None)
        if budget is None:
            return self.error(403, "budget_forbidden", "هذه الميزانية خاصة بمستخدم آخر")
        if budget["encrypted"] and not body.get("budgetPassword"):
            return self.error(400, "invalid", "كلمة مرور التشفير مطلوبة")
        self.open_budget = budget["groupId"]
        return await self.get_status(request)

    async def sync(self, request: web.Request) -> web.Response:
        self.calls.append("sync")
        if denied := await self._guard(request):
            return denied
        return web.json_response(self.status["connection"])

    async def list_tools(self, request: web.Request) -> web.Response:
        self.calls.append("tools")
        if denied := await self._guard(request):
            return denied
        names = ["get_overview", "monthly_trend", "list_installment_plans", "list_cheques"]
        return web.json_response([{"name": n, "title": n, "readOnly": True} for n in names])

    async def tool(self, request: web.Request) -> web.Response:
        name = request.match_info["name"]
        self.calls.append(f"tool:{name}")
        if denied := await self._guard(request):
            return denied
        if name == "get_overview":
            data = copy.deepcopy(self.overview)
            data["budgetName"] = self.budget_name(self.open_budget)
            return web.json_response(data)
        if name == "monthly_trend":
            return web.json_response(self.trend)
        if name == "list_installment_plans":
            data = copy.deepcopy(self.plans)
            data["plans"] = [p for p in data["plans"] if not p["archived"]]
            return web.json_response(data)
        if name == "list_cheques":
            body = await request.json()
            data = copy.deepcopy(self.cheques)
            status = body.get("status") or "all"
            data["cheques"] = [c for c in data["cheques"] if status == "all" or c["status"] == status]
            return web.json_response(data)
        return self.error(404, "not_found", f"unknown tool {name}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=3000)
    args = parser.parse_args()
    web.run_app(FakeActualUI().app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
