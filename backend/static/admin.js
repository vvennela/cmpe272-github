import { initUtilization } from "./admin_history.js";
import { loadAdminMaps } from "./admin_google_map.js";
import { renderCoverage } from "./admin_coverage.js";
import { initFleetOffices } from "./admin_offices.js";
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

  // --- Operations tables ---
  const PAGE_SIZE = 50;
  const pageLimits = { employees: PAGE_SIZE, drivers: PAGE_SIZE, locations: 5, routes: 5 };
  const LOCATION_TYPES = { COMPANY: 'Company campus', BART: 'BART station', BUS_STOP: 'Bus stop' };
  const timeFormat = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });

  const lastSeen = (iso) => (iso ? timeFormat.format(new Date(iso)) : 'No reports');

  function status(active) {
    return el('span', active ? 'Active' : 'Inactive', `status ${active ? 'status-on' : 'status-off'}`);
  }

  // A primary line with an optional muted second line, for name/email or name/address cells.
  function stacked(primary, secondary) {
    const cell = el('div', null, 'cell-stack');
    cell.append(el('span', primary, 'cell-primary'));
    if (secondary) cell.append(el('span', secondary, 'cell-secondary'));
    return cell;
  }

  function actionButton(label, onClick, extraClass = '') {
    const button = el('button', label, `button secondary compact ${extraClass}`.trim());
    button.type = 'button';
    button.addEventListener('click', () => onClick(button));
    return button;
  }

  function actionGroup(...nodes) {
    const group = el('div', null, 'row-actions');
    group.append(...nodes);
    return group;
  }

  /** Render rows into a data table. Each row is an array of cell values (text or nodes). */
  function renderTable(container, { columns, rows, empty, numeric = [], limitKey, groups, rowCells }) {
    container.replaceChildren();
    if (!rows.length) {
      container.append(el('p', empty, 'empty'));
      return;
    }
    const limit = limitKey ? pageLimits[limitKey] : rows.length;
    const wrap = el('div', null, 'table-wrap');
    const table = el('table', null, 'data-table');
    const head = el('thead');
    const headRow = el('tr');
    columns.forEach((name, index) => {
      const th = el('th', name);
      th.scope = 'col';
      if (numeric.includes(index)) th.className = 'num';
      headRow.append(th);
    });
    head.append(headRow);
    const body = el('tbody');
    // Optional grouping: `groups[i]` labels row i; rows must already be sorted by group.
    const groupSizes = new Map();
    groups?.forEach((label) => groupSizes.set(label, (groupSizes.get(label) || 0) + 1));
    rows.slice(0, limit).forEach((cells, index) => {
      if (groups && groups[index] !== groups[index - 1]) {
        const header = el('tr', null, 'group-row');
        const th = el('th', null);
        th.colSpan = columns.length;
        th.scope = 'rowgroup';
        th.append(el('span', groups[index]), el('span', `${groupSizes.get(groups[index]).toLocaleString()} riders`, 'cell-secondary'));
        header.append(th);
        body.append(header);
      }
      const tr = el('tr');
      const row = rowCells ? rowCells(cells) : cells;
      row.forEach((value, index) => {
        const td = el('td', null, numeric.includes(index) ? 'num' : '');
        if (columns[index]) td.dataset.label = columns[index];
        if (value instanceof Node) td.append(value); else td.textContent = value ?? '—';
        tr.append(td);
      });
      body.append(tr);
    });
    table.append(head, body);
    wrap.append(table);
    container.append(wrap);
    if (rows.length > limit) {
      const footer = el('div', null, 'table-footer');
      footer.append(
        el('span', `Showing ${limit.toLocaleString()} of ${rows.length.toLocaleString()}`, 'cell-secondary'),
        actionButton('Show more', () => { pageLimits[limitKey] += PAGE_SIZE; render[limitKey](); }),
      );
      container.append(footer);
    }
  }

  // Show an API error under the row that caused it.
  function rowError(button, message) {
    const cell = button.closest('td');
    cell.querySelector('.row-error')?.remove();
    const note = el('p', message, 'field-error row-error');
    note.setAttribute('role', 'status');
    cell.append(note);
  }

  async function confirmedDelete(button, prompt, url) {
    if (!window.confirm(prompt)) return;
    button.disabled = true;
    try {
      await api(url, { method: 'DELETE' });
      await loadAll();
    } catch (err) {
      rowError(button, err.message);
      button.disabled = false;
    }
  }

  function shuttleFor(route) {
    return state.shuttles.find((shuttle) => shuttle.id === route.shuttleId);
  }

  // A route runs only while both it and its vehicle are active.
  function inService(route) {
    return route.isActive && shuttleFor(route)?.isActive !== false;
  }

  function renderMonitoring(routes, workers) {
    const running = routes.filter(route => route.gps.status !== 'out_of_service');
    const seats = running.reduce((sum, route) => sum + route.capacity, 0);
    const riders = running.reduce((sum, route) => sum + route.assignedRiders, 0);
    $('overview-occupancy').textContent = `${riders.toLocaleString()} of ${seats.toLocaleString()} seats assigned`;
    $('overview-seats').value = seats ? Math.round(100 * riders / seats) : 0;
    const unassigned = workers.filter(emp => !emp.shuttleRouteId).length;
    $('overview-assignment').textContent = `${unassigned.toLocaleString()} active employees without a route`;
    const counts = {};
    for (const route of routes) counts[route.gps.status] = (counts[route.gps.status] || 0) + 1;
    $('overview-gps').replaceChildren(...Object.entries(REPORT_STATUS).flatMap(([status, [label]]) =>
      [el('dt', label), el('dd', counts[status] || 0)]));
    renderTable($('monitoring-grid'), {
      columns: ['Route', 'GPS status', 'Latest fix', 'Assigned seats'],
      numeric: [3],
      empty: 'No routes yet. Add one under Hubs & routes.',
      rows: routes.map(route => {
        const open = actionButton(route.name, () => void openReport(route.id), 'link-button');
        open.setAttribute('aria-label', `GPS report for ${route.name}`);
        const [label, tone] = REPORT_STATUS[route.gps.status];
        return [open, el('span', label, `status ${tone}`), lastSeen(route.gps.reportedAt),
          `${route.assignedRiders} / ${route.capacity}`];
      }),
    });
  }

  function renderShuttles() {
    renderTable($('shuttle-list'), {
      columns: ['Shuttle', 'Seats', 'Status', 'Last GPS report', ''],
      numeric: [1],
      empty: 'No shuttles yet.',
      rows: state.shuttles.map((shuttle) => [
        shuttle.name, shuttle.capacity, status(shuttle.isActive), lastSeen(shuttle.lastUpdatedAt),
        actionGroup(
          actionButton('Set position', (button) => {
            const lat = window.prompt('Latitude', String(shuttle.latitude));
            const lng = lat === null ? null : window.prompt('Longitude', String(shuttle.longitude));
            if (lat === null || lng === null) return;
            void runCardAction(button, $('shuttle-status'), () =>
              api(`/api/admin/shuttles/${shuttle.id}/position`, { method: 'POST', body: JSON.stringify({ latitude: lat, longitude: lng }) }));
          }),
          // Shuttles with routes cannot be deleted, so deactivation must be reachable here.
          actionButton(shuttle.isActive ? 'Deactivate' : 'Activate', (button) => void runCardAction(button, $('shuttle-status'), () =>
            api(`/api/admin/shuttles/${shuttle.id}`, { method: 'PATCH', body: JSON.stringify({ isActive: !shuttle.isActive }) }))),
          actionButton('Delete', (button) => void runCardAction(button, $('shuttle-status'), () =>
            api(`/api/admin/shuttles/${shuttle.id}`, { method: 'DELETE' })), 'danger'),
        ),
      ]),
    });
  }

  function renderLocations() {
    renderTable($('location-list'), {
      columns: ['ID', 'Location', 'Type', 'Status', ''],
      numeric: [0],
      empty: 'No pickup locations yet.',
      limitKey: 'locations',
      rows: state.locations.map((loc) => [
        loc.id, stacked(loc.name, loc.address), LOCATION_TYPES[loc.type] || loc.type, status(loc.isActive),
        actionGroup(
          actionButton(loc.isActive ? 'Deactivate' : 'Activate', (button) => void runCardAction(button, $('location-form-status'), () =>
            api(`/api/admin/locations/${loc.id}`, { method: 'PATCH', body: JSON.stringify({ isActive: !loc.isActive }) }))),
          actionButton('Delete', (button) => void runCardAction(button, $('location-form-status'), () =>
            api(`/api/admin/locations/${loc.id}`, { method: 'DELETE' })), 'danger'),
        ),
      ]),
    });
  }

  function updateStopChoices() {
    const selectedStops = new Set(Array.from($('route-stops').children, row => row.dataset.id));
    const blocked = [ $('route-origin').value, $('route-destination').value ];
    const choices = state.locations.filter(loc => loc.isActive && loc.type !== 'COMPANY'
      && !blocked.includes(String(loc.id)) && !selectedStops.has(String(loc.id)));
    const select = $('route-stop-choice');
    select.replaceChildren(...choices.map(loc => new Option(loc.name, String(loc.id))));
    if (!choices.length) select.add(new Option('No more pickup stops', ''));
    select.disabled = !choices.length;
    $('route-add-stop').disabled = !choices.length;
  }

  function removeEndpointsFromStops() {
    for (const row of Array.from($('route-stops').children)) {
      if ([$('route-origin').value, $('route-destination').value].includes(row.dataset.id)) row.remove();
    }
    updateStopChoices();
  }

  $('route-origin').addEventListener('change', removeEndpointsFromStops);
  $('route-destination').addEventListener('change', removeEndpointsFromStops);
  $('route-add-stop').addEventListener('click', () => {
    const choice = $('route-stop-choice').selectedOptions[0];
    if (!choice?.value) return;
    const row = el('li');
    row.dataset.id = choice.value;
    const remove = actionButton('Remove', () => {
      row.remove();
      updateStopChoices();
      $('route-stop-choice').focus();
    });
    remove.setAttribute('aria-label', 'Remove ' + choice.text);
    row.append(el('span', choice.text), remove);
    $('route-stops').append(row);
    updateStopChoices();
  });

  function renderRoutes() {
    renderTable($('route-list'), {
      columns: ['Route', 'Schedule', 'Driver', 'Riders', 'Status', ''],
      numeric: [3],
      empty: 'No routes yet.',
      limitKey: 'routes',
      rows: state.routes.map((route) => {
        const path = [route.pickupLocationName, ...route.stops.map((stop) => stop.name)].filter(Boolean).join(' → ');
        return [
          stacked(route.name, path), `${route.departureTime}–${route.arrivalTime}`, route.driverName || 'Unassigned',
          `${route.assignedRiders} / ${route.capacity}`, status(route.isActive),
          actionGroup(
            actionButton(route.isActive ? 'Deactivate' : 'Activate', (button) => void runCardAction(button, $('route-status'), () =>
              api(`/api/admin/routes/${route.id}`, { method: 'PATCH', body: JSON.stringify({ isActive: !route.isActive }) }))),
            actionButton('Delete', (button) => void runCardAction(button, $('route-status'), () =>
              api(`/api/admin/routes/${route.id}`, { method: 'DELETE' })), 'danger'),
          ),
        ];
      }),
    });
  }

  const UNASSIGNED = 'unassigned';
  let vehicleByRoute = new Map();
  let vehicleLabels = new Map();
  let vehicleHubs = new Map();

  function employeeVehicle(emp) {
    return vehicleByRoute.get(emp.shuttleRouteId) || UNASSIGNED;
  }

  function renderShuttleFilter() {
    const select = $('employee-shuttle-filter');
    const previous = select.value;
    vehicleByRoute = new Map(state.routes.map(r => [r.id, String(r.shuttleId)]));
    vehicleLabels = new Map([[UNASSIGNED, 'No shuttle assigned']]);
    vehicleHubs = new Map();
    const counts = new Map();
    for (const emp of state.employees) {
      const key = employeeVehicle(emp);
      counts.set(key, (counts.get(key) || 0) + 1);
    }
    const pickupIds = new Set(state.locations.filter(h => h.type !== 'COMPANY').map(h => h.id));
    for (const shuttle of state.shuttles) {
      const trips = state.routes.filter(r => r.shuttleId === shuttle.id);
      const active = trips.filter(r => r.isActive);
      const services = active.length ? active : trips;
      const origins = [...new Set(services.map(r => r.pickupLocationName).filter(Boolean))];
      const stops = services.flatMap(r => r.stops.filter(stop => pickupIds.has(stop.pickupLocationId)).map(stop => stop.name));
      const key = String(shuttle.id);
      vehicleLabels.set(key, origins.length ? origins.join(' / ') + ' — ' + shuttle.name : shuttle.name);
      vehicleHubs.set(key, [...new Set([...origins, ...stops])]);
    }
    select.replaceChildren(new Option('All shuttles', ''));
    const sorted = [...vehicleLabels].sort(([a, labelA], [b, labelB]) =>
      (a === UNASSIGNED) - (b === UNASSIGNED) || labelA.localeCompare(labelB));
    for (const [key, label] of sorted) {
      select.add(new Option(`${label} (${counts.get(key) || 0})`, key));
    }
    select.value = vehicleLabels.has(previous) ? previous : '';
  }

  // Company campuses are COMPANY locations; employees without one use the company default.
  const DEFAULT_OFFICE = 'company';
  function employeeOffice(emp) {
    return !emp.officeLocationId || fleetPlanner.companyCampusIds.includes(emp.officeLocationId)
      ? DEFAULT_OFFICE : String(emp.officeLocationId);
  }
  const offices = () => state.locations.filter((loc) => loc.type === 'COMPANY');

  function officeOptions(select, current, emptyLabel) {
    populateSelect(select, offices().filter(loc => (loc.isActive || loc.id === current) && !fleetPlanner.companyCampusIds.includes(loc.id)),
      (loc) => (loc.isActive ? loc.name : `${loc.name} (inactive)`), emptyLabel);
    if (current && fleetPlanner.companyCampusIds.includes(current)) select.firstElementChild.value = String(current);
    if (current) select.value = String(current);
  }

  function renderOfficeFilter() {
    const select = $('employee-office-filter');
    if (!select) return;
    const previous = select.value;
    const counts = new Map();
    state.employees.forEach((emp) => {
      const key = employeeOffice(emp);
      counts.set(key, (counts.get(key) || 0) + 1);
    });
    select.replaceChildren(el('option', `All offices (${state.employees.length.toLocaleString()})`));
    select.firstElementChild.value = '';
    offices().filter(office => !fleetPlanner.companyCampusIds.includes(office.id)).forEach((office) => {
      const option = el('option', `${office.name} (${(counts.get(String(office.id)) || 0).toLocaleString()})`);
      option.value = String(office.id);
      select.append(option);
    });
    const companyName = $('company-name').value.trim() || 'Company default';
    select.add(new Option(companyName + ' (' + (counts.get(DEFAULT_OFFICE) || 0).toLocaleString() + ')', DEFAULT_OFFICE));
    select.value = [...select.options].some((option) => option.value === previous) ? previous : '';
    officeOptions($('employee-create-office'), null, 'Company default');
  }

  let editingEmployee = null;
  let editingPlan = false;

  function showPlanCount() {
    const selectedOffice = $('fleet-destination').selectedOptions[0];
    if (editingPlan && selectedOffice) {
      $('employee-plan-status').textContent = selectedOffice.text + ' · ' + $('fleet-roster-count').textContent + ' selected';
    }
  }

  function renderEmployees() {
    const filter = $('employee-shuttle-filter')?.value || '';
    const officeFilter = $('employee-office-filter')?.value || '';
    const matchesOffice = (emp) => !officeFilter
      || employeeOffice(emp) === officeFilter;
    showPlanCount();
    const stops = vehicleHubs.get(filter) || [];
    $('employee-shuttle-hubs').hidden = !filter || !stops.length;
    $('employee-shuttle-hubs').textContent = stops.length ? 'Pickup hubs · ' + stops.join(' → ') : '';
    const search = $('employee-search').value.trim().toLowerCase();
    const matchesSearch = emp => !search || [emp.name, emp.email, emp.address, emp.pickupLocationName, vehicleLabels.get(employeeVehicle(emp))].some(value => value?.toLowerCase().includes(search));
    const employees = state.employees.filter((emp) => matchesSearch(emp) && (!filter || employeeVehicle(emp) === filter) && matchesOffice(emp)).sort((a, b) => {
      const [ga, gb] = [employeeVehicle(a), employeeVehicle(b)];
      if (ga !== gb) return ga === UNASSIGNED ? 1 : gb === UNASSIGNED ? -1 : (vehicleLabels.get(ga) || ga).localeCompare(vehicleLabels.get(gb) || gb, undefined, {numeric: true});
      return a.name.localeCompare(b.name);
    });
    renderTable($('employee-list'), {
      columns: editingPlan ? ['Employee', 'Boarding hub', 'Plan selection'] : ['Employee', 'Status', 'Office', 'Boarding hub', 'Route', ''],
      empty: 'No matching employees found.',
      limitKey: 'employees',
      groups: employees.map(emp => vehicleLabels.get(employeeVehicle(emp)) || 'No shuttle assigned'),
      rows: employees,
      rowCells: (emp) => {
        if (editingPlan) return [stacked(emp.name, emp.email), emp.pickupLocationName || 'No hub', fleetPlanner.planControls(emp)];
        const employeeCells = [stacked(emp.name, emp.email), status(emp.isActive)];
        function toggleEditor(id) {
          editingEmployee = id;
          renderEmployees();
          const attr = id === null ? 'data-edit-employee' : 'data-edit-office';
          $('employee-list').querySelector('[' + attr + '="' + emp.userId + '"]')?.focus({preventScroll: true});
        }
        if (editingEmployee !== emp.userId) {
          const edit = actionButton('Edit assignment', () => toggleEditor(emp.userId));
          edit.dataset.editEmployee = emp.userId;
          return [...employeeCells, emp.officeName || $('company-name').value || 'Company default', emp.pickupLocationName || 'No hub',
            emp.shuttleRouteName || 'No route', edit];
        }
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

        const officeSelect = document.createElement('select');
        officeSelect.dataset.editOffice = emp.userId;
        officeSelect.setAttribute('aria-label', `Office for ${emp.name}`);
        officeOptions(officeSelect, emp.officeLocationId, 'Company default');

        const save = actionButton('Save assignment', (button) => void runCardAction(button, $('admin-status'), async () => {
          await api(`/api/admin/employees/${emp.userId}`, {
            method: 'PATCH',
            body: JSON.stringify({
              officeLocationId: officeSelect.value ? Number(officeSelect.value) : null,
              pickupLocationId: hubSelect.value ? Number(hubSelect.value) : null,
              shuttleRouteId: routeSelect.value ? Number(routeSelect.value) : null,
            }),
          });
          editingEmployee = null;
        }));
        const toggle = actionButton(emp.isActive ? 'Deactivate' : 'Reactivate', (button) => void runCardAction(button, $('admin-status'), () =>
          api(`/api/admin/employees/${emp.userId}`, { method: 'PATCH', body: JSON.stringify({ isActive: !emp.isActive }) })));
        const remove = actionButton('Delete', (button) => void confirmedDelete(button,
          `Permanently delete ${emp.name}'s employee account? This cannot be undone.`, `/api/admin/employees/${emp.userId}`),
          'danger employee-delete');
        remove.setAttribute('aria-label', `Delete employee ${emp.name}`);
        const cancel = actionButton('Cancel', () => toggleEditor(null));
        return [...employeeCells, officeSelect, hubSelect, routeSelect, actionGroup(save, cancel, toggle, remove)];
      },
    });
  }

  function renderDrivers() {
    if (!$('driver-list')) return;
    renderTable($('driver-list'), {
      columns: ['Driver', 'Routes', 'Status', ''],
      empty: 'No drivers yet.',
      limitKey: 'drivers',
      rows: state.drivers.map((driver) => {
        const remove = actionButton('Delete', (button) => void confirmedDelete(button,
          `Permanently delete driver ${driver.name}? This cannot be undone.`, `/api/admin/drivers/${driver.id}`),
          'danger employee-delete');
        remove.setAttribute('aria-label', `Delete driver ${driver.name}`);
        return [
          stacked(driver.name, driver.email),
          driver.assignedRoutes?.length ? driver.assignedRoutes.map((route) => route.name).join(', ') : 'None',
          status(driver.isActive),
          actionGroup(
            actionButton(driver.isActive ? 'Deactivate' : 'Reactivate', (button) => void runCardAction(button, $('admin-status'), () =>
              api(`/api/admin/drivers/${driver.id}`, { method: 'PATCH', body: JSON.stringify({ isActive: !driver.isActive }) }))),
            remove,
          ),
        ];
      }),
    });
  }

  const render = { employees: renderEmployees, drivers: renderDrivers, locations: renderLocations, routes: renderRoutes };

  // --- GPS report drawer ---
  const REPORT_STATUS = {
    live: ['Live', 'status-on'], stale: ['Stale', 'status-warn'],
    not_reporting: ['Not reporting', 'status-off'], out_of_service: ['Out of service', 'status-off'],
  };
  const clockFormat = new Intl.DateTimeFormat('en-US', { hour: 'numeric', minute: '2-digit', second: '2-digit' });

  function ago(iso) {
    const seconds = Math.max(0, Math.round((Date.now() - new Date(iso)) / 1000));
    if (seconds < 60) return `${seconds}s ago`;
    const minutes = Math.round(seconds / 60);
    return minutes < 60 ? `${minutes} min ago` : lastSeen(iso);
  }

  function facts(pairs) {
    const list = el('dl', null, 'report-facts');
    pairs.forEach(([term, value]) => list.append(el('dt', term), el('dd', value ?? '—')));
    return list;
  }

  function renderReport(report) {
    const [label, tone] = REPORT_STATUS[report.status];
    $('report-title').textContent = report.route.name;
    $('report-subtitle').replaceChildren(el('span', label, `status ${tone}`),
      el('span', ` · ${report.route.departure}–${report.route.arrival}`));
    const body = $('report-body');
    const trip = report.trip;
    body.replaceChildren(
      facts([
        ['Shuttle', report.route.shuttle],
        ['Driver', report.route.driver || 'Unassigned'],
        ['Riders', `${report.route.riders} / ${report.route.capacity}`],
        ['Last GPS fix', trip.reportedAt ? `${clockFormat.format(new Date(trip.reportedAt))} (${ago(trip.reportedAt)})` : 'No reports'],
        ['Position', trip.position ? `${trip.position.lat.toFixed(5)}, ${trip.position.lng.toFixed(5)}` : '—'],
        ['Trip started', trip.startedAt ? clockFormat.format(new Date(trip.startedAt)) : '—'],
        ['Next stop ETA', report.eta ? `${report.eta.stop} at ${clockFormat.format(new Date(report.eta.arrivalAt))}` : '—'],
      ]),
    );
    const timeline = el('ol', null, 'report-timeline');
    report.stops.forEach((stop) => {
      const item = el('li', null, `stop-${stop.state}`);
      const when = stop.reachedAt ? `Reached ${clockFormat.format(new Date(stop.reachedAt))}`
        : [stop.arrival && `Arrives ${stop.arrival}`, stop.departure && `Departs ${stop.departure}`].filter(Boolean).join(' · ');
      item.append(el('span', stop.name, 'cell-primary'), el('span', when || 'No scheduled time', 'cell-secondary'));
      if (stop.state === 'next') item.append(el('span', 'Next', 'report-next'));
      timeline.append(item);
    });
    body.append(el('h3', 'Trip progress', 'report-section'), timeline);
    if (report.status === 'not_reporting') body.append(el('p', 'The driver has not started sharing GPS for this trip.', 'muted'));
  }

  let reportRequest = 0;
  async function openReport(routeId) {
    const version = ++reportRequest;
    const dialog = $('route-report');
    $('report-title').textContent = 'GPS report';
    $('report-subtitle').textContent = '';
    $('report-body').replaceChildren(el('p', 'Loading…', 'muted'));
    if (!dialog.open) {
      if (dialog.showModal) dialog.showModal(); else dialog.setAttribute('open', '');
    }
    try {
      const report = await api(`/api/admin/routes/${routeId}/report`);
      if (version === reportRequest) renderReport(report);
    } catch (err) {
      if (version === reportRequest) $('report-body').replaceChildren(el('p', err.message, 'field-error'));
    }
  }

  $('route-report')?.addEventListener('click', (event) => {
    // Close on the Close button or a click on the backdrop outside the drawer.
    if (event.target.closest('[data-close-report]') || event.target === event.currentTarget) $('route-report').close();
  });

  let reportRoutes = [];
  let reportWorkers = [];
  function toggleHubList(hidden) {
    $('overview-hubs').hidden = hidden;
    $('overview-hubs').parentElement.classList.toggle('hubs-hidden', hidden);
    $('show-hub-list').hidden = !hidden;
    (hidden ? $('show-hub-list') : $('hide-hub-list')).focus({preventScroll: true});
  }
  $('hide-hub-list').onclick = () => toggleHubList(true);
  $('show-hub-list').onclick = () => toggleHubList(false);
  let dismissedHub = null;
  $('close-coverage-card').addEventListener('click', () => {
    dismissedHub = Number($('coverage-map').dataset.selected);
    $('coverage-reports').hidden = true;
    const focus = $('overview-hubs').hidden ? $('show-hub-list') : $('coverage-list').querySelector('[aria-pressed="true"]');
    focus?.focus({preventScroll: true});
  });
  function showHubReports(id, clicked = false) {
    if (clicked) dismissedHub = null;
    const panel = $('coverage-reports');
    panel.hidden = id == null || id === dismissedHub;
    if (panel.hidden) return;
    const name = $('coverage-list').querySelector('[aria-pressed="true"] strong')?.textContent;
    $('coverage-card-title').textContent = name || 'Pickup hub';
    const routes = $('coverage-card-routes');
    routes.replaceChildren();
    const serving = reportRoutes.filter(route => route.hubIds?.includes(id));
    for (const route of serving) {
      const [label] = REPORT_STATUS[route.gps.status];
      const link = actionButton(route.name, () => void openReport(route.id), 'link-button');
      const pickups = reportWorkers.filter(worker => worker.pickupLocationId === id && worker.shuttleRouteId === route.id).length;
      routes.append(link, el('small', `${pickups} assigned here · ${route.assignedRiders}/${route.capacity} route seats assigned · GPS ${label.toLowerCase()}`));
    }
    if (!serving.length) routes.append(el('small', 'No scheduled routes'));
  }
  let lastCoverage = '';
  let lastReports = '';
  let analyticsVersion = 0;
  let refreshingAnalytics = false;

  function showAnalytics(locations, workers, routes) {
    reportRoutes = routes;
    reportWorkers = workers;
    const coverage = JSON.stringify([locations, workers]);
    if (coverage !== lastCoverage) {
      renderCoverage(locations, workers, showHubReports);
      lastCoverage = coverage;
    }
    const reports = JSON.stringify([routes, workers.filter(emp => !emp.shuttleRouteId).length]);
    if (reports !== lastReports) {
      renderMonitoring(routes, workers);
      showHubReports(Number($('coverage-map').dataset.selected) || null);
      lastReports = reports;
    }
    $('analytics-updated').textContent = 'Updated ' + clockFormat.format(new Date()) + ' PT · every 15 seconds';
  }

  async function refreshAnalytics() {
    if (refreshingAnalytics || document.hidden || $('monitoring').hidden) return;
    refreshingAnalytics = true;
    const version = analyticsVersion;
    try {
      const data = await api('/api/admin/analytics');
      if (version === analyticsVersion) showAnalytics(data.locations, data.workers, data.routes);
    } catch {
      if (version === analyticsVersion) $('analytics-updated').textContent = 'Update unavailable · showing the last snapshot';
    } finally {
      refreshingAnalytics = false;
    }
  }

  setInterval(refreshAnalytics, 15000);
  document.addEventListener('visibilitychange', refreshAnalytics);
  document.addEventListener('shuttlescope:tabshown', event => {
    if (event.detail.panel === $('monitoring')) void refreshAnalytics();
  });

  // Fetch monitoring data, locations, drivers, and employees, then refresh all admin lists and selects.
  async function loadAll() {
    $('admin-status').textContent = 'Refreshing operations…';
    const planning = fleetPlanner.refreshInputs();
    try {
      const [mon, locs, drivers, emps] = await Promise.all([
        api('/api/admin/monitoring'),
        api('/api/admin/locations'),
        api('/api/admin/drivers'),
        api('/api/admin/employees?q='),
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

      removeEndpointsFromStops();

      const count = (items) => items.length.toLocaleString();
      // Hubs in service follow the active routes and shuttles, matching the rider-facing map.
      const running = state.routes.filter(inService);
      const servedHubs = new Set(running.flatMap((route) => [route.pickupLocationId, ...route.stops.map((stop) => stop.pickupLocationId)]));
      const configuredHubs = state.locations.filter((location) => location.isActive && location.type !== 'COMPANY');
      $('metric-hubs').textContent = count(configuredHubs.filter((location) => servedHubs.has(location.id)));
      $('metric-hubs-note').textContent = `in service of ${count(configuredHubs)}`;
      $('metric-shuttles').textContent = count(state.shuttles.filter((shuttle) => shuttle.isActive));
      $('metric-shuttles-note').textContent = `active of ${count(state.shuttles)}`;
      $('metric-routes').textContent = count(running);
      $('metric-routes-note').textContent = `in service of ${count(state.routes)}`;
      $('metric-employees').textContent = count(state.employees);

      analyticsVersion++;
      showAnalytics(state.locations, state.employees.filter(emp => emp.isActive), state.routes.map(route => ({
        ...route, hubIds: [route.pickupLocationId, ...route.stops.map(stop => stop.pickupLocationId)],
      })));
      renderShuttles();
      renderLocations();
      renderPickerExistingLocations(mon.company);
      void refreshEmployeeLocations();
      renderRoutes();
      renderDrivers();
      renderShuttleFilter();
      await planning;
      fleetOffices.render(state.locations, mon.company, fleetPlanner.companyCampusIds);
      renderOfficeFilter();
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

  async function refreshEmployeeLocations() {
    if (!picker.employeeLayer) return;
    await picker.employeeLayer.refresh();
    if (!picker.map || picker.employeeBoundsSet || picker.marker || !picker.employeeLayer.points.length) return;
    const bounds = new picker.maps.LatLngBounds();
    picker.employeeLayer.points.forEach(point => bounds.extend(point));
    state.locations.filter(loc => loc.isActive).forEach(loc => bounds.extend({ lat: loc.latitude, lng: loc.longitude }));
    picker.map.fitBounds(bounds, 24);
    picker.employeeBoundsSet = true;
    picker.centered = true;
  }

  // Initialize the clickable Google Map used to place new pickup hub coordinates.
  async function initPickerMap() {
    if (picker.initialized) return;
    picker.initialized = true;
    const container = $('location-picker-map');
    if (!container) return;
    try {
      picker.maps = await loadAdminMaps(container.dataset.browserKey);
      window.addEventListener('admin-map-auth-failed', () => {
        picker.map = null;
        container.replaceChildren(el('p', 'Map unavailable. Enter coordinates manually.', 'map-placeholder'));
        $('location-search-status').textContent = 'Google Maps access is unavailable; address search and manual coordinates still work.';
      });
      picker.map = new picker.maps.Map(container, { center: { lat: 37.37, lng: -121.95 }, zoom: 11, mapId: container.dataset.mapId || 'DEMO_MAP_ID', gestureHandling: 'cooperative', streetViewControl: false, mapTypeControl: false });
      picker.map.addListener('click', (event) => {
        if (event.latLng) setPickerCoords(event.latLng.lat(), event.latLng.lng(), { pan: false, syncInputs: true });
      });
      renderPickerExistingLocations(picker.company);
      syncManualCoords();
      picker.employeeLayer = new EmployeeMapLayer(picker.map, $('picker-employee-count'));
      void refreshEmployeeLocations();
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
  // Place a pickup location from a search result (type-ahead pick or the Find button).
  function useSearchResult(place) {
    setPickerCoords(place.lat, place.lng, { pan: true, syncInputs: true });
    if (!$('location-address').value.trim()) $('location-address').value = place.detail || place.label;
    if (!$('location-name').value.trim() && place.source === 'google') $('location-name').value = place.label;
    $('location-search-status').textContent = `Placed: ${place.detail || place.label}`;
  }

  async function searchAddressOnMap() {
    const query = $('location-search-query').value.trim();
    if (query.length < 2) {
      $('location-search-status').textContent = 'Enter an address or place name.';
      $('location-search-query').focus();
      return;
    }
    $('location-search-status').textContent = 'Searching…';
    try {
      const { results } = await api(`/api/map/places?${new URLSearchParams({ q: query, remote: '1' })}`);
      if (!results.length) {
        $('location-search-status').textContent = 'No match. Click the map or enter coordinates.';
        return;
      }
      useSearchResult(results[0]);
    } catch (_err) {
      $('location-search-status').textContent = 'Search unavailable. Click the map or enter coordinates.';
    }
  }

  $('location-search-query').addEventListener('address:select', (event) => useSearchResult(event.detail));
  $('location-lat').addEventListener('input', syncManualCoords);
  $('location-lng').addEventListener('input', syncManualCoords);
  $('location-search-btn').addEventListener('click', searchAddressOnMap);
  $('location-search-query').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      searchAddressOnMap();
    }
  });

  for (const button of document.querySelectorAll('[data-toggle-account-form]')) {
    const panel = $(button.getAttribute('aria-controls'));
    const createLabel = button.textContent;
    button.addEventListener('click', () => {
      panel.hidden = !panel.hidden;
      button.setAttribute('aria-expanded', String(!panel.hidden));
      button.textContent = panel.hidden ? createLabel : 'Close form';
      if (!panel.hidden) panel.querySelector('input').focus({preventScroll: true});
    });
  }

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
  function setPlanEditing(active, fromFleet = false) {
    const filter = $('employee-office-filter');
    const destination = $('fleet-destination');
    editingPlan = active;
    editingEmployee = null;
    if (active) {
      if (!fromFleet && filter.value && destination.value !== filter.value
          && Array.from(destination.options).some(option => option.value === filter.value)) {
        destination.value = filter.value;
        destination.dispatchEvent(new Event('change', {bubbles: true}));
      }
      filter.value = destination.value;
      if (fromFleet) {
        $('employee-shuttle-filter').value = '';
        $('employee-search').value = '';
      }
    }
    filter.disabled = active;
    $('employee-plan-status').hidden = !active;
    const button = $('employee-plan-edit');
    button.textContent = active ? 'Done' : 'Select riders for plan';
    button.classList.toggle('primary', active);
    button.classList.toggle('secondary', !active);
    pageLimits.employees = PAGE_SIZE;
    renderEmployees();
  }

  $('edit-plan-roster').addEventListener('click', () => setPlanEditing(true, true));
  $('employee-plan-edit').onclick = () => setPlanEditing(!editingPlan);
  $('employee-search').oninput = () => { pageLimits.employees = PAGE_SIZE; renderEmployees(); };
  $('employee-search-form').addEventListener('submit', (e) => { e.preventDefault(); pageLimits.employees = PAGE_SIZE; renderEmployees(); });
  $('employee-shuttle-filter')?.addEventListener('change', () => { pageLimits.employees = PAGE_SIZE; renderEmployees(); });
  $('employee-office-filter')?.addEventListener('change', () => { pageLimits.employees = PAGE_SIZE; renderEmployees(); });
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
          officeLocationId: $('employee-create-office').value ? Number($('employee-create-office').value) : null,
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
    const stops = Array.from($('route-stops').children, row => ({pickupLocationId: Number(row.dataset.id)}));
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
      $('route-stops').replaceChildren();
      await loadAll();
    } catch (err) {
      $('route-status').textContent = err.message;
    }
  });

  initUtilization({api, el, renderTable});
  const fleetPlanner = initFleetPlanner({ api, el, onPublished: loadAll, onRosterChange: () => {
    if (editingPlan) {
      $('employee-office-filter').value = $('fleet-destination').value;
      renderEmployees();
    }
  }, onSelectionChange: showPlanCount });
  const fleetOffices = initFleetOffices({api, el, onSaved: loadAll});
  $('admin-refresh').disabled = false;
  $('location-search-btn').disabled = false;
  const newPickup = $('new-pickup');
  newPickup.addEventListener('toggle', () => {
    if (newPickup.open) void initPickerMap();
  });
  if (newPickup.open) void initPickerMap();
  loadAll();
})();
