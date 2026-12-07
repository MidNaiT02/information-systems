"""Admin user management and append-only activity log regression tests."""
import os
import sys
import sqlite3
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
from test_env import FRONTDESK_PASSWORD, NEW_FRONTDESK_PASSWORD
from test_api import Base, call


class AdminSyslogTests(Base):
    def admin_session(self):
        self.conn.execute("UPDATE app_context SET allow_admin_change=1 WHERE id=1")
        self.conn.execute("UPDATE staff SET is_admin=1 WHERE lower(email)=lower(?)", ("manager@hotel.example",))
        self.conn.execute("UPDATE app_context SET allow_admin_change=0 WHERE id=1")
        return self.login("manager")

    def admin_call(self, token, csrf, method, path, body=None):
        return call(method, path, body, cookie=token,
                    csrf=csrf if method == "POST" else None)

    def test_non_admin_manager_cannot_access_admin_pages_or_api(self):
        token, _csrf = self.login("manager")
        status, data, _ = call("GET", "/api/admin/users", cookie=token)
        self.assertEqual((status, data["code"]), (403, "forbidden"))
        status, data, _ = call("GET", "/api/admin/syslog", cookie=token)
        self.assertEqual((status, data["code"]), (403, "forbidden"))

    def test_admin_can_list_guests_and_staff_without_credentials(self):
        self.guest_session("admin-test-guest@example.kz", "Admin Test Guest")
        token, csrf = self.admin_session()
        status, data, _ = self.admin_call(token, csrf, "GET", "/api/admin/users?limit=100")
        self.assertEqual(status, 200, data)
        self.assertGreaterEqual(data["staff_count"], 2)
        self.assertIn("guest", [u["user_type"] for u in data["users"]])
        self.assertTrue(all("password_hash" not in row and "salt" not in row for row in data["users"]))

    def test_admin_can_promote_staff_and_role_is_reflected_in_login(self):
        token, csrf = self.admin_session()
        frontdesk_id = self.conn.execute(
            "SELECT staff_id FROM staff WHERE email='frontdesk@hotel.example'"
        ).fetchone()[0]
        status, data, _ = self.admin_call(token, csrf, "POST", f"/api/admin/users/staff/{frontdesk_id}/role", {"role": "Admin"})
        self.assertEqual(status, 200, data)
        row = self.conn.execute("SELECT is_admin,role FROM staff WHERE staff_id=?", (frontdesk_id,)).fetchone()
        self.assertEqual((row["is_admin"], row["role"]), (1, "Manager"))
        status, login_data, _ = call("POST", "/api/auth/login", {
            "email": "frontdesk@hotel.example", "password": FRONTDESK_PASSWORD})
        self.assertEqual(status, 200, login_data)
        self.assertEqual(login_data["user"]["role"], "Admin")

    def test_admin_cannot_deactivate_or_demote_the_last_active_admin(self):
        token, csrf = self.admin_session()
        admin_id = self.conn.execute(
            "SELECT staff_id FROM staff WHERE is_admin=1 AND email='manager@hotel.example'"
        ).fetchone()[0]
        status, data, _ = self.admin_call(token, csrf, "POST", f"/api/admin/users/staff/{admin_id}/status", {"is_active": False})
        self.assertEqual((status, data["code"]), (400, "self_deactivation"))
        status, data, _ = self.admin_call(token, csrf, "POST", f"/api/admin/users/staff/{admin_id}/role", {"role": "Manager"})
        self.assertEqual((status, data["code"]), (400, "self_role_change"))

    def test_deactivating_guest_invalidates_existing_session(self):
        guest_token, guest_csrf = self.guest_session("disable-me@example.kz", "Disable Me")
        guest_id = self.conn.execute("SELECT guest_id FROM guests WHERE email='disable-me@example.kz'").fetchone()[0]
        admin_token, admin_csrf = self.admin_session()
        status, data, _ = self.admin_call(admin_token, admin_csrf, "POST",
            f"/api/admin/users/guest/{guest_id}/status", {"is_active": False})
        self.assertEqual(status, 200, data)
        status, data, _ = call("GET", "/api/guest/reservations", cookie=guest_token, cookie_name="guest_session")
        self.assertEqual((status, data["code"]), (401, "login_required"))
        self.assertEqual(self.conn.execute("SELECT is_active FROM guest_accounts WHERE guest_id=?", (guest_id,)).fetchone()[0], 0)

    def test_admin_can_create_staff_and_guest_accounts(self):
        token, csrf = self.admin_session()
        status, data, _ = self.admin_call(token, csrf, "POST", "/api/admin/users", {
            "user_type": "staff", "name": "New Front Desk", "email": "new.staff@example.kz",
            "phone": "+77001112233", "role": "FrontDesk", "password": "NewStaffPass123"})
        self.assertEqual(status, 201, data)
        staff = self.conn.execute("SELECT role,is_admin,is_active FROM staff WHERE email=?", ("new.staff@example.kz",)).fetchone()
        self.assertEqual((staff["role"], staff["is_admin"], staff["is_active"]), ("FrontDesk", 0, 1))
        status, login_data, _ = call("POST", "/api/auth/login", {"email": "new.staff@example.kz", "password": "NewStaffPass123"})
        self.assertEqual((status, login_data["user"]["role"]), (200, "FrontDesk"))
        status, data, _ = self.admin_call(token, csrf, "POST", "/api/admin/users", {
            "user_type": "guest", "name": "Created Guest", "email": "created.guest@example.kz",
            "phone": "+77004445566", "password": "NewGuestPass123"})
        self.assertEqual(status, 201, data)
        self.assertTrue(self.conn.execute("SELECT 1 FROM guest_accounts a JOIN guests g USING(guest_id) WHERE g.email=?", ("created.guest@example.kz",)).fetchone())
        status, data, _ = self.admin_call(token, csrf, "POST", "/api/admin/users", {
            "user_type": "staff", "name": "New Administrator", "email": "new.admin@example.kz",
            "phone": "+77007776655", "role": "Admin", "password": "NewAdminPass123"})
        self.assertEqual(status, 201, data)
        admin = self.conn.execute("SELECT role,is_admin FROM staff WHERE email=?", ("new.admin@example.kz",)).fetchone()
        self.assertEqual((admin["role"], admin["is_admin"]), ("Manager", 1))

    def test_admin_can_edit_profile_and_revoke_sessions(self):
        token, csrf = self.admin_session()
        staff_id = self.conn.execute("SELECT staff_id FROM staff WHERE email='frontdesk@hotel.example'").fetchone()[0]
        staff_token, _ = self.login("frontdesk")
        status, data, _ = self.admin_call(token, csrf, "POST", f"/api/admin/users/staff/{staff_id}/profile", {
            "name": "Updated Front Desk", "email": "updated.frontdesk@example.kz", "phone": "+77009998877"})
        self.assertEqual(status, 200, data)
        row = self.conn.execute("SELECT full_name,email,phone FROM staff WHERE staff_id=?", (staff_id,)).fetchone()
        self.assertEqual(tuple(row), ("Updated Front Desk", "updated.frontdesk@example.kz", "+77009998877"))
        status, data, _ = call("GET", "/api/staff/reservations", cookie=staff_token)
        self.assertEqual(status, 401)

    def test_admin_delete_is_soft_and_preserves_history(self):
        token, csrf = self.admin_session()
        guest_token, _ = self.guest_session("soft-delete@example.kz", "Soft Delete Guest")
        guest_id = self.conn.execute("SELECT guest_id FROM guests WHERE email=?", ("soft-delete@example.kz",)).fetchone()[0]
        reservation_count = self.conn.execute("SELECT COUNT(*) FROM reservations WHERE guest_id=?", (guest_id,)).fetchone()[0]
        status, data, _ = call("DELETE", f"/api/admin/users/guest/{guest_id}", cookie=token, csrf=csrf)
        self.assertEqual(status, 200, data)
        self.assertTrue(data["soft_delete"])
        self.assertEqual(self.conn.execute("SELECT is_active FROM guest_accounts WHERE guest_id=?", (guest_id,)).fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM reservations WHERE guest_id=?", (guest_id,)).fetchone()[0], reservation_count)
        status, data, _ = call("GET", "/api/guest/reservations", cookie=guest_token, cookie_name="guest_session")
        self.assertEqual(status, 401)

    def test_role_change_revokes_staff_sessions(self):
        token, csrf = self.admin_session()
        staff_id = self.conn.execute("SELECT staff_id FROM staff WHERE email='frontdesk@hotel.example'").fetchone()[0]
        staff_token, _ = self.login("frontdesk")
        status, data, _ = self.admin_call(token, csrf, "POST", f"/api/admin/users/staff/{staff_id}/role", {"role": "Manager"})
        self.assertEqual(status, 200, data)
        status, data, _ = call("GET", "/api/staff/reservations", cookie=staff_token)
        self.assertEqual(status, 401)

    def test_admin_reset_password_revokes_staff_sessions(self):
        token, csrf = self.admin_session()
        frontdesk_id = self.conn.execute("SELECT staff_id FROM staff WHERE email='frontdesk@hotel.example'").fetchone()[0]
        old_token, old_csrf = self.login("frontdesk")
        status, data, _ = self.admin_call(token, csrf, "POST", f"/api/admin/users/staff/{frontdesk_id}/password",
                                         {"new_password": NEW_FRONTDESK_PASSWORD})
        self.assertEqual(status, 200, data)
        status, data, _ = call("GET", "/api/staff/reservations", cookie=old_token)
        self.assertEqual(status, 401)
        status, data, _ = call("POST", "/api/auth/login", {"email": "frontdesk@hotel.example", "password": NEW_FRONTDESK_PASSWORD})
        self.assertEqual(status, 200, data)

    def test_api_actions_are_logged_with_utc_timestamp_and_actor(self):
        self.guest_session("log-test@example.kz", "Log Test")
        row = self.conn.execute("""SELECT * FROM audit_events
            WHERE action='auth.guest_register' AND actor_email='log-test@example.kz'
            ORDER BY event_id DESC LIMIT 1""").fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["actor_type"], "guest")
        self.assertEqual(row["actor_role"], "Guest")
        self.assertTrue(row["occurred_at"].endswith("Z"))
        self.assertEqual(row["outcome"], "success")
        self.assertTrue(row["request_id"])

    def test_failed_login_and_anonymous_search_are_logged(self):
        call("POST", "/api/auth/login", {"email": "wrong@example.kz", "password": "wrong"})
        today = __import__("datetime").date.today()
        ci = (today + __import__("datetime").timedelta(days=20)).isoformat()
        co = (today + __import__("datetime").timedelta(days=22)).isoformat()
        call("GET", f"/api/rooms/search?check_in={ci}&check_out={co}")
        self.assertTrue(self.conn.execute("SELECT 1 FROM audit_events WHERE action='auth.staff_login' AND outcome='failure'").fetchone())
        self.assertTrue(self.conn.execute("SELECT 1 FROM audit_events WHERE action='get.rooms.search' AND actor_type='anonymous'").fetchone())

    def test_syslog_filters_and_export_are_admin_only(self):
        self.guest_session("syslog-guest@example.kz", "Syslog Guest")
        token, csrf = self.admin_session()
        status, data, _ = self.admin_call(token, csrf, "GET", "/api/admin/syslog?role=Guest&limit=10")
        self.assertEqual(status, 200, data)
        self.assertTrue(data["events"])
        self.assertTrue(all(e["actor_role"] == "Guest" for e in data["events"]))
        status, body, headers = self.admin_call(token, csrf, "GET", "/api/admin/syslog.csv")
        self.assertEqual(status, 200)
        self.assertIn(b"occurred_at", body)
        self.assertIn("text/csv", dict(headers)["Content-Type"])

    def test_audit_events_are_append_only(self):
        self.guest_session("append-only@example.kz", "Append Only")
        event_id = self.conn.execute("SELECT MAX(event_id) FROM audit_events").fetchone()[0]
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE audit_events SET action='tampered' WHERE event_id=?", (event_id,))
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("DELETE FROM audit_events WHERE event_id=?", (event_id,))


if __name__ == "__main__":
    unittest.main()
