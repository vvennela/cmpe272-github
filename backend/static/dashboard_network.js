(() => {
  'use strict';

  const ctx = window.ShuttleScopeDashboard;
  const {
    $, text, time, timestamp, fixClock, arrivalClock, setStatus, request,
    state, mapState, tracking, directions, nearby,
  } = ctx;

  // Network hub listing, schedules, live shuttle tracking/ETA, and nearest-hub lookup.
  function routesAtHub(hubId) {
    return state.routes.filter((route) => route.hubId === hubId || route.stops.some((stop) => stop.hubId === hubId));
  }

  // Return the scheduled departure time (or stop time) for a route at a given hub.
  function routePickupTime(route, hubId) {
    if (route.hubId === hubId) return route.departure;
    const stop = route.stops.find((item) => item.hubId === hubId);
    return stop?.departure || stop?.arrival || '';
  }

  // Render clickable pickup hub selector cards in the sidebar.
  function renderHubs() {
    $('hub-count').textContent = state.hubs.length;
    const list = $('hub-list');
    list.replaceChildren();

    if (!state.hubs.length) {
      list.append(text('p', 'No pickup hubs are configured yet. Refresh after a network is added.', 'empty'));
      return;
    }

    for (const hub of state.hubs) {
      const routes = routesAtHub(hub.id);
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'hub-card';
      button.setAttribute('aria-pressed', String(hub.id === state.selected));

      const top = text('span', '', 'hub-card-top');
      top.append(text('span', { BART: 'BART station', BUS_STOP: 'Bus stop', COMPANY: 'Company' }[hub.type] || 'Pickup hub', 'tag'));
      const check = text('span', hub.id === state.selected ? '✓' : '↗', 'hub-check');
      check.setAttribute('aria-hidden', 'true');
      top.append(check);

      button.append(
        top,
        text('strong', hub.name),
        text('span', hub.address, 'address'),
        text('span', routes.length ? `${routes.length} shuttle ${routes.length === 1 ? 'route' : 'routes'}` : 'No shuttle routes scheduled', 'route-count'),
      );
      button.addEventListener('click', () => selectHub(hub.id));
      list.append(button);
    }
  }

  // Render shuttle route schedule cards, seat counts, stop order, and hub parking notes.
  function renderSchedule() {
    const panel = $('schedule');
    panel.replaceChildren();
    const hub = state.hubs.find((item) => item.id === state.selected);

    if (!hub) {
      panel.append(text('p', 'Select a pickup hub to see its shuttle schedule.', 'empty'));
      return;
    }

    panel.append(text('p', hub.name, 'selected-hub'));
    const routes = routesAtHub(hub.id);
    if (!routes.length) {
      const empty = text('div', '', 'empty');
      empty.append(
        text('strong', 'No shuttles scheduled'),
        text('p', 'This hub is on the network, but has no assigned shuttle routes. Choose another pickup hub.'),
      );
      panel.append(empty);
    }

    for (const route of routes) {
      const card = text('article', '', 'route-card');
      const top = text('div', '', 'route-top');
      const available = Math.max(0, route.capacity - route.riders);
      top.append(
        text('h3', `Shuttle ${route.shuttleId} · Route ${route.id}`, 'route-title'),
        text('span', available ? `${available} seats available` : 'Shuttle full', 'seats'),
      );

      const times = text('div', '', 'times');
      const pickupTime = routePickupTime(route, hub.id);
      const departure = text('div', pickupTime ? time(pickupTime) : 'Estimated', 'time');
      departure.append(text('span', route.hubId === hub.id ? 'Departure' : 'Stop departure', 'time-label'));
      const arrival = text('div', time(route.arrival), 'time');
      arrival.append(text('span', 'Arrival', 'time-label'));

      const line = text('div', '', 'journey-line');
      const minutes = (value) => {
        const [h, m] = value.split(':').map(Number);
        return h * 60 + m;
      };
      if (pickupTime) line.append(text('span', `${(minutes(route.arrival) - minutes(pickupTime) + 1440) % 1440} min`));
      times.append(departure, line, arrival);

      const stops = text('ol', '', 'stops');
      stops.setAttribute('aria-label', 'Scheduled stop order');
      [state.hubs.find((item) => item.id === route.hubId), ...route.stops]
        .filter(Boolean)
        .forEach((stop) => stops.append(text('li', stop.name)));

      const notes = text('div', '', 'route-notes');
      notes.append(text('p', `${route.riders} assigned riders / ${route.capacity} seats`));
      card.append(top, times, stops, notes);
      panel.append(card);
    }

    if (hub.parking || hub.bikeParking) {
      const access = text('div', '', 'route-notes');
      if (hub.parking) access.append(text('p', `Parking: ${hub.parking}`));
      if (hub.bikeParking) access.append(text('p', `Bike parking: ${hub.bikeParking}`));
      panel.append(access);
    }

    // Turn-by-turn directions open in Google Maps: no API call, no wait in the dashboard.
    const directionsLink = text('a', 'Directions in Google Maps ↗', 'directions-link');
    directionsLink.href = `https://www.google.com/maps/dir/?${new URLSearchParams({ api: '1', destination: `${hub.position.lat},${hub.position.lng}` })}`;
    directionsLink.target = '_blank';
    directionsLink.rel = 'noopener';
    panel.append(directionsLink);
  }

  // Display the live, stale, or restricted status label and last update timestamp for a shuttle.
  function showPosition(element, shuttle, route) {
    if ($('commute-panel')?.dataset.authenticated !== 'true') {
      element.textContent = 'Log in to view live shuttle position.';
      return 'unavailable';
    }
    const onRoute = shuttle?.routeId === route.id;
    const status = onRoute && !tracking.feedFailed ? shuttle.status : 'unavailable';
    const label = { live: 'Live position', stale: 'Stale position', unavailable: 'Position unavailable' };
    element.textContent = label[status] || label.unavailable;
    if (onRoute && shuttle.updatedAt) element.append(' · Last update ', timestamp(shuttle.updatedAt, fixClock));
    return status;
  }

  // Request and display the ETA for a route arriving at the selected hub.
  async function showArrival(element, route, hubId, signal) {
    try {
      const eta = await request(`/api/map/routes/${route.id}/eta?hubId=${encodeURIComponent(hubId)}`, { signal });
      if (signal.aborted) return;
      if (eta.status === 'arrived') {
        element.textContent = 'At this pickup hub';
      } else if (eta.status === 'passed') {
        element.textContent = 'Already passed this pickup hub';
      } else if (eta.status === 'live' && eta.arrivalAt) {
        element.replaceChildren('Estimated arrival ', timestamp(eta.arrivalAt, arrivalClock));
        const source = { google_routes: 'Google Routes', demo_motion: 'Simulated trip' };
        element.append(' · ' + (source[eta.source] || 'Distance estimate'));
      } else {
        element.textContent = 'ETA unavailable';
      }
    } catch {
      if (!signal.aborted) element.textContent = 'ETA unavailable';
    }
  }

  // Refresh live position labels and queue ETA requests whenever shuttle GPS fixes advance.
  function updateTrackingRows() {
    for (const row of tracking.rows) {
      const shuttle = state.shuttles.find((item) => item.id === row.route.shuttleId);
      if (showPosition(row.position, shuttle, row.route) !== 'live') {
        row.pending?.abort();
        row.pending = null;
        row.eta.textContent = 'ETA unavailable';
        continue;
      }
      if (row.fixTime !== shuttle.updatedAt) {
        row.pending?.abort();
        row.pending = null;
        row.eta.textContent = 'Checking arrival…';
        row.fixTime = shuttle.updatedAt;
      }
      if (row.pending) continue;

      const controller = new AbortController();
      row.pending = controller;
      if (!row.eta.textContent || row.eta.textContent === 'ETA unavailable') row.eta.textContent = 'Checking arrival…';
      void showArrival(row.eta, row.route, state.selected, controller.signal).finally(() => {
        if (row.pending === controller) row.pending = null;
      });
    }
  }

  // Build tracking rows for every route serving the currently selected pickup hub.
  function renderTracking() {
    for (const row of tracking.rows) row.pending?.abort();
    tracking.rows = [];
    const panel = $('shuttle-tracking');
    panel.replaceChildren();

    for (const route of routesAtHub(state.selected)) {
      const row = text('article', '', 'tracking-row');
      row.dataset.routeId = route.id;
      const position = text('p', '', 'tracking-position');
      const eta = text('p', '', 'tracking-eta');
      row.append(text('strong', `Shuttle ${route.shuttleId} · Route ${route.id}`), position, eta);
      panel.append(row);
      tracking.rows.push({ route, position, eta, pending: null });
    }

    $('tracking-heading').hidden = !panel.children.length;
    updateTrackingRows();
  }

  // Fetch latest shuttle GPS positions when signed in, guarding against out-of-order responses.
  async function readPositions() {
    const requestId = ++tracking.positionRequest;
    // Fleet positions are restricted to signed-in company users.
    if ($('commute-panel')?.dataset.authenticated !== 'true') {
      state.shuttles = [];
      tracking.feedFailed = false;
      return;
    }
    try {
      const data = await request('/api/map/shuttles');
      if (requestId !== tracking.positionRequest) return;
      state.shuttles = data.shuttles;
      tracking.feedFailed = false;
    } catch {
      if (requestId === tracking.positionRequest) tracking.feedFailed = true;
    }
  }

  let alertRequest = 0;
  // Poll the signed-in employee's arrival alert banner for imminent shuttle pickups.
  async function refreshArrivalAlert() {
    if ($('commute-panel')?.dataset.authenticated !== 'true') return;
    const id = ++alertRequest;
    const element = $('arrival-alert');
    let message = '';
    try {
      const { alert } = await request('/api/employee/arrival-alert');
      if (alert) {
        message = alert.minutes === 0
          ? `${alert.shuttle} is at ${alert.hub}.`
          : `${alert.shuttle} is near ${alert.hub}. Estimated arrival in ${alert.minutes} min.`;
      }
    } catch {
      // Hide the last estimate when the latest update cannot be checked.
    }
    if (id !== alertRequest) return;
    if (element.textContent !== message) element.textContent = message;
    element.hidden = !message;
  }

  // Periodically refresh shuttle positions, arrival alerts, markers, and ETA rows when visible.
  async function pollTracking() {
    if (document.hidden || !state.loaded || state.loading || tracking.pollPending) return;
    tracking.pollPending = true;
    try {
      await Promise.all([readPositions(), refreshArrivalAlert()]);
      if (ctx.demoMap) ctx.renderMap();
      else {
        ctx.updateShuttleMarkers();
        ctx.refreshRoadPaths();
      }
      updateTrackingRows();

    } finally {
      tracking.pollPending = false;
    }
  }

  // Select a pickup hub by ID, sync the URL query param, and re-render dependent panels.
  function selectHub(id, announce = true) {
    state.selected = id;
    const url = new URL(location.href);
    if (id) url.searchParams.set('hub', id);
    else url.searchParams.delete('hub');
    history.replaceState(null, '', url);

    // Keep keyboard focus on the equivalent hub button when re-rendering selection.
    const focusedHub = document.activeElement.closest?.('.hub-card');
    const index = focusedHub ? [...$('hub-list').children].indexOf(focusedHub) : -1;

    renderHubs();
    renderSchedule();
    renderTracking();
    const selectedHub = state.hubs.find((hub) => hub.id === id);

    ctx.renderMap();

    if (index >= 0) $('hub-list').children[index]?.focus({ preventScroll: true });
    if (announce && selectedHub) {
      setStatus(`Showing schedules for ${selectedHub.name}.`);
    }
  }

  // Load hubs, routes, live shuttle positions, and arrival alerts for the dashboard.
  async function loadNetwork() {
    if (state.loading) return;
    state.loading = true;
    $('refresh').disabled = true;
    $('workspace').setAttribute('aria-busy', 'true');
    setStatus(state.loaded ? 'Refreshing network… Existing data stays visible.' : 'Loading shuttle network…');

    try {
      const updates = Promise.allSettled([readPositions(), refreshArrivalAlert(), mapState.employeeLayer?.refresh()]);
      const network = await request('/api/map/network');
      state.hubs = network.hubs;
      state.routes = network.routes;
      if (!state.hubs.some((hub) => hub.id === state.selected)) {
        const assignment = $('map').dataset;
        const route = state.routes.find(item => item.id === assignment.riderRoute);
        const pickup = state.hubs.find(hub => hub.id === assignment.riderHub);
        state.selected = pickup?.id || route?.hubId || state.hubs[0]?.id || null;
      }
      state.loaded = true;
      ctx.networkReceived();
      if (state.pendingNearest) showNearestHub(...state.pendingNearest);
      nearby.cache.clear();
      selectHub(state.selected, false);
      ctx.fitMap();
      await updates;
      if (ctx.demoMap || !$('network-preview')?.hidden) ctx.renderMap();
      else ctx.updateShuttleMarkers();
      updateTrackingRows();

      $('updated').textContent = `Loaded ${new Intl.DateTimeFormat('en-US', {
        hour: 'numeric',
        minute: '2-digit',
        timeZone: 'America/Los_Angeles',
        timeZoneName: 'short',
      }).format(new Date())}`;
      setStatus(
        tracking.feedFailed
          ? 'Schedules loaded. Shuttle positions are unavailable; refresh to try again.'
          : `${state.hubs.length} pickup hubs · ${state.routes.length} shuttle ${state.routes.length === 1 ? 'route' : 'routes'}`,
      );
    } catch (error) {
      setStatus(`${error.message} ${state.loaded ? 'Showing the previously loaded network.' : 'Use Refresh network to retry.'}`, true);
      if (!state.loaded) {
        $('hub-list').replaceChildren(text('p', 'Pickup hubs could not load. Use Refresh network to try again.', 'empty'));
        $('schedule').replaceChildren(text('p', 'Schedules will appear when the network is available.', 'empty'));
      }
    } finally {
      ctx.networkReceived();
      state.loading = false;
      $('refresh').disabled = false;
      $('workspace').setAttribute('aria-busy', 'false');
    }
  }

  // Toggle disabled and aria-busy attributes across all nearest-hub lookup controls.
  function nearestBusy(busy) {
    state.nearestBusy = busy;
    $('locate').disabled = busy;
    $('find-address').disabled = busy;
    $('find-coordinates').disabled = busy;
    $('street-address').setAttribute('aria-busy', String(busy));
    $('coordinates').setAttribute('aria-busy', String(busy));
  }

  // Keep the nearest hub visible at the top of the hub list, however it was found.
  // Called before the network loads, it waits and shows the card once hubs are known.
  function showNearestHub(source, hubId, distanceKm) {
    const card = $('nearest-hub-card');
    const hub = state.hubs.find((item) => item.id === String(hubId));
    if (!card) return;
    if (!hub) {
      state.pendingNearest = [source, hubId, distanceKm];
      return;
    }
    state.pendingNearest = null;
    const show = text('button', 'Show', 'button secondary compact');
    show.type = 'button';
    show.addEventListener('click', () => selectHub(hub.id));
    const details = text('div', '', 'nearest-details');
    details.append(text('span', source, 'nearest-source'), text('strong', hub.name),
      text('span', `${formatMiles(distanceKm * 1000)} away`, 'nearest-distance'));
    card.replaceChildren(details, show);
    card.hidden = false;
  }

  // Post a user location or address to find and select the closest active pickup hub.
  async function findNearest(position, version) {
    state.nearestController?.abort();
    state.nearestController = new AbortController();
    try {
      const result = await request('/api/map/hubs/nearest', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(position),
        signal: state.nearestController.signal,
      });
      if (version !== state.nearestVersion) return;
      if (!state.loaded) await loadNetwork();
      if (!state.hubs.some((hub) => hub.id === result.hub.id)) {
        throw new Error('The network has changed. Refresh the network and try again.');
      }
      if (version !== state.nearestVersion) return;

      const resolvedOrigin = result.origin || position;
      selectHub(result.hub.id);
      showNearestHub(position.address || resolvedOrigin.formattedAddress ? 'Nearest to this address' : 'Nearest to you',
        result.hub.id, result.distanceKm);

      const originLabel = resolvedOrigin.formattedAddress ? `Address: ${resolvedOrigin.formattedAddress}. ` : '';
      $('location-status').textContent = `${originLabel}${result.hub.name} is ${formatMiles(result.distanceKm * 1000)} away in a straight line.`;
      mapState.origin = resolvedOrigin;
      ctx.renderMap();
      ctx.fitPoints([resolvedOrigin, result.hub.position]);
    } catch (error) {
      if (version === state.nearestVersion) $('location-status').textContent = error.message;
    } finally {
      if (version === state.nearestVersion) nearestBusy(false);
    }
  }

  $('locate').addEventListener('click', () => {
    if (state.nearestBusy) return;
    if (!navigator.geolocation) {
      $('location-status').textContent = 'Location is unavailable in this browser. Use coordinates instead.';
      return;
    }
    const version = ++state.nearestVersion;
    nearestBusy(true);
    $('location-status').textContent = 'Waiting for your location…';
    navigator.geolocation.getCurrentPosition(
      (result) => {
        if (version !== state.nearestVersion) return;
        $('location-status').textContent = 'Finding your nearest hub…';
        findNearest({ lat: result.coords.latitude, lng: result.coords.longitude }, version);
      },
      (error) => {
        if (version !== state.nearestVersion) return;
        nearestBusy(false);
        const reason = error.code === 1 ? 'Location access was denied' : 'Could not get your location';
        // Fall back to the saved home address so the rider still gets an answer.
        if (state.homeNearest) {
          showNearestHub('Nearest to your home', state.homeNearest.id, state.homeNearest.distanceKm);
          selectHub(String(state.homeNearest.id));
          $('location-status').textContent = `${reason}. Showing the hub nearest your home.`;
        } else {
          $('location-status').textContent = error.code === 1
            ? `${reason}. Allow location in your browser, or use an address instead.`
            : `${reason}. Try again or use an address instead.`;
        }
      },
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 60000 },
    );
  });

  // A chosen suggestion already has coordinates: find the hub without geocoding again.
  $('nearest-address')?.addEventListener('address:select', () => $('coordinates').requestSubmit());
  $('coordinates').addEventListener('submit', (event) => {
    event.preventDefault();
    if (state.nearestBusy) return;
    const fields = [['latitude', 'Latitude', 90], ['longitude', 'Longitude', 180]];
    let invalid;
    const values = fields.map(([id, name, limit]) => {
      const field = $(id);
      const value = field.value.trim();
      const valid = value !== ''
        && /^[-+]?(?:\d+\.?\d*|\.\d+)$/.test(value)
        && Number.isFinite(Number(value))
        && Math.abs(Number(value)) <= limit;
      field.setAttribute('aria-invalid', String(!valid));
      if (!valid && !invalid) invalid = { field, message: `${name} must be a number from ${-limit} to ${limit}.` };
      return Number(value);
    });
    $('coordinate-error').textContent = invalid?.message || '';
    if (invalid) {
      invalid.field.focus();
      return;
    }
    nearestBusy(true);
    $('location-status').textContent = 'Finding your nearest hub…';
    findNearest({ lat: values[0], lng: values[1] }, ++state.nearestVersion);
  });

  $('street-address').addEventListener('submit', (event) => {
    event.preventDefault();
    if (state.nearestBusy) return;
    const field = $('nearest-address');
    const address = field.value.trim();
    const valid = address.length > 0 && address.length <= 500;
    field.setAttribute('aria-invalid', String(!valid));
    $('coordinate-error').textContent = valid ? '' : 'Enter a street address of 500 characters or fewer.';
    if (!valid) {
      field.focus();
      return;
    }
    nearestBusy(true);
    $('location-status').textContent = 'Finding your nearest hub…';
    state.nearestController?.abort();
    state.nearestController = new AbortController();
    const version = ++state.nearestVersion;
    findNearest({ address }, version);
  });

  Object.assign(ctx, {
    showNearestHub,
    routesAtHub,
    pollTracking,
    selectHub,
    loadNetwork,
    nearestBusy,
    findNearest,
  });
})();
