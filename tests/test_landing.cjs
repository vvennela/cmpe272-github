const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const { JSDOM } = require('jsdom');

const html = fs.readFileSync(path.join(__dirname, '../backend/templates/hub_finder.html'), 'utf8');
const script = fs.readFileSync(path.join(__dirname, '../backend/static/landing.js'), 'utf8');
const hub = { id: '1', name: 'Sunnyvale Transit Center', address: '121 W Evelyn Ave' };
const route = { id: '7', hubId: '1', departure: '23:59:59', stops: [{ name: 'San José office' }] };
const tick = () => new Promise((resolve) => setImmediate(resolve));

function setup(t) {
  const dom = new JSDOM(html, { url: 'http://localhost', runScripts: 'outside-only' });
  const w = dom.window;
  t.after(() => w.close());
  const element = (name) => w.document.getElementById('landing-' + name);
  const calls = [];
  const match = { hub, origin: { lat: 37.3, lng: -122.03 }, distanceKm: 0.8 };
  const responses = {
    '/network': { hubs: [hub], routes: [route] },
    '/hubs/nearest': match,
    '/hubs/1/directions': { routes: [{ duration: '241s', distanceMeters: 820 }] },
    '/routes/7/eta?hubId=1': { status: 'live', arrivalAt: new Date(Date.now() + 240000).toISOString() },
  };
  w.AbortSignal.timeout = AbortSignal.timeout;
  w.fetch = async (path, options) => {
    const key = path.replace('/api/map', '');
    calls.push([key, options.body && JSON.parse(options.body)]);
    return { ok: !!responses[key], status: 503, json: async () => responses[key] };
  };
  w.eval(fs.readFileSync(path.join(__dirname, '../backend/static/distance.js'), 'utf8'));
  w.eval(script);
  return { w, element, calls, responses, submit: (value) => {
    element('address').value = value;
    element('search').dispatchEvent(new w.Event('submit', { cancelable: true }));
  } };
}

test('finder displays loading, then routes a street address and displays live tracking', async (t) => {
  const { element, calls, submit } = setup(t);
  assert.equal(element('result').hidden, true);
  submit('600 W Evelyn Ave, Mountain View');
  assert.equal(element('board').getAttribute('aria-busy'), 'true');
  assert.equal(element('loading').hidden, false);
  await tick();
  assert.equal(element('result').hidden, false);
  assert.equal(element('hub-name').textContent, hub.name);
  assert.equal(element('walk').textContent, '5 min · 0.51 mi');
  assert.equal(element('time-label').textContent, 'Live shuttle ETA');
  assert.match(element('time').textContent, /^4 min$/);
  assert.match(element('route').textContent, /San José office/);
  assert.deepEqual(calls.find(([url]) => url === '/hubs/nearest')[1], { address: '600 W Evelyn Ave, Mountain View' });
});

test('permission denial focuses manual input and configured hub suggestions work without geocoding', async (t) => {
  const { w, element, calls, responses, submit } = setup(t);
  Object.defineProperty(w.navigator, 'geolocation', { value: {
    getCurrentPosition: (_, reject) => reject({ code: 1 }),
  } });
  await tick();
  element('locate').click();
  assert.match(element('status').textContent, /denied/);
  assert.equal(w.document.activeElement, element('address'));
  assert.equal(element('suggestions').options[0].value, hub.name);
  responses['/routes/7/eta?hubId=1'] = { status: 'unavailable' };
  submit(hub.name);
  await tick();
  assert.equal(element('walk').textContent, 'At selected hub');
  assert.equal(element('time-label').textContent, 'Next scheduled departure');
  assert.equal(calls.some(([url]) => url === '/hubs/nearest'), false);
});

test('GPS sends coordinates and labels the fallback distance when walking directions fail', async (t) => {
  const { w, element, calls, responses } = setup(t);
  Object.defineProperty(w.navigator, 'geolocation', { value: {
    getCurrentPosition: (resolve) => resolve({ coords: { latitude: 37.3, longitude: -122.03 } }),
  } });
  delete responses['/hubs/1/directions'];
  element('locate').click();
  await tick();
  assert.deepEqual(calls.find(([url]) => url === '/hubs/nearest')[1], { lat: 37.3, lng: -122.03 });
  assert.equal(element('walk').textContent, '0.5 mi straight line');
  assert.equal(element('board').getAttribute('aria-busy'), 'false');
});
