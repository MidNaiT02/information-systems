"""Regression tests for secure, credential-free source packaging defaults."""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
from test_env import FRONTDESK_PASSWORD, MANAGER_PASSWORD
import db  # noqa: E402


class SubmissionHygieneTests(unittest.TestCase):
    def test_new_database_fails_before_creation_when_staff_passwords_are_missing(self):
        with tempfile.TemporaryDirectory() as temp:
            path = os.path.join(temp, "must-not-be-created.db")
            with patch.object(db, "STAFF_SEED", [
                ("Front Desk", "FrontDesk", "frontdesk@hotel.example", ""),
                ("Manager", "Manager", "manager@hotel.example", ""),
            ]):
                with self.assertRaisesRegex(RuntimeError, "FRONTDESK_PASSWORD and MANAGER_PASSWORD"):
                    db.init_db(path=path, demo_data=False)
            self.assertFalse(os.path.exists(path))

    def test_loyalty_demo_profiles_do_not_create_login_accounts_without_local_passwords(self):
        with tempfile.TemporaryDirectory() as temp:
            path = os.path.join(temp, "demo-without-login-secrets.db")
            with patch.dict(os.environ, {
                "FRONTDESK_PASSWORD": FRONTDESK_PASSWORD,
                "MANAGER_PASSWORD": MANAGER_PASSWORD,
                "DEMO_NONE_PASSWORD": "",
                "DEMO_SILVER_PASSWORD": "",
                "DEMO_GOLD_PASSWORD": "",
                "DEMO_PLATINUM_PASSWORD": "",
            }):
                db.init_db(path=path, demo_data=True, records=0)
            conn = db.connect(path)
            try:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM demo_loyalty_profiles").fetchone()[0], 4)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM guest_accounts").fetchone()[0], 0)
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
