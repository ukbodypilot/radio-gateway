// Script for dashboard.html (moved out of the page, 2026-12).
// ── Annunciator chip update ──
// state: 'ok' | 'warn' | 'err' | 'off'; live adds the heartbeat pulse.
function setChip(id, state, val, live) {
  var el = document.getElementById(id); if (!el) return;
  var cls = 'chip ' + state + (live ? ' live' : '');
  if (el.className !== cls) el.className = cls;
  // Remember when a lamp last changed colour (since this page was opened)
  // and say so on hover — a lamp that just went green reads differently
  // from one that has been green all day.
  if (el._state !== undefined && el._state !== state) el._changed = Date.now();
  el._state = state;
  var word = {ok: 'OK', warn: 'warning', err: 'fault', off: 'off'}[state] || state;
  el.title = el.querySelector('.chip-name').textContent + ': ' + word
           + (el._changed ? ' \u2014 changed at ' + RGC.fmtClock(el._changed, true) : ' \u2014 no change since this page was opened');
  setText(el.querySelector('.chip-val'), val);
}

// ── Gateway status flags + Link/Stream chips (2s) ──
var _lastStatusHTML = '';
createStatusPoller(function(s) {
  handleNotifications(s);

  // One lamp + one plain word per flag. Green = healthy/receiving,
  // red = transmitting or broken, no colour = idle. Idle is not "good".
  var it=[];
  function flag(label, state, word, key, extra) {
    var cls = state === 'ok' ? 'green' : state === 'tx' || state === 'err' ? 'red' : state === 'warn' ? 'yellow' : 'white';
    var led = state === 'ok' ? 'ok' : state === 'tx' || state === 'err' ? 'err' : state === 'warn' ? 'warn' : '';
    return stItem(label, '<span class="led '+led+'"></span>' + stVal(word, cls + (key ? flashCls(key, word) : '')) + (extra || ''));
  }
  it.push(flag('Mumble', s.mumble ? 'ok' : 'err', s.mumble ? 'Connected' : 'Down', 'mumble'));
  it.push(flag('Transmit', s.ptt_active ? 'tx' : 'idle', s.ptt_active ? 'Keyed' : 'Idle', 'ptt',
               ' <span class="st-label">via '+esc(String(s.ptt_method||'').toLowerCase())+'</span>'));
  it.push(flag('Manual PTT', s.manual_ptt ? 'tx' : 'idle', s.manual_ptt ? 'Keyed' : 'Off', 'manual_ptt'));
  if(s.sdr1_enabled&&s.sdr1_duck) it.push(flag('SDR ducking', 'ok', 'On'));
  if(s.tx_talkback) it.push(flag('TX talkback', 'warn', 'On'));
  [['ms1_state','Mumble server 1'],['ms2_state','Mumble server 2']].forEach(function(m){
    var v=s[m[0]]; if(!v) return;
    it.push(flag(m[1], v==='running'?'ok':v==='error'?'err':'idle', v==='running'?'Running':v==='error'?'Error':'Stopped', m[0]));
  });
  if(s.cat_enabled) it.push(flag('Radio control', s.cat==='active'?'tx':s.cat==='idle'?'ok':'idle',
                                 s.cat==='active'?'Sending':s.cat==='idle'?'Ready':'Off', 'cat'));
  if(s.cat_reliability&&s.cat_reliability.sent){var r=s.cat_reliability;
    it.push(stItem('Commands', stVal(r.sent+' sent','white')+' '+stVal(r.missed+' missed', r.missed>0?'red':'dim')));}
  if(s.d75_enabled){
    var _d75a=s.d75_mode==='bluetooth'?(s.d75_audio_connected?'Bluetooth audio':'No Bluetooth audio')
             :s.d75_mode==='link_endpoint'?'over link':'USB';
    // Link up + radio answering = Connected; link up but no serial session
    // = the radio is off or out of Bluetooth range (not a fault).
    var _d75r = s.d75_radio_connected !== undefined ? s.d75_radio_connected : s.d75_connected;
    it.push(flag('TH-D75', !s.d75_connected?'err':_d75r?'ok':'idle',
                 !s.d75_connected?'Offline':_d75r?'Connected':'Radio off', 'd75_conn',
                 ' <span class="st-label">'+_d75a+'</span>'));
  }
  if(s.relay_radio_enabled) it.push(flag('Power relay', s.relay_pressing?'warn':'idle', s.relay_pressing?'Pressing':'Idle', 'pwrb'));
  for(var i=0;i<s.smart_countdowns.length;i++){var sc=s.smart_countdowns[i];
    it.push(stItem('Smart announce '+sc.id, stVal(sc.mode==='manual'?'Manual':sc.remaining, sc.mode==='manual'?'dim':'white')));}
  if(s.charger){var _chState=s.charger.startsWith("CHARGING");it.push(flag('Charger', _chState?'ok':'err', s.charger.charAt(0)+s.charger.slice(1).toLowerCase(), 'charger'));}
  var h=stRow(it,'info-row');
  if (h !== _lastStatusHTML) { _lastStatusHTML = h; document.getElementById('status').innerHTML = h; }

  // Link chip
  if (s.link_enabled) {
    var n = (s.link_endpoints||[]).length;
    setChip('chip-link', n > 0 ? 'ok' : 'warn', n > 0 ? n + ' connected' : 'none');
  } else setChip('chip-link', 'off', 'off');

  // Stream chip
  if (s.streaming_enabled) {
    var ds = s.encoder_stats || {};
    var conn = ds.connected || s.stream_connected;
    setChip('chip-stream', conn ? 'ok' : 'err', conn ? 'LIVE' : 'DOWN', conn);
  } else setChip('chip-stream', 'off', 'off');
}, function() {
  document.getElementById('status').innerHTML =
    '<span class="red">Gateway offline — waiting for restart...</span>';
});

// ── Sysinfo (2s) ──
var _lastSysinfoHTML='';
createPoller('/sysinfo',2000,function(s){
  // CPU temp, total CPU, RAM and network have trend tiles below, so the
  // readouts here are only what the tiles don't show.
  var h='<div class="st-row">';
  var crit=(s.cpu_critical_pct!==undefined)?s.cpu_critical_pct:s.cpu_pct;
  var bg=(s.cpu_background_pct!==undefined)?s.cpu_background_pct:0;
  h+=stItem('CPU, audio', sysBar(crit));
  h+=stItem('CPU, other', sysBar(bg,'accent'));
  if(s.cpu_iowait_pct!==undefined&&s.cpu_iowait_pct>5) h+=stItem('Waiting on disk', stVal(s.cpu_iowait_pct+'%', s.cpu_iowait_pct>15?'red':'yellow'));
  if(s.swap_total_mb>0){var swPct=Math.round(100*s.swap_used_mb/s.swap_total_mb);h+=stItem('Swap', sysBar(swPct));}
  h+=stItem('Disk', sysBar(s.disk_pct));
  h+=stItem('Disk read / write', stVal(fmtBytes(s.disk_read_bps),'white st-fixed')+' <span class="dim">/</span> '+stVal(fmtBytes(s.disk_write_bps),'white st-fixed'));
  if(s.temps&&s.temps.length){for(var i=0;i<s.temps.length;i++){var t=s.temps[i];if(!/acpitz/i.test(t.label))continue;var tc=t.temp>80?'red':t.temp>60?'yellow':'white';h+=stItem('Board temp', stVal(t.temp+'&deg;C',tc));break;}}
  if(s.uptime)h+=stItem('Up for', stVal(s.uptime,'white'));
  if(s.ips&&s.ips.length){for(var i=0;i<s.ips.length;i++){var ifaceLabel=s.ips[i].iface==='tailscale0'?'Tailscale':'LAN ('+s.ips[i].iface+')';h+=stItem(ifaceLabel, stVal(s.ips[i].addr,'white'));}
    if(s.ddns)h+=stItem('DDNS', stVal(esc(s.ddns),'white'));
    if(s.tunnel_url)h+='<div class="st-item st-item-wide"><span class="st-label">Public tunnel</span><span class="st-val"><a href="'+s.tunnel_url+'" target="_blank" rel="noopener">'+esc(s.tunnel_url.replace('https://',''))+'</a></span></div>';}
  setText(document.getElementById('host-meta'), s.hostname||'');
  h+='</div>';
  if(h!==_lastSysinfoHTML){_lastSysinfoHTML=h;document.getElementById('sysinfo').innerHTML=h;}
  trendFeed(s);
});

// ── Trend tiles ─────────────────────────────────────────────────────────────
// Each tile shows the last hour. History comes from Prometheus where the
// gateway records the metric; where it does not (yet), the tile draws what
// this page has seen since it was opened and says so in its tooltip.
function _kb(v){ return fmtBytes(v); }
var TRENDS = [
  {id:'temp', name:'CPU temp',  q:'rg_cpu_temp_c',
   live:function(s){var t=s.temps||[];for(var i=0;i<t.length;i++)if(/core/i.test(t[i].label))return t[i].temp;return NaN;},
   fmt:function(v){return v.toFixed(0)+'\u00b0C';}, minSpan:10},
  {id:'cpu',  name:'CPU',       q:'100*(1-sum(rate(rg_host_cpu_seconds_total{mode="idle"}[2m]))/sum(rate(rg_host_cpu_seconds_total[2m])))',
   live:function(s){return s.cpu_pct;}, fmt:function(v){return v.toFixed(1)+'%';}, min:0, max:100},
  {id:'ram',  name:'RAM',       q:'rg_host_mem_pct',
   live:function(s){return s.mem_pct;}, fmt:function(v){return v.toFixed(1)+'%';}, min:0, max:100},
  {id:'gwmem',name:'Gateway RAM', q:'rg_process_resident_memory_bytes/1048576',
   live:function(){return NaN;}, fmt:function(v){return v.toFixed(0)+' MB';}, minSpan:50},
  {id:'rx',   name:'Net down',  q:'rg_host_net_rx_bps',
   live:function(s){return s.net_rx_bps;}, fmt:_kb, min:0, minSpan:1024},
  {id:'tx',   name:'Net up',    q:'rg_host_net_tx_bps',
   live:function(s){return s.net_tx_bps;}, fmt:_kb, min:0, minSpan:1024}
];
(function(){
  var g=document.getElementById('trend-grid'), h='';
  TRENDS.forEach(function(t){
    h+='<div class="trend" id="trend-'+t.id+'"><div class="trend-head"><span class="trend-name">'+t.name
      +'</span><span class="trend-val">--</span></div><div class="trend-spark"></div></div>';
    t.roll=RGC.rolling(1800); t.hist=null;
  });
  g.innerHTML=h;
})();
function trendDraw(t){
  var el=document.getElementById('trend-'+t.id), pts=t.hist||t.roll.points();
  el.title=t.hist?'Last hour':'Since this page was opened (no stored history for this yet)';
  RGC.spark(el.querySelector('.trend-spark'), pts, {fmt:t.fmt, color:t.color, min:t.min, max:t.max, minSpan:t.minSpan});
  var last=pts.length?pts[pts.length-1][1]:NaN;
  setText(el.querySelector('.trend-val'), isFinite(last)?t.fmt(last):'--');
}
function trendFeed(s){
  TRENDS.forEach(function(t){
    var v=t.live(s);
    t.roll.push(v);
    // Keep the newest sample current between history refreshes.
    if(t.hist&&isFinite(v)) t.hist[t.hist.length-1]=[Date.now(),v];
    trendDraw(t);
  });
}
function trendHistory(){
  var end=Date.now()/1000;
  TRENDS.forEach(function(t){
    RGC.prom(t.q,end-3600,end,30).then(function(res){
      t.hist=(res.length&&res[0].points.length>1)?res[0].points:null;
      trendDraw(t);
    });
  });
}
trendHistory(); setInterval(trendHistory,60000);

// ── Activity timeline ───────────────────────────────────────────────────────
// Audio rows come from the loop recorder's stored waveform (one row per
// recorded bus). Connection rows come from Prometheus (rg_link_endpoint_up
// per endpoint, `up` for the gateway process itself).
var ACT_BINS=240, _actHours=1, _actTimer=null, _actGen=0;
try{ var _ah=parseInt(localStorage.getItem('rg.actHours'),10); if(_ah===1||_ah===6||_ah===24)_actHours=_ah; }catch(e){}
// Grey like the connection rows: green here read as a level meter.
function actPaintAudio(b){ return b>0?{color:'--t-text-mute',alpha:0.6*Math.min(1,0.3+b/70)}:null; }
function actPaintUp(b){ return b>=0.5?{color:'--t-text-mute',alpha:0.6}:{color:'--t-err',alpha:1}; }
function actLoad(){
  var gen=++_actGen, end=Date.now(), start=end-_actHours*3600000, binMs=(end-start)/ACT_BINS;
  document.querySelectorAll('#act-range button').forEach(function(b){ b.classList.toggle('on', parseInt(b.getAttribute('data-h'),10)===_actHours); });
  var audio=fetch('/loop/buses').then(function(r){return r.json();}).then(function(buses){
    return Promise.all((buses||[]).map(function(b){
      return fetch('/loop/waveform?bus='+encodeURIComponent(b.id)+'&start='+(start/1000)+'&end='+(end/1000))
        .then(function(r){return r.json();}).then(function(w){
          var bins=new Array(ACT_BINS), busy=0, total=0, res=(w.resolution||1)*1000, pk=w.peaks||[];
          for(var i=0;i<pk.length;i++){
            var t=w.start*1000+i*res, k=Math.floor((t-start)/binMs);
            if(k<0||k>=ACT_BINS) continue;
            if(bins[k]===undefined||pk[i]>bins[k]) bins[k]=pk[i];
            total++; if(pk[i]>0) busy++;
          }
          return {name:b.name||b.id, sub:b.freq?b.freq+' MHz':'', bins:bins, paint:actPaintAudio,
                  describe:function(v){return v>0?'audio, peak '+v+'%':'quiet';},
                  sum:total?(busy/total*100).toFixed(busy/total<0.1?1:0)+'% busy':'no data'};
        }).catch(function(){return null;});
    }));
  }).catch(function(){return [];});
  function upRows(q,nameOf){
    return RGC.prom(q,start/1000,end/1000,binMs/1000).then(function(res){
      return res.map(function(r){
        var bins=new Array(ACT_BINS), up=0, n=0;
        r.points.forEach(function(p){
          var k=Math.min(ACT_BINS-1,Math.max(0,Math.floor((p[0]-start)/binMs)));
          bins[k]=bins[k]===undefined?p[1]:Math.min(bins[k],p[1]);
        });
        for(var i=0;i<ACT_BINS;i++) if(bins[i]!==undefined){ n++; if(bins[i]>=0.5) up++; }
        return {name:nameOf(r.metric), sub:'', bins:bins, paint:actPaintUp,
                describe:function(v){return v>=0.5?'connected':'down';},
                sum:n?(up/n*100).toFixed(up===n?0:1)+'% up':'no data'};
      });
    });
  }
  Promise.all([audio, upRows('min_over_time(rg_link_endpoint_up['+Math.max(15,Math.round(binMs/1000))+'s])',function(m){return m.endpoint||'endpoint';}),
               upRows('min_over_time(up{job="radio-gateway"}['+Math.max(15,Math.round(binMs/1000))+'s])',function(){return 'Gateway';})])
  .then(function(r){
    if(gen!==_actGen) return;   // a newer window was picked meanwhile
    var groups=[['Audio',r[0].filter(Boolean)],['Connections',r[2].concat(r[1])]], box=document.getElementById('act-rows'), h='', rows=[];
    groups.forEach(function(g){
      if(!g[1].length) return;
      h+='<div class="act-group">'+g[0]+'</div>';
      g[1].forEach(function(row){
        h+='<div class="act-row"><span class="act-name" title="'+esc(row.name+(row.sub?' \u2014 '+row.sub:''))+'">'+esc(row.name)
          +'</span><span class="act-strip"></span><span class="act-sum">'+esc(row.sum)+'</span></div>';
        rows.push(row);
      });
    });
    if(!rows.length){ box.innerHTML='<div class="empty"><span class="empty-hint">No history available \u2014 needs the loop recorder or Prometheus</span></div>'; return; }
    box.innerHTML=h;
    box.querySelectorAll('.act-strip').forEach(function(el,i){
      RGC.strip(el,{start:start,end:end,bins:rows[i].bins,paint:rows[i].paint,describe:rows[i].describe});
    });
    RGC.timeAxis(document.getElementById('act-axis'),start,end);
  });
  clearTimeout(_actTimer);
  _actTimer=setTimeout(actLoad,_actHours===1?30000:_actHours===6?120000:300000);
}
document.getElementById('act-range').addEventListener('click',function(e){
  var h=parseInt(e.target.getAttribute('data-h'),10); if(!h) return;
  _actHours=h; try{localStorage.setItem('rg.actHours',String(h));}catch(x){}
  actLoad();
});
actLoad();

// ── Slow chips (10s): workers, loop, GPS, ADS-B, USB/IP, automation ──
// since=2100 → status only, skips the transcript payload we don't need here.
createPoller('/transcriptions?since=4102444800', 10000, function(d) {
  var st = d.status || {};
  if (!st.running) { setChip('chip-work', 'off', 'off'); return; }
  var workers = st.workers || [];
  var ready = workers.filter(function(w){ return w.model_loaded && (w.type !== 'remote' || w.reachable); }).length;
  var busy = (st.inflight || 0) > 0;
  setChip('chip-work',
    workers.length === 0 ? 'warn' : ready === workers.length ? 'ok' : ready > 0 ? 'warn' : 'err',
    ready + '/' + workers.length + ' ready', busy);
});
createPoller('/loop/buses', 10000, function(buses) {
  if (!buses || !buses.length) { setChip('chip-loop', 'off', 'off'); return; }
  var active = buses.filter(function(b){ return b.active; }).length;
  setChip('chip-loop', active > 0 ? 'ok' : 'warn', buses.length + (buses.length === 1 ? ' bus' : ' buses'));
});
createPoller('/gpsstatus', 10000, function(d) {
  if (!d.enabled) { setChip('chip-gps', 'off', 'off'); return; }
  if (!d.connected) setChip('chip-gps', 'err', 'no device');
  else if (d.fix > 0) setChip('chip-gps', 'ok', (d.satellites_used||0) + ' sats');
  else setChip('chip-gps', 'warn', 'no fix');
});
createPoller('/adsbstatus', 10000, function(d) {
  if (!d.enabled) { setChip('chip-adsb', 'off', 'off'); return; }
  setChip('chip-adsb', d.dump1090 ? 'ok' : 'err', d.dump1090 ? (d.aircraft + ' aircraft') : 'down');
});
createPoller('/usbipstatus', 15000, function(d) {
  if (!d.enabled) { setChip('chip-usbip', 'off', 'off'); return; }
  var n = (d.devices||[]).filter(function(x){ return x.attached; }).length;
  setChip('chip-usbip', d.server_reachable ? 'ok' : 'err', d.server_reachable ? n + ' attached' : 'unreachable');
});
createPoller('/automationstatus', 10000, function(a) {
  if (!a.enabled) { setChip('chip-auto', 'off', 'off'); return; }
  setChip('chip-auto', a.running ? 'ok' : 'err', a.running ? a.tasks.length + ' tasks' : 'stopped', !!a.current_task);
});
// AllStar node instances change rarely — 30s.
function _pollAsl() {
  fetch('/usrp/nodes').then(function(r){ return r.json(); }).then(function(insts) {
    var en = (insts||[]).filter(function(i){ return i.enabled; });
    if (!en.length) { setChip('chip-asl', 'off', 'off'); return; }
    setChip('chip-asl', 'ok', en.length + (en.length === 1 ? ' node' : ' nodes'));
  }).catch(function(){});
}
setInterval(_pollAsl, 30000); _pollAsl();
