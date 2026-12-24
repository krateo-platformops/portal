#!/usr/bin/env python3
"""`lint-chart-keys.py <chart> --write` on an unchanged tree gives NO diff, for every chart that has a fixture.

A fixture that --write would rewrite is a fixture nobody regenerates with the tool: someone edited it by hand, or a merge left an entry in it twice
(compositions-page.json did, 17 lines, and the first --write after it deleted them as if three widgets had gone). The plain run cannot see that, since it
only checks that what the render holds is pinned. This runs --write on a COPY of scripts/ (fixtures included) beside a link to helm/, so the working tree is
never touched, and compares each fixture byte for byte. It prints how many charts it checked.
Needs helm and python yaml. Run it on a machine, not on a laptop (one render per chart)."""
import os
import shutil
import subprocess
import sys
import tempfile

import _args

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIX = os.path.join(HERE, 'fixtures', 'chart-keys')


def main():
    charts = sorted(f[:-5] for f in os.listdir(FIX) if f.endswith('.json'))
    if not charts:
        print('FAIL: no fixture found, so nothing was checked', file=sys.stderr)
        return 1
    bad = []
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(HERE, os.path.join(tmp, 'scripts'), ignore=shutil.ignore_patterns('__pycache__'))
        os.symlink(os.path.join(ROOT, 'helm'), os.path.join(tmp, 'helm'))
        for chart in charts:
            fx = os.path.join(tmp, 'scripts', 'fixtures', 'chart-keys', chart + '.json')
            before = open(fx, 'rb').read()
            proc = subprocess.run([sys.executable, os.path.join(tmp, 'scripts', 'lint-chart-keys.py'), chart, '--write'], capture_output=True, text=True)
            if proc.returncode != 0:
                bad.append(f'{chart}: --write failed ({(proc.stdout + proc.stderr).strip().splitlines()[-1][:160] if (proc.stdout + proc.stderr).strip() else proc.returncode})')
                continue
            if open(fx, 'rb').read() != before:
                bad.append(f'{chart}: --write would change the fixture; regenerate it and read the diff')
    for line in bad:
        print('FAIL ' + line)
    print(f'{len(charts)} chart(s) checked, {len(charts) - len(bad)} unchanged by --write, {len(bad)} would change')
    return 1 if bad else 0


if __name__ == '__main__':
    _args.check()
    sys.exit(main())
