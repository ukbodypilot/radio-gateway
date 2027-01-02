// Script for d75.html (moved out of the page, 2026-12).
var _modes = {"0": "FM", "1": "DV", "2": "AM", "3": "LSB", "4": "USB", "5": "CW", "6": "NFM", "7": "DR", "8": "WFM", "9": "R-CW"};
var _powers = {"0": "High", "1": "Med", "2": "Low", "3": "EL"};
var _volTimer = null;

function fmtFreq(f) {
  if (!f) return '\u2014\u2014\u2014.\u2014\u2014\u2014';
  var s = String(f);
  var n = parseFloat(s);
  if (isNaN(n)) return s;
  return n.toFixed(3);
}

function _setCls(id, base, extra) {
  var el = document.getElementById(id);
  if (el) el.className = base + (extra ? ' ' + extra : '');
}

// PTT is hold-to-talk (holdToTalk in common.js); it used to be a bare toggle
// that the gateway flipped from its own cached state.
document.addEventListener('DOMContentLoaded', function() {
  var b = document.getElementById('d75-ptt-btn');
  if (b) holdToTalk(b, function(state, keepalive, id) {
    return postJson('/d75cmd', {cmd: 'ptt_hold', state: state, keepalive: keepalive, hold: id});
  }, {onError: function(e) { _d75flash('PTT: ' + e, 'err'); }});
});

function d75cmd(cmd, args) {
  var body = {cmd: cmd};
  if (args) body.args = args;
  postJson('/d75cmd', body)
    .then(function(d) {
      if (d.error) _d75flash('Error: ' + d.error, 'err');
      else {
        _d75flash(cmd + ': OK', 'ok');
        setTimeout(function(){ _d75Poller.poll(); }, 500);
        setTimeout(function(){ _d75Poller.poll(); }, 1200);
      }
    }).catch(function(){
      _d75flash('Send failed', 'err');
    });
}

function _d75flash(msg, cls) {
  var el = document.getElementById('d75-feedback');
  if (!el) return;
  el.className = 'feedback ' + (cls || 'ok');
  el.textContent = msg;
  clearTimeout(el._timer);
  el._timer = setTimeout(function(){ el.textContent = ''; el.className = 'feedback'; }, 3000);
}

function d75svcAction(action) {
  var detail = document.getElementById('d75-status-detail');
  // .detail defaults to the warn colour; d75-val ok/err/warn swap it.
  function setDetailVal(text, cls) {
    detail.textContent = text;
    detail.className = 'detail ' + (cls === 'ok' ? 'd75-val ok' : cls === 'err' ? 'd75-val err' : cls === 'warn' ? 'd75-val warn' : '');
  }

  if (action === 'btstart_via_reconnect') {
    setDetailVal('Reconnecting...', 'warn');
    postJson('/d75cmd', {cmd:'reconnect'})
      .then(function(d) {
        if (d.ok) {
          setDetailVal('Connected — starting BT...', 'warn');
          setTimeout(function() {
            postJson('/d75cmd', {cmd:'btstart'})
              .then(function(d2) {
                setDetailVal(d2.ok ? 'BT start sent — waiting for connection...' : ('Error: ' + (d2.error||'')),
                             d2.ok ? 'ok' : 'err');
              });
          }, 1000);
        } else {
          setDetailVal(d.error || 'Reconnect failed', 'err');
        }
      }).catch(function(){ setDetailVal('Request failed', 'err'); });
    return;
  }
  var labels = {start_service: 'Starting service...', reconnect: 'Reconnecting...'};
  setDetailVal(labels[action] || 'Working...', 'warn');
  postJson('/d75cmd', {cmd: action})
    .then(function(d) {
      if (d.ok) {
        setDetailVal(d.response || 'OK', 'ok');
        if (action === 'start_service') {
          setTimeout(function() { d75svcAction('reconnect'); }, 2000);
        }
      } else {
        setDetailVal(d.error || 'Failed', 'err');
      }
    }).catch(function(){ setDetailVal('Request failed', 'err'); });
}

function d75setFreq(band, freq) {
  if (!freq) return;
  var hz = Math.round(parseFloat(freq) * 1000000);
  var padded = ('0000000000' + hz).slice(-10);
  d75cmd('cat', 'FQ ' + band + ',' + padded);
}

function d75sq(band, val) {
  document.getElementById('d75-' + (band?'b':'a') + '-sq-val').textContent = val;
  d75cmd('cat', 'SQ ' + band + ',' + val);
}

function d75setMode(band, mode) { d75cmd('cat', 'MD ' + band + ',' + mode); }

function d75setPower(band, pwr) {
  _ctrlEditUntil = Date.now() + 3000;
  d75cmd('cat', 'PC ' + band + ',' + pwr);
}

// Edit locks: pause poll updates after user changes to prevent snap-back
var _toneEditUntil = [0, 0];
var _ctrlEditUntil = 0;
var _volEditUntil = 0;
function _toneTouched(band) { _toneEditUntil[band] = Date.now() + 5000; }
function _toneSent(band) { _toneEditUntil[band] = Date.now() + 20000; }

function d75setTone(band) {
  _toneTouched(band);
  var p = band ? 'b' : 'a';
  var type = document.getElementById('d75-' + p + '-tone-type').value;
  var freqSel = document.getElementById('d75-' + p + '-tone-freq');
  var dcsSel = document.getElementById('d75-' + p + '-dcs-code');
  freqSel.style.display = (type === 'tone' || type === 'ctcss') ? '' : 'none';
  dcsSel.style.display = (type === 'dcs') ? '' : 'none';
  var args = type;
  if (type === 'tone' || type === 'ctcss') args += ' ' + freqSel.value;
  else if (type === 'dcs') args += ' ' + dcsSel.value;
  _toneSent(band);
  d75cmd('tone', band + ' ' + args);
}

function d75setShift(band, val) { _toneSent(band); d75cmd('shift', band + ' ' + val); }

function d75setOffset(band, val) {
  _toneSent(band);
  if (!val) return;
  d75cmd('offset', band + ' ' + val);
}

function _updateToneUI(band, fi) {
  if (Date.now() < _toneEditUntil[band]) return;
  var p = band ? 'b' : 'a';
  if (!fi) return;
  var typeSel = document.getElementById('d75-' + p + '-tone-type');
  var freqSel = document.getElementById('d75-' + p + '-tone-freq');
  var dcsSel = document.getElementById('d75-' + p + '-dcs-code');
  var shiftSel = document.getElementById('d75-' + p + '-shift');
  var offsetIn = document.getElementById('d75-' + p + '-offset');
  if (fi.ctcss_status) typeSel.value = 'ctcss';
  else if (fi.dcs_status) typeSel.value = 'dcs';
  else if (fi.tone_status) typeSel.value = 'tone';
  else typeSel.value = 'off';
  freqSel.style.display = (fi.tone_status || fi.ctcss_status) ? '' : 'none';
  dcsSel.style.display = fi.dcs_status ? '' : 'none';
  if (fi.ctcss_status && fi.ctcss_hz) freqSel.value = fi.ctcss_hz;
  else if (fi.tone_status && fi.tone_hz) freqSel.value = fi.tone_hz;
  if (fi.dcs_code) dcsSel.value = fi.dcs_code;
  shiftSel.value = fi.shift_direction || '0';
  if (fi.offset) offsetIn.value = fi.offset;
}

function _updateToneDisplay(band, fi) {
  var p = band ? 'b' : 'a';
  var toneEl = document.getElementById('d75-' + p + '-tone-info');
  var shiftEl = document.getElementById('d75-' + p + '-shift-info');
  if (!fi) {
    toneEl.textContent = ''; toneEl.className = 'tone-info';
    shiftEl.textContent = ''; shiftEl.className = 'shift-info';
    return;
  }
  var t = '', tOn = false;
  if (fi.ctcss_status)     { t = 'CTCSS ' + (fi.ctcss_hz || '?') + ' Hz'; tOn = true; }
  else if (fi.dcs_status)  { t = 'DCS ' + (fi.dcs_code || '?'); tOn = true; }
  else if (fi.tone_status) { t = 'Tone ' + (fi.tone_hz || '?') + ' Hz'; tOn = true; }
  else                     { t = 'No Tone'; }
  toneEl.textContent = t;
  toneEl.className = 'tone-info' + (tOn ? ' on' : '');

  var s = '', sOn = false;
  var sd = fi.shift_direction || '0';
  if (sd === '1' || sd === 1)      { s = '+' + (fi.offset || ''); sOn = true; }
  else if (sd === '2' || sd === 2) { s = '-' + (fi.offset || ''); sOn = true; }
  else                             { s = 'Simplex'; }
  shiftEl.textContent = s;
  shiftEl.className = 'shift-info' + (sOn ? ' on' : '');
}

var _d75Channels = [];
var _d75LastStatus = {};

function d75LoadMemories() {
  var btn = document.getElementById('d75-mem-scan-btn');
  var list = document.getElementById('d75-mem-list');
  var count = document.getElementById('d75-mem-count');
  btn.disabled = true;
  btn.textContent = 'Scanning...';
  list.innerHTML = '<span class="d75-label">Scanning channels...</span>';
  fetch('/d75memlist').then(function(r){return r.json()}).then(function(channels) {
    _d75Channels = channels;
    if (!channels.length) {
      list.innerHTML = '<span class="d75-label">No programmed channels found</span>';
      count.textContent = '';
      return;
    }
    count.textContent = channels.length + ' channels';
    _d75RenderMemList();
  }).catch(function(e) {
    list.innerHTML = '<span class="d75-val err">Scan failed: ' + _d75esc(e) + '</span>';
  }).finally(function() {
    btn.disabled = false;
    btn.textContent = 'Scan';
  });
}

// Channel fields come from the radio's memory over the link endpoint —
// remote-supplied text, so escape before innerHTML.
function _d75esc(t){ return String(t==null?'':t).replace(/[&<>"']/g, function(c){
  return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]; }); }

function _d75RenderMemList() {
  var list = document.getElementById('d75-mem-list');
  if (!_d75Channels.length) return;
  var ab = parseInt(document.getElementById('d75-active-band').value) || 0;
  var dual = parseInt(document.getElementById('d75-dual').value) || 0;
  var aOk = (dual === 0 || ab === 0);
  var bOk = (dual === 0 || ab === 1);
  var h = '<div class="table-scroll"><table class="mem-tbl">';
  h += '<tr><th>CH</th><th>Freq</th><th>Name</th><th>Mode</th><th>Tone</th><th>Shift</th><th>Offset</th><th>Pwr</th><th class="d75-cell-center">Load</th></tr>';
  var _pn = {0:'H',1:'L',2:'EL',3:'EL2'};
  _d75Channels.forEach(function(c) {
    var toneCls = c.tone ? 'green' : 'dim';
    var shiftCls = c.shift==='X' ? 'red' : c.shift==='S' ? 'dim' : 'yellow';
    // Channel number rides into an inline onclick \u2014 keep it strictly
    // word chars so it can't break out of the JS string.
    var chSafe = String(c.ch).replace(/[^\w.-]/g, '');
    h += '<tr class="mem-row">';
    h += '<td class="cyan">' + _d75esc(c.ch) + '</td>';
    h += '<td class="white d75-freq-cell">' + c.freq.toFixed(4) + '</td>';
    h += '<td>' + _d75esc(c.name || '') + '</td>';
    h += '<td class="yellow">' + _d75esc(c.mode) + '</td>';
    h += '<td class="' + toneCls + '">' + _d75esc(c.tone || '\u2014') + '</td>';
    h += '<td class="' + shiftCls + '">' + _d75esc(c.shift==='X'?'Xband':c.shift) + '</td>';
    h += '<td>' + _d75esc(c.offset || '') + '</td>';
    h += '<td class="yellow">' + (_pn[c.power] || '') + '</td>';
    h += '<td class="d75-cell-nowrap">';
    h += '<button class="rb rb-sm' + (aOk?'':' dim') + '"' + (aOk?'':' disabled') + ' onclick="' + (aOk?"d75GoChannel(0,'"+chSafe+"')":'') + '">A</button> ';
    h += '<button class="rb rb-sm' + (bOk?'':' dim') + '"' + (bOk?'':' disabled') + ' onclick="' + (bOk?"d75GoChannel(1,'"+chSafe+"')":'') + '">B</button>';
    h += '</td></tr>';
  });
  h += '</table></div>';
  list.innerHTML = h;
}

function d75GoChannel(band, ch) {
  if (!_d75LastStatus.serial_connected) { _d75flash('D75 not connected', 'err'); return; }
  var chData = (_d75Channels || []).find(function(c) { return c.ch === ch; });
  if (!chData) { _d75flash('CH ' + ch + ' not in list — rescan first', 'err'); return; }
  var isDual = (_d75LastStatus.dual_band === 0);
  var activeBand = (_d75LastStatus.active_band !== undefined) ? _d75LastStatus.active_band : band;

  function _loadViaFO() {
    d75cmd('cat', 'VM ' + band + ',0');
    setTimeout(function() {
      if (chData.me_fields) {
        // ME field[2] has dual meaning:
        //   Small value (< 100 MHz) → already an offset (e.g. 600000 = 600 kHz)
        //   Large value (>= 100 MHz) → TX frequency (e.g. 437450000 for cross-band)
        var mf = chData.me_fields.split(',');
        var rxHz = parseInt(mf[0]) || 0;
        var field2 = parseInt(mf[1]) || 0;
        var shift = parseInt(mf[12]) || 0;
        var offsetHz;
        if (field2 >= 100000000) {
          offsetHz = Math.abs(field2 - rxHz);
          if (field2 > rxHz) shift = 1;
          else if (field2 < rxHz) shift = 2;
          else { shift = 0; offsetHz = 0; }
        } else {
          offsetHz = field2;
        }
        mf[1] = ('0000000000' + offsetHz).slice(-10);
        mf[12] = String(shift);
        var fo = band + ',' + mf.join(',');
        d75cmd('cat', 'FO ' + fo);
      } else {
        var hz = Math.round(chData.freq * 1000000);
        var fqCmd = 'FQ ' + band + ',' + ('0000000000' + hz).slice(-10);
        d75cmd('cat', fqCmd);
      }
      if (chData.power >= 0) {
        setTimeout(function() {
          d75cmd('cat', 'PC ' + band + ',' + chData.power);
        }, 300);
      }
    }, 200);
  }

  if (!isDual && activeBand !== band) {
    d75cmd('cat', 'BC ' + band);
    setTimeout(_loadViaFO, 300);
  } else {
    _loadViaFO();
  }
  var info = chData.freq + ' MHz';
  if (chData.tone) info += ' ' + chData.tone;
  _d75flash('Band ' + (band ? 'B' : 'A') + ' \u2192 ' + info, 'ok');
}

function d75VolDebounce(val) {
  _volEditUntil = Date.now() + 3000;
  document.getElementById('d75-vol-val').textContent = val + '%';
  clearTimeout(_volTimer);
  _volTimer = setTimeout(function() {
    _volEditUntil = Date.now() + 3000;
    d75cmd('vol', val);
  }, 150);
}

// Battery level (0 empty → 3 full) → class mapping
// Phosphor palette collapses to err/warn/ok; med is just warn.
var _batCls = ['err', 'warn', 'warn', 'ok'];
var _batNames = ['Empty','Low','Med','Full'];

function updateD75(d) {
    _d75LastStatus = d;
    var isFullyUp = d.connected && d.serial_connected;

    // Offline checklist dots
    function _dot(id, ok) { _setCls(id, 'dot', ok ? 'ok' : 'err'); }
    _dot('d75-chk-svc', d.service_running);
    _setCls('d75-chk-svc-text', 'd75-val', d.service_running ? 'ok' : 'err');
    document.getElementById('d75-chk-svc-text').textContent = d.service_running ? 'Running' : 'Stopped';
    document.getElementById('d75-start-svc-btn').style.display = d.service_running ? 'none' : '';

    _dot('d75-chk-tcp', d.tcp_connected);
    _setCls('d75-chk-tcp-text', 'd75-val', d.tcp_connected ? 'ok' : 'err');
    document.getElementById('d75-chk-tcp-text').textContent = d.tcp_connected ? 'Connected' : 'Disconnected';
    document.getElementById('d75-reconnect-btn').style.display = !d.tcp_connected ? '' : 'none';

    var isBTMode = (d.d75_mode || 'bluetooth') === 'bluetooth';
    var btPending = d.btstart_in_progress && !d.serial_connected;
    _dot('d75-chk-serial', d.serial_connected);
    var serialCls = d.serial_connected ? 'ok' : (btPending ? 'warn' : 'err');
    _setCls('d75-chk-serial-text', 'd75-val', serialCls);
    document.getElementById('d75-chk-serial-text').textContent = d.serial_connected ? 'Connected' : (btPending ? 'Connecting...' : 'Not responding');
    document.getElementById('d75-offline-btstart-btn').style.display = (d.tcp_connected && !d.serial_connected && isBTMode && !btPending) ? '' : 'none';

    if (d.status_detail) {
      var det = document.getElementById('d75-status-detail');
      det.textContent = d.status_detail;
      det.className = 'detail' + (btPending ? ' d75-val warn' : ' d75-val err');
    }

    if (!d.d75_enabled) {
      document.getElementById('d75-offline').style.display = 'block';
      document.getElementById('d75-panel').style.display = 'none';
      return;
    }
    document.getElementById('d75-offline').style.display = isFullyUp ? 'none' : 'block';
    document.getElementById('d75-panel').style.display = (d.tcp_connected || isFullyUp) ? 'block' : 'none';

    // Info bar
    document.getElementById('d75-model').textContent = d.model || '\u2014';
    document.getElementById('d75-sn').textContent = d.serial_number || '\u2014';
    document.getElementById('d75-fw').textContent = d.firmware || '\u2014';

    // Connection mode
    document.getElementById('d75-mode').textContent = isBTMode ? 'Bluetooth' : 'USB';
    _setCls('d75-mode', 'd75-val', d.serial_connected ? 'ok' : 'err');
    document.getElementById('d75-audio-row').style.display = isBTMode ? '' : 'none';
    document.getElementById('d75-btstart-btn').style.display = (isBTMode && d.tcp_connected && !d.serial_connected && !btPending) ? '' : 'none';
    document.getElementById('d75-btstop-btn').style.display = (isBTMode && d.tcp_connected && d.serial_connected) ? '' : 'none';
    document.getElementById('d75-audio-off-btn').style.display = (isBTMode && d.tcp_connected && d.serial_connected && d.audio_connected) ? '' : 'none';
    document.getElementById('d75-audio-on-btn').style.display = (isBTMode && d.tcp_connected && d.serial_connected && !d.audio_connected) ? '' : 'none';

    if (isBTMode) {
      _setCls('d75-audio-status', 'd75-val', d.audio_connected ? 'ok' : 'err');
      document.getElementById('d75-audio-status').textContent = d.audio_connected ? 'Connected' : 'Disconnected';
    }

    // TX state → class toggles on freq-box
    document.getElementById('d75-tx-badge').classList.toggle('on', !!d.transmitting);
    var ab = d.active_band || 0;
    document.getElementById('d75-a-freq-box').classList.toggle('tx', !!d.transmitting && ab === 0);
    document.getElementById('d75-b-freq-box').classList.toggle('tx', !!d.transmitting && ab === 1);

    if (Date.now() > _ctrlEditUntil) {
      document.getElementById('d75-active-band').value = d.active_band || 0;
      document.getElementById('d75-dual').value = d.dual_band || 0;
    }

    // Single/dual band visibility
    var isDual = (d.dual_band === 0);
    var bandA = document.getElementById('d75-band-a');
    var bandB = document.getElementById('d75-band-b');
    if (isDual) {
      bandA.classList.remove('inactive');
      bandB.classList.remove('inactive');
      document.getElementById('d75-a-main').classList.toggle('on', ab === 0);
      document.getElementById('d75-b-main').classList.toggle('on', ab === 1);
    } else {
      var activeIsA = (ab === 0);
      bandA.classList.toggle('inactive', !activeIsA);
      bandB.classList.toggle('inactive', activeIsA);
      document.getElementById('d75-a-main').classList.remove('on');
      document.getElementById('d75-b-main').classList.remove('on');
    }

    // Re-render channel list buttons based on current band/dual state
    if (_d75Channels.length) _d75RenderMemList();

    // Battery
    var _batLvl = d.battery_level;
    var _batEl = document.getElementById('d75-battery');
    if (_batLvl >= 0) {
      _batEl.textContent = _batNames[_batLvl] || _batLvl;
      _batEl.className = 'd75-val ' + (_batCls[_batLvl] || 'dim');
    } else {
      _batEl.textContent = '\u2014';
      _batEl.className = 'd75-val dim';
    }

    _setCls('d75-bt-state', 'd75-val', d.bluetooth ? 'ok' : 'dim');
    document.getElementById('d75-bt-state').textContent = d.bluetooth ? 'On' : 'Off';
    document.getElementById('d75-tnc').textContent = d.tnc || 'Off';
    document.getElementById('d75-beacon').textContent = d.beacon_type || 'Manual';

    // GPS
    var gps = d.gps_data || {};
    document.getElementById('d75-gps-lat').textContent = gps.lat ? (gps.lat + ' ' + (gps.lat_dir||'')) : '\u2014';
    document.getElementById('d75-gps-lon').textContent = gps.lon ? (gps.lon + ' ' + (gps.lon_dir||'')) : '\u2014';
    document.getElementById('d75-gps-alt').textContent = gps.alt || '\u2014';
    document.getElementById('d75-gps-spd').textContent = gps.speed || '\u2014';
    document.getElementById('d75-gps-sat').textContent = gps.sat_num || '\u2014';

    // Volume boost (skip while user is adjusting)
    var volSlider = document.getElementById('d75-vol');
    if (d.audio_boost !== undefined && Date.now() > _volEditUntil) {
      volSlider.value = d.audio_boost;
      document.getElementById('d75-vol-val').textContent = d.audio_boost + '%';
    }

    // Band A
    var a = d.band_0 || {};
    document.getElementById('d75-a-freq').textContent = fmtFreq(a.frequency);
    document.getElementById('d75-a-mode').textContent = _modes[String(a.mode)] || '?';
    document.getElementById('d75-a-power').textContent = _powers[String(a.power)] || '';
    var aSig = a.signal || 0;
    if (window.RG && RG.vu) RG.vu.set(document.getElementById('d75-a-sig-bar').parentElement, aSig / 5 * 100);
    document.getElementById('d75-a-sig-text').textContent = 'S' + aSig;
    if (Date.now() > _toneEditUntil[0] && Date.now() > _ctrlEditUntil) {
      document.getElementById('d75-a-mode-sel').value = a.mode != null ? a.mode : 0;
      document.getElementById('d75-a-pwr-sel').value = a.power != null ? a.power : 0;
    }
    var asq = document.getElementById('d75-a-sq');
    if (!asq.matches(':active')) { asq.value = a.squelch || 0; document.getElementById('d75-a-sq-val').textContent = a.squelch || 0; }
    if (a.freq_info) _updateToneUI(0, a.freq_info);
    _updateToneDisplay(0, a.freq_info);
    var avfm = document.getElementById('d75-a-vfomode');
    var _vmMap = {'VFO':0, 'Memory':1, 'Call':2, 'DV':3};
    var _amm = typeof a.memory_mode === 'number' ? a.memory_mode : (_vmMap[a.memory_mode] != null ? _vmMap[a.memory_mode] : 0);
    if (avfm !== document.activeElement) avfm.value = _amm;
    var ach = document.getElementById('d75-a-ch');
    if (ach !== document.activeElement && a.channel) ach.value = a.channel;

    // Band B
    var b = d.band_1 || {};
    document.getElementById('d75-b-freq').textContent = fmtFreq(b.frequency);
    document.getElementById('d75-b-mode').textContent = _modes[String(b.mode)] || '?';
    document.getElementById('d75-b-power').textContent = _powers[String(b.power)] || '';
    var bSig = b.signal || 0;
    if (window.RG && RG.vu) RG.vu.set(document.getElementById('d75-b-sig-bar').parentElement, bSig / 5 * 100);
    document.getElementById('d75-b-sig-text').textContent = 'S' + bSig;
    if (Date.now() > _toneEditUntil[1] && Date.now() > _ctrlEditUntil) {
      document.getElementById('d75-b-mode-sel').value = b.mode != null ? b.mode : 0;
      document.getElementById('d75-b-pwr-sel').value = b.power != null ? b.power : 0;
    }
    var bsq = document.getElementById('d75-b-sq');
    if (!bsq.matches(':active')) { bsq.value = b.squelch || 0; document.getElementById('d75-b-sq-val').textContent = b.squelch || 0; }
    if (b.freq_info) _updateToneUI(1, b.freq_info);
    _updateToneDisplay(1, b.freq_info);
    var bvfm = document.getElementById('d75-b-vfomode');
    var _bmm = typeof b.memory_mode === 'number' ? b.memory_mode : (_vmMap[b.memory_mode] != null ? _vmMap[b.memory_mode] : 0);
    if (bvfm !== document.activeElement) bvfm.value = _bmm;
    var bch = document.getElementById('d75-b-ch');
    if (bch !== document.activeElement && b.channel) bch.value = b.channel;
}

var _d75Poller = createPoller('/d75status', 1000, updateD75);
