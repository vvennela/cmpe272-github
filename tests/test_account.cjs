const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {JSDOM} = require('jsdom');
const root = path.resolve(__dirname,'..');
const template = fs.readFileSync(path.join(root,'backend/templates/account.html'),'utf8');
const script = fs.readFileSync(path.join(root,'backend/static/account.js'),'utf8');
const tick = () => new Promise(resolve=>setImmediate(resolve));
function setup(t, handler) {
  // Keep the actual form markup; the backend suite separately verifies Jinja rendering.
  const html = template
    .replace(/{% if not config\['SECRET_KEY'\] %}disabled{% endif %}/g, '')
    .replace(/{{[\s\S]*?}}|{%[\s\S]*?%}/g, '');
  const dom = new JSDOM(html, { url: 'http://localhost/login', runScripts: 'outside-only' });
  t.after(() => dom.window.close());
  const w = dom.window;
  const $ = (id) => w.document.getElementById(id);
  w.AbortController = AbortController;
  const calls = [];
  w.fetch = async (url, options) => {
    calls.push({ url, options });
    return handler
      ? handler(url, options)
      : { ok: false, status: 401, headers: { get: () => 'application/json' }, json: async () => ({ error: 'Email or password is incorrect.', errors: {} }) };
  };
  w.eval(script);
  const submit = () => $('account-form').dispatchEvent(new w.Event('submit', { cancelable: true }));
  const fill = () => {
    $('email').value = 'employee@example.com';
    $('password').value = 'A long test passphrase!';
  };
  return { w, $, submit, fill, calls };
}

test('public login template renders login-only controls without signup fields', async (t) => {
  const { $ } = setup(t);
  assert.equal($('name'), null);
  assert.equal($('address'), null);
  assert.equal($('confirm_password'), null);
  assert.equal($('account-submit').textContent, 'Sign in');
});

test('login validates required fields and focuses the first error', async (t) => {
  const { w, $, submit, calls } = setup(t);
  submit();
  assert.equal(w.document.activeElement, $('email'));
  assert.equal($('email').getAttribute('aria-invalid'), 'true');
  assert.equal($('password').getAttribute('aria-invalid'), 'true');
  assert.equal(calls.length, 0);
});

test('show/hide password controls update state and preserve the password', async (t) => {
  const { w, $ } = setup(t);
  $('password').value = 'A long test passphrase!';
  const toggle = w.document.querySelector('[data-password-toggle="password"]');
  toggle.click();
  assert.equal($('password').type, 'text');
  assert.equal(toggle.getAttribute('aria-pressed'), 'true');
  toggle.click();
  assert.equal($('password').type, 'password');
  assert.equal($('password').value, 'A long test passphrase!');
});

test('invalid login preserves email, clears password, and focuses the generic error', async (t) => {
  const { w, $, fill, submit } = setup(t);
  fill();
  submit();
  await tick();
  assert.equal($('email').value, 'employee@example.com');
  assert.equal($('password').value, '');
  assert.match($('account-error').textContent, /Email or password/);
  assert.equal(w.document.activeElement, $('account-error'));
  assert.equal($('account-submit').disabled, false);
});

test('field error response focuses the field and never renders HTML', async (t) => {
  const { w, $, fill, submit } = setup(t, async () => ({
    ok: false,
    status: 400,
    headers: { get: () => 'application/json' },
    json: async () => ({ error: 'Check your email.', errors: { email: '<img src=x onerror=alert(1)>' } }),
  }));
  fill();
  submit();
  await tick();
  assert.equal(w.document.activeElement, $('email'));
  assert.equal(w.document.querySelectorAll('img').length, 0);
  assert.match($('email-error').textContent, /<img/);
});

test('prevents duplicate submission and recovers from unavailable service', async (t) => {
  let finish;
  const { $, fill, submit, calls } = setup(t, () => new Promise((resolve) => { finish = resolve; }));
  fill();
  submit();
  submit();
  assert.equal(calls.length, 1);
  assert.equal($('account-submit').disabled, true);
  finish({ ok: false, status: 503, headers: { get: () => 'application/json' }, json: async () => ({ error: 'Accounts are temporarily unavailable.', errors: {} }) });
  await tick();
  assert.equal($('account-submit').disabled, false);
  assert.equal($('account-form').getAttribute('aria-busy'), 'false');
  assert.match($('account-error').textContent, /temporarily unavailable/);
});

test('offline submission preserves entered fields without sending a request', async (t) => {
  const { w, $, fill, submit, calls } = setup(t);
  fill();
  Object.defineProperty(w.navigator, 'onLine', { value: false });
  submit();
  assert.equal(calls.length, 0);
  assert.match($('account-error').textContent, /offline/);
  assert.equal($('email').value, 'employee@example.com');
});

test('entrance shows the wordmark and offers two sign-in choices', (t) => {
 const template = fs.readFileSync(path.join(root,'backend/templates/splash.html'),'utf8');
 const dom = new JSDOM(template.replace(/{{[\s\S]*?}}/g,''));
 t.after(() => dom.window.close());
 const document = dom.window.document;
 assert.equal(document.querySelector('h1').textContent,'ShuttleScope');
 assert.equal(document.querySelector('.entrance nav'),null);
 assert.ok(document.querySelector('#splash-title + .entrance-mission'));
 assert.equal(document.querySelector('.entrance-scroll').getAttribute('href'),'#sign-in');
 assert.deepEqual([...document.querySelectorAll('#sign-in nav a')].map(a => a.textContent), ['Employee sign in', 'Admin sign in']);
 assert.equal(document.querySelector('form'),null);
});

test('the entrance navigation is revealed only at the bottom', (t) => {
 const dom = new JSDOM('<body><header class="entrance-nav"></header></body>', {runScripts:'outside-only'});
 t.after(() => dom.window.close());
 const { window } = dom;
 const rootElement = window.document.documentElement;
 Object.defineProperties(rootElement, {
   scrollHeight: { value: 1450 },
   clientHeight: { value: 750 },
   scrollTop: { value: 0, writable: true },
 });
 Object.defineProperty(window.document, 'scrollingElement', { value: rootElement });
 window.eval(fs.readFileSync(path.join(root,'backend/static/entrance.js'),'utf8'));
 const nav = window.document.querySelector('.entrance-nav');
 const scrollTo = (position) => {
   rootElement.scrollTop = position;
   window.dispatchEvent(new window.Event('scroll'));
 };
 assert.equal(nav.classList.contains('is-visible'),false);
 scrollTo(350);
 assert.equal(window.document.body.style.getPropertyValue('--entrance-progress'),'0.5000');
 assert.equal(nav.classList.contains('is-visible'),false);
 scrollTo(650);
 assert.equal(nav.classList.contains('is-visible'),false);
 scrollTo(700);
 assert.equal(nav.classList.contains('is-visible'),true);
 scrollTo(680);
 assert.equal(nav.classList.contains('is-visible'),false);
});
