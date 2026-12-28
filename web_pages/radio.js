// Script for radio.html (moved out of the page, 2026-12).
var _volTimer = {};
var _pttActive = false;   // what the button shows; only the gateway's word changes it
var _pttSeq = 0, _pttBusy = 0, _pttSeen = Date.now();
var _lastIconState = {};
var _sliderActive = {};

function showError(msg) {
  var el = document.getElementById('cmd-error');
  el.textContent = msg;
  el.style.display = 'block';
  el.onclick = function(){ el.style.display='none'; };
  setTimeout(function(){ el.style.display='none'; }, 5000);
}

function radioPower() { postJson('/key', {key:'j'}); }
function chargerToggle() { postJson('/key', {key:'h'}); }

function catCmd(cmd) {
  postJson('/catcmd', {cmd:cmd})
    .then(function(d) {
      if (!d.ok && d.error) showError(d.error === 'serial not connected' ?
        'Serial not connected — press Connect first' : d.error);
    }).catch(function(){});
}

var PTT_NOTES = {
  unconfirmed: 'Keyed. The radio has not reported transmitting.',
  dropped: 'Keyed, but the radio says it is not transmitting.',
  failed: 'Key failed.',
  stuck: 'RELEASE NOT CONFIRMED. The radio may still be transmitting. Retrying.',
  elsewhere: 'The radio is transmitting, but not keyed from here.'
};

function showPTT(p) {
  _pttActive = !!p.on;
  _pttSeen = Date.now();
  document.getElementById('ptt-btn').classList.toggle('on', _pttActive);
  var note = PTT_NOTES[p.state] || '';
  if (p.error && (note || p.error.indexOf('unkeyed:') === 0)) note += (note ? ' ' : '') + '(' + p.error + ')';
  setText(document.getElementById('ptt-note'), note);
}

// Hold-to-talk (holdToTalk in common.js): keyed only while held, with the
// gateway's dead-man behind it. It used to latch on one click, so a stray
// tap on a phone kept the radio keyed until the time-out.
document.addEventListener('DOMContentLoaded', function() {
  holdToTalk(document.getElementById('ptt-btn'), function(state, keepalive, id) {
    if (!keepalive) setText(document.getElementById('ptt-note'), state ? 'Keying...' : 'Releasing...');
    var seq = ++_pttSeq;
    if (!keepalive) _pttBusy++;
    return postJson('/catcmd', {cmd: 'MIC_PTT_HOLD', state: state, keepalive: keepalive, hold: id})
      .then(function(d) {
        if (!keepalive) _pttBusy--;
        if (seq === _pttSeq && d.ptt) showPTT(d.ptt);
        if (!d.ok && d.error) showError(d.error);
        return d;
      }, function(e) {
        if (!keepalive) _pttBusy--;
        if (seq === _pttSeq) showError('No answer from the gateway. PTT state unknown.');
        throw e;
      });
  });
});

setInterval(function() {
  if (Date.now() - _pttSeen > 5000 && _pttActive)
    setText(document.getElementById('ptt-note'), 'No answer from the gateway. PTT state unknown.');
}, 1000);

function catConnect() {
  var btn = document.getElementById('cat-connect-btn');
  var st = document.getElementById('cat-connect-status');
  btn.disabled = true; btn.textContent = 'Connecting...';
  st.textContent = '';
  postJson('/catcmd', {cmd:'CAT_RECONNECT'})
    .then(function(d) {
      btn.disabled = false; btn.textContent = 'Connect';
      if (!d.ok) st.textContent = d.error || 'Failed';
    }).catch(function(){ btn.disabled = false; btn.textContent = 'Connect'; });
}

function catDisconnect()  { if (confirm('Disconnect the TCP control link? This page stops controlling the radio until you reconnect.')) postJson('/catcmd', {cmd:'CAT_DISCONNECT'}); }
function catReconnect()   { postJson('/catcmd', {cmd:'CAT_RECONNECT'}); }
function serialDisconnect(){ if (confirm('Disconnect the serial port? The radio stops responding until you press Connect.')) postJson('/catcmd', {cmd:'SERIAL_DISCONNECT'}); }

function serialConnect() {
  var el = document.getElementById('serial-state');
  el.className = 'state warn';
  el.textContent = 'connecting';
  postJson('/catcmd', {cmd:'SERIAL_CONNECT'});
}

function setupRadio() {
  postJson('/catcmd', {cmd:'SETUP_RADIO'})
    .then(function(d) { if (!d.ok) showError(d.status || 'setup failed'); });
}

function catVol(target, value) {
  var id = target.replace('_SQ','').toLowerCase().charAt(0);
  var isSq = target.indexOf('_SQ') >= 0;
  document.getElementById(id + (isSq ? '-sq-val' : '-vol-val')).textContent = value;
  clearTimeout(_volTimer[target]);
  _volTimer[target] = setTimeout(function() {
    var cmd = isSq ? 'SQ_' + target.replace('_SQ','') : 'VOL_' + target;
    postJson('/catcmd', {cmd:cmd, value:parseInt(value)})
      .then(function(d) {
        if (!d.ok && d.error) showError(d.error === 'serial not connected' ?
          'Serial not connected — press Connect first' : d.error);
      }).catch(function(){});
  }, 100);
}

function fmtFreq(s) {
  if (!s || s.indexOf('\u2014') >= 0) return s;
  var d = s.replace(/[^0-9]/g, '');
  if (d.length > 3) return d.slice(0, d.length - 3) + '.' + d.slice(d.length - 3);
  return s;
}

var _radioEls = {};
window.addEventListener('load', function() {
  ['cat-offline','radio-panel','serial-state','rts-state',
   'l-freq','l-ch','l-power','l-sig-bar','l-sig-text','l-main','l-freq-box',
   'l-enc','l-dec','l-pos','l-neg','l-tx','l-pref','l-skip','l-dcs','l-mute','l-mt','l-busy','l-am',
   'r-freq','r-ch','r-power','r-sig-bar','r-sig-text','r-main','r-freq-box',
   'r-enc','r-dec','r-pos','r-neg','r-tx','r-pref','r-skip','r-dcs','r-mute','r-mt','r-busy','r-am',
   'c-apo','c-lock','c-set','c-key2','l-vol','l-vol-val','r-vol','r-vol-val'
  ].forEach(function(id) { _radioEls[id] = document.getElementById(id); });
  ['l-vol','l-sq','r-vol','r-sq'].forEach(function(id) {
    var el = document.getElementById(id);
    if (!el) return;
    el.addEventListener('pointerdown',   function() { _sliderActive[id] = true; });
    el.addEventListener('pointerup',     function() { _sliderActive[id] = false; });
    el.addEventListener('pointercancel', function() { _sliderActive[id] = false; });
  });
});

function setIcon(id, on) {
  var newCls = on ? 'icon-on' : 'icon-off';
  if (_lastIconState[id] === newCls) return;
  _lastIconState[id] = newCls;
  var el = _radioEls[id] || document.getElementById(id);
  if (el) el.className = newCls;
}

createPoller('/catstatus', 1000, function(d) {
    var _e = _radioEls;
    if (d.ptt && !_pttBusy) showPTT(d.ptt);
    if (!d.connected) {
      if (_e['cat-offline']) _e['cat-offline'].style.display = 'block';
      if (_e['radio-panel']) _e['radio-panel'].style.display = 'none';
      return;
    }
    if (_e['cat-offline']) _e['cat-offline'].style.display = 'none';
    if (_e['radio-panel']) _e['radio-panel'].style.display = 'block';

    // Serial state — class-based, not inline style
    var sel = _e['serial-state'];
    if (sel) {
      if (d.serial_connected) { setClass(sel, 'state ok');  setText(sel, 'connected'); }
      else                    { setClass(sel, 'state err'); setText(sel, 'disconnected'); }
    }

    // RTS
    var rts = _e['rts-state'];
    if (rts) {
      if (d.rts_usb === true)       { setClass(rts, 'green'); setText(rts, 'USB Controlled'); }
      else if (d.rts_usb === false) { setClass(rts, 'red');   setText(rts, 'Radio Controlled'); }
      else                          { setClass(rts, '');      setText(rts, 'Unknown'); }
    }

    // LEFT VFO
    var L = d.left;
    setText(_e['l-freq'], fmtFreq(L.display) || '\u2014\u2014\u2014');
    setText(_e['l-ch'], L.channel || '\u2014');
    setText(_e['l-power'], L.power ? 'PWR: ' + L.power : '');
    if (_e['l-sig-bar']) _e['l-sig-bar'].style.width = (L.signal / 9 * 100) + '%';
    setText(_e['l-sig-text'], 'S' + L.signal);
    if (_e['l-main']) _e['l-main'].classList.toggle('on', !!(L.icons && L.icons.MAIN));
    var li = L.icons || {};
    setIcon('l-enc', li.ENC); setIcon('l-dec', li.DEC); setIcon('l-pos', li.POS);
    setIcon('l-neg', li.NEG); setIcon('l-tx', li.TX); setIcon('l-pref', li.PREF);
    setIcon('l-skip', li.SKIP); setIcon('l-dcs', li.DCS); setIcon('l-mute', li.MUTE);
    setIcon('l-mt', li.MT); setIcon('l-busy', li.BUSY); setIcon('l-am', li.AM);
    if (_e['l-freq-box']) _e['l-freq-box'].classList.toggle('tx', !!li.TX);

    // RIGHT VFO
    var R = d.right;
    setText(_e['r-freq'], fmtFreq(R.display) || '\u2014\u2014\u2014');
    setText(_e['r-ch'], R.channel || '\u2014');
    setText(_e['r-power'], R.power ? 'PWR: ' + R.power : '');
    if (_e['r-sig-bar']) _e['r-sig-bar'].style.width = (R.signal / 9 * 100) + '%';
    setText(_e['r-sig-text'], 'S' + R.signal);
    if (_e['r-main']) _e['r-main'].classList.toggle('on', !!(R.icons && R.icons.MAIN));
    var ri = R.icons || {};
    setIcon('r-enc', ri.ENC); setIcon('r-dec', ri.DEC); setIcon('r-pos', ri.POS);
    setIcon('r-neg', ri.NEG); setIcon('r-tx', ri.TX); setIcon('r-pref', ri.PREF);
    setIcon('r-skip', ri.SKIP); setIcon('r-dcs', ri.DCS); setIcon('r-mute', ri.MUTE);
    setIcon('r-mt', ri.MT); setIcon('r-busy', ri.BUSY); setIcon('r-am', ri.AM);
    if (_e['r-freq-box']) _e['r-freq-box'].classList.toggle('tx', !!ri.TX);

    // Common icons
    var ci = d.common || {};
    setIcon('c-apo', ci.APO); setIcon('c-lock', ci.LOCK);
    setIcon('c-set', ci.SET); setIcon('c-key2', ci.KEY2);

    // Sync volume sliders from actual radio state
    if (d.volume) {
      var lv=_e['l-vol'], rv=_e['r-vol'];
      var lvt=_e['l-vol-val'], rvt=_e['r-vol-val'];
      if (lv && d.volume.left  >= 0 && !_sliderActive['l-vol']) { lv.value=d.volume.left;  if(lvt) setText(lvt, d.volume.left); }
      if (rv && d.volume.right >= 0 && !_sliderActive['r-vol']) { rv.value=d.volume.right; if(rvt) setText(rvt, d.volume.right); }
    }
});
