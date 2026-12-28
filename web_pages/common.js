/* Common utilities for all gateway pages — loaded from /pages/common.js */

// ── Theme ──────────────────────────────────────────────────────────────────

var _T = {};

function loadTheme() {
  return fetch('/theme')
    .then(function(r) { return r.json(); })
    .then(function(t) {
      _T = t;
      // Alias for shell.html compat (uses camelCase)
      _T.btnBorder = t.btn_border;
      // The palette lives in common.css. Green and red mean RX and TX across
      // the whole UI, so a WEB_THEME other than the default only swaps the
      // accent (readouts, lit keys, focus) — it never recolours the chassis
      // or the status lamps. No `theme` key = a server older than this
      // file, which only ever sent the default.
      var root = document.documentElement;
      var name = String(t.theme || 'grey').toLowerCase();
      if (name !== 'grey' && name !== 'blue' && t.accent) {
        root.style.setProperty('--t-accent', t.accent);
        root.style.setProperty('--t-checkbox', t.accent);
      }
      if (t.gateway_name) {
        document.title = t.gateway_name + ' - ' + document.title;
      }
    })
    .catch(function(e) {
      console.warn('Failed to load theme:', e);
    });
}

loadTheme();


// A colour from common.css (e.g. themeColor('--t-accent')), for code that
// needs the value itself: map markers, canvas drawing. The fallback is only
// for a page that loaded without common.css.
function themeColor(name, fallback) {
  var v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback || '';
}

// Where the maps (GPS, Repeaters) open before the first GPS fix arrives.
var MAP_START = [33.7455, -117.8677];


// ── Escaping ───────────────────────────────────────────────────────────────
// Escape any text that did not come from this file before it goes into
// innerHTML or an attribute: APRS packets, transcripts, endpoint and speaker
// names are written by other people (an APRS comment is anyone in RF range).
// Never put data inside an inline on*="" handler, even escaped: the browser
// decodes the entities before the script runs. Use data-* attributes.
function esc(t) {
  return String(t == null ? '' : t).replace(/[&<>"']/g, function(c) {
    return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c];
  });
}


// ── Toasts ─────────────────────────────────────────────────────────────────
// One toast for every page (dash.js showToast calls this). Makes its own
// container when the page has none.
function toast(msg, level) {
  var c = document.getElementById('toast-container');
  if (!c) {
    if (!document.body) return;
    c = document.createElement('div');
    c.id = 'toast-container';
    c.className = 'toast-stack';
    document.body.appendChild(c);
  }
  var d = document.createElement('div');
  d.className = 'toast ' + (level === 'warning' ? 'warning' : (level === 'error' || level === 'err') ? 'error' : 'info');
  d.setAttribute('role', level === 'error' || level === 'err' ? 'alert' : 'status');
  d.textContent = msg;
  var dismiss = function() { d.classList.add('fading'); setTimeout(function() { d.remove(); }, 400); };
  d.onclick = dismiss;
  c.appendChild(d);
  setTimeout(dismiss, level === 'error' || level === 'err' ? 10000 : 6000);
}

// A failed request nobody caught used to vanish. Say so, at most every 5 s.
var _lastRejectToast = 0;
window.addEventListener('unhandledrejection', function(ev) {
  var now = Date.now();
  if (now - _lastRejectToast < 5000) return;
  _lastRejectToast = now;
  var r = ev.reason;
  toast((r && r.message) ? r.message : 'A request to the gateway failed', 'error');
});


// ── Fetch helpers ──────────────────────────────────────────────────────────

// Parse a reply. A JSON error body (4xx/5xx) still resolves, with ok:false
// and its error, so callers keep showing their own message. A reply that is
// not JSON (a login page, a proxy error) rejects with a readable message:
// it used to surface as "Unexpected token <" or, more often, nothing.
function _readJson(r) {
  return r.text().then(function(text) {
    var d;
    try { d = text ? JSON.parse(text) : {}; } catch (e) {
      throw new Error(r.status === 401 ? 'Not signed in: reload the page and sign in'
                      : 'Gateway replied HTTP ' + r.status + ' (not JSON)');
    }
    if (!r.ok && d && typeof d === 'object' && !Array.isArray(d)) {
      if (d.ok === undefined) d.ok = false;
      if (!d.error) d.error = 'HTTP ' + r.status;
    }
    return d;
  });
}

function postJson(url, data) {
  return fetch(url, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(data)
  }).then(_readJson);
}

function getJson(url) {
  return fetch(url).then(_readJson);
}


// ── Hold-to-talk ───────────────────────────────────────────────────────────
//
// One transmit button behaviour for every radio. The radio is keyed only
// while the button is held (pointer or Space/Enter). While held the page
// re-sends the key once a second; the gateway's dead-man (_HoldTimer,
// 2.5 s) unkeys by itself if those stop: tab hidden, phone locked, network
// gone, or the release lost. A stray tap is a short key, never a latch, and
// a stale page can't invert the state because every request names it.
//
//   holdToTalk(btn, function(state, keepalive, id) { return postJson(...); },
//              {onChange: function(held) {...}})
//
// `send` must return a promise; a reply with ok:false releases the button.
function holdToTalk(btn, send, opts) {
  opts = opts || {};
  var held = false, timer = null, seq = 0, id = '';
  function setHeld(on) {
    held = on;
    btn.classList.toggle('on', on);
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    if (opts.onChange) opts.onChange(on);
  }
  function press(ev) {
    if (ev) { ev.preventDefault(); }
    if (held || btn.disabled) return;
    setHeld(true);
    var my = ++seq;
    id = Math.random().toString(36).slice(2) + Date.now().toString(36);   // this press; see _hold_ptt
    Promise.resolve(send(true, false, id)).then(function(d) {
      if (my === seq && held && d && d.ok === false) {
        release();
        if (opts.onError) opts.onError(d.error || 'Not keyed');
      }
    }, function() {
      if (my === seq && held) { release(); if (opts.onError) opts.onError('No answer from the gateway'); }
    });
    timer = setInterval(function() {
      // A page that re-rendered the button away mid-hold gets no pointerup
      // from it: stop and release rather than keep the key alive.
      if (!btn.isConnected) { release(); return; }
      if (!held) return;
      // Refused: the gateway already unkeyed (network stall). Show it as
      // released instead of letting the operator talk to nobody.
      Promise.resolve(send(true, true, id)).then(function(d) {
        if (my === seq && held && d && d.ok === false) {
          release();
          if (opts.onError) opts.onError(d.error || 'Not keyed');
        }
      }, function() {});
    }, 1000);
  }
  function release() {
    if (timer) { clearInterval(timer); timer = null; }
    if (!held) return;
    setHeld(false);
    seq++;
    Promise.resolve(send(false, false, id)).catch(function() {
      if (opts.onError) opts.onError('Release not confirmed; the gateway unkeys in 2.5 s');
    });
  }
  btn.addEventListener('pointerdown', function(ev) {
    if (ev.button !== undefined && ev.button !== 0) return;
    try { btn.setPointerCapture(ev.pointerId); } catch (e) { /* old browser */ }
    press(ev);
  });
  ['pointerup', 'pointercancel', 'lostpointercapture'].forEach(function(t) {
    btn.addEventListener(t, function() { release(); });
  });
  btn.addEventListener('contextmenu', function(ev) { ev.preventDefault(); });   // iOS long-press menu
  btn.addEventListener('click', function(ev) { ev.preventDefault(); });         // no click-to-latch
  btn.addEventListener('keydown', function(ev) {
    if ((ev.key === ' ' || ev.key === 'Enter') && !ev.repeat) press(ev);
  });
  btn.addEventListener('keyup', function(ev) {
    if (ev.key === ' ' || ev.key === 'Enter') { ev.preventDefault(); release(); }
  });
  btn.addEventListener('blur', function() { release(); });
  document.addEventListener('visibilitychange', function() { if (document.hidden) release(); });
  window.addEventListener('pagehide', function() { release(); });
  btn.style.touchAction = 'none';
  btn.style.userSelect = 'none';
  btn.style.webkitUserSelect = 'none';
  btn.setAttribute('aria-pressed', 'false');
  return {release: release, isHeld: function() { return held; }};
}


// ── Test tones ─────────────────────────────────────────────────────────────
// <span data-tones="aioc"></span> becomes a Tone 400 and a Tone 1k button for
// that radio (tone_player.py: routing id, endpoint name or device class). The
// tone plays once; pressing either button while it plays stops it. Pages that
// build their HTML later call toneButtons(root) themselves.
function toneButtons(root) {
  (root || document).querySelectorAll('[data-tones]').forEach(function(box) {
    if (box.dataset.tonesReady) return;
    box.dataset.tonesReady = '1';
    var radio = box.dataset.tones, label = box.dataset.tonesLabel || radio, timer = null, btns = [];
    function show(btn) {
      clearTimeout(timer);
      btns.forEach(function(b) { b.classList.toggle('rb-active', b === btn); b.setAttribute('aria-pressed', b === btn ? 'true' : 'false'); });
    }
    [[400, 'Tone 400'], [1000, 'Tone 1k']].forEach(function(t) {
      var b = document.createElement('button');
      b.type = 'button';
      b.className = box.dataset.tonesClass || 'rb rb-sm';
      b.textContent = t[1];
      b.title = 'Transmit a ' + t[0] + ' Hz test tone; press again to stop';
      b.setAttribute('aria-label', t[1] + ' on ' + label);
      b.setAttribute('aria-pressed', 'false');
      b.addEventListener('click', function() {
        postJson('/testtone', {radio: radio, freq: t[0]}).then(function(d) {
          show(d.playing ? b : null);
          if (d.playing) timer = setTimeout(function() { show(null); }, d.seconds * 1000);
          if (!d.ok) toast(label + ' tone: ' + (d.error || 'failed'), 'err');
        }).catch(function() { show(null); toast(label + ' tone: no answer from the gateway', 'err'); });
      });
      btns.push(b);
      box.appendChild(b);
    });
  });
}
document.addEventListener('DOMContentLoaded', function() { toneButtons(); });


// ── Keyboard for clickable non-buttons ─────────────────────────────────────
// A div or span marked role="button" / role="tab" with an onclick works with
// Enter and Space too, as a real button would.
document.addEventListener('keydown', function(ev) {
  if (ev.defaultPrevented) return;          // the element handled it itself
  var t = ev.target;
  if (!t || t.tagName === 'BUTTON' || t.tagName === 'A' || t.tagName === 'INPUT' ||
      t.tagName === 'SELECT' || t.tagName === 'TEXTAREA') return;
  var role = t.getAttribute && t.getAttribute('role');
  if ((role === 'button' || role === 'tab') && (ev.key === 'Enter' || ev.key === ' ')) {
    ev.preventDefault();
    t.click();
  }
});


// ── Page fix-ups on load ───────────────────────────────────────────────────
// 1. Tables in the page source scroll sideways on a phone (.table-scroll).
// 2. An input with no label gets its placeholder or title as its accessible
//    name, so a screen reader says more than "edit text".
document.addEventListener('DOMContentLoaded', function() {
  document.querySelectorAll('table').forEach(function(t) {
    var p = t.parentElement;
    if (!p || p.classList.contains('table-scroll')) return;
    var w = document.createElement('div');
    w.className = 'table-scroll';
    p.insertBefore(w, t);
    w.appendChild(t);
  });
  document.querySelectorAll('input, select, textarea').forEach(function(el) {
    if (el.type === 'hidden' || el.getAttribute('aria-label') || el.getAttribute('aria-labelledby')) return;
    if (el.id && document.querySelector('label[for="' + el.id + '"]')) return;
    if (el.closest('label')) return;
    var name = el.getAttribute('placeholder') || el.getAttribute('title');
    if (name) el.setAttribute('aria-label', name);
  });
});


// ── Polling ────────────────────────────────────────────────────────────────

// Polls stop while the tab is hidden (a phone in a pocket used to keep
// making several requests a second) and poll once at once on return.
// opts.background: true keeps polling while hidden. opts.onError(err) is
// called on a failed poll (default: silent; the shell's lamp shows a dead
// gateway).
function createPoller(url, intervalMs, callback, opts) {
  opts = opts || {};
  var timeoutMs = opts.timeout || 10000;
  var busy = false;
  var timer = null;

  function poll() {
    if (busy || (opts.skip && opts.skip())) return;
    if (document.hidden && !opts.background) return;
    busy = true;
    var ac = new AbortController();
    var to = setTimeout(function() { ac.abort(); }, timeoutMs);
    fetch(url, {signal: ac.signal})
      .then(function(r) { return r.json(); })
      .then(function(data) { callback(data); })
      .catch(function(e) { if (opts.onError) opts.onError(e); })
      .finally(function() { clearTimeout(to); busy = false; });
  }

  timer = setInterval(poll, intervalMs);
  document.addEventListener('visibilitychange', function() {
    if (!document.hidden && timer) poll();
  });
  poll();

  return {
    stop: function() { if (timer) { clearInterval(timer); timer = null; } },
    poll: poll
  };
}


// ── Common actions ─────────────────────────────────────────────────────────

function sendKey(k) {
  postJson('/key', {key: k});
  if (document.activeElement) document.activeElement.blur();
}


// ── Formatting ─────────────────────────────────────────────────────────────

function fmtSecs(s) {
  if (s === null || s === undefined) return '--';
  if (s < 60) return s + 's';
  if (s < 3600) return Math.floor(s / 60) + 'm ' + Math.floor(s % 60) + 's';
  return Math.floor(s / 3600) + 'h ' + Math.floor((s % 3600) / 60) + 'm';
}

function fmtDuration(s) {
  if (!s || isNaN(s)) return '0:00';
  var m = Math.floor(s / 60), sec = Math.floor(s % 60);
  return m + ':' + (sec < 10 ? '0' : '') + sec;
}

// A transfer rate in bytes per second ("1.2 MB/s").
function fmtRate(bps) {
  if (bps >= 1048576) return (bps / 1048576).toFixed(1) + ' MB/s';
  if (bps >= 1024) return (bps / 1024).toFixed(1) + ' KB/s';
  return bps + ' B/s';
}

// A size in bytes ("3.4 GB").
function fmtBytes(b) {
  if (b >= 1073741824) return (b / 1073741824).toFixed(1) + ' GB';
  if (b >= 1048576) return (b / 1048576).toFixed(1) + ' MB';
  if (b >= 1024) return (b / 1024).toFixed(0) + ' KB';
  return b + ' B';
}


// ── Motion ─────────────────────────────────────────────────────────────────

// Restart the CSS cell-flash animation on an element — use sparingly for
// "this value just changed" moments. Pair with setFlash() for set-and-flash.
function flashValue(el) {
  if (!el) return;
  el.classList.remove('flash');
  void el.offsetWidth;   // force reflow so animation restarts
  el.classList.add('flash');
}

// Set text content and flash iff the value actually changed.
// Drop-in replacement for `el.textContent = x` on live-updating cells.
function setFlash(el, text) {
  if (!el) return;
  var v = (text === null || text === undefined) ? '' : String(text);
  if (el.textContent === v) return;
  el.textContent = v;
  flashValue(el);
}

// Change-detection DOM helpers — skip the write if value is already current.
function setText(el, val) { if (el && el.textContent !== String(val)) el.textContent = String(val); }
function setClass(el, cls) { if (el && el.className !== cls) el.className = cls; }

// ── Status-row builders ────────────────────────────────────────────────────
// Shared renderers for the label/value readout grammar (.st-row / .st-item /
// .st-label / .st-val) so pages stop hand-assembling the same spans.
// valueHtml is trusted HTML — the CALLER escapes any remote-supplied string.
function stVal(text, cls) {
  return '<span class="st-val' + (cls ? ' ' + cls : '') + '">' + text + '</span>';
}
function stItem(label, valueHtml) {
  // Too long for one column: marked, so a page's grid can give it more room.
  var long = valueHtml.replace(/<[^>]*>/g, '').replace(/&[^;]+;/g, 'x').length > 14;
  return '<div class="st-item' + (long ? ' st-long' : '') + '"><span class="st-label">' + label + '</span>'
       + valueHtml + '</div>';
}
function stRow(items, extraCls) {
  return '<div class="st-row' + (extraCls ? ' ' + extraCls : '') + '">'
       + (Array.isArray(items) ? items.join('') : items) + '</div>';
}
// Common value idioms: yes/no (green when yes) and ON/off where ON is the
// alarming state (PTT, TX — red when keyed, green when idle).
function stYesNo(v) { return stVal(v ? 'Yes' : 'No', v ? 'green' : 'red'); }
// For transmit flags (TX, PTT): ON is red, the transmit colour.
function stOnOff(v) { return stVal(v ? 'ON' : 'off', v ? 'red' : 'green'); }

// ── Audio meter physics (RG.vu) ────────────────────────────────────────
// rAF-driven interpolator that gives real VU-meter behavior to any bar.
//
// Why this exists: poll-driven `el.style.width = X%` looks stuttery
// because CSS transitions are direction-blind (same speed up and down)
// and poll rates (250-500ms) are much slower than perceived motion.
//
// What it does: target value is decoupled from displayed value. Each
// frame, current → target using asymmetric envelope (~50ms attack,
// ~500ms decay). Optional peak-hold sliver follows the high-water mark
// and falls gently after ~1s — the detail every hardware meter has.
//
// Opt-in: add class "vu" to the wrap, or attach explicitly via
// RG.vu.set(elementOrId, percent, optionalClass). Existing pages that
// keep using style.width still work (CSS transition gives some smoothing)
// — only opt-ins get the full physics.

window.RG = window.RG || {};
(function() {
  var meters = [];
  var attached = new WeakSet();

  function _findWrap(el) {
    // Any element passed in that has a .vu class (or one of the legacy
    // wrap classes) is treated as the wrap. Otherwise we look for a
    // descendant. Final fallback: the el itself.
    if (!el) return null;
    if (el.classList && el.classList.contains('vu')) return el;
    var inner = el.querySelector('.vu');
    return inner || el;
  }

  function _findFill(wrap) {
    // Permissive: any first descendant whose class contains "-fill" and is
    // not a sparkline bar. Lets the engine work with .bar-fill, .lvl-fill,
    // .link-fill, .mon-level-fill, .d75-meter-fill, .pkt-meter-fill, .kv-meter-fill
    // without enumerating each here.
    var nodes = wrap.querySelectorAll('[class*="-fill"]');
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      if (n.className.indexOf('spark-bar') !== -1) continue;
      return n;
    }
    return null;
  }

  function attach(el) {
    if (!el || attached.has(el)) return null;
    var wrap = _findWrap(el) || el;
    var fill = _findFill(wrap);
    if (!fill) return null;
    // Fill spans the full wrap and carries the gradient; reveal it with
    // clip-path so the gradient stays anchored to the bar's left edge
    // (NOT scaled). At 50% fill you see only the leftmost half of the
    // gradient — entirely green — and amber/red zones become visible
    // only when the fill actually reaches them.
    fill.style.width = '100%';
    fill.style.transition = 'none';
    fill.style.transform = 'none';
    var initialW = (parseFloat(fill.dataset.initialWidth) || 0);
    fill.style.clipPath = 'inset(0 ' + (100 - initialW) + '% 0 0)';
    // Peak marker — auto-created if missing.
    var peak = wrap.querySelector('.vu-peak');
    if (!peak) {
      peak = document.createElement('span');
      peak.className = 'vu-peak';
      wrap.appendChild(peak);
    }
    var m = {
      el: el, wrap: wrap, fill: fill, peak: peak,
      target: initialW, current: initialW, peakLvl: initialW,
      peakHoldUntil: 0,
    };
    meters.push(m);
    attached.add(el);
    return m;
  }

  function set(elOrId, percent, opts) {
    var el = (typeof elOrId === 'string') ? document.getElementById(elOrId) : elOrId;
    if (!el) return;
    var m = meters.find(function(x) { return x.el === el || x.wrap === el || x.fill === el; });
    if (!m) m = attach(el);
    if (!m) return;
    var v = Math.max(0, Math.min(100, +percent || 0));
    m.target = v;
    if (opts && (typeof opts === 'string' || opts.class)) {
      // Preserve whichever fill class was already on the element so the
      // engine works with .bar-fill / .lvl-fill / .vad-fill / .link-fill
      // alike. Append the tone class (speech / gated / rx / tx / etc.).
      var tone = (typeof opts === 'string') ? opts : opts.class;
      var existing = m.fill.className.split(/\s+/);
      var base = existing[0] || 'bar-fill';
      var next = base + ' ' + tone;
      if (m.fill.className !== next) m.fill.className = next;
    }
  }

  var ATTACK = 0.55;     // close 55% of the gap per frame on rise — punchy
  var DECAY  = 0.06;     // close 6% per frame on fall — gentle gravity
  var PEAK_HOLD_MS = 1100;
  var PEAK_FALL_PER_FRAME = 0.7;

  function tick() {
    var now = performance.now();
    for (var i = 0; i < meters.length; i++) {
      var m = meters[i];
      var diff = m.target - m.current;
      if (Math.abs(diff) < 0.05) {
        m.current = m.target;
      } else if (diff > 0) {
        m.current += diff * ATTACK;
      } else {
        m.current += diff * DECAY;
      }
      // Peak hold + fall
      if (m.current > m.peakLvl) {
        m.peakLvl = m.current;
        m.peakHoldUntil = now + PEAK_HOLD_MS;
      } else if (now > m.peakHoldUntil) {
        m.peakLvl -= PEAK_FALL_PER_FRAME;
        if (m.peakLvl < m.current) m.peakLvl = m.current;
      }
      m.fill.style.clipPath = 'inset(0 ' + (100 - m.current) + '% 0 0)';
      // peak visible only when above the current rendered level by >2pt,
      // and above 4% — avoids a stray pixel at idle.
      if (m.peakLvl > 4 && m.peakLvl - m.current > 2) {
        m.peak.style.left = m.peakLvl + '%';
        m.peak.style.opacity = '1';
      } else {
        m.peak.style.opacity = '0';
      }
    }
    requestAnimationFrame(tick);
  }

  function autoAttach() {
    document.querySelectorAll('.vu').forEach(attach);
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', autoAttach);
  } else {
    autoAttach();
  }
  requestAnimationFrame(tick);

  window.RG.vu = { set: set, attach: attach };
})();
