# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Abu Samet Ibna Haque
import json
import subprocess
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tiffin_box_guard import (  # noqa: E402
    AuditConfig,
    audit,
    mask_phone,
    normalize_phone,
    parse_deliveries,
    parse_payments,
    parse_subscribers,
    plan_meals,
    render_csv,
    render_text,
)
from tiffin_box_guard.core import parse_amount  # noqa: E402

SUBS = """subscriber_id,name,phone,area,route,days,slots,price_per_meal,start_date,end_date,opening_balance,status,pause_from,pause_to,diet
S1,Rahim Uddin,01700000001,Mirpur,mirpur,"sun,mon,tue,wed,thu",lunch,150,2026-12-01,2027-01-31,0,active,,,none
S2,Fatema Begum,+8801800000002,Dhanmondi,dhanmondi,"sat,sun,mon,tue,wed,thu",lunch,180,2026-12-01,2027-01-31,0,active,2026-12-24,2026-12-26,veg
"""

AS_OF = date(2026, 12, 27)


def run_audit(deliveries="", payments="", subs=SUBS, **kwargs):
    return audit(
        parse_subscribers(subs),
        parse_deliveries("date,subscriber_id,slot,meals,status,protein,charged,credit_given,notice_hours\n" + deliveries),
        parse_payments("date,subscriber_id,amount,method,trx_id\n" + payments),
        AuditConfig(as_of=AS_OF, **kwargs),
    )


def by_id(report, subscriber_id):
    return next(s for s in report.subscribers if s.subscriber.subscriber_id == subscriber_id)


class ParsingTests(unittest.TestCase):
    def test_bangla_digit_amount(self):
        self.assertEqual(parse_amount("১,৫০০"), 1500)
        self.assertEqual(parse_amount(""), 0)

    def test_phone_normalize_and_mask(self):
        self.assertEqual(normalize_phone("+880 1700-000001"), "01700000001")
        self.assertEqual(mask_phone("01700000001"), "017****001")

    def test_office_week_days(self):
        subs = parse_subscribers(
            "subscriber_id,name,phone,area,route,days,slots,price_per_meal,start_date,end_date,opening_balance,status,pause_from,pause_to,diet\n"
            "S9,Test Person,01700000009,Mirpur,mirpur,office,lunch,150,2026-12-01,2027-01-31,0,active,,,none\n"
        )
        self.assertEqual(subs[0].days, ("sun", "mon", "tue", "wed", "thu"))

    def test_lunch_and_dinner_slots(self):
        subs = parse_subscribers(SUBS.replace(",lunch,150,", ',"lunch,dinner",150,'))
        self.assertEqual(subs[0].slots, ("lunch", "dinner"))


class AuditTests(unittest.TestCase):
    def test_balance_and_meals_remaining(self):
        report = run_audit(
            "2026-12-21,S1,lunch,1,delivered,chicken,150,,\n",
            "2026-12-01,S1,1000,bkash,TRX1\n",
        )
        s1 = by_id(report, "S1")
        self.assertEqual(s1.balance, 850)
        self.assertEqual(s1.meals_remaining, 5)
        self.assertEqual(s1.flags, [])

    def test_missed_delivery_credit_due(self):
        report = run_audit("2026-12-21,S1,lunch,2,missed,,0,100,\n")
        s1 = by_id(report, "S1")
        self.assertEqual(s1.credit_due, 200)
        self.assertIn("MISSED_NO_CREDIT", s1.flags)
        self.assertTrue(report.has_critical)

    def test_missed_with_full_credit_is_clean(self):
        report = run_audit(
            "2026-12-21,S1,lunch,1,cancelled_by_provider,,0,150,\n",
            "2026-12-01,S1,1000,bkash,TRX1\n",
        )
        self.assertEqual(by_id(report, "S1").credit_due, 0)

    def test_delivered_on_pause_and_diet_mismatch(self):
        report = run_audit(
            "2026-12-24,S2,lunch,1,delivered,chicken,180,,\n",
            "2026-12-01,S2,3000,bkash,TRX2\n",
        )
        s2 = by_id(report, "S2")
        self.assertIn("DELIVERED_ON_PAUSE", s2.flags)
        self.assertIn("DIET_MISMATCH", s2.flags)

    def test_late_cancel_leak(self):
        report = run_audit("2026-12-21,S1,lunch,1,cancelled_by_customer,,,0,2\n")
        s1 = by_id(report, "S1")
        self.assertEqual(s1.late_cancel_leak, 150)
        self.assertIn("LATE_CANCEL_UNCHARGED", s1.flags)

    def test_early_cancel_is_not_a_leak(self):
        report = run_audit(
            "2026-12-21,S1,lunch,1,cancelled_by_customer,,,0,24\n",
            "2026-12-01,S1,1000,bkash,TRX1\n",
        )
        self.assertEqual(by_id(report, "S1").late_cancel_leak, 0)

    def test_late_cancel_charged_counts_toward_balance(self):
        report = run_audit(
            "2026-12-21,S1,lunch,1,cancelled_by_customer,,150,0,2\n",
            "2026-12-01,S1,1000,bkash,TRX1\n",
        )
        s1 = by_id(report, "S1")
        self.assertEqual(s1.late_cancel_leak, 0)
        self.assertEqual(s1.balance, 850)

    def test_duplicate_delivery_and_unknown_subscriber(self):
        report = run_audit(
            "2026-12-21,S1,lunch,1,delivered,chicken,150,,\n"
            "2026-12-21,S1,lunch,1,delivered,chicken,150,,\n"
            "2026-12-21,S99,lunch,1,delivered,chicken,150,,\n",
            "2026-12-01,S1,1000,bkash,TRX1\n",
        )
        self.assertIn("DUPLICATE_DELIVERY", by_id(report, "S1").flags)
        self.assertEqual(report.totals["unknown_rows"], 1)

    def test_duplicate_trx(self):
        report = run_audit(
            "",
            "2026-12-01,S1,1000,bkash,TRXSAME\n2026-12-02,S2,1000,bkash,TRXSAME\n",
        )
        self.assertIn("DUPLICATE_TRX", by_id(report, "S2").flags)

    def test_over_and_undercharged(self):
        report = run_audit(
            "2026-12-21,S1,lunch,1,delivered,chicken,170,,\n"
            "2026-12-22,S1,lunch,1,delivered,fish,120,,\n",
            "2026-12-01,S1,1000,bkash,TRX1\n",
        )
        s1 = by_id(report, "S1")
        self.assertEqual(s1.overcharged, 20)
        self.assertEqual(s1.undercharged, 30)

    def test_negative_and_low_balance(self):
        report = run_audit(
            "2026-12-21,S1,lunch,1,delivered,chicken,150,,\n",
            "2026-12-01,S1,100,bkash,TRX1\n",
        )
        self.assertIn("NEGATIVE_BALANCE", by_id(report, "S1").flags)
        report = run_audit("", "2026-12-01,S1,300,bkash,TRX1\n")
        self.assertIn("LOW_BALANCE", by_id(report, "S1").flags)

    def test_expiry_soon_and_expired_active(self):
        subs = SUBS.replace("2027-01-31,0,active,,,none", "2026-12-30,0,active,,,none")
        report = run_audit("", "2026-12-01,S1,5000,bkash,TRX1\n", subs=subs)
        self.assertIn("EXPIRY_SOON", by_id(report, "S1").flags)
        subs = SUBS.replace("2027-01-31,0,active,,,none", "2026-12-20,0,active,,,none")
        report = run_audit("", "2026-12-01,S1,5000,bkash,TRX1\n", subs=subs)
        self.assertIn("EXPIRED_ACTIVE", by_id(report, "S1").flags)

    def test_delivered_after_end_is_critical(self):
        subs = SUBS.replace("2027-01-31,0,active,,,none", "2026-12-20,0,active,,,none")
        report = run_audit(
            "2026-12-21,S1,lunch,1,delivered,chicken,150,,\n",
            "2026-12-01,S1,5000,bkash,TRX1\n",
            subs=subs,
        )
        self.assertIn("DELIVERED_AFTER_END", by_id(report, "S1").flags)
        self.assertTrue(by_id(report, "S1").critical)

    def test_menu_repeat(self):
        rows = "".join(
            "2026-12-%d,S1,lunch,1,delivered,chicken,150,,\n" % day
            for day in (21, 22, 23)
        )
        report = run_audit(rows, "2026-12-01,S1,5000,bkash,TRX1\n")
        self.assertIn("MENU_REPEAT", by_id(report, "S1").flags)

    def test_route_capacity(self):
        report = run_audit(
            "2026-12-21,S1,lunch,5,delivered,chicken,750,,\n",
            "2026-12-01,S1,5000,bkash,TRX1\n",
            route_capacity=3,
        )
        self.assertEqual(report.totals["routes_over_capacity"], 1)

    def test_duplicate_phone(self):
        subs = SUBS.replace("+8801800000002", "01700000001")
        report = run_audit("", "", subs=subs)
        self.assertIn("DUPLICATE_PHONE", by_id(report, "S1").flags)

    def test_drafts_en_bn_and_masking(self):
        report = run_audit("2026-12-21,S1,lunch,1,missed,,0,0,\n")
        data = by_id(report, "S1").to_dict()
        self.assertIn("credit", data["draft_en"])
        self.assertIn("ক্রেডিট", data["draft_bn"])
        self.assertNotIn("01700000001", render_text(report))
        self.assertIn("017****001", render_csv(report))


class PlanTests(unittest.TestCase):
    def test_office_week_plan_with_pause(self):
        # 2026-12-27 is a Sunday; Sun-Thu lunch for two weeks, one pause day.
        result = plan_meals(
            date(2026, 12, 27),
            date(2027, 1, 7),
            ["sun", "mon", "tue", "wed", "thu"],
            ["lunch"],
            150,
            pauses=[(date(2026, 12, 31), date(2026, 12, 31))],
        )
        self.assertEqual(result["delivery_days"], 9)
        self.assertEqual(result["meals"], 9)
        self.assertEqual(result["total"], 1350)

    def test_lunch_and_dinner_doubles_meals(self):
        result = plan_meals(
            date(2026, 12, 27), date(2026, 12, 31),
            ["sun", "mon", "tue", "wed", "thu"], ["lunch", "dinner"], 100,
        )
        self.assertEqual(result["meals"], 10)
        self.assertEqual(result["total"], 1000)

    def test_reversed_range_raises(self):
        with self.assertRaises(ValueError):
            plan_meals(date(2027, 1, 2), date(2027, 1, 1), ["sun"], ["lunch"], 100)


class ExampleAndCliTests(unittest.TestCase):
    def test_bundled_examples(self):
        report = audit(
            parse_subscribers((ROOT / "examples/subscribers.csv").read_text()),
            parse_deliveries((ROOT / "examples/deliveries.csv").read_text()),
            parse_payments((ROOT / "examples/payments.csv").read_text()),
            AuditConfig(as_of=AS_OF, route_capacity=1),
        )
        self.assertEqual(report.totals["delivered_meals"], 13)
        self.assertEqual(report.totals["credit_due"], 150)
        self.assertEqual(report.totals["late_cancel_leak"], 200)
        self.assertEqual(report.totals["overcharged"], 40)
        self.assertEqual(by_id(report, "S3").balance, -260)
        self.assertTrue(report.has_critical)

    def test_cli_audit_json_and_strict(self):
        proc = subprocess.run(
            [
                sys.executable, "-m", "tiffin_box_guard", "audit",
                "--subscribers", "examples/subscribers.csv",
                "--deliveries", "examples/deliveries.csv",
                "--payments", "examples/payments.csv",
                "--as-of", "2026-12-27", "--format", "json", "--strict",
            ],
            cwd=ROOT, capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 1)
        data = json.loads(proc.stdout)
        self.assertEqual(data["totals"]["credit_due"], 150)

    def test_cli_plan_text(self):
        proc = subprocess.run(
            [
                sys.executable, "-m", "tiffin_box_guard", "plan",
                "--from", "2026-12-27", "--to", "2026-12-31",
                "--days", "sun,mon,tue,wed,thu", "--slots", "lunch", "--price", "150",
            ],
            cwd=ROOT, capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("5 meal(s)", proc.stdout)
        self.assertIn("Tk 750", proc.stdout)


if __name__ == "__main__":
    unittest.main()
