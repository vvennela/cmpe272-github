# ShuttleScope class demo

## Before presenting

Start Docker Desktop. From the repository root, run:

```sh
docker compose -f docker-compose.demo.yml up --build -d
curl -fsS http://localhost:5273/readyz
```

The readiness check should return `"status":"ok"`. Open [the splash page](http://localhost:5273/) and use the down arrow to reach the sign-in controls. The demo uses its own PostgreSQL database and runs on this computer. The default mode uses sample Maps results and simulated GPS, so the walkthrough needs neither Google keys nor access to the laptop’s location. Build the images before class if classroom Wi-Fi is unreliable.

### Fastest way: no sign-in

Open the [rider demo](http://localhost:5273/demo) or the [admin demo](http://localhost:5273/demo/admin). The role switcher lets you move between them without signing in.

### Signing in with passwords

| Role | Sign-in page | Email |
| --- | --- | --- |
| Employee | [Employee sign in](http://localhost:5273/login/employee) | `demo.rider@example.com` |
| Admin | [Admin sign in](http://127.0.0.1:5273/login/admin) | `demo.admin@example.com` |

Use `ShuttleScope-Demo-272` for these local sample accounts. The employee and admin links use different loopback hostnames so their login cookies stay separate.

## Walkthrough for class

1. **Splash and nearest hub.** Start at the splash page and use the down arrow. Open **Find a shuttle hub** and enter `600 W Evelyn Ave, Mountain View, CA`. Point out the Sunnyvale match, the sample walking estimate, and the route destination. The finder labels the timetable when no later departures are scheduled that day.
2. **Rider dashboard.** Select **Sunnyvale Transit Center** in **Pickup & schedule** to see the departure, office arrival, stops, and seats. The sample map connects stops with dashed lines. In live Google Maps mode, the map replaces these lines with road paths as they load and retries unavailable paths automatically.
3. **Shuttle tracking.** Open **My shuttle** to watch the demo rider’s pickup countdown. Use **Show on map** to find the shuttle marker. The simulation advances on the dashboard’s ten-second polls and continues through pickup to the office.
4. **Fleet management and publication.** Open **Admin portal** and point out the fleet, pickup locations, routes, company destination, and employee assignments. Under **Fleet → Plan morning routes**, keep the default roster, vehicles, and arrival window, then click **Compare fleet plans**. Contrast **Consolidated service** with **Shorter rider trips** and expand **Routes, pickup times and assignments**. To demonstrate persistence, choose a plan that serves Demo Rider, click **Publish selected plan**, and refresh the rider dashboard. The assignment panel shows the published route and pickup time. Do this after the GPS segment because publishing can change the rider’s assignment. For practice, you can stop at the comparison.
5. **Engineering wrap-up.** The browser calls a Flask API backed by PostgreSQL. Automated coverage includes account and role access, routing with provider fixtures, fleet publication, and GPS updates through rider alerts. Jenkins runs the frontend and backend suites, including Chromium acceptance checks.

## Optional live Maps

Run the command below only when you want to demonstrate Google’s live service with working keys. The browser key must allow `http://localhost:5273/*` and the server key must allow the APIs and your outbound IP. Requests in this mode use the configured Google Cloud account.

```sh
DEMO_LIVE_GOOGLE=1 docker compose --env-file .env.local -f docker-compose.demo.yml up --build -d
```

Restart using the default command to return to sample Maps data. Stop the app with `docker compose -f docker-compose.demo.yml down`. Demo changes persist in the demo volume.
