(() => {
  'use strict';

  const ctx = window.ShuttleScopeDashboard;
  const { $, setStatus, mapState, directions } = ctx;

  // Top-level dashboard controls, polling loop, and initial data/map load.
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
