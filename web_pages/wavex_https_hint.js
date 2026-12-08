/* WaveX pages on the gateway (/wavex/channels.html, /uv32-link): over plain http the browser hides the serial
   port and Bluetooth, so nothing can reach the radio. Show a bar with the same page at the gateway's HTTPS
   (tunnel) address instead. */
(function () {
  'use strict';
  if (window.isSecureContext) return;
  const bar = document.createElement('div');
  bar.setAttribute('role', 'alert');
  bar.style.cssText = 'background:#ffb020;color:#1b1206;font:600 15px/1.4 system-ui,sans-serif;padding:10px 16px;text-align:center';
  bar.textContent = 'This page was opened over plain http, so it cannot reach the radio (cable or Bluetooth). Open it through the gateway’s HTTPS address.';
  document.body.insertBefore(bar, document.body.firstChild);
  fetch('/sysinfo').then((r) => r.json()).then((d) => {
    const u = String(d.tunnel_url || '').replace(/\/+$/, '');
    if (!/^https:\/\//.test(u)) return;
    const a = document.createElement('a');
    a.href = u + location.pathname; a.target = '_top'; a.textContent = a.href; a.style.color = '#04121d';
    bar.textContent = 'Plain http: this page cannot reach the radio. Open it here: ';
    bar.appendChild(a);
  }).catch(() => {});
})();
