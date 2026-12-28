// Script for manager.html (moved out of the page, 2026-12).
function toggleManager() {
  var btn = document.getElementById('mgr-toggle');
  var enable = btn.textContent.trim() === 'OFF';
  fetch('/manager/toggle', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({enabled: enable})})
  .then(function(r){return r.json();}).then(function(d){
    if (d.ok) applyStatus({enabled: d.enabled});
  });
}

function saveMgrConfig() {
  var t = document.getElementById('mgr-daily-time').value;
  var iv = parseInt(document.getElementById('mgr-interval').value, 10);
  fetch('/manager/config', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({daily_time: t, check_interval_hours: iv})});
}

function runMgr(task) {
  fetch('/manager/run', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({task: task})})
  .then(function(r){return r.json();}).then(function(d){
    // The dash.js toast helper isn't loaded on this page (calling it used to
    // throw). Report in the status line next to the ON/OFF button.
    var el = document.getElementById('mgr-running');
    if (el) el.textContent = d.ok ? (task + ' run started') : ('Run failed: ' + (d.error || 'unknown'));
  });
}

function applyStatus(d) {
  var btn = document.getElementById('mgr-toggle');
  btn.textContent = d.enabled ? 'ON' : 'OFF';
  btn.classList.toggle('rb-active', !!d.enabled);
  var ti = document.getElementById('mgr-daily-time');
  if (d.daily_time) ti.value = d.daily_time;
  if (d.check_interval_hours) {
    var sel = document.getElementById('mgr-interval');
    sel.value = String(d.check_interval_hours);
  }
  var run = document.getElementById('mgr-running');
  run.textContent = d.running ? '⏳ Running…' : '';
  run.className = d.running ? 'badge-running' : '';
  var last = document.getElementById('mgr-last');
  if (d.last_run_ts) last.textContent = (d.last_run_type || '') + ' · ' + d.last_run_ts;
}

function _esc(s) { return esc(s); }   // common.js; this one missed quotes, and is used in title=""

function _renderFindings(f) {
  // Older reports use a flat list of strings; newer ones nest a dict.
  // Handle both so a single bad shape doesn't blank the entire window.
  if (f == null) return '';
  if (Array.isArray(f)) {
    if (!f.length) return '';
    return '<ul>' + f.map(function(x){ return '<li>' + _esc(x) + '</li>'; }).join('') + '</ul>';
  }
  if (typeof f === 'object') {
    var s;
    try { s = JSON.stringify(f, null, 2); }
    catch (e) { s = String(f); }
    return '<pre style="font-size:var(--f-xs);color:var(--t-text-dim);white-space:pre-wrap;margin:0;">' + _esc(s) + '</pre>';
  }
  return '<div>' + _esc(f) + '</div>';
}

function loadReports() {
  fetch('/manager/reports').then(function(r){return r.json();}).then(function(reports){
    var box = document.getElementById('report-box');
    if (!reports.length) { box.innerHTML = '<span class="dim">No reports yet.</span>'; return; }
    renderHealth(reports);
    var html = '';
    for (var i = reports.length - 1; i >= 0; i--) {
      var r = reports[i] || {};
      var sev = r.severity || 'ok';
      var cls = sev === 'elevated' ? 'err' : sev === 'warning' ? 'warn' : 'ok';
      var findingsHtml = '';
      try { findingsHtml = _renderFindings(r.findings); }
      catch (e) { findingsHtml = '<div class="err">Render error: ' + _esc(e.message) + '</div>'; }
      html += '<div class="rpt-entry" id="rpt-' + i + '">'
            + '<div class="rpt-header" role="button" tabindex="0" onclick="toggleRpt(this)">'
            + '<span class="dot ' + cls + '">&#x25cf;</span>'
            + '<span class="rpt-task">' + _esc(r.task || '') + '</span>'
            + '<span class="rpt-ts" title="' + _esc(r.ts || '') + '">' + _esc(_fmtTs(r.ts)) + '</span>'
            + '<span class="' + cls + '" style="font-size:var(--f-xs)">' + _esc(r.summary || '') + '</span>'
            + '</div>'
            + (findingsHtml ? '<div class="rpt-body">' + findingsHtml + '</div>' : '')
            + '</div>';
    }
    box.innerHTML = html;
  }).catch(function(e){
    console.error('loadReports failed:', e);
    var box = document.getElementById('report-box');
    if (box) box.innerHTML = '<span class="err">Failed to load reports: ' + _esc(e.message || e) + '</span>';
  });
}

// Reports carry ISO stamps, some with a zone suffix; show "Nov 09 06:03"
// in local time (the full stamp stays in the tooltip).
function _fmtTs(ts) {
  if (!ts) return '';
  var d = new Date(ts);
  if (isNaN(d)) return ts;
  var M = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'][d.getMonth()];
  function p(n) { return String(n).padStart(2, '0'); }
  return M + ' ' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
}
// One block per run. The list below is newest-first; the strip reads
// left-to-right in time like every other timeline in the UI.
var _SEV = {ok: ['ok', 'healthy'], warning: ['warn', 'warning'], elevated: ['err', 'elevated']};
function renderHealth(reports) {
  var strip = document.getElementById('health-strip'), n = {ok: 0, warn: 0, err: 0};
  strip.innerHTML = '';
  reports.forEach(function(r, i) {
    r = r || {};
    var s = _SEV[r.severity] || _SEV.ok;
    n[s[0]]++;
    var b = document.createElement('button');
    b.type = 'button';
    b.className = s[0] + (r.task === 'daily' ? ' daily' : '');
    var label = (r.task || 'run') + ' \u00b7 ' + s[1];
    b.setAttribute('aria-label', _fmtTs(r.ts) + ' ' + label);
    var show = function() {
      var rc = b.getBoundingClientRect();
      RGC.tip.show('<b>' + RGC.esc(label) + '</b><span>' + RGC.esc(_fmtTs(r.ts)) + '</span>', rc.left + rc.width / 2, rc.top);
    };
    b.addEventListener('pointerenter', show);
    b.addEventListener('focus', show);
    b.addEventListener('pointerleave', RGC.tip.hide);
    b.addEventListener('blur', RGC.tip.hide);
    b.addEventListener('click', function() {
      var e = document.getElementById('rpt-' + i); if (!e) return;
      document.querySelectorAll('.rpt-entry.hit').forEach(function(x){ x.classList.remove('hit'); });
      e.classList.add('hit');
      var body = e.querySelector('.rpt-body'); if (body) body.classList.add('open');
      e.scrollIntoView({block: 'center', behavior: 'smooth'});
    });
    strip.appendChild(b);
  });
  document.getElementById('health-tally').innerHTML =
    '<b>' + n.ok + '</b> healthy \u00b7 <b>' + n.warn + '</b> warning \u00b7 <b>' + n.err + '</b> elevated';
  document.getElementById('health-from').textContent = _fmtTs((reports[0] || {}).ts);
  document.getElementById('health-to').textContent = _fmtTs((reports[reports.length - 1] || {}).ts);
  document.getElementById('health-section').style.display = '';
}
function toggleRpt(hdr) {
  var body = hdr.nextElementSibling;
  if (body && body.classList.contains('rpt-body')) body.classList.toggle('open');
}

function poll() {
  fetch('/manager/status').then(function(r){return r.json();}).then(applyStatus).catch(function(){});
  loadReports();
}

poll();
setInterval(poll, 8000);
// Clear unread alert dot when page is visited
fetch('/manager/ack', {method:'POST'}).catch(function(){});
