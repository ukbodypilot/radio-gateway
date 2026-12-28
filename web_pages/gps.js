// Script for gps.html (moved out of the page, 2026-12).
var _map = L.map('gps-map').setView([33.7455, -117.8677], 14);
L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
  attribution: '&copy; OpenStreetMap', maxZoom: 19
}).addTo(_map);

var ACCENT = getComputedStyle(document.documentElement).getPropertyValue('--t-accent').trim() || '#4fd6e6';
var OK     = getComputedStyle(document.documentElement).getPropertyValue('--t-ok').trim()     || '#5dc47a';
var WARN   = getComputedStyle(document.documentElement).getPropertyValue('--t-warn').trim()   || '#e89d3c';
var ERR    = getComputedStyle(document.documentElement).getPropertyValue('--t-err').trim()    || '#e04848';

var _dotIcon = L.divIcon({className: '', html: '<div class="gps-dot"></div>', iconSize: [14, 14], iconAnchor: [7, 7]});
var _marker = L.marker([33.7455, -117.8677], {icon: _dotIcon, zIndexOffset: 1000}).addTo(_map);
var _dopRing = L.circle([33.7455, -117.8677], {radius: 10, color: ACCENT, fillColor: ACCENT, fillOpacity: 0.08, weight: 1.5, dashArray: '6,4'}).addTo(_map);
var _trail = L.polyline([], {color: OK, weight: 2, opacity: 0.6}).addTo(_map);
var _trailPoints = [];
var _lastLat = 0, _lastLon = 0;
var _simMode = false;
var _mapFollowing = true;

_map.on('click', function(e) {
  if (!_simMode) return;
  document.getElementById('sim-lat').value = e.latlng.lat.toFixed(6);
  document.getElementById('sim-lon').value = e.latlng.lng.toFixed(6);
  simSet();
});

_map.on('dragstart', function() { _mapFollowing = false; });

function setModeBtn(text, cls) {
  var btn = document.getElementById('gps-mode-btn');
  btn.textContent = text;
  btn.className = 'gps-mode-btn' + (cls ? ' ' + cls : '');
}

function toggleMode() {
  var newMode = _simMode ? 'serial' : 'simulate';
  setModeBtn('Switching...', 'warn');
  postJson('/gpscmd', {cmd:'switch_mode', mode:newMode})
    .then(function(d){ if (!d.ok) setModeBtn('Error', 'err'); })
    .catch(function(){ setModeBtn('Error', 'err'); });
}

function simSet() {
  postJson('/gpscmd', {
    cmd: 'set_position',
    lat: parseFloat(document.getElementById('sim-lat').value),
    lon: parseFloat(document.getElementById('sim-lon').value),
    alt: parseFloat(document.getElementById('sim-alt').value),
    speed: parseFloat(document.getElementById('sim-speed').value),
    heading: parseFloat(document.getElementById('sim-hdg').value)
  });
}

function setFixBadge(text, cls, showSim) {
  var badge = document.getElementById('gps-fix-badge');
  badge.className = 'gps-fix-badge ' + cls;
  badge.innerHTML = text + (showSim ? ' <span class="sim">(SIM)</span>' : '');
}

function updateGps() {
  fetch('/gpsstatus').then(function(r){return r.json()}).then(function(d) {
    _simMode = d.simulated || false;
    document.getElementById('gps-sim-panel').style.display = _simMode ? '' : 'none';

    if (_simMode) { setModeBtn('SIM', 'sim'); document.getElementById('gps-mode-btn').title = 'Switch to real GPS hardware'; }
    else          { setModeBtn('LIVE', 'live'); document.getElementById('gps-mode-btn').title = 'Switch to simulated GPS'; }

    if (!d.connected) setFixBadge('Disconnected', 'err', false);
    else if (d.fix === 0) setFixBadge('No Fix', 'warn', false);
    else if (d.fix === 1) setFixBadge('GPS Fix', 'ok', _simMode);
    else setFixBadge('DGPS Fix', 'ok', false);

    if (d.fix > 0) {
      document.getElementById('gps-pos').textContent = d.lat.toFixed(6) + ' / ' + d.lon.toFixed(6);
      document.getElementById('gps-alt').textContent = d.alt.toFixed(1);
      document.getElementById('gps-speed').textContent = d.speed.toFixed(1);
      document.getElementById('gps-hdg').textContent = d.heading.toFixed(0);
      document.getElementById('gps-hdop').textContent = d.hdop.toFixed(1);
      document.getElementById('gps-sats').textContent = d.satellites_used;
      document.getElementById('gps-fix-time').textContent = d.last_fix_time || '--';

      var ll = [d.lat, d.lon];
      _marker.setLatLng(ll);
      var dopRadius = Math.max(3, d.hdop * 5);
      _dopRing.setLatLng(ll);
      _dopRing.setRadius(dopRadius);
      var ringClr = dopRadius < 10 ? OK : dopRadius < 25 ? WARN : ERR;
      _dopRing.setStyle({color: ringClr, fillColor: ringClr});

      if (Math.abs(d.lat - _lastLat) > 0.0001 || Math.abs(d.lon - _lastLon) > 0.0001) {
        _trailPoints.push(ll);
        if (_trailPoints.length > 500) _trailPoints.shift();
        _trail.setLatLngs(_trailPoints);
        _lastLat = d.lat;
        _lastLon = d.lon;
      }

      if (_mapFollowing) _map.setView(ll);
    } else {
      ['gps-pos','gps-alt','gps-speed','gps-hdg','gps-hdop','gps-sats','gps-fix-time'].forEach(function(id){
        document.getElementById(id).textContent = id === 'gps-pos' ? '-- / --' : '--';
      });
    }

    var sats = d.satellites || [];
    var ch = '';
    for (var i = 0; i < sats.length; i++) {
      var s = sats[i];
      var pct = Math.min(100, Math.round(s.snr * 100 / 50));
      // 30 dB-Hz and up is a strong signal (the old 35 cut-off painted a
      // perfectly healthy 12-satellite fix entirely amber).
      var cls = s.snr === 0 ? 'mute' : s.snr >= 30 ? '' : s.snr >= 20 ? 'warn' : 'err';
      ch += '<div class="sat-bar">';
      ch += '<span class="sat-prn">PRN ' + s.prn + '</span>';
      ch += '<div class="sat-track"><div class="sat-fill ' + cls + '" style="width:' + pct + '%;"></div></div>';
      ch += '<span class="sat-snr">' + s.snr + '</span>';
      ch += '</div>';
    }
    if (!ch) ch = '<span class="gps-label">No satellites in view</span>';
    document.getElementById('gps-sat-chart').innerHTML = ch;
    drawSky(sats);

  }).catch(function(){});
}

setInterval(updateGps, 2000);
updateGps();

var _recenterBtn = L.control({position: 'topright'});
_recenterBtn.onAdd = function() {
  var d = L.DomUtil.create('div', 'leaflet-bar');
  d.innerHTML = '<a href="#" class="gps-recenter" title="Re-center">&#8982;</a>';
  d.onclick = function(e) { e.preventDefault(); e.stopPropagation(); _mapFollowing = true; return false; };
  return d;
};
_recenterBtn.addTo(_map);

// ── Sky plot ────────────────────────────────────────────────────────────────
// Polar view of the sky: bearing clockwise from north, elevation from the
// rim (horizon, 0°) to the centre (overhead, 90°). Signal strength is the
// dot colour AND the tooltip/legend text.
var _skySats = [];
function drawSky(sats) {
  var svg = document.getElementById('gps-sky'); if (!svg) return;
  var R = 90, h = '<circle class="rim" r="' + R + '"/><circle class="ring" r="' + (R * 2 / 3) + '"/><circle class="ring" r="' + (R / 3) + '"/>'
        + '<line class="axis" x1="-' + R + '" x2="' + R + '" y1="0" y2="0"/><line class="axis" y1="-' + R + '" y2="' + R + '" x1="0" x2="0"/>'
        + '<text y="-' + (R + 10) + '">N</text><text x="' + (R + 10) + '">E</text><text y="' + (R + 10) + '">S</text><text x="-' + (R + 10) + '">W</text>'
        + '<text x="4" y="-' + (R * 2 / 3 + 6) + '" style="text-anchor:start;font-size:7px">30\u00b0</text>'
        + '<text x="4" y="-' + (R / 3 + 6) + '" style="text-anchor:start;font-size:7px">60\u00b0</text>';
  _skySats = [];
  // Weak signals first so strong ones draw on top where dots overlap.
  sats.slice().sort(function(a, b) { return a.snr - b.snr; }).forEach(function(s) {
    if (s.elevation == null || s.azimuth == null) return;
    var r = (90 - Math.max(0, Math.min(90, s.elevation))) / 90 * R, a = s.azimuth * Math.PI / 180;
    var x = r * Math.sin(a), y = -r * Math.cos(a);
    var cls = s.snr === 0 ? 'mute' : s.snr >= 30 ? 'ok' : s.snr >= 20 ? 'warn' : 'err';
    h += '<circle class="sat ' + cls + '" data-i="' + _skySats.length + '" cx="' + x.toFixed(1) + '" cy="' + y.toFixed(1) + '" r="5.5"/>'
       + '<text class="prn" x="' + x.toFixed(1) + '" y="' + (y - 10).toFixed(1) + '">' + s.prn + '</text>';
    _skySats.push({s: s, word: {ok: 'strong', warn: 'fair', err: 'weak', mute: 'not tracked'}[cls]});
  });
  svg.innerHTML = h;
  if (svg._bound) return;
  svg._bound = true;
  svg.addEventListener('pointermove', function(e) {
    var i = e.target.getAttribute && e.target.getAttribute('data-i');
    if (i == null) { RGC.tip.hide(); return; }
    var o = _skySats[+i], rc = e.target.getBoundingClientRect();
    RGC.tip.show('<b>PRN ' + o.s.prn + ' \u00b7 ' + o.s.snr + ' dB-Hz (' + o.word + ')</b><span>bearing ' + o.s.azimuth + '\u00b0, elevation ' + o.s.elevation + '\u00b0</span>',
                 rc.left + rc.width / 2, rc.top);
  });
  svg.addEventListener('pointerleave', RGC.tip.hide);
}
