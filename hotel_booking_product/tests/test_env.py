"""Ephemeral credentials for the test suite; never commit fixed login secrets."""
import os
import secrets


def _fresh(prefix):
    return prefix + secrets.token_urlsafe(24)


os.environ.setdefault("FRONTDESK_PASSWORD", _fresh("Front-"))
os.environ.setdefault("MANAGER_PASSWORD", _fresh("Manager-"))
os.environ.setdefault("DEMO_NONE_PASSWORD", _fresh("None-"))
os.environ.setdefault("DEMO_SILVER_PASSWORD", _fresh("Silver-"))
os.environ.setdefault("DEMO_GOLD_PASSWORD", _fresh("Gold-"))
os.environ.setdefault("DEMO_PLATINUM_PASSWORD", _fresh("Platinum-"))

FRONTDESK_PASSWORD = os.environ["FRONTDESK_PASSWORD"]
MANAGER_PASSWORD = os.environ["MANAGER_PASSWORD"]
DEMO_PASSWORDS = {
    "None": os.environ["DEMO_NONE_PASSWORD"],
    "Silver": os.environ["DEMO_SILVER_PASSWORD"],
    "Gold": os.environ["DEMO_GOLD_PASSWORD"],
    "Platinum": os.environ["DEMO_PLATINUM_PASSWORD"],
}
GUEST_PASSWORD = _fresh("Guest-")
CHANGED_PASSWORD = _fresh("Changed-")
NEW_FRONTDESK_PASSWORD = _fresh("NewFrontdesk-2026-")

GUEST_ALT_PASSWORD = _fresh("Guest-alt-")
GUEST_RESET_PASSWORD = _fresh("Guest-reset-")
GUEST_RESET_NEW_PASSWORD = _fresh("Guest-reset-new-")
PRODUCTION_FRONTDESK_PASSWORD = _fresh("Prod-frontdesk-")
PRODUCTION_MANAGER_PASSWORD = _fresh("Prod-manager-")

