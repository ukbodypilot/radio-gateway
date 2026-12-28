"""A stand-in gateway for tests: every attribute RadioGateway declares.

Code that holds the gateway reads gw.<name> directly (gateway_core.py
declares everything in __init__ and _declare_setup_attrs), so a hand-made
SimpleNamespace with three attributes breaks as soon as the code reads a
fourth. stub_gateway() starts from all of them and takes overrides:

    gw = stub_gateway(config=stub_config(), playback_source=fake)

Plain values (None, numbers, strings, {}, set(), False) are copied as
written; anything built from config or a class is None, a deque stays a
deque and a lock stays a lock. The mixins' class-level values (e.g.
_ptt_radio) are included; methods are not: pass what the test needs.
"""
import ast
import collections
import os
import threading
import types

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DECLARING = ('__init__', '_declare_setup_attrs')


def _defaults():
    src = open(os.path.join(_ROOT, 'gateway_core.py')).read()
    out = {}
    for cls in ast.walk(ast.parse(src)):
        if not (isinstance(cls, ast.ClassDef) and cls.name == 'RadioGateway'):
            continue
        for fn in cls.body:
            if not (isinstance(fn, ast.FunctionDef) and fn.name in _DECLARING):
                continue
            for n in ast.walk(fn):
                if not isinstance(n, ast.Assign):
                    continue
                for t in n.targets:
                    if isinstance(t, ast.Attribute) and ast.unparse(t.value) == 'self':
                        out.setdefault(t.attr, n.value)
    # the mixins' class-level declarations
    for f in sorted(os.listdir(os.path.join(_ROOT, 'core'))):
        if not f.endswith('.py'):
            continue
        for cls in ast.parse(open(os.path.join(_ROOT, 'core', f)).read()).body:
            if isinstance(cls, ast.ClassDef) and cls.name.endswith('Mixin'):
                for st in cls.body:
                    if isinstance(st, ast.Assign):
                        for t in st.targets:
                            if isinstance(t, ast.Name):
                                out.setdefault(t.id, st.value)
    return out


def _value(node):
    try:
        return ast.literal_eval(node)
    except ValueError:      # not a plain literal
        s = ast.unparse(node)
    if s == 'set()':
        return set()
    if 'deque(' in s:
        return collections.deque(maxlen=200)
    if s.endswith('Lock()'):
        return threading.Lock()
    if s in ('LinkState()', 'TtsState()', 'MuteState()'):
        import sys
        sys.path.insert(0, _ROOT)
        from core.link_state import LinkState
        from core.services import MuteState, TtsState
        return {'LinkState()': LinkState, 'TtsState()': TtsState, 'MuteState()': MuteState}[s]()
    return None


_NODES = _defaults()


def stub_gateway(**overrides):
    """A SimpleNamespace with every declared gateway attribute, then overrides."""
    attrs = {k: _value(v) for k, v in _NODES.items()}
    # The stand-in's old names share their values with its service objects,
    # as RadioGateway's aliases do (core/services.py). A plain namespace can't
    # keep later assignments in step; tests that reassign one should use the
    # service (gw.link.endpoints = ...).
    from core.link_state import LINK_ALIASES
    from core.services import MUTE_ALIASES, TTS_ALIASES
    for service, table in (('link', LINK_ALIASES), ('tts', TTS_ALIASES), ('mutes', MUTE_ALIASES)):
        svc = overrides.get(service, attrs.get(service))
        if svc is None:
            continue
        for old, field in table.items():
            if old in overrides:
                setattr(svc, field, overrides[old])
            attrs[old] = getattr(svc, field)
    attrs.update(overrides)
    return types.SimpleNamespace(**attrs)


def declared_names():
    return set(_NODES)
