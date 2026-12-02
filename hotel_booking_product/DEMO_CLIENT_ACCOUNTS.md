# Demo client accounts (local demonstration only)

> ⚠️ **Security notice**
> This file documents the *structure* of the demo accounts only.
> Real passwords are **not** stored in this repository.
> Each developer sets their own local values in `.env` before seeding.
> Never reuse these accounts or values outside a local demo environment.

| Profile   | Email                     | Loyalty tier | Discount | Password source               |
|-----------|---------------------------|--------------|----------|-------------------------------|
| None      | demo.none@hotel.test      | —            | 0%       | `DEMO_NONE_PASSWORD` in `.env`     |
| Silver    | demo.silver@hotel.test    | Silver       | 5%       | `DEMO_SILVER_PASSWORD` in `.env`   |
| Gold      | demo.gold@hotel.test      | Gold         | 8%       | `DEMO_GOLD_PASSWORD` in `.env`     |
| Platinum  | demo.platinum@hotel.test  | Platinum     | 12%      | `DEMO_PLATINUM_PASSWORD` in `.env` |

## Local setup

1. Copy `.env.example` to `.env`.
2. Set `DEMO_*_PASSWORD` values to anything you like for local testing
   (minimum length still applies).
3. Run the seed step (see `seed/` and `README.md`).
4. Sign in with the emails above and the passwords you chose.

## Staff / admin accounts

- Front desk: `frontdesk@hotel.example` — password from `FRONTDESK_PASSWORD` in `.env`.
- Manager:    `manager@hotel.example`    — password from `MANAGER_PASSWORD` in `.env`.
- Admin:      create with `python tools/create_admin.py` (interactive prompt).

## If you previously used the old public demo passwords

They are considered **compromised** because they were committed to a public
repository. For any deployment beyond the local demo:

- Change every password listed above.
- Change any staff/admin password that reused those strings.
- Re-run `python tools/create_admin.py` if the admin password was reused.
