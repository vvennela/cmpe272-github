(() => {
  'use strict';

  const ctx = window.ShuttleScopeDashboard;
  const { $, text, time, setStatus, state, tracking, directions, mapState } = ctx;

  // Bind top-level dashboard refresh, map controls, directions focus jump, and offline warning.
  $('refresh').addEventListener('click', ctx.loadNetwork);
  $('fit-map').addEventListener('click', ctx.fitMap);
  $('retry-map').addEventListener('click', () => {
    void ctx.initMap();
  });

  $('show-route').addEventListener('click', () => {
    if (!directions.path || !mapState.instance) return;
    ctx.fitPoints(directions.path);
    $('map-heading').scrollIntoView({ behavior: 'auto', block: 'start' });
    $('map-heading').focus({ preventScroll: true });
  });

  window.addEventListener('offline', () => {
    setStatus('You are offline. Showing any previously loaded network. Reconnect and refresh to update.', true);
  });

  // Render an uppercase phrase onto the split-flap terminal board with staggered flip delays.
  function setFlapText(phrase) {
    const board = $('flap-board');
    if (!board) return;
    let clean = (phrase || 'BAY AREA SHUTTLE')
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '')
      .toUpperCase()
      .replace(/[^A-Z0-9 ./-]/g, ' ')
      .replace(/\s+/g, ' ')
      .trim();
    if (clean.length > 22 && clean.includes(' / ')) {
      clean = clean.split(' / ')[0].trim();
    }
    if (clean.length > 22) {
      const cut = clean.slice(0, 22);
      const lastSpace = cut.lastIndexOf(' ');
      clean = (lastSpace > 8 ? cut.slice(0, lastSpace) : cut).trim();
    }
    if (board.dataset.current === clean) return;
    board.dataset.current = clean;
    board.replaceChildren();
    Array.from(clean).forEach((ch, idx) => {
      const tile = text('span', ch === ' ' ? '' : ch, ch === ' ' ? 'flap-tile is-space' : 'flap-tile is-flipping');
      tile.style.animationDelay = `${Math.min(idx * 24, 360)}ms`;
      board.append(tile);
    });
  }

  const pacificClock = new Intl.DateTimeFormat('en-US', {
    hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
    timeZone: 'America/Los_Angeles', timeZoneName: 'short',
  });

  // Update the live Pacific Time clock readout in the hero terminal bar.
  function updateClock() {
    const el = $('live-pacific-clock');
    if (el) el.textContent = pacificClock.format(new Date());
  }

  // Update the hero vehicle telemetry status badge from active shuttle feed state.
  function updateHeroLiveStat() {
    const el = $('hero-live-stat');
    if (!el) return;
    const liveCount = state.shuttles.filter((s) => s.status === 'live').length;
    el.replaceChildren();
    const dot = text('span', '', 'live-dot');
    dot.setAttribute('aria-hidden', 'true');
    el.append(dot, tracking.feedFailed ? 'Offline' : liveCount ? `${liveCount} live` : 'Standby');
  }

  // Sync hero counts, vehicle status, and scrolling marquee ticker with loaded network data.
  function updateWelcomeStage() {
    const hubStat = $('hero-hub-stat');
    const routeStat = $('hero-route-stat');
    if (hubStat) hubStat.textContent = String(state.hubs.length);
    if (routeStat) routeStat.textContent = String(state.routes.length);
    updateHeroLiveStat();

    const ticker = $('ticker-primary');
    if (ticker && state.hubs.length) {
      const buildGroup = (hidden) => {
        const group = text('span', '', 'ticker-group');
        if (hidden) group.setAttribute('aria-hidden', 'true');
        state.hubs.forEach((hub) => {
          const routes = ctx.routesAtHub(hub.id);
          const item = document.createElement('span');
          const b = text('b', hub.name.toUpperCase());
          const summary = routes.length
            ? ` · NEXT ${time(routes[0].departure)} · ${Math.max(0, routes[0].capacity - routes[0].riders)} SEATS`
            : ` · ${hub.type.replace('_', ' ')}`;
          item.append(b, summary);
          group.append(item);
        });
        if (state.hubs.length < 3) {
          const item = document.createElement('span');
          item.append(text('b', 'PACIFIC TIME'), ' · LIVE NETWORK DISPATCH');
          group.append(item);
        }
        return group;
      };
      ticker.replaceChildren(buildGroup(false), buildGroup(true));
    }
  }

  const readout = $('diagram-readout');
  const stations = document.querySelectorAll('.svg-station');

  // Highlight an SVG corridor schematic station node and update its readout caption.
  function inspectStation(node) {
    if (!readout || !node) return;
    stations.forEach((item) => item.classList.remove('is-active'));
    node.classList.add('is-active');
    readout.replaceChildren(
      text('strong', node.dataset.station || 'ShuttleScope Corridor'),
      text('span', node.dataset.detail || ''),
    );
  }

  stations.forEach((node) => {
    node.addEventListener('mouseenter', () => inspectStation(node));
    node.addEventListener('focus', () => inspectStation(node));
    node.addEventListener('click', () => {
      inspectStation(node);
      const label = (node.dataset.station || '').toLowerCase();
      const match = state.hubs.find((hub) => {
        const name = hub.name.toLowerCase();
        return name.includes(label.split(' ')[0]) || label.includes(name.split(' ')[0]);
      });
      if (match) ctx.selectHub(match.id);
    });
  });

  const scrollBar = $('scroll-progress');
  const heroSchematic = $('hero-schematic');
  const reducedMotion = Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches);
  const revealTargets = !reducedMotion && typeof IntersectionObserver === 'function'
    ? ['#nearby-panel', '.directions-panel', '#commute-panel']
      .map((sel) => document.querySelector(sel))
      .filter(Boolean)
    : [];

  // Reveal scrolled-into-view dashboard bands without leaving anchored sections hidden.
  function revealVisibleSections() {
    if (!revealTargets.length) return;
    const cutoff = (window.innerHeight || 900) + 100;
    revealTargets.forEach((el) => {
      if (el.classList.contains('reveal-visible')) return;
      const rect = el.getBoundingClientRect?.();
      if (rect && rect.height > 0 && rect.top <= cutoff) {
        el.classList.add('reveal-visible');
        el.classList.remove('reveal-pending');
      }
    });
  }

  // Update the top scroll progress rail and subtle desktop schematic parallax transform.
  function updateScrollEffects() {
    if (scrollBar) {
      const doc = document.documentElement;
      const max = Math.max(1, doc.scrollHeight - window.innerHeight);
      const pct = Math.min(100, Math.max(0, (window.scrollY / max) * 100));
      scrollBar.style.width = `${pct.toFixed(1)}%`;
    }
    if (heroSchematic && !reducedMotion) {
      const y = window.scrollY;
      if (window.innerWidth >= 1025 && y > 0 && y < 760) {
        const shift = Math.min(18, y * 0.04);
        heroSchematic.style.transform = `translate3d(0, ${shift.toFixed(1)}px, 0)`;
      } else if (heroSchematic.style.transform) {
        heroSchematic.style.transform = '';
      }
    }
    revealVisibleSections();
  }

  let scrollTicking = false;
  window.addEventListener('scroll', () => {
    if (typeof requestAnimationFrame !== 'function') {
      updateScrollEffects();
      return;
    }
    if (scrollTicking) return;
    scrollTicking = true;
    requestAnimationFrame(() => {
      scrollTicking = false;
      updateScrollEffects();
    });
  }, { passive: true });
  updateScrollEffects();

  if (revealTargets.length) {
    document.documentElement.classList.add('has-reveal');
    revealTargets.forEach((el) => el.classList.add('reveal-ready', 'reveal-pending'));
    revealVisibleSections();
    const observer = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        entry.target.classList.add('reveal-visible');
        entry.target.classList.remove('reveal-pending');
        observer.unobserve(entry.target);
      });
    }, { threshold: 0, rootMargin: '120px 0px 80px 0px' });
    revealTargets.filter((el) => el.classList.contains('reveal-pending')).forEach((el) => observer.observe(el));
    window.addEventListener('hashchange', revealVisibleSections);
  }

  function focusQuickJump() {
    const details = document.querySelector('.coordinate-details');
    if (details) details.open = true;
    const target = $('nearest-address') || $('hub-list');
    $('workspace')?.scrollIntoView({ behavior: reducedMotion ? 'auto' : 'smooth', block: 'start' });
    target?.focus();
  }

  $('quick-jump-btn')?.addEventListener('click', focusQuickJump);
  $('workbench-command-trigger')?.addEventListener('click', focusQuickJump);
  document.addEventListener('keydown', (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
      event.preventDefault();
      focusQuickJump();
    }
  });

  setFlapText('BAY AREA SHUTTLE');
  updateClock();
  if (!/jsdom/i.test(navigator.userAgent)) {
    window.setInterval(updateClock, 1000);
  }

  Object.assign(ctx, {
    setFlapText,
    updateHeroLiveStat,
    updateWelcomeStage,
  });

  $('refresh').disabled = false;
  $('locate').disabled = false;

  window.setInterval(ctx.pollTracking, 10000);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) void ctx.pollTracking();
  });

  void ctx.initMap();
  ctx.loadNetwork();
  ctx.initCommutePlanner();
})();