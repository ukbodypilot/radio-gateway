// Script for grafana.html (moved out of the page, 2026-12).
(function () {
  // Same-origin proxy path: /grafana/* on the gateway is reverse-proxied to
  // local Grafana on :3000. Works over LAN, Tailscale, and Cloudflare
  // tunnel without any extra port mapping, and no mixed-content from
  // HTTPS → HTTP because everything goes through the gateway origin.
  var origin = window.location.origin;
  var dashUrl = '/grafana/d/radio-gateway/radio-gateway?orgId=1&kiosk=tv&theme=dark&refresh=5s';

  document.getElementById('gf-open').href = '/grafana/d/radio-gateway/radio-gateway?orgId=1';
  document.getElementById('gf-prom').href = '/prometheus/query';

  var gfBase = origin + '/grafana';

  var frame = document.getElementById('gf-frame');
  var loaded = false;

  function showFallback() {
    if (loaded) return;
    frame.style.display = 'none';
    if (document.getElementById('gf-fallback-msg')) return;
    var msg = document.createElement('div');
    msg.id = 'gf-fallback-msg';
    msg.className = 'gf-fallback';
    msg.innerHTML =
      '<strong>Grafana dashboard is not reachable</strong> at <code>' + gfBase + '</code>.<br><br>' +
      'On the gateway host: <code>systemctl status grafana</code> and ' +
      '<code>systemctl status prometheus</code>.<br>' +
      'Raw metrics are still available at <a href="/metrics">/metrics</a>.';
    document.body.appendChild(msg);
  }

  // Browser cross-origin rules forbid fetch(..., {mode: 'cors'}) without
  // CORS headers from Grafana — that's why a probe is unreliable. Instead,
  // assume the iframe will load, and only fall back if onload never fires
  // within a generous window.
  frame.addEventListener('load', function () { loaded = true; });
  frame.src = dashUrl;
  setTimeout(showFallback, 8000);
})();
