#!/usr/bin/env python3
"""A chart named on the command line with no fixture is answered, not crashed on: a chart with no keyed widget text says there is nothing to pin (exit 0); a chart that has keyed
text says it needs its fixture (exit 1, no traceback). Control: both answers are what the lint prints; a traceback or a swapped result is a failure.
Needs helm. Runs on a copy of the lint and two charts, with the fixture of the second removed."""
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _args  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
_args.check()
failures = []
tmp = tempfile.mkdtemp(prefix='lck-')
try:
    shutil.copytree(HERE, os.path.join(tmp, 'scripts'), ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copytree(os.path.join(ROOT, 'helm'), os.path.join(tmp, 'helm'))
    os.remove(os.path.join(tmp, 'scripts', 'fixtures', 'chart-keys', 'marketplace-page.json'))
    for chart, rc_want, text_want in (('builder-publish', 0, 'nothing to pin'), ('marketplace-page', 1, 'run --write marketplace-page')):
        r = subprocess.run([sys.executable, os.path.join(tmp, 'scripts', 'lint-chart-keys.py'), chart], capture_output=True, text=True)
        out = r.stdout + r.stderr
        if 'Traceback' in out or r.returncode != rc_want or text_want not in out:
            failures.append(f'{chart}: rc {r.returncode} (wanted {rc_want}), wanted "{text_want}" in: {out[-300:]}')
finally:
    shutil.rmtree(tmp, ignore_errors=True)
for f in failures:
    print('FAIL', f)
print(f'ok: no-fixture answers ({len(failures)} failure(s))' if not failures else f'FAILED ({len(failures)})')
sys.exit(1 if failures else 0)
