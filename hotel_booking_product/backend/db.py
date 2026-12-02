"""Business logic and database access for the Hotel Booking System (SQLite, standard library only)."""
import math
import os
import random
import re
import secrets
import smtplib
import sqlite3
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage

import security
import timeutil

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
DB_PATH = os.environ.get("HOTEL_DB", os.path.join(ROOT, "data", "hotel.db"))
SCHEMA = os.path.join(BASE, "schema.sql")

METHODS = ("Card", "Cash", "Transfer")
FREE_CANCEL_HOURS = 24      # FR-03: staff may change a booking up to 24 hours before check-in
CHECK_IN_HOUR = 14          # check-in time is 14:00 on the check-in date

DEMO_RESERVATIONS = int(os.environ.get("HOTEL_RECORDS", "5000"))   # reservations created with the demo data
HISTORY_YEARS = 6           # the demo reservations are spread over this many past years (plus 45 days ahead)

STAFF_SEED = [
    ("Front Desk Demo", "FrontDesk", "frontdesk@hotel.example",
     os.environ.get("FRONTDESK_PASSWORD", "")),
    ("Manager Demo", "Manager", "manager@hotel.example",
     os.environ.get("MANAGER_PASSWORD", "")),
]

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_RE = re.compile(r"^[0-9+()\- ]{6,20}$")


class BookingError(Exception):
    """A problem that can be shown to the user."""

    def __init__(self, message, status=400, code="bad_request", extra=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.extra = extra or {}


# ---------------------------------------------------------------- connection and setup
def connect(path=None):
    conn = sqlite3.connect(path or DB_PATH, isolation_level=None, timeout=10)  # we control transactions
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def ensure_payment_schema(conn):
    """Add an additive payment lifecycle without rewriting legacy payment history."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(reservations)")}
    if "payment_status" not in cols:
        conn.execute("ALTER TABLE reservations ADD COLUMN payment_status TEXT NOT NULL DEFAULT 'Paid'")
    if "hold_expires_at" not in cols:
        conn.execute("ALTER TABLE reservations ADD COLUMN hold_expires_at TEXT")
    if "no_show" not in cols:
        conn.execute("ALTER TABLE reservations ADD COLUMN no_show INTEGER NOT NULL DEFAULT 0 CHECK(no_show IN (0,1))")
    conn.executescript("""
      CREATE TABLE IF NOT EXISTS payment_intents (
        intent_id INTEGER PRIMARY KEY AUTOINCREMENT,
        reservation_id INTEGER NOT NULL UNIQUE REFERENCES reservations(reservation_id) ON DELETE CASCADE,
        amount REAL NOT NULL CHECK(amount > 0),
        payment_method TEXT NOT NULL CHECK(payment_method IN ('Card','Cash','Transfer')),
        status TEXT NOT NULL CHECK(status IN ('Pending','Paid','Expired','Failed')),
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        expires_at TEXT NOT NULL,
        confirmed_at TEXT
      );
      CREATE INDEX IF NOT EXISTS idx_payment_intents_status_expiry ON payment_intents(status, expires_at);
      CREATE INDEX IF NOT EXISTS idx_res_guest_status ON reservations(guest_id, status, check_out);
      CREATE INDEX IF NOT EXISTS idx_res_room_status_dates ON reservations(room_id, status, check_in, check_out);
    """)

def expire_payment_holds(conn, now=None):
    """Expire unpaid booking holds atomically; safe to call at request boundaries or from a scheduler."""
    now = now or datetime.now(timezone.utc)
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    conn.execute("BEGIN IMMEDIATE")
    try:
        rows = conn.execute("SELECT reservation_id FROM payment_intents WHERE status='Pending' AND expires_at<=?", (stamp,)).fetchall()
        for row in rows:
            rid = row["reservation_id"]
            conn.execute("UPDATE payment_intents SET status='Expired' WHERE reservation_id=? AND status='Pending'", (rid,))
            conn.execute("UPDATE reservations SET status='Cancelled', payment_status='Expired' WHERE reservation_id=? AND payment_status='Pending'", (rid,))
        conn.execute("COMMIT")
        return len(rows)
    except Exception:
        conn.execute("ROLLBACK")
        raise


def init_db(path=None, reset=False, demo_data=True, today=None, records=None):
    """Create the database on first run. Returns True if a new database was created."""
    path = path or DB_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if reset:
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(path + suffix):
                os.remove(path + suffix)
    if os.path.exists(path):
        migrate(path)
        return False
    missing_staff_passwords = [email for _name, _role, email, password in STAFF_SEED if not password]
    if missing_staff_passwords:
        raise RuntimeError(
            "Set FRONTDESK_PASSWORD and MANAGER_PASSWORD in your local .env before first start. "
            "Copy .env.example to .env and replace the placeholders."
        )
    conn = connect(path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        with open(SCHEMA, encoding="utf-8") as f:
            conn.executescript(f.read())
        ensure_guest_auth_schema(conn)
        ensure_payment_schema(conn)
        import features
        features.ensure_columns(conn)
        import enhancements
        enhancements.init(conn)
        for name, role, email, password in STAFF_SEED:
            salt, digest = security.hash_password(password)
            conn.execute("INSERT INTO staff(full_name, role, email, salt, password_hash) VALUES (?,?,?,?,?)",
                         (name, role, email, salt, digest))
        if demo_data:
            seed_demo_data(conn, today or timeutil.hotel_today(), records)
            seed_loyalty_demo_accounts(conn)
        features.seed_housekeeping(conn, today or timeutil.hotel_today())
    finally:
        conn.close()
    _restrict_db_file(path)
    return True


def _restrict_db_file(path):
    # POSIX permissions; on Windows, rely on the user's protected data directory/NTFS ACL.
    if os.name == "posix" and os.path.exists(path):
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def harden_production_accounts(conn):
    """Apply production-only account cleanup and one-time staff password provisioning.

    The one-time migration replaces credentials in databases created by older
    releases that embedded demo passwords. No legacy password is stored in source.
    """
    configured = {
        "frontdesk@hotel.example": os.environ.get("FRONTDESK_PASSWORD", ""),
        "manager@hotel.example": os.environ.get("MANAGER_PASSWORD", ""),
    }
    if any(not value or len(value) < 12 for value in configured.values()):
        raise BookingError("Production staff passwords must be configured and at least 12 characters long.",
                           500, "unsafe_production_password")
    migration = "production_staff_passwords_provisioned_v1"
    already_provisioned = conn.execute(
        "SELECT 1 FROM security_migrations WHERE version=?", (migration,)
    ).fetchone()
    if not already_provisioned:
        for email, password in configured.items():
            row = conn.execute("SELECT staff_id FROM staff WHERE lower(email)=lower(?)", (email,)).fetchone()
            if row:
                salt, digest = security.hash_password(password)
                conn.execute("UPDATE staff SET salt=?,password_hash=? WHERE staff_id=?",
                             (salt, digest, row["staff_id"]))
                conn.execute("DELETE FROM sessions WHERE staff_id=?", (row["staff_id"],))
        conn.execute("INSERT INTO security_migrations(version) VALUES(?)", (migration,))

    # Development loyalty demo accounts are never retained as production logins.
    demo_emails = ("demo.none@hotel.test", "demo.silver@hotel.test", "demo.gold@hotel.test", "demo.platinum@hotel.test")
    placeholders = ",".join("?" for _ in demo_emails)
    demo_guest_ids = [r[0] for r in conn.execute(
        f"SELECT guest_id FROM guests WHERE lower(email) IN ({placeholders})", demo_emails).fetchall()]
    if demo_guest_ids:
        id_placeholders = ",".join("?" for _ in demo_guest_ids)
        conn.execute(f"DELETE FROM guest_sessions WHERE account_id IN (SELECT account_id FROM guest_accounts WHERE guest_id IN ({id_placeholders}))", demo_guest_ids)
        conn.execute(f"DELETE FROM guest_accounts WHERE guest_id IN ({id_placeholders})", demo_guest_ids)
        conn.execute(f"DELETE FROM demo_loyalty_profiles WHERE guest_id IN ({id_placeholders})", demo_guest_ids)
    conn.execute(f"DELETE FROM pending_guest_registrations WHERE lower(email) IN ({placeholders})", demo_emails)
    conn.execute(f"DELETE FROM guest_password_resets WHERE lower(email) IN ({placeholders})", demo_emails)


def ensure_guest_auth_schema(conn):
    """Add customer login tables and security metadata to existing databases."""
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS guest_accounts (
            account_id INTEGER PRIMARY KEY AUTOINCREMENT,
            guest_id INTEGER NOT NULL UNIQUE REFERENCES guests(guest_id) ON DELETE CASCADE,
            salt TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS guest_sessions (
            token_hash TEXT PRIMARY KEY,
            account_id INTEGER NOT NULL REFERENCES guest_accounts(account_id) ON DELETE CASCADE,
            csrf_token TEXT,
            expires_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_guest_sessions_expiry ON guest_sessions(expires_at);
        CREATE TABLE IF NOT EXISTS app_secrets (name TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS security_migrations (version TEXT PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS auth_rate_limits (
            scope TEXT NOT NULL, email TEXT NOT NULL, ip_address TEXT NOT NULL,
            attempts TEXT NOT NULL, PRIMARY KEY(scope,email,ip_address)
        );
        CREATE TABLE IF NOT EXISTS auth_rate_limits_ip (
            scope TEXT NOT NULL, ip_address TEXT NOT NULL, attempts TEXT NOT NULL,
            PRIMARY KEY(scope,ip_address)
        );
        CREATE TABLE IF NOT EXISTS pending_guest_registrations (
            email TEXT PRIMARY KEY, full_name TEXT NOT NULL, phone TEXT NOT NULL,
            salt TEXT NOT NULL, password_hash TEXT NOT NULL,
            code_salt TEXT NOT NULL, code_hash TEXT NOT NULL,
            expires_at TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS guest_password_resets (
            email TEXT PRIMARY KEY, code_salt TEXT NOT NULL, code_hash TEXT NOT NULL,
            expires_at TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
    """)
    staff_columns = [r[1] for r in conn.execute("PRAGMA table_info(staff)")]
    if "phone" not in staff_columns:
        conn.execute("ALTER TABLE staff ADD COLUMN phone TEXT NOT NULL DEFAULT ''")
    # User administration metadata. Admin is represented by a protected flag so
    # the legacy FrontDesk/Manager role constraint remains migration-safe.
    staff_columns = [r[1] for r in conn.execute("PRAGMA table_info(staff)")]
    if "is_admin" not in staff_columns:
        conn.execute("ALTER TABLE staff ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0 CHECK (is_admin IN (0,1))")
    if "is_active" not in staff_columns:
        conn.execute("ALTER TABLE staff ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1))")
    if "created_at" not in staff_columns:
        conn.execute("ALTER TABLE staff ADD COLUMN created_at TEXT NOT NULL DEFAULT ''")
        conn.execute("UPDATE staff SET created_at=datetime('now') WHERE created_at=''")
    if "last_login_at" not in staff_columns:
        conn.execute("ALTER TABLE staff ADD COLUMN last_login_at TEXT NOT NULL DEFAULT ''")

    guest_account_columns = [r[1] for r in conn.execute("PRAGMA table_info(guest_accounts)")]
    if "is_active" not in guest_account_columns:
        conn.execute("ALTER TABLE guest_accounts ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1))")
    if "last_login_at" not in guest_account_columns:
        conn.execute("ALTER TABLE guest_accounts ADD COLUMN last_login_at TEXT NOT NULL DEFAULT ''")

    # Append-only application audit trail. Never store request bodies, passwords,
    # cookies, payment data, or other secrets in this table.
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS audit_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            occurred_at TEXT NOT NULL,
            request_id TEXT NOT NULL,
            actor_type TEXT NOT NULL,
            actor_id TEXT NOT NULL DEFAULT '',
            actor_name TEXT NOT NULL DEFAULT '',
            actor_email TEXT NOT NULL DEFAULT '',
            actor_role TEXT NOT NULL DEFAULT 'Anonymous',
            action TEXT NOT NULL,
            method TEXT NOT NULL,
            path TEXT NOT NULL,
            resource_type TEXT NOT NULL DEFAULT '',
            resource_id TEXT NOT NULL DEFAULT '',
            http_status INTEGER NOT NULL,
            outcome TEXT NOT NULL CHECK (outcome IN ('success','failure')),
            ip_address TEXT NOT NULL DEFAULT '',
            user_agent TEXT NOT NULL DEFAULT '',
            details TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_audit_events_time ON audit_events(occurred_at DESC, event_id DESC);
        CREATE INDEX IF NOT EXISTS idx_audit_events_actor ON audit_events(actor_email, occurred_at DESC);
        CREATE INDEX IF NOT EXISTS idx_audit_events_action ON audit_events(action, occurred_at DESC);
        CREATE TRIGGER IF NOT EXISTS audit_events_no_update
        BEFORE UPDATE ON audit_events BEGIN SELECT RAISE(ABORT, 'audit events are append-only'); END;
        CREATE TRIGGER IF NOT EXISTS audit_events_no_delete
        BEFORE DELETE ON audit_events BEGIN SELECT RAISE(ABORT, 'audit events are append-only'); END;
        CREATE INDEX IF NOT EXISTS idx_audit_events_actor_id ON audit_events(actor_id);
        CREATE INDEX IF NOT EXISTS idx_audit_events_action_only ON audit_events(action);
        CREATE TABLE IF NOT EXISTS app_context (
            id INTEGER PRIMARY KEY CHECK(id=1),
            allow_admin_change INTEGER NOT NULL DEFAULT 0 CHECK(allow_admin_change IN (0,1))
        );
        INSERT OR IGNORE INTO app_context(id,allow_admin_change) VALUES(1,0);
        CREATE TRIGGER IF NOT EXISTS staff_admin_flag_update
        BEFORE UPDATE OF is_admin ON staff
        WHEN COALESCE((SELECT allow_admin_change FROM app_context WHERE id=1),0) != 1
        BEGIN SELECT RAISE(ABORT, 'is_admin may only be changed by an authorized admin provisioning workflow'); END;
        CREATE TRIGGER IF NOT EXISTS staff_admin_flag_insert
        BEFORE INSERT ON staff
        WHEN NEW.is_admin=1 AND COALESCE((SELECT allow_admin_change FROM app_context WHERE id=1),0) != 1
        BEGIN SELECT RAISE(ABORT, 'admin accounts must be provisioned by an authorized workflow'); END;
    """)

    # Migrate the legacy activity table into the canonical append-only event store.
    # Keep audit_log as a compatibility view so older reports keep working.
    legacy = conn.execute("SELECT type FROM sqlite_master WHERE name='audit_log'").fetchone()
    if legacy and legacy[0] == "table":
        conn.execute("""INSERT INTO audit_events(
            occurred_at,request_id,actor_type,actor_id,actor_name,actor_email,actor_role,
            action,method,path,http_status,outcome,details)
            SELECT COALESCE(ts,datetime('now')),'legacy-'||log_id,'legacy','',actor,actor,
                   'Legacy',action,'INTERNAL','legacy',200,'success',detail
            FROM audit_log""")
        conn.execute("DROP TABLE audit_log")
    audit_obj = conn.execute("SELECT type FROM sqlite_master WHERE name='audit_log'").fetchone()
    if audit_obj is None:
        conn.execute("""CREATE VIEW audit_log AS
            SELECT event_id AS log_id, occurred_at AS ts, actor_email AS actor,
                   action, details AS detail FROM audit_events""")
    if audit_obj is None or audit_obj[0] == "view":
        conn.executescript("""
            CREATE TRIGGER IF NOT EXISTS audit_log_compat_insert INSTEAD OF INSERT ON audit_log
            BEGIN
              INSERT INTO audit_events(occurred_at,request_id,actor_type,actor_id,actor_name,actor_email,
                actor_role,action,method,path,http_status,outcome,details)
              VALUES(COALESCE(NEW.ts,datetime('now')),'compat-'||lower(hex(randomblob(12))),
                'internal','','',COALESCE(NEW.actor,''),'Legacy',COALESCE(NEW.action,'legacy'),
                'INTERNAL','legacy',200,'success',COALESCE(NEW.detail,''));
            END;
            CREATE TRIGGER IF NOT EXISTS audit_log_compat_update INSTEAD OF UPDATE ON audit_log
            BEGIN SELECT RAISE(ABORT,'audit events are append-only'); END;
            CREATE TRIGGER IF NOT EXISTS audit_log_compat_delete INSTEAD OF DELETE ON audit_log
            BEGIN SELECT RAISE(ABORT,'audit events are append-only'); END;
        """)

    guest_session_columns = [r[1] for r in conn.execute("PRAGMA table_info(guest_sessions)")]
    if "csrf_token" not in guest_session_columns:
        conn.execute("ALTER TABLE guest_sessions ADD COLUMN csrf_token TEXT")
    # Existing guest sessions predate CSRF tokens. Backfill them so a safe
    # rolling upgrade does not leave signed-in guests unable to submit forms.
    for row in conn.execute("SELECT token_hash FROM guest_sessions WHERE csrf_token IS NULL").fetchall():
        conn.execute("UPDATE guest_sessions SET csrf_token=? WHERE token_hash=?",
                     (secrets.token_urlsafe(24), row["token_hash"]))
    # Remove the legacy anonymous-booking bearer-code column. New bookings are
    # owned by authenticated guest accounts and do not need a separate code.
    columns = [r[1] for r in conn.execute("PRAGMA table_info(reservations)")]
    if "manage_token_hash" in columns:
        conn.execute("DROP INDEX IF EXISTS idx_res_manage_token")
        try:
            conn.execute("ALTER TABLE reservations DROP COLUMN manage_token_hash")
        except sqlite3.OperationalError:
            # Older SQLite builds may not support DROP COLUMN. The column is
            # then left unused; no code is generated, read or accepted.
            pass
    # Remove bearer codes from confirmation messages created by older versions.
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='emails'").fetchone():
        for mail in conn.execute("SELECT email_id, body FROM emails").fetchall():
            body = re.sub(
                r"\nTo manage your booking, enter the reservation number and this private management code:.*?(?:\nKeep this code private\.[^\n]*)?",
                "", mail["body"] or "", flags=re.IGNORECASE | re.DOTALL)
            if body != (mail["body"] or ""):
                conn.execute("UPDATE emails SET body=? WHERE email_id=?", (body, mail["email_id"]))
    if not conn.execute("SELECT 1 FROM app_secrets WHERE name = ?", ("pass_secret",)).fetchone():
        conn.execute("INSERT INTO app_secrets(name,value) VALUES (?,?)", ("pass_secret", secrets.token_hex(32)))
    # One-time security cutover: revoke leaked sessions and invalidate QR codes
    # from databases that may have been distributed with the old archive.
    if not conn.execute("SELECT 1 FROM security_migrations WHERE version='security_cutover_2026_12' ").fetchone():
        conn.execute("DELETE FROM sessions")
        conn.execute("DELETE FROM guest_sessions")
        conn.execute("UPDATE app_secrets SET value=? WHERE name='pass_secret'", (secrets.token_hex(32),))
        conn.execute("INSERT INTO security_migrations(version) VALUES ('security_cutover_2026_12')")



def ensure_no_show_status_schema(conn):
    """Shadow-table migration adding No-show to the reservation status constraint.

    Foreign keys are disabled only around the copy/swap, then checked before the
    connection is returned to application use. Existing columns and rows are copied.
    """
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='reservations'").fetchone()
    if row is None or "no-show" in (row["sql"] or "").lower():
        return False
    old_sql = row["sql"]
    import re as _re
    widened = _re.sub(
        r"CHECK\s*\(\s*status\s+IN\s*\(\s*'Confirmed'\s*,\s*'Cancelled'\s*,\s*'Completed'\s*\)\s*\)",
        "CHECK (status IN ('Confirmed','Cancelled','Completed','No-show'))",
        old_sql, flags=_re.IGNORECASE)
    if widened == old_sql:
        raise RuntimeError("Could not safely identify the reservations status constraint for No-show migration")
    fk_was_on = int(conn.execute("PRAGMA foreign_keys").fetchone()[0])
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        conn.execute("DROP TABLE IF EXISTS reservations_v2")
        create_sql = _re.sub(r"^CREATE\s+TABLE\s+reservations\b", "CREATE TABLE reservations_v2", widened,
                             count=1, flags=_re.IGNORECASE)
        conn.execute(create_sql)
        base_cols = {r["name"] for r in conn.execute("PRAGMA table_info(reservations_v2)")}
        for col in conn.execute("PRAGMA table_info(reservations)").fetchall():
            name = col["name"]
            if name in base_cols:
                continue
            declaration = f'"{name}" {col["type"] or "TEXT"}'
            if col["notnull"]:
                declaration += " NOT NULL"
            if col["dflt_value"] is not None:
                declaration += " DEFAULT " + str(col["dflt_value"])
            if name == "no_show":
                declaration += " CHECK(no_show IN (0,1))"
            elif name == "guest_count":
                declaration += " CHECK(guest_count >= 1)"
            conn.execute("ALTER TABLE reservations_v2 ADD COLUMN " + declaration)
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(reservations)")]
        joined = ",".join('"' + c.replace('"','""') + '"' for c in cols)
        conn.execute(f"INSERT INTO reservations_v2({joined}) SELECT {joined} FROM reservations")
        conn.execute("DROP TABLE reservations")
        conn.execute("ALTER TABLE reservations_v2 RENAME TO reservations")
        conn.executescript("""
            CREATE INDEX IF NOT EXISTS idx_res_room_dates ON reservations(room_id,check_in,check_out);
            CREATE INDEX IF NOT EXISTS idx_res_status ON reservations(status);
            CREATE INDEX IF NOT EXISTS idx_res_checkin ON reservations(check_in);
            CREATE INDEX IF NOT EXISTS idx_res_guest_status ON reservations(guest_id,status,check_out);
            CREATE INDEX IF NOT EXISTS idx_res_room_status_dates ON reservations(room_id,status,check_in,check_out);
            CREATE INDEX IF NOT EXISTS idx_res_checkout ON reservations(check_out);
            CREATE TRIGGER no_double_booking_insert
            BEFORE INSERT ON reservations
            WHEN NEW.status='Confirmed' AND EXISTS(
              SELECT 1 FROM reservations WHERE room_id=NEW.room_id AND status='Confirmed'
                AND NEW.check_in<check_out AND NEW.check_out>check_in)
            BEGIN SELECT RAISE(ABORT,'Room is already booked for these dates'); END;
            CREATE TRIGGER no_double_booking_update
            BEFORE UPDATE OF room_id,check_in,check_out,status ON reservations
            WHEN NEW.status='Confirmed' AND EXISTS(
              SELECT 1 FROM reservations WHERE room_id=NEW.room_id AND status='Confirmed'
                AND reservation_id<>NEW.reservation_id AND NEW.check_in<check_out AND NEW.check_out>check_in)
            BEGIN SELECT RAISE(ABORT,'Room is already booked for these dates'); END;
            CREATE TRIGGER no_booking_in_maintenance
            BEFORE INSERT ON reservations
            WHEN (SELECT status FROM rooms WHERE room_id=NEW.room_id)='Maintenance'
            BEGIN SELECT RAISE(ABORT,'Room is under maintenance'); END;
        """)
    finally:
        if fk_was_on:
            conn.execute("PRAGMA foreign_keys=ON")
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(f"No-show migration produced foreign-key violations: {len(violations)}")
    return True


def migrate(path):
    """Bring a database made by an older version up to date (adds the locked nightly rate and date indexes)."""
    conn = connect(path)
    try:
        ensure_no_show_status_schema(conn)
        ensure_guest_auth_schema(conn)
        ensure_payment_schema(conn)
        columns = [r[1] for r in conn.execute("PRAGMA table_info(reservations)")]
        if "nightly_rate" not in columns:
            conn.execute("ALTER TABLE reservations ADD COLUMN nightly_rate REAL NOT NULL DEFAULT 0")
            # old reservations keep the price they were booked at: rate = saved total / nights
            conn.execute("""UPDATE reservations SET nightly_rate =
                             total_price / MAX(1, CAST(julianday(check_out) - julianday(check_in) AS INTEGER))""")
        if "guest_count" not in columns:
            conn.execute("ALTER TABLE reservations ADD COLUMN guest_count INTEGER NOT NULL DEFAULT 1 CHECK (guest_count >= 1)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_res_checkin ON reservations(check_in)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_pay_date ON payments(payment_date)")
        import enhancements
        enhancements.init(conn)
        import features
        if features.ensure_columns(conn):          # housekeeping and check-in columns were just added
            features.seed_housekeeping(conn)
        # Demo logins are useful in local development, but must never be
        # provisioned as a side effect of upgrading a production database.
        if os.environ.get("APP_ENV", "development").lower() != "production":
            seed_loyalty_demo_accounts(conn)
    finally:
        conn.close()
    _restrict_db_file(path)


# Demo guest accounts are opt-in and obtain their passwords only from local
# environment variables. The repository never contains demo credentials.
DEMO_LOYALTY_ACCOUNTS = (
    ("None", "Loyalty None", "demo.none@hotel.test", "DEMO_NONE_PASSWORD", 0),
    ("Silver", "Loyalty Silver", "demo.silver@hotel.test", "DEMO_SILVER_PASSWORD", 2),
    ("Gold", "Loyalty Gold", "demo.gold@hotel.test", "DEMO_GOLD_PASSWORD", 5),
    ("Platinum", "Loyalty Platinum", "demo.platinum@hotel.test", "DEMO_PLATINUM_PASSWORD", 10),
)


def seed_loyalty_demo_accounts(conn):
    """Create the four demo profiles; login accounts are opt-in via environment passwords.

    Existing reservation rows are reassigned rather than duplicated, so the demo booking
    total, payments, room availability, and reservation metrics remain unchanged.
    """
    demo_guest_ids = {}
    for tier, full_name, email, password_env, target_stays in DEMO_LOYALTY_ACCOUNTS:
        guest = conn.execute("SELECT guest_id FROM guests WHERE lower(email)=lower(?)", (email,)).fetchone()
        if guest:
            guest_id = guest["guest_id"]
            conn.execute("UPDATE guests SET full_name=?, phone=? WHERE guest_id=?",
                         (full_name, "+7700000000", guest_id))
        else:
            guest_id = conn.execute(
                "INSERT INTO guests(full_name, phone, email) VALUES (?,?,?)",
                (full_name, "+7700000000", email)
            ).lastrowid

        account = conn.execute("SELECT account_id FROM guest_accounts WHERE guest_id=?", (guest_id,)).fetchone()
        demo_password = os.environ.get(password_env, "")
        if not account and demo_password:
            salt, digest = security.hash_password(demo_password)
            conn.execute("INSERT INTO guest_accounts(guest_id,salt,password_hash) VALUES (?,?,?)",
                         (guest_id, salt, digest))
        conn.execute(
            "INSERT OR IGNORE INTO demo_loyalty_profiles(guest_id, simulated_completed_stays) VALUES (?,?)",
            (guest_id, target_stays)
        )
        demo_guest_ids[tier] = guest_id

    # Give Silver, Gold and Platinum profiles useful completed-stay examples.
    # Never take reservations belonging to a registered account or an account already used.
    for tier, _full_name, _email, _password_env, target_stays in DEMO_LOYALTY_ACCOUNTS:
        guest_id = demo_guest_ids[tier]
        if target_stays <= 0:
            continue
        already_has_history = conn.execute(
            "SELECT 1 FROM reservations WHERE guest_id=? LIMIT 1", (guest_id,)
        ).fetchone()
        if already_has_history:
            continue
        candidates = conn.execute(
            """SELECT r.reservation_id FROM reservations r
               JOIN guests g ON g.guest_id=r.guest_id
               WHERE r.status='Completed'
                 AND g.email GLOB 'guest[0-9]*@example.kz'
                 AND r.guest_id NOT IN (SELECT guest_id FROM guest_accounts)
                 AND r.guest_id NOT IN (SELECT guest_id FROM demo_loyalty_profiles)
               ORDER BY r.check_in DESC, r.reservation_id DESC LIMIT ?""",
            (target_stays,)
        ).fetchall()
        if len(candidates) < target_stays:
            continue
        conn.executemany(
            "UPDATE reservations SET guest_id=? WHERE reservation_id=?",
            [(guest_id, row["reservation_id"]) for row in candidates]
        )


FIRST_NAMES = ["Aigerim", "Daniyar", "Marat", "Sara", "Timur", "Dana", "Yerlan", "Madina", "Askar", "Aliya",
               "Nurlan", "Zhanna", "Bauyrzhan", "Gulnara", "Ruslan", "Aizhan", "Kairat", "Saltanat", "Arman", "Dinara",
               "Berik", "Lyazzat", "Ermek", "Karina", "Sanzhar", "Laura", "Olzhas", "Assel", "Ilyas", "Moldir"]
LAST_NAMES = ["Sarsenov", "Kenzhebayev", "Bekov", "Nurmagambetova", "Akhmetov", "Zhaksylykov", "Tursynov", "Omarova",
              "Serikbayev", "Abdrakhmanova", "Kassymov", "Dosmailova", "Mukhametov", "Zhumabekova", "Satybaldiyev",
              "Ibraimova", "Baimukhanov", "Temirova", "Utegenov", "Kaliyeva"]


def seed_demo_data(conn, today, total=None):
    """Fictional guests and exactly `total` reservations (default 5,000) spread evenly over all bookable rooms
    and over the past 6 years, up to 45 days after today.

    Stays never overlap in the same room, about 12% are cancelled (with a refund), and
    stays that already ended are Completed. This gives the interface a realistic amount of data.
    """
    total = DEMO_RESERVATIONS if total is None else int(total)
    rng = random.Random(42)
    guests = max(12, min(900, total // 6))
    conn.execute("BEGIN")
    for i in range(1, guests + 1):
        conn.execute("INSERT INTO guests(full_name, phone, email) VALUES (?,?,?)",
                     (f"{FIRST_NAMES[(i - 1) % len(FIRST_NAMES)]} {LAST_NAMES[(i * 7) % len(LAST_NAMES)]}",
                      f"+7701{i:07d}", f"guest{i}@example.kz"))
    rooms = conn.execute(
        """SELECT r.room_id, rt.price_per_night FROM rooms r JOIN room_types rt USING(room_type_id)
           WHERE r.status = 'Available' ORDER BY r.room_id""").fetchall()
    per_room = [total // len(rooms) + (1 if i < total % len(rooms) else 0) for i in range(len(rooms))]
    try:
        first_day = today.replace(year=today.year - HISTORY_YEARS)
    except ValueError:                                      # 29 February
        first_day = today.replace(year=today.year - HISTORY_YEARS, day=28)
    last_day = today + timedelta(days=45)                   # the newest stays are upcoming bookings
    span = (last_day - first_day).days
    for room, count in zip(rooms, per_room):
        # cut the room's calendar into `count` equal slots and put one stay in each slot:
        # reservations are spread evenly over the years and can never overlap
        for k in range(count):
            slot_start = k * span // count
            slot_len = (k + 1) * span // count - slot_start
            nights = min(rng.randint(1, 4), slot_len)
            ci = first_day + timedelta(days=slot_start + rng.randint(0, slot_len - nights))
            co = ci + timedelta(days=nights)
            total_price = nights * room["price_per_night"]
            status = "Completed" if co < today else "Confirmed"
            res_id = conn.execute(
                "INSERT INTO reservations(guest_id, room_id, check_in, check_out, status, total_price, nightly_rate) VALUES (?,?,?,?,?,?,?)",
                (rng.randint(1, guests), room["room_id"], ci.isoformat(), co.isoformat(), status, total_price,
                 room["price_per_night"])).lastrowid
            pay_day = min(today, ci - timedelta(days=rng.randint(3, 10)))
            method = rng.choice(METHODS)
            conn.execute("INSERT INTO payments(reservation_id, amount, payment_method, payment_date, status) VALUES (?,?,?,?,?)",
                         (res_id, total_price, method, pay_day.isoformat(), "Paid"))
            if rng.random() < 0.12:     # a cancelled booking (does not block the room)
                conn.execute("UPDATE reservations SET status='Cancelled' WHERE reservation_id=?", (res_id,))
                conn.execute("INSERT INTO payments(reservation_id, amount, payment_method, payment_date, status) VALUES (?,?,?,?,?)",
                             (res_id, total_price, method, min(today, pay_day + timedelta(days=1)).isoformat(), "Refunded"))
    conn.execute("COMMIT")


def add_demo_records(conn, count, today=None):
    """Add `count` more past reservations INTO the existing history. Nothing that exists is changed or deleted.

    The new stays are placed in free gaps between the existing stays of the same rooms, inside the
    period the data already covers (from the earliest stay until yesterday), so they never overlap
    a Confirmed booking. If the rooms are too full for that, the history is extended year by year
    further back. New fictional guests, payments and refunds are created as well.
    Returns {"added": number, "first": earliest date, "last": latest date}.
    """
    import bisect
    count = int(count)
    if count <= 0:
        raise BookingError("The number of records must be positive.", 400, "bad_count")
    today = today or timeutil.hotel_today()
    existing = conn.execute("SELECT COUNT(*) FROM reservations").fetchone()[0]
    rng = random.Random(1000 + existing)                 # a different result each time it is used
    rooms = conn.execute(
        """SELECT r.room_id, rt.price_per_night FROM rooms r JOIN room_types rt USING(room_type_id)
           WHERE r.status = 'Available' ORDER BY r.room_id""").fetchall()
    if not rooms:
        raise BookingError("There are no available rooms to build stays for.", 400, "no_rooms")
    oldest = conn.execute("SELECT MIN(check_in) FROM reservations").fetchone()[0]
    try:
        default_first = today.replace(year=today.year - HISTORY_YEARS)
    except ValueError:                                    # 29 February
        default_first = today.replace(year=today.year - HISTORY_YEARS, day=28)
    first_day = min(date.fromisoformat(oldest), default_first) if oldest else default_first
    if (today - first_day).days < 10:
        raise BookingError("There is not enough past time to place new stays.", 400, "no_room_in_history")
    # existing stays that block a room, per room, as sorted lists of (check_in, check_out) day numbers
    busy = {r["room_id"]: [] for r in rooms}
    for row in conn.execute("SELECT room_id, check_in, check_out FROM reservations WHERE status IN ('Confirmed','Completed')"):
        if row["room_id"] in busy:
            busy[row["room_id"]].append((date.fromisoformat(row["check_in"]).toordinal(), date.fromisoformat(row["check_out"]).toordinal()))
    for stays in busy.values():
        stays.sort()

    def is_free(stays, a, b):
        i = bisect.bisect_left(stays, (a, a))
        if i > 0 and stays[i - 1][1] > a:                 # the stay before ends after our check-in
            return False
        if i < len(stays) and stays[i][0] < b:            # the stay after starts before our check-out
            return False
        return True

    conn.execute("BEGIN")
    try:
        last_guest = conn.execute("SELECT COALESCE(MAX(guest_id), 0) FROM guests").fetchone()[0]
        for i in range(1, max(1, min(900, count // 6)) + 1):
            idx = last_guest + i
            email = f"guest{idx}@example.kz"
            while conn.execute("SELECT 1 FROM guests WHERE email = ?", (email,)).fetchone():
                email = f"guest{idx}.{rng.randint(1000, 9999)}@example.kz"
            conn.execute("INSERT INTO guests(full_name, phone, email) VALUES (?,?,?)",
                         (f"{FIRST_NAMES[idx % len(FIRST_NAMES)]} {LAST_NAMES[(idx * 7) % len(LAST_NAMES)]}",
                          f"+7701{idx:07d}", email))
        # only demo guests get the new history, guests that real people created are left alone
        guest_ids = [r[0] for r in conn.execute("SELECT guest_id FROM guests WHERE email LIKE 'guest%@example.kz'")]
        per_room = [count // len(rooms) + (1 if i < count % len(rooms) else 0) for i in range(len(rooms))]
        added, first_new, last_new = 0, today, first_day
        for room, number in zip(rooms, per_room):
            stays = busy[room["room_id"]]
            for _ in range(number):
                placed = False
                for _round in range(12):
                    for _attempt in range(200):
                        nights = rng.randint(1, 4)
                        ci = first_day + timedelta(days=rng.randint(0, max(0, (today - first_day).days - nights - 1)))
                        co = ci + timedelta(days=nights)
                        if co < today and is_free(stays, ci.toordinal(), co.toordinal()):
                            placed = True
                            break
                    if placed:
                        break
                    first_day -= timedelta(days=365)        # the calendar is too full: go one more year back
                if not placed:
                    raise BookingError("The past calendar is too full to place all new stays. Add fewer records.", 400, "history_full")
                bisect.insort(stays, (ci.toordinal(), co.toordinal()))
                total_price = nights * room["price_per_night"]
                res_id = conn.execute(
                    "INSERT INTO reservations(guest_id, room_id, check_in, check_out, status, total_price, nightly_rate) VALUES (?,?,?,?,?,?,?)",
                    (rng.choice(guest_ids), room["room_id"], ci.isoformat(), co.isoformat(), "Completed", total_price,
                     room["price_per_night"])).lastrowid
                pay_day = min(today, ci - timedelta(days=rng.randint(3, 10)))
                method = rng.choice(METHODS)
                conn.execute("INSERT INTO payments(reservation_id, amount, payment_method, payment_date, status) VALUES (?,?,?,?,?)",
                             (res_id, total_price, method, pay_day.isoformat(), "Paid"))
                if rng.random() < 0.12:                   # a cancelled booking (does not block the room)
                    conn.execute("UPDATE reservations SET status='Cancelled' WHERE reservation_id=?", (res_id,))
                    conn.execute("INSERT INTO payments(reservation_id, amount, payment_method, payment_date, status) VALUES (?,?,?,?,?)",
                                 (res_id, total_price, method, min(today, pay_day + timedelta(days=1)).isoformat(), "Refunded"))
                added += 1
                first_new, last_new = min(first_new, ci), max(last_new, co)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return {"added": added, "first": first_new.isoformat(), "last": last_new.isoformat()}


# ---------------------------------------------------------------- validation helpers
def parse_dates(check_in, check_out):
    """Return (check_in, check_out, nights) as text and number, or raise BookingError."""
    try:
        ci_text, co_text = str(check_in).strip(), str(check_out).strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", ci_text) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", co_text):
            raise ValueError
        d1 = date.fromisoformat(ci_text)
        d2 = date.fromisoformat(co_text)
    except ValueError:
        raise BookingError("Dates must be written as YYYY-MM-DD, for example 2026-11-10.", 400, "bad_dates")
    if d2 <= d1:
        raise BookingError("Check-out must be later than check-in.", 400, "bad_dates")
    if (d2 - d1).days > 60:
        raise BookingError("A booking can be at most 60 nights.", 400, "bad_dates")
    return d1.isoformat(), d2.isoformat(), (d2 - d1).days


def require_not_past(check_in, today=None):
    today = today or timeutil.hotel_today()
    if datetime.strptime(check_in, "%Y-%m-%d").date() < today:
        raise BookingError("Check-in cannot be in the past.", 400, "past_date")


def require_booking_window(check_in, check_out, today=None, max_days=365):
    """Restrict stays to the hotel's next 365 calendar days, inclusive."""
    today = today or timeutil.hotel_today()
    require_not_past(check_in, today)
    start, end = date.fromisoformat(check_in), date.fromisoformat(check_out)
    latest = today + timedelta(days=max_days)
    if start < today or end > latest:
        raise BookingError(
            f"Booking dates must be between {today.isoformat()} and {latest.isoformat()}.",
            400, "date_out_of_range")


def friendly(error):
    text = str(error)
    if "already booked" in text:
        return BookingError("Room is already booked for these dates.", 409, "room_unavailable")
    if "maintenance" in text:
        return BookingError("Room is under maintenance and cannot be booked.", 409, "room_maintenance")
    if "FOREIGN KEY" in text:
        return BookingError("The guest or the room does not exist.", 400, "not_found")
    return BookingError("The database rejected this data: " + text, 400, "db_error")


def hours_until_checkin(check_in, now=None):
    now = now or timeutil.hotel_now_naive()
    start = datetime.strptime(check_in, "%Y-%m-%d") + timedelta(hours=CHECK_IN_HOUR)
    return (start - now).total_seconds() / 3600.0


# ---------------------------------------------------------------- rooms
def search_free_rooms(conn, check_in, check_out):
    """Available rooms with no Confirmed reservation overlapping the dates."""
    ci, co, nights = parse_dates(check_in, check_out)
    rows = conn.execute(
        """SELECT ro.room_id, ro.room_number, ro.floor, rt.type_name, rt.capacity, rt.price_per_night,
                  (SELECT ROUND(AVG(v.rating),2) FROM reviews v JOIN reservations rv USING(reservation_id) WHERE rv.room_id=ro.room_id) AS average_rating,
                  (SELECT COUNT(*) FROM reviews v JOIN reservations rv USING(reservation_id) WHERE rv.room_id=ro.room_id) AS review_count
           FROM rooms ro JOIN room_types rt ON ro.room_type_id = rt.room_type_id
           WHERE ro.status = 'Available' AND ro.room_id NOT IN (
               SELECT room_id FROM reservations
               WHERE status = 'Confirmed' AND ? < check_out AND ? > check_in)
             AND NOT EXISTS (SELECT 1 FROM maintenance_tickets t WHERE t.room_id=ro.room_id
               AND t.status IN ('Open','In Progress') AND t.start_date < ? AND t.expected_end_date >= ?)
           ORDER BY rt.price_per_night, ro.room_number""", (ci, co, co, ci)).fetchall()
    return [dict(r, total_price=r["price_per_night"] * nights) for r in rows], nights


def get_calendar_data(conn, start_date, end_date):
    """Room calendar for [start_date, end_date): all rooms, the stays that overlap the period
    (Confirmed and Completed) and the number of guests staying each night."""
    ci, co, _ = parse_dates(start_date, end_date)
    rooms = conn.execute(
        """SELECT ro.room_id, ro.room_number, ro.floor, rt.type_name
           FROM rooms ro JOIN room_types rt ON ro.room_type_id = rt.room_type_id
           ORDER BY ro.room_number""").fetchall()
    reservations = conn.execute(
        """SELECT r.reservation_id, r.room_id, r.check_in, r.check_out, r.status, g.full_name
           FROM reservations r JOIN guests g ON r.guest_id = g.guest_id
           WHERE r.status IN ('Confirmed','Completed') AND r.check_in < ? AND r.check_out > ?
           ORDER BY r.check_in""", (co, ci)).fetchall()
    daily_guests = []
    day, end = date.fromisoformat(ci), date.fromisoformat(co)
    while day < end:
        d = day.isoformat()
        n = conn.execute(
            """SELECT COALESCE(SUM(guest_count),0) FROM reservations
               WHERE status IN ('Confirmed','Completed') AND check_in <= ? AND check_out > ?""", (d, d)).fetchone()[0]
        daily_guests.append({"date": d, "guests": n})
        day += timedelta(days=1)
    return {"rooms": [dict(r) for r in rooms], "reservations": [dict(r) for r in reservations],
            "daily_guests": daily_guests}


def get_room(conn, room_id):
    return conn.execute(
        """SELECT ro.room_id, ro.room_number, ro.status, ro.floor, rt.type_name, rt.capacity, rt.price_per_night
           FROM rooms ro JOIN room_types rt ON ro.room_type_id = rt.room_type_id
           WHERE ro.room_id = ?""", (room_id,)).fetchone()


def alternatives(conn, check_in, check_out, exclude_room_id=None, limit=4):
    rooms, _ = search_free_rooms(conn, check_in, check_out)
    return [r for r in rooms if r["room_id"] != exclude_room_id][:limit]


# ---------------------------------------------------------------- booking
def _confirmation_text(res_id, guest_name, room, ci, co, nights, total):
    return (f"Dear {guest_name},\n\nYour booking is confirmed.\n\n"
            f"Reservation number: {res_id}\nRoom: {room['room_number']} ({room['type_name']})\n"
            f"Check-in: {ci} from {CHECK_IN_HOUR}:00\nCheck-out: {co}\nNights: {nights}\n"
            f"Total paid: {total:,.0f} KZT\n\n"
            "You can view and manage this reservation from the My Reservations page after signing in.\n"
            "Show the QR check-in pass to the front desk when you arrive.\n")


def book_room(conn, room_id, check_in, check_out, method, full_name="", phone="", email="",
              guest_id=None, simulate_payment_failure=False, add_ons=None, guest_count=1):
    """Save the guest (if new), the reservation, the payment and the confirmation email as ONE transaction.

    If any step fails everything is rolled back, so no half-finished booking remains.
    """
    ci, co, nights = parse_dates(check_in, check_out)
    require_booking_window(ci, co)
    if method not in METHODS:
        raise BookingError("Choose a payment method: Card, Cash or Transfer.", 400, "bad_method")
    if isinstance(room_id, bool) or not (isinstance(room_id, int) or
            (isinstance(room_id, str) and re.fullmatch(r"[1-9][0-9]*", room_id))):
        raise BookingError("Use the internal numeric room ID.", 400, "bad_room_id")
    room_id = int(room_id)
    try:
        guest_count = int(guest_count)
    except (TypeError, ValueError):
        raise BookingError("Enter a valid number of guests.", 400, "bad_guest_count")
    if guest_count < 1 or guest_count > 8:
        raise BookingError("Guest count must be between 1 and 8.", 400, "bad_guest_count")
    if guest_id is None:
        full_name, phone, email = str(full_name).strip(), str(phone).strip(), str(email).strip()
        if not full_name or not phone or not email:
            raise BookingError("Name, phone and email are required.", 400, "missing_field")
        if len(full_name) > 100 or len(email) > 100:
            raise BookingError("Name and email must be at most 100 characters.", 400, "bad_field")
        if not _PHONE_RE.match(phone):
            raise BookingError("Phone may contain digits, spaces, + ( ) and -, 6 to 20 characters.", 400, "bad_field")
        if not _EMAIL_RE.match(email):
            raise BookingError("Enter a valid email address, for example name@example.com.", 400, "bad_field")

    conn.execute("BEGIN IMMEDIATE")  # take the write lock before checking anything
    try:
        room = get_room(conn, room_id)
        if room is None:
            raise BookingError("The room does not exist.", 404, "not_found")
        if guest_count > int(room["capacity"]):
            raise BookingError(f"This room accommodates up to {room['capacity']} guests.", 400, "room_capacity_exceeded")
        import services
        services.assert_room_available(conn, room_id, ci, co)
        if guest_id is None:
            found = conn.execute("SELECT guest_id, full_name FROM guests WHERE lower(email) = lower(?)", (email,)).fetchone()
            if found:
                guest_id, full_name = found["guest_id"], found["full_name"]
            else:
                guest_id = conn.execute("INSERT INTO guests(full_name, phone, email) VALUES (?,?,?)",
                                        (full_name, phone, email)).lastrowid
        import enhancements
        loyalty = enhancements.loyalty(conn, guest_id)
        base_total = nights * room["price_per_night"]
        discount = round(base_total * loyalty["discount_percent"] / 100.0, 2)
        addons = [] if add_ons is None else add_ons
        if not isinstance(addons, list) or len(addons) > 8 or any(not isinstance(key, str) for key in addons):
            raise BookingError("Booking extras must be a list of valid extra names.", 422, "bad_addon")
        if len(set(addons)) != len(addons):
            raise BookingError("Each booking extra can only be selected once.", 400, "duplicate_addon")
        addon_total = 0.0
        selected = []
        for key in addons:
            if key not in enhancements.ADDONS:
                raise BookingError("Unknown booking extra.", 400, "bad_addon")
            label, unit = enhancements.ADDONS[key]
            addon_total += unit
            selected.append((key, unit, label))
        total = base_total - discount + addon_total
        pending_mode = os.environ.get("ENABLE_PAYMENT_HOLDS", "0") == "1"
        hold_expires = (datetime.now(timezone.utc) + timedelta(minutes=int(os.environ.get("PAYMENT_HOLD_MINUTES", "15")))).strftime("%Y-%m-%d %H:%M:%S") if pending_mode else None
        res_id = conn.execute(
            """INSERT INTO reservations(guest_id, room_id, check_in, check_out, status, total_price, nightly_rate,
               guest_count, loyalty_tier, loyalty_discount, base_total, payment_status, hold_expires_at)
               VALUES (?,?,?,?, 'Confirmed', ?, ?, ?, ?, ?, ?, ?, ?)""",
            (guest_id, room_id, ci, co, total, room["price_per_night"], guest_count,
             loyalty["tier"], discount, base_total, "Pending" if pending_mode else "Paid", hold_expires)).lastrowid
        for key, unit, label in selected:
            conn.execute("INSERT INTO reservation_addons(reservation_id,addon_key,unit_price) VALUES(?,?,?)", (res_id,key,unit))
            conn.execute("INSERT INTO revenue_lines(reservation_id,category,amount) VALUES(?,?,?)", (res_id,label,unit))
        if simulate_payment_failure:
            raise BookingError("Payment failed. The reservation was not saved.", 402, "payment_failed")
        if pending_mode:
            conn.execute("INSERT INTO payment_intents(reservation_id,amount,payment_method,status,expires_at) VALUES (?,?,?,'Pending',?)",
                         (res_id, total, method, hold_expires))
            email_id = None
        else:
            conn.execute(
                """INSERT INTO payments(reservation_id, amount, payment_method, payment_date, status)
                   VALUES (?,?,?, date('now'), 'Paid')""", (res_id, total, method))
            email_id = conn.execute(
                "INSERT INTO emails(reservation_id, to_email, subject, body) VALUES (?,?,?,?)",
                (res_id, email or conn.execute("SELECT email FROM guests WHERE guest_id=?", (guest_id,)).fetchone()[0],
                 f"Booking confirmation #{res_id}", _confirmation_text(res_id, full_name, room, ci, co, nights, total))).lastrowid
        to_email = email or conn.execute("SELECT email FROM guests WHERE guest_id=?", (guest_id,)).fetchone()[0]
        conn.execute("COMMIT")
    except BookingError:
        conn.execute("ROLLBACK")
        raise
    except sqlite3.Error as e:
        conn.execute("ROLLBACK")
        raise friendly(e)
    return {"reservation_id": res_id, "room_id": room_id, "room_number": room["room_number"],
            "type_name": room["type_name"], "check_in": ci, "check_out": co, "nights": nights,
            "total_price": total, "base_total": base_total, "guest_count": guest_count, "loyalty_tier": loyalty["tier"],
            "loyalty_discount_percent": loyalty["discount_percent"], "loyalty_discount_amount": discount,
            "addons_total": addon_total, "email_id": email_id, "to_email": to_email,
            "payment_status": "Pending" if pending_mode else "Paid", "hold_expires_at": hold_expires}


# ---------------------------------------------------------------- confirmation emails (FR-02)
def send_transactional_email(to_email, subject, body):
    """Send security mail only through configured SMTP; never silently simulate OTP delivery."""
    host = os.environ.get("SMTP_HOST")
    if not host:
        raise BookingError("Password recovery email requires SMTP_HOST to be configured.", 503, "smtp_not_configured")
    msg = EmailMessage()
    msg["From"] = os.environ.get("SMTP_FROM", "bookings@hotel.example")
    msg["To"], msg["Subject"] = to_email, subject
    msg.set_content(body)
    with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", "587")), timeout=10) as smtp:
        smtp.starttls()
        if os.environ.get("SMTP_USER"):
            smtp.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
        smtp.send_message(msg)


def deliver_pending_emails(conn):
    """Send every Pending email. Uses SMTP if SMTP_HOST is set, otherwise delivery is simulated."""
    host = os.environ.get("SMTP_HOST")
    sent = 0
    for row in conn.execute("SELECT * FROM emails WHERE status = 'Pending' ORDER BY email_id").fetchall():
        try:
            if host:
                send_transactional_email(row["to_email"], row["subject"], row["body"])
                channel = "smtp"
            else:
                channel = "simulated"
            conn.execute("UPDATE emails SET status='Sent', channel=?, sent_at=datetime('now') WHERE email_id=?",
                         (channel, row["email_id"]))
            sent += 1
        except Exception:
            conn.execute("UPDATE emails SET status='Failed', channel='smtp' WHERE email_id=?", (row["email_id"],))
    return sent


def resend_email(conn, email_id):
    """Queue a copy of an email so that it is sent again. The old row stays as history. Returns the new id."""
    row = conn.execute("SELECT * FROM emails WHERE email_id = ?", (email_id,)).fetchone()
    if row is None:
        raise BookingError("Email not found.", 404, "not_found")
    subject = row["subject"] if row["subject"].endswith("(resent)") else row["subject"] + " (resent)"
    return conn.execute("INSERT INTO emails(reservation_id, to_email, subject, body) VALUES (?,?,?,?)",
                        (row["reservation_id"], row["to_email"], subject, row["body"])).lastrowid


def change_password(conn, staff_id, current, new, keep_token=None):
    """Change a staff password. The current password must be right, the new one must pass the password rules."""
    row = conn.execute("SELECT * FROM staff WHERE staff_id = ?", (staff_id,)).fetchone()
    if row is None:
        raise BookingError("Staff member not found.", 404, "not_found")
    if not security.verify_password(current, row["salt"], row["password_hash"]):
        raise BookingError("The current password is wrong.", 403, "wrong_password")
    if new == current:
        raise BookingError("Choose a password that is different from the current one.", 400, "same_password")
    problem = security.password_problem(new, row["email"])
    if problem:
        raise BookingError(problem, 400, "weak_password")
    salt, digest = security.hash_password(new)
    conn.execute("UPDATE staff SET salt = ?, password_hash = ? WHERE staff_id = ?", (salt, digest, staff_id))
    security.end_other_sessions(conn, staff_id, keep_token)


def get_email(conn, email_id):
    return conn.execute("SELECT * FROM emails WHERE email_id = ?", (email_id,)).fetchone()


def list_emails(conn, limit=100):
    """Return the staff email outbox. Legacy management codes are removed by migration."""
    rows = conn.execute(
        "SELECT email_id, reservation_id, to_email, subject, body, status, channel, created_at, sent_at "
        "FROM emails ORDER BY email_id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(row) for row in rows]


# ---------------------------------------------------------------- reading reservations
_NET_PAID = ("COALESCE((SELECT SUM(CASE p.status WHEN 'Paid' THEN p.amount WHEN 'Refunded' THEN -p.amount ELSE 0 END) "
             "FROM payments p WHERE p.reservation_id = r.reservation_id), 0)")


def _decorate(row, now=None):
    d = dict(row)
    hours = hours_until_checkin(d["check_in"], now)
    d["hours_until_checkin"] = round(hours, 1)
    d["free_cancellation"] = d["status"] == "Confirmed" and hours >= FREE_CANCEL_HOURS
    try:
        import enhancements
        d.update(enhancements.refund_percent(d["check_in"], now))
    except Exception:
        pass
    d["nights"] = (datetime.strptime(d["check_out"], "%Y-%m-%d") - datetime.strptime(d["check_in"], "%Y-%m-%d")).days
    return d


def reservation_detail(conn, reservation_id, now=None):
    row = conn.execute(
        f"""SELECT r.reservation_id, r.status, r.payment_status, r.hold_expires_at, r.no_show, r.check_in, r.check_out, r.total_price, r.created_at, r.guest_count,
                   g.full_name, g.email, g.phone, ro.room_number, ro.room_id, rt.type_name,
                   r.loyalty_tier, r.loyalty_discount,
                   (SELECT payment_method FROM payments p WHERE p.reservation_id=r.reservation_id ORDER BY p.payment_id DESC LIMIT 1) AS payment_method,
                   {_NET_PAID} AS paid
            FROM reservations r JOIN guests g ON g.guest_id = r.guest_id
            JOIN rooms ro ON ro.room_id = r.room_id JOIN room_types rt ON rt.room_type_id = ro.room_type_id
            WHERE r.reservation_id = ?""", (reservation_id,)).fetchone()
    return _decorate(row, now) if row else None


_RES_JOINS = """FROM reservations r JOIN guests g ON g.guest_id = r.guest_id
               JOIN rooms ro ON ro.room_id = r.room_id JOIN room_types rt ON rt.room_type_id = ro.room_type_id"""


def _reservation_filter(status, q, date_from, date_to):
    """The WHERE clause shared by the paged list and the CSV export."""
    where, args = [], []
    if status in ("Confirmed", "Completed", "Cancelled"):
        where.append("r.status = ?")
        args.append(status)
    if q and q.strip():
        like = f"%{q.strip().lower()}%"
        where.append("(lower(g.full_name) LIKE ? OR lower(g.email) LIKE ? OR ro.room_number LIKE ? OR CAST(r.reservation_id AS TEXT) = ?)")
        args += [like, like, like, q.strip()]
    for value, op in ((date_from, ">="), (date_to, "<=")):
        if value:
            try:
                datetime.strptime(value, "%Y-%m-%d")
            except ValueError:
                raise BookingError("Filter dates must be written as YYYY-MM-DD.", 400, "bad_dates")
            where.append(f"r.check_in {op} ?")
            args.append(value)
    return (("WHERE " + " AND ".join(where)) if where else ""), args


def list_reservations(conn, status=None, q=None, now=None, page=1, page_size=50,
                      date_from=None, date_to=None, order="desc"):
    """One page of reservations. Returns (rows, total) where total counts all rows that match the filter."""
    clause, args = _reservation_filter(status, q, date_from, date_to)
    page_size = max(1, min(int(page_size), 200))
    page = max(1, int(page))
    total = conn.execute(f"SELECT COUNT(*) {_RES_JOINS} {clause}", args).fetchone()[0]
    direction = "ASC" if order == "asc" else "DESC"
    rows = conn.execute(
        f"""SELECT r.reservation_id, r.status, r.payment_status, r.hold_expires_at, r.no_show, r.check_in, r.check_out, r.total_price,
                   g.full_name, g.email, ro.room_number, rt.type_name, {_NET_PAID} AS paid
            {_RES_JOINS} {clause}
            ORDER BY r.check_in {direction}, r.reservation_id {direction} LIMIT ? OFFSET ?""",
        args + [page_size, (page - 1) * page_size]).fetchall()
    return [_decorate(r, now) for r in rows], total


EXPORT_LIMIT = 50000


def csv_cell(value):
    """Text that starts with = + - @ could run as a formula in Excel, so it gets a leading apostrophe."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def reservations_csv(conn, status=None, q=None, date_from=None, date_to=None, order="desc", limit=EXPORT_LIMIT):
    """All reservations that match the filter as CSV text (UTF-8 with a BOM so Excel shows letters correctly)."""
    import csv
    import io
    clause, args = _reservation_filter(status, q, date_from, date_to)
    direction = "ASC" if order == "asc" else "DESC"
    rows = conn.execute(
        f"""SELECT r.reservation_id, g.full_name, g.email, ro.room_number, rt.type_name, r.check_in, r.check_out,
                   CAST(julianday(r.check_out) - julianday(r.check_in) AS INTEGER) AS nights, r.status,
                   r.nightly_rate, r.total_price, {_NET_PAID} AS paid
            {_RES_JOINS} {clause}
            ORDER BY r.check_in {direction}, r.reservation_id {direction} LIMIT ?""", args + [limit]).fetchall()
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["reservation_id", "guest", "email", "room", "room_type", "check_in", "check_out", "nights",
                     "status", "nightly_rate", "total_price", "paid_net"])
    for r in rows:
        writer.writerow([r["reservation_id"], csv_cell(r["full_name"]), csv_cell(r["email"]), csv_cell(r["room_number"]),
                         csv_cell(r["type_name"]), r["check_in"], r["check_out"], r["nights"], r["status"],
                         r["nightly_rate"], r["total_price"], r["paid"]])
    return "\ufeff" + out.getvalue(), len(rows)


def complete_past_reservations(conn, today=None):
    """Close past stays without awarding loyalty to guests who never checked in."""
    today = today or timeutil.hotel_today().isoformat()
    completed = conn.execute("UPDATE reservations SET status='Completed' WHERE status='Confirmed' AND checked_in_at IS NOT NULL AND check_out < ?", (today,)).rowcount
    no_shows = conn.execute("UPDATE reservations SET status='No-show', no_show=1 WHERE status='Confirmed' AND checked_in_at IS NULL AND check_out < ?", (today,)).rowcount
    return completed + no_shows


# ---------------------------------------------------------------- cancel and modify (FR-03)
def _net_paid(conn, reservation_id):
    return conn.execute(
        """SELECT COALESCE(SUM(CASE status WHEN 'Paid' THEN amount WHEN 'Refunded' THEN -amount ELSE 0 END), 0)
           FROM payments WHERE reservation_id = ?""", (reservation_id,)).fetchone()[0]


def _last_method(conn, reservation_id):
    row = conn.execute("SELECT payment_method FROM payments WHERE reservation_id=? ORDER BY payment_id DESC LIMIT 1",
                       (reservation_id,)).fetchone()
    return row[0] if row else "Card"


def cancel_reservation(conn, reservation_id, actor_role, now=None, refund=None):
    """Cancel a Confirmed reservation using the automatic date-based refund policy."""
    now = now or timeutil.hotel_now_naive()
    conn.execute("BEGIN IMMEDIATE")
    try:
        r = conn.execute("SELECT * FROM reservations WHERE reservation_id = ?", (reservation_id,)).fetchone()
        if r is None:
            raise BookingError("Reservation not found.", 404, "not_found")
        if r["status"] != "Confirmed":
            raise BookingError("Only a Confirmed reservation can be cancelled.", 409, "not_confirmed")
        if r["checked_in_at"]:
            raise BookingError("An active stay cannot be cancelled. Contact the front desk for early check-out.", 409, "already_checked_in")
        if r["payment_status"] == "Pending":
            conn.execute("UPDATE payment_intents SET status='Failed' WHERE reservation_id=? AND status='Pending'", (reservation_id,))
            conn.execute("UPDATE reservations SET payment_status='Failed' WHERE reservation_id=?", (reservation_id,))
        import enhancements
        policy = enhancements.refund_preview(conn, reservation_id, now)
        # The published date-based policy applies consistently to guests and staff.
        refund_rate = policy["refund_percent"]
        conn.execute("UPDATE reservations SET status = 'Cancelled' WHERE reservation_id = ?", (reservation_id,))
        refunded = 0.0
        paid = _net_paid(conn, reservation_id)
        refunded = round(paid * refund_rate / 100.0, 2)
        if refunded > 0:
            conn.execute("INSERT INTO payments(reservation_id, amount, payment_method, payment_date, status) "
                         "VALUES (?,?,?, date('now'), 'Refunded')", (reservation_id, refunded, _last_method(conn, reservation_id)))
            addon_rows = conn.execute("SELECT category,amount FROM revenue_lines WHERE reservation_id=?", (reservation_id,)).fetchall()
            for addon in addon_rows:
                reversal = round(float(addon["amount"]) * refund_rate / 100.0, 2)
                if reversal:
                    conn.execute("INSERT INTO revenue_adjustments(reservation_id,category,amount) VALUES(?,?,?)",
                                 (reservation_id, addon["category"], -reversal))
        conn.execute("COMMIT")
        return {"reservation_id": reservation_id, "status": "Cancelled", "refunded": refunded, "refund_percent": refund_rate, "days_left": policy["days_left"], "late": policy["days_left"] <= 0}
    except BookingError:
        conn.execute("ROLLBACK")
        raise
    except sqlite3.Error as e:
        conn.execute("ROLLBACK")
        raise friendly(e)


def modify_reservation(conn, reservation_id, new_check_in, new_check_out, actor_role, now=None):
    """Change the dates of a Confirmed reservation. The price difference is charged or refunded."""
    ci, co, nights = parse_dates(new_check_in, new_check_out)
    require_booking_window(ci, co)
    now = now or timeutil.hotel_now_naive()
    conn.execute("BEGIN IMMEDIATE")
    try:
        r = conn.execute("SELECT * FROM reservations WHERE reservation_id = ?", (reservation_id,)).fetchone()
        if r is None:
            raise BookingError("Reservation not found.", 404, "not_found")
        if r["status"] != "Confirmed":
            raise BookingError("Only a Confirmed reservation can be changed.", 409, "not_confirmed")
        if r["payment_status"] == "Pending":
            raise BookingError("Complete payment before modifying this reservation.", 409, "payment_pending")
        if hours_until_checkin(r["check_in"], now) < FREE_CANCEL_HOURS and actor_role not in ("Manager", "Admin"):
            raise BookingError("Less than 24 hours before check-in: manager approval needed.", 403, "manager_approval")
        if r["checked_in_at"]:
            raise BookingError("An active stay cannot be modified.", 409, "already_checked_in")
        import services
        services.assert_room_available(conn, r["room_id"], ci, co, exclude_reservation_id=reservation_id)
        # Preserve the originally locked nightly rate, loyalty discount and add-ons.
        old_nights = (datetime.strptime(r["check_out"], "%Y-%m-%d") - datetime.strptime(r["check_in"], "%Y-%m-%d")).days
        price = r["nightly_rate"] or (r["total_price"] / max(1, old_nights))
        base_total = nights * price
        discount_percent = float(r["loyalty_discount"] or 0)
        discount_amount = round(base_total * discount_percent / 100.0, 2)
        addons_total = conn.execute("SELECT COALESCE(SUM(unit_price * quantity),0) FROM reservation_addons WHERE reservation_id=? AND cancelled_at IS NULL", (reservation_id,)).fetchone()[0]
        new_total = round(base_total - discount_amount + float(addons_total or 0), 2)
        conn.execute("UPDATE reservations SET check_in=?, check_out=?, base_total=?, total_price=? WHERE reservation_id=?",
                     (ci, co, base_total, new_total, reservation_id))  # trigger refuses overlap
        diff = round(new_total - float(r["total_price"]), 2)
        method = _last_method(conn, reservation_id)
        if diff > 0:
            conn.execute("INSERT INTO payments(reservation_id, amount, payment_method, payment_date, status) "
                         "VALUES (?,?,?, date('now'), 'Paid')", (reservation_id, diff, method))
        elif diff < 0:
            conn.execute("INSERT INTO payments(reservation_id, amount, payment_method, payment_date, status) "
                         "VALUES (?,?,?, date('now'), 'Refunded')", (reservation_id, -diff, method))
        conn.execute("COMMIT")
        return {"reservation_id": reservation_id, "check_in": ci, "check_out": co, "nights": nights,
                "total_price": new_total, "difference": diff}
    except BookingError:
        conn.execute("ROLLBACK")
        raise
    except sqlite3.Error as e:
        conn.execute("ROLLBACK")
        raise friendly(e)


# ---------------------------------------------------------------- audit log and dashboard
def audit(conn, actor, action, detail=""):
    """Append a business event to the canonical immutable audit_events table."""
    stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    conn.execute("""INSERT INTO audit_events(
        occurred_at,request_id,actor_type,actor_id,actor_name,actor_email,actor_role,
        action,method,path,http_status,outcome,details)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (stamp, "internal-" + secrets.token_hex(12), "internal", "", str(actor or ""),
         str(actor or ""), "Internal", str(action), "INTERNAL", "internal", 200, "success", str(detail or "")))


def list_audit(conn, limit=40):
    return [dict(r) for r in conn.execute(
        "SELECT occurred_at AS ts, actor_email AS actor, action, details AS detail "
        "FROM audit_events ORDER BY event_id DESC LIMIT ?", (limit,)).fetchall()]


def _parse_day(value, label):
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()
    except ValueError:
        raise BookingError(f"The {label} date must be written as YYYY-MM-DD.", 400, "bad_dates")


def first_reservation_date(conn):
    """Check-in date of the earliest reservation ever made (None when there are no reservations)."""
    return conn.execute("SELECT MIN(check_in) FROM reservations").fetchone()[0]


def dashboard(conn, now=None, date_from=None, date_to=None):
    """Manager figures.

    Without dates: revenue, counts and charts cover all time, occupancy covers the next 30 days.
    With dates (both ends included): every figure covers that period. Reservations count by check-in date,
    payments by payment date. A missing start means the first reservation ever, a missing end the last day booked.
    """
    now = now or timeutil.hotel_now_naive()
    today = now.date()
    first = first_reservation_date(conn)
    filtered = bool(date_from or date_to)
    if filtered:
        start = _parse_day(date_from, "start") if date_from else (
            datetime.strptime(first, "%Y-%m-%d").date() if first else today)
        if date_to:
            end = _parse_day(date_to, "end")
        else:
            last = conn.execute("SELECT MAX(check_out) FROM reservations").fetchone()[0]
            end = max(start, datetime.strptime(last, "%Y-%m-%d").date()) if last else start
        if end < start:
            raise BookingError("The end date must not be before the start date.", 400, "bad_dates")
    else:
        start, end = today, today + timedelta(days=29)
    s_iso, e_iso = start.isoformat(), end.isoformat()
    end_excl = (end + timedelta(days=1)).isoformat()      # a stay occupies the nights before its check-out day

    def occupancy(a, b_excl, nights):
        maintenance_days = conn.execute(
            """SELECT COALESCE(SUM(MAX(0, julianday(MIN(date(expected_end_date,'+1 day'),?)) -
                                      julianday(MAX(start_date,?)))),0)
               FROM maintenance_tickets WHERE status IN ('Open','In Progress')
                 AND start_date < ? AND date(expected_end_date,'+1 day') > ?""",
            (b_excl, a, b_excl, a)).fetchone()[0]
        capacity = max(0, rooms_available * nights - maintenance_days)
        booked = conn.execute(
            """SELECT COALESCE(SUM(MAX(0, julianday(MIN(check_out, ?)) - julianday(MAX(check_in, ?)))), 0)
               FROM reservations WHERE status IN ('Confirmed','Completed') AND check_out > ? AND check_in < ?""",
            (b_excl, a, a, b_excl)).fetchone()[0]
        return round(100.0 * booked / capacity, 1) if capacity else 0.0

    rooms_available = conn.execute("SELECT COUNT(*) FROM rooms WHERE status!='Maintenance'").fetchone()[0]
    nights_in_period = (end - start).days + 1
    occupancy_period = occupancy(s_iso, end_excl, nights_in_period)
    horizon = (today + timedelta(days=30)).isoformat()
    occupancy_30 = occupancy(today.isoformat(), horizon, 30)

    pay_where, pay_args = ("WHERE p.payment_date BETWEEN ? AND ?", [s_iso, e_iso]) if filtered else ("", [])
    res_where, res_args = ("AND r.check_in BETWEEN ? AND ?", [s_iso, e_iso]) if filtered else ("", [])
    net_expr = "SUM(CASE p.status WHEN 'Paid' THEN p.amount WHEN 'Refunded' THEN -p.amount ELSE 0 END)"
    revenue_total = conn.execute(f"SELECT COALESCE({net_expr}, 0) FROM payments p {pay_where}", pay_args).fetchone()[0]
    by_type = [dict(r) for r in conn.execute(
        f"""SELECT rt.type_name, SUM(x.net_amount - x.addon_net) AS revenue
            FROM (SELECT p.reservation_id,
                         SUM(CASE p.status WHEN 'Paid' THEN p.amount WHEN 'Refunded' THEN -p.amount ELSE 0 END) AS net_amount,
                         COALESCE((SELECT SUM(amount) FROM revenue_lines rl WHERE rl.reservation_id=p.reservation_id),0) +
                         COALESCE((SELECT SUM(amount) FROM revenue_adjustments ra WHERE ra.reservation_id=p.reservation_id),0) AS addon_net
                  FROM payments p {pay_where} GROUP BY p.reservation_id) x
            JOIN reservations r ON r.reservation_id=x.reservation_id
            JOIN rooms ro ON ro.room_id=r.room_id JOIN room_types rt ON rt.room_type_id=ro.room_type_id
            GROUP BY rt.type_name ORDER BY revenue DESC""", pay_args).fetchall()]
    most_booked = [dict(r) for r in conn.execute(
        f"""SELECT rt.type_name, COUNT(*) AS reservations
            FROM reservations r JOIN rooms ro ON ro.room_id = r.room_id JOIN room_types rt ON rt.room_type_id = ro.room_type_id
            WHERE r.status IN ('Confirmed','Completed') {res_where} GROUP BY rt.type_name ORDER BY reservations DESC""",
        res_args).fetchall()]
    counts = {r["status"]: r["n"] for r in conn.execute(
        f"SELECT r.status, COUNT(*) AS n FROM reservations r WHERE 1=1 {res_where} GROUP BY r.status", res_args)}
    total_res = sum(counts.values()) or 1
    # daily chart: the last 14 days of the period (all time: the last 14 days up to today)
    chart_end = (min(end, today) if start <= today else end) if filtered else today
    chart_start = max(start, chart_end - timedelta(days=13)) if filtered else chart_end - timedelta(days=13)
    days = (chart_end - chart_start).days + 1
    daily_map = {r["payment_date"]: r["net"] for r in conn.execute(
        f"""SELECT payment_date, COALESCE({net_expr}, 0) AS net FROM payments p
            WHERE payment_date BETWEEN ? AND ? GROUP BY payment_date""",
        (chart_start.isoformat(), chart_end.isoformat())).fetchall()}
    daily = [{"date": (chart_start + timedelta(days=i)).isoformat(),
              "revenue": daily_map.get((chart_start + timedelta(days=i)).isoformat(), 0)} for i in range(days)]
    arrivals = [dict(r) for r in conn.execute(
        """SELECT r.reservation_id, g.full_name, ro.room_number, rt.type_name, r.check_in, r.check_out
           FROM reservations r JOIN guests g ON g.guest_id = r.guest_id JOIN rooms ro ON ro.room_id = r.room_id
           JOIN room_types rt ON rt.room_type_id = ro.room_type_id
           WHERE r.status = 'Confirmed' AND r.check_in BETWEEN ? AND ?
           ORDER BY r.check_in, ro.room_number""",
        (today.isoformat(), (today + timedelta(days=7)).isoformat())).fetchall()]
    # The old counter was fed by guest-generated audit entries and was gameable.
    # Until a trusted operational metric is introduced, report zero rather than a false KPI.
    blocked = 0
    return {
        "first_reservation_date": first,
        "period": {"from": s_iso, "to": e_iso, "filtered": filtered, "nights": nights_in_period},
        "occupancy": occupancy_period,
        "occupancy_30_days": occupancy_30,
        "revenue_net": revenue_total,
        "upcoming_bookings": counts.get("Confirmed", 0),
        "cancellation_rate": round(100.0 * counts.get("Cancelled", 0) / total_res, 1),
        "double_bookings_blocked": blocked,
        "status_counts": counts,
        "revenue_by_type": by_type,
        "addon_revenue_by_type": [dict(r) for r in conn.execute(
            "SELECT category,SUM(amount) AS revenue FROM ("
            "SELECT category,amount,created_at FROM revenue_lines UNION ALL "
            "SELECT category,amount,created_at FROM revenue_adjustments) " +
            ("WHERE substr(created_at,1,10) BETWEEN ? AND ? " if filtered else "") +
            "GROUP BY category ORDER BY revenue DESC", ([s_iso,e_iso] if filtered else [])).fetchall()],
        "most_booked_types": most_booked,
        "daily_revenue": daily,
        "arrivals_next_7_days": arrivals,
    }


# ---------------------------------------------------------------- room types and prices (manager)
MAX_PRICE = 10_000_000


def list_room_types(conn):
    return [dict(r) for r in conn.execute(
        """SELECT rt.room_type_id, rt.type_name, rt.capacity, rt.price_per_night,
                  COUNT(ro.room_id) AS rooms,
                  COALESCE(SUM(ro.status = 'Maintenance'), 0) AS in_maintenance
           FROM room_types rt LEFT JOIN rooms ro ON ro.room_type_id = rt.room_type_id
           GROUP BY rt.room_type_id ORDER BY rt.price_per_night""").fetchall()]


def set_room_type_price(conn, room_type_id, price):
    """Change the nightly price of a room type for FUTURE bookings only.

    Existing reservations (Confirmed, Completed and Cancelled) keep the total_price and nightly_rate
    saved when they were booked. Only the room_types row is updated here.
    """
    if isinstance(price, bool):
        raise BookingError("Enter the price as a number.", 400, "bad_price")
    try:
        value = float(price)
    except (TypeError, ValueError):
        raise BookingError("Enter the price as a number.", 400, "bad_price")
    if not math.isfinite(value) or value <= 0 or value > MAX_PRICE:
        raise BookingError(f"The price must be more than 0 and at most {MAX_PRICE:,} KZT.".replace(",", " "),
                           400, "bad_price")
    value = round(value, 2)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT type_name, price_per_night FROM room_types WHERE room_type_id = ?",
                           (room_type_id,)).fetchone()
        if row is None:
            raise BookingError("Room type not found.", 404, "not_found")
        if row["price_per_night"] != value:
            conn.execute("UPDATE room_types SET price_per_night = ? WHERE room_type_id = ?", (value, room_type_id))
        conn.execute("COMMIT")
    except BookingError:
        conn.execute("ROLLBACK")
        raise
    except sqlite3.Error as e:
        conn.execute("ROLLBACK")
        raise friendly(e)
    return {"room_type_id": room_type_id, "type_name": row["type_name"], "old_price": row["price_per_night"],
            "new_price": value, "changed": row["price_per_night"] != value}
