// Script for endpoint_logs.html (moved out of the page, 2026-12).
var _selected = null;
var _endpoints = [];
var _lastFetchTs = 0;
var _fetchInFlight = false;
var POLL_INTERVAL_MS = 2000;

function setStatus(msg) {
  document.getElementById('status').textContent = msg;
}

function renderTabs() {
  var tabs = document.getElementById('tabs');
  tabs.innerHTML = '';
  if (!_endpoints.length) {
    tabs.innerHTML = '<span class="ep-tab empty">no endpoints with logs yet</span>';
    return;
  }
  _endpoints.forEach(function(name) {
    var t = document.createElement('div');
    t.className = 'ep-tab' + (name === _selected ? ' active' : '');
    t.textContent = name;
    t.onclick = function() { selectEndpoint(name); };
    tabs.appendChild(t);
  });
}

function selectEndpoint(name) {
  _selected = name;
  renderTabs();
  document.getElementById('log-box').innerHTML = '<div class="ep-empty">loading…</div>';
  pollLogs(true);
}

function classify(line) {
  if (line.indexOf('[stderr]') >= 0) return 'stderr-line';
  if (line.indexOf('error') >= 0 || line.indexOf('Error') >= 0 || line.indexOf('ERROR') >= 0) return 'err';
  if (line.indexOf('Warning') >= 0 || line.indexOf('warning') >= 0 || line.indexOf('WARN') >= 0) return 'warn';
  return '';
}

function renderLog(content) {
  var box = document.getElementById('log-box');
  var filterStr = (document.getElementById('filter').value || '').toLowerCase();
  var lines = content.split('\n');
  if (filterStr) {
    lines = lines.filter(function(l) { return l.toLowerCase().indexOf(filterStr) >= 0; });
  }
  if (!lines.length || (lines.length === 1 && !lines[0])) {
    box.innerHTML = '<div class="ep-empty">no lines match</div>';
    return;
  }
  var html = '';
  for (var i = 0; i < lines.length; i++) {
    var cls = classify(lines[i]);
    var escaped = lines[i]
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    html += '<div' + (cls ? ' class="' + cls + '"' : '') + '>' + escaped + '</div>';
  }
  box.innerHTML = html;
  if (document.getElementById('auto-scroll').checked) {
    box.scrollTop = box.scrollHeight;
  }
}

function fetchEndpoints() {
  return fetch('/api/endpoint_logs').then(function(r) { return r.json(); })
    .then(function(data) {
      var fresh = data.endpoints || [];
      // Preserve order; only re-render if list changed
      if (fresh.join('|') !== _endpoints.join('|')) {
        _endpoints = fresh;
        if (!_selected && _endpoints.length) {
          _selected = _endpoints[0];
        }
        renderTabs();
      }
    })
    .catch(function(e) { setStatus('endpoint list error: ' + e); });
}

function pollLogs(force) {
  if (_fetchInFlight && !force) return;
  if (!_selected) return;
  _fetchInFlight = true;
  var lines = document.getElementById('line-count').value || '500';
  fetch('/api/endpoint_logs?name=' + encodeURIComponent(_selected) + '&lines=' + lines)
    .then(function(r) { return r.json(); })
    .then(function(data) {
      renderLog(data.content || '');
      var now = new Date();
      setStatus(_selected + ' · refreshed ' + now.toLocaleTimeString());
    })
    .catch(function(e) { setStatus('fetch error: ' + e); })
    .then(function() { _fetchInFlight = false; });
}

document.getElementById('line-count').addEventListener('change', function() { pollLogs(true); });
document.getElementById('filter').addEventListener('input', function() { pollLogs(true); });

fetchEndpoints().then(function() {
  if (_selected) pollLogs(true);
});

setInterval(function() {
  fetchEndpoints();
  pollLogs();
}, POLL_INTERVAL_MS);
