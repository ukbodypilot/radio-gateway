/* WaveX channel editor (gateway /wavex/channels.html): over plain http the browser hides the serial port and
   Bluetooth, so Send to radio cannot work. Show a bar with the gateway's HTTPS (tunnel) address instead. */
(function () {
  'use strict';
  if (window.isSecureContext) return;
  const bar = document.createElement('div');
  bar.setAttribute('role', 'alert');
  bar.style.cssText = 'background:#ffb020;color:#1b1206;font:600 15px/1.4 system-ui,sans-serif;padding:10px 16px;text-align:center';
  bar.textContent = 'This page was opened over plain http, so Send to radio cannot reach the cable. Open it through the gateway’s HTTPS address.';
  document.body.insertBefore(bar, document.body.firstChild);
  fetch('/sysinfo').then((r) => r.json()).then((d) => {
    const u = String(d.tunnel_url || '').replace(/\/+$/, '');
    if (!/^https:\/\//.test(u)) return;
    const a = document.createElement('a');
    a.href = u + '/wavex/channels.html'; a.target = '_top'; a.textContent = a.href; a.style.color = '#04121d';
    bar.textContent = 'Plain http: Send to radio cannot reach the cable. Open it here: ';
    bar.appendChild(a);
  }).catch(() => {});
})();
