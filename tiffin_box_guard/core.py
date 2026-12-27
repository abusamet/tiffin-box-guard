# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Abu Samet Ibna Haque
"""Offline audit engine for Bangladeshi tiffin / office-lunch subscriptions.

A tiffin provider keeps three sheets: who subscribed (plan days, lunch or
dinner slots, price per meal, pause dates, diet), what was actually
delivered each day, and what subscribers paid. This module cross-checks the
three sheets and reports the leaks that quietly eat a small kitchen's
margin: meals cooked for a paused subscriber, missed deliveries with no
credit, late cancellations nobody charged for, duplicate delivery rows,
reused payment transaction ids, diet mismatches, balances that run out
mid-week, and delivery routes loaded past capacity.

Everything is deterministic, offline and standard-library only. Money is
integer taka. Phone numbers are masked in every report. Sample data in
this repository is fictional; the tool never invents a price, a menu or a
policy -- every figure comes from the operator's own sheets or flags.
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

__all__ = [
    "Subscriber",
    "Delivery",
    "Payment",
    "AuditConfig",
    "SubscriberReport",
    "AuditReport",
    "parse_subscribers",
    "parse_deliveries",
    "parse_payments",
    "audit",
    "plan_meals",
    "render_text",
    "render_csv",
    "mask_phone",
    "normalize_phone",
    "parse_amount",
    "parse_date",
]

BANGLA_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
SLOTS = ("lunch", "dinner")
DELIVERED = "delivered"
MISSED = "missed"
CANCELLED_CUSTOMER = "cancelled_by_customer"
CANCELLED_PROVIDER = "cancelled_by_provider"
DELIVERY_STATUSES = {DELIVERED, MISSED, CANCELLED_CUSTOMER, CANCELLED_PROVIDER}

# Diet rules are deliberately small and explicit: a diet token forbids the
# listed proteins. Unknown diet tokens are reported, never guessed at.
DIET_FORBIDDEN = {
    "veg": {"chicken", "fish", "beef", "mutton", "egg", "prawn", "duck"},
    "vegetarian": {"chicken", "fish", "beef", "mutton", "egg", "prawn", "duck"},
    "egg_ok": {"chicken", "fish", "beef", "mutton", "prawn", "duck"},
    "no_beef": {"beef"},
    "no_mutton": {"mutton"},
    "no_fish": {"fish", "prawn"},
    "no_egg": {"egg"},
    "no_chicken": {"chicken", "duck"},
    "none": set(),
    "": set(),
}

CRITICAL_FLAGS = {
    "NEGATIVE_BALANCE",
    "MISSED_NO_CREDIT",
    "DUPLICATE_DELIVERY",
    "DUPLICATE_TRX",
    "UNKNOWN_SUBSCRIBER",
    "DIET_MISMATCH",
    "DELIVERED_AFTER_END",
}


def parse_amount(raw: object) -> int:
    """Parse an integer taka amount; Bangla digits and commas are allowed."""
    if raw is None:
        return 0
    text = str(raw).strip().translate(BANGLA_DIGITS)
    text = text.replace(",", "").replace("Tk", "").replace("tk", "").strip()
    if text in ("", "-", "—"):
        return 0
    value = float(text)
    return int(round(value))


def parse_date(raw: object) -> Optional[date]:
    if raw is None:
        return None
    text = str(raw).strip().translate(BANGLA_DIGITS)
    if not text:
        return None
    parts = text.replace("/", "-").split("-")
    if len(parts) != 3:
        raise ValueError("expected YYYY-MM-DD date, got %r" % text)
    year, month, day = (int(p) for p in parts)
    return date(year, month, day)


def normalize_phone(raw: object) -> str:
    """Normalize a Bangladeshi mobile number to 01XXXXXXXXX form."""
    digits = re.sub(r"\D", "", str(raw or "").translate(BANGLA_DIGITS))
    if digits.startswith("880") and len(digits) == 13:
        digits = "0" + digits[3:]
    elif digits.startswith("88") and len(digits) == 12:
        digits = "0" + digits[2:]
    return digits


def mask_phone(raw: object) -> str:
    phone = normalize_phone(raw)
    if len(phone) >= 7:
        return phone[:3] + "****" + phone[-3:]
    return "***" if phone else ""


def _rows(text: str) -> List[Dict[str, str]]:
    reader = csv.DictReader(io.StringIO(text.strip("\ufeff")))
    out = []
    for row in reader:
        clean = {}
        for key, value in row.items():
            if key is None:
                continue
            clean[key.strip().lower()] = (value or "").strip()
        if any(clean.values()):
            out.append(clean)
    return out


def _parse_days(raw: str) -> Tuple[str, ...]:
    text = (raw or "").strip().lower()
    if text in ("", "daily", "everyday", "all"):
        return DAY_NAMES
    if text in ("weekdays", "office", "working"):
        # Bangladesh office week: Sunday to Thursday.
        return ("sun", "mon", "tue", "wed", "thu")
    days = []
    for token in re.split(r"[\s,;|/]+", text):
        token = token.strip()[:3]
        if token in DAY_NAMES and token not in days:
            days.append(token)
    return tuple(days) or DAY_NAMES


def _parse_slots(raw: str) -> Tuple[str, ...]:
    text = (raw or "").strip().lower()
    slots = tuple(s for s in SLOTS if s in text)
    return slots or ("lunch",)


@dataclass
class Subscriber:
    subscriber_id: str
    name: str
    phone: str
    area: str
    route: str
    days: Tuple[str, ...]
    slots: Tuple[str, ...]
    price_per_meal: int
    start_date: Optional[date]
    end_date: Optional[date]
    opening_balance: int
    status: str
    pause_from: Optional[date]
    pause_to: Optional[date]
    diet: str

    def is_paused_on(self, day: date) -> bool:
        if self.pause_from and self.pause_to:
            return self.pause_from <= day <= self.pause_to
        if self.pause_from:
            return day >= self.pause_from
        return False

    def expects_on(self, day: date, slot: str) -> bool:
        if slot not in self.slots:
            return False
        if DAY_NAMES[day.weekday()] not in self.days:
            return False
        if self.start_date and day < self.start_date:
            return False
        if self.end_date and day > self.end_date:
            return False
        return not self.is_paused_on(day)


@dataclass
class Delivery:
    day: date
    subscriber_id: str
    slot: str
    meals: int
    status: str
    protein: str
    charged: Optional[int]
    credit_given: int
    notice_hours: Optional[float]


@dataclass
class Payment:
    day: Optional[date]
    subscriber_id: str
    amount: int
    method: str
    trx_id: str


@dataclass
class AuditConfig:
    as_of: date
    notice_hours: float = 12.0
    low_balance_meals: int = 3
    expiry_warning_days: int = 7
    route_capacity: int = 0  # 0 disables the route-load check
    menu_repeat_days: int = 3


def parse_subscribers(text: str) -> List[Subscriber]:
    subscribers = []
    for row in _rows(text):
        subscribers.append(
            Subscriber(
                subscriber_id=row.get("subscriber_id", ""),
                name=row.get("name", ""),
                phone=row.get("phone", ""),
                area=row.get("area", ""),
                route=row.get("route", "") or row.get("area", ""),
                days=_parse_days(row.get("days", "")),
                slots=_parse_slots(row.get("slots", "")),
                price_per_meal=parse_amount(row.get("price_per_meal")),
                start_date=parse_date(row.get("start_date")),
                end_date=parse_date(row.get("end_date")),
                opening_balance=parse_amount(row.get("opening_balance")),
                status=(row.get("status") or "active").strip().lower(),
                pause_from=parse_date(row.get("pause_from")),
                pause_to=parse_date(row.get("pause_to")),
                diet=(row.get("diet") or "none").strip().lower().replace(" ", "_"),
            )
        )
    return subscribers


def parse_deliveries(text: str) -> List[Delivery]:
    deliveries = []
    for row in _rows(text):
        day = parse_date(row.get("date"))
        if day is None:
            continue
        status = (row.get("status") or DELIVERED).strip().lower().replace(" ", "_")
        if status not in DELIVERY_STATUSES:
            status = DELIVERED
        charged_raw = (row.get("charged") or "").strip()
        notice_raw = (row.get("notice_hours") or "").strip().translate(BANGLA_DIGITS)
        deliveries.append(
            Delivery(
                day=day,
                subscriber_id=row.get("subscriber_id", ""),
                slot=(row.get("slot") or "lunch").strip().lower(),
                meals=max(parse_amount(row.get("meals") or 1), 0),
                status=status,
                protein=(row.get("protein") or "").strip().lower(),
                charged=parse_amount(charged_raw) if charged_raw else None,
                credit_given=parse_amount(row.get("credit_given")),
                notice_hours=float(notice_raw) if notice_raw else None,
            )
        )
    return deliveries


def parse_payments(text: str) -> List[Payment]:
    payments = []
    for row in _rows(text):
        payments.append(
            Payment(
                day=parse_date(row.get("date")),
                subscriber_id=row.get("subscriber_id", ""),
                amount=parse_amount(row.get("amount")),
                method=(row.get("method") or "").strip().lower(),
                trx_id=(row.get("trx_id") or "").strip(),
            )
        )
    return payments


@dataclass
class SubscriberReport:
    subscriber: Subscriber
    delivered_meals: int = 0
    expected_charge: int = 0
    recorded_charge: int = 0
    payments_total: int = 0
    balance: int = 0
    meals_remaining: int = 0
    credit_due: int = 0
    overcharged: int = 0
    undercharged: int = 0
    late_cancel_leak: int = 0
    flags: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def flag(self, code: str, note: str) -> None:
        if code not in self.flags:
            self.flags.append(code)
        self.notes.append(note)

    @property
    def critical(self) -> bool:
        return bool(CRITICAL_FLAGS.intersection(self.flags))

    def to_dict(self) -> Dict[str, object]:
        sub = self.subscriber
        return {
            "subscriber_id": sub.subscriber_id,
            "name": sub.name,
            "phone_masked": mask_phone(sub.phone),
            "area": sub.area,
            "route": sub.route,
            "status": sub.status,
            "price_per_meal": sub.price_per_meal,
            "delivered_meals": self.delivered_meals,
            "expected_charge": self.expected_charge,
            "payments_total": self.payments_total,
            "balance": self.balance,
            "meals_remaining": self.meals_remaining,
            "credit_due": self.credit_due,
            "overcharged": self.overcharged,
            "undercharged": self.undercharged,
            "late_cancel_leak": self.late_cancel_leak,
            "flags": list(self.flags),
            "notes": list(self.notes),
            "draft_en": draft_en(self),
            "draft_bn": draft_bn(self),
        }


@dataclass
class AuditReport:
    as_of: date
    subscribers: List[SubscriberReport]
    route_loads: List[Dict[str, object]]
    unknown_rows: List[str]
    totals: Dict[str, int]

    @property
    def has_critical(self) -> bool:
        return bool(self.unknown_rows) or any(s.critical for s in self.subscribers)

    def to_dict(self) -> Dict[str, object]:
        return {
            "as_of": self.as_of.isoformat(),
            "totals": self.totals,
            "route_loads": self.route_loads,
            "unknown_rows": self.unknown_rows,
            "subscribers": [s.to_dict() for s in self.subscribers],
        }


def audit(
    subscribers: Sequence[Subscriber],
    deliveries: Sequence[Delivery],
    payments: Sequence[Payment],
    config: AuditConfig,
) -> AuditReport:
    by_id: Dict[str, SubscriberReport] = {
        s.subscriber_id: SubscriberReport(subscriber=s) for s in subscribers
    }
    unknown: List[str] = []

    # Duplicate phones usually mean one person subscribed twice.
    phone_owners: Dict[str, List[str]] = defaultdict(list)
    for sub in subscribers:
        phone = normalize_phone(sub.phone)
        if phone:
            phone_owners[phone].append(sub.subscriber_id)
    for phone, owners in phone_owners.items():
        if len(owners) > 1:
            for owner in owners:
                by_id[owner].flag(
                    "DUPLICATE_PHONE",
                    "phone %s also used by %s"
                    % (mask_phone(phone), ", ".join(o for o in owners if o != owner)),
                )

    seen_delivery: Counter = Counter()
    route_load: Counter = Counter()
    protein_streak: Dict[str, List[Tuple[date, str]]] = defaultdict(list)

    for delivery in sorted(deliveries, key=lambda d: (d.day, d.subscriber_id, d.slot)):
        report = by_id.get(delivery.subscriber_id)
        if report is None:
            unknown.append(
                "delivery %s %s %s: unknown subscriber"
                % (delivery.day.isoformat(), delivery.slot, delivery.subscriber_id)
            )
            continue
        sub = report.subscriber
        meal_value = delivery.meals * sub.price_per_meal

        key = (delivery.day, delivery.subscriber_id, delivery.slot)
        seen_delivery[key] += 1
        if seen_delivery[key] > 1 and delivery.status == DELIVERED:
            report.flag(
                "DUPLICATE_DELIVERY",
                "%s %s delivered more than once in the sheet"
                % (delivery.day.isoformat(), delivery.slot),
            )

        if delivery.status == DELIVERED:
            report.delivered_meals += delivery.meals
            report.expected_charge += meal_value
            route_load[(delivery.day, delivery.slot, sub.route)] += delivery.meals
            if delivery.protein:
                protein_streak[sub.subscriber_id].append((delivery.day, delivery.protein))
            if sub.is_paused_on(delivery.day):
                report.flag(
                    "DELIVERED_ON_PAUSE",
                    "%s %s cooked during pause %s..%s"
                    % (
                        delivery.day.isoformat(),
                        delivery.slot,
                        sub.pause_from,
                        sub.pause_to,
                    ),
                )
            elif sub.end_date and delivery.day > sub.end_date:
                report.flag(
                    "DELIVERED_AFTER_END",
                    "%s %s delivered after subscription end %s"
                    % (delivery.day.isoformat(), delivery.slot, sub.end_date),
                )
            elif not sub.expects_on(delivery.day, delivery.slot):
                report.flag(
                    "DELIVERED_OFF_PLAN",
                    "%s %s is outside the plan days/slots"
                    % (delivery.day.isoformat(), delivery.slot),
                )
            forbidden = DIET_FORBIDDEN.get(sub.diet)
            if forbidden is None:
                report.flag("UNKNOWN_DIET", "diet %r is not a known diet token" % sub.diet)
            elif delivery.protein in forbidden:
                report.flag(
                    "DIET_MISMATCH",
                    "%s %s served %s to a %s subscriber"
                    % (delivery.day.isoformat(), delivery.slot, delivery.protein, sub.diet),
                )
            if delivery.charged is not None:
                report.recorded_charge += delivery.charged
                if delivery.charged > meal_value:
                    report.overcharged += delivery.charged - meal_value
                    report.flag(
                        "OVERCHARGED",
                        "%s %s charged Tk %d for Tk %d of meals"
                        % (delivery.day.isoformat(), delivery.slot, delivery.charged, meal_value),
                    )
                elif delivery.charged < meal_value:
                    report.undercharged += meal_value - delivery.charged
                    report.flag(
                        "UNDERCHARGED",
                        "%s %s charged Tk %d for Tk %d of meals"
                        % (delivery.day.isoformat(), delivery.slot, delivery.charged, meal_value),
                    )
        elif delivery.status in (MISSED, CANCELLED_PROVIDER):
            due = max(meal_value - delivery.credit_given, 0)
            if due > 0:
                report.credit_due += due
                report.flag(
                    "MISSED_NO_CREDIT",
                    "%s %s %s, Tk %d credit still due"
                    % (delivery.day.isoformat(), delivery.slot, delivery.status, due),
                )
        elif delivery.status == CANCELLED_CUSTOMER:
            late = (
                delivery.notice_hours is not None
                and delivery.notice_hours < config.notice_hours
            )
            charged = delivery.charged or 0
            if late and charged < meal_value:
                leak = meal_value - charged
                report.late_cancel_leak += leak
                report.flag(
                    "LATE_CANCEL_UNCHARGED",
                    "%s %s cancelled %.1fh before delivery, Tk %d not charged"
                    % (delivery.day.isoformat(), delivery.slot, delivery.notice_hours, leak),
                )
            if charged:
                report.expected_charge += charged
                report.recorded_charge += charged

    seen_trx: Dict[str, str] = {}
    for payment in payments:
        report = by_id.get(payment.subscriber_id)
        if report is None:
            unknown.append(
                "payment %s %s: unknown subscriber"
                % (payment.day.isoformat() if payment.day else "?", payment.subscriber_id)
            )
            continue
        report.payments_total += payment.amount
        if payment.trx_id:
            owner = seen_trx.get(payment.trx_id)
            if owner is not None:
                report.flag(
                    "DUPLICATE_TRX",
                    "trx %s already recorded for %s" % (payment.trx_id, owner),
                )
            else:
                seen_trx[payment.trx_id] = payment.subscriber_id

    for report in by_id.values():
        sub = report.subscriber
        report.balance = (
            sub.opening_balance + report.payments_total - report.expected_charge
        )
        if sub.price_per_meal > 0:
            report.meals_remaining = report.balance // sub.price_per_meal
        if sub.status == "active":
            if report.balance < 0:
                report.flag(
                    "NEGATIVE_BALANCE",
                    "balance Tk %d; meals are being served on credit" % report.balance,
                )
            elif report.balance < config.low_balance_meals * sub.price_per_meal:
                report.flag(
                    "LOW_BALANCE",
                    "balance Tk %d covers about %d meal(s)"
                    % (report.balance, max(report.meals_remaining, 0)),
                )
            if sub.end_date:
                days_left = (sub.end_date - config.as_of).days
                if 0 <= days_left <= config.expiry_warning_days:
                    report.flag(
                        "EXPIRY_SOON",
                        "subscription ends %s (%d day(s) left)"
                        % (sub.end_date.isoformat(), days_left),
                    )
                elif days_left < 0:
                    report.flag(
                        "EXPIRED_ACTIVE",
                        "subscription ended %s but status is still active"
                        % sub.end_date.isoformat(),
                    )
        streak = protein_streak.get(sub.subscriber_id, [])
        run = 1
        for index in range(1, len(streak)):
            if streak[index][1] == streak[index - 1][1]:
                run += 1
                if run >= config.menu_repeat_days:
                    report.flag(
                        "MENU_REPEAT",
                        "%s served %d deliveries in a row" % (streak[index][1], run),
                    )
                    break
            else:
                run = 1

    route_loads: List[Dict[str, object]] = []
    for (day, slot, route), meals in sorted(route_load.items()):
        over = bool(config.route_capacity and meals > config.route_capacity)
        route_loads.append(
            {
                "date": day.isoformat(),
                "slot": slot,
                "route": route,
                "meals": meals,
                "capacity": config.route_capacity or None,
                "over_capacity": over,
            }
        )

    reports = sorted(
        by_id.values(),
        key=lambda r: (not r.critical, r.balance, r.subscriber.subscriber_id),
    )
    totals = {
        "subscribers": len(reports),
        "delivered_meals": sum(r.delivered_meals for r in reports),
        "expected_charge": sum(r.expected_charge for r in reports),
        "payments_total": sum(r.payments_total for r in reports),
        "credit_due": sum(r.credit_due for r in reports),
        "overcharged": sum(r.overcharged for r in reports),
        "undercharged": sum(r.undercharged for r in reports),
        "late_cancel_leak": sum(r.late_cancel_leak for r in reports),
        "negative_balance_total": sum(-r.balance for r in reports if r.balance < 0),
        "flagged_subscribers": sum(1 for r in reports if r.flags),
        "unknown_rows": len(unknown),
        "routes_over_capacity": sum(1 for r in route_loads if r["over_capacity"]),
    }
    return AuditReport(
        as_of=config.as_of,
        subscribers=reports,
        route_loads=route_loads,
        unknown_rows=unknown,
        totals=totals,
    )


def plan_meals(
    start: date,
    end: date,
    days: Iterable[str],
    slots: Iterable[str],
    price_per_meal: int,
    pauses: Sequence[Tuple[date, date]] = (),
) -> Dict[str, object]:
    """Count expected meals and cost for a plan over a date range."""
    if end < start:
        raise ValueError("end date is before start date")
    day_set = {d.strip().lower()[:3] for d in days}
    slot_list = [s for s in slots if s in SLOTS] or ["lunch"]
    dates: List[str] = []
    cursor = start
    while cursor <= end:
        paused = any(p_from <= cursor <= p_to for p_from, p_to in pauses)
        if DAY_NAMES[cursor.weekday()] in day_set and not paused:
            dates.append(cursor.isoformat())
        cursor += timedelta(days=1)
    meals = len(dates) * len(slot_list)
    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "delivery_days": len(dates),
        "slots": slot_list,
        "meals": meals,
        "price_per_meal": price_per_meal,
        "total": meals * price_per_meal,
        "dates": dates,
    }


def draft_en(report: SubscriberReport) -> str:
    sub = report.subscriber
    if "MISSED_NO_CREDIT" in report.flags:
        return (
            "Assalamu alaikum %s, sorry we missed your meal. "
            "Tk %d credit has been added to your tiffin balance."
            % (sub.name, report.credit_due)
        )
    if report.balance < 0:
        return (
            "Assalamu alaikum %s, your tiffin balance is Tk %d. "
            "Please renew so we can keep your meals running without a break."
            % (sub.name, report.balance)
        )
    if "LOW_BALANCE" in report.flags:
        return (
            "Assalamu alaikum %s, your tiffin balance is Tk %d "
            "(about %d meal(s) left). Please renew when convenient."
            % (sub.name, report.balance, max(report.meals_remaining, 0))
        )
    if "EXPIRY_SOON" in report.flags and sub.end_date:
        return (
            "Assalamu alaikum %s, your tiffin subscription ends on %s. "
            "Reply to renew for the next month." % (sub.name, sub.end_date.isoformat())
        )
    return ""


def draft_bn(report: SubscriberReport) -> str:
    sub = report.subscriber
    if "MISSED_NO_CREDIT" in report.flags:
        return (
            "আসসালামু আলাইকুম %s, আপনার খাবার পৌঁছাতে না পারায় দুঃখিত। "
            "আপনার টিফিন ব্যালেন্সে %d টাকা ক্রেডিট যোগ করা হয়েছে।"
            % (sub.name, report.credit_due)
        )
    if report.balance < 0:
        return (
            "আসসালামু আলাইকুম %s, আপনার টিফিন ব্যালেন্স %d টাকা। "
            "খাবার বন্ধ না হতে অনুগ্রহ করে রিনিউ করুন।" % (sub.name, report.balance)
        )
    if "LOW_BALANCE" in report.flags:
        return (
            "আসসালামু আলাইকুম %s, আপনার টিফিন ব্যালেন্স %d টাকা "
            "(আর প্রায় %d বেলা খাবার বাকি)। সুবিধামতো রিনিউ করুন।"
            % (sub.name, report.balance, max(report.meals_remaining, 0))
        )
    if "EXPIRY_SOON" in report.flags and sub.end_date:
        return (
            "আসসালামু আলাইকুম %s, আপনার টিফিন সাবস্ক্রিপশন %s তারিখে শেষ হচ্ছে। "
            "পরের মাসের জন্য রিনিউ করতে রিপ্লাই দিন।"
            % (sub.name, sub.end_date.isoformat())
        )
    return ""


def render_text(report: AuditReport) -> str:
    lines = ["Tiffin Box Guard audit as of %s" % report.as_of.isoformat(), ""]
    totals = report.totals
    lines.append(
        "Subscribers %(subscribers)d | delivered meals %(delivered_meals)d | "
        "expected charge Tk %(expected_charge)d | payments Tk %(payments_total)d"
        % totals
    )
    lines.append(
        "Credit due Tk %(credit_due)d | overcharged Tk %(overcharged)d | "
        "undercharged Tk %(undercharged)d | late-cancel leak Tk %(late_cancel_leak)d | "
        "negative balances Tk %(negative_balance_total)d" % totals
    )
    lines.append("")
    for item in report.subscribers:
        sub = item.subscriber
        lines.append(
            "%s %s (%s, %s) balance Tk %d, %d meal(s) delivered, %d left"
            % (
                sub.subscriber_id,
                sub.name,
                mask_phone(sub.phone),
                sub.area or sub.route,
                item.balance,
                item.delivered_meals,
                max(item.meals_remaining, 0),
            )
        )
        for note in item.notes:
            lines.append("  - %s" % note)
        draft = draft_en(item)
        if draft:
            lines.append("  draft: %s" % draft)
    if report.unknown_rows:
        lines.append("")
        lines.append("Unknown rows:")
        for row in report.unknown_rows:
            lines.append("  - %s" % row)
    over = [r for r in report.route_loads if r["over_capacity"]]
    if over:
        lines.append("")
        lines.append("Routes over capacity:")
        for route in over:
            lines.append(
                "  - %s %s %s: %d meals (capacity %s)"
                % (route["date"], route["slot"], route["route"], route["meals"], route["capacity"])
            )
    return "\n".join(lines) + "\n"


def render_csv(report: AuditReport) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "subscriber_id",
            "name",
            "phone_masked",
            "area",
            "route",
            "status",
            "delivered_meals",
            "expected_charge",
            "payments_total",
            "balance",
            "meals_remaining",
            "credit_due",
            "overcharged",
            "undercharged",
            "late_cancel_leak",
            "flags",
        ]
    )
    for item in report.subscribers:
        sub = item.subscriber
        writer.writerow(
            [
                sub.subscriber_id,
                sub.name,
                mask_phone(sub.phone),
                sub.area,
                sub.route,
                sub.status,
                item.delivered_meals,
                item.expected_charge,
                item.payments_total,
                item.balance,
                item.meals_remaining,
                item.credit_due,
                item.overcharged,
                item.undercharged,
                item.late_cancel_leak,
                ";".join(item.flags),
            ]
        )
    return buffer.getvalue()
