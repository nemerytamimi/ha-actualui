# ActualUI for Home Assistant

A Home Assistant integration for [ActualUI](https://github.com/NemerYTamimi/ActualUI) (مصروفي), the Arabic-first finance app that runs in front of Actual Budget.

You sign in with your ActualUI username and password and pick one of your budgets. Home Assistant then shows what the ActualUI dashboard shows: net worth, this month's income and spending, what's left of the salary, upcoming payments, the envelope budget, savings goals, debts, installment plans, cheques, accounts and alerts.

## What you get

Each budget becomes one device. Money is in the budget's base currency (for example ILS) unless noted.

**Net worth (balance sheet)**

| Entity | Notes |
|---|---|
| Net worth | Attributes break down assets and liabilities |
| Assets, Liabilities | |
| Savings | Savings accounts + goals. The `estimated` attribute adds جمعية payouts still to come |
| Cash and accounts, Investments, Savings goals | |
| Owed to me, I owe | The list of debts is in the `debts` attribute |
| Savings (estimated), Savings circles balance, Savings circle payouts to come, Savings circle installments left, Unpaid monthly payments, Negative accounts | Disabled by default |

**This month**

| Entity | Notes |
|---|---|
| Income this month, Living costs this month, Obligations and saving this month, Net this month | Month-to-date. They restart each month (`last_reset`), so long-term statistics work |
| Left from salary | What's left of this month's salary; the plan is in the attributes |
| Still due this month, Expected income | |
| Average living costs | Average of the previous months; the monthly trend is in the `months` attribute |
| Salary | `received`, `late`, `pending` or `not_configured`, with amount, date and account |
| Payments due, Next payment due | Monthly payments, جمعية installments, debts, installments and cheques due this month. Money coming to you (a جمعية payout, an installment owed to you, a cheque you received) is listed with `incoming: true` and isn't counted |
| Alerts | The dashboard alerts, written out in English or Arabic (follows Home Assistant's language) |
| Top spending category | Spending by category is in the attributes |

**Installment plans and cheques (أقساط وشيكات)**

These need an ActualUI version that has installment plans and cheques. With an older one they don't appear, and they show up by themselves within an hour of updating ActualUI.

| Entity | Notes |
|---|---|
| Installments I owe, Installments owed to me | What's left to pay or to collect across all plans. The plans are in the `plans` attribute; `due_this_month` is what you owe this month |
| Next installment due | The earliest unpaid installment of any plan, with the plan, amount and whether a cheque covers it |
| Cheques to clear | Cheques you wrote that haven't cleared yet. The list is in the `cheques` attribute |
| Cheques to collect | Cheques you received that you haven't collected yet |
| Next cheque due | The earliest pending cheque, either direction |
| Cheque due soon (binary) | On when a pending cheque is due within 3 days or is past due, so you can check the bank balance or deposit it |
| Overdue installments (binary) | On when any plan has an overdue installment |
| Installments … | One sensor per plan: what's left, in the plan's currency, with the whole schedule in the `installments` attribute |

The net worth sensor also gets `assets_cheques_to_collect` and `liabilities_cheques_to_clear`.

**Budget**: To budget, Budgeted this month, Spent from budget, Budget remaining, Overspent categories, and one "Budget left …" sensor per category that has an amount budgeted.

**Per item**: one sensor per account (balance in the account's own currency), per savings goal (progress in %), and per debt (above zero they owe you, below zero you owe them). New ones are added automatically.

**Binary sensors**: Salary received, Salary late, Overdue payments, Over budget, Needs attention (any warning alert), and the cheque and installment ones above.

**Other**: USD exchange rate, Last sync (diagnostic), and a **Sync with Actual** button.

The integration only reads. It does not add transactions or change the budget.

## Install

### HACS

1. HACS → ⋮ → **Custom repositories** → add this repository's URL, type **Integration**.
2. Install **ActualUI**, then restart Home Assistant.

HACS can only add a public repository. While this repository is private, install it by hand.

### By hand

Copy `custom_components/actualui` into your Home Assistant `config/custom_components/` folder and restart Home Assistant.

## Set up

1. **Settings → Devices & services → Add integration → ActualUI**.
2. Enter the address you open ActualUI at (with the port, e.g. `:3000`), your ActualUI username and password. Turn off **Verify SSL certificate** only for a self-signed certificate.
3. Pick the budget. If it's an end-to-end encrypted budget that isn't open right now, also enter its encryption password.

The ActualUI user must already be connected to an Actual server and have a budget (finish the first-run steps in the web app first). Users who sign in only with a passkey or SSO need to add a password in **My account → Security**.

### One open budget per user

ActualUI keeps one budget open per user, and the web app and Home Assistant share it. When you pick a budget in Home Assistant that isn't the open one, the web app switches to it too.

If you later switch to another budget in the web app, Home Assistant can't read its budget. Its entities become unavailable and a repair issue explains what happened. You can:

- switch back in the web app, or
- turn on **Open this budget again when another one is open** in the integration's options (the web app then switches back too), or
- best if you use several budgets: create a separate ActualUI user for Home Assistant and give it access to the budget (budgets created in Actual itself are visible to every user on that server; budgets created in ActualUI can be shared from the share sheet).

One ActualUI user can be added once. To follow a second budget at the same time, add it with a second ActualUI user.

### Options

| Option | Default | |
|---|---|---|
| Update every | 10 min | |
| Months in the trend | 6 | Used by Average living costs |
| Open this budget again when another one is open | off | See above |

To change the address, password or budget, use **Reconfigure** on the integration entry. If the password changes, Home Assistant asks you to sign in again.

## Examples

A dashboard card:

```yaml
type: entities
title: My budget
entities:
  - sensor.my_budget_net_worth
  - sensor.my_budget_left_from_salary
  - sensor.my_budget_living_costs_this_month
  - sensor.my_budget_still_due_this_month
  - sensor.my_budget_next_payment_due
  - binary_sensor.my_budget_overdue_payments
```

Entity IDs start with the budget's name; Arabic names are transliterated (ميزانيتي becomes `myznyty`). Check yours under the device.

Tell me when the salary arrives:

```yaml
automation:
  - alias: Salary arrived
    triggers:
      - trigger: state
        entity_id: binary_sensor.my_budget_salary_received
        to: "on"
    actions:
      - action: notify.notify
        data:
          message: >
            Salary arrived: {{ state_attr('binary_sensor.my_budget_salary_received', 'amount') }}
            {{ state_attr('binary_sensor.my_budget_salary_received', 'currency') }}
```

Remind me the day before a cheque I wrote is due:

```yaml
automation:
  - alias: Cheque due tomorrow
    triggers:
      - trigger: time
        at: "09:00:00"
    conditions:
      - condition: template
        value_template: >
          {{ state_attr('sensor.my_budget_cheques_to_clear', 'cheques')
             | selectattr('days_to_due', 'eq', 1) | list | count > 0 }}
    actions:
      - action: notify.notify
        data:
          message: >
            {% for c in state_attr('sensor.my_budget_cheques_to_clear', 'cheques') if c.days_to_due == 1 %}
            Cheque {{ c.number }} to {{ c.party }} for {{ c.amount }} {{ c.currency }} is due tomorrow.
            {% endfor %}
```

Read out the alerts:

```yaml
{% for a in state_attr('sensor.my_budget_alerts', 'alerts') %}
- {{ a.message }}
{% endfor %}
```

## How it works

The integration uses the same REST API as the ActualUI web app:

- `POST /api/auth/login` signs in. The session cookie is kept in Home Assistant's storage, so a restart doesn't add a new "signed-in device"; it signs in again by itself when the session expires. Removing the integration signs the session out.
- `GET /api/status` and `GET /api/setup/budgets` check the connection and list budgets; `POST /api/setup/budget/select` opens the chosen budget.
- `POST /api/tool/get_overview` (the dashboard data) and `POST /api/tool/monthly_trend` on every update.
- `POST /api/tool/list_installment_plans` and `POST /api/tool/list_cheques` (pending cheques) on every update, when the server has them. `GET /api/tools` tells whether it does; that's checked once an hour. If only these fail, their sensors keep the last values and the rest still updates.

Diagnostics leave out the password, username, address, people's names, phone numbers, notes, cheque numbers and plan names.

## Development

```bash
pip install -r requirements_test.txt
pytest
```

`tests/fake_actualui.py` is a stand-in ActualUI server built from ActualUI's route handlers. Run it with `python tests/fake_actualui.py --port 3000` (user `demo`, password `demo-password`) to try the integration in a real Home Assistant without your own data.

Tested with Home Assistant 2026.10 and 2026.12.
