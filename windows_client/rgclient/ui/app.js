'use strict';
const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
const token = new URLSearchParams(location.search).get('t') || '';
let S = null, down = false, refused = '', choosingKey = false;

async function send(cmd, args) {
  try {
    const r = await fetch('/', {method: 'POST', headers: {'X-Token': token}, body: JSON.stringify({cmd, ...args})});
    return await r.json();
  } catch { return {ok: false, error: 'The client is not responding.'}; }
}
async function ask(cmd, args) {
  const r = await send(cmd, args);
  refused = r.ok ? '' : r.error;
  if (S) notes();
  return r;
}
const set = values => ask('set', {values});
const text = (el, t) => { if (el.textContent !== t) el.textContent = t; };
const lamp = (el, kind, t) => { el.className = 'lamp ' + kind; text(el.querySelector('span'), t); };
const clock = s => Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
const el = (tag, cls, t) => { const e = document.createElement(tag); if (cls) e.className = cls; if (t) e.textContent = t; return e; };

/* ── Meters: the Pi panel's way (tools/pi_panel/rgpanel.py). New levels 20
   times a second, drawn 30 times; a rise shows at once, a fall is gentle. ── */
const DRAW_MS = 33, FALL_MS = 250;
const meters = new Map();                       // element -> {want, at, kind}
function meter(box, value, kind = '') {
  let m = meters.get(box);
  if (!m) meters.set(box, m = {at: 0, kind, bar: box.firstElementChild});
  m.want = Math.max(0, Math.min(1, value));
  if (m.kind !== kind) {
    if (kind === 'tx' || m.kind === 'tx') m.at = 0;     // sent and received levels do not blend
    m.kind = kind;
  }
  if (box.className !== 'meter ' + kind) box.className = 'meter ' + kind;
}
let drawn = 0;
(function frame(now) {
  requestAnimationFrame(frame);
  const dt = now - drawn;
  if (dt < DRAW_MS - 3) return;
  drawn = now;
  for (const [box, m] of meters) {
    if (!box.isConnected) { meters.delete(box); continue; }
    let next = m.want >= m.at ? m.want : m.want + (m.at - m.want) * Math.exp(-dt / FALL_MS);
    if (Math.abs(next - m.want) < 0.002) next = m.want;
    if (next !== m.at || m.shown === undefined) m.bar.style.transform = `scaleX(${m.shown = m.at = next})`;
  }
})(0);

/* ── Talk key ────────────────────────────────────────────────────────── */
async function press() {
  if (down || !S) return;
  down = true;
  const r = await ask('talk', {key: 'down'});
  if (!r.ok) down = false;
  else if (!down) send('talk', {key: 'up'});    // let go before the answer came
}
function letGo() {
  if (!down) return;
  down = false;
  send('talk', {key: 'up'});
}
setInterval(async () => {                       // the client lets go by itself if these stop
  if (down && !S.set.latch && !(await send('talk', {key: 'refresh'})).ok) down = false;
}, 300);
const talk = $('#talk');
talk.addEventListener('pointerdown', e => { if (e.button === 0) { talk.setPointerCapture(e.pointerId); press(); } });
for (const name of ['pointerup', 'pointercancel', 'lostpointercapture']) talk.addEventListener(name, letGo);
const typing = t => t.closest('input:not([type=range]):not([type=checkbox]), select, textarea');
addEventListener('keydown', e => {
  if (choosingKey) return pickKey(e);
  if (e.code === 'Escape' && S) { down = false; send('talk', {key: 'stop'}); }
  if (e.code !== 'Space' || typing(e.target) || $('#radio').hidden) return;
  e.preventDefault();
  if (!e.repeat) press();
});
addEventListener('keyup', e => { if (e.code === 'Space' && !typing(e.target) && !$('#radio').hidden) { e.preventDefault(); letGo(); } });
addEventListener('blur', letGo);
document.addEventListener('visibilitychange', () => { if (document.hidden) letGo(); });
addEventListener('contextmenu', e => { if (!typing(e.target)) e.preventDefault(); });

/* ── Page ────────────────────────────────────────────────────────────── */
function tab(name) {
  letGo();
  for (const n of ['radio', 'settings']) {
    $('#' + n).hidden = n !== name;
    $('#tab-' + n).setAttribute('aria-selected', n === name);
  }
}
$('#tab-radio').onclick = () => tab('radio');
$('#tab-settings').onclick = () => tab('settings');

function notes() {
  const g = S.gw, list = [];
  const add = (kind, msg, label, act) => list.push({kind, msg, label, act});
  if (refused) add('err', refused, 'Dismiss', () => { refused = ''; notes(); });
  if (!S.set.gateway_host) add('info', 'Enter the address of your gateway to begin.', 'Settings', () => tab('settings'));
  if (g.rx_error) add('err', g.rx_error);
  if (g.api === 'old') add('warn', 'The gateway needs a restart before radios can be chosen here. Audio works.');
  if (g.api === 'login') add('warn', "The gateway asks for a login, so radios can't be shown here. Audio works.");
  const spk = S.dev.slots.speaker;
  if (['error', 'missing'].includes(spk.state)) add('err', 'Speaker: ' + spk.detail, 'Settings', () => tab('settings'));
  const prog = S.dev.slots.program;
  if (S.set.program_on && prog.state !== 'ok') add('warn', prog.state === 'off' ? 'The program feed is on, but no device is chosen for it.' : 'Program feed: ' + (prog.detail || 'starting'), 'Settings', () => tab('settings'));
  if (S.talk.reason) add('warn', S.talk.reason, 'Dismiss', () => ask('dismiss'));
  if (S.notice) add('info', S.notice, 'Dismiss', () => ask('dismiss'));
  if (S.update.status === 'new') add('info', 'An update is ready. It installs at the next start.', 'Restart now', () => ask('restart'));
  const key = JSON.stringify(list.map(n => [n.kind, n.msg]));
  const box = $('#notes');
  if (box.dataset.key === key) return;
  box.dataset.key = key;
  box.replaceChildren(...list.map(n => {
    const e = el('div', 'note ' + n.kind);
    e.append(el('span', '', n.msg));
    if (n.label) { const b = el('button', 'rb rb-sm', n.label); b.onclick = n.act; e.append(b); }
    return e;
  }));
}

function head() {
  const g = S.gw, spoken = S.talk;
  const all = g.tx && g.rx;
  lamp($('#lamp-link'), all ? 'ok' : g.online ? 'warn' : '',
    !g.online ? 'Offline' : all ? 'Connected' + (g.ms != null ? `, ${g.ms} ms` : '') : g.tx ? 'Waiting for audio' : 'Connecting');
  $('#lamp-link').title = g.error || '';
  text($('#online'), S.set.online ? 'Disconnect' : 'Connect');
  $('#online').hidden = !S.set.gateway_host;
  $('#lamp-rec').hidden = !S.rec.on;
  lamp($('#lamp-rec'), 'err', 'Recording ' + clock(S.rec.seconds));
}

const heard = () => S.radios.find(r => r.id === S.hear);
const spokenTo = () => S.radios.filter(r => r.sink && S.talk_to.includes(r.sink));
const unit = r => r.freq ? `${r.freq} MHz` : '';
function deck() {
  const h = heard(), t = spokenTo(), k = S.talk;
  text($('#hear-name'), h ? h.name : S.hear_bus || 'Nothing chosen');
  text($('#hear-mode'), h ? h.mode : '');
  const f = $('#hear-freq');
  const words = !(h && h.freq);
  f.parentElement.classList.toggle('words', words);
  $('#hear-unit').hidden = words || !S.gw.online;
  text(f, !S.gw.online ? 'Offline' : !words ? h.freq : h ? h.note || 'No frequency' : S.hear_bus ? 'A mix of sources' : S.gw.api === 'ok' ? 'Choose a radio below' : '');
  text($('#talk-name'), t.length ? t.map(r => r.name).join(', ') : S.talk_to.length ? S.talk_to.join(', ') : 'No radio');
  text($('#talk-freq'), t.length === 1 ? unit(t[0]) : '');

  let word = 'Talk', hint = S.set.latch ? 'Click, or press space' : 'Hold, or hold space', cls = '';
  const muted = t.length && t.every(r => r.tx_muted);
  if (k.limited || k.stopped === 'limit') { word = 'Stopped'; hint = 'Over too long. Release to talk again.'; cls = 'stopped'; }
  else if (k.on_air) {
    cls = 'air';
    const s = clock(k.seconds);
    if (k.keyed) { word = 'On air'; hint = t.map(r => r.name).join(', ') + ', ' + s; }
    else { word = 'Talking'; hint = !S.talk_to.length && S.gw.api === 'ok' ? 'No radio chosen: only the gateway hears you' : 'To the gateway, ' + s; }
  } else if (k.blocked) { word = 'Talk'; hint = k.blocked; cls = 'off'; }
  else if (muted) hint = `Transmit is muted on ${t[0].name}`;
  else if (S.gw.api === 'ok' && !S.talk_to.length) hint = 'No radio chosen: only the gateway hears you';
  talk.className = cls;
  text($('#talk-word'), word);
  text($('#talk-hint'), hint);
  if (S.set.latch && !k.latched) down = false;
}

const strips = new Map();
function radios() {
  const box = $('#radios');
  box.classList.toggle('busy', S.gw.busy);
  if (!S.radios.length) {
    strips.clear();
    const why = {off: 'Connect to the gateway to see its radios.', down: 'The gateway is not answering.', ok: 'The gateway has no radios right now.',
      old: 'Shown once the gateway has been restarted.', login: 'Not available while the gateway asks for a login.'}[S.gw.api];
    if (box.textContent !== why) box.replaceChildren(el('p', 'empty', why));
    return;
  }
  const ids = S.radios.map(r => r.id).join();
  if (box.dataset.ids !== ids || !strips.size) {
    box.dataset.ids = ids;
    strips.clear();
    box.replaceChildren(...S.radios.map(r => {
      const row = el('div', 'radio'), name = el('div', 'name'), l = el('span', 'lamp');
      l.append(el('i'), el('span'));
      name.append(l);
      const what = el('div', 'what'), bar = el('div', 'meter'), hear = el('button', 'rb hear', 'Hear'), say = el('button', 'rb say', 'Talk');
      bar.append(el('i'));
      hear.onclick = () => ask('hear', {id: S.hear === r.id ? null : r.id});
      say.onclick = () => chooseTalk(S.radios.find(x => x.id === r.id));
      row.append(name, what, bar, hear, say);
      strips.set(r.id, {row, l, what, bar, hear, say});
      return row;
    }));
  }
  for (const r of S.radios) {
    const x = strips.get(r.id), to = r.sink && S.talk_to.includes(r.sink);
    x.row.classList.toggle('away', !r.online);
    text(x.l.lastElementChild, r.name);
    text(x.what, [unit(r), r.mode, r.keyed ? 'Transmitting' : '', r.note || (r.online ? '' : 'Not connected'), r.sink && r.tx_muted ? 'Transmit muted' : ''].filter(Boolean).join(', ') || 'Ready');
    x.hear.classList.toggle('rb-active', S.hear === r.id);
    x.hear.setAttribute('aria-pressed', S.hear === r.id);
    x.say.style.visibility = r.sink ? '' : 'hidden';   // keeps the Hear keys in line
    x.say.classList.toggle('rb-active', !!to);
    x.say.setAttribute('aria-pressed', !!to);
  }
}
function chooseTalk(r) {
  const to = S.talk_to.includes(r.sink);
  // A live program feed keys the radio the moment it is chosen.
  if (!to && S.set.program_on && !confirm(`The program feed is on. It will start transmitting on ${r.name} now. Continue?`)) return;
  ask('talk_to', {sink: to ? null : r.sink});
}

/* ── Controls that mirror a setting ──────────────────────────────────── */
const busy = e => e === document.activeElement && e.matches('input:not([type=range]):not([type=checkbox]), select');
let sliding = null;
function slider(input, key) {
  input.addEventListener('input', () => { sliding = input; set({[key]: +input.value}); });
  input.addEventListener('change', () => setTimeout(() => { sliding = null; }, 300));
}
$$('.fader').forEach(f => {
  slider(f.querySelector('input'), f.dataset.key);
  const b = f.querySelector('.fader-on');
  if (b) b.onclick = () => {
    const on = !S.set[f.dataset.on], to = spokenTo();
    if (f.id === 'fader-program' && on && to.length && !confirm(`This transmits the program feed on ${to.map(r => r.name).join(', ')} until you turn it off. Continue?`)) return;
    set({[f.dataset.on]: on});
  };
});
slider($('#s-duck'), 'duck');
slider($('#effect-mix'), 'effect_mix');
$$('[data-check]').forEach(c => c.onchange = () => set({[c.dataset.check]: c.checked}));
$$('[data-text]').forEach(i => {
  i.onchange = () => set({[i.dataset.text]: i.inputMode === 'numeric' ? +i.value : i.value});
  i.onkeydown = e => { if (e.key === 'Enter') i.blur(); };
});
$$('[data-device]').forEach(s => s.onchange = () => ask('device', {kind: s.dataset.device, name: s.value === '-' ? null : s.value.slice(1)}));
$$('[data-open]').forEach(b => b.onclick = () => ask('open', {what: b.dataset.open}));
$('#online').onclick = () => set({online: !S.set.online});
$('#effect').onchange = e => set({effect: e.target.value, effect_on: e.target.value !== 'Raw'});
$('#effect-on').onclick = () => S.set.effect === 'Raw' ? $('#effect').focus() : set({effect_on: !S.set.effect_on});
$('#record').onclick = () => ask('record', {on: !S.rec.on});
$('#tone').onclick = () => ask('tone');
$('#rescan').onclick = () => ask('rescan');
$('#restart').onclick = () => ask('restart');
$('#quit').onclick = () => ask('quit');
$('#s-limit').onchange = e => set({talk_limit_s: +e.target.value});
$('#autostart').onchange = e => ask('autostart', {on: e.target.checked});
$('#hotkey').onclick = () => { choosingKey = true; text($('#hotkey'), 'Press a key'); };
function pickKey(e) {
  e.preventDefault();
  choosingKey = false;
  if (e.key !== 'Escape') set({hotkey_vk: e.keyCode, hotkey_name: e.key.length === 1 ? e.key.toUpperCase() : e.key, hotkey_on: true});
  else text($('#hotkey'), S.set.hotkey_name);
}

function options(sel, rows, value) {
  const key = JSON.stringify(rows);
  if (sel.dataset.key !== key) {
    sel.dataset.key = key;
    sel.replaceChildren(...rows.map(([v, t]) => { const o = el('option', '', t); o.value = v; return o; }));
  }
  if (!busy(sel)) sel.value = value;
}
function controls() {
  $$('.fader').forEach(f => {
    const i = f.querySelector('input'), v = S.set[f.dataset.key], b = f.querySelector('.fader-on');
    if (sliding !== i) i.value = v;
    text(f.querySelector('output'), (f.dataset.unit === ' dB' && v > 0 ? '+' : '') + v + f.dataset.unit);
    if (b) { const on = S.set[f.dataset.on]; b.classList.toggle('rb-active', on); b.setAttribute('aria-pressed', on); text(b, on ? 'On' : 'Off'); }
  });
  $('#fader-program').hidden = S.dev.slots.program.wanted === null && !S.set.program_on;
  options($('#effect'), S.effects.map(n => [n, n === 'Raw' ? 'None' : n]), S.set.effect);
  const fx = S.set.effect_on && S.set.effect !== 'Raw';
  $('#effect-on').classList.toggle('rb-active', fx); $('#effect-on').setAttribute('aria-pressed', fx); text($('#effect-on'), fx ? 'On' : 'Off');
  $('#mix').classList.toggle('off', !fx);
  if (sliding !== $('#effect-mix')) $('#effect-mix').value = S.set.effect_mix;
  text($('#mix-value'), S.set.effect_mix + '%');
  $('#record').classList.toggle('on', S.rec.on);
  text($('#record'), S.rec.on ? 'Stop recording' : 'Record');

  $$('[data-check]').forEach(c => { c.checked = S.set[c.dataset.check]; });
  $$('[data-text]').forEach(i => { if (!busy(i)) i.value = S.set[i.dataset.text]; });
  if (sliding !== $('#s-duck')) $('#s-duck').value = S.set.duck;
  text($('#s-duck').nextElementSibling, S.set.duck + '%');
  if (!busy($('#s-limit'))) $('#s-limit').value = S.set.talk_limit_s;
  if (!choosingKey) text($('#hotkey'), S.set.hotkey_name);
  $$('.windows-only').forEach(e => { e.hidden = !S.windows; });
  $('#autostart-row').hidden = S.autostart === null;
  $('#autostart').checked = !!S.autostart;

  $$('[data-device]').forEach(sel => {
    const slot = S.dev.slots[sel.dataset.device], names = S.dev[sel.dataset.device === 'speaker' ? 'out' : 'in'];
    const rows = [['=', 'Windows default'], ['-', sel.dataset.device === 'program' ? 'None' : 'Off'], ...names.map(n => ['=' + n, n])];
    // A saved device that is away, or whose old-style name was recognised, is still the choice.
    if (slot.wanted && !names.includes(slot.wanted)) rows.push(['=' + slot.wanted, slot.opened || slot.wanted + ' (not plugged in)']);
    if (sel.dataset.device === 'program') rows.shift();
    options(sel, rows, slot.wanted === null ? '-' : '=' + slot.wanted);
    lamp(sel.nextElementSibling, {ok: 'ok', off: '', missing: 'warn', error: 'err'}[slot.state],
      slot.state === 'ok' ? slot.wanted ? 'Working' : 'Using ' + slot.opened : slot.state === 'off' ? 'Not used' : slot.detail || 'Starting');
  });
  text($('#update'), {off: 'Updates are off.', current: 'Up to date.', new: 'An update is ready.', bad: 'The newest version failed to start here, so this one is kept.',
    none: 'The gateway offers no update.', failed: "Couldn't ask the gateway for updates."}[S.update.status] + ` Version ${S.update.version}.`);
  const s = S.stats, mb = n => (n / 1e6).toFixed(1) + ' MB';
  const facts = {'Received': mb(s.received), 'Sent': mb(s.sent), 'Playback delay': s.delay_ms + ' ms', 'Reconnects': s.reconnects, 'Interruptions in received audio': s.gaps,
    'Delay removed': s.trimmed_ms + ' ms', 'Sent audio dropped': s.dropped, 'Microphone gaps': s.mic_gaps};
  for (const [k, v] of Object.entries(S.dev.slots)) if (v.xruns) facts[`Glitches, ${k}`] = v.xruns;
  $('#stats').replaceChildren(...Object.entries(facts).flatMap(([k, v]) => [el('dt', '', k), el('dd', '', String(v))]));
}

/* ── Live data ───────────────────────────────────────────────────────── */
const events = new EventSource('/events?t=' + encodeURIComponent(token));
events.addEventListener('s', e => {
  S = JSON.parse(e.data);
  notes(); head(); deck(); radios(); controls();
});
events.addEventListener('m', e => {
  const [db, levels] = JSON.parse(e.data);
  for (const [id, [level, keyed]] of Object.entries(levels)) {
    const x = strips.get(id);
    if (!x) continue;
    meter(x.bar, level / 100, keyed ? 'tx' : '');
    x.l.className = 'lamp ' + (keyed ? 'err' : level > 2 ? 'ok' : '');
  }
  $$('.fader').forEach(f => { const v = db[+f.dataset.meter]; meter(f.querySelector('.meter'), (v + 60) / 57, v > -9 ? 'hot' : ''); });
});
events.onerror = () => {
  down = false;
  lamp($('#lamp-link'), 'err', 'Client stopped');
};
