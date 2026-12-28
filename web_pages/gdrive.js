// Script for gdrive.html (moved out of the page, 2026-12).
function setVal(id, text, cls) {
  var el = document.getElementById(id);
  el.textContent = text;
  el.className = 'gd-val' + (cls ? ' ' + cls : '');
}

function init() {
  loadStatus();
  loadFiles();
}

function loadStatus() {
  fetch('/api/gdrive/status').then(function(r){return r.json();}).then(function(d) {
    if (!d.configured) {
      document.getElementById('content').style.display = 'none';
      document.getElementById('not-configured').style.display = '';
      return;
    }
    if (d.authenticated && d.folder_accessible) {
      setVal('st-status', 'Connected', 'ok');
    } else if (d.authenticated) {
      setVal('st-status', 'Auth OK (folder error: ' + (d.folder_error || '?') + ')', 'err');
    } else {
      setVal('st-status', d.folder_error || 'Not connected', 'err');
    }
    document.getElementById('st-remote').textContent = d.remote || '--';
    document.getElementById('st-folder').textContent = d.folder_path || '--';
    if (d.total_bytes) {
      var used = fmtBytes(d.used_bytes || 0);
      var total = fmtBytes(d.total_bytes || 0);
      var free = fmtBytes(d.free_bytes || 0);
      document.getElementById('st-storage').textContent = used + ' / ' + total + ' (' + free + ' free)';
    }
  }).catch(function(e) {
    setVal('st-status', 'Error: ' + e.message, 'err');
  });

  fetch('/api/tunnel/link-url').then(function(r){return r.json();}).then(function(d) {
    if (d.ws_link) setVal('st-tunnel', d.ws_link, 'ok');
    else setVal('st-tunnel', 'No tunnel active', 'err');
  }).catch(function(){});
}

function loadFiles() { refreshFiles(); }

function refreshFiles() {
  fetch('/api/gdrive/files').then(function(r){return r.json();}).then(function(d) {
    var tbody = document.getElementById('files-body');
    if (!d.files || !d.files.length) {
      tbody.innerHTML = '<tr><td colspan="4" class="file-empty">No files</td></tr>';
      return;
    }
    var html = '';
    for (var i = 0; i < d.files.length; i++) {
      var f = d.files[i];
      var size = f.size ? fmtBytes(parseInt(f.size)) : '--';
      var mod = f.modifiedTime ? f.modifiedTime.replace('T',' ').replace('Z','').substring(0,19) : '--';
      var mime = (f.mimeType || '').split('/').pop().substring(0,20);
      html += '<tr><td>' + esc(f.name) + '</td><td class="file-size">' + size + '</td><td>' + mod + '</td><td>' + mime + '</td></tr>';
    }
    tbody.innerHTML = html;
  }).catch(function(e) {
    document.getElementById('files-body').innerHTML = '<tr><td colspan="4" class="file-err">Error: ' + e.message + '</td></tr>';
  });
}

function publishTunnel() {
  var el = document.getElementById('action-status');
  el.textContent = 'Publishing...';
  fetch('/api/gdrive/publish-tunnel', {method:'POST'}).then(function(r){return r.json();}).then(function(d) {
    if (d.ok) {
      el.textContent = 'Published tunnel URL to Drive';
      refreshFiles();
    } else {
      el.textContent = 'Error: ' + (d.error || 'unknown');
    }
  }).catch(function(e){ el.textContent = 'Error: ' + e.message; });
}

function fmtBytes(b) {
  if (b >= 1073741824) return (b/1073741824).toFixed(1) + ' GB';
  if (b >= 1048576) return (b/1048576).toFixed(1) + ' MB';
  if (b >= 1024) return (b/1024).toFixed(0) + ' KB';
  return b + ' B';
}

init();
setInterval(loadStatus, 30000);
