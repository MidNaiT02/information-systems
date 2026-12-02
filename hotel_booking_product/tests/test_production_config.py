"""Production-only transport and cookie configuration tests."""
import os
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0, os.path.dirname(__file__))
from test_env import MANAGER_PASSWORD
from test_api import Base, call


class ProductionConfigTests(Base):
    def test_hsts_only_appears_in_production(self):
        with patch.dict(os.environ, {"APP_ENV": "development"}):
            _, _, dev_headers = call("GET", "/")
        self.assertNotIn("Strict-Transport-Security", dict(dev_headers))
        with patch.dict(os.environ, {"APP_ENV": "production"}):
            _, _, prod_headers = call("GET", "/")
        self.assertEqual(dict(prod_headers).get("Strict-Transport-Security"), "max-age=31536000; includeSubDomains")

    def test_production_session_cookie_is_secure(self):
        with patch.dict(os.environ, {"APP_ENV": "production"}):
            status, _payload, headers = call("POST", "/api/auth/login", {
                "email": "manager@hotel.example", "password": MANAGER_PASSWORD})
        self.assertEqual(status, 200)
        cookie = next(v for k, v in headers if k.lower() == "set-cookie")
        self.assertIn("Secure", cookie)
        self.assertIn("HttpOnly", cookie)
