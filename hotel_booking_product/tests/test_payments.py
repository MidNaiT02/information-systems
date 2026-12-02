"""Payment lifecycle and simulated gateway failure tests."""
import os
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0, os.path.dirname(__file__))
from test_api import Base


class PaymentAuditTests(Base):
    def test_simulated_payment_failure_is_ignored_outside_test_environment(self):
        with patch.dict(os.environ, {"APP_ENV": "development"}):
            status, payload, _ = self.book(room="103", ci=__import__('test_api').d(20),
                co=__import__('test_api').d(22), email="dev-sim@example.kz", simulate_payment_failure=True)
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload["payment_status"], "Paid")

    def test_booking_succeeds_when_smtp_worker_fails_and_email_stays_in_outbox(self):
        import server
        from unittest.mock import patch
        with patch.dict(os.environ, {"SMTP_HOST": "smtp.invalid"}), \
             patch.object(server.db, "send_transactional_email", side_effect=OSError("SMTP unavailable")):
            status, payload, _ = self.book(room="113", ci=__import__('test_api').d(25),
                co=__import__('test_api').d(27), email="smtp-failure@example.kz")
        self.assertEqual(status, 201, payload)
        row = self.conn.execute("SELECT status,channel FROM emails WHERE reservation_id=?", (payload["reservation_id"],)).fetchone()
        self.assertEqual((row["status"], row["channel"]), ("Failed", "smtp"))
