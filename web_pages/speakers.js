// Script for speakers.html (moved out of the page, 2026-12).
var _voices = [], _sel = null, _skipped = {};

function h(s) {
  return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}
function ago(ts) {
  if (!ts) return '—';
  var s = Date.now() / 1000 - ts;
  if (s < 90) return 'just now';
  if (s < 5400) return Math.round(s / 60) + ' min ago';
  if (s < 129600) return Math.round(s / 3600) + ' h ago';
  return Math.round(s / 86400) + ' d ago';
}
function when(ts) {
  var d = new Date(ts * 1000);
  return d.toLocaleDateString(undefined, {month: 'short', day: 'numeric'}) + ' ' +
         d.toLocaleTimeString(undefined, {hour: '2-digit', minute: '2-digit'});
}
function who(p) {
  var s = p.callsign || '';
  if (p.name) s += (s ? ' · ' : '') + p.name;
  return s;
}
function srcBadge(p) {
  var src = p.label_source || '';
  if (!p.identity_id) return src === 'human:cleared' ? '<span class="src human">cleared</span>' : '';
  var thin = p.thin ? ' <span class="src thin" title="This voice gave its label as its own call only ' + p.support +
             ' time(s). A thin label is the likeliest to hide a second person: listen before trusting it.">' +
             p.support + ' self-ID' + (p.support === 1 ? '' : 's') + '</span>' : '';
  return (src.indexOf('human') === 0 ? '<span class="src human">you</span>'
       : '<span class="src auto" title="' + h(src) + '">auto</span>') + thin;
}
function voiceName(id) {
  var p = _voices.find(function(v) { return v.id === id; });
  return p && who(p) ? who(p) + ' (#' + id + ')' : 'Voice #' + id;
}

// ── audio ──────────────────────────────────────────────────────────────────
// `at` = seconds into the over where the callsign was said (estimated from its
// place in the transcript; the ASR gives no word timings). Playback starts
// PREROLL seconds before it, so you hear the call without the whole over.
var PREROLL = 1.0;
var _clipUrls = {};
function playBtn(uttId, at) {
  var has = at != null && at > PREROLL;
  return '<button class="rb rb-sm play" data-play="' + uttId + '"' + (has ? ' data-at="' + at + '"' : '') +
         ' title="' + (has ? 'Play from just before the callsign (~' + Math.round(at) + ' s in)' : 'Play this over') +
         '">' + (has ? '▶⇥' : '▶') + '</button>';
}
// Fetched as a blob: an object URL is fully seekable whatever the server
// does with Range requests, so jumping to the callsign always works.
function clipUrl(id) {
  if (_clipUrls[id]) return Promise.resolve(_clipUrls[id]);
  return fetch('/speakers/clip?id=' + encodeURIComponent(id)).then(function(r) {
    if (!r.ok) throw new Error('no clip');
    return r.blob();
  }).then(function(b) { return (_clipUrls[id] = URL.createObjectURL(b)); });
}
document.addEventListener('click', function(e) {
  var b = e.target.closest && e.target.closest('[data-play]');
  if (!b) return;
  e.stopPropagation();
  var a = document.getElementById('player');
  var id = b.getAttribute('data-play');
  var at = parseFloat(b.getAttribute('data-at'));
  var from = isFinite(at) ? Math.max(0, at - PREROLL) : 0;
  document.querySelectorAll('.play.on').forEach(function(x) { x.classList.remove('on'); });
  if (a.getAttribute('data-id') === id && !a.paused) { a.pause(); return; }
  b.classList.add('on');
  clipUrl(id).then(function(url) {
    a.setAttribute('data-id', id);
    if (a.src !== url) a.src = url;
    var go = function() { try { a.currentTime = from; } catch (x) {} a.play().catch(function() { b.classList.remove('on'); }); };
    if (a.readyState >= 1 && a.src === url) go(); else a.onloadedmetadata = function() { a.onloadedmetadata = null; go(); };
  }).catch(function() { b.classList.remove('on'); b.title = 'clip no longer kept'; });
  a.onended = function() { b.classList.remove('on'); };
}, true);

// ── actions ────────────────────────────────────────────────────────────────
// The button that started an action: it (and its card) shows "Saving…" until
// the change is done, so a click is never repeated for want of feedback.
var _lastBtn = null;
document.addEventListener('click', function(e) {
  _lastBtn = e.target.closest ? e.target.closest('button') : null;
}, true);
function act(body) {
  var btn = _lastBtn, card = btn && btn.closest('.card');
  var scope = card ? card.querySelectorAll('button, input') : (btn ? [btn] : []);
  var label = btn ? btn.textContent : '';
  if (btn && btn.disabled) return Promise.resolve({ok: false});
  Array.prototype.forEach.call(scope, function(x) { x.disabled = true; });
  if (btn) btn.textContent = 'Saving…';
  return fetch('/speakers/api/action', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                        body: JSON.stringify(body)})
    .then(function(r) { return r.json(); })
    .then(function(d) {
      if (!d.ok) {
        Array.prototype.forEach.call(scope, function(x) { x.disabled = false; });
        if (btn) btn.textContent = label;
        alert(d.error || 'failed');
        return d;
      }
      if (card) card.remove();                  // answered: off the queue at once
      else if (btn) { btn.textContent = label; btn.disabled = false; }
      refresh();
      if (_sel) openVoice(_sel);
      return d;
    })
    .catch(function(e) {
      Array.prototype.forEach.call(scope, function(x) { x.disabled = false; });
      if (btn) btn.textContent = label;
      alert('request failed: ' + e);
    });
}
function labelVoice(pid, call, name) {
  call = (call || '').trim(); name = (name || '').trim();
  if (!call && !name) { alert('Give a callsign or a name'); return; }
  act({op: 'label', profile_id: pid, callsign: call, name: name});
}
function labelFrom(pid, prefix) {
  labelVoice(pid, document.getElementById(prefix + '-call').value, document.getElementById(prefix + '-name').value);
}

// ── review queue ───────────────────────────────────────────────────────────
function loadQueue() {
  fetch('/speakers/api/review').then(function(r) { return r.json(); }).then(function(d) {
    var q = document.getElementById('queue');
    if (!d.ok) { q.innerHTML = '<span class="err">' + h(d.error) + '</span>'; return; }
    var items = (d.items || []).filter(function(it) { return !_skipped[it.type + it.profiles.join(',')]; });
    if (!items.length) { q.innerHTML = '<span class="muted">Nothing to review right now.</span>'; return; }
    q.innerHTML = items.slice(0, 12).map(card).join('');
  });
}
function card(it, i) {
  var key = it.type + it.profiles.join(',');
  var kinds = {confirm: 'Confirm', conflict: 'Conflict', same: 'Same person?', name: 'Who is this?'};
  var voices = it.profiles.map(function(pid) {
    var s = (it.samples && it.samples[pid]) || [];
    return '<span class="vchip"><a onclick="openVoice(' + pid + ')">' + h(voiceName(pid)) + '</a>' +
           s.map(function(x) { return playBtn(x.id, x.at); }).join('') + '</span>';
  }).join('');
  var a = '', pid = it.profiles[0], f = 'q' + i;
  var form = '<input class="txt call" id="' + f + '-call" placeholder="callsign">' +
             '<input class="txt" id="' + f + '-name" placeholder="name" size="10">' +
             '<button class="rb rb-sm" onclick="labelFrom(' + pid + ',\'' + f + '\')">Label</button>';
  if (it.type === 'confirm') {
    a = '<button class="rb rb-sm" onclick="labelVoice(' + pid + ',\'' + h(it.callsign) + '\',\'\')">Yes, ' + h(it.callsign) + '</button>' +
        '<button class="rb rb-sm rb-warn" onclick="act({op:\'unlabel\',profile_id:' + pid + '})">No</button>' + form;
  } else if (it.type === 'conflict') {
    a = (it.candidates || []).slice(0, 2).map(function(c) {
          if (it.callsign && c.callsign === it.callsign) {
            // Keeping the label: the other calls in its overs are not this person.
            var dis = {};
            (it.candidates || []).forEach(function(o) { if (o.callsign !== it.callsign) dis[o.callsign] = o.weight || 0; });
            return '<button class="rb rb-sm" title="The label is right: the other calls are mentions or mishearings" ' +
                   'onclick=\'act({op:"keep_label",profile_id:' + pid + ',dismiss:' + h(JSON.stringify(dis)) + '})\'>It\'s ' +
                   h(c.callsign) + ' — keep label</button>';
          }
          return '<button class="rb rb-sm" onclick="labelVoice(' + pid + ',\'' + h(c.callsign) + '\',\'\')">It\'s ' + h(c.callsign) + '</button>';
        }).join('') + form;
  } else if (it.type === 'same') {
    a = '<button class="rb rb-sm" onclick="act({op:\'merge\',keep:' + it.profiles[0] + ',drop:' + it.profiles[1] + '})">Same person — merge</button>' +
        '<button class="rb rb-sm rb-warn" onclick="act({op:\'not_same\',a:' + it.profiles[0] + ',b:' + it.profiles[1] + '})">Different people</button>';
  } else {
    a = form;
  }
  var split = it.type === 'conflict' && (it.quotes || []).length > 1;
  var quotes = (it.quotes || []).map(function(q) {
    return '<div class="quote">' +
           (split ? '<input type="checkbox" class="split-tick" data-card="' + f + '" value="' + q.id + '" ' +
                    'title="Tick the overs that are a DIFFERENT person from the rest">' : '') +
           (q.clip ? playBtn(q.id, q.at) : '') +
           '<span class="qc">' + h(q.callsign) + '</span> “' + h(q.quote) + '”</div>';
  }).join('');
  // Suggested split: per other call, the overs where it was given plus the
  // ones that sound like them, ticked; to that call's own voice if it has one.
  (it.type === 'conflict' ? (it.groups || []) : []).forEach(function(g, k) {
    var gf = f + 'g' + k, n = g.seeds.length + g.overs.length;
    var ticks = g.seeds.map(function(id) {
      return '<label class="gt"><input type="checkbox" class="grp-tick" data-card="' + gf + '" value="' + id + '" checked>' +
             playBtn(id, null) + '<span class="qc">said ' + h(g.callsign) + '</span></label>';
    }).concat(g.overs.map(function(x) {
      return '<label class="gt" title="' + Math.round(x.score * 100) + '% like the ' + h(g.callsign) + ' over(s), ' +
             Math.round(x.was * 100) + '% like the rest"><input type="checkbox" class="grp-tick" data-card="' + gf +
             '" value="' + x.id + '" checked>' + (x.clip ? playBtn(x.id, null) : '') + '<span class="muted">#' + x.id + '</span></label>';
    })).join('');
    var btn = g.home
      ? '<button class="rb rb-sm" onclick="groupMove(' + pid + ',' + g.home + ',\'' + gf + '\')">Move ticked to #' + g.home + ' (' + h(g.callsign) + ')</button>'
      : '<button class="rb rb-sm" onclick="groupSplit(' + pid + ',\'' + h(g.callsign) + '\',\'' + gf + '\')">Split ticked off as ' + h(g.callsign) + '</button>';
    quotes += '<div class="split-row"><span><b>' + h(g.callsign) + '</b>: ' + g.seeds.length + ' over' + (g.seeds.length > 1 ? 's' : '') +
              ' giving the call' + (g.overs.length ? ' + ' + g.overs.length + ' that sound like ' + (g.seeds.length > 1 ? 'them' : 'it') : '') +
              '. Listen, untick any that are not ' + h(g.callsign) + ':</span>' + ticks + btn + '</div>';
  });
  if (split) {
    quotes += '<div class="split-row muted">Listen, tick the overs that are someone else, then ' +
              '<input class="txt call" id="' + f + '-scall" placeholder="their call (optional)">' +
              '<button class="rb rb-sm" onclick="splitOff(' + pid + ',\'' + f + '\')">Split ticked into a new voice</button></div>';
  }
  return '<div class="card"><div class="kind ' + it.type + '">' + (kinds[it.type] || it.type) + '</div>' +
         '<div class="prompt">' + h(it.prompt) + '</div>' + (quotes ? '<div class="quotes">' + quotes + '</div>' : '') +
         '<div class="voices">' + voices + '</div>' +
         '<div class="actions">' + a + '<button class="rb rb-sm" onclick="_skipped[\'' + h(key) + '\']=1;loadQueue()">Skip</button></div></div>';
}

function splitOff(pid, f) {
  var ids = Array.prototype.slice.call(document.querySelectorAll('.split-tick[data-card="' + f + '"]:checked'))
                 .map(function(x) { return parseInt(x.value, 10); });
  if (!ids.length) { alert('Tick the overs that are a different person first.'); return; }
  act({op: 'split_off', profile_id: pid, utt_ids: ids, callsign: document.getElementById(f + '-scall').value})
    .then(function(d) { if (d && d.ok && d.result) showSuggest(d.result.from, d.result.to, d.result.suggest || [], true); });
}
function groupIds(gf) {
  return Array.prototype.slice.call(document.querySelectorAll('.grp-tick[data-card="' + gf + '"]:checked'))
              .map(function(x) { return parseInt(x.value, 10); });
}
function groupMove(frm, to, gf) {
  var ids = groupIds(gf);
  if (!ids.length) { alert('Nothing ticked.'); return; }
  act({op: 'move_overs', from: frm, to: to, utt_ids: ids});
}
function groupSplit(pid, call, gf) {
  var ids = groupIds(gf);
  if (!ids.length) { alert('Nothing ticked.'); return; }
  act({op: 'split_off', profile_id: pid, utt_ids: ids, callsign: call})
    .then(function(d) { if (d && d.ok && d.result) showSuggest(d.result.from, d.result.to, d.result.suggest || [], true); });
}
// After a split: the old voice's other overs that sound more like the new one,
// ticked, for the human to listen to and move in one go.
var _sugN = 0;
function showSuggest(frm, to, list, quiet) {
  if (!list.length) { if (!quiet) alert('Nothing else in voice #' + frm + ' sounds closer to #' + to + '.'); return; }
  var f = 's' + (_sugN++);
  var rows = list.map(function(x) {
    return '<div class="quote"><input type="checkbox" class="move-tick" data-card="' + f + '" value="' + x.id + '" checked>' +
           (x.clip ? playBtn(x.id, null) : '') + '<span class="muted">over #' + x.id + ': ' +
           Math.round(x.score * 100) + '% like #' + to + ', ' + Math.round(x.was * 100) + '% like the rest of #' + frm + '</span></div>';
  }).join('');
  var c = document.createElement('div');
  c.className = 'card';
  c.innerHTML = '<div class="kind conflict">Also move?</div>' +
    '<div class="prompt">' + list.length + ' more over' + (list.length > 1 ? 's' : '') + ' in voice #' + frm +
    ' sound more like the new voice #' + to + '. Listen, untick any that are not, then move the rest.</div>' +
    '<div class="quotes">' + rows + '</div>' +
    '<div class="actions"><button class="rb rb-sm" onclick="moveTicked(' + frm + ',' + to + ',\'' + f + '\')">Move ticked to #' + to + '</button>' +
    '<button class="rb rb-sm" onclick="this.closest(\'.card\').remove()">Leave them</button></div>';
  document.getElementById('suggest').prepend(c);
}
function moveTicked(frm, to, f) {
  var ids = Array.prototype.slice.call(document.querySelectorAll('.move-tick[data-card="' + f + '"]:checked'))
                 .map(function(x) { return parseInt(x.value, 10); });
  if (!ids.length) { alert('Nothing ticked: use "Leave them".'); return; }
  act({op: 'move_overs', from: frm, to: to, utt_ids: ids});
}
function findMore(frm, to) {
  fetch('/speakers/api/action', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                 body: JSON.stringify({op: 'closer_to', from: frm, to: to})})
    .then(function(r) { return r.json(); })
    .then(function(d) { if (!d.ok) { alert(d.error || 'failed'); return; } showSuggest(frm, to, d.result.suggest || []); window.scrollTo(0, 0); });
}

// ── voices ─────────────────────────────────────────────────────────────────
function renderVoices() {
  var q = document.getElementById('q').value.trim().toLowerCase();
  var unnamed = document.getElementById('only-unnamed').checked;
  var thinOnly = document.getElementById('only-thin').checked;
  var rows = _voices.filter(function(p) {
    if (unnamed && p.identity_id) return false;
    if (thinOnly && !p.thin) return false;
    if (!q) return true;
    var hay = ('#' + p.id + ' ' + (p.callsign || '') + ' ' + (p.name || '') + ' ' + p.buses.join(' ') + ' ' + p.freqs.join(' ')).toLowerCase();
    return hay.indexOf(q) >= 0;
  });
  document.getElementById('voice-count').textContent = rows.length + ' of ' + _voices.length;
  document.getElementById('voices').innerHTML = rows.slice(0, 300).map(function(p) {
    var c = p.candidate;
    var ev = c ? h(c.callsign) + ' <span class="muted">' + c.weight + 'x, ' + c.days + 'd' +
                 (c.first_name ? ', ' + h(c.first_name) : '') + '</span>' : '<span class="muted">—</span>';
    return '<tr data-id="' + p.id + '"' + (p.id === _sel ? ' class="sel"' : '') + '>' +
           '<td>#' + p.id + '</td><td>' + h(who(p) || '') + ' ' + srcBadge(p) + '</td>' +
           '<td class="num">' + p.overs + '</td><td class="num">' + Math.round(p.seconds / 60) + ' min</td>' +
           '<td>' + h(p.buses.join(', ')) + (p.freqs.length ? ' <span class="muted">' + h(p.freqs.join(', ')) + '</span>' : '') + '</td>' +
           '<td>' + ago(p.last) + '</td><td>' + ev + '</td></tr>';
  }).join('');
}
document.getElementById('voices').addEventListener('click', function(e) {
  var tr = e.target.closest('tr[data-id]');
  if (tr) openVoice(parseInt(tr.getAttribute('data-id'), 10));
});

function openVoice(pid) {
  _sel = pid;
  fetch('/speakers/api/profile?id=' + pid).then(function(r) { return r.json(); }).then(function(d) {
    var box = document.getElementById('detail');
    box.style.display = '';
    if (!d.ok) { box.innerHTML = '<span class="err">' + h(d.error) + '</span>'; return; }
    var p = d.profile, id = d.identity || {}, v = d.verdict || {why: [], candidates: []}, L = d.licence;
    var title = (id.callsign || id.name) ? h([id.callsign, id.name].filter(Boolean).join(' · ')) : 'Voice #' + p.id;
    var html = '<h2>' + title + ' <span class="sub">voice #' + p.id + ' · ' + p.overs + ' overs · ' +
               Math.round((p.seconds || 0) / 60) + ' min · ' + h((p.buses || []).join(', ')) + '</span></h2>';
    html += '<div class="form"><input class="txt call" id="d-call" placeholder="callsign" value="' + h(id.callsign || '') + '">' +
            '<input class="txt" id="d-name" placeholder="name" value="' + h(id.name || '') + '">' +
            '<button class="rb rb-sm" onclick="labelFrom(' + p.id + ',\'d\')">Save label</button>' +
            (p.identity_id ? '<button class="rb rb-sm rb-warn" onclick="act({op:\'unlabel\',profile_id:' + p.id + '})">Not this person</button>' : '') +
            '<input class="txt" id="d-merge" placeholder="voice #" size="6">' +
            '<button class="rb rb-sm" onclick="mergeInto(' + p.id + ')">Merge that voice into this</button>' +
            '<button class="rb rb-sm" onclick="document.getElementById(\'detail\').style.display=\'none\';_sel=null;renderVoices()">Close</button></div>';
    html += '<div class="detail-grid"><div>';
    html += '<div class="muted">Why we think so</div><ul class="why">' +
            (v.why || []).map(function(w) { return '<li>' + h(w) + '</li>'; }).join('') +
            (p.label_source ? '<li>label source: ' + h(p.label_source) + '</li>' : '') + '</ul>';
    if (L) html += '<p class="muted">FCC: ' + h(L.name) + ', ' + h(L.city) + ' ' + h(L.state) +
                   ' · class ' + h(L.class || '?') + (L.status === 'A' ? '' : ' · <span class="err">not active</span>') + '</p>';
    if ((v.candidates || []).length > 1) html += '<p class="muted">Other calls heard from this voice: ' +
        v.candidates.slice(1).map(function(c) { return h(c.callsign) + ' ' + c.weight + 'x'; }).join(', ') + '</p>';
    if ((d.similar || []).length) {
      html += '<div class="muted">Sounds like</div><div class="simlist">' + d.similar.map(function(x) {
        var nm = [x.callsign, x.name].filter(Boolean).join(' · ') || 'Voice #' + x.id;
        return '<div class="sim"><a onclick="openVoice(' + x.id + ')">' + h(nm) + '</a> <span class="muted">' +
               h(x.words) + ' (' + x.similarity.toFixed(2) + '), ' + x.overs + ' overs</span> ' +
               (x.samples || []).map(function(s) { return playBtn(s.id, s.at); }).join('') +
               (x.different ? ' <span class="muted">marked different people</span>' :
                ' <button class="rb rb-sm" onclick="sameAs(' + p.id + ',' + x.id + ',' + (x.callsign || x.name ? 1 : 0) + ')">Same person</button>' +
                '<button class="rb rb-sm rb-warn" onclick="act({op:\'not_same\',a:' + p.id + ',b:' + x.id + '})">Different</button>') +
               '</div>';
      }).join('') + '</div>';
    }
    html += '<div class="muted">Samples (▶⇥ starts just before the callsign)</div><div class="row-actions">' +
            (d.samples || []).map(function(x) { return playBtn(x.id, x.at); }).join('') + '</div>';
    html += '</div><div><div class="muted">Recent overs (▶ play · ⇄ belongs to another voice)</div><div class="overs">' +
      (d.overs || []).map(function(o) {
        return '<div class="over"><span class="t">' + when(o.ts) + '</span>' + (o.clip ? playBtn(o.id, o.at) : '<span></span>') +
               '<span class="x">' + h(o.text || '(no transcript)') + ' <span class="muted">' + h(o.bus) +
               (o.score != null ? ' · ' + Number(o.score).toFixed(2) : '') + '</span></span>' +
               '<button class="rb rb-sm" title="Move this over to another voice" onclick="moveOver(' + o.id + ')">⇄</button></div>';
      }).join('') + '</div></div></div>';
    box.innerHTML = html;
    renderVoices();
    box.scrollIntoView({behavior: 'smooth', block: 'nearest'});
  });
}
// "Same person": merge into the NAMED voice when one of them has a name, so
// the name carries over; otherwise into the voice being viewed.
function sameAs(here, other, otherNamed) {
  var keep = otherNamed ? other : here, drop = otherNamed ? here : other;
  if (confirm('Merge ' + voiceName(drop) + ' into ' + voiceName(keep) + '? (can be undone)'))
    act({op: 'merge', keep: keep, drop: drop}).then(function(d) { if (d && d.ok) openVoice(keep); });
}
function mergeInto(keep) {
  var drop = parseInt((document.getElementById('d-merge').value || '').replace('#', ''), 10);
  if (!drop) { alert('Type the number of the voice to merge into this one'); return; }
  if (confirm('Merge ' + voiceName(drop) + ' into ' + voiceName(keep) + '? (can be undone)')) act({op: 'merge', keep: keep, drop: drop});
}
function moveOver(uttId) {
  var to = prompt('Move this over to which voice? Type a voice number, or "new" for a voice of its own.', 'new');
  if (to === null) return;
  to = to.trim().replace('#', '');
  act({op: 'move_over', utt_id: uttId, to_profile: to === 'new' || to === '' ? null : parseInt(to, 10)});
}

function runNightly(btn) {
  btn.disabled = true; btn.textContent = 'Re-clustering…';
  act({op: 'nightly'}).then(function(d) {
    btn.disabled = false; btn.textContent = 'Re-cluster now';
    if (d && d.ok && d.result) {
      var r = d.result;
      alert('Re-cluster: ' + (r.reassigned || 0) + ' overs moved, ' + (r.adopted || 0) + ' adopted, ' + (r.released || 0) + ' released, ' +
            (r.merged || 0) + ' voices merged, ' + (r.named || 0) + ' named' +
            (r.clips_removed ? ', ' + r.clips_removed + ' old clips pruned' : '') + '.');
    }
  });
}

// ── audit ──────────────────────────────────────────────────────────────────
function loadAudit() {
  fetch('/speakers/api/audit').then(function(r) { return r.json(); }).then(function(d) {
    var undone = {};
    (d.rows || []).forEach(function(r) { if (r.action === 'undo') undone[r.payload.of] = 1; });
    var rows = (d.rows || []).filter(function(r) { return r.action !== 'undo'; }).slice(0, 25);
    document.getElementById('audit').innerHTML = rows.length ? rows.map(function(r) {
      var p = r.payload, t;
      if (r.action === 'label') t = 'labelled voice #' + p.profile_id + ' ' + [p.callsign, p.name].filter(Boolean).join(' · ');
      else if (r.action === 'name_profile') t = 'auto-named voice #' + p.profile_id + ' ' + p.callsign + ' (' + p.self_ids + ' self-IDs)';
      else if (r.action === 'unlabel') t = 'cleared the name of voice #' + p.profile_id;
      else if (r.action === 'merge') t = 'merged voice #' + p.drop + ' into #' + p.keep + ' (' + (p.moved || []).length + ' overs)';
      else if (r.action === 'move_over') t = 'moved an over from #' + p.frm + ' to #' + p.to;
      else if (r.action === 'keep_label') t = 'kept voice #' + p.profile_id + ' as ' + p.callsign + ' (not ' + Object.keys(p.dismissed || {}).join(', ') + ')';
      else if (r.action === 'split_off') t = 'split ' + (p.utt_ids || []).length + ' overs of voice #' + p.frm + ' into new voice #' + p.to;
      else if (r.action === 'move_overs') t = 'moved ' + (p.utt_ids || []).length + ' overs from #' + p.frm + ' to #' + p.to;
      else if (r.action === 'not_same') t = 'voices #' + p.a + ' and #' + p.b + ' are different people';
      else if (r.action === 'reassign') t = 're-cluster moved ' + (p.moves || []).length + ' overs';
      else if (r.action === 'release') t = 're-cluster released ' + (p.releases || []).length + ' overs that no longer fit their voice';
      else if (r.action === 'recluster_done') return '';
      else if (r.action === 'model_switch') t = 'switched fingerprints ' + p.frm + ' → ' + p.to + ' (' + p.voices + ' voices)';
      else t = r.action;
      return '<div class="a"><span class="muted">' + when(r.ts) + '</span><span>' + (r.actor === 'auto' ? 'auto: ' : '') + h(t) + '</span>' +
             (undone[r.id] ? '<span class="muted">undone</span>'
                           : (r.action === 'split_off'
                              ? '<button class="rb rb-sm" title="Other overs of #' + p.frm + ' that sound like #' + p.to + '" ' +
                                'onclick="findMore(' + p.frm + ',' + p.to + ')">Find more</button>' : '') +
                             '<button class="rb rb-sm" onclick="act({op:\'undo\',audit_id:' + r.id + '})">Undo</button>') + '</div>';
    }).join('') : '<span class="muted">No changes yet.</span>';
  });
}

// ── status + refresh ───────────────────────────────────────────────────────
function pct(x) { return x == null ? '–' : Math.round(x * 100) + '%'; }
function quality(q) {
  if (!q) return '';
  return '<span title="Last 7 days. Self-IDs agreeing = an over saying &quot;this is CALL&quot; sits in the voice ' +
         'that most often gives CALL (below 100% = voices still mix people). Placed = overs put in a voice.">7 d: <b>' +
         pct(q.selfid_purity) + '</b> of ' + q.selfids + ' self-IDs agree · <b>' + pct(q.placed_share) + '</b> placed · <b>' +
         pct(q.named_share) + '</b> named</span>';
}
function refresh() {
  fetch('/speakers/api/profiles').then(function(r) { return r.json(); }).then(function(d) {
    if (!d.ok) { document.getElementById('status').innerHTML = '<span class="err">' + h(d.error) + '</span>'; return; }
    _voices = d.profiles || [];
    var s = d.status || {}, c = s.counters || {}, cs = s.callsigns || {}, uls = cs.uls || {};
    var named = _voices.filter(function(p) { return p.identity_id; }).length;
    var overs = _voices.reduce(function(a, p) { return a + p.overs; }, 0);
    document.getElementById('status').innerHTML =
      '<span><b>' + _voices.length + '</b> voices</span><span><b>' + named + '</b> named</span>' +
      '<span><b>' + overs + '</b> overs</span>' +
      '<span>model <b>' + h(s.model || '?') + '</b></span>' +
      '<span>queue <b>' + (s.queue || 0) + '</b>' + (c.dropped ? ' · <span class="err">' + c.dropped + ' dropped</span>' : '') + '</span>' +
      '<span>FCC table <b>' + h(uls.state || 'off') + '</b></span>' +
      quality((s.quality || {})['7d']) +
      (s.last_error ? '<span class="err" title="' + h(s.last_error) + '">last error</span>' : '');
    renderVoices();
  });
  loadQueue();
  loadAudit();
}
refresh();
setInterval(refresh, 60000);
var m = location.hash.match(/voice-(\d+)/);
if (m) openVoice(parseInt(m[1], 10));
