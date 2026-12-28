// Script for txlog.html (moved out of the page, 2026-12).
// ── Channel filter ─────────────────────────────────────────────────────────
// A channel is bus + frequency tag (the repeater, and the receiver it came in
// on). With several buses feeding transcription the log is one mixed list;
// the filter narrows every view on this page and is remembered per browser.
var _chans = [];          // [{bus, freq, n, last}] from /transcription/channels
var _chSel = [];          // selected keys 'bus|freq'; empty = all
try { var _cs = JSON.parse(localStorage.getItem('txlog.channels') || '[]');
      if (Array.isArray(_cs)) _chSel = _cs; } catch (e) {}

function chKey(r) { return (r.bus || '') + '|' + (r.freq || ''); }
function chColor(key) {
  var h = 0;
  for (var i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) >>> 0;
  return 'hsl(' + (h % 360) + ' 65% 55%)';
}
function chLabel(c) {
  var b = c.bus ? c.bus.toUpperCase() : '(no bus)';
  return c.freq ? b + ' · ' + c.freq : b;
}
function chQuery() {
  return _chSel.length ? '&ch=' + encodeURIComponent(_chSel.join(',')) : '';
}
function chAttrs(r) {
  var k = chKey(r);
  return ' data-ch="' + _escA(k) + '" style="--ch:' + chColor(k) + '"';
}
function chLoad() {
  fetch('/transcription/channels?days=' + ACT_DAYS)
    .then(function(r) { if (!r.ok) throw 0; return r.json(); })
    .then(function(d) {
      _chans = d.channels || [];
      // Forget selections that no longer exist, so a stale filter never hides everything.
      var have = {}; _chans.forEach(function(c) { have[chKey(c)] = 1; });
      var kept = _chSel.filter(function(k) { return have[k]; });
      if (kept.length !== _chSel.length) { _chSel = kept; chSave(); chApply(); }
      chRender();
    })
    .catch(function() { document.getElementById('chan-bar').style.display = 'none'; });
}
function chRender() {
  var bar = document.getElementById('chan-bar');
  if (_chans.length < 2 && !_chSel.length) { bar.style.display = 'none'; return; }
  bar.style.display = '';
  var h = '<span class="lbl">Channels</span>' +
          '<button class="chan' + (_chSel.length ? '' : ' on') + '" data-k="">All</button>';
  _chans.forEach(function(c) {
    var k = chKey(c);
    h += '<button class="chan' + (_chSel.indexOf(k) >= 0 ? ' on' : '') + '" data-k="' + _escA(k) +
         '" style="--ch:' + chColor(k) + '" title="' + _escA(c.n + ' transmissions, last ' + _fmtFullTime(c.last)) + '">' +
         '<span class="dot"></span>' + _esc(chLabel(c)) + '<span class="n">' + c.n + '</span></button>';
  });
  h += '<span class="chan-hint">click = only that channel · shift-click = add/remove</span>';
  bar.innerHTML = h;
}
function chSave() { try { localStorage.setItem('txlog.channels', JSON.stringify(_chSel)); } catch (e) {} }
function chApply() {
  _newestTs = 0;
  loadPage(0);
  actLoad();
  if (document.getElementById('kw-input').value.trim()) doSearch();
}
document.addEventListener('click', function(e) {
  var b = e.target.closest && e.target.closest('#chan-bar .chan');
  if (!b) return;
  var k = b.getAttribute('data-k');
  if (!k) _chSel = [];
  else if (e.shiftKey || e.ctrlKey || e.metaKey) {
    var i = _chSel.indexOf(k);
    if (i >= 0) _chSel.splice(i, 1); else _chSel.push(k);
  } else _chSel = (_chSel.length === 1 && _chSel[0] === k) ? [] : [k];
  chSave(); chRender(); chApply();
});

var _offset   = 0;
var _limit    = 100;
var _newestTs = 0;   // ts of most recent row seen; used to skip no-op reloads

function _esc(s) {
  var d = document.createElement('div');
  d.textContent = String(s == null ? '' : s);
  return d.innerHTML;
}
function _escA(s) { return _esc(s).replace(/"/g, '&quot;'); }   // inside an attribute

// Who spoke, most certain first: the voice's name (named by you or by its
// callsign evidence), else the callsign said in this over (not yet confirmed
// for the voice), else the unnamed voice's number.
function callCell(sp) {
  if (!sp) return '<span class="call-none">—</span>';
  if (sp.parts && sp.parts.length > 1) {
    // One utterance, a speaker change inside it (fast turnaround on a net)
    return sp.parts.map(function(x) { return callCell(x); }).join('<span class="call-none"> → </span>');
  }
  var link = sp.profile_id ? ' href="/speakers#voice-' + sp.profile_id + '"' : '';
  if (sp.callsign || sp.name) {
    var by = (sp.label_source || '').indexOf('human') === 0 ? 'named by you' : 'named from its callsign evidence';
    return '<a class="call-named"' + link + ' title="' + _escA((sp.name ? sp.name + ' · ' : '') + 'voice #' + sp.profile_id + ', ' + by) + '">' +
           _esc(sp.callsign || sp.name) + '</a>';
  }
  if (sp.said) {
    return '<a class="call-said"' + link + ' title="' + _escA('said in this over; not confirmed for the voice yet' +
           (sp.profile_id ? ' (voice #' + sp.profile_id + ')' : '')) + '">' + _esc(sp.said) + '?</a>';
  }
  return '<a class="call-voice"' + link + ' title="unnamed voice">voice #' + sp.profile_id + '</a>';
}

// Today's rows show the time alone; anything older carries its date, so a
// log that has not been written for a while does not read as "last night".
function _fmtTime(ts) {
  var d = new Date(ts * 1000), t = d.toTimeString().slice(0, 8);
  return d.toDateString() === new Date().toDateString() ? t : RGC.fmtDay(ts * 1000) + ' ' + t;
}

// ── Activity charts ─────────────────────────────────────────────────────────
// Hourly counts come from /transcription/stats. A gateway that predates that
// route answers 404; the page then builds the same buckets from the newest
// 2,000 rows so the charts still work (over a shorter span).
var ACT_DAYS = 30;
function actLoad() {
  fetch('/transcription/stats?days=' + ACT_DAYS + chQuery())
    .then(function(r) { if (!r.ok) throw 0; return r.json(); })
    .then(function(s) { actRender(s.buckets || [], s.newest || 0, false); })
    .catch(function() {
      var map = {}, newest = 0;
      function page(off) {
        return fetch('/transcription/log?limit=500&offset=' + off + chQuery()).then(function(r) { return r.json(); }).then(function(d) {
          var rows = d.rows || [];
          rows.forEach(function(r) {
            var h = Math.floor(r.ts / 3600) * 3600;
            (map[h] = map[h] || [h, 0, 0])[1]++; map[h][2] += r.duration || 0;
            if (r.ts > newest) newest = r.ts;
          });
          if (rows.length === 500 && off < 1500) return page(off + 500);
        });
      }
      page(0).then(function() {
        var b = Object.keys(map).map(function(k) { return map[k]; }).sort(function(a, c) { return a[0] - c[0]; });
        actRender(b, newest, true);
      }).catch(function(){});
    });
}
function actRender(buckets, newest, partial) {
  var panel = document.getElementById('act-panel');
  if (!buckets.length) { panel.style.display = 'none'; return; }
  panel.style.display = '';
  // Day bins in local time, ending on the day of the newest entry.
  var end = new Date(newest * 1000); end.setHours(24, 0, 0, 0);
  var first = new Date(buckets[0][0] * 1000); first.setHours(0, 0, 0, 0);
  var nDays = Math.min(ACT_DAYS, Math.max(1, Math.round((end - first) / 86400000)));
  var days = [], heat = [], i;
  for (i = 0; i < nDays; i++) {
    var d0 = new Date(end); d0.setDate(d0.getDate() - (nDays - i));
    days.push({t0: d0.getTime(), v: 0, secs: 0});
  }
  for (i = 0; i < 7 * 24; i++) heat.push(0);
  buckets.forEach(function(b) {
    var d = new Date(b[0] * 1000);
    for (var k = days.length - 1; k >= 0; k--) if (b[0] * 1000 >= days[k].t0) { days[k].v += b[1]; days[k].secs += b[2]; break; }
    if (b[0] * 1000 >= days[0].t0) heat[((d.getDay() + 6) % 7) * 24 + d.getHours()] += b[1];
  });
  days.forEach(function(d) {
    d.label = RGC.fmtDay(d.t0) + ' \u00b7 ' + Math.round(d.secs / 60) + ' min of audio';
  });
  RGC.bars(document.getElementById('act-bars'), days, {
    fmt: function(v) { return v + (v === 1 ? ' transmission' : ' transmissions'); },
    onClick: function(day) {
      // Rows are newest-first: skip everything newer than the end of that day.
      var cut = day.t0 + 86400000, newer = 0;
      buckets.forEach(function(b) { if (b[0] * 1000 >= cut) newer += b[1]; });
      loadPage(newer);
      document.querySelector('.history-panel').scrollIntoView({behavior: 'smooth', block: 'start'});
    }
  });
  document.getElementById('act-from').textContent = RGC.fmtDay(days[0].t0);
  document.getElementById('act-to').textContent = RGC.fmtDay(days[days.length - 1].t0);
  document.getElementById('act-range').textContent = partial ? 'newest 2,000 entries' : nDays + ' days to ' + RGC.fmtDay(newest * 1000);
  // Heat map: one hue, darker-to-brighter = more traffic; empty hours stay dark.
  var max = Math.max.apply(null, heat), DOW = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'], h = '', c;
  for (var r = 0; r < 7; r++) {
    h += '<span class="hl">' + DOW[r] + '</span>';
    for (c = 0; c < 24; c++) {
      var v = heat[r * 24 + c];
      h += '<span class="hc' + (v ? '' : ' z') + '" data-t="' + DOW[r] + ' ' + String(c).padStart(2, '0') + ':00" data-v="' + v + '"'
         + (v ? ' style="opacity:' + (0.18 + 0.82 * v / max).toFixed(2) + '"' : '') + '></span>';
    }
  }
  h += '<span></span>';
  for (c = 0; c < 24; c++) h += '<span>' + (c % 6 === 0 ? String(c).padStart(2, '0') : '') + '</span>';
  var box = document.getElementById('act-heat');
  box.innerHTML = h;
  if (!box._bound) {
    box._bound = true;
    box.addEventListener('pointermove', function(e) {
      var t = e.target.getAttribute && e.target.getAttribute('data-t');
      if (!t) { RGC.tip.hide(); return; }
      var v = e.target.getAttribute('data-v'), rc = e.target.getBoundingClientRect();
      RGC.tip.show('<b>' + v + (v === '1' ? ' transmission' : ' transmissions') + '</b><span>' + t + '</span>', rc.left + rc.width / 2, rc.top);
    });
    box.addEventListener('pointerleave', RGC.tip.hide);
  }
}

function loadPage(offset) {
  offset = Math.max(0, Math.round(offset));
  fetch('/transcription/log?limit=' + _limit + '&offset=' + offset + chQuery())
    .then(function(r) { return r.json(); })
    .then(function(d) {
      var rows = d.rows || [];
      _offset = offset;
      var tbody = document.getElementById('hist-body');
      if (!rows.length && offset === 0) {
        tbody.innerHTML = '<tr class="empty-row"><td colspan="6">No transcriptions stored yet.</td></tr>';
      } else if (!rows.length) {
        tbody.innerHTML = '<tr class="empty-row"><td colspan="6">No more records.</td></tr>';
      } else {
        tbody.innerHTML = rows.map(function(r) {
          return '<tr' + chAttrs(r) + '>' +
            '<td class="col-time">' + _esc(_fmtTime(r.ts)) + '</td>' +
            '<td class="col-call">' + callCell(r.speaker) + '</td>' +
            '<td class="col-src">'  + _esc(r.source || '—') + '</td>' +
            '<td class="col-freq">' + _esc(r.freq   || '—') + '</td>' +
            '<td class="col-dur">'  + (r.duration ? _esc(r.duration.toFixed(1)) + 's' : '—') + '</td>' +
            '<td class="col-text">' + _esc(r.text)  + '</td>' +
            '</tr>';
        }).join('');
      }
      if (rows.length && offset === 0) _newestTs = rows[0].ts || 0;
      var showing = rows.length
        ? (_offset + 1) + '–' + (_offset + rows.length)
        : 'no records';
      document.getElementById('pager-info').textContent = showing;
      document.getElementById('btn-prev').disabled = _offset === 0;
      document.getElementById('btn-next').disabled = rows.length < _limit;
    })
    .catch(function() {
      document.getElementById('hist-body').innerHTML =
        '<tr class="empty-row"><td colspan="6">Failed to load history.</td></tr>';
    });
}

function submitQuery() {
  var q = document.getElementById('q-input').value.trim();
  if (!q) return;
  var box = document.getElementById('q-answer');
  var btn = document.getElementById('q-btn');
  var inp = document.getElementById('q-input');
  box.style.display = '';
  box.className = 'answer-box thinking';
  box.textContent = 'Thinking…';
  btn.disabled = true;
  inp.disabled = true;
  fetch('/transcription/query', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({question: q})
  })
  .then(function(r) { return r.json(); })
  .then(function(d) {
    btn.disabled = false;
    inp.disabled = false;
    if (d.ok) {
      box.className = 'answer-box ok';
      box.textContent = d.answer;
    } else {
      box.className = 'answer-box error';
      box.textContent = d.error || 'Query failed.';
    }
  })
  .catch(function() {
    btn.disabled = false;
    inp.disabled = false;
    box.className = 'answer-box error';
    box.textContent = 'Network error. Try again.';
  });
}

loadPage(0);
actLoad(); setInterval(actLoad, 300000);
chLoad(); setInterval(chLoad, 300000);

// Auto-refresh: only when on page 0 and there are actually new entries
setInterval(function() {
  if (_offset !== 0) return;
  fetch('/transcription/log?limit=1&offset=0' + chQuery())
    .then(function(r) { return r.json(); })
    .then(function(d) {
      var rows = d.rows || [];
      if (rows.length && rows[0].ts > _newestTs) loadPage(0);
    })
    .catch(function() {});
}, 5000);

// ── Keyword search + replay ───────────────────────────────────────────────
var _currentHitRow = null;

function _fmtFullTime(epoch) {
  var d = new Date(epoch * 1000);
  var pad = function(n){return n<10?'0'+n:n;};
  return d.getFullYear()+'-'+pad(d.getMonth()+1)+'-'+pad(d.getDate())+
         ' '+pad(d.getHours())+':'+pad(d.getMinutes())+':'+pad(d.getSeconds());
}

function doSearch() {
  var q = document.getElementById('kw-input').value.trim();
  var st = document.getElementById('kw-status');
  st.className = 'search-status';
  if (!q) { st.textContent = ''; renderHits([]); return; }
  st.textContent = 'searching…';
  fetch('/transcript_search?q=' + encodeURIComponent(q) + '&limit=200' + chQuery())
    .then(function(r){ return r.json(); })
    .then(function(d) {
      if (d.error) { st.className = 'search-status err'; st.textContent = d.error; renderHits([]); return; }
      var rows = d.results || [];
      st.textContent = rows.length + ' hit' + (rows.length===1?'':'s');
      renderHits(rows);
    })
    .catch(function(){ st.className='search-status err'; st.textContent='request failed'; });
}

function clearSearch() {
  document.getElementById('kw-input').value = '';
  document.getElementById('kw-status').textContent = '';
  renderHits([]);
}

function renderHits(rows) {
  var c = document.getElementById('kw-hits');
  c.innerHTML = '';
  for (var i = 0; i < rows.length; i++) {
    var r = rows[i];
    var row = document.createElement('div');
    row.className = 'hit';
    row.setAttribute('data-ch', chKey(r));
    row.style.setProperty('--ch', chColor(chKey(r)));
    var btn = document.createElement('button');
    btn.className = 'rb rb-sm hit-play';
    btn.textContent = '▶';
    if (!r.bus) {
      btn.disabled = true;
      btn.title = 'No bus recorded for this row (predates the play feature).';
    } else if (r.loop_available === false) {
      btn.disabled = true;
      btn.title = 'Recording rotated out of retention or loop disabled for this bus.';
    } else {
      (function(rr, rowEl){
        btn.onclick = function(){ playHit(rr, rowEl); };
      })(r, row);
    }
    row.appendChild(btn);

    var time = document.createElement('span');
    time.className = 'hit-time';
    time.textContent = _fmtFullTime(r.ts);
    row.appendChild(time);

    if (r.speaker) {
      var cc = document.createElement('span');
      cc.className = 'hit-call';
      cc.innerHTML = callCell(r.speaker);
      row.appendChild(cc);
    }

    var meta = document.createElement('span');
    meta.className = 'hit-meta';
    var metaParts = [];
    if (r.bus) metaParts.push(r.bus);
    if (r.source && r.source !== r.bus) metaParts.push(r.source);
    if (r.freq) metaParts.push(r.freq);
    meta.textContent = metaParts.join(' · ');
    row.appendChild(meta);

    var text = document.createElement('span');
    text.className = 'hit-text';
    text.textContent = r.text;
    row.appendChild(text);

    c.appendChild(row);
  }
}

function playHit(r, rowEl) {
  var audio = document.getElementById('hit-audio');
  var sp = document.getElementById('sticky-player');
  var spMeta = document.getElementById('sp-meta');
  var off = r.loop_offset || 0;
  var startEpoch = r.loop_start_epoch || r.ts;
  var url = '/loopaudio?bus=' + encodeURIComponent(r.bus) + '&ts=' + r.ts;

  sp.classList.remove('empty');
  audio.src = url;
  var _seekOnce = function(){ audio.currentTime = off; audio.removeEventListener('loadedmetadata', _seekOnce); };
  audio.addEventListener('loadedmetadata', _seekOnce);
  audio.play().catch(function(){});
  spMeta.textContent = _fmtFullTime(r.ts) + '  ·  ' + r.bus +
                       '  ·  +' + off.toFixed(1) + 's into segment ' +
                       _fmtFullTime(startEpoch);

  if (_currentHitRow) _currentHitRow.classList.remove('playing');
  rowEl.classList.add('playing');
  _currentHitRow = rowEl;
}
