"""One-shot maintenance task for cron/Task Scheduler.

Run from the project root: python tools/sweep_departures.py
"""
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
import db  # noqa: E402
import features  # noqa: E402
import timeutil  # noqa: E402


def main():
    conn = db.connect()
    try:
        completed = db.complete_past_reservations(conn)
        swept = features.sweep_departures(conn, timeutil.hotel_now_naive())
        expired = db.expire_payment_holds(conn) if os.environ.get("ENABLE_PAYMENT_HOLDS") == "1" else 0
        mailed = db.deliver_pending_emails(conn)
        print(f"completed/no-shows={completed}; departures={swept}; expired-holds={expired}; emails={mailed}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
