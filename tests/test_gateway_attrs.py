#!/usr/bin/env python3
"""Every attribute set on the gateway is declared in one place.

gateway_core.RadioGateway.__init__ and _declare_setup_attrs declare all of
them, so code that holds the gateway reads gw.<name> and never needs
getattr(gw, 'name', None) or hasattr. This fails when code sets a new one
somewhere else (gw.foo = ... in gateway_setup.py, self.foo = ... in a mixin)
without declaring it.
"""
import ast
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from _gw import declared_names, stub_gateway  # noqa: E402

FAIL = []
SKIP_DIRS = {'.git', 'tests', 'examples', 'windows_client', 'ftm150-re', 'docs', 'tools', '__pycache__'}
# Expressions that hold the gateway in other modules.
GW_EXPRS = {'gw', 'gateway', 'self.gateway', 'self._gw', 'self._gateway', 'parent.gateway', '_gw'}
# Some modules use one of those names for something else.
NOT_GATEWAY = {('core/endpoint_logs.py', 'self')}


def check(name, cond, detail=''):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}{' — ' + detail if detail and not cond else ''}")
    if not cond:
        FAIL.append(name)


def gateway_classes():
    names = {'RadioGateway'}
    for f in os.listdir(os.path.join(ROOT, 'core')):
        if f.endswith('.py'):
            for c in ast.parse(open(os.path.join(ROOT, 'core', f)).read()).body:
                if isinstance(c, ast.ClassDef) and c.name.endswith('Mixin'):
                    names.add(c.name)
    return names


declared = declared_names()
classes = gateway_classes()
undeclared = {}
for root, dirs, files in os.walk(ROOT):
    dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
    for f in files:
        if not f.endswith('.py'):
            continue
        path = os.path.join(root, f)
        rel = os.path.relpath(path, ROOT).replace(os.sep, '/')
        tree = ast.parse(open(path).read())
        parents = {}
        for n in ast.walk(tree):
            for c in ast.iter_child_nodes(n):
                parents[c] = n
        for n in ast.walk(tree):
            targets = n.targets if isinstance(n, ast.Assign) else \
                [n.target] if isinstance(n, (ast.AnnAssign, ast.AugAssign)) else []
            for t in targets:
                for tt in (t.elts if isinstance(t, ast.Tuple) else [t]):
                    if not isinstance(tt, ast.Attribute):
                        continue
                    holder = ast.unparse(tt.value)
                    if holder == 'self':
                        p = parents.get(n)
                        while p is not None and not isinstance(p, ast.ClassDef):
                            p = parents.get(p)
                        is_gw = p is not None and p.name in classes
                    else:
                        is_gw = holder in GW_EXPRS
                    if is_gw and (rel, holder) not in NOT_GATEWAY and tt.attr not in declared:
                        undeclared.setdefault(tt.attr, f'{rel}:{n.lineno}')

print("1. attributes set on the gateway are declared in gateway_core.py")
check(f'{len(declared)} declared; none set elsewhere without a declaration', not undeclared,
      ', '.join(f'{k} ({v})' for k, v in sorted(undeclared.items())))

print("\n2. tests/_gw.stub_gateway covers them")
g = stub_gateway(config='cfg')
check('every declared name is on the stub', all(hasattr(g, n) for n in declared))
check('containers are fresh per stub', stub_gateway().link_endpoints is not g.link_endpoints)

print(f"\n{'FAIL' if FAIL else 'PASS'}: {len(FAIL)} failure(s)")
sys.exit(1 if FAIL else 0)
