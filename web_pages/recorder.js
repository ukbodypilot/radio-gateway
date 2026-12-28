// Script for recorder.html (moved out of the page, 2026-12).
// Ids go into data-* attributes, escaped, never inside an onclick="" string.
function esc(t) {
  return String(t == null ? '' : t).replace(/[&<>"']/g, function(c) {
    return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c];
  });
}
var buses = [];
var busState = {};  // busId → {wfmData, player, playStart, playEnd, selStart, selEnd, lastClickTime, canvas, ctx}
var viewStart = 0, viewEnd = 0;
var dataStart = 0, dataEnd = 0;

// Server playback state
var playbackMode = false;
var serverPlayback = {playing: false, bus: null, position: 0, start: 0};
var _pbPollTimer = null;

// Shared drag state
var activeDragBus = null;
var isDragging = false, dragStartX = 0, dragViewStart = 0;
var isSelecting = false;

// ── Init ──────────────────────────────────────────────────────
function init() {
  fetch('/loop/buses').then(function(r){return r.json();}).then(function(data) {
    buses = data;
    if (!buses.length) { document.getElementById('no-data').style.display=''; return; }
    document.getElementById('no-data').style.display='none';
    document.getElementById('toolbar').style.display='';
    updateDiskTotal();
    // Compute global data range
    dataStart = Infinity; dataEnd = 0;
    for (var i=0;i<buses.length;i++) {
      if (buses[i].earliest < dataStart) dataStart = buses[i].earliest;
      if (buses[i].latest > dataEnd) dataEnd = buses[i].latest;
    }
    viewStart = dataStart; viewEnd = dataEnd;
    buildUI();
    loadAllWaveforms();
  }).catch(function(){ document.getElementById('no-data').style.display=''; });
}

function buildUI() {
  // Stop all browser players on rebuild
  for (var id in busState) {
    if (busState[id].player) {
      busState[id].player.pause();
      busState[id].player.currentTime = 0;
    }
  }
  var container = document.getElementById('buses-container');
  var html = '';
  for (var i=0;i<buses.length;i++) {
    var b = buses[i];
    var dot = b.active ? 'rec' : 'off';
    var diskStr = (b.disk_mb||0) >= 1024 ? ((b.disk_mb/1024).toFixed(1)+' GB') : ((b.disk_mb||0).toFixed(0)+' MB');
    html += '<div class="bus-section" id="bus-sec-'+b.id+'">'
      + '<div class="bus-header">'
      + '<span class="bus-dot '+dot+'"></span>'
      + '<span class="bus-name">'+(b.name || b.id)+'</span>'
      + (b.freq ? '<span class="bus-freq">'+b.freq+' MHz</span>' : '')
      + '<span class="bus-meta">'+b.segments+' segs &middot; '+diskStr+' &middot; ret '+(b.retention_hours||24)+'h</span>'
      + '</div>'
      + '<div class="bus-canvas"><canvas id="cv-'+b.id+'" height="120" data-bus="'+b.id+'"></canvas></div>'
      + '<div class="bus-controls">'
      + '<button class="rb rb-sm" data-id="'+esc(b.id)+'" onclick="busPlay(this.dataset.id)"><span class="icon icon-play"></span></button>'
      + '<button class="rb rb-sm" data-id="'+esc(b.id)+'" onclick="busStop(this.dataset.id)"><span class="icon icon-stop"></span></button>'
      + '<span class="time-display" id="td-'+b.id+'">--:--:--</span>'
      + '<span class="play-clock" id="pc-'+b.id+'"></span>'
      + '<input type="range" min="0" max="1000" value="0" id="seek-'+b.id+'" data-id="'+esc(b.id)+'" oninput="busSeek(this.dataset.id,this.value)">'
      + '<span class="vol-label">Vol</span>'
      + '<input type="range" min="0" max="100" value="50" id="vol-'+b.id+'" data-id="'+esc(b.id)+'" oninput="busVol(this.dataset.id,this.value)">'
      + '</div>'
      + '<div class="export-row">'
      + '<button class="rb rb-sm ex-btn" id="exbtn-'+b.id+'" data-id="'+esc(b.id)+'" onclick="toggleExportMode(this.dataset.id)">Export</button>'
      + '<input type="text" id="es-'+b.id+'" size="8" placeholder="HH:MM:SS">'
      + '<label>to</label>'
      + '<input type="text" id="ee-'+b.id+'" size="8" placeholder="HH:MM:SS">'
      + '<select id="ef-'+b.id+'"><option value="mp3">MP3</option><option value="wav">WAV</option></select>'
      + '<button class="rb rb-sm" data-id="'+esc(b.id)+'" onclick="busExport(this.dataset.id)">Download</button>'
      + '<span class="export-status" id="ex-'+b.id+'"></span>'
      + '</div>'
      + '</div>';
    // Init per-bus state
    busState[b.id] = {
      wfmData:null, player:new Audio(), playStart:0, playEnd:0,
      selStart:null, selEnd:null, lastClickTime:null, canvas:null, ctx:null,
      exportMode: false
    };
    busState[b.id].player.preload = 'none';
  }
  container.innerHTML = html;

  // Wire up canvases and mouse handlers
  for (var i=0;i<buses.length;i++) {
    var b = buses[i];
    var cv = document.getElementById('cv-'+b.id);
    var st = busState[b.id];
    st.canvas = cv;
    st.ctx = cv.getContext('2d');
    cv.width = cv.parentElement.clientWidth;
    wireCanvas(cv, b.id);
    // Player ended/error handlers
    (function(bid){
      busState[bid].player.addEventListener('ended', function(){ _highlightPlayBtn(bid,false); renderBus(bid); });
      busState[bid].player.addEventListener('error', function(){ _highlightPlayBtn(bid,false); renderBus(bid); });
    })(b.id);
  }
}

// ── Canvas mouse handlers ─────────────────────────────────────
function canvasX(cv, e) {
  // Convert mouse event to canvas pixel X, accounting for CSS vs canvas size
  var rect = cv.getBoundingClientRect();
  return (e.clientX - rect.left) * (cv.width / rect.width);
}

function wireCanvas(cv, busId) {
  cv.addEventListener('contextmenu', function(e){e.preventDefault();});
  cv.addEventListener('wheel', function(e) {
    e.preventDefault();
    var mx = canvasX(cv, e);
    var pivot = pxToTime(mx, cv.width);
    var factor = e.deltaY > 0 ? 1.3 : 0.77;
    var dur = Math.max(10, Math.min(dataEnd-dataStart, (viewEnd-viewStart)*factor));
    var ratio = (pivot-viewStart)/(viewEnd-viewStart);
    viewStart = pivot - dur*ratio;
    viewEnd = viewStart + dur;
    clampView();
    loadAllWaveforms();
  });
  cv.addEventListener('mousedown', function(e) {
    activeDragBus = busId;
    // Right-click always selects, OR left-click if this bus is in export
    // mode. Otherwise left-click is pan/click-to-play.
    var exMode = busState[busId].exportMode;
    if (e.button === 2 || (exMode && e.button === 0)) {
      isSelecting = true;
      busState[busId].selStart = pxToTime(canvasX(cv,e), cv.width);
      busState[busId].selEnd = busState[busId].selStart;
    } else {
      isDragging = true;
      dragStartX = e.clientX;
      dragViewStart = viewStart;
    }
  });
  cv.addEventListener('mousemove', function(e) {
    if (isDragging && activeDragBus) {
      var dx = e.clientX - dragStartX;
      var dt = -dx * (viewEnd-viewStart) / cv.width;
      viewStart = dragViewStart + dt;
      viewEnd = viewStart + (viewEnd-viewStart);
      renderAll();
      updateTimeRange();
    } else if (isSelecting && activeDragBus === busId) {
      busState[busId].selEnd = pxToTime(canvasX(cv,e), cv.width);
      renderBus(busId);
      updateExportFields(busId);
    }
  });
  cv.addEventListener('mouseup', function(e) {
    if (isDragging) {
      isDragging = false;
      var dx = Math.abs(e.clientX - dragStartX);
      if (dx < 4) {
        var clickTime = pxToTime(canvasX(cv,e), cv.width);
        busState[busId].lastClickTime = clickTime;
        if (playbackMode) {
          serverPlayStart(busId, clickTime);
        } else {
          busPlayFrom(busId, clickTime);
        }
      } else {
        clampView();
        loadAllWaveforms();
      }
    } else if (isSelecting) {
      isSelecting = false;
      var st = busState[busId];
      if (Math.abs(st.selEnd - st.selStart) < 1) {
        // Tiny / zero-width drag — treat as a click.
        st.selStart = null; st.selEnd = null;
        // In export mode, a bare click just clears the selection; do NOT
        // fall through to playback (user is picking ranges, not auditioning).
        if (!st.exportMode) {
          var clickTime = pxToTime(canvasX(cv,e), cv.width);
          if (playbackMode) {
            serverPlayStart(busId, clickTime);
          } else {
            busPlayFrom(busId, clickTime);
          }
        }
      } else {
        updateExportFields(busId);
      }
      renderBus(busId);
    }
    activeDragBus = null;
  });
}

// ── Waveform loading ──────────────────────────────────────────
function loadAllWaveforms() {
  for (var i=0;i<buses.length;i++) loadWaveform(buses[i].id);
  updateTimeRange();
}

function loadWaveform(busId) {
  fetch('/loop/waveform?bus='+busId+'&start='+viewStart+'&end='+viewEnd)
    .then(function(r){return r.json();})
    .then(function(data) {
      busState[busId].wfmData = data;
      renderBus(busId);
    });
}

// ── Rendering ─────────────────────────────────────────────────
function renderAll() {
  for (var i=0;i<buses.length;i++) renderBus(buses[i].id);
}

var _cssRoot = getComputedStyle(document.documentElement);
function _cssc(name, fallback) {
  return (_cssRoot.getPropertyValue(name).trim() || fallback);
}
var C_BG      = _cssc('--t-bg', '#0b1014');
var C_ACCENT  = _cssc('--t-accent', '#4fd6e6');
var C_OK      = _cssc('--t-ok', '#5dc47a');
var C_ERR     = _cssc('--t-err', '#e04848');
var C_MUTE    = _cssc('--t-text-mute', '#4d5a68');
var C_DIM     = _cssc('--t-text-dim', '#7a8a99');
var C_BORDER  = _cssc('--t-border', '#1e2a38');

function renderBus(busId) {
  var st = busState[busId];
  if (!st || !st.canvas) return;
  var cv = st.canvas, ctx = st.ctx, wfm = st.wfmData;
  var w = cv.width, h = cv.height;
  var axisH = 20;
  var waveH = (h - axisH) / 2;
  var centerY = waveH;

  ctx.fillStyle = C_BG;
  ctx.fillRect(0,0,w,h);

  if (!wfm || !wfm.peaks || !wfm.peaks.length) {
    if (buses.find(function(b){return b.id===busId && b.segments===0;})) {
      ctx.fillStyle = C_MUTE;
      ctx.font = '12px monospace';
      ctx.textAlign = 'center';
      ctx.fillText('Waiting for audio...', w/2, h/2 - 10);
    }
    drawTimeAxis(ctx, 0, h-axisH, w, axisH);
    return;
  }

  var secsPerPx = (viewEnd - viewStart) / w;

  // Map pixel → waveform sample index (always aligned to viewStart)
  function pxToSample(px) {
    var t = viewStart + px * secsPerPx;
    return Math.floor(t - wfm.start);
  }

  // Peak envelope
  ctx.fillStyle = C_ACCENT; ctx.globalAlpha = 0.25;
  for (var px=0;px<w;px++) {
    var s0 = pxToSample(px);
    var s1 = pxToSample(px+1);
    var mp = 0;
    for (var s=s0;s<s1 && s<wfm.peaks.length;s++) { if (s>=0 && wfm.peaks[s]>mp) mp=wfm.peaks[s]; }
    var ph = (mp/255)*waveH;
    if (ph>0) ctx.fillRect(px, centerY-ph, 1, ph*2);
  }
  // RMS envelope
  ctx.globalAlpha = 0.8;
  for (var px=0;px<w;px++) {
    var s0 = pxToSample(px);
    var s1 = pxToSample(px+1);
    var mr = 0;
    for (var s=s0;s<s1 && s<wfm.rms.length;s++) { if (s>=0 && wfm.rms[s]>mr) mr=wfm.rms[s]; }
    var rh = (mr/255)*waveH;
    if (rh>0) ctx.fillRect(px, centerY-rh, 1, rh*2);
  }

  ctx.globalAlpha = 1;

  // Selection
  if (st.selStart !== null && st.selEnd !== null) {
    var sx = timeToPx(Math.min(st.selStart,st.selEnd), w);
    var ex = timeToPx(Math.max(st.selStart,st.selEnd), w);
    ctx.fillStyle = C_OK; ctx.globalAlpha = 0.2;
    ctx.fillRect(sx, 0, ex-sx, h-axisH);
    ctx.globalAlpha = 0.7;
    ctx.strokeStyle = C_OK;
    ctx.lineWidth = 1;
    ctx.strokeRect(sx, 0, ex-sx, h-axisH);
    ctx.globalAlpha = 1;
  }

  // Browser playback cursor (red)
  if (!st.player.paused && st.playStart > 0) {
    var cur = st.playStart + st.player.currentTime;
    if (cur >= viewStart && cur <= viewEnd) {
      var cx = timeToPx(cur, w);
      ctx.strokeStyle = C_ERR;
      ctx.lineWidth = 2;
      ctx.beginPath(); ctx.moveTo(cx,0); ctx.lineTo(cx, h-axisH); ctx.stroke();
    }
  }

  // Server playback cursor (green)
  if (serverPlayback.playing && serverPlayback.bus === busId) {
    var sp = serverPlayback.position;
    if (sp >= viewStart && sp <= viewEnd) {
      var spx = timeToPx(sp, w);
      ctx.strokeStyle = C_OK;
      ctx.lineWidth = 2;
      ctx.beginPath(); ctx.moveTo(spx,0); ctx.lineTo(spx, h-axisH); ctx.stroke();
    }
  }

  drawTimeAxis(ctx, 0, h-axisH, w, axisH);
}

function drawTimeAxis(ctx, x, y, w, h) {
  ctx.fillStyle = C_BG; ctx.globalAlpha = 0.5;
  ctx.fillRect(x, y, w, h);
  ctx.globalAlpha = 1;
  var duration = viewEnd - viewStart;
  var intervals = [5,10,15,30,60,120,300,600,900,1800,3600,7200,14400,28800];
  var target = w / 100;
  var interval = 3600;
  for (var i=0;i<intervals.length;i++) { if (duration/intervals[i] <= target) { interval=intervals[i]; break; } }
  ctx.font = '10px "JetBrains Mono", monospace';
  ctx.textAlign = 'center';
  var first = Math.ceil(viewStart / interval) * interval;
  for (var t=first; t<=viewEnd; t+=interval) {
    var px = timeToPx(t, w);
    ctx.fillStyle = C_BORDER; ctx.fillRect(px, y, 1, 3);
    ctx.fillStyle = C_DIM;
    var d = new Date(t*1000);
    var lbl = pad2(d.getHours())+':'+pad2(d.getMinutes());
    if (interval < 60) lbl += ':'+pad2(d.getSeconds());
    ctx.fillText(lbl, px, y+14);
  }
}

// ── Playback ──────────────────────────────────────────────────
function busPlayFrom(busId, epoch) {
  var st = busState[busId];
  st.playStart = epoch;
  st.playEnd = viewEnd;
  // Server trims audio to start at exact epoch via ffmpeg
  st.player.src = '/loop/play?bus='+busId+'&start='+epoch+'&end='+st.playEnd;
  st.player.volume = document.getElementById('vol-'+busId).value / 100;
  st.player.play();
  _highlightPlayBtn(busId, true);
  animatePlayback(busId);
}

function busPlay(busId) {
  var st = busState[busId];
  if (!st.player.paused) {
    st.player.pause();
    _highlightPlayBtn(busId, false);
  } else if (st.player.src && st.player.src !== location.href) {
    st.player.play();
    _highlightPlayBtn(busId, true);
    animatePlayback(busId);
  } else {
    busPlayFrom(busId, viewStart);
  }
}

function busStop(busId) {
  var st = busState[busId];
  st.player.pause();
  st.player.currentTime = 0;
  _highlightPlayBtn(busId, false);
  document.getElementById('td-'+busId).textContent = '--:--:--';
  var pc = document.getElementById('pc-'+busId);
  if (pc) pc.textContent = '';
  document.getElementById('seek-'+busId).value = 0;
  renderBus(busId);
}

function _highlightPlayBtn(busId, playing) {
  // Find the play button (first button in bus controls)
  var sec = document.getElementById('bus-sec-'+busId);
  if (!sec) return;
  var btns = sec.querySelectorAll('.bus-controls button');
  if (btns.length > 0) {
    btns[0].classList.toggle('rb-danger', !!playing);
    btns[0].innerHTML = playing ? '&#10074;&#10074;' : '<span class="icon icon-play"></span>';
  }
}

function busSeek(busId, val) {
  var st = busState[busId];
  if (st.player.duration && st.player.duration < Infinity) {
    st.player.currentTime = (val/1000) * st.player.duration;
  } else if (st.playStart && st.playEnd) {
    var epoch = st.playStart + ((val/1000) * (st.playEnd - st.playStart));
    busPlayFrom(busId, epoch);
  }
}

function busVol(busId, val) { busState[busId].player.volume = val / 100; }

function animatePlayback(busId) {
  var st = busState[busId];
  if (st.player.paused) return;
  var dur = st.player.duration || 0;
  var cur = st.player.currentTime || 0;
  document.getElementById('seek-'+busId).value = dur>0 ? Math.floor((cur/dur)*1000) : 0;
  document.getElementById('td-'+busId).textContent = fmtTime(cur) + ' / ' + fmtTime(dur);
  // Show actual local time of current playback position
  var pc = document.getElementById('pc-'+busId);
  if (pc && st.playStart) {
    var epoch = st.playStart + cur;
    pc.textContent = epochToHMS(epoch);
  }
  renderBus(busId);
  requestAnimationFrame(function(){ animatePlayback(busId); });
}

// ── Export ────────────────────────────────────────────────────
function toggleExportMode(busId) {
  var st = busState[busId];
  if (!st) return;
  st.exportMode = !st.exportMode;
  _updateExportModeUI(busId);
}

function _updateExportModeUI(busId) {
  var st = busState[busId];
  var btn = document.getElementById('exbtn-'+busId);
  var cv = st && st.canvas;
  if (btn) btn.classList.toggle('active', !!(st && st.exportMode));
  if (cv)  cv.classList.toggle('export-mode', !!(st && st.exportMode));
}

function updateExportFields(busId) {
  var st = busState[busId];
  if (st.selStart !== null && st.selEnd !== null) {
    document.getElementById('es-'+busId).value = epochToHMS(Math.min(st.selStart,st.selEnd));
    document.getElementById('ee-'+busId).value = epochToHMS(Math.max(st.selStart,st.selEnd));
  }
}

function busExport(busId) {
  var s = document.getElementById('es-'+busId).value;
  var e = document.getElementById('ee-'+busId).value;
  var fmt = document.getElementById('ef-'+busId).value;
  if (!s||!e) { alert('Enter start and end times'); return; }
  var se = hmsToEpoch(s), ee = hmsToEpoch(e);
  if (!se||!ee||ee<=se) { alert('Invalid time range'); return; }
  var status = document.getElementById('ex-'+busId);
  status.textContent = 'Exporting...';
  fetch('/loop/export', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({bus:busId, start:se, end:ee, format:fmt})
  }).then(function(r) {
    if (!r.ok) throw new Error('Export failed');
    return r.blob();
  }).then(function(blob) {
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href=url; a.download='loop_'+busId+'_'+s.replace(/:/g,'')+'-'+e.replace(/:/g,'')+'.'+fmt;
    a.click(); URL.revokeObjectURL(url);
    status.textContent = 'Done';
    // Download succeeded — exit export mode so normal navigation resumes.
    if (busState[busId]) {
      busState[busId].exportMode = false;
      _updateExportModeUI(busId);
    }
  }).catch(function(err) { status.textContent = 'Error: '+err.message; });
}

// ── Zoom / Pan ────────────────────────────────────────────────
function zoomIn() {
  var pivot = findPivot();
  var dur = Math.max(10, (viewEnd-viewStart)*0.5);
  var ratio = (pivot-viewStart)/(viewEnd-viewStart);
  viewStart = pivot - dur*ratio; viewEnd = viewStart+dur;
  clampView(); loadAllWaveforms();
}
function zoomOut() {
  var pivot = findPivot();
  var dur = Math.min(dataEnd-dataStart, (viewEnd-viewStart)*2);
  var ratio = (pivot-viewStart)/(viewEnd-viewStart);
  viewStart = pivot - dur*ratio; viewEnd = viewStart+dur;
  clampView(); loadAllWaveforms();
}
function fitAll() { viewStart=dataStart; viewEnd=dataEnd; loadAllWaveforms(); }
function clampView() {
  var dur=viewEnd-viewStart;
  if (viewStart<dataStart){viewStart=dataStart;viewEnd=viewStart+dur;}
  if (viewEnd>dataEnd){viewEnd=dataEnd;viewStart=viewEnd-dur;}
  if (viewStart<dataStart) viewStart=dataStart;
}
function findPivot() {
  // Use most recent click from any bus, or center
  var best = null;
  for (var id in busState) {
    var lc = busState[id].lastClickTime;
    if (lc && lc >= viewStart && lc <= viewEnd) best = lc;
  }
  return best || (viewStart+viewEnd)/2;
}

// ── Helpers ───────────────────────────────────────────────────
function timeToPx(epoch,w) { return ((epoch-viewStart)/(viewEnd-viewStart))*w; }
function pxToTime(px,w) { return viewStart + (px/w)*(viewEnd-viewStart); }
function updateTimeRange() { document.getElementById('time-range').textContent = epochToHMS(viewStart)+' \u2014 '+epochToHMS(viewEnd); }
function pad2(n){return n<10?'0'+n:''+n;}
function fmtTime(s){return pad2(Math.floor(s/3600))+':'+pad2(Math.floor((s%3600)/60))+':'+pad2(Math.floor(s%60));}
function epochToHMS(e){var d=new Date(e*1000);return pad2(d.getHours())+':'+pad2(d.getMinutes())+':'+pad2(d.getSeconds());}
function hmsToEpoch(s){var p=s.split(':');if(p.length<2)return null;var d=new Date();d.setHours(parseInt(p[0])||0,parseInt(p[1])||0,parseInt(p[2])||0,0);return d.getTime()/1000;}

// ── Resize ────────────────────────────────────────────────────
window.addEventListener('resize', function() {
  for (var id in busState) {
    var st = busState[id];
    if (st.canvas) { st.canvas.width = st.canvas.parentElement.clientWidth; }
  }
  renderAll();
});

// ── Periodic refresh ──────────────────────────────────────────
var _prevSegCounts = {};
setInterval(function() {
  fetch('/loop/buses').then(function(r){return r.json();}).then(function(data) {
    // Check for new buses or first data
    var needRebuild = data.length !== buses.length;
    if (!needRebuild) {
      for (var i=0;i<data.length;i++) {
        var prev = _prevSegCounts[data[i].id] || 0;
        if (prev === 0 && data[i].segments > 0) needRebuild = true;
      }
    }
    buses = data;
    for (var i=0;i<buses.length;i++) _prevSegCounts[buses[i].id] = buses[i].segments;
    if (needRebuild && buses.length > 0) {
      document.getElementById('no-data').style.display='none';
      document.getElementById('toolbar').style.display='';
      dataStart=Infinity; dataEnd=0;
      for(var i=0;i<buses.length;i++){
        if(buses[i].earliest<dataStart)dataStart=buses[i].earliest;
        if(buses[i].latest>dataEnd)dataEnd=buses[i].latest;
      }
      buildUI(); loadAllWaveforms();
      return;
    }
    updateDiskTotal();
    // Update data range, auto-extend if viewing tail
    for (var i=0;i<buses.length;i++) {
      if (buses[i].latest > dataEnd) {
        dataEnd = buses[i].latest;
        if (viewEnd >= dataEnd - 60) { viewEnd = dataEnd; loadAllWaveforms(); }
      }
    }
  }).catch(function(){});
}, 5000);

// ── Bulk management ──────────────────────────────────────────
function updateDiskTotal() {
  var total = 0;
  for (var i=0;i<buses.length;i++) total += (buses[i].disk_mb || 0);
  var str = total >= 1024 ? (total/1024).toFixed(1)+' GB' : total.toFixed(0)+' MB';
  document.getElementById('disk-total').textContent = 'Total: '+str;
}

function mgmtStatus(msg) { document.getElementById('mgmt-status').textContent = msg; }

function mgmtDeleteAll() {
  if (!confirm('Delete ALL loop recordings?\n\nThis cannot be undone.')) return;
  if (!confirm('Are you sure? All audio data will be permanently deleted.')) return;
  mgmtStatus('Deleting...');
  fetch('/loop/delete_all', {method:'POST'}).then(function(r){return r.json();}).then(function(data) {
    if (data.ok) {
      mgmtStatus('Deleted '+data.deleted+' files');
      setTimeout(function(){ location.reload(); }, 1500);
    } else {
      mgmtStatus('Error: '+(data.error||'unknown'));
    }
  }).catch(function(e){ mgmtStatus('Error: '+e.message); });
}

function mgmtDownloadAll() {
  mgmtStatus('Preparing ZIP...');
  fetch('/loop/download_all', {method:'POST'}).then(function(r) {
    if (!r.ok) throw new Error(r.status === 404 ? 'No recordings' : 'Download failed');
    return r.blob();
  }).then(function(blob) {
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = 'loop_recordings.zip';
    a.click();
    URL.revokeObjectURL(url);
    mgmtStatus('Download started');
  }).catch(function(e){ mgmtStatus('Error: '+e.message); });
}

function mgmtArchiveAll() {
  if (!confirm('Archive all recordings?\n\nFiles will be moved to an archive folder and removed from the live recorder.')) return;
  mgmtStatus('Archiving...');
  fetch('/loop/archive_all', {method:'POST'}).then(function(r){return r.json();}).then(function(data) {
    if (data.ok) {
      mgmtStatus('Archived to '+data.path);
      setTimeout(function(){ location.reload(); }, 1500);
    } else {
      mgmtStatus('Error: '+(data.error||'unknown'));
    }
  }).catch(function(e){ mgmtStatus('Error: '+e.message); });
}

// ── Server playback mode ─────────────────────────────────────
// Playback button: just toggles "click-to-play" mode. It no longer stops
// an active playback — that's what the Stop button is for.
function togglePlaybackMode() {
  playbackMode = !playbackMode;
  _updatePbBtn();
}

// Explicit Play: resume from the last known server position (if paused)
// or start from the last clicked waveform position on any bus.
function pbPlay() {
  if (serverPlayback.playing) return;  // already playing — no-op
  var bus = serverPlayback.bus;
  var start = serverPlayback.start;
  // If nothing remembered server-side, fall back to the most recent
  // user click on any bus.
  if (!bus || !start) {
    var best = null;
    for (var id in busState) {
      var t = busState[id].lastClickTime;
      if (t && (!best || t > best.t)) best = {id: id, t: t};
    }
    if (best) { bus = best.id; start = best.t; }
  }
  if (!bus || !start) return;
  serverPlayStart(bus, start);
}

// Explicit Stop: stop whatever is playing. Mode stays as-is.
function pbStop() {
  fetch('/loop/playback', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({action:'stop'})
  }).then(function(){
    serverPlayback.playing = false;
    _stopPbPoll();
    _updatePbTime();
    _updatePbBtn();
    renderAll();
  });
}

function _updatePbBtn() {
  var btn = document.getElementById('pb-btn');
  if (btn) btn.classList.toggle('pb-active', !!playbackMode);
  // Play: disabled while already playing; Stop: disabled unless playing.
  var play = document.getElementById('pb-play');
  var stop = document.getElementById('pb-stop');
  if (play) play.disabled = !!serverPlayback.playing;
  if (stop) stop.disabled = !serverPlayback.playing;
  if (stop) stop.classList.toggle('pb-active', !!serverPlayback.playing);
}

function serverPlayStart(busId, epoch) {
  fetch('/loop/playback', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({action:'play', bus:busId, start:epoch})
  }).then(function(r){return r.json();}).then(function(data) {
    if (data.ok) {
      serverPlayback.playing = true;
      serverPlayback.bus = busId;
      serverPlayback.position = epoch;
      serverPlayback.start = epoch;
      _startPbPoll();
      renderAll();
    }
  });
}

function _updatePbTime() {
  var el = document.getElementById('pb-time');
  if (!el) return;
  if (serverPlayback.playing && serverPlayback.position > 0) {
    el.textContent = epochToHMS(serverPlayback.position);
  } else {
    el.textContent = '';
  }
}

function _startPbPoll() {
  _stopPbPoll();
  _pbPollTimer = setInterval(function() {
    fetch('/loop/playback/status').then(function(r){return r.json();}).then(function(data) {
      serverPlayback.playing = data.playing;
      serverPlayback.bus = data.bus;
      serverPlayback.position = data.position || 0;
      serverPlayback.start = data.start || 0;
      _updatePbBtn();
      _updatePbTime();
      if (!data.playing) { _stopPbPoll(); _updatePbTime(); }
      renderAll();
    });
  }, 500);
}

function _stopPbPoll() {
  if (_pbPollTimer) { clearInterval(_pbPollTimer); _pbPollTimer = null; }
}

function _checkServerPlayback() {
  fetch('/loop/playback/status').then(function(r){return r.json();}).then(function(data) {
    serverPlayback.playing = data.playing;
    serverPlayback.bus = data.bus;
    serverPlayback.position = data.position || 0;
    serverPlayback.start = data.start || 0;
    _updatePbBtn();
    _updatePbTime();
    if (data.playing) { _startPbPoll(); }
  }).catch(function(){});
}

init();
_checkServerPlayback();
