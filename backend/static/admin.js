(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || '';
  const state = { locations: [], shuttles: [], drivers: [], routes: [], employees: [] };

  const el = (tag, textValue, className) => {
    const node = document.createElement(tag);
    if (textValue !== undefined && textValue !== null) node.textContent = String(textValue);
    if (className) node.className = className;
    return node;
  };

  async function api(url, options = {}) {
    const headers = { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf(), ...(options.headers || {}) };
    const response = await fetch(url, { ...options, headers, credentials: 'same-origin', cache: 'no-store' });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || 'Request failed.');
    return data;
  }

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
      posBtn.addEventListener('click', async () => {
        const lat = window.prompt('New latitude:', String(shuttle.latitude));
        const lng = window.prompt('New longitude:', String(shuttle.longitude));
        if (lat === null || lng === null) return;
        try {
          await api(`/api/admin/shuttles/${shuttle.id}/position`, { method: 'POST', body: JSON.stringify({ latitude: lat, longitude: lng }) });
          await loadAll();
        } catch (err) {
          $('shuttle-status').textContent = err.message;
        }
      });
      const delBtn = el('button', 'Delete', 'button secondary compact');
      delBtn.type = 'button';
      delBtn.addEventListener('click', async () => {
        try {
          await api(`/api/admin/shuttles/${shuttle.id}`, { method: 'DELETE' });
          await loadAll();
        } catch (err) {
          $('shuttle-status').textContent = err.message;
        }
      });
      actions.append(posBtn, delBtn);
      card.append(actions);
      list.append(card);
    });
  }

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
      toggleBtn.addEventListener('click', async () => {
        await api(`/api/admin/locations/${loc.id}`, { method: 'PATCH', body: JSON.stringify({ isActive: !loc.isActive }) });
        await loadAll();
      });
      const delBtn = el('button', 'Delete', 'button secondary compact');
      delBtn.type = 'button';
      delBtn.addEventListener('click', async () => {
        try {
          await api(`/api/admin/locations/${loc.id}`, { method: 'DELETE' });
          await loadAll();
        } catch (err) {
          $('location-form-status').textContent = err.message;
        }
      });
      actions.append(toggleBtn, delBtn);
      card.append(actions);
      list.append(card);
    });
  }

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
      toggleBtn.addEventListener('click', async () => {
        await api(`/api/admin/routes/${route.id}`, { method: 'PATCH', body: JSON.stringify({ isActive: !route.isActive }) });
        await loadAll();
      });
      const delBtn = el('button', 'Delete', 'button secondary compact');
      delBtn.type = 'button';
      delBtn.addEventListener('click', async () => {
        try {
          await api(`/api/admin/routes/${route.id}`, { method: 'DELETE' });
          await loadAll();
        } catch (err) {
          $('route-status').textContent = err.message;
        }
      });
      actions.append(toggleBtn, delBtn);
      card.append(actions);
      list.append(card);
    });
  }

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
      const hubSelect = document.createElement('select');
      populateSelect(hubSelect, state.locations.filter((l) => l.isActive), (l) => l.name, 'No hub');
      if (emp.pickupLocationId) hubSelect.value = String(emp.pickupLocationId);

      const routeSelect = document.createElement('select');
      populateSelect(routeSelect, state.routes.filter((r) => r.isActive), (r) => `${r.name} (${r.departureTime})`, 'No route');
      if (emp.shuttleRouteId) routeSelect.value = String(emp.shuttleRouteId);

      const saveBtn = el('button', 'Save assignment', 'button secondary compact');
      saveBtn.type = 'button';
      saveBtn.addEventListener('click', async () => {
        await api(`/api/admin/employees/${emp.userId}`, {
          method: 'PATCH',
          body: JSON.stringify({
            pickupLocationId: hubSelect.value ? Number(hubSelect.value) : null,
            shuttleRouteId: routeSelect.value ? Number(routeSelect.value) : null,
          }),
        });
        await loadAll();
      });

      const activeBtn = el('button', emp.isActive ? 'Deactivate' : 'Reactivate', 'button secondary compact');
      activeBtn.type = 'button';
      activeBtn.addEventListener('click', async () => {
        await api(`/api/admin/employees/${emp.userId}`, { method: 'PATCH', body: JSON.stringify({ isActive: !emp.isActive }) });
        await loadAll();
      });

      row.append(hubSelect, routeSelect, saveBtn, activeBtn);
      card.append(row);
      list.append(card);
    });
  }

  async function loadAll() {
    $('admin-status').textContent = 'Refreshing operations…';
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
      populateSelect($('route-shuttle'), activeShuttles, (s) => `${s.name} (${s.capacity} seats)`);
      populateSelect($('route-driver'), state.drivers, (d) => d.name, 'Unassigned');
      populateSelect($('route-origin'), activeLocs, (l) => `${l.name} (#${l.id})`);
      populateSelect($('route-destination'), activeLocs, (l) => `${l.name} (#${l.id})`, 'Use company / end stop');

      renderMonitoring();
      renderShuttles();
      renderLocations();
      renderRoutes();
      renderEmployees();
      $('admin-status').textContent = 'Operations loaded.';
    } catch (err) {
      $('admin-status').textContent = err.message;
    }
  }

  $('admin-refresh').addEventListener('click', loadAll);
  $('employee-search-form').addEventListener('submit', (e) => { e.preventDefault(); loadAll(); });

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
    try {
      await api('/api/admin/locations', {
        method: 'POST',
        body: JSON.stringify({
          type: $('location-type').value,
          name: $('location-name').value,
          address: $('location-address').value,
          latitude: $('location-lat').value || null,
          longitude: $('location-lng').value || null,
          parkingNotes: $('location-parking').value,
          bikeParkingNotes: $('location-bike').value,
        }),
      });
      e.target.reset();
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

  loadAll();
})();
