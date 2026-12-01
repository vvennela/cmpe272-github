"""Run the keyless rider acceptance checks against an isolated PostgreSQL schema."""
import os
from pathlib import Path
import sys
import unittest


def main():
    if not os.environ.get("FLEET_TEST_DATABASE_URL"):
        sys.exit("Set FLEET_TEST_DATABASE_URL to a PostgreSQL database where the test user can create schemas.")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    for key in ("GOOGLE_MAPS_API_KEY", "GOOGLE_MAPS_BROWSER_API_KEY", "BART_API_KEY"):
        os.environ[key] = ""
    planner = "test_commute_planner.CommutePlannerTest."
    cases = [
        "test_rider_directions_browser.IsolatedRiderBrowserTest",
        "test_bart_schedule.BartScheduleTest",
        planner + "test_dry_run_google_vta_handoff",
        planner + "test_bart_trip_is_matched_to_dated_shuttle_and_last_transfer_walk",
        planner + "test_missing_drive_duration_returns_labeled_estimate",
        planner + "test_no_transit_service_and_missed_connections_do_not_become_estimates",
        planner + "test_bus_to_early_shuttle_crosses_midnight_without_reusing_a_previous_day",
        planner + "test_antioch_employee_bart_plus_configured_hub_shuttle",
    ]
    print("Rider dry run: real Chromium, Flask and PostgreSQL; local provider fixtures.", flush=True)
    suite = unittest.defaultTestLoader.loadTestsFromNames(cases)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.skipped:
        sys.exit("Dry run incomplete. Every selected test must run.")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
