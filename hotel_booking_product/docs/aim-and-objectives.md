# Aim and objectives

## Aim

The aim of the Hotel Booking System is to provide one web-based information system for room
availability, guest reservations, front-desk operations, hotel administration, and basic
performance reporting. The main operational problem addressed is accidental double booking
caused by checking room availability manually or in separate records.

## Objectives

1. **Centralize room inventory.** Store room types, capacities, room numbers, floors, room status,
   and housekeeping state in one SQLite database.
2. **Make room search self-service.** Let guests search availability by check-in/check-out dates
   and guest count, filter by room type, and compare flexible-date options.
3. **Manage the reservation lifecycle.** Support authenticated guest booking and reservation
   history, eligible cancellation/refund calculations, staff reservation changes, check-in,
   check-out, and early check-out.
4. **Prevent conflicting bookings.** Check date overlaps inside transactions and enforce a
   database trigger that refuses overlapping confirmed stays for the same room.
5. **Support hotel operations.** Provide front-desk calendars, a floor map, housekeeping status,
   maintenance tickets, check-in QR passes, add-ons, and guest reviews.
6. **Provide role-based administration.** Separate Guest, FrontDesk, Manager, and Admin access;
   allow authorized administrators to manage accounts and inspect the append-only system log.
7. **Improve management decisions.** Provide occupancy/revenue/cancellation dashboard figures,
   price suggestions, reservation exports, and staff loyalty summaries.
8. **Make the interface accessible to its target audience.** Provide Kazakh, Russian, and English
   interface translations, four visual styles, reduced-motion support, and accessible status cues.
9. **Protect guest and staff data.** Use salted password hashes, hashed session identifiers,
   CSRF controls, rate limiting, role checks, security headers, audit events, and private local
   database files.
10. **Keep the prototype maintainable.** Use a small Python backend, SQLite, vanilla browser
    technologies, an explicit seed process, and automated tests without a frontend build step.

## Success criteria

The objectives can be demonstrated through the automated test suite and the four coursework demo
components listed in the root [README](../README.md): core system functions, multilingual interface,
room search, and administrator panel/system log. Real card processing, OTA/channel-manager
integration, and a production deployment are outside the current prototype scope.
