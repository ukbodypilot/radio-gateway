// Script for shell.html (moved out of the page, 2026-12).
// Level strip visibility — a per-browser preference. Phones start hidden
// (the strip would push the page below the fold); desktops start shown.
function _lvlApply(show) {
  document.body.classList.toggle('levels-hidden', !show);
  var b = document.getElementById('lvl-toggle');
  if (b) b.setAttribute('aria-pressed', show ? 'true' : 'false');
}
function toggleLevels() {
  var show = document.body.classList.contains('levels-hidden');
  _lvlApply(show);
  try { localStorage.setItem('rg.levels', show ? '1' : '0'); } catch (e) {}
}
(function() {
  var pref = null;
  try { pref = localStorage.getItem('rg.levels'); } catch (e) {}
  _lvlApply(pref === null ? !window.matchMedia('(max-width: 900px)').matches : pref === '1');
})();

// Overall activity display: glow behind the title bar (default) or the
// bar meter. A per-browser preference, like the level strip.
function _actApply(glow) {
  document.body.classList.toggle('act-glow', glow);
  document.getElementById('act-style-val').textContent = glow ? 'Glow' : 'Bar';
}
function toggleActStyle(ev) {
  ev.stopPropagation();  // keep the menu open so the change is visible
  var glow = !document.body.classList.contains('act-glow');
  _actApply(glow);
  try { localStorage.setItem('rg.actStyle', glow ? 'glow' : 'bar'); } catch (e) {}
}
(function() {
  var pref = null;
  try { pref = localStorage.getItem('rg.actStyle'); } catch (e) {}
  _actApply(pref !== 'bar');
})();

function setActive(el) {
  document.querySelectorAll('.shell-nav a').forEach(function(a){ a.classList.remove('active'); });
  el.classList.add('active');
  // Close all dropdowns after clicking a link
  document.querySelectorAll('.nav-group').forEach(function(g){ g.classList.remove('open'); });
  var grp = el.closest('.nav-group');
  if (grp) grp.classList.add('nav-suppress');
  _syncGroupAria();
}
document.querySelectorAll('.nav-group').forEach(function(g) {
  g.addEventListener('mouseleave', function() {
    g.classList.remove('nav-suppress');
    // With a mouse the menu follows the pointer; don't leave a clicked-open
    // one stranded after the pointer has gone.
    if (window.matchMedia('(hover: hover) and (pointer: fine)').matches) { g.classList.remove('open'); _syncGroupAria(); }
  });
});
function _closeNav() {
  document.querySelectorAll('.nav-group').forEach(function(g){ g.classList.remove('open'); });
  _syncGroupAria();
}
// A click inside the page iframe never reaches this document, so an open
// menu used to stay open over the page. The shell window loses focus when
// the iframe takes it — close on that.
window.addEventListener('blur', _closeNav);
document.addEventListener('keydown', function(e){ if (e.key === 'Escape') _closeNav(); });
function _syncGroupAria() {
  document.querySelectorAll('.nav-group').forEach(function(x) {
    var l = x.querySelector('.nav-label');
    if (l) l.setAttribute('aria-expanded', x.classList.contains('open') ? 'true' : 'false');
  });
}
function toggleGroup(g) {
  // If the click was on an <a> inside the dropdown, don't toggle
  if (event && event.target.tagName === 'A') return;
  var wasOpen = g.classList.contains('open');
  document.querySelectorAll('.nav-group').forEach(function(x){ x.classList.remove('open'); });
  if (!wasOpen) g.classList.add('open');
  _syncGroupAria();
}
// Close dropdowns when clicking outside
document.addEventListener('click', function(e) {
  if (!e.target.closest('.nav-group')) {
    document.querySelectorAll('.nav-group').forEach(function(g){ g.classList.remove('open'); });
    _syncGroupAria();
  }
});
// Keyboard access — the dropdown labels are spans, so give them button
// semantics: Tab reaches them, Enter/Space toggles, Escape closes.
document.querySelectorAll('.nav-group > .nav-label').forEach(function(l) {
  l.setAttribute('tabindex', '0');
  l.setAttribute('role', 'button');
  l.setAttribute('aria-haspopup', 'true');
  l.setAttribute('aria-expanded', 'false');
  l.addEventListener('keydown', function(e) {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggleGroup(l.parentElement); }
    else if (e.key === 'Escape') {
      document.querySelectorAll('.nav-group').forEach(function(g){ g.classList.remove('open'); });
      _syncGroupAria();
    }
  });
});

// Identity: site name from /sysinfo (poll slowly), local clock ticks locally.
function tickClock() {
  var d = new Date();
  var hh = String(d.getHours()).padStart(2,'0');
  var mm = String(d.getMinutes()).padStart(2,'0');
  document.getElementById('id-clock').textContent = hh+':'+mm;
}
setInterval(tickClock, 15000);
tickClock();
// Apps menu from APP_LINKS (via /sysinfo). A server that predates APP_LINKS sends no list: keep the old
// built-in Tesla entry then; otherwise the menu is exactly what the config says.
function buildAppsMenu(apps) {
  if (!Array.isArray(apps)) return;
  var legacy = document.getElementById('nav-tesla-legacy');
  if (legacy) legacy.remove();
  var group = document.getElementById('nav-apps'), drop = document.getElementById('apps-drop');
  drop.textContent = '';
  apps.forEach(function (a) {
    if (!a || !a.name || !a.url) return;
    var el = document.createElement('a');
    el.href = a.url; el.textContent = a.name;
    if (a.new_tab) { el.target = '_blank'; el.rel = 'noopener'; el.textContent = a.name + ' \u2197'; }   // ^URL: app refuses framing
    else { el.target = 'content'; el.onclick = function () { setActive(el); }; }   // the rest open inside the gateway
    drop.appendChild(el);
  });
  group.style.display = drop.children.length ? '' : 'none';
  // the frame may have loaded before this menu existed: light the entry for the page already open
  try {
    var path = document.getElementById('shell-frame').contentWindow.location.pathname;
    drop.querySelectorAll('a').forEach(function (a) { a.classList.toggle('active', a.getAttribute('href') === path); });
    group.classList.toggle('has-active', !!drop.querySelector('a.active'));
  } catch (e) {}
}
function loadIdentity() {
  fetch('/sysinfo').then(function(r){return r.json();}).then(function(s) {
    var name = s.gateway_name || s.hostname || '';
    if (name) { document.getElementById('id-site').textContent = name; _siteName = name; _syncTitle(); }
    buildAppsMenu(s.apps);
  }).catch(function(){});
}
// Health LED follows the 1 Hz /status poll (it used to follow the 60 s
// /sysinfo poll, so a dead gateway looked healthy for up to a minute while
// the meters sat frozen). >4 s without an answer = stale, >12 s = dead.
var _lastStatusAt = Date.now();
setInterval(function() {
  var age = Date.now() - _lastStatusAt;
  var led = document.getElementById('id-led');
  led.classList.toggle('stale', age > 4000 && age <= 12000);
  led.classList.toggle('dead', age > 12000);
  led.title = age > 12000 ? 'Gateway not responding' : age > 4000 ? 'Gateway slow to respond' : 'Gateway healthy';
  document.getElementById('shell-bars').classList.toggle('stale', age > 4000);
  document.getElementById('id-act').classList.toggle('stale', age > 4000);
  document.getElementById('shell-bar').classList.toggle('stale', age > 4000);
}, 1000);
var _siteName = '';
function _syncTitle() {
  var a = document.querySelector('.shell-nav a.active');
  var parts = [];
  if (a) parts.push(a.textContent.trim());
  parts.push(_siteName || 'Radio Gateway');
  document.title = parts.join(' \u00b7 ');
}
setInterval(loadIdentity, 60000);
loadIdentity();
// --- MP3 stream player ---
var _audio = null;
var _playing = false;
var _streamTimer = null;
var _streamStart = 0;
function toggleStream() {
  if (_playing) { stopStream(); } else { startStream(); }
}
function startStream() {
  if (_audio) { try { _audio.onplaying = null; _audio.onerror = null; _audio.onended = null; _audio.pause(); _audio.src = ''; } catch(e){} _audio = null; }
  if (_streamTimer) { clearInterval(_streamTimer); _streamTimer = null; }

  var btn = document.getElementById('play-btn');
  _playing = true;
  btn.innerHTML = '<span class="icon icon-stop"></span> ...'; btn.classList.add('connecting'); btn.classList.remove('live');

  _audio = new Audio('/stream');
  _audio.volume = document.getElementById('vol-slider').value / 100;
  _audio.muted = _micDucked;   // as above: starting mid-over stays ducked

  _audio.onplaying = function() {
    _playing = true;
    _streamStart = Date.now();
    btn.innerHTML = '<span class="icon icon-stop"></span> 0:00'; btn.classList.remove('connecting'); btn.classList.add('live');
    _streamTimer = setInterval(function() {
      var s = Math.floor((Date.now() - _streamStart) / 1000);
      btn.innerHTML = '<span class="icon icon-stop"></span> ' + Math.floor(s/60) + ':' + (s%60<10?'0':'') + s%60;
    }, 1000);
  };

  _audio.onerror = function() {
    stopStream();
  };

  _audio.onended = function() { stopStream(); };

  _audio.play().catch(function(e) {
    stopStream();
  });
}
function stopStream() {
  if (_streamTimer) { clearInterval(_streamTimer); _streamTimer = null; }
  if (_audio) { try { _audio.pause(); _audio.src = ''; } catch(e){} _audio = null; }
  _playing = false;
  var _pb = document.getElementById('play-btn');
  _pb.innerHTML = '<span class="icon icon-play"></span> MP3';
  _pb.classList.remove('connecting', 'live');
}
function setVolume(v) {
  if (_audio) _audio.volume = v / 100;
  _saveVol('vol-slider', v);
}
// Volumes survive a reload (per browser). Storage can be unavailable in
// private windows — the sliders just fall back to their 50% default.
function _saveVol(id, v) { try { localStorage.setItem('rg.' + id, String(v)); } catch(e) {} }
['vol-slider', 'ws-vol'].forEach(function(id) {
  try {
    var v = parseInt(localStorage.getItem('rg.' + id), 10);
    if (v >= 0 && v <= 100) document.getElementById(id).value = v;
  } catch(e) {}
});

// Highlight nav on iframe load
document.getElementById('shell-frame').addEventListener('load', function() {
  try {
    var loc = this.contentWindow.location;
    var path = loc.pathname;
    if (loc.protocol === 'about:') return;
    document.querySelectorAll('.shell-nav a').forEach(function(a) {
      a.classList.toggle('active', a.getAttribute('href') === path);
    });
    // Highlight parent group label when child is active
    document.querySelectorAll('.nav-group').forEach(function(g) {
      g.classList.toggle('has-active', !!g.querySelector('a.active'));
    });
    // Mirror the page into the shell URL (#/routing) so a reload or a
    // bookmark returns to the same page instead of always the dashboard.
    var want = '#' + path + loc.search;
    if (location.hash !== want) history.replaceState(null, '', want);
    _syncTitle();
  } catch(e) {}
});
// Only same-site paths are accepted from the hash — never a full URL.
function _hashPath() {
  var h = decodeURIComponent(location.hash.slice(1));
  return /^\/(?!\/)[\w\-.\/]*(\?[\w\-.=&%]*)?$/.test(h) ? h : '';
}
(function() {
  var fr = document.getElementById('shell-frame');
  fr.src = _hashPath() || '/dashboard';
  window.addEventListener('hashchange', function() {
    var p = _hashPath();
    try {
      var cur = fr.contentWindow.location.pathname + fr.contentWindow.location.search;
      if (p && p !== cur) fr.contentWindow.location.replace(p);
    } catch(e) {}
  });
})();

// --- Low-latency WebSocket PCM player ---
var _ws = null;
var _wsCtx = null;
var _wsGain = null;
var _wsPlaying = false;
var _wsTimer = null;
var _wsStart = 0;
var _wsBytes = 0;
var _wsWorklet = null;
var _wakeLock = null;

function toggleWS() {
  if (_wsPlaying) { stopWS(); } else { startWS(); }
}

function startWS() {
  var btn = document.getElementById('ws-btn');
  btn.innerHTML = '<span class="icon icon-stop"></span> ...';
  btn.classList.add('connecting'); btn.classList.remove('live');

  if (_wsCtx) { stopWS(); return; }

  try {
    _wsCtx = new (window.AudioContext || window.webkitAudioContext)({sampleRate: 48000});
  } catch(e) {
    btn.innerHTML = '<span class="icon icon-play"></span> PCM'; btn.classList.remove('connecting', 'live');
    return;
  }
  if (_wsCtx.state === 'suspended') { _wsCtx.resume(); }

  _wsGain = _wsCtx.createGain();
  _wsGain.gain.value = document.getElementById('ws-vol').value / 100;
  _wsApplyGain();   // starting the player mid-over must not un-duck it
  _wsGain.connect(_wsCtx.destination);

  // Buffer thresholds — kept here in one place so the ScriptProcessor
  // fallback (_drainPCM, below) and the AudioWorklet inline blob can't
  // drift out of sync. Editing one without the other was a real footgun.
  // All sample counts assume 48 kHz mono.
  // The head is filled again whenever the buffer has run dry: a radio is
  // silent between overs and no audio is sent then, so without that only the
  // first over after pressing play would have any cushion against jitter.
  var PCM_PREFILL = 9600;        // 200 ms head before playback starts
  var PCM_PREFILL_WAIT = 14400;  // 300 ms: play less than a full head after this
  var PCM_DROP_CEILING = 48000;  // drop oldest when buffer exceeds 1 s
  var PCM_DROP_TARGET = 9600;    // drain back down to this on overflow
  var PCM_BUF_MAX_CHUNKS = 20;   // receive-side hard cap (~1 s @ 50 ms/chunk)

  var _pcmBuf = [];
  var _pcmPos = 0;
  var _pcmTotal = 0;
  var _pcmReady = false;
  var _pcmWait = 0;

  function _drainPCM(output) {
    var w = 0, need = output.length;
    if (!_pcmReady) {
      if (_pcmTotal > 0) _pcmWait += need;
      if (_pcmTotal < PCM_PREFILL && _pcmWait < PCM_PREFILL_WAIT) { for (w = 0; w < need; w++) output[w] = 0; return; }
      _pcmReady = true; _pcmWait = 0;
    }
    while (_pcmTotal > PCM_DROP_CEILING && _pcmBuf.length > 1) { _pcmTotal -= _pcmBuf[0].length; _pcmBuf.shift(); _pcmPos = 0; }
    while (w < need) {
      if (!_pcmBuf.length) { _pcmReady = false; for (; w < need; w++) output[w] = 0; break; }
      var cur = _pcmBuf[0], avail = cur.length - _pcmPos;
      var take = Math.min(avail, need - w);
      for (var j = 0; j < take; j++) output[w++] = cur[_pcmPos++];
      if (_pcmPos >= cur.length) { _pcmTotal -= cur.length; _pcmBuf.shift(); _pcmPos = 0; }
    }
  }

  function _connectWS() {
    var proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    _ws = new WebSocket(proto + '//' + location.host + '/ws_audio');
    _ws.binaryType = 'arraybuffer';
    _ws.onopen = function() {
      _wsPlaying = true;
      _wsStart = Date.now();
      _wsBytes = 0;
      if (navigator.wakeLock) { navigator.wakeLock.request('screen').then(function(wl) { _wakeLock = wl; }).catch(function(){}); }
      btn.classList.remove('connecting'); btn.classList.add('live');
      btn.innerHTML = '<span class="icon icon-stop"></span> 0:00';
      _wsTimer = setInterval(function() {
        var secs = Math.floor((Date.now() - _wsStart) / 1000);
        var m = Math.floor(secs / 60);
        var s = secs % 60;
        btn.innerHTML = '<span class="icon icon-stop"></span> ' + m + ':' + (s < 10 ? '0' : '') + s;
      }, 1000);
    };

    var _srcRate = 48000;
    var _dstRate = _wsCtx.sampleRate;
    var _resample = (_dstRate !== _srcRate);

    _ws.onmessage = function(ev) {
      if (ev.data instanceof ArrayBuffer) {
        _wsBytes += ev.data.byteLength;
        var int16 = new Int16Array(ev.data);
        var float32 = new Float32Array(int16.length);
        for (var i = 0; i < int16.length; i++) float32[i] = int16[i] / 32768.0;
        if (_resample) {
          var ratio = _srcRate / _dstRate;
          var outLen = Math.round(float32.length / ratio);
          var resampled = new Float32Array(outLen);
          for (var i = 0; i < outLen; i++) {
            var srcIdx = i * ratio;
            var idx0 = Math.floor(srcIdx);
            var frac = srcIdx - idx0;
            var s0 = float32[idx0] || 0;
            var s1 = float32[Math.min(idx0 + 1, float32.length - 1)] || 0;
            resampled[i] = s0 + frac * (s1 - s0);
          }
          float32 = resampled;
        }
        if (_wsWorklet && _wsWorklet.port) {
          _wsWorklet.port.postMessage(float32);
        } else {
          _pcmBuf.push(float32);
          _pcmTotal += float32.length;
          while (_pcmBuf.length > PCM_BUF_MAX_CHUNKS) { _pcmTotal -= _pcmBuf[0].length; _pcmBuf.shift(); _pcmPos = 0; }
        }
      }
    };
    _ws.onerror = function() { stopWS(); };
    _ws.onclose = function() { if (_wsPlaying) stopWS(); };
  }

  if (_wsCtx.audioWorklet) {
    // Thresholds interpolated from the consts above so the worklet and the
    // ScriptProcessor fallback can't drift. PREFILL / DROP_CEILING / DROP_TARGET
    // match the same names in _drainPCM.
    var workletCode = 'class P extends AudioWorkletProcessor{constructor(){super();this.b=[];this.p=0;this.tot=0;this.k=0;this.d=0;this.g=0;this.ready=false;this.port.onmessage=e=>{if(this.d&&currentTime-this.d<0.4){this.g++;this.port.postMessage(this.g)}this.d=0;this.b.push(e.data);this.tot+=e.data.length;if(!this.ready&&this.tot>=' + PCM_PREFILL + '){this.ready=true;this.k=0}if(this.tot>' + PCM_DROP_CEILING + '){while(this.tot>' + PCM_DROP_TARGET + '&&this.b.length>1){this.tot-=this.b[0].length;this.b.shift()}this.p=0}}}process(i,o){var c=o[0][0];if(!c)return true;var n=c.length,w=0;if(!this.ready){if(this.tot>0)this.k+=n;if(this.k<' + PCM_PREFILL_WAIT + '){for(w=0;w<n;w++)c[w]=0;return true}this.ready=true;this.k=0}while(w<n){if(!this.b.length){this.ready=false;this.d=currentTime;for(;w<n;w++)c[w]=0;break}var r=this.b[0],a=r.length-this.p,t=Math.min(a,n-w);for(var j=0;j<t;j++)c[w++]=r[this.p++];if(this.p>=r.length){this.b.shift();this.p=0;this.tot-=r.length}}return true}}registerProcessor("p",P)';
    var blob = new Blob([workletCode], {type: 'application/javascript'});
    var blobURL = URL.createObjectURL(blob);
    _wsCtx.audioWorklet.addModule(blobURL).then(function() {
      URL.revokeObjectURL(blobURL);
      _wsWorklet = new AudioWorkletNode(_wsCtx, 'p', {outputChannelCount:[1], numberOfOutputs:1});
      _wsWorklet.connect(_wsGain);
      // Ran dry and then got more within 0.4 s: a gap that was heard, not the
      // end of an over. Shown on the button, to tell player from source.
      btn.title = 'PCM player: no gaps since play was pressed';
      _wsWorklet.port.onmessage = function(ev) {
        btn.title = 'PCM player: ' + ev.data + ' gap(s) since play was pressed, last ' + new Date().toLocaleTimeString();
      };
      _connectWS();
    }).catch(function(e) {
      URL.revokeObjectURL(blobURL);
      var sp = _wsCtx.createScriptProcessor(2048, 0, 1);
      sp.onaudioprocess = function(ev) { _drainPCM(ev.outputBuffer.getChannelData(0)); };
      sp.connect(_wsGain);
      _wsWorklet = sp;
      _connectWS();
    });
  } else {
    var sp = _wsCtx.createScriptProcessor(2048, 0, 1);
    sp.onaudioprocess = function(ev) { _drainPCM(ev.outputBuffer.getChannelData(0)); };
    sp.connect(_wsGain);
    _wsWorklet = sp;
    _connectWS();
  }
}

function stopWS() {
  if (_wsTimer) { clearInterval(_wsTimer); _wsTimer = null; }
  if (_ws) { try { _ws.close(); } catch(e){} _ws = null; }
  if (_wsWorklet) { try { _wsWorklet.disconnect(); } catch(e){} _wsWorklet = null; }
  if (_wsGain) { try { _wsGain.disconnect(); } catch(e){} _wsGain = null; }
  if (_wsCtx) { try { _wsCtx.close(); } catch(e){} _wsCtx = null; }
  _wsPlaying = false;
  if (_wakeLock) { try { _wakeLock.release(); } catch(e){} _wakeLock = null; }
  var _wb = document.getElementById('ws-btn');
  _wb.innerHTML = '<span class="icon icon-play"></span> PCM';
  _wb.classList.remove('connecting', 'live');
  // Stopping the player stops any node tap too. The tap exists only to feed
  // this stream, so leaving it on would keep a node feeding audio nobody is
  // listening to — and the tap button would claim "live" with the player shut.
  clearPcmTaps();
}

// Slider value and TX duck are two independent inputs to one gain, so both go
// through here. Writing .gain.value directly from either would let a slider
// drag mid-over un-duck the stream and put the speakerphone back in the mic.
function _wsApplyGain() {
  if (!_wsGain) return;
  var el = document.getElementById('ws-vol');
  var v = _micDucked ? 0 : (el ? el.value / 100 : 0.5);
  // Ramp, don't step — an abrupt gain change on a live stream clicks.
  try {
    var t = _wsCtx.currentTime;
    _wsGain.gain.cancelScheduledValues(t);
    _wsGain.gain.setValueAtTime(_wsGain.gain.value, t);
    _wsGain.gain.linearRampToValueAtTime(v, t + 0.015);
  } catch (e) { _wsGain.gain.value = v; }
}

function setWSVol(v) {
  _wsApplyGain();
  _saveVol('ws-vol', v);
}

// --- Browser Mic → WebMicSource (hold-to-talk) ---
//
// Press-and-hold keys the transmitter; release unkeys it immediately. The
// mic stream and socket LINGER for MIC_LINGER_MS after release so a second
// over doesn't re-pay the getUserMedia + WebSocket handshake (which would
// clip the first syllable every time) — so "session open" and "keyed" are
// separate states here, exactly as they are in WebMicSource server-side.
//
// Release is sent explicitly, but is never the only thing that stops TX:
// the gateway runs a dead-man on the key refresh below, so a lost pointerup,
// a closed lid, or dead wifi still unkeys. Everything here is best-effort on
// top of that.
var _micWs=null, _micStream=null, _micCtx=null, _micProc=null;
var _micSession='off';      // 'off' | 'opening' | 'open'
var _micKeyed=false;        // operator is holding
var _micKeyTimer=null, _micLingerTimer=null, _micPointerId=null;
var MIC_KEY_REFRESH_MS=500; // must stay well under WEB_MIC_KEY_TIMEOUT (2s)
var MIC_LINGER_MS=30000;

function _micBtn() { return document.getElementById('mic-btn'); }

// Duck every local output for the duration of the hold. On a speakerphone the
// gateway's own playback is acoustically coupled straight back into the mic,
// so the operator hears themselves returned. Two outputs to silence: the PCM
// player's gain node — which also covers the AS1/AS2/SDR1/SDR2 taps, since those feed
// the node's RX audio INTO the PCM stream rather than playing separately —
// and the MP3 <audio> element.
//
// Deliberately tied to the hold, not to the session: audio comes back the
// instant the button is released, during the 30 s linger.
var _micDucked = false;

function _micDuck(on) {
  if (_micDucked === on) return;
  _micDucked = on;
  _wsApplyGain();
  // .muted, not .volume — leaves the user's slider value untouched.
  if (_audio) _audio.muted = on;
}

function _micPaint(state, label) {
  var b=_micBtn(); if(!b) return;
  b.classList.remove('connecting','live','armed');
  if (state) b.classList.add(state);
  var icon = state==='live' ? 'icon-stop' : 'icon-mic';
  b.innerHTML='<span class="icon '+icon+'"></span> '+label;
}

function _micSend(cmd) {
  if (_micWs && _micWs.readyState===1) {
    try { _micWs.send(cmd); } catch(e) {}
  }
}

// Press — pointerdown, or Space held.
function micPress() {
  if (_micKeyed) return;
  _micKeyed = true;
  // Duck on the press, not on the session opening: the first over's audio must
  // not leak out of the speaker while getUserMedia is still prompting.
  _micDuck(true);
  if (_micLingerTimer) { clearTimeout(_micLingerTimer); _micLingerTimer=null; }
  if (_micSession==='open') {
    _micPaint('live','TX');
    _micSend('KEY');
    _micStartRefresh();
  } else {
    // 'off' → open now; 'opening' → a press/release/press while the
    // permission prompt is still up. Either way onopen keys if still held.
    _micPaint('connecting','...');
    if (_micSession==='off') _micOpenSession();
  }
}

// Release — pointerup/cancel, Space up, blur, tab hidden, TOT.
function micRelease(reason) {
  if (!_micKeyed) return;
  _micKeyed = false;
  _micDuck(false);
  _micStopRefresh();
  _micSend('UNKEY');
  _micPaint(_micSession==='open' ? 'armed' : null, reason==='tot' ? 'TOT' : 'MIC');
  if (reason==='tot') setTimeout(function() {
    if (!_micKeyed) _micPaint(_micSession==='open'?'armed':null,'MIC');
  }, 1500);
  _micStartLinger();
}

// Hold the session open briefly for the next over, then release the mic
// (and its browser recording indicator) properly.
function _micStartLinger() {
  if (_micLingerTimer) clearTimeout(_micLingerTimer);
  if (_micSession==='off') return;
  _micLingerTimer = setTimeout(function() {
    _micLingerTimer=null;
    if (!_micKeyed) micTeardown();
  }, MIC_LINGER_MS);
}

function _micStartRefresh() {
  _micStopRefresh();
  _micKeyTimer = setInterval(function() {
    if (!_micKeyed) { _micStopRefresh(); return; }
    _micSend('KEY');
  }, MIC_KEY_REFRESH_MS);
}

function _micStopRefresh() {
  if (_micKeyTimer) { clearInterval(_micKeyTimer); _micKeyTimer=null; }
}

function _micOpenSession() {
  _micSession='opening';
  navigator.mediaDevices.getUserMedia({audio:{sampleRate:48000,channelCount:1,echoCancellation:true,noiseSuppression:true,autoGainControl:true}})
  .then(function(stream) {
    _micStream = stream;
    if (!_micKeyed && _micSession==='off') {  // released and torn down while prompting
      stream.getTracks().forEach(function(t){t.stop();}); _micStream=null; return;
    }
    var proto = location.protocol==='https:' ? 'wss:' : 'ws:';
    _micWs = new WebSocket(proto+'//'+location.host+'/ws_mic');
    _micWs.binaryType = 'arraybuffer';
    _micWs.onopen = function() {
      _micSession='open';
      _micCtx = new AudioContext({sampleRate:48000});
      var src = _micCtx.createMediaStreamSource(stream);
      var proc = _micCtx.createScriptProcessor(2048,1,1);
      proc.onaudioprocess = function(e) {
        // Only while keyed: nothing reaches the gateway during the linger.
        if (!_micKeyed || !_micWs || _micWs.readyState!==1) return;
        var f32=e.inputBuffer.getChannelData(0), buf=new ArrayBuffer(f32.length*2), i16=new Int16Array(buf);
        for (var i=0;i<f32.length;i++) { var s=Math.max(-1,Math.min(1,f32[i])); i16[i]=s<0?s*32768:s*32767; }
        _micWs.send(buf);
      };
      src.connect(proc); proc.connect(_micCtx.destination); _micProc=proc;
      if (_micKeyed) { _micPaint('live','TX'); _micSend('KEY'); _micStartRefresh(); }
      // Released before the mic finished opening: the session is up but
      // must not transmit, and needs a linger timer it never got.
      else { _micPaint('armed','MIC'); _micStartLinger(); }
    };
    // Gateway refused the key: time-out timer tripped. Release, don't retry.
    _micWs.onmessage = function(ev) {
      if (typeof ev.data==='string' && ev.data.trim()==='TOT') micRelease('tot');
    };
    _micWs.onerror = function() { micTeardown(); };
    _micWs.onclose = function() { micTeardown(); };
  }).catch(function() {
    // Denied, no device, or insecure origin — getUserMedia needs HTTPS or
    // localhost, so plain-HTTP LAN origins land here.
    _micKeyed=false; _micSession='off'; _micStopRefresh();
    _micDuck(false);   // same trap as micTeardown: a denied prompt must restore audio
    _micPaint(null,'MIC');
  });
}

function micTeardown() {
  _micKeyed=false; _micSession='off';
  // Teardown clears _micKeyed directly, so micRelease's un-duck never runs on
  // a ws error/close. Without this an unlucky drop leaves the operator with a
  // permanently silent dashboard and no button to get the audio back.
  _micDuck(false);
  _micStopRefresh();
  if (_micLingerTimer) { clearTimeout(_micLingerTimer); _micLingerTimer=null; }
  if(_micProc){_micProc.disconnect();_micProc=null;}
  if(_micCtx){_micCtx.close().catch(function(){});_micCtx=null;}
  if(_micStream){_micStream.getTracks().forEach(function(t){t.stop();});_micStream=null;}
  if(_micWs){var w=_micWs; _micWs=null; try{w.onclose=null;w.onerror=null;w.close();}catch(e){}}
  _micPaint(null,'MIC');
}

// Every path that can end a hold. A pointerup that never arrives (pointer
// dragged off, window blurred, tab hidden, touch cancelled) is the classic
// way a hold-to-talk UI strands a transmitter, so all of them unkey.
(function() {
  var b=_micBtn(); if(!b) return;
  b.addEventListener('pointerdown', function(e) {
    e.preventDefault();
    _micPointerId=e.pointerId;
    try { b.setPointerCapture(e.pointerId); } catch(err) {}
    micPress();
  });
  ['pointerup','pointercancel','lostpointercapture'].forEach(function(ev) {
    b.addEventListener(ev, function(e) {
      if (_micPointerId!==null && e.pointerId!==undefined && e.pointerId!==_micPointerId) return;
      _micPointerId=null;
      micRelease(ev);
    });
  });
  // The button is focusable: stop Space/Enter from also firing a click.
  b.addEventListener('keydown', function(e) {
    if (e.key===' '||e.key==='Enter') e.preventDefault();
  });
  window.addEventListener('blur', function() { micRelease('window blur'); });
  document.addEventListener('visibilitychange', function() {
    if (document.hidden) micRelease('tab hidden');
  });
  window.addEventListener('pagehide', function() { micTeardown(); });
  // Space anywhere in the shell = hold to talk, unless typing in a field.
  document.addEventListener('keydown', function(e) {
    if (e.code!=='Space' || e.repeat || e.ctrlKey || e.altKey || e.metaKey) return;
    var t=e.target, tag=t&&t.tagName;
    if (tag==='INPUT'||tag==='TEXTAREA'||tag==='SELECT'||(t&&t.isContentEditable)) return;
    e.preventDefault();
    micPress();
  });
  document.addEventListener('keyup', function(e) {
    if (e.code==='Space') micRelease('space up');
  });
})();

// --- Audio level bars (always visible) ---
// Semantic bar classes: sb-in (receive), sb-out (transmit), sb-loc (local output).
// Ducked overrides to amber — identity comes from the text label, not hue.
// In-place DOM updates (keyed by label).
// /status (1 Hz) decides which bars exist; /routing/levels (5 Hz) moves them.
// To avoid jerky steps the displayed value is
// decoupled from the polled value: poll updates a target, a rAF loop
// interpolates the current value toward it at 60 fps with asymmetric
// attack/decay (punchy rise, gentle fall) — same physics as RG.vu but
// inlined here so the shell stays self-contained.
var _sbRows = {};       // key -> {row, bar, mute}
var _sbTarget = {};     // key -> target % (from poll)
var _sbCurrent = {};    // key -> currently displayed %
var _sbOrder = [];      // last-seen order of keys so re-orderings are reflected
// The fast levels, by routing id. A bar given an id follows them; /status is the
// fallback when it has no id or the feed has stopped.
var _levels = {}, _levelsAt = 0;
function _level(id, slow) {
  var v = id && Date.now() - _levelsAt < 2000 && id in _levels ? _levels[id] : slow;
  return Math.min(Math.max(v || 0, 0), 100);
}
function _sbEnsure(key, label) {
  var r = _sbRows[key];
  if (r) return r;
  var row = document.createElement('div'); row.className = 'sb';
  row.innerHTML = '<span class="sb-label">'+esc(label)+'</span>'   // label may be an endpoint's self-reported name
                + '<span class="sb-track"><span class="sb-bar"></span><span class="sb-peak"></span></span>'
                + '<span class="mute-ind" style="display:none">M</span>';
  r = { row: row, bar: row.children[1].firstChild, peak: row.children[1].children[1], mute: row.children[2] };
  _sbRows[key] = r;
  return r;
}
function _sbUpdate(key, label, raw, cls, ducked, muted, id) {
  var r = _sbEnsure(key, label);
  // Poll just updates the target. The rAF tick below does the actual
  // motion at 60 fps — no CSS transition needed.
  r.id = id;
  _sbTarget[key] = _level(id, raw);
  if (r.bar.dataset.cls !== cls || r.bar.dataset.ducked !== String(!!ducked)) {
    r.bar.className = 'sb-bar ' + (ducked ? 'sb-ducked-bar' : cls);
    // Peak tick sits in the same lane as its bar (receive = top, others = bottom).
    r.peak.className = 'sb-peak' + ((ducked || cls === 'sb-in') ? '' : ' tx');
    r.bar.dataset.cls = cls;
    r.bar.dataset.ducked = String(!!ducked);
    r.bar.style.transition = 'none';   // rAF drives clip-path directly
  }
  r.mute.style.display = muted ? '' : 'none';
  _sbOrder.push(key);
}
// Dual-lane bars: one track split into green RX (top) + red TX (bottom), no pct label.
var _sbDualRows = {};       // key -> {row, rxBar, txBar, mute}
var _sbDualTarget = {};     // key -> {rx, tx} (from poll)
var _sbDualCurrent = {};    // key -> {rx, tx} (displayed)
function _sbEnsureDual(key, label) {
  var r = _sbDualRows[key];
  if (r) return r;
  var row = document.createElement('div'); row.className = 'sb';
  row.innerHTML = '<span class="sb-label">'+label+'</span>'
                + '<span class="sb-track" style="position:relative">'
                +   '<span class="sb-bar-rx"></span><span class="sb-bar-tx"></span>'
                +   '<span class="sb-peak"></span><span class="sb-peak tx"></span>'
                + '</span>'
                + '<span class="mute-ind" style="display:none">M</span>';
  var _t = row.children[1].children;
  r = { row: row, rxBar: _t[0], txBar: _t[1], rxPeak: _t[2], txPeak: _t[3], mute: row.children[2] };
  _sbDualRows[key] = r;
  return r;
}
function _sbUpdateDual(key, label, rxRaw, txRaw, muted, rxId, txId) {
  var r = _sbEnsureDual(key, label);
  // Poll updates targets only; rAF tick handles motion.
  _sbDualTarget[key] = {
    rx: _level(rxId, rxRaw),
    tx: _level(txId, txRaw),
  };
  r.rxId = rxId; r.txId = txId;
  if (r.rxBar.style.transition !== 'none') {
    r.rxBar.style.transition = 'none';
    r.txBar.style.transition = 'none';
  }
  r.mute.style.display = muted ? '' : 'none';
  _sbOrder.push(key);
}

// rAF interpolator — runs at 60 fps. Each frame nudges current toward
// target with asymmetric envelope: fast attack (snappy rise), gentle
// decay (gravitational fall). Same physics as RG.vu, inlined.
(function() {
  var ATTACK = 0.55, DECAY = 0.07;
  function step(cur, target) {
    var diff = target - cur;
    if (Math.abs(diff) < 0.05) return target;
    return cur + diff * (diff > 0 ? ATTACK : DECAY);
  }
  // Peak hold: jump up with the bar, hold 1.5 s, then fall slowly.
  var HOLD_MS = 1500, _pk = {};
  function peak(key, el, level, now) {
    var p = _pk[key] || (_pk[key] = {v: 0, at: 0});
    if (level >= p.v) { p.v = level; p.at = now; }
    else if (now - p.at > HOLD_MS) p.v = Math.max(level, p.v - 0.8);
    // Only show the tick when it sits clear of the bar's own leading edge.
    var show = p.v > 2 && p.v - level > 1.5;
    el.style.opacity = show ? '0.85' : '0';
    if (show) el.style.left = p.v + '%';
  }
  function tick() {
    var k, now = performance.now();
    for (k in _sbRows) {
      var t = _sbTarget[k] || 0;
      var c = _sbCurrent[k] || 0;
      var n = step(c, t);
      _sbCurrent[k] = n;
      _sbRows[k].bar.style.clipPath = 'inset(0 ' + (100 - n) + '% 0 0)';
      peak(k, _sbRows[k].peak, n, now);
    }
    for (k in _sbDualRows) {
      var tt = _sbDualTarget[k] || {rx:0, tx:0};
      var cc = _sbDualCurrent[k] || {rx:0, tx:0};
      cc.rx = step(cc.rx, tt.rx);
      cc.tx = step(cc.tx, tt.tx);
      _sbDualCurrent[k] = cc;
      _sbDualRows[k].rxBar.style.clipPath = 'inset(0 ' + (100 - cc.rx) + '% 0 0)';
      _sbDualRows[k].txBar.style.clipPath = 'inset(0 ' + (100 - cc.tx) + '% 0 0)';
      peak(k + ':rx', _sbDualRows[k].rxPeak, cc.rx, now);
      peak(k + ':tx', _sbDualRows[k].txPeak, cc.tx, now);
    }
    requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);
})();
createPoller('/routing/levels', 200, function(d) {
  // Hand the same reading to the page below, so its meters move with these
  // and it doesn't poll as well (desk.html listens).
  var fr = document.getElementById('shell-frame'), k, r;
  try { fr.contentWindow.postMessage({type: 'rg-levels', levels: d}, location.origin); } catch(e) {}
  _levels = d; _levelsAt = Date.now();
  for (k in _sbRows) _sbTarget[k] = _level(_sbRows[k].id, _sbTarget[k]);
  for (k in _sbDualRows) {
    r = _sbDualRows[k];
    _sbDualTarget[k] = {rx: _level(r.rxId, _sbDualTarget[k].rx), tx: _level(r.txId, _sbDualTarget[k].tx)};
  }
});
createPoller('/status', 1000, function(s) {
    // Broadcast the payload into the content iframe so dash pages don't
    // run their own /status poll on top of this one (dash.js listens and
    // only fetches for itself when no broadcast has arrived recently).
    var _fr = document.getElementById('shell-frame');
    if (_fr && _fr.contentWindow) {
      try { _fr.contentWindow.postMessage({type: 'rg-status', status: s}, location.origin); } catch(e) {}
    }
    _lastStatusAt = Date.now();
    updateActivity(s);
    updateNavFromStatus(s);
    _sbOrder = [];
    // Dual-lane bars: each full-duplex radio gets its own RX+TX compound bar.
    _sbUpdateDual('aioc', 'AIOC', s.radio_rx, s.radio_tx, false, 'aioc', 'aioc_tx');
    // AllStar (USRP) — one bar per instance; label = ASL + node number
    if(s.usrp_enabled) _sbUpdateDual('usrp', 'ASL1', s.usrp_level, s.usrp_tx_level, false, 'usrp', 'usrp_tx');
    if(s.usrp2_enabled) _sbUpdateDual('usrp2', 'ASL2', s.usrp2_level, s.usrp2_tx_level, false, 'usrp2', 'usrp2_tx');
    // KV4P used to render a bare 'KV4P' bar here from the legacy
    // aggregate status keys (kv4p_enabled / kv4p_level / kv4p_tx_level /
    // kv4p_muted). Since kv4p moved to a link endpoint per [kv4p.*]
    // section, the per-endpoint loop below already renders 'kv4p-v' /
    // 'kv4p-u' bars — keeping the legacy one made a duplicate row.
    // Single-lane bars for RX-only sources and output sinks.
    if(s.sdr1_enabled) _sbUpdate('sdr1', 'SDR1', s.sdr1_level, 'sb-in', s.sdr1_ducked, false, 'sdr1');
    if(s.sdr2_enabled) _sbUpdate('sdr2', 'SDR2', s.sdr2_level, 'sb-in', s.sdr2_ducked, false, 'sdr2');
    if(s.remote_enabled) _sbUpdate('remote', s.remote_mode, s.remote_level, 'sb-in', s.remote_mode==='CL'&&s.cl_ducked, false, s.remote_mode==='CL' ? 'remote_audio' : '');
    if(s.announce_enabled) _sbUpdate('an', 'AN', s.an_level, 'sb-out', false, false, 'announce');
    if(s.speaker_enabled)  _sbUpdate('sp', 'SP', s.speaker_level, 'sb-loc', false, false, 'speaker');
    if(s.monitor_enabled)  _sbUpdate('mon', 'MON', s.monitor_level, 'sb-in', false, false, 'monitor');
    // Link endpoints (incl. D75) get dual bars — tx_level is already in the status payload.
    if(s.link_enabled && s.link_endpoints) {
      for(var i=0; i<s.link_endpoints.length; i++) {
        var le = s.link_endpoints[i];
        _sbUpdateDual('link_'+le.name, le.name, le.level, le.tx_level, le.rx_muted, le.source_id, le.sink_id);
      }
    }
    // Reconcile: remove rows no longer present, append/reorder the rest.
    var container = document.getElementById('shell-bars');
    var want = {}; _sbOrder.forEach(function(k){ want[k] = true; });
    Object.keys(_sbRows).forEach(function(k){
      if (!want[k]) { _sbRows[k].row.remove(); delete _sbRows[k]; delete _sbTarget[k]; delete _sbCurrent[k]; }
    });
    Object.keys(_sbDualRows).forEach(function(k){
      if (!want[k]) { _sbDualRows[k].row.remove(); delete _sbDualRows[k]; delete _sbDualTarget[k]; delete _sbDualCurrent[k]; }
    });
    for (var i=0; i<_sbOrder.length; i++) {
      var row = (_sbRows[_sbOrder[i]] || _sbDualRows[_sbOrder[i]]).row;
      if (container.children[i] !== row) container.insertBefore(row, container.children[i] || null);
    }
  });

// Nav entries follow their subsystem's live state (from the same /status
// poll that drives the meter bars) instead of a hardcoded menu. Sticky:
// once a subsystem has reported enabled this session, its entry stays —
// an endpoint reboot shouldn't make menu items flicker in and out.
// Overall activity meter in the header: the loudest level reported anywhere
// in /status (every source, sink and link endpoint, RX and TX lanes).
var _actHold = 0;
function updateActivity(s) {
  var m = 0, k, v, i;
  var keys = ['radio_rx','radio_tx','usrp_level','usrp_tx_level','usrp2_level','usrp2_tx_level',
              'sdr1_level','sdr2_level','remote_level','an_level','speaker_level','monitor_level'];
  for (i = 0; i < keys.length; i++) { v = +s[keys[i]]; if (v > m) m = v; }
  var eps = s.link_endpoints || [];
  for (i = 0; i < eps.length; i++) {
    v = +eps[i].level; if (v > m) m = v;
    v = +eps[i].tx_level; if (v > m) m = v;
  }
  m = Math.min(Math.max(m || 0, 0), 100);
  // Fast attack, slow fall so brief bursts stay visible between 1 s polls.
  _actHold = m >= _actHold ? m : Math.max(m, _actHold - 12);
  document.getElementById('id-act-bar').style.clipPath = 'inset(0 ' + (100 - _actHold) + '% 0 0)';
  var hdr = document.getElementById('shell-bar');
  hdr.style.setProperty('--act', (_actHold / 100).toFixed(2));
  hdr.classList.toggle('hot', _actHold >= 95);
}
var _navSeen = {};
function _navShow(id, on) {
  if (on) _navSeen[id] = true;
  var el = document.getElementById(id);
  if (el) el.style.display = _navSeen[id] ? '' : 'none';
}
function updateNavFromStatus(s) {
  var eps = s.link_endpoints || [];
  function hasPlugin(p) {
    for (var i = 0; i < eps.length; i++) if (eps[i].plugin === p) return true;
    return false;
  }
  _navShow('nav-radio', s.cat_enabled !== false);
  _navShow('nav-d75', s.d75_enabled !== false);
  _navShow('nav-ic7100', hasPlugin('ic7100'));
  _navShow('nav-kv4p', s.kv4p_enabled === true || hasPlugin('kv4p'));
  _navShow('nav-sdr', s.sdr1_enabled !== false || !!s.sdr2_enabled);
  _navShow('nav-gps', s.gps_enabled !== false);
  _navShow('nav-repeaters', s.repeater_db_enabled !== false);
  _navShow('nav-adsb', s.adsb_enabled !== false);
}

// Monitor taps: AS1/AS2 (AllStar nodes) and SDR1/SDR2 (tuners). Each feeds one
// source straight into the PCM stream without touching /routing, so listening
// never rewrites the graph. Exclusive server-side (pcm_taps.py): enabling one
// clears the rest, and while one is on the stream carries ONLY that source.
// The SDR taps exist only while that tuner's capture runs, i.e. while it is
// routed to some bus — the tap is fed from what the bus pulls.
var _PCM_TAPS = [
  {btn: 'as1-btn',  status: '/usrp/status',  ctl: '/usrp/control',  key: 'pcm_tap',
   body: function (on) { return {action: 'pcm_tap', on: on}; },
   shown: function (s) { return true; }},
  {btn: 'as2-btn',  status: '/usrp2/status', ctl: '/usrp2/control', key: 'pcm_tap',
   body: function (on) { return {action: 'pcm_tap', on: on}; },
   shown: function (s) { return true; }},
  {btn: 'sdr1-btn', status: '/sdrstatus', ctl: '/sdrcmd', key: 'tuner1_pcm_tap',
   body: function (on) { return {cmd: 'pcm_tap', tuner: 1, on: on}; },
   shown: function (s) { return !s.error && (s.tuner1_active || s.tuner1_pcm_tap); }},
  {btn: 'sdr2-btn', status: '/sdrstatus', ctl: '/sdrcmd', key: 'tuner2_pcm_tap',
   body: function (on) { return {cmd: 'pcm_tap', tuner: 2, on: on}; },
   shown: function (s) { return !s.error && (s.tuner2_active || s.tuner2_pcm_tap); }}
];

function _tapPost(t, on) {
  return fetch(t.ctl, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(t.body(on))
  });
}

// Turn off every tap. Called when the PCM player stops — see stopWS.
// Silent no-op when nothing is tapped, so it is safe on every stop.
function clearPcmTaps() {
  _PCM_TAPS.forEach(function (t) {
    var btn = document.getElementById(t.btn);
    if (!btn || !btn.classList.contains('live')) return;   // nothing to do
    _tapPost(t, '0').then(function () { _refreshPcmTaps(); }).catch(function () {});
  });
}

function togglePcmTap(btnId) {
  var t = _PCM_TAPS.filter(function (x) { return x.btn === btnId; })[0];
  var btn = document.getElementById(btnId);
  if (!t || !btn) return;
  var want = !btn.classList.contains('live');
  _tapPost(t, want ? '1' : '0')
    .then(function (r) { return r.json(); })
    .then(function (d) {
      if (d && d.ok === false && d.error) btn.title = d.error;
      // Re-read EVERY button from the server rather than toggling only the
      // one clicked: enabling one tap silently clears the others server-side.
      _refreshPcmTaps();
      // The tap only produces sound if the PCM player is actually running.
      if (d && d.pcm_tap && !_wsPlaying) startWS();
    })
    .catch(function () { _refreshPcmTaps(); });
}

// Show a button per available source and reflect the server's tap state, so
// a reload does not show a tap as off while audio is still flowing. Each
// status URL is fetched once per refresh even though SDR1/SDR2 share one.
function _refreshPcmTaps() {
  var byUrl = {};
  _PCM_TAPS.forEach(function (t) { (byUrl[t.status] = byUrl[t.status] || []).push(t); });
  Object.keys(byUrl).forEach(function (url) {
    var group = byUrl[url];
    function apply(s) {
      group.forEach(function (t) {
        var btn = document.getElementById(t.btn);
        if (!btn) return;
        if (!s || !t.shown(s)) { btn.style.display = 'none'; btn.classList.remove('live'); return; }
        btn.style.display = '';
        btn.classList.toggle('live', !!s[t.key]);
      });
    }
    fetch(url)
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(apply)
      .catch(function () { apply(null); });
  });
}
setInterval(_refreshPcmTaps, 15000);
_refreshPcmTaps();

// AllStar entries come from /usrp/nodes — discovered plugin instances get
// menu items automatically instead of hardcoded "AllStar 1/2" links.
function _navRefreshAsl() {
  fetch('/usrp/nodes').then(function(r){ return r.json(); }).then(function(insts) {
    var drop = document.getElementById('radios-drop');
    if (!drop || !insts) return;
    insts.forEach(function(inst) {
      var id = 'nav-' + inst.id;
      if (!inst.enabled && !_navSeen[id]) return;
      var el = document.getElementById(id);
      // Label by INSTANCE number, not node number. Node numbers (683970 /
      // 683971) are impossible to match against the routing page, which calls
      // these ALLSTAR 1 and ALLSTAR 2. The node still shows in the tooltip.
      var instNum = inst.id.replace(/^usrp/, '') || '1';
      if (!el) {
        el = document.createElement('a');
        el.id = id;
        el.href = inst.panel_url;
        el.target = 'content';
        el.onclick = function(){ setActive(el); };
        drop.appendChild(el);
      }
      el.textContent = 'AllStar ' + instNum;
      el.title = inst.name + (inst.node && inst.node !== '0'
                   ? ' — node ' + inst.node : '');
      _navSeen[id] = true;
      el.style.display = '';
    });
  }).catch(function(){});
}
setInterval(_navRefreshAsl, 30000);
_navRefreshAsl();

// Manager alert dot — poll every 30s, light up if unread alerts
function pollManagerAlert() {
  fetch('/manager/status').then(function(r){return r.json();}).then(function(d){
    var dot = document.getElementById('mgr-shell-dot');
    if (dot) dot.style.display = d.unread_alerts ? '' : 'none';
  }).catch(function(){});
}
setInterval(pollManagerAlert, 30000);
pollManagerAlert();
