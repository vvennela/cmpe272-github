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
const hub = { id: '1', name: 'Sunnyvale', address: 'Hub Road', type: 'BUS_STOP', position: {lat:37.3781,lng:-122.0307} };
const other = { ...hub, id: '2', name: 'Berryessa' };
const route = { duration:'600s', distanceMeters:1200, polyline:{encodedPolyline:'test-path'}, warnings:['Use sidewalks.'], legs:[{steps:[{navigationInstruction:{instructions:'Walk north.'}},{transitDetails:{transitLine:{nameShort:'22'},stopDetails:{departureStop:{name:'A'},arrivalStop:{name:'B'}}}}]}] };
const tick = () => new Promise((resolve) => setImmediate(resolve));
const networkRoute = { id:'10', hubId:'1', shuttleId:'5', capacity:24, riders:2, departure:'07:30:00', arrival:'08:25:00', stops:[{name:'Office',position:{lat:37.3361,lng:-121.8856}}] };
async function setup(t, directionsResponse, browserMap = false, authenticated = false, getShuttles) {
  const dom = new JSDOM(html, { url:'http://localhost/?hub=1', runScripts:'outside-only' });
  t.after(() => dom.window.close());
  const w = dom.window;
  w.AbortController = AbortController; w.AbortSignal = AbortSignal;
  const calls = [];
  w.fetch = async (url, options = {}) => {
    calls.push({url,options});
    if (url.endsWith('/network')) return {ok:true,json:async()=>({hubs:[hub,other],routes:[networkRoute]})};
    if (url.endsWith('/shuttles') && getShuttles) return {ok:true,json:async()=>({shuttles:getShuttles()})};
    if (url.endsWith('/shuttles')) return {ok:true,json:async()=>({shuttles:[{id:'5',status:'live',updatedAt:'2026-11-30T16:00:00Z',routeId:null,position:{lat:37.36,lng:-122.02}}]})};
    if (url.endsWith('/arrival-alert')) return {ok:true,json:async()=>({alert:null})};
    if (!directionsResponse && url.endsWith('/profile')) return {ok:true,json:async()=>({home:{},nearbyHubs:[]})};
    if (url.includes('/nearby')) return {ok:true,json:async()=>({places:[]})};
    return directionsResponse ? directionsResponse(url, options) : {ok:true,json:async()=>({routes:[route]})};
  };
  const $ = (id) => w.document.getElementById(id);
  if (authenticated) $('commute-panel').dataset.authenticated = 'true';
  w.HTMLElement.prototype.scrollIntoView = function() {};
  // All Google classes and network calls are mocked; no keys or billable requests.
  $('map').dataset.browserKey = browserMap === 'loading' ? 'test-browser-key' : '';
  $('map').dataset.mapId = 'DEMO_MAP_ID';
  const maps = { polylines:[], markers:[], instances:[] };
  function installGoogle() {
    w.google = {maps:{
      Map:class { constructor(element,options){ this.element=element;this.options=options;maps.instances.push(this); } fitBounds(bounds){maps.bounds=bounds;} },
      LatLngBounds:class { constructor(){this.points=[];} extend(point){this.points.push(point);} },
      Polyline:class { constructor(options){Object.assign(this,options);maps.polylines.push(this);} setMap(value){this.map=value;} },
      InfoWindow:class { setContent(content){maps.info=content;} open(options){maps.infoAnchor=options.anchor;} close(){} },
      marker:{AdvancedMarkerElement:class { constructor(options){Object.assign(this,options);this.listeners={};maps.markers.push(this);} append(content){this.content=content;this.firstElementChild=content;} addEventListener(event,listener){this.listeners[event]=listener;} removeEventListener(event){delete this.listeners[event];} }},
      event:{clearInstanceListeners(){}},
      geometry:{encoding:{decodePath:()=>[hub.position,other.position]}}
    }};
  }
  if (browserMap === true) installGoogle();
  for (const code of scripts) w.eval(code);
  await tick(); await tick();
  function submit(address = '1 Main St', mode = 'WALK') {
    $('directions-origin').value = address;
    w.document.querySelector(`input[value="${mode}"]`).checked = true;
    $('directions-form').dispatchEvent(new w.Event('submit',{cancelable:true}));
  }
  function finishGoogleLoad() {
    const tag = w.document.querySelector('script[src*="maps.googleapis.com"]');
    const callback = new URL(tag.src).searchParams.get('callback');
    installGoogle(); w[callback]();
  }
  return {w,$,calls,submit,maps,installGoogle,finishGoogleLoad};
}

test('street address is submitted alongside coordinate lookup',async(t)=>{
  const {$,w,calls}=await setup(t,async(url,options)=>{
    if(url.endsWith('/hubs/nearest')) return {ok:true,json:async()=>({
      hub:{id:'2',name:'Berryessa',address:'Main St',position:{lat:37.37,lng:-122}},
      distanceKm:5,
      origin:{lat:37.38,lng:-122.01,formattedAddress:'1 Main St, Test City'}
    })};
    return {ok:true,json:async()=>({routes:[route]})};
  });
  $('nearest-address').value='1 Main St';
  $('street-address').dispatchEvent(new w.Event('submit',{cancelable:true})); await tick(); await tick();
  const sent=calls.find(c=>c.url.endsWith('/hubs/nearest'));
  assert.deepEqual(JSON.parse(sent.options.body),{address:'1 Main St'});
  assert.match($('location-status').textContent,/Berryessa is 5 km/);
  assert.match($('location-status').textContent,/1 Main St, Test City/);
});

test('blank address focuses the input without a billable directions request',async(t)=>{
  const {$,submit,calls,w}=await setup(t);
  submit('   ');
  assert.equal($('directions-origin').getAttribute('aria-invalid'),'true');
  assert.equal(w.document.activeElement,$('directions-origin'));
  assert.equal(calls.filter(c=>c.url.endsWith('/directions')).length,0);
});

test('shows duration, distance, instructions, warnings and a safe Google navigation link',async(t)=>{
  const {$,submit,calls}=await setup(t);
  submit('1 Main St','TRANSIT'); await tick(); await tick();
  const sent=calls.find(c=>c.url.endsWith('/directions'));
  assert.deepEqual(JSON.parse(sent.options.body),{origin:'1 Main St',travelMode:'TRANSIT'});
  assert.match($('directions-results').textContent,/10 min · 1.2 km · Transit/);
  assert.match($('directions-results').textContent,/Take 22 from A to B/);
  assert.match($('directions-results').textContent,/Use sidewalks/);
  assert.equal(new URL($('directions-results').querySelector('a').href).hostname,'www.google.com');
  assert.match($('directions-map-status').textContent,/map is unavailable/);
  assert.equal($('get-directions').disabled,false);
});

test('draws returned geometry on Google Maps when available',async(t)=>{
  const {$,submit,maps}=await setup(t,null,true);
  submit(); await tick(); await tick();
  assert.equal($('show-route').hidden,false);
  assert.equal(maps.instances.length,1);
  const drawn=maps.polylines.find(line=>line.strokeWeight===5);
  assert.equal(drawn.path.length,2);
  assert.equal(drawn.map,maps.instances[0]);
  assert.equal(maps.bounds.points.length,2);
});

test('empty routes and missing Google configuration have useful retry states',async(t)=>{
  let error=false;
  const {$,submit}=await setup(t,async()=>({ok:!error,json:async()=>error?{error:'Google Maps is not configured.'}:{routes:[]}}));
  submit(); await tick();
  assert.match($('directions-results').textContent,/No route found/);
  error=true; submit(); await tick();
  assert.match($('directions-status').textContent,/not configured yet/);
  assert.equal($('directions-origin').value,'1 Main St');
  assert.equal($('get-directions').disabled,false);
});

test('switching hubs aborts requests and ignores a late response',async(t)=>{
  let finish, signal;
  const {$,w,submit}=await setup(t,(_url,options)=>{
    signal=options.signal;
    return new Promise(resolve=>{finish=resolve;});
  });
  submit();
  w.document.querySelectorAll('.hub-card')[1].click();
  assert.equal(signal.aborted,true);
  finish({ok:true,json:async()=>({routes:[route]})});await tick();
  assert.match($('directions-destination').textContent,/Berryessa/);
  assert.doesNotMatch($('directions-results').textContent,/10 min/);
  assert.equal($('get-directions').disabled,false);
});

test('input/mode changes invalidate old directions and duplicate submit is blocked',async(t)=>{
  let finish;
  const {$,w,submit,calls}=await setup(t,()=>new Promise(resolve=>{finish=resolve;}));
  submit();submit();
  assert.equal(calls.filter(c=>c.url.endsWith('/directions')).length,1);
  $('directions-origin').dispatchEvent(new w.Event('input'));
  finish({ok:true,json:async()=>({routes:[route]})});await tick();
  assert.doesNotMatch($('directions-results').textContent,/10 min/);
  w.document.querySelector('input[value="DRIVE"]').dispatchEvent(new w.Event('change'));
  assert.match($('directions-status').textContent,/Travel mode changed/);
});

test('instructions are text rather than executable HTML',async(t)=>{
  const bad={...route,legs:[{steps:[{navigationInstruction:{instructions:'<img src=x onerror=alert(1)>'}}]}]};
  const {$,submit}=await setup(t,async()=>({ok:true,json:async()=>({routes:[bad]})}));
  submit();await tick();
  assert.equal($('directions-results').querySelectorAll('img').length,0);
  assert.match($('directions-results').textContent,/<img/);
});

test('network markers and scheduled stops use one shared Google map',async(t)=>{
  const {maps,w}=await setup(t,null,true,true);
  assert.equal(maps.instances.length,1);
  assert.equal(maps.instances[0].element.id,'map');
  assert.ok(maps.markers.some(marker=>marker.title==='Stop: Office'));
  assert.ok(maps.markers.some(marker=>marker.title.startsWith('Shuttle 5')));
  const hubMarker=maps.markers.find(marker=>marker.title==='Select Berryessa');
  hubMarker.listeners['gmp-click']();
  assert.match(w.document.getElementById('schedule').textContent,/No shuttles scheduled/);
  assert.equal(maps.instances.length,1);
  assert.ok(hubMarker.content.className.includes('selected'));
  assert.equal(maps.markers.filter(marker=>marker.title==='Select Berryessa').length,1);
});

test('directions reuse the network map and clear when travel mode changes',async(t)=>{
  const {$,w,submit,maps}=await setup(t,null,true);
  submit();await tick();await tick();
  const path=maps.polylines.find(line=>line.strokeWeight===5);
  assert.equal(path.map,maps.instances[0]);
  assert.equal(maps.instances.length,1);
  assert.equal($('show-route').hidden,false);
  w.document.querySelector('input[value="DRIVE"]').dispatchEvent(new w.Event('change'));
  assert.equal(path.map,null);
  assert.equal($('show-route').hidden,true);
  assert.ok(maps.markers.find(marker=>marker.title==='Select Sunnyvale').map);
});

test('a slow SDK load is shared and a stale trip is not drawn after hub selection',async(t)=>{
  const {$,w,submit,maps,finishGoogleLoad}=await setup(t,null,'loading');
  submit();await tick();
  assert.equal(w.document.querySelectorAll('script[src*="maps.googleapis.com"]').length,1);
  w.document.querySelectorAll('.hub-card')[1].click();
  finishGoogleLoad();await tick();await tick();
  assert.equal(maps.instances.length,1);
  assert.equal(maps.polylines.filter(line=>line.strokeWeight===5).length,0);
  assert.equal($('show-route').hidden,true);
  assert.match($('directions-destination').textContent,/Berryessa/);
});

test('map failures preserve schedules and a retry can recover',async(t)=>{
  const {$,w,maps,installGoogle}=await setup(t,null,'loading');
  w.document.querySelector('script[src*="maps.googleapis.com"]').onerror();await tick();await tick();
  assert.match($('map-status').textContent,/could not load/);
  assert.match($('schedule').textContent,/22 seats available/);
  assert.equal($('fit-map').disabled,true);
  assert.equal($('retry-map').disabled,false);
  installGoogle();$('retry-map').click();await tick();await tick();
  assert.equal(maps.instances.length,1);
  assert.equal($('retry-map').hidden,true);
  assert.equal($('fit-map').disabled,false);
});

test('address lookup plots its returned location on the shared map',async(t)=>{
  const origin={lat:37.38,lng:-122.01,formattedAddress:'1 Main St, Test City'};
  const {$,w,maps}=await setup(t,async()=>({ok:true,json:async()=>({hub:other,distanceKm:5,origin})}),true);
  $('nearest-address').value='1 Main St';
  $('street-address').dispatchEvent(new w.Event('submit',{cancelable:true}));await tick();await tick();
  assert.equal(maps.instances.length,1);
  const marker=maps.markers.find(item=>item.title===origin.formattedAddress);
  assert.equal(marker.position.lat,origin.lat);
  assert.equal(marker.map,maps.instances[0]);
});

test('refreshing network data does not create a second map',async(t)=>{
  const {$,maps}=await setup(t,null,true);
  $('refresh').click();await tick();await tick();
  assert.equal(maps.instances.length,1);
  assert.equal(maps.markers.filter(marker=>marker.title.startsWith('Select ')).length,2);
});


test('employee commute stop preview reuses Google map and clears on hub change',async(t)=>{
  const {$,w,maps}=await setup(t,async(url)=>({ok:true,json:async()=>url.endsWith('/profile') ? {home:{},nearbyHubs:[]} : {itineraries:[{rank:1,scenario:'Walk + Shuttle',walkingDistanceMeters:100,legs:[{mode:'WALK',origin:{name:'Home',lat:37.35,lng:-121.9},destination:{name:'Hub',lat:37.38,lng:-122}}]}]} }),true,true);
  $('commute-plan-form').dispatchEvent(new w.Event('submit',{cancelable:true}));
  await tick(); await tick();
  const button=[...$('commute-results').querySelectorAll('button')].find(b=>b.textContent.includes('Preview stops'));
  assert.ok(button);
  button.click(); await tick(); await tick();
  assert.equal(maps.instances.length,1);
  assert.match($('map-status').textContent,/connects stops only/);
  assert.equal(w.document.activeElement,$('map-heading'));
  const preview=maps.polylines.find(p=>p.map && p.path?.[0]?.lat===37.35);
  assert.ok(preview);
  $('hub-list').children[1].click();
  assert.equal(preview.map,null);
});

test('employee sees an estimate for an interpolated shuttle stop and a date for an overnight arrival', async (t) => {
  const trip = {
    rank: 1, scenario: 'Shuttle', departureTime: '23:55', arrivalTime: '00:10', totalDurationMinutes: 15,
    transferCount: 0, walkingDistanceMeters: 0, legs: [{
      mode: 'SHUTTLE', origin: {name: 'Intermediate stop'}, destination: {name: 'Office'},
      departureTime: '23:55', arrivalTime: '00:10', departureAt: '2026-11-30T23:55:00-08:00',
      arrivalAt: '2026-12-01T00:10:00-08:00', durationMinutes: 15, timeKind: 'estimated',
      source: 'shuttle_schedule', isScheduled: false,
    }],
  };
  const { $, w } = await setup(t, async (url) => ({ok: true, json: async () => url.endsWith('/profile')
    ? {home: {}, nearbyHubs: []} : {serviceDate: '2026-11-30', itineraries: [trip]}}), true, true);
  $('commute-plan-form').dispatchEvent(new w.Event('submit', {cancelable: true}));
  await tick();
  await tick();
  const description = $('commute-results').querySelector('li').textContent;
  assert.match(description, /Estimated shuttle stop time/);
  assert.match(description, /2026-12-01 00:10/);
});

test('finding another address at the same hub clears the previous trip', async t => {
  const origin = {lat: 37.38, lng: -122.01, formattedAddress: '2 Main St'};
  const { $, w, submit } = await setup(t, async url => ({
    ok: true, json: async () => url.endsWith('/nearest') ? {hub, origin, distanceKm: 2} : {routes: [route]},
  }), true);
  submit('1 Main St');
  await tick(); await tick();
  assert.equal($('show-route').hidden, false);
  $('nearest-address').value = '2 Main St';
  $('street-address').dispatchEvent(new w.Event('submit', {cancelable: true}));
  await tick(); await tick();
  assert.equal($('show-route').hidden, true);
  assert.equal($('directions-results').querySelector('.directions-summary'), null);
  assert.equal($('directions-origin').value, '2 Main St');
});

test('a late ETA for a previous GPS fix cannot overwrite a newer arrival', async t => {
  let stamp = '2026-11-30T16:00:00Z';
  const pending = [];
  const vehicle = () => [{id: '5', routeId: '10', status: 'live', updatedAt: stamp, position: hub.position}];
  const { $, w } = await setup(
    t,
    url => url.endsWith('/profile')
      ? {ok: true, json: async () => ({home: {}, nearbyHubs: []})}
      : new Promise(resolve => pending.push(resolve)),
    true,
    true,
    vehicle,
  );
  assert.equal(pending.length, 1);
  Object.defineProperty(w.document, 'hidden', {value: false});
  stamp = '2026-11-30T16:00:10Z';
  w.document.dispatchEvent(new w.Event('visibilitychange'));
  await tick(); await tick();
  assert.equal(pending.length, 2);
  function reply(index, arrivalAt) {
    pending[index]({ok: true, json: async () => ({status: 'live', source: 'google_routes', arrivalAt})});
  }
  reply(1, '2026-11-30T16:08:00Z');
  await tick();
  reply(0, '2026-11-30T16:04:00Z');
  await tick();
  assert.equal($('shuttle-tracking').querySelector('.tracking-eta time').dateTime, '2026-11-30T16:08:00Z');
});

test('welcome split-flap board, schematic nodes, and ticker reflect live network state', async t => {
  const { $, w } = await setup(t);
  assert.equal($('hero-hub-stat').textContent, '2');
  assert.equal($('hero-route-stat').textContent, '1');
  assert.equal($('flap-board').dataset.current, 'SUNNYVALE');
  assert.match($('ticker-primary').textContent, /SUNNYVALE/);
  assert.match($('ticker-primary').textContent, /BERRYESSA/);

  const berryessaNode = w.document.querySelector('.svg-station[data-station*="Berryessa"]');
  assert.ok(berryessaNode);
  berryessaNode.dispatchEvent(new w.Event('click', { bubbles: true }));
  assert.equal($('flap-board').dataset.current, 'BERRYESSA');
  assert.match($('diagram-readout').textContent, /Berryessa/);
});

test('scroll progress rail and desktop schematic parallax respond to scroll safely', async t => {
  const { $, w } = await setup(t);
  Object.defineProperty(w, 'innerWidth', { value: 1440, configurable: true });
  Object.defineProperty(w, 'innerHeight', { value: 900, configurable: true });
  Object.defineProperty(w.document.documentElement, 'scrollHeight', { value: 2900, configurable: true });
  Object.defineProperty(w, 'scrollY', { value: 400, configurable: true });

  w.dispatchEvent(new w.Event('scroll'));
  assert.equal($('scroll-progress').style.width, '20%');
  assert.equal($('hero-schematic').style.transform, 'translate3d(0, 16.0px, 0)');

  Object.defineProperty(w, 'scrollY', { value: 0, configurable: true });
  w.dispatchEvent(new w.Event('scroll'));
  assert.equal($('scroll-progress').style.width, '0%');
  assert.equal($('hero-schematic').style.transform, '');
});

test('split-flap board normalizes long slash-separated station names without mid-word truncation', async t => {
  const longHub = { ...other, name: 'Berryessa / North San José' };
  const orig = other.name;
  other.name = longHub.name;
  t.after(() => { other.name = orig; });
  const { $, w } = await setup(t);
  const berryessaNode = w.document.querySelector('.svg-station[data-station*="Berryessa"]');
  berryessaNode.dispatchEvent(new w.Event('click', { bubbles: true }));
  assert.equal($('flap-board').dataset.current, 'BERRYESSA');
});


test('unauthenticated visitors do not fetch shuttle coordinates and see login prompt', async (t) => {
  const { $, calls, maps } = await setup(t, null, true, false);
  assert.equal(calls.filter(c => c.url.endsWith('/shuttles')).length, 0);
  assert.equal(maps.markers.some(marker => marker.title.startsWith('Shuttle ')), false);
  assert.match($('shuttle-tracking').textContent, /Log in to view live shuttle position/i);
});

test('workbench command trigger opens address lookup and preserves tracked bus schematic', async t => {
  const { $, w } = await setup(t);
  assert.equal(w.document.querySelector('.coordinate-details').open, false);
  $('workbench-command-trigger').click();
  assert.equal(w.document.querySelector('.coordinate-details').open, true);
  assert.equal(w.document.activeElement, $('nearest-address'));
  assert.match($('hero-schematic').textContent, /BUS 104/);
});

