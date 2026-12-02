# Entity-relationship (ER) diagram

The ER diagram is based on the SQLite schema created by `backend/schema.sql` and the additive
schema setup in `backend/db.py`, `backend/features.py`, and `backend/enhancements.py`. It focuses
on business entities and the relationships that carry hotel data. Security support tables are
summarized separately below because some (for example audit events) intentionally have no
foreign key to a single actor table.

```mermaid
erDiagram
    ROOM_TYPES ||--o{ ROOMS : classifies
    ROOMS ||--o{ RESERVATIONS : assigned_to
    GUESTS ||--o{ RESERVATIONS : makes
    GUESTS ||--o| GUEST_ACCOUNTS : may_have
    GUEST_ACCOUNTS ||--o{ GUEST_SESSIONS : opens
    STAFF ||--o{ SESSIONS : opens
    RESERVATIONS ||--o{ PAYMENTS : has
    RESERVATIONS ||--o| PAYMENT_INTENTS : may_hold
    RESERVATIONS ||--o{ EMAILS : generates
    RESERVATIONS ||--o{ RESERVATION_ADDONS : includes
    RESERVATIONS ||--o| REVIEWS : may_receive
    RESERVATIONS ||--o{ REVENUE_LINES : records
    RESERVATIONS ||--o{ REVENUE_ADJUSTMENTS : adjusts
    ROOMS ||--o{ MAINTENANCE_TICKETS : has
    GUESTS ||--o| DEMO_LOYALTY_PROFILES : has_demo_tier

    ROOM_TYPES {
      int room_type_id PK
      string type_name UK
      int capacity
      real price_per_night
    }
    ROOMS {
      int room_id PK
      int room_type_id FK
      string room_number UK
      int floor
      string status
      string housekeeping
    }
    GUESTS {
      int guest_id PK
      string full_name
      string phone
      string email UK
    }
    GUEST_ACCOUNTS {
      int account_id PK
      int guest_id FK
      string salt
      string password_hash
      int is_active
    }
    GUEST_SESSIONS {
      string token_hash PK
      int account_id FK
      string csrf_token
      string expires_at
    }
    STAFF {
      int staff_id PK
      string full_name
      string role
      string email UK
      string password_hash
      int is_admin
      int is_active
    }
    SESSIONS {
      string token_hash PK
      int staff_id FK
      string csrf_token
      string expires_at
    }
    RESERVATIONS {
      int reservation_id PK
      int guest_id FK
      int room_id FK
      date check_in
      date check_out
      string status
      real total_price
      real nightly_rate
      int guest_count
      string payment_status
      string checked_in_at
      string checked_out_at
    }
    PAYMENTS {
      int payment_id PK
      int reservation_id FK
      real amount
      string payment_method
      date payment_date
      string status
    }
    PAYMENT_INTENTS {
      int intent_id PK
      int reservation_id FK
      real amount
      string status
      string expires_at
    }
    EMAILS {
      int email_id PK
      int reservation_id FK
      string to_email
      string subject
      string status
      string channel
    }
    RESERVATION_ADDONS {
      int reservation_id FK
      string addon_key
      int quantity
      real unit_price
      string cancelled_at
    }
    REVIEWS {
      int review_id PK
      int reservation_id FK
      int rating
      string comment
    }
    MAINTENANCE_TICKETS {
      int ticket_id PK
      int room_id FK
      string reason
      date start_date
      date expected_end_date
      string status
    }
    REVENUE_LINES {
      int line_id PK
      int reservation_id FK
      string category
      real amount
    }
    REVENUE_ADJUSTMENTS {
      int adjustment_id PK
      int reservation_id FK
      string category
      real amount
    }
    DEMO_LOYALTY_PROFILES {
      int guest_id PK
      int simulated_completed_stays
    }
```

## Relationship notes

- A room type classifies many physical rooms; a room can have many reservations over time, but the
  database trigger prevents overlapping confirmed stays for that room.
- A guest can make many reservations and may have one guest account. Guest sessions belong to that
  account, not to a staff user.
- Staff sessions are stored separately from guest sessions. The Admin flag is part of the staff row.
- A reservation can have several payment rows, email records, add-ons, revenue entries, and
  revenue adjustments. A reservation can have at most one payment intent and at most one review.
  `guest_accounts.guest_id` is unique, and `reservation_addons` uses a composite primary key of
  (`reservation_id`, `addon_key`).
- Maintenance tickets belong to a room and block the selected date interval while active.
- `audit_events` stores polymorphic actor information (`actor_type`, `actor_id`, `actor_role`)
  rather than a foreign key because actors can be staff, guests, or anonymous requests.

## Supporting tables not drawn as business entities

`app_secrets` stores per-database application signing secrets; `app_context` is a one-row guard for
administrator privilege changes; `security_migrations` records applied schema/security upgrades;
`auth_rate_limits` and `auth_rate_limits_ip` persist authentication rate-limit counters;
`pending_guest_registrations` and `guest_password_resets` hold short-lived verification/reset state.
`audit_events` stores the append-only operational audit trail. The legacy `audit_log` name is
retained as a compatibility view over `audit_events`.
