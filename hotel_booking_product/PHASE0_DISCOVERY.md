# Phase 0 — audit discovery (uploaded archive baseline)

The statuses below describe the **original uploaded ZIP before remediation**, not the current modified working tree. Evidence line numbers are from that original archive. The supplied ZIP has no `.git` directory and no `migrations/` directory; therefore commit-history searches could not run and no upstream Git history is available for inspection.

| id | audit_item | status (FIXED / MISSING / PARTIAL / N/A) | file:line evidence |
|---|---|---|---|
| 1.1 | CSRF, session binding, Origin, frontend API wrapper | PARTIAL | `backend/security.py:13-18` had constant-time token comparison; `backend/server.py:1158-1162` enforced a token for state-changing methods, but accepted a token string and did not validate Origin; frontend scripts still had independent `fetch()` calls and no shared meta-token wrapper. |
| 1.2 | Production HSTS and Secure cookies | FIXED | `backend/server.py:225,309,330` already made cookies Secure in production / when configured; `backend/server.py:955-958` already added production HSTS. |
| 1.3 | Rate limiting by email+IP and scope+IP, TTL, trusted proxy handling | PARTIAL | `backend/server.py:174-208` had only the `(scope,email,ip)` bucket; trusted-proxy handling already existed at `backend/server.py:1023-1029`. |
| 1.4 | Prevent staff `is_admin` escalation | PARTIAL | `backend/server.py:454` profile update already touched only `full_name` and `phone`; role administration changed `is_admin` at `backend/server.py:763-765`, while no database authorization trigger existed. |
| 1.5 | Ignore secrets/local databases and assess Git history | PARTIAL | `.gitignore:8-22` already ignored `.env*`, `passwords.txt`, local DBs and backups, but the uploaded archive itself contained `passwords.txt` and `data/hotel.db`; Git history is unavailable in this ZIP. |
| 2.1 | Transactional maintenance gate for all booking/stay paths | PARTIAL | `backend/enhancements.py:101-121` checked maintenance at ticket creation and `backend/db.py:619,711` checked availability in selected flows; no shared transactional `assert_room_available` service existed. |
| 2.2 | Block guest cancellation after check-in; staff early check-out | PARTIAL | `backend/db.py:983-995` already rejected cancellation after `checked_in_at`; no staff early-checkout endpoint was present in the baseline route table. |
| 2.3 | Recalculate base − discount + active add-ons; append-only add-on cancellation | PARTIAL | `backend/db.py:724-739` used base less discount plus add-ons at booking; `backend/db.py:1050-1056` recalculated modifications without excluding cancelled add-ons; no `cancelled_at` field/soft-cancel path existed. |
| 2.4 | Payment lifecycle, test-only failure simulation, safe payment confirmation | PARTIAL | `backend/db.py:59-64,674-778` already had payment state and hold columns; `backend/server.py:108` allowed simulated failures outside test; pending confirmation used a transaction but did not re-check maintenance under the write lock. |
| 2.5 | Distinguish No-show from Completed | PARTIAL | `backend/db.py:965-967` set `no_show=1` but used `status='Cancelled'` rather than `No-show`; reviews and loyalty already required `Completed`. |
| 3.1 | One append-only audit_events table and Syslog alignment | PARTIAL | `backend/db.py:239-270` already created `audit_events` and immutable triggers, but `db.audit` / `list_audit` still wrote/read `audit_log` at `backend/db.py:1078-1082`, creating two stores. |
| 3.2 | Central UTC/hotel timezone handling | MISSING | Naive clock calls remained in `backend/server.py:54-55,1220`, `backend/db.py:126,482,585,602,964,985,1028,1105`, and `backend/enhancements.py:67`. |
| 3.3 | Integer tiyn migration for money | MISSING | Monetary columns remained `REAL` in `backend/schema.sql:15,33-34,43` and `backend/db.py:69`. |
| 3.4 | API edge cases and date/identifier validation | PARTIAL | `backend/server.py` and `backend/db.py` had existing validation, but booking window cap, canonical room ID, add-on type/duplicate validation, and consistent missing check-in/out 404 handling were incomplete. |
| 4.1 | Keep departure sweeps out of GET handlers | FIXED | `backend/server.py:1213-1232` already ran completion/departure work in a background maintenance thread, outside GET handlers. |
| 4.2 | Avoid N+1 in loyalty_counts | FIXED | `backend/enhancements.py:84-99` already used one `LEFT JOIN ... GROUP BY` query. |
| 4.3 | Audit indexes on time, actor_id, action | PARTIAL | `backend/db.py:259-261` had timestamp, actor-email and action indexes, but no dedicated `actor_id` index. |
| 4.4 | Transactional email outbox and resilient SMTP | PARTIAL | `backend/db.py:762,798-814` already queued email rows and caught SMTP errors, but booking also invoked delivery synchronously; there was no separately named `email_outbox` table/worker process. |
| 4.5 | WAL-aware, verified, encrypted backups | PARTIAL | `tools/backup.py:39,57,79-103` already used SQLite backup and integrity verification; backups were not encrypted. |
| CSP | External script/CDN trust | PARTIAL | `backend/server.py:43` allowed cdnjs; the four theme HTML files loaded pinned html5-qrcode with SRI. Kept to avoid breaking QR scanning; integrity pinning remains. |
| Walk-in | Staff-only walk-in endpoint | N/A | No walk-in route or handler exists in the baseline API route table. |
| Git history | Scan sensitive paths in all commits | N/A | `git log --all --full-history -- passwords.txt .env data/` cannot run because the uploaded archive is not a Git repository. |
