#!/usr/bin/env python3
"""Every scripts/test-*.py and scripts/lint-*.py rejects an argument it does not implement.

WHY. These scripts read sys.argv by hand, which accepts anything. `test-settings-platform.py --floor`, when it had
no --floor, ran with no CRD validation and printed a pass: a typo or an unimplemented flag in a workflow is a
check that silently never runs. scripts/_args.py is the shared check; each script calls it first, under
`if __name__ == '__main__'`, naming the flags it accepts.

WHAT THIS CHECKS, by running each script with a bogus flag: it exits non-zero and says it did not run
(`unknown argument` from _args, or argparse's `unrecognized arguments`), within a short timeout, before doing any
work. A script that crashes for another reason does not pass this check. It also runs _args.check's own controls.
Usage: test-scripts-reject-unknown-args.py. Exit code = findings.
"""
import glob
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _args  # noqa: E402

BOGUS = '--no-such-flag-xyz'


def controls():
    problems = []

    def rejected(argv, **kw):
        saved, sys.stderr = sys.stderr, open(os.devnull, 'w')
        try:
            _args.check(argv=argv, **kw)
        except SystemExit as e:
            return e.code == 2
        finally:
            sys.stderr = saved
        return False
    if rejected(['--crds', 'd'], valued=('--crds',)):
        problems.append('control: a declared valued flag must pass')
    if rejected(['--floor'], flags=('--floor',)):
        problems.append('control: a declared switch must pass')
    if rejected(['x'], positionals=1):
        problems.append('control: one declared positional must pass')
    if not rejected([BOGUS]):
        problems.append('control: an unknown flag must be rejected')
    if not rejected(['--crds'], valued=('--crds',)):
        problems.append('control: a valued flag with no value must be rejected')
    if not rejected(['a', 'b'], positionals=1):
        problems.append('control: a second positional must be rejected')
    if not rejected(['x']):
        problems.append('control: a positional where none is declared must be rejected')
    return problems


def main():
    findings = controls()
    me = os.path.basename(__file__)
    for path in sorted(glob.glob(os.path.join(HERE, 'test-*.py')) + glob.glob(os.path.join(HERE, 'lint-*.py'))):
        name = os.path.basename(path)
        if name == me:
            continue
        try:
            r = subprocess.run([sys.executable, path, BOGUS], capture_output=True, text=True, timeout=60,
                               cwd=os.path.dirname(HERE))
        except subprocess.TimeoutExpired:
            findings.append(f'{name}: ran for 60s with {BOGUS}: it does not reject the argument up front')
            continue
        said = (r.stderr + r.stdout)
        if r.returncode == 0 or not ('unknown argument' in said or 'unrecognized arguments' in said):
            findings.append(f'{name}: {BOGUS} was not rejected (exit {r.returncode}); call _args.check() first thing')
    for f in findings:
        print(f)
    print(f'test-scripts-reject-unknown-args: {len(findings)} finding(s)')
    return len(findings)


if __name__ == '__main__':
    sys.exit(main())
