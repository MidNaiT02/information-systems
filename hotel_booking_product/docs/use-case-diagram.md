# Use-case diagram

The use-case diagram shows the main actions available to each application role. Access is enforced
by the backend route table; hiding a page in the browser is not the security boundary.

```mermaid
flowchart LR
    Guest([Guest])
    FrontDesk([Front desk])
    Manager([Manager])
    Admin([Administrator])

    subgraph HBS[Hotel Booking System]
      direction TB
      UC1([Register / sign in])
      UC2([Choose interface language and style])
      UC3([Search rooms and flexible dates])
      UC4([View room details and price])
      UC5([Book a room])
      UC6([View own reservations])
      UC7([Cancel eligible reservation])
      UC8([Submit a review])
      UC9([Manage own profile and password])
      UC10([View reservation calendar and floor map])
      UC11([Check in with QR pass or reservation number])
      UC12([Check out / early check out])
      UC13([Update housekeeping status])
      UC14([Create and update maintenance tickets])
      UC15([Manage reservations and add-ons])
      UC16([View dashboard and reports])
      UC17([Change room-type prices])
      UC18([Export reservation data])
      UC19([Manage guest and staff accounts])
      UC20([View and export Syslog])
      UC21([Review guest reviews and loyalty counts])
    end

    Guest --> UC1
    Guest --> UC2
    Guest --> UC3
    Guest --> UC4
    Guest --> UC5
    Guest --> UC6
    Guest --> UC7
    Guest --> UC8
    Guest --> UC9

    FrontDesk --> UC2
    FrontDesk --> UC9
    FrontDesk --> UC10
    FrontDesk --> UC11
    FrontDesk --> UC12
    FrontDesk --> UC13
    FrontDesk --> UC14
    FrontDesk --> UC15
    FrontDesk --> UC21

    Manager --> UC10
    Manager --> UC11
    Manager --> UC12
    Manager --> UC13
    Manager --> UC14
    Manager --> UC15
    Manager --> UC16
    Manager --> UC17
    Manager --> UC18
    Manager --> UC21

    Admin --> UC19
    Admin --> UC20
    Admin --> UC9
```

## Role summary

- **Guest:** searches and books rooms, manages their own profile and reservations, cancels within
  the applicable refund policy, and reviews eligible completed stays.
- **Front desk:** manages reservations, arrivals/departures, QR pass lookup, floor map, housekeeping,
  maintenance tickets, add-ons, loyalty summaries, and guest reviews.
- **Manager:** has front-desk capabilities plus dashboard/reporting, price management, and CSV
  reservation export.
- **Administrator:** has account-management and Syslog access. In the current implementation,
  Admin is represented by a protected flag on a staff account; the legacy FrontDesk/Manager role
  field is retained for database compatibility.
