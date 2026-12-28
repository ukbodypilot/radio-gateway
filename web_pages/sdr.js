// Script for sdr.html (moved out of the page, 2026-12).
var initialLoad = true;
var currentMode = 'dual';
var singleChannels = [];
var singleInitialLoad = true;

/* ── Channel palette (theme-aware, cycled) ──────────────────────────── */
var CH_COLORS = ['var(--t-accent)', 'var(--t-warn)', 'var(--t-ok)',
                 'var(--t-err)', 'var(--t-text)', 'var(--t-text-dim)'];

/* ── Status helpers ─────────────────────────────────────────────────── */

function setStatus(id, text, cls) {
  var el = document.getElementById(id);
  if (!el) return;
  el.textContent = text || '';
  el.className = 'apply-status' + (cls ? ' ' + cls : '');
}

function setModeStatus(text, cls) {
  var el = document.getElementById('mode-switch-status');
  el.textContent = text || '';
  el.className = 'mode-status' + (cls ? ' ' + cls : '');
}

function setLvlClass(id, pct) {
  var el = document.getElementById(id);
  if (!el) return;
  // Route through the shared VU engine so we get attack/decay envelope
  // + peak-hold sliver + zone-correct color reveal (no more amber/red
  // bleeding into the bar before the level actually reaches them).
  // The element's parent is the wrap, which needs class "vu" — handled
  // in the markup via the .lvl-wrap.vu class.
  if (window.RG && RG.vu) {
    RG.vu.set(el.parentElement, pct);
  } else {
    el.style.width = pct + '%';
    el.classList.toggle('warn', pct >= 70 && pct < 90);
    el.classList.toggle('err',  pct >= 90);
  }
}

/* ── Mode switching ─────────────────────────────────────────────────── */

function switchMode(mode) {
  setModeStatus('Switching to ' + mode + ' mode...', 'working');
  postJson('/sdrcmd', {cmd: 'set_mode', mode: mode})
    .then(function(d) {
      if (d.ok) {
        setModeStatus('Switched to ' + mode + ' mode', 'ok');
        updateModeUI(mode);
        initialLoad = true;
        singleInitialLoad = true;
      } else {
        setModeStatus('Error: ' + (d.error || 'unknown'), 'err');
      }
      setTimeout(function() { setModeStatus(''); }, 4000);
    })
    .catch(function() { setModeStatus('Network error', 'err'); });
}

function updateModeUI(mode) {
  currentMode = mode;
  var dualBtn = document.getElementById('mode-btn-dual');
  var singleBtn = document.getElementById('mode-btn-single');
  var dualUI = document.getElementById('dual-mode-ui');
  var singleUI = document.getElementById('single-mode-ui');
  if (mode === 'single') {
    dualUI.style.display = 'none';
    singleUI.style.display = '';
    dualBtn.classList.remove('active');
    singleBtn.classList.add('active');
  } else {
    dualUI.style.display = '';
    singleUI.style.display = 'none';
    dualBtn.classList.add('active');
    singleBtn.classList.remove('active');
  }
}

/* ── Single-mode gain toggle ────────────────────────────────────────── */

function toggleSingleGain() {
  var mode = document.getElementById('single-gain-mode').value;
  document.getElementById('single-agc-settings').style.display = mode === 'agc' ? '' : 'none';
  document.getElementById('single-manual-gain').style.display = mode === 'manual' ? '' : 'none';
}

function singleStop() {
  postJson('/sdrcmd', {cmd:'stop'}).then(function(d) {
    setStatus('single-apply-status', d.ok ? 'Stopped' : 'Error', d.ok ? 'ok' : 'err');
    setTimeout(function() { setStatus('single-apply-status', ''); }, 3000);
  });
}

/* ── Band visualization ─────────────────────────────────────────────── */

var _lastBandVizHTML = '';
var _chLevelEls = new Map();  // index -> DOM element
var _chLevelWidths = new Map(); // index -> last written width (px, rounded)

function updateBandViz(status) {
  var low = status.single_band_low;
  var high = status.single_band_high;
  var channels = status.single_channels || status.channels || [];
  var container = document.getElementById('band-viz-channels');
  var lowLabel = document.getElementById('band-viz-low');
  var highLabel = document.getElementById('band-viz-high');
  if (!low || !high || low >= high) {
    setText(lowLabel, '---');
    setText(highLabel, '---');
    if (_lastBandVizHTML !== '') { _lastBandVizHTML = ''; container.innerHTML = ''; }
    return;
  }
  setText(lowLabel, low.toFixed(3));
  setText(highLabel, high.toFixed(3));
  var span = high - low;
  var html = '';
  for (var i = 0; i < channels.length; i++) {
    var ch = channels[i];
    var freq = ch.frequency || ch.freq || 0;
    var pct = ((freq - low) / span) * 100;
    if (pct < 0 || pct > 100) continue;
    var color = CH_COLORS[i % CH_COLORS.length];
    html += '<div class="band-marker" style="left:' + pct + '%; background:' + color + ';"></div>';
    var lbl = freq.toFixed(3) + (ch.label ? '<br><span class="band-marker-sub">' + ch.label + '</span>' : '');
    html += '<div class="band-marker-label" style="left:' + pct + '%; color:' + color + ';">' + lbl + '</div>';
  }
  if (html !== _lastBandVizHTML) { _lastBandVizHTML = html; container.innerHTML = html; }
}

/* ── Channel list ───────────────────────────────────────────────────── */

function renderChannelList(channels) {
  singleChannels = channels || [];
  _chLevelEls.clear();
  _chLevelWidths.clear();
  var container = document.getElementById('single-channel-list');
  if (singleChannels.length === 0) {
    container.innerHTML = '<div class="ch-empty">No channels configured. Add one with Add channel.</div>';
    return;
  }
  var html = '';
  for (var i = 0; i < singleChannels.length; i++) {
    var ch = singleChannels[i];
    html += '<div class="ch-item" data-idx="' + i + '">';
    html += '<div class="ch-row">';
    html += '<span class="ch-num">' + (i + 1) + '</span>';
    html += '<div class="ch-level-wrap vu"><div class="ch-level-fill" id="ch-level-' + i + '"></div></div>';
    html += '<input type="number" step="0.00125" min="0.001" max="2000" value="' + (ch.frequency || ch.freq || 446.5) + '" class="si ch-freq" title="Frequency (MHz)">';
    html += '<select class="si ch-mod" title="Modulation">';
    html += '<option value="nfm"' + ((ch.modulation || 'nfm') === 'nfm' ? ' selected' : '') + '>NFM</option>';
    html += '<option value="am"' + ((ch.modulation || 'nfm') === 'am' ? ' selected' : '') + '>AM</option>';
    html += '</select>';
    html += '<label class="ch-sq-wrap" title="Squelch threshold: the channel opens when its signal rises above this level">'
         +    '<span class="ch-tag">Squelch</span>'
         +    '<input type="number" min="-60" max="0" value="' + (ch.squelch_threshold !== undefined ? ch.squelch_threshold : (ch.squelch !== undefined ? ch.squelch : -26)) + '" class="si ch-sq">'
         +    '<span class="ch-tag">dBFS</span>'
         +  '</label>';
    html += '<input type="text" value="' + _escAttr(ch.label || '') + '" class="si ch-label" placeholder="Label" title="Channel label">';
    var nf = _chFilterChangedCount(ch);
    html += '<button class="rb rb-sm ch-filt-btn' + (nf ? ' changed' : '') + '" onclick="toggleChFilters(' + i + ')" title="Per-channel audio filters">Filters' + (nf ? ' (' + nf + ')' : '') + '</button>';
    html += '<button class="rb rb-sm rb-danger" onclick="removeChannel(' + i + ')" title="Remove this channel">Remove</button>';
    html += '</div>';
    html += _chFiltersHtml(ch, i);
    html += '</div>';
  }
  container.innerHTML = html;
}

/* Per-channel rtl_airband options. Defaults mirror the backend
   (plugins/sdr.py _write_config_single): a field at its default is not
   written to the config, so rtl_airband's own default applies. */
var CH_FILTER_DEFAULTS = {ampfactor: 1.0, highpass: 100, lowpass: 2500,
                          channel_bw: 0, continuous: true};
var _chFiltersOpen = new Set();

function _escAttr(s) {
  return String(s).replace(/&/g, '&amp;').replace(/"/g, '&quot;')
                  .replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function _chVal(ch, key) {
  return (ch[key] !== undefined && ch[key] !== null) ? ch[key] : CH_FILTER_DEFAULTS[key];
}

function _chFilterChangedCount(ch) {
  var n = 0;
  for (var k in CH_FILTER_DEFAULTS) {
    if (Number(_chVal(ch, k)) !== Number(CH_FILTER_DEFAULTS[k])) n++;
  }
  if (ch.tau !== undefined && ch.tau !== null && ch.tau !== '') n++;
  return n;
}

function _chFiltersHtml(ch, i) {
  var open = _chFiltersOpen.has(i);
  var h = '<div class="ch-filters"' + (open ? '' : ' style="display:none"') + ' id="ch-filters-' + i + '">';
  h += '<div class="ch-filter-grid">';
  function num(cls, label, key, step, min, max, unit, title) {
    return '<label class="lbl" title="' + title + '">' + label + '</label>' +
           '<input type="number" class="si ' + cls + '" step="' + step + '" min="' + min + '" max="' + max +
           '" value="' + _chVal(ch, key) + '" title="' + title + '">' +
           '<span class="unit">' + unit + '</span>';
  }
  h += num('ch-amp', 'Amp', 'ampfactor', 0.1, 0, 10, '×', 'Audio gain applied after demodulation');
  h += num('ch-hpf', 'HPF', 'highpass', 10, 0, 1000, 'Hz', 'Audio high-pass, 12 dB/oct, applied by the gateway (0 = off). Removes CTCSS tone/rumble');
  h += num('ch-lpf', 'LPF', 'lowpass', 100, 0, 8000, 'Hz', 'Audio low-pass, 24 dB/oct, applied by the gateway (0 = off). Lower = less hiss, less clarity');
  h += num('ch-bw', 'Ch BW', 'channel_bw', 500, 0, 15000, 'Hz', 'I/Q channel filter before the demodulator, full width (0 = off). ~10000-12000 suits 12.5 kHz NFM');
  var tau = (ch.tau !== undefined && ch.tau !== null) ? String(ch.tau) : '';
  h += '<label class="lbl" title="FM de-emphasis time constant">De-emph</label>';
  h += '<select class="si ch-tau" title="FM de-emphasis time constant (Device = use the De-emphasis setting above)">';
  var taus = [['', 'Device'], ['0', 'Off'], ['50', '50 µs'], ['75', '75 µs'], ['200', '200 µs'],
              ['530', '530 µs'], ['750', '750 µs'], ['1000', '1000 µs']];
  for (var t = 0; t < taus.length; t++) {
    h += '<option value="' + taus[t][0] + '"' + (taus[t][0] === tau ? ' selected' : '') + '>' + taus[t][1] + '</option>';
  }
  h += '</select><span class="unit"></span>';
  h += '</div>';
  h += '<label class="tgl"><input type="checkbox" class="ch-cont"' + (_chVal(ch, 'continuous') ? ' checked' : '') +
       '> Continuous output (stream silence while squelch is closed)</label>';
  h += '<div class="ch-filter-hint">HPF/LPF take effect immediately. The other fields need Apply and restart.</div>';
  h += '</div>';
  return h;
}

/* HPF/LPF run in the gateway, not rtl_airband, so they apply live via
   set_voice_filter -- no restart, no audio gap. */
function applyVoiceFilterLive(tuner, hpEl, lpEl, statusId) {
  var hp = parseInt(hpEl.value), lp = parseInt(lpEl.value);
  if (isNaN(hp)) hp = 0;
  if (isNaN(lp)) lp = 0;
  postJson('/sdrcmd', {cmd: 'set_voice_filter', tuner: tuner, highpass: hp, lowpass: lp})
    .then(function(d) {
      if (d.ok) {
        setStatus(statusId, 'Filter ' + tuner + ': ' + (hp || 'off') + ' - ' + (lp ? lp + ' Hz' : 'off') + ' applied live', 'ok');
      } else {
        setStatus(statusId, 'Filter not applied: ' + (d.error || 'unknown') +
                  (String(d.error).indexOf('no channel') >= 0 ? ' (press Apply and restart first)' : ''), 'err');
      }
      setTimeout(function() { setStatus(statusId, ''); }, 4000);
    })
    .catch(function() { setStatus(statusId, 'Network error', 'err'); });
}

document.getElementById('single-channel-list').addEventListener('change', function(ev) {
  var t = ev.target;
  if (!t.classList || !(t.classList.contains('ch-lpf') || t.classList.contains('ch-hpf'))) return;
  var item = t.closest('.ch-item');
  if (!item) return;
  var idx = parseInt(item.getAttribute('data-idx'));
  var hpEl = item.querySelector('.ch-hpf'), lpEl = item.querySelector('.ch-lpf');
  if (singleChannels[idx]) {
    singleChannels[idx].highpass = parseInt(hpEl.value) || 0;
    singleChannels[idx].lowpass = parseInt(lpEl.value) || 0;
  }
  applyVoiceFilterLive(idx + 1, hpEl, lpEl, 'single-apply-status');
});

[['sdr', 1], ['sdr2', 2]].forEach(function(p) {
  var hpEl = document.getElementById(p[0] + '-highpass'), lpEl = document.getElementById(p[0] + '-lowpass');
  if (!hpEl || !lpEl) return;
  var fire = function() { applyVoiceFilterLive(p[1], hpEl, lpEl, 'sdr-apply-status'); };
  hpEl.addEventListener('change', fire);
  lpEl.addEventListener('change', fire);
});

function toggleChFilters(i) {
  var el = document.getElementById('ch-filters-' + i);
  if (!el) return;
  var open = el.style.display === 'none';
  el.style.display = open ? '' : 'none';
  if (open) _chFiltersOpen.add(i); else _chFiltersOpen.delete(i);
}

function addChannel() {
  // Keep unsaved edits in existing rows when the list re-renders.
  singleChannels = gatherChannelsFromUI();
  singleChannels.push({freq: 446.500, modulation: 'nfm', squelch_threshold: -26, label: ''});
  renderChannelList(singleChannels);
}

function removeChannel(idx) {
  // Confirm by what the channel is, and send its frequency so the gateway
  // refuses if its list no longer matches this page (removal is by index).
  var cur = gatherChannelsFromUI()[idx] || {};
  var what = 'channel ' + (idx + 1) + ' (' + (cur.freq || '?') + ' MHz' + (cur.label ? ', ' + cur.label : '') + ')';
  if (!confirm('Remove ' + what + '? The tuners restart.')) return;
  var shown = singleChannels[idx] || {};       // as rendered, before any unsaved edit
  var shownFreq = shown.frequency || shown.freq;
  postJson('/sdrcmd', {cmd: 'single_remove_channel', index: idx, freq: shownFreq})
    .then(function(d) {
      if (d.ok) {
        singleChannels = gatherChannelsFromUI();
        singleChannels.splice(idx, 1);
        _chFiltersOpen.clear();   // indices shift after a removal
        renderChannelList(singleChannels);
      } else {
        setStatus('single-apply-status', 'Error removing channel: ' + (d.error || 'unknown'), 'err');
        setTimeout(function() { setStatus('single-apply-status', ''); }, 3000);
      }
    });
}

function gatherChannelsFromUI() {
  var rows = document.querySelectorAll('#single-channel-list .ch-item');
  var channels = [];
  function numOr(el, parse, dflt) {
    var v = parse(el.value);
    return isNaN(v) ? dflt : v;
  }
  for (var i = 0; i < rows.length; i++) {
    var r = rows[i];
    var ch = {
      freq: parseFloat(r.querySelector('.ch-freq').value),
      modulation: r.querySelector('.ch-mod').value,
      squelch_threshold: parseInt(r.querySelector('.ch-sq').value),
      label: r.querySelector('.ch-label').value,
      ampfactor: numOr(r.querySelector('.ch-amp'), parseFloat, CH_FILTER_DEFAULTS.ampfactor),
      highpass: numOr(r.querySelector('.ch-hpf'), parseInt, CH_FILTER_DEFAULTS.highpass),
      lowpass: numOr(r.querySelector('.ch-lpf'), parseInt, CH_FILTER_DEFAULTS.lowpass),
      channel_bw: numOr(r.querySelector('.ch-bw'), parseInt, CH_FILTER_DEFAULTS.channel_bw),
      continuous: r.querySelector('.ch-cont').checked
    };
    var tau = r.querySelector('.ch-tau').value;
    if (tau !== '') ch.tau = parseInt(tau);   // '' = inherit the device De-emphasis
    channels.push(ch);
  }
  return channels;
}

/* ── Apply single settings ──────────────────────────────────────────── */

function applySingleSettings() {
  var btn = document.getElementById('single-apply-btn');
  btn.disabled = true;
  btn.textContent = 'Restarting...';
  setStatus('single-apply-status', 'Applying single-tuner settings...', 'working');
  var settings = {
    cmd: 'single_tune',
    centerfreq: parseFloat(document.getElementById('single-center-freq').value),
    sample_rate: parseFloat(document.getElementById('single-sample-rate').value),
    antenna: document.getElementById('single-antenna').value,
    correction: parseFloat(document.getElementById('single-correction').value),
    tau: parseInt(document.getElementById('single-tau').value),
    gain_mode: document.getElementById('single-gain-mode').value,
    agc_setpoint: parseInt(document.getElementById('single-agc-sp').value),
    rfgr: parseInt(document.getElementById('single-rfgr').value),
    ifgr: parseInt(document.getElementById('single-ifgr').value),
    bias_t: document.getElementById('single-biast').checked,
    rf_notch: document.getElementById('single-rfnotch').checked,
    dab_notch: document.getElementById('single-dabnotch').checked,
    iq_correction: document.getElementById('single-iqcorr').checked,
    external_ref: document.getElementById('single-extref').checked,
    channels: gatherChannelsFromUI()
  };
  postJson('/sdrcmd', settings)
    .then(function(d) {
      btn.disabled = false;
      btn.textContent = 'Apply and restart';
      if (d.ok) {
        setStatus('single-apply-status', 'Single tuner restarted successfully', 'ok');
        singleInitialLoad = true;
      } else {
        setStatus('single-apply-status', 'Error: ' + (d.error || 'unknown'), 'err');
      }
      setTimeout(function() { setStatus('single-apply-status', ''); }, 6000);
    })
    .catch(function() {
      btn.disabled = false;
      btn.textContent = 'Apply and restart';
      setStatus('single-apply-status', 'Network error', 'err');
    });
}

/* ── Auto center ────────────────────────────────────────────────────── */

function autoCenter() {
  var channels = gatherChannelsFromUI();
  if (channels.length === 0) return;
  var freqs = channels.map(function(c) { return c.freq; });
  var minF = Math.min.apply(null, freqs);
  var maxF = Math.max.apply(null, freqs);
  var center = (minF + maxF) / 2;
  var spread = maxF - minF;
  // Keep channels well inside the band (decimation filters roll off near the
  // edges): span x1.25 plus 50 kHz.
  var needed = spread * 1.25 + 0.050;
  var rates = [2.0];
  var bestRate = rates[rates.length - 1];
  for (var i = 0; i < rates.length; i++) {
    if (rates[i] >= needed) { bestRate = rates[i]; break; }
  }
  document.getElementById('single-center-freq').value = center.toFixed(3);
  var srSel = document.getElementById('single-sample-rate');
  for (var j = 0; j < srSel.options.length; j++) {
    if (Math.abs(parseFloat(srSel.options[j].value) - bestRate) < 0.001) {
      srSel.selectedIndex = j;
      break;
    }
  }
  setStatus('single-apply-status',
            'Auto: center=' + center.toFixed(3) + ' MHz, SR=' + bestRate + ' MHz (spread=' + spread.toFixed(3) + ' MHz)',
            'working');
  setTimeout(function() { setStatus('single-apply-status', ''); }, 5000);
}

/* ── Load single settings from status poll ──────────────────────────── */

function loadSingleSettingsToUI(d) {
  if (d.center_freq !== undefined) document.getElementById('single-center-freq').value = d.center_freq;
  if (d.sample_rate !== undefined) {
    var srSel = document.getElementById('single-sample-rate');
    for (var i = 0; i < srSel.options.length; i++) {
      if (Math.abs(parseFloat(srSel.options[i].value) - d.sample_rate) < 0.001) { srSel.selectedIndex = i; break; }
    }
  }
  if (d.antenna) document.getElementById('single-antenna').value = d.antenna;
  if (d.correction !== undefined) document.getElementById('single-correction').value = d.correction;
  if (d.tau !== undefined) {
    var tauSel = document.getElementById('single-tau');
    for (var i = 0; i < tauSel.options.length; i++) {
      if (parseInt(tauSel.options[i].value) === d.tau) { tauSel.selectedIndex = i; break; }
    }
  }
  if (d.gain_mode) { document.getElementById('single-gain-mode').value = d.gain_mode; toggleSingleGain(); }
  if (d.agc_setpoint !== undefined) { document.getElementById('single-agc-sp').value = d.agc_setpoint; document.getElementById('single-agc-sp-val').textContent = d.agc_setpoint + ' dB'; }
  if (d.rfgr !== undefined) { document.getElementById('single-rfgr').value = d.rfgr; document.getElementById('single-rfgr-val').textContent = d.rfgr; }
  if (d.ifgr !== undefined) { document.getElementById('single-ifgr').value = d.ifgr; document.getElementById('single-ifgr-val').textContent = d.ifgr; }
  if (d.bias_t !== undefined) document.getElementById('single-biast').checked = d.bias_t;
  if (d.rf_notch !== undefined) document.getElementById('single-rfnotch').checked = d.rf_notch;
  if (d.dab_notch !== undefined) document.getElementById('single-dabnotch').checked = d.dab_notch;
  if (d.iq_correction !== undefined) document.getElementById('single-iqcorr').checked = d.iq_correction;
  if (d.external_ref !== undefined) document.getElementById('single-extref').checked = d.external_ref;
  if (d.single_channels) renderChannelList(d.single_channels);
  else if (d.channels) renderChannelList(d.channels);
}

/* ── Dual-mode functions ────────────────────────────────────────────── */

function toggleGainSliders() {
  var mode = document.getElementById('sdr-gain-mode').value;
  document.getElementById('agc-settings').style.display = mode === 'agc' ? '' : 'none';
  document.getElementById('manual-gain-settings').style.display = mode === 'manual' ? '' : 'none';
}

function toggleGainSliders2() {
  var mode = document.getElementById('sdr2-gain-mode').value;
  document.getElementById('agc-settings2').style.display = mode === 'agc' ? '' : 'none';
  document.getElementById('manual-gain-settings2').style.display = mode === 'manual' ? '' : 'none';
}

function stepFreq(delta) {
  var el = document.getElementById('sdr-freq');
  el.value = Math.max(0.001, Math.min(2000, parseFloat(el.value) + delta)).toFixed(5).replace(/0+$/, '').replace(/\.$/, '');
}

function stepFreq2(delta) {
  var el = document.getElementById('sdr2-freq');
  el.value = Math.max(0.001, Math.min(2000, parseFloat(el.value) + delta)).toFixed(5).replace(/0+$/, '').replace(/\.$/, '');
}

function setSelectByValue(id, val) {
  var sel = document.getElementById(id);
  var best = -1, bestDiff = 1e9;
  for (var i = 0; i < sel.options.length; i++) {
    var diff = Math.abs(parseFloat(sel.options[i].value) - parseFloat(val));
    if (diff < bestDiff) { bestDiff = diff; best = i; }
  }
  if (best >= 0) sel.selectedIndex = best;
}

function gatherSettings() {
  return {
    frequency: parseFloat(document.getElementById('sdr-freq').value),
    modulation: document.getElementById('sdr-mod').value,
    gain_mode: document.getElementById('sdr-gain-mode').value,
    rfgr: parseInt(document.getElementById('sdr-rfgr').value),
    ifgr: parseInt(document.getElementById('sdr-ifgr').value),
    agc_setpoint: parseInt(document.getElementById('sdr-agc-sp').value),
    squelch_threshold: parseInt(document.getElementById('sdr-squelch').value),
    tau: parseInt(document.getElementById('sdr-tau').value),
    ampfactor: parseFloat(document.getElementById('sdr-ampfactor').value),
    lowpass: parseInt(document.getElementById('sdr-lowpass').value),
    highpass: parseInt(document.getElementById('sdr-highpass').value),
    channel_bw: parseFloat(document.getElementById('sdr-chbw').value),
    bias_t: document.getElementById('sdr-biast').checked,
    rf_notch: document.getElementById('sdr-rfnotch').checked,
    dab_notch: document.getElementById('sdr-dabnotch').checked,
    iq_correction: document.getElementById('sdr-iqcorr').checked,
    external_ref: document.getElementById('sdr-extref').checked,
    continuous: document.getElementById('sdr-continuous').checked,
    sample_rate: parseFloat(document.getElementById('sdr-sr').value),
    antenna: document.getElementById('sdr-ant').value,
    correction: parseFloat(document.getElementById('sdr-correction').value),
    frequency2: parseFloat(document.getElementById('sdr2-freq').value),
    modulation2: document.getElementById('sdr2-mod').value,
    gain_mode2: document.getElementById('sdr2-gain-mode').value,
    rfgr2: parseInt(document.getElementById('sdr2-rfgr').value),
    ifgr2: parseInt(document.getElementById('sdr2-ifgr').value),
    agc_setpoint2: parseInt(document.getElementById('sdr2-agc-sp').value),
    squelch_threshold2: parseInt(document.getElementById('sdr2-squelch').value),
    tau2: parseInt(document.getElementById('sdr2-tau').value),
    ampfactor2: parseFloat(document.getElementById('sdr2-ampfactor').value),
    lowpass2: parseInt(document.getElementById('sdr2-lowpass').value),
    highpass2: parseInt(document.getElementById('sdr2-highpass').value),
    channel_bw2: parseFloat(document.getElementById('sdr2-chbw').value),
    continuous2: document.getElementById('sdr2-continuous').checked,
  };
}

function loadSettingsToUI(d) {
  if (d.frequency !== undefined) document.getElementById('sdr-freq').value = d.frequency;
  if (d.modulation) document.getElementById('sdr-mod').value = d.modulation;
  if (d.gain_mode) { document.getElementById('sdr-gain-mode').value = d.gain_mode; toggleGainSliders(); }
  if (d.rfgr !== undefined) { document.getElementById('sdr-rfgr').value = d.rfgr; document.getElementById('rfgr-val').textContent = d.rfgr; }
  if (d.ifgr !== undefined) { document.getElementById('sdr-ifgr').value = d.ifgr; document.getElementById('ifgr-val').textContent = d.ifgr; }
  if (d.agc_setpoint !== undefined) { document.getElementById('sdr-agc-sp').value = d.agc_setpoint; document.getElementById('agc-sp-val').textContent = d.agc_setpoint + ' dB'; }
  if (d.squelch_threshold !== undefined) { document.getElementById('sdr-squelch').value = d.squelch_threshold; document.getElementById('sq-val').textContent = d.squelch_threshold == 0 ? 'Auto' : d.squelch_threshold + ' dBFS'; }
  if (d.tau !== undefined) setSelectByValue('sdr-tau', d.tau);
  if (d.ampfactor !== undefined) document.getElementById('sdr-ampfactor').value = d.ampfactor;
  if (d.lowpass !== undefined) document.getElementById('sdr-lowpass').value = d.lowpass;
  if (d.highpass !== undefined) document.getElementById('sdr-highpass').value = d.highpass;
  if (d.channel_bw !== undefined) document.getElementById('sdr-chbw').value = d.channel_bw;
  if (d.bias_t !== undefined) document.getElementById('sdr-biast').checked = d.bias_t;
  if (d.rf_notch !== undefined) document.getElementById('sdr-rfnotch').checked = d.rf_notch;
  if (d.dab_notch !== undefined) document.getElementById('sdr-dabnotch').checked = d.dab_notch;
  if (d.iq_correction !== undefined) document.getElementById('sdr-iqcorr').checked = d.iq_correction;
  if (d.external_ref !== undefined) document.getElementById('sdr-extref').checked = d.external_ref;
  if (d.continuous !== undefined) document.getElementById('sdr-continuous').checked = d.continuous;
  if (d.sample_rate !== undefined) setSelectByValue('sdr-sr', d.sample_rate);
  if (d.antenna) document.getElementById('sdr-ant').value = d.antenna;
  if (d.correction !== undefined) document.getElementById('sdr-correction').value = d.correction;
  if (d.frequency2 !== undefined) document.getElementById('sdr2-freq').value = d.frequency2;
  if (d.modulation2) document.getElementById('sdr2-mod').value = d.modulation2;
  if (d.gain_mode2) { document.getElementById('sdr2-gain-mode').value = d.gain_mode2; toggleGainSliders2(); }
  if (d.rfgr2 !== undefined) { document.getElementById('sdr2-rfgr').value = d.rfgr2; document.getElementById('rfgr2-val').textContent = d.rfgr2; }
  if (d.ifgr2 !== undefined) { document.getElementById('sdr2-ifgr').value = d.ifgr2; document.getElementById('ifgr2-val').textContent = d.ifgr2; }
  if (d.agc_setpoint2 !== undefined) { document.getElementById('sdr2-agc-sp').value = d.agc_setpoint2; document.getElementById('agc-sp2-val').textContent = d.agc_setpoint2 + ' dB'; }
  if (d.squelch_threshold2 !== undefined) { document.getElementById('sdr2-squelch').value = d.squelch_threshold2; document.getElementById('sq2-val').textContent = d.squelch_threshold2 == 0 ? 'Auto' : d.squelch_threshold2 + ' dBFS'; }
  if (d.tau2 !== undefined) setSelectByValue('sdr2-tau', d.tau2);
  if (d.ampfactor2 !== undefined) document.getElementById('sdr2-ampfactor').value = d.ampfactor2;
  if (d.lowpass2 !== undefined) document.getElementById('sdr2-lowpass').value = d.lowpass2;
  if (d.highpass2 !== undefined) document.getElementById('sdr2-highpass').value = d.highpass2;
  if (d.channel_bw2 !== undefined) document.getElementById('sdr2-chbw').value = d.channel_bw2;
  if (d.continuous2 !== undefined) document.getElementById('sdr2-continuous').checked = d.continuous2;
}

function applySettings() {
  if (!confirm('Apply and restart both tuners? Audio stops for about 12 seconds.')) return;
  var btn = document.getElementById('sdr-apply-btn');
  btn.disabled = true;
  btn.textContent = 'Restarting...';
  setStatus('sdr-apply-status', 'Starting SDR1 Master... then SDR2 Slave (~12s total)', 'working');
  var settings = gatherSettings();
  settings.cmd = 'tune';
  postJson('/sdrcmd', settings)
    .then(function(d) {
      btn.disabled = false;
      btn.textContent = 'Apply and restart both tuners';
      if (d.ok) {
        setStatus('sdr-apply-status', 'Both tuners restarted successfully', 'ok');
        initialLoad = true;
      } else {
        setStatus('sdr-apply-status', 'Error: ' + (d.error || 'unknown'), 'err');
      }
      setTimeout(function() { setStatus('sdr-apply-status', ''); }, 6000);
    })
    .catch(function() {
      btn.disabled = false;
      btn.textContent = 'Apply and restart both tuners';
      setStatus('sdr-apply-status', 'Network error', 'err');
    });
}

function sdrCmd(cmd) {
  postJson('/sdrcmd', {cmd: cmd})
    .then(function(d) {
      setStatus('sdr-apply-status', d.ok ? cmd + ' OK' : 'Error: ' + (d.error || ''), d.ok ? 'ok' : 'err');
      setTimeout(function() { setStatus('sdr-apply-status', ''); }, 3000);
    })
    .catch(function(e) {
      setStatus('sdr-apply-status', cmd + ' failed: ' + (e && e.message ? e.message : 'no answer'), 'err');
    });
}

function setProcBadge(id, running) {
  var el = document.getElementById(id);
  el.textContent = running ? 'Running' : 'Stopped';
  el.classList.toggle('running', running);
  el.classList.toggle('stopped', !running);
}

function setFreqDisplay(id, running, freq, secondary) {
  var el = document.getElementById(id);
  if (running) {
    el.textContent = parseFloat(freq || 0).toFixed(3) + ' MHz';
    el.classList.remove('inactive');
    el.classList.toggle('secondary', !!secondary);
  } else {
    el.textContent = '---.--- MHz';
    el.classList.add('inactive');
    el.classList.remove('secondary');
  }
}

createPoller('/sdrstatus', 1000, function(d) {
  var reportedMode = d.sdr_mode || 'dual';
  if (reportedMode !== currentMode) updateModeUI(reportedMode);

  if (currentMode === 'single') {
    setProcBadge('single-proc-badge', d.process_alive);
    setFreqDisplay('single-freq-display', d.process_alive, d.center_freq);
    document.getElementById('single-bw-badge').textContent = d.process_alive ? ((d.sample_rate || 0) + ' MHz BW') : '-- MHz BW';
    var sLvl = d.process_alive ? (d.audio_level || 0) : 0;
    var sPct = Math.min(100, Math.max(0, Math.round(sLvl)));
    setLvlClass('single-audio-bar', sPct);
    document.getElementById('single-audio-val').textContent = sPct + '%';
    var chLevels = [d.audio_level || 0, d.audio_level2 || 0];
    for (var ci = 0; ci < chLevels.length; ci++) {
      var bar = _chLevelEls.get(ci);
      if (!bar) { bar = document.getElementById('ch-level-' + ci); if (bar) _chLevelEls.set(ci, bar); }
      if (bar) {
        var p = d.process_alive ? Math.min(100, Math.max(0, Math.round(chLevels[ci]))) : 0;
        var lastW = _chLevelWidths.get(ci);
        if (lastW === undefined || Math.abs(p - lastW) > 1) {
          _chLevelWidths.set(ci, p);
          // Route through VU engine; bar.parentElement is the wrap with
          // class "vu" (added in markup). Engine does the colour zones.
          if (window.RG && RG.vu) RG.vu.set(bar.parentElement, p);
          else { bar.style.width = p + '%'; }
        }
      }
    }
    document.getElementById('single-stop-btn').disabled = !d.process_alive;
    updateBandViz(d);
    if (singleInitialLoad) { loadSingleSettingsToUI(d); singleInitialLoad = false; }
  } else {
    setProcBadge('sdr-proc-badge', d.process_alive);
    setFreqDisplay('sdr-freq-display', d.process_alive, d.frequency);
    document.getElementById('sdr-mod-badge').textContent = d.process_alive ? ((d.modulation || '--').toUpperCase()) : '--';

    setProcBadge('sdr2-proc-badge', d.process_alive);
    setFreqDisplay('sdr2-freq-display', d.process_alive, d.frequency2, true);
    document.getElementById('sdr2-mod-badge').textContent = d.process_alive ? ((d.modulation2 || '--').toUpperCase()) : '--';

    document.getElementById('sdr-stop-btn').disabled = !d.process_alive;

    var lvl = d.process_alive ? (d.audio_level || 0) : 0;
    var pct = Math.min(100, Math.max(0, Math.round(lvl)));
    setLvlClass('sdr-audio-bar', pct);
    document.getElementById('sdr-audio-val').textContent = pct + '%';

    var lvl2 = d.process_alive ? (d.audio_level2 || 0) : 0;
    var pct2 = Math.min(100, Math.max(0, Math.round(lvl2)));
    setLvlClass('sdr2-audio-bar', pct2);
    document.getElementById('sdr2-audio-val').textContent = pct2 + '%';

    if (initialLoad) { loadSettingsToUI(d); initialLoad = false; }
  }
});

// ── Channel activity ────────────────────────────────────────────────────────
// When each recorded SDR bus had audio, from the loop recorder's stored
// waveform — so the depth is the recorder's retention, and a bus that is
// not being recorded has no row.
var SA_BINS = 240, _saHours = 6, _saTimer = null, _saGen = 0;
try { var _sh = parseInt(localStorage.getItem('rg.sdrActHours'), 10); if (_sh === 1 || _sh === 6 || _sh === 24) _saHours = _sh; } catch (e) {}
function sdrActLoad() {
  var gen = ++_saGen, end = Date.now(), start = end - _saHours * 3600000;
  document.querySelectorAll('#sdr-act-range button').forEach(function(b) { b.classList.toggle('on', parseInt(b.getAttribute('data-h'), 10) === _saHours); });
  RGC.loopActivity(start, end, SA_BINS).then(function(rows) {
    if (gen !== _saGen) return;
    rows = rows.filter(function(r) { return /^sdr/i.test(r.id); });
    var card = document.getElementById('sdr-act-card'), box = document.getElementById('sdr-act-rows');
    card.style.display = rows.length ? '' : 'none';
    if (!rows.length) return;
    box.innerHTML = rows.map(function(r) {
      return '<div class="sa-row"><span class="sa-name">' + RGC.esc(r.name) + (r.freq ? ' <span class="sa-freq">' + RGC.esc(r.freq) + '</span>' : '')
           + '</span><span class="sa-strip"></span><span class="sa-sum">' + (r.busyPct == null ? 'no data' : r.busyPct.toFixed(r.busyPct < 10 ? 1 : 0) + '% busy') + '</span></div>';
    }).join('');
    box.querySelectorAll('.sa-strip').forEach(function(el, i) {
      RGC.strip(el, {start: start, end: end, bins: rows[i].bins,
        paint: function(b) { return b > 0 ? {color: '--t-ok', alpha: Math.min(1, 0.3 + b / 70)} : null; },
        describe: function(b) { return b > 0 ? 'audio, peak ' + b + '%' : 'quiet'; }});
    });
    RGC.timeAxis(document.getElementById('sdr-act-axis'), start, end);
  });
  clearTimeout(_saTimer);
  _saTimer = setTimeout(sdrActLoad, _saHours === 1 ? 30000 : _saHours === 6 ? 120000 : 300000);
}
document.getElementById('sdr-act-range').addEventListener('click', function(e) {
  var h = parseInt(e.target.getAttribute('data-h'), 10); if (!h) return;
  _saHours = h; try { localStorage.setItem('rg.sdrActHours', String(h)); } catch (x) {}
  sdrActLoad();
});
sdrActLoad();
