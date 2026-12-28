// Script for dash_endpoints.html (moved out of the page, 2026-12).
// ══ Gateway Link ═══════════════════════════════════════════════════════════
window._lastLinkEndpoints = [];
function linkCmd(ep, cmd){ cmd.endpoint=ep; return postJson('/linkcmd',cmd).catch(function(){return{};}); }
// Link PTT is hold-to-talk (holdToTalk in common.js): keyed only while held,
// with the gateway's dead-man behind it. It used to toggle from a state this
// page guessed, so a stale page could key when you meant to release.
var _epPtt = {};      // endpoint name -> holdToTalk handle
function _bindLinkPtt(root) {
  _epPtt = {};
  root.querySelectorAll('[data-ptt-ep]').forEach(function(b) {
    var ep = b.dataset.pttEp;
    _epPtt[ep] = holdToTalk(b, function(state, keepalive, id) {
      return postJson('/linkcmd', {endpoint: ep, cmd: 'ptt_hold', state: state, keepalive: keepalive, hold: id});
    }, {onError: function(e) { if (window.showToast) showToast(ep + ' PTT: ' + e, 'err'); }});
  });
}
function fmtDb(v){ v=parseInt(v)||0; return (v>0?'+':'')+v+' dB'; }
// The readout follows the thumb while dragging (it used to change only when
// the card was next rebuilt, so it showed the old value mid-drag).
function linkGain(ep,cmd,db,el){
  linkCmd(ep,{cmd:cmd,db:parseInt(db)});
  if(el&&el.nextElementSibling) el.nextElementSibling.textContent=fmtDb(db);
}
function linkMuteToggle(ep,dir){ postJson('/mixer',{action:'toggle',source:'link_'+dir+':'+ep}).catch(function(){}); }
function restartEndpoint(name) {
  if(!confirm('Restart endpoint "'+name+'"?')) return;
  postJson('/linkcmd',{endpoint:name,cmd:'restart'}).then(function(){ showToast(name+' restarting...','info'); }).catch(function(e){ showToast('Restart failed: '+e,'error'); });
}
function rebootEndpointHost(name) {
  if(!confirm('Reboot host for endpoint "'+name+'"?\n\nThis will reboot the remote machine.')) return;
  postJson('/linkcmd',{endpoint:name,cmd:'reboot_host'}).then(function(){ showToast(name+' host rebooting...','info'); }).catch(function(e){ showToast('Reboot failed: '+e,'error'); });
}

// Ask each endpoint to refresh its status payload periodically.
function _pollLinkEndpoints() {
  if(!window._lastLinkEndpoints||!window._lastLinkEndpoints.length) return;
  for(var _ei=0;_ei<window._lastLinkEndpoints.length;_ei++) postJson('/linkcmd',{endpoint:window._lastLinkEndpoints[_ei].name,cmd:'status'}).catch(function(){});
}
setInterval(_pollLinkEndpoints, 10000);

// The card skeleton (head + controls, with sliders) is rebuilt only when
// endpoint identity/connection/PTT/mute state changes — rebuilding it every
// poll would fight slider drags. The status row inside each card IS updated
// every poll (string-diffed), and VU levels go through RG.vu every poll.
var _lastLciKey = '';
var _lastEpStatusHTML = {};

function _epSafeId(name){ return name.replace(/[^\w-]/g,'_'); }

function _epCardSkeleton(le) {
  var ename = le.name, sid = _epSafeId(ename);
  var est = le.endpoint_status || {};
  var connCls = le.connected ? 'green' : 'red';
  var rxGain = (est.rx_gain_db !== undefined) ? est.rx_gain_db : 0;
  var txGain = (est.tx_gain_db !== undefined) ? est.tx_gain_db : 0;
  var h = '<div class="ep-head">'
    + '<span class="ep-tags"><span class="st-val white ep-name">'+esc(ename)+'</span>'
    + '<span class="tag">'+esc(le.plugin||'')+'</span>'
    + '<span class="tag '+(le.via_tunnel?'warn':'ok')+'">'+(le.via_tunnel?'CF':'LAN')+'</span>'
    + '<span class="'+connCls+'">'+(le.connected?'connected':'offline')+'</span></span>'
    + '<span class="ep-tool">'
    + '<button class="rb rb-sm" title="Restart endpoint script" aria-label="Restart '+esc(ename)+' endpoint script" data-ep="'+esc(ename)+'" onclick="restartEndpoint(this.dataset.ep)"><span class="icon icon-refresh"></span></button>'
    + '<button class="rb rb-sm" title="Reboot host" aria-label="Reboot '+esc(ename)+' host" data-ep="'+esc(ename)+'" onclick="rebootEndpointHost(this.dataset.ep)" style="margin-left:2px">&#x23FB;</button>'
    + '</span></div>'
    + '<div class="st-row" id="ep-status-'+sid+'"></div>'
    + '<div class="ep-hist" id="ep-hist-'+sid+'">'
    +   '<span class="ep-hist-lbl">24h link</span><span class="ep-hist-strip"></span><span class="ep-hist-sum">--</span>'
    +   '<span class="ep-hist-lbl">Ping</span><span class="ep-hist-ping"></span><span class="ep-hist-sum ep-ping-now">--</span>'
    + '</div>'
    + '<div class="link-ctrl-sep link-body">';
  if (le.capabilities && le.capabilities.ptt)
    h += '<button class="link-ptt" data-ptt-ep="'+esc(ename)+'" title="Hold to talk" aria-label="Hold to talk on '+esc(ename)+'">PTT</button>';
  if (le.capabilities && le.capabilities.ptt && le.capabilities.audio_tx)
    h += '<span class="ep-tones" data-tones="'+esc(ename)+'"></span>';
  h += '<div class="link-col">'
    + '<div class="link-row link-dir"><span class="link-label">RX</span>'
    +   '<div class="link-bar vu vu-tone-mono" data-vu-rx="'+esc(ename)+'"><div class="link-fill rx"></div></div>'
    +   '<span class="link-ctl">'
    +     '<button data-ep="'+esc(ename)+'" onclick="linkMuteToggle(this.dataset.ep,&quot;rx&quot;)" class="'+(le.rx_muted?'link-mute on':'link-mute')+'" aria-pressed="'+(le.rx_muted?'true':'false')+'" aria-label="Mute '+esc(ename)+' RX" title="Mute RX">'+(le.rx_muted?'Muted':'Mute')+'</button>'
    +     '<input type="range" min="-20" max="20" step="1" value="'+rxGain+'" class="link-slider" aria-label="'+esc(ename)+' RX gain" title="RX gain" data-ep="'+esc(ename)+'" oninput="linkGain(this.dataset.ep,&quot;rx_gain&quot;,this.value,this)">'
    +     '<span class="link-gain-val">'+fmtDb(rxGain)+'</span>'
    +   '</span></div>'
    + '<div class="link-row link-dir"><span class="link-label">TX</span>'
    +   '<div class="link-bar vu vu-tone-mono" data-vu-tx="'+esc(ename)+'"><div class="link-fill tx"></div></div>'
    +   '<span class="link-ctl">'
    +     '<button data-ep="'+esc(ename)+'" onclick="linkMuteToggle(this.dataset.ep,&quot;tx&quot;)" class="'+(le.tx_muted?'link-mute on':'link-mute')+'" aria-pressed="'+(le.tx_muted?'true':'false')+'" aria-label="Mute '+esc(ename)+' TX" title="Mute TX">'+(le.tx_muted?'Muted':'Mute')+'</button>'
    +     '<input type="range" min="-20" max="20" step="1" value="'+txGain+'" class="link-slider" aria-label="'+esc(ename)+' TX gain" title="TX gain" data-ep="'+esc(ename)+'" oninput="linkGain(this.dataset.ep,&quot;tx_gain&quot;,this.value,this)">'
    +     '<span class="link-gain-val">'+fmtDb(txGain)+'</span>'
    +   '</span></div>'
    + '</div></div>';
  return h;
}

function _epStatusRow(le) {
  var est = le.endpoint_status || {};
  var it = [];
  // Percentage readout with green/amber/red thresholds (warn, err).
  // Each gets a small gauge beside the number so four endpoints can be compared at a glance.
  function gauge(frac, tone) { return '<span class="mini-bar"><i class="'+tone+'" style="width:'+Math.round(Math.min(Math.max(frac,0),1)*100)+'%"></i></span>'; }
  function pct(v, warn, err) { var c = v > err ? 'red' : v > warn ? 'yellow' : 'green'; return stVal(v + '%', c) + gauge(v/100, c); }
  if(est.model) it.push(stItem('Type', stVal(esc(est.model), 'white')));
  if(est.hostname) it.push(stItem('Host', stVal(esc(est.hostname), 'white')));
  if(le.addr) it.push(stItem('IP', stVal(esc(le.addr.split(':')[0]), 'white')));
  if(le.ping_ms>=0) it.push(stItem('Ping', stVal(le.ping_ms + 'ms', 'white')));
  if(est.net_iface) it.push(stItem('NIC', stVal(esc(est.net_iface), 'white')));
  var _ver=(est.code_version||'').substring(0,8);
  if(_ver) it.push(stItem('Ver', stVal(esc(_ver), 'white')));
  if(est.serial_connected!==undefined) it.push(stItem('Serial', stYesNo(est.serial_connected)));
  if(est.radio_on!==undefined) it.push(stItem('Radio', stVal(est.radio_on?'On':'Off', est.radio_on?'green':'yellow')));
  if(est.bluetooth!==undefined) it.push(stItem('BT', stYesNo(est.bluetooth)));
  if(est.audio_connected!==undefined) it.push(stItem('Audio', stYesNo(est.audio_connected)));
  if(est.transmitting!==undefined) it.push(stItem('TX', stOnOff(est.transmitting)));
  if(est.battery_level!==undefined) it.push(stItem('Batt', stVal(est.battery_level, est.battery_level>1?'green':'red')));
  if(est.mode!=null) it.push(stItem('Mode', stVal(est.mode==='audio'?'Audio':'Data', est.mode==='audio'?'green':'yellow')));
  if(est.hid_connected!==undefined) it.push(stItem('HID', stVal(est.hid_connected?'Yes':'No', est.hid_connected?'green':est.mode==='data'?'yellow':'red')));
  if(est.ptt_active!==undefined) it.push(stItem('PTT', stOnOff(est.ptt_active)));
  if(est.tx_allow_hf!==undefined) it.push(stItem('HF TX', stVal(est.tx_allow_hf?'Enabled':'Blocked', est.tx_allow_hf?'green':'red')));
  if(est.tx_allow_vu!==undefined) it.push(stItem('V/U TX', stVal(est.tx_allow_vu?'Enabled':'Blocked', est.tx_allow_vu?'green':'red')));
  if(est.input_active!==undefined&&est.audio_connected===undefined)
    it.push(stItem('Audio', stVal((est.input_active?'In':'—')+'/'+(est.output_active?'Out':'—'),
                                  est.input_active&&est.output_active?'green':'red')));
  if(est.gate_enabled!==undefined) it.push(stItem('Gate', stVal(est.gate_open?'Open':'Closed', est.gate_open?'green':'yellow')));
  if(est.rx_gain_db!==undefined) it.push(stItem('RX', stVal((est.rx_gain_db>=0?'+':'')+est.rx_gain_db.toFixed(1)+' dB', 'white')));
  if(est.tx_gain_db!==undefined) it.push(stItem('TX', stVal((est.tx_gain_db>=0?'+':'')+est.tx_gain_db.toFixed(1)+' dB', 'white')));
  if(est.cpu_pct!==undefined) it.push(stItem('CPU', pct(est.cpu_pct, 50, 80)));
  if(est.cpu_temp_c!==undefined) it.push(stItem('Temp', stVal(est.cpu_temp_c+'&deg;', est.cpu_temp_c>70?'red':est.cpu_temp_c>55?'yellow':'green')
       + gauge((est.cpu_temp_c-30)/60, est.cpu_temp_c>70?'red':est.cpu_temp_c>55?'yellow':'green')));
  if(est.ram_pct!==undefined) it.push(stItem('RAM', pct(est.ram_pct, 70, 85)));
  if(est.disk_pct!==undefined) it.push(stItem('Disk', pct(est.disk_pct, 75, 90)));
  if(est.uptime!==undefined) it.push(stItem('Up', stVal(Math.floor(est.uptime/3600)+'h'+Math.floor((est.uptime%3600)/60)+'m', 'white')));
  if(est.band&&Array.isArray(est.band)){
    var _isDual=(est.dual_band===0),_ab=(est.active_band||0),_tx=!!est.transmitting;
    for(var b=0;b<est.band.length;b++){
      if(!_isDual&&b!==_ab)continue;
      var bd=est.band[b];
      if(!bd.frequency)continue;
      var _isActive=(_isDual&&b===_ab)||!_isDual;
      var _fc=(_tx&&_isActive)?'red':(_isDual&&b===_ab?'yellow':'cyan');
      it.push(stItem('Band '+(b===0?'A':'B'), stVal(esc(bd.frequency)+' MHz', _fc)));
    }
  }
  return it.join('');
}

createStatusPoller(function(s) {
  handleNotifications(s);
  renderDisplays(s);
  var linkPanel = document.getElementById('link-panel');
  if (!s.link_enabled) { linkPanel.style.display = 'none'; return; }
  linkPanel.style.display = '';
  var eps = s.link_endpoints || [];
  window._lastLinkEndpoints = eps;
  var list = document.getElementById('link-list');

  if (!eps.length) {
    if (_lastLciKey !== 'empty') {
      _lastLciKey = 'empty'; _lastEpStatusHTML = {};
      list.innerHTML = '<div class="empty empty-live"><span class="empty-glyph">&#9675;</span>No endpoints connected<span class="empty-hint">Waiting for remote radio to come online</span></div>';
    }
    document.getElementById('link-status-badge').innerHTML = '<span class="dim">No endpoints</span>';
    return;
  }

  // Rebuild card skeletons only when identity/connection/PTT/mute changes.
  var lciKey = JSON.stringify(eps.map(function(e){
    // PTT is updated in place below: a rebuild would swap the button out
    // from under a finger that is holding it.
    return {n:e.name, c:e.connected, m:e.rx_muted, m2:e.tx_muted, t:e.via_tunnel};
  }));
  if (lciKey !== _lastLciKey) {
    _lastLciKey = lciKey; _lastEpStatusHTML = {};
    var h = '';
    for (var i = 0; i < eps.length; i++) {
      h += '<div class="ep-card'+(eps[i].connected?'':' offline')+'">'+_epCardSkeleton(eps[i])+'</div>';
    }
    list.innerHTML = h;
    _bindLinkPtt(list);
    toneButtons(list);
  }

  var connected = eps.filter(function(e){ return e.connected; }).length;
  document.getElementById('link-status-badge').innerHTML =
    '<span class="'+(connected?'green':'red')+'">'+connected+' / '+eps.length+' connected</span>';

  // Per-poll updates: status rows (string-diffed) + VU levels.
  for (var i = 0; i < eps.length; i++) {
    var le = eps[i], sid = _epSafeId(le.name);
    var row = document.getElementById('ep-status-' + sid);
    if (row) {
      var eh = _epStatusRow(le);
      if (_lastEpStatusHTML[sid] !== eh) { _lastEpStatusHTML[sid] = eh; row.innerHTML = eh; }
    }
    epHistDraw(le, sid);
    var _pb = list.querySelector('[data-ptt-ep="' + CSS.escape(le.name) + '"]');
    if (_pb) {
      var _held = _epPtt[le.name] && _epPtt[le.name].isHeld();
      _pb.classList.toggle('on', !!le.ptt_active || _held);
      setText(_pb, le.ptt_active ? 'PTT ON' : 'PTT');
    }
    var _rxEl = document.querySelector('[data-vu-rx="' + le.name + '"]');
    var _txEl = document.querySelector('[data-vu-tx="' + le.name + '"]');
    if (_rxEl && window.RG && RG.vu) RG.vu.set(_rxEl, le.level || 0);
    if (_txEl && window.RG && RG.vu) RG.vu.set(_txEl, le.tx_level || 0);
  }
});

// ── Display endpoints (screens; no audio, so no meters or mutes) ────────
var _lastDisplayHTML = '';
function renderDisplays(s) {
  var list = s.link_displays || [];
  var panel = document.getElementById('display-panel');
  panel.style.display = list.length ? '' : 'none';
  if (!list.length) return;
  var h = list.map(function(d, i) {
    var st = d.endpoint_status || {}, p = st.panel || {};
    var n = esc(d.name);
    function row(label, value) {
      return stItem(label, stVal(esc(String(value)), 'white'));
    }
    var doing = !p.running ? 'not running' : p.listening ? 'playing ' + p.listening.toUpperCase() : 'idle';
    var items = row('Panel', doing);
    if (p.running && p.output) items += row('Audio', p.output + (p.muted ? ' (muted)' : ' ' + p.volume + '%'));
    if (st.cpu_temp_c !== undefined) items += row('Temp', st.cpu_temp_c + ' C');
    if (st.cpu_pct !== undefined) items += row('CPU', st.cpu_pct + '%');
    if (st.ram_pct !== undefined) items += row('RAM', st.ram_pct + '%');
    if (st.disk_pct !== undefined) items += row('Disk', st.disk_pct + '%');
    items += row('Address', st.net_ip || (d.addr || '').split(':')[0]);
    return '<div class="ep-card"><div class="ep-head">'
      + '<span class="ep-tags"><span class="st-val white ep-name">'+n+'</span></span>'
      + '<span class="ep-tool">'
      + '<button class="rb rb-sm" title="Restart endpoint script" aria-label="Restart '+n+' endpoint script" data-ep="'+n+'" onclick="restartEndpoint(this.dataset.ep)"><span class="icon icon-refresh"></span></button> '
      + '<button class="rb rb-sm rb-danger" title="Reboot the display" data-ep="'+n+'" onclick="rebootEndpointHost(this.dataset.ep)">Reboot</button>'
      + '</span></div><div class="st-row">'+items+'</div></div>';
  }).join('');
  if (h !== _lastDisplayHTML) { _lastDisplayHTML = h; document.getElementById('display-list').innerHTML = h; }
  document.getElementById('display-badge').innerHTML = '<span class="green">' + list.length + ' connected</span>';
}

// ── Per-endpoint history: 24 h link strip + ping trend ──────────────────────
// Link state comes from Prometheus (rg_link_endpoint_up). Ping history uses
// rg_link_endpoint_ping_ms when the gateway records it, otherwise what this
// page has seen since it was opened.
var EP_BINS = 240, _epUp = {}, _epUpWin = null, _epPingHist = {}, _epPingRoll = {}, _epPingAt = {};
function epHistLoad() {
  var end = Date.now(), start = end - 86400000, binMs = (end - start) / EP_BINS;
  RGC.prom('min_over_time(rg_link_endpoint_up[' + Math.round(binMs / 1000) + 's])', start / 1000, end / 1000, binMs / 1000).then(function(res) {
    _epUp = {}; _epUpWin = {start: start, end: end};
    res.forEach(function(r) {
      var bins = new Array(EP_BINS), up = 0, n = 0;
      r.points.forEach(function(p) {
        var k = Math.min(EP_BINS - 1, Math.max(0, Math.floor((p[0] - start) / binMs)));
        bins[k] = bins[k] === undefined ? p[1] : Math.min(bins[k], p[1]);
      });
      for (var i = 0; i < EP_BINS; i++) if (bins[i] !== undefined) { n++; if (bins[i] >= 0.5) up++; }
      _epUp[r.metric.endpoint] = {bins: bins, sum: n ? (up / n * 100).toFixed(up === n ? 0 : 1) + '% up' : 'no data', drawn: false};
    });
  });
  RGC.prom('rg_link_endpoint_ping_ms', end / 1000 - 3600, end / 1000, 30).then(function(res) {
    _epPingHist = {};
    res.forEach(function(r) { if (r.points.length > 1) _epPingHist[r.metric.endpoint] = r.points; });
  });
}
epHistLoad(); setInterval(epHistLoad, 300000);
function epHistDraw(le, sid) {
  var box = document.getElementById('ep-hist-' + sid); if (!box) return;
  var stripEl = box.querySelector('.ep-hist-strip'), u = _epUp[le.name];
  // A thin gray line with red blocks for outages: a filled green bar here reads as
  // a second RX meter.
  // Redraw when new data arrived or the card skeleton was rebuilt.
  if (u && (!u.drawn || !stripEl._rgc)) {
    u.drawn = true;
    RGC.strip(stripEl, {start: _epUpWin.start, end: _epUpWin.end, bins: u.bins,
      paint: function(b){ return b >= 0.5 ? {color: '--t-text-mute', px: 2} : {color: '--t-err', minW: 3}; },
      describe: function(b){ return b >= 0.5 ? 'connected' : 'down'; }});
    setText(box.querySelector('.ep-hist-sum'), u.sum);
  }
  var roll = _epPingRoll[le.name] || (_epPingRoll[le.name] = RGC.rolling(720));
  var now = Date.now();
  if (le.ping_ms >= 0 && now - (_epPingAt[le.name] || 0) >= 5000) {
    _epPingAt[le.name] = now; roll.push(le.ping_ms);
    var pingEl = box.querySelector('.ep-hist-ping');
    pingEl.title = _epPingHist[le.name] ? 'Last hour' : 'Since this page was opened';
    RGC.spark(pingEl, _epPingHist[le.name] || roll.points(), {fmt: function(v){ return v.toFixed(1) + ' ms'; }, min: 0, minSpan: 5});
    setText(box.querySelector('.ep-ping-now'), le.ping_ms + ' ms');
  }
}

// ══ Transcribe workers ══════════════════════════════════════════════════════
// Same card grammar as the link endpoints above: head with identity tags,
// st-row of readouts. Workers dial in like link endpoints do, so a worker
// row reads the same way an endpoint row does.
// since=2100 → status payload only, no transcript results.
var _lastWkHTML = '';
createPoller('/transcriptions?since=4102444800', 5000, function(d) {
  var st = d.status || {};
  var panel = document.getElementById('workers-panel');
  if (!st.running) { panel.style.display = 'none'; return; }
  panel.style.display = '';

  var workers = st.workers || [];
  var reg = st.registration || {};
  var regByUrl = {};
  (reg.workers || []).forEach(function(w){ regByUrl[w.url] = w; });

  var ready = workers.filter(function(w){ return w.model_loaded && (w.type !== 'remote' || w.reachable); }).length;
  document.getElementById('wk-badge').innerHTML =
    '<span class="'+(workers.length && ready === workers.length ? 'green' : ready ? 'yellow' : 'red')+'">'
    + ready + ' / ' + workers.length + ' ready</span> &middot; ' + esc(st.mode || '');

  var h = '';
  if (!workers.length) {
    h = '<div class="empty empty-live"><span class="empty-glyph">&#9675;</span>No workers in pool'
      + '<span class="empty-hint">' + (reg.allowed ? 'Waiting for workers to register' : 'Self-registration is disabled') + '</span></div>';
  } else {
    for (var i = 0; i < workers.length; i++) {
      var w = workers[i];
      var statusTxt, statusCls;
      if (!w.model_loaded)                          { statusTxt = 'loading';     statusCls = 'warn'; }
      else if (w.type === 'remote' && !w.reachable) { statusTxt = 'unreachable'; statusCls = 'err'; }
      else                                          { statusTxt = 'ready';       statusCls = 'ok'; }
      var urlLabel = (w.url || '').replace(/^https?:\/\//, '');
      var who = w.type === 'local' ? 'local' : (w.name && w.name !== w.url) ? w.name : urlLabel;
      var regInfo = w.url ? regByUrl[w.url] : null;

      h += '<div class="ep-card">';
      h += '<div class="ep-head"><span class="ep-tags">'
        + '<span class="st-val white ep-name">'+esc(who)+'</span>'
        + '<span class="tag">'+esc((w.engine||'').toUpperCase())+'</span>'
        + (w.registered ? '<span class="tag accent" title="Self-registered">self-reg</span>' : '')
        + '<span class="tag '+statusCls+'">'+statusTxt+'</span>'
        + '</span></div>';
      var it = [];
      it.push(stItem('Model', stVal(esc(w.model_key||'—'), 'white')));
      it.push(stItem('Done', stVal(w.dispatched!=null?w.dispatched:0, 'white')));
      it.push(stItem('Active', stVal(w.inflight||0, (w.inflight||0)>0?'cyan':'dim')));
      if (w.avg_ratio != null) it.push(stItem('Ratio', stVal(w.avg_ratio+'x', w.avg_ratio<1?'green':w.avg_ratio<=3?'yellow':'red')));
      if (w.ram_mb != null) it.push(stItem('RAM', stVal(w.ram_mb+' MB', 'white')));
      if (w.cpu_temp_c != null) it.push(stItem('Temp', stVal(w.cpu_temp_c+'&deg;', w.cpu_temp_c<75?'green':w.cpu_temp_c<90?'yellow':'red')));
      if (w.fan_rpm != null) it.push(stItem('Fan', stVal(w.fan_rpm+' RPM', 'white')));
      if (w.uptime_secs != null) it.push(stItem('Up', stVal(fmtSecs(w.uptime_secs), 'white')));
      if (w.type === 'remote') {
        it.push(stItem('URL', stVal(esc(urlLabel), 'white')));
        if (w.last_poll_age != null) it.push(stItem('Polled', stVal(Math.round(w.last_poll_age)+'s ago', w.last_poll_age<30?'white':'yellow')));
        if (regInfo) it.push(stItem('Heartbeat', stVal(Math.round(regInfo.last_seen_secs)+'s ago', regInfo.last_seen_secs<60?'green':'yellow')));
      }
      h += stRow(it);
      if (w.last_switch_error) h += '<div class="st-line err">'+esc(w.last_switch_error)+'</div>';
      h += '</div>';
    }
  }
  if (h !== _lastWkHTML) { _lastWkHTML = h; document.getElementById('wk-list').innerHTML = h; }

  var foot = document.getElementById('wk-foot');
  var cnt = reg.counters || {};
  if (reg.allowed !== undefined) {
    foot.style.display = '';
    foot.textContent = 'Self-registration ' + (reg.allowed ? 'on' : 'off')
      + ' · TTL ' + (reg.ttl_secs || '—') + 's'
      + ' · accepted ' + (cnt.accepted || 0)
      + (cnt.expired ? ' · expired ' + cnt.expired : '')
      + (cnt.rejected ? ' · rejected ' + cnt.rejected : '');
  } else foot.style.display = 'none';
});

// ══ Offload workers (denoise + TTS) ════════════════════════════════════════
// Self-registered like the transcribe workers; settings live on /denoise.
var _lastOfHTML = '';
createPoller('/workers', 5000, function(d) {
  var pool = d.pool || {};
  var dn = (pool.denoise || {}).workers || [], tts = (pool.tts || {}).workers || [];
  var streams = d.denoise || [], ttsSt = d.tts || {};
  var panel = document.getElementById('offload-panel');
  panel.style.display = '';
  var n = dn.length + tts.length;
  document.getElementById('of-badge').innerHTML = '<span class="' + (n ? 'green' : 'dim') + '">'
    + dn.length + ' denoise &middot; ' + tts.length + ' TTS</span>';
  var h = '';
  if (!n) {
    h = '<div class="empty empty-live"><span class="empty-glyph">&#9675;</span>No offload workers'
      + '<span class="empty-hint">Start tools/denoise_worker.py or tools/tts_worker.py on another box</span></div>';
  }
  var all = dn.map(function(w){ return ['denoise', w]; }).concat(tts.map(function(w){ return ['tts', w]; }));
  all.forEach(function(kw, i) {
    var kind = kw[0], w = kw[1], m = w.meta || {};
    var fresh = w.age_s < 60;
    h += '<div class="ep-card">';
    h += '<div class="ep-head"><span class="ep-tags">'
      + '<span class="st-val white ep-name">' + esc(w.name) + '</span>'
      + '<span class="tag">' + (kind === 'denoise' ? 'DENOISE' : 'TTS') + '</span>'
      + '<span class="tag accent" title="Self-registered">self-reg</span>'
      + '<span class="tag ' + (m.model_loaded === false ? 'warn' : fresh ? 'ok' : 'warn') + '">'
      + (m.model_loaded === false ? 'loading' : 'ready') + '</span>'
      + '</span></div>';
    var it = [];
    it.push(stItem('URL', stVal(esc(w.url.replace(/^\w+:\/\//, '')), 'white')));
    it.push(stItem('Heartbeat', stVal(Math.round(w.age_s) + 's ago', fresh ? 'green' : 'yellow')));
    if (kind === 'denoise') {
      it.push(stItem('Streams', stVal((m.streams || 0) + ' / ' + (m.max_streams || '?'), (m.streams || 0) ? 'cyan' : 'dim')));
    } else {
      if (m.requests != null) it.push(stItem('Requests', stVal(m.requests, 'white')));
      if (m.errors) it.push(stItem('Errors', stVal(m.errors, 'red')));
    }
    if (m.cpu_temp_c != null) it.push(stItem('Temp', stVal(m.cpu_temp_c + '&deg;', m.cpu_temp_c < 80 ? 'green' : m.cpu_temp_c < 87 ? 'yellow' : 'red')));
    if (m.loadavg != null) it.push(stItem('Load', stVal(m.loadavg + (m.cpus ? ' / ' + m.cpus : ''), 'white')));
    if (m.fan_rpm != null) it.push(stItem('Fan', stVal(m.fan_rpm + ' RPM', 'white')));
    h += stRow(it);
    if (kind === 'denoise') {
      streams.filter(function(s){ return s.worker === w.name; }).forEach(function(s) {
        var c = s.counts || {}, miss = (c.timeout || 0) + (c.down || 0) + (c.error || 0);
        h += '<div class="st-line">' + esc(String(s.bus).replace(/^bus_/, '')) + ': '
          + '<span class="' + (s.connected ? 'green' : 'red') + '">' + (s.connected ? 'connected' : 'down') + '</span>'
          + (s.rtt_ms_avg != null ? ' &middot; ' + s.rtt_ms_avg + ' ms rtt (max ' + s.rtt_ms_max + ')' : '')
          + ' &middot; ' + (c.ok || 0) + ' ok'
          + (miss ? ' &middot; <span class="yellow">' + miss + ' dry</span>' : '') + '</div>';
      });
    }
    h += '</div>';
  });
  if (h !== _lastOfHTML) { _lastOfHTML = h; document.getElementById('of-list').innerHTML = h; }
  var foot = 'Denoise settings: Audio &rarr; <a href="/denoise">Denoise</a>';
  if (ttsSt && ttsSt.remote != null) foot += ' &middot; TTS: ' + ttsSt.remote + ' remote, '
    + (ttsSt.fallback || 0) + ' fell back, ' + (ttsSt.local || 0) + ' local';
  var f = document.getElementById('of-foot'); if (f.innerHTML !== foot) f.innerHTML = foot;
});
