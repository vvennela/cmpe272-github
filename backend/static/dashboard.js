(() => {
  'use strict';
  const $ = (id) => (typeof document !== 'undefined' && document ? document.getElementById(id) : null);
  const state = { hubs: [], routes: [], shuttles: [], selected: new URLSearchParams(location.search).get('hub'), loaded: false, loading: false, nearestBusy: false, nearestVersion: 0, nearestController: null };
  const theme = getComputedStyle(document.documentElement);
  const color = (name) => theme.getPropertyValue(`--${name}`).trim();
  const number = new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 });
  const text = (tag, value, className) => {
    const element = document.createElement(tag);
    element.textContent = value;
    if (className) element.className = className;
    return element;
  };
  const time = (value) => {
    const [hours, minutes] = value.split(':');
    const hour = Number(hours);
    return `${hour % 12 || 12}:${minutes} ${hour >= 12 ? 'PM' : 'AM'}`;
  };
  function setStatus(message, error = false) {
    $('network-status').textContent = message;
    $('network-status').classList.toggle('error', error);
  }
  async function request(path, options = {}, timeoutMs = 12000) {
    const timeout = new AbortController();
    const timer = setTimeout(() => timeout.abort(), timeoutMs);
    const signal = options.signal ? AbortSignal.any([options.signal, timeout.signal]) : timeout.signal;
    try {
      const response = await fetch(path, { ...options, signal, cache: 'no-store' });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || 'The request failed. Try again.');
      return data;
    } catch (error) {
      if (error.name === 'AbortError') throw new Error('The request took too long. Try again.');
      if (error instanceof TypeError) throw new Error('Cannot connect. Check your connection and try again.');
      throw error;
    } finally { clearTimeout(timer); }
  }
  const mapState = { maps: null, instance: null, sdkPromise: null, ready: null, attempt: 0, overlays: [], hubs: new Map(), shuttles: new Map(), handlers: new WeakMap(), origin: null, itineraryPath: null, info: null };
  function mapFailure(message) {
    $('map-status').textContent = message;
    $('fit-map').disabled = true;
    $('retry-map').hidden = false;
    $('retry-map').disabled = false;
    $('show-route').hidden = true;
    if (directions.path) $('directions-map-status').textContent = 'The map is unavailable. Your travel instructions are still available below.';
    $('map').replaceChildren(text('p', 'Map unavailable', 'map-placeholder'));
  }
  function loadGoogleMaps() {
    const available = window.google?.maps;
    if (available?.Map && available.marker?.AdvancedMarkerElement && available.geometry?.encoding) return Promise.resolve(available);
    if (mapState.sdkPromise) return mapState.sdkPromise;
    const key = $('map').dataset.browserKey;
    if (!key) return Promise.reject(new Error('The map is unavailable. You can still choose hubs, view schedules, and read directions.'));
    mapState.sdkPromise = new Promise((resolve, reject) => {
      const script = document.createElement('script');
      const callback = `shuttleScopeMapReady${++mapState.attempt}`;
      const timer = setTimeout(fail, 12000);
      function fail() {
        clearTimeout(timer);
        delete window[callback];
        script.remove();
        mapState.sdkPromise = null;
        reject(new Error('The map could not load. Check your connection and try Retry map.'));
      }
      window[callback] = () => {
        clearTimeout(timer);
        delete window[callback];
        resolve(window.google.maps);
      };
      script.async = true;
      script.onerror = fail;
      script.src = `https://maps.googleapis.com/maps/api/js?${new URLSearchParams({ key, loading: 'async', callback, libraries: 'geometry,marker,places', v: 'quarterly', language: 'en', region: 'US' })}`;
      document.head.append(script);
    });
    return mapState.sdkPromise;
  }
  function fitPoints(points) {
    if (!mapState.instance || !points.length) return;
    const bounds = new mapState.maps.LatLngBounds();
    points.forEach((point) => bounds.extend(point));
    mapState.instance.fitBounds(bounds, 40);
  }
  function fitMap() {
    fitPoints([
      ...state.hubs.map((hub) => hub.position),
      ...state.shuttles.filter(hasMarker).map(shuttle => shuttle.position),
      ...state.routes.flatMap((route) => route.stops.map((stop) => stop.position)),
      ...(directions.path || []),
      ...(mapState.itineraryPath || []),
      ...(mapState.origin ? [mapState.origin] : []),
    ]);
  }
  function addMarker(position, title, content, onClick, zIndex = 30) {
    const marker = new mapState.maps.marker.AdvancedMarkerElement({ map: mapState.instance, position, title, gmpClickable: true, zIndex, anchorTop: '-50%' });
    marker.append(content);
    const handler = onClick || (() => {
      mapState.info.setContent(text('span', marker.title));
      mapState.info.open({ map: mapState.instance, anchor: marker });
    });
    marker.addEventListener('gmp-click', handler);
    mapState.handlers.set(marker, handler);
    return marker;
  }
  function removeOverlay(overlay) {
    if (typeof overlay.setMap === 'function') overlay.setMap(null);
    else overlay.map = null;
    const handler = mapState.handlers.get(overlay);
    if (handler) overlay.removeEventListener('gmp-click', handler);
    mapState.handlers.delete(overlay);
    mapState.maps.event.clearInstanceListeners(overlay);
  }
  function clearOverlays() {
    mapState.overlays.forEach(removeOverlay);
    mapState.overlays = [];
  }
  function shuttleIcon() {
    const icon = text('span', '', 'shuttle-marker');
    const image = document.createElement('img');
    image.src = '/static/assets/logo.svg';
    image.alt = '';
    icon.append(image);
    return icon;
  }
  const fixClock = new Intl.DateTimeFormat('en-US', {
    month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', second: '2-digit',
    timeZone: 'America/Los_Angeles', timeZoneName: 'short',
  });
  const arrivalClock = new Intl.DateTimeFormat('en-US', {
    hour: 'numeric', minute: '2-digit', timeZone: 'America/Los_Angeles', timeZoneName: 'short',
  });
  const tracking = {positionRequest: 0, pollPending: false, feedFailed: false, rows: []};

  function hasMarker(shuttle) {
    return !tracking.feedFailed && shuttle.position && ['live', 'stale'].includes(shuttle.status);
  }

  function updateShuttleMarkers() {
    if (!mapState.instance) return;
    const visible = new Set();
    for (const shuttle of state.shuttles.filter(hasMarker)) {
      visible.add(shuttle.id);
      const status = shuttle.status === 'stale' ? 'Stale position' : 'Last update';
      const title = `Shuttle ${shuttle.id} · ${status} ${fixClock.format(new Date(shuttle.updatedAt))}`;
      let marker = mapState.shuttles.get(shuttle.id);
      if (!marker) {
        marker = addMarker(shuttle.position, title, shuttleIcon(), null, 40);
        mapState.shuttles.set(shuttle.id, marker);
      }
      marker.position = shuttle.position;
      marker.title = title;
      marker.firstElementChild.classList.toggle('stale', shuttle.status === 'stale');
    }
    for (const [id, marker] of mapState.shuttles) {
      if (visible.has(id)) continue;
      removeOverlay(marker);
      mapState.shuttles.delete(id);
    }
  }

  function renderMap() {
    if (!mapState.instance) return;
    clearOverlays();
    mapState.info?.close();
    const hubIds = new Set(state.hubs.map((hub) => hub.id));
    mapState.hubs.forEach((marker, id) => {
      if (!hubIds.has(id)) {
        removeOverlay(marker);
        mapState.hubs.delete(id);
      }
    });
    state.hubs.forEach((hub) => {
      const className = `hub-marker${hub.id === state.selected ? ' selected' : ''}`;
      const marker = mapState.hubs.get(hub.id);
      if (marker) {
        marker.position = hub.position;
        marker.title = `Select ${hub.name}`;
        marker.firstElementChild.className = className;
        marker.zIndex = hub.id === state.selected ? 100 : 50;
      } else {
        mapState.hubs.set(hub.id, addMarker(hub.position, `Select ${hub.name}`, text('span', 'H', className), () => selectHub(hub.id), hub.id === state.selected ? 100 : 50));
      }
    });
    routesAtHub(state.selected).forEach((route) => {
      const hub = state.hubs.find((item) => item.id === route.hubId);
      if (!hub) return;
      mapState.overlays.push(new mapState.maps.Polyline({ map: mapState.instance, path: [hub.position, ...route.stops.map((stop) => stop.position)], strokeOpacity: 0, icons: [{ icon: { path: 'M 0,-1 0,1', strokeColor: color('brand'), strokeOpacity: 0.65, scale: 3 }, offset: '0', repeat: '12px' }] }));
      route.stops.forEach((stop) => mapState.overlays.push(addMarker(stop.position, `Stop: ${stop.name}`, text('span', '', 'map-stop-marker'))));
    });
    updateShuttleMarkers();
    if (mapState.itineraryPath) mapState.overlays.push(new mapState.maps.Polyline({ map: mapState.instance, path: mapState.itineraryPath, strokeOpacity: 0, icons: [{ icon: { path: 'M 0,-1 0,1', strokeColor: color('accent'), strokeOpacity: 1, scale: 3 }, offset: '0', repeat: '12px' }] }));
    const origin = directions.path?.[0] || mapState.origin;
    if (origin) mapState.overlays.push(addMarker(origin, directions.path ? 'Directions starting point' : (origin.formattedAddress || 'Your selected location'), text('span', 'Y', 'map-origin-marker')));
    if (directions.path) mapState.overlays.push(new mapState.maps.Polyline({ map: mapState.instance, path: directions.path, strokeColor: color('brand'), strokeWeight: 5, strokeOpacity: 0.95, zIndex: 10 }));
  }
  async function initMap() {
    if (mapState.instance) return mapState.instance;
    if (mapState.ready) return mapState.ready;
    $('retry-map').disabled = true;
    $('map-status').textContent = 'Loading map…';
    mapState.ready = (async () => {
      try {
        const maps = await loadGoogleMaps();
        mapState.maps = maps;
        window.gm_authFailure = () => {
          clearOverlays();
          mapState.hubs.forEach(removeOverlay);
          mapState.hubs.clear();
          mapState.shuttles.forEach(removeOverlay);
          mapState.shuttles.clear();
          mapState.instance = null;
          mapState.ready = null;
          mapFailure('Google Maps access is unavailable. Check the map setup, then try Retry map. Hubs and schedules still work.');
        };
        mapState.instance = new maps.Map($('map'), {
          center: { lat: 37.37, lng: -121.95 }, zoom: 11, maxZoom: 18,
          mapId: $('map').dataset.mapId || 'DEMO_MAP_ID',
          mapTypeControl: false, streetViewControl: false, gestureHandling: 'cooperative',
          ...(maps.ColorScheme?.DARK ? { colorScheme: maps.ColorScheme.DARK } : {}),
        });
        mapState.info = new maps.InfoWindow();
        renderMap();
        fitMap();
        $('fit-map').disabled = false;
        $('retry-map').hidden = true;
        $('map-status').textContent = '';
        if (directions.path) {
          $('show-route').hidden = false;
          $('show-route').disabled = false;
          $('directions-map-status').textContent = 'Your route is shown on the shuttle map above.';
        }
        return mapState.instance;
      } catch (error) {
        mapState.instance = null;
        mapFailure(error.message);
        return null;
      }
    })();
    const result = await mapState.ready;
    mapState.ready = null;
    return result;
  }
  function routesAtHub(hubId) {
    return state.routes.filter(route => route.hubId === hubId || route.stops.some(stop => stop.hubId === hubId));
  }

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
      button.append(top, text('strong', hub.name), text('span', hub.address, 'address'), text('span', routes.length ? `${routes.length} shuttle ${routes.length === 1 ? 'route' : 'routes'}` : 'No shuttle routes scheduled', 'route-count'));
      button.addEventListener('click', () => selectHub(hub.id));
      list.append(button);
    }
  }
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
      empty.append(text('strong', 'No shuttles scheduled'), text('p', 'This hub is on the network, but has no assigned shuttle routes. Choose another pickup hub.'));
      panel.append(empty);
    }
    for (const route of routes) {
      const card = text('article', '', 'route-card');
      const top = text('div', '', 'route-top');
      const available = Math.max(0, route.capacity - route.riders);
      top.append(text('h3', `Shuttle ${route.shuttleId} · Route ${route.id}`, 'route-title'), text('span', available ? `${available} seats available` : 'Shuttle full', 'seats'));
      const times = text('div', '', 'times');
      const pickup = route.hubId === hub.id ? route : route.stops.find(stop => stop.hubId === hub.id);
      const pickupTime = pickup.departure || pickup.arrival;
      const departure = text('div', pickupTime ? time(pickupTime) : 'Unscheduled', 'time');
      departure.append(text('span', 'Departure', 'time-label'));
      const arrival = text('div', time(route.arrival), 'time');
      arrival.append(text('span', 'Arrival', 'time-label'));
      const line = text('div', '', 'journey-line');
      const minutes = (value) => { const [h, m] = value.split(':').map(Number); return h * 60 + m; };
      if (pickupTime) line.append(text('span', `${(minutes(route.arrival) - minutes(pickupTime) + 1440) % 1440} min`));
      times.append(departure, line, arrival);
      const stops = text('ol', '', 'stops');
      stops.setAttribute('aria-label', 'Scheduled stop order');
      [state.hubs.find(item => item.id === route.hubId), ...route.stops].filter(Boolean).forEach((stop) => stops.append(text('li', stop.name)));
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
  }
  function timestamp(value, formatter) {
    const element = text('time', formatter.format(new Date(value)));
    element.dateTime = value;
    return element;
  }

  function showPosition(element, shuttle, route) {
    const onRoute = shuttle?.routeId === route.id;
    const status = onRoute && !tracking.feedFailed ? shuttle.status : 'unavailable';
    const label = {live: 'Live position', stale: 'Stale position', unavailable: 'Position unavailable'};
    element.textContent = label[status] || label.unavailable;
    if (onRoute && shuttle.updatedAt) element.append(' · Last update ', timestamp(shuttle.updatedAt, fixClock));
    return status;
  }

  async function showArrival(element, route, hubId, signal) {
    try {
      const eta = await request(`/api/map/routes/${route.id}/eta?hubId=${encodeURIComponent(hubId)}`, {signal});
      if (signal.aborted) return;
      if (eta.status === 'arrived') element.textContent = 'At this pickup hub';
      else if (eta.status === 'passed') element.textContent = 'Already passed this pickup hub';
      else if (eta.status === 'live' && eta.arrivalAt) {
        element.replaceChildren('Estimated arrival ', timestamp(eta.arrivalAt, arrivalClock));
        element.append(eta.source === 'google_routes' ? ' · Google Routes' : ' · Distance estimate');
      } else element.textContent = 'ETA unavailable';
    } catch {
      if (!signal.aborted) element.textContent = 'ETA unavailable';
    }
  }

  function updateTrackingRows() {
    for (const row of tracking.rows) {
      const shuttle = state.shuttles.find(item => item.id === row.route.shuttleId);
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
      tracking.rows.push({route, position, eta, pending: null});
    }
    $('tracking-heading').hidden = !panel.children.length;
    updateTrackingRows();
  }

  async function readPositions() {
    const requestId = ++tracking.positionRequest;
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
  async function refreshArrivalAlert() {
    if ($('commute-panel')?.dataset.authenticated !== 'true') return;
    const id = ++alertRequest;
    const element = $('arrival-alert');
    let message = '';
    try {
      const { alert } = await request('/api/employee/arrival-alert');
      if (alert) message = alert.minutes === 0
        ? `${alert.shuttle} is at ${alert.hub}.`
        : `${alert.shuttle} is near ${alert.hub}. Estimated arrival in ${alert.minutes} min.`;
    } catch {
      // Hide the last estimate when the latest update cannot be checked.
    }
    if (id !== alertRequest) return;
    if (element.textContent !== message) element.textContent = message;
    element.hidden = !message;
  }

  async function pollTracking() {
    if (document.hidden || !state.loaded || state.loading || tracking.pollPending) return;
    tracking.pollPending = true;
    try {
      await Promise.all([readPositions(), refreshArrivalAlert()]);
      updateShuttleMarkers();
      updateTrackingRows();
      updateHeroLiveStat();
    } finally {
      tracking.pollPending = false;
    }
  }

  function selectHub(id, announce = true) {
    if (state.selected !== id && mapState.itineraryPath) {
      mapState.itineraryPath = null;
      $('map-status').textContent = '';
    }
    state.selected = id;
    const url = new URL(location.href);
    if (id) url.searchParams.set('hub', id); else url.searchParams.delete('hub');
    history.replaceState(null, '', url);
    // Keep keyboard focus on the equivalent hub button when rendering selection.
    const focusedHub = document.activeElement.closest?.('.hub-card');
    const index = focusedHub ? [...$('hub-list').children].indexOf(focusedHub) : -1;
    renderHubs(); renderSchedule(); renderTracking();
    updateDirectionsHub(state.hubs.find((hub) => hub.id === id));
    updateNearbyHub(state.hubs.find((hub) => hub.id === id));
    renderMap();
    if (index >= 0) $('hub-list').children[index]?.focus({ preventScroll: true });
    const hub = state.hubs.find((item) => item.id === id);
    if (hub) setFlapText(hub.name);
    if (announce && hub) setStatus(`Showing schedules for ${hub.name}.`);
  }
  async function loadNetwork() {
    if (state.loading) return;
    state.loading = true;
    $('refresh').disabled = true;
    $('workspace').setAttribute('aria-busy', 'true');
    setStatus(state.loaded ? 'Refreshing network… Existing data stays visible.' : 'Loading shuttle network…');
    try {
      const [network] = await Promise.all([request('/api/map/network'), readPositions(), refreshArrivalAlert()]);
      state.hubs = network.hubs;
      state.routes = network.routes;
      if (!state.hubs.some((hub) => hub.id === state.selected)) state.selected = state.hubs[0]?.id || null;
      state.loaded = true;
      nearby.cache.clear();
      selectHub(state.selected, false);
      fitMap();
      updateWelcomeStage();
      $('updated').textContent = `Loaded ${new Intl.DateTimeFormat('en-US', { hour: 'numeric', minute: '2-digit', timeZone: 'America/Los_Angeles', timeZoneName: 'short' }).format(new Date())}`;
      setStatus(tracking.feedFailed ? 'Schedules loaded. Shuttle positions are unavailable; refresh to try again.' : `${state.hubs.length} pickup hubs · ${state.routes.length} shuttle ${state.routes.length === 1 ? 'route' : 'routes'}`);
    } catch (error) {
      setStatus(`${error.message} ${state.loaded ? 'Showing the previously loaded network.' : 'Use Refresh network to retry.'}`, true);
      if (!state.loaded) {
        $('hub-list').replaceChildren(text('p', 'Pickup hubs could not load. Use Refresh network to try again.', 'empty'));
        $('schedule').replaceChildren(text('p', 'Schedules will appear when the network is available.', 'empty'));
      }
    } finally {
      state.loading = false;
      $('refresh').disabled = false;
      $('workspace').setAttribute('aria-busy', 'false');
    }
  }
  function nearestBusy(busy) {
    state.nearestBusy = busy;
    $('locate').disabled = busy;
    $('find-address').disabled = busy;
    $('find-coordinates').disabled = busy;
    $('street-address').setAttribute('aria-busy', String(busy));
    $('coordinates').setAttribute('aria-busy', String(busy));
  }
  async function findNearest(position, version) {
    state.nearestController?.abort();
    state.nearestController = new AbortController();
    try {
      const result = await request('/api/map/hubs/nearest', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(position), signal: state.nearestController.signal });
      if (version !== state.nearestVersion) return;
      if (!state.loaded) await loadNetwork();
      if (!state.hubs.some((hub) => hub.id === result.hub.id)) throw new Error('The network has changed. Refresh the network and try again.');
      if (version !== state.nearestVersion) return;
      const resolvedOrigin = result.origin || position;
      const label = resolvedOrigin.formattedAddress || position.address || `${resolvedOrigin.lat}, ${resolvedOrigin.lng}`;
      directions.resolvedOrigin = {label, lat: resolvedOrigin.lat, lng: resolvedOrigin.lng};
      $('directions-origin').value = label;
      $('directions-origin').setAttribute('aria-invalid', 'false');
      $('directions-error').textContent = '';
      clearDirections('Starting point updated. Choose a travel mode.', false);
      selectHub(result.hub.id);
      const originLabel = resolvedOrigin.formattedAddress ? `Address: ${resolvedOrigin.formattedAddress}. ` : '';
      $('location-status').textContent = `${originLabel}${result.hub.name} is ${number.format(result.distanceKm)} km away in a straight line.`;
      mapState.origin = resolvedOrigin;
      renderMap();
      fitPoints([resolvedOrigin, result.hub.position]);
    } catch (error) {
      if (version === state.nearestVersion) $('location-status').textContent = error.message;
    } finally {
      if (version === state.nearestVersion) nearestBusy(false);
    }
  }
  $('refresh').addEventListener('click', loadNetwork);
  $('fit-map').addEventListener('click', fitMap);
  $('retry-map').addEventListener('click', () => { void initMap(); });
  $('show-route').addEventListener('click', () => {
    if (!directions.path || !mapState.instance) return;
    fitPoints(directions.path);
    $('map-heading').scrollIntoView({ behavior: 'auto', block: 'start' });
    $('map-heading').focus({ preventScroll: true });
  });
  $('locate').addEventListener('click', () => {
    if (state.nearestBusy) return;
    if (!navigator.geolocation) {
      $('location-status').textContent = 'Location is unavailable in this browser. Use coordinates instead.';
      return;
    }
    const version = ++state.nearestVersion;
    nearestBusy(true);
    $('location-status').textContent = 'Waiting for your location…';
    navigator.geolocation.getCurrentPosition((result) => {
      if (version !== state.nearestVersion) return;
      $('location-status').textContent = 'Finding your nearest hub…';
      findNearest({ lat: result.coords.latitude, lng: result.coords.longitude }, version);
    }, (error) => {
      if (version !== state.nearestVersion) return;
      nearestBusy(false);
      $('location-status').textContent = error.code === 1 ? 'Location access was denied. Use coordinates instead, or allow location in your browser.' : 'Could not get your location. Try again or use coordinates instead.';
    }, { enableHighAccuracy: false, timeout: 10000, maximumAge: 60000 });
  });
  $('coordinates').addEventListener('submit', (event) => {
    event.preventDefault();
    if (state.nearestBusy) return;
    const fields = [['latitude', 'Latitude', 90], ['longitude', 'Longitude', 180]];
    let invalid;
    const values = fields.map(([id, name, limit]) => {
      const field = $(id);
      const value = field.value.trim();
      const valid = value !== '' && /^[-+]?(?:\d+\.?\d*|\.\d+)$/.test(value) && Number.isFinite(Number(value)) && Math.abs(Number(value)) <= limit;
      field.setAttribute('aria-invalid', String(!valid));
      if (!valid && !invalid) invalid = { field, message: `${name} must be a number from ${-limit} to ${limit}.` };
      return Number(value);
    });
    $('coordinate-error').textContent = invalid?.message || '';
    if (invalid) { invalid.field.focus(); return; }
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
    if (!valid) { field.focus(); return; }
    nearestBusy(true);
    $('location-status').textContent = 'Finding your nearest hub…';
    state.nearestController?.abort();
    state.nearestController = new AbortController();
    const version = ++state.nearestVersion;
    findNearest({ address }, version);
  });
  // Directions belong to the selected hub and input values, never to a stale response.
  const directions = { resolvedOrigin: null, hub: null, signature: '', version: 0, controller: null, pending: false, path: null };
  function directionsMessage(message, error = false) {
    $('directions-status').textContent = message;
    $('directions-status').classList.toggle('error', error);
  }
  function clearDirections(message, redraw = true) {
    directions.version += 1;
    directions.controller?.abort();
    directions.pending = false;
    $('directions-form').setAttribute('aria-busy', 'false');
    $('get-directions').disabled = !directions.hub;
    directions.path = null;
    if (mapState.itineraryPath) $('map-status').textContent = '';
    mapState.itineraryPath = null;
    $('show-route').hidden = true;
    if (redraw) renderMap();
    $('directions-map-status').textContent = '';
    $('directions-results').replaceChildren(text('p', 'Enter a starting address to see travel time, distance, and directions to the selected hub.', 'empty'));
    directionsMessage(message);
  }
  function updateDirectionsHub(hub) {
    const signature = hub ? JSON.stringify([hub.id, hub.name, hub.position]) : '';
    directions.hub = hub || null;
    $('directions-destination').textContent = hub ? `To: ${hub.name}` : 'Choose a pickup hub above.';
    if (signature !== directions.signature) {
      directions.signature = signature;
      clearDirections(hub ? 'Ready for your starting address.' : 'Select a hub to get started.', false);
    }
    $('get-directions').disabled = !hub || directions.pending;
  }
  async function drawDirections(route, version) {
    const encoded = route.polyline?.encodedPolyline;
    if (!encoded) {
      $('directions-map-status').textContent = 'No map path was returned. Your travel instructions are still available.';
      return;
    }
    $('directions-map-status').textContent = 'Adding your route to the shuttle map…';
    try {
      const sharedMap = await initMap();
      if (version !== directions.version) return;
      if (!sharedMap) throw new Error('The map is unavailable. Read the directions below or use the Google Maps link.');
      const path = mapState.maps.geometry.encoding.decodePath(encoded);
      if (path.length < 2) throw new Error('The route path is unavailable. Use the Google Maps link for navigation.');
      directions.path = path;
      renderMap();
      fitPoints(path);
      $('directions-map-status').textContent = 'Your route is shown on the shuttle map above.';
      $('show-route').hidden = false;
      $('show-route').disabled = false;
    } catch (error) {
      if (version === directions.version) $('directions-map-status').textContent = error.message;
    }
  }
  const stopClock = new Intl.DateTimeFormat('en-US', {
    hour: 'numeric', minute: '2-digit', timeZone: 'America/Los_Angeles', timeZoneName: 'short',
  });
  function transitStop(stop, stamp) {
    const at = Date.parse(stamp);
    if (!stop?.name) return '';
    return Number.isFinite(at) ? `${stop.name} at ${stopClock.format(at)}` : stop.name;
  }
  function renderDirections(route, hub, origin, mode) {
    const results = $('directions-results');
    results.replaceChildren();
    const heading = text('h3', `Your route to ${hub.name}`);
    const duration = /^([0-9]+(?:\.[0-9]+)?)s$/.exec(route.duration || '');
    const durationLabel = duration ? `${Math.max(1, Math.ceil(Number(duration[1]) / 60))} min` : 'Travel time unavailable';
    const distanceLabel = typeof route.distanceMeters === 'number' ? `${number.format(route.distanceMeters / 1000)} km` : 'Distance unavailable';
    results.append(heading, text('p', `${durationLabel} · ${distanceLabel} · ${{ WALK: 'Walking', BICYCLE: 'Cycling', TRANSIT: 'Transit', DRIVE: 'Driving' }[mode]}`, 'directions-summary'));
    const attribution = text('p', 'Google Maps', 'google-attribution');
    attribution.setAttribute('translate', 'no');
    results.append(attribution);
    const link = text('a', 'Open trip in Google Maps', 'directions-link');
    const params = new URLSearchParams({ api: '1', origin, destination: `${hub.position.lat},${hub.position.lng}`, travelmode: { WALK: 'walking', BICYCLE: 'bicycling', TRANSIT: 'transit', DRIVE: 'driving' }[mode] });
    link.href = `https://www.google.com/maps/dir/?${params}`;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    results.append(link);
    for (const warning of route.warnings || []) results.append(text('p', warning, 'directions-warning'));
    const steps = (route.legs || []).flatMap((leg) => leg.steps || []);
    const list = text('ol', '', 'directions-steps');
    list.setAttribute('aria-label', 'Travel instructions');
    for (const step of steps) {
      const transit = step.transitDetails;
      let instruction = step.navigationInstruction?.instructions;
      if (transit) {
        const line = transit.transitLine?.nameShort || transit.transitLine?.name || 'transit';
        const from = transitStop(transit.stopDetails?.departureStop, transit.stopDetails?.departureTime);
        const to = transitStop(transit.stopDetails?.arrivalStop, transit.stopDetails?.arrivalTime);
        instruction = `Take ${line}${transit.headsign ? ` toward ${transit.headsign}` : ''}${from ? ` from ${from}` : ''}${to ? ` to ${to}` : ''}.`;
      }
      if (instruction) list.append(text('li', instruction));
    }
    if (list.children.length) results.append(list);
    else results.append(text('p', 'Detailed instructions were not returned. Use the Google Maps link for navigation.', 'directions-help'));
    results.append(text('p', 'Travel time is an estimate to the pickup hub, not a guarantee of catching your shuttle.', 'directions-help'));
  }
  $('directions-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    if (event.isComposing || directions.pending) return;
    const field = $('directions-origin');
    const origin = field.value.trim();
    const invalid = !origin || origin.length > 500;
    field.setAttribute('aria-invalid', String(invalid));
    $('directions-error').textContent = invalid ? 'Enter a starting address of 500 characters or fewer.' : '';
    if (invalid) { field.focus(); return; }
    if (!directions.hub) { directionsMessage('Select a pickup hub above first.', true); return; }
    clearDirections('Finding directions…');
    const version = directions.version;
    const hub = directions.hub;
    const mode = document.querySelector('input[name="travelMode"]:checked').value;
    const resolved = directions.resolvedOrigin;
    const body = {origin: resolved?.label === origin ? {lat: resolved.lat, lng: resolved.lng} : origin, travelMode: mode};
    const departure = $('transit-departure').value;
    if (mode === 'TRANSIT' && departure) body.departureTime = new Date(departure).toISOString();
    directions.controller = new AbortController();
    directions.pending = true;
    $('get-directions').disabled = true;
    $('directions-form').setAttribute('aria-busy', 'true');
    $('directions-results').replaceChildren(text('p', 'Finding your route…', 'empty'));
    try {
      const data = await request(`/api/map/hubs/${encodeURIComponent(hub.id)}/directions`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal: directions.controller.signal });
      if (version !== directions.version) return;
      if (!Array.isArray(data.routes)) throw new Error('Directions could not be read. Try again.');
      if (!data.routes.length) {
        $('directions-results').replaceChildren(text('p', 'No route found for this trip. Try a different starting address or travel mode.', 'empty'));
        directionsMessage('No route found. Change your address or travel mode and try again.');
        return;
      }
      renderDirections(data.routes[0], hub, origin, mode);
      directionsMessage(`Directions ready for ${hub.name}.`);
      // Map loading has its own timeout and does not block readable directions.
      void drawDirections(data.routes[0], version);
    } catch (error) {
      if (version !== directions.version) return;
      const message = error.message === 'Google Maps is not configured.' ? 'Directions are not configured yet. The project owner needs to enable Google Routes for this feature.' : error.message;
      $('directions-results').replaceChildren(text('p', 'Your route could not load. Keep your address and try Get directions again.', 'empty'));
      directionsMessage(message, true);
    } finally {
      if (version === directions.version) {
        directions.pending = false;
        $('get-directions').disabled = !directions.hub;
        $('directions-form').setAttribute('aria-busy', 'false');
      }
    }
  });
  $('directions-origin').addEventListener('input', () => {
    $('directions-origin').setAttribute('aria-invalid', 'false');
    $('directions-error').textContent = '';
    clearDirections('Starting address changed. Get directions to update your trip.');
  });
  document.querySelectorAll('input[name="travelMode"]').forEach((input) => input.addEventListener('change', () => {
    $('transit-departure-label').hidden = input.value !== 'TRANSIT';
    clearDirections('Travel mode changed. Get directions to update your trip.');
  }));
  $('transit-departure').addEventListener('input', () => clearDirections('Departure changed. Get directions to update your trip.'));

  // Nearby parking, public transit, cafés, and restaurants for the selected pickup hub.
  const NEARBY_LABELS = {
    parking: 'parking & park-and-ride lots',
    transit: 'public transit stops & stations',
    cafe: 'cafés',
    restaurant: 'restaurants',
  };
  const nearby = { category: 'parking', hub: null, version: 0, controller: null, cache: new Map() };

  function distanceKm(a, b) {
    if (!a || !b || !Number.isFinite(a.lat) || !Number.isFinite(a.lng) || !Number.isFinite(b.lat) || !Number.isFinite(b.lng)) return null;
    const toRad = (deg) => (deg * Math.PI) / 180;
    const dLat = toRad(b.lat - a.lat);
    const dLng = toRad(b.lng - a.lng);
    const h = Math.sin(dLat / 2) ** 2 + Math.cos(toRad(a.lat)) * Math.cos(toRad(b.lat)) * Math.sin(dLng / 2) ** 2;
    return 12742 * Math.asin(Math.sqrt(Math.min(1, h)));
  }

  function formatPlaceDistance(hubPos, location) {
    if (!location) return null;
    const lat = typeof location.latitude === 'number' ? location.latitude : location.lat;
    const lng = typeof location.longitude === 'number' ? location.longitude : location.lng;
    const km = distanceKm(hubPos, { lat, lng });
    if (km === null) return null;
    return km < 1 ? `${Math.round(km * 1000)} m from hub` : `${number.format(km)} km from hub`;
  }

  function classifyParking(options) {
    if (!options || typeof options !== 'object') {
      return { status: 'unknown', label: 'Fee unknown', details: [] };
    }
    const freeMap = [
      ['freeParkingLot', 'Free lot'],
      ['freeGarageParking', 'Free garage'],
      ['freeStreetParking', 'Free street'],
    ];
    const paidMap = [
      ['paidParkingLot', 'Paid lot'],
      ['paidGarageParking', 'Paid garage'],
      ['paidStreetParking', 'Paid street'],
      ['valetParking', 'Valet'],
    ];
    const freeLabels = freeMap.filter(([k]) => options[k] === true).map(([, label]) => label);
    const paidLabels = paidMap.filter(([k]) => options[k] === true).map(([, label]) => label);
    if (freeLabels.length && !paidLabels.length) {
      return { status: 'free', label: 'Free parking', details: freeLabels };
    }
    if (paidLabels.length && !freeLabels.length) {
      return { status: 'paid', label: 'Paid parking', details: paidLabels };
    }
    if (freeLabels.length && paidLabels.length) {
      return { status: 'mixed', label: 'Free & paid options', details: [...freeLabels, ...paidLabels] };
    }
    return { status: 'unknown', label: 'Fee unknown', details: [] };
  }

  function transitBadgeLabel(types) {
    if (!Array.isArray(types)) return 'Transit stop';
    if (types.includes('subway_station')) return 'Subway / BART';
    if (types.includes('train_station')) return 'Train station';
    if (types.includes('light_rail_station')) return 'Light rail';
    if (types.includes('bus_stop')) return 'Bus stop';
    return 'Transit station';
  }

  function setNearbyStatus(message, error = false, showRetry = false) {
    const status = $('nearby-status');
    const retry = $('nearby-retry');
    if (status) {
      status.textContent = message;
      status.classList.toggle('error', error);
    }
    if (retry) retry.hidden = !showRetry;
  }

  function renderNearbyHubNotes(hub) {
    const notes = $('nearby-hub-notes');
    if (!notes) return;
    notes.replaceChildren();
    if (!hub) return;
    const items = [
      ['Parking prices & access', hub.parking || 'No operator parking rates or access notes entered for this hub yet.'],
      ['Bike parking', hub.bikeParking || 'No operator bike-parking notes entered for this hub yet.'],
    ];
    items.forEach(([title, body]) => {
      const card = text('div', '', 'nearby-note-card');
      card.append(text('strong', title), text('p', body));
      notes.append(card);
    });
  }

  function renderNearbyResults(places, hub, category) {
    const grid = $('nearby-results');
    if (!grid) return;
    grid.replaceChildren();
    if (!places.length) {
      grid.append(text('p', `No nearby ${NEARBY_LABELS[category] || 'places'} found within 1 km of ${hub.name}.`, 'empty'));
      setNearbyStatus(`No ${NEARBY_LABELS[category] || 'places'} returned within 1 km of ${hub.name}.`);
      return;
    }
    places.forEach((place) => {
      const card = text('article', '', 'nearby-card');
      const titleText = typeof place.displayName === 'string'
        ? place.displayName
        : (place.displayName?.text || 'Unnamed location');
      const tags = text('div', '', 'nearby-tags');
      if (category === 'parking') {
        const types = Array.isArray(place.types) ? place.types : [];
        if (types.includes('park_and_ride')) {
          tags.append(text('span', 'Park & Ride', 'tag'));
        }
        const info = classifyParking(place.parkingOptions);
        tags.append(text('span', info.label, `parking-badge ${info.status}`));
        info.details.forEach((detail) => tags.append(text('span', detail, 'tag')));
      } else if (category === 'transit') {
        tags.append(text('span', transitBadgeLabel(place.types), 'tag'));
      } else if (category === 'cafe') {
        tags.append(text('span', 'Café', 'tag'));
      } else if (category === 'restaurant') {
        tags.append(text('span', 'Restaurant', 'tag'));
      }
      card.append(text('h3', titleText), tags);
      const distLabel = formatPlaceDistance(hub.position, place.location);
      if (distLabel) card.append(text('p', distLabel, 'nearby-meta'));
      if (place.formattedAddress) card.append(text('p', place.formattedAddress, 'nearby-meta'));

      const actions = text('div', '', 'nearby-actions');
      if (typeof place.googleMapsUri === 'string' && place.googleMapsUri.startsWith('https://')) {
        const link = text('a', 'View on Google Maps', 'directions-link');
        link.href = place.googleMapsUri;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        actions.append(link);
      }
      const attrNames = Array.isArray(place.attributions)
        ? place.attributions.map((a) => a?.provider).filter(Boolean)
        : [];
      const attr = text('span', attrNames.length ? `Google Maps · ${attrNames.join(', ')}` : 'Google Maps', 'google-attribution');
      attr.setAttribute('translate', 'no');
      actions.append(attr);
      card.append(actions);
      grid.append(card);
    });
    setNearbyStatus(`Showing ${places.length} nearby ${NEARBY_LABELS[category] || 'places'} within 1 km of ${hub.name}.`);
  }

  async function loadNearby(hub, category, { force = false } = {}) {
    if (!$('nearby-panel')) return;
    nearby.version += 1;
    nearby.controller?.abort();
    const version = nearby.version;
    if (!hub) {
      $('nearby-hub-label').textContent = 'Choose a pickup hub above to explore parking, transit, and nearby spots.';
      $('nearby-results').replaceChildren(text('p', 'Select a pickup hub to view nearby parking, transit stops, cafés, and restaurants.', 'empty'));
      setNearbyStatus('Select a hub to load nearby parking and places.');
      return;
    }
    $('nearby-hub-label').textContent = `Within 1 km of ${hub.name}`;
    const cacheKey = `${hub.id}:${category}`;
    if (!force && nearby.cache.has(cacheKey)) {
      renderNearbyResults(nearby.cache.get(cacheKey), hub, category);
      return;
    }
    nearby.controller = new AbortController();
    setNearbyStatus(`Loading nearby ${NEARBY_LABELS[category] || 'places'}…`);
    $('nearby-results').replaceChildren(text('p', `Finding nearby ${NEARBY_LABELS[category] || 'places'}…`, 'empty'));
    try {
      const data = await request(
        `/api/map/hubs/${encodeURIComponent(hub.id)}/nearby?category=${encodeURIComponent(category)}`,
        { signal: nearby.controller.signal },
      );
      if (version !== nearby.version || !$('nearby-panel')) return;
      if (!Array.isArray(data.places)) throw new Error('Nearby places could not be read. Try again.');
      nearby.cache.set(cacheKey, data.places);
      renderNearbyResults(data.places, hub, category);
    } catch (error) {
      if (version !== nearby.version || !$('nearby-panel')) return;
      const msg = error.message === 'Google Maps is not configured.'
        ? 'Nearby places search is not configured yet. Configure GOOGLE_MAPS_API_KEY with Places API (New) to load live nearby results.'
        : error.message;
      $('nearby-results').replaceChildren(text('p', 'Nearby places could not load. Hub parking and bike notes above remain available.', 'empty'));
      setNearbyStatus(msg, true, true);
    }
  }

  function updateNearbyHub(hub) {
    nearby.hub = hub || null;
    renderNearbyHubNotes(nearby.hub);
    void loadNearby(nearby.hub, nearby.category);
  }

  document.querySelectorAll('.nearby-tab').forEach((button) => {
    button.addEventListener('click', () => {
      const category = button.dataset.nearbyCategory;
      if (!category || category === nearby.category) return;
      nearby.category = category;
      document.querySelectorAll('.nearby-tab').forEach((tab) => {
        tab.setAttribute('aria-pressed', String(tab === button));
      });
      void loadNearby(nearby.hub, nearby.category);
    });
  });

  $('nearby-retry')?.addEventListener('click', () => {
    if (nearby.hub) void loadNearby(nearby.hub, nearby.category, { force: true });
  });

  // Kinetic welcome stage: Solari split-flap board, live Pacific clock, SVG station inspector, marquee & scroll rail.
  function setFlapText(phrase) {
    const board = $('flap-board');
    if (!board) return;
    let clean = (phrase || 'BAY AREA SHUTTLE')
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '')
      .toUpperCase()
      .replace(/[^A-Z0-9 ./-]/g, ' ')
      .replace(/\s+/g, ' ')
      .trim();
    if (clean.length > 22 && clean.includes(' / ')) {
      clean = clean.split(' / ')[0].trim();
    }
    if (clean.length > 22) {
      const cut = clean.slice(0, 22);
      const lastSpace = cut.lastIndexOf(' ');
      clean = (lastSpace > 8 ? cut.slice(0, lastSpace) : cut).trim();
    }
    if (board.dataset.current === clean) return;
    board.dataset.current = clean;
    board.replaceChildren();
    Array.from(clean).forEach((ch, idx) => {
      const tile = text('span', ch === ' ' ? '' : ch, ch === ' ' ? 'flap-tile is-space' : 'flap-tile is-flipping');
      tile.style.animationDelay = `${Math.min(idx * 24, 360)}ms`;
      board.append(tile);
    });
  }

  const pacificClock = new Intl.DateTimeFormat('en-US', {
    hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
    timeZone: 'America/Los_Angeles', timeZoneName: 'short',
  });
  function updateClock() {
    const el = $('live-pacific-clock');
    if (el) el.textContent = pacificClock.format(new Date());
  }

  function updateHeroLiveStat() {
    const el = $('hero-live-stat');
    if (!el) return;
    const liveCount = state.shuttles.filter((s) => s.status === 'live').length;
    el.replaceChildren();
    const dot = text('span', '', 'live-dot');
    dot.setAttribute('aria-hidden', 'true');
    el.append(dot, tracking.feedFailed ? 'Offline' : liveCount ? `${liveCount} live` : 'Standby');
  }

  function updateWelcomeStage() {
    const hubStat = $('hero-hub-stat');
    const routeStat = $('hero-route-stat');
    if (hubStat) hubStat.textContent = String(state.hubs.length);
    if (routeStat) routeStat.textContent = String(state.routes.length);
    updateHeroLiveStat();

    const ticker = $('ticker-primary');
    if (ticker && state.hubs.length) {
      const buildGroup = (hidden) => {
        const group = text('span', '', 'ticker-group');
        if (hidden) group.setAttribute('aria-hidden', 'true');
        state.hubs.forEach((hub) => {
          const routes = routesAtHub(hub.id);
          const item = document.createElement('span');
          const b = text('b', hub.name.toUpperCase());
          const summary = routes.length
            ? ` · NEXT ${time(routes[0].departure)} · ${Math.max(0, routes[0].capacity - routes[0].riders)} SEATS`
            : ` · ${hub.type.replace('_', ' ')}`;
          item.append(b, summary);
          group.append(item);
        });
        if (state.hubs.length < 3) {
          const item = document.createElement('span');
          item.append(text('b', 'PACIFIC TIME'), ' · LIVE NETWORK DISPATCH');
          group.append(item);
        }
        return group;
      };
      ticker.replaceChildren(buildGroup(false), buildGroup(true));
    }
  }

  const readout = $('diagram-readout');
  const stations = document.querySelectorAll('.svg-station');
  function inspectStation(node) {
    if (!readout || !node) return;
    stations.forEach((item) => item.classList.remove('is-active'));
    node.classList.add('is-active');
    readout.replaceChildren(
      text('strong', node.dataset.station || 'ShuttleScope Corridor'),
      text('span', node.dataset.detail || ''),
    );
  }
  stations.forEach((node) => {
    node.addEventListener('mouseenter', () => inspectStation(node));
    node.addEventListener('focus', () => inspectStation(node));
    node.addEventListener('click', () => {
      inspectStation(node);
      const label = (node.dataset.station || '').toLowerCase();
      const match = state.hubs.find((hub) => {
        const name = hub.name.toLowerCase();
        return name.includes(label.split(' ')[0]) || label.includes(name.split(' ')[0]);
      });
      if (match) selectHub(match.id);
    });
  });

  const scrollBar = $('scroll-progress');
  const heroSchematic = $('hero-schematic');
  const reducedMotion = Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches);
  const revealTargets = !reducedMotion && typeof IntersectionObserver === 'function'
    ? ['#nearby-panel', '.directions-panel', '#commute-panel']
      .map((sel) => document.querySelector(sel))
      .filter(Boolean)
    : [];

  function revealVisibleSections() {
    if (!revealTargets.length) return;
    const cutoff = (window.innerHeight || 900) + 100;
    revealTargets.forEach((el) => {
      if (el.classList.contains('reveal-visible')) return;
      const rect = el.getBoundingClientRect?.();
      if (rect && rect.height > 0 && rect.top <= cutoff) {
        el.classList.add('reveal-visible');
        el.classList.remove('reveal-pending');
      }
    });
  }

  function updateScrollEffects() {
    if (scrollBar) {
      const doc = document.documentElement;
      const max = Math.max(1, doc.scrollHeight - window.innerHeight);
      const pct = Math.min(100, Math.max(0, (window.scrollY / max) * 100));
      scrollBar.style.width = `${pct.toFixed(1)}%`;
    }
    if (heroSchematic && !reducedMotion) {
      const y = window.scrollY;
      if (window.innerWidth >= 1025 && y > 0 && y < 760) {
        const shift = Math.min(18, y * 0.04);
        heroSchematic.style.transform = `translate3d(0, ${shift.toFixed(1)}px, 0)`;
      } else if (heroSchematic.style.transform) {
        heroSchematic.style.transform = '';
      }
    }
    revealVisibleSections();
  }

  let scrollTicking = false;
  window.addEventListener('scroll', () => {
    if (typeof requestAnimationFrame !== 'function') {
      updateScrollEffects();
      return;
    }
    if (scrollTicking) return;
    scrollTicking = true;
    requestAnimationFrame(() => {
      scrollTicking = false;
      updateScrollEffects();
    });
  }, { passive: true });
  updateScrollEffects();

  if (revealTargets.length) {
    document.documentElement.classList.add('has-reveal');
    revealTargets.forEach((el) => el.classList.add('reveal-ready', 'reveal-pending'));
    revealVisibleSections();
    const observer = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        entry.target.classList.add('reveal-visible');
        entry.target.classList.remove('reveal-pending');
        observer.unobserve(entry.target);
      });
    }, { threshold: 0, rootMargin: '120px 0px 80px 0px' });
    revealTargets.filter((el) => el.classList.contains('reveal-pending')).forEach((el) => observer.observe(el));
    window.addEventListener('hashchange', revealVisibleSections);
  }

  function focusQuickJump() {
    const details = document.querySelector('.coordinate-details');
    if (details) details.open = true;
    const target = $('nearest-address') || $('hub-list');
    $('workspace')?.scrollIntoView({ behavior: reducedMotion ? 'auto' : 'smooth', block: 'start' });
    target?.focus();
  }
  $('quick-jump-btn')?.addEventListener('click', focusQuickJump);
  $('workbench-command-trigger')?.addEventListener('click', focusQuickJump);
  document.addEventListener('keydown', (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
      event.preventDefault();
      focusQuickJump();
    }
  });

  setFlapText('BAY AREA SHUTTLE');
  updateClock();
  if (!/jsdom/i.test(navigator.userAgent)) {
    window.setInterval(updateClock, 1000);
  }

  window.addEventListener('offline', () => setStatus('You are offline. Showing any previously loaded network. Reconnect and refresh to update.', true));
  $('refresh').disabled = false;
  $('locate').disabled = false;
  window.setInterval(pollTracking, 10000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) void pollTracking(); });
  void initMap();
  loadNetwork();

  // Authenticated employee profile + multimodal commute planner.
  const commutePanel = $('commute-panel');
  if (commutePanel && commutePanel.dataset.authenticated === 'true') {
    const csrfToken = () => document.querySelector('meta[name="csrf-token"]')?.content || '';
    $('commute-guest-note').hidden = true;
    $('commute-authenticated').hidden = false;

    function renderEmployeeState(profile) {
      $('home-address-input').value = profile.home?.address || '';
      $('home-lat-input').value = profile.home?.latitude ?? '';
      $('home-lng-input').value = profile.home?.longitude ?? '';
      $('commute-company-destination').textContent = profile.company
        ? `Work destination: ${profile.company.name} — ${profile.company.address}`
        : 'Work destination is not configured by an administrator yet.';

      const assignBox = $('employee-assignment');
      assignBox.replaceChildren();
      if (profile.assignedHub || profile.assignedRoute) {
        if (profile.assignedHub) assignBox.append(text('p', `Assigned pickup hub: ${profile.assignedHub.name} (${profile.assignedHub.address})`));
        if (profile.assignedRoute) {
          const route = profile.assignedRoute;
          assignBox.append(text('p', `Assigned route: ${route.name} · ${route.shuttleName || 'Shuttle ' + route.shuttleId}`));
          const departure = route.pickupDepartureTime ? time(route.pickupDepartureTime) : 'Time unavailable';
          assignBox.append(text('p', `Your pickup departure: ${departure}`));
          assignBox.append(text('p', `Expected office arrival: ${time(route.arrivalTime)}${route.destinationName ? ' · ' + route.destinationName : ''}`));
          assignBox.append(text('p', `${route.availableSeats} seats available`));
        }
        if (profile.assignedRoute?.isActive === false || profile.assignedHub?.isActive === false) {
          assignBox.append(text('p', 'This assignment is currently suspended by your administrator. Check back or plan another commute.', 'field-error'));
        }
      } else {
        assignBox.append(text('p', 'No shuttle route assigned yet. Explore nearby pickup hubs below or plan a commute.'));
      }

      const nearbyBox = $('employee-nearby-hubs');
      nearbyBox.replaceChildren();
      if (profile.nearbyHubs?.length) {
        nearbyBox.append(text('h4', 'Nearby configured pickup hubs'));
        profile.nearbyHubs.slice(0, 4).forEach((hub) => {
          const card = text('article', '', 'admin-card');
          const distLabel = hub.distanceKm !== null ? `${number.format(hub.distanceKm)} km away` : 'Save coordinates to compute distance';
          card.append(text('strong', `${hub.name} · ${distLabel}`), text('p', hub.address, 'muted'));
          if (hub.routes?.length) {
            const first = hub.routes[0];
            card.append(text('p', `Next shuttle: ${first.departureTime}–${first.arrivalTime} · ${first.availableSeats} seats open`, 'muted'));
          }
          const btn = text('button', 'Select on map', 'button secondary compact');
          btn.type = 'button';
          btn.addEventListener('click', () => selectHub(String(hub.id)));
          card.append(btn);
          nearbyBox.append(card);
        });
      }
    }

    function renderItineraries(result) {
      const container = $('commute-results');
      container.replaceChildren();
      if (result.limitations?.length) {
        result.limitations.forEach((msg) => container.append(text('p', msg, 'directions-warning')));
      }
      if (!result.itineraries?.length) {
        container.append(text('p', 'No feasible itineraries matched your request.', 'empty'));
        return;
      }
      if (result.serviceDate) container.append(text('p', `Travel date ${result.serviceDate} · Pacific time`, 'muted'));
      result.itineraries.forEach((it) => {
        const card = text('article', '', 'admin-card');
        card.append(
          text('strong', `#${it.rank} · ${it.scenario}`),
          text('p', `${it.departureTime || '--:--'} → ${it.arrivalTime || '--:--'} · ${it.totalDurationMinutes} min total · ${it.transferCount} transfers · ${number.format(it.walkingDistanceMeters / 1000)} km walk`, 'route-count'),
        );
        if (it.warnings?.length) {
          it.warnings.forEach((w) => card.append(text('p', w, 'muted')));
        }
        const totalMins = Math.max(1, it.legs.reduce((sum, leg) => sum + (Number(leg.durationMinutes) || 0), 0));
        const gantt = text('div', '', 'commute-gantt');
        gantt.setAttribute('aria-hidden', 'true');
        it.legs.forEach((leg) => {
          const mins = Math.max(1, Number(leg.durationMinutes) || 0);
          const cls = leg.mode === 'SHUTTLE' ? 'leg-shuttle' : leg.mode === 'BART' ? 'leg-bart' : leg.mode === 'BUS' ? 'leg-bus' : '';
          const seg = text('span', `${leg.mode} ${mins}m`, `commute-gantt-leg ${cls}`.trim());
          seg.style.flex = `${Math.max(1, mins)} 1 ${Math.max(54, Math.round((mins / totalMins) * 260))}px`;
          gantt.append(seg);
        });
        card.append(gantt);
        const legsList = text('ol', '', 'commute-legs');
        it.legs.forEach((leg) => {
          const provider = {
            bart_api: 'BART timetable', google_transit_schedule: 'Google transit timetable',
            shuttle_schedule: leg.isScheduled ? 'Company shuttle timetable' : 'Estimated shuttle stop time',
            google_routes: 'Google route estimate',
            bart_estimated: 'Estimated BART times', distance_estimate: 'Distance-based estimate',
          }[leg.source] || (leg.timeKind === 'scheduled' ? 'Scheduled' : 'Estimated');
          const clock = (instant, fallback) => instant && instant.slice(0, 10) !== result.serviceDate
            ? `${instant.slice(0, 10)} ${fallback}` : fallback || '--';
          const item = text('li', `${leg.mode}: ${leg.origin.name} → ${leg.destination.name} (${clock(leg.departureAt, leg.departureTime)}–${clock(leg.arrivalAt, leg.arrivalTime)}, ${leg.durationMinutes} min, ${provider})`);
          if (leg.availableSeats !== null && leg.availableSeats !== undefined) {
            item.append(text('span', ` · ${leg.availableSeats} seats open`, 'muted'));
          }
          if (leg.instructions?.length) {
            const details = document.createElement('details');
            details.append(text('summary', 'Directions and transfers'));
            const steps = text('ol', '');
            leg.instructions.forEach((instruction) => steps.append(text('li', instruction)));
            details.append(steps);
            item.append(details);
          }
          legsList.append(item);
        });
        card.append(legsList);

        const mapBtn = text('button', 'Preview stops on network map', 'button secondary compact');
        mapBtn.type = 'button';
        mapBtn.addEventListener('click', async () => {
          const points = it.legs.flatMap((leg) => [leg.origin, leg.destination])
            .filter((point) => Number.isFinite(point?.lat) && Number.isFinite(point?.lng))
            .map(({ lat, lng }) => ({ lat, lng }));
          if (points.length < 2) return;
          if (!await initMap()) {
            mapBtn.textContent = 'Map unavailable — stop details are listed above';
            return;
          }
          clearDirections('Showing commute stops. Get directions to calculate a route to your hub.', false);
          mapState.itineraryPath = points;
          renderMap();
          fitPoints(points);
          $('map-status').textContent = 'Commute preview connects stops only; it does not show the traveled route.';
          $('map-heading').scrollIntoView({ behavior: 'auto', block: 'start' });
          $('map-heading').focus({ preventScroll: true });
        });
        card.append(mapBtn);
        container.append(card);
      });
    }

    request('/api/employee/profile').then(renderEmployeeState).catch((err) => {
      $('home-address-status').textContent = err.message;
    });

    $('home-address-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      $('home-address-status').textContent = 'Saving home address…';
      try {
        const updated = await request('/api/employee/home-address', {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken() },
          body: JSON.stringify({
            address: $('home-address-input').value,
            latitude: $('home-lat-input').value || null,
            longitude: $('home-lng-input').value || null,
          }),
        });
        renderEmployeeState(updated);
        $('home-address-status').textContent = updated.warning || 'Home address saved.';
      } catch (err) {
        $('home-address-status').textContent = err.message;
      }
    });

    $('commute-plan-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const modes = [...document.querySelectorAll('input[name="commuteMode"]:checked')].map((el) => el.value);
      $('commute-plan-status').textContent = 'Planning multimodal routes…';
      try {
        const result = await request('/api/commute/plan', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken() },
          body: JSON.stringify({
            timeMode: $('commute-time-mode').value,
            targetTime: $('commute-target-time').value,
            serviceDate: $('commute-service-date').value || undefined,
            preference: $('commute-preference').value,
            modes,
          }),
        }, 30000);
        renderItineraries(result);
        $('commute-plan-status').textContent = `${result.itineraries.length} feasible option(s) found.`;
      } catch (err) {
        $('commute-results').replaceChildren();
        $('commute-plan-status').textContent = err.message;
      }
    });
  }
})();
