"""Create or promote an administrator account for the hotel booking app.

Run from the hotel_booking_product directory:
    py tools/create_admin.py

Passwords are entered interactively and are never placed in shell history.
"""
import getpass
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "backend"))
import db  # noqa: E402
import security  # noqa: E402


def main():
    # Allow first-time setup from a fresh checkout without requiring a manual
    # server launch first. Production setup still requires the same unique
    # seeded staff passwords as run.py.
    if not os.path.exists(db.DB_PATH):
        production = os.environ.get("APP_ENV", "development").lower() == "production"
        missing = [key for key in ("FRONTDESK_PASSWORD", "MANAGER_PASSWORD") if not os.environ.get(key)]
        if missing:
            raise SystemExit("Set FRONTDESK_PASSWORD and MANAGER_PASSWORD before creating the initial database.")
        if production:
            missing = [key for key in ("FRONTDESK_PASSWORD", "MANAGER_PASSWORD") if not os.environ.get(key)]
            if missing:
                raise SystemExit("Production database setup requires FRONTDESK_PASSWORD and MANAGER_PASSWORD.")
            if len(os.environ["FRONTDESK_PASSWORD"]) < 12 or len(os.environ["MANAGER_PASSWORD"]) < 12:
                raise SystemExit("Production staff passwords must each be at least 12 characters long.")
        db.init_db(demo_data=not production)
        if production:
            conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        staff = conn.execute("SELECT staff_id FROM staff WHERE lower(email)=lower(?)", (email,)).fetchone()
        guest = conn.execute(
            "SELECT 1 FROM guest_accounts a JOIN guests g USING(guest_id) WHERE lower(g.email)=lower(?)",
            (email,)
        ).fetchone()
        if guest:
            raise SystemExit("This email belongs to a guest account. Choose a separate administrator email.")
        salt, digest = security.hash_password(password)
        conn.execute("UPDATE app_context SET allow_admin_change=1 WHERE id=1")
        if staff:
            conn.execute("""UPDATE staff SET full_name=?, role='Manager', is_admin=1,
                              is_active=1, salt=?, password_hash=? WHERE staff_id=?""",
                         (name, salt, digest, staff["staff_id"]))
            conn.execute("DELETE FROM sessions WHERE staff_id=?", (staff["staff_id"],))
            result = "Existing staff account promoted to administrator and password updated."
        else:
            conn.execute("""INSERT INTO staff(full_name,role,email,phone,salt,password_hash,is_admin,is_active,created_at)
                              VALUES (?,'Manager',?,'',?,?,1,1,datetime('now'))""",
                         (name, email, salt, digest))
            result = "Administrator account created."
        conn.execute("UPDATE app_context SET allow_admin_change=0 WHERE id=1")
        conn.execute("COMMIT")
        print(result)
        print("Sign in through the Staff page. Admin Users and Syslog are now available.")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()
