(() => {
  // Stream device geolocation updates for an assigned shuttle route while keeping the page open.
  const route = document.getElementById('tracking-route');
  if (!route) return;

  const start = document.getElementById('tracking-start');
  const stop = document.getElementById('tracking-stop');
  const status = document.getElementById('tracking-status');
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  const options = { enableHighAccuracy: true, maximumAge: 0, timeout: 15000 };
  let current = null;

  // Send start, fix, or stop lifecycle events for the active trip.
  async function post(trip, fields, keepalive = false) {
    const response = await fetch('/api/admin/shuttles/' + trip.shuttle + '/position', {
      method: 'POST', keepalive, signal: AbortSignal.timeout(12000),
      headers: {'Content-Type': 'application/json', 'X-CSRF-Token': csrf},
      body: JSON.stringify({routeId: trip.routeId, tripStartedAt: trip.started, ...fields}),
    });
    if (!response.ok) {
      const error = await response.json();
      throw Object.assign(new Error(error.error || 'GPS update failed.'), {status: response.status});
    }
  }

  // Clear active browser geolocation watches/timers and mark the trip as stopping.
  function releaseDevice(trip) {
    if (trip.watch !== null) navigator.geolocation.clearWatch(trip.watch);
    clearInterval(trip.timer);
    trip.watch = null;
    trip.pending = null;
    trip.stopping = true;
  }

  // Restore idle button state and display the given tracking status message.
  function reset(message) {
    current = null;
    start.disabled = false;
    stop.disabled = true;
    route.disabled = false;
    status.textContent = message;
  }

  // Stop geolocation tracking locally and notify the backend that the trip ended.
  async function end(trip, message) {
    releaseDevice(trip);
    start.disabled = true;
    stop.disabled = true;
    try {
      await post(trip, {action: 'stop'}, true);
      if (current === trip) reset(message);
    } catch (error) {
      if (current !== trip) return;
      if ([401, 403, 404, 409].includes(error.status)) {
        reset('GPS sharing ended. ' + error.message);
      } else {
        stop.disabled = false;
        status.textContent = 'Device sharing stopped. Select Stop sharing again to end the trip on the server.';
      }
    }
  }

  // Serialize outgoing GPS fixes so only the newest queued reading is sent next.
  async function sendPositions(trip) {
    trip.sending = true;
    while (trip.pending && current === trip && !trip.stopping) {
      const fix = trip.pending;
      trip.pending = null;
      try {
        await post(trip, fix);
        if (current === trip && !trip.stopping) {
          status.textContent = 'Sharing GPS. Last update ' + new Date(fix.observedAt).toLocaleTimeString() + '.';
        }
      } catch (error) {
        if (current !== trip || trip.stopping) break;
        if ([401, 403, 404, 409].includes(error.status)) {
          releaseDevice(trip);
          reset(error.message);
          break;
        }
        status.textContent = 'GPS update failed. Waiting for the next reading.';
      }
    }
    trip.sending = false;
  }

  // Subscribe to continuous GPS watch events plus a 30s fallback poll at stops.
  function readDevice(trip) {
    // Queue monotonic GPS readings captured after the trip started.
    function received(position) {
      if (current !== trip || trip.stopping || position.timestamp < Date.parse(trip.started)) return;
      if (position.timestamp <= trip.latest) return;
      trip.latest = position.timestamp;
      trip.pending = {latitude: position.coords.latitude, longitude: position.coords.longitude,
        observedAt: new Date(position.timestamp).toISOString()};
      if (!trip.sending) void sendPositions(trip);
    }
    // End tracking if permission is denied; otherwise wait cleanly for the next fix.
    function failed(error) {
      if (current !== trip || trip.stopping) return;
      if (error.code === 1) {
        void end(trip, 'Location access was denied. Allow location in your browser to share GPS.');
      } else {
        status.textContent = 'Waiting for a GPS reading. Check device location settings.';
      }
    }
    trip.watch = navigator.geolocation.watchPosition(received, failed, options);
    // Some devices only fire the watch on movement. Request a fresh fix at stops too.
    trip.timer = setInterval(() => navigator.geolocation.getCurrentPosition(received, failed, options), 30000);
  }

  // Build initial state for the currently selected route and assigned shuttle.
  function selectedTrip() {
    return {routeId: Number(route.value), shuttle: route.selectedOptions[0].dataset.shuttle,
      started: new Date().toISOString(), watch: null, timer: null, latest: 0, pending: null,
      sending: false, stopping: false};
  }

  start.addEventListener('click', async () => {
    if (start.disabled) return;
    if (!navigator.geolocation) {
      status.textContent = 'GPS is unavailable. Use a location-enabled browser over HTTPS or localhost.';
      return;
    }
    const trip = current || selectedTrip();
    start.disabled = true;
    stop.disabled = true;
    route.disabled = true;
    current = trip;
    status.textContent = 'Starting GPS sharing…';
    try {
      await post(trip, {action: 'start'});
    } catch (error) {
      if (current !== trip || trip.stopping) return;
      if ([400, 401, 403, 404, 409].includes(error.status)) {
        reset(error.message);
      } else {
        start.disabled = false;
        stop.disabled = false;
        status.textContent = 'Could not confirm the trip started. Select Start sharing to retry or Stop sharing to cancel.';
      }
      return;
    }
    if (trip.stopping) return;
    stop.disabled = false;
    status.textContent = 'Waiting for a GPS reading.';
    try {
      readDevice(trip);
    } catch {
      await end(trip, 'Device GPS is unavailable. Check your browser location settings.');
    }
  });

  stop.addEventListener('click', () => {
    if (current) void end(current, 'GPS sharing is off.');
  });
  window.addEventListener('pagehide', () => {
    if (!current) return;
    const trip = current;
    releaseDevice(trip);
    void post(trip, {action: 'stop'}, true).catch(() => {});
    reset('GPS sharing is off.');
  });
})();
