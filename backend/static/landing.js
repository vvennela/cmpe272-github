(() => {
  'use strict';
  const byId = (id) => document.getElementById('landing-' + id);
  const address = byId('address');
  const locate = byId('locate');
  const submit = byId('submit');
  const status = byId('status');
  const board = byId('board');
  const result = byId('result');
  const timeZone = 'America/Los_Angeles';
  let networkRequest;
  let knownHubs = new Map();

  async function request(path, body) {
    const options = { signal: AbortSignal.timeout(15000) };
    if (body) Object.assign(options, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    const response = await fetch('/api/map' + path, options);
    if (!response.ok) {
      if (response.status === 422 && path === '/hubs/nearest') {
        throw new Error('Address not found. Try including the city or select a pickup hub.');
      }
      throw new Error('Hub lookup is unavailable right now. Try again or select a listed hub.');
    }
    return response.json();
  }

  function getNetwork() {
    networkRequest ??= request('/network').then((network) => {
      knownHubs = new Map(network.hubs.map((hub) => [hub.name.toLowerCase(), hub]));
      byId('suggestions').replaceChildren(...network.hubs.flatMap((hub) => {
        const option = (value, label) => new Option(label, value);
        return [option(hub.name, hub.address), option(hub.address, hub.name)];
      }));
      byId('hub-count').textContent = network.hubs.length;
      byId('route-count').textContent = network.routes.length;
      byId('metrics').hidden = false;
      return network;
    }).catch(() => {
      networkRequest = null;
      return null;
    });
    return networkRequest;
  }

  function busy(active) {
    locate.disabled = submit.disabled = active;
    board.setAttribute('aria-busy', String(active));
    byId('loading').hidden = !active;
    if (active) {
      byId('empty').hidden = true;
      result.hidden = true;
    }
  }

  function distance(meters) {
    return meters < 1000 ? Math.round(meters) + ' m' : (meters / 1000).toFixed(1) + ' km';
  }

  function minutes(time) {
    const [hours, mins, seconds = 0] = time.split(':').map(Number);
    return hours * 60 + mins + seconds / 60;
  }

  function schedule(routes, hubId, now) {
    const pickups = routes.flatMap((route) => {
      const stop = route.stops.find((item) => item.hubId === hubId);
      const time = route.hubId === hubId ? route.departure : stop?.departure || stop?.arrival;
      return time ? [{ route, time }] : [];
    }).sort((a, b) => minutes(a.time) - minutes(b.time));
    const current = now.toLocaleTimeString('en-GB', { timeZone, hour12: false });
    const next = pickups.find((pickup) => minutes(pickup.time) >= minutes(current));
    const latest = pickups.filter((pickup) => minutes(pickup.time) < minutes(current)).at(-1);
    return { next, latest, hasService: pickups.length > 0 };
  }

  function scheduledTime(value) {
    const [hours, mins] = value.split(':').map(Number);
    return (hours % 12 || 12) + ':' + String(mins).padStart(2, '0') + (hours < 12 ? ' AM PT' : ' PM PT');
  }

  async function liveEta(pickup, hubId) {
    try {
      const tracking = await request('/routes/' + pickup.route.id + '/eta?hubId=' + encodeURIComponent(hubId));
      if (tracking.status === 'arrived') return 'At pickup';
      if (tracking.status === 'live' && tracking.arrivalAt) {
        const remaining = Math.ceil((Date.parse(tracking.arrivalAt) - Date.now()) / 60000);
        if (Number.isFinite(remaining)) return Math.max(0, remaining) + ' min';
      }
    } catch {
      // The timetable is still useful when tracking is unavailable.
    }
    return null;
  }

  async function walking(origin, hubId) {
    const response = await request('/hubs/' + hubId + '/directions', { origin, travelMode: 'WALK' });
    const route = response.routes[0];
    const duration = /^([0-9]+(?:\.[0-9]+)?)s$/.exec(route?.duration || '');
    if (!duration || !Number.isFinite(route.distanceMeters)) return null;
    return Math.max(1, Math.ceil(Number(duration[1]) / 60)) + ' min · ' + distance(route.distanceMeters);
  }

  async function showMatch(match) {
    const now = new Date();
    const network = await getNetwork();
    const timetable = schedule(network?.routes || [], match.hub.id, now);
    const pickup = timetable.next || timetable.latest;
    byId('hub-name').textContent = match.hub.name;
    byId('hub-address').textContent = match.hub.address;
    byId('walk-label').textContent = match.origin ? 'Distance to hub' : 'Starting point';
    byId('walk').textContent = match.origin ? distance(match.distanceKm * 1000) + ' straight line' : 'At selected hub';
    byId('time-label').textContent = 'Next scheduled departure';
    byId('time').textContent = timetable.next ? scheduledTime(timetable.next.time)
      : !network ? 'Schedule unavailable' : timetable.hasService ? 'No later times today' : 'No scheduled service';
    const destination = pickup?.route.stops.at(-1)?.name;
    byId('route').textContent = destination ? 'Route toward ' + destination : '';
    byId('loading').hidden = true;
    result.hidden = false;
    status.textContent = 'Pickup hub found.';
    await Promise.all([
      match.origin && walking({ lat: match.origin.lat, lng: match.origin.lng }, match.hub.id).then((walk) => {
        if (!walk) return;
        byId('walk-label').textContent = 'Walk to hub';
        byId('walk').textContent = walk;
      }).catch(() => {}),
      pickup && liveEta(pickup, match.hub.id).then((eta) => {
        if (!eta) return;
        if (timetable.next) byId('route').textContent += (destination ? ' · ' : '') + 'Scheduled ' + scheduledTime(timetable.next.time);
        byId('time-label').textContent = 'Live shuttle ETA';
        byId('time').textContent = eta;
      }),
    ]);
  }

  async function lookup(input) {
    status.textContent = 'Finding your pickup hub…';
    try {
      await showMatch(input.hub ? input : await request('/hubs/nearest', input));
    } catch (error) {
      status.textContent = error.name === 'TimeoutError' ? 'Lookup timed out. Try again.' : error.message;
      byId('empty').hidden = false;
    } finally {
      busy(false);
    }
  }

  function offerAddress(message) {
    status.textContent = message;
    byId('empty').hidden = false;
    busy(false);
    address.focus();
  }

  locate.addEventListener('click', () => {
    busy(true);
    status.textContent = 'Waiting for your location…';
    if (!navigator.geolocation) {
      offerAddress('Location is unavailable. Enter your starting address instead.');
      return;
    }
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => lookup({ lat: coords.latitude, lng: coords.longitude }),
      (error) => offerAddress(error.code === 1
        ? 'Location access was denied. Enter your starting address instead.'
        : 'We couldn’t get your location. Enter your starting address instead.'),
      { timeout: 10000, maximumAge: 60000 },
    );
  });

  byId('search').addEventListener('submit', (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    const query = address.value.trim();
    if (!query) {
      status.textContent = 'Enter a starting address or pickup hub.';
      address.focus();
      return;
    }
    busy(true);
    const key = query.toLowerCase();
    const hub = knownHubs.get(key) || [...knownHubs.values()].find((item) => item.address?.toLowerCase() === key);
    lookup(hub ? { hub } : { address: query });
  });

  locate.disabled = submit.disabled = false;
  getNetwork();
})();
