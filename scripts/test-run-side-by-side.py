#!/usr/bin/env python3
"""scripts/ci/run-side-by-side.py: every check runs, the log keeps the order given, and one failure fails the whole.

  - three checks that finish in the opposite order of the list are printed in the list's order, each with its own output;
  - it really runs them at the same time (three sleeps of 1 s take about 1 s with three workers, three with one);
  - a failing check gives exit 1 and an ::error:: line naming it, and the others are still run and printed (control: with the failure
    removed the exit is 0);
  - a command that does not exist is a failure, not a pass.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
RUN = os.path.join(HERE, 'ci', 'run-side-by-side.py')
bad = []


def check(label, got, want):
    if got != want:
        bad.append(f'{label}: got {got!r}, want {want!r}')


def run(*pairs, workers='4'):
    t0 = time.time()
    p = subprocess.run([sys.executable, RUN, *pairs], capture_output=True, text=True, env=dict(os.environ, WORKERS=workers))
    return p, time.time() - t0


def main():
    p, _ = run('slow', 'sleep 1; echo slow-out', 'medium', 'sleep 0.5; echo medium-out', 'fast', 'echo fast-out')
    text = p.stdout
    order = [text.index('::group::slow'), text.index('::group::medium'), text.index('::group::fast')]
    check('printed in the order given', order, sorted(order))
    check('each keeps its own output', all(s in text for s in ('slow-out', 'medium-out', 'fast-out')), True)
    check('all passing: exit 0', p.returncode, 0)
    _, side = run('a', 'sleep 1', 'b', 'sleep 1', 'c', 'sleep 1', workers='3')
    _, one = run('a', 'sleep 1', 'b', 'sleep 1', 'c', 'sleep 1', workers='1')
    check('at the same time: three 1 s sleeps are well under three seconds', side < 2.3, True)
    check('the control: with one worker they take about three seconds', one > 2.8, True)
    p, _ = run('ok', 'echo fine', 'broken', 'echo about-to-fail; exit 3', 'after', 'echo still-runs')
    check('a failing check fails the whole', p.returncode, 1)
    check('it is named by an error line', '::error::broken failed' in p.stdout, True)
    check('the others are still run and printed', 'still-runs' in p.stdout and 'fine' in p.stdout, True)
    check('its own exit code is shown', '::group::broken (exit 3' in p.stdout, True)
    p, _ = run('missing', 'definitely-not-a-command-xyz')
    check('a command that does not exist is a failure', p.returncode, 1)
    for b in bad:
        print('FAIL ' + b)
    print('test-run-side-by-side: %d failure(s)' % len(bad))
    return len(bad)


if __name__ == '__main__':
    sys.exit(main())
