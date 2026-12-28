"""Helpers for the KV4P link endpoints (``kv4p-vhf``, ``kv4p-uhf``, ...).

Each KV4P is a separately registered endpoint on the gateway link server.
Code that wants "the kv4p" (the old single-radio ids and keys) uses
first_endpoint(); execute() sends one a command.

For new code that genuinely needs per-instance data, call ``list_endpoints``
or read ``gw._link_last_status[name]`` directly.
"""

from typing import Optional


_KV4P_PREFIX = 'kv4p-'


def list_endpoints(gw) -> list:
    """Return [(name, LinkAudioSource)] for every connected kv4p endpoint."""
    eps = gw.link_endpoints or {}
    return [(n, s) for n, s in eps.items() if isinstance(n, str)
            and n.startswith(_KV4P_PREFIX)]


def first_endpoint(gw):
    """Return the first connected kv4p endpoint (LinkAudioSource) or None."""
    pairs = list_endpoints(gw)
    if not pairs:
        return None
    # Sort by name so the "first" is stable (kv4p-uhf would come before
    # kv4p-vhf alphabetically — fine, just deterministic).
    pairs.sort(key=lambda p: p[0])
    return pairs[0][1]


def first_endpoint_name(gw) -> Optional[str]:
    pairs = list_endpoints(gw)
    if not pairs:
        return None
    pairs.sort(key=lambda p: p[0])
    return pairs[0][0]


def find_endpoint(gw, instance_or_name):
    """Look up a kv4p endpoint by instance ('vhf'), short name ('kv4p-vhf'),
    or fall back to the first connected one.

    Endpoints register with their trailing 'hf' stripped ('kv4p-v' / 'kv4p-u'),
    so a caller passing 'vhf' or 'kv4p-vhf' still resolves correctly by
    trying the stripped form after the literal one.
    """
    if not instance_or_name:
        return first_endpoint(gw)
    eps = gw.link_endpoints or {}
    if instance_or_name in eps:
        return eps[instance_or_name]
    full = f'{_KV4P_PREFIX}{instance_or_name}'
    if full in eps:
        return eps[full]
    # Suffix-stripped fallback: 'vhf' → 'v', 'kv4p-vhf' → 'kv4p-v'.
    if instance_or_name.lower().endswith('hf'):
        short_inst = instance_or_name[:-2]
        if short_inst in eps:
            return eps[short_inst]
        short_full = f'{_KV4P_PREFIX}{short_inst}'
        if short_full in eps:
            return eps[short_full]
    return first_endpoint(gw)


def aggregate_status(gw) -> dict:
    """Roll up status across all kv4p endpoints for legacy single-instance
    status keys (kv4p_enabled / kv4p_level / kv4p_tx_level / kv4p_muted).

    First-endpoint wins; the dict also contains ``kv4p_endpoints`` mapping
    name → {audio_level, tx_audio_level, muted, status} for new consumers
    that want per-instance data.
    """
    first = first_endpoint(gw)
    enabled = first is not None and getattr(first, 'server_connected', False)
    per = {}
    status_cache = gw._link_last_status or {}
    for name, src in list_endpoints(gw):
        per[name] = {
            'audio_level': getattr(src, 'audio_level', 0),
            'tx_audio_level': getattr(src, 'tx_audio_level', 0),
            'muted': bool(getattr(src, 'muted', False)),
            'connected': bool(getattr(src, 'server_connected', False)),
            'status': status_cache.get(name, {}),
        }
    return {
        'kv4p_enabled': enabled,
        'kv4p_level': getattr(first, 'audio_level', 0) if first else 0,
        'kv4p_tx_level': getattr(first, 'tx_audio_level', 0) if first else 0,
        'kv4p_muted': bool(getattr(first, 'muted', False)) if first else False,
        'kv4p_endpoints': per,
    }


def execute(gw, cmd, instance=None):
    """Send a command to a kv4p endpoint. Returns the link server's submit
    result (dict with at least ``ok``: bool, or ``error``).
    """
    name = None
    if instance:
        full = f'{_KV4P_PREFIX}{instance}' if not instance.startswith(_KV4P_PREFIX) else instance
        if full in (gw.link_endpoints or {}):
            name = full
    if name is None:
        name = first_endpoint_name(gw)
    if not name:
        return {"ok": False, "error": "no kv4p endpoint connected"}
    srv = gw.link_server
    if not srv:
        return {"ok": False, "error": "link server not running"}
    try:
        if srv.send_command_to(name, cmd) is False and cmd.get('state'):
            return {"ok": False, "error": "locked after the time-out", "endpoint": name}
        return {"ok": True, "endpoint": name}
    except Exception as e:
        return {"ok": False, "error": str(e), "endpoint": name}


def set_muted(gw, muted, instance=None):
    """Toggle mute on a specific kv4p endpoint (or the first one)."""
    src = find_endpoint(gw, instance) if instance else first_endpoint(gw)
    if src is None:
        return False
    src.muted = bool(muted)
    return True
