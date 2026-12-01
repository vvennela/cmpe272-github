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
if result.skipped:
    print("Required tests skipped:", result.skipped, file=sys.stderr)
sys.exit(not result.wasSuccessful() or bool(result.skipped))
PY
