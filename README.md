# ShuttleScope 🔭

ShuttleScope helps an employer see which employees can reach the office on time with the shuttles and seats available. Administrators can compare pickup plans before publishing one. Riders can then find their assigned hub, get directions, and follow their shuttle to pickup.

**CMPE 272 team** — Pradeep Vuyyuru, Vishnu Vennelakanti, Katherine Li, and Ralph Tchaya. [Original project proposal](docs/project-proposal.md)

## Run the class demo

Install Git and Docker with the Compose plugin. Start Docker, then run the following in a terminal.

```sh
git clone https://github.com/vvennela/cmpe272-github.git
cd cmpe272-github
docker compose -f docker-compose.demo.yml up --build --wait
curl -fsS --retry 10 --retry-all-errors --retry-delay 1 http://localhost:5273/readyz
```

The readiness response includes `"status":"ok"` once Flask can reach PostgreSQL. The class demo uses sample accounts, local map data, and simulated shuttle movement. It runs without Google credentials.

- **Try the rider flow.** Select a pickup hub to view its schedule. Open **My shuttle** to see the demo rider’s assignment and pickup countdown, then select **Show on map**. [Open the rider demo](http://localhost:5273/demo)
- **Try the admin flow.** Open **Fleet**, select an office and shuttle count, and click **Compare fleet plans**. Compare the riders served, open seats, and travel times. Publish a plan to apply its assignments, or leave the preview to keep the current schedule. [Open the admin demo](http://localhost:5273/demo/admin)

Stop the demo with `docker compose -f docker-compose.demo.yml down`. Its named PostgreSQL volume preserves changes between runs. For sample sign-ins and optional live Google Maps configuration, see the [class demo runbook](CLASS_DEMO.md).

## Features and implementation

| Project requirement | Implemented behavior |
| --- | --- |
| Optimize routes using employee locations and fleet capacity | The planner evaluates saved pickup hubs against employee walking limits, shuttle seats, existing trips, and office arrival deadlines. It compares alternatives and identifies riders it could not place. Planning uses distance-based travel-time estimates. |
| Find a hub and get directions | Riders can look up a starting address and request walking, cycling, transit, or driving directions. Live Google mode provides route geometry, distance, duration, and steps when available. Hubs can include parking prices, access instructions, bike parking notes, and nearby businesses. |
| Track shuttles and estimate arrivals | The rider map refreshes positions every ten seconds. Pickup ETA includes intermediate stops and scheduled holds. The dashboard shows when a position is stale or unavailable and alerts an assigned rider when their shuttle approaches. |
| Manage employees and shuttle service | Admins can create employee and driver accounts, search assignments by employee or shuttle, configure offices and vehicles, and manage pickup hubs, routes, and stop times. Role checks protect employee records and fleet operations. |

**Additional features**

- **Coverage by hub.** Select a hub on the admin map to highlight assigned employees and see how many use each shuttle at that pickup. This distinguishes demand at one stop from total assignments along a route.
- **Historical utilization and BI exports.** Analytics charts compare vacancies by shuttle and show how scheduled seat use changes over recorded service days. Select a period and shuttle, then use **Generate report** to download a Power BI project or Tableau workbook. Seat counts come from rider assignments.
- **Multiple offices.** Compare a plan for a selected campus using its employees and arrival deadline. Publishing updates the selected roster while preserving other assignments.

**Scope of the demo.** Pickup alerts appear in the rider dashboard. AWS SMS delivery, admin phone broadcasts, and carpool matching remain proposal items. The setup above runs the application locally.

## Code quality and documentation

Flask route handlers validate HTTP requests and enforce role checks. Services implement planning, tracking, and reporting. SQLAlchemy repositories and PostgreSQL migrations manage stored data. The browser uses JavaScript modules for the map and dashboards. [Routes](backend/routes/) · [Services](backend/services/) · [Migrations](database/migrations/)

- The optimizer gives riders with fewer feasible hubs first choice and reserves time for a shuttle to travel between scheduled trips. [Fleet optimizer](backend/services/fleet_optimizer.py)
- Publishing checks whether the underlying plan inputs changed and uses a transaction to write routes, stops, and assignments together. Retrying the same publication returns the original receipt. [Plan publication](backend/services/fleet_planning.py)
- Utilization history carries the last known state forward between recorded changes. Its intraday chart counts a physical shuttle once even when schedules overlap. [Utilization calculations](backend/services/utilization.py)

## Functional tests and results

The CI entry point runs JavaScript tests, Python tests, PostgreSQL integration tests, and browser workflows in Chromium. PostgreSQL tests create a unique schema and clean it up after each run. Local tests use fixtures for external providers so an outage cannot change their expected results. [CI script](ci/run.sh) · [Database fixture](tests/fleet_postgres.py)

| Functional case | What the test verifies |
| --- | --- |
| Two admins claim the last seat | Only one assignment can succeed. Moving a trip to a smaller vehicle also respects its capacity. [Capacity tests](tests/test_fleet_capacity.py) |
| An admin publishes a plan | The rider sees the assigned pickup and office schedule. Replaying a publication preserves the result, and a failed write rolls back the change. [Browser workflow](tests/test_fleet_browser.py) · [Publication tests](tests/test_fleet_planning.py) |
| A shuttle approaches or passes a pickup | Position and ETA update as reports arrive. The rider’s pickup alert clears after the shuttle passes. [Tracking browser tests](tests/test_shuttle_tracking_browser.py) |
| A provider fails | A failed path request can recover without reloading the page. Riders can distinguish an estimated transit itinerary from a provider schedule. [Map recovery](tests/test_shuttle_tracking_browser.py) · [Rider directions](tests/test_rider_directions_browser.py) |
| Someone requests admin data or exports | Guest and rider sessions cannot access admin-only reports. A permitted export matches the shuttle and date range selected on the dashboard. [Account tests](tests/test_auth.py) · [Report tests](tests/test_fleet_browser.py) |

### Verified results

A clean checkout of application revision [`e743913`](https://github.com/vvennela/cmpe272-github/commit/e743913789d5634d33a42c11ec6297a3b807c8d0) passed **181 tests with zero failures** using the repository’s CI script, Chromium, and a disposable PostgreSQL 17 database.

| Suite | Passed | Failed | Skipped |
| --- | ---: | ---: | ---: |
| JavaScript UI | 34 | 0 | 0 |
| Python, including database integration and Chromium end-to-end tests | 147 | 0 | 7 |

The seven skips are opt-in tests for live Google routing, BART and VTA schedules, and checks against a running deployment. All required tests ran. The screenshots below show excerpts from the same CI run.

**JavaScript UI test output**

![Node test runner showing the GPS fallback case and 34 passing UI tests with zero failures](docs/test-results/javascript.png)

**Python, database, and browser test output**

![Python unittest output showing 154 discovered tests, successful completion, and seven skips](docs/test-results/python.png)

### Reproduce the test run

Use Python 3.13, Node.js 22.13 or later, Chromium, and a disposable PostgreSQL 17 database. From the repository root, the following uses a local PostgreSQL account with permission to create a database and its test schemas.

```sh
python3 -m venv "$HOME/.venvs/shuttlescope-ci"
. "$HOME/.venvs/shuttlescope-ci/bin/activate"
python -m pip install -r ci/requirements.txt
python -m playwright install chromium
createdb shuttlescope_test
export FLEET_TEST_DATABASE_URL='postgresql+psycopg2:///shuttlescope_test'
sh ci/run.sh
```

Run `createdb` once. The CI script installs the locked JavaScript dependencies and fails if a required test is skipped. The Jenkins worker provisions its own PostgreSQL and Chromium environment. [Jenkins setup](jenkins/README.md)
