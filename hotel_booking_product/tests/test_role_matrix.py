"""Route authorization matrix across Guest, FrontDesk, Manager and Admin."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from test_api import Base, call
import security
import server


class RoleMatrixAuditTests(Base):
    def setUp(self):
        super().setUp()
        manager = self.conn.execute("SELECT salt,password_hash FROM staff WHERE email='manager@hotel.example'").fetchone()
        self.conn.execute("UPDATE app_context SET allow_admin_change=1 WHERE id=1")
        self.conn.execute(
            "INSERT INTO staff(full_name,role,email,salt,password_hash,is_admin,is_active) VALUES(?,?,?,?,?,1,1)",
            ("Matrix Admin", "Manager", "matrix-admin@hotel.example", manager["salt"], manager["password_hash"]))
        self.conn.execute("UPDATE app_context SET allow_admin_change=0 WHERE id=1")
        self.conn.commit()

    def _url_for_route(self, compiled):
        pattern = compiled.pattern[1:-1]
        pattern = pattern.replace(r"(\d+)", "1")
        pattern = pattern.replace("(staff|guest)", "staff")
        pattern = pattern.replace("([a-z_]+)", "breakfast")
        return pattern

    def _staff_session(self, role):
        email = {
            "FrontDesk": "frontdesk@hotel.example",
            "Manager": "manager@hotel.example",
            "Admin": "matrix-admin@hotel.example",
        }[role]
        staff_id = self.conn.execute("SELECT staff_id FROM staff WHERE email=?", (email,)).fetchone()[0]
        token, csrf = security.new_session(self.conn, staff_id)
        self.conn.commit()
        return token, csrf

    def _guest_session_fresh(self):
        token, _csrf = self.guest_session("role-matrix@example.kz")
        account_id = self.conn.execute("SELECT account_id FROM guest_accounts a JOIN guests g USING(guest_id) WHERE g.email=?",
                                       ("role-matrix@example.kz",)).fetchone()[0]
        token, csrf = security.new_guest_session(self.conn, account_id)
        self.conn.commit()
        return token, csrf

    def test_every_declared_route_enforces_its_access_class(self):
        sessions = {
            "Guest": self._guest_session_fresh,
            "FrontDesk": lambda: self._staff_session("FrontDesk"),
            "Manager": lambda: self._staff_session("Manager"),
            "Admin": lambda: self._staff_session("Admin"),
        }
        expected_access = {
            "Guest": {"guest", "user", "public"},
            "FrontDesk": {"staff", "user", "public"},
            "Manager": {"staff", "manager", "user", "public"},
            "Admin": {"staff", "manager", "admin", "user", "public"},
        }
        checked = 0
        for method, regex, _handler, access in server.ROUTES:
            path = self._url_for_route(regex)
            for role, make_session in sessions.items():
                cookie, csrf = make_session()
                cookie_name = "guest_session" if role == "Guest" else "session"
                status, payload, _headers = call(method, path, {}, cookie=cookie, csrf=csrf,
                                                 cookie_name=cookie_name)
                checked += 1
                allowed = access in expected_access[role]
                if not allowed:
                    self.assertIn(status, (401, 403), f"{role} unexpectedly reached {method} {path}: {status} {payload}")
                    self.assertIn(payload.get("code"), ("login_required", "forbidden"),
                                  f"Wrong denial for {role} on {method} {path}: {payload}")
                else:
                    code = payload.get("code") if isinstance(payload, dict) else None
                    self.assertNotIn(code, ("login_required", "forbidden"),
                                     f"{role} blocked by access gate on {method} {path}: {status} {payload}")
        self.assertGreaterEqual(checked, len(server.ROUTES) * 4)
