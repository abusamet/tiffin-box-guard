<p align="center"><img src="assets/banner.svg" alt="Tiffin Box Guard" width="100%"></p>

<h1 align="center">Tiffin Box Guard</h1>

<p align="center"><strong>Offline audit for Bangladeshi tiffin and office-lunch subscriptions: balances, pause leaks, missed-meal credits, late cancellations, diet mismatches and route load.</strong></p>

<p align="center">
  <img src="https://img.shields.io/badge/license-MIT-green" alt="License: MIT">
  <img src="https://img.shields.io/github/actions/workflow/status/abusamet/tiffin-box-guard/ci.yml?branch=main" alt="CI">
  <img src="https://img.shields.io/badge/version-0.1.0-blue" alt="Version 0.1.0">
  <img src="https://img.shields.io/badge/python-3.9%2B-yellow" alt="Python 3.9+">
  <img src="https://img.shields.io/badge/PRs-welcome-brightgreen" alt="PRs Welcome">
</p>

## Why This Exists

Dhaka's tiffin services run on monthly subscriptions: office lunch Sunday to
Thursday, a pause when a subscriber travels, a bKash payment at the start of
the month. The kitchen cooks from a sheet, and the sheet is where the money
leaks. A meal gets cooked for someone who paused. A delivery is missed and
nobody adds the credit, so the subscriber quietly does not renew. A late
cancellation is never charged. The same payment transaction id gets written
against two subscribers. A vegetarian subscriber is served chicken. A
balance runs out on Tuesday and meals keep going out on credit until
someone notices.

Tiffin Box Guard cross-checks the three sheets a small service already
keeps (subscribers, deliveries, payments) and reports every one of those
leaks in taka, with a ready English/Bangla message draft for the
subscriber. It is an auditor, not another tracker app: no database, no
account, no network. Existing open-source tiffin and meal-subscription
projects are customer-facing ordering apps; none audits a Bangladeshi
provider's own sheets offline.

## Key Features

- **Balance truth**: opening balance + payments - delivered meals at the
  subscriber's own price, with meals remaining and low/negative warnings.
- **Pause and plan leaks**: meals cooked during a pause, after the
  subscription end, or outside plan days/slots.
- **Missed-meal credits**: missed or provider-cancelled meals with credit
  still due, totalled in taka.
- **Late-cancel leak**: customer cancellations inside your notice window
  (default 12 hours) that nobody charged for.
- **Charge accuracy**: overcharged and undercharged rows against
  meals x price per meal.
- **Diet safety**: veg, no_beef, no_fish, no_egg, no_chicken and similar
  tokens checked against the protein actually served.
- **Sheet hygiene**: duplicate delivery rows, duplicate payment transaction
  ids, duplicate phone numbers, unknown subscriber rows.
- **Kitchen signals**: same protein three deliveries in a row, routes
  loaded past a capacity you set, subscriptions expiring within a week.
- **Bangladesh-ready parsing**: Bangla digits, +880 phone formats, the
  Sunday-Thursday office week, masked phone numbers in every report.
- **Plan calculator**: expected delivery days, meals and total for a date
  range with pauses, for quoting a new subscriber.

## Architecture

<p align="center"><img src="assets/architecture.svg" alt="Architecture" width="100%"></p>

Three CSV sheets go in. The audit engine joins deliveries and payments to
each subscriber, applies the plan/pause/diet rules, and emits a text, JSON
or CSV report plus message drafts. Standard library only, so it runs on
any machine with Python 3.9+.

## Quick Start

```bash
git clone https://github.com/abusamet/tiffin-box-guard.git
cd tiffin-box-guard
python -m tiffin_box_guard audit \
  --subscribers examples/subscribers.csv \
  --deliveries examples/deliveries.csv \
  --payments examples/payments.csv \
  --as-of 2026-12-27 --route-capacity 1
```

Output from the bundled fictional examples:

```text
Tiffin Box Guard audit as of 2026-12-27

Subscribers 4 | delivered meals 13 | expected charge Tk 2100 | payments Tk 6300
Credit due Tk 150 | overcharged Tk 40 | undercharged Tk 0 | late-cancel leak Tk 200 | negative balances Tk 260

S3 Tanvir Hasan (019****003, Uttara) balance Tk -260, 4 meal(s) delivered, 0 left
  - 2026-12-21 lunch charged Tk 150 for Tk 140 of meals
  ...
  - balance Tk -260; meals are being served on credit
```

Quote a new subscriber:

```bash
python -m tiffin_box_guard plan --from 2026-12-27 --to 2026-12-31 \
  --days sun,mon,tue,wed,thu --slots lunch --price 150
# 2026-12-27..2026-12-31: 5 delivery day(s), 5 meal(s) at Tk 150 = Tk 750
```

Machine-readable output and a scheduler-friendly exit code:

```bash
python -m tiffin_box_guard audit --subscribers subscribers.csv \
  --deliveries deliveries.csv --payments payments.csv \
  --format json --strict
```

`--strict` exits 1 when a critical flag is present (negative balance,
missed meal without credit, duplicate delivery or transaction id, diet
mismatch, delivery after subscription end, unknown subscriber row).

## Input Sheets

`subscribers.csv` columns: `subscriber_id, name, phone, area, route, days,
slots, price_per_meal, start_date, end_date, opening_balance, status,
pause_from, pause_to, diet`. Days accept `sun,mon,tue,wed,thu`, `office`
(Sunday-Thursday) or `daily`. Slots accept `lunch`, `dinner` or
`lunch,dinner`.

`deliveries.csv` columns: `date, subscriber_id, slot, meals, status,
protein, charged, credit_given, notice_hours`. Status is one of
`delivered`, `missed`, `cancelled_by_customer`, `cancelled_by_provider`.

`payments.csv` columns: `date, subscriber_id, amount, method, trx_id`.

See `examples/` for fictional sample sheets. Never commit real customer
data.

## Agentic Prompts & Automation

- `prompts/system_agent.md`: a system prompt for an AI operations
  assistant that answers balance and credit questions only from audit
  output, never from invented figures.
- `prompts/automation_workflow.md`: a nightly strict-mode audit plus a
  weekly renewal and route review, with copy-paste commands.

## Limitations

- The audit is only as honest as the sheets: a delivery nobody recorded
  cannot be flagged.
- One pause range per subscriber; record a second pause as a new row period
  or adjust the sheet before auditing.
- Diet rules cover the listed tokens only; an unknown token is flagged for
  a human to define, never guessed.
- It reports and drafts messages; it does not send messages, take payments
  or replace your ordering system.
- Not published on PyPI; run it from the cloned repository.

## Roadmap

- Multiple pause ranges per subscriber.
- Guest/extra-meal pricing separate from the plan price.
- Weekly menu rotation planner using the protein history.
- Optional Google Sheets export format guide.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Tests:
`python -m unittest discover -s tests -v` (27 tests).

## License

MIT. Copyright (c) 2026 Abu Samet Ibna Haque. See [LICENSE](LICENSE).
