# Hotel Booking System

**Lecture time:** Thursday, 08:00–11:00  
**Group number and name:** Group 14 — Hotel Booking System  
**Team number:** 14  
**Project name:** Hotel Booking System

## Team members and contributions

| Student ID | GitHub username | Contribution |
|---|---|---|
| 25B032104 | Levi23e | Frontend contributor: live available-rooms counter and per-category counts in `showResults()`; room-type filter (`state.roomTypeFilter`) for All / Standard / Deluxe / Suite / President; automatic filter reset in `doSearch()`; post-booking count recalculation; CSS for `.availability-summary` and `.room-filter`; KZ/RU/EN i18n UI updates; business analysis and RBAC security verification. |
| 24B030184 | Al1sh1 | Database security and optimization: reviewed database structure, access control and protection tests; added composite index on `reservations(status, check_in, check_out)` in `database_optimization/optimization.sql`; used `ANALYZE` and `EXPLAIN QUERY PLAN` to compare query plans; verified overlap triggers `no_double_booking_insert` and `no_double_booking_update` in `backend/schema.sql`; concurrency test for 10 simultaneous booking attempts. |
| 24B032188 | MidNaiT02 | Project integration lead: repository setup, backend/server integration, schema and booking workflow integration, security/RBAC integration, documentation, seed/demo setup, and final integration. Confirm exact scope against this member’s commits and individual report before submission. |

The contribution statements above distinguish documented project-owner work from work that still needs member-level confirmation. Do not attribute Claude/ChatGPT-generated work to a student unless that student personally implemented, reviewed, or integrated it. Each student must commit and push using their own GitHub account; do not share accounts or create commits under another student's identity.

---

## What the system does

The Hotel Booking System is a web-based information system for a single hotel. Guests can search
room availability, register or sign in, make reservations, review their own bookings, and submit
reviews after eligible stays. Front-desk staff manage reservations, arrivals, departures, rooms,
housekeeping, maintenance tickets, and check-in passes. Managers view reports and pricing tools.
Administrators manage user access and inspect the system activity log.

The system's main business rule is to prevent two confirmed reservations from occupying the same
room over overlapping dates. The backend checks availability inside database transactions, and
SQLite triggers provide a second integrity check.

## Four demo components

| Required demo component | Current status | Evidence in the system |
|---|---|---|
| **5+ system functions** | **Implemented** | Room search, booking, guest accounts, reservation management, payments simulation, cancellation/refunds, check-in/out, housekeeping, maintenance, loyalty, reviews, reporting, music player and QR pass workflow. |
| **Multi-language interface** | **Implemented** | Kazakh (KZ), Russian (RU), and English (EN) language selector and shared translation dictionary. |
| **Search** | **Implemented** | Room availability search by check-in/check-out dates and guest count, room-type filters, and flexible-date alternatives. |
| **Admin panel** | **Implemented** | Admin-only user management (guest/staff search, role changes, activation/deactivation, administrator password reset) and protected Syslog search/filter/CSV export. |

The four visual styles are **Cyberpunk / NEON OASIS**, **GTA VI Style / THE MARISOL**, **Official &
Premium**, and **Daltonism-safe / High Accessibility**. They use the same application API and data.
The music player and visualizers are shared across the styles. The interface respects reduced-motion
settings and uses text/icon cues in addition to color in the accessibility style.

## Main functions

### Guest functions

- Register, sign in, sign out, and manage an account profile and password.
- Search rooms by dates and guest capacity; filter by Standard, Deluxe, Suite, and President room
  types; compare flexible-date options.
- Book a room while signed in, see the reservation in **My reservations**, and view the check-in QR
  pass.
- Cancel an eligible reservation using the configured date-based refund policy.
- Submit a review for an eligible completed stay.
- Select Kazakh, Russian, or English and choose one of the four visual styles.

### Front-desk functions

- View and filter reservations, calendar, floor map, and room status.
- Look up a reservation using the QR pass or reservation number and perform check-in/check-out.
- Update housekeeping state and manage maintenance tickets.
- Update reservation details and add-ons; view guest reviews and loyalty summaries.
- Review and resend recorded email messages where available.

### Manager functions

- View occupancy, revenue, cancellation and operational dashboard figures.
- Review price suggestions and update room-type prices for future bookings.
- Export reservation data to CSV.

### Administrator functions

- Search guest and staff accounts.
- Change staff role, activate/deactivate supported accounts, and initiate staff password resets.
- Search/filter the append-only Syslog and export matching events to CSV.
- Admin functions are enforced by backend route authorization, not only by frontend navigation.

## How to run it

### Requirements

- Python 3.9 or newer.
- No frontend build tool is required.
- Waitress is installed from `requirements.txt` for production mode. Development mode uses Python's
  standard-library WSGI server.
- Optional: Node.js 18+ for the browser-style UI tests.

### 1. Create a local environment file

**Windows PowerShell:**

```powershell
Copy-Item .env.example .env
```

**macOS / Linux:**

```bash
cp .env.example .env
```

Edit `.env` and set two different, strong values for `FRONTDESK_PASSWORD` and `MANAGER_PASSWORD`.
Use at least 12 characters, preferably generated randomly. Optional `DEMO_*_PASSWORD` values
activate logins for the four sample loyalty profiles. SMTP settings are optional for local
operation but are required for actual email delivery and guest password-recovery email.

The application reads `.env` at startup. `.env` is ignored by Git; `.env.example` contains only
configuration names and non-secret placeholders. Never commit the edited `.env` file.

### 2. Install Python dependencies

```bash
python -m venv .venv
```

Activate the virtual environment, then run:

```bash
python -m pip install -r requirements.txt
```

### 3. Start the application

```bash
python run.py
```

Open <http://127.0.0.1:8000> in a browser. The first development start creates a local SQLite
database under `data/` and generates fictional demo inventory/reservation data. That database is
local runtime data and is not part of the source release ZIP.

Useful alternatives:

```bash
python run.py --reset                 # delete and recreate the local database
python run.py --reset --empty         # create rooms/staff only, without demo reservations
python run.py --reset --records 1000  # create a smaller demo dataset
python run.py --add-records 5000      # add more fictional historical reservations
```

**Warning:** `--reset` deletes the existing local database. Back it up first if it contains data you
need.

### Production mode

Set `APP_ENV=production`, `COOKIE_SECURE=1`, and unique staff passwords in the deployment
environment. Install the dependencies, place the app behind HTTPS, and configure `TRUSTED_PROXIES`
only with the addresses of proxies you control. Follow [DEPLOYMENT.md](DEPLOYMENT.md). Do not use a
development database or demo logins in production.

## Source code and project structure

```text
.
├── README.md
├── AI_USAGE.md
├── .env.example
├── .gitignore
├── run.py
├── requirements.txt
├── backend/                 # Python API, authorization, services, DB, schema
├── frontend/                # HTML, CSS themes, JS app, i18n, music and visualizers
├── src/                     # compatibility launcher and source-root index
├── seed/                    # demo seed documentation and inventory reference CSV
├── docs/                    # project analysis and Mermaid diagrams
├── tests/                   # Python tests and browser-style UI tests
└── tools/                   # admin, database, backup, measurement and release utilities
```

The codebase originally uses `backend/` and `frontend/` as its canonical import/static roots.
They are retained to preserve working imports, API paths, asset paths, and test assumptions.
`src/main.py` is a compatibility launcher for the existing root `run.py`; `src/` does not keep a
second, diverging copy of the application code. To start through the `src/` entry point, run
`python src/main.py`. See [src/README.md](src/README.md) and [docs/README.md](docs/README.md).

## Aim, analysis and diagrams

The project aim and measurable objectives are in [docs/aim-and-objectives.md](docs/aim-and-objectives.md).
The documentation folder also contains:

- [Competitor analysis](docs/competitor-analysis.md)
- [SWOT analysis](docs/swot-analysis.md)
- [Use-case diagram](docs/use-case-diagram.md)
- [ER diagram](docs/er-diagram.md)
- [Architecture and technologies diagram](docs/architecture-and-technologies.md)

All diagrams are written in Mermaid so they can be reviewed and edited as text and rendered in
GitHub Markdown.

## Demo data

Demo data is generated locally by `backend/schema.sql`, `backend/db.py`, `backend/features.py`, and
`backend/enhancements.py`. No live `.db` file is committed. Room-type reference values are in
[`seed/room_inventory.csv`](seed/room_inventory.csv); the authoritative initial room schema is
`backend/schema.sql`. See [seed/README.md](seed/README.md) for the seed process.

## Tests and verification

Run the backend/API/security suite:

```bash
pytest -q
```

The current verified result for this submission update is **207 passed, 81 subtests passed**.
Python source compilation was also checked. Browser-style UI tests are under `tests/ui/`; install
Node.js dependencies there and set the same local staff password environment variables used by
the running server before running the UI tests. These browser tests were not run as part of the
current documentation/package update.

## Important limitations

- Payment processing is simulated. The application does not connect to a bank, payment gateway,
  or acquiring service and does not collect card numbers.
- No OTA/channel-manager integration or multi-property deployment is included.
- SQLite is suitable for a small single-hotel demonstration, not a horizontally scaled deployment.
- Email delivery requires SMTP configuration; production deployment needs monitoring and a clear
  retention policy for guest data and Syslog.
- The UI is not a substitute for a formal accessibility certification or a full browser/device QA
  cycle.

## Security and repository hygiene

- No passwords, API keys, local database files, or backups should be committed.
- Keep `.env`, `passwords.txt`, `data/`, and `backups/` out of Git. The provided `.gitignore` does so.
- Set unique staff passwords locally; optional demo guest passwords are also supplied only through
  ignored `.env` configuration.
- Use HTTPS in production, enable Secure cookies, restrict database/backup access, and rotate any
  credential that was ever committed in the repository's history.
- Each student must commit and push from their own GitHub account so individual contributions are
  accurately represented.
- The demo credentials that previously appeared in this repository are treated as compromised. They have been removed from the current tree and replaced with placeholders. Git history still contains the old values; they are demo-only strings and must never be reused. For any real deployment, rotate all credentials and, if the repository were ever to hold real secrets, rewrite history with git filter-repo.
- ## Security notes

- **Demo credentials are not secrets.** Accounts documented in
  `DEMO_CLIENT_ACCOUNTS.md` are for local demonstration only. Their passwords
  are supplied through `.env`, which is git-ignored. Any credentials that were
  ever committed publicly must be treated as compromised and rotated before
  non-local use.
- **Production mode.** Set `APP_ENV=production`, `COOKIE_SECURE=1`, and provide
  strong `FRONTDESK_PASSWORD` / `MANAGER_PASSWORD` values (≥12 characters).
  Run `python tools/create_admin.py` to create the first admin interactively.
- **No secrets in the tree.** `.env`, `passwords.txt`, database files, and key
  material are excluded by `.gitignore`. `.env.example` contains placeholders
  only.
- **Secret management.** For real deployments, inject secrets via the platform
  (environment variables, a vault, or a managed secret store) rather than a
  checked-in file.

## Repository structure and the `src/` launcher

-This repository keeps the required `src/` folder as a **compatibility launcher**, not as the main application folder. The launcher points to the real entry point so that the project can still be started from the expected `src/` location, while the real application code stays separated into backend, frontend, tests, seed data, and documentation.
## AI usage

See [AI_USAGE.md](AI_USAGE.md) for the tools used, their scope, and how their output was checked.
