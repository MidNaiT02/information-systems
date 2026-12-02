"""Shared transactional booking invariants."""


def assert_room_available(conn, room_id, check_in, check_out, exclude_reservation_id=None):
    """Reject a stay that overlaps active maintenance or another confirmed stay.

    Call only while holding the caller's SQLite write transaction (BEGIN IMMEDIATE)
    so availability cannot change between validation and write.
    """
    from db import BookingError
    maintenance = conn.execute(
        """SELECT ticket_id FROM maintenance_tickets
           WHERE room_id=? AND status IN ('Open','In Progress')
             AND start_date < ? AND expected_end_date >= ? LIMIT 1""",
        (room_id, check_out, check_in)).fetchone()
    if maintenance:
        raise BookingError("This room is under maintenance for the selected dates.", 409, "room_maintenance")
    sql = """SELECT reservation_id FROM reservations
             WHERE room_id=? AND status='Confirmed' AND check_in < ? AND check_out > ?"""
    args = [room_id, check_out, check_in]
    if exclude_reservation_id is not None:
        sql += " AND reservation_id<>?"
        args.append(exclude_reservation_id)
    sql += " LIMIT 1"
    overlap = conn.execute(sql, args).fetchone()
    if overlap:
        raise BookingError("This room is already booked for the selected dates.", 409, "room_unavailable")
    return True
