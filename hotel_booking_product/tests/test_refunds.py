"""Refund policy and append-only financial adjustment regression tests."""
import os
import sys
import unittest
from datetime import datetime, timedelta
sys.path.insert(0, os.path.dirname(__file__))
from test_api import Base, d
import db
import enhancements


class RefundAuditTests(Base):
    def test_same_dates_and_same_locked_rate_produce_zero_price_delta(self):
        reservation = self.book(room="107", ci=d(40), co=d(42), email="price-delta@example.kz")[1]
        result = db.modify_reservation(self.conn, reservation["reservation_id"], d(40), d(42), "Manager")
        self.assertEqual(result["difference"], 0)

    def test_refund_schedule_is_stable_for_key_windows(self):
        fixed = datetime(2026, 12, 2, 10, 0)
        expected = {5: 100, 2: 95, 1: 90, 0: 80, -1: 0}
        for days, pct in expected.items():
            day = (fixed.date() + timedelta(days=days)).isoformat()
            self.assertEqual(enhancements.refund_percent(day, fixed)["refund_percent"], pct)

    def test_checked_in_reservation_cannot_use_guest_cancellation(self):
        reservation = self.book(room="108", ci=d(0), co=d(3), email="active-stay@example.kz")[1]
        self.conn.execute("UPDATE reservations SET checked_in_at='2026-12-02 08:00:00' WHERE reservation_id=?", (reservation["reservation_id"],))
        with self.assertRaises(db.BookingError) as caught:
            db.cancel_reservation(self.conn, reservation["reservation_id"], "Guest")
        self.assertEqual(caught.exception.code, "already_checked_in")

    def test_addon_cancellation_appends_negative_revenue_and_refund_without_deleting_source(self):
        reservation = self.book(room="111", ci=d(45), co=d(47), email="addon-cancel@example.kz",
                                add_ons=["breakfast"])[1]
        rid = reservation["reservation_id"]
        result = enhancements.cancel_addon(self.conn, rid, "breakfast")
        self.assertEqual(result["refunded"], 6000)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM reservation_addons WHERE reservation_id=? AND addon_key='breakfast'", (rid,)).fetchone()[0], 1)
        self.assertIsNotNone(self.conn.execute("SELECT cancelled_at FROM reservation_addons WHERE reservation_id=? AND addon_key='breakfast'", (rid,)).fetchone()[0])
        self.assertEqual(self.conn.execute("SELECT amount FROM revenue_adjustments WHERE reservation_id=?", (rid,)).fetchone()[0], -6000)
        self.assertTrue(self.conn.execute("SELECT 1 FROM payments WHERE reservation_id=? AND status='Refunded' AND amount=6000", (rid,)).fetchone())
        self.assertEqual(self.conn.execute("SELECT SUM(unit_price*quantity) FROM reservation_addons WHERE reservation_id=? AND cancelled_at IS NULL", (rid,)).fetchone()[0] or 0, 0)
        with self.assertRaises(db.BookingError):
            enhancements.cancel_addon(self.conn, rid, "breakfast")

    def test_staff_early_checkout_completes_stay_and_records_audit_event(self):
        reservation = self.book(room="112", ci=d(0), co=d(3), email="early-checkout@example.kz")[1]
        rid = reservation["reservation_id"]
        self.conn.execute("UPDATE reservations SET checked_in_at='2026-12-02 08:00:00' WHERE reservation_id=?", (rid,))
        cookie, csrf = self.login("frontdesk")
        status, payload, _ = __import__('test_api').call(
            "POST", f"/api/staff/reservations/{rid}/early-check-out", {}, cookie=cookie, csrf=csrf)
        self.assertEqual(status, 200, payload)
        row = self.conn.execute("SELECT status,checked_out_at FROM reservations WHERE reservation_id=?", (rid,)).fetchone()
        self.assertEqual(row["status"], "Completed")
        self.assertIsNotNone(row["checked_out_at"])
        self.assertTrue(self.conn.execute(
            "SELECT 1 FROM audit_events WHERE action='early_check_out' AND details LIKE ?", (f"%reservation {rid}%",)).fetchone())
