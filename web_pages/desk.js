// Script for desk.html (moved out of the page, 2026-12).
var S = null, _drawn = '', _open = null, _showOff = false, _busy = false, _dragging = false, _toastTimer = null;
var _mix = localStorage.getItem('rg.desk.mix') === '1';
var FILTERS = {hpf: 'High-pass', lpf: 'Low-pass', dfn: 'Denoise', agc: 'Auto level', comp: 'Compressor'};
var PRESETS = ['Raw', 'Light', 'Clean'];
function $(id) { return document.getElementById(id); }
function esc(t) {
  return String(t === null || t === undefined ? '' : t).replace(/[&<>"']/g, function(c) { return '&#' + c.charCodeAt(0) + ';'; });
}

// ── server ───────────────────────────────────────────────────────────────
function load() {
  return getJson('/desk/state').then(function(d) { if (d.radios) { S = d; draw(); } });
}
// One change at a time: each is worked out from the state the last one left.
function send(url, body) {
  if (_busy) return Promise.resolve({ok: false});
  _busy = true; document.body.style.cursor = 'progress';
  return postJson(url, body).catch(function() { return {ok: false, error: 'No answer from the gateway'}; })
    .then(function(d) {
      if (!d.ok) toast(d.error || 'That did not work', false, true);
      else if (d.warning) toast(d.warning, false, true);
      else if (d.label) toast(d.label, d.undo);
      return load().catch(function() {}).then(function() { return d; });
    }).then(function(d) { _busy = false; document.body.style.cursor = ''; return d; });
}
function desk(body) { return send('/desk/cmd', body); }
function toast(text, undo, bad) {
  var t = $('toast');
  t.firstElementChild.textContent = text;
  t.lastElementChild.hidden = !undo;
  t.className = bad ? 'bad' : '';
  t.hidden = false;
  clearTimeout(_toastTimer);
  _toastTimer = setTimeout(function() { t.hidden = true; }, bad ? 12000 : 6000);
}

// ── the header's PCM player (this page runs inside the shell) ────────────
function shell() { try { return parent !== window && parent.startWS ? parent : null; } catch (e) { return null; } }
function hearIt() {
  var sh = shell();
  if (!sh) return;
  sh.clearPcmTaps();             // a header tap would hide every other source
  if (!sh._wsPlaying) sh.startWS();
}

// ── drawing ──────────────────────────────────────────────────────────────
function key(action, label, on, cls, attrs) {
  return '<button class="rb ' + (cls || '') + '" data-a="' + esc(action) + '" aria-pressed="' + !!on + '" ' + (attrs || '') + '>' + esc(label) + '</button>';
}
function lane(id, cls) { return '<i class="' + cls + '" data-v="' + esc(id) + '"></i><u class="' + cls + '"></u>'; }
function radioRow(r) {
  var dead = r.mixed_on ? 'disabled' : '', id = r.id;
  var h = '<div class="row' + (r.online ? '' : ' off') + '"><div class="name"><b>' + esc(r.name) + '</b>' +
    (r.freq ? '<span class="f">' + esc(r.freq) + '</span>' : '') + '<span>' + esc([r.mode, r.note].filter(Boolean).join(' ')) + '</span></div>' +
    '<div class="lv" role="img" aria-label="' + esc(r.name) + ' level">' + lane(id, '') +
    (S.targets.some(function(x) { return x.sink === id + '_tx'; }) ? lane(id + '_tx', 'tx') : '') + '</div>' +
    key('listen|' + id, r.listen ? 'Listening' : 'Listen', r.listen, 'rx', dead);
  h += '<div class="keys goes">' + key('record|' + id, 'Record', r.record, '', dead) + S.outputs.filter(function(o) { return o.enabled || r.sinks.indexOf(o.id) >= 0; }).map(function(o) {
    var on = r.sinks.indexOf(o.id) >= 0;
    return key('sink|' + id + '|' + o.id, o.name, on, '', dead ||
      (!on && o.from ? 'title="Moves it here from ' + esc(o.from) + '"' : ''));
  }).join('') + '</div>';
  h += '<div class="keys snd">' + PRESETS.map(function(p) { return key('sound|' + id + '|' + p, p, r.sound === p, '', dead); }).join('') +
    '<button class="rb" data-a="more|' + esc(id) + '" aria-expanded="' + (_open === id) + '">' + (r.sound === 'Custom' ? 'Custom' : 'More') + '</button></div>';
  if (_open === id)
    h += '<div class="more"><label>Volume <input type="range" min="0" max="300" value="' + r.gain + '" data-g="' + esc(id) + '"><output>' + r.gain + '%</output></label><div class="keys">' +
      Object.keys(FILTERS).map(function(f) { return key('filter|' + id + '|' + f, FILTERS[f], r.filters.indexOf(f) >= 0, '', dead); }).join('') + '</div>' +
      key('mute|' + id, r.muted ? 'Muted' : 'Mute', r.muted) + '</div>';
  if (r.muted && _open !== id) h += '<div class="told bad">Muted, so nothing from it is heard, recorded or sent. ' + key('mute|' + id, 'Unmute') + '</div>';
  if (r.bus_muted) h += '<div class="told bad">Its bus is muted. ' + key('busmute|' + r.bus, 'Unmute') + '</div>';
  if (r.mixed_on) h += '<div class="told">Mixed with other sources on the bus "' + esc(r.mixed_on) + '", so its keys are off here. Change it in the <a href="/routing">Routing editor</a>.</div>';
  if (r.relays.length) h += '<div class="told bad">Relayed on air through ' + esc(r.relays.join(', ')) + '. Change it in the <a href="/routing">Routing editor</a>.</div>';
  if (r.also.length) h += '<div class="told">Also goes to ' + esc(r.also.join(', ')) + '</div>';
  return h + '</div>';
}
function talkerRow(t) {
  return '<div class="row talk"><div class="name"><b>' + esc(t.name) + '</b><span>' + esc(t.muted ? 'Muted in the Routing editor' : t.sub) + '</span></div><div class="keys">' +
    key('air|' + t.id + '|', 'Off', !t.targets.length) + S.targets.map(function(x) {
      var on = t.targets.indexOf(x.sink) >= 0;
      return key('air|' + t.id + '|' + x.sink, x.name, on, 'tx', !x.online && !on ? 'disabled title="Radio off"' : '');
    }).join('') + '</div>' + (t.split ? '<div class="told">Its sources go to different radios. Picking one brings them together.</div>' : '') + '</div>';
}
function draw() {
  var playing = !shell() || shell()._wsPlaying;
  $('sound').hidden = playing || !S || !S.radios.some(function(r) { return r.listen; });
  var now = JSON.stringify([S, _open, _showOff, _mix]);
  if (!S || now === _drawn || _dragging) return;
  _drawn = now;
  var a = document.activeElement, focus = a && a.dataset && (a.dataset.a ? '[data-a="' : '[data-g="') + CSS.escape(a.dataset.a || a.dataset.g || '') + '"]';
  $('scene-name').textContent = S.scene ? S.scene + (S.scene_changed ? ', changed' : '') : 'Scenes';
  $('undo').disabled = !S.undo;
  $('undo').title = S.undo || '';
  $('scenes').innerHTML = S.scenes.map(function(n) { return key('scene|' + n, n, n === S.scene); }).join('') +
    (S.scene ? (S.scene_changed ? key('scene-keep', 'Keep changes in ' + S.scene) : '') + '<button class="rb" data-a="scene-delete">Delete scene</button>' : '') ||
    '<span class="dim">Set things up as you like them, then save that as a scene. One key brings it all back later.</span>';
  $('mode').innerHTML = key('mode|0', 'Listen to one', !_mix) + key('mode|1', 'Mix several', _mix);
  var off = S.radios.filter(function(r) { return !r.online; });
  $('radios').innerHTML = S.radios.filter(function(r) { return r.online || _showOff; }).map(radioRow).join('') || '<p class="dim">No radio is connected.</p>';
  findMeters();
  $('offs').hidden = !off.length;
  $('offs').textContent = (_showOff ? 'Hide ' : 'Show ') + off.length + (off.length === 1 ? ' radio that is off' : ' radios that are off');
  $('talkers').innerHTML = S.talkers.map(talkerRow).join('') + (S.targets.length ?
    '<div class="row talk"><div class="name"><b>Transmit mute</b><span>Lit means it can\'t transmit</span></div><div class="keys">' +
    S.targets.map(function(x) { return key('txmute|' + x.sink, x.name, x.muted); }).join('') + '</div></div>' : '');
  $('wires').innerHTML = S.wires.map(function(w) { return '<li>' + esc(w.from.join(' + ')) + '<b>&rarr;</b>' + esc(w.to.join(', ')) + '</li>'; }).join('') || '<li class="dim">Nothing connected</li>';
  var f = focus && document.querySelector(focus);
  if (f) f.focus({preventScroll: true});
}

// ── meters ───────────────────────────────────────────────────────────────
// Same motion as the level strip in shell.html: a poll only sets the target, every frame moves the bar toward it
// (quick up, slow down), and a tick holds the peak. Levels are kept by id, so redrawing the rows doesn't drop them.
var _lv = {}, _meters = [];
function findMeters() {
  _meters = [].map.call(document.querySelectorAll('[data-v]'), function(bar) {
    var id = bar.dataset.v;
    return {bar: bar, tick: bar.nextElementSibling, l: _lv[id] || (_lv[id] = {to: 0, v: 0, peak: 0, at: 0})};
  });
  _meters.forEach(paint);
}
function paint(m) {
  var l = m.l, show = l.peak > 2 && l.peak - l.v > 1.5;
  m.bar.style.clipPath = 'inset(0 ' + (100 - l.v) + '% 0 0)';
  m.tick.style.opacity = show ? '0.85' : '0';
  if (show) m.tick.style.left = l.peak + '%';
}
function frame() {
  var now = performance.now();
  _meters.forEach(function(m) {
    var l = m.l, gap = l.to - l.v;
    l.v = Math.abs(gap) < 0.05 ? l.to : l.v + gap * (gap > 0 ? 0.55 : 0.07);
    if (l.v >= l.peak) { l.peak = l.v; l.at = now; }
    else if (now - l.at > 1500) l.peak = Math.max(l.v, l.peak - 0.8);
    paint(m);
  });
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);

// ── keys ─────────────────────────────────────────────────────────────────
function radio(id) { return S.radios.filter(function(r) { return r.id === id; })[0]; }
document.addEventListener('click', function(e) {
  var b = e.target.closest('[data-a]');
  if (!b) return;
  var p = b.dataset.a.split('|'), a = p[0], id = p[1], v = p[2], r = S && radio(id);
  if (a === 'play') { hearIt(); setTimeout(draw, 800); }
  else if (a === 'offs') { _showOff = !_showOff; draw(); }
  else if (a === 'more') { _open = _open === id ? null : id; draw(); }
  else if (a === 'mode') {
    _mix = id === '1';
    localStorage.setItem('rg.desk.mix', _mix ? '1' : '0');
    var on = S.radios.filter(function(x) { return x.listen && !x.mixed_on; });
    if (!_mix && on.length > 1) desk({cmd: 'listen', radio: on[0].id, on: true, only: true}); else draw();
  }
  else if (a === 'listen') {
    if (!r.listen) hearIt();       // in the click, or the browser blocks sound
    desk({cmd: 'listen', radio: id, on: !r.listen, only: !_mix});
  }
  else if (a === 'record') desk({cmd: 'record', radio: id, on: !r.record});
  else if (a === 'sink') desk({cmd: 'sink', radio: id, sink: v, on: r.sinks.indexOf(v) < 0});
  else if (a === 'sound') desk({cmd: 'sound', radio: id, preset: v});
  else if (a === 'filter') desk({cmd: 'filter', radio: id, filter: v, on: r.filters.indexOf(v) < 0});
  else if (a === 'air') desk({cmd: 'air', talker: id, sink: v || null});
  else if (a === 'mute' || a === 'txmute') send('/routing/cmd', {cmd: 'mute', id: id});
  else if (a === 'busmute') send('/routing/cmd', {cmd: 'bus_mute', bus: id});
  else if (a === 'undo') desk({cmd: 'undo'});
  else if (a === 'scene') desk({cmd: 'scene', name: p.slice(1).join('|')});
  else if (a === 'scene-keep') desk({cmd: 'scene_save', name: S.scene});
  else if (a === 'scene-delete') { if (confirm('Delete the scene "' + S.scene + '"? What the radios do now stays as it is.')) desk({cmd: 'scene_delete', name: S.scene}); }
  else if (a === 'scene-new') {
    var n = (prompt('Name for this scene:') || '').trim();
    if (n && (S.scenes.indexOf(n) < 0 || confirm('Replace the scene "' + n + '"?'))) desk({cmd: 'scene_save', name: n});
  }
});
document.addEventListener('input', function(e) {
  if (!e.target.dataset.g) return;
  _dragging = true;
  e.target.nextElementSibling.textContent = e.target.value + '%';
});
document.addEventListener('change', function(e) {
  if (!e.target.dataset.g) return;
  _dragging = false;
  send('/routing/cmd', {cmd: 'gain', id: e.target.dataset.g, value: +e.target.value});
});

createPoller('/desk/state', 1000, function(d) { if (!_busy && d.radios) { S = d; draw(); } });
// The shell shares each reading its own strip uses, so both move together. Poll only when it doesn't (page open by itself).
var _sharedAt = 0;
function setLevels(d) { for (var id in _lv) _lv[id].to = Math.min(Math.max(d[id] || 0, 0), 100); }
window.addEventListener('message', function(e) {
  if (e.origin !== location.origin || !e.data || e.data.type !== 'rg-levels') return;
  _sharedAt = Date.now();
  setLevels(e.data.levels);
});
createPoller('/routing/levels', 200, setLevels, {skip: function() { return Date.now() - _sharedAt < 2000; }});
