# Architecture and technologies

## Architecture diagram

The application is a same-origin web system. The browser loads one of four presentation entry
points, while all styles share the same JavaScript application and JSON API. The backend contains
the authorization and business rules; SQLite is the source of persistent hotel data.

```mermaid
flowchart TB
  subgraph Browser[Guest and staff web browser]
    direction TB
    G[Guest / Front desk / Manager / Admin]
    P1[Cyberpunk page /]
    P2[GTA VI page /gta-vi]
    P3[Official page /official]
    P4[Accessible page /daltonism]
    JS[Shared vanilla JS app and API helper]
    I18N[KZ / RU / EN translations]
    THEMES[Theme CSS and page assets]
    MUSIC[Local music player, Web Audio visualizers]
    G --> P1
    G --> P2
    G --> P3
    G --> P4
    P1 --> JS
    P2 --> JS
    P3 --> JS
    P4 --> JS
    JS --- I18N
    JS --- THEMES
    JS --- MUSIC
  end

  subgraph Backend[Python backend process]
    direction TB
    HTTP["WSGI HTTP server<br/>Threaded dev server / Waitress in production"]
    ROUTES[JSON API route dispatcher]
    AUTH["Security and session layer<br/>password hashes · CSRF · Origin · rate limits · roles"]
    SERVICES[Booking and room availability services]
    OPS["Hotel features<br/>check-in/out · housekeeping · maintenance · loyalty · reviews"]
    ADMIN["Manager and Admin services<br/>dashboard · exports · user admin · Syslog"]
    TIME[Time and scheduled maintenance helpers]
    HTTP --> ROUTES
    ROUTES --> AUTH
    ROUTES --> SERVICES
    ROUTES --> OPS
    ROUTES --> ADMIN
    ROUTES --> TIME
  end

  DB[("SQLite database<br/>WAL · foreign keys · constraints · triggers")]
  SMTP[Configured SMTP server\noptional email delivery]
  WORKER[In-process background maintenance loop\nreservation sweep · payment hold expiry · pending email delivery]
  QR[QR pass HMAC signing and local QR rendering]

  JS <-->|"same-origin JSON over HTTP(S)<br/>HttpOnly session cookies + CSRF header"| HTTP
  SERVICES <--> DB
  AUTH <--> DB
  OPS <--> DB
  ADMIN <--> DB
  TIME <--> DB
  WORKER --> DB
  WORKER --> SMTP
  SERVICES --> QR
```

## Request and data flow

1. A browser page loads static HTML/CSS/JavaScript from the same application origin. The four
   visual styles are presentation layers, not separate backends or databases.
2. The shared JavaScript client sends JSON requests to `/api/...`. The browser stores staff and
   guest sessions in separate HttpOnly cookies; state-changing requests include a CSRF token.
3. The WSGI server dispatches the request to a route with an explicit access class (`public`,
   `guest`, `staff`, `manager`, `admin`, or authenticated user). Authorization is checked server-side.
4. Booking functions validate dates, guest capacity, maintenance, and room conflicts. Writes use
   SQLite transactions, and database triggers provide a final no-overlap safeguard.
5. The database stores guests, accounts, reservations, payments/payment intents, room operations,
   emails, reviews, revenue details, and audit events.
6. A background thread periodically completes past reservations, sweeps departures, expires
   enabled payment holds, and processes pending email records. SMTP is used only when configured.
7. QR passes are signed using a per-database secret; the browser can display a QR image and staff
   can scan/lookup it during check-in.

## Technology stack

| Layer | Technology | How it is used |
|---|---|---|
| Browser UI | HTML5, CSS3, vanilla JavaScript | Single-page application with four style entry points; no frontend build step. |
| Localization | JavaScript translation dictionary | Kazakh, Russian, and English UI text and locale-aware formatting. |
| HTTP/API | Python WSGI (`wsgiref`) | JSON API and static file delivery; threaded server for local development. |
| Production HTTP | Waitress | Optional production WSGI server installed through `requirements.txt`; HTTPS should terminate at a trusted reverse proxy. |
| Business logic | Python standard library modules | Booking, refund calculations, maintenance, loyalty, reviews, QR, mail delivery, time helpers. |
| Database | SQLite | Persistent data, foreign keys, indexes, constraints, transactions, triggers, and WAL mode. |
| Authentication | PBKDF2-HMAC password hashing, hashed session tokens, cookies, CSRF and Origin validation | Staff and guest sessions are separate; permissions are enforced in API routes. |
| Email | Python `smtplib` | Optional SMTP delivery; email records can be simulated locally when SMTP is not configured. |
| Audio | Web Audio API | Local track playback, frequency/time-domain analysis, and visualizers. |
| Tests | Python `unittest`-compatible tests, `pytest`; Node.js + jsdom UI tests | Backend/API/security/data-integrity tests and browser-style UI checks. |
| Packaging | Python allowlist ZIP builder | Includes source/docs while excluding databases, local credentials, private materials, caches and Git metadata. |

## Deployment boundaries and limitations

- Development uses Python's standard-library WSGI server. Production mode requires Waitress and
  `COOKIE_SECURE=1`; put the service behind HTTPS and set `TRUSTED_PROXIES` only to actual trusted
  proxy addresses.
- SQLite is suitable for a small single-hotel demonstrator. A larger multi-instance installation
  should evaluate PostgreSQL and a separate job/worker architecture.
- The payment workflow is simulated. No real card processor, acquiring bank, or payment webhook is
  connected, and card numbers are not collected by this system.
- SMTP is optional. Configure it for password-recovery email and actual message delivery.
- The music player uses the local audio assets/catalog. Spotify embeds, where enabled, are external
  platform embeds and do not supply the local Web Audio visualizer signal.
