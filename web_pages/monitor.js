// Script for monitor.html (moved out of the page, 2026-12).
var _monWs=null, _monStream=null, _monCtx=null, _monProc=null, _monActive=false;
var _monStart=0, _monBytes=0, _monTimer=null, _monReconnTimer=null;
var _monWakeLock=null, _monSilentAudio=null;
var _monFrameCount=0;

function monToggle() {
  if (_monActive) monStop(); else monStart();
}

function monStart() {
  _monActive = true;
  monSetState('warn', 'Connecting', 'Connecting...');
  navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation:false, noiseSuppression:false, autoGainControl:false, channelCount:1, sampleRate:48000 }
  }).then(function(stream) {
    _monStream = stream;
    monConnectWS();
  }).catch(function() {
    monSetState('err', 'Mic denied');
    _monActive = false;
  });
}

function monConnectWS() {
  if (!_monActive || !_monStream) return;
  var proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  _monWs = new WebSocket(proto + '//' + location.host + '/ws_monitor');
  _monWs.binaryType = 'arraybuffer';
  _monWs.onopen = function() {
    monSetState('live', 'Live');
    _monStart = Date.now();
    _monBytes = 0;
    monStartAudio();
    monStartTimer();
    monRequestWakeLock();
    monStartSilentAudio();
  };
  _monWs.onerror = monHandleDisconnect;
  _monWs.onclose = monHandleDisconnect;
}

function monStartAudio() {
  if (!_monStream) return;
  _monCtx = new AudioContext({sampleRate: 48000});
  var source = _monCtx.createMediaStreamSource(_monStream);
  _monProc = _monCtx.createScriptProcessor(2048, 1, 1);
  _monProc.onaudioprocess = function(e) {
    if (!_monWs || _monWs.readyState !== 1) return;
    var f32 = e.inputBuffer.getChannelData(0);
    var gain = parseFloat(document.getElementById('mon-gain').value) || 1;

    var sum = 0, peak = 0;
    for (var i = 0; i < f32.length; i++) {
      var s = f32[i] * gain;
      sum += s * s;
      var a = Math.abs(s);
      if (a > peak) peak = a;
    }
    var rms = Math.sqrt(sum / f32.length);
    var db = rms > 0 ? 20 * Math.log10(rms) : -100;

    _monFrameCount++;
    if (_monFrameCount % 4 === 0) {
      var pct = Math.min(100, Math.max(0, Math.round((db + 60) * (100 / 60))));
      if (window.RG && RG.vu) {
        RG.vu.set(document.getElementById('mon-level-bar').parentElement, pct);
      } else {
        var bar = document.getElementById('mon-level-bar');
        bar.style.width = pct + '%';
      }
      document.getElementById('mon-db').textContent = db > -100 ? db.toFixed(1) : '—';
    }

    var vadEn = document.getElementById('mon-vad-en').checked;
    var vadThr = parseFloat(document.getElementById('mon-vad-thr').value) || -45;
    if (vadEn && db < vadThr) return;

    var buf = new ArrayBuffer(f32.length * 2);
    var i16 = new Int16Array(buf);
    for (var i = 0; i < f32.length; i++) {
      var s = Math.max(-1, Math.min(1, f32[i] * gain));
      i16[i] = s < 0 ? s * 32768 : s * 32767;
    }
    _monWs.send(buf);
    _monBytes += buf.byteLength;
  };
  source.connect(_monProc);
  _monProc.connect(_monCtx.destination);
}

function monStartTimer() {
  if (_monTimer) clearInterval(_monTimer);
  _monTimer = setInterval(function() {
    if (!_monActive) return;
    var elapsed = Math.floor((Date.now() - _monStart) / 1000);
    var m = Math.floor(elapsed / 60);
    var s = elapsed % 60;
    document.getElementById('mon-duration').textContent = m + ':' + (s < 10 ? '0' : '') + s;
    var b = _monBytes;
    var units = ['B', 'KB', 'MB', 'GB'];
    var u = 0;
    while (b >= 1024 && u < units.length - 1) { b /= 1024; u++; }
    document.getElementById('mon-bytes').textContent = (u > 0 ? b.toFixed(1) : b) + ' ' + units[u];
  }, 1000);
}

function monHandleDisconnect() {
  monStopAudio();
  if (_monTimer) { clearInterval(_monTimer); _monTimer = null; }
  if (_monActive) {
    monSetState('warn', 'Reconnecting', 'Reconnecting...');
    if (_monReconnTimer) clearTimeout(_monReconnTimer);
    _monReconnTimer = setTimeout(function() {
      _monReconnTimer = null;
      if (_monActive && _monStream) monConnectWS();
    }, 5000);
  } else {
    monSetState('', 'Disconnected');
  }
}

function monStop() {
  _monActive = false;
  if (_monReconnTimer) { clearTimeout(_monReconnTimer); _monReconnTimer = null; }
  monStopAudio();
  if (_monWs) { try { _monWs.close(); } catch(e){} _monWs = null; }
  if (_monStream) { _monStream.getTracks().forEach(function(t){t.stop();}); _monStream = null; }
  if (_monTimer) { clearInterval(_monTimer); _monTimer = null; }
  monReleaseWakeLock();
  monStopSilentAudio();
  monSetState('', 'Disconnected');
  if (window.RG && RG.vu) RG.vu.set(document.getElementById('mon-level-bar').parentElement, 0);
  else document.getElementById('mon-level-bar').style.width = '0%';
  document.getElementById('mon-db').textContent = '—';
  document.getElementById('mon-duration').textContent = '0:00';
  document.getElementById('mon-bytes').textContent = '0 B';
}

function monStopAudio() {
  if (_monProc) { _monProc.disconnect(); _monProc = null; }
  if (_monCtx) { _monCtx.close().catch(function(){}); _monCtx = null; }
}

function monSetState(cls, label, btnLabel) {
  var dot = document.getElementById('mon-dot');
  var state = document.getElementById('mon-state');
  var btn = document.getElementById('mon-btn');
  state.textContent = label;
  dot.className = 'mon-dot' + (cls ? ' ' + cls : '');
  state.className = 'mon-state' + (cls ? ' ' + cls : '');
  if (cls === 'live') {
    btn.className = 'mon-btn live';
    btn.textContent = btnLabel || 'Stop Monitor';
  } else if (cls === 'warn') {
    btn.className = 'mon-btn warn';
    btn.textContent = btnLabel || 'Stop Monitor';
  } else {
    btn.className = 'mon-btn';
    btn.textContent = btnLabel || 'Start Monitor';
  }
}

function monRequestWakeLock() {
  if ('wakeLock' in navigator) {
    navigator.wakeLock.request('screen').then(function(wl) {
      _monWakeLock = wl;
      _monWakeLock.addEventListener('release', function() { _monWakeLock = null; });
    }).catch(function(){});
  }
}
function monReleaseWakeLock() {
  if (_monWakeLock) { _monWakeLock.release().catch(function(){}); _monWakeLock = null; }
}
document.addEventListener('visibilitychange', function() {
  if (document.visibilityState === 'visible' && _monActive) monRequestWakeLock();
});

function monStartSilentAudio() {
  if (_monSilentAudio) return;
  _monSilentAudio = new Audio('data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEARKwAAIhYAQACABAAZGF0YQAAAAA=');
  _monSilentAudio.loop = true;
  _monSilentAudio.volume = 0.01;
  _monSilentAudio.play().catch(function(){});
}
function monStopSilentAudio() {
  if (_monSilentAudio) { _monSilentAudio.pause(); _monSilentAudio = null; }
}
