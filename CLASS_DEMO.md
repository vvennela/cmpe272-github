# ShuttleScope class demo

## Before presenting

Start Docker Desktop. From the repository root, run:

```sh
docker compose -f docker-compose.demo.yml up --build -d
curl -fsS http://localhost:5273/readyz
```

The readiness check should return `"status":"ok"`. Open [the splash page](http://localhost:5273/) and use the down arrow to reach the sign-in controls. The demo uses its own PostgreSQL database and runs on this computer. The default mode uses sample Maps results and simulated GPS, so the walkthrough needs neither Google keys nor access to the laptop’s location. Build the images before class if classroom Wi-Fi is unreliable.

| Role | Sign-in page | Email |
| --- | --- | --- |
| Employee | [Employee sign in](http://localhost:5273/login/employee) | `demo.rider@example.com` |
| Admin | [Admin sign in](http://127.0.0.1:5273/login/admin) | `demo.admin@example.com` |
| Driver | [Employee sign in](http://localhost:5273/login/employee) | `demo.driver@example.com` |

Use `ShuttleScope-Demo-272` for these local sample accounts. The employee and admin links use different loopback hostnames so their login cookies stay separate. To show the dedicated driver account alongside the rider and administrator, open it in a separate browser profile. The admin can also start GPS playback from **Share shuttle GPS**.

## Walkthrough for class

1. **Splash and nearest hub.** Start at the splash page and use the down arrow. Open **Find a shuttle hub** and enter `600 W Evelyn Ave, Mountain View, CA`. Point out the Sunnyvale match, the sample walking estimate, and the route destination. The finder labels the timetable when no later departures are scheduled that day.
2. **Rider dashboard.** Sign in as the demo rider. In the network, select **Sunnyvale Transit Center** and show the 7:30 AM pickup, 8:25 AM arrival, ordered stops, and available seats. Open **Nearby parking** or its transit, café, and restaurant tabs. In **Directions to your hub**, enter the sample address and click **Get directions**. Use **View route on map** to show the path on the sample diagram. In **Plan your multimodal commute**, leave the defaults and click **Plan my commute** to show the walk and company-shuttle legs.
3. **Driver GPS and rider alert.** In the admin tab, open **Share shuttle GPS**, select **Sunnyvale Campus Shuttle**, and click **Start simulated GPS**. Switch to the rider tab and look under **Your saved home & assignment** for the near-arrival alert. At Sunnyvale, the schedule also shows the reported position and ETA. The dashboard polls every ten seconds. Switch back and click **Stop sharing** when finished. Explain that the feed is simulated and the app processes it through the normal GPS and rider-alert endpoints.
4. **Fleet management and publication.** Open **Admin portal** and point out the fleet, pickup locations, routes, company destination, and employee assignments. Under **Morning fleet planning**, keep the default roster, vehicles, and arrival window, then click **Compare fleet plans**. Contrast **Consolidated service** with **Shorter rider trips** and expand **Routes, pickup times and assignments**. To demonstrate persistence, choose a plan that serves Demo Rider, click **Publish selected plan**, and refresh the rider dashboard. The assignment panel shows the published route and pickup time. Do this after the GPS segment because publishing can change the rider’s assignment. For practice, you can stop at the comparison.
5. **Engineering wrap-up.** The browser calls a Flask API backed by PostgreSQL. Automated coverage includes account and role access, routing with provider fixtures, fleet publication, and GPS updates through rider alerts. Jenkins runs the frontend and backend suites, including Chromium acceptance checks.

## Optional live Maps

Run the command below only when you want to demonstrate Google’s live service with working keys. The browser key must allow `http://localhost:5273/*` and the server key must allow the APIs and your outbound IP. Requests in this mode use the configured Google Cloud account.

```sh
DEMO_LIVE_GOOGLE=1 docker compose --env-file .env.local -f docker-compose.demo.yml up --build -d
```

Restart using the default command to return to sample Maps data. Stop the app with `docker compose -f docker-compose.demo.yml down`. Demo changes persist in the demo volume.
