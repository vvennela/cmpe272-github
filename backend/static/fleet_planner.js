export function initFleetPlanner({ api, el, onPublished }) {
  const $ = id => document.getElementById(id);
  const form = $('fleet-form');
  const inputs = $('fleet-inputs');
  const results = $('fleet-results');
  const status = $('fleet-status');
  let inputSnapshot = '';
  let generation = 0;
  let refreshNumber = 0;
  let busy = false;
  let selection = null;
  let employees = new Map();

  function clearPreview() {
    generation++;
    selection = null;
    results.hidden = true;
    $('fleet-publish').disabled = true;
    $('fleet-options').replaceChildren();
    $('fleet-demand').replaceChildren();
  }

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
      label.append(check, ' ' + item.name + (vehicle ? ' · ' + item.capacity + ' seats' : ''));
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
      rosterList($('fleet-roster'), data.employees, false);
      rosterList($('fleet-vehicles'), data.shuttles, true);
      const dest = $('fleet-destination');
      const previous = dest.value;
      dest.replaceChildren();
      if (data.company) dest.add(new Option(data.company.name, 'company'));
      for (const loc of data.destinations) dest.add(new Option(loc.name, String(loc.id)));
      if ([...dest.options].some(option => option.value === previous)) dest.value = previous;
      const ready = data.employees.length && data.shuttles.length && dest.options.length;
      $('fleet-preview').disabled = !ready;
      status.textContent = ready ? '' : 'Add active employees, a shuttle, and a geocoded office destination to begin.';
    } catch (err) {
      if (number !== refreshNumber) return;
      clearPreview();
      inputs.disabled = true;
      status.textContent = 'Could not load planning inputs. ' + err.message + ' Use Refresh operations to retry.';
    }
  }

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

  function demandList(heading, entries) {
    if (!entries.length) return;
    const list = el('ul');
    entries.forEach(entry => list.append(el('li', entry)));
    $('fleet-demand').append(el('h4', heading), list);
  }

  function renderOption(plan, request, destination) {
    const card = el('article', null, 'fleet-option');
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
    card.append(label);
    const metrics = el('dl', null, 'fleet-metrics');
    for (const [name, value] of [
      ['Employees served', plan.metrics.served], ['Unassigned', plan.metrics.unassigned],
      ['Shuttles', plan.metrics.vehicles], ['Average walk to hub', plan.metrics.avgWalkMinutes + ' min'],
      ['Average shuttle ride', plan.metrics.avgRideMinutes + ' min'],
      ['Average home-to-office time', plan.metrics.avgCommuteMinutes + ' min'],
      ['Total shuttle driving', plan.metrics.driveMinutes + ' min'],
    ]) {
      const pair = el('div');
      pair.append(el('dt', name), el('dd', value));
      metrics.append(pair);
    }
    card.append(metrics);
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
    card.append(detail);
    return card;
  }

  function setBusy(value) {
    busy = value;
    inputs.disabled = value;
    $('fleet-publish').disabled = value || !selection;
    for (const option of $('fleet-options').querySelectorAll('[type=radio]')) {
      option.disabled = value || option.dataset.unavailable === 'true';
    }
  }

  form.addEventListener('input', event => {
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
      demandList('Employees by nearest pickup hub', data.demand.hubs.map(hub =>
        hub.name + ' · ' + hub.count + ' employees' + (hub.underserved ? ' · ' + hub.underserved + ' beyond walking limit' : '')
      ));
      demandList('Underserved home areas', data.demand.underserved.map(rider =>
        [rider.name, rider.area, rider.nearestHub && 'Nearest hub: ' + rider.nearestHub, rider.reason].filter(Boolean).join(' · ')
      ));
      demandList('Missing home coordinates', data.demand.missingCoordinates.map(rider => rider.name));
      $('fleet-estimates').textContent = 'Estimated travel times to ' + data.destination.name +
        '. Distances use 1.25 × straight-line distance, with walking at 4.5 km/h and driving at 38 km/h. ' +
        'Estimates exclude live traffic. Active shuttle schedules are respected.';
      for (const plan of data.plans) $('fleet-options').append(renderOption(plan, request, data.destination.name));
      results.hidden = false;
      status.textContent = data.plans.some(plan => plan.metrics.served)
        ? 'Comparison ready.' : 'No riders can be served with these inputs. Review the coverage and unassigned riders.';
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
