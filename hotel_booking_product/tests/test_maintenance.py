"""Transactional maintenance-block enforcement tests."""
import os
import sys
import unittest
sys.path.insert(0, os.path.dirname(__file__))
from test_api import Base, d
import enhancements
import db


class MaintenanceAuditTests(Base):
    def test_maintenance_creation_rejects_an_existing_confirmed_reservation(self):
        reservation = self.book(room="104", ci=d(30), co=d(33), email="maintenance-clash@example.kz")[1]
        with self.assertRaises(ValueError):
            enhancements.create_ticket(self.conn, None, "Plumbing repair", d(31), d(32), room_number="104")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM maintenance_tickets WHERE room_id=?", (reservation["room_id"],)).fetchone()[0], 0)

    def test_service_checks_maintenance_and_booking_overlap(self):
        room_id = self.room_id("106")
        enhancements.create_ticket(self.conn, None, "Electrical repair", d(35), d(38), room_number="106")
        with self.assertRaises(db.BookingError) as caught:
            db.book_room(self.conn, room_id, d(36), d(37), "Card", "Test", "+77001234567", "repair@example.kz")
        self.assertEqual(caught.exception.code, "room_maintenance")
