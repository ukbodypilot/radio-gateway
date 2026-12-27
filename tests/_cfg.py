"""A config stand-in with every schema default set, like the real Config.

Code reads `cfg.KEY` (CLAUDE.md), so a bare SimpleNamespace with only the keys
a test cares about raises AttributeError on the first key it forgot. Build
stubs from here instead: stub_config(SDR_DUCK=False)."""
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config_schema import DEFAULTS  # noqa: E402


def stub_config(**overrides):
    return types.SimpleNamespace(**{**DEFAULTS, **overrides})
