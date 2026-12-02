# Demo seed data

The demo dataset is generated locally at first startup; no live database file is committed.
This is deliberate because a database can contain guest personal data, password hashes,
session records, QR signing secrets, and operational history.

Canonical seed sources:

- `backend/schema.sql` inserts four room types and the base room inventory (161 rooms).
- `backend/db.py::seed_demo_data()` generates fictional guest and reservation/payment rows.
  The generation is deterministic for its seeded random generator and places reservations
  across the room inventory without confirmed overlaps.
- `backend/db.py::seed_loyalty_demo_accounts()` creates four loyalty sample profiles and
  only creates login accounts when the matching `DEMO_*_PASSWORD` variable is supplied in
  the local `.env` file.
- `backend/features.py::seed_housekeeping()` initializes room housekeeping status.

To create a fresh development database, configure `.env` and run `python run.py --reset`.
For an empty operational database, use `python run.py --reset --empty`.

`room_inventory.csv` is a human-readable reference snapshot of the base room-type inventory.
It documents the reference seed values; the application seeder currently reads the canonical
values from `backend/schema.sql` (the CSV is not automatically imported).
