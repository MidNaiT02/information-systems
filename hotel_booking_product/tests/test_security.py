"""Focused security regression tests required by the audit."""
import os
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0, os.path.dirname(__file__))
from test_api import Base, call
import server
import security


class SecurityAuditTests(Base):
    def test_csrf_token_is_bound_to_the_authenticated_session(self):
        manager_token, manager_csrf = self.login("manager")
        frontdesk_token, _frontdesk_csrf = self.login("frontdesk")
        status, payload, _ = call("POST", "/api/auth/logout", {}, cookie=frontdesk_token, csrf=manager_csrf)
        self.assertEqual((status, payload["code"]), (403, "bad_csrf"))
        self.assertTrue(security.validate_csrf({"csrf": manager_csrf}, {"HTTP_X_CSRF_TOKEN": manager_csrf}))

    def test_scope_ip_bucket_limits_different_emails_from_one_ip(self):
        server._failed.clear(); server._failed_ip.clear()
        for i in range(server.IP_LOGIN_LIMIT):
            server._record_failure("staff", f"user{i}@example.kz", "192.0.2.44")
        self.assertTrue(server._throttled("staff", "new-account@example.kz", "192.0.2.44"))
        self.assertFalse(server._throttled("guest", "new-account@example.kz", "192.0.2.44"))

    def test_forwarded_ip_is_ignored_unless_peer_is_trusted(self):
        old = server.TRUSTED_PROXIES
        try:
            server.TRUSTED_PROXIES = set()
            env = {"REMOTE_ADDR": "192.0.2.10", "HTTP_X_FORWARDED_FOR": "198.51.100.9"}
            self.assertEqual(server._request_ip(env), "192.0.2.10")
            server.TRUSTED_PROXIES = {"192.0.2.10"}
            self.assertEqual(server._request_ip(env), "198.51.100.9")
        finally:
            server.TRUSTED_PROXIES = old

    def test_is_admin_cannot_be_changed_without_one_row_authorization_context(self):
        staff_id = self.conn.execute("SELECT staff_id FROM staff WHERE email='frontdesk@hotel.example'").fetchone()[0]
        with self.assertRaises(Exception):
            self.conn.execute("UPDATE staff SET is_admin=1 WHERE staff_id=?", (staff_id,))
        self.assertEqual(self.conn.execute("SELECT is_admin FROM staff WHERE staff_id=?", (staff_id,)).fetchone()[0], 0)

    def test_origin_is_checked_when_present_on_authenticated_and_pre_auth_requests(self):
        cookie, csrf = self.login("manager")
        body = {"full_name": "Origin Check", "phone": "+77001234567"}
        bad, payload, _ = call("POST", "/api/auth/account", body, cookie=cookie, csrf=csrf,
                               origin="https://attacker.example", host="hotel.example")
        self.assertEqual((bad, payload["code"]), (403, "bad_origin"))
        good, _, _ = call("POST", "/api/auth/account", body, cookie=cookie, csrf=csrf,
                          origin="https://hotel.example", host="hotel.example")
        self.assertEqual(good, 200)
        bad_login, result, _ = call("POST", "/api/auth/login", {"email": "x", "password": "x"},
                                    origin="https://attacker.example", host="hotel.example")
        self.assertEqual((bad_login, result["code"]), (403, "bad_origin"))
