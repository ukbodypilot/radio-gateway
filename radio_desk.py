"""Planner behind the Radio desk page (/desk).

The page asks for results: hear this radio, record that one, send the
announcements out on AllStar 2. This module turns each one into edits of the
ordinary routing config, so the Routing editor always shows the same thing.

A radio's switches live on its OWN bus, one that carries that radio and nothing
else; it is made the first time a switch needs it. A radio is never put on a
second bus: sources hand each chunk to one reader, so two busses would get half
the audio each. A radio that only sits on a mix is therefore left to the editor.

Every function here takes (busses, connections) and returns new ones, or raises
DeskError with a sentence for the user. Saving, reloading, undo and scenes are
in web/desk_cmds.py.
"""

import copy
import re

import pc_client
from pc_client import HEAR_BUS, PC_SINK, PC_SOURCE, TALK_BUS, _bus_of_sink, _feeds, _sources
from routing_rules import MULTI_BUS_SINKS, RETIRED_SINKS

FILTERS = ('hpf', 'lpf', 'dfn', 'agc', 'comp')
PRESETS = {
    'Raw': (),
    'Light': ('hpf', 'lpf', 'comp'),
    'Clean': ('hpf', 'lpf', 'dfn', 'agc', 'comp'),
}
# Sinks offered as switches on a radio's row; whatever else its bus feeds is
# only listed.
SWITCH_SINKS = {
    'transcription': 'Transcribe',
    'broadcastify': 'Broadcastify',
    'broadcastify_l': 'Broadcastify L',
    'broadcastify_r': 'Broadcastify R',
    'mumble': 'Mumble',
}
# id: (name, what it is, sources that go on air together)
TALKERS = {
    'mic': ('Your mic', 'The MIC key in the header', ('webmic',)),
    'announcements': ('Announcements', 'Announcer and background music', ('announcer', 'bgm')),
    'sounds': ('Sounds', 'System sounds and net player', ('playback', 'netplayer')),
    'pc': ('Windows PC', 'The Talk key in the Windows client', (PC_SOURCE,)),
}


class DeskError(ValueError):
    """The choice can't be wired; str(e) is shown to the user."""


# ── reading the graph ──────────────────────────────────────────────────────

def is_radio_tx(sink):
    return sink.endswith('_tx') and sink != PC_SINK


def radio_sinks(connections, bus):
    return [s for s in _feeds(connections, bus) if is_radio_tx(s)]


def busses_of(busses, connections, source):
    return [b for b in busses if source in _sources(connections, b['id'])]


def own_bus(busses, connections, radio):
    """The bus that carries this radio alone, or None. The Windows client's
    own bus doesn't count: it goes away when the PC picks another radio."""
    return next((b for b in busses_of(busses, connections, radio)
                 if b['type'] in ('solo', 'listen') and b['id'] != HEAR_BUS
                 and _sources(connections, b['id']) == [radio]), None)


def preset_of(proc):
    on = {f for f in FILTERS if proc.get(f)}
    return next((n for n, fs in PRESETS.items() if set(fs) == on), 'Custom')


def bus_name(busses, bus_id):
    return next((b.get('name') or bus_id for b in busses if b['id'] == bus_id), bus_id)


# ── editing it ─────────────────────────────────────────────────────────────

def _drop(connections, kind, frm=None, to=None):
    return [c for c in connections if not (
        c['type'] == kind and frm in (None, c['from']) and to in (None, c['to']))]


def _edge(kind, frm, to):
    return {'type': kind, 'from': frm, 'to': to}


def _add_bus(busses, name):
    base = re.sub(r'[^a-z0-9]+', '_', name.lower()).strip('_') or 'radio'
    taken = {b['id'] for b in busses} | {HEAR_BUS, TALK_BUS}
    bus_id, n = base, 2
    while bus_id in taken:
        bus_id, n = f'{base}_{n}', n + 1
    bus = {'id': bus_id, 'name': name, 'type': 'solo', 'sources': [], 'sinks': []}
    busses.append(bus)
    return bus


def _need_own_bus(busses, conns, radio, name):
    """(bus, connections), making the radio its own bus if it has none."""
    bus = own_bus(busses, conns, radio)
    if bus:
        return bus, conns
    shared = [b for b in busses_of(busses, conns, radio) if b['id'] != HEAR_BUS]
    if shared:
        raise DeskError(f'{name} is mixed with other sources on the bus "{shared[0].get("name") or shared[0]["id"]}". '
                        'Change it in the Routing editor.')
    bus = _add_bus(busses, name)
    # The PC may be hearing it on the client's temporary bus: take that over.
    if radio in _sources(conns, HEAR_BUS):
        moved = _feeds(conns, HEAR_BUS)
        conns = [c for c in conns if HEAR_BUS not in (
            c['to'] if c['type'] == 'source-bus' else c['from'],)]
        conns += [_edge('bus-sink', bus['id'], s) for s in moved]
    return bus, conns + [_edge('source-bus', radio, bus['id'])]


def _set_filters(busses, bus, wanted):
    proc = bus.setdefault('processing', {})
    if 'dfn' in wanted and not proc.get('dfn'):
        # Denoise as it already runs elsewhere here, not at the bare defaults.
        like = next((b['processing'] for b in busses
                     if b is not bus and b.get('processing', {}).get('dfn')), {})
        for key, default in (('dfn_engine', None), ('dfn_mix', 1.0)):
            if key not in proc and like.get(key, default) is not None:
                proc[key] = like.get(key, default)
    for f in FILTERS:
        proc[f] = f in wanted


def set_listen(busses, conns, radio, name, on, only=True):
    """Hear a radio in the browser (the PCM stream). `only` stops the others."""
    if on:
        bus, conns = _need_own_bus(busses, conns, radio, name)
        if only:
            for b in busses:
                if b.get('processing', {}).get('pcm'):
                    b['processing']['pcm'] = False
        bus.setdefault('processing', {})['pcm'] = True
    else:
        bus = own_bus(busses, conns, radio)
        if bus:
            bus.setdefault('processing', {})['pcm'] = False
    return busses, conns


def set_record(busses, conns, radio, name, on):
    bus, conns = _need_own_bus(busses, conns, radio, name)
    bus.setdefault('processing', {})['loop'] = bool(on)
    return busses, conns


def set_sink(busses, conns, radio, name, sink, on):
    """Feed a radio to one of SWITCH_SINKS, taking it from whichever bus has it."""
    if sink not in SWITCH_SINKS:
        raise DeskError(f'unknown output: {sink}')
    bus, conns = _need_own_bus(busses, conns, radio, name)
    exclusive = on and sink not in MULTI_BUS_SINKS
    conns = _drop(conns, 'bus-sink', None if exclusive else bus['id'], sink)
    if on:
        conns.append(_edge('bus-sink', bus['id'], sink))
    return busses, conns


def set_sound(busses, conns, radio, name, preset):
    if preset not in PRESETS:
        raise DeskError(f'unknown sound: {preset}')
    bus, conns = _need_own_bus(busses, conns, radio, name)
    _set_filters(busses, bus, PRESETS[preset])
    return busses, conns


def set_filter(busses, conns, radio, name, filt, on):
    if filt not in FILTERS:
        raise DeskError(f'unknown filter: {filt}')
    bus, conns = _need_own_bus(busses, conns, radio, name)
    now = {f for f in FILTERS if bus.get('processing', {}).get(f)}
    _set_filters(busses, bus, now | {filt} if on else now - {filt})
    return busses, conns


def talker_targets(connections, group):
    """Radio sinks each of a talker's sources reaches: {source: [sinks]}."""
    return {s: [t for c in connections if c['type'] == 'source-bus' and c['from'] == s
                for t in radio_sinks(connections, c['to'])] for s in group}


def set_talker(busses, conns, talker, sink, radio_ids, present, sink_name=''):
    """Put a talker on air through `sink`, or off air (None).

    `present` limits it to sources this gateway has. Off drops only what could
    key a radio; the talker's bus and its sound stay for next time.
    """
    if talker not in TALKERS:
        raise DeskError(f'unknown talker: {talker}')
    if sink and not is_radio_tx(sink):
        raise DeskError(f"{sink} isn't a radio")
    if talker == 'pc':          # the Windows client moves this one too
        try:
            conns = pc_client.plan_talk(busses, conns, sink)
        except ValueError as e:
            raise DeskError(str(e)) from e
        return pc_client.apply_plan(busses, conns), conns

    name, group = TALKERS[talker][0], [s for s in TALKERS[talker][2] if s in present]
    if not group:
        raise DeskError(f"{name}: this gateway doesn't have that source")

    def solely(b):
        src = _sources(conns, b['id'])
        return b['type'] == 'solo' and src and set(src) <= set(group)

    for b in busses:            # off air first
        if radio_sinks(conns, b['id']) and set(group) & set(_sources(conns, b['id'])):
            if solely(b):
                conns = [c for c in conns if not (c['type'] == 'bus-sink' and c['from'] == b['id']
                                                  and is_radio_tx(c['to']))]
            else:
                conns = [c for c in conns if not (c['type'] == 'source-bus' and c['to'] == b['id']
                                                  and c['from'] in group)]
    if not sink:
        return busses, conns

    # Its own bus: one with only this talker on it, or that was left empty
    # when the talker joined another radio's bus.
    mine = next((b for b in busses if solely(b)), None) or next(
        (b for b in busses if b['type'] == 'solo' and b['id'].replace('_', '') in (talker, *group)
         and not _sources(conns, b['id'])), None)
    target = _bus_of_sink(conns, sink)
    label = sink_name or sink
    if target:
        bus = next((b for b in busses if b['id'] == target), None)
        if bus is None or bus['type'] != 'solo':
            raise DeskError(f'{label} is driven by the repeater or mix bus "{bus_name(busses, target)}". '
                            'Change it in the Routing editor.')
        if set(_sources(conns, target)) & set(radio_ids):
            raise DeskError(f'{label} is already relaying a radio on the bus "{bus_name(busses, target)}". '
                            'Change it in the Routing editor.')
        if target == TALK_BUS:
            # The Windows client deletes that bus when its operator lets go,
            # which would take this talker with it. Bring the PC over instead.
            bus = mine or _add_bus(busses, name)
            conns = [_edge('source-bus', c['from'], bus['id'])
                     if (c['type'], c['to']) == ('source-bus', TALK_BUS) else c
                     for c in _drop(conns, 'bus-sink', TALK_BUS)]
            conns.append(_edge('bus-sink', bus['id'], sink))
            busses = [b for b in busses if b['id'] != TALK_BUS]
    else:
        bus = mine or _add_bus(busses, name)
        conns = conns + [_edge('bus-sink', bus['id'], sink)]
    # One bus per source, so these edges move rather than multiply.
    conns = [c for c in conns if not (c['type'] == 'source-bus' and c['from'] in group)]
    return busses, conns + [_edge('source-bus', s, bus['id']) for s in group]


# ── snapshots (undo and scenes) ────────────────────────────────────────────

def _live(busses, connections):
    """Connections without leftovers that no bus or sink picks up."""
    ids = {b['id'] for b in busses}
    return [c for c in connections
            if (c['to'] if c['type'] == 'source-bus' else c['from']) in ids
            and not (c['type'] == 'bus-sink' and c['to'] in RETIRED_SINKS)]


def snapshot(busses, connections):
    """A detached copy, each bus's own source and sink lists brought in step."""
    busses, conns = copy.deepcopy(busses), copy.deepcopy(_live(busses, connections))
    for b in busses:
        b['sources'], b['sinks'] = _sources(conns, b['id']), _feeds(conns, b['id'])
    return {'busses': busses, 'connections': conns}


def same(a, b):
    """Do two snapshots do the same thing? Order doesn't count, and a key that
    is absent equals one that is off."""
    def key(s):
        def clean(v):
            return {k: x for k, x in (v or {}).items() if x not in (False, None, '')}
        return ({c['type'] + '|' + c['from'] + '|' + c['to'] for c in s['connections']},
                {x['id']: (x['type'], x.get('name'), bool(x.get('muted')), clean(x.get('processing')))
                 for x in s['busses']})
    return key(a) == key(b)


# ── what the page shows ────────────────────────────────────────────────────

def pretty(name):
    """'kv4p_vhf' as a person writes it: 'KV4P VHF'."""
    if not re.fullmatch(r'[a-z0-9_-]+', name):
        return name
    words = re.split(r'[_-]+', name)
    return ' '.join(w.upper() if len(w) < 2 or re.search(r'\d', w) or w in ('vhf', 'uhf')
                    else w[:1].upper() + w[1:] for w in words if w) or name


def view(busses, conns, radios, sources, sinks):
    """Rows for the page. `radios` is pc_client.radios(), `sources` and `sinks`
    are the lists from /routing/status."""
    src = {s['id']: s for s in sources}
    snk = {s['id']: s for s in sinks}
    names = {r['id']: pretty(r['name']) for r in radios}
    tx_names = {r['sink']: names[r['id']] for r in radios if r['sink']}

    def label(node):
        return names.get(node) or tx_names.get(node) or SWITCH_SINKS.get(node) or (
            snk.get(node) or src.get(node) or {}).get('name', node)

    rows = []
    for r in radios:
        on = busses_of(busses, conns, r['id'])
        bus = own_bus(busses, conns, r['id'])
        shared = next((b for b in on if b is not bus and b['id'] != HEAR_BUS), None) if not bus else None
        shown = bus or shared or {}
        proc = shown.get('processing', {})
        feeds = _feeds(conns, shown['id']) if shown else []
        rows.append({
            'id': r['id'], 'name': names[r['id']], 'freq': r['freq'], 'mode': r['mode'],
            'note': r['note'], 'online': r['online'],
            'bus': shown.get('id'), 'mixed_on': shared and (shared.get('name') or shared['id']),
            'listen': bool(proc.get('pcm')), 'record': bool(proc.get('loop')),
            'sinks': [s for s in feeds if s in SWITCH_SINKS],
            'relays': [label(s) for s in feeds if is_radio_tx(s)],
            'also': [label(s) for s in feeds if s not in SWITCH_SINKS and not is_radio_tx(s)],
            'filters': [f for f in FILTERS if proc.get(f)], 'sound': preset_of(proc),
            'gain': src.get(r['id'], {}).get('gain', 100),
            'muted': bool(src.get(r['id'], {}).get('muted')), 'bus_muted': bool(shown.get('muted')),
        })

    outputs = []
    for sid, name in SWITCH_SINKS.items():
        if sid in snk:
            feeder = None if sid in MULTI_BUS_SINKS else _bus_of_sink(conns, sid)
            outputs.append({'id': sid, 'name': name, 'enabled': bool(snk[sid].get('enabled', True)),
                            'from': feeder and bus_name(busses, feeder)})

    talkers = []
    for tid, (name, sub, group) in TALKERS.items():
        present = [s for s in group if s in src]
        if not present:
            continue
        reach = talker_targets(conns, present)
        targets = sorted({t for ts in reach.values() for t in ts})
        talkers.append({'id': tid, 'name': name, 'sub': sub, 'targets': targets,
                        'split': len({tuple(sorted(ts)) for ts in reach.values()}) > 1,
                        'muted': all(src[s].get('muted') for s in present)})

    wires = []
    for b in busses:
        ins, outs = _sources(conns, b['id']), [label(s) for s in _feeds(conns, b['id'])]
        proc = b.get('processing', {})
        outs = [n for k, n in (('pcm', 'this page'), ('mp3', 'MP3 stream'), ('loop', 'recorder'))
                if proc.get(k)] + outs
        if ins and outs:
            wires.append({'from': [label(s) for s in ins], 'to': outs, 'bus': b.get('name') or b['id']})

    return {
        'radios': rows, 'outputs': outputs, 'talkers': talkers, 'wires': wires,
        'targets': [{'sink': r['sink'], 'name': names[r['id']], 'online': r['online'],
                     'muted': r['tx_muted'], 'keyed': r['keyed']} for r in radios if r['sink']],
    }
