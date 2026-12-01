(() => {
  'use strict';

  const ctx = window.ShuttleScopeDashboard;
  const { $, text, number, request, mapState, directions } = ctx;

  // Display a directions status or error message in the directions panel.
  function directionsMessage(message, error = false) {
    $('directions-status').textContent = message;
    $('directions-status').classList.toggle('error', error);
  }

  // Cancel any in-flight directions request and clear stale geometry/results.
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
    if (redraw) ctx.renderMap();
    $('directions-map-status').textContent = '';
    $('directions-results').replaceChildren(
      text('p', 'Enter a starting address to see travel time, distance, and directions to the selected hub.', 'empty'),
    );
    directionsMessage(message);
  }

  // Sync the directions destination label and state when the selected hub changes.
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

  // Decode and draw a route polyline onto the shared dashboard map if still current.
  async function drawDirections(route, version) {
    if (ctx.demoMap && Array.isArray(route.demoPath)) {
      directions.path = route.demoPath;
      ctx.renderMap();
      $('directions-map-status').textContent = 'Sample connection shown on the network diagram.';
      $('show-route').hidden = false;
      $('show-route').disabled = false;
      return;
    }
    const encoded = route.polyline?.encodedPolyline;
    if (!encoded) {
      $('directions-map-status').textContent = 'No map path was returned. Your travel instructions are still available.';
      return;
    }
    $('directions-map-status').textContent = 'Adding your route to the shuttle map…';
    try {
      const sharedMap = await ctx.initMap();
      if (version !== directions.version) return;
      if (!sharedMap) throw new Error('The map is unavailable. Read the directions below or use the Google Maps link.');
      const path = mapState.maps.geometry.encoding.decodePath(encoded);
      if (path.length < 2) throw new Error('The route path is unavailable. Use the Google Maps link for navigation.');
      directions.path = path;
      ctx.renderMap();
      ctx.fitPoints(path);
      $('directions-map-status').textContent = 'Your route is shown on the shuttle map above.';
      $('show-route').hidden = false;
      $('show-route').disabled = false;
    } catch (error) {
      if (version === directions.version) $('directions-map-status').textContent = error.message;
    }
  }

  const stopClock = new Intl.DateTimeFormat('en-US', {
    hour: 'numeric',
    minute: '2-digit',
    timeZone: 'America/Los_Angeles',
    timeZoneName: 'short',
  });

  // Format a transit stop name with its Pacific time arrival or departure stamp.
  function transitStop(stop, stamp) {
    const at = Date.parse(stamp);
    if (!stop?.name) return '';
    return Number.isFinite(at) ? `${stop.name} at ${stopClock.format(at)}` : stop.name;
  }

  // Render duration, distance, Google Maps link, and step-by-step instructions for a route.
  function renderDirections(route, hub, origin, mode) {
    const results = $('directions-results');
    results.replaceChildren();

    const heading = text('h3', `Your route to ${hub.name}`);
    const duration = /^([0-9]+(?:\.[0-9]+)?)s$/.exec(route.duration || '');
    const durationLabel = duration ? `${Math.max(1, Math.ceil(Number(duration[1]) / 60))} min` : 'Travel time unavailable';
    const distanceLabel = typeof route.distanceMeters === 'number'
      ? `${number.format(route.distanceMeters / 1000)} km`
      : 'Distance unavailable';
    const modeLabel = { WALK: 'Walking', BICYCLE: 'Cycling', TRANSIT: 'Transit', DRIVE: 'Driving' }[mode];
    results.append(heading, text('p', `${durationLabel} · ${distanceLabel} · ${modeLabel}`, 'directions-summary'));

    const attribution = text('p', ctx.demoMap ? 'Class demo sample' : 'Google Maps', 'google-attribution');
    attribution.setAttribute('translate', 'no');
    results.append(attribution);

    const link = text('a', 'Open trip in Google Maps', 'directions-link');
    const params = new URLSearchParams({
      api: '1',
      origin,
      destination: `${hub.position.lat},${hub.position.lng}`,
      travelmode: { WALK: 'walking', BICYCLE: 'bicycling', TRANSIT: 'transit', DRIVE: 'driving' }[mode],
    });
    link.href = `https://www.google.com/maps/dir/?${params}`;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    if (!ctx.demoMap) results.append(link);

    for (const warning of route.warnings || []) {
      results.append(text('p', warning, 'directions-warning'));
    }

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

    if (list.children.length) {
      results.append(list);
    } else {
      results.append(text('p', 'Detailed instructions were not returned. Use the Google Maps link for navigation.', 'directions-help'));
    }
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
    if (invalid) {
      field.focus();
      return;
    }
    if (!directions.hub) {
      directionsMessage('Select a pickup hub above first.', true);
      return;
    }

    clearDirections('Finding directions…');
    const version = directions.version;
    const hub = directions.hub;
    const mode = document.querySelector('input[name="travelMode"]:checked').value;
    const resolved = directions.resolvedOrigin;
    const body = {
      origin: resolved?.label === origin ? { lat: resolved.lat, lng: resolved.lng } : origin,
      travelMode: mode,
    };
    const departure = $('transit-departure').value;
    if (mode === 'TRANSIT' && departure) body.departureTime = new Date(departure).toISOString();

    directions.controller = new AbortController();
    directions.pending = true;
    $('get-directions').disabled = true;
    $('directions-form').setAttribute('aria-busy', 'true');
    $('directions-results').replaceChildren(text('p', 'Finding your route…', 'empty'));

    try {
      const data = await request(
        `/api/map/hubs/${encodeURIComponent(hub.id)}/directions`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
          signal: directions.controller.signal,
        },
      );
      if (version !== directions.version) return;
      if (!Array.isArray(data.routes)) throw new Error('Directions could not be read. Try again.');
      if (!data.routes.length) {
        $('directions-results').replaceChildren(
          text('p', 'No route found for this trip. Try a different starting address or travel mode.', 'empty'),
        );
        directionsMessage('No route found. Change your address or travel mode and try again.');
        return;
      }
      renderDirections(data.routes[0], hub, origin, mode);
      directionsMessage(`Directions ready for ${hub.name}.`);
      // Map loading has its own timeout and does not block readable directions.
      void drawDirections(data.routes[0], version);
    } catch (error) {
      if (version !== directions.version) return;
      const message = error.message === 'Google Maps is not configured.'
        ? 'Directions are not configured yet. The project owner needs to enable Google Routes for this feature.'
        : error.message;
      $('directions-results').replaceChildren(
        text('p', 'Your route could not load. Keep your address and try Get directions again.', 'empty'),
      );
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

  document.querySelectorAll('input[name="travelMode"]').forEach((input) => {
    input.addEventListener('change', () => {
      $('transit-departure-label').hidden = input.value !== 'TRANSIT';
      clearDirections('Travel mode changed. Get directions to update your trip.');
    });
  });

  $('transit-departure').addEventListener('input', () => {
    clearDirections('Departure changed. Get directions to update your trip.');
  });

  Object.assign(ctx, {
    directionsMessage,
    clearDirections,
    updateDirectionsHub,
  });
})();
