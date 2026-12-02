// Interactive admin workflow for previewing, comparing, and publishing fleet-wide plans.
export function initFleetPlanner({ api, el, onPublished, onRosterChange, onSelectionChange }) {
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
  let roster = new Map();

  function syncShuttleCount() {
    const count = vehicles.querySelectorAll('input[type=checkbox]:checked').length;
    shuttleCount.value = count ? String(count) : '';
  }

  vehicles.addEventListener('input', updateCapacity);
  vehicles.addEventListener('change', event => {
    if (event.target.type === 'checkbox') {
      syncShuttleCount();
      updateCapacity();
    }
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
    updateCapacity();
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

  function renderVehicles(items) {
    const previous = new Map([...vehicles.querySelectorAll('.fleet-list-row')].map(row => [
      row.dataset.id, {checked: row.querySelector('[type=checkbox]').checked, value: row.querySelector('[data-value]').value},
    ]));
    vehicles.replaceChildren();
    for (const item of items) {
      const row = el('div', null, 'fleet-list-row');
      row.dataset.id = String(item.id);
      const saved = previous.get(row.dataset.id);
      const check = document.createElement('input');
      check.type = 'checkbox';
      check.checked = saved?.checked ?? true;
      const label = document.createElement('label');
      label.append(check, ' ' + item.name + ' · ' + item.capacity + ' seats');
      const custom = document.createElement('input');
      custom.type = 'number';
      custom.dataset.value = '';
      custom.setAttribute('aria-label', 'Available seats for ' + item.name);
      custom.min = '1';
      custom.max = String(item.capacity);
      custom.required = true;
      custom.value = String(Math.min(Number(saved?.value || item.capacity), item.capacity));
      custom.disabled = !check.checked;
      check.addEventListener('change', () => { custom.disabled = !check.checked; });
      row.append(label, custom);
      vehicles.append(row);
    }
    if (!items.length) vehicles.append(el('p', 'No active shuttles.', 'muted'));
  }

  function updateCapacity() {
    const activeSeats = vehicles.querySelectorAll('.fleet-list-row:has(input:checked) input[data-value]');
    const seats = Array.from(activeSeats).reduce((total, field) => total + Math.max(0, field.valueAsNumber || 0), 0);
    const riders = Array.from(roster.values()).filter(rider => rider.selected).length;
    $('fleet-roster-count').textContent = riders.toLocaleString();
    $('fleet-seat-count').textContent = seats.toLocaleString();
    const difference = seats - riders;
    const count = Math.abs(difference).toLocaleString();
    const unit = Math.abs(difference) === 1 ? 'seat' : 'seats';
    let note = 'Selected capacity matches employee demand';
    if (difference < 0) note = count + ' more ' + unit + ' needed to seat every selected employee';
    if (difference > 0) note = count + ' ' + unit + ' beyond selected employee demand';
    if (!riders) note = 'No employees selected for this office';
    $('fleet-seat-note').textContent = note;
    onSelectionChange();
  }

  // Bring an invalid override into view when a collapsed section contains the error.
  form.addEventListener('invalid', event => {
    const section = event.target.closest('details');
    if (section) section.open = true;
  }, true);

  function planControls(emp) {
    const rider = roster.get(emp.userId);
    if (!rider) return 'Unavailable';
    if (rider.officeId && !matchesDestination(rider)) return 'Assigned to another office';
    const group = el('div', null, 'plan-rider');
    const check = document.createElement('input');
    check.type = 'checkbox';
    check.checked = rider.selected;
    check.setAttribute('aria-label', 'Include ' + emp.name + ' in plan');
    const deadline = document.createElement('input');
    deadline.type = 'time';
    deadline.disabled = !check.checked;
    deadline.value = rider.deadline;
    deadline.max = $('fleet-arrival').value;
    deadline.setAttribute('aria-label', 'Arrival deadline for ' + emp.name);
    check.onchange = () => {
      rider.selected = check.checked;
      deadline.disabled = !check.checked;
      updateCapacity();
      clearPreview();
    };
    deadline.oninput = () => { rider.deadline = deadline.value; clearPreview(); };
    const include = el('label');
    include.append(check, 'Include');
    const arrival = el('label');
    arrival.append('Arrive by', deadline);
    group.append(include, arrival);
    return group;
  }

  let companyCampusIds = [];
  function matchesDestination(rider) {
    const office = companyCampusIds.includes(rider.officeId) ? 'company' : rider.officeId || 'company';
    return String(office) === $('fleet-destination').value;
  }

  $('fleet-destination').addEventListener('change', () => {
    for (const rider of roster.values()) rider.selected = matchesDestination(rider);
    updateCapacity();
    clearPreview();
    onRosterChange();
  });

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
      const previousRoster = roster;
      roster = new Map(data.employees.map(emp => [emp.id, {
        ...emp, selected: true, deadline: previousRoster.get(emp.id)?.deadline || '',
      }]));
      companyCampusIds = data.company?.campusIds || [];
      renderVehicles(data.shuttles);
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
      for (const office of data.destinations) {
        if (!companyCampusIds.includes(office.id)) dest.add(new Option(office.name, String(office.id)));
      }
      if ([...dest.options].some(option => option.value === previous)) dest.value = previous;
      for (const rider of roster.values()) {
        const saved = previousRoster.get(rider.id);
        rider.selected = saved && saved.officeId === rider.officeId && dest.value === previous
          ? saved.selected : matchesDestination(rider);
      }
      updateCapacity();
      onRosterChange();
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
    for (const rider of roster.values()) {
      if (!rider.selected) continue;
      data.employeeIds.push(rider.id);
      if (rider.deadline) data.arrivalOverrides[rider.id] = rider.deadline;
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
        const names = stop.riderIds.map(id => roster.get(id)?.name || 'Employee ' + id);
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
      '. We use 1.25 × straight-line distance, 2.8 mph for walking and 23.6 mph for driving. ' +
      'Existing trips reserve their shuttles. Travel times exclude live traffic.';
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

  return { refreshInputs, planControls, get companyCampusIds() { return companyCampusIds; } };
}
