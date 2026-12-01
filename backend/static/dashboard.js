(() => {
  'use strict';

  const ctx = window.ShuttleScopeDashboard;
  const { $, setStatus, directions, mapState } = ctx;

  // Bind top-level dashboard refresh, map controls, directions focus jump, and offline warning.
  $('refresh').addEventListener('click', ctx.loadNetwork);
  $('fit-map').addEventListener('click', ctx.fitMap);
  $('retry-map').addEventListener('click', () => {
    void ctx.initMap();
  });

  $('show-route').addEventListener('click', () => {
    if (!directions.path || (!mapState.instance && !ctx.demoMap)) return;
    ctx.fitPoints(directions.path);
    $('map-heading').scrollIntoView({ behavior: 'auto', block: 'start' });
    $('map-heading').focus({ preventScroll: true });
  });

  window.addEventListener('offline', () => {
    setStatus('You are offline. Showing any previously loaded network. Reconnect and refresh to update.', true);
  });

  const reducedMotion = Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches);

  function focusQuickJump() {
    const details = document.querySelector('.coordinate-details');
    if (details) details.open = true;
    const target = $('nearest-address') || $('hub-list');
    $('workspace')?.scrollIntoView({ behavior: reducedMotion ? 'auto' : 'smooth', block: 'start' });
    target?.focus();
  }

  $('quick-jump-btn')?.addEventListener('click', focusQuickJump);
  document.addEventListener('keydown', (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
      event.preventDefault();
      focusQuickJump();
    }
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