(() => {
  'use strict';

  const ctx = window.ShuttleScopeDashboard;
  const { $, text, number, distanceKm, request, nearby } = ctx;

  // Nearby parking, Park-and-Ride, public transit, cafés, and restaurants for the selected hub.
  const NEARBY_LABELS = {
    parking: 'parking & park-and-ride lots',
    transit: 'public transit stops & stations',
    cafe: 'cafés',
    restaurant: 'restaurants',
  };

  // Format the straight-line distance from a pickup hub to a nearby place.
  function formatPlaceDistance(hubPos, location) {
    if (!location) return null;
    const lat = typeof location.latitude === 'number' ? location.latitude : location.lat;
    const lng = typeof location.longitude === 'number' ? location.longitude : location.lng;
    const km = distanceKm(hubPos, { lat, lng });
    if (km === null) return null;
    return km < 1 ? `${Math.round(km * 1000)} m from hub` : `${number.format(km)} km from hub`;
  }

  // Classify Google Places parkingOptions flags into free, paid, mixed, or unknown.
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

  // Return a concise human-readable transit mode badge from Google Places types.
  function transitBadgeLabel(types) {
    if (!Array.isArray(types)) return 'Transit stop';
    if (types.includes('subway_station')) return 'Subway / BART';
    if (types.includes('train_station')) return 'Train station';
    if (types.includes('light_rail_station')) return 'Light rail';
    if (types.includes('bus_stop')) return 'Bus stop';
    return 'Transit station';
  }

  // Update the nearby panel status message and Retry button visibility.
  function setNearbyStatus(message, error = false, showRetry = false) {
    const status = $('nearby-status');
    const retry = $('nearby-retry');
    if (status) {
      status.textContent = message;
      status.classList.toggle('error', error);
    }
    if (retry) retry.hidden = !showRetry;
  }

  // Render operator-supplied parking and bike-storage notes for the selected hub.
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

  // Render nearby place cards with badges, addresses, Google Maps links, and attributions.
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
      const attr = text('span', place.demo ? 'Class demo sample' : attrNames.length ? `Google Maps · ${attrNames.join(', ')}` : 'Google Maps', 'google-attribution');
      attr.setAttribute('translate', 'no');
      actions.append(attr);
      card.append(actions);
      grid.append(card);
    });

    setNearbyStatus(`Showing ${places.length} nearby ${NEARBY_LABELS[category] || 'places'} within 1 km of ${hub.name}.`);
  }

  // Fetch nearby places for the active hub/category using a per-session cache and abort handling.
  async function loadNearby(hub, category, { force = false } = {}) {
    if (!$('nearby-panel')) return;
    nearby.version += 1;
    nearby.controller?.abort();
    const version = nearby.version;

    if (!hub) {
      $('nearby-hub-label').textContent = 'Choose a pickup hub above to explore parking, transit, and nearby spots.';
      $('nearby-results').replaceChildren(
        text('p', 'Select a pickup hub to view nearby parking, transit stops, cafés, and restaurants.', 'empty'),
      );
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
      $('nearby-results').replaceChildren(
        text('p', 'Nearby places could not load. Hub parking and bike notes above remain available.', 'empty'),
      );
      setNearbyStatus(msg, true, true);
    }
  }

  // Refresh operator notes and nearby places when the selected pickup hub changes.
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

  Object.assign(ctx, {
    updateNearbyHub,
    loadNearby,
  });
})();
