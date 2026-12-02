// The Overview and the hub editor use the same Maps SDK on the admin page.
let sdk;
export function loadAdminMaps(key) {
  if (!key) return Promise.reject(new Error('Google Maps is not configured'));
  if (window.google?.maps?.marker) return Promise.resolve(window.google.maps);
  if (!sdk) sdk = new Promise((resolve, reject) => {
    const script = document.createElement('script');
    const timer = setTimeout(fail, 12000);
    function fail() {
      clearTimeout(timer);
      delete window.shuttleScopeAdminMapReady;
      script.remove();
      sdk = null;
      reject(new Error('Google Maps unavailable'));
    }
    window.shuttleScopeAdminMapReady = () => {
      clearTimeout(timer);
      delete window.shuttleScopeAdminMapReady;
      resolve(window.google.maps);
    };
    script.onerror = fail;
    script.async = true;
    script.src = 'https://maps.googleapis.com/maps/api/js?' + new URLSearchParams({
      key, callback: 'shuttleScopeAdminMapReady', libraries: 'marker,geometry', loading: 'async', v: 'quarterly',
    });
    document.head.append(script);
  });
  return sdk;
}

const coords = row => ({lat: row.latitude, lng: row.longitude});

export function googleCoverageMap(maps, host) {
  const map = new maps.Map(host, {
    center: {lat: 37.62, lng: -122.14}, zoom: 9, maxZoom: 20,
    mapId: host.dataset.mapId || 'DEMO_MAP_ID', gestureHandling: 'greedy',
    ...(maps.ColorScheme?.DARK ? {colorScheme: maps.ColorScheme.DARK} : {}),
    fullscreenControl: true, zoomControl: true, mapTypeControl: false, streetViewControl: false,
  });
  const layer = new EmployeeMapLayer(map, host);
  const markers = new Map();
  const circle = new maps.Circle({clickable: false, strokeColor: '#cbd0d4', strokeWeight: 1.5,
    fillColor: '#d3d3d3', fillOpacity: 0.29});
  let bounds;
  let workers = [];
  let onSelect;
  function setPopulation(hubs, mapped, select) {
    onSelect = select;
    workers = mapped;
    bounds = new maps.LatLngBounds();
    layer.points = workers.map(emp => ({...coords(emp), hubId: emp.pickupLocationId}));
    layer.points.forEach(point => bounds.extend(point));
    const ids = new Set(hubs.map(hub => hub.id));
    for (const [id, marker] of markers) {
      if (!ids.has(id)) { marker.map = null; markers.delete(id); }
    }
    for (const hub of hubs) {
      const position = coords(hub);
      bounds.extend(position);
      let marker = markers.get(hub.id);
      if (!marker) {
        marker = new maps.marker.AdvancedMarkerElement({map, position, title: hub.name,
          gmpClickable: true, anchorTop: '-50%'});
        const badge = document.createElement('span');
        badge.className = 'hub-marker';
        badge.textContent = 'H';
        marker.append(badge);
        marker.addEventListener('gmp-click', () => onSelect(hub.id));
        markers.set(hub.id, marker);
      } else {
        marker.position = position;
        marker.title = hub.name;
      }
    }
  }
  function select(hub, moveCamera) {
    layer.selectedHub = hub?.id ?? null;
    layer.draw();
    circle.setMap(null);
    for (const [id, marker] of markers) marker.firstElementChild?.classList.toggle('selected', id === hub?.id);
    if (!hub) {
      if (moveCamera && !bounds.isEmpty()) map.fitBounds(bounds, 32);
      return;
    }
    const center = coords(hub);
    const assigned = workers.filter(emp => emp.pickupLocationId === hub.id);
    if (assigned.length) {
      const radius = assigned.reduce((max, worker) => Math.max(max,
        maps.geometry.spherical.computeDistanceBetween(center, coords(worker))), 0);
      circle.setOptions({map, center, radius: Math.max(10, radius)});
      if (moveCamera) map.fitBounds(circle.getBounds(), 40);
    } else if (moveCamera) {
      map.panTo(center);
      map.setZoom(14);
    }
  }
  return {setPopulation, select, whenTilesReady: callback => maps.event.addListenerOnce(map, 'tilesloaded', callback)};
}
