"""Frontend helper modules must use the shared API transport."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class FrontendTransportTests(unittest.TestCase):
    def test_main_api_exports_shared_transport_and_csrf_header(self):
        source = (ROOT / "frontend/app.js").read_text(encoding="utf-8")
        self.assertIn("window.hotelApi = api", source)
        self.assertIn("X-CSRF-Token", source)
        self.assertIn("credentials: 'same-origin'", source)

    def test_assistant_and_music_catalog_use_shared_transport(self):
        assistant = (ROOT / "frontend/assistant.js").read_text(encoding="utf-8")
        player = (ROOT / "frontend/music-player.js").read_text(encoding="utf-8")
        self.assertIn("window.hotelApi(path)", assistant)
        self.assertIn("window.hotelApi('/static/music/catalog.json'", player)
        self.assertNotIn("fetch(", assistant)
        self.assertNotIn("fetch(", player)
