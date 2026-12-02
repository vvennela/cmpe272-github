/* Type-ahead address lookup for any <input data-address-search>.
 *
 * Saved places (pickup hubs, company campuses, the company address) answer from our own
 * database almost instantly; Google suggestions are requested a moment later and appended.
 * Choosing a result fills the input, copies coordinates into the inputs named by
 * data-lat-target / data-lng-target, and fires an `address:select` event with the place.
 */
(() => {
  'use strict';

  const SOURCES = { company: 'Company', hub: 'Pickup hub', google: 'Address' };
  let nextId = 0;

  function attach(input) {
    const list = document.createElement('ul');
    list.className = 'address-results';
    list.id = `address-results-${++nextId}`;
    list.setAttribute('role', 'listbox');
    list.hidden = true;
    input.after(list);
    input.parentElement.classList.add('address-search');
    input.setAttribute('role', 'combobox');
    input.setAttribute('aria-autocomplete', 'list');
    input.setAttribute('aria-controls', list.id);
    input.setAttribute('aria-expanded', 'false');
    input.autocomplete = 'off';

    let results = [];
    let active = -1;
    let version = 0;
    let localTimer = 0;
    let remoteTimer = 0;

    function close() {
      list.hidden = true;
      input.setAttribute('aria-expanded', 'false');
      input.removeAttribute('aria-activedescendant');
      active = -1;
    }

    function render() {
      list.replaceChildren(...results.map((place, index) => {
        const item = document.createElement('li');
        item.id = `${list.id}-${index}`;
        item.setAttribute('role', 'option');
        item.setAttribute('aria-selected', String(index === active));
        const label = document.createElement('span');
        label.className = 'address-result-label';
        label.textContent = place.label;
        const meta = document.createElement('span');
        meta.className = 'address-result-meta';
        meta.textContent = [SOURCES[place.source], place.detail !== place.label ? place.detail : ''].filter(Boolean).join(' · ');
        item.append(label, meta);
        item.addEventListener('mousedown', (event) => {
          event.preventDefault(); // keep focus in the input
          choose(index);
        });
        return item;
      }));
      list.hidden = !results.length;
      input.setAttribute('aria-expanded', String(!list.hidden));
      if (active >= 0) input.setAttribute('aria-activedescendant', `${list.id}-${active}`);
      else input.removeAttribute('aria-activedescendant');
    }

    function choose(index) {
      const place = results[index];
      if (!place) return;
      input.value = place.source === 'google' ? place.detail || place.label : place.detail || place.label;
      for (const [attribute, value] of [['latTarget', place.lat], ['lngTarget', place.lng]]) {
        const target = input.dataset[attribute] && document.getElementById(input.dataset[attribute]);
        if (!target) continue;
        target.value = Number(value).toFixed(6);
        target.dispatchEvent(new Event('input', { bubbles: true }));
      }
      close();
      input.dispatchEvent(new CustomEvent('address:select', { bubbles: true, detail: place }));
    }

    async function lookup(query, remote, requestVersion) {
      try {
        const response = await fetch(`/api/map/places?${new URLSearchParams({ q: query, remote: remote ? '1' : '0' })}`,
          { credentials: 'same-origin', signal: AbortSignal.timeout(remote ? 6000 : 3000) });
        if (!response.ok || requestVersion !== version) return;
        const data = await response.json();
        if (requestVersion !== version || document.activeElement !== input) return;
        // The remote answer repeats the saved matches first, so it simply replaces the list.
        if (remote || !results.length || results.every((place) => place.source !== 'google')) {
          results = data.results || [];
          active = results.length ? 0 : -1;
          render();
        }
      } catch {
        // A slow or failed lookup leaves the current suggestions in place.
      }
    }

    input.addEventListener('input', () => {
      const query = input.value.trim();
      const requestVersion = ++version;
      clearTimeout(localTimer);
      clearTimeout(remoteTimer);
      if (query.length < 2) {
        results = [];
        close();
        return;
      }
      localTimer = setTimeout(() => lookup(query, false, requestVersion), 80);
      if (query.length >= 4) remoteTimer = setTimeout(() => lookup(query, true, requestVersion), 350);
    });

    input.addEventListener('keydown', (event) => {
      if (list.hidden) return;
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        active = (active + (event.key === 'ArrowDown' ? 1 : -1) + results.length) % results.length;
        render();
      } else if (event.key === 'Enter' && active >= 0) {
        event.preventDefault();
        choose(active);
      } else if (event.key === 'Escape') {
        close();
      }
    });
    input.addEventListener('blur', close);
  }

  document.querySelectorAll('input[data-address-search]').forEach(attach);
})();
