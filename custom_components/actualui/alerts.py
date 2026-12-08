"""Turn ActualUI dashboard alerts into readable text (English or Arabic).

ActualUI sends alerts as a code plus parameters and the web app writes the
sentence. These are the same sentences the web app uses.
"""

from __future__ import annotations

from typing import Any

TEMPLATES: dict[str, dict[str, str]] = {
    "en": {
        "overspent": "Over budget in “{name}” by {amount}",
        "rosca_due": "“{name}” installment due ({amount}) on {date} — to {recipient}",
        "rosca_overdue": "{count} overdue installment(s) in “{name}”",
        "rosca_payout": "This is your payout month for “{name}”: {amount}",
        "debt_due.i_owe": "You owe {person} {amount}, due in {days} days",
        "debt_due.owed_to_me": "{person} should repay you {amount} in {days} days",
        "debt_today.i_owe": "Today: repay {person} {amount}",
        "debt_today.owed_to_me": "Today: {person} should repay you {amount}",
        "debt_overdue.i_owe": "Overdue: you owe {person} {amount} (due {date})",
        "debt_overdue.owed_to_me": "{person} is late repaying {amount} (due {date})",
        "goal_behind": "Goal “{name}” needs {needed}/month, you average {avg}",
        "spending_up": "Spending is {pct}% above usual this month",
        "to_budget": "{amount} not yet budgeted",
        "rates_stale": "Exchange rates are stale — check Finance settings",
        "salary_late": "Salary for {month} not recorded yet (due {date})",
        "fixed_overdue": "Monthly payment “{name}” ({amount}) not confirmed yet — due {date}",
        "cheque_due.issued": (
            "Cheque{number} to {party} ({amount}) is due {date} — make sure the bank balance covers it"
        ),
        "cheque_due.received": "Cheque{number} from {party} ({amount}) is due {date} — deposit it",
        "cheque_overdue.issued": "Cheque{number} to {party} ({amount}) was due {date} — did it clear? Update it",
        "cheque_overdue.received": "Cheque{number} from {party} ({amount}) was due {date} and is not collected yet",
        "installment_overdue.i_owe": "Overdue installment in “{name}” ({amount}, due {date})",
        "installment_overdue.owed_to_me": "{person} is late on “{name}” ({amount}, due {date})",
    },
    "ar": {
        "overspent": "تجاوزت ميزانية «{name}» بمبلغ {amount}",
        "rosca_due": "قسط جمعية «{name}» مستحق ({amount}) بتاريخ {date} — لـ {recipient}",
        "rosca_overdue": "لديك {count} قسط متأخر في جمعية «{name}»",
        "rosca_payout": "هذا شهر استلامك لجمعية «{name}»: {amount}",
        "debt_due.i_owe": "دين لـ {person} بقيمة {amount} يستحق خلال {days} يوم",
        "debt_due.owed_to_me": "موعد سداد {person} لك ({amount}) خلال {days} يوم",
        "debt_today.i_owe": "اليوم موعد سداد {amount} لـ {person}",
        "debt_today.owed_to_me": "اليوم موعد سداد {person} لك ({amount})",
        "debt_overdue.i_owe": "تأخرت في سداد {amount} لـ {person} (كان مستحقاً {date})",
        "debt_overdue.owed_to_me": "تأخر {person} في سداد {amount} لك (كان مستحقاً {date})",
        "goal_behind": "هدف «{name}» يحتاج {needed} شهرياً، ومعدل تحويشك {avg}",
        "spending_up": "مصاريفك هذا الشهر أعلى بـ {pct}% من المعتاد",
        "to_budget": "لديك {amount} غير موزّعة في الميزانية",
        "rates_stale": "سعر الصرف غير محدّث — تحقق من الإعدادات المالية",
        "salary_late": "راتب {month} لم يُسجل بعد (موعده {date})",
        "fixed_overdue": "الدفعة الشهرية «{name}» ({amount}) لم تُؤكد بعد — موعدها {date}",
        "cheque_due.issued": "شيك{number} لـ {party} ({amount}) يستحق {date} — تأكد أن الرصيد يكفي في البنك",
        "cheque_due.received": "شيك{number} من {party} ({amount}) يستحق {date} — أودِعه في البنك",
        "cheque_overdue.issued": "شيك{number} لـ {party} ({amount}) استحق {date} — هل صُرف؟ سجّل حالته",
        "cheque_overdue.received": "شيك{number} من {party} ({amount}) استحق {date} ولم يُسجل تحصيله",
        "installment_overdue.i_owe": "قسط متأخر في «{name}» ({amount}، كان مستحقاً {date})",
        "installment_overdue.owed_to_me": "تأخر {person} في قسط «{name}» ({amount}، كان مستحقاً {date})",
    },
}

# Alerts worded by direction, and the direction to assume when an alert has none
DIRECTIONAL: dict[str, str] = {
    "debt_due": "i_owe",
    "debt_overdue": "i_owe",
    "cheque_due": "issued",
    "cheque_overdue": "issued",
    "installment_overdue": "i_owe",
}

MONTHS: dict[str, list[str]] = {
    "en": [
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ],
    "ar": [
        "يناير",
        "فبراير",
        "مارس",
        "أبريل",
        "مايو",
        "يونيو",
        "يوليو",
        "أغسطس",
        "سبتمبر",
        "أكتوبر",
        "نوفمبر",
        "ديسمبر",
    ],
}


def language_for(hass_language: str | None) -> str:
    """Arabic when Home Assistant runs in Arabic, otherwise English."""
    return "ar" if (hass_language or "").lower().startswith("ar") else "en"


def format_money(amount: float | int | None, currency: str | None) -> str:
    if amount is None:
        return "—"
    text = f"{float(amount):,.2f}"
    if text.endswith(".00"):
        text = text[:-3]
    return f"{text} {currency}".strip() if currency else text


def format_month(value: str, lang: str) -> str:
    """'2026-12' → 'December 2026'."""
    try:
        year, month = value.split("-")[:2]
        return f"{MONTHS[lang][int(month) - 1]} {int(year)}"
    except (ValueError, IndexError):
        return value


def format_date(value: str, lang: str) -> str:
    """'2026-12-07' → '7 December 2026'."""
    try:
        year, month, day = value[:10].split("-")
        return f"{int(day)} {MONTHS[lang][int(month) - 1]} {int(year)}"
    except (ValueError, IndexError):
        return value


def alert_message(alert: dict[str, Any], lang: str, base_currency: str | None) -> str:
    """The sentence the web app shows for one alert."""
    code = str(alert.get("code") or "")
    params: dict[str, Any] = dict(alert.get("params") or {})
    key = code
    if code in DIRECTIONAL:
        if code == "debt_due" and params.get("days") == 0:
            key = "debt_today"
        key = f"{key}.{params.get('direction') or DIRECTIONAL[code]}"
    if code in ("cheque_due", "cheque_overdue"):
        # "Cheque 000240 to …", or "Cheque to …" when it has no number
        params["number"] = f" {params['number']}" if params.get("number") else ""
    template = TEMPLATES[lang].get(key)
    if template is None:
        return code
    currency = str(params.get("currency") or base_currency or "")
    values: dict[str, Any] = {}
    for name, value in params.items():
        if name in ("amount", "needed", "avg") and isinstance(value, (int, float)):
            values[name] = format_money(value, currency)
        elif name == "month" and isinstance(value, str):
            values[name] = format_month(value, lang)
        elif name == "date" and isinstance(value, str):
            values[name] = format_date(value, lang)
        else:
            values[name] = value
    try:
        return template.format_map(_Missing(values))
    except (ValueError, IndexError):
        return code


class _Missing(dict):
    """Leave unknown placeholders empty instead of failing."""

    def __missing__(self, key: str) -> str:
        return ""
