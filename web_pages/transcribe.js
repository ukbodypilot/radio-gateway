// Script for transcribe.html (moved out of the page, 2026-12).
var _lastTimestamp = 0;
var _configSynced = false;
var _rwModelDirty = false;

function _set(id, txt) { var e=document.getElementById(id); if(e) e.textContent = txt; }

function poll() {
  fetch('/transcriptions?since=' + _lastTimestamp)
    .then(function(r){ return r.json(); })
    .then(function(d){
      var s = d.status || {};

      // Header status pip
      var pip = document.getElementById('st-dot');
      var state = document.getElementById('st-state');
      if (!s.enabled) {
        pip.className = 'dot off'; state.textContent = 'Disabled'; state.className = 'dim';
      } else if (s.model_loaded) {
        if (s.vad_open) { pip.className = 'dot live'; state.textContent = 'Listening'; state.className = 'cyan'; }
        else            { pip.className = 'dot on';   state.textContent = 'Ready';     state.className = 'green'; }
      } else {
        pip.className = 'dot off'; state.textContent = 'Loading model…'; state.className = 'yellow';
      }
      _set('st-model-disp', s.model || '—');
      _set('st-total', s.total_transcriptions || 0);

      // Mode tag
      var modeTag = document.getElementById('res-mode-tag');
      modeTag.textContent = (s.mode || 'local').toUpperCase();
      modeTag.className = 'tag accent';

      // VAD bar — opt-in to RG.vu physics; tone class drives mono color
      var vprob = s.vad_prob || 0, vth = s.vad_threshold || 0.5;
      RG.vu.set('st-vad-wrap', vprob * 100, {
        class: (vprob >= vth ? 'speech' : (vprob >= vth - 0.15 ? 'edge' : 'gated'))
      });
      document.getElementById('st-vad-mark').style.left = (vth * 100) + '%';
      _set('st-vad-db', vprob.toFixed(2));

      // Level bar (−60 dB → 0 dB mapped to 0–100). Gradient color zones
      // come from CSS; engine just animates the scale + peak-hold sliver.
      var vdb = s.vad_db || -96;
      RG.vu.set('st-lvl-wrap', Math.max(0, Math.min(100, (vdb + 60) * 100 / 60)));
      _set('st-lvl-db', vdb > -95 ? vdb.toFixed(0) + ' dB' : '—');

      // Feed health
      var fh = s.feed || {};
      var fhMax = fh.queue_max || 200, fhQd = fh.queue_depth || 0;
      var el = document.getElementById('fh-qd');
      el.textContent = fhQd + '/' + fhMax;
      el.className = 'v' + (fhQd > fhMax * 0.5 ? ' err' : fhQd > fhMax * 0.2 ? ' warn' : '');
      var pk = document.getElementById('fh-peak'); pk.textContent = fh.peak_qd || 0;
      pk.className = 'v' + ((fh.peak_qd || 0) > fhMax * 0.5 ? ' warn' : '');
      var dr = document.getElementById('fh-drops'); dr.textContent = fh.dropped_full || 0;
      dr.className = 'v' + ((fh.dropped_full || 0) > 0 ? ' err' : '');
      var bl = document.getElementById('fh-blocks'); bl.textContent = fh.enqueue_blocks_gt_5ms || 0;
      bl.className = 'v' + ((fh.enqueue_blocks_gt_5ms || 0) > 0 ? ' warn' : '');
      var lm = fh.proc_last_ms||0, mn = fh.proc_mean_ms||0, mx = fh.proc_max_ms||0;
      var pr = document.getElementById('fh-proc');
      pr.textContent = lm.toFixed(1) + ' / ' + mn.toFixed(1) + ' / ' + mx.toFixed(1) + ' ms';
      pr.className = 'v' + (mn > 20 ? ' err' : mn > 10 ? ' warn' : '');
      var ps2 = fh.per_stream_mean_ms || {}, parts = [];
      for (var sid in ps2) parts.push(sid + ' ' + ps2[sid].toFixed(1) + 'ms');
      _set('fh-perbus', parts.length ? parts.join(' · ') : '—');

      // First-load sync
      if (!_configSynced && s.model_loaded) {
        _configSynced = true;
        if (s.enabled !== undefined)  document.getElementById('st-enabled').checked = s.enabled;
        if (s.model)                  document.getElementById('st-model-sel').value = s.model;
        if (s.vad_threshold !== undefined) {
          document.getElementById('st-vad-thresh').value = s.vad_threshold;
          _set('st-vad-val', parseFloat(s.vad_threshold).toFixed(2));
        }
        if (s.vad_hold) {
          document.getElementById('st-vad-hold').value = s.vad_hold;
          _set('st-hold-val', parseFloat(s.vad_hold).toFixed(1) + 's');
        }
        if (s.min_duration) {
          document.getElementById('st-min-dur').value = s.min_duration;
          _set('st-dur-val', parseFloat(s.min_duration).toFixed(1) + 's');
        }
        if (s.audio_boost) {
          document.getElementById('st-boost').value = s.audio_boost;
          _set('st-boost-val', s.audio_boost + '%');
        }
        if (s.forward_mumble !== undefined)   document.getElementById('st-mumble').checked = s.forward_mumble;
        if (s.log_results !== undefined)      document.getElementById('st-log-results').checked = s.log_results;
        if (s.alert_keywords !== undefined)   document.getElementById('st-keywords').value = s.alert_keywords;
        if (s.mode)                           document.getElementById('st-mode').value = s.mode;
      }

      // Throughput
      var stats = s.stats || {};
      if (!stats.count) {
        ['ps-ratio','ps-rt-pct','ps-dur','ps-proc'].forEach(function(id){
          var e = document.getElementById(id);
          if (!e) return;
          e.innerHTML = '—<span class="unit">' + (id==='ps-ratio'?'x':id==='ps-rt-pct'?'%':'s') + '</span>';
          e.className = 'v dim';
        });
        _set('ps-count', '0');
        document.getElementById('ps-chart').innerHTML = '';
      } else {
        var ratioEl = document.getElementById('ps-ratio');
        ratioEl.innerHTML = stats.avg_ratio + '<span class="unit">x</span>';
        ratioEl.className = 'v ' + (stats.avg_ratio < 1 ? 'ok' : stats.avg_ratio <= 3 ? 'warn' : 'err');
        var rtEl = document.getElementById('ps-rt-pct');
        rtEl.innerHTML = (stats.realtime_pct || 0) + '<span class="unit">%</span>';
        rtEl.className = 'v ' + ((stats.realtime_pct || 0) >= 80 ? 'ok' : (stats.realtime_pct || 0) >= 50 ? 'warn' : 'err');
        var d1 = document.getElementById('ps-dur'); d1.innerHTML = (stats.avg_duration||0) + '<span class="unit">s</span>'; d1.className = 'v';
        var d2 = document.getElementById('ps-proc'); d2.innerHTML = (stats.avg_proc_time||0) + '<span class="unit">s</span>'; d2.className = 'v';
        _set('ps-count', stats.count);
        var recent = stats.recent || [], html = '';
        for (var i = 0; i < recent.length; i++) {
          var r = recent[i];
          var h = Math.min(22, Math.max(2, r.ratio * 14));
          var sCls = r.ratio < 1 ? '' : r.ratio <= 3 ? ' warn' : ' over';
          html += '<div class="spark-bar' + sCls + '" title="' + r.duration + 's→' + r.proc_time + 's (' + r.ratio + 'x)" style="height:' + h + 'px"></div>';
        }
        document.getElementById('ps-chart').innerHTML = html;
      }

      // Resources column
      var qPending = s.pending || 0, qInflight = s.inflight || 0;
      var qDepth = qPending + qInflight;
      var qSecs = s.pending_audio_secs || 0;
      var qEl = document.getElementById('ps-queue-depth');
      qEl.innerHTML = qDepth + (qInflight > 0 ? ' <span class="unit">(' + qInflight + ' in-flight)</span>' : '');
      qEl.className = 'v ' + (qDepth === 0 ? 'ok' : qDepth < 10 ? 'warn' : 'err');
      var qsEl = document.getElementById('ps-queue-secs');
      qsEl.innerHTML = qSecs + '<span class="unit">s</span>';
      qsEl.className = 'v ' + (qSecs < 5 ? 'ok' : qSecs < 20 ? 'warn' : 'err');
      var avgDur = stats.avg_duration || 0;
      var lagSecs = qSecs + (qInflight * avgDur);
      var lag = lagSecs > 0 ? Math.round(lagSecs * (stats.avg_ratio || 1) * 10) / 10 : 0;
      var lagEl = document.getElementById('ps-lag');
      lagEl.innerHTML = (lag > 0 ? lag : '0') + '<span class="unit">s</span>';
      lagEl.className = 'v ' + (lag < 5 ? 'ok' : lag < 30 ? 'warn' : 'err');
      var ramEl = document.getElementById('ps-ram');
      var ramMb = s.ram_mb || 0;
      ramEl.innerHTML = ramMb + '<span class="unit">MB</span>';
      ramEl.className = 'v ' + (ramMb < 1500 ? 'ok' : ramMb < 3000 ? 'warn' : 'err');

      // Workers grid (cards)
      var workers = s.workers || [];
      var mode = s.mode || 'local';
      var grid = document.getElementById('workers-grid');
      var foot = document.getElementById('workers-foot');
      var hasRemote = workers.some(function(w){return w.type==='remote';});
      _set('workers-meta', workers.length + ' worker' + (workers.length===1?'':'s') + ' · ' + mode);
      _set('res-workers-meta', workers.length + (workers.length===1?' worker':' workers'));

      // Worker-supplied strings (name) land in innerHTML — escape them.
      var _esc = function(t){
        return String(t == null ? '' : t).replace(/[&<>"']/g, function(c){
          return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];
        });
      };
      var reg = s.registration || {};

      if (workers.length === 0) {
        grid.innerHTML = '<div class="panel"><div style="color:var(--t-text-mute);text-align:center;padding:var(--s-3);font-style:italic">' +
          (reg.allowed ? 'No workers in pool — waiting for workers to register'
                       : 'No workers in pool') + '</div></div>';
        foot.style.display = 'none';
      } else {
        var cardsHtml = '';
        for (var wi = 0; wi < workers.length; wi++) {
          var w = workers[wi];
          var healthy = w.model_loaded && (w.type !== 'remote' || w.reachable);
          var statusText, statusCls;
          if (!w.model_loaded)                          { statusText = 'loading';     statusCls = 'warn'; }
          else if (w.type === 'remote' && !w.reachable) { statusText = 'unreachable'; statusCls = 'err'; }
          else                                          { statusText = 'ready';       statusCls = 'ok'; }
          // Self-registered workers announce a name; fall back to the URL for
          // config-pinned ones, which have no name of their own.
          var _urlLabel = (w.url||'remote').replace(/^https?:\/\//, '');
          var whoLabel = w.type === 'local' ? 'LOCAL'
                       : _esc((w.name && w.name !== w.url) ? w.name : _urlLabel);
          var regBadge = w.registered
            ? '<span class="tag" title="Self-registered at ' + _esc(w.url) +
              '">self-reg</span>' : '';
          var engineLabel = (w.engine || '').toUpperCase();
          var modelLabel = w.model_key || '—';
          var tempCls = 'v', tempStr = '—';
          if (w.cpu_temp_c != null) {
            tempStr = w.cpu_temp_c + '<span class="unit">°C</span>';
            tempCls = 'v ' + (w.cpu_temp_c < 75 ? 'ok' : w.cpu_temp_c < 90 ? 'warn' : 'err');
          }
          var ratioCls = 'v dim', ratioStr = '—<span class="unit">x</span>';
          if (w.avg_ratio != null) {
            ratioStr = w.avg_ratio + '<span class="unit">x</span>';
            ratioCls = 'v ' + (w.avg_ratio < 1 ? 'ok' : w.avg_ratio <= 3 ? 'warn' : 'err');
          }
          var fanStr = w.fan_rpm != null ? w.fan_rpm + '<span class="unit">RPM</span>' : '—';
          var ramStr = w.ram_mb != null ? w.ram_mb + '<span class="unit">MB</span>' : '—';
          var doneStr = w.dispatched != null ? w.dispatched : '0';
          var activeStr = w.inflight != null ? w.inflight : '0';
          var errHtml = w.last_switch_error
            ? '<div class="worker-err" title="' + w.last_switch_error.replace(/"/g,'&quot;') + '">' + w.last_switch_error + '</div>'
            : '';
          cardsHtml +=
            '<div class="worker-card' + (healthy ? '' : ' unhealthy') + '">' +
              '<div class="worker-head">' +
                '<div class="who"><span class="engine">' + engineLabel + '</span>' + whoLabel + '</div>' +
                regBadge +
                '<span class="tag ' + statusCls + '">' + statusText + '</span>' +
              '</div>' +
              '<div class="worker-meta">' + modelLabel +
                (w.registered ? ' · ' + _esc(_urlLabel) : '') + '</div>' +
              '<div class="worker-stats">' +
                '<div class="kv"><span class="k">Done</span><span class="v">' + doneStr + '</span></div>' +
                '<div class="kv"><span class="k">Active</span><span class="v ' + (activeStr>0?'live':'dim') + '">' + activeStr + '</span></div>' +
                '<div class="kv"><span class="k">Ratio</span><span class="' + ratioCls + '">' + ratioStr + '</span></div>' +
                '<div class="kv"><span class="k">Temp</span><span class="' + tempCls + '">' + tempStr + '</span></div>' +
                '<div class="kv"><span class="k">Fan</span><span class="v">' + fanStr + '</span></div>' +
                '<div class="kv"><span class="k">RAM</span><span class="v">' + ramStr + '</span></div>' +
              '</div>' +
              errHtml +
            '</div>';
        }
        grid.innerHTML = cardsHtml;
        foot.style.display = hasRemote ? 'flex' : 'none';

        if (hasRemote && !_rwModelDirty) {
          var firstRemote = workers.find(function(w){return w.type==='remote' && w.model_key;});
          if (firstRemote) {
            var sel = document.getElementById('rw-model-sel');
            if (sel.value !== firstRemote.model_key) sel.value = firstRemote.model_key;
          }
        }
      }

      // Latest result
      var results = d.results || [];
      for (var ri = 0; ri < results.length; ri++) {
        if (results[ri].timestamp > _lastTimestamp) _lastTimestamp = results[ri].timestamp;
      }
      if (results.length > 0) {
        var latest = results[results.length - 1];
        document.getElementById('latest-empty').style.display = 'none';
        document.getElementById('latest-meta').style.display = '';
        document.getElementById('latest-text').style.display = '';
        _set('latest-time', latest.time_str || '');
        _set('latest-source', latest.source || '');
        _set('latest-freq', latest.freq ? latest.freq + ' MHz' : '');
        var durStr = '';
        if (latest.duration) durStr += latest.duration + 's';
        if (latest.proc_time) durStr += ' → ' + latest.proc_time + 's';
        if (latest.ratio) durStr += ' (' + latest.ratio + 'x)';
        _set('latest-dur', durStr);
        _set('latest-text', latest.text || '');
        document.getElementById('latest-spk').innerHTML = spkChip(latest.speaker);
        renderChanLatest(results);
      }
    })
    .catch(function(e){ console.error('Poll error:', e); });
}

// Same channel key and colour as /txlog, so a repeater looks the same on both pages.
function chKey(r) { return (r.bus || '') + '|' + (r.freq || ''); }
function chColor(key) {
  var h = 0;
  for (var i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) >>> 0;
  return 'hsl(' + (h % 360) + ' 65% 55%)';
}
function _h(s) {
  return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}
function spkChip(sp) {
  if (!sp) return '';
  var score = sp.score != null ? ' ' + Number(sp.score).toFixed(2) : '';
  if (!sp.profile_id) return '<span class="spk unsure" title="Voice not recognised yet' + _h(score ? ' (best' + score + ')' : '') + '">voice ?</span>';
  var who = sp.callsign || sp.name || ('Voice #' + sp.profile_id);
  return '<a class="spk" href="/speakers#voice-' + sp.profile_id + '" title="' +
         _h('voice #' + sp.profile_id + ', match' + score + ' — open on Speakers') + '">' + _h(who) + '</a>';
}
// With several channels the big card shows only the newest over; this keeps
// the newest line of EVERY channel in view so no repeater scrolls away.
function renderChanLatest(results) {
  var box = document.getElementById('chan-latest');
  var last = {}, order = [];
  for (var i = results.length - 1; i >= 0; i--) {
    var k = chKey(results[i]);
    if (!last[k]) { last[k] = results[i]; order.push(k); }
  }
  if (order.length < 2) { box.innerHTML = ''; return; }
  box.innerHTML = order.map(function(k) {
    var r = last[k];
    var ch = (r.bus ? r.bus.toUpperCase() : '—') + (r.freq ? ' · ' + r.freq : '');
    return '<div class="cl" style="--ch:' + chColor(k) + '"><span class="cl-t">' + _h(r.time_str || '') +
           '</span><span class="cl-c">' + _h(ch) + '</span><span>' + spkChip(r.speaker) + '</span>' +
           '<span class="cl-x" title="' + _h(r.text) + '">' + _h(r.text) + '</span></div>';
  }).join('');
}

function setConfig(key, value) {
  fetch('/transcribe_config', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({key: key, value: value})
  }).then(function(r){return r.json();}).then(function(d){
    if (!d.ok) alert(d.error || 'Failed to set ' + key);
  });
}

function switchRemoteModel() {
  var model = document.getElementById('rw-model-sel').value;
  var btn = document.querySelector('#workers-foot button');
  btn.disabled = true; btn.textContent = 'Loading…';
  fetch('/transcribe_config', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({key: 'remote_model', value: model})
  }).then(function(r){return r.json();})
    .then(function(d){
      btn.disabled = false; btn.textContent = 'Apply';
      if (d.ok) _rwModelDirty = false;
      else alert('Switch failed: ' + (d.error || 'unknown error'));
    })
    .catch(function(e){
      btn.disabled = false; btn.textContent = 'Apply';
      alert('Switch failed: ' + e);
    });
}

function restartTranscriber() {
  if (!confirm('Restart the transcriber? Transcription pauses while the model reloads.')) return;
  setConfig('restart', true);
  _lastTimestamp = 0;
  _configSynced = false;
  document.getElementById('latest-empty').style.display = '';
  document.getElementById('latest-meta').style.display = 'none';
  document.getElementById('latest-text').style.display = 'none';
  _set('latest-empty', 'Restarting…');
  ['ps-ratio','ps-rt-pct','ps-dur','ps-proc'].forEach(function(id){
    var e = document.getElementById(id);
    if (!e) return;
    e.innerHTML = '—<span class="unit">' + (id==='ps-ratio'?'x':id==='ps-rt-pct'?'%':'s') + '</span>';
    e.className = 'v dim';
  });
  _set('ps-count', '0');
  document.getElementById('ps-chart').innerHTML = '';
}

setInterval(function() { if (!document.hidden) poll(); }, 500);   // not while hidden
poll();
