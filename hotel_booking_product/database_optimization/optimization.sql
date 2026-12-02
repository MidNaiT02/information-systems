-- Database Optimization: Hotel Booking System
-- Database: SQLite
-- Run this file after the original database schema has been created.

-- 1. Check the query plan BEFORE optimization.
-- SQLite may choose a different plan depending on the amount of data.
EXPLAIN QUERY PLAN
SELECT reservation_id, room_id, check_in, check_out
FROM reservations
WHERE status = 'Confirmed'
  AND check_in < '2026-12-31'
  AND check_out > '2026-12-01';

-- 2. Add a composite index for the reservation status/date search.
CREATE INDEX IF NOT EXISTS idx_res_status_dates
ON reservations(status, check_in, check_out);

-- 3. Update SQLite statistics so the query planner can make an informed choice.
ANALYZE;

-- 4. Check the query plan AFTER optimization.
EXPLAIN QUERY PLAN
SELECT reservation_id, room_id, check_in, check_out
FROM reservations
WHERE status = 'Confirmed'
  AND check_in < '2026-12-31'
  AND check_out > '2026-12-01';

-- 5. Example of the real search query (without EXPLAIN).
SELECT reservation_id, room_id, check_in, check_out
FROM reservations
WHERE status = 'Confirmed'
  AND check_in < '2026-12-31'
  AND check_out > '2026-12-01'
ORDER BY check_in;
