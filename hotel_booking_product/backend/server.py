"""Hotel Booking System: JSON API + static frontend (WSGI, standard library only)."""
import json
from urllib.parse import urlparse
import mimetypes
import csv
import io
import os
import re
import secrets
import sqlite3
import sys
import time
import traceback
from datetime import date, datetime, timedelta, timezone
from http import HTTPStatus
from http.cookies import SimpleCookie
from socketserver import ThreadingMixIn
from urllib.parse import parse_qs
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

import db
import features
import security
import enhancements
import timeutil
import music


FRONTEND = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")
COOKIE = "session"
GUEST_COOKIE = "guest_session"
MAX_BODY = 100_000
LOGIN_LIMIT, LOGIN_WINDOW = 5, 300          # 5 wrong passwords, then 5 minutes pause
_failed = {}                                 # (scope, normalized email, client IP) -> timestamps
_failed_ip = {}                              # (scope, client IP) -> timestamps
IP_LOGIN_LIMIT = LOGIN_LIMIT
TRUSTED_PROXIES = {x.strip() for x in os.environ.get("TRUSTED_PROXIES", "").split(",") if x.strip()}

MUTATING_METHODS = frozenset(("POST", "PUT", "PATCH", "DELETE"))

SECURITY_HEADERS = [
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("X-Frame-Options", "DENY"),
    ("Content-Security-Policy",
     "default-src 'self'; img-src 'self' data:; style-src 'self' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; script-src 'self' https://cdnjs.cloudflare.com; frame-src https://open.spotify.com; "
     "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"),
]


class Ctx:
    """Everything a handler needs for one request."""

    def __init__(self, conn, method, path, query, body, user, params):
        self.conn, self.method, self.path = conn, method, path
        self.query, self.body, self.user, self.params = query, body, user, params
        self.today = timeutil.hotel_today()
        self.now = timeutil.hotel_now_naive()
        self.remote_ip = ""
        self.cookies = []          # extra Set-Cookie headers
        self.token = None          # staff session token, if any
        self.guest_token = None

    def q(self, name, default=""):
        return self.query.get(name, [default])[0]


# ------------------------------------------------------------------ public handlers
def api_health(c):
    """Used by monitoring: answers 200 only if the database can be read."""
    try:
        c.conn.execute("SELECT 1 FROM rooms LIMIT 1").fetchone()
    except Exception:
        raise db.BookingError("The database cannot be read.", 503, "database_down")
    return 200, {"status": "ok", "database": "ok", "time": c.now.isoformat(timespec="seconds")}


def api_search(c):
    ci, co = c.q("check_in"), c.q("check_out")
    ci, co, _ = db.parse_dates(ci, co)
    db.require_booking_window(ci, co, c.today)
    try:
        guest_count = int(c.q("guests", "1"))
    except (TypeError, ValueError):
        raise db.BookingError("Enter a valid number of guests.", 400, "bad_guest_count")
    if guest_count < 1 or guest_count > 8:
        raise db.BookingError("Guest count must be between 1 and 8.", 400, "bad_guest_count")
    rooms, nights = db.search_free_rooms(c.conn, ci, co)
    rooms = [room for room in rooms if int(room.get("capacity", 1)) >= guest_count]
    return 200, {"check_in": ci, "check_out": co, "nights": nights, "guest_count": guest_count, "rooms": rooms}


def api_book(c):
    b = c.body
    ci, co, _ = db.parse_dates(b.get("check_in", ""), b.get("check_out", ""))
    db.require_booking_window(ci, co, c.today)
    if "add_ons" in b and not isinstance(b["add_ons"], list):
        raise db.BookingError("Booking extras must be a list of valid extra names.", 422, "bad_addon")
    guest_id = None
    full_name, phone, email = b.get("full_name", ""), b.get("phone", ""), b.get("email", "")
    if c.user and c.user.get("role") == "Guest":
        # A signed-in guest's reservation must belong to their account, not just their email text.
        guest_id = c.user["guest_id"]
        account_guest = c.conn.execute(
            "SELECT full_name, phone, email FROM guests WHERE guest_id=?", (guest_id,)
        ).fetchone()
        if account_guest is None:
            raise db.BookingError("Your guest account could not be found. Please sign in again.", 401, "login_required")
        full_name, phone, email = account_guest["full_name"], account_guest["phone"], account_guest["email"]
    room_value = b.get("room_id")
    if isinstance(room_value, bool) or not (isinstance(room_value, int) or
            (isinstance(room_value, str) and re.fullmatch(r"[1-9][0-9]*", room_value))):
        raise db.BookingError("Use the internal numeric room ID.", 400, "bad_room_id")
    try:
        res = db.book_room(c.conn, room_value, ci, co, str(b.get("method", "")),
                           full_name, phone, email, guest_id=guest_id,
                           simulate_payment_failure=(bool(b.get("simulate_payment_failure")) and os.environ.get("APP_ENV", "development").lower() == "test"), add_ons=b.get("add_ons", []), guest_count=b.get("guest_count", 1))
    except db.BookingError as e:
        if e.code in ("room_unavailable", "room_maintenance"):
            try:
                e.extra["alternatives"] = db.alternatives(c.conn, ci, co, exclude_room_id=int(b.get("room_id")))
            except (TypeError, ValueError):
                pass
        raise
    if res.get("payment_status") == "Pending":
        res["email"] = {"to": res["to_email"], "status": "held_pending_payment", "channel": "none", "sent_at": None}
        res["pass"] = None
    else:
        db.deliver_pending_emails(c.conn)       # FR-02: sent right after the booking is saved
        mail = db.get_email(c.conn, res["email_id"])
        res["email"] = {"to": mail["to_email"], "status": mail["status"], "channel": mail["channel"],
                        "sent_at": mail["sent_at"]}
        res["pass"] = features.pass_for(c.conn, res["reservation_id"])
    return 201, res


def api_price_calendar(c):
    return 200, features.price_calendar(c.conn, c.q("check_in"), c.q("check_out"), c.q("flex", "3"), c.today)


def api_guest_cancel(c):
    """A guest may cancel only a reservation owned by the signed-in account."""
    try:
        reservation_id = int(c.body.get("reservation_id"))
    except (TypeError, ValueError):
        raise db.BookingError("Enter a valid reservation number.", 400, "bad_reservation_number")
    owned = c.conn.execute(
        "SELECT 1 FROM reservations WHERE reservation_id=? AND guest_id=?",
        (reservation_id, c.user["guest_id"])
    ).fetchone()
    if not owned:
        raise db.BookingError("No reservation found for this account.", 404, "not_found")
    result = db.cancel_reservation(c.conn, reservation_id, "Guest", c.now)
    db.audit(c.conn, c.user["email"], "guest_cancel", f"reservation {reservation_id}")
    return 200, result


# ------------------------------------------------------------------ authentication
_default_cache = {}


def uses_default_password(conn, staff_id):
    """True while the account still has the demo password from the seed data (cached per stored hash)."""
    row = conn.execute("SELECT email, salt, password_hash FROM staff WHERE staff_id = ?", (staff_id,)).fetchone()
    if row is None:
        return False
    if row["password_hash"] not in _default_cache:
        _default_cache[row["password_hash"]] = any(
            security.verify_password(p, row["salt"], row["password_hash"])
            for _n, _r, e, p in db.STAFF_SEED if e.lower() == row["email"].lower())
    return _default_cache[row["password_hash"]]


def _throttle_key(scope, email, ip):
    return (str(scope), str(email).strip().lower(), str(ip or "unknown"))


def _ip_throttle_key(scope, ip):
    return (str(scope), str(ip or "unknown"))


def _fresh_attempts(value, now):
    try:
        return [float(x) for x in str(value or "").split(",") if now - float(x) < LOGIN_WINDOW]
    except (TypeError, ValueError):
        return []


def _prune_persistent_limits(conn, now):
    """Remove expired attempts from both persistent buckets (TTL = LOGIN_WINDOW)."""
    for row in conn.execute("SELECT scope,email,ip_address,attempts FROM auth_rate_limits").fetchall():
        fresh = _fresh_attempts(row["attempts"], now)
        if fresh:
            if len(fresh) != len(str(row["attempts"]).split(",")):
                conn.execute("UPDATE auth_rate_limits SET attempts=? WHERE scope=? AND email=? AND ip_address=?",
                             (",".join(map(str, fresh)), row["scope"], row["email"], row["ip_address"]))
        else:
            conn.execute("DELETE FROM auth_rate_limits WHERE scope=? AND email=? AND ip_address=?",
                         (row["scope"], row["email"], row["ip_address"]))
    for row in conn.execute("SELECT scope,ip_address,attempts FROM auth_rate_limits_ip").fetchall():
        fresh = _fresh_attempts(row["attempts"], now)
        if fresh:
            if len(fresh) != len(str(row["attempts"]).split(",")):
                conn.execute("UPDATE auth_rate_limits_ip SET attempts=? WHERE scope=? AND ip_address=?",
                             (",".join(map(str, fresh)), row["scope"], row["ip_address"]))
        else:
            conn.execute("DELETE FROM auth_rate_limits_ip WHERE scope=? AND ip_address=?",
                         (row["scope"], row["ip_address"]))


def _throttled(scope, email, ip, conn=None):
    now = time.time()
    email_key, ip_key = _throttle_key(scope, email, ip), _ip_throttle_key(scope, ip)
    if os.environ.get("APP_ENV", "development").lower() == "production" and conn is not None:
        _prune_persistent_limits(conn, now)
        email_row = conn.execute(
            "SELECT attempts FROM auth_rate_limits WHERE scope=? AND email=? AND ip_address=?", email_key).fetchone()
        ip_row = conn.execute(
            "SELECT attempts FROM auth_rate_limits_ip WHERE scope=? AND ip_address=?", ip_key).fetchone()
        return (len(_fresh_attempts(email_row["attempts"], now)) >= LOGIN_LIMIT if email_row else False) or \
               (len(_fresh_attempts(ip_row["attempts"], now)) >= IP_LOGIN_LIMIT if ip_row else False)

    for key, stamps in list(_failed.items()):
        fresh = [t for t in stamps if now - t < LOGIN_WINDOW]
        if fresh: _failed[key] = fresh
        else: _failed.pop(key, None)
    for key, stamps in list(_failed_ip.items()):
        fresh = [t for t in stamps if now - t < LOGIN_WINDOW]
        if fresh: _failed_ip[key] = fresh
        else: _failed_ip.pop(key, None)
    return len(_failed.get(email_key, [])) >= LOGIN_LIMIT or len(_failed_ip.get(ip_key, [])) >= IP_LOGIN_LIMIT


def _record_failure(scope, email, ip, conn=None):
    email_key, ip_key = _throttle_key(scope, email, ip), _ip_throttle_key(scope, ip)
    now = time.time()
    if os.environ.get("APP_ENV", "development").lower() == "production" and conn is not None:
        email_row = conn.execute("SELECT attempts FROM auth_rate_limits WHERE scope=? AND email=? AND ip_address=?", email_key).fetchone()
        ip_row = conn.execute("SELECT attempts FROM auth_rate_limits_ip WHERE scope=? AND ip_address=?", ip_key).fetchone()
        email_attempts = _fresh_attempts(email_row["attempts"], now) if email_row else []
        ip_attempts = _fresh_attempts(ip_row["attempts"], now) if ip_row else []
        email_attempts.append(now); ip_attempts.append(now)
        conn.execute("INSERT INTO auth_rate_limits(scope,email,ip_address,attempts) VALUES(?,?,?,?) "
                     "ON CONFLICT(scope,email,ip_address) DO UPDATE SET attempts=excluded.attempts",
                     (*email_key, ",".join(map(str, email_attempts))))
        conn.execute("INSERT INTO auth_rate_limits_ip(scope,ip_address,attempts) VALUES(?,?,?) "
                     "ON CONFLICT(scope,ip_address) DO UPDATE SET attempts=excluded.attempts",
                     (*ip_key, ",".join(map(str, ip_attempts))))
    else:
        _failed.setdefault(email_key, []).append(now)
        _failed_ip.setdefault(ip_key, []).append(now)


def _clear_failures(scope, email, ip, conn=None):
    """Clear the email-specific bucket only; successful logins do not erase IP history."""
    key = _throttle_key(scope, email, ip)
    _failed.pop(key, None)
    if conn is not None and os.environ.get("APP_ENV", "development").lower() == "production":
        conn.execute("DELETE FROM auth_rate_limits WHERE scope=? AND email=? AND ip_address=?", key)


def api_login(c):
    security.end_guest_session(c.conn, c.guest_token)
    email = str(c.body.get("email", "")).strip().lower()
    password = str(c.body.get("password", ""))
    if _throttled("staff", email, c.remote_ip, c.conn):
        raise db.BookingError("Too many wrong passwords. Try again in 5 minutes.", 429, "too_many_attempts")
    row = security.check_login(c.conn, email, password)
    if row is None:
        _record_failure("staff", email, c.remote_ip, c.conn)
        db.audit(c.conn, email or "unknown", "login_failed", "")
        raise db.BookingError("Wrong email or password.", 401, "bad_login")
    _clear_failures("staff", email, c.remote_ip, c.conn)
    token, csrf = security.new_session(c.conn, row["staff_id"])
    flags = "; HttpOnly; SameSite=Lax; Path=/; Max-Age=%d" % (security.SESSION_HOURS * 3600)
    if os.environ.get("COOKIE_SECURE") == "1" or os.environ.get("APP_ENV", "development").lower() == "production":
        flags += "; Secure"
    c.cookies.append(f"{COOKIE}={token}{flags}")
    c.cookies.append(f"{GUEST_COOKIE}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0")
    db.audit(c.conn, row["email"], "login", "")
    role = "Admin" if row["is_admin"] else row["role"]
    c.conn.execute("UPDATE staff SET last_login_at=? WHERE staff_id=?", (datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"), row["staff_id"]))
    return 200, {"user": {"name": row["full_name"], "role": role, "email": row["email"],
                          "default_password": uses_default_password(c.conn, row["staff_id"])}, "csrf": csrf}


def _guest_profile(conn, guest_id, name, email, phone=""):
    membership = enhancements.loyalty_progress(conn, guest_id)
    return {"name": name, "role": "Guest", "email": email, "phone": phone or "",
            "loyalty_tier": membership["tier"], "loyalty_discount": membership["discount_percent"],
            "completed_stays": membership["completed_stays"],
            "loyalty_progress": {k: membership[k] for k in
                ("next_tier", "next_threshold", "stays_to_next", "progress_percent", "is_max_tier")}}


def api_guest_reservations(c):
    """Return every reservation belonging to the signed-in guest account."""
    if not c.user or c.user.get("role") != "Guest":
        raise db.BookingError("Sign in with your guest account to view your reservations.", 401, "login_required")
    ids = c.conn.execute(
        "SELECT reservation_id FROM reservations WHERE guest_id=? ORDER BY check_in DESC, reservation_id DESC",
        (c.user["guest_id"],)
    ).fetchall()
    reservations = []
    for row in ids:
        item = db.reservation_detail(c.conn, row["reservation_id"], c.now)
        if item:
            item["pass"] = features.pass_for(c.conn, item["reservation_id"]) if item["status"] in ("Confirmed", "Completed") and item.get("payment_status") == "Paid" else None
            reservations.append(item)
    profile = _guest_profile(c.conn, c.user["guest_id"], c.user["name"], c.user["email"], c.user.get("phone", ""))
    return 200, {"reservations": reservations, "count": len(reservations), "user": profile}


def api_guest_register(c):
    """Create a guest account immediately; no email-verification step is required."""
    name = str(c.body.get("full_name", "")).strip()
    phone = str(c.body.get("phone", "")).strip()
    email = str(c.body.get("email", "")).strip().lower()
    password = str(c.body.get("password", ""))
    if len(name) < 2 or len(name) > 100:
        raise db.BookingError("Enter your full name (2–100 characters).", 400, "bad_name")
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or len(email) > 100:
        raise db.BookingError("Enter a valid email address.", 400, "bad_email")
    if not phone or len(phone) > 20:
        raise db.BookingError("Enter a valid phone number (up to 20 characters).", 400, "bad_phone")
    problem = security.password_problem(password, email)
    if problem:
        raise db.BookingError(problem, 400, "weak_password")
    if c.conn.execute("SELECT 1 FROM staff WHERE lower(email)=lower(?)", (email,)).fetchone():
        raise db.BookingError("If this address can be registered, continue using the account instructions or contact the hotel.", 400, "registration_unavailable")
    if c.conn.execute("SELECT 1 FROM guest_accounts a JOIN guests g USING(guest_id) WHERE lower(g.email)=lower(?)", (email,)).fetchone():
        raise db.BookingError("If this address can be registered, continue using the account instructions or contact the hotel.", 400, "registration_unavailable")

    # Without proving email ownership, never attach an account to an old booking
    # that was created before the guest registered. That would allow account takeover.
    existing_guest = c.conn.execute("SELECT guest_id FROM guests WHERE lower(email)=lower(?)", (email,)).fetchone()
    if existing_guest:
        raise db.BookingError(
            "If this address can be registered, continue using the account instructions or contact the hotel.",
            400, "registration_unavailable")

    if _throttled("register", email, c.remote_ip, c.conn):
        raise db.BookingError("Too many registration attempts. Try again in 5 minutes.", 429, "too_many_attempts")
    _record_failure("register", email, c.remote_ip, c.conn)
    salt, password_digest = security.hash_password(password)
    # Switching to a guest account must not leave a staff session active in the same browser.
    security.end_session(c.conn, c.token)
    security.end_guest_session(c.conn, c.guest_token)
    c.cookies.append(f"{COOKIE}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0")
    guest_id = c.conn.execute(
        "INSERT INTO guests(full_name,phone,email) VALUES (?,?,?)", (name, phone, email)
    ).lastrowid
    account_id = c.conn.execute(
        "INSERT INTO guest_accounts(guest_id,salt,password_hash) VALUES (?,?,?)",
        (guest_id, salt, password_digest)
    ).lastrowid
    c.conn.execute("UPDATE guest_accounts SET last_login_at=? WHERE account_id=?", (datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"), account_id))
    token, csrf = security.new_guest_session(c.conn, account_id)
    flags = "; HttpOnly; SameSite=Lax; Path=/; Max-Age=%d" % (security.SESSION_HOURS * 3600)
    if os.environ.get("COOKIE_SECURE") == "1" or os.environ.get("APP_ENV", "development").lower() == "production":
        flags += "; Secure"
    c.cookies.append(f"{GUEST_COOKIE}={token}{flags}")
    db.audit(c.conn, email, "guest_register", "account created without email verification")
    return 201, {"user": _guest_profile(c.conn, guest_id, name, email, phone), "csrf": csrf}


def api_guest_login(c):
    security.end_session(c.conn, c.token)
    c.cookies.append(f"{COOKIE}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0")
    email = str(c.body.get("email", "")).strip().lower()
    password = str(c.body.get("password", ""))
    if _throttled("guest", email, c.remote_ip, c.conn):
        raise db.BookingError("Too many wrong passwords. Try again in 5 minutes.", 429, "too_many_attempts")
    row = security.check_guest_login(c.conn, email, password)
    if row is None:
        _record_failure("guest", email, c.remote_ip, c.conn)
        raise db.BookingError("Wrong email or password.", 401, "bad_login")
    _clear_failures("guest", email, c.remote_ip, c.conn)
    token, csrf = security.new_guest_session(c.conn, row["account_id"])
    c.conn.execute("UPDATE guest_accounts SET last_login_at=? WHERE account_id=?", (datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"), row["account_id"]))
    flags = "; HttpOnly; SameSite=Lax; Path=/; Max-Age=%d" % (security.SESSION_HOURS * 3600)
    if os.environ.get("COOKIE_SECURE") == "1" or os.environ.get("APP_ENV", "development").lower() == "production": flags += "; Secure"
    c.cookies.append(f"{GUEST_COOKIE}={token}{flags}")
    db.audit(c.conn, email, "guest_login", "")
    return 200, {"user": _guest_profile(c.conn, row["guest_id"], row["full_name"], row["email"], row["phone"]), "csrf": csrf}

def api_guest_password_reset_request(c):
    email = str(c.body.get("email", "")).strip().lower()
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or len(email) > 100:
        raise db.BookingError("Enter a valid email address.", 400, "bad_email")
    if _throttled("reset", email, c.remote_ip, c.conn):
        raise db.BookingError("Too many recovery requests. Try again in 5 minutes.", 429, "too_many_attempts")
    _record_failure("reset", email, c.remote_ip, c.conn)
    if not os.environ.get("SMTP_HOST"):
        raise db.BookingError("Password recovery requires email delivery. Configure SMTP_HOST first.", 503, "smtp_not_configured")
    account = c.conn.execute("SELECT a.account_id FROM guest_accounts a JOIN guests g USING(guest_id) WHERE lower(g.email)=lower(?)", (email,)).fetchone()
    # Return the same response whether or not the account exists.
    if account:
        code = f"{secrets.randbelow(100_000_000):08d}"
        code_salt, code_digest = security.hash_password(code)
        expires = (c.now + timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")
        c.conn.execute("""INSERT INTO guest_password_resets(email,code_salt,code_hash,expires_at,attempts)
            VALUES (?,?,?,?,0) ON CONFLICT(email) DO UPDATE SET code_salt=excluded.code_salt,
            code_hash=excluded.code_hash,expires_at=excluded.expires_at,attempts=0,created_at=datetime('now')""",
            (email, code_salt, code_digest, expires))
        try:
            db.send_transactional_email(email, "Reset your hotel account password",
                f"Your password reset code is: {code}\n\nIt expires in 10 minutes. If you did not request this, ignore this message.")
        except Exception:
            c.conn.execute("DELETE FROM guest_password_resets WHERE lower(email)=lower(?)", (email,))
            raise db.BookingError("The recovery email could not be sent. Check SMTP settings and try again.", 503, "email_delivery_failed")
    return 200, {"message": "If an account exists for this email, a recovery code has been sent."}


def api_guest_password_reset_confirm(c):
    email = str(c.body.get("email", "")).strip().lower()
    code = str(c.body.get("code", "")).strip()
    new = str(c.body.get("new_password", ""))
    problem = security.password_problem(new, email)
    if problem:
        raise db.BookingError(problem, 400, "weak_password")
    row = c.conn.execute("SELECT * FROM guest_password_resets WHERE lower(email)=lower(?)", (email,)).fetchone()
    if row is None or row["expires_at"] < c.now.strftime("%Y-%m-%d %H:%M:%S") or row["attempts"] >= 5:
        raise db.BookingError("The recovery code is invalid or expired. Request a new code.", 400, "reset_expired")
    if not re.fullmatch(r"\d{8}", code) or not security.verify_password(code, row["code_salt"], row["code_hash"]):
        c.conn.execute("UPDATE guest_password_resets SET attempts=attempts+1 WHERE lower(email)=lower(?)", (email,))
        raise db.BookingError("The recovery code is incorrect.", 400, "bad_reset_code")
    account = c.conn.execute("SELECT a.account_id FROM guest_accounts a JOIN guests g USING(guest_id) WHERE lower(g.email)=lower(?)", (email,)).fetchone()
    if account is None:
        c.conn.execute("DELETE FROM guest_password_resets WHERE lower(email)=lower(?)", (email,))
        raise db.BookingError("The recovery code is invalid or expired. Request a new code.", 400, "reset_expired")
    salt, digest = security.hash_password(new)
    c.conn.execute("UPDATE guest_accounts SET salt=?,password_hash=? WHERE account_id=?", (salt, digest, account["account_id"]))
    c.conn.execute("DELETE FROM guest_sessions WHERE account_id=?", (account["account_id"],))
    c.conn.execute("DELETE FROM guest_password_resets WHERE lower(email)=lower(?)", (email,))
    db.audit(c.conn, email, "guest_password_reset", "")
    return 200, {"ok": True, "message": "Password reset. Sign in with your new password."}


def api_logout(c):
    security.end_session(c.conn, c.token)
    security.end_guest_session(c.conn, c.guest_token)
    c.cookies.append(f"{COOKIE}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0")
    c.cookies.append(f"{GUEST_COOKIE}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0")
    return 200, {"ok": True}


def api_me(c):
    if not c.user:
        return 200, {"user": None}
    if c.user.get("role") == "Guest":
        return 200, {"user": _guest_profile(c.conn, c.user["guest_id"], c.user["name"], c.user["email"], c.user.get("phone", "")),
                     "csrf": c.user.get("csrf")}
    return 200, {"user": {"name": c.user["name"], "role": c.user["role"], "email": c.user["email"],
                          "default_password": uses_default_password(c.conn, c.user["staff_id"])},
                 "csrf": c.user["csrf"]}


def api_account(c):
    """Return the signed-in user's own profile for any supported role."""
    if c.user.get("role") == "Guest":
        row = c.conn.execute(
            "SELECT g.guest_id, g.full_name, g.email, g.phone, a.created_at "
            "FROM guests g JOIN guest_accounts a USING(guest_id) WHERE g.guest_id=?",
            (c.user["guest_id"],)
        ).fetchone()
        if row is None:
            raise db.BookingError("Your account could not be found. Please sign in again.", 404, "account_not_found")
        user = {"account_id": row["guest_id"], "name": row["full_name"], "email": row["email"],
                "phone": row["phone"], "role": "Guest", "created_at": row["created_at"]}
        user.update({k: v for k, v in _guest_profile(
            c.conn, row["guest_id"], row["full_name"], row["email"], row["phone"]
        ).items() if k.startswith("loyalty_") or k in ("completed_stays",)})
        return 200, {"user": user}

    row = c.conn.execute(
        "SELECT staff_id, full_name, email, role, phone FROM staff WHERE staff_id=?",
        (c.user["staff_id"],)
    ).fetchone()
    if row is None:
        raise db.BookingError("Your staff account could not be found. Please sign in again.", 404, "account_not_found")
    role = "Admin" if c.user.get("role") == "Admin" else row["role"]
    return 200, {"user": {"account_id": row["staff_id"], "name": row["full_name"],
                           "email": row["email"], "phone": row["phone"], "role": role,
                           "default_password": uses_default_password(c.conn, row["staff_id"])}}


def api_update_account(c):
    """Update only profile fields that are safe for the current user to edit."""
    name = str(c.body.get("full_name", "")).strip()
    if len(name) < 2 or len(name) > 100:
        raise db.BookingError("Enter your full name (2–100 characters).", 400, "bad_name")

    if c.user.get("role") == "Guest":
        phone = str(c.body.get("phone", "")).strip()
        if not phone or len(phone) > 20:
            raise db.BookingError("Enter a valid phone number (up to 20 characters).", 400, "bad_phone")
        c.conn.execute("UPDATE guests SET full_name=?, phone=? WHERE guest_id=?",
                       (name, phone, c.user["guest_id"]))
        db.audit(c.conn, c.user["email"], "guest_profile_updated", "name and phone updated")
        return 200, {"user": _guest_profile(c.conn, c.user["guest_id"], name, c.user["email"], phone)}

    phone = str(c.body.get("phone", "")).strip()
    if phone and not re.fullmatch(r"[0-9+()\- ]{6,20}", phone):
        raise db.BookingError("Enter a valid phone number (6–20 characters).", 400, "bad_phone")
    c.conn.execute("UPDATE staff SET full_name=?, phone=? WHERE staff_id=?",
                   (name, phone, c.user["staff_id"]))
    db.audit(c.conn, c.user["email"], "staff_profile_updated", "name and phone updated")
    return 200, {"user": {"name": name, "email": c.user["email"], "phone": phone,
                           "role": c.user["role"],
                           "default_password": uses_default_password(c.conn, c.user["staff_id"])}}


def api_change_password(c):
    email = c.user["email"].lower()
    if _throttled("staff", email, c.remote_ip, c.conn):
        raise db.BookingError("Too many wrong passwords. Try again in 5 minutes.", 429, "too_many_attempts")
    try:
        db.change_password(c.conn, c.user["staff_id"], str(c.body.get("current", "")), str(c.body.get("new", "")), c.token)
    except db.BookingError as e:
        if e.code == "wrong_password":
            _record_failure("staff", email, c.remote_ip, c.conn)
            db.audit(c.conn, email, "password_change_failed", "")
        raise
    db.audit(c.conn, email, "password_changed", "")
    return 200, {"ok": True}


def api_change_guest_password(c):
    email = c.user["email"].lower()
    if _throttled("guest", email, c.remote_ip, c.conn):
        raise db.BookingError("Too many attempts. Try again in 5 minutes.", 429, "too_many_attempts")
    row = c.conn.execute("SELECT salt,password_hash FROM guest_accounts WHERE account_id=?", (c.user["account_id"],)).fetchone()
    current = str(c.body.get("current", ""))
    new = str(c.body.get("new", ""))
    if row is None or not security.verify_password(current, row["salt"], row["password_hash"]):
        _record_failure("guest", email, c.remote_ip, c.conn)
        raise db.BookingError("The current password is wrong.", 403, "wrong_password")
    problem = security.password_problem(new, email)
    if problem:
        raise db.BookingError(problem, 400, "weak_password")
    if new == current:
        raise db.BookingError("Choose a password that is different from the current one.", 400, "same_password")
    salt, digest = security.hash_password(new)
    c.conn.execute("UPDATE guest_accounts SET salt=?, password_hash=? WHERE account_id=?",
                   (salt, digest, c.user["account_id"]))
    security.end_other_guest_sessions(c.conn, c.user["account_id"], c.guest_token)
    db.audit(c.conn, email, "guest_password_changed", "")
    return 200, {"ok": True}


# ------------------------------------------------------------------ staff handlers
def _int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def api_staff_reservations(c):
    page, size = max(1, _int(c.q("page"), 1)), max(1, min(_int(c.q("page_size"), 50), 200))
    rows, total = db.list_reservations(c.conn, c.q("status"), c.q("q"), c.now, page, size,
                                       c.q("from") or None, c.q("to") or None, c.q("order", "desc"))
    return 200, {"reservations": rows, "total": total, "page": page, "page_size": size,
                 "pages": max(1, -(-total // size))}


def api_staff_cancel(c):
    rid = int(c.params[0])
    result = db.cancel_reservation(c.conn, rid, c.user["role"], c.now, refund=c.body.get("refund"))
    db.audit(c.conn, c.user["email"], "cancel", f"reservation {rid}, refunded {result['refunded']:.0f}")
    return 200, result


def api_staff_modify(c):
    rid = int(c.params[0])
    ci, co, _ = db.parse_dates(c.body.get("check_in", ""), c.body.get("check_out", ""))
    db.require_booking_window(ci, co, c.today)
    result = db.modify_reservation(c.conn, rid, ci, co, c.user["role"], c.now)
    db.audit(c.conn, c.user["email"], "modify", f"reservation {rid} to {ci}..{co}")
    return 200, result


def api_staff_calendar(c):
    start, end = c.q("from").strip(), c.q("to").strip()
    if not start or not end:
        raise db.BookingError("Give both 'from' and 'to' dates (YYYY-MM-DD).", 400, "bad_dates")
    return 200, db.get_calendar_data(c.conn, start, end)


def api_staff_cancel_addon(c):
    rid, addon_key = int(c.params[0]), c.params[1]
    result = enhancements.cancel_addon(c.conn, rid, addon_key)
    db.audit(c.conn, c.user["email"], "addon_cancelled",
             f"reservation {rid}: {addon_key}, refund {result['refunded']:.2f}")
    return 200, result


def api_staff_emails(c):
    return 200, {"emails": db.list_emails(c.conn)}


def api_staff_resend_email(c):
    new_id = db.resend_email(c.conn, int(c.params[0]))
    db.deliver_pending_emails(c.conn)
    mail = db.get_email(c.conn, new_id)
    db.audit(c.conn, c.user["email"], "email_resent", f"email {c.params[0]} to {mail['to_email']}")
    return 200, {"email_id": new_id, "status": mail["status"], "channel": mail["channel"], "to": mail["to_email"]}


def api_staff_floor_map(c):
    return 200, features.floor_map(c.conn, c.q("date").strip() or None, c.now)


def api_staff_housekeeping(c):
    return 200, features.housekeeping_board(c.conn, c.now)


def api_staff_set_housekeeping(c):
    result = features.set_housekeeping(c.conn, int(c.params[0]), str(c.body.get("status", "")), c.now)
    db.audit(c.conn, c.user["email"], "housekeeping", f"room {result['room_number']}: {result['old']} -> {result['new']}")
    return 200, result


def api_staff_pass_lookup(c):
    rid = features.resolve_pass(c.conn, c.q("code"))
    d = features.stay_state(c.conn, rid, c.now)
    return 200, d


def api_staff_check_in(c):
    rid = int(c.params[0])
    if c.body.get("code"):
        if features.resolve_pass(c.conn, c.body.get("code")) != rid:
            raise db.BookingError("This pass belongs to another reservation.", 409, "bad_pass")
    d = features.check_in(c.conn, rid, c.now)
    db.audit(c.conn, c.user["email"], "check_in", f"reservation {rid}, room {d['room_number']}")
    return 200, d


def api_staff_check_out(c):
    rid = int(c.params[0])
    d = features.check_out(c.conn, rid, c.now)
    db.audit(c.conn, c.user["email"], "check_out", f"reservation {rid}, room {d['room_number']} is now Dirty")
    return 200, d


def api_staff_early_check_out(c):
    """Staff-only early departure: completes the stay and writes an audit record."""
    rid = int(c.params[0])
    d = features.check_out(c.conn, rid, c.now, early=True)
    db.audit(c.conn, c.user["email"], "early_check_out", f"reservation {rid}, room {d['room_number']}")
    d["status"] = "Completed"
    return 200, d


def api_manager_price_suggestions(c):
    return 200, features.price_suggestions(c.conn, c.today)


def api_manager_export(c):
    text, count = db.reservations_csv(c.conn, c.q("status"), c.q("q"), c.q("from") or None, c.q("to") or None, c.q("order", "desc"))
    db.audit(c.conn, c.user["email"], "export_csv", f"{count} reservations")
    name = f"reservations_{c.today.isoformat()}.csv"
    return 200, text.encode("utf-8"), {"content_type": "text/csv; charset=utf-8",
                                       "headers": [("Content-Disposition", f'attachment; filename="{name}"')]}


def api_manager_dashboard(c):
    return 200, db.dashboard(c.conn, c.now, c.q("from").strip() or None, c.q("to").strip() or None)


def api_manager_room_types(c):
    return 200, {"room_types": db.list_room_types(c.conn)}


def api_manager_set_price(c):
    rid = int(c.params[0])
    result = db.set_room_type_price(c.conn, rid, c.body.get("price"))
    if result["changed"]:
        db.audit(c.conn, c.user["email"], "price_change",
                 f"{result['type_name']}: {result['old_price']:.0f} -> {result['new_price']:.0f} KZT per night "
                 "(existing reservations keep their price)")
    return 200, result


def api_manager_audit(c):
    return 200, {"audit": db.list_audit(c.conn)}


def api_staff_loyalty(c):
    return 200, enhancements.loyalty_counts(c.conn)


def api_staff_maintenance(c):
    if c.method == "GET": return 200, {"tickets": enhancements.list_tickets(c.conn)}
    b=c.body
    try: tid=enhancements.create_ticket(c.conn, b.get("room_id"), str(b.get("reason","")), b.get("start_date",""), b.get("expected_end_date",""), room_number=b.get("room_number"))
    except (ValueError, TypeError) as e: raise db.BookingError(str(e),400,"bad_ticket")
    db.audit(c.conn,c.user["email"],"maintenance_ticket",f"ticket {tid}")
    return 201,{"ticket_id":tid}


def api_staff_ticket_update(c):
    status=str(c.body.get("status",""))
    if status not in ("Open","In Progress","Resolved","Cancelled"):
        raise db.BookingError("Invalid maintenance status.",400,"bad_status")
    cur=c.conn.execute("UPDATE maintenance_tickets SET status=? WHERE ticket_id=?",(status,int(c.params[0])))
    if not cur.rowcount: raise db.BookingError("Ticket not found.",404,"not_found")
    return 200,{"ok":True,"status":status}


def api_guest_review(c):
    b = c.body
    try:
        rid = int(b.get("reservation_id"))
    except (ValueError, TypeError):
        raise db.BookingError("Enter a valid reservation number.", 400, "review_failed")
    owned = c.conn.execute("SELECT 1 FROM reservations WHERE reservation_id=? AND guest_id=?",
                           (rid, c.user["guest_id"])).fetchone()
    if not owned:
        raise db.BookingError("This reservation does not belong to your account.", 403, "forbidden")
    pass_data = features.pass_for(c.conn, rid)
    if not pass_data:
        raise db.BookingError("Reservation not found.", 404, "not_found")
    try:
        return 201, enhancements.submit_review(c.conn, rid, pass_data["code"], int(b.get("rating")), b.get("comment", ""))
    except (ValueError, TypeError, sqlite3.IntegrityError) as e:
        raise db.BookingError(str(e), 400, "review_failed")


def api_staff_reviews(c):
    rows=[dict(r) for r in c.conn.execute("SELECT v.*,r.reservation_id,ro.room_number,g.full_name FROM reviews v JOIN reservations r USING(reservation_id) JOIN rooms ro USING(room_id) JOIN guests g USING(guest_id) ORDER BY v.rating ASC,v.created_at DESC")]
    return 200,{"reviews":rows,"low_rating_count":sum(x["rating"]<=2 for x in rows)}


def api_staff_ratings(c):
    return 200,{"ratings":enhancements.room_ratings(c.conn)}


# ------------------------------------------------------------------ administrator tools

def api_admin_users(c):
    """Search staff and registered guest accounts without exposing credentials."""
    q = c.q("q").strip().lower()
    role = c.q("role").strip()
    status = c.q("status").strip().lower()
    rows = c.conn.execute("""
        SELECT 'staff' AS user_type, staff_id AS user_id, full_name AS name, email, phone,
               CASE WHEN is_admin=1 THEN 'Admin' ELSE role END AS role,
               is_active, created_at, last_login_at
        FROM staff
        UNION ALL
        SELECT 'guest' AS user_type, g.guest_id AS user_id, g.full_name AS name, g.email, g.phone,
               'Guest' AS role, a.is_active, a.created_at, a.last_login_at
        FROM guest_accounts a JOIN guests g USING(guest_id)
    """).fetchall()
    result = [dict(r) for r in rows]
    if q:
        result = [r for r in result if q in (r["name"] or "").lower() or q in (r["email"] or "").lower() or q in (r["phone"] or "").lower()]
    if role:
        result = [r for r in result if r["role"] == role]
    if status in ("active", "inactive"):
        active = 1 if status == "active" else 0
        result = [r for r in result if int(r["is_active"]) == active]
    result.sort(key=lambda r: (r["created_at"] or "", r["user_type"], r["user_id"]), reverse=True)
    total = len(result)
    try:
        page = max(1, min(10000, int(c.q("page", "1") or 1)))
        limit = max(10, min(100, int(c.q("limit", "50") or 50)))
    except ValueError:
        raise db.BookingError("Page and limit must be numbers.", 400, "bad_pagination")
    start = (page - 1) * limit
    return 200, {"users": result[start:start + limit], "total": total, "page": page, "limit": limit,
                 "active_count": sum(int(r["is_active"]) for r in result),
                 "staff_count": sum(r["user_type"] == "staff" for r in result),
                 "guest_count": sum(r["user_type"] == "guest" for r in result)}


def _active_admin_count(conn):
    return int(conn.execute("SELECT COUNT(*) FROM staff WHERE is_admin=1 AND is_active=1").fetchone()[0])


def _admin_validate_profile(name, email, phone):
    name = str(name or "").strip()
    email = str(email or "").strip().lower()
    phone = str(phone or "").strip()
    if not 2 <= len(name) <= 100:
        raise db.BookingError("Name must contain 2–100 characters.", 400, "bad_name")
    if len(email) > 100 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise db.BookingError("Enter a valid email address.", 400, "bad_email")
    if len(phone) > 20:
        raise db.BookingError("Phone number must be at most 20 characters.", 400, "bad_phone")
    return name, email, phone


def _admin_email_available(conn, email, kind, uid=None):
    staff = conn.execute("SELECT staff_id FROM staff WHERE lower(email)=lower(?)", (email,)).fetchone()
    guest = conn.execute("SELECT guest_id FROM guests WHERE lower(email)=lower(?)", (email,)).fetchone()
    if staff and not (kind == "staff" and uid is not None and int(staff["staff_id"]) == int(uid)):
        return False
    if guest and not (kind == "guest" and uid is not None and int(guest["guest_id"]) == int(uid)):
        return False
    return True


def api_admin_user_create(c):
    """Create a staff or guest account; credentials are hashed before storage."""
    kind = str(c.body.get("user_type", "staff")).strip().lower()
    if kind not in ("staff", "guest"):
        raise db.BookingError("Choose staff or guest account type.", 400, "bad_user_type")
    name, email, phone = _admin_validate_profile(c.body.get("name"), c.body.get("email"), c.body.get("phone", ""))
    password = str(c.body.get("password", ""))
    problem = security.password_problem(password, email)
    if problem:
        raise db.BookingError(problem, 400, "weak_password")
    if not _admin_email_available(c.conn, email, kind):
        raise db.BookingError("An account with this email already exists.", 409, "email_exists")
    salt, digest = security.hash_password(password)
    if kind == "staff":
        role = str(c.body.get("role", "FrontDesk")).strip()
        if role not in ("FrontDesk", "Manager", "Admin"):
            raise db.BookingError("Choose FrontDesk, Manager or Admin.", 400, "bad_role")
        is_admin = 1 if role == "Admin" else 0
        stored_role = "Manager" if is_admin else role
        if is_admin:
            c.conn.execute("BEGIN IMMEDIATE")
            try:
                c.conn.execute("UPDATE app_context SET allow_admin_change=1 WHERE id=1")
                uid = c.conn.execute(
                    "INSERT INTO staff(full_name,role,email,phone,salt,password_hash,is_admin,is_active,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (name, stored_role, email, phone, salt, digest, is_admin, 1,
                     datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"))
                ).lastrowid
                c.conn.execute("UPDATE app_context SET allow_admin_change=0 WHERE id=1")
                c.conn.execute("COMMIT")
            except Exception:
                if c.conn.in_transaction:
                    c.conn.execute("ROLLBACK")
                raise
        else:
            uid = c.conn.execute(
                "INSERT INTO staff(full_name,role,email,phone,salt,password_hash,is_admin,is_active,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (name, stored_role, email, phone, salt, digest, is_admin, 1,
                 datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"))
            ).lastrowid
    else:
        guest_id = c.conn.execute("INSERT INTO guests(full_name,phone,email) VALUES (?,?,?)", (name, phone, email)).lastrowid
        c.conn.execute("INSERT INTO guest_accounts(guest_id,salt,password_hash,is_active) VALUES (?,?,?,1)",
                       (guest_id, salt, digest))
        uid = guest_id
    db.audit(c.conn, c.user["email"], "admin.user_created", f"{kind} account {uid}; role={c.body.get('role', 'Guest' if kind == 'guest' else 'FrontDesk')}")
    return 201, {"ok": True, "user_type": kind, "user_id": uid}


def api_admin_user_profile(c):
    """Update editable identity/contact fields without touching booking history."""
    kind, raw_id = c.params
    try:
        uid = int(raw_id)
    except ValueError:
        raise db.BookingError("Invalid account identifier.", 400, "bad_user_id")
    name, email, phone = _admin_validate_profile(c.body.get("name"), c.body.get("email"), c.body.get("phone", ""))
    if not _admin_email_available(c.conn, email, kind, uid):
        raise db.BookingError("An account with this email already exists.", 409, "email_exists")
    if kind == "staff":
        target = c.conn.execute("SELECT staff_id,email FROM staff WHERE staff_id=?", (uid,)).fetchone()
        if not target:
            raise db.BookingError("Staff account not found.", 404, "not_found")
        c.conn.execute("UPDATE staff SET full_name=?,email=?,phone=? WHERE staff_id=?", (name,email,phone,uid))
        # An email change alters the login identity, so require fresh authentication.
        if target["email"].lower() != email.lower():
            c.conn.execute("DELETE FROM sessions WHERE staff_id=?", (uid,))
    elif kind == "guest":
        target = c.conn.execute("SELECT guest_id,email FROM guests WHERE guest_id=?", (uid,)).fetchone()
        if not target:
            raise db.BookingError("Guest account not found.", 404, "not_found")
        c.conn.execute("UPDATE guests SET full_name=?,email=?,phone=? WHERE guest_id=?", (name,email,phone,uid))
        if target["email"].lower() != email.lower():
            account = c.conn.execute("SELECT account_id FROM guest_accounts WHERE guest_id=?", (uid,)).fetchone()
            if account:
                c.conn.execute("DELETE FROM guest_sessions WHERE account_id=?", (account["account_id"],))
    else:
        raise db.BookingError("Unknown account type.", 400, "bad_user_type")
    db.audit(c.conn, c.user["email"], "admin.user_updated", f"{kind} account {uid}; profile fields updated")
    return 200, {"ok": True}


def api_admin_user_delete(c):
    """Soft-delete an account by deactivating it; historical records are retained."""
    kind, raw_id = c.params
    try:
        uid = int(raw_id)
    except ValueError:
        raise db.BookingError("Invalid account identifier.", 400, "bad_user_id")
    if kind == "staff":
        target = c.conn.execute("SELECT staff_id,is_admin,is_active FROM staff WHERE staff_id=?", (uid,)).fetchone()
        if not target:
            raise db.BookingError("Staff account not found.", 404, "not_found")
        if uid == c.user["staff_id"]:
            raise db.BookingError("You cannot delete your own administrator account.", 400, "self_deactivation")
        if target["is_admin"] and target["is_active"] and _active_admin_count(c.conn) <= 1:
            raise db.BookingError("The last active administrator cannot be deleted.", 400, "last_admin")
        c.conn.execute("UPDATE staff SET is_active=0 WHERE staff_id=?", (uid,))
        c.conn.execute("DELETE FROM sessions WHERE staff_id=?", (uid,))
    elif kind == "guest":
        target = c.conn.execute("SELECT account_id FROM guest_accounts WHERE guest_id=?", (uid,)).fetchone()
        if not target:
            raise db.BookingError("Guest account not found.", 404, "not_found")
        c.conn.execute("UPDATE guest_accounts SET is_active=0 WHERE guest_id=?", (uid,))
        c.conn.execute("DELETE FROM guest_sessions WHERE account_id=?", (target["account_id"],))
    else:
        raise db.BookingError("Unknown account type.", 400, "bad_user_type")
    db.audit(c.conn, c.user["email"], "admin.user_deleted", f"{kind} account {uid} soft-deactivated; history retained")
    return 200, {"ok": True, "deleted": True, "soft_delete": True}


def api_admin_user_status(c):
    kind, raw_id = c.params
    try:
        uid = int(raw_id)
    except ValueError:
        raise db.BookingError("Invalid account identifier.", 400, "bad_user_id")
    active = c.body.get("is_active")
    if not isinstance(active, bool):
        raise db.BookingError("Account status must be true or false.", 400, "bad_status")
    if kind == "staff":
        target = c.conn.execute("SELECT staff_id,is_admin,is_active FROM staff WHERE staff_id=?", (uid,)).fetchone()
        if not target:
            raise db.BookingError("Staff account not found.", 404, "not_found")
        if uid == c.user["staff_id"] and not active:
            raise db.BookingError("You cannot deactivate your own administrator account.", 400, "self_deactivation")
        if target["is_admin"] and target["is_active"] and not active and _active_admin_count(c.conn) <= 1:
            raise db.BookingError("The last active administrator cannot be deactivated.", 400, "last_admin")
        c.conn.execute("UPDATE staff SET is_active=? WHERE staff_id=?", (1 if active else 0, uid))
        if not active:
            c.conn.execute("DELETE FROM sessions WHERE staff_id=?", (uid,))
    elif kind == "guest":
        target = c.conn.execute("SELECT account_id,is_active FROM guest_accounts WHERE guest_id=?", (uid,)).fetchone()
        if not target:
            raise db.BookingError("Guest account not found.", 404, "not_found")
        c.conn.execute("UPDATE guest_accounts SET is_active=? WHERE guest_id=?", (1 if active else 0, uid))
        if not active:
            c.conn.execute("DELETE FROM guest_sessions WHERE account_id=?", (target["account_id"],))
    else:
        raise db.BookingError("Unknown account type.", 400, "bad_user_type")
    return 200, {"ok": True, "is_active": active}


def api_admin_user_role(c):
    try:
        uid = int(c.params[0])
    except ValueError:
        raise db.BookingError("Invalid account identifier.", 400, "bad_user_id")
    role = str(c.body.get("role", "")).strip()
    if role not in ("FrontDesk", "Manager", "Admin"):
        raise db.BookingError("Choose FrontDesk, Manager or Admin.", 400, "bad_role")
    target = c.conn.execute("SELECT staff_id,is_admin,is_active FROM staff WHERE staff_id=?", (uid,)).fetchone()
    if not target:
        raise db.BookingError("Staff account not found.", 404, "not_found")
    if uid == c.user["staff_id"]:
        raise db.BookingError("You cannot change your own administrator role.", 400, "self_role_change")
    if target["is_admin"] and target["is_active"] and role != "Admin" and _active_admin_count(c.conn) <= 1:
        raise db.BookingError("The last active administrator cannot be demoted.", 400, "last_admin")
    c.conn.execute("BEGIN IMMEDIATE")
    try:
        c.conn.execute("UPDATE app_context SET allow_admin_change=1 WHERE id=1")
        if role == "Admin":
            c.conn.execute("UPDATE staff SET role='Manager', is_admin=1 WHERE staff_id=?", (uid,))
        else:
            c.conn.execute("UPDATE staff SET role=?, is_admin=0 WHERE staff_id=?", (role, uid))
        c.conn.execute("UPDATE app_context SET allow_admin_change=0 WHERE id=1")
        c.conn.execute("DELETE FROM sessions WHERE staff_id=?", (uid,))
        c.conn.execute("COMMIT")
    except Exception:
        if c.conn.in_transaction:
            c.conn.execute("ROLLBACK")
        raise
    return 200, {"ok": True, "role": role}


def api_admin_user_password(c):
    kind, raw_id = c.params
    try:
        uid = int(raw_id)
    except ValueError:
        raise db.BookingError("Invalid account identifier.", 400, "bad_user_id")
    new_password = str(c.body.get("new_password", ""))
    if kind == "staff":
        target = c.conn.execute("SELECT staff_id,email FROM staff WHERE staff_id=?", (uid,)).fetchone()
    elif kind == "guest":
        target = c.conn.execute("SELECT a.account_id,g.email FROM guest_accounts a JOIN guests g USING(guest_id) WHERE g.guest_id=?", (uid,)).fetchone()
    else:
        raise db.BookingError("Unknown account type.", 400, "bad_user_type")
    if not target:
        raise db.BookingError("Account not found.", 404, "not_found")
    if kind == "staff" and uid == c.user["staff_id"]:
        raise db.BookingError("Use Account → Change password for your own password.", 400, "self_password_reset")
    problem = security.password_problem(new_password, target["email"])
    if problem:
        raise db.BookingError(problem, 400, "weak_password")
    salt, digest = security.hash_password(new_password)
    if kind == "staff":
        c.conn.execute("UPDATE staff SET salt=?,password_hash=? WHERE staff_id=?", (salt, digest, uid))
        c.conn.execute("DELETE FROM sessions WHERE staff_id=?", (uid,))
    else:
        c.conn.execute("UPDATE guest_accounts SET salt=?,password_hash=? WHERE account_id=?", (salt, digest, target["account_id"]))
        c.conn.execute("DELETE FROM guest_sessions WHERE account_id=?", (target["account_id"],))
    return 200, {"ok": True}


def _syslog_rows(c, export=False):
    clauses, args = [], []
    q = c.q("q").strip()
    for field in ("actor_name", "actor_email", "action", "path", "ip_address", "details"):
        if q:
            clauses.append(f"{field} LIKE ?")
            args.append(f"%{q}%")
    if q:
        clauses = ["(" + " OR ".join(clauses) + ")"]
    if c.q("role"):
        clauses.append("actor_role=?"); args.append(c.q("role"))
    if c.q("outcome") in ("success", "failure"):
        clauses.append("outcome=?"); args.append(c.q("outcome"))
    if c.q("action"):
        clauses.append("action=?"); args.append(c.q("action"))
    if c.q("from"):
        clauses.append("occurred_at>=?"); args.append(c.q("from") + "T00:00:00")
    if c.q("to"):
        clauses.append("occurred_at<?"); args.append(c.q("to") + "T23:59:59.999")
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    total = int(c.conn.execute("SELECT COUNT(*) FROM audit_events" + where, args).fetchone()[0])
    try:
        page = max(1, min(100000, int(c.q("page", "1") or 1)))
        per_page = 5000 if export else max(10, min(100, int(c.q("limit", "50") or 50)))
    except ValueError:
        raise db.BookingError("Page and limit must be numbers.", 400, "bad_pagination")
    offset = 0 if export else (page - 1) * per_page
    rows = c.conn.execute("SELECT * FROM audit_events" + where + " ORDER BY event_id DESC LIMIT ? OFFSET ?",
                          args + [per_page, offset]).fetchall()
    return [dict(r) for r in rows], total, page, per_page


def api_admin_syslog(c):
    rows, total, page, per_page = _syslog_rows(c)
    actions = [r[0] for r in c.conn.execute("SELECT DISTINCT action FROM audit_events ORDER BY action LIMIT 100")]
    return 200, {"events": rows, "total": total, "page": page, "limit": per_page, "actions": actions}


def api_admin_syslog_csv(c):
    rows, total, _page, _per_page = _syslog_rows(c, export=True)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["event_id", "occurred_at", "request_id", "actor_type", "actor_id", "actor_name", "actor_email", "actor_role", "action", "method", "path", "resource_type", "resource_id", "http_status", "outcome", "ip_address", "user_agent", "details"])
    # Export the newest 5,000 matching records, not an unbounded database dump.
    keys = ("event_id", "occurred_at", "request_id", "actor_type", "actor_id", "actor_name", "actor_email", "actor_role", "action", "method", "path", "resource_type", "resource_id", "http_status", "outcome", "ip_address", "user_agent", "details")
    for row in rows:
        values = []
        for key in keys:
            value = row.get(key, "")
            if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")):
                value = "'" + value
            values.append(value)
        writer.writerow(values)
    return 200, output.getvalue().encode("utf-8-sig"), {"content_type": "text/csv; charset=utf-8", "headers": [("Content-Disposition", 'attachment; filename="system_syslog.csv"')]}


def api_confirm_pending_payment(c):
    """Front desk confirms an offline/card-terminal payment after independently verifying it."""
    rid = int(c.params[0])
    c.conn.execute("BEGIN IMMEDIATE")
    try:
        row = c.conn.execute("SELECT r.payment_status,r.hold_expires_at,p.amount,p.payment_method,p.status AS intent_status FROM reservations r JOIN payment_intents p USING(reservation_id) WHERE r.reservation_id=?", (rid,)).fetchone()
        if row is None:
            raise db.BookingError("Pending payment not found.", 404, "not_found")
        if row["payment_status"] != "Pending" or row["intent_status"] != "Pending":
            raise db.BookingError("This payment is no longer pending.", 409, "payment_not_pending")
        reservation = c.conn.execute("SELECT room_id,check_in,check_out FROM reservations WHERE reservation_id=?", (rid,)).fetchone()
        import services
        services.assert_room_available(c.conn, reservation["room_id"], reservation["check_in"], reservation["check_out"],
                                       exclude_reservation_id=rid)
        if not row["hold_expires_at"] or row["hold_expires_at"] <= datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"):
            c.conn.execute("UPDATE payment_intents SET status='Expired' WHERE reservation_id=?", (rid,))
            c.conn.execute("UPDATE reservations SET status='Cancelled',payment_status='Expired' WHERE reservation_id=?", (rid,))
            c.conn.execute("COMMIT")
            raise db.BookingError("The payment hold expired. Create a new reservation.", 409, "payment_hold_expired")
        c.conn.execute("INSERT INTO payments(reservation_id,amount,payment_method,payment_date,status) VALUES(?,?,?,date('now'),'Paid')", (rid,row["amount"],row["payment_method"]))
        c.conn.execute("UPDATE payment_intents SET status='Paid',confirmed_at=datetime('now') WHERE reservation_id=?", (rid,))
        c.conn.execute("UPDATE reservations SET payment_status='Paid',hold_expires_at=NULL WHERE reservation_id=?", (rid,))
        details = c.conn.execute("SELECT g.full_name,g.email,ro.room_number,rt.type_name,r.check_in,r.check_out,r.total_price,CAST(julianday(r.check_out)-julianday(r.check_in) AS INTEGER) AS nights FROM reservations r JOIN guests g USING(guest_id) JOIN rooms ro USING(room_id) JOIN room_types rt USING(room_type_id) WHERE r.reservation_id=?", (rid,)).fetchone()
        room = {"room_number": details["room_number"], "type_name": details["type_name"]}
        body = db._confirmation_text(rid, details["full_name"], room, details["check_in"], details["check_out"], details["nights"], details["total_price"])
        c.conn.execute("INSERT INTO emails(reservation_id,to_email,subject,body) VALUES(?,?,?,?)", (rid,details["email"],f"Booking confirmation #{rid}",body))
        c.conn.execute("COMMIT")
    except db.BookingError:
        if c.conn.in_transaction: c.conn.execute("ROLLBACK")
        raise
    except Exception:
        if c.conn.in_transaction: c.conn.execute("ROLLBACK")
        raise
    db.deliver_pending_emails(c.conn)
    db.audit(c.conn, c.user["email"], "payment_confirmed", f"reservation {rid}")
    return 200, {"reservation_id": rid, "payment_status": "Paid", "pass": features.pass_for(c.conn, rid)}


ROUTES = [  # method, regex, handler, access ("public", "staff", "manager", "admin")
    ("GET", r"/api/health", api_health, "public"),
    ("GET", r"/api/guest/reservations", api_guest_reservations, "guest"),
    ("GET", r"/api/staff/loyalty", api_staff_loyalty, "staff"),
    ("GET", r"/api/staff/maintenance", api_staff_maintenance, "staff"),
    ("POST", r"/api/staff/maintenance", api_staff_maintenance, "staff"),
    ("POST", r"/api/staff/maintenance/(\d+)", api_staff_ticket_update, "staff"),
    ("GET", r"/api/staff/reviews", api_staff_reviews, "staff"),
    ("GET", r"/api/staff/room-ratings", api_staff_ratings, "staff"),
    ("POST", r"/api/reviews", api_guest_review, "guest"),
    ("GET", r"/api/rooms/search", api_search, "public"),
    ("POST", r"/api/bookings", api_book, "guest"),
    ("POST", r"/api/staff/reservations/(\d+)/payment-confirm", api_confirm_pending_payment, "staff"),
    ("POST", r"/api/bookings/cancel", api_guest_cancel, "guest"),
    ("POST", r"/api/auth/login", api_login, "public"),
    ("POST", r"/api/auth/register", api_guest_register, "public"),
    ("POST", r"/api/auth/guest-password-reset/request", api_guest_password_reset_request, "public"),
    ("POST", r"/api/auth/guest-password-reset/confirm", api_guest_password_reset_confirm, "public"),
    ("POST", r"/api/auth/guest-login", api_guest_login, "public"),
    ("POST", r"/api/auth/logout", api_logout, "public"),
    ("GET", r"/api/auth/me", api_me, "public"),
    ("GET", r"/api/auth/account", api_account, "user"),
    ("POST", r"/api/auth/account", api_update_account, "user"),
    ("GET", r"/api/staff/reservations", api_staff_reservations, "staff"),
    ("POST", r"/api/staff/reservations/(\d+)/cancel", api_staff_cancel, "staff"),
    ("POST", r"/api/staff/reservations/(\d+)/modify", api_staff_modify, "staff"),
    ("GET", r"/api/staff/calendar", api_staff_calendar, "staff"),
    ("GET", r"/api/rooms/price-calendar", api_price_calendar, "public"),
    ("GET", r"/api/staff/floor-map", api_staff_floor_map, "staff"),
    ("GET", r"/api/staff/housekeeping", api_staff_housekeeping, "staff"),
    ("POST", r"/api/staff/rooms/(\d+)/housekeeping", api_staff_set_housekeeping, "staff"),
    ("GET", r"/api/staff/passes/lookup", api_staff_pass_lookup, "staff"),
    ("POST", r"/api/staff/reservations/(\d+)/check-in", api_staff_check_in, "staff"),
    ("POST", r"/api/staff/reservations/(\d+)/check-out", api_staff_check_out, "staff"),
    ("POST", r"/api/staff/reservations/(\d+)/early-check-out", api_staff_early_check_out, "staff"),
    ("GET", r"/api/manager/price-suggestions", api_manager_price_suggestions, "manager"),
    ("POST", r"/api/staff/reservations/(\d+)/addons/([a-z_]+)/cancel", api_staff_cancel_addon, "staff"),
    ("GET", r"/api/staff/emails", api_staff_emails, "staff"),
    ("POST", r"/api/staff/emails/(\d+)/resend", api_staff_resend_email, "staff"),
    ("POST", r"/api/auth/password", api_change_password, "staff"),
    ("POST", r"/api/auth/guest-password", api_change_guest_password, "guest"),
    ("GET", r"/api/manager/export.csv", api_manager_export, "manager"),
    ("GET", r"/api/manager/dashboard", api_manager_dashboard, "manager"),
    ("GET", r"/api/manager/audit", api_manager_audit, "manager"),
    ("GET", r"/api/manager/room-types", api_manager_room_types, "manager"),
    ("POST", r"/api/manager/room-types/(\d+)/price", api_manager_set_price, "manager"),
    ("GET", r"/api/admin/users", api_admin_users, "admin"),
    ("POST", r"/api/admin/users", api_admin_user_create, "admin"),
    ("POST", r"/api/admin/users/(staff|guest)/(\d+)/profile", api_admin_user_profile, "admin"),
    ("DELETE", r"/api/admin/users/(staff|guest)/(\d+)", api_admin_user_delete, "admin"),
    ("POST", r"/api/admin/users/(staff|guest)/(\d+)/status", api_admin_user_status, "admin"),
    ("POST", r"/api/admin/users/staff/(\d+)/role", api_admin_user_role, "admin"),
    ("POST", r"/api/admin/users/(staff|guest)/(\d+)/password", api_admin_user_password, "admin"),
    ("GET", r"/api/admin/syslog", api_admin_syslog, "admin"),
    ("GET", r"/api/admin/syslog.csv", api_admin_syslog_csv, "admin"),
]
ROUTES = [(m, re.compile("^" + p + "$"), h, a) for m, p, h, a in ROUTES]


# ------------------------------------------------------------------ plumbing
def _token(cookie_header):
    cookie = SimpleCookie()
    try:
        cookie.load(cookie_header or "")
    except Exception:
        return None
    return cookie[COOKIE].value if COOKIE in cookie else None


def _respond(start_response, status, payload, extra=None, content_type="application/json; charset=utf-8", no_store=True):
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
    headers = [("Content-Type", content_type), ("Content-Length", str(len(body)))] + SECURITY_HEADERS
    if os.environ.get("APP_ENV", "development").lower() == "production":
        headers.append(("Strict-Transport-Security", "max-age=31536000; includeSubDomains"))
    if no_store:
        headers.append(("Cache-Control", "no-store"))
    headers += extra or []
    start_response(f"{status} {HTTPStatus(status).phrase}", headers)
    return [body]


def _static(start_response, path):
    rel = ("index.html" if path in ("/", "")
           else "gta-vi.html" if path in ("/gta-vi", "/gta-vi/")
           else "official.html" if path in ("/official", "/official/")
           else "daltonism.html" if path in ("/daltonism", "/daltonism/")
           else path[len("/static/"):] if path.startswith("/static/") else None)
    if rel is None:
        return None
    full = os.path.normpath(os.path.join(FRONTEND, rel))
    if not full.startswith(FRONTEND + os.sep) or not os.path.isfile(full):
        return None
    ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
    if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
        ctype += "; charset=utf-8"
    with open(full, "rb") as f:
        data = f.read()
    return _respond(start_response, 200, data, content_type=ctype, no_store=False,
                    extra=[("Cache-Control", "no-cache")])


def _audit_action(method, path):
    """Convert API paths to readable, stable action names."""
    fixed = {
        ("POST", "/api/auth/login"): "auth.staff_login",
        ("POST", "/api/auth/guest-login"): "auth.guest_login",
        ("POST", "/api/auth/register"): "auth.guest_register",
        ("POST", "/api/auth/logout"): "auth.logout",
        ("POST", "/api/bookings"): "booking.created",
        ("POST", "/api/bookings/cancel"): "booking.cancelled",
        ("POST", "/api/auth/account"): "account.profile_updated",
        ("POST", "/api/auth/password"): "account.staff_password_changed",
        ("POST", "/api/auth/guest-password"): "account.guest_password_changed",
        ("POST", "/api/auth/guest-password-reset/confirm"): "account.guest_password_reset",
        ("GET", "/api/guest/reservations"): "booking.reservations_viewed",
        ("GET", "/api/manager/export.csv"): "manager.reservations_exported",
        ("GET", "/api/admin/syslog.csv"): "admin.syslog_exported",
    }
    if (method, path) in fixed:
        return fixed[(method, path)]
    normalized = re.sub(r"/\d+(?=/|$)", "/:id", path)
    if normalized.endswith("/check-in") and method == "POST":
        return "booking.checked_in"
    if normalized.endswith("/check-out") and method == "POST":
        return "booking.checked_out"
    if normalized.endswith("/housekeeping") and method == "POST":
        return "housekeeping.status_updated"
    if normalized.endswith("/price") and method == "POST":
        return "pricing.updated"
    if normalized.endswith("/status") and method == "POST" and "/admin/users/" in path:
        return "admin.user_status_changed"
    if normalized.endswith("/role") and method == "POST":
        return "admin.user_role_changed"
    if normalized.endswith("/password") and method == "POST" and "/admin/users/" in path:
        return "admin.user_password_reset"
    action = normalized.removeprefix("/api/").replace("/", ".")
    return f"{method.lower()}.{action}"[:120]


def _request_ip(environ):
    remote = str(environ.get("REMOTE_ADDR") or "")
    if remote in TRUSTED_PROXIES:
        forwarded = str(environ.get("HTTP_X_FORWARDED_FOR") or "").split(",", 1)[0].strip()
        if forwarded:
            return forwarded[:64]
    return remote[:64]


def _record_request_event(conn, environ, method, path, user, body, http_status,
                          error_code=None, payload=None, request_id=None):
    """Record one API action. Sensitive request bodies are deliberately excluded."""
    if path in ("/api/health", "/api/auth/me"):
        return
    role = "Anonymous"
    actor_type = "anonymous"
    actor_id = actor_name = actor_email = ""
    auth_path = path in ("/api/auth/login", "/api/auth/guest-login", "/api/auth/register")
    # Auth handlers can replace a session in the same browser; attribute successful
    # login/register to the account returned by the handler, not the old cookie.
    candidate = (payload.get("user") if auth_path and isinstance(payload, dict) else user)
    if candidate is not None and not isinstance(candidate, dict):
        candidate = None
    if candidate:
        role = str(candidate.get("role") or "Unknown")
        actor_name = str(candidate.get("name") or candidate.get("full_name") or "")[:120]
        actor_email = str(candidate.get("email") or "")[:160]
        if role == "Guest":
            actor_type = "guest"
            actor_id = str(candidate.get("guest_id") or candidate.get("account_id") or "")
            if not actor_id and actor_email:
                row = conn.execute("SELECT guest_id FROM guests WHERE lower(email)=lower(?)", (actor_email.lower(),)).fetchone()
                actor_id = str(row[0]) if row else ""
        else:
            actor_type = "staff"
            actor_id = str(candidate.get("staff_id") or candidate.get("account_id") or "")
            if not actor_id and actor_email:
                row = conn.execute("SELECT staff_id FROM staff WHERE lower(email)=lower(?)", (actor_email.lower(),)).fetchone()
                actor_id = str(row[0]) if row else ""
    elif isinstance(body, dict) and body.get("email"):
        # Failed login attempts are attributed to the identifier attempted, never
        # to an authenticated account unless the request had a valid session.
        actor_type = "login_attempt" if "login" in path else "anonymous"
        actor_name = actor_email = str(body.get("email"))[:160]
        role = "Unknown" if actor_type == "login_attempt" else "Anonymous"

    segments = [part for part in path.split("/") if part]
    resource_type = segments[1] if len(segments) > 1 else ""
    resource_id_match = re.search(r"/(\d+)(?:/|$)", path)
    resource_id = resource_id_match.group(1) if resource_id_match else ""
    code = str(error_code or "")[:80]
    details = json.dumps({"error_code": code} if code else {}, separators=(",", ":"))
    rid = request_id or secrets.token_hex(12)
    if not re.fullmatch(r"[A-Za-z0-9._-]{8,80}", rid):
        rid = secrets.token_hex(12)
    occurred = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    conn.execute("""INSERT INTO audit_events(
        occurred_at,request_id,actor_type,actor_id,actor_name,actor_email,actor_role,
        action,method,path,resource_type,resource_id,http_status,outcome,ip_address,user_agent,details
    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (occurred, rid, actor_type, actor_id, actor_name, actor_email, role,
         _audit_action(method, path), method, path, resource_type, resource_id,
         int(http_status), "success" if int(http_status) < 400 else "failure",
         _request_ip(environ),
         str(environ.get("HTTP_USER_AGENT") or "")[:200], details))


def app(environ, start_response):
    method = environ["REQUEST_METHOD"]
    path = environ.get("PATH_INFO", "/")
    if method == "GET" and path.startswith("/music/"):
        return music.audio_response(environ, start_response, path)
    if method == "GET" and not path.startswith("/api/"):
        served = _static(start_response, path)
        if served is not None:
            return served
        return _respond(start_response, 404, {"error": "Page not found.", "code": "not_found"})
    if not path.startswith("/api/"):
        return _respond(start_response, 404, {"error": "Not found.", "code": "not_found"})

    route, params = None, ()
    path_known = False
    for m, rx, handler, access in ROUTES:
        match = rx.match(path)
        if match:
            path_known = True
            if m == method:
                route, params = (handler, access), match.groups()
                break
    if route is None:
        if path_known:
            return _respond(start_response, 405, {"error": "Method not allowed.", "code": "method_not_allowed"})
        return _respond(start_response, 404, {"error": "Unknown API address.", "code": "not_found"})

    handler, access = route
    conn = db.connect()
    body, user = {}, None
    request_id = str(environ.get("HTTP_X_REQUEST_ID") or secrets.token_hex(12))
    try:
        if method in MUTATING_METHODS:
            if "application/json" not in environ.get("CONTENT_TYPE", ""):
                raise db.BookingError("Send the data as JSON.", 415, "bad_content_type")
            try:
                size = int(environ.get("CONTENT_LENGTH") or 0)
            except ValueError:
                size = 0
            if size > MAX_BODY:
                raise db.BookingError("Request is too large.", 413, "too_large")
            raw = environ["wsgi.input"].read(size) if size else b"{}"
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
            except ValueError:
                raise db.BookingError("The request is not valid JSON.", 400, "bad_json")
            if not isinstance(body, dict):
                raise db.BookingError("The request must be a JSON object.", 400, "bad_json")

        token = _token(environ.get("HTTP_COOKIE"))
        cookie_jar = SimpleCookie()
        try: cookie_jar.load(environ.get("HTTP_COOKIE", ""))
        except Exception: pass
        guest_token = cookie_jar[GUEST_COOKIE].value if GUEST_COOKIE in cookie_jar else None
        user = security.get_session(conn, token)
        if user is None:
            user = security.get_guest_session(conn, guest_token)
        if access == "user" and user is None:
            raise db.BookingError("Sign in to view your account.", 401, "login_required")
        if access == "guest" and (user is None or user.get("role") != "Guest"):
            raise db.BookingError("Sign in with your guest account to continue.", 401, "login_required")
        if access in ("staff", "manager", "admin"):
            if user is None or user.get("role") not in ("FrontDesk", "Manager", "Admin"):
                raise db.BookingError("Log in with a staff account first.", 401, "login_required")
            if access == "manager" and user["role"] not in ("Manager", "Admin"):
                raise db.BookingError("Only the Manager role can open this.", 403, "forbidden")
            if access == "admin" and user["role"] != "Admin":
                raise db.BookingError("Administrator access is required.", 403, "forbidden")
        if method in MUTATING_METHODS:
            # All authenticated state-changing requests require the current session CSRF token.
            if user is not None and not security.validate_csrf(user, environ):
                raise db.BookingError("Security check failed. Reload the page and try again.", 403, "bad_csrf")

            # Pre-session login/registration endpoints are protected by browser origin metadata.
            fetch_site = str(environ.get("HTTP_SEC_FETCH_SITE") or "").lower()
            if fetch_site == "cross-site":
                raise db.BookingError("Cross-origin request rejected.", 403, "bad_origin")
            origin = environ.get("HTTP_ORIGIN")
            if origin:
                expected_host = str(environ.get("HTTP_HOST") or "").lower()
                parsed_origin = urlparse(origin)
                if not expected_host or parsed_origin.netloc.lower() != expected_host or parsed_origin.scheme not in ("http", "https"):
                    raise db.BookingError("Cross-origin request rejected.", 403, "bad_origin")

        ctx = Ctx(conn, method, path, parse_qs(environ.get("QUERY_STRING", "")), body, user, params)
        ctx.remote_ip = _request_ip(environ)
        ctx.token = token
        ctx.guest_token = guest_token
        result = handler(ctx)
        status, payload = result[0], result[1]
        options = result[2] if len(result) > 2 else {}
        _record_request_event(conn, environ, method, path, user, body, status, payload=payload, request_id=request_id)
        extra = [("Set-Cookie", ck) for ck in ctx.cookies] + options.get("headers", []) + [("X-Request-ID", request_id)]
        if "content_type" in options:
            return _respond(start_response, status, payload, extra, content_type=options["content_type"])
        return _respond(start_response, status, payload, extra)
    except db.BookingError as e:
        try:
            _record_request_event(conn, environ, method, path, user, body, e.status, error_code=e.code, request_id=request_id)
        except Exception:
            traceback.print_exc(file=sys.stderr)
        return _respond(start_response, e.status, dict({"error": str(e), "code": e.code}, **e.extra), [("X-Request-ID", request_id)])
    except Exception:
        traceback.print_exc(file=sys.stderr)
        try:
            _record_request_event(conn, environ, method, path, user, body, 500, error_code="server_error", request_id=request_id)
        except Exception:
            traceback.print_exc(file=sys.stderr)
        return _respond(start_response, 500, {"error": "Something went wrong on the server.", "code": "server_error"}, [("X-Request-ID", request_id)])
    finally:
        conn.close()


class ThreadedServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class QuietHandler(WSGIRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))


def _background_maintenance(stop_event):
    """Run periodic housekeeping and reservation completion outside GET handlers."""
    while not stop_event.wait(60):
        conn = None
        try:
            conn = db.connect()
            db.complete_past_reservations(conn)
            features.sweep_departures(conn, timeutil.hotel_now_naive())
            if os.environ.get("ENABLE_PAYMENT_HOLDS", "0") == "1":
                db.expire_payment_holds(conn)
            db.deliver_pending_emails(conn)
        except Exception:
            traceback.print_exc(file=sys.stderr)
        finally:
            if conn is not None: conn.close()


def serve(host="127.0.0.1", port=8000):
    import threading
    stop_event = threading.Event()
    worker = threading.Thread(target=_background_maintenance, args=(stop_event,), daemon=True, name="hotel-maintenance")
    worker.start()
    if os.environ.get("APP_ENV", "development").lower() == "production":
        try:
            from waitress import serve as waitress_serve
        except ImportError as exc:
            raise RuntimeError("Production mode requires Waitress. Install it with: pip install -r requirements.txt") from exc
        try:
            waitress_serve(app, host=host, port=port, threads=int(os.environ.get("WEB_THREADS", "8")))
        finally:
            stop_event.set()
        return
    httpd = make_server(host, port, app, server_class=ThreadedServer, handler_class=QuietHandler)
    try:
        httpd.serve_forever()
    finally:
        stop_event.set()
        httpd.server_close()
