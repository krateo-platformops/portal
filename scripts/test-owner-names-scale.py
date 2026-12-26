#!/usr/bin/env python3
"""
test-owner-names-scale: the tenant names of the Namespaces read (tenancy.ownerNamesDef) grow about LINEARLY with the number of Namespaces, and answer as before.

The old definition searched ALL the Namespaces for every Namespace (to find the first of its owner that carries a name): 1,000 Namespaces took 0.5 s, 5,000 took 15 s,
20,000 took four minutes, in snowplow's own jq. The first named Namespace of each owner is now found once, into one object keyed by the owner, and read by lookup.

  test-owner-names-scale.py [--old CHART_ROOT]    CHART_ROOT = a tree whose helm/alerts-page holds the OLD definition (a `git archive` of the base commit).
Measured in SNOWPLOW'S OWN jq (the Runner of the Runner is its own; SNOWPLOW_SRC, Go). Time at N and at 4N Namespaces: red above x6 (linear 4, square 16), with a
CONTROL (the old square search) that must read red. With --old, the answers of the old and the new program are compared on random made-up Namespaces: an owner with
and without a name, two named Namespaces of one owner (the first BY NAME wins, equal names keep the order read), a name on a Namespace with no owner, an owner label that
is not a text, a missing label or annotation or name, the same Namespace twice.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--old',))
import atexit
import importlib.util
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
OVERLAY_AS = 'zz_portal_jqrun_main.go'
DRIVER = os.path.join(HERE, 'snowplow-jqrun', 'main.go')


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


os.environ.setdefault('LINT_JQ_TIME_REPO', REPO)
jqtime = _load('lint_jq_time_for_owner_names', 'lint-jq-time.py')
sp = _load('snowplow_path_for_owner_names', 'snowplow-path.py')


class Runner:
    """snowplow's own jq: compile and RUN a program on an input (the driver is overlaid into a snowplow checkout, as test-detail-merge-one-entry does)."""

    def __init__(self):
        if not shutil.which('go'):
            raise SystemExit('test-share-scale: `go` is not on PATH (it builds snowplow\'s jq driver)')
        root, self.source = sp.source()
        module = os.path.realpath(os.path.join(root, sp.MODULE))
        work = tempfile.mkdtemp(prefix='snowplow-jqrun-')
        atexit.register(shutil.rmtree, work, True)
        overlay = os.path.join(work, 'overlay.json')
        with open(overlay, 'w', encoding='utf-8') as fh:
            json.dump({'Replace': {os.path.join(module, OVERLAY_AS): DRIVER}}, fh)
        binary = os.path.join(work, 'jqrun')
        out = sp._run(['go', 'build', '-overlay', overlay, '-o', binary, './' + OVERLAY_AS], cwd=module, timeout=900)
        if out.returncode:
            raise SystemExit(f'building the jq driver against {self.source} failed:\n{out.stderr.strip()[-1500:]}')
        self._proc = subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        atexit.register(self._proc.kill)

    def run(self, program, value):
        self._proc.stdin.write(json.dumps({'program': program, 'input': value}) + '\n')
        self._proc.stdin.flush()
        line = self._proc.stdout.readline()
        if not line:
            raise RuntimeError('the jq driver exited')
        return json.loads(line)


LIMIT, MIN_SECONDS = 6.0, 0.02
FAILED = 0


def expect(label, ok, detail=''):
    global FAILED
    FAILED += 0 if ok else 1
    print(('[PASS] ' if ok else '[FAIL] ') + label + ('' if ok else f'  {detail}'))


def program(root):
    for doc in jqtime.render(os.path.join(root, 'helm', 'alerts-page'), []):
        if doc.get('kind') == 'RESTAction' and doc['metadata']['name'] == 'obs-alerts':
            for where, p in jqtime.programs(doc):
                if 'def ownerNames' in p and 'ownerNames(.readNamespaces' in p and len(p) < 4000:
                    return p
    raise SystemExit(f'test-owner-names-scale: the obs-alerts readNamespaces program was not found in {root}')


def namespaces(n):
    items = []
    for i in range(n):
        two = i % 10 == 0
        items.append({'metadata': {'name': f'ns-{i}', 'labels': {'krateo.io/tenant-user': f'user{i - 1 if i % 10 == 1 else i}'},
                                   'annotations': ({'krateo.io/display-name': f'Team {i}'} if two else {})}})
    return {'readNamespaces': {'items': items}}


def random_namespaces(rng, n):
    owners = ['', 'a', 'b', 'c', 'd', 7, None, True, 'ünï', 'x y']
    items = []
    for _ in range(n):
        md = {}
        if rng.random() < 0.95:
            md['name'] = rng.choice(['n1', 'n2', 'n3', 'n10', 'N1', 'nA', 'a', '', 'dup', 'dup', 'z', 'y'] + [f'n{rng.randint(0, 40)}'])
        if rng.random() < 0.85:
            md['labels'] = {} if rng.random() < 0.1 else {'krateo.io/tenant-user': rng.choice(owners)}
        if rng.random() < 0.5:
            md['annotations'] = {'krateo.io/display-name': rng.choice(['', 'Alpha', 'Beta', 'Zed', 3, None, 'Alpha'])}
        items.append({'metadata': md} if rng.random() < 0.97 else {})
    return {'readNamespaces': {'items': items}}


def best(runner, prog, x, rounds=3):
    t = None
    for _ in range(rounds):
        s = time.perf_counter()
        out = runner.run(prog, x)
        d = time.perf_counter() - s
        t = d if t is None else min(t, d)
    return t, out


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--old')
    a = ap.parse_args()
    runner = Runner()
    print(f'snowplow jq: {runner.source}')
    new = program(REPO)
    t1, o1 = best(runner, new, namespaces(500))
    t2, o2 = best(runner, new, namespaces(2000))
    def first(reply):
        return ((reply or {}).get('outputs') or [None])[0] if isinstance(reply, dict) else None
    a1, a2 = first(o1), first(o2)
    expect('the program answers a name for every Namespace', isinstance(a1, list) and len(a1) == 500 and isinstance(a2, list) and len(a2) == 2000, str(o1)[:120])
    if t1 < MIN_SECONDS:
        print(f'[PASS] x4 Namespaces: {t1 * 1000:.0f} ms to {t2 * 1000:.0f} ms (too small to judge; under {MIN_SECONDS * 1000:.0f} ms)')
    else:
        expect(f'x4 the Namespaces takes x{t2 / t1:.1f} the time ({t1 * 1000:.0f} ms to {t2 * 1000:.0f} ms; linear 4, square 16, limit {LIMIT:.0f})', t2 / t1 <= LIMIT)
    # CONTROL: the old search, written out, is square under the same measure
    ctl = '. as $d | [ $d.readNamespaces.items[] | {ns: .metadata.name, o: (.metadata.labels["krateo.io/tenant-user"])} ] as $e | [ $e[] | . as $x | ([ $e[] | select(.o == $x.o) ] | length) ]'
    c1, _ = best(runner, ctl, namespaces(500))
    c2, _ = best(runner, ctl, namespaces(2000))
    expect(f'CONTROL: a list searched inside a loop is square (x{c2 / c1:.1f}) and the measure says red', c2 / c1 > LIMIT and c1 >= MIN_SECONDS)
    if a.old:
        old = program(a.old)
        rng = random.Random(20261224)
        diffs = same = 0
        for size in [0, 1, 2, 3, 5, 8, 20, 60] * 12:
            x = random_namespaces(rng, size)
            ro, rn = runner.run(old, x), runner.run(new, x)
            if json.dumps(ro, sort_keys=True) == json.dumps(rn, sort_keys=True):
                same += 1
            else:
                diffs += 1
                if diffs <= 3:
                    print(f'  DIFFERENT on {json.dumps(x)[:200]}\n    old {json.dumps(ro)[:200]}\n    new {json.dumps(rn)[:200]}')
        expect(f'old and new answer the same on {same + diffs} random inputs (edge cases included)', diffs == 0, f'{diffs} differ')
        # CONTROL: the lookup built the other way round (the LAST named Namespace of an owner wins) must differ from the old answers
        assert '| reverse | map({key: .owner' in new
        wrong = new.replace('| reverse | map({key: .owner', '| map({key: .owner')
        rng2 = random.Random(20261224)
        seen = sum(1 for size in [3, 5, 8, 20, 60] * 12 if json.dumps(runner.run(old, (x := random_namespaces(rng2, size))), sort_keys=True) != json.dumps(runner.run(wrong, x), sort_keys=True))
        expect(f'CONTROL: the last named Namespace winning instead of the first is caught ({seen} inputs differ)', seen > 0)
        tn = best(runner, old, namespaces(1000))[0]
        print(f'  (old at 1,000 Namespaces: {tn * 1000:.0f} ms; new: {best(runner, new, namespaces(1000))[0] * 1000:.0f} ms)')
    print(f'\n{FAILED} failed')
    sys.exit(FAILED)


if __name__ == '__main__':
    main()
