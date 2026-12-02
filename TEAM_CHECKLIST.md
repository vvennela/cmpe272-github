# ShuttleScope team checklist

Status as of November 30, 2026. Checked items are implemented; live Google integration still needs the setup and verification below.

## Employer fleet planning

The Admin portal's Fleet planning section compares morning services for a selected employee roster, fleet, office destination, and arrival deadlines. Pickups use active configured hubs. Walking and driving durations use the project's distance estimates, including a 1.25 distance multiplier. The planner reserves time between known trip endpoints and assumes the shuttle is staged at the first pickup when no preceding terminal is known. Each candidate uses at most one new trip per selected vehicle. Metrics cover the passenger trips, excluding repositioning.

Publishing creates the selected routes and stop times, replaces assignments for the selected employees, and clears their assignments if the chosen option lists them as unserved. Other employees retain their assignments. Retrying the same publication returns its original receipt.

To run the fleet acceptance suite, install `backend/requirements.txt` and Python Playwright, install Chromium with `python -m playwright install chromium`, and set `FLEET_TEST_DATABASE_URL` to a PostgreSQL test database where the test user can create schemas. Run `python -m unittest discover -s tests -p 'test_fleet*.py' -v`. Each test creates and removes its own schema. An existing Chromium executable can be selected with `FLEET_CHROMIUM_EXECUTABLE`.

## Shuttle tracking

- An authenticated vehicle feed sends trip starts, timestamped position fixes, and trip stops to `POST /api/admin/shuttles/<id>/position`. A driver account can report an assigned run. The class demo advances its rider’s shuttle automatically.
- Riders select a pickup hub to see its shuttle arrivals. The map checks positions every 10 seconds. A fix is stale after two minutes. A stale or unavailable fix has no arrival estimate.
- Arrival estimates include the remaining scheduled stops, boarding time and scheduled departure holds. If Google Routes is unavailable, the dashboard labels the distance estimate.
- Run `python tests/test_shuttle_tracking_browser.py` with the PostgreSQL and Chromium setup below. Set `TRACKING_DEPLOY_BASE_URL` to also check a running deployment with an active route.

## Database setup

Docker Compose and the deployment start script initialize fresh databases with `database/schema.sql` and `database/migrations/009_shuttle_utilization.sql`. The latter installs the daily seat-history table and its change triggers. When upgrading an existing development Compose database already on migration 008, run the following command once from the repository root. It preserves existing schedules and starts recording with the current assignments.

```sh
docker compose exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 --single-transaction -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < database/migrations/009_shuttle_utilization.sql
```

For an older database, apply its missing migrations in numeric order first. The production start script checks for the fleet, seat limit, tracking and employee office schema changes and installs 009 when needed.

## Rider directions checks

Install the backend requirements and Python Playwright, then run `python -m playwright install chromium`. Set `FLEET_TEST_DATABASE_URL` to a PostgreSQL database where the test user can create schemas.

- Run `python tests/run_rider_dry_run.py` for address lookup, all four travel modes, map drawing, transit transfers, and provider outages. It uses local Google and agency fixtures and fails if a required check skips.
- For current agency schedules, set `RIDER_LIVE_BART=1` and `RIDER_LIVE_VTA=1` and run `python -m unittest discover -s tests -v`.
- For live Google verification, configure the server and browser keys on the test deployment, set the server key in the test environment, and run the same suite with `RIDER_DEPLOY_BASE_URL` and `RIDER_LIVE_GOOGLE=1`. The browser test uses the example pickup network by default.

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

- [x] Nearby parking, transit, cafe and restaurant results on the rider dashboard.

- [ ] Add scheduled versus optimized route comparison.

## Setup and verification still needed

- [ ] Each teammate: apply any missing migrations (see Database setup), set private `SESSION_SECRET` in ignored `.env.local`, then rebuild/recreate the API.
- [ ] Before public deployment: HTTPS/secure cookies and shared rate-limit storage.

- [x] Server Routes/Places key configured and address/directions requests verified on Pradeep’s Mac.
- [x] Separate browser-restricted Maps JavaScript key configured on Pradeep’s Mac.
- [x] Real address lookup, directions, times, instructions and Google map rendering verified with Google enabled.
- [ ] Each teammate: configure local Google keys (or project-approved development keys) and appropriate IP/referrer restrictions.
- [x] Jenkins test job and separate Chromium/PostgreSQL worker configured; skips and test failures block the deployment step.
- [ ] Provide public deployment, provider-required terms/privacy pages, and production configuration if deploying publicly.

## Features not implemented

- [ ] Email verification, password reset and revocable server-side sessions for account recovery/all-device logout.
- [ ] Admin UI/endpoint to promote or provision admin accounts (initial admin still provisioned in DB).
- [x] BART trip planner times and train transfers checked against BART’s current GTFS feed through the signed-in rider flow. VTA bus-to-shuttle timing checked using the agency’s published schedule.
- [ ] Run the live Google Places, four-mode Routes, Maps JavaScript and Google-to-VTA timetable tests with deployment credentials. Set `RIDER_DEPLOY_BASE_URL` and `RIDER_LIVE_GOOGLE=1` in the rider test environment.
- [x] Mocked UI regression tests for the Google admin location picker and employee commute map preview; real Chromium tests also cover managing employees and vehicles, fleet publishing, commute planning and driver updates.
- [ ] Migrate the teammate’s optional legacy address autocomplete to Places Autocomplete (New) before enabling it for new Google projects. Typed addresses and server-side lookup work now.

Available seats currently means shuttle capacity minus assigned employees. It is not a reservation guarantee. Schedule times do not yet define operating dates or a service calendar.


## Pradeep — testing and release

- [x] Nearest-hub address payload regression covered.
- [x] Browser workflows for admin vehicle creation, employee assignment, and employee commute planning.
- [x] Admin publishes a fleet plan and the assigned rider sees the pickup and office schedule.
- [x] Driver position update through distance-based ETA to a near-pickup alert in the signed-in rider dashboard.
- [x] Backend, UI, database and browser suites required by Jenkins.
- [x] Optional deploy step selects the tested commit and waits for its database-backed readiness response.
- [ ] Provision the public app and database, configure the deploy hook, and record the verified URL and commit.
- [ ] Verify signup/login, employee, driver, admin, Google mapping and rider alerts on the hosted service.
