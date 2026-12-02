# Security and reliability upgrade

This upgrade adds backward-compatible SQLite migrations. Existing reservation and guest records are retained when the application starts against the existing `data/hotel.db`.

## Important: protect the old database

The source archive previously contained a live SQLite database and `passwords.txt`. The release archive deliberately excludes both. Keep your existing `data/hotel.db` in a safe backup, then copy it into the upgraded project's `data/` folder before starting the application. Do not publish that database or commit it to Git: it contains personal guest information and session data. Treat the credentials in the old `passwords.txt` and any seeded demo credentials as compromised; rotate staff passwords and invalidate old sessions before deployment.

## Database upgrade

On startup, the application adds the following columns/tables without deleting existing reservation history:

- `reservations.payment_status`, `hold_expires_at`, and `no_show`
- `payment_intents` for pending payment holds
- `auth_rate_limits` for production login throttling
- indexes for reservation, maintenance, add-on, payment and audit lookups
- append-only triggers for both legacy `audit_log` and `audit_events`

The old database was copied and migrated during verification; SQLite `PRAGMA integrity_check` returned `ok`. On the first upgrade, the migration also revokes existing staff/guest sessions and rotates the QR signing secret once. Guests and staff will need to sign in again, and previously issued QR passes must be regenerated.

## Payment holds (optional)

The existing immediate-payment behavior remains the default for compatibility. To enable the new hold workflow, set:

```powershell
$env:ENABLE_PAYMENT_HOLDS="1"
$env:PAYMENT_HOLD_MINUTES="15"
```

A booking is held as `Pending`, does not receive a QR pass or confirmation email, and expires after the configured interval. A Front Desk or Manager must independently verify the payment (for example, at the terminal or against a bank transfer) and call the staff-only endpoint:

`POST /api/staff/reservations/{reservation_id}/payment-confirm`

This is a manual staff-confirmation workflow, not a payment-gateway integration. Do not expose a public payment-confirmation endpoint. Expiry and scheduled housekeeping/completion are processed by the background worker started by `run.py`.

## Production settings

Set `APP_ENV=production`, `COOKIE_SECURE=1`, unique `FRONTDESK_PASSWORD` and `MANAGER_PASSWORD`, and run behind HTTPS. Configure `TRUSTED_PROXIES` only with the exact proxy IP addresses that you control. Do not trust arbitrary `X-Forwarded-For` headers.

## Changes included

- Central CSRF middleware validates the session-bound `X-CSRF-Token` in constant time on every authenticated `POST`, `PUT`, `PATCH`, and `DELETE`; cross-site Fetch Metadata and mismatched Origin headers are rejected. Login/registration are pre-session endpoints and are protected by JSON-only requests plus origin metadata.
- Secure cookies and HSTS in production; production startup requires `COOKIE_SECURE=1`. HSTS is emitted on API and static responses only in production.
- CSP no longer permits Spotify as a script source. Spotify is embedded as a cross-origin iframe; the QR scanner library remains on cdnjs with a pinned SHA-512 Subresource Integrity hash and anonymous CORS.
- Login throttling keyed by normalized account and client IP, with a persistent SQLite store in production and cleanup of expired in-memory entries in development.
- Generic registration-conflict responses to reduce account enumeration.
- Maintenance-date enforcement during booking, modification and check-in; ticket creation rejects overlap with confirmed stays and no longer resets room status to Available.
- Guest cancellation and date changes are rejected after check-in; date changes retain the locked rate, loyalty discount and add-ons.
- No-shows are recorded separately (`no_show=1`) and never become completed loyalty stays; completed stays require a recorded check-in.
- Pending payment holds, staff-only payment confirmation, expiry and check-in gating (opt-in as above).
- Append-only audit triggers, database file mode `0600` on POSIX, additional indexes and grouped loyalty-count queries.
- Past-reservation completion and housekeeping sweeps run in a background worker rather than from GET page handlers.
- Maintenance ticket form now sends an explicit room number to avoid confusing room numbers with internal database IDs.

## Regression verification

Run from the project root:

```powershell
py -m pytest -q
```
