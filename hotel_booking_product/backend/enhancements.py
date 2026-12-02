"""Hotel enhancements: loyalty, add-ons, maintenance, reviews and refund policy."""
from datetime import date, datetime
import sqlite3
import timeutil

TIERS = ((10, "Platinum", 12), (5, "Gold", 8), (2, "Silver", 5), (0, "None", 0))
ADDONS = {"breakfast": ("Breakfast", 6000), "airport_transfer": ("Airport transfer", 12000), "late_checkout": ("Late check-out", 5000)}

def init(conn):
    conn.executescript('''
    CREATE TABLE IF NOT EXISTS demo_loyalty_profiles (
      guest_id INTEGER PRIMARY KEY REFERENCES guests(guest_id) ON DELETE CASCADE,
      simulated_completed_stays INTEGER NOT NULL CHECK(simulated_completed_stays >= 0)
    );
    CREATE TABLE IF NOT EXISTS reservation_addons (
      reservation_id INTEGER NOT NULL REFERENCES reservations(reservation_id), addon_key TEXT NOT NULL,
      quantity INTEGER NOT NULL DEFAULT 1, unit_price REAL NOT NULL, PRIMARY KEY(reservation_id, addon_key));
    CREATE TABLE IF NOT EXISTS maintenance_tickets (
      ticket_id INTEGER PRIMARY KEY AUTOINCREMENT, room_id INTEGER NOT NULL REFERENCES rooms(room_id),
      reason TEXT NOT NULL, start_date DATE NOT NULL, expected_end_date DATE NOT NULL,
      status TEXT NOT NULL DEFAULT 'Open' CHECK(status IN ('Open','In Progress','Resolved','Cancelled')),
      created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, CHECK(expected_end_date >= start_date));
    CREATE TABLE IF NOT EXISTS reviews (
      review_id INTEGER PRIMARY KEY AUTOINCREMENT, reservation_id INTEGER NOT NULL UNIQUE REFERENCES reservations(reservation_id),
      rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5), comment TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS revenue_lines (
      line_id INTEGER PRIMARY KEY AUTOINCREMENT, reservation_id INTEGER NOT NULL REFERENCES reservations(reservation_id),
      category TEXT NOT NULL, amount REAL NOT NULL CHECK(amount >= 0), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS revenue_adjustments (
      adjustment_id INTEGER PRIMARY KEY AUTOINCREMENT, reservation_id INTEGER NOT NULL REFERENCES reservations(reservation_id),
      category TEXT NOT NULL, amount REAL NOT NULL CHECK(amount <= 0), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
    ''')
    conn.execute("CREATE INDEX IF NOT EXISTS idx_maintenance_room_dates ON maintenance_tickets(room_id,status,start_date,expected_end_date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_res_addons_reservation ON reservation_addons(reservation_id)")
    addon_cols = {r[1] for r in conn.execute("PRAGMA table_info(reservation_addons)")}
    if "cancelled_at" not in addon_cols:
        conn.execute("ALTER TABLE reservation_addons ADD COLUMN cancelled_at TEXT NULL")
    cols={r[1] for r in conn.execute('PRAGMA table_info(reservations)')}
    for name, decl in [('loyalty_tier', "TEXT NOT NULL DEFAULT 'None'"),('loyalty_discount', 'REAL NOT NULL DEFAULT 0'),('base_total','REAL NOT NULL DEFAULT 0')]:
        if name not in cols: conn.execute(f'ALTER TABLE reservations ADD COLUMN {name} {decl}')
    conn.execute("UPDATE reservations SET base_total=total_price WHERE base_total=0 AND total_price>0")

def loyalty(conn, guest_id):
    demo = conn.execute("SELECT simulated_completed_stays FROM demo_loyalty_profiles WHERE guest_id=?",(guest_id,)).fetchone()
    if demo:
        actual = conn.execute("SELECT COUNT(*) FROM reservations WHERE guest_id=? AND status='Completed'",(guest_id,)).fetchone()[0]
        # Demo presets establish the starting example tier, while later real stays can
        # still move that account forward instead of freezing its progress forever.
        n = max(int(demo["simulated_completed_stays"]), int(actual))
    else:
        n=conn.execute("SELECT COUNT(*) FROM reservations WHERE guest_id=? AND status='Completed'",(guest_id,)).fetchone()[0]
    for threshold,name,discount in TIERS:
        if n>=threshold: return {'completed_stays':n,'tier':name,'discount_percent':discount}

def loyalty_progress(conn, guest_id):
    """Return the member's current level and the exact number of stays to the next one."""
    membership = loyalty(conn, guest_id)
    ascending = list(reversed(TIERS))
    next_level = next((item for item in ascending if item[0] > membership['completed_stays']), None)
    if next_level is None:
        return {**membership, 'next_tier': None, 'next_threshold': None,
                'stays_to_next': 0, 'progress_percent': 100, 'is_max_tier': True}
    threshold, next_name, _discount = next_level
    return {**membership, 'next_tier': next_name, 'next_threshold': threshold,
            'stays_to_next': threshold - membership['completed_stays'],
            'progress_percent': min(100, round(membership['completed_stays'] / threshold * 100)),
            'is_max_tier': False}

def refund_percent(check_in, now=None):
    """Policy: 4+ days=100%; 2-3 days=95%; 1 day=90%; check-in day=80%; after check-in=0%."""
    now=now or timeutil.hotel_now_naive()
    days=(date.fromisoformat(check_in)-now.date()).days
    if days>=4: pct=100
    elif days>=2: pct=95
    elif days==1: pct=90
    elif days==0: pct=80
    else: pct=0
    return {'days_left':days,'refund_percent':pct}

def refund_preview(conn, reservation_id, now=None):
    r=conn.execute('SELECT check_in FROM reservations WHERE reservation_id=?',(reservation_id,)).fetchone()
    if not r: raise ValueError('Reservation not found')
    policy=refund_percent(r['check_in'],now)
    paid=conn.execute("SELECT COALESCE(SUM(CASE status WHEN 'Paid' THEN amount WHEN 'Refunded' THEN -amount ELSE 0 END),0) FROM payments WHERE reservation_id=?",(reservation_id,)).fetchone()[0]
    policy.update(paid=paid, refund_amount=round(paid*policy['refund_percent']/100,2))
    return policy

def loyalty_counts(conn):
    # One grouped query avoids an N+1 COUNT query per guest. Demo presets are
    # combined with actual completed stays using the same max() rule as loyalty().
    rows=conn.execute("""
      SELECT g.guest_id,
             MAX(COALESCE(d.simulated_completed_stays,0), COUNT(CASE WHEN r.status='Completed' THEN 1 END)) AS stays
      FROM guests g LEFT JOIN demo_loyalty_profiles d ON d.guest_id=g.guest_id
      LEFT JOIN reservations r ON r.guest_id=g.guest_id
      GROUP BY g.guest_id
    """).fetchall()
    counts={'Silver':0,'Gold':0,'Platinum':0,'None':0}
    for row in rows:
        n=int(row['stays'] or 0)
        tier='Platinum' if n>=10 else 'Gold' if n>=5 else 'Silver' if n>=2 else 'None'
        counts[tier]+=1
    return {'members':counts,'total_guests':len(rows)}

def create_ticket(conn, room_id, reason, start, end, room_number=None):
    """Create a maintenance block atomically after checking confirmed stays."""
    if not str(reason).strip():
        raise ValueError('Provide a reason and a valid date range')
    try:
        start_day, end_day = date.fromisoformat(str(start)), date.fromisoformat(str(end))
    except (TypeError, ValueError):
        raise ValueError('Provide a reason and a valid date range')
    if end_day < start_day:
        raise ValueError('Provide a reason and a valid date range')
    if room_number is not None:
        found=conn.execute('SELECT room_id FROM rooms WHERE room_number=?',(str(room_number),)).fetchone()
    else:
        try:
            if isinstance(room_id, bool) or not (isinstance(room_id, int) or (isinstance(room_id, str) and room_id.isdigit())):
                raise ValueError
            numeric_id=int(room_id)
        except (TypeError,ValueError):
            raise ValueError('Provide a valid internal room ID')
        found=conn.execute('SELECT room_id FROM rooms WHERE room_id=?',(numeric_id,)).fetchone()
    if not found:
        raise ValueError('Room not found')
    room_id=found['room_id']
    conn.execute('BEGIN IMMEDIATE')
    try:
        ticket_overlap=conn.execute("SELECT ticket_id FROM maintenance_tickets WHERE room_id=? AND status IN ('Open','In Progress') AND start_date <= ? AND expected_end_date >= ? LIMIT 1",(room_id,end_day.isoformat(),start_day.isoformat())).fetchone()
        if ticket_overlap:
            raise ValueError(f"Maintenance overlaps existing ticket #{ticket_overlap['ticket_id']}")
        # A ticket blocks whole calendar days, including its expected end date.
        overlap=conn.execute("SELECT reservation_id FROM reservations WHERE room_id=? AND status='Confirmed' AND check_in <= ? AND check_out > ? LIMIT 1",(room_id,end_day.isoformat(),start_day.isoformat())).fetchone()
        if overlap:
            raise ValueError(f"Maintenance overlaps confirmed reservation #{overlap['reservation_id']}; reschedule the stay or obtain manager approval first")
        cur=conn.execute("INSERT INTO maintenance_tickets(room_id,reason,start_date,expected_end_date) VALUES(?,?,?,?)",(room_id,str(reason).strip(),start_day.isoformat(),end_day.isoformat()))
        conn.execute('COMMIT')
        return cur.lastrowid
    except Exception:
        if conn.in_transaction: conn.execute('ROLLBACK')
        raise

def active_maintenance(conn, room_id, day):
    return conn.execute("SELECT 1 FROM maintenance_tickets WHERE room_id=? AND status IN ('Open','In Progress') AND start_date<=? AND expected_end_date>=? LIMIT 1",(room_id,day,day)).fetchone() is not None

def list_tickets(conn):
    return [dict(r) for r in conn.execute("SELECT t.*, ro.room_number FROM maintenance_tickets t JOIN rooms ro USING(room_id) ORDER BY start_date DESC,t.ticket_id DESC")]

def submit_review(conn, reservation_id, pass_code, rating, comment):
    import features
    expected=features.pass_for(conn,reservation_id)
    if not expected or expected['code'] != str(pass_code).strip().upper(): raise ValueError('Invalid booking pass code')
    r=conn.execute("SELECT status,checked_out_at FROM reservations WHERE reservation_id=?",(reservation_id,)).fetchone()
    if not r or r['status']!='Completed' or not r['checked_out_at']: raise ValueError('Reviews are available after check-out')
    if not 1<=int(rating)<=5: raise ValueError('Rating must be from 1 to 5')
    conn.execute('INSERT INTO reviews(reservation_id,rating,comment) VALUES(?,?,?)',(reservation_id,int(rating),str(comment)[:2000]))
    return {'ok':True}

def room_ratings(conn):
    return {r['room_id']:{'average_rating':round(r['avg'],2),'review_count':r['n']} for r in conn.execute('SELECT ro.room_id,AVG(v.rating) avg,COUNT(*) n FROM reviews v JOIN reservations r USING(reservation_id) JOIN rooms ro USING(room_id) GROUP BY ro.room_id')}


def cancel_addon(conn, reservation_id, addon_key, now=None):
    """Cancel one booked extra using a negative ledger row; preserve the source row."""
    from datetime import timezone
    import db
    stamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    conn.execute("BEGIN IMMEDIATE")
    try:
        reservation = conn.execute(
            "SELECT status,payment_status,total_price FROM reservations WHERE reservation_id=?",
            (reservation_id,)).fetchone()
        if reservation is None:
            raise db.BookingError("Reservation not found.", 404, "not_found")
        if reservation["status"] != "Confirmed":
            raise db.BookingError("Only a confirmed reservation can have extras cancelled.", 409, "not_confirmed")
        if reservation["payment_status"] != "Paid":
            raise db.BookingError("Extras can be cancelled only after payment is confirmed.", 409, "payment_not_paid")
        addon = conn.execute(
            "SELECT addon_key,quantity,unit_price,cancelled_at FROM reservation_addons WHERE reservation_id=? AND addon_key=?",
            (reservation_id, addon_key)).fetchone()
        if addon is None:
            raise db.BookingError("Booking extra not found.", 404, "addon_not_found")
        if addon["cancelled_at"]:
            raise db.BookingError("This booking extra has already been cancelled.", 409, "addon_already_cancelled")
        amount = round(float(addon["unit_price"]) * int(addon["quantity"]), 2)
        method = conn.execute(
            "SELECT payment_method FROM payments WHERE reservation_id=? ORDER BY payment_id DESC LIMIT 1",
            (reservation_id,)).fetchone()
        payment_method = method[0] if method else "Card"
        category = ADDONS.get(addon_key, (addon_key,))[0]
        conn.execute("UPDATE reservation_addons SET cancelled_at=? WHERE reservation_id=? AND addon_key=?",
                     (stamp, reservation_id, addon_key))
        conn.execute("INSERT INTO revenue_adjustments(reservation_id,category,amount,created_at) VALUES(?,?,?,?)",
                     (reservation_id, category, -amount, stamp))
        conn.execute("INSERT INTO payments(reservation_id,amount,payment_method,payment_date,status) VALUES(?,?,?,date('now'),'Refunded')",
                     (reservation_id, amount, payment_method))
        new_total = round(max(0.0, float(reservation["total_price"]) - amount), 2)
        conn.execute("UPDATE reservations SET total_price=? WHERE reservation_id=?", (new_total, reservation_id))
        conn.execute("COMMIT")
        return {"reservation_id": reservation_id, "addon_key": addon_key,
                "refunded": amount, "total_price": new_total, "cancelled_at": stamp}
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
