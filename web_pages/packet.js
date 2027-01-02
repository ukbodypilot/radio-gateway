// Script for packet.html (moved out of the page, 2026-12).
// ── Tab switching ──
function switchTab(name) {
  document.querySelectorAll('.pkt-tab').forEach(function(t) { t.classList.remove('active'); });
  document.querySelectorAll('.pkt-panel').forEach(function(p) { p.classList.remove('active'); });
  document.getElementById('tab-' + name).classList.add('active');
  document.querySelector('.pkt-tab[onclick*="' + name + '"]').classList.add('active');
  if (name === 'aprs') {
    if (!window._aprsMapInit) initAprsMap();
    else if (_aprsMap) setTimeout(function() { _aprsMap.invalidateSize(); }, 100);
  } else if (name === 'winlink') {
    // Populate the connect dropdown if it's still on the "Loading…" placeholder.
    // Was previously only reached when the APRS tab initialised the map; users
    // who jumped straight to Winlink saw an empty dropdown forever.
    var sel = document.getElementById('wl-gateway');
    if (sel && sel.options.length <= 1 && (!sel.options[0] || !sel.options[0].value)) {
      loadWinlinkGateways();
    }
  }
}

// ── API helpers ──
function pktPost(endpoint, data) {
  return fetch('/packet/' + endpoint, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(data || {})
  }).then(function(r) { return r.json(); }).catch(function() { return {}; });
}
function pktGet(endpoint) {
  return fetch('/packet/' + endpoint).then(function(r) {
    if (!r.ok) console.error('[pktGet] HTTP ' + r.status + ' for /packet/' + endpoint);
    return r.json();
  }).catch(function(e) { console.error('[pktGet] fetch error for /packet/' + endpoint + ':', e); return {}; });
}

// ── Mode control ──
function setMode(mode) {
  pktPost('mode', {mode: mode}).then(function(d) {
    if (d.error) alert('Error: ' + d.error);
    pollStatus();
  });
}

// ── Force audio mode ──
function forceAudio() {
  pktPost('force_audio', {}).then(function(d) {
    if (d.error) alert('Error: ' + d.error);
    pollStatus();
  });
}

// ── Packet radio endpoint selection ──
function setEndpoint(name) {
  pktPost('setendpoint', {name: name || ''}).then(function(d) {
    if (d.error) alert('Error: ' + d.error);
    pollStatus();
  });
}

function syncEndpointDropdown(s) {
  var sel = document.getElementById('st-ep-select');
  if (!sel) return;
  var available = s.endpoints_available || [];
  var pref = s.endpoint_pref || '';
  // Build option set: "" (auto) + each available name
  var want = [''].concat(available);
  // Only redraw if option set changed (preserves focus)
  var have = Array.prototype.map.call(sel.options, function(o){ return o.value; });
  var same = (want.length === have.length) && want.every(function(v,i){ return v === have[i]; });
  if (!same) {
    sel.innerHTML = '';
    want.forEach(function(name) {
      var opt = document.createElement('option');
      opt.value = name;
      opt.textContent = name === '' ? '(auto-select)' : name;
      sel.appendChild(opt);
    });
  }
  if (sel.value !== pref) sel.value = pref;
}

// ── Direwolf log toggle ──
var _dwLogVisible = true;
function toggleDwLog() {
  _dwLogVisible = !_dwLogVisible;
  document.getElementById('dw-log-card').style.display = _dwLogVisible ? '' : 'none';
  document.getElementById('dw-log-show').style.display = _dwLogVisible ? 'none' : '';
}

// ── Status polling ──
function pollStatus() {
  pktGet('status').then(function(s) {
    if (!s.mode) return;
    document.getElementById('st-mode').textContent = s.mode;
    document.getElementById('st-mode').className = 'pkt-val ' + (s.mode === 'idle' ? 'yellow' : 'cyan');
    document.getElementById('st-call').textContent = s.callsign || '—';
    document.getElementById('st-modem').textContent = (s.modem || 1200) + ' bps';

    // State machine surfacing. Shows the row only when phase ≠ steady so
    // operators see what's happening during transitions or when something
    // has gone wrong, but the panel stays uncluttered in normal operation.
    var sm = s.state || {};
    var smRow = document.getElementById('st-sm-row');
    if (sm.phase && sm.phase !== 'steady') {
      smRow.style.display = '';
      var phaseEl = document.getElementById('st-sm-phase');
      phaseEl.textContent = sm.phase;
      phaseEl.className = 'pkt-val ' + (
        sm.phase === 'error'   ? 'red'    :
        sm.phase === 'starting' ? 'yellow' :
        sm.phase === 'stopping' ? 'yellow' : 'cyan'
      );
      var stepWrap = document.getElementById('st-sm-step-wrap');
      if (sm.step) {
        stepWrap.style.display = '';
        document.getElementById('st-sm-step').textContent = sm.step;
      } else {
        stepWrap.style.display = 'none';
      }
      var errWrap = document.getElementById('st-sm-error-wrap');
      if (sm.last_error) {
        errWrap.style.display = '';
        document.getElementById('st-sm-error').textContent = sm.last_error;
      } else {
        errWrap.style.display = 'none';
      }
      var ageWrap = document.getElementById('st-sm-age-wrap');
      ageWrap.style.display = '';
      document.getElementById('st-sm-age').textContent = (sm.phase_age_secs || 0) + 's';
    } else {
      smRow.style.display = 'none';
    }

    // Direwolf health — for AIOC endpoints this is the gateway-side TNC;
    // for local-TNC endpoints (IC-7100) it lives on the endpoint, so fall
    // back to the endpoint's direwolf_running so the top line still tracks
    // the actual TNC the session depends on.
    var dwUp;
    if (s.endpoint && s.endpoint.local_tnc) {
      dwUp = !!s.endpoint.direwolf_running;
    } else {
      dwUp = !!s.direwolf_running;
    }
    document.getElementById('st-dw').textContent = dwUp ? 'running' : 'stopped';
    document.getElementById('st-dw').className = 'pkt-val ' + (dwUp ? 'green' : 'red');
    document.getElementById('st-kiss').textContent = s.kiss_connected ? 'yes' : 'no';
    document.getElementById('st-kiss').className = 'pkt-val ' + (s.kiss_connected ? 'green' : 'red');
    document.getElementById('st-pkts').textContent = s.packet_count || 0;
    document.getElementById('st-stns').textContent = s.station_count || 0;
    document.getElementById('st-positioned').textContent = s.positioned_count || 0;

    // Audio level bars
    var rxLvl = s.rx_audio_level || 0;
    if (window.RG && RG.vu) RG.vu.set(document.getElementById('st-rx-bar').parentElement, Math.min(100, rxLvl));
    document.getElementById('st-rx-level').textContent = rxLvl;
    var dwLvl = s.dw_audio_level || 0;
    if (window.RG && RG.vu) RG.vu.set(document.getElementById('st-dw-bar2').parentElement, Math.min(100, dwLvl));
    document.getElementById('st-dw-level').textContent = dwLvl || '—';

    // Direwolf log tail
    if (s.log_tail && _dwLogVisible) {
      var logEl = document.getElementById('dw-log');
      logEl.textContent = s.log_tail.join('\n');
      logEl.scrollTop = logEl.scrollHeight;
    }

    // Mode buttons
    ['aprs','winlink','bbs'].forEach(function(m) {
      var btn = document.getElementById('btn-' + m);
      if (btn) {
        btn.className = 'pkt-btn' + (s.mode === m ? ' active' : '');
      }
    });

    // Endpoint dropdown (available packet-capable endpoints + current selection)
    syncEndpointDropdown(s);

    // Endpoint status
    var ep = s.endpoint || {};
    document.getElementById('st-ep-name').textContent = s.endpoint_active || ep.endpoint_name || '—';
    document.getElementById('st-ep-name').className = 'pkt-val ' + (ep.connected ? 'green' : (s.endpoint_active ? 'yellow' : 'red'));
    var epMode = ep.endpoint_mode || 'unknown';
    document.getElementById('st-ep-mode').textContent = epMode;
    document.getElementById('st-ep-mode').className = 'pkt-val ' + (epMode === 'audio' ? 'green' : epMode === 'data' ? 'yellow' : 'red');
    document.getElementById('st-ep-dw').textContent = ep.direwolf_running ? 'running' : 'stopped';
    document.getElementById('st-ep-dw').className = 'pkt-val ' + (ep.direwolf_running ? 'yellow' : 'green');
    var aIO = (ep.audio_input ? 'IN' : '--') + '/' + (ep.audio_output ? 'OUT' : '--');
    document.getElementById('st-ep-audio').textContent = aIO;
    document.getElementById('st-ep-audio').className = 'pkt-val ' + (ep.audio_input && ep.audio_output ? 'green' : 'red');
    // PTT row: AIOC reports hid_connected (CM108 hidraw); IC-7100 routes
    // PTT through the on-endpoint rigctld shim, so show its listening
    // state instead and label it accordingly.
    var pttLabel = document.getElementById('st-ep-ptt-label');
    var pttVal   = document.getElementById('st-ep-ptt');
    if (ep.local_tnc) {
      pttLabel.textContent = 'PTT:';
      var pttOk = !!ep.rigctld_listening;
      pttVal.textContent = pttOk ? 'rigctld (CI-V)' : 'rigctld down';
      pttVal.className = 'pkt-val ' + (pttOk ? 'green' : 'red');
    } else {
      pttLabel.textContent = 'PTT HID:';
      pttVal.textContent = ep.hid_connected ? 'yes' : 'no';
      pttVal.className = 'pkt-val ' + (ep.hid_connected ? 'green' : 'red');
    }
    // Rigctld stats row — only for local-TNC endpoints
    var rcWrap = document.getElementById('st-ep-rigctld-wrap');
    var rcEl   = document.getElementById('st-ep-rigctld');
    if (ep.local_tnc) {
      rcWrap.style.display = '';
      var st_ = ep.rigctld_stats || {};
      var conn = st_.connects || 0;
      var pttN = st_.ptt_set || 0;
      var unk  = st_.unknown || 0;
      var err  = st_.errors || 0;
      var blk  = st_.blocked || 0;  // key-ups refused by the antenna interlock
      rcEl.textContent = 'conn=' + conn + ' ptt=' + pttN +
                        (blk ? ' blocked=' + blk : '') +
                        (unk ? ' unk=' + unk : '') +
                        (err ? ' err=' + err : '');
      rcEl.className = 'pkt-val ' + (err || unk || blk ? 'yellow' : 'cyan');
    } else {
      rcWrap.style.display = 'none';
    }
    // Mismatch warning: gateway idle but endpoint still in data mode.
    // For local-TNC endpoints the endpoint owns direwolf, so the warning
    // text "Direwolf holding AIOC" doesn't apply — message is generalised
    // in the markup ("endpoint still in data mode"), already fine.
    var mismatch = s.mode === 'idle' && ep.connected && epMode === 'data';
    document.getElementById('ep-mismatch').style.display = mismatch ? 'flex' : 'none';

    // Winlink status + button state
    var wlSt = document.getElementById('wl-status');
    var wlBtn = document.getElementById('wl-connect-btn');
    if (wlSt) {
      if (s.mode === 'winlink') {
        wlSt.textContent = s.pat_running ? 'ready — press Connect & Sync' : 'starting Direwolf...';
      } else {
        wlSt.textContent = 'will auto-switch to winlink mode on connect';
      }
    }
    if (wlBtn && !wlBtn._userDisabled) wlBtn.disabled = false;

    // BBS status
    document.getElementById('bbs-status').textContent = s.bbs_connected ? 'connected to ' + s.bbs_callsign : 'disconnected';
    document.getElementById('bbs-status').className = 'pkt-val ' + (s.bbs_connected ? 'green' : 'red');
  });
}

// ── Packet log polling ──
var _lastPktCount = 0;
function pollPackets() {
  pktGet('packets').then(function(d) {
    var packets = d.packets || [];
    if (packets.length === _lastPktCount) return;
    _lastPktCount = packets.length;
    var log = document.getElementById('pkt-log');
    var html = '';
    for (var i = packets.length - 1; i >= Math.max(0, packets.length - 100); i--) {
      var p = packets[i];
      var t = new Date(p.time * 1000);
      var ts = t.toLocaleTimeString();
      html += '<div><span class="pkt-log-time">' + ts + '</span> <span class="pkt-log-src">' + esc(p.src) + '</span>&gt;' + esc(p.dst) + ': ' + esc(p.info) + '</div>';
    }
    log.innerHTML = html;
  });
}

// ── APRS Symbol Map ──
// Maps APRS symbol chars to emoji/text labels for map display
var _aprsSymbols = {
  // Primary table (/)
  '/!': {icon: '!', label: 'Police'},
  '/"': {icon: '"', label: 'Reserved'},
  '/#': {icon: '#', label: 'Digi'},
  '/$': {icon: '$', label: 'Phone'},
  '/%': {icon: '%', label: 'DX Cluster'},
  '/&': {icon: '&', label: 'HF Gateway'},
  "/\\'": {icon: "'", label: 'Aircraft'},
  '/(': {icon: '(', label: 'Cloudy'},
  '/)': {icon: ')', label: 'Firenet'},
  '/*': {icon: '*', label: 'Snow'},
  '/+': {icon: '+', label: 'Church'},
  '/,': {icon: ',', label: 'Girl Scouts'},
  '/-': {icon: '-', label: 'House QTH'},
  '/.': {icon: '.', label: 'X'},
  '//': {icon: '/', label: 'Dot'},
  '/0': {icon: '0', label: 'Circle'},
  '/1': {icon: '1', label: 'Circle'},
  '/2': {icon: '2', label: 'Circle'},
  '/3': {icon: '3', label: 'Circle'},
  '/4': {icon: '4', label: 'Circle'},
  '/5': {icon: '5', label: 'Circle'},
  '/6': {icon: '6', label: 'Circle'},
  '/7': {icon: '7', label: 'Circle'},
  '/8': {icon: '8', label: 'Circle'},
  '/9': {icon: '9', label: 'Circle'},
  '/>': {icon: '>', label: 'Car'},
  '/?': {icon: '?', label: 'Server'},
  '/R': {icon: 'R', label: 'Rec Vehicle'},
  '/T': {icon: 'T', label: 'SSTV'},
  '/U': {icon: 'U', label: 'Bus'},
  '/W': {icon: 'W', label: 'NWS Site'},
  '/Y': {icon: 'Y', label: 'Yacht'},
  '/[': {icon: '[', label: 'Runner'},
  '/_': {icon: '_', label: 'WX Station'},
  '/a': {icon: 'a', label: 'Ambulance'},
  '/b': {icon: 'b', label: 'Bike'},
  '/e': {icon: 'e', label: 'Horse'},
  '/f': {icon: 'f', label: 'Fire Truck'},
  '/j': {icon: 'j', label: 'Jeep'},
  '/k': {icon: 'k', label: 'Truck'},
  '/p': {icon: 'p', label: 'Rover Dog'},
  '/s': {icon: 's', label: 'Ship'},
  '/u': {icon: 'u', label: 'Truck 18'},
  '/v': {icon: 'v', label: 'Van'},
  '/y': {icon: 'y', label: 'House Yagi'},
};
// Emoji map for common symbol chars (best-effort visual)
var _symbolEmoji = {
  '>': '\u{1F697}',  // car
  'k': '\u{1F69A}',  // truck
  'b': '\u{1F6B2}',  // bike
  'a': '\u{1F691}',  // ambulance
  'f': '\u{1F692}',  // fire truck
  'U': '\u{1F68C}',  // bus
  's': '\u{26F5}',   // ship
  'Y': '\u{26F5}',   // yacht
  '_': '\u{1F327}',  // weather
  '#': '\u{1F4E1}',  // digi/antenna
  '&': '\u{1F4E1}',  // gateway
  '-': '\u{1F3E0}',  // house
  'y': '\u{1F3E0}',  // house yagi
  '[': '\u{1F3C3}',  // runner
  'R': '\u{1F6F6}',  // RV
  'j': '\u{1F699}',  // jeep
  'v': '\u{1F690}',  // van
  'p': '\u{1F415}',  // dog/rover
  '!': '\u{1F6A8}',  // police
  'e': '\u{1F40E}',  // horse
};

function aprsIcon(symbolStr) {
  // symbolStr is 2-char: table+symbol (e.g. "/k" = truck)
  if (!symbolStr || symbolStr.length < 2) return {emoji: '\u{1F4CD}', label: '?'};  // pin
  var sym = symbolStr.charAt(1);
  var emoji = _symbolEmoji[sym] || '\u{1F4CD}';
  var info = _aprsSymbols['/' + sym] || _aprsSymbols[symbolStr] || {label: sym};
  return {emoji: emoji, label: info.label || sym};
}

function aprsMarkerIcon(symbolStr) {
  var si = aprsIcon(symbolStr);
  return L.divIcon({
    html: '<div class="aprs-sym-marker">' + si.emoji + '</div>',
    iconSize: [24, 24],
    iconAnchor: [12, 12],
    popupAnchor: [0, -12],
    className: ''
  });
}

// ── APRS Map ──
var _aprsMap, _aprsMarkers = {};
var _aprsPathLines = [];  // active relay path polylines
var _aprsStationData = {};  // cached station data for path drawing
window._aprsMapInit = false;

// Leaflet can't resolve CSS vars — read tokens once at module load.
var _cssRoot = getComputedStyle(document.documentElement);
function _cssc(name, fallback) { return (_cssRoot.getPropertyValue(name) || '').trim() || fallback; }
var C_WARN = _cssc('--t-warn', '#e89d3c');
var C_ERR  = _cssc('--t-err',  '#e04848');

var _wlGwMarkers = [];
function initAprsMap() {
  if (window._aprsMapInit) return;
  window._aprsMapInit = true;
  _aprsMap = L.map('aprs-map').setView([33.75, -117.87], 10);
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
  // OpenStreetMap refuses tiles without a Referer, and our pages send none to other sites.
  referrerPolicy: 'strict-origin-when-cross-origin',
    maxZoom: 18,
    attribution: '&copy; OpenStreetMap'
  }).addTo(_aprsMap);
  _aprsMap.on('click', clearPathLines);
  setTimeout(function() {
    _aprsMap.invalidateSize();
    loadWinlinkGateways();
  }, 500);
}
function loadWinlinkGateways() {
  console.log('[WL-GW] Loading gateways, map=' + !!_aprsMap);
  pktGet('winlink/gateways').then(function(d) {
    console.log('[WL-GW] Got response:', JSON.stringify(d).substring(0, 200));
    if (!d.ok || !d.gateways) return;

    // Populate the connect-dropdown. The list is already sorted by distance
    // ascending on the server. The data-freq attribute carries the freq we
    // ship back to /packet/winlink/connect for auto-tune. Skipping gateways
    // without a parsable freq leaves them out of the dropdown but still on
    // the map — operators can dial them in manually if they want them.
    var sel = document.getElementById('wl-gateway');
    if (sel) {
      sel.innerHTML = '';
      d.gateways.forEach(function(g) {
        var freqNum = parseFloat(g.freq);
        var opt = document.createElement('option');
        opt.value = g.callsign || '';
        if (!isNaN(freqNum)) opt.dataset.freq = freqNum;
        opt.textContent = (g.callsign || '?')
          + ' (' + (g.freq || '?') + ')'
          + ' ' + (g.dist_km != null ? g.dist_km + 'km' : '');
        sel.appendChild(opt);
      });
      if (!sel.options.length) {
        var placeholder = document.createElement('option');
        placeholder.value = '';
        placeholder.textContent = 'No gateways within range';
        sel.appendChild(placeholder);
      }
    }

    if (!_aprsMap) return;
    // Clear old markers
    _wlGwMarkers.forEach(function(m) { _aprsMap.removeLayer(m); });
    _wlGwMarkers = [];
    d.gateways.forEach(function(gw) {
      var icon = L.divIcon({
        className: '',
        html: '<div class="aprs-gw-label">' + esc(gw.callsign) + '</div>',
        iconAnchor: [12, 12]
      });
      var active = gw.hours_since >= 0 ? (gw.hours_since < 1 ? '<span class="pop-live">Active now</span>' : esc(gw.hours_since) + 'h ago') : '?';
      var popup = '<div class="aprs-popup">'
        + '<b class="pop-call">' + esc(gw.callsign) + '</b><br>'
        + '<b>Freq:</b> ' + esc(gw.freq) + ' MHz &nbsp; <b>Baud:</b> ' + esc(gw.modem) + '<br>'
        + '<b>Distance:</b> ' + esc(gw.dist_km) + ' km &nbsp; <b>Range:</b> ' + esc(gw.range_mi || '?') + ' mi<br>'
        + '<b>Grid:</b> ' + esc(gw.grid) + ' &nbsp; <b>Antenna:</b> ' + esc(gw.antenna || '?') + '<br>'
        + '<b>Last active:</b> ' + active + '<br>'
        + '<b>Hours:</b> ' + esc(gw.hours || '24/7')
        + '</div>';
      var m = L.marker([gw.lat, gw.lon], {icon: icon})
        .bindPopup(popup)
        .addTo(_aprsMap);
      _wlGwMarkers.push(m);
    });
  });
}

function clearPathLines() {
  for (var i = 0; i < _aprsPathLines.length; i++) {
    _aprsMap.removeLayer(_aprsPathLines[i]);
  }
  _aprsPathLines = [];
}

function showRelayPath(call) {
  if (!_aprsMap) return;
  clearPathLines();
  var st = _aprsStationData[call];
  if (!st || !st.lat || !st.path || !st.path.length) return;

  var srcLatLng = [st.lat, st.lon];
  // Draw lines from this station to each digi in its path that has a known position
  for (var i = 0; i < st.path.length; i++) {
    var digi = _aprsStationData[st.path[i]];
    if (digi && digi.lat !== null && digi.lat !== undefined) {
      var line = L.polyline([srcLatLng, [digi.lat, digi.lon]], {
        color: C_WARN, weight: 2, opacity: 0.7, dashArray: '6,4'
      }).addTo(_aprsMap);
      _aprsPathLines.push(line);
    }
  }
  // Also check if any OTHER station was relayed through this one
  for (var other in _aprsStationData) {
    var os = _aprsStationData[other];
    if (os && os.lat !== null && os.path && os.path.indexOf(call) >= 0) {
      var line2 = L.polyline([[os.lat, os.lon], srcLatLng], {
        color: C_ERR, weight: 2, opacity: 0.5, dashArray: '4,6'
      }).addTo(_aprsMap);
      _aprsPathLines.push(line2);
    }
  }
}

function pollAprsStations() {
  pktGet('aprs_stations').then(function(d) {
    var stations = d.stations || {};
    _aprsStationData = stations;  // cache for path drawing
    var tbody = document.getElementById('aprs-tbody');
    var heardTbody = document.getElementById('aprs-heard-tbody');
    var posHtml = '', heardHtml = '';
    var now = Date.now() / 1000;
    var heardCount = 0;

    for (var call in stations) {
      var st = stations[call];
      var age = Math.round(now - st.last_heard);
      var ageStr = age < 60 ? age + 's' : (age < 3600 ? Math.round(age / 60) + 'm' : Math.round(age / 3600) + 'h');
      var si = aprsIcon(st.symbol);
      // Everything below is what a station sent over the air: escape it.
      var callH = esc(call);
      var typeLabel = esc(st.type || '');
      var pathStr = (st.path && st.path.length) ? ' via ' + esc(st.path.join(',')) : '';
      var commentH = esc(st.comment || '');

      if (st.lat !== null && st.lat !== undefined) {
        // Positioned station
        posHtml += '<tr><td class="aprs-row-call">' + esc(si.emoji) + ' ' + callH + '</td>'
          + '<td>' + st.lat.toFixed(4) + '</td>'
          + '<td>' + (st.lon !== null ? st.lon.toFixed(4) : '—') + '</td>'
          + '<td class="aprs-row-dim">' + typeLabel + '</td>'
          + '<td class="aprs-row-note">' + commentH + '<span class="relay-path">' + pathStr + '</span></td>'
          + '<td>' + ageStr + '</td></tr>';

        // Map markers with APRS symbol icons
        if (_aprsMap && st.lon !== null) {
          var popupHtml = '<div class="aprs-popup"><b>' + esc(si.emoji) + ' ' + callH + '</b><br><em>' + esc(si.label) + '</em>'
            + (pathStr ? '<br><span class="pop-path">Path:' + pathStr + '</span>' : '')
            + '<br>' + commentH + '</div>';
          if (_aprsMarkers[call]) {
            _aprsMarkers[call].setLatLng([st.lat, st.lon]);
            _aprsMarkers[call].setIcon(aprsMarkerIcon(st.symbol));
            _aprsMarkers[call].setPopupContent(popupHtml);
          } else {
            _aprsMarkers[call] = L.marker([st.lat, st.lon], {icon: aprsMarkerIcon(st.symbol)})
              .bindPopup(popupHtml)
              .on('click', (function(c) { return function() { showRelayPath(c); }; })(call))
              .addTo(_aprsMap);
          }
          // Fade old markers
          var opacity = Math.max(0.3, 1.0 - age / 3600);
          _aprsMarkers[call].setOpacity(opacity);
        }
      } else {
        // Heard-only station (no position data)
        heardHtml += '<tr><td class="aprs-heard-call">' + callH + '</td>'
          + '<td class="aprs-row-dim">' + typeLabel + '</td>'
          + '<td class="aprs-heard-info">' + esc(st.comment || st.raw || '') + '</td>'
          + '<td>' + ageStr + '</td></tr>';
        heardCount++;
      }
    }

    tbody.innerHTML = posHtml || '<tr><td colspan="6" class="aprs-empty">no positioned stations</td></tr>';
    heardTbody.innerHTML = heardHtml;
    document.getElementById('aprs-heard-card').style.display = heardCount > 0 ? '' : 'none';
  });
}

function aprsBeacon() {
  pktPost('aprs_beacon').then(function(d) {
    if (d.error) alert(d.error);
  });
}
function aprsSendMsg() {
  var to = document.getElementById('aprs-msg-to').value.trim();
  var msg = document.getElementById('aprs-msg-text').value.trim();
  if (!to || !msg) return;
  pktPost('aprs_send', {to: to, message: msg}).then(function(d) {
    if (d.error) alert(d.error);
    document.getElementById('aprs-msg-text').value = '';
  });
}

// ── BBS Terminal ──
function pollBbs() {
  pktGet('bbs_buffer').then(function(d) {
    var lines = d.lines || [];
    var term = document.getElementById('bbs-term');
    term.textContent = lines.join('\n');
    term.scrollTop = term.scrollHeight;
  });
}
function bbsConnect() {
  var call = document.getElementById('bbs-callsign').value.trim();
  if (!call) return;
  pktPost('bbs_connect', {callsign: call});
}
function bbsDisconnect() { pktPost('bbs_disconnect'); }
function bbsSend() {
  var input = document.getElementById('bbs-input');
  var text = input.value;
  if (!text) return;
  pktPost('bbs_send', {text: text});
  input.value = '';
}

// ── Winlink functions ──
var _wlFolder = 'in';
function wlCompose() {
  document.getElementById('wl-compose').style.display = '';
  document.getElementById('wl-to').value = '';
  document.getElementById('wl-cc').value = '';
  document.getElementById('wl-subject').value = '';
  document.getElementById('wl-body').value = '';
  document.getElementById('wl-to').focus();
}
function wlSend() {
  var to = document.getElementById('wl-to').value.trim();
  var cc = document.getElementById('wl-cc').value.trim();
  var subject = document.getElementById('wl-subject').value.trim();
  var body = document.getElementById('wl-body').value;
  if (!to || !subject) { alert('To and Subject are required'); return; }
  pktPost('winlink/compose', {to: to, cc: cc, subject: subject, body: body}).then(function(r) {
    if (r.ok) {
      document.getElementById('wl-compose').style.display = 'none';
      wlFolder('out');
    } else {
      alert('Error: ' + (r.error || 'unknown'));
    }
  });
}
var _wlLogPoll = null;
function wlConnect() {
  var sel = document.getElementById('wl-gateway');
  var gw = sel.value;
  // Read freq off the currently-selected option for auto-tune. Empty if the
  // option had no data-freq (we don't tune in that case — server skips).
  var opt = sel.options[sel.selectedIndex];
  var freq = opt && opt.dataset && opt.dataset.freq ? parseFloat(opt.dataset.freq) : null;
  var btn = document.getElementById('wl-connect-btn');
  var st = document.getElementById('wl-status');
  var log = document.getElementById('wl-log');
  btn.disabled = true;
  // Auto-switch to winlink mode if not already active
  var curMode = (document.getElementById('st-mode') || {}).textContent || '';
  if (curMode && curMode !== 'winlink') {
    st.textContent = 'switching to winlink mode...';
    log.textContent = 'Switching to winlink mode...\n';
    pktPost('mode', {mode: 'winlink'}).then(function(r) {
      if (!r.ok) { st.textContent = 'error: ' + (r.error||'mode switch failed'); btn.disabled = false; return; }
      // Wait for Direwolf to start then connect
      setTimeout(function() { _doWlConnect(gw, freq, btn, st, log); }, 3000);
    });
    return;
  }
  _doWlConnect(gw, freq, btn, st, log);
}
function _doWlConnect(gw, freq, btn, st, log) {
  var tuneNote = freq ? ' (auto-tune ' + freq + ' MHz)' : '';
  st.textContent = 'connecting to ' + gw + tuneNote + '...';
  log.textContent = 'Connecting to ' + gw + tuneNote + '...\n';
  // Start polling log
  if (_wlLogPoll) clearInterval(_wlLogPoll);
  _wlLogPoll = setInterval(function() {
    pktGet('winlink/log').then(function(r) {
      if (r.log) {
        log.textContent = r.log;
        log.scrollTop = log.scrollHeight;
      }
    });
  }, 500);
  var connectBody = {gateway: gw};
  if (freq) connectBody.freq = freq;
  pktPost('winlink/connect', connectBody).then(function(r) {
    btn.disabled = false;
    clearInterval(_wlLogPoll); _wlLogPoll = null;
    // Final log fetch
    pktGet('winlink/log').then(function(r2) {
      if (r2.log) { log.textContent = r2.log; log.scrollTop = log.scrollHeight; }
    });
    st.textContent = r.ok ? r.result || 'done' : 'error: ' + (r.error || 'unknown');
    wlFolder(_wlFolder);
  });
}
function wlFolder(name) {
  _wlFolder = name;
  ['in','out','sent'].forEach(function(f) {
    var t = document.getElementById('wl-tab-' + f);
    if (t) t.className = 'pkt-btn' + (f === name ? ' active' : '');
  });
  pktGet('winlink/messages?folder=' + name).then(function(r) {
    var el = document.getElementById('wl-messages');
    if (!r.messages || r.messages.length === 0) {
      el.innerHTML = '<div class="pkt-muted">No messages.</div>';
      return;
    }
    // Subject, sender and id come from the message: escape them, and pass
    // the id through data-* rather than inside an onclick string.
    el.innerHTML = r.messages.map(function(m) {
      return '<div class="wl-msg-row" role="button" tabindex="0" data-mid="' + esc(m.mid) + '" data-folder="' + esc(_wlFolder) + '">' +
        '<span class="wl-msg-subject">' + esc(m.subject || '(no subject)') + '</span>' +
        '<span class="wl-msg-date">' + esc(m.date || '') + '</span>' +
        '<div class="wl-msg-from">' + esc(m.from || '') + ' → ' + esc(m.to || '') + '</div></div>';
    }).join('');
    el.querySelectorAll('.wl-msg-row').forEach(function(row) {
      var open = function() { wlRead(row.dataset.mid, row.dataset.folder); };
      row.addEventListener('click', open);
      row.addEventListener('keydown', function(e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } });
    });
  });
}
function wlRead(mid, folder) {
  pktGet('winlink/read?mid=' + encodeURIComponent(mid) + '&folder=' + encodeURIComponent(folder)).then(function(r) {
    if (!r.ok) return;
    document.getElementById('wl-view-subject').textContent = r.subject || '';
    document.getElementById('wl-view-meta').textContent = (r.from || '') + ' → ' + (r.to || '') + '  ' + (r.date || '');
    document.getElementById('wl-view-body').textContent = r.body || '';
    document.getElementById('wl-viewer').style.display = '';
  });
}

// ── Polling loop ──
// Skip while the tab is hidden (these ran on a phone in a pocket too).
function _whenShown(fn) { return function() { if (!document.hidden) fn(); }; }
setInterval(_whenShown(pollStatus), 2000);
setInterval(_whenShown(pollPackets), 2000);
setInterval(_whenShown(pollAprsStations), 5000);
setInterval(_whenShown(pollBbs), 1000);
pollStatus();
pollPackets();
