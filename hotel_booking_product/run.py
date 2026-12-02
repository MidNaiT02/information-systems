"""Start the Hotel Booking System.   Usage:  py run.py [--reset] [--empty] [--records 5000] [--add-records 5000]   then open http://127.0.0.1:8000"""
import os
import sys


def load_local_env(path):
    """Load simple KEY=VALUE entries from .env without overriding shell variables."""
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as env_file:
        for raw in env_file:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip()
            if value[:1] in ("\"", "'") and value[-1:] == value[:1]:
                value = value[1:-1]
            if key and key not in os.environ:
                os.environ[key] = value


ROOT = os.path.dirname(os.path.abspath(__file__))
load_local_env(os.path.join(ROOT, ".env"))

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend"))
from backend import db      # noqa: E402
from backend import server  # noqa: E402

if __name__ == "__main__":
    records = None
    if "--records" in sys.argv:
        records = int(sys.argv[sys.argv.index("--records") + 1])
    production = os.environ.get("APP_ENV", "development").lower() == "production"
    if production:
        if os.environ.get("COOKIE_SECURE") != "1":
            raise SystemExit("Production mode requires COOKIE_SECURE=1 (serve the app behind HTTPS).")
        missing = [name for name, value in (("FRONTDESK_PASSWORD", os.environ.get("FRONTDESK_PASSWORD")),
                                             ("MANAGER_PASSWORD", os.environ.get("MANAGER_PASSWORD"))) if not value]
        if missing:
            raise SystemExit("Production mode requires FRONTDESK_PASSWORD and MANAGER_PASSWORD environment variables.")
        if any(len(os.environ[name]) < 12 for name in ("FRONTDESK_PASSWORD", "MANAGER_PASSWORD")):
            raise SystemExit("Production staff passwords must each be at least 12 characters long.")
    created = db.init_db(reset="--reset" in sys.argv, records=records,
                         demo_data=(not production and "--empty" not in sys.argv))
    if production:
        conn = db.connect()
        try:
            db.harden_production_accounts(conn)
        finally:
            conn.close()
    if "--add-records" in sys.argv:
        extra = int(sys.argv[sys.argv.index("--add-records") + 1])
        conn = db.connect()
        info = db.add_demo_records(conn, extra)
        conn.close()
        print(f"Added {info['added']:,} past reservations between {info['first']} and {info['last']}.")
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    print(f"Hotel Booking System: http://{host}:{port}   (stop with Ctrl+C)")
    if created:
        if production or "--empty" in sys.argv:
            print("New EMPTY database created (rooms and staff accounts only).")
        else:
            print(f"New database created with demo data ({records or db.DEMO_RESERVATIONS} reservations).")
    try:
        server.serve(host, port)
    except KeyboardInterrupt:
        print("\nStopped.")
