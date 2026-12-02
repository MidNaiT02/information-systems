"""Audit regressions for booking validation, concurrency and API edge cases."""
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from test_api import Base, call, d
import db


class BookingAuditTests(Base):
    def test_booking_window_rejects_more_than_365_days(self):
        too_far = (date.today() + timedelta(days=366)).isoformat()
        next_day = (date.fromisoformat(too_far) + timedelta(days=1)).isoformat()
        status, payload, _ = call("GET", f"/api/rooms/search?check_in={too_far}&check_out={next_day}")
        self.assertEqual((status, payload["code"]), (400, "date_out_of_range"))

    def test_booking_requires_canonical_internal_room_id(self):
        body = self.booking_body(room="101", ci=d(10), co=d(12), email="room-format@example.kz")
        body["room_id"] = f"0{body['room_id']}"
        token, csrf = self.guest_session(body["email"])
        status, payload, _ = call("POST", "/api/bookings", body, cookie=token, csrf=csrf, cookie_name="guest_session")
        self.assertEqual((status, payload["code"]), (400, "bad_room_id"))

    def test_explicit_null_addons_is_422(self):
        body = self.booking_body(room="101", ci=d(10), co=d(12), email="null-addon@example.kz", add_ons=None)
        token, csrf = self.guest_session(body["email"])
        status, payload, _ = call("POST", "/api/bookings", body, cookie=token, csrf=csrf, cookie_name="guest_session")
        self.assertEqual((status, payload["code"]), (422, "bad_addon"))

    def test_ten_concurrent_bookings_for_one_room_create_exactly_one_confirmed_stay(self):
        room_id = self.room_id("102")
        ci, co = d(80), d(82)
        def reserve(i):
            conn = db.connect()
            try:
                return db.book_room(conn, room_id, ci, co, "Card", f"Concurrency {i}", "+77001234567",
                                    f"race{i}@example.kz")
            except db.BookingError as exc:
                return exc.status
            finally:
                conn.close()
        with ThreadPoolExecutor(max_workers=10) as pool:
            outcomes = list(pool.map(reserve, range(10)))
        confirmed = self.conn.execute(
            "SELECT COUNT(*) FROM reservations WHERE room_id=? AND status='Confirmed' AND check_in=? AND check_out=?",
            (room_id, ci, co)).fetchone()[0]
        self.assertEqual(confirmed, 1)
        self.assertEqual(sum(isinstance(x, dict) for x in outcomes), 1)

    def test_check_in_and_out_for_missing_reservations_return_404(self):
        token, csrf = self.login("frontdesk")
        for action in ("check-in", "check-out"):
            status, payload, _ = call("POST", f"/api/staff/reservations/999999/{action}", {}, cookie=token, csrf=csrf)
            self.assertEqual((status, payload["code"]), (404, "not_found"))
