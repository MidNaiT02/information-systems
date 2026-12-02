"""No-show classification, loyalty and review eligibility tests."""
import os
import sys
import tempfile
import sqlite3
import unittest
from datetime import date, timedelta
sys.path.insert(0, os.path.dirname(__file__))
from test_api import Base, call
import db
import security


class NoShowAuditTests(Base):
    def test_past_unchecked_out_reservation_is_no_show_not_completed(self):
        guest_id = self.conn.execute("INSERT INTO guests(full_name,phone,email) VALUES('No Show','+77001234567','noshow@example.kz')").lastrowid
        room_id = self.room_id("109")
        check_in = (date.today() - timedelta(days=3)).isoformat()
        check_out = (date.today() - timedelta(days=1)).isoformat()
        rid = self.conn.execute("INSERT INTO reservations(guest_id,room_id,check_in,check_out,status,total_price,nightly_rate) VALUES(?,?,?,?,'Confirmed',25000,25000)",
                                (guest_id, room_id, check_in, check_out)).lastrowid
        db.complete_past_reservations(self.conn)
        row = self.conn.execute("SELECT status,no_show,checked_out_at FROM reservations WHERE reservation_id=?", (rid,)).fetchone()
        self.assertEqual((row["status"], row["no_show"], row["checked_out_at"]), ("No-show", 1, None))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM reservations WHERE guest_id=? AND status='Completed'", (guest_id,)).fetchone()[0], 0)

    def test_legacy_status_constraint_migrates_with_all_rows_and_foreign_keys(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "legacy.db")
            schema_path = os.path.join(os.path.dirname(__file__), "..", "backend", "schema.sql")
            schema = open(schema_path, encoding="utf-8").read().replace(",'No-show'", "")
            conn = sqlite3.connect(path)
            conn.executescript(schema)
            guest_id = conn.execute("INSERT INTO guests(full_name,phone,email) VALUES('Old','+77001234567','old@example.kz')").lastrowid
            conn.execute("INSERT INTO reservations(guest_id,room_id,check_in,check_out,status,total_price,nightly_rate) VALUES(?,?, '2026-12-10','2026-12-11','Confirmed',25000,25000)", (guest_id, 1))
            conn.commit(); conn.close()
            db.migrate(path)
            conn = sqlite3.connect(path)
            try:
                self.assertIn("'No-show'", conn.execute("SELECT sql FROM sqlite_master WHERE name='reservations'").fetchone()[0])
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM reservations").fetchone()[0], 1)
                self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
                conn.execute("UPDATE reservations SET status='No-show',no_show=1 WHERE reservation_id=1")
            finally:
                conn.close()

    def test_no_show_cannot_submit_review(self):
        token, csrf = self.guest_session("review-noshow@example.kz")
        guest_id = self.conn.execute("SELECT guest_id FROM guests WHERE email='review-noshow@example.kz'").fetchone()[0]
        rid = self.conn.execute("INSERT INTO reservations(guest_id,room_id,check_in,check_out,status,total_price,nightly_rate) VALUES(?,?,?,?,'No-show',25000,25000)",
                                (guest_id, self.room_id("110"), (date.today()-timedelta(days=3)).isoformat(), (date.today()-timedelta(days=1)).isoformat())).lastrowid
        status, payload, _ = call("POST", "/api/reviews", {"reservation_id": rid, "rating": 5}, cookie=token, csrf=csrf, cookie_name="guest_session")
        self.assertEqual((status, payload["code"]), (400, "review_failed"))
