// Minimal local Maps SDK double. The browser drives the real application and Flask endpoints.
(() => {
  const midpoints = {
    '{sfcF~}ahVzh@k{Bz|@w}C': [37.388, -122.0561],
    '{sfcF~}ahVr]gbCbhA{vC': [37.3898, -122.055],
    '{sfcF~}ahV~k@oaDvy@swB': [37.3875, -122.05],
    '{sfcF~}ahVzOcdCzuA_uC': [37.392, -122.0547],
  };
  const decoded = new WeakMap();
  window.testDirectionsPaths = [];
  class FixtureMap {
    constructor(element) { this.element = element; element.replaceChildren(); }
    fitBounds() {}
    addListener() { return {remove() {}}; }
  }
  class Polyline {
    constructor({map, path: points}) {
      if (map instanceof FixtureMap && decoded.has(points)) window.testDirectionsPaths.push(decoded.get(points));
    }
    setMap() {}
  }
  window.google = {maps: {
    Map: FixtureMap, Polyline,
    LatLngBounds: class { extend() {} },
    InfoWindow: class { close() {} },
    marker: {AdvancedMarkerElement: class { constructor() { return document.createElement('span'); } }},
    event: {clearInstanceListeners() {}},
    geometry: {encoding: {decodePath(encoded) {
      if (!midpoints[encoded]) throw new Error('Unexpected fixture geometry');
      const [lat, lng] = midpoints[encoded];
      const path = [{lat: 37.3947, lng: -122.076}, {lat, lng}, {lat: 37.3781, lng: -122.0307}];
      decoded.set(path, encoded);
      return path;
    }}}
  }};
})();
