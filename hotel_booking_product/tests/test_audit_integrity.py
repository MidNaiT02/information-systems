"""Canonical append-only audit event storage tests."""
import os
import sys
import sqlite3
import unittest
sys.path.insert(0, os.path.dirname(__file__))
from test_api import Base
import db


class AuditIntegrityTests(Base):
    def test_audit_log_is_only_a_compatibility_view(self):
        obj = self.conn.execute("SELECT type FROM sqlite_master WHERE name='audit_log'").fetchone()
        self.assertEqual(obj["type"], "view")
        db.audit(self.conn, "unit@example.kz", "audit_test", "detail")
        self.assertTrue(self.conn.execute("SELECT 1 FROM audit_events WHERE action='audit_test'").fetchone())

    def test_update_and_delete_are_rejected_on_canonical_events(self):
        db.audit(self.conn, "unit@example.kz", "immutable", "record")
        event_id = self.conn.execute("SELECT MAX(event_id) FROM audit_events").fetchone()[0]
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE audit_events SET details='altered' WHERE event_id=?", (event_id,))
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("DELETE FROM audit_events WHERE event_id=?", (event_id,))

    def test_required_audit_indexes_exist(self):
        indexes = {row[1] for row in self.conn.execute("PRAGMA index_list(audit_events)")}
        self.assertTrue({"idx_audit_events_time", "idx_audit_events_actor_id", "idx_audit_events_action_only"}.issubset(indexes))
