// Script for logs.html (moved out of the page, 2026-12).
var _seq = 0;

function clearLog() {
  document.getElementById('log-box').innerHTML = '';
}

function setTraceBtn(id, active) {
  var btn = document.getElementById(id);
  btn.classList.toggle('rb-active', active);
}

var _traceBusy = {audio:false, watchdog:false};
function toggleTrace(type) {
  if (_traceBusy[type]) return;
  _traceBusy[type] = true;
  var btnId = type==='audio'?'btn-trace':'btn-watchdog';
  var btn = document.getElementById(btnId);
  btn.disabled = true;
  fetch('/tracecmd', {method:'POST', headers:{'Content-Type':'application/x-www-form-urlencoded'}, body:'type='+type})
    .then(function(r){ return r.json(); })
    .then(function(d) {
      setTraceBtn(btnId, !!d.active);
    })
    .catch(function(){})
    .then(function() {
      // Hold the lock briefly so a stale click/double-click won't immediately re-toggle.
      setTimeout(function(){ _traceBusy[type] = false; btn.disabled = false; }, 800);
    });
}

function updateTraceButtons() {
  fetch('/tracestatus').then(function(r){ return r.json(); }).then(function(d) {
    setTraceBtn('btn-trace', !!d.audio_trace);
    setTraceBtn('btn-watchdog', !!d.watchdog_trace);
  }).catch(function(){});
}
updateTraceButtons();

function classifyLine(t) {
  if (t.indexOf('error') >= 0 || t.indexOf('Error') >= 0 || t.indexOf('ERROR') >= 0) return 'err';
  if (t.indexOf('Warning') >= 0 || t.indexOf('warning') >= 0) return 'warn';
  if (t.indexOf('[CAT]') >= 0 || t.indexOf('CAT') >= 0) return 'cat';
  return '';
}

function pollLogs() {
  fetch('/logdata?after=' + _seq)
    .then(function(r){ return r.json(); })
    .then(function(d) {
      if (d.seq) _seq = d.seq;
      if (d.lines && d.lines.length > 0) {
        var box = document.getElementById('log-box');
        var filter = document.getElementById('log-filter').value;
        var re = null;
        try { if (filter) re = new RegExp(filter, 'i'); } catch(e) {}
        var frag = document.createDocumentFragment();
        for (var i = 0; i < d.lines.length; i++) {
          if (re && !re.test(d.lines[i])) continue;
          var div = document.createElement('div');
          div.textContent = d.lines[i];
          var cls = classifyLine(d.lines[i]);
          if (cls) div.className = cls;
          frag.appendChild(div);
        }
        box.appendChild(frag);
        while (box.childNodes.length > 5000) box.removeChild(box.firstChild);
        if (document.getElementById('auto-scroll').checked) {
          box.scrollTop = box.scrollHeight;
        }
      }
      document.getElementById('log-status').textContent = d.lines ? d.lines.length + ' new' : '';
      setTimeout(pollLogs, 1000);
    })
    .catch(function() {
      document.getElementById('log-status').textContent = 'offline';
      setTimeout(pollLogs, 3000);
    });
}

function rebootHost() {
  if (!confirm('Reboot the host machine?')) return;
  var btn = document.getElementById('btn-reboot');
  btn.disabled = true;
  btn.textContent = 'Rebooting...';
  fetch('/reboothost', {method:'POST'})
    .then(function(r){ return r.json(); })
    .then(function(d) {
      if (d.ok) {
        document.getElementById('log-status').textContent = 'Host reboot initiated';
      } else {
        btn.disabled = false;
        btn.textContent = 'Reboot Host';
        alert('Reboot failed: ' + (d.error || 'unknown error'));
      }
    })
    .catch(function() {
      document.getElementById('log-status').textContent = 'Host reboot initiated';
    });
}

function restartGateway() {
  if (!confirm('Restart the radio-gateway service?')) return;
  var btn = document.getElementById('btn-restart-gw');
  btn.disabled = true;
  btn.textContent = 'Restarting...';
  document.getElementById('log-status').textContent = 'Gateway restart requested — reconnecting...';
  fetch('/restartgateway', {method:'POST'}).catch(function(){});
  var _tries = 0;
  var _poll = setInterval(function() {
    _tries++;
    fetch('/logdata?after=0', {cache:'no-store'})
      .then(function(r){ if (r.ok) return r.json(); throw 0; })
      .then(function() {
        clearInterval(_poll);
        document.getElementById('log-status').textContent = 'Gateway back online — reloading...';
        setTimeout(function(){ location.reload(); }, 500);
      })
      .catch(function(){
        if (_tries > 60) {
          clearInterval(_poll);
          btn.disabled = false;
          btn.textContent = 'Restart Gateway';
          document.getElementById('log-status').textContent = 'Gateway still down after 60s — check service status';
        }
      });
  }, 1000);
}

fetch('/logdata?after=0')
  .then(function(r){ return r.json(); })
  .then(function(d) {
    if (d.seq) _seq = d.seq;
    if (d.lines) {
      var box = document.getElementById('log-box');
      for (var i = 0; i < d.lines.length; i++) {
        var div = document.createElement('div');
        div.textContent = d.lines[i];
        box.appendChild(div);
      }
      box.scrollTop = box.scrollHeight;
    }
    setTimeout(pollLogs, 1000);
  })
  .catch(function(){ setTimeout(pollLogs, 1000); });
