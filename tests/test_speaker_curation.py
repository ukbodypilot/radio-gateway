#!/usr/bin/env python3
"""Speaker ID curation: label / merge / move / not-same / undo, the review queue, the web API.

The human is the strongest witness: every change is audited, undoable, and
never overridden by automation. Callsigns and names here are invented.
"""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from _cfg import stub_config  # noqa: E402
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from speaker_id.curation import Curator, CurationError   # noqa: E402
from speaker_id.identify import Identifier                # noqa: E402
from speaker_id import review                             # noqa: E402
from speaker_id.store import SpeakerStore                 # noqa: E402

failed = 0


def check(name, ok, detail=''):
    global failed
    if not ok:
        failed += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" -- {detail}" if detail and not ok else ''))


def unit(v):
    v = np.asarray(v, np.float32)
    return v / np.linalg.norm(v)


class FakeUls:
    CALLS = {'KX7QZA': 'Quentin Ames', 'KX7QZB': 'Bernard Cole', 'KW4RTJ': 'Steve Nolan',
             'KX7QZ': 'Dana Quill'}

    def ready(self):
        return True

    def valid(self, c):
        return c in self.CALLS

    def get(self, c):
        n = self.CALLS.get(c)
        return ('A', n, 'Town', 'CA', 'G') if n else None

    def first_name(self, c):
        return (self.CALLS.get(c) or ' ').split()[0]


tmp = tempfile.mkdtemp()
st = SpeakerStore(os.path.join(tmp, 'speakers.db'))
cur = Curator(st, FakeUls(), learn_secs=0.0)


def voice(vec, n, text='', ts0=1000.0):
    pid = st.add_profile('fake', unit(vec), ts0)
    ids = []
    for k in range(n):
        u = st.add_utterance(ts=ts0 + k, bus='sdr1', source='', freq='446.000', duration=4.0, model='fake',
                             emb=unit(np.asarray(vec, np.float32) + 0.01 * k), profile_id=pid, score=0.9,
                             decision='matched')
        if text:
            st.set_text(u, text)
        ids.append(u)
    return pid, ids


A, a_ids = voice([1, 0, 0, 0], 6)
B, b_ids = voice([0.9, 0.44, 0, 0], 6)
C, c_ids = voice([0, 0, 1, 0], 6)

print("\n1. label")
r = cur.label(A, callsign='kx7qza')
p = st.profile(A)
check("a label ties the voice to an identity, marked human", p['label_source'] == 'human'
      and st.identity_call(p['identity_id']) == 'KX7QZA')
check("the identity takes the FCC name when none is typed", st.identity(p['identity_id'])['name'] == 'Quentin Ames')
n_audit = st.last_audit_id()
again = cur.label(A, callsign='KX7QZA')
check("repeating the same label changes nothing and is not re-audited (double clicks)",
      again.get('unchanged') and st.last_audit_id() == n_audit, str(again))
cur.label(C, name='Gus')
check("a name-only label works", st.identity(st.profile(C)['identity_id'])['name'] == 'Gus')
try:
    cur.label(A)
    check("an empty label is refused", False)
except CurationError:
    check("an empty label is refused", True)

print("\n2. merge and undo")
m = cur.merge(A, B)
check("merge moves every over", m['moved'] == 6 and len(st.over_ids(A)) == 12 and not st.over_ids(B))
check("the dropped voice is retired softly, not deleted",
      st.profile(B) is not None and B not in [x[0] for x in st.load_profiles('fake')])
check("the kept centroid is recomputed from all its overs", st.load_profiles('fake')[0][2] == 12)
merge_audit = st.last_audit_id()
cur.undo(merge_audit)
check("undo brings the voice back with its own overs",
      sorted(st.over_ids(B)) == sorted(b_ids) and B in [x[0] for x in st.load_profiles('fake')])
try:
    cur.undo(merge_audit)
    check("a change cannot be undone twice", False)
except CurationError:
    check("a change cannot be undone twice", True)

print("\n3. not the same person")
cur.not_same(A, B)
try:
    cur.merge(A, B)
    check("a merge across a 'different people' mark is refused", False)
except CurationError as e:
    check("a merge across a 'different people' mark is refused", 'different people' in str(e))

print("\n4. move one over")
mv = cur.move_over(a_ids[0])
check("an over can leave for a new voice of its own", st.utterance(a_ids[0])['profile_id'] == mv['to'] != A)
cur.undo(st.last_audit_id())
check("...and come back", st.utterance(a_ids[0])['profile_id'] == A
      and mv['to'] not in [x[0] for x in st.load_profiles('fake')])
cur.move_over(a_ids[1], C)
check("or move to a named voice", st.utterance(a_ids[1])['profile_id'] == C)

print("\n5. automation never overrides you")
idf = Identifier(st, FakeUls())
for k in range(6):
    u = st.add_utterance(ts=5000.0 + k * 90000, bus='sdr1', source='', freq='', duration=3.0, model='fake',
                         emb=unit([1, 0, 0, 0]), profile_id=A, score=0.9, decision='matched')
    st.set_text(u, 'This is KW4RTJ.')
    idf.file(u, 5000.0 + k * 90000, 3.0, 'sdr1', 'This is KW4RTJ.')
check("strong contrary evidence does not rename a human-labelled voice",
      idf.maybe_name(A) is None and st.identity_call(st.profile(A)['identity_id']) == 'KX7QZA')
items = review.build(st, idf, 'fake')
check("...it raises a conflict for you instead",
      any(i['type'] == 'conflict' and i['profiles'] == [A] for i in items), str([i['type'] for i in items]))
cur.unlabel(A)
check("'not this person' clears the name and blocks automatic re-naming",
      st.profile(A)['identity_id'] is None and idf.maybe_name(A) is None)
cur.undo(st.last_audit_id())
check("undo restores the previous label", st.identity_call(st.profile(A)['identity_id']) == 'KX7QZA')

print("\n6. review queue")
D, _ = voice([0, 0, 0.7, 0.71], 8, ts0=2000.0)
items = review.build(st, idf, 'fake', same_lo=0.45, same_hi=0.60)
kinds = {i['type'] for i in items}
check("an unnamed busy voice with no callsign is asked about", any(i['type'] == 'name' and D in i['profiles'] for i in items))
check("similar voices are offered as 'same person?'",
      any(i['type'] == 'same' and set(i['profiles']) == {C, D} for i in items), str(kinds))
check("a 'different people' pair is not offered again",
      not any(i['type'] == 'same' and set(i['profiles']) == {A, B} for i in items))
check("every item carries sample clips to listen to", all('samples' in i for i in items))

print("\n7. web API (fake request)")
import web_routes_speakers as W   # noqa: E402
from speaker_id.service import SpeakerID   # noqa: E402

cfg = stub_config(SPEAKER_ID_MODEL='fake', SPEAKER_ID_ACCEPT=0.60, SPEAKER_ID_LEARN_AT=0.60, SPEAKER_ID_NEW=0.45,
                            SPEAKER_ID_MIN_SECS=1.5, SPEAKER_ID_LEARN_SECS=3.0, SPEAKER_ID_KEEP_CLIPS=False,
                            SPEAKER_ID_BUSES='', SPEAKER_ID_DB_PATH='', SPEAKER_ID_CALLSIGNS=False,
             SPEAKER_ID_NIGHTLY_TIME='', SPEAKER_ID_CLIP_DAYS=30, SPEAKER_ID_MERGE_AT=0.80, SPEAKER_ID_OFFLOAD='local', SPEAKER_ID_ALERT='', SPEAKER_ID_SPLIT=False, SPEAKER_ID_SPLIT_AT=0.30)
sid = SpeakerID(cfg, None, store=st)
sid._clip_dir = os.path.join(tmp, 'clips')
sid.start()


class Req:
    def __init__(self, method, path, body=None):
        self.command, self.path = method, path
        raw = json.dumps(body).encode() if body is not None else b''
        self.headers = {'Content-Length': str(len(raw))}
        self.rfile = io.BytesIO(raw)
        self.wfile = io.BytesIO()
        self.code, self.hdrs = None, {}

    def send_response(self, c):
        self.code = c

    def send_header(self, k, v):
        self.hdrs[k] = v

    def end_headers(self):
        pass

    def json(self):
        return json.loads(self.wfile.getvalue())


parent = types.SimpleNamespace(gateway=types.SimpleNamespace(speaker_id=sid))
r = Req('GET', '/speakers/api/profiles'); W.handle_speakers_get(r, parent)
d = r.json()
check("profiles list answers", r.code == 200 and d['ok'] and len(d['profiles']) >= 4, str(d)[:200])
check("no response carries an embedding", 'centroid' not in json.dumps(d) and 'emb' not in d['profiles'][0])
r = Req('GET', f'/speakers/api/profile?id={A}'); W.handle_speakers_get(r, parent)
d = r.json()
check("one voice: identity, licence-free when ULS is off, overs", r.code == 200 and d['identity']['callsign'] == 'KX7QZA'
      and len(d['overs']) > 0)
r = Req('POST', '/speakers/api/action', {'op': 'label', 'profile_id': D, 'callsign': 'KX7QZB'})
W.handle_speakers_post(r, parent)
check("a label through the API runs on the worker and is audited",
      r.code == 200 and r.json()['ok'] and st.identity_call(st.profile(D)['identity_id']) == 'KX7QZB', str(r.json()))
r = Req('POST', '/speakers/api/action', {'op': 'merge', 'keep': A, 'drop': B}); W.handle_speakers_post(r, parent)
check("a refused change comes back as an error, not a crash", r.code == 500 or (r.code == 200 and not r.json()['ok'])
      or r.code == 400, f'{r.code} {r.json()}')
r = Req('POST', '/speakers/api/action', {'op': 'drop_tables'}); W.handle_speakers_post(r, parent)
check("unknown ops are rejected", r.code == 400)
os.makedirs(os.path.join(tmp, 'clips', 'd'), exist_ok=True)
open(os.path.join(tmp, 'clips', 'd', 'x.opus'), 'wb').write(b'OggS-fake')
st.set_clip(a_ids[2], 'd/x.opus')
r = Req('GET', f'/speakers/clip?id={a_ids[2]}'); W.handle_speakers_get(r, parent)
check("a clip is served as audio", r.code == 200 and r.hdrs.get('Content-Type') == 'audio/ogg'
      and r.wfile.getvalue() == b'OggS-fake')
st.set_clip(a_ids[3], '../../etc/passwd')
r = Req('GET', f'/speakers/clip?id={a_ids[3]}'); W.handle_speakers_get(r, parent)
check("a clip path outside the clip folder is never served", r.code == 404)
t0 = time.time()
res = sid.run_on_worker(lambda s: 'ran on ' + __import__('threading').current_thread().name)
check("run_on_worker runs on the SpeakerID thread", res == 'ran on SpeakerID', res)
sid.stop()

print("\n7b. TX Log callsign column")
st = SpeakerStore(st.path)          # the service closed its handle on stop()
st.set_profile_identity(C, st.identity_for_call('KX7QZB', create_name='Bernard Cole'), 'human')
tx_named = 9001
st._conn.execute('UPDATE utterances SET tx_id=? WHERE id=?', (tx_named, c_ids[0]))
st._conn.commit()
fake_sid = types.SimpleNamespace(store=st, _uls=FakeUls())
gw = types.SimpleNamespace(speaker_id=fake_sid)
rows = W.annotate_tx_rows(gw, [{'id': tx_named, 'text': 'hello'},
                               {'id': 1, 'text': 'This is KX7QZA, clear.'},
                               {'id': 2, 'text': 'nothing to see'}])
check("a row from a named voice shows its callsign", rows[0]['speaker']['callsign'] == 'KX7QZB'
      and rows[0]['speaker']['profile_id'] == C, str(rows[0]))
check("a row with no fingerprint still shows the call said in it (history)",
      rows[1]['speaker'] == {'said': 'KX7QZA'}, str(rows[1]))
check("a row with neither has no speaker", 'speaker' not in rows[2])
check("the TX Log page has the column", '<th>Callsign</th>' in open(os.path.join(ROOT, 'web_pages', 'txlog.html')).read())
rows = W.annotate_tx_rows(gw, [{'id': 3, 'text': 'Thanks, this is KX7QZA. Good evening, this is KX7QZB.'}])
check("an over with two self-IDs shows the LAST (fast turnaround)", rows[0]['speaker']['said'] == 'KX7QZB', str(rows[0]))

print("\n7c. a labelled voice that self-IDs as another call is a conflict, even once")
E_, e_ids = voice([0, 1, 0, 0], 6, ts0=7000.0)
st.set_profile_identity(E_, st.identity_for_call('KX7QZA', create_name='Quentin Ames'), 'human')
u = e_ids[0]
st.set_text(u, 'This is Steve, KW4RTJ, net control tonight.')
idf2 = Identifier(st, FakeUls())
idf2.file(u, 7000.0, 4.0, 'sdr1', 'This is Steve, KW4RTJ, net control tonight.', profile_id=E_)
items = review.build(st, idf2, 'fake')
conf = [i for i in items if i['type'] == 'conflict' and i['profiles'] == [E_]]
check("one contrary self-ID raises a conflict card", len(conf) == 1, str([(i['type'], i['profiles']) for i in items]))
check("the card quotes the words it is based on",
      conf and any('net control' in q['quote'] and q['callsign'] == 'KW4RTJ' for q in conf[0].get('quotes', [])),
      str(conf[0].get('quotes') if conf else None))
check("a label the voice never gave itself is thin, and the card says so",
      conf and conf[0].get('thin') and 'rests on 0 self-IDs' in conf[0]['prompt'], str(conf and conf[0]['prompt']))
check("the voices list carries the label's own self-ID count",
      W.label_support({'callsign': 'KX7QZA'}, {'candidates': [{'callsign': 'KX7QZA', 'weight': 2.0}]}) == 2
      and W.label_support({'callsign': 'KX7QZA'}, {'candidates': []}) == 0 and W.label_support({'callsign': ''}, None) == 0)
html = open(os.path.join(ROOT, 'web_pages', 'speakers.html')).read()
check("the page badges thin labels and can filter to them", 'src thin' in html and 'only-thin' in html)
check("...and offers both calls to choose from",
      conf and [c['callsign'] for c in conf[0]['candidates']][:2] == ['KX7QZA', 'KW4RTJ'])

cu7 = Curator(st, FakeUls(), 0.0)
w = conf[0]['candidates'][1].get('weight', 1.0)
cu7.keep_label(E_, {'KW4RTJ': w})
items = review.build(st, idf2, 'fake')
check("'It's <label> — keep label' clears the conflict",
      not [i for i in items if i['type'] == 'conflict' and i['profiles'] == [E_]], str([(i['type'], i['profiles']) for i in items]))
st.set_text(e_ids[1], 'This is KW4RTJ again.')
idf2.file(e_ids[1], 7100.0, 4.0, 'sdr1', 'This is KW4RTJ again.', profile_id=E_)
items = review.build(st, idf2, 'fake')
check("...but it comes back if more of the other call turns up later",
      [i for i in items if i['type'] == 'conflict' and i['profiles'] == [E_]])
cu7.keep_label(E_, {'KW4RTJ': 99})
kl = [r for r in st.audit_rows(50) if r['action'] == 'keep_label'][0]
cu7.undo(kl['id'])
check("undoing the dismissal raises the conflict again",
      [i for i in review.build(st, idf2, 'fake') if i['type'] == 'conflict' and i['profiles'] == [E_]])
try:
    cu7.keep_label(st.add_profile('fake', unit([0, 0, 0, 1]), 0), {'KW4RTJ': 1})
    check("keeping a label on an unlabelled voice is refused", False)
except CurationError:
    check("keeping a label on an unlabelled voice is refused", True)

E2, e2 = voice([0, 0, 0, 1], 6, ts0=9000.0)
st.set_profile_identity(E2, st.identity_for_call('KX7QZA', create_name='Quentin Ames'), 'human')
st.set_text(e2[0], 'This is KX7QZB.')
idf2.file(e2[0], 9000.0, 4.0, 'sdr1', 'This is KX7QZB.', profile_id=E2)
check("a call one letter off the label (a mishearing) raises no conflict",
      not [i for i in review.build(st, idf2, 'fake') if i['type'] == 'conflict' and i['profiles'] == [E2]])
st.set_text(e2[1], 'This is KX7QZ.')
idf2.file(e2[1], 9100.0, 4.0, 'sdr1', 'This is KX7QZ.', profile_id=E2)
check("...nor does the label with a letter DROPPED (KX7QZA heard as KX7QZ)",
      not [i for i in review.build(st, idf2, 'fake') if i['type'] == 'conflict' and i['profiles'] == [E2]],
      str([i['prompt'] for i in review.build(st, idf2, 'fake') if i['profiles'] == [E2]]))
from speaker_id.callsign import misheard  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _pages import page_text  # noqa: E402
check("dropped or swapped letter is a mishearing; two dropped, or a different call, is not",
      misheard('KX7QZA', 'KX7QZ') and misheard('KX7QZ', 'KX7QZA') and misheard('KX7QZA', 'KX7ZA')
      and misheard('KX7QZA', 'KX7QZB') and not misheard('KX7QZA', 'KX7Q') and not misheard('KX7QZA', 'KW4RTJ'))

print("\n7d. 'this sounds like the same person, is it?'")
st7 = SpeakerStore(os.path.join(tmp, 'sounds.db'))
pn = st7.add_profile('fake', unit([1, 0, 0, 0]), 0)
pu = st7.add_profile('fake', unit([1, 0.8, 0, 0]), 0)      # 0.78 to the named voice
px = st7.add_profile('fake', unit([0, 0, 1, 0]), 0)
for pid, v in ((pn, [1, 0, 0, 0]), (pu, [1, 0.8, 0, 0]), (px, [0, 0, 1, 0])):
    for k in range(6):
        st7.add_utterance(ts=100.0 + k, bus='sdr1', source='', freq='', duration=4.0, model='fake',
                          emb=unit(v), profile_id=pid, score=0.9, decision='matched')
st7.set_profile_identity(pn, st7.identity_for_call('KX7QZA', create_name='Quentin Ames'), 'human')
items = review.build(st7, None, 'fake')
same = [i for i in items if i['type'] == 'same']
check("an unnamed voice that sounds like a named one is asked about, by name",
      len(same) == 1 and 'KX7QZA' in same[0]['prompt'] and 'sounds very like' in same[0]['prompt'], str(same))
check("...with the named voice first, so 'Same person' merges into it and keeps the name",
      same and same[0]['profiles'] == [pn, pu])
sim = review.similar_to(st7, 'fake', pu, 3)
check("a voice lists the voices it sounds most like, closest first",
      [x['id'] for x in sim][:1] == [pn] and sim[0]['callsign'] == 'KX7QZA' and sim[0]['similarity'] > 0.7, str(sim))
Curator(st7).not_same(pn, pu)
check("'Different' is remembered on the list and the card goes away",
      review.similar_to(st7, 'fake', pu, 3)[0]['different']
      and not [i for i in review.build(st7, None, 'fake') if i['type'] == 'same'])

print("\n7e. split off: some overs of a voice are someone else")
st = SpeakerStore(os.path.join(tmp, 'split.db'))
cu = Curator(st, FakeUls(), 0.0)
VA, VB = unit([1, 0, 0]), unit([0, 1, 0])
pv = st.add_profile('m', VA, 0)
mine = [st.add_utterance(ts=100.0 + k, bus='sdr1', source='', freq='', duration=4.0, model='m', emb=VA,
                         profile_id=pv, score=0.9, decision='matched') for k in range(3)]
theirs = [st.add_utterance(ts=200.0 + k, bus='sdr1', source='', freq='', duration=4.0, model='m', emb=VB,
                           profile_id=pv, score=0.66, decision='matched') for k in range(2)]
r = cu.split_off(pv, theirs, callsign='kx7qzb')
new = r['to']
check("the ticked overs move to a new voice, the rest stay",
      all(st.utterance(u)['profile_id'] == new for u in theirs)
      and all(st.utterance(u)['profile_id'] == pv for u in mine), str(r))
check("the new voice is built from just those overs",
      float([c for i, c, n, _ in st.load_profiles('m') if i == new][0] @ VB) > 0.99)
check("the old voice is rebuilt without them",
      float([c for i, c, n, _ in st.load_profiles('m') if i == pv][0] @ VA) > 0.99)
check("the two are marked different people (never merged back)", (min(pv, new), max(pv, new)) in st.cannot_links())
check("the new voice gets the call given", st.profile_labels().get(new, (None,))[0] == 'KX7QZB',
      str(st.profile_labels()))
check("nothing left sounds like the new voice: no suggestions", r['suggest'] == [], str(r['suggest']))
try:
    cu.split_off(pv, mine, '')
    check("splitting off EVERY over is refused (label it instead)", False)
except CurationError:
    check("splitting off EVERY over is refused (label it instead)", True)
try:
    cu.split_off(pv, [theirs[0]], '')
    check("an over from another voice is refused", False)
except CurationError:
    check("an over from another voice is refused", True)
row = [a for a in st.audit_rows(20) if a['action'] == 'split_off'][0]
cu.undo(row['id'])
check("undo puts the overs back and retires the new voice",
      all(st.utterance(u)['profile_id'] == pv for u in theirs)
      and new not in {i for i, *_ in st.load_profiles('m')}
      and (min(pv, new), max(pv, new)) not in st.cannot_links())

print("\n7f. after a split, the rest of the voice is re-sorted on request")
st = SpeakerStore(os.path.join(tmp, 'resort.db'))
cu = Curator(st, FakeUls(), 0.0)
NEAR_B = unit([0.15, 1, 0.1])            # the second person, not word for word the ticked over
pv = st.add_profile('m', VA, 0)
mk = lambda e, k: st.add_utterance(ts=300.0 + k, bus='sdr1', source='', freq='', duration=4.0, model='m',
                                   emb=e, profile_id=pv, score=0.7, decision='matched', clip='c/%d.opus' % k)
a_ids = [mk(VA, k) for k in range(4)]
tick = [mk(VB, 10)]
b_ids = [mk(NEAR_B, 11 + k) for k in range(2)]
r = cu.split_off(pv, tick)
check("the split offers the untouched overs that sound like the new voice, and only those",
      sorted(x['id'] for x in r['suggest']) == sorted(b_ids), str(r['suggest']))
check("...with both scores, so the page can show why",
      all(x['score'] >= 0.65 and x['score'] > x['was'] and x['clip'] for x in r['suggest']), str(r['suggest']))
check("asking again gives the same answer (Find more on the audit row)",
      sorted(x['id'] for x in cu.closer_to(pv, r['to'])) == sorted(b_ids))
m = cu.move_overs(pv, r['to'], b_ids)
check("moving the ticked suggestions is one change",
      m['moved'] == 2 and all(st.utterance(u)['profile_id'] == r['to'] for u in b_ids)
      and all(st.utterance(u)['profile_id'] == pv for u in a_ids))
check("...after which nothing more is offered", cu.closer_to(pv, r['to']) == [])
try:
    cu.move_overs(pv, r['to'], a_ids)
    check("moving EVERY over is refused (merge instead)", False)
except CurationError:
    check("moving EVERY over is refused (merge instead)", True)
row = [a for a in st.audit_rows(20) if a['action'] == 'move_overs'][0]
cu.undo(row['id'])
check("undo puts them back", all(st.utterance(u)['profile_id'] == pv for u in b_ids))
html = open(os.path.join(ROOT, 'web_pages', 'speakers.html')).read()
check("the page shows the suggestions and a Find more on split rows",
      'showSuggest(' in html and "op: 'move_overs'" in html and 'findMore(' in html)
check("the op is wired", "'move_overs'" in open(os.path.join(ROOT, 'web_routes_speakers.py')).read()
      and "'closer_to'" in open(os.path.join(ROOT, 'web_routes_speakers.py')).read())

print("\n7g. a conflict card suggests the split: overs that sound like the other call's")
st = SpeakerStore(os.path.join(tmp, 'groups.db'))
idg = Identifier(st, FakeUls())
pg = st.add_profile('m', VA, 0)
st.set_profile_identity(pg, st.identity_for_call('KX7QZA', create_name='Quentin Ames'), 'human')
mk = lambda e, k, txt='': st.add_utterance(ts=500.0 + k, bus='sdr1', source='', freq='', duration=4.0, model='m',
                                          emb=e, profile_id=pg, score=0.7, decision='matched', clip='g/%d.opus' % k)
qa = [mk(VA, k) for k in range(5)]
said = mk(VB, 10)
st.set_text(said, 'This is KW4RTJ, net control.')
idg.file(said, 510.0, 4.0, 'sdr1', 'This is KW4RTJ, net control.', profile_id=pg)
like_b = [mk(NEAR_B, 11 + k) for k in range(3)]
conf = [i for i in review.build(st, idg, 'm') if i['type'] == 'conflict' and i['profiles'] == [pg]]
g = conf[0]['groups'] if conf else []
check("the card carries a group for the other call: its self-ID over plus the overs like it",
      len(g) == 1 and g[0]['callsign'] == 'KW4RTJ' and g[0]['seeds'] == [said]
      and sorted(x['id'] for x in g[0]['overs']) == sorted(like_b), str(g))
check("...and no home voice while nobody else carries that call", g and 'home' not in g[0], str(g))
home = st.add_profile('m', VB, 0)
st.set_profile_identity(home, st.identity_for_call('KW4RTJ', create_name='Steve Nolan'), 'human')
st.add_utterance(ts=900.0, bus='sdr1', source='', freq='', duration=4.0, model='m', emb=VB,
                 profile_id=home, score=0.9, decision='matched')
conf = [i for i in review.build(st, idg, 'm') if i['type'] == 'conflict' and i['profiles'] == [pg]]
check("once another voice carries the call, the group points there (move, not a new voice)",
      conf and conf[0]['groups'][0].get('home') == home, str(conf and conf[0]['groups']))
Curator(st, FakeUls(), 0.0).move_overs(pg, home, [said] + like_b)
check("moving the group clears the card",
      not [i for i in review.build(st, idg, 'm') if i['type'] == 'conflict' and i['profiles'] == [pg]])
html = open(os.path.join(ROOT, 'web_pages', 'speakers.html')).read()
check("the page renders the groups with Move / Split buttons", 'groupMove(' in html and 'groupSplit(' in html)

print("\n8. the page")
html = open(os.path.join(ROOT, 'web_pages', 'speakers.html')).read()
check("the page is served at /speakers and in the nav",
      "'/speakers': 'speakers.html'" in open(os.path.join(ROOT, 'web', 'handler.py')).read()
      and 'href="/speakers"' in page_text('shell.html'))
node = shutil.which('node')
if node:
    js = html.split('<script>', 1)[1].rsplit('</script>', 1)[0]
    p = os.path.join(tmp, 'speakers.js')
    open(p, 'w').write(js)
    rr = subprocess.run([node, '--check', p], capture_output=True, text=True)
    check("page script parses", rr.returncode == 0, rr.stderr[-300:])

print('FAILED' if failed else 'OK')
sys.exit(1 if failed else 0)
