(() => {
  'use strict';

  // Shared DOM lookup, formatting, and state container used across dashboard modules.
  const $ = (id) => (typeof document !== 'undefined' && document ? document.getElementById(id) : null);

  const theme = getComputedStyle(document.documentElement);
  const color = (name) => theme.getPropertyValue(`--${name}`).trim();
  const number = new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 });

  const fixClock = new Intl.DateTimeFormat('en-US', {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    second: '2-digit',
    timeZone: 'America/Los_Angeles',
    timeZoneName: 'short',
  });

  const arrivalClock = new Intl.DateTimeFormat('en-US', {
    hour: 'numeric',
    minute: '2-digit',
    timeZone: 'America/Los_Angeles',
    timeZoneName: 'short',
  });

  const text = (tag, value, className) => {
    const element = document.createElement(tag);
    element.textContent = value;
    if (className) element.className = className;
    return element;
  };

  const time = (value) => {
    const [hours, minutes] = value.split(':');
    const hour = Number(hours);
    return `${hour % 12 || 12}:${minutes} ${hour >= 12 ? 'PM' : 'AM'}`;
  };

  // Build a <time> element formatted with the given Intl formatter.
  function timestamp(value, formatter) {
    const element = text('time', formatter.format(new Date(value)));
    element.dateTime = value;
    return element;
  }

  // Compute great-circle Haversine distance in kilometers between two {lat, lng} points.
  function distanceKm(a, b) {
    if (!a || !b || !Number.isFinite(a.lat) || !Number.isFinite(a.lng) || !Number.isFinite(b.lat) || !Number.isFinite(b.lng)) {
      return null;
    }
    const toRad = (deg) => (deg * Math.PI) / 180;
    const dLat = toRad(b.lat - a.lat);
    const dLng = toRad(b.lng - a.lng);
    const h = Math.sin(dLat / 2) ** 2
      + Math.cos(toRad(a.lat)) * Math.cos(toRad(b.lat)) * Math.sin(dLng / 2) ** 2;
    return 12742 * Math.asin(Math.sqrt(Math.min(1, h)));
  }

  // Update the top-level network status banner text and error styling.
  function setStatus(message, error = false) {
    const banner = $('network-status');
    if (!banner) return;
    banner.textContent = message;
    banner.classList.toggle('error', error);
  }

  // Issue a JSON HTTP request with an abort timeout and normalized error handling.
  async function request(path, options = {}, timeoutMs = 12000) {
    const timeout = new AbortController();
    const timer = setTimeout(() => timeout.abort(), timeoutMs);
    const signal = options.signal ? AbortSignal.any([options.signal, timeout.signal]) : timeout.signal;
    try {
      const response = await fetch(path, { ...options, signal, cache: 'no-store' });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || 'The request failed. Try again.');
      return data;
    } catch (error) {
      if (error.name === 'AbortError') throw new Error('The request took too long. Try again.');
      if (error instanceof TypeError) throw new Error('Cannot connect. Check your connection and try again.');
      throw error;
    } finally {
      clearTimeout(timer);
    }
  }

  window.ShuttleScopeDashboard = {
    $,
    text,
    color,
    number,
    time,
    timestamp,
    distanceKm,
    fixClock,
    arrivalClock,
    setStatus,
    request,
    state: {
      hubs: [],
      routes: [],
      shuttles: [],
      selected: new URLSearchParams(location.search).get('hub'),
      loaded: false,
      loading: false,
      nearestBusy: false,
      nearestVersion: 0,
      nearestController: null,
    },
    mapState: {
      maps: null,
      instance: null,
      sdkPromise: null,
      ready: null,
      attempt: 0,
      overlays: [],
      hubs: new Map(),
      shuttles: new Map(),
      handlers: new WeakMap(),
      origin: null,
      itineraryPath: null,
      info: null,
    },
    tracking: {
      positionRequest: 0,
      pollPending: false,
      feedFailed: false,
      rows: [],
    },
    directions: {
      resolvedOrigin: null,
      hub: null,
      signature: '',
      version: 0,
      controller: null,
      pending: false,
      path: null,
    },
    nearby: {
      category: 'parking',
      hub: null,
      version: 0,
      controller: null,
      cache: new Map(),
    },
  };
})();
