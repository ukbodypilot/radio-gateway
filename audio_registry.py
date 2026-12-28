"""Every audio source and radio on the gateway, by routing id.

One place answers "what is 'sdr1' / 'bgm' / 'kv4p_vhf_tx' / 'usrp'?" for the
bus manager, the routing page and the mixer. Before, each kept its own
list, and they disagreed (the routing page could not find EchoLink, the
mixer only knew a few ids).

Routing ids:
- 'sdr1', 'sdr2': the SDR tuners ('sdr' = tuner 1, or the plugin without tuners)
- GATEWAY_SOURCES below: the gateway's own sources ('aioc', 'bgm', ...)
- link endpoints: their source_id ('d75', 'kv4p_vhf'), sink '<id>_tx'
- plugins from plugins/: their id ('usrp'), sink '<id>_tx'
- 'aioc_tx': the TH-9800
"""
import re

# The TH-9800's names. It grew four over time; these are the canonical ones.
# - TH9800_ID ('th9800'): the plugin, config (ENABLE_TH9800), loop-recorder
#   and transcription channel names, MCP tools.
# - TH9800_SOURCE ('aioc') / TH9800_SINK ('aioc_tx'): its routing ids. Kept
#   as they are because routing_config.json, saved desk scenes and the Pi
#   panel already hold them; renaming would orphan Robin's saved routing.
# - 'radio' is the old web route (/radio page, the audio-processor key): a
#   page name, not an id. New code should not add it anywhere else.
TH9800_ID = 'th9800'
TH9800_SOURCE = 'aioc'
TH9800_SINK = 'aioc_tx'
TH9800_NAMES = frozenset({TH9800_ID, TH9800_SOURCE, TH9800_SINK})


def is_th9800(routing_id):
    """True for any of the TH-9800's ids ('th9800', 'aioc', 'aioc_tx')."""
    return routing_id in TH9800_NAMES

# (routing id, gateway attribute, priority on the primary listen bus,
# duckable). BGM is the bed (duckable); the announcer and Net Player are
# duckers (higher priority, not duckable). remote_audio takes both from the
# config.
GATEWAY_SOURCES = (
    (TH9800_SOURCE, 'th9800_plugin', 1, False),
    ('playback', 'playback_source', 0, False),
    ('bgm', 'bgm_source', 12, True),
    ('announcer', 'announcer_source', 1, False),
    ('netplayer', 'netplayer_source', 2, False),
    ('loop_playback', 'loop_playback_source', 10, True),
    ('webmic', 'web_mic_source', 0, False),
    ('announce', 'announce_input_source', 0, False),
    ('monitor', 'web_monitor_source', 5, False),
    ('mumble_rx', 'mumble_source', 0, False),
    ('remote_audio', 'remote_audio_source', None, None),
    ('echolink', 'echolink_source', 2, False),
)

def source_registry(gw):
    """Every audio source that exists now: {routing id: (source,
    listen_priority, duckable)}. A later entry wins a clash (plugins over
    endpoints)."""
    cfg = gw.config
    out = {}
    sdr = gw.sdr_plugin
    if sdr:
        # Each tuner's sdr_priority comes from SDR_PRIORITY_ORDER (1 for the
        # winner, 1.5 for the one it ducks).
        t1, t2 = getattr(sdr, '_tuner1', None), getattr(sdr, '_tuner2', None)
        if t1:
            out['sdr1'] = (t1, 10 + getattr(t1, 'sdr_priority', 1), cfg.SDR_DUCK)
        if t2:
            out['sdr2'] = (t2, 10 + getattr(t2, 'sdr_priority', 1), cfg.SDR2_DUCK)
        if not (t1 or t2):          # combined 'sdr' only without tuners
            out['sdr'] = (sdr, 11, cfg.SDR_DUCK)
    for sid, attr, prio, duck in GATEWAY_SOURCES:
        src = getattr(gw, attr)
        if not src:
            continue
        if sid == 'remote_audio':
            prio, duck = int(cfg.REMOTE_AUDIO_PRIORITY) + 10, cfg.REMOTE_AUDIO_DUCK
        out[sid] = (src, prio, duck)
    for name, src in list(gw.link_endpoints.items()):   # link threads add/remove entries
        sid = getattr(src, 'source_id', None) or re.sub(r'[^a-z0-9_]', '_', name.lower())
        out[sid] = (src, int(cfg.LINK_AUDIO_PRIORITY) + 10, cfg.LINK_AUDIO_DUCK)
    for pid, plugin in gw._external_plugins.items():
        duck = False if getattr(plugin, 'ptt_control', False) else getattr(plugin, 'duck', True)
        out[pid] = (plugin, getattr(plugin, 'priority', 5), duck)
    return out


def get_source(gw, source_id):
    """The source with this routing id, or None."""
    sdr = gw.sdr_plugin
    if source_id == 'sdr' and sdr:
        # Legacy id: tuner 1 when there is one, else the combined plugin
        return getattr(sdr, '_tuner1', None) or sdr
    entry = source_registry(gw).get(source_id)
    return entry[0] if entry else None


def get_radio(gw, routing_id):
    """The radio behind a source or TX sink id ('aioc', 'aioc_tx',
    'kv4p_vhf_tx', 'usrp_tx', ...), or None."""
    if routing_id in (TH9800_SINK, TH9800_SOURCE) and gw.th9800_plugin:
        return gw.th9800_plugin
    ext = gw._external_plugins
    if routing_id.endswith('_tx') and routing_id[:-3] in ext:
        return ext[routing_id[:-3]]
    if routing_id in ext:
        return ext[routing_id]
    for src in list(gw.link_endpoints.values()):   # link threads add/remove entries
        if routing_id in (getattr(src, 'sink_id', None), getattr(src, 'source_id', None)):
            return src
    return None


def get_object(gw, routing_id):
    """Any source or radio by routing id: what a gain slider or mute button
    on the routing page acts on."""
    return get_source(gw, routing_id) or get_radio(gw, routing_id)
