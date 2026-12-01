const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');

const root = path.resolve(__dirname, '..');
const html = fs.readFileSync(path.join(root, 'backend/templates/dashboard.html'), 'utf8');
const scripts = [
  'backend/static/dashboard_core.js',
  'backend/static/dashboard_map.js',
  'backend/static/dashboard_directions.js',
  'backend/static/dashboard_nearby.js',
  'backend/static/dashboard_network.js',
  'backend/static/dashboard_commute.js',
  'backend/static/dashboard.js',
].map((file) => fs.readFileSync(path.join(root, file), 'utf8'));

const hub1 = {
  id: '1',
  name: 'Sunnyvale Transit Center',
  address: '121 W Evelyn Ave, Sunnyvale, CA',
  type: 'BUS_STOP',
  position: { lat: 37.3781, lng: -122.0307 },
  parking: 'Caltrain lot $5.50/day; enter off W Evelyn Ave.',
  bikeParking: 'BikeLink lockers & covered racks beside station.',
};
const hub2 = {
  id: '2',
  name: 'Berryessa / North San José',
  address: '1620 Berryessa Rd, San Jose, CA',
  type: 'BART',
  position: { lat: 37.3684, lng: -121.8746 },
  parking: 'BART garage $3.00/day weekdays; free weekends.',
  bikeParking: 'BikeLink eLockers near concourse entrance.',
};
const networkRoute = {
  id: '10',
  hubId: '1',
  shuttleId: '5',
  capacity: 24,
  riders: 2,
  departure: '07:30:00',
  arrival: '08:25:00',
  stops: [{ name: 'Office', position: { lat: 37.3361, lng: -121.8856 } }],
};
const tick = () => new Promise((resolve) => setImmediate(resolve));

async function setup(t, nearbyHandler) {
  const dom = new JSDOM(html, { url: 'http://localhost/?hub=1', runScripts: 'outside-only' });
  t.after(() => dom.window.close());
  const w = dom.window;
  w.AbortController = AbortController;
  w.AbortSignal = AbortSignal;
  const $ = (id) => w.document.getElementById(id);
  $('map').dataset.browserKey = '';
  $('map').dataset.mapId = 'DEMO_MAP_ID';

  const calls = [];
  w.fetch = async (url, options = {}) => {
    calls.push({ url, options });
    if (url.endsWith('/network')) {
      return { ok: true, json: async () => ({ hubs: [hub1, hub2], routes: [networkRoute] }) };
    }
    if (url.endsWith('/shuttles')) {
      return { ok: true, json: async () => ({ shuttles: [{ id: '5', status: 'live', updatedAt: '2026-11-30T16:00:00Z', routeId: null, position: { lat: 37.36, lng: -122.02 } }] }) };
    }
    if (url.includes('/nearby')) {
      return nearbyHandler
        ? nearbyHandler(url, options)
        : { ok: true, json: async () => ({ places: [] }) };
    }
    return { ok: true, json: async () => ({ routes: [] }) };
  };

  for (const code of scripts) w.eval(code);
  await tick();
  await tick();
  return { w, $, calls };
}

test('loads nearby parking and classifies free, paid, mixed, and unknown fees', async (t) => {
  const parkingPlaces = [
    {
      id: 'p1',
      displayName: { text: 'Sunnyvale Park & Ride' },
      types: ['parking', 'park_and_ride'],
      formattedAddress: '100 Evelyn Ave',
      location: { latitude: 37.3785, longitude: -122.0309 },
      googleMapsUri: 'https://maps.google.com/?cid=1',
      parkingOptions: { freeParkingLot: true },
      attributions: [{ provider: 'City of Sunnyvale' }],
    },
    {
      id: 'p2',
      displayName: { text: 'Caltrain Paid Lot' },
      types: ['parking'],
      formattedAddress: '121 W Evelyn Ave',
      location: { latitude: 37.3782, longitude: -122.0308 },
      googleMapsUri: 'https://maps.google.com/?cid=2',
      parkingOptions: { paidParkingLot: true, paidGarageParking: true },
    },
    {
      id: 'p3',
      displayName: { text: 'Plaza Mixed Garage' },
      types: ['parking'],
      formattedAddress: '245 S Frances St',
      location: { latitude: 37.377, longitude: -122.029 },
      parkingOptions: { freeParkingLot: true, paidGarageParking: true },
    },
    {
      id: 'p4',
      displayName: { text: 'Overflow Lot <img src=x onerror=alert(1)>' },
      types: ['parking'],
      formattedAddress: '300 Oak St',
      location: { latitude: 37.379, longitude: -122.031 },
    },
  ];
  const { w, $, calls } = await setup(t, async () => ({
    ok: true,
    json: async () => ({ places: parkingPlaces }),
  }));

  const nearbyCalls = calls.filter((c) => c.url.includes('/nearby'));
  assert.equal(nearbyCalls.length, 1);
  assert.match(nearbyCalls[0].url, /\/api\/map\/hubs\/1\/nearby\?category=parking$/);

  const notesText = $('nearby-hub-notes').textContent;
  assert.match(notesText, /\$5\.50\/day/);
  assert.match(notesText, /BikeLink lockers/);

  const resultsText = $('nearby-results').textContent;
  assert.match(resultsText, /Park & Ride/);
  assert.match(resultsText, /Free parking/);
  assert.match(resultsText, /Paid parking/);
  assert.match(resultsText, /Free & paid options/);
  assert.match(resultsText, /Fee unknown/);
  assert.match(resultsText, /City of Sunnyvale/);
  assert.equal($('nearby-results').querySelectorAll('img').length, 0);
  assert.match(resultsText, /<img/);
  const firstLink = $('nearby-results').querySelector('a');
  assert.equal(firstLink.href, 'https://maps.google.com/?cid=1');
  assert.equal(w.document.querySelector('[data-nearby-category="parking"]').getAttribute('aria-pressed'), 'true');
});

test('switching hubs aborts pending nearby requests and updates operator notes and results', async (t) => {
  let resolveFirst;
  let firstSignal;
  const { w, $, calls } = await setup(t, (url, options) => {
    if (url.includes('/hubs/1/')) {
      firstSignal = options.signal;
      return new Promise((resolve) => { resolveFirst = resolve; });
    }
    return Promise.resolve({
      ok: true,
      json: async () => ({
        places: [{
          id: 'b1',
          displayName: { text: 'Berryessa BART Garage' },
          types: ['parking', 'park_and_ride'],
          parkingOptions: { paidGarageParking: true },
        }],
      }),
    });
  });

  w.document.querySelectorAll('.hub-card')[1].click();
  assert.equal(firstSignal.aborted, true);
  resolveFirst({
    ok: true,
    json: async () => ({ places: [{ id: 'stale', displayName: { text: 'Stale Sunnyvale Lot' } }] }),
  });
  await tick();
  await tick();

  assert.match($('nearby-hub-label').textContent, /Berryessa/);
  assert.match($('nearby-hub-notes').textContent, /\$3\.00\/day weekdays/);
  assert.match($('nearby-hub-notes').textContent, /BikeLink eLockers/);
  assert.match($('nearby-results').textContent, /Berryessa BART Garage/);
  assert.doesNotMatch($('nearby-results').textContent, /Stale Sunnyvale Lot/);
  assert.ok(calls.some((c) => c.url.includes('/api/map/hubs/2/nearby?category=parking')));
});

test('category tabs load transit stops, cafés, and restaurants and handle retry on error', async (t) => {
  let failNext = false;
  const { w, $, calls } = await setup(t, async (url) => {
    if (failNext) {
      failNext = false;
      return { ok: false, json: async () => ({ error: 'Google Maps is not configured.' }) };
    }
    if (url.includes('category=transit')) {
      return {
        ok: true,
        json: async () => ({
          places: [{ id: 't1', displayName: { text: 'Sunnyvale Caltrain' }, types: ['train_station'] }],
        }),
      };
    }
    if (url.includes('category=cafe')) {
      return {
        ok: true,
        json: async () => ({
          places: [{ id: 'c1', displayName: { text: 'Bean Scene Café' }, types: ['cafe'] }],
        }),
      };
    }
    if (url.includes('category=restaurant')) {
      return {
        ok: true,
        json: async () => ({
          places: [{ id: 'r1', displayName: { text: 'Evelyn Bistro' }, types: ['restaurant'] }],
        }),
      };
    }
    return { ok: true, json: async () => ({ places: [] }) };
  });

  w.document.querySelector('[data-nearby-category="transit"]').click();
  await tick();
  await tick();
  assert.match($('nearby-results').textContent, /Sunnyvale Caltrain/);
  assert.match($('nearby-results').textContent, /Train station/);

  w.document.querySelector('[data-nearby-category="cafe"]').click();
  await tick();
  await tick();
  assert.match($('nearby-results').textContent, /Bean Scene Café/);

  failNext = true;
  w.document.querySelector('[data-nearby-category="restaurant"]').click();
  await tick();
  await tick();
  assert.equal($('nearby-retry').hidden, false);
  assert.match($('nearby-status').textContent, /not configured yet/i);

  $('nearby-retry').click();
  await tick();
  await tick();
  assert.equal($('nearby-retry').hidden, true);
  assert.match($('nearby-results').textContent, /Evelyn Bistro/);
  assert.ok(calls.some((c) => c.url.includes('category=restaurant')));
});
