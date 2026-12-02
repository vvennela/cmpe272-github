// Interactive admin workflow for previewing, comparing, and publishing fleet-wide plans.
export function initFleetPlanner({ api, el, onPublished }) {
  const $ = id => document.getElementById(id);
  const form = $('fleet-form');
  const inputs = $('fleet-inputs');
  const results = $('fleet-results');
  const status = $('fleet-status');
  const shuttleCount = $('fleet-shuttle-count');
  const vehicles = $('fleet-vehicles');

  let inputSnapshot = '';
  let generation = 0;
  let refreshNumber = 0;
  let busy = false;
  let selection = null;
  let employees = new Map();
  let officeNames = new Map();

  function syncShuttleCount() {
    const count = vehicles.querySelectorAll('input[type=checkbox]:checked').length;
    shuttleCount.value = count ? String(count) : '';
  }

  vehicles.addEventListener('change', event => {
    if (event.target.type === 'checkbox') syncShuttleCount();
  });

  shuttleCount.addEventListener('change', () => {
    const checks = [...vehicles.querySelectorAll('input[type=checkbox]')];
    const selected = checks.filter(check => check.checked);
    const requested = Number(shuttleCount.value);
    const adding = requested > selected.length;
    const changed = adding
      ? checks.filter(check => !check.checked).slice(0, requested - selected.length)
      : selected.slice(requested);
    for (const check of changed) {
      check.checked = adding;
      check.closest('.fleet-list-row').querySelector('[data-value]').disabled = !adding;
    }
  });

  // Invalidate any rendered comparison when planning inputs change or reload.
  function clearPreview() {
    generation++;
    selection = null;
    results.hidden = true;
    $('fleet-publish').disabled = true;
    $('fleet-options').replaceChildren();
    $('fleet-demand').replaceChildren();
  }

  // Render selectable roster checkboxes and arrival/seat inputs while preserving edits.
  function rosterList(target, items, vehicle) {
    const previous = new Map([...target.children].map(row => [
      row.dataset.id, { checked: row.querySelector('[type=checkbox]')?.checked, value: row.querySelector('[data-value]')?.value },
    ]));
    target.replaceChildren();
    for (const item of items) {
      const row = el('div', null, 'fleet-list-row');
      row.dataset.id = String(item.id);
      const saved = previous.get(row.dataset.id);
      const check = document.createElement('input');
      check.type = 'checkbox';
      check.checked = saved?.checked ?? true;
      const label = document.createElement('label');
      const office = !vehicle && item.officeId ? officeNames.get(item.officeId) : null;
      if (!vehicle) row.dataset.office = item.officeId ? String(item.officeId) : '';
      label.append(check, ' ' + item.name + (vehicle ? ' · ' + item.capacity + ' seats' : office ? ' · ' + office : ''));
      const custom = document.createElement('input');
      custom.dataset.value = '';
      custom.type = vehicle ? 'number' : 'time';
      custom.setAttribute('aria-label', (vehicle ? 'Available seats for ' : 'Arrival deadline for ') + item.name);
      if (vehicle) {
        custom.min = '1';
        custom.max = String(item.capacity);
        custom.required = true;
        custom.value = String(Math.min(Number(saved?.value || item.capacity), item.capacity));
      } else {
        custom.value = saved?.value || '';
        custom.max = $('fleet-arrival').value;
      }
      custom.disabled = !check.checked;
      check.addEventListener('change', () => { custom.disabled = !check.checked; });
      row.append(label, custom);
      target.append(row);
    }
    if (!items.length) target.append(el('p', vehicle ? 'No active shuttles.' : 'No active employees.', 'muted'));
  }

  // Roster helpers: a large roster needs filtering, bulk selection and a running count.
  const roster = $('fleet-roster');
  const rosterRows = () => [...roster.querySelectorAll('.fleet-list-row')];

  function updateRosterCount() {
    const rows = rosterRows();
    const chosen = rows.filter(row => row.querySelector('[type=checkbox]').checked).length;
    $('fleet-roster-count').textContent = `${chosen.toLocaleString()} of ${rows.length.toLocaleString()} selected`;
  }

  function filterRoster() {
    const query = $('fleet-roster-search').value.trim().toLowerCase();
    for (const row of rosterRows()) row.hidden = Boolean(query) && !row.textContent.toLowerCase().includes(query);
  }

  function selectShown(checked) {
    const changed = rosterRows().filter(row => !row.hidden).map(row => row.querySelector('[type=checkbox]'))
      .filter(check => check.checked !== checked);
    for (const check of changed) {
      check.checked = checked;
      check.closest('.fleet-list-row').querySelector('[data-value]').disabled = !checked;
    }
    // One input event invalidates any preview, exactly as a single click would.
    if (changed.length) changed[0].dispatchEvent(new Event('input', { bubbles: true }));
    updateRosterCount();
  }

  // A plan serves one office: choosing the destination selects that office's employees.
  // Employees without an office follow the company default destination.
  function selectOfficeRiders() {
    const rows = rosterRows();
    if (!rows.some(row => row.dataset.office)) return; // no offices assigned yet; keep the selection
    const destination = $('fleet-destination').value;
    const office = destination === 'company' ? '' : destination;
    for (const row of rows) {
      const check = row.querySelector('[type=checkbox]');
      check.checked = row.dataset.office === office;
      row.querySelector('[data-value]').disabled = !check.checked;
    }
    updateRosterCount();
  }

  $('fleet-destination').addEventListener('change', selectOfficeRiders);
  $('fleet-roster-search').addEventListener('input', filterRoster);
  $('fleet-roster-all').addEventListener('click', () => selectShown(true));
  $('fleet-roster-none').addEventListener('click', () => selectShown(false));
  roster.addEventListener('change', updateRosterCount);

  // Reload active employees, shuttles, and offices and rebuild planner controls when changed.
  async function refreshInputs() {
    const number = ++refreshNumber;
    try {
      const data = await api('/api/admin/fleet-plans/inputs');
      if (number !== refreshNumber) return;
      inputs.disabled = busy;
      if (JSON.stringify(data) === inputSnapshot) return;
      inputSnapshot = JSON.stringify(data);
      clearPreview();
      employees = new Map(data.employees.map(employee => [employee.id, employee.name]));
      officeNames = new Map(data.destinations.map(office => [office.id, office.name]));
      const firstLoad = !roster.querySelector('.fleet-list-row');
      rosterList(roster, data.employees, false);
      filterRoster();
      updateRosterCount();
      rosterList(vehicles, data.shuttles, true);
      const placeholder = new Option(data.shuttles.length ? 'Select a count' : 'No active shuttles', '');
      placeholder.disabled = true;
      shuttleCount.replaceChildren(placeholder);
      for (let n = 1; n <= data.shuttles.length; n++) shuttleCount.add(new Option(String(n), String(n)));
      shuttleCount.disabled = !data.shuttles.length;
      syncShuttleCount();
      const dest = $('fleet-destination');
      const previous = dest.value;
      dest.replaceChildren();
      if (data.company) dest.add(new Option(data.company.name, 'company'));
      for (const loc of data.destinations) dest.add(new Option(loc.name, String(loc.id)));
      if ([...dest.options].some(option => option.value === previous)) dest.value = previous;
      if (firstLoad) selectOfficeRiders();
      const ready = data.employees.length && data.shuttles.length && dest.options.length;
      $('fleet-preview').disabled = !ready;
      status.textContent = ready ? '' : 'Select an office with coordinates and add at least one employee and shuttle.';
    } catch (err) {
      if (number !== refreshNumber) return;
      clearPreview();
      inputs.disabled = true;
      status.textContent = 'Could not load planning inputs. ' + err.message + ' Use Refresh operations to retry.';
    }
  }

  // Collect selected riders, shuttles, overrides, and constraints into a planner API payload.
  function planningRequest() {
    const data = {
      employeeIds: [], shuttleIds: [], arrivalOverrides: {}, seatLimits: {},
      destinationId: $('fleet-destination').value === 'company' ? null : Number($('fleet-destination').value),
      earliestPickup: $('fleet-earliest').value, arriveBy: $('fleet-arrival').value,
      maxWalkMinutes: Number($('fleet-walk').value),
    };
    for (const row of $('fleet-roster').querySelectorAll('.fleet-list-row')) {
      if (!row.querySelector('[type=checkbox]').checked) continue;
      const id = Number(row.dataset.id);
      data.employeeIds.push(id);
      const time = row.querySelector('[data-value]').value;
      if (time) data.arrivalOverrides[id] = time;
    }
    for (const row of $('fleet-vehicles').querySelectorAll('.fleet-list-row')) {
      if (!row.querySelector('[type=checkbox]').checked) continue;
      const id = Number(row.dataset.id);
      data.shuttleIds.push(id);
      data.seatLimits[id] = Number(row.querySelector('[data-value]').value);
    }
    return data;
  }

  // Render a titled bullet list in the demand summary section if entries exist.
  function demandList(heading, entries) {
    if (!entries.length) return;
    const list = el('ul');
    entries.forEach(entry => list.append(el('li', entry)));
    $('fleet-demand').append(el('h4', heading), list);
  }

  // Build the radio selector that binds a candidate fleet plan to the Publish button.
  function planSelector(plan, request) {
    const label = el('label');
    const radio = document.createElement('input');
    radio.type = 'radio';
    radio.name = 'fleet-option';
    radio.dataset.unavailable = String(!plan.metrics.served);
    radio.disabled = !plan.metrics.served;
    radio.addEventListener('change', () => {
      selection = { ...request, planId: plan.id };
      $('fleet-publish').disabled = false;
    });
    label.append(radio, ' ' + plan.label);
    return label;
  }

  // Render summary metrics (served count, walk/ride/drive times) for a candidate plan.
  function renderMetrics(values) {
    const metrics = el('dl', null, 'fleet-metrics');
    for (const [name, value] of [
      ['Employees served', values.served], ['Unassigned', values.unassigned],
      ['Shuttles', values.vehicles], ['Average walk to hub', values.avgWalkMinutes + ' min'],
      ['Average shuttle ride', values.avgRideMinutes + ' min'],
      ['Average home-to-office time', values.avgCommuteMinutes + ' min'],
      ['Total shuttle driving', values.driveMinutes + ' min'],
    ]) {
      const pair = el('div');
      pair.append(el('dt', name), el('dd', value));
      metrics.append(pair);
    }
    return metrics;
  }

  // Render expandable per-shuttle stops, rider assignments, and unassigned reasons.
  function renderRouteDetails(plan, destination) {
    const detail = el('details');
    detail.append(el('summary', 'Routes, pickup times and assignments'));
    for (const route of plan.routes) {
      const list = el('ol');
      for (const stop of route.stops) {
        const names = stop.riderIds.map(id => employees.get(id) || 'Employee ' + id);
        list.append(el('li', stop.departure + ' · ' + stop.name + ' — ' + names.join(', ')));
      }
      list.append(el('li', route.arrival + ' · ' + destination));
      detail.append(el('strong', route.shuttleName + ' · ' + route.capacity + ' seats'), list);
    }
    if (plan.unassigned.length) {
      const unassigned = el('ul');
      plan.unassigned.forEach(rider => unassigned.append(el('li', rider.name + ' — ' + rider.reason)));
      detail.append(el('strong', 'Unassigned employees'), unassigned);
    }
    return detail;
  }

  // Assemble a selectable comparison card for a single optimizer plan option.
  function renderOption(plan, request, destination) {
    const card = el('article', null, 'fleet-option');
    card.append(planSelector(plan, request), renderMetrics(plan.metrics), renderRouteDetails(plan, destination));
    return card;
  }

  // Render demand coverage insights and all optimizer plan cards returned from preview.
  function renderPreview(data, request) {
    demandList('Employees by nearest pickup hub', data.demand.hubs.map(hub =>
      hub.name + ' · ' + hub.count + ' employees' + (hub.underserved ? ' · ' + hub.underserved + ' beyond walking limit' : '')
    ));
    demandList('Underserved home areas', data.demand.underserved.map(rider =>
      [rider.name, rider.area, rider.nearestHub && 'Nearest hub: ' + rider.nearestHub, rider.reason].filter(Boolean).join(' · ')
    ));
    demandList('Missing home coordinates', data.demand.missingCoordinates.map(rider => rider.name));
    $('fleet-estimates').textContent = 'Estimated travel times to ' + data.destination.name +
      '. We use 1.25 × straight-line distance, 4.5 km/h for walking and 38 km/h for driving. ' +
      'Travel times exclude live traffic.';
    for (const plan of data.plans) $('fleet-options').append(renderOption(plan, request, data.destination.name));
    results.hidden = false;
    status.textContent = data.plans.some(plan => plan.metrics.served)
      ? 'Select a plan to publish.' : 'No riders can be served. See the reason next to each employee.';
  }

  // Toggle busy state across planner form inputs and option radio buttons.
  function setBusy(value) {
    busy = value;
    inputs.disabled = value;
    $('fleet-publish').disabled = value || !selection;
    for (const option of $('fleet-options').querySelectorAll('[type=radio]')) {
      option.disabled = value || option.dataset.unavailable === 'true';
    }
  }

  form.addEventListener('input', event => {
    if (event.target.id === 'fleet-roster-search') return; // filtering does not change the plan
    if (event.target === $('fleet-arrival')) {
      for (const field of $('fleet-roster').querySelectorAll('[type=time]')) field.max = event.target.value;
    }
    if (!results.hidden) {
      clearPreview();
      status.textContent = 'Inputs changed. Compare plans again.';
    }
  });

  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (busy) return;
    clearPreview();
    const request = planningRequest();
    if (!request.employeeIds.length || !request.shuttleIds.length) {
      status.textContent = 'Select at least one employee and one shuttle.';
      return;
    }
    const token = generation;
    setBusy(true);
    status.textContent = 'Calculating plans…';
    try {
      const data = await api('/api/admin/fleet-plans/preview', { method: 'POST', body: JSON.stringify(request) });
      if (token !== generation) return;
      renderPreview(data, request);
    } catch (err) {
      status.textContent = err.message;
    } finally {
      setBusy(false);
    }
  });

  $('fleet-publish').addEventListener('click', async () => {
    if (busy || !selection) return;
    setBusy(true);
    status.textContent = 'Publishing the selected plan…';
    try {
      const result = await api('/api/admin/fleet-plans/publish', { method: 'POST', body: JSON.stringify(selection) });
      clearPreview();
      await onPublished();
      status.textContent = 'Published ' + result.routeIds.length + ' routes and assigned ' + result.served + ' employees.';
    } catch (err) {
      status.textContent = err.message;
    } finally {
      setBusy(false);
    }
  });

  return { refreshInputs };
}
