// Script for dash_operate.html (moved out of the page, 2026-12).
// ── Sample Player (real recorded samples) ──
var _fartAudio = null;
function fartStatus(m, c) { var el = document.getElementById('fart-status'); if (!el) return; el.textContent = m || ''; el.className = 'st-line' + (c ? ' ' + c : ''); }
function fartPreview() {
  fartStatus('…', 'working');
  fetch('/fart/preview', {method:'POST', headers:{'Content-Type':'application/json'}, body: '{}'})
    .then(function(r){ if (!r.ok) throw new Error('failed'); return r.blob(); })
    .then(function(b){ if (_fartAudio) { try { _fartAudio.pause(); } catch(e){} URL.revokeObjectURL(_fartAudio.src); }
      _fartAudio = new Audio(URL.createObjectURL(b)); _fartAudio.play(); fartStatus('▶ preview (browser only)', 'ok'); })
    .catch(function(e){ fartStatus('preview error: ' + e.message, 'err'); });
}
function fartSend(btn) {
  if (btn) btn.disabled = true;
  fartStatus('transmitting…', 'working');
  postJson('/fart/send', {}).then(function(d){
    if (d && d.ok) fartStatus('📡 ' + (d.fart || 'sent') + ' → air', 'ok');
    else fartStatus('send failed: ' + ((d && d.error) || '?'), 'err');
  }).catch(function(){ fartStatus('send error', 'err'); })
    .finally(function(){ if (btn) setTimeout(function(){ btn.disabled = false; }, 400); });
}

// ── Transmit helpers ──
function setTxStatus(text, cls) {
  var el = document.getElementById('tx-status');
  if (!el) return;
  el.className = 'st-line' + (cls ? ' ' + cls : '');
  el.textContent = text;
}
// The /tts answer says which engine spoke and how long it took; when Edge
// failed or was slow, Kokoro spoke instead and `fallback` says why.
function ttsResultText(d) {
  if (!d || !d.ok) return 'Error: ' + ((d && d.error) || 'failed');
  var how = (d.engine || 'TTS') + ', ' + (d.seconds || 0).toFixed(1) + ' s';
  if (d.fallback) return 'Playing with Kokoro (Edge ' + d.fallback + ')';
  return 'Sent — playing (' + how + ')';
}
function sendTTS() {
  var text = document.getElementById('tts-text').value.trim(); if (!text) return;
  var btn = document.getElementById('btn-tts-send'); btn.disabled = true;
  setTxStatus('Generating...', 'working');
  postJson('/tts', {text:text, voice:document.getElementById('tts-voice').value})
    .then(function(d){ setTxStatus(ttsResultText(d), d.ok ? (d.fallback ? 'working' : 'ok') : 'err'); btn.disabled=false; setTimeout(function(){setTxStatus('Ready');},8000); })
    .catch(function(){ setTxStatus('Network error','err'); btn.disabled=false; });
  if(document.activeElement) document.activeElement.blur();
}
function sendCW() {
  var text = document.getElementById('cw-text').value.trim(); if (!text) return;
  var btn = document.getElementById('btn-cw-send'); btn.disabled = true;
  setTxStatus('Sending...', 'working');
  postJson('/cw', {text:text, wpm:parseFloat(document.getElementById('cw-wpm').value)||20, freq:parseFloat(document.getElementById('cw-freq').value)||600, vol:parseFloat(document.getElementById('cw-vol').value)||1.0})
    .then(function(d){ setTxStatus(d.ok?'Sent — playing':'Error: '+(d.error||'failed'), d.ok?'ok':'err'); btn.disabled=false; setTimeout(function(){setTxStatus('Ready');},5000); })
    .catch(function(){ setTxStatus('Network error','err'); btn.disabled=false; });
  if(document.activeElement) document.activeElement.blur();
}
function sendAIText() {
  var text = document.getElementById('ai-text').value.trim(); if (!text) return;
  var btn = document.getElementById('btn-ai-send'); btn.disabled = true;
  setTxStatus('Submitted — processing...', 'working');
  postJson('/aitext', {text:text, target_secs:parseInt(document.getElementById('ai-secs').value)||30, voice:parseInt(document.getElementById('ai-voice').value)||1, top_text:document.getElementById('ai-top').value.trim(), tail_text:document.getElementById('ai-tail').value.trim()})
    .then(function(d){ setTxStatus(d.ok?'Running — check Smart Announce status':'Error: '+(d.error||'failed'), d.ok?'ok':'err'); btn.disabled=false; setTimeout(function(){setTxStatus('Ready');},15000); })
    .catch(function(){ setTxStatus('Network error','err'); btn.disabled=false; });
  if(document.activeElement) document.activeElement.blur();
}
function refreshSounds() {
  postJson('/refreshsounds',{}).then(function(d){
    if(!d.ok) return;
    var msg='Refreshed '+d.count+' sound'+(d.count!=1?'s':'');
    // Downloads land asynchronously — see the note in web_routes_automation.py.
    if(d.pending) msg+=', '+d.pending+' more loading in the background';
    if(d.selected&&d.categories&&d.selected.length<d.categories.length)
      msg+=' · '+d.selected.join(', ');
    showToast(msg);
  });
}
// toggleTestLoop lives in common.js. Defining it here
// too would shadow the shared version — this inline script loads after
// common.js — and reintroduce the blind-toggle bug.

// ── /status: panel visibility, playback files, smart announce, voices ──
createStatusPoller(function(s) {
  handleNotifications(s);
  function showIf(id,cond){var e=document.getElementById(id);if(e)e.style.display=cond?'':'none';}
  showIf('playback-panel', s.playback_enabled || !!s.netplayer);
  showIf('smart-announce-group', s.smart_announce_enabled);
  showIf('transmit-panel', s.tts_enabled);

  // Populate voice dropdowns from server-provided list (engine-aware)
  if (s.tts_voices && s.tts_voices.length) {
    var voices = s.tts_voices;
    var key = voices.map(function(v){return v.value;}).join(',');
    if (window._ttsVoiceKey !== key) {
      window._ttsVoiceKey = key;
      ['tts-voice','ai-voice'].forEach(function(id) {
        var sel = document.getElementById(id);
        if (!sel) return;
        var cur = sel.value;
        sel.innerHTML = voices.map(function(v) {
          return '<option value="'+v.value+'"'+(v.value===cur?' selected':'')+'>'+v.label+'</option>';
        }).join('');
        if (!sel.value && voices.length) sel.value = voices[0].value;
      });
    }
  }

  // Clear smart status spans, then repopulate from activity + countdowns
  for(var _si=1;_si<=3;_si++){var _sp=document.getElementById('smart-st-'+_si);if(_sp){_sp.textContent='';_sp.style.color='';}}
  if(s.smart_activity){
    for(var sk in s.smart_activity){
      if(sk==='0') continue;
      var sv=s.smart_activity[sk]; if(!sv) continue;
      var sCol=sv==='Done'?'var(--t-ok)':(sv.startsWith('Error')||sv.startsWith('No ')||sv.startsWith('Dropped'))?'var(--t-err)':'var(--t-warn)';
      var span=document.getElementById('smart-st-'+sk);
      if(span){span.textContent=sv; span.className='pb-name'; span.style.color=sCol;}
    }
  }
  // Show countdown in button if no activity text set
  if(s.smart_countdowns){
    for(var i=0;i<s.smart_countdowns.length;i++){
      var sc=s.smart_countdowns[i];
      var span=document.getElementById('smart-st-'+sc.id);
      if(span&&!span.textContent){span.textContent=sc.remaining; span.className='pb-name'; span.style.color='var(--t-text-dim)';}
    }
  }
  renderPlaybackGrid(s);
  syncLoopButton(s);
  renderBgm(s);
  renderNetPlayer(s);
});

// ── Automation ──
var _autoBusy=false,_autoHistBusy=false,_autoHistTick=0;
var _lastAutoTasksHTML='',_lastAutoHistHTML='';
function updateAutomation(){
  if(_autoBusy)return; _autoBusy=true;
  var _ac=new AbortController();setTimeout(function(){_ac.abort();},5000);
  fetch('/automationstatus',{signal:_ac.signal}).then(r=>r.json()).then(function(a){
    var panel=document.getElementById('automation-panel');
    if(!a.enabled){panel.style.display='none';return;} panel.style.display='';
    var hdr='<span class="'+(a.running?'green':'red')+flashCls('auto_running',!!a.running)+'">'+(a.running?'Running':'Stopped')+'</span>';
    hdr+=' &mdash; '+a.tasks.length+' tasks, '+a.repeater_count+' repeaters';
    if(a.radios.length)hdr+=', radios: '+a.radios.join(', ');else hdr+=', <span class="red">no radios</span>';
    if(a.recording)hdr+=' &mdash; <span class="red rec-indicator">REC</span>';
    document.getElementById('auto-header-status').innerHTML=hdr;
    var curDiv=document.getElementById('auto-current');
    if(a.current_task){curDiv.style.display='';var ct=null;for(var i=0;i<a.tasks.length;i++){if(a.tasks[i].name===a.current_task){ct=a.tasks[i];break;}}var d='<span class="white'+flashCls('auto_current',a.current_task)+'">'+a.current_task+'</span>';if(ct)d+=' &mdash; <span class="yellow">'+ct.action+'</span> on <span class="cyan">'+ct.radio+'</span>';if(a.recording)d+=' <span class="red">[RECORDING]</span>';document.getElementById('auto-current-detail').innerHTML=d;}else{curDiv.style.display='none';}
    var t='<div class="table-scroll"><table class="dash-tbl"><tr><th>Task</th><th>Action</th><th>Radio</th><th>Next</th><th>Last</th></tr>';
    for(var i=0;i<a.tasks.length;i++){var tk=a.tasks[i];var active=(tk.name===a.current_task);var next=tk.schedule_type==='interval'?fmtSecs(tk.next_run_secs):('at '+tk.at+(tk.last_run_date?' (done)':''));var last=tk.last_run_ago!==null?fmtSecs(tk.last_run_ago)+' ago':'--';t+='<tr'+(active?' class="active"':'')+'><td class="white">'+(active?'&#9654; ':'')+tk.name+'</td><td class="yellow">'+tk.action+'</td><td class="cyan">'+tk.radio+'</td><td>'+next+'</td><td class="dim">'+last+'</td></tr>';}
    t+='</table></div>';
    if(t!==_lastAutoTasksHTML){_lastAutoTasksHTML=t;document.getElementById('auto-tasks').innerHTML=t;}
    _autoHistTick++;
    if(_autoHistTick%3===0) _fetchAutoHistory();
  }).catch(function(){}).finally(function(){_autoBusy=false;});
}
function _fetchAutoHistory(){
  if(_autoHistBusy)return; _autoHistBusy=true;
  var _ac=new AbortController();setTimeout(function(){_ac.abort();},5000);
  fetch('/automationhistory',{signal:_ac.signal}).then(r=>r.json()).then(function(hist){
    if(!hist.length){var e='<div class="empty"><span class="empty-glyph">&#9675;</span>No completed tasks yet</div>';if(e!==_lastAutoHistHTML){_lastAutoHistHTML=e;document.getElementById('auto-history').innerHTML=e;}return;}
    var h='<div class="table-scroll"><table class="dash-tbl"><tr><th>Time</th><th>Task</th><th>Radio</th><th>Duration</th><th>Result</th></tr>';
    for(var i=0;i<Math.min(hist.length,20);i++){var e=hist[i];var res='';if(e.result){if(e.result.error)res='<span class="red">ERR: '+e.result.error+'</span>';else if(e.result.frequency){res=e.result.frequency+' MHz';if(e.result.recording)res+=' <span class="green">recorded</span>';if(e.result.signal&&e.result.signal.has_signal)res+=' <span class="green">signal</span>';}else if(e.result.scanned)res=e.result.scanned+' scanned, '+e.result.active+' active';else if(e.result.text)res='TTS: '+e.result.text.substring(0,30)+'...';}h+='<tr><td class="dim">'+e.time+'</td><td class="white">'+e.task+'</td><td class="cyan">'+e.radio+'</td><td>'+e.elapsed+'s</td><td>'+res+'</td></tr>';}
    h+='</table></div>';
    if(h!==_lastAutoHistHTML){_lastAutoHistHTML=h;document.getElementById('auto-history').innerHTML=h;}
  }).catch(function(){}).finally(function(){_autoHistBusy=false;});
}
setInterval(updateAutomation,5000);
updateAutomation();
