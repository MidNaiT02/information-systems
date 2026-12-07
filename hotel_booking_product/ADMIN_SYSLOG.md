# Administrator accounts and system activity log

This project adds a dedicated `Admin` capability alongside the existing `FrontDesk` and `Manager` roles.
An administrator can use all manager functions and also access **Admin Users** and **Syslog** in the Staff area.
Ordinary managers and front-desk staff cannot access either admin API or page.

## Create the first administrator

From the `hotel_booking_product` directory, run:

```powershell
py tools/create_admin.py
```

The script asks for a name, email, and password interactively. Password input is hidden and is never passed on the command line. Use a unique password of at least 10 characters containing letters and numbers.

- If the database already exists, the script uses it and runs the normal migration path when needed.
- If the database does not exist, it initialises a development database first.
- In production (`APP_ENV=production`), set unique `FRONTDESK_PASSWORD` and `MANAGER_PASSWORD` environment variables before first-time initialisation. The script rejects the published demo passwords and applies the same production account hardening as `run.py`.
- If the email belongs to an existing staff account, that account is promoted to Admin and its password is replaced. Any existing staff sessions for that account are revoked.
- An email already assigned to a guest account cannot be promoted to Admin.

Then start the app normally with `py run.py`, open the Staff sign-in page, and sign in using the administrator credentials. The Admin Users and Syslog tabs appear in the Staff area.

## Admin Users

The Admin Users page provides full account CRUD for staff and registered guests:

- **Create:** create a staff account (`FrontDesk`, `Manager`, or `Admin`) or a guest login account. Initial passwords are validated and stored only as PBKDF2 hashes.
- **Read:** search by name/email/phone, filter by role and status, and paginate the directory.
- **Update:** edit name, email, and phone; change staff roles; and reset another user's password.
- **Delete:** deactivate an account (soft delete) and revoke its active sessions. The account row and all booking/payment/audit history remain intact. Inactive accounts can be reactivated.

Safety controls:

- Users cannot change their own role, deactivate their own account, or use the admin password-reset function on their own account. They should use **Account → Change password** for their own password.
- The last active administrator cannot be demoted or deactivated.
- Deactivating/deleting an account revokes its active sessions. Changing a staff role also revokes that staff member's sessions; changing a login email revokes sessions so the new identity must authenticate again.
- The last active administrator cannot be demoted, deactivated, or deleted; an administrator cannot change their own role or delete their own account.
- Email addresses are unique across staff and guest accounts. Profile fields are validated server-side.
- Deletion is deliberately a soft delete: reservation, payment, review, and audit history is never cascade-deleted by Admin Users.
- Passwords, password hashes, salts, session tokens, and CSRF tokens are never returned by the directory API.
- Guest accounts remain `Guest`; the role selector applies to staff accounts only.

## Syslog / audit events

The Syslog tab records application API actions with a UTC timestamp, request ID, actor identity/type/role, action, HTTP method and route, resource type/ID where available, HTTP result, success/failure, remote IP, and user-agent. It supports text search, role/result/action/date filters, pagination, and CSV export (newest 5,000 matching rows).

The application deliberately does **not** write request bodies, passwords, cookies, session tokens, CSRF tokens, payment card details, or other authentication secrets into audit records. Failed sign-in attempts are attributed to the attempted email identifier, not a successful user session.

Routine `/api/health` and `/api/auth/me` polling requests are excluded to keep the log useful. Static asset requests and media byte-range requests are not audited; business and account actions performed through the JSON API are.

Audit rows are append-only through the application: SQLite triggers reject ordinary `UPDATE` and `DELETE` statements on `audit_events`, and there is no delete/edit API. This is an application-level safeguard, not cryptographic tamper-proof storage: a person with direct database-file/SQLite administrator access can still alter the database or remove triggers. For production, restrict filesystem access, back up the database, and consider forwarding events to a separately managed central log service.

The log includes personal data such as email, IP address, and user-agent. A real deployment should define access, retention, and privacy rules appropriate to its jurisdiction. CSV export is limited to 5,000 newest matching events and escapes formula-like cells.

## Database migration

The application adds the following columns to existing databases automatically: staff `is_admin`, `is_active`, `created_at`, `last_login_at`; guest_accounts `is_active`, `last_login_at`. It also creates `audit_events`, indexes, and append-only triggers. Existing Manager and FrontDesk accounts retain their current roles and are not automatically promoted to Admin.
