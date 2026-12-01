# ShuttleScope team checklist

Status as of November 30, 2026. Checked items are implemented; live Google integration still needs the setup and verification below.

## Implemented

- [x] Flask API and PostgreSQL database schema.
- [x] Docker setup and optional sample shuttle network.
- [x] Commuter dashboard with selectable pickup hubs and an interactive network map.
- [x] Shuttle schedules, ordered stops, capacity and assigned-rider counts.
- [x] Last-reported shuttle positions on the map.
- [x] Nearest-hub lookup using browser location or manual coordinates.
- [x] Directions form with a starting address and Walk, Bike, Transit and Drive modes.
- [x] Directions travel time, distance, instructions, warnings and Google Maps navigation link.
- [x] One Google dashboard map for the network, lookup locations, directions and commute previews, plus a Google admin location picker; separate restricted browser key.
- [x] Directions validation, loading, empty-route, error and retry states; stale requests cancelled on input/hub changes.
- [x] Automated checks for maps, directions, and the user model (Google requests mocked).
- [x] User model with employee-role default and salted password hashing/verification.
- [x] Employee signup, email/password login, logout and signed-in header.
- [x] Additive email migration, unique normalized emails, CSRF protection and login/signup rate limits.
- [x] SQLAlchemy models (`Company`, `Shuttle`, `PickupLocation`, `ShuttleRoute`, `RouteStop`, `Employee`, `User` with `DRIVER` role), explicit ORM relationships with `selectinload`/`joinedload`, and repository layer.
- [x] Migration `003_core_enhancements.sql` for singleton `company` (`id=1`), `DRIVER` role, home coordinates, `last_updated_at`, active flags, and route destinations/stop times.
- [x] Role-based authorization decorators (`@login_required`, `@roles_required`) and Admin Portal (`/admin`, `/api/admin/*`) for company destination, fleet/driver assignment, shuttle GPS updates, pickup hubs, routes/stops, employee assignments, and monitoring.
- [x] Employee Portal (`/api/employee/*`) for saving/geocoding home address, viewing assigned hub/route, and discovering nearby configured pickup locations.
- [x] Multimodal commute planner (`POST /api/commute/plan`) with transit/BART adapters, composite legs, schedule/transfer matching, and ranking strategies (`fastest`, `fewest_transfers`, `least_walking`).

## Implemented backend features still needing dashboard controls

- [ ] Connect shuttle ETA endpoint to the dashboard. ETA currently uses a stored position.
- [ ] Add nearby parking, transit, cafe and restaurant results.
- [ ] Add scheduled versus optimized route comparison.

## Setup and verification still needed

- [ ] Each teammate: apply migrations `002_user_email.sql` and `003_core_enhancements.sql`, set private `SESSION_SECRET` in ignored `.env.local`, then rebuild/recreate the API.
- [ ] Before public deployment: HTTPS/secure cookies and shared rate-limit storage.

- [x] Server Routes/Places key configured and address/directions requests verified on Pradeep’s Mac.
- [x] Separate browser-restricted Maps JavaScript key configured on Pradeep’s Mac.
- [x] Real address lookup, directions, times, instructions and Google map rendering verified with Google enabled.
- [ ] Each teammate: configure local Google keys (or project-approved development keys) and appropriate IP/referrer restrictions.
- [ ] Update Jenkins to run application tests; its current job checks the README and archives source.
- [ ] Provide public deployment, provider-required terms/privacy pages, and production configuration if deploying publicly.

## Features not implemented

- [ ] Email verification, password reset and revocable server-side sessions for account recovery/all-device logout.
- [ ] Admin UI/endpoint to promote or provision admin accounts (initial admin still provisioned in DB).
- [ ] Live GTFS/BART schedule verification with a configured `BART_API_KEY` and `GOOGLE_MAPS_API_KEY`.
- [x] Mocked UI regression tests for the Google admin location picker and employee commute map preview; broader portal workflows still need browser verification.
- [ ] Migrate the teammate’s optional legacy address autocomplete to Places Autocomplete (New) before enabling it for new Google projects. Typed addresses and server-side lookup work now.

Available seats currently means shuttle capacity minus assigned employees. It is not a reservation guarantee. Schedule times do not yet define operating dates or a service calendar.
