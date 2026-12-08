/* WaveX flasher add-on (gateway /flasher only). The page itself is the WaveX fork's index.html, served as it is;
   this adds:
   - a version picker: local builds (tools/build-local.sh -> builds/) and releases (firmware/), from
     /api/wavex/firmware. The chosen image replaces the one built into the page (PROGRAM) before anything is
     sent, and goes through the page's own checks (programImage: length, CRC, vector table) like the built-in one.
   - /flasher?fw=<file> picks that version on load, and a link opens the picked version in the simulator
     (/wavex-sim, web_pages/wavex_sim.html).
   - over plain http the browser hides the serial port, so the page's "this browser can't" note is replaced
     by a link to the gateway's HTTPS (tunnel) address. */
(function () {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  if (typeof PROGRAM === 'undefined' || typeof crc16 !== 'function' || typeof b64 !== 'function') return;   // not the page we know

  // ---- secure context ---------------------------------------------------------------------------------
  if (!window.isSecureContext) {
    const box = $('unsupported');
    if (box) {
      box.hidden = false;
      box.innerHTML = 'The serial port only works over HTTPS, and this page was opened over plain http. ' +
        '<span id="wxHttps">Open it through the gateway&rsquo;s HTTPS address.</span>';
      fetch('/sysinfo').then((r) => r.json()).then((d) => {
        const u = String(d.tunnel_url || '').replace(/\/+$/, '');
        if (/^https:\/\//.test(u)) $('wxHttps').innerHTML = 'Open it here: <a href="' + esc(u) + '/flasher" target="_top">' + esc(u) + '/flasher</a>';
      }).catch(() => {});
    }
  }

  // ---- version picker ---------------------------------------------------------------------------------
  const builtIn = { b64: PROGRAM.b64, len: PROGRAM.len, crc: PROGRAM.crc, sha256: PROGRAM.sha256 };
  const h1 = document.querySelector('h1'), h1Text = h1 ? h1.textContent : '';
  const builtInVer = (h1Text.match(/firmware\s+(\S+)/) || [])[1] || '';
  const sec = document.createElement('section');
  sec.id = 'wxVersion';
  sec.innerHTML = '<h2>Firmware version</h2>' +
    '<p class="note">Builds made on the gateway with <code>tools/build-local.sh</code> show up here, newest first, then the releases. ' +
    'Long channel lists (up to 990, cross-band splits included) go to the radio from the <a href="/wavex/channels.html">UV-32 channel editor</a>.</p>' +
    '<p><label>Version <select id="wxPick"><option value="">Built into this page' + (builtInVer ? ' (' + esc(builtInVer) + ')' : '') + '</option></select></label> ' +
    '<a id="wxSim" href="/wavex-sim" target="_blank" rel="noopener">Try it in the simulator</a></p>' +
    '<p class="status" id="wxSt" role="status"></p>';
  const anchor = $('buildBox') || document.querySelector('main section');
  if (!anchor) return;
  anchor.parentNode.insertBefore(sec, anchor);
  const pick = $('wxPick'), st = $('wxSt');
  const simLink = () => { $('wxSim').href = '/wavex-sim' + (pick.value ? '?fw=' + encodeURIComponent(pick.value) : ''); };
  pick.addEventListener('change', simLink);
  let items = [], current = '';

  function say(msg, bad) { st.textContent = msg; st.style.color = bad ? 'var(--warn, #c60)' : ''; }
  function setH1(ver) { if (h1) h1.textContent = ver ? h1Text.replace(/firmware\s+\S+/, 'firmware ' + ver) : h1Text; }
  function use(p, ver) {
    Object.assign(PROGRAM, p);
    if (typeof result === 'object' && result && result.program) Object.assign(result.program, { bytes: p.len, sha256: p.sha256 });
    setH1(ver);
  }

  fetch('/api/wavex/firmware', { cache: 'no-store' }).then((r) => r.ok ? r.json() : Promise.reject(r.status)).then((d) => {
    items = d.items || [];
    const groups = { build: 'Local builds', release: 'Releases' };
    for (const src of ['build', 'release']) {
      const list = items.filter((i) => i.source === src);
      if (!list.length) continue;
      const g = document.createElement('optgroup'); g.label = groups[src];
      for (const i of list) {
        const o = document.createElement('option');
        o.value = i.file;
        const when = src === 'build' ? ' — ' + new Date(i.mtime * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '';
        o.textContent = i.label + when + (i.note ? ' — ' + i.note : '');
        g.appendChild(o);
      }
      pick.appendChild(g);
    }
    say(items.length ? items.length + ' versions on the gateway.' : 'No builds or releases found on the gateway.');
    const want = new URLSearchParams(location.search).get('fw');     // /flasher?fw=<file>, e.g. from the simulator
    if (want && items.some((i) => i.file === want)) { pick.value = want; pick.dispatchEvent(new Event('change')); }
  }).catch(() => say('Could not read the gateway\'s firmware list; the built-in version is used.', true));

  pick.addEventListener('change', async () => {
    const file = pick.value;
    if (!file) { use(builtIn, ''); current = ''; say('Using the version built into this page.'); return; }
    const it = items.find((i) => i.file === file);
    pick.disabled = true; say('Loading ' + file + ' …');
    try {
      const r = await fetch('/api/wavex/firmware/' + encodeURIComponent(file), { cache: 'no-store' });
      if (!r.ok) throw new Error('the gateway answered ' + r.status);
      const bytes = new Uint8Array(await r.arrayBuffer());
      let sha = '';
      if (crypto.subtle) sha = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)), (b) => b.toString(16).padStart(2, '0')).join('');
      if (it && sha && sha !== it.sha256) throw new Error('the file changed while loading; pick it again');
      const p = { b64: b64(bytes), len: bytes.length, crc: crc16(bytes), sha256: sha || (it && it.sha256) || '' };
      const before = { b64: PROGRAM.b64, len: PROGRAM.len, crc: PROGRAM.crc, sha256: PROGRAM.sha256 };
      Object.assign(PROGRAM, p);
      try { programImage(); } catch (e) { Object.assign(PROGRAM, before); throw new Error('not a WaveX image the page accepts'); }
      use(p, it ? it.version || '' : ''); current = file;
      say('Using ' + file + ' (' + bytes.length + ' bytes, CRC ' + p.crc.toString(16).toUpperCase().padStart(4, '0') + ')' +
          (it && it.commit ? ', commit ' + it.commit + (it.dirty ? ' with uncommitted changes' : '') : '') + '.');
    } catch (e) {
      say('Could not use ' + file + ': ' + e.message + '. Still on the previous version.', true);
      pick.value = current;
    } finally { pick.disabled = false; }
  });
})();
