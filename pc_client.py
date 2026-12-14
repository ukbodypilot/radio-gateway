"""Gateway side of the Windows client's radio panel.

The client shows every radio with a Hear and a Talk key. Behind them is the
ordinary routing graph, so this module only works out which edges to change:

  hear  the bus that feeds sink 'remote_audio_tx' (audio sent to the PC)
  talk  the bus that carries source 'remote_audio' (audio from the PC) and
        feeds the radio's '<id>_tx' sink

A sink takes exactly one bus (routing_rules), so a radio that already has a
bus is reused, never given a second one. A radio with no bus gets one of the
two buses named below, which are removed again when nothing uses them.
"""

from log_util import log_exc

PC_SINK = 'remote_audio_tx'
PC_SOURCE = 'remote_audio'
HEAR_BUS = 'pc_hear'
TALK_BUS = 'pc_talk'
_OWN = {HEAR_BUS: 'PC hear', TALK_BUS: 'PC talk'}


def _feeds(connections, bus):
    return [c['to'] for c in connections if c['type'] == 'bus-sink' and c['from'] == bus]


def _sources(connections, bus):
    return [c['from'] for c in connections if c['type'] == 'source-bus' and c['to'] == bus]


def _bus_of_sink(connections, sink):
    return next((c['from'] for c in connections
                 if c['type'] == 'bus-sink' and c['to'] == sink), None)


def current_route(connections, radio_ids):
    """Returns {'hear': radio id or None, 'hear_bus': id, 'talk': [sink ids]}."""
    hear_bus = _bus_of_sink(connections, PC_SINK)
    heard = [s for s in _sources(connections, hear_bus) if s in radio_ids] if hear_bus else []
    talk = []
    for c in connections:
        if c['type'] == 'source-bus' and c['from'] == PC_SOURCE:
            talk += [s for s in _feeds(connections, c['to'])
                     if s.endswith('_tx') and s != PC_SINK and s not in talk]
    return {'hear': heard[0] if len(heard) == 1 else None, 'hear_bus': hear_bus, 'talk': talk}


def plan_hear(busses, connections, radio):
    """Edges for hearing `radio` (None = nothing). Returns new connections."""
    conns = [c for c in connections if not (c['type'] == 'bus-sink' and c['to'] == PC_SINK)]
    if radio:
        carrying = [b['id'] for b in busses
                    if radio in _sources(conns, b['id']) and b['id'] != HEAR_BUS]
        # The bus with the fewest other sources is the one that is "this radio".
        carrying.sort(key=lambda b: len(_sources(conns, b)))
        bus = carrying[0] if carrying and len(_sources(conns, carrying[0])) == 1 else HEAR_BUS
        conns = [c for c in conns if c['to'] != HEAR_BUS or c['type'] != 'source-bus']
        if bus == HEAR_BUS:
            conns.append({'type': 'source-bus', 'from': radio, 'to': HEAR_BUS})
        conns.append({'type': 'bus-sink', 'from': bus, 'to': PC_SINK})
    else:
        conns = [c for c in conns if c['to'] != HEAR_BUS]
    return conns


def plan_talk(busses, connections, sink):
    """Edges for talking to `sink` (None = nobody). Returns new connections.

    Only edges that could key a radio are dropped: the PC's audio may also be
    wired to a listen bus on purpose, and that is none of our business.
    Raises ValueError when the radio hangs on a bus that can't take a talker.
    """
    def keys_radio(bus):
        return any(s.endswith('_tx') and s != PC_SINK for s in _feeds(connections, bus))

    conns = [c for c in connections
             if not (c['type'] == 'source-bus' and c['from'] == PC_SOURCE and keys_radio(c['to']))]
    conns = [c for c in conns if TALK_BUS not in (c['from'], c['to'])]
    if sink:
        bus = _bus_of_sink(conns, sink)
        if bus is None:
            bus = TALK_BUS
            conns.append({'type': 'bus-sink', 'from': TALK_BUS, 'to': sink})
        else:
            kind = next((b.get('type') for b in busses if b['id'] == bus), None)
            if kind != 'solo':
                raise ValueError(f"that radio is on the '{bus}' bus, a {kind} bus, "
                                 "which can't take the PC's voice. Change it on the Routing page.")
        conns.append({'type': 'source-bus', 'from': PC_SOURCE, 'to': bus})
    return conns


def apply_plan(busses, connections):
    """Bus list to match `connections`: adds or drops our two buses and
    refreshes each bus's own source and sink lists."""
    used = {c['to'] for c in connections if c['type'] == 'source-bus'}
    out = [b for b in busses if b['id'] not in _OWN or b['id'] in used]
    for bus_id, name in _OWN.items():
        if bus_id in used and not any(b['id'] == bus_id for b in out):
            out.append({'id': bus_id, 'name': name, 'type': 'solo', 'sources': [], 'sinks': []})
    for b in out:
        b['sources'] = _sources(connections, b['id'])
        b['sinks'] = _feeds(connections, b['id'])
    return out


# ── status for the client ──────────────────────────────────────────────────

def _mhz(value):
    try:
        value = float(value)
        return f'{value:.3f}' if value > 0 else ''
    except (TypeError, ValueError):
        return ''


def _link_tune(status):
    """(frequency, mode) out of whatever an endpoint reports."""
    band = status.get('band')
    if isinstance(band, list) and band:
        active = status.get('active_band', 0)
        b = band[active] if isinstance(active, int) and active < len(band) else band[0]
        return _mhz((b or {}).get('frequency')), str((b or {}).get('mode', '') or '')
    freq = status.get('freq') or status.get('frequency')
    return _mhz(freq), str(status.get('mode') or '') if 'freq' in status else ''


def _th9800_tune(gw):
    """The TH-9800's main side, as its display shows it."""
    cat = getattr(gw, 'cat_client', None)
    if not cat:
        return '', ''
    st = cat.get_radio_state()
    side = next((st[s] for s in ('left', 'right')
                 if (st.get(s) or {}).get('icons', {}).get('MAIN')), None)
    text = str((side or {}).get('display', '')).strip()
    return (f'{text[:3]}.{text[3:]}' if text.isdigit() and len(text) == 6 else text), ''


def radios(gw):
    """Everything the client can hear or talk to, with live levels."""
    out = []

    def add(rid, name, level, online=True, freq='', mode='', sink=None, keyed=False, note='', tx_muted=False, tx_level=0):
        out.append({'id': rid, 'name': name, 'level': int(level or 0), 'online': bool(online),
                    'freq': freq, 'mode': mode, 'sink': sink, 'keyed': bool(keyed), 'note': note,
                    'tx_muted': bool(tx_muted), 'tx_level': int(tx_level or 0)})

    th = getattr(gw, 'th9800_plugin', None)
    if th:
        freq, mode = _th9800_tune(gw)
        add('aioc', 'TH-9800', th.audio_level, freq=freq, mode=mode, sink='aioc_tx',
            keyed=getattr(th, 'ptt_active', False), tx_muted=getattr(th, 'tx_muted', False), tx_level=getattr(th, 'tx_audio_level', 0))
    for name, src in list(gw.link_endpoints.items()):
        rid = getattr(src, 'source_id', None)
        if not rid:
            continue
        st = gw._link_last_status.get(name, {}) or {}
        caps = getattr(src, '_endpoint_caps', {}) or {}
        freq, mode = _link_tune(st)
        off = st.get('radio_on') is False or (st.get('plugin') == 'd75' and not st.get('serial_connected'))
        add(rid, name, src.meter_level() if hasattr(src, 'meter_level') else src.audio_level,
            online=getattr(src, 'server_connected', True) and not off, freq='' if off else freq,
            mode='' if off else mode,
            sink=getattr(src, 'sink_id', None) if caps.get('ptt') else None,
            keyed=gw._link_ptt_active.get(name, False), note='Radio off' if off else '',
            tx_muted=gw.link_endpoint_settings.get(name, {}).get('tx_muted', False),
            tx_level=(getattr(gw, '_link_tx_levels', None) or {}).get(name, 0))
    sdr = getattr(gw, 'sdr_plugin', None)
    for n, suffix in ((1, ''), (2, '2')):
        tuner = getattr(sdr, f'_tuner{n}', None) if sdr else None
        if tuner:
            add(f'sdr{n}', f'SDR{n}', tuner.audio_level, online=getattr(sdr, f'tuner{n}_enabled', True),
                freq=_mhz(getattr(sdr, 'frequency' + suffix, 0)),
                mode=str(getattr(sdr, 'modulation' + suffix, '') or '').upper())
    for pid, plg in getattr(gw, '_external_plugins', {}).items():
        caps = getattr(plg, 'CAPABILITIES', None) or set()
        if 'audio_rx' in caps:
            node = str(getattr(plg, 'node', '') or '')
            add(pid, getattr(plg, 'PLUGIN_NAME', pid).replace(' (USRP)', ''),
                getattr(plg, 'audio_level', 0), online=getattr(plg, 'enabled', True),
                note=f'Node {node}' if node else '',
                sink=f'{pid}_tx' if 'audio_tx' in caps else None,
                keyed=getattr(plg, 'ptt_active', False), tx_muted=getattr(plg, 'tx_muted', False),
                tx_level=getattr(plg, 'tx_audio_level', 0))
    return out


def client_state(gw, connections):
    """The whole answer to GET /routing/client."""
    try:
        rows = radios(gw)
    except Exception:
        log_exc()
        rows = []
    data = {'radios': rows}
    data.update(current_route(connections, {r['id'] for r in rows}))
    src = getattr(gw, 'remote_audio_source', None)
    data['remote'] = src.talk_status() if hasattr(src, 'talk_status') else {}
    return data
