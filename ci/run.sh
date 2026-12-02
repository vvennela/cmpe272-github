#!/bin/sh
set -eu
: "${FLEET_TEST_DATABASE_URL:?Set the test PostgreSQL URL}"
export GOOGLE_MAPS_API_KEY='' GOOGLE_MAPS_BROWSER_API_KEY='' BART_API_KEY='' PYTHONDONTWRITEBYTECODE=1
npm ci --no-audit --no-fund
npm run test:ui
python - <<'PY'
import sys
import unittest
suite = unittest.defaultTestLoader.discover("tests")
result = unittest.TextTestRunner(verbosity=2).run(suite)
# Live timetable, Google and deployment checks are opt-in; local checks are required.
optional = ("Set RIDER_LIVE_BART=", "Set RIDER_LIVE_VTA=", "Set RIDER_LIVE_GOOGLE=", "Set RIDER_DEPLOY_BASE_URL ",
            "Set TRACKING_DEPLOY_BASE_URL ", "Set FLEET_DEPLOY_DEMO_BASE_URL ")
required_skips = [(test, reason) for test, reason in result.skipped if not reason.startswith(optional)]
if required_skips:
    print("Required tests skipped:", required_skips, file=sys.stderr)
sys.exit(not result.wasSuccessful() or bool(required_skips))
PY
