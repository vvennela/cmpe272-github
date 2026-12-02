const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {JSDOM}=require('jsdom');
const root=path.resolve(__dirname,'..');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
async function setup(t,withMap=true,employeeRows=[]){
  const dom=new JSDOM(fs.readFileSync(path.join(root,'backend/templates/admin.html'),'utf8'),{url:'http://localhost/admin',runScripts:'outside-only',pretendToBeVisual:true});
  t.after(()=>dom.window.close());
  const w=dom.window,$=id=>w.document.getElementById(id);
  let activeEmployeeRows=employeeRows;
  $('coverage-google').dataset.browserKey='';
  $('location-picker-map').dataset.browserKey=withMap?'test-key':'';
  const maps=[],markers=[],calls=[],layers=[];
  w.google={maps:{
    OverlayView:class {setMap(map){this.map=map;layers.push(this);this.onAdd();} getPanes(){return {overlayLayer:w.document.body};}
      getProjection(){return {fromContainerPixelToLatLng:()=>({}),fromLatLngToDivPixel:()=>({x:0,y:0}),fromLatLngToContainerPixel:()=>({x:20,y:20})};}},
    Point:class {constructor(x,y){Object.assign(this,{x,y});}},
    LatLng:class {constructor(lat,lng){Object.assign(this,{lat,lng});}},
    LatLngBounds:class {extend(){}},
    SymbolPath:{CIRCLE:0},
    Map:class {constructor(){this.listeners={};this.zoom=11;maps.push(this);} getDiv(){return {clientWidth:400,clientHeight:300};} fitBounds(){} addListener(name,fn){this.listeners[name]=fn;} setCenter(p){this.center=p;} setZoom(z){this.zoom=z;} getZoom(){return this.zoom;}},
    marker:{AdvancedMarkerElement:class {constructor(options){Object.assign(this,options);this.listeners={};markers.push(this);} append(node){this.node=node;} addListener(name,fn){this.listeners[name]=fn;}}},
    event:{clearInstanceListeners(){}}
  }};
  w.fetch=async(url,options)=>{
    calls.push({url,options});
    if(url.startsWith('/api/admin/employees/')&&options.method==='DELETE'){
      const userId=Number(url.split('/').pop());
      activeEmployeeRows=activeEmployeeRows.filter(employee=>employee.userId!==userId);
      return {ok:true,json:async()=>({deleted:true})};
    }
    const data=url.endsWith('/employee-locations')?{locations:activeEmployeeRows.filter(e=>e.latitude!=null&&e.longitude!=null).map(e=>({lat:e.latitude,lng:e.longitude}))}
      :url.endsWith('/monitoring')?{company:{name:'Office',latitude:37.3,longitude:-122},routes:[],shuttles:[]}
      :url.endsWith('/locations')?{locations:[{id:1,name:'Hub',address:'Hub road',isActive:true,latitude:37.4,longitude:-122,type:'BUS_STOP'}]}
      :url.endsWith('/drivers')?{drivers:[]}
      :url.startsWith('/api/admin/employees?')?{employees:activeEmployeeRows}:{employees:[]};
    return {ok:true,json:async()=>data};
  };
  const historyUI=fs.readFileSync(path.join(root,'backend/static/admin_history.js'),'utf8').replace(/^import .*;$/gm,'').replace('export function','function');
  const offices=fs.readFileSync(path.join(root,'backend/static/admin_offices.js'),'utf8').replace('export function','function');
  const planner=fs.readFileSync(path.join(root,'backend/static/fleet_planner.js'),'utf8').replace('export function initFleetPlanner','function initFleetPlanner');
  const googleMap=fs.readFileSync(path.join(root,'backend/static/admin_google_map.js'),'utf8').replaceAll('export function','function');
  const coverage=fs.readFileSync(path.join(root,'backend/static/admin_coverage.js'),'utf8').replace(/^import .*;$/gm,'').replace('export function','function');
  const admin=fs.readFileSync(path.join(root,'backend/static/admin.js'),'utf8').replace(/^import .*;$/gm,'');
  w.eval(fs.readFileSync(path.join(root,'backend/static/employee_map.js'),'utf8')+'\n'+historyUI+'\n'+googleMap+'\n'+coverage+'\n'+planner+'\n'+offices+'\n'+admin);
  assert.equal(maps.length,0);
  $('new-pickup').open=true;
  $('new-pickup').dispatchEvent(new w.Event('toggle'));
  await tick();await tick();
  return {w,$,maps,markers,calls,layers};
}
test('admin Google picker synchronizes map clicks, dragging and manual coordinates',async(t)=>{
  const {w,$,maps,markers}=await setup(t);
  assert.equal(maps.length,1);
  assert.equal($('admin-status').textContent,'Operations loaded.');
  maps[0].listeners.click({latLng:{lat:()=>37.37,lng:()=>-121.9}});
  assert.equal($('location-lat').value,'37.370000');
  const selected=markers.find(m=>m.gmpDraggable);
  assert.ok(selected);
  selected.listeners.dragend({latLng:{lat:()=>37.38,lng:()=>-121.91}});
  assert.equal($('location-lng').value,'-121.910000');
  $('location-lat').value='37.39';
  $('location-lat').dispatchEvent(new w.Event('input'));
  assert.equal(selected.position.lat,37.39);
  $('location-lat').value='';$('location-lng').value='';
  $('location-lat').dispatchEvent(new w.Event('input'));
  assert.equal(selected.map,null);
});
test('admin operations and manual coordinates remain available without a map key',async(t)=>{
  const {w,$,maps}=await setup(t,false);
  assert.equal(maps.length,0);
  assert.match($('location-search-status').textContent,/manual coordinates still work/);
  assert.equal($('admin-status').textContent,'Operations loaded.');
  $('location-lat').value='37.37';$('location-lng').value='-121.9';
  $('location-lat').dispatchEvent(new w.Event('input'));
  assert.match($('location-picker-coords').textContent,/37.370000/);
});
test('account forms open and close from their directory headers', async t => {
  const {w, $} = await setup(t, false);
  for (const role of ['employee', 'driver']) {
    const panel = $(role + '-create-panel');
    const toggle = w.document.querySelector(`header button[aria-controls="${panel.id}"]`);
    assert.equal(panel.hidden, true);
    toggle.click();
    assert.equal(panel.hidden, false);
    assert.equal(toggle.getAttribute('aria-expanded'), 'true');
    assert.equal(w.document.activeElement, $(role + '-create-name'));
    toggle.click();
    assert.equal(panel.hidden, true);
    assert.equal(toggle.getAttribute('aria-expanded'), 'false');
  }
});
test('admin employee form creates an account and refreshes the roster',async(t)=>{
  const {w,$,calls}=await setup(t,false);
  $('employee-create-name').value='Riley Sample';
  $('employee-create-email').value='riley@example.com';
  $('employee-create-address').value='42 Example Street';
  $('employee-create-lat').value='37.33';
  $('employee-create-lng').value='-121.89';
  $('employee-create-password').value='A secure example passphrase!';
  $('employee-create-form').dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true}));
  await tick();await tick();await tick();
  const createCall=calls.find(call=>call.url==='/api/admin/employees');
  assert.ok(createCall);
  assert.equal(createCall.options.method,'POST');
  assert.deepEqual(JSON.parse(createCall.options.body),{
    name:'Riley Sample',email:'riley@example.com',address:'42 Example Street',
    latitude:'37.33',longitude:'-121.89',password:'A secure example passphrase!',officeLocationId:null
  });
  assert.match($('employee-create-status').textContent,/Employee account created/);
  assert.equal($('employee-create-password').value,'');
  assert.ok(calls.some(call=>call.url.startsWith('/api/admin/employees?q=')));
});
test('admin can cancel or confirm permanent employee deletion',async(t)=>{
  const employee={userId:7,name:'Riley Sample',email:'riley@example.com',address:'42 Example Street',isActive:true,pickupLocationId:null,shuttleRouteId:null,pickupLocationName:null,shuttleRouteName:null};
  const {w,$,calls}=await setup(t,false,[employee]);
  let confirmMessage='';
  let allowDelete=false;
  w.confirm=message=>{confirmMessage=message;return allowDelete;};
  const findDeleteButton=()=>[...$('employee-list').querySelectorAll('button')].find(button=>button.textContent==='Delete');

  $('employee-list').querySelector('[data-edit-employee]').click();
  findDeleteButton().click();
  await tick();
  assert.match(confirmMessage,/Permanently delete Riley Sample's employee account/);
  assert.equal(calls.some(call=>call.options.method==='DELETE'),false);
  assert.equal($('employee-list').querySelectorAll('tbody tr:not(.group-row)').length,1);

  allowDelete=true;
  findDeleteButton().click();
  await tick();await tick();await tick();
  const deletion=calls.find(call=>call.url==='/api/admin/employees/7');
  assert.equal(deletion.options.method,'DELETE');
  assert.equal($('employee-list').querySelectorAll('tbody tr:not(.group-row)').length,0);
  assert.match($('employee-list').textContent,/No matching employees found/);
});
test('admin card actions surface API errors cleanly',async(t)=>{
  const {w,$}=await setup(t,false);
  w.fetch=async(url,options)=>{
    if(options?.method==='PATCH'){
      return {ok:false,json:async()=>({error:'This route has no remaining seats.'})};
    }
    const data=url.endsWith('/monitoring')?{company:null,routes:[{id:2,gps:{status:'not_reporting',reportedAt:null},name:'Express',routeType:'SHUTTLE',departureTime:'08:00',arrivalTime:'08:30',pickupLocationId:1,pickupLocationName:'Hub',assignedRiders:1,capacity:1,isActive:true,stops:[]}],shuttles:[]}
      :url.endsWith('/locations')?{locations:[{id:1,name:'Hub',address:'Hub road',isActive:true,latitude:37.4,longitude:-122,type:'BUS_STOP'}]}
      :url.endsWith('/drivers')?{drivers:[]}
      :{employees:[{userId:5,name:'Eva',email:'eva@example.com',address:'1 Home St',isActive:true,pickupLocationId:1,shuttleRouteId:null}]};
    return {ok:true,json:async()=>data};
  };
  $('admin-refresh').click();
  await tick();await tick();
  $('employee-list').querySelector('[data-edit-employee]').click();
  const saveBtn=[...w.document.querySelectorAll('#employee-list button')].find(b=>b.textContent==='Save assignment');
  assert.ok(saveBtn);
  saveBtn.click();
  await tick();await tick();
  assert.equal($('admin-status').textContent,'This route has no remaining seats.');
  assert.equal(saveBtn.disabled,false);
});

test('admin driver form creates a driver account and refreshes the driver list',async(t)=>{
  const {w,$,calls}=await setup(t,false);
  $('driver-create-name').value='Morgan Driver';
  $('driver-create-email').value='morgan@example.com';
  $('driver-create-address').value='200 Depot Way';
  $('driver-create-password').value='A secure driver passphrase!';
  $('driver-create-form').dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true}));
  await tick();await tick();await tick();
  const createCall=calls.find(call=>call.url==='/api/admin/drivers'&&call.options?.method==='POST');
  assert.ok(createCall);
  assert.deepEqual(JSON.parse(createCall.options.body),{
    name:'Morgan Driver',email:'morgan@example.com',address:'200 Depot Way',password:'A secure driver passphrase!'
  });
  assert.match($('driver-create-status').textContent,/Driver account created/);
  assert.equal($('driver-create-password').value,'');
  assert.ok(calls.some(call=>call.url==='/api/admin/drivers'&&!call.options?.method));
});

test('employee map paints every coordinate on one canvas and refreshes without duplicates', async t => {
  const people = Array.from({length: 1000}, (_, i) => ({
    userId: i + 1, name: 'Rider ' + i, latitude: 37 + i / 10000, longitude: -122,
  }));
  const dots = [];
  const {w, $, layers} = await setup(t, true, people, () => {});
  const context = {setTransform(){}, beginPath(){ dots.length = 0; }, moveTo(){}, arc(){ dots.push(1); }, fill(){}, stroke(){}};
  w.HTMLCanvasElement.prototype.getContext = () => context;
  $('admin-refresh').click();
  await tick(); await tick();
  // One overlay and one canvas, however many employees there are.
  assert.equal(layers.length, 1);
  assert.equal(w.document.querySelectorAll('canvas').length, 1);
  assert.equal(dots.length, 1000);
  assert.equal($('picker-employee-count').textContent, '1,000 employee locations');
  $('admin-refresh').click();
  await tick(); await tick();
  assert.equal(dots.length, 1000);
});

test('Overview shows hub coverage from assignments and resets to the full population', async t => {
  const employee = (userId, latitude, hub) => ({
    userId, name: 'Worker ' + userId, latitude, longitude: -122, isActive: true, pickupLocationId: hub,
  });
  const { w, $, calls } = await setup(t, false, [
    employee(1, 37.41, 1), employee(2, 37.45, 1), employee(3, 37.42, null), employee(4, null, 1),
  ]);
  const map = $('coverage-map');
  assert.equal(map.querySelectorAll('.coverage-workers circle').length, 3);
  $('coverage-list').querySelector('button').click();
  assert.ok(Math.abs(Number(map.querySelector('.coverage-ring').getAttribute('r')) - 50) < 1e-8);
  assert.equal(map.querySelectorAll('.assigned').length, 2);
  assert.match($('coverage-caption').textContent, /3 assigned · 2 mapped/);
  $('coverage-all').click();
  assert.equal(map.querySelector('.coverage-ring').getAttribute('visibility'), 'hidden');
  map.querySelector('[role=button]').dispatchEvent(new w.KeyboardEvent('keydown', {key:'Enter'}));
  assert.equal($('coverage-list').firstElementChild.getAttribute('aria-pressed'), 'true');
  assert.equal(calls.some(call => call.url.endsWith('/report') || call.url.endsWith('/demo/gps')), false);
});

test('returning to Overview refreshes assignments and report statistics without generating GPS', async t => {
  const {w, $} = await setup(t, false);
  const requests = [];
  w.fetch = async (url, options) => {
    requests.push([url, options.method || 'GET']);
    return {ok: true, json: async () => ({
      locations: [{id: 2, name: 'Oakland', address: 'Temescal', latitude: 37.83, longitude: -122.26}],
      workers: [
        {latitude: 37.84, longitude: -122.27, pickupLocationId: 2, shuttleRouteId: 1},
        {latitude: null, longitude: null, pickupLocationId: 3, shuttleRouteId: 1},
      ],
      routes: [{id: 1, name: 'Oakland shuttle', capacity: 8, assignedRiders: 2, hubIds: [2, 3],
        gps: {status: 'stale', reportedAt: '2026-12-01T12:00:00Z'}}],
    })};
  };
  w.document.dispatchEvent(new w.CustomEvent('shuttlescope:tabshown', {detail: {panel: $('monitoring')}}));
  await tick();
  assert.deepEqual(requests, [['/api/admin/analytics', 'GET']]);
  assert.match($('overview-occupancy').textContent, /2 of 8 seats assigned/);
  assert.match($('overview-gps').textContent, /Stale1/);
  $('hub-demand').querySelector('button').click();
  assert.match($('coverage-caption').textContent, /Oakland · 1 assigned · 1 mapped/);
  assert.match($('coverage-card-routes').textContent, /1 assigned here · 2\/8 route seats assigned/);
  const camera = $('coverage-map').getAttribute('viewBox');
  $('close-coverage-card').click();
  assert.equal($('coverage-reports').hidden, true);
  w.document.dispatchEvent(new w.CustomEvent('shuttlescope:tabshown', {detail: {panel: $('monitoring')}}));
  await tick();
  assert.equal($('coverage-reports').hidden, true);
  assert.equal($('coverage-map').getAttribute('viewBox'), camera);
  assert.equal($('coverage-map').querySelector('.coverage-ring').getAttribute('visibility'), 'visible');
  $('coverage-list').firstElementChild.click();
  assert.equal($('coverage-reports').hidden, false);
});

test('route editor keeps intermediate hubs in the order the admin selects', async t => {
  const {w, $} = await setup(t, false);
  const locations = ['Origin', 'Hill', 'Park', 'Office'].map((name, index) => ({
    id: index + 1, name, type: name === 'Office' ? 'COMPANY' : 'BUS_STOP', isActive: true,
  }));
  const originalFetch = w.fetch;
  let saved;
  w.fetch = async (url, options) => {
    if (url === '/api/admin/locations') return {ok: true, json: async () => ({locations})};
    if (url === '/api/admin/routes' && options.method === 'POST') {
      saved = JSON.parse(options.body);
      return {ok: true, json: async () => ({})};
    }
    return originalFetch(url, options);
  };
  $('admin-refresh').click();
  await tick(); await tick();
  $('route-origin').value = '1';
  $('route-destination').value = '4';
  $('route-destination').dispatchEvent(new w.Event('change'));
  assert.deepEqual(Array.from($('route-stop-choice').options, row => row.text), ['Hill', 'Park']);
  $('route-stop-choice').value = '3';
  $('route-add-stop').click();
  $('route-add-stop').click();
  assert.equal($('route-add-stop').disabled, true);
  $('route-form').dispatchEvent(new w.Event('submit', {cancelable: true, bubbles: true}));
  await tick(); await tick();
  assert.deepEqual(saved.stops, [{pickupLocationId: 3}, {pickupLocationId: 2}]);
  assert.equal($('route-stops').childElementCount, 0);
});
