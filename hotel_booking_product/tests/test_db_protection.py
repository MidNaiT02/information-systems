"""The activity log cannot be edited or deleted, and the database file is private."""
import os
import sqlite3
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
from test_env import FRONTDESK_PASSWORD, MANAGER_PASSWORD
import db  # noqa: E402


class DatabaseProtectionTests(unittest.TestCase):
    def test_audit_log_is_append_only_and_file_is_private(self):
        with tempfile.TemporaryDirectory() as temp:
            path = os.path.join(temp, "hotel.db")
            db.init_db(path=path, demo_data=False)
            conn = db.connect(path)
            try:
                conn.execute("INSERT INTO audit_log(actor, action) VALUES ('test','created')")   # compatibility view appends to canonical table
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM audit_events WHERE action='created'").fetchone()[0], 1)
                with self.assertRaises(sqlite3.DatabaseError):
                    conn.execute("UPDATE audit_log SET action='changed'")
                with self.assertRaises(sqlite3.DatabaseError):
                    conn.execute("DELETE FROM audit_log")
                with self.assertRaises(sqlite3.DatabaseError):
                    conn.execute("UPDATE audit_events SET action='changed'")
                with self.assertRaises(sqlite3.DatabaseError):
                    conn.execute("DELETE FROM audit_events")
            finally:
                conn.close()
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def test_security_cutover_revokes_existing_sessions_and_rotates_qr_secret_once(self):
        with tempfile.TemporaryDirectory() as temp:
            path = os.path.join(temp, "hotel.db")
            db.init_db(path=path, demo_data=False)
            conn = db.connect(path)
            conn.execute("DELETE FROM security_migrations WHERE version='security_cutover_2026_12'")
            conn.execute("INSERT INTO sessions(token_hash,staff_id,csrf_token,expires_at) VALUES(?,?,?,?)", ("old-session",1,"old-csrf","2999-01-01 00:00:00"))
            guest_id = conn.execute("INSERT INTO guests(full_name,phone,email) VALUES('Test Guest','+77000000000','session-test@example.kz')").lastrowid
            conn.execute("INSERT INTO guest_accounts(guest_id,salt,password_hash) VALUES(?,'00','00')", (guest_id,))
            account_id = conn.execute("SELECT account_id FROM guest_accounts WHERE guest_id=?", (guest_id,)).fetchone()[0]
            conn.execute("INSERT INTO guest_sessions(token_hash,account_id,csrf_token,expires_at) VALUES(?,?,?,?)", ("old-guest-session",account_id,"old-csrf","2999-01-01 00:00:00"))
            old_secret = conn.execute("SELECT value FROM app_secrets WHERE name='pass_secret'").fetchone()[0]
            conn.close()
            db.migrate(path)
            conn = db.connect(path)
            try:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM guest_sessions").fetchone()[0], 0)
                new_secret = conn.execute("SELECT value FROM app_secrets WHERE name='pass_secret'").fetchone()[0]
                self.assertNotEqual(new_secret, old_secret)
                db.migrate(path)
                self.assertEqual(conn.execute("SELECT value FROM app_secrets WHERE name='pass_secret'").fetchone()[0], new_secret)
            finally:
                conn.close()

    def test_old_database_gets_protection_on_upgrade(self):
        with tempfile.TemporaryDirectory() as temp:
            path = os.path.join(temp, "hotel.db")
            db.init_db(path=path, demo_data=False)
            conn = db.connect(path)
            conn.execute("DROP TRIGGER audit_log_compat_update")
            conn.execute("DROP TRIGGER audit_log_compat_delete")
            conn.close()
            db.init_db(path=path, demo_data=False)          # existing database -> migrate()
            conn = db.connect(path)
            try:
                conn.execute("INSERT INTO audit_log(actor, action) VALUES ('test','created')")
                with self.assertRaises(sqlite3.DatabaseError):
                    conn.execute("DELETE FROM audit_log")
                self.assertEqual(conn.execute("SELECT type FROM sqlite_master WHERE name='audit_log'").fetchone()[0], 'view')
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
