# AI usage declaration

This project used ChatGPT (OpenAI) and Claude (Anthropic) as development and documentation assistants. The descriptions below are based on the team's supplied development notes and the project work discussed during preparation. They describe reported areas of assistance; they are not a substitute for Git commit attribution or line-by-line authorship evidence. Human team members are responsible for reviewing, testing, integrating, and explaining the submitted result.

## ChatGPT (OpenAI)

The supplied contribution report attributes the following work to ChatGPT/GPT across the project's development iterations:

- Backend and security assistance: guest-account security, separate guest/staff session handling, password and session-token hashing, CSRF protection, login rate limiting, reservation ownership checks, QR check-in improvements, password workflows, database migrations, booking-capacity validation, and admin authorization.
- Account and loyalty interface work: registration/login and account pages, profile/password controls, booking history, loyalty progress/discount display, and My Reservations integration.
- Visual and interaction work: integration and refinement of the four themes (Cyberpunk, GTA VI / The Marisol, Official & Premium, and Daltonism/accessibility), style switching, transitions, responsive styling, and reduced-motion behavior.
- Music and audio-reactive interface: floating player, local audio playback, track controls, shuffle/repeat/volume/seeking, Media Session and Spotify embed integration, audio analysis, beat response, particles, and music-synchronized soundwaves/visuals.
- Administration and observability: Admin Users functionality and Syslog/audit interface, including search/filtering and CSV export.
- Current submission preparation: security-audit planning and fixes, regression tests, README and coursework documentation, and Mermaid use-case, ER, and architecture diagrams.

The current security-remediation work was applied to the existing codebase rather than replacing the application. The tests run for that remediation/submission snapshot reported 207 passed and 81 subtests passed. The test result does not certify browser QA or external security scanners.

## Claude (Anthropic)

The supplied development notes specifically describe Claude's reported work in these areas:

- Core hotel-booking implementation: Python backend using SQLite and a JSON API; room availability search; transactional reservation creation; double-booking protection and database triggers; reservation management; manager reporting; payment records/rollback; demo data; backup/restore tools; health checks; and search-performance measurement.
- Guest identity and account workflows: registration and six-digit email verification; login/logout and remember-me sessions; separate guest authentication cookies; password hashing and hashed session tokens; rate limiting; profile/password changes; My Bookings; reservation ownership; guest cancellation; and account-related API routes/tests.
- Guest-facing account pages: sign-in, registration, My Account, booking history, loyalty information, cancellation/refund display, review submission, claiming earlier reservations, password changes, and account navigation.
- Theme framework: the four visual themes, saved theme preference, page/tab/dialog transitions, and reduced-motion support.
- Loyalty demo enhancements in one reported iteration: four tier-based demo guest profiles, completed-stay-based tier calculation, login response integration, a demo-client endpoint, and additional backend tests.

The notes also describe experimental work that was not included in the relevant delivered ZIP at the time: guest-capacity/anti-spam prototypes, hashed identity-document storage, keycards and a door-lock simulator, card reissue, two-factor authentication/recovery codes, a room-by-day calendar, guest anonymisation, a real-server booking race test, and a GitHub Actions workflow. These must not be presented as completed features of this submission unless the team verifies that they have since been merged and tested.

## Human team contributions

The team supplied the project idea and coursework requirements, defined the hotel workflows and feature scope, selected and refined the visual directions, supplied playlist/audio references and project assets, chose which implementations to integrate, and remains responsible for final review, testing, deployment, and the live demonstration. The README identifies the student members and their GitHub accounts. Individual module ownership should be confirmed against each member's own commits before final submission.

## Verification and limitations

- The reported current Python test result for this package preparation was **207 passed, 81 subtests passed**.
- Python compilation and JavaScript syntax checks were run during package preparation.
- Browser-based UI tests were not run in the final documentation/package update.
- Bandit, pip-audit, and TruffleHog were not available in the environment used for the last package build; therefore no zero-finding security-scan claim is made.
- The application simulates payments; it is not connected to a real payment gateway.
- SMTP delivery, production scheduling, and external infrastructure must be configured by the deploying team.
- Historical notes identify work by AI tool inconsistently across project iterations. When exact Claude-vs-ChatGPT authorship cannot be proven from the available source history, this declaration describes it as reported assistance, not independently verified authorship.

## Academic integrity

AI use must be disclosed according to the course policy. Every team member should understand and be able to explain the code and documentation they submit. AI output must be reviewed and verified by the team; students must not claim AI-generated work as independently authored without the review/integration disclosure required by their institution.
