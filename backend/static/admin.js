import { initFleetPlanner } from "./fleet_planner.js";

(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || '';
  const state = { locations: [], shuttles: [], drivers: [], routes: [], employees: [] };
  const picker = { map: null, marker: null, existingMarkers: [], maps: null, company: null, initialized: false, centered: false };

  const el = (tag, textValue, className) => {
    const node = document.createElement(tag);
    if (textValue !== undefined && textValue !== null) node.textContent = String(textValue);
    if (className) node.className = className;
    return node;
  };

  // Issue a same-origin JSON API request with CSRF protection and normalized error handling.
  async function api(url, options = {}) {
    const headers = { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf(), ...(options.headers || {}) };
    const response = await fetch(url, { ...options, headers, credentials: 'same-origin', cache: 'no-store' });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || 'Request failed.');
    return data;
  }

  // Run a card action button safely, disabling it while refreshing admin state.
  async function runCardAction(button, statusEl, action) {
    if (button.disabled) return;
    button.disabled = true;
    if (statusEl && statusEl !== $('admin-status')) statusEl.textContent = '';
    try {
      await action();
      await loadAll();
    } catch (err) {
      if (statusEl) statusEl.textContent = err.message;
    } finally {
      button.disabled = false;
    }
  }

  // Rebuild a <select> menu's options from item records while preserving the selected value.
  function populateSelect(select, items, labelFn, emptyLabel) {
    const previous = select.value;
    select.replaceChildren();
    if (emptyLabel !== undefined) {
      const opt = el('option', emptyLabel);
      opt.value = '';
      select.append(opt);
    }
    items.forEach((item) => {
      const opt = el('option', labelFn(item));
      opt.value = String(item.id);
      select.append(opt);
    });
    if (previous) select.value = previous;
  }

  // --- Operations monitoring & CRUD list renderers ---
  // Render live route monitoring cards showing shuttle position, driver, and seat occupancy.
  function renderMonitoring() {
    const container = $('monitoring-grid');
    container.replaceChildren();
    if (!state.routes.length) {
      container.append(el('p', 'No shuttle routes configured yet.', 'empty'));
      return;
    }
    state.routes.forEach((route) => {
      const card = el('article', null, 'admin-card');
      const shuttle = state.shuttles.find((s) => s.id === route.shuttleId);
      const status = route.isActive ? 'Active' : 'Inactive';
      card.append(
        el('strong', `${route.name} (${status})`),
        el('p', `Shuttle: ${route.shuttleName || route.shuttleId} · Driver: ${route.driverName || 'Unassigned'}`, 'muted'),
        el('p', `Schedule: ${route.departureTime} → ${route.arrivalTime} · Origin: ${route.pickupLocationName || route.pickupLocationId}${route.destinationLocationName ? ` → ${route.destinationLocationName}` : ''}`, 'muted'),
        el('p', `Capacity: ${route.capacity} · Assigned riders: ${route.assignedRiders} · Available seats: ${route.availableSeats}`, 'muted'),
        el('p', shuttle ? `Position: ${shuttle.latitude.toFixed(4)}, ${shuttle.longitude.toFixed(4)} · Updated: ${shuttle.lastUpdatedAt || 'Never'}` : 'Position unavailable', 'muted'),
      );
      container.append(card);
    });
  }

  // Render shuttle fleet cards with manual GPS update and delete controls.
  function renderShuttles() {
    const list = $('shuttle-list');
    list.replaceChildren();
    if (!state.shuttles.length) {
      list.append(el('p', 'No shuttles registered.', 'empty'));
      return;
    }
    state.shuttles.forEach((shuttle) => {
      const card = el('article', null, 'admin-card');
      card.append(
        el('strong', `${shuttle.name} (Capacity: ${shuttle.capacity}) · ${shuttle.isActive ? 'Active' : 'Inactive'}`),
        el('p', `Position: ${shuttle.latitude.toFixed(4)}, ${shuttle.longitude.toFixed(4)} · Last update: ${shuttle.lastUpdatedAt || 'Not recorded'}`, 'muted'),
      );
      const actions = el('div', null, 'admin-actions');
      const posBtn = el('button', 'Update position', 'button secondary compact');
      posBtn.type = 'button';
      posBtn.addEventListener('click', () => {
        const lat = window.prompt('New latitude:', String(shuttle.latitude));
        const lng = window.prompt('New longitude:', String(shuttle.longitude));
        if (lat === null || lng === null) return;
        void runCardAction(posBtn, $('shuttle-status'), () =>
          api(`/api/admin/shuttles/${shuttle.id}/position`, { method: 'POST', body: JSON.stringify({ latitude: lat, longitude: lng }) }));
      });
      // Shuttles with routes cannot be deleted, so deactivation must be reachable here.
      const toggleBtn = el('button', shuttle.isActive ? 'Deactivate' : 'Activate', 'button secondary compact');
      toggleBtn.type = 'button';
      toggleBtn.addEventListener('click', () => {
        void runCardAction(toggleBtn, $('shuttle-status'), () =>
          api(`/api/admin/shuttles/${shuttle.id}`, { method: 'PATCH', body: JSON.stringify({ isActive: !shuttle.isActive }) }));
      });
      const delBtn = el('button', 'Delete', 'button secondary compact');
      delBtn.type = 'button';
      delBtn.addEventListener('click', () => {
        void runCardAction(delBtn, $('shuttle-status'), () =>
          api(`/api/admin/shuttles/${shuttle.id}`, { method: 'DELETE' }));
      });
      actions.append(posBtn, toggleBtn, delBtn);
      card.append(actions);
      list.append(card);
    });
  }

  // Render pickup/destination location cards with active toggle and delete controls.
  function renderLocations() {
    const list = $('location-list');
    list.replaceChildren();
    if (!state.locations.length) {
      list.append(el('p', 'No pickup locations configured.', 'empty'));
      return;
    }
    state.locations.forEach((loc) => {
      const card = el('article', null, 'admin-card');
      card.append(
        el('strong', `[#${loc.id}] ${loc.name} (${loc.type}) · ${loc.isActive ? 'Active' : 'Inactive'}`),
        el('p', `${loc.address} (${loc.latitude.toFixed(4)}, ${loc.longitude.toFixed(4)})`, 'muted'),
      );
      const actions = el('div', null, 'admin-actions');
      const toggleBtn = el('button', loc.isActive ? 'Deactivate' : 'Activate', 'button secondary compact');
      toggleBtn.type = 'button';
      toggleBtn.addEventListener('click', () => {
        void runCardAction(toggleBtn, $('location-form-status'), () =>
          api(`/api/admin/locations/${loc.id}`, { method: 'PATCH', body: JSON.stringify({ isActive: !loc.isActive }) }));
      });
      const delBtn = el('button', 'Delete', 'button secondary compact');
      delBtn.type = 'button';
      delBtn.addEventListener('click', () => {
        void runCardAction(delBtn, $('location-form-status'), () =>
          api(`/api/admin/locations/${loc.id}`, { method: 'DELETE' }));
      });
      actions.append(toggleBtn, delBtn);
      card.append(actions);
      list.append(card);
    });
  }

  // Render shuttle route cards with stop chains, driver assignment, active toggle, and delete controls.
  function renderRoutes() {
    const list = $('route-list');
    list.replaceChildren();
    if (!state.routes.length) {
      list.append(el('p', 'No shuttle routes created.', 'empty'));
      return;
    }
    state.routes.forEach((route) => {
      const card = el('article', null, 'admin-card');
      const stopSummary = route.stops.length ? ` · Stops: ${route.stops.map((s) => s.name).join(' → ')}` : '';
      card.append(
        el('strong', `${route.name} (${route.routeType}) · ${route.departureTime}–${route.arrivalTime}`),
        el('p', `Hub: ${route.pickupLocationName || route.pickupLocationId}${route.destinationLocationName ? ` → ${route.destinationLocationName}` : ''}${stopSummary}`, 'muted'),
        el('p', `Driver: ${route.driverName || 'Unassigned'} · Riders: ${route.assignedRiders}/${route.capacity}`, 'muted'),
      );
      const actions = el('div', null, 'admin-actions');
      const toggleBtn = el('button', route.isActive ? 'Deactivate' : 'Activate', 'button secondary compact');
      toggleBtn.type = 'button';
      toggleBtn.addEventListener('click', () => {
        void runCardAction(toggleBtn, $('route-status'), () =>
          api(`/api/admin/routes/${route.id}`, { method: 'PATCH', body: JSON.stringify({ isActive: !route.isActive }) }));
      });
      const delBtn = el('button', 'Delete', 'button secondary compact');
      delBtn.type = 'button';
      delBtn.addEventListener('click', () => {
        void runCardAction(delBtn, $('route-status'), () =>
          api(`/api/admin/routes/${route.id}`, { method: 'DELETE' }));
      });
      actions.append(toggleBtn, delBtn);
      card.append(actions);
      list.append(card);
    });
  }

  // Render employee cards with hub/route assignment dropdowns, activation toggle, and delete controls.
  function renderEmployees() {
    const list = $('employee-list');
    list.replaceChildren();
    if (!state.employees.length) {
      list.append(el('p', 'No matching employees found.', 'empty'));
      return;
    }
    state.employees.forEach((emp) => {
      const card = el('article', null, 'admin-card');
      card.append(
        el('strong', `${emp.name} (${emp.email || 'no email'}) · ${emp.isActive ? 'Active' : 'Inactive'}`),
        el('p', `Home: ${emp.address}`, 'muted'),
        el('p', `Assigned hub: ${emp.pickupLocationName || 'None'} · Route: ${emp.shuttleRouteName || 'None'}`, 'muted'),
      );
      const row = el('div', null, 'admin-actions');
      // Keep a current assignment selectable after its hub or route is deactivated;
      // otherwise saving the other field would silently clear it.
      const hubSelect = document.createElement('select');
      hubSelect.setAttribute('aria-label', `Pickup hub for ${emp.name}`);
      populateSelect(hubSelect, state.locations.filter((l) => l.isActive || l.id === emp.pickupLocationId),
        (l) => (l.isActive ? l.name : `${l.name} (inactive)`), 'No hub');
      if (emp.pickupLocationId) hubSelect.value = String(emp.pickupLocationId);

      const routeSelect = document.createElement('select');
      routeSelect.setAttribute('aria-label', `Shuttle route for ${emp.name}`);
      populateSelect(routeSelect, state.routes.filter((r) => r.isActive || r.id === emp.shuttleRouteId),
        (r) => `${r.name} (${r.departureTime})${r.isActive ? '' : ' (inactive)'}`, 'No route');
      if (emp.shuttleRouteId) routeSelect.value = String(emp.shuttleRouteId);

      const saveBtn = el('button', 'Save assignment', 'button secondary compact');
      saveBtn.type = 'button';
      saveBtn.addEventListener('click', () => {
        void runCardAction(saveBtn, $('admin-status'), () =>
          api(`/api/admin/employees/${emp.userId}`, {
            method: 'PATCH',
            body: JSON.stringify({
              pickupLocationId: hubSelect.value ? Number(hubSelect.value) : null,
              shuttleRouteId: routeSelect.value ? Number(routeSelect.value) : null,
            }),
          }));
      });

      const activeBtn = el('button', emp.isActive ? 'Deactivate' : 'Reactivate', 'button secondary compact');
      activeBtn.type = 'button';
      activeBtn.addEventListener('click', () => {
        void runCardAction(activeBtn, $('admin-status'), () =>
          api(`/api/admin/employees/${emp.userId}`, { method: 'PATCH', body: JSON.stringify({ isActive: !emp.isActive }) }));
      });

      const deleteBtn = el('button', 'Delete', 'button secondary compact employee-delete');
      deleteBtn.type = 'button';
      deleteBtn.setAttribute('aria-label', `Delete employee ${emp.name}`);
      deleteBtn.addEventListener('click', async () => {
        if (!window.confirm(`Permanently delete ${emp.name}'s employee account? This cannot be undone.`)) return;
        deleteBtn.disabled = true;
        try {
          await api(`/api/admin/employees/${emp.userId}`, { method: 'DELETE' });
          await loadAll();
        } catch (err) {
          const status = el('p', err.message, 'field-error');
          status.setAttribute('role', 'status');
          status.setAttribute('aria-live', 'polite');
          card.querySelector('.employee-delete-status')?.remove();
          status.classList.add('employee-delete-status');
          card.append(status);
          deleteBtn.disabled = false;
        }
      });

      row.append(hubSelect, routeSelect, saveBtn, activeBtn, deleteBtn);
      card.append(row);
      list.append(card);
    });
  }

  // Render driver account cards with activation toggle and delete controls.
  function renderDrivers() {
    const list = $('driver-list');
    if (!list) return;
    list.replaceChildren();
    if (!state.drivers.length) {
      list.append(el('p', 'No drivers registered yet.', 'empty'));
      return;
    }
    state.drivers.forEach((driver) => {
      const card = el('article', null, 'admin-card');
      const routesLabel = driver.assignedRoutes?.length
        ? `Assigned routes: ${driver.assignedRoutes.map((r) => r.name).join(', ')}`
        : 'No routes assigned';
      card.append(
        el('strong', `${driver.name} (${driver.email || 'no email'}) · ${driver.isActive ? 'Active' : 'Inactive'}`),
        el('p', `Base / address: ${driver.address || 'Not set'} · ${routesLabel}`, 'muted'),
      );
      const actions = el('div', null, 'admin-actions');
      const activeBtn = el('button', driver.isActive ? 'Deactivate' : 'Reactivate', 'button secondary compact');
      activeBtn.type = 'button';
      activeBtn.addEventListener('click', async () => {
        await api(`/api/admin/drivers/${driver.id}`, { method: 'PATCH', body: JSON.stringify({ isActive: !driver.isActive }) });
        await loadAll();
      });
      const delBtn = el('button', 'Delete', 'button secondary compact employee-delete');
      delBtn.type = 'button';
      delBtn.setAttribute('aria-label', `Delete driver ${driver.name}`);
      delBtn.addEventListener('click', async () => {
        if (!window.confirm(`Permanently delete driver ${driver.name}? This cannot be undone.`)) return;
        delBtn.disabled = true;
        try {
          await api(`/api/admin/drivers/${driver.id}`, { method: 'DELETE' });
          await loadAll();
        } catch (err) {
          const status = el('p', err.message, 'field-error');
          status.setAttribute('role', 'status');
          status.setAttribute('aria-live', 'polite');
          card.querySelector('.employee-delete-status')?.remove();
          status.classList.add('employee-delete-status');
          card.append(status);
          delBtn.disabled = false;
        }
      });
      actions.append(activeBtn, delBtn);
      card.append(actions);
      list.append(card);
    });
  }

  // Fetch monitoring data, locations, drivers, and employees, then refresh all admin lists and selects.
  async function loadAll() {
    $('admin-status').textContent = 'Refreshing operations…';
    fleetPlanner.refreshInputs();
    try {
      const q = encodeURIComponent($('employee-search')?.value || '');
      const [mon, locs, drivers, emps] = await Promise.all([
        api('/api/admin/monitoring'),
        api('/api/admin/locations'),
        api('/api/admin/drivers'),
        api(`/api/admin/employees?q=${q}`),
      ]);
      state.routes = mon.routes;
      state.shuttles = mon.shuttles;
      state.locations = locs.locations;
      state.drivers = drivers.drivers;
      state.employees = emps.employees;

      if (mon.company) {
        $('company-name').value = mon.company.name || '';
        $('company-address').value = mon.company.address || '';
        $('company-lat').value = mon.company.latitude ?? '';
        $('company-lng').value = mon.company.longitude ?? '';
      }

      const activeShuttles = state.shuttles.filter((s) => s.isActive);
      const activeLocs = state.locations.filter((l) => l.isActive);
      const activeDrivers = state.drivers.filter((d) => d.isActive !== false);
      populateSelect($('route-shuttle'), activeShuttles, (s) => `${s.name} (${s.capacity} seats)`);
      populateSelect($('route-driver'), activeDrivers, (d) => d.name, 'Unassigned');
      populateSelect($('route-origin'), activeLocs, (l) => `${l.name} (#${l.id})`);
      populateSelect($('route-destination'), activeLocs, (l) => `${l.name} (#${l.id})`, 'Use company / end stop');

      $('metric-hubs').textContent = String(state.locations.filter((location) => location.isActive).length);
      $('metric-shuttles').textContent = String(state.shuttles.filter((shuttle) => shuttle.isActive).length);
      $('metric-routes').textContent = String(state.routes.filter((route) => route.isActive).length);
      $('metric-employees').textContent = String(state.employees.length);

      renderMonitoring();
      renderShuttles();
      renderLocations();
      renderPickerExistingLocations(mon.company);
      renderRoutes();
      renderDrivers();
      renderEmployees();
      $('admin-status').textContent = 'Operations loaded.';
    } catch (err) {
      $('admin-status').textContent = err.message;
    }
  }

  // --- Interactive pickup-location map picker & manual coordinate sync ---
  function validateCoordValue(raw, limit, label) {
    const value = raw.trim();
    if (!value) return { empty: true, valid: false, value: null, message: `${label} is required.` };
    if (!/^[-+]?(?:\d+\.?\d*|\.\d+)$/.test(value)) {
      return { empty: false, valid: false, value: null, message: `${label} must be a valid number.` };
    }
    const num = Number(value);
    if (!Number.isFinite(num) || num < -limit || num > limit) {
      return { empty: false, valid: false, value: null, message: `${label} must be between ${-limit} and ${limit}.` };
    }
    return { empty: false, valid: true, value: num, message: '' };
  }

  // Update pickup location coordinate inputs and reposition the draggable map picker marker.
  function setPickerCoords(lat, lng, { pan = true, syncInputs = true } = {}) {
    const latText = Number(lat).toFixed(6);
    const lngText = Number(lng).toFixed(6);
    if (syncInputs) {
      $('location-lat').value = latText;
      $('location-lng').value = lngText;
      $('location-lat').setAttribute('aria-invalid', 'false');
      $('location-lng').setAttribute('aria-invalid', 'false');
      $('location-form-status').textContent = '';
    }
    $('location-picker-coords').textContent = `Selected coordinates: ${latText}, ${lngText}`;
    if (!picker.map) return;
    const position = { lat: Number(lat), lng: Number(lng) };
    if (!picker.marker) {
      picker.marker = new picker.maps.marker.AdvancedMarkerElement({ map: picker.map, position, gmpDraggable: true, title: 'Selected pickup location; drag to adjust' });
      picker.marker.addListener('dragend', (event) => {
        setPickerCoords(event.latLng.lat(), event.latLng.lng(), { pan: false, syncInputs: true });
      });
    } else {
      picker.marker.position = position;
    }
    if (pan) {
      picker.map.setCenter(position);
      picker.map.setZoom(Math.max(picker.map.getZoom(), 14));
    }
  }

  // Remove the temporary pickup picker marker and clear the selected coordinates readout.
  function clearPickerSelection() {
    if (picker.marker) {
      picker.maps.event.clearInstanceListeners(picker.marker);
      picker.marker.map = null;
    }
    picker.marker = null;
    $('location-picker-coords').textContent = 'No coordinates selected yet.';
  }

  // Draw existing active pickup hubs on the admin picker map and center on the company office.
  function renderPickerExistingLocations(company) {
    picker.company = company;
    if (!picker.map) return;
    picker.existingMarkers.forEach((marker) => { marker.map = null; });
    picker.existingMarkers = state.locations.filter((loc) => loc.isActive).map((loc) => {
      const marker = new picker.maps.marker.AdvancedMarkerElement({ map: picker.map, position: { lat: loc.latitude, lng: loc.longitude }, title: loc.name });
      marker.append(el('span', '', 'map-stop-marker'));
      return marker;
    });
    if (!picker.centered && !picker.marker) {
      if (company && typeof company.latitude === 'number' && typeof company.longitude === 'number') {
        picker.map.setCenter({ lat: company.latitude, lng: company.longitude });
        picker.map.setZoom(11);
      }
      picker.centered = true;
    }
  }

  // Initialize the clickable Google Map used to place new pickup hub coordinates.
  async function initPickerMap() {
    if (picker.initialized) return;
    picker.initialized = true;
    const container = $('location-picker-map');
    if (!container) return;
    try {
      const key = container.dataset.browserKey;
      if (!key) throw new Error('No map key');
      if (!window.google?.maps?.marker) await new Promise((resolve, reject) => {
        const script = document.createElement('script');
        const timer = setTimeout(fail, 12000);
        // Clean up the temporary SDK script loader and reject on load error or timeout.
        function fail() {
          clearTimeout(timer);
          delete window.shuttleScopeAdminMapReady;
          script.remove();
          reject(new Error('Map unavailable'));
        }
        window.shuttleScopeAdminMapReady = () => {
          clearTimeout(timer);
          delete window.shuttleScopeAdminMapReady;
          resolve();
        };
        script.onerror = fail;
        script.async = true;
        script.src = `https://maps.googleapis.com/maps/api/js?${new URLSearchParams({ key, loading: 'async', callback: 'shuttleScopeAdminMapReady', libraries: 'marker', v: 'quarterly' })}`;
        document.head.append(script);
      });
      picker.maps = window.google.maps;
      window.gm_authFailure = () => {
        picker.map = null;
        container.replaceChildren(el('p', 'Map unavailable. Enter coordinates manually.', 'map-placeholder'));
        $('location-search-status').textContent = 'Google Maps access is unavailable; address search and manual coordinates still work.';
      };
      picker.map = new picker.maps.Map(container, { center: { lat: 37.37, lng: -121.95 }, zoom: 11, mapId: container.dataset.mapId || 'DEMO_MAP_ID', gestureHandling: 'cooperative', streetViewControl: false, mapTypeControl: false });
      picker.map.addListener('click', (event) => {
        if (event.latLng) setPickerCoords(event.latLng.lat(), event.latLng.lng(), { pan: false, syncInputs: true });
      });
      renderPickerExistingLocations(picker.company);
      syncManualCoords();
    } catch (_) {
      container.replaceChildren(el('p', 'Map unavailable. Enter coordinates manually.', 'map-placeholder'));
      $('location-search-status').textContent = 'Map unavailable; address search and manual coordinates still work.';
    }
  }

  // Validate typed latitude/longitude inputs and keep the map marker synchronized.
  function syncManualCoords() {
    const latCheck = validateCoordValue($('location-lat').value, 90, 'Latitude');
    const lngCheck = validateCoordValue($('location-lng').value, 180, 'Longitude');
    $('location-lat').setAttribute('aria-invalid', String(!latCheck.empty && !latCheck.valid));
    $('location-lng').setAttribute('aria-invalid', String(!lngCheck.empty && !lngCheck.valid));
    if (latCheck.empty && lngCheck.empty) {
      $('location-form-status').textContent = '';
      clearPickerSelection();
      return;
    }
    if (!latCheck.valid && !latCheck.empty) {
      $('location-form-status').textContent = latCheck.message;
      return;
    }
    if (!lngCheck.valid && !lngCheck.empty) {
      $('location-form-status').textContent = lngCheck.message;
      return;
    }
    if (latCheck.valid && lngCheck.valid) {
      $('location-form-status').textContent = '';
      setPickerCoords(latCheck.value, lngCheck.value, { pan: true, syncInputs: false });
    }
  }

  // Query Nominatim OpenStreetMap search to pan and prefill a pickup hub address.
  async function searchAddressOnMap() {
    const query = $('location-search-query').value.trim();
    if (!query) {
      $('location-search-status').textContent = 'Enter an address or station name to search.';
      $('location-search-query').focus();
      return;
    }
    $('location-search-status').textContent = 'Searching OpenStreetMap…';
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 8000);
    try {
      const url = `https://nominatim.openstreetmap.org/search?format=jsonv2&limit=1&q=${encodeURIComponent(query)}`;
      const response = await fetch(url, { signal: controller.signal, headers: { Accept: 'application/json' } });
      if (!response.ok) throw new Error('Search service unavailable.');
      const results = await response.json();
      if (!Array.isArray(results) || !results.length) {
        $('location-search-status').textContent = 'No match found. Click the map or enter coordinates manually.';
        return;
      }
      const match = results[0];
      setPickerCoords(Number(match.lat), Number(match.lon), { pan: true, syncInputs: true });
      if (!$('location-address').value.trim() && match.display_name) {
        $('location-address').value = match.display_name;
      }
      $('location-search-status').textContent = `Found: ${match.display_name}`;
    } catch (_err) {
      $('location-search-status').textContent = 'Address search unavailable. Click the map or enter coordinates manually.';
    } finally {
      clearTimeout(timer);
    }
  }

  $('location-lat').addEventListener('input', syncManualCoords);
  $('location-lng').addEventListener('input', syncManualCoords);
  $('location-search-btn').addEventListener('click', searchAddressOnMap);
  $('location-search-query').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      searchAddressOnMap();
    }
  });

  $('admin-refresh').addEventListener('click', loadAll);
  // Submit new driver account creation and refresh driver and route dropdown state.
  if ($('driver-create-form')) {
    $('driver-create-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const form = e.currentTarget;
      const submit = form.querySelector('button[type="submit"]');
      const status = $('driver-create-status');
      status.textContent = '';
      submit.disabled = true;
      try {
        await api('/api/admin/drivers', {
          method: 'POST',
          body: JSON.stringify({
            name: $('driver-create-name').value.trim(),
            email: $('driver-create-email').value.trim(),
            address: $('driver-create-address').value.trim(),
            password: $('driver-create-password').value,
          }),
        });
        form.reset();
        status.textContent = 'Driver account created. Share the initial password securely.';
        await loadAll();
      } catch (err) {
        status.textContent = err.message;
      } finally {
        submit.disabled = false;
      }
    });
  }
  $('employee-search-form').addEventListener('submit', (e) => { e.preventDefault(); loadAll(); });
  $('employee-create-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = e.currentTarget;
    const submit = form.querySelector('button[type="submit"]');
    const status = $('employee-create-status');
    status.textContent = '';
    submit.disabled = true;
    try {
      await api('/api/admin/employees', {
        method: 'POST',
        body: JSON.stringify({
          name: $('employee-create-name').value.trim(),
          email: $('employee-create-email').value.trim(),
          address: $('employee-create-address').value.trim(),
          latitude: $('employee-create-lat').value || null,
          longitude: $('employee-create-lng').value || null,
          password: $('employee-create-password').value,
        }),
      });
      form.reset();
      $('employee-search').value = '';
      status.textContent = 'Employee account created. Share the initial password securely.';
      await loadAll();
    } catch (err) {
      status.textContent = err.message;
    } finally {
      submit.disabled = false;
    }
  });

  $('company-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    $('company-status').textContent = '';
    try {
      await api('/api/admin/company', {
        method: 'PUT',
        body: JSON.stringify({
          name: $('company-name').value,
          address: $('company-address').value,
          latitude: $('company-lat').value || null,
          longitude: $('company-lng').value || null,
        }),
      });
      $('company-status').textContent = 'Company destination saved.';
      await loadAll();
    } catch (err) {
      $('company-status').textContent = err.message;
    }
  });

  $('shuttle-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    $('shuttle-status').textContent = '';
    try {
      await api('/api/admin/shuttles', {
        method: 'POST',
        body: JSON.stringify({
          name: $('shuttle-name').value,
          capacity: Number($('shuttle-capacity').value),
          latitude: $('shuttle-lat').value,
          longitude: $('shuttle-lng').value,
        }),
      });
      e.target.reset();
      await loadAll();
    } catch (err) {
      $('shuttle-status').textContent = err.message;
    }
  });

  $('location-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    $('location-form-status').textContent = '';
    const name = $('location-name').value.trim();
    const address = $('location-address').value.trim();
    const latCheck = validateCoordValue($('location-lat').value, 90, 'Latitude');
    const lngCheck = validateCoordValue($('location-lng').value, 180, 'Longitude');
    $('location-name').setAttribute('aria-invalid', String(!name));
    $('location-address').setAttribute('aria-invalid', String(!address));
    $('location-lat').setAttribute('aria-invalid', String(!latCheck.valid));
    $('location-lng').setAttribute('aria-invalid', String(!lngCheck.valid));

    if (!name) {
      $('location-form-status').textContent = 'Location name is required.';
      $('location-name').focus();
      return;
    }
    if (!address) {
      $('location-form-status').textContent = 'Location address is required.';
      $('location-address').focus();
      return;
    }
    if (!latCheck.valid || !lngCheck.valid) {
      $('location-form-status').textContent = (latCheck.empty || lngCheck.empty)
        ? 'Click the map to select the pickup location or enter valid latitude and longitude.'
        : (!latCheck.valid ? latCheck.message : lngCheck.message);
      (!latCheck.valid ? $('location-lat') : $('location-lng')).focus();
      return;
    }

    try {
      await api('/api/admin/locations', {
        method: 'POST',
        body: JSON.stringify({
          type: $('location-type').value,
          name,
          address,
          latitude: latCheck.value,
          longitude: lngCheck.value,
          parkingNotes: $('location-parking').value,
          bikeParkingNotes: $('location-bike').value,
        }),
      });
      e.target.reset();
      clearPickerSelection();
      $('location-search-status').textContent = '';
      $('location-form-status').textContent = 'Pickup location saved.';
      await loadAll();
    } catch (err) {
      $('location-form-status').textContent = err.message;
    }
  });

  $('route-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    $('route-status').textContent = '';
    const stops = $('route-stops').value
      .split(',')
      .map((v) => v.trim())
      .filter(Boolean)
      .map((id) => ({ pickupLocationId: Number(id) }));
    try {
      await api('/api/admin/routes', {
        method: 'POST',
        body: JSON.stringify({
          name: $('route-name').value,
          shuttleId: Number($('route-shuttle').value),
          driverUserId: $('route-driver').value ? Number($('route-driver').value) : null,
          pickupLocationId: Number($('route-origin').value),
          destinationLocationId: $('route-destination').value ? Number($('route-destination').value) : null,
          departureTime: $('route-departure').value,
          arrivalTime: $('route-arrival').value,
          routeType: $('route-type').value,
          stops,
        }),
      });
      e.target.reset();
      await loadAll();
    } catch (err) {
      $('route-status').textContent = err.message;
    }
  });

  const fleetPlanner = initFleetPlanner({ api, el, onPublished: loadAll });
  $('admin-refresh').disabled = false;
  $('location-search-btn').disabled = false;
  initPickerMap();
  loadAll();
})();
