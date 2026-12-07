"""Constants for the ActualUI integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "actualui"
MANUFACTURER: Final = "ActualUI"

CONF_BUDGET_ID: Final = "budget_id"
CONF_BUDGET_NAME: Final = "budget_name"
CONF_BUDGET_PASSWORD: Final = "budget_password"
CONF_USER_ID: Final = "user_id"
CONF_REOPEN_BUDGET: Final = "reopen_budget"
CONF_TREND_MONTHS: Final = "trend_months"

DEFAULT_SCAN_INTERVAL_MINUTES: Final = 10
MIN_SCAN_INTERVAL_MINUTES: Final = 1
MAX_SCAN_INTERVAL_MINUTES: Final = 1440
DEFAULT_REOPEN_BUDGET: Final = False
DEFAULT_TREND_MONTHS: Final = 6

ISSUE_BUDGET_NOT_OPEN: Final = "budget_not_open"
