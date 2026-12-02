(() => {
  'use strict';

  const ctx = window.ShuttleScopeDashboard;
  const { $, text, color, fixClock, state, mapState, tracking, directions } = ctx;

  const demoMap = $('map')?.dataset.demoMap === 'true';
  let networkReceived;
  const initialNetwork = new Promise(resolve => { networkReceived = resolve; });

  function renderDemoNetwork(container = $('map')) {
    const hubs = state.hubs;
    const stopped = state.routes.flatMap((route) => route.stops.map((stop) => stop.position));
    const vehicles = state.shuttles.filter(hasMarker);
    const path = directions.path || [];
    const points = [...hubs.map((hub) => hub.position), ...stopped, ...vehicles.map((vehicle) => vehicle.position), ...path];
    if (!points.length) {
      container.replaceChildren(text('p', 'Waiting for demo network data…', 'map-placeholder'));
      return;
    }
    const left = Math.min(...points.map((point) => point.lng));
    const top = Math.max(...points.map((point) => point.lat));
    const spanX = Math.max(0.01, Math.max(...points.map((point) => point.lng)) - left);
    const spanY = Math.max(0.01, top - Math.min(...points.map((point) => point.lat)));
    const project = (point) => [13 + 74 * (point.lng - left) / spanX, 14 + 72 * (top - point.lat) / spanY];
    const plot = document.createElement('canvas');
    plot.width = 800;
    plot.height = 480;
    plot.setAttribute('aria-hidden', 'true');
    const canvas = plot.getContext('2d');
    function line(positions, stroke, dashed) {
      const coordinates = positions.map(project);
      if (!canvas) return;
      canvas.beginPath();
      for (const [x, y] of coordinates) canvas.lineTo(x * 8, y * 4.8);
      canvas.strokeStyle = stroke;
      canvas.lineWidth = 3.5;
      canvas.setLineDash(dashed ? [8, 6] : []);
      canvas.stroke();
    }
    for (const route of state.routes) {
      const hub = hubs.find((item) => item.id === route.hubId);
      if (hub) line([hub.position, ...route.stops.map((stop) => stop.position)], '#adc7ed', true);
    }
    if (path.length > 1) line(path, '#fff4df', false);
    container.replaceChildren(plot);
    function pin(element, point) {
      const [left, top] = project(point);
      element.style.left = left + '%';
      element.style.top = top + '%';
      container.append(element);
    }
    for (const hub of hubs) {
      const button = text('button', hub.name, 'demo-map-pin');
      button.type = 'button';
      button.dataset.hub = hub.id;
      button.setAttribute('aria-pressed', String(hub.id === state.selected));
      button.addEventListener('click', () => {
        ctx.selectHub(hub.id);
        container.querySelector('[aria-pressed="true"]')?.focus({preventScroll: true});
      });
      pin(button, hub.position);
    }
    for (const vehicle of vehicles) {
      const marker = shuttleIcon();
      marker.classList.add('demo-map-vehicle');
      marker.classList.toggle('stale', vehicle.status === 'stale');
      marker.title = 'Shuttle ' + vehicle.id + ' · ' + vehicle.status;
      marker.setAttribute('role', 'img');
      marker.setAttribute('aria-label', marker.title);
      pin(marker, vehicle.position);
    }
  }

  // Show the map placeholder and fallback controls when Google Maps fails or is unconfigured.
  function mapFailure(message) {
    $('map-status').textContent = message;
    $('fit-map').disabled = true;
    $('retry-map').hidden = false;
    $('retry-map').disabled = false;
    $('map').replaceChildren(text('p', 'Map unavailable', 'map-placeholder'));
    const preview = $('network-preview');
    if (preview) {
      preview.hidden = false;
      $('map').inert = true;
      if (state.loaded) renderDemoNetwork(preview);
    }
  }

  // Load the browser-restricted Google Maps SDK once and share the pending promise.
  function loadGoogleMaps() {
    const available = window.google?.maps;
    if (available?.Map && available.marker?.AdvancedMarkerElement && available.geometry?.encoding) {
      return Promise.resolve(available);
    }
    if (mapState.sdkPromise) return mapState.sdkPromise;

    const key = $('map').dataset.browserKey;
    if (!key) {
      return Promise.reject(new Error('The map is unavailable. You can still choose hubs, view schedules, and read directions.'));
    }

    mapState.sdkPromise = new Promise((resolve, reject) => {
      const script = document.createElement('script');
      const callback = `shuttleScopeMapReady${++mapState.attempt}`;
      const timer = setTimeout(fail, 12000);

      // Clean up the temporary callback script and reject when loading times out or errors.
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
      script.src = `https://maps.googleapis.com/maps/api/js?${new URLSearchParams({
        key,
        loading: 'async',
        callback,
        libraries: 'geometry,marker',
        v: 'quarterly',
        language: 'en',
        region: 'US',
      })}`;
      document.head.append(script);
    });

    return mapState.sdkPromise;
  }

  // Fit the map viewport around an array of {lat, lng} points.
  // Never zoom past street level: fitting one point (or two that coincide) would otherwise jump to
  // maximum zoom and show blurry, still-loading tiles.
  const FIT_MAX_ZOOM = 15;
  function fitPoints(points) {
    if (!mapState.instance || !points.length) return;
    const map = mapState.instance;
    const bounds = new mapState.maps.LatLngBounds();
    points.forEach((point) => bounds.extend(point));
    map.fitBounds(bounds, 40);
    mapState.maps.event?.addListenerOnce?.(map, 'idle', () => {
      if (map.getZoom() > FIT_MAX_ZOOM) map.setZoom(FIT_MAX_ZOOM);
    });
  }

  // Return true when a shuttle has a visible live or stale GPS position.
  function hasMarker(shuttle) {
    return !tracking.feedFailed && shuttle.position && ['live', 'stale'].includes(shuttle.status);
  }

  // Fit the map viewport to all visible hubs, shuttles, stops, and active paths.
  function fitMap() {
    fitPoints([
      ...(mapState.employeeLayer?.points || []),
      ...state.hubs.map((hub) => hub.position),
      ...state.shuttles.filter(hasMarker).map((shuttle) => shuttle.position),
      ...state.routes.flatMap((route) => route.stops.map((stop) => stop.position)),
      ...(directions.path || []),
      ...(mapState.origin ? [mapState.origin] : []),
    ]);
  }

  const roadPaths = new Map();

  function visibleRoutes() {
    const selected = ctx.routesAtHub(state.selected);
    const assigned = state.routes.find(route => route.id === $('map').dataset.riderRoute);
    return assigned && !selected.includes(assigned) ? [...selected, assigned] : selected;
  }

  function roadPath(route) {
    if (!route.stops.length || route.stops.length > 26) return null;
    const origin = state.hubs.find((hub) => hub.id === route.hubId)?.position;
    const key = JSON.stringify([origin, ...route.stops.map((stop) => stop.position)]);
    let entry = roadPaths.get(route.id);
    if (entry?.key !== key) {
      entry = { key, path: null, pending: false, retryAt: 0, delay: 10000 };
      roadPaths.set(route.id, entry);
    }
    if (!entry.path && !entry.pending && Date.now() >= entry.retryAt) {
      void loadRoadPath(route.id, entry);
    }
    return entry.path;
  }

  async function loadRoadPath(id, entry) {
    entry.pending = true;
    try {
      const { path } = await ctx.request(`/api/map/routes/${encodeURIComponent(id)}/path`);
      const points = path && mapState.maps.geometry.encoding.decodePath(path);
      if (points?.length >= 2) entry.path = points;
    } catch {
      // Keep the stop-to-stop line while the provider is unavailable.
    } finally {
      entry.pending = false;
    }
    if (!entry.path) {
      entry.retryAt = Date.now() + entry.delay;
      entry.delay = Math.min(entry.delay * 2, 60000);
    } else if (roadPaths.get(id) === entry && visibleRoutes().some((route) => route.id === id)) {
      renderMap();
    }
  }

  function refreshRoadPaths() {
    if (mapState.instance) visibleRoutes().forEach(roadPath);
  }

  // Create a clickable AdvancedMarkerElement with custom DOM content.
  function addMarker(position, title, content, onClick, zIndex = 30) {
    const marker = new mapState.maps.marker.AdvancedMarkerElement({
      map: mapState.instance,
      position,
      title,
      gmpClickable: true,
      zIndex,
      anchorTop: '-50%',
    });
    marker.append(content);
    const handler = onClick || (() => {
      mapState.info.setContent(text('span', marker.title, 'map-info'));
      mapState.info.open({ map: mapState.instance, anchor: marker });
    });
    marker.addEventListener('gmp-click', handler);
    mapState.handlers.set(marker, handler);
    return marker;
  }

  // Detach a marker or polyline overlay and release its event listeners.
  function removeOverlay(overlay) {
    if (typeof overlay.setMap === 'function') overlay.setMap(null);
    else overlay.map = null;
    const handler = mapState.handlers.get(overlay);
    if (handler) overlay.removeEventListener('gmp-click', handler);
    mapState.handlers.delete(overlay);
    mapState.maps.event.clearInstanceListeners(overlay);
  }

  // Remove all temporary map overlays (routes, stops, origin, itineraries).
  function clearOverlays() {
    mapState.overlays.forEach(removeOverlay);
    mapState.overlays = [];
  }

  // Build the DOM icon element used for live shuttle map markers.
  function shuttleIcon() {
    const icon = text('span', '', 'shuttle-marker');
    const image = document.createElement('img');
    image.src = '/static/assets/logo.svg';
    image.alt = '';
    icon.append(image);
    return icon;
  }

  // Sync map shuttle markers with the latest GPS positions without recreating existing markers.
  function updateShuttleMarkers() {
    if (!mapState.instance) return;
    const visible = new Set();

    for (const shuttle of state.shuttles.filter(hasMarker)) {
      visible.add(shuttle.id);
      const status = shuttle.status === 'stale' ? 'Stale position' : 'Last update';
      const title = `Shuttle ${shuttle.id} · ${status} ${fixClock.format(new Date(shuttle.updatedAt))}`;
      let marker = mapState.shuttles.get(shuttle.id);
      if (!marker) {
        marker = addMarker(shuttle.position, title, shuttleIcon(), null, 110);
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

  // Synchronize hub markers, selected route stop connections, shuttles, and directions on one map.
  function renderMap() {
    if (demoMap) { renderDemoNetwork(); return; }
    const preview = $('network-preview');
    if (preview && !preview.hidden && state.loaded) renderDemoNetwork(preview);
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
        mapState.hubs.set(
          hub.id,
          addMarker(hub.position, `Select ${hub.name}`, text('span', 'H', className), () => ctx.selectHub(hub.id), hub.id === state.selected ? 100 : 50),
        );
      }
    });

    visibleRoutes().forEach((route) => {
      const hub = state.hubs.find((item) => item.id === route.hubId);
      if (!hub) return;
      const road = roadPath(route);
      // The road path when we have it; straight dashed stop-to-stop segments until then.
      mapState.overlays.push(new mapState.maps.Polyline(road ? {
        map: mapState.instance,
        path: road,
        strokeColor: color('brand'),
        strokeOpacity: 0.75,
        strokeWeight: 4,
      } : {
        map: mapState.instance,
        path: [hub.position, ...route.stops.map((stop) => stop.position)],
        strokeOpacity: 0,
        icons: [{ icon: { path: 'M 0,-1 0,1', strokeColor: color('brand'), strokeOpacity: 0.65, scale: 3 }, offset: '0', repeat: '12px' }],
      }));
      route.stops.forEach((stop) => mapState.overlays.push(addMarker(stop.position, `Stop: ${stop.name}`, text('span', '', 'map-stop-marker'))));
    });

    updateShuttleMarkers();

    const origin = directions.path?.[0] || mapState.origin;
    if (origin) {
      mapState.overlays.push(addMarker(
        origin,
        directions.path ? 'Directions starting point' : (origin.formattedAddress || 'Your selected location'),
        text('span', 'Y', 'map-origin-marker'),
      ));
    }

    if (directions.path) {
      mapState.overlays.push(new mapState.maps.Polyline({
        map: mapState.instance,
        path: directions.path,
        strokeColor: color('brand'),
        strokeWeight: 5,
        strokeOpacity: 0.95,
        zIndex: 10,
      }));
    }
  }

  // Initialize the shared Google Map instance once and handle SDK/auth fallback.
  async function initMap() {
    if (demoMap) {
      $('map-status').textContent = 'Class demo diagram · Sample routes and positions';
      renderDemoNetwork();
      return null;
    }
    if (mapState.instance) return mapState.instance;
    if (mapState.ready) return mapState.ready;

    $('retry-map').disabled = true;
    $('map-status').textContent = 'Loading map…';

    mapState.ready = (async () => {
      try {
        const [maps] = await Promise.all([loadGoogleMaps(), initialNetwork]);
        mapState.maps = maps;
        $('map').inert = true;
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
          center: { lat: 37.37, lng: -121.95 },
          zoom: 11,
          maxZoom: 18,
          mapId: $('map').dataset.mapId || 'DEMO_MAP_ID',
          mapTypeControl: false,
          streetViewControl: false,
          gestureHandling: 'cooperative',
          ...(maps.ColorScheme?.DARK ? { colorScheme: maps.ColorScheme.DARK } : {}),
        });
        const instance = mapState.instance;
        const ready = instance.addListener('tilesloaded', () => {
          if (mapState.instance !== instance) return;
          if ($('network-preview')) $('network-preview').hidden = true;
          $('map').inert = false;
          $('map-status').textContent = '';
          ready.remove();
        });
        const employeeLabel = $('network-employee-count');
        if (employeeLabel && typeof EmployeeMapLayer !== 'undefined') {
          mapState.employeeLayer = new EmployeeMapLayer(mapState.instance, employeeLabel);
          void mapState.employeeLayer.refresh().then(() => {
            if (mapState.instance && !directions.path) fitMap();
          });
        }
        // Compact label without Google's header/close bar; a click on the map dismisses it.
        mapState.info = new maps.InfoWindow({ headerDisabled: true });
        mapState.instance.addListener('click', () => mapState.info.close());
        renderMap();
        fitMap();
        $('fit-map').disabled = false;
        $('retry-map').hidden = true;
        $('map-status').textContent = 'Loading street map…';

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

  Object.assign(ctx, {
    demoMap,
    networkReceived,
    loadGoogleMaps,
    fitPoints,
    fitMap,
    hasMarker,
    updateShuttleMarkers,
    refreshRoadPaths,
    renderMap,
    initMap,
  });
})();
