const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {JSDOM} = require('jsdom');

const root = path.resolve(__dirname, '..');
const script = fs.readFileSync(path.join(root, 'backend/static/driver_tracking.js'), 'utf8');
const tick = () => new Promise(resolve => setImmediate(resolve));

function setup(t) {
  const dom = new JSDOM(`<meta name="csrf-token" content="fixture">
    <select id="tracking-route"><option value="4" data-shuttle="9">Morning</option></select>
    <button id="tracking-start">Start</button><button id="tracking-stop" disabled>Stop</button>
    <p id="tracking-status"></p>`, {url: 'https://localhost/', runScripts: 'outside-only'});
  t.after(() => dom.window.close());
  const w = dom.window;
  w.AbortSignal = AbortSignal;
  const device = {requests: [], cleared: [], fresh: 0};
  Object.defineProperty(w.navigator, 'geolocation', {value: {
    watchPosition(success, failure) { device.position = success; device.failure = failure; return 17; },
    clearWatch(id) { device.cleared.push(id); },
    getCurrentPosition() { device.fresh++; },
  }});
  w.setInterval = (callback, ms) => { device.heartbeat = callback; device.interval = ms; return 8; };
  w.clearInterval = id => { if (id === 8) device.heartbeat = null; };
  w.fetch = async (url, options) => {
    assert.equal(url, '/api/admin/shuttles/9/position');
    assert.equal(options.headers['X-CSRF-Token'], 'fixture');
    device.requests.push(JSON.parse(options.body));
    return {ok: true};
  };
  w.eval(script);
  const el = name => w.document.getElementById('tracking-' + name);
  return {device, el};
}

test('device GPS permission denial closes the trip and clears location callbacks', async t => {
  const {device, el} = setup(t);
  assert.equal(device.position, undefined);
  el('start').click(); await tick();
  device.failure({code: 1}); await tick();
  assert.deepEqual(device.requests.map(r => r.action), ['start', 'stop']);
  assert.deepEqual(device.cleared, [17]);
  assert.equal(device.heartbeat, null);
  assert.equal(el('start').disabled, false);
  assert.match(el('status').textContent, /denied/);
});

test('a stopped shuttle requests fresh GPS and an ended trip ignores late fixes', async t => {
  const {device, el} = setup(t);
  el('start').click(); await tick();
  assert.equal(device.interval, 30000);
  device.heartbeat();
  assert.equal(device.fresh, 1);
  const fix = {timestamp: Date.now(), coords: {latitude: 37.1, longitude: -122}};
  device.position(fix); await tick();
  assert.equal(device.requests[1].observedAt, new Date(fix.timestamp).toISOString());
  el('stop').click(); await tick();
  device.position({...fix, timestamp: fix.timestamp + 1000}); await tick();
  assert.equal(device.requests.length, 3);
  assert.equal(device.requests.at(-1).action, 'stop');
});
