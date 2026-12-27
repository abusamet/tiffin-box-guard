# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Abu Samet Ibna Haque
"""Command line interface for tiffin-box-guard."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from .core import (
    AuditConfig,
    audit,
    parse_date,
    parse_deliveries,
    parse_payments,
    parse_subscribers,
    plan_meals,
    render_csv,
    render_text,
)


def _read(path: str) -> str:
    return Path(path).read_text(encoding="utf-8-sig")


def _pause_range(raw: str) -> Tuple[date, date]:
    start_raw, _, end_raw = raw.partition(":")
    start = parse_date(start_raw)
    end = parse_date(end_raw) if end_raw else start
    if start is None or end is None:
        raise argparse.ArgumentTypeError("pause must look like 2027-01-01:2027-01-03")
    return (start, end)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tiffin-box-guard",
        description=(
            "Offline audit for a Bangladeshi tiffin / office-lunch subscription "
            "service: balances, pause leaks, missed-delivery credits, late "
            "cancellations, diet mismatches and route load."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    audit_cmd = sub.add_parser("audit", help="cross-check subscribers, deliveries and payments")
    audit_cmd.add_argument("--subscribers", required=True, help="subscribers CSV path")
    audit_cmd.add_argument("--deliveries", required=True, help="deliveries CSV path")
    audit_cmd.add_argument("--payments", default="", help="payments CSV path (optional)")
    audit_cmd.add_argument("--as-of", default="", help="audit date YYYY-MM-DD (default: today)")
    audit_cmd.add_argument("--format", choices=("text", "json", "csv"), default="text")
    audit_cmd.add_argument(
        "--notice-hours",
        type=float,
        default=12.0,
        help="minimum cancellation notice in hours before a meal is chargeable",
    )
    audit_cmd.add_argument(
        "--low-balance-meals",
        type=int,
        default=3,
        help="warn when the balance covers fewer than this many meals",
    )
    audit_cmd.add_argument(
        "--route-capacity",
        type=int,
        default=0,
        help="max meals per route per slot; 0 disables the check",
    )
    audit_cmd.add_argument(
        "--strict",
        action="store_true",
        help="exit 1 when a critical flag is present",
    )

    plan_cmd = sub.add_parser("plan", help="count expected meals and cost for a plan")
    plan_cmd.add_argument("--from", dest="start", required=True, help="start date YYYY-MM-DD")
    plan_cmd.add_argument("--to", dest="end", required=True, help="end date YYYY-MM-DD")
    plan_cmd.add_argument(
        "--days",
        default="sun,mon,tue,wed,thu",
        help="comma list like sun,mon,tue,wed,thu (Bangladesh office week)",
    )
    plan_cmd.add_argument("--slots", default="lunch", help="lunch, dinner, or lunch,dinner")
    plan_cmd.add_argument("--price", type=int, required=True, help="price per meal in taka")
    plan_cmd.add_argument(
        "--pause",
        action="append",
        type=_pause_range,
        default=[],
        help="pause range YYYY-MM-DD:YYYY-MM-DD, repeatable",
    )
    plan_cmd.add_argument("--format", choices=("text", "json"), default="text")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)

    if args.command == "plan":
        start = parse_date(args.start)
        end = parse_date(args.end)
        if start is None or end is None:
            print("error: --from and --to must be YYYY-MM-DD dates", file=sys.stderr)
            return 2
        try:
            result = plan_meals(
                start,
                end,
                args.days.split(","),
                [s.strip() for s in args.slots.split(",")],
                args.price,
                args.pause,
            )
        except ValueError as exc:
            print("error: %s" % exc, file=sys.stderr)
            return 2
        if args.format == "json":
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(
                "%s..%s: %d delivery day(s), %d meal(s) at Tk %d = Tk %d"
                % (
                    result["from"],
                    result["to"],
                    result["delivery_days"],
                    result["meals"],
                    result["price_per_meal"],
                    result["total"],
                )
            )
        return 0

    as_of = parse_date(args.as_of) if args.as_of else date.today()
    if as_of is None:
        print("error: --as-of must be a YYYY-MM-DD date", file=sys.stderr)
        return 2
    try:
        subscribers = parse_subscribers(_read(args.subscribers))
        deliveries = parse_deliveries(_read(args.deliveries))
        payments = parse_payments(_read(args.payments)) if args.payments else []
    except (OSError, ValueError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2

    report = audit(
        subscribers,
        deliveries,
        payments,
        AuditConfig(
            as_of=as_of,
            notice_hours=args.notice_hours,
            low_balance_meals=args.low_balance_meals,
            route_capacity=args.route_capacity,
        ),
    )
    if args.format == "json":
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    elif args.format == "csv":
        sys.stdout.write(render_csv(report))
    else:
        sys.stdout.write(render_text(report))
    if args.strict and report.has_critical:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
