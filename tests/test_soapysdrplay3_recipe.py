"""The SDRplay driver recipe is complete, and the installer uses it."""
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = os.path.join(ROOT, 'tools', 'soapysdrplay3')
bad = 0


def check(name, ok):
    global bad
    print(('PASS ' if ok else 'FAIL ') + name)
    bad += not ok


pkg = open(os.path.join(D, 'PKGBUILD')).read()
patches = sorted(f for f in os.listdir(D) if f.endswith('.patch'))
check('built for USB bulk mode', '-DSTREAMING_USB_MODE_BULK=ON' in pkg)
check('driver source pinned to a commit', re.search(r'SoapySDRPlay3\.git#commit=[0-9a-f]{7,}', pkg) is not None)
check('every patch is there, listed and applied', len(patches) == 3 and all(
    f'"{p}"' in pkg and f'patch -Np1 -i "$srcdir/{p}"' in pkg for p in patches))
check('one checksum per source', len(re.search(r'md5sums=\((.*?)\)', pkg)[1].split()) == 1 + len(patches))
inst = open(os.path.join(ROOT, 'scripts', 'install.sh')).read()
check('installer builds it', 'tools/soapysdrplay3/build.sh' in inst)
for f in ('tools/soapysdrplay3/build.sh', 'scripts/install.sh'):
    p = os.path.join(ROOT, f)
    check(f'{f}: executable, valid bash', os.access(p, os.X_OK)
          and subprocess.run(['bash', '-n', p]).returncode == 0)
sys.exit(1 if bad else 0)
