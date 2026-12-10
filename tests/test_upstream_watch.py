"""Upstream watch: a change prints NEW once, then 'same'; a failed probe keeps the old state."""
import io, os, sys, tempfile, contextlib
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools'))
import upstream_watch as uw

failed = False


def check(name, ok):
    global failed
    print(('PASS ' if ok else 'FAIL ') + name)
    failed |= not ok


def run(answers):
    def fake(kind, target):
        a = answers[target]
        if isinstance(a, Exception):
            raise a
        return a
    uw.probe = fake
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        uw.main([])
    return out.getvalue()


with tempfile.TemporaryDirectory() as d:
    uw.STATE = os.path.join(d, 'state.json')
    base = {t: 'v1' for _k, _l, _kind, t, _h in uw.WATCH}
    first = run(base)
    check('first run sets a baseline, nothing NEW', 'NEW' not in first and first.count('baseline') == len(uw.WATCH))
    t0 = uw.WATCH[0][3]
    changed = dict(base, **{t0: 'v2'})
    second = run(changed)
    check('a change is reported NEW with the hint', 'NEW' in second and 'v1 -> v2' in second and '1 new' in second)
    third = run(changed)
    check('the same change is not reported twice', 'NEW' not in third and '0 new' in third)
    broken = dict(changed, **{t0: RuntimeError('gh down')})
    fourth = run(broken)
    check('a failed probe prints ERROR', 'ERROR' in fourth)
    fifth = run(dict(changed, **{t0: 'v3'}))
    check('state survives a failed probe', 'v2 -> v3' in fifth)

print('FAILED' if failed else 'OK')
sys.exit(1 if failed else 0)
