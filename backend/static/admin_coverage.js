import { googleCoverageMap, loadAdminMaps } from "./admin_google_map.js";

// The basemap and points share a local equirectangular projection centered on the Bay Area.
const project = ({ longitude, latitude }) => ({ x: (longitude + 123.2) * 790, y: (38.6 - latitude) * 1000 });
const positioned = row => Number.isFinite(row.latitude) && Number.isFinite(row.longitude);

function svg(tag, attributes) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  return node;
}

function extent(points) {
  const xs = points.map(p => p.x), ys = points.map(p => p.y);
  const left = Math.min(...xs), right = Math.max(...xs), top = Math.min(...ys), bottom = Math.max(...ys);
  const pad = 38;
  return [left - pad, top - pad, right - left + 2 * pad, bottom - top + 2 * pad];
}

function renderHubDemand(hubs, byHub, select) {
  const chart = document.getElementById('hub-demand');
  const topHubs = hubs.filter(h => byHub.has(h.id))
    .sort((a, b) => byHub.get(b.id).length - byHub.get(a.id).length || a.name.localeCompare(b.name)).slice(0, 5);
  chart.replaceChildren(...topHubs.map(hub => {
    const row = document.createElement('li');
    const choose = document.createElement('button');
    choose.type = 'button';
    choose.className = 'demand-hub';
    choose.textContent = hub.name;
    choose.onclick = () => select(hub.id);
    const count = byHub.get(hub.id).length;
    const total = document.createElement('span');
    total.textContent = count;
    const bar = document.createElement('meter');
    bar.setAttribute('aria-label', hub.name + ' assigned employees');
    bar.max = byHub.get(topHubs[0].id).length;
    bar.value = count;
    row.append(choose, total, bar);
    return row;
  }));
  if (!topHubs.length) chart.textContent = 'No hub assignments yet.';
}

function hubCard(hub, assigned, select) {
  const card = document.createElement('button');
  card.type = 'button';
  card.className = 'hub-card';
  card.dataset.id = hub.id;
  const name = document.createElement('strong');
  name.textContent = hub.name;
  const address = document.createElement('span');
  address.className = 'address';
  address.textContent = hub.address;
  const count = document.createElement('span');
  count.className = 'route-count';
  count.textContent = `${assigned} assigned`;
  card.append(name, address, count);
  card.addEventListener('click', select);
  return card;
}

let roadMap;
let startingRoadMap;
let latestCoverage;

function enableRoadMap() {
  const host = document.getElementById('coverage-google');
  if (startingRoadMap || !host.dataset.browserKey) return;
  const fallback = document.getElementById('coverage-map');
  const controls = document.getElementById('coverage-zoom');
  const useLocalMap = () => {
    roadMap = null;
    host.hidden = true;
    host.classList.remove('loading-tiles');
    host.inert = false;
    fallback.hidden = false;
    fallback.style.display = '';
    controls.hidden = false;
  };
  startingRoadMap = true;
  window.gm_authFailure = () => { window.dispatchEvent(new Event('admin-map-auth-failed')); useLocalMap(); };
  loadAdminMaps(host.dataset.browserKey).then(maps => {
    host.classList.add('loading-tiles');
    host.inert = true;
    host.hidden = false;
    const initializing = googleCoverageMap(maps, host);
    roadMap = initializing;
    latestCoverage(true);
    initializing.whenTilesReady(() => {
      if (roadMap !== initializing) return;
      host.classList.remove('loading-tiles');
      host.inert = false;
      fallback.style.display = 'none';
      controls.hidden = true;
    });
  }).catch(useLocalMap);
}

function enableOfflineNavigation(map) {
  if (map.dataset.draggable) return;
  map.dataset.draggable = 'true';
  let drag;
  const position = event => new DOMPoint(event.clientX, event.clientY).matrixTransform(map.getScreenCTM().inverse());
  const size = () => Array.from(map.getAttribute('viewBox').split(' '), Number);
  function zoom(factor, anchor) {
    const [x, y, w, h] = size();
    if (w * factor < 6 || w * factor > 8000) return;
    const p = anchor || {x: x + w / 2, y: y + h / 2};
    map.setAttribute('viewBox', [p.x + (x - p.x) * factor, p.y + (y - p.y) * factor, w * factor, h * factor].join(' '));
  }
  map.onpointerdown = event => {
    if (event.button !== 0 || event.target.closest('[role=button]')) return;
    map.setPointerCapture(event.pointerId);
    drag = position(event);
  };
  map.onpointermove = event => {
    if (!drag) return;
    const p = position(event), [x, y, w, h] = size();
    map.setAttribute('viewBox', [x + drag.x - p.x, y + drag.y - p.y, w, h].join(' '));
  };
  map.onlostpointercapture = () => { drag = null; };
  map.addEventListener('wheel', event => {
    event.preventDefault();
    zoom(event.deltaY < 0 ? 0.8 : 1.25, position(event));
  }, {passive: false});
  const buttons = document.getElementById('coverage-zoom').querySelectorAll('button');
  buttons[0].onclick = () => zoom(0.7);
  buttons[1].onclick = () => zoom(1 / 0.7);
}

export function renderCoverage(locations, workers, onSelect) {
  const map = document.getElementById('coverage-map');
  enableOfflineNavigation(map);
  const list = document.getElementById('coverage-list');
  const hubs = locations.filter(loc => loc.type !== 'COMPANY' && positioned(loc));
  const mapped = workers.filter(positioned);
  const byHub = new Map();
  for (const emp of workers) {
    if (!byHub.has(emp.pickupLocationId)) byHub.set(emp.pickupLocationId, []);
    byHub.get(emp.pickupLocationId).push(emp);
  }
  const initialView = map.dataset.selected === undefined;
  let selected = hubs.find(hub => String(hub.id) === map.dataset.selected)?.id ?? null;
  document.getElementById('coverage-count').textContent = hubs.length;
  list.replaceChildren();
  renderHubDemand(hubs, byHub, selectHub);
  const bounds = extent([...mapped, ...hubs,
    {latitude: 37.27, longitude: -122.53}, {latitude: 37.94, longitude: -121.80}].map(project));
  const ring = map.querySelector('.coverage-ring');
  const workerLayer = map.querySelector('.coverage-workers');
  const hubLayer = map.querySelector('.coverage-hubs');
  const points = mapped.map(emp => {
    const {x, y} = project(emp);
    return svg('circle', {cx: x, cy: y, r: 2.7, 'data-hub': emp.pickupLocationId ?? ''});
  });
  workerLayer.replaceChildren(...points);
  hubLayer.replaceChildren();
  hubs.forEach(hub => {
    const {x, y} = project(hub);
    const pin = svg('g', {transform: `translate(${x} ${y})`, role: 'button', tabindex: 0, 'aria-label': hub.name, 'data-id': hub.id});
    const title = svg('title', {});
    title.textContent = hub.name;
    pin.append(title, svg('circle', {r: 15, fill: 'transparent'}), svg('circle', {r: 7, class: 'hub-pin'}));
    const select = () => selectHub(hub.id);
    const card = hubCard(hub, byHub.get(hub.id)?.length || 0, select);
    list.append(card);
    pin.addEventListener('click', select);
    pin.addEventListener('keydown', event => {
      if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); select(); }
    });
    hubLayer.append(pin);
  });

  function selectHub(hubId) {
    selected = hubId;
    showSelection(true, true);
  }

  function showSelection(moveCamera, clicked = false) {
    const id = String(selected ?? '');
    map.dataset.selected = id;
    const hub = hubs.find(item => String(item.id) === id);
    let viewBox = bounds;
    let summary = `${mapped.length.toLocaleString()} employees mapped · ${(workers.length - mapped.length).toLocaleString()} without coordinates`;
    ring.setAttribute('visibility', 'hidden');
    workerLayer.classList.toggle('has-selection', Boolean(hub));
    points.forEach(dot => dot.classList.toggle('assigned', Boolean(hub) && dot.dataset.hub === id));
    for (const card of list.children) card.setAttribute('aria-pressed', String(card.dataset.id === id));
    for (const pin of hubLayer.children) pin.setAttribute('aria-pressed', String(pin.dataset.id === id));
    if (hub) {
      const center = project(hub);
      const assigned = byHub.get(hub.id) || [];
      const known = assigned.filter(positioned).map(project);
      summary = `${hub.name} · ${assigned.length} assigned · ${known.length} mapped`;
      if (known.length) {
        const radius = known.reduce((max, p) => Math.max(max, Math.hypot(p.x - center.x, p.y - center.y)), 0);
        ring.setAttribute('cx', center.x);
        ring.setAttribute('cy', center.y);
        ring.setAttribute('r', Math.max(radius, 1));
        ring.setAttribute('visibility', 'visible');
        const span = Math.max(radius + 24, 110);
        viewBox = [center.x - span, center.y - span, span * 2, span * 2];
      }
    }
    if (moveCamera) map.setAttribute('viewBox', viewBox.join(' '));
    roadMap?.select(hub, moveCamera);
    onSelect(hub?.id ?? null, clicked);
    document.getElementById('coverage-caption').textContent = summary;
  }
  document.getElementById('coverage-all').onclick = () => selectHub(null);
  latestCoverage = (moveCamera) => {
    roadMap?.setPopulation(hubs, mapped, selectHub);
    showSelection(moveCamera);
  };
  latestCoverage(initialView);
  enableRoadMap();
}
