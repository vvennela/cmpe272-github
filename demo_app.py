"""Serve the local class demo with sample Maps data unless explicitly opted into Google."""

import os

from backend.app import create_app
from demo_maps import SAMPLE_ADDRESS, sample_maps_request
from seed_demo import ADMIN_EMAIL, DRIVER_EMAIL, RIDER_EMAIL, seed

LIVE_GOOGLE = os.environ.get("DEMO_LIVE_GOOGLE") == "1"
if LIVE_GOOGLE and not all(os.environ.get(key) for key in ("GOOGLE_MAPS_API_KEY", "GOOGLE_MAPS_BROWSER_API_KEY")):
    raise SystemExit("Live demo mode requires both Google Maps keys.")

app = create_app({
    "DEMO_MODE": True,
    # /demo/<role> signs straight into these seeded accounts; no passwords needed.
    "DEMO_ACCOUNTS": {"rider": RIDER_EMAIL, "admin": ADMIN_EMAIL, "driver": DRIVER_EMAIL},
    "DEMO_SAMPLE_MAPS": not LIVE_GOOGLE,
    "DEMO_SAMPLE_ADDRESS": SAMPLE_ADDRESS,
    "MAPS_REQUEST_FIXTURE": None if LIVE_GOOGLE else sample_maps_request,
    "GOOGLE_MAPS_API_KEY": os.environ["GOOGLE_MAPS_API_KEY"] if LIVE_GOOGLE else "",
    "GOOGLE_MAPS_BROWSER_API_KEY": os.environ["GOOGLE_MAPS_BROWSER_API_KEY"] if LIVE_GOOGLE else "",
})


if __name__ == "__main__":
    seed(app)
    app.run(host="0.0.0.0", port=5000)
