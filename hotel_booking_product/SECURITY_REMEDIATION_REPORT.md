# Hotel Booking System — security and backend remediation report

## Scope and preservation

The uploaded ZIP was unpacked and modified in place; no project rewrite was performed. The four visual styles, music player/visualizers, and KZ/RU/EN translation files were preserved. The release package is built from an explicit allowlist and excludes local credentials, databases, private `SE/` files, backups, caches and Git metadata.

## Audit status — before vs after

| audit item | status before | status after | automated test / evidence |
|---|---|---|---|
| 1.1 CSRF and Origin | PARTIAL | FIXED | `tests/test_api.py::test_csrf_is_mandatory_for_every_mutating_http_method`; `tests/test_security.py::test_csrf_token_is_bound_to_the_authenticated_session`; `test_origin_is_checked_when_present_on_authenticated_and_pre_auth_requests`; `tests/test_frontend_transport.py`. Middleware validates all mutating verbs, session-bound tokens, same-origin metadata and Origin when supplied. Browser request helpers share `window.hotelApi`; the standalone Marisol page keeps its own token-aware API helper. |
| 1.2 HSTS / Secure cookies | FIXED | FIXED | `tests/test_production_config.py`. No behavioral change was needed; production response headers and cookie flags were already correct. |
| 1.3 Login lockout | PARTIAL | FIXED | `tests/test_security.py::test_scope_ip_bucket_limits_different_emails_from_one_ip`; `test_forwarded_ip_is_ignored_unless_peer_is_trusted`. Added the scope+IP bucket, persistent TTL cleanup and explicit tests. X-Forwarded-For is trusted only from `TRUSTED_PROXIES`. |
| 1.4 Admin escalation | PARTIAL | FIXED | `tests/test_security.py::test_is_admin_cannot_be_changed_without_one_row_authorization_context`; admin workflow tests. Profile updates are field-limited; database triggers gate `is_admin` changes/inserts using the one-row `app_context` authorization flag; supported admin provisioning/role workflows set the flag within a transaction. |
| 1.5 Secrets and Git history | PARTIAL | PARTIAL | `tools/build_release_zip.py` and ZIP inspection. `.gitignore` was already adequate; the release ZIP excludes `passwords.txt`, `.env*`, `data/`, DB files and backups. The archive contains no `.git`, so history could not be scanned or purged. Manual rotations and history purge commands are below. |
| 2.1 Maintenance gate | PARTIAL | FIXED | `tests/test_maintenance.py`. Added shared transactional `backend/services.py::assert_room_available`; booking, modification, check-in and pending-payment confirmation check both maintenance and confirmed reservations under `BEGIN IMMEDIATE`. Ticket creation rejects overlaps with active confirmed stays. There is no walk-in route in this project. |
| 2.2 Cancel after check-in / early checkout | PARTIAL | FIXED | `tests/test_refunds.py::test_checked_in_reservation_cannot_use_guest_cancellation`; `test_staff_early_checkout_completes_stay_and_records_audit_event`. Guest cancellation is rejected after check-in; early checkout is a staff-only route and appends an audit event. |
| 2.3 Price calculation / add-on cancellation | PARTIAL | FIXED | `tests/test_refunds.py::test_same_dates_and_same_locked_rate_produce_zero_price_delta`; `test_addon_cancellation_appends_negative_revenue_and_refund_without_deleting_source`. Recalculation is base − loyalty discount + active add-ons. Add-ons are soft-cancelled with `cancelled_at`, negative revenue adjustment and refund payment row; source rows are retained. |
| 2.4 Payment lifecycle | PARTIAL | FIXED | `tests/test_payments.py` plus pending/expired-payment tests in `tests/test_api.py`. Payment state/hold columns already existed; simulated failures are now honored only under `APP_ENV=test`; payment confirmation takes `BEGIN IMMEDIATE`, re-checks the hold and revalidates room/maintenance availability before marking Paid. |
| 2.5 No-show | PARTIAL | FIXED | `tests/test_no_shows.py`. Added `No-show` to fresh schema and a tested legacy shadow-table migration preserving existing reservations and foreign-key integrity. Unchecked-in past departures become No-show; only Completed stays count for loyalty/reviews. |
| 3.1 Audit integrity | PARTIAL | FIXED | `tests/test_audit_integrity.py` and `tests/test_db_protection.py`. `audit_events` is canonical and append-only; legacy `audit_log` is a compatibility view; Syslog reads `audit_events`; BEFORE UPDATE/DELETE triggers protect canonical rows. POSIX DB permissions remain 0600. |
| 3.2 Timezone handling | MISSING | PARTIAL | `tests/test_timeutil.py`. Added `backend/timeutil.py` with `now_utc()` and `to_hotel()` and centralized current hotel date/clock calls. **Not all stored legacy timestamps were migrated to UTC**: SQLite TEXT timestamps are still naive Almaty wall time in several business records. A blanket conversion without reliable per-row source timezone could shift historical data. |
| 3.3 Integer tiyn | MISSING | MISSING | Not changed. `REAL` money columns remain in reservations, payments, room rates and revenue-related tables. This requires an end-to-end shadow migration, reconciliation across all money ledgers, API serialization changes and second-stage constraints; it was not safe to make an incomplete conversion. |
| 3.4 API edge cases | PARTIAL | FIXED (walk-in N/A) | `tests/test_bookings.py`, `tests/test_api.py`. Missing check-in/out reservations return 404; wrong add-on type returns 422; duplicates are rejected; dates are capped to today through today+365; room IDs use one canonical internal numeric format. No walk-in endpoint exists; a new walk-in path was not invented. |
| 4.1 Departure scheduler | FIXED | FIXED | `tools/sweep_departures.py` provides a cron/Task Scheduler entry point. Existing in-process background maintenance remains outside GET handlers. |
| 4.2 Loyalty N+1 | FIXED | FIXED | `backend/enhancements.py::loyalty_counts` already uses one grouped join, so it was left intact. |
| 4.3 Audit indexes | PARTIAL | FIXED | `tests/test_audit_integrity.py::test_required_audit_indexes_exist`. Added dedicated indexes for event time, actor ID and action. |
| 4.4 Email outbox | PARTIAL | PARTIAL | `tests/test_payments.py::test_booking_succeeds_when_smtp_worker_fails_and_email_stays_in_outbox`; existing email tests in `tests/test_api.py`. Booking writes the `emails` outbox row inside its transaction, background maintenance drains it, and SMTP failure does not fail the booking. The current app also attempts immediate delivery after commit; no separate deployable email-worker process or table rename to `email_outbox` was introduced. |
| 4.5 Backups | PARTIAL | PARTIAL | Existing backup tests plus `tools/backup.py`. Snapshot now uses `VACUUM INTO`, then checks `PRAGMA integrity_check` and foreign keys on backup/restore. **The archive is not encrypted**; stdlib SQLite/gzip/SHA-256 is not authenticated encryption. Use BitLocker or an encrypted backup destination until an approved encryption/key-management solution is configured. |
| CSP / CDN | PARTIAL | PARTIAL | External html5-qrcode remains pinned with Subresource Integrity in all four theme pages to preserve QR scanning. A self-hosted vendor copy was not added. |
| Role matrix | PARTIAL | FIXED | `tests/test_role_matrix.py::test_every_declared_route_enforces_its_access_class` runs Guest / FrontDesk / Manager / Admin against every declared API route (51 routes at build time) and checks access-gate outcomes. |
| Concurrency | PARTIAL | FIXED | `tests/test_bookings.py::test_ten_concurrent_bookings_for_one_room_create_exactly_one_confirmed_stay`. Ten concurrent attempts for one room produce exactly one confirmed reservation. |
| UI / music / i18n regression | FIXED | FIXED | `tests/test_api.py` frontend assertions, `tests/test_music_player.py`, `tests/test_production_hardening.py`. No style, player/visualizer, or translation source was intentionally modified; only CSRF meta tags were added to the relevant HTML shells. |

## Verification results

- Baseline suite before fixes: **171 passed, 81 subtests passed**.
- Final suite after fixes: **207 passed, 81 subtests passed** (`pytest -q`).
- `python -m py_compile backend/*.py tools/*.py tests/*.py`: passed.
- `bandit -r backend/`, `pip-audit`, and `trufflehog filesystem . --only-verified`: each was invoked and exited 127 (`command not found`) because all three executables are absent. Do not interpret the release ZIP as having zero verified secret findings until TruffleHog has been run by you or CI. The included build script supports `--require-trufflehog` and refuses to build when the scanner is absent or reports findings.

## Git commits and history

The supplied `hotel_booking_product.zip` is a source archive with no `.git` folder. It also has no `migrations/` directory. Therefore I could not create verifiable commits on the original branch, inspect existing history, or claim an upstream commit was made. Suggested separate commit sequence for application on the actual Git checkout:

1. `fix(csrf): validate session tokens and origin on mutating requests`
2. `fix(auth): add scope-ip lockout and trusted proxy handling`
3. `fix(admin): guard is_admin changes with database authorization context`
4. `fix(bookings): enforce transactional maintenance availability`
5. `fix(reservations): add staff-only audited early checkout`
6. `fix(pricing): recalculate active add-ons and append cancellation adjustments`
7. `fix(payments): revalidate pending holds before confirmation`
8. `fix(reservations): classify overdue unchecked-in stays as no-show`
9. `fix(audit): consolidate immutable audit_events storage`
10. `fix(time): centralize UTC and hotel timezone conversion`
11. `fix(api): validate booking ranges, room IDs and add-on payloads`
12. `fix(audit): add actor and action indexes`
13. `fix(backups): create WAL-aware verified VACUUM INTO snapshots`
14. `test(security): cover role matrix and booking concurrency`

Do not create a false history from this ZIP. Import these file changes into the real checkout and commit one logical patch at a time.

## Manual actions required before production

1. **Rotate secrets:** change the administrator password and all seeded staff passwords; replace `app_secrets.pass_secret` (the QR pass signing key); rotate any separate QR signing key if configured; rotate SMTP credentials; replace any secret found in the excluded `passwords.txt`, `.env*`, local DB, or backup files. Revoke all guest sessions (`DELETE FROM guest_sessions`) and preferably staff sessions (`DELETE FROM sessions`) after key/password rotation. Existing QR passes will become invalid when the signing key changes.
2. **Purge Git history yourself** on the real repository after rotating secrets and coordinating with collaborators. Install `git-filter-repo`, then run from a fresh clone:

   ```bash
   python -m pip install git-filter-repo
   git filter-repo --force \
     --path passwords.txt \
     --path .env \
     --path-glob '.env.*' \
     --path data/ \
     --path backups/ \
     --invert-paths
   git push --force --all
   git push --force --tags
   ```

   Also scan the remaining history for secret values copied into other filenames; add those paths to the filter command. Collaborators must discard old clones and re-clone. GitHub caches/forks and pull-request refs may require separate owner action.
3. **Windows NTFS ACL:** restrict `data` and backup directories to the application service account, SYSTEM and Administrators; replace the placeholder service account with the real account used by the scheduled task:

   ```powershell
   icacls "C:\hotel_booking_product\data" /inheritance:r /grant:r "DOMAIN\hotel-svc:(OI)(CI)M" "SYSTEM:(OI)(CI)F" "BUILTIN\Administrators:(OI)(CI)F" /T
   icacls "D:\hotel_backups" /inheritance:r /grant:r "DOMAIN\hotel-svc:(OI)(CI)M" "SYSTEM:(OI)(CI)F" "BUILTIN\Administrators:(OI)(CI)F" /T
   ```
4. **SMTP:** set `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` and `SMTP_FROM` as protected service environment variables. The application has a built-in outbox drain in its maintenance worker; verify SMTP delivery and failure behavior in production.
5. **Scheduling:** the server starts a maintenance thread itself; the supplied `tools/sweep_departures.py` is an optional one-shot job for cron/Task Scheduler. Schedule backups daily, for example Windows Task Scheduler calling `python tools/backup.py --dir D:\hotel_backups --keep 30`. Backups must be on encrypted storage (BitLocker or an encrypted share) until application-level authenticated encryption/key management is implemented.
6. **Security tools:** install Bandit, pip-audit and TruffleHog in CI or on the release machine. Run `bandit -r backend/`, `pip-audit`, and `trufflehog filesystem . --only-verified`; then rebuild using `python tools/build_release_zip.py --require-trufflehog`.
7. **Remaining engineering work:** complete a fully reconciled integer-tiyn shadow migration and a proper UTC storage migration only with an approved historical-time interpretation and rollback plan. Do not deploy assuming those two are complete.

## Deliberately not changed

- Integer-tiyn migration (3.3): deferred because a partial schema migration would corrupt or desynchronize money across payments, reservations, add-ons, refunds and reporting.
- Full UTC storage migration (3.2): deferred beyond the new helpers and clock centralization because current persisted naive strings do not carry a reliable timezone marker.
- Application-level backup encryption (4.5): deferred because the project has no authenticated encryption/key-management dependency; gzip and checksums are not encryption.
- A distinct email worker process/table rename (4.4): existing `emails` table already works as transactional outbox and in-process worker; renaming it would add migration risk without required runtime config.
- Vendor replacement for html5-qrcode CSP exception: retained pinned CDN + SRI to preserve QR scanning.
- Walk-in route: N/A; no existing walk-in flow was found, so no new feature was invented.
- Original Git commits and history purge: impossible from source ZIP without `.git`; no history rewrite or secret rotation was performed.
