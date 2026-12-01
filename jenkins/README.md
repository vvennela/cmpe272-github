# ShuttleScope Jenkins

From the repository root run `bash jenkins/setup.sh`. Open `http://localhost:8080/job/jenkinsJob/` and sign in as admin using the generated local `.secrets/admin-password`. The Docker stack includes Jenkins, a separate Linux worker with Node/Chromium/Python, and private disposable PostgreSQL. It does not require the application database or Maps keys.

The job checks GitHub main every five minutes and also accepts configured GitHub push webhooks. Polling works from a laptop without a public webhook. To register a webhook with repository admin access, route only the webhook endpoint over HTTPS and run `python3 jenkins/register-webhook.py https://YOUR-WEBHOOK-HOST`. Jenkins must be running to see new commits. Build Now tests the current **pushed** main revision.

The worker runs `ci/run.sh`. JavaScript tests, Python tests, PostgreSQL integration tests and Chromium workflows must all pass, with zero skipped required tests. Live provider and deployed-site checks are opt-in. The job archives the tested commit ID. For a local run on a machine with Node 22+, PostgreSQL, and Python, install `ci/requirements.txt`, run `python -m playwright install chromium`, set `FLEET_TEST_DATABASE_URL` to a disposable PostgreSQL database and run `sh ci/run.sh`.

## Optional public demo

The repository includes an optional Render Blueprint for a free web service and private PostgreSQL. Check free-plan availability in the workspace before creating resources. Render free databases expire after 30 days. The app starts with an empty schema. Provision only demo accounts and sample routes in that database. Configure a website-restricted Maps browser key for the public origin and a restricted Routes/Places server key for the hosting environment's outbound addresses. Never put private keys in Git.

After testing the commit and pushing it, a workspace owner can create the Blueprint from main. Subsequent deploys are gated by Jenkins. Store the service's secret deploy hook in `.secrets/deploy/render-hook` and its public HTTPS origin in `.secrets/deploy/service-url`. Keep auto-deploy off. On a green build Jenkins requests that exact SHA and waits until the public database-backed readiness endpoint reports it. Without a hook, Jenkins runs tests only. Existing databases need the repository's migrations applied in order. The startup script initializes an empty database only.

For the live acceptance pass use dedicated demo identities and run the following on the deployed URL:
1. Sign up and sign in as an employee. Check that the admin page is restricted.
2. Sign in as the demo admin, create a shuttle, publish a plan, and verify the assigned employee sees their personal pickup.
3. Submit a position as the assigned driver through the authenticated position endpoint. With the employee dashboard open, verify a recent nearby report produces the estimated arrival alert. Unassigned riders should see no alert.
4. Load the Google map and request directions for a public test address. Check the real provider response.
5. Record the verified revision, URL and results. The readiness check alone verifies only the application and database.
