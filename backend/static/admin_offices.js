export function initFleetOffices({api, el, onSaved}) {
  const $ = id => document.getElementById(id);
  const form = $('fleet-office-form');
  const directory = $('fleet-offices');
  const coords = $('fleet-office-coordinates');
  const status = $('fleet-office-status');
  const destination = $('fleet-destination');
  let editingId = null;
  let companyCampusIds = [];

  function closeEditor() {
    form.hidden = true;
    editingId = null;
    form.reset();
    coords.open = false;
  }

  function openEditor(office) {
    closeEditor();
    status.textContent = '';
    editingId = office?.id ?? null;
    $('fleet-office-title').textContent = office ? 'Edit office' : 'Add office';
    $('fleet-office-name').value = office?.name || '';
    $('fleet-office-address').value = office?.address || '';
    $('fleet-office-lat').value = office?.latitude ?? '';
    $('fleet-office-lng').value = office?.longitude ?? '';
    form.hidden = false;
    $('fleet-office-name').focus();
  }

  function selectOffice(office) {
    const id = companyCampusIds.includes(office.id) ? 'company' : String(office.id);
    const option = Array.from(destination.options).find(item => item.value === id);
    if (!option) return false;
    destination.value = option.value;
    destination.dispatchEvent(new Event('change', {bubbles: true}));
    destination.focus({preventScroll: true});
    return true;
  }

  function action(label, accessibleName, callback) {
    const button = el('button', label, 'button secondary compact');
    button.type = 'button';
    button.setAttribute('aria-label', accessibleName);
    button.onclick = callback;
    return button;
  }

  function officeRow(office) {
    const item = el('li');
    const info = el('div', null, 'cell-stack');
    info.append(el('strong', office.name), el('span', office.address, 'cell-secondary'));
    if (office.id === 'company') info.append(el('small', 'Company default', 'muted'));
    const actions = el('div', null, 'row-actions');
    if (office.isActive) {
      actions.append(action('Use in plan', 'Use ' + office.name + ' in plan', () => {
        if (!selectOffice(office)) status.textContent = 'Refresh operations to reload this destination.';
      }));
    } else {
      info.append(el('small', office.id === 'company' ? 'Coordinates needed for planning' : 'Inactive', 'muted'));
    }
    actions.append(action('Edit', 'Edit ' + office.name, () => {
      if (office.id === 'company') {
        $('fleet-company-settings').open = true;
        $('company-name').focus();
      } else {
        openEditor(office);
      }
    }));
    item.append(info, actions);
    return item;
  }

  function render(locations, company, aliases = []) {
    companyCampusIds = aliases;
    const offices = locations.filter(location => location.type === 'COMPANY' && !aliases.includes(location.id))
      .sort((a, b) => a.name.localeCompare(b.name));
    if (company) offices.unshift({...company, id: 'company', isActive: company.latitude != null && company.longitude != null});
    $('fleet-office-list').replaceChildren(...offices.map(officeRow));
    if (!offices.length) $('fleet-office-list').append(el('li', 'No office campuses configured.', 'muted'));
  }

  function officePayload() {
    return {
      type: 'COMPANY',
      name: $('fleet-office-name').value.trim(),
      address: $('fleet-office-address').value.trim(),
      latitude: $('fleet-office-lat').value || null,
      longitude: $('fleet-office-lng').value || null,
    };
  }

  async function save(event) {
    event.preventDefault();
    const submit = form.querySelector('[type=submit]');
    if (submit.disabled) return;
    submit.disabled = true;
    status.textContent = 'Saving office…';
    try {
      const path = '/api/admin/locations' + (editingId === null ? '' : '/' + editingId);
      const method = editingId === null ? 'POST' : 'PATCH';
      const {location} = await api(path, {method, body: JSON.stringify(officePayload())});
      closeEditor();
      status.textContent = location.name + ' saved.';
      await onSaved();
      if (location.isActive && selectOffice(location)) status.textContent = location.name + ' selected for this plan.';
    } catch (err) {
      const missingPosition = err.message.includes('Click the map');
      status.textContent = missingPosition ? 'Choose an address suggestion or enter the office coordinates.' : err.message;
      if (missingPosition || !($('fleet-office-lat').value && $('fleet-office-lng').value)) coords.open = true;
    } finally {
      submit.disabled = false;
    }
  }

  $('manage-fleet-offices').onclick = () => {
    directory.open = true;
    directory.querySelector('summary').focus();
    directory.scrollIntoView({block: 'start'});
  };
  $('new-fleet-office').onclick = () => openEditor(null);
  $('cancel-fleet-office').onclick = () => {
    closeEditor();
    status.textContent = '';
    $('new-fleet-office').focus({preventScroll: true});
  };
  $('fleet-office-address').oninput = () => {
    $('fleet-office-lat').value = '';
    $('fleet-office-lng').value = '';
  };
  form.addEventListener('invalid', e => { if (coords.contains(e.target)) coords.open = true; }, true);
  form.onsubmit = save;
  return {render};
}
