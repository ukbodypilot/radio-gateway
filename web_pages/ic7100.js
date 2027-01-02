// Script for ic7100.html (moved out of the page, 2026-12).
// ── Static data ─────────────────────────────────────────────────────────
// USA national calling frequencies (MHz) + the conventional mode for
// each. HF bands use the common SSB calling freq; 30m has no phone
// allocation so it uses the QRP CW calling freq; 2m / 70cm use the FM
// simplex national calling freqs. The mode is a one-shot default —
// pressing a band button sets it, but the mode buttons stay fully
// independent (e.g. tap USB after 2m for 144 MHz SSB work).
// [name, freq_mhz, mode]
var IC_BANDS = [
  ['160m', 1.910,  'LSB'], ['80m', 3.985,  'LSB'], ['40m', 7.285,  'LSB'],
  ['30m', 10.116,  'CW'],  ['20m', 14.285, 'USB'], ['17m', 18.130, 'USB'],
  ['15m', 21.385,  'USB'], ['12m', 24.950, 'USB'], ['10m', 28.400, 'USB'],
  ['6m', 50.125,   'USB'], ['2m', 146.520, 'FM'],  ['70cm', 446.000, 'FM'],
];
var IC_MODES = ['LSB', 'USB', 'AM', 'CW', 'CW-R', 'RTTY', 'RTTY-R', 'FM', 'DV'];

// ── Helpers ─────────────────────────────────────────────────────────────
function icGet(path) {
  return fetch(path, {cache: 'no-store'}).then(function(r){ return r.json(); })
                                         .catch(function(){ return {}; });
}
function icPost(body) {
  return fetch('/ic7100cmd', {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify(body)
  }).then(function(r){ return r.json(); })
    .catch(function(e){ return {ok:false, error:String(e)}; });
}
function icFeedback(msg, isErr) {
  var el = document.getElementById('ic-feedback');
  el.textContent = msg;
  el.className = 'ic-val ' + (isErr ? 'err' : 'ok');
  setTimeout(function(){ if (el.textContent === msg) el.textContent = ''; }, 3000);
}
function icCmd(cmd, extra) {
  var body = Object.assign({cmd: cmd}, extra || {});
  return icPost(body).then(function(d){
    if (!d.ok) icFeedback(d.error || 'cmd failed', true);
    pollStatus();
    return d;
  });
}

// ── Memory helpers ─────────────────────────────────────────────────────
// Memory mode is reflected by the radio in `memory_mode`; the toggle button
// flips whichever state we last saw. _memMode mirrors that for the click.
var _memMode = false;
function toggleMemoryMode() {
  if (_memMode) {
    // Leaving memory mode → switch back to the active VFO (radio API has
    // no "exit memory" opcode of its own; selecting a VFO does it).
    icCmd('vfo', {vfo: _activeVfo || 'A'});
  } else {
    icCmd('memory_mode', {on: true});
  }
}
function selectMemoryChannel() {
  var el = document.getElementById('ic-mem-ch');
  var n = parseInt(el.value, 10);
  if (isNaN(n) || n < 1) n = 1;
  if (n > 99) n = 99;
  el.value = n;
  icCmd('memory_select', {channel: n});
}
function writeMemory() {
  var ch = parseInt(document.getElementById('ic-mem-ch').value, 10) || 0;
  if (!window.confirm('Overwrite memory channel ' + ch + ' with current VFO?')) return;
  icCmd('memory_write');
}
function clearMemory() {
  var ch = parseInt(document.getElementById('ic-mem-ch').value, 10) || 0;
  if (!window.confirm('Clear memory channel ' + ch + '?')) return;
  icCmd('memory_clear');
}
var _activeVfo = null;

// ── Band + mode row population ─────────────────────────────────────────
function buildBandRow() {
  var row = document.getElementById('ic-band-row');
  IC_BANDS.forEach(function(b) {
    var btn = document.createElement('button');
    btn.className = 'rb rb-sm';
    btn.textContent = b[0];
    btn.dataset.band = b[0];
    btn.dataset.freq = b[1];
    btn.onclick = function() {
      // Update the display immediately for snappy UX, then send freq
      // and the band's conventional mode (one-shot — user can override
      // with the mode buttons right after).
      _freqHz = _clampFreq(b[1] * 1e6);
      _userTuning = true;
      _renderFreq();
      icPost({cmd:'freq', args: String(b[1])}).then(function() {
        icPost({cmd:'mode', mode: b[2]}).then(function() {
          setTimeout(function() { _userTuning = false; }, 250);
        });
      });
    };
    row.appendChild(btn);
  });
}
function buildModeRow() {
  var row = document.getElementById('ic-mode-row');
  IC_MODES.forEach(function(m) {
    var btn = document.createElement('button');
    btn.className = 'rb rb-sm';
    btn.textContent = m;
    btn.dataset.mode = m;
    btn.onclick = function() { icCmd('mode', {mode: m}); };
    row.appendChild(btn);
  });
}

// ── Freq display: digit-row "spin the knob" controller ─────────────────
// Frequency is held as integer Hz to avoid float drift. The display
// renders a row of digit spans (10 GHz down to 1 Hz). Click a digit
// to make it active; mouse wheel or ↑/↓ step that decade; ←/→ move
// active position. Sends to the radio with a short debounce so a
// fast spin batches into a few CI-V writes.

var IC_FREQ_DIGITS = 10;        // 10 GHz .. 1 Hz
// IC-7100 (USA) general-coverage receive envelope. The tuner is clamped
// to this range — it spans well beyond the ham TX bands so SWL/scanner
// use still works, it just blocks nonsense values.
var IC_FREQ_MIN_HZ = 30000;        // 0.030 MHz
var IC_FREQ_MAX_HZ = 470000000;    // 470 MHz
var _freqHz = 14200000;         // current display value in Hz
var _activePos = 3;             // 0=1Hz, 3=1kHz default
// (was _sendDebounce — replaced by the single-in-flight pattern below)
var _userTuning = false;        // suppress poll-overwrite while interacting

function _clampFreq(hz) {
  return Math.max(IC_FREQ_MIN_HZ, Math.min(IC_FREQ_MAX_HZ, Math.round(hz)));
}

function _renderFreq() {
  var el = document.getElementById('ic-freq');
  if (!el) return;
  // Build digit string padded to IC_FREQ_DIGITS (1 Hz position is index 0)
  var hz = Math.max(0, Math.round(_freqHz));
  var s = String(hz).padStart(IC_FREQ_DIGITS, '0');
  var html = '';
  var seenNonZero = false;
  // We render high-to-low (left to right); pos numbering is low-to-high
  for (var i = 0; i < IC_FREQ_DIGITS; i++) {
    var pos = IC_FREQ_DIGITS - 1 - i;  // 9..0
    var digit = s.charAt(i);
    if (digit !== '0') seenNonZero = true;
    var leading = !seenNonZero && pos > 6;  // dim leading zeros above 1 MHz
    var active = (pos === _activePos);
    html += '<span class="ic-fd' + (active ? ' active' : '')
          + (leading ? ' leading' : '') + '" data-pos="' + pos + '">'
          + digit + '</span>';
    // Insert thousands separators visually at positions 6 and 3 (between digits)
    if (pos === 6 || pos === 3) html += '<span class="ic-freq-dot">.</span>';
  }
  html += '<span class="ic-freq-unit">MHz</span>';
  el.innerHTML = html;
  var kc = document.getElementById('ic-vfo-knob-cap');
  if (kc) kc.textContent = 'VFO · ' + _fmtStep(Math.pow(10, _activePos));
}

// Single-in-flight tuner: only one freq cmd at a time. When it completes,
// if the user's displayed target has moved since, fire another for the new
// target. This self-throttles to whatever rate the radio + serial link
// actually sustain — measured ~1-3 cmd/s on real hardware (the old
// "35-50/s" comment was optimistic). The old fixed 50 ms debounce piled
// commands up because typical knob detents arrive every 100-200 ms.
var _freqSendInFlight = false;
var _freqLastSentHz = null;
var _freqSettleMs = 20;        // gap between sends so the radio breathes

function _kickFreqSend() {
  if (_freqSendInFlight) return;
  if (_freqHz === _freqLastSentHz) return;   // target already on the wire
  _freqSendInFlight = true;
  var target = _freqHz;
  icPost({cmd:'freq', args: String(target / 1e6)}).then(function(d) {
    if (!d.ok) icFeedback(d.error || 'tune failed', true);
    _freqLastSentHz = target;
  }).catch(function() {
    /* ignore — let poll resync */
  }).finally(function() {
    setTimeout(function() {
      _freqSendInFlight = false;
      if (_freqHz !== _freqLastSentHz) {
        // User moved further during the send — chase. Keep _userTuning=true
        // so the poll doesn't paint intermediate radio values over the
        // display between chase iterations.
        _kickFreqSend();
      } else {
        // Chain terminated — release tuning lock after a brief grace so
        // the radio has time to settle internally before the poll reads
        // back. _stepFreq() will re-arm _userTuning if the user spins
        // again.
        setTimeout(function() { _userTuning = false; }, 250);
      }
    }, _freqSettleMs);
  });
}

function _stepFreq(delta) {
  var want = _freqHz + delta;
  _freqHz = _clampFreq(want);
  if (_freqHz !== Math.round(want)) {
    icFeedback(_freqHz === IC_FREQ_MIN_HZ ? 'min 0.030 MHz' : 'max 470 MHz', true);
  }
  _userTuning = true;
  _renderFreq();
  _kickFreqSend();
}

function _moveActivePos(delta) {
  _activePos = Math.max(0, Math.min(IC_FREQ_DIGITS - 1, _activePos + delta));
  _renderFreq();
}

function initFreqDisplay() {
  var el = document.getElementById('ic-freq');

  el.addEventListener('click', function(e) {
    var target = e.target.closest('.ic-fd');
    if (target) {
      _activePos = +target.dataset.pos;
      _renderFreq();
      el.focus();
    }
  });

  // Mouse wheel on a digit steps that decade; on the container, steps active
  el.addEventListener('wheel', function(e) {
    e.preventDefault();
    var target = e.target.closest('.ic-fd');
    var pos = target ? +target.dataset.pos : _activePos;
    var dir = e.deltaY < 0 ? +1 : -1;
    _stepFreq(dir * Math.pow(10, pos));
  }, {passive: false});

  el.addEventListener('keydown', function(e) {
    if (e.key === 'ArrowUp')   { e.preventDefault(); _stepFreq( Math.pow(10, _activePos)); }
    else if (e.key === 'ArrowDown') { e.preventDefault(); _stepFreq(-Math.pow(10, _activePos)); }
    else if (e.key === 'ArrowLeft')  { e.preventDefault(); _moveActivePos(+1); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); _moveActivePos(-1); }
    else if (e.key === 'PageUp')   { e.preventDefault(); _stepFreq( 10 * Math.pow(10, _activePos)); }
    else if (e.key === 'PageDown') { e.preventDefault(); _stepFreq(-10 * Math.pow(10, _activePos)); }
    else if (/^[0-9]$/.test(e.key)) {
      // Type a digit at active pos, then auto-advance to next-lower decade
      e.preventDefault();
      var place = Math.pow(10, _activePos);
      var curDigit = Math.floor(_freqHz / place) % 10;
      var delta = (parseInt(e.key, 10) - curDigit) * place;
      _stepFreq(delta);
      if (_activePos > 0) _moveActivePos(-1);
    }
  });
}

function buildStepRow() {
  var row = document.getElementById('ic-tune-steps');
  // wfview-style decade buttons: ±1MHz down to ±1Hz
  var steps = [
    [-1000000, '−1M'], [-100000, '−100k'], [-10000, '−10k'], [-1000, '−1k'],
    [-100, '−100'], [-10, '−10'], [-1, '−1'],
    [ 1, '+1'], [ 10, '+10'], [ 100, '+100'], [ 1000, '+1k'],
    [ 10000, '+10k'], [ 100000, '+100k'], [ 1000000, '+1M'],
  ];
  steps.forEach(function(s, i) {
    var b = document.createElement('button');
    b.className = 'rb rb-sm';
    b.textContent = s[1];
    b.title = (s[0] > 0 ? '+' : '') + s[0] + ' Hz';
    b.onclick = function() { _stepFreq(s[0]); document.getElementById('ic-freq').focus(); };
    // Mark the boundary between minus and plus
    if (i === 7) b.style.marginLeft = 'var(--s-2)';
    row.appendChild(b);
  });
}

function applyTypedFreq() {
  var inp = document.getElementById('ic-freq-typed');
  var v = inp.value.trim();
  if (!v) return;
  var n = parseFloat(v);
  if (isNaN(n)) { icFeedback('not a number', true); return; }
  // Heuristic: numbers <= 3000 are MHz, larger are kHz
  var mhz = (n > 3000) ? (n / 1000) : n;
  var want = Math.round(mhz * 1e6);
  _freqHz = _clampFreq(want);
  if (_freqHz !== want) {
    icFeedback('clamped to ' + (_freqHz / 1e6).toFixed(3) + ' MHz (IC-7100 RX range)', true);
  }
  _userTuning = true;
  _renderFreq();
  icPost({cmd:'freq', args: String(_freqHz / 1e6)}).then(function(d) {
    if (!d.ok) icFeedback(d.error || 'tune failed', true);
    setTimeout(function() { _userTuning = false; }, 500);
  });
  inp.value = '';
  inp.blur();  // dismiss the mobile keyboard
}

function initTypedFreq() {
  var inp = document.getElementById('ic-freq-typed');
  inp.addEventListener('keydown', function(e) {
    if (e.key === 'Enter') { e.preventDefault(); applyTypedFreq(); }
  });
}

function setFreqDisplay(mhz) {
  if (_userTuning) return;
  // freq 0 means the radio hasn't reported a real reading yet (CI-V not
  // connected, or status pre-poll). Never a valid operating frequency —
  // ignore it so a band preset / manual entry isn't clobbered.
  if (!mhz || +mhz <= 0) return;
  _freqHz = _clampFreq((+mhz) * 1e6);
  _renderFreq();
}

// ── RIT digit tuner — same spin pattern, signed ±9999 Hz ───────────────
var _ritHz = 0;            // current RIT offset, -9999..+9999
var _ritActivePos = 1;     // 0=1Hz, 1=10Hz, 2=100Hz, 3=1kHz
var _ritDigits = 4;        // 4-digit magnitude
var _ritDebounce = null;
var _ritUserTuning = false;

function _renderRit() {
  var el = document.getElementById('ic-rit-hz');
  if (!el) return;
  var hz = Math.max(-9999, Math.min(9999, _ritHz | 0));
  var mag = Math.abs(hz);
  var s = String(mag).padStart(_ritDigits, '0');
  var sign = (hz < 0) ? '−' : '+';
  var html = '';
  // Sign cell — clickable to toggle
  html += '<span class="ic-fd" data-rit-sign="1" title="Click to toggle sign">' + sign + '</span>';
  var seenNonZero = false;
  for (var i = 0; i < _ritDigits; i++) {
    var pos = _ritDigits - 1 - i;   // 3..0
    var digit = s.charAt(i);
    if (digit !== '0') seenNonZero = true;
    var leading = !seenNonZero && pos > 0;
    var active = (pos === _ritActivePos);
    html += '<span class="ic-fd' + (active ? ' active' : '')
          + (leading ? ' leading' : '') + '" data-rit-pos="' + pos + '">'
          + digit + '</span>';
  }
  el.innerHTML = html;
  var rkc = document.getElementById('ic-rit-knob-cap');
  if (rkc) rkc.textContent = 'RIT · ' + _fmtStep(Math.pow(10, _ritActivePos));
}

function _sendRit() {
  if (_ritDebounce) clearTimeout(_ritDebounce);
  _ritDebounce = setTimeout(function() {
    icPost({cmd:'rit', hz: _ritHz}).then(function(d) {
      if (!d.ok) icFeedback(d.error || 'RIT failed', true);
      setTimeout(function() { _ritUserTuning = false; }, 250);
    });
  }, 50);   // matches the main freq spinner; revisit with hardware
}

function _stepRit(delta) {
  _ritHz = Math.max(-9999, Math.min(9999, _ritHz + delta));
  _ritUserTuning = true;
  _renderRit();
  _sendRit();
}

function _setRitHz(hz) {
  _ritHz = Math.max(-9999, Math.min(9999, hz | 0));
  _ritUserTuning = true;
  _renderRit();
  _sendRit();
}

function _toggleRitSign() {
  // Flip sign of the magnitude; 0 stays 0
  if (_ritHz === 0) return;
  _ritHz = -_ritHz;
  _ritUserTuning = true;
  _renderRit();
  _sendRit();
}

function _moveRitActivePos(delta) {
  _ritActivePos = Math.max(0, Math.min(_ritDigits - 1, _ritActivePos + delta));
  _renderRit();
}

function initRitDisplay() {
  var el = document.getElementById('ic-rit-hz');
  if (!el) return;

  el.addEventListener('click', function(e) {
    var sign = e.target.closest('[data-rit-sign]');
    if (sign) { _toggleRitSign(); el.focus(); return; }
    var d = e.target.closest('[data-rit-pos]');
    if (d) {
      _ritActivePos = +d.dataset.ritPos;
      _renderRit();
      el.focus();
    }
  });

  el.addEventListener('wheel', function(e) {
    e.preventDefault();
    var d = e.target.closest('[data-rit-pos]');
    var pos = d ? +d.dataset.ritPos : _ritActivePos;
    var dir = e.deltaY < 0 ? +1 : -1;
    _stepRit(dir * Math.pow(10, pos));
  }, {passive: false});

  el.addEventListener('keydown', function(e) {
    if (e.key === 'ArrowUp')   { e.preventDefault(); _stepRit( Math.pow(10, _ritActivePos)); }
    else if (e.key === 'ArrowDown') { e.preventDefault(); _stepRit(-Math.pow(10, _ritActivePos)); }
    else if (e.key === 'ArrowLeft')  { e.preventDefault(); _moveRitActivePos(+1); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); _moveRitActivePos(-1); }
    else if (e.key === '+' || e.key === '-') {
      e.preventDefault();
      var want = (e.key === '-') ? -1 : +1;
      if (Math.sign(_ritHz) !== want && _ritHz !== 0) _toggleRitSign();
    }
    else if (e.key === '0' && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      _setRitHz(0);
    }
  });
}

function setRitDisplay(hz) {
  if (_ritUserTuning) return;
  _ritHz = (typeof hz === 'number') ? hz : 0;
  _renderRit();
}

// ── Tuning knobs — drag-to-spin VFO / RIT controls ─────────────────────
// A knob mimics a real optical-encoder tuning knob. Dragging the disc
// rotates it and crosses virtual detents; detents integrate into tuning
// steps. An acceleration curve makes a slow drag tune fine and a fast
// spin cover ground quickly — pointer-acceleration applied to tuning.
//
// One detent = one "highlighted digit" step (Math.pow(10, activePos)),
// so clicking a digit on the display also sets the knob's resolution.
//
// Each knob carries its own feel profile. To make a knob LESS sensitive:
// raise degPerDetent (more rotation per step), raise accelKnee (more
// turn speed before acceleration starts), and/or lower accelMax. The
// RIT knob uses a deliberately gentle profile — it barely accelerates.

// Feel profiles. Pointer speed below is angular speed in deg/sec.
//   degPerDetent — degrees of rotation per step at 1× (bigger = finer)
//   accelKnee    — deg/sec below which tuning stays 1× (no acceleration)
//   accelSpan    — deg/sec above the knee that shapes the ramp
//   accelMax     — hard cap on the step multiplier
//   accelExp     — ramp curvature (>1 = gentle start, steeper top)
// degPerDetent was 5; bumped to 7 to make slow rotation less twitchy at
// the user's request. Acceleration profile (knee/span/max/exp) unchanged
// so fast spins still ramp up exactly the same way — only the 1× base
// rate is gentler.
var KNOB_VFO = {degPerDetent: 7,   accelKnee: 220, accelSpan: 1200, accelMax: 8, accelExp: 1.7};
var KNOB_RIT = {degPerDetent: 7.2, accelKnee: 280, accelSpan: 1700, accelMax: 3, accelExp: 1.6};

function _fmtStep(hz) {
  if (hz >= 1e6) return (hz / 1e6) + ' MHz';
  if (hz >= 1e3) return (hz / 1e3) + ' kHz';
  return hz + ' Hz';
}

// Map angular speed (deg/sec) to a step multiplier. Flat 1× up to the
// knee, then a power-curve ramp to the profile's capped maximum.
function _knobAccelGain(speed, p) {
  if (speed <= p.accelKnee) return 1;
  var g = 1 + Math.pow((speed - p.accelKnee) / p.accelSpan,
                       p.accelExp) * (p.accelMax - 1);
  return Math.min(p.accelMax, g);
}

// opts: {el, profile, baseStep:fn->Hz, onStep:fn(deltaHz)}
function makeTuningKnob(opts) {
  var el = opts.el;
  if (!el) return;
  var p = opts.profile;
  var rotation = 0;     // visual rotation in degrees
  var dragging = false;
  var prevAngle = 0;    // last pointer angle about the knob centre
  var prevT = 0;
  var emaSpeed = 0;     // smoothed deg/sec — kills per-event jitter
  var accum = 0;        // fractional detents not yet emitted as steps
  var wheelT = 0;

  function centre() {
    var r = el.getBoundingClientRect();
    return {x: r.left + r.width / 2, y: r.top + r.height / 2};
  }
  function angleAt(e, c) {
    return Math.atan2(e.clientY - c.y, e.clientX - c.x) * 180 / Math.PI;
  }
  // Drive the CSS accel glow (0..1) from the current multiplier.
  function spinGlow(gain) {
    el.style.setProperty('--spin',
      Math.min(1, (gain - 1) / (p.accelMax - 1)).toFixed(3));
  }

  el.addEventListener('pointerdown', function(e) {
    dragging = true;
    el.classList.add('spinning');
    try { el.setPointerCapture(e.pointerId); } catch (_) {}
    prevAngle = angleAt(e, centre());
    prevT = performance.now();
    emaSpeed = 0; accum = 0;
    e.preventDefault();
  });

  el.addEventListener('pointermove', function(e) {
    if (!dragging) return;
    var ang = angleAt(e, centre());
    var dAng = ang - prevAngle;
    if (dAng > 180) dAng -= 360;          // unwrap across the ±180° seam
    else if (dAng < -180) dAng += 360;
    prevAngle = ang;

    var now = performance.now();
    var dt = Math.max((now - prevT) / 1000, 0.001);
    prevT = now;

    rotation += dAng;
    el.style.transform = 'rotate(' + rotation.toFixed(2) + 'deg)';

    var speed = Math.abs(dAng) / dt;              // instantaneous deg/sec
    emaSpeed = emaSpeed * 0.6 + speed * 0.4;      // smooth the jitter

    var gain = _knobAccelGain(emaSpeed, p);
    spinGlow(gain);
    // Accumulate accelerated detents; emit whole steps, keep the remainder
    // so the integral stays exact across many small moves.
    accum += (dAng / p.degPerDetent) * gain;
    var whole = Math.trunc(accum);
    if (whole !== 0) {
      accum -= whole;
      opts.onStep(whole * opts.baseStep());
    }
  });

  function release(e) {
    if (!dragging) return;
    dragging = false;
    el.classList.remove('spinning');
    spinGlow(1);
    try { el.releasePointerCapture(e.pointerId); } catch (_) {}
  }
  el.addEventListener('pointerup', release);
  el.addEventListener('pointercancel', release);

  // Mouse wheel over the knob = discrete detents, with the same accel
  // curve estimated from how fast the notches arrive.
  el.addEventListener('wheel', function(e) {
    e.preventDefault();
    var now = performance.now();
    var dt = Math.max((now - wheelT) / 1000, 0.001);
    wheelT = now;
    var dir = e.deltaY < 0 ? 1 : -1;
    emaSpeed = emaSpeed * 0.5 + (p.degPerDetent / dt) * 0.5;
    var gain = _knobAccelGain(emaSpeed, p);
    var mult = Math.max(1, Math.round(gain));
    rotation += dir * p.degPerDetent * mult;
    el.style.transform = 'rotate(' + rotation.toFixed(2) + 'deg)';
    spinGlow(gain);
    opts.onStep(dir * mult * opts.baseStep());
    clearTimeout(el._wheelGlow);
    el._wheelGlow = setTimeout(function() { spinGlow(1); }, 180);
  }, {passive: false});
}

function initTuningKnobs() {
  // VFO knob steps the highlighted main-display digit.
  makeTuningKnob({
    el: document.getElementById('ic-vfo-knob'),
    profile: KNOB_VFO,
    baseStep: function() { return Math.pow(10, _activePos); },
    onStep: function(d) { _stepFreq(d); }});
  // RIT knob steps the highlighted RIT digit — gentler profile.
  makeTuningKnob({
    el: document.getElementById('ic-rit-knob'),
    profile: KNOB_RIT,
    baseStep: function() { return Math.pow(10, _ritActivePos); },
    onStep: function(d) { _stepRit(d); }});
}

// ── Pot knobs — bounded, linear rotary controls (volume / squelch) ─────
// Unlike the VFO/RIT knobs these have a fixed range and NO acceleration:
// rotation maps linearly to a value in [min,max] over a 270° sweep, like
// a real potentiometer with end stops. The dial's --val (0..1) drives
// the fill arc. Sends are debounced; poll updates are ignored briefly
// after a user interaction so the knob doesn't fight the radio readback.
//
// opts: {el, min, max, value, sweep?, wheelStep?, onChange:fn(v),
//         onRender?:fn(v), chase?:bool}
// If chase:true, the knob uses the same single-in-flight pattern as the
// VFO frequency tuner — on every drag step it updates the "target" and
// fires the next onChange the moment the previous one resolves. The user
// hears/sees the radio chase the knob in real time. If chase:false (or
// omitted, default), uses the original 150 ms debounce — fires once after
// the user stops dragging. Use chase for controls where continuous
// feedback matters (volume / AF). Use debounce for set-and-forget
// controls (RF power, squelch) where rapid intermediate values waste
// CI-V round-trips with no audible benefit.
function makePotKnob(opts) {
  var el = opts.el;
  if (!el) return null;
  var min = opts.min, max = opts.max, sweep = opts.sweep || 270;
  var dial = el.closest('.knob-dial');
  var value = Math.max(min, Math.min(max, opts.value != null ? opts.value : min));
  var dragging = false, prevAngle = 0, sendT = null, pending = null;
  var moved = 0, lastTapT = 0;   // for double-click (tap-tap) reset
  // Chase-pattern state — used only if opts.chase is truthy.
  var chaseInFlight = false, chaseLastSent = null;

  function centre() {
    var r = el.getBoundingClientRect();
    return {x: r.left + r.width / 2, y: r.top + r.height / 2};
  }
  function angleAt(e, c) {
    return Math.atan2(e.clientY - c.y, e.clientX - c.x) * 180 / Math.PI;
  }
  function render() {
    var frac = (value - min) / (max - min);                 // 0..1
    el.style.transform = 'rotate(' + (-sweep / 2 + frac * sweep).toFixed(2) + 'deg)';
    if (dial) dial.style.setProperty('--val', frac.toFixed(4));
    if (opts.onRender) opts.onRender(Math.round(value));
  }
  function _kickChase() {
    if (chaseInFlight) return;
    var t = pending;
    if (t === chaseLastSent) return;
    chaseInFlight = true;
    var ret = opts.onChange(t);
    // onChange may or may not return a Promise; either way we want to
    // know when the radio round-trip finished so we can chase further.
    Promise.resolve(ret).finally(function() {
      chaseLastSent = t;
      chaseInFlight = false;
      if (pending !== chaseLastSent) _kickChase();
    });
  }
  function commit() {
    // Hold the value we're sending until the radio's status echoes it
    // back (see `set` below). Without this a poll snaps the knob back
    // whenever the command is slow to round-trip — or never takes at
    // all, e.g. CI-V offline, where the endpoint rejects it outright.
    pending = Math.round(value);
    if (opts.chase) {
      _kickChase();
      return;
    }
    if (sendT) clearTimeout(sendT);
    sendT = setTimeout(function() {
      pending = Math.round(value);
      opts.onChange(pending);
    }, 150);
  }
  function setValue(v) {
    value = Math.max(min, Math.min(max, v));
    render();
    commit();
  }

  el.addEventListener('pointerdown', function(e) {
    dragging = true;
    moved = 0;
    el.classList.add('spinning');
    try { el.setPointerCapture(e.pointerId); } catch (_) {}
    prevAngle = angleAt(e, centre());
    e.preventDefault();
  });
  el.addEventListener('pointermove', function(e) {
    if (!dragging) return;
    var ang = angleAt(e, centre());
    var dAng = ang - prevAngle;
    if (dAng > 180) dAng -= 360;          // unwrap across the ±180° seam
    else if (dAng < -180) dAng += 360;
    prevAngle = ang;
    moved += Math.abs(dAng);
    // Linear: rotation maps straight to value — no acceleration.
    setValue(value + (dAng / sweep) * (max - min));
  });
  function release(e) {
    if (!dragging) return;
    dragging = false;
    el.classList.remove('spinning');
    try { el.releasePointerCapture(e.pointerId); } catch (_) {}
    // A tap that didn't turn the knob; a second tap within 350 ms is a
    // double-click → snap to the reset value (mute / default).
    if (moved < 3 && opts.resetValue != null) {
      var now = performance.now();
      if (now - lastTapT < 350) { setValue(opts.resetValue); lastTapT = 0; }
      else { lastTapT = now; }
    }
  }
  el.addEventListener('pointerup', release);
  el.addEventListener('pointercancel', release);

  el.addEventListener('wheel', function(e) {
    e.preventDefault();
    var step = opts.wheelStep || Math.max(1, Math.round((max - min) / 50));
    setValue(value + (e.deltaY < 0 ? step : -step));
  }, {passive: false});

  render();
  return {
    // Poll-sync setter. While a change is pending confirmation, accept the
    // poll only once the radio echoes back (within 1) what we sent — so the
    // knob holds the user's value instead of snapping back to a stale one.
    set: function(v) {
      if (typeof v !== 'number' || dragging) return;
      v = Math.max(min, Math.min(max, v));
      if (pending !== null) {
        if (Math.abs(v - pending) <= 1) pending = null;   // radio confirmed
        else return;                                       // still stale
      }
      value = v;
      render();
    }
  };
}

var _volKnob = null, _sqlKnob = null, _pwrKnob = null, _micKnob = null, _afKnob = null;
function initPotKnobs() {
  // All pot knobs use chase:true so the radio (or gateway) tracks the
  // knob live. onChange returns the icCmd Promise so the chase loop
  // can wait for each round-trip before firing the next.
  _volKnob = makePotKnob({
    el: document.getElementById('ic-vol-knob'),
    min: 0, max: 100, value: 100, wheelStep: 5, resetValue: 0,
    chase: true,
    onRender: function(v) {
      var c = document.getElementById('ic-vol-knob-cap');
      if (c) c.textContent = 'Vol ' + v + '%';
      var led = document.getElementById('ic-vol-led');
      if (led) led.classList.toggle('led-red', v === 0);   // red = muted
    },
    onChange: function(v) { return icCmd('vol', {value: v}); }});
  _sqlKnob = makePotKnob({
    el: document.getElementById('ic-squelch-knob'),
    min: 0, max: 100, value: 0, wheelStep: 2, resetValue: 20,
    chase: true,
    onRender: function(v) {
      var c = document.getElementById('ic-squelch-knob-cap');
      if (c) c.textContent = 'Sql ' + v + '%';
    },
    onChange: function(v) { return icCmd('squelch', {pct: v}); }});
  _pwrKnob = makePotKnob({
    el: document.getElementById('ic-pwr-knob'),
    min: 0, max: 100, value: 0, wheelStep: 5, resetValue: 0,
    chase: true,
    onRender: function(v) {
      var c = document.getElementById('ic-pwr-knob-cap');
      if (c) c.textContent = 'PWR ' + v + '%';
    },
    onChange: function(v) { return icCmd('power', {pct: v}); }});
  _micKnob = makePotKnob({
    el: document.getElementById('ic-mic-knob'),
    min: 0, max: 100, value: 50, wheelStep: 5,
    chase: true,
    onRender: function(v) {
      var c = document.getElementById('ic-mic-knob-cap');
      if (c) c.textContent = 'MIC ' + v + '%';
    },
    onChange: function(v) { return icCmd('mic_gain', {pct: v}); }});
  _afKnob = makePotKnob({
    el: document.getElementById('ic-af-knob'),
    min: 0, max: 100, value: 50, wheelStep: 5,
    chase: true,
    onRender: function(v) {
      var c = document.getElementById('ic-af-knob-cap');
      if (c) c.textContent = 'AF ' + v + '%';
    },
    onChange: function(v) { return icCmd('af_level', {pct: v}); }});
}

// ── CTCSS ───────────────────────────────────────────────────────────────
function icCtcssApply(which) {
  if (which === 'tx') {
    var hz = parseFloat(document.getElementById('ic-ctcss-tx').value);
    var on = document.getElementById('ic-ctcss-tx-on').checked;
    icCmd('ctcss', {tx_hz: isNaN(hz) ? 0 : hz, tx_on: on});
  } else {
    // RX apply sets only the TSQL tone frequency; TSQL on/off is owned
    // by the FM Squelch type selector.
    var hzR = parseFloat(document.getElementById('ic-ctcss-rx').value);
    icCmd('ctcss', {rx_hz: isNaN(hzR) ? 0 : hzR});
  }
}

// CTCSS tone list (Hz) — mirrors _CTCSS in the plugin.
var IC_CTCSS_TONES = [
  67.0, 69.3, 71.9, 74.4, 77.0, 79.7, 82.5, 85.4, 88.5, 91.5,
  94.8, 97.4, 100.0, 103.5, 107.2, 110.9, 114.8, 118.8, 123.0, 127.3,
  131.8, 136.5, 141.3, 146.2, 151.4, 156.7, 162.2, 167.9, 173.8, 179.9,
  186.2, 192.8, 203.5, 206.5, 210.7, 218.1, 225.7, 229.1, 233.6, 241.8,
  250.3, 254.1
];
function buildCtcssTones() {
  ['ic-ctcss-tx', 'ic-ctcss-rx'].forEach(function(id) {
    var sel = document.getElementById(id);
    if (!sel) return;
    IC_CTCSS_TONES.forEach(function(hz) {
      var opt = document.createElement('option');
      opt.value = hz.toFixed(1);
      opt.textContent = hz.toFixed(1) + ' Hz';
      sel.appendChild(opt);
    });
  });
}

// DTCS code list (octal-style) — mirrors _DTCS_CODES in the plugin.
var IC_DTCS_CODES = [
  23,25,26,31,32,36,43,47,51,53,54,65,71,72,73,74,
  114,115,116,122,125,131,132,134,143,145,152,155,156,162,
  165,172,174,205,212,223,225,226,243,244,245,246,251,252,
  255,261,263,265,266,271,274,306,311,315,325,331,332,343,
  346,351,356,364,365,371,411,412,413,423,431,432,445,446,
  452,454,455,462,464,465,466,503,506,516,523,526,532,546,
  565,606,612,624,627,631,632,654,662,664,703,712,723,731,
  732,734,743,754
];
function buildDtcsCodes() {
  var sel = document.getElementById('ic-dtcs-code');
  if (!sel) return;
  IC_DTCS_CODES.forEach(function(code) {
    var opt = document.createElement('option');
    opt.value = code;
    // Render as 3-digit octal-style label, e.g. 23 -> "023"
    opt.textContent = String(code).padStart(3, '0');
    sel.appendChild(opt);
  });
}

// ── Raw CI-V console ────────────────────────────────────────────────────
function icCatSend() {
  var inp = document.getElementById('ic-cat-in');
  var hex = inp.value.trim();
  if (!hex) return;
  var log = document.getElementById('ic-cat-log');
  log.textContent += '> ' + hex + '\n';
  icPost({cmd: 'cat', args: hex}).then(function(d){
    log.textContent += '< ' + (d.error || d.response || JSON.stringify(d)) + '\n';
    log.scrollTop = log.scrollHeight;
  });
  inp.value = '';
}

// ── Status polling ─────────────────────────────────────────────────────
function setOfflineFlags(connected, civ, audio, radioOff) {
  var apply = function(id, ok, text) {
    document.getElementById('ic-chk-' + id).className = 'dot ' + (ok === null ? 'pending' : (ok ? 'ok' : 'err'));
    document.getElementById('ic-chk-' + id + '-text').textContent = text;
    document.getElementById('ic-chk-' + id + '-text').className = 'ic-val ' + (ok ? 'ok' : 'dim');
  };
  apply('link', connected, connected ? 'connected' : 'no IC-7100 endpoint registered');
  apply('civ', connected ? civ : null, civ ? 'connected' : (connected ? 'waiting (check USB cable + power)' : 'pending link'));
  var radioOk = connected && civ && !radioOff;
  apply('radio', connected && civ ? radioOk : null,
        radioOk ? 'answering' : (connected && civ ? 'off or not answering' : 'pending CI-V'));
  apply('audio', connected ? audio : null, audio ? 'streaming' : (connected ? 'waiting (check USB audio device)' : 'pending link'));
}

// SWR meter raw (0–255) → VSWR ratio. IC-7100 meter breakpoints:
// 0→1.0, 48→1.5, 80→2.0, 120→3.0; piecewise-linear between them.
function swrRatio(raw) {
  var pts = [[0, 1.0], [48, 1.5], [80, 2.0], [120, 3.0], [255, 5.0]];
  for (var i = 1; i < pts.length; i++) {
    if (raw <= pts[i][0]) {
      var a = pts[i - 1], b = pts[i];
      return a[1] + (b[1] - a[1]) * (raw - a[0]) / (b[0] - a[0]);
    }
  }
  return 5.0;
}

// Adaptive status polling — fast while transmitting so the TX meters stay
// live, relaxed on receive.
var _txActive = false, _pollTimer = null;
function _schedulePoll() {
  if (_pollTimer) clearInterval(_pollTimer);
  // 300 ms on RX matches the plugin's meter-loop cadence on RX, which
  // now also reads squelch_status — so the squelch LED, S-meter, and
  // any other RX-side state propagate end-to-end in ~300 ms.
  _pollTimer = setInterval(pollStatus, _txActive ? 200 : 300);
}

function pollStatus() {
  icGet('/ic7100status').then(function(s) {
    var offline = document.getElementById('ic-offline');
    var panel = document.getElementById('ic-panel');
    var connected = !!s.connected;
    var civ = !!s.serial_connected;
    var audio = !!(s.audio_rx || s.input_active);
    // The USB port opens with the radio switched off, so "connected" isn't
    // enough. Older endpoints don't send radio_on; treat that as unknown.
    var radioOff = connected && s.radio_on === false;
    setOfflineFlags(connected, civ, audio, radioOff);
    document.getElementById('ic-offline-msg').textContent =
      radioOff ? 'IC-7100 is off or not answering' : 'IC-7100 Not Connected';
    document.getElementById('ic-status-detail').textContent =
      radioOff ? 'This page comes back by itself when the radio is switched on.' : '';
    offline.style.display = (!connected || radioOff) ? '' : 'none';
    // If it went quiet while keyed, keep the panel up: PTT must stay in reach.
    if (!connected || (radioOff && !s.transmitting)) {
      panel.style.display = 'none';
      return;
    }
    panel.style.display = '';

    // Status bar
    document.getElementById('ic-ep-name').textContent = s.endpoint_name || '—';
    document.getElementById('ic-civ-state').textContent = civ ? 'connected' : 'no serial';
    document.getElementById('ic-civ-state').className = 'ic-val ' + (civ ? 'ok' : 'err');
    document.getElementById('ic-audio-state').textContent = audio ? 'streaming' : 'no audio';
    document.getElementById('ic-audio-state').className = 'ic-val ' + (audio ? 'ok' : 'err');
    document.getElementById('ic-mute-state').textContent = s.rx_muted ? 'yes' : 'no';
    document.getElementById('ic-mute-state').className = 'ic-val ' + (s.rx_muted ? 'warn' : 'dim');

    // TX badge + PTT button
    var txOn = !!(s.transmitting || s.ptt_active);
    if (txOn !== _txActive) { _txActive = txOn; _schedulePoll(); }
    var badge = document.getElementById('ic-tx-badge');
    badge.classList.toggle('on', txOn);
    var pttBtn = document.getElementById('ic-ptt-btn');
    _pttHoldSupported = !!s.ptt_hold;
    pttBtn.classList.toggle('active', txOn || _pttShowHeld);
    // RF Power knob centre LED — pulsing red while transmitting.
    var pwrLed = document.getElementById('ic-pwr-led');
    if (pwrLed) {
      pwrLed.classList.toggle('led-red', txOn);
      pwrLed.classList.toggle('led-pulse', txOn);
    }

    // TX antenna-port safety interlock. The two checkboxes are fully
    // independent — never mutually exclusive. Only mirror a checkbox when
    // the backend actually reports a boolean; if the key is absent (old
    // endpoint plugin, or command not delivered) leave the box untouched
    // rather than forcing it off — forcing it off is what made the boxes
    // appear to toggle each other.
    function syncChk(id, val) {
      if (typeof val !== 'boolean') return;
      var el = document.getElementById(id);
      if (el && document.activeElement !== el) el.checked = val;
    }
    syncChk('ic-tx-hf', s.tx_allow_hf);
    syncChk('ic-tx-vu', s.tx_allow_vu);
    // Status-bar indicators — blue = TX enabled, orange = blocked,
    // grey = backend has not reported interlock state. Distinct from
    // the surrounding green=ok / red=err / amber-warn vocabulary so
    // the safety status reads at a glance without colour overload.
    function setDot(id, val) {
      var el = document.getElementById(id);
      if (el) el.className = 'dot ' +
        (val === true ? 'interlock-on'
         : val === false ? 'interlock-off'
         : 'pending');
    }
    setDot('ic-il-hf', s.tx_allow_hf);
    setDot('ic-il-vu', s.tx_allow_vu);
    var portAllowed = (s.tx_port === 'vu') ? !!s.tx_allow_vu
                    : (s.tx_port === 'hf') ? !!s.tx_allow_hf : true;
    pttBtn.classList.toggle('blocked', !portAllowed);
    pttBtn.title = portAllowed ? (icPttHoldMode() ? 'Hold to transmit (or hold Space)'
                                                  : 'Toggle transmit')
                 : 'TX blocked — enable the ' +
                   (s.tx_port === 'vu' ? 'VHF/UHF' : 'HF') +
                   ' TX safety checkbox';

    // Frequency + mode + filter
    if (typeof s.freq === 'number') setFreqDisplay(s.freq);
    document.getElementById('ic-mode-cur').textContent = s.mode || '—';
    document.getElementById('ic-filter-cur').textContent = (s.filter !== undefined) ? String(s.filter) : '—';

    // Highlight active mode button
    Array.prototype.forEach.call(document.querySelectorAll('#ic-mode-row button'), function(btn) {
      btn.classList.toggle('active', btn.dataset.mode === s.mode);
    });

    // S-meter (0–255 -> 0–100%)
    var smRaw = (typeof s.smeter === 'number') ? s.smeter : 0;
    var smPct = Math.max(0, Math.min(100, smRaw * 100 / 255));
    document.getElementById('ic-smeter-fill').style.width = smPct.toFixed(0) + '%';
    document.getElementById('ic-smeter-val').textContent = smRaw;

    // TX meters (raw 0–255). Po/ALC as % of scale; SWR mapped to a ratio
    // and only meaningful while transmitting.
    function _txMeter(fillId, valId, raw, text) {
      var pct = Math.max(0, Math.min(100, raw * 100 / 255));
      var f = document.getElementById(fillId);
      if (f) f.style.clipPath = 'inset(0 ' + (100 - pct).toFixed(1) + '% 0 0)';
      var v = document.getElementById(valId);
      if (v) v.textContent = text;
    }
    var poRaw  = (typeof s.po  === 'number') ? s.po  : 0;
    var alcRaw = (typeof s.alc === 'number') ? s.alc : 0;
    var swrRaw = (typeof s.swr === 'number') ? s.swr : 0;
    _txMeter('ic-po-fill',  'ic-po-val',  poRaw,  Math.round(poRaw * 100 / 255) + '%');
    _txMeter('ic-alc-fill', 'ic-alc-val', alcRaw, Math.round(alcRaw * 100 / 255) + '%');
    _txMeter('ic-swr-fill', 'ic-swr-val', swrRaw,
             txOn ? swrRatio(swrRaw).toFixed(1) + ':1' : '—');

    // CTCSS — only update if user isn't editing the dropdown
    var ctxEls = {
      'ic-ctcss-tx':    s.ctcss_tx_hz,
      'ic-ctcss-rx':    s.ctcss_rx_hz,
    };
    Object.keys(ctxEls).forEach(function(id) {
      var el = document.getElementById(id);
      var v = ctxEls[id];
      if (document.activeElement !== el && typeof v === 'number') {
        // Match the canonical option value, e.g. 100 -> "100.0"
        el.value = v.toFixed(1);
      }
    });
    if (document.activeElement !== document.getElementById('ic-ctcss-tx-on')) {
      document.getElementById('ic-ctcss-tx-on').checked = !!s.ctcss_tx_on;
    }

    // -- HF panel sync (Phase C) ----------------------------------------
    function setCheck(id, val) {
      var el = document.getElementById(id);
      if (el && document.activeElement !== el) el.checked = !!val;
    }
    function setRange(id, valId, v, suffix) {
      var el = document.getElementById(id);
      if (el && document.activeElement !== el && typeof v === 'number') {
        el.value = v;
        var lbl = document.getElementById(valId);
        if (lbl) lbl.textContent = v + (suffix || '');
      }
    }
    function setActiveBtn(rowId, attr, want) {
      Array.prototype.forEach.call(document.querySelectorAll('#' + rowId + ' button'), function(btn) {
        btn.classList.toggle('active', String(btn.dataset[attr]) === String(want));
      });
    }
    setCheck('ic-split-on', s.split);
    setCheck('ic-rit-on',   s.rit_on);
    setCheck('ic-xit-on',   s.xit_on);
    setCheck('ic-nb-on',    s.nb_on);
    setCheck('ic-nr-on',    s.nr_on);
    setCheck('ic-atten-on', s.atten);
    if (typeof s.rit_hz === 'number') setRitDisplay(s.rit_hz);
    setRange('ic-nb-level',  'ic-nb-level-val',  s.nb_level,  '%');
    setRange('ic-nr-level',  'ic-nr-level-val',  s.nr_level,  '%');
    setRange('ic-ifshift',   'ic-ifshift-val',   s.if_shift,  '%');
    if (_volKnob) _volKnob.set(s.rx_boost_pct);
    if (_sqlKnob) _sqlKnob.set(s.squelch);
    if (_pwrKnob) _pwrKnob.set(s.rf_power);
    if (_micKnob) _micKnob.set(s.mic_gain);
    if (_afKnob && typeof s.af_level === 'number') _afKnob.set(s.af_level);
    // Squelch-open state — green centre LED while audio is passing.
    var sqlLed = document.getElementById('ic-squelch-led');
    if (sqlLed) sqlLed.classList.toggle('led-green', s.squelch_open !== false);
    setActiveBtn('ic-agc-row',    'agc',    s.agc);
    setActiveBtn('ic-preamp-row', 'preamp', s.preamp);
    setActiveBtn('ic-filter-row', 'filter', s.filter);

    // VFO / Memory state (IC-7100 is single-receiver; no Main/Sub)
    if (s.active_vfo === 'A' || s.active_vfo === 'B') _activeVfo = s.active_vfo;
    setActiveBtn('ic-vfo-row', 'vfo', s.active_vfo);
    _memMode = !!s.memory_mode;
    var memBtn = document.getElementById('ic-mem-toggle');
    if (memBtn) memBtn.classList.toggle('active', _memMode);
    var memCh = document.getElementById('ic-mem-ch');
    if (memCh && document.activeElement !== memCh && typeof s.memory_channel === 'number') {
      memCh.value = s.memory_channel;
    }
    var vfoPill = document.getElementById('ic-vfo-pill');
    if (vfoPill) {
      if (_memMode) {
        var n = (typeof s.memory_channel === 'number') ? String(s.memory_channel).padStart(2, '0') : '--';
        vfoPill.textContent = 'MEM ' + n;
      } else {
        vfoPill.textContent = s.active_vfo || '—';
      }
    }

    // FM squelch type + DTCS
    setActiveBtn('ic-sqltype-row', 'sqltype', s.squelch_type || 'noise');
    var dcEl = document.getElementById('ic-dtcs-code');
    if (dcEl && document.activeElement !== dcEl && typeof s.dtcs_code === 'number') {
      dcEl.value = s.dtcs_code;
    }
    var dpEl = document.getElementById('ic-dtcs-pol');
    if (dpEl && document.activeElement !== dpEl && typeof s.dtcs_polarity === 'number') {
      dpEl.value = s.dtcs_polarity;
    }
  });
}

// ── Init ────────────────────────────────────────────────────────────────
buildBandRow();
buildModeRow();
buildStepRow();
buildDtcsCodes();
buildCtcssTones();
initFreqDisplay();
initTypedFreq();
initRitDisplay();
initTuningKnobs();
initPotKnobs();
_renderFreq();
_renderRit();
pollStatus();
_schedulePoll();

// ── PTT: hold-to-talk, or toggle on an older gateway/endpoint ──────────
// Hold mode needs the endpoint to say ptt_hold in its status, and a gateway
// that knows the 'ptt_hold' command (an older one answers "unknown cmd" and
// keys nothing; then the button falls back to a toggle for this page load).
// While held: keepalives every 500 ms. The endpoint unkeys by itself 2 s after
// they stop, and the gateway releases its own PTT hold 2.5 s after.
var _pttHoldSupported = false, _pttGatewayOld = false, _pttShowHeld = false;
function icPttHoldMode() { return _pttHoldSupported && !_pttGatewayOld; }
(function () {
  var btn = document.getElementById('ic-ptt-btn');
  if (!btn) return;
  var held = false, timer = null, kaPending = false;
  // Requests go out strictly in order (a release can never overtake the
  // key-down), and at most one keepalive is queued at a time.
  var chain = Promise.resolve();
  function send(on, keepalive) {
    var body = {cmd: 'ptt_hold', state: on};
    if (keepalive) body.keepalive = true;   // never keys the radio
    var p = chain.then(function () { return icPost(body); });
    chain = p.catch(function () {});
    return p;
  }
  function gatewayTooOld(d) {
    return d && d.ok === false && /unknown cmd/.test(d.error || '');
  }
  function show(on) { _pttShowHeld = on; btn.classList.toggle('active', on); }
  function start() {
    if (held) return;
    held = true;
    show(true);                             // immediate feedback
    send(true).then(function (d) {
      if (gatewayTooOld(d)) {
        _pttGatewayOld = true;
        dropped('The gateway needs a restart for hold-to-talk. PTT is a toggle until then');
      } else if (d && d.ok === false) {
        dropped(d.error || 'The radio did not key');
      }
      pollStatus();
    });
    timer = setInterval(function () {
      if (kaPending) return;
      kaPending = true;
      send(true, true).then(function (d) {
        kaPending = false;
        // ptt:false = the radio is not keyed any more (keepalives arrived
        // too late, the time-out, or the interlock). It is never re-keyed.
        if (held && timer && d && (d.ok === false || d.ptt === false)) {
          dropped('Transmit stopped: ' + (d.error || 'the radio is not keyed') +
                  '. Release and press again');
        }
      });
    }, 500);
  }
  // Still held, but not transmitting: show it and stop the keepalives.
  // The release still goes out as normal.
  function dropped(msg) {
    show(false);
    clearInterval(timer); timer = null;
    icFeedback(msg, true);
  }
  function stop() {
    if (!held) return;
    held = false;
    clearInterval(timer); timer = null;
    show(false);
    send(false).then(function (d) {
      if (d && d.ok === false && !gatewayTooOld(d)) {
        icFeedback('Unkey not confirmed: ' + (d.error || '') +
                   '. The radio unkeys by itself in 2 s; check it', true);
      }
      pollStatus();
    });
  }
  btn.addEventListener('pointerdown', function (e) {
    if (!icPttHoldMode()) return;           // toggle mode: the click handles it
    e.preventDefault();
    try { btn.setPointerCapture(e.pointerId); } catch (_) {}
    start();
  });
  btn.addEventListener('pointerup', stop);
  btn.addEventListener('pointercancel', stop);
  btn.addEventListener('lostpointercapture', stop);
  btn.addEventListener('click', function () {
    if (!icPttHoldMode() && !held) icCmd('ptt');
  });
  btn.addEventListener('contextmenu', function (e) {
    if (icPttHoldMode()) e.preventDefault();
  });
  window.addEventListener('blur', stop);
  document.addEventListener('visibilitychange', function () { if (document.hidden) stop(); });

  // Space bar = PTT while held (hold mode only, not while typing in a field).
  function typing() {
    var a = document.activeElement;
    return a && (a.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName));
  }
  document.addEventListener('keydown', function (e) {
    if (e.code !== 'Space' || !icPttHoldMode() || typing()) return;
    e.preventDefault();   // incl. auto-repeats, or the page scrolls while held
    if (!e.repeat) start();
  });
  document.addEventListener('keyup', function (e) {
    if (e.code !== 'Space' || !held) return;
    e.preventDefault();
    stop();
  });
})();
