"""Commands behind the Radio desk page: GET /desk/state, POST /desk/cmd.

The choices are turned into wiring by radio_desk.py; this half applies them,
keeps the undo list (in memory) and the scenes (radio_scenes.json).
"""

import json
import os

import pc_client
import radio_desk as desk
from log_util import log_exc
from routing_rules import describe_conflicts, find_sink_conflicts

UNDO_DEPTH = 20


class _DeskCmdsMixin:
    _desk_undo = ()     # newest last: {'label', 'before', 'after', 'scene'}

    # ── state ─────────────────────────────────────────────────────

    def _desk_state(self):
        status = self._get_routing_status()
        busses, conns = status['busses'], status['connections']
        try:
            radios = pc_client.radios(self.gateway)
        except Exception:
            log_exc()
            radios = []
        data = desk.view(busses, conns, radios, status['sources'], status['sinks'])
        now, store = desk.snapshot(busses, conns), self._load_scenes()
        current = store['current'] if store['current'] in store['scenes'] else None
        data['scenes'] = list(store['scenes'])
        data['scene'] = current
        data['scene_changed'] = bool(current) and not desk.same(store['scenes'][current], now)
        data['undo'] = self._desk_undo[-1]['label'] if self._desk_undo else None
        return data

    # ── commands ──────────────────────────────────────────────────

    def _handle_desk_cmd(self, data):
        # The same lock as the Routing page: both read, change and write one file.
        with self._routing_lock:
            try:
                handler = self._DESK_CMDS.get(data.get('cmd', ''))
                if not handler:
                    return {'ok': False, 'error': f"unknown command: {data.get('cmd', '')}"}
                return handler(self, data)
            except desk.DeskError as e:
                return {'ok': False, 'error': str(e)}

    def _desk_radio(self, data):
        rid = data.get('radio')
        r = next((r for r in pc_client.radios(self.gateway) if r['id'] == rid), None)
        if not r:
            raise desk.DeskError(f'{rid} is not connected')
        return rid, desk.pretty(r['name'])

    def _desk_change(self, plan, label, scene=None):
        """Run a planner function on the saved routing and make it live."""
        busses, conns, _layout = self._load_routing_config()
        before = desk.snapshot(busses, conns)
        after = desk.snapshot(*plan(**desk.snapshot(busses, conns)))
        store = self._load_scenes()
        if desk.same(before, after) and scene in (None, store['current']):
            return {'ok': True, 'label': label}
        result = self._desk_apply(before, after)
        if not result.get('ok'):
            return result
        self._desk_undo = (*self._desk_undo, {
            'label': label, 'before': before, 'after': after, 'scene': store['current']})[-UNDO_DEPTH:]
        if scene:
            self._save_scenes({**store, 'current': scene})
        return {**result, 'label': label, 'undo': True}

    def _desk_apply(self, before, after):
        conflicts = find_sink_conflicts(after['connections'])
        if conflicts:
            return {'ok': False, 'error': describe_conflicts(conflicts)}
        self._save_routing_config(after['busses'], after['connections'])
        saved = self._load_routing_config()
        if not desk.same(desk.snapshot(saved[0], saved[1]), after):
            return {'ok': False, 'error': 'The routing file could not be saved. See the gateway log.'}
        result = self._reload_routing()
        recorder = getattr(self.gateway, 'loop_recorder', None)
        if recorder:
            def recording(snap):
                return {b['id'] for b in snap['busses'] if b.get('processing', {}).get('loop')}
            for bus_id in recording(before) - recording(after):
                recorder.stop(bus_id)
        return result

    def _desk_cmd_listen(self, data):
        rid, name = self._desk_radio(data)
        on, only = bool(data.get('on')), bool(data.get('only', True))
        return self._desk_change(
            lambda busses, connections: desk.set_listen(busses, connections, rid, name, on, only),
            f'Listening to {name}' if on else f'Stopped listening to {name}')

    def _desk_cmd_record(self, data):
        rid, name = self._desk_radio(data)
        on = bool(data.get('on'))
        return self._desk_change(
            lambda busses, connections: desk.set_record(busses, connections, rid, name, on),
            f'Recording {name}' if on else f'Stopped recording {name}')

    def _desk_cmd_sink(self, data):
        rid, name = self._desk_radio(data)
        sink, on = data.get('sink', ''), bool(data.get('on'))
        out = desk.SWITCH_SINKS.get(sink, sink)
        return self._desk_change(
            lambda busses, connections: desk.set_sink(busses, connections, rid, name, sink, on),
            f'{out}: {name}' if on else f'{out}: {name} off')

    def _desk_cmd_sound(self, data):
        rid, name = self._desk_radio(data)
        preset = data.get('preset', '')
        return self._desk_change(
            lambda busses, connections: desk.set_sound(busses, connections, rid, name, preset),
            f'{name} sound: {preset}')

    def _desk_cmd_filter(self, data):
        rid, name = self._desk_radio(data)
        filt, on = data.get('filter', ''), bool(data.get('on'))
        return self._desk_change(
            lambda busses, connections: desk.set_filter(busses, connections, rid, name, filt, on),
            f'{name} sound changed')

    def _desk_cmd_air(self, data):
        """Which radio a talker goes out on. This can key that radio as soon as
        the talker makes a sound."""
        talker, sink = data.get('talker', ''), data.get('sink') or None
        radios = pc_client.radios(self.gateway)
        target = next((desk.pretty(r['name']) for r in radios if r['sink'] == sink), None)
        if sink and not target:
            raise desk.DeskError(f'{sink} is not connected')
        present = {s['id'] for s in self._get_routing_status()['sources']}
        ids = {r['id'] for r in radios}
        name = desk.TALKERS.get(talker, (talker,))[0]
        return self._desk_change(
            lambda busses, connections: desk.set_talker(
                busses, connections, talker, sink, ids, present, target),
            f'{name} on air: {target}' if sink else f'{name} off air')

    def _desk_cmd_undo(self, data):
        if not self._desk_undo:
            return {'ok': False, 'error': 'Nothing to undo'}
        last = self._desk_undo[-1]
        busses, conns, _layout = self._load_routing_config()
        if not desk.same(desk.snapshot(busses, conns), last['after']):
            self._desk_undo = ()
            return {'ok': False, 'error': 'The routing was changed somewhere else since, so there is nothing to undo here'}
        result = self._desk_apply(last['after'], last['before'])
        if not result.get('ok'):
            return result
        self._desk_undo = self._desk_undo[:-1]
        store = self._load_scenes()
        if store['current'] != last['scene']:
            self._save_scenes({**store, 'current': last['scene']})
        return {**result, 'label': f"Undone: {last['label']}"}

    # ── scenes ────────────────────────────────────────────────────

    def _scenes_path(self):
        return os.path.join(os.path.dirname(self._routing_config_path()), 'radio_scenes.json')

    def _load_scenes(self):
        try:
            with open(self._scenes_path()) as f:
                store = json.load(f)
            return {'current': store.get('current'), 'scenes': store.get('scenes', {})}
        except FileNotFoundError:
            return {'current': None, 'scenes': {}}

    def _save_scenes(self, store):
        from atomic_json import save_json
        save_json(self._scenes_path(), store)

    def _desk_cmd_scene(self, data):
        name = data.get('name', '')
        scene = self._load_scenes()['scenes'].get(name)
        if scene is None:
            raise desk.DeskError(f'no scene called {name}')
        return self._desk_change(
            lambda busses, connections: (scene['busses'], scene['connections']),
            f'Scene: {name}', scene=name)

    def _desk_cmd_scene_save(self, data):
        name = str(data.get('name', '')).strip()[:40]
        if not name:
            raise desk.DeskError('Give the scene a name')
        busses, conns, _layout = self._load_routing_config()
        store = self._load_scenes()
        store['scenes'][name] = desk.snapshot(busses, conns)
        store['current'] = name
        self._save_scenes(store)
        return {'ok': True, 'label': f'Saved scene {name}'}

    def _desk_cmd_scene_delete(self, data):
        store = self._load_scenes()
        name = data.get('name', '')
        if store['scenes'].pop(name, None) is None:
            raise desk.DeskError(f'no scene called {name}')
        if store['current'] == name:
            store['current'] = None
        self._save_scenes(store)
        return {'ok': True, 'label': f'Deleted scene {name}'}

    _DESK_CMDS = {
        'listen': _desk_cmd_listen,
        'record': _desk_cmd_record,
        'sink': _desk_cmd_sink,
        'sound': _desk_cmd_sound,
        'filter': _desk_cmd_filter,
        'air': _desk_cmd_air,
        'undo': _desk_cmd_undo,
        'scene': _desk_cmd_scene,
        'scene_save': _desk_cmd_scene_save,
        'scene_delete': _desk_cmd_scene_delete,
    }
