// Script for recordings.html (moved out of the page, 2026-12).
var _allFiles = [], _filtered = [], _sortKey = 'name', _sortAsc = false, _playingFile = '';

function loadFiles() {
  fetch('/recordingslist').then(function(r){return r.json();}).then(function(files) {
    _allFiles = files;
    buildFilters();
    applyFilter();
  });
}

function buildFilters() {
  var radios = {}, dates = {}, freqs = {};
  _allFiles.forEach(function(f) {
    if (f.radio) radios[f.radio] = 1;
    if (f.date) dates[f.date] = 1;
    if (f.freq) freqs[f.freq] = 1;
  });
  fillSelect('f-radio', Object.keys(radios).sort());
  fillSelect('f-date', Object.keys(dates).sort().reverse());
  fillSelect('f-freq', Object.keys(freqs).sort());
}

function fillSelect(id, vals) {
  var sel = document.getElementById(id);
  var cur = sel.value;
  while (sel.options.length > 1) sel.remove(1);
  vals.forEach(function(v) {
    var o = document.createElement('option');
    o.value = v; o.textContent = v;
    sel.appendChild(o);
  });
  sel.value = cur;
}

function applyFilter() {
  var r = document.getElementById('f-radio').value;
  var d = document.getElementById('f-date').value;
  var q = document.getElementById('f-freq').value;
  _filtered = _allFiles.filter(function(f) {
    if (r && f.radio !== r) return false;
    if (d && f.date !== d) return false;
    if (q && f.freq !== q) return false;
    return true;
  });
  doSort();
  render();
}

function sortBy(key) {
  if (_sortKey === key) _sortAsc = !_sortAsc;
  else { _sortKey = key; _sortAsc = true; }
  doSort();
  render();
}

function doSort() {
  _filtered.sort(function(a, b) {
    var va = a[_sortKey] || '', vb = b[_sortKey] || '';
    if (_sortKey === 'size') { va = a.size; vb = b.size; }
    if (va < vb) return _sortAsc ? -1 : 1;
    if (va > vb) return _sortAsc ? 1 : -1;
    return 0;
  });
}

function render() {
  var tbody = document.getElementById('rec-body');
  var empty = document.getElementById('rec-empty');
  var summary = document.getElementById('rec-summary');
  if (!_filtered.length) {
    tbody.innerHTML = '';
    empty.style.display = '';
    summary.textContent = _allFiles.length ? 'No files match filter' : 'No recordings';
    return;
  }
  empty.style.display = 'none';
  var totalSize = 0;
  _filtered.forEach(function(f) { totalSize += f.size; });
  summary.textContent = _filtered.length + ' file' + (_filtered.length !== 1 ? 's' : '') +
    ' (' + fmtSize(totalSize) + ')' +
    (_filtered.length < _allFiles.length ? ' of ' + _allFiles.length + ' total' : '');

  var h = '';
  _filtered.forEach(function(f) {
    var isPlaying = (_playingFile === f.name);
    h += '<tr class="' + (isPlaying ? 'playing' : '') + '">';
    h += '<td><input type="checkbox" class="f-check" data-name="' + f.name + '"></td>';
    h += '<td>' + f.name + '</td>';
    h += '<td class="rec-radio">' + f.radio + '</td>';
    h += '<td class="rec-freq">' + f.freq + '</td>';
    h += '<td>' + f.date + '</td>';
    h += '<td>' + f.time + '</td>';
    h += '<td class="rec-size">' + fmtSize(f.size) + '</td>';
    h += '<td>';
    if (f.ext === 'mp3' || f.ext === 'wav') {
      if (isPlaying) {
        h += '<button onclick="stopPlay()" class="rb rb-sm rb-danger">Stop</button>';
      } else {
        h += '<button data-name="' + esc(f.name) + '" onclick="playFile(this.dataset.name)" class="rb rb-sm">Play</button>';
      }
    }
    h += '</td></tr>';
  });
  tbody.innerHTML = h;
}

function fmtSize(b) {
  if (b < 1024) return b + ' B';
  if (b < 1048576) return (b / 1024).toFixed(1) + ' KB';
  return (b / 1048576).toFixed(1) + ' MB';
}

function toggleAll(checked) {
  document.querySelectorAll('.f-check').forEach(function(c) { c.checked = checked; });
}
function selectAll() { toggleAll(true); document.getElementById('check-all').checked = true; }
function selectNone() { toggleAll(false); document.getElementById('check-all').checked = false; }

function getSelected() {
  var sel = [];
  document.querySelectorAll('.f-check:checked').forEach(function(c) { sel.push(c.dataset.name); });
  return sel;
}

function downloadSelected() {
  var sel = getSelected();
  if (!sel.length) { alert('No files selected'); return; }
  sel.forEach(function(fname) {
    var a = document.createElement('a');
    a.href = '/recordingsdownload?file=' + encodeURIComponent(fname);
    a.download = fname;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
  });
}

function deleteSelected() {
  var sel = getSelected();
  if (!sel.length) { alert('No files selected'); return; }
  if (!confirm('Delete ' + sel.length + ' file(s)?')) return;
  postJson('/recordingsdelete', {files:sel}).then(function() { loadFiles(); });
}

function deleteAll() {
  postJson('/recordingsdelete', {delete_all:true}).then(function() { loadFiles(); });
}

function playFile(fname) {
  var player = document.getElementById('audio-player');
  var bar = document.getElementById('player-bar');
  player.src = '/recordingsdownload?file=' + encodeURIComponent(fname);
  player.play();
  _playingFile = fname;
  bar.style.display = '';
  document.getElementById('player-name').textContent = fname;
  document.getElementById('pp-btn').textContent = 'Pause';
  render();
  player.onended = function() { playerStop(); };
}

function playerPause() {
  var player = document.getElementById('audio-player');
  if (player.paused) {
    player.play();
    document.getElementById('pp-btn').textContent = 'Pause';
  } else {
    player.pause();
    document.getElementById('pp-btn').textContent = 'Play';
  }
}

function playerStop() {
  var player = document.getElementById('audio-player');
  player.pause();
  player.src = '';
  _playingFile = '';
  document.getElementById('player-bar').style.display = 'none';
  render();
}

function playerVol(val) {
  document.getElementById('audio-player').volume = val / 100;
}

(function() {
  var player = document.getElementById('audio-player');
  var seek = document.getElementById('player-seek');
  var dragging = false;

  player.addEventListener('timeupdate', function() {
    if (dragging) return;
    if (player.duration) seek.value = (player.currentTime / player.duration) * 1000;
    document.getElementById('player-time').textContent = fmtDuration(player.currentTime) + ' / ' + fmtDuration(player.duration);
  });

  seek.addEventListener('mousedown', function() { dragging = true; });
  seek.addEventListener('touchstart', function() { dragging = true; });
  seek.addEventListener('mouseup', function() {
    if (player.duration) player.currentTime = player.duration * seek.value / 1000;
    dragging = false;
  });
  seek.addEventListener('touchend', function() {
    if (player.duration) player.currentTime = player.duration * seek.value / 1000;
    dragging = false;
  });
  seek.addEventListener('change', function() {
    if (player.duration) player.currentTime = player.duration * seek.value / 1000;
    dragging = false;
  });
})();

loadFiles();
setInterval(loadFiles, 10000);
