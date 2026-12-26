#!/usr/bin/env python3
"""
test-graph-scale: the resource graph of one composition (compositions.graphDefs, `graphOf($objs; $rows)`) grows about LINEARLY with the resources, and draws as before.

The old definition searched the rows for every resource (state, exception), all the objects for every reference, all the workloads for every selector and the used ids for every node:
500 resources took 0.4 s, 1,000 took 1.5 s in snowplow's own jq. Each list is now read into one object (from_entries, keys are the JSON text of an array) and read by lookup.

  test-graph-scale.py [--old CHART_ROOT]    CHART_ROOT = a tree whose helm/portal/templates/_graph.tpl holds the OLD definition (a `git archive` of the base commit).
Measured in SNOWPLOW'S OWN jq (its own Runner; SNOWPLOW_SRC, Go). The time at 500 and at 1,000 resources: red above x2.5 (linear 2, square 4), with a CONTROL (a square search of a list)
that must read red. With --old, old and new answers are compared at 0 / 1 / 25 / 100 / 250 made-up resources: the same name in different namespaces, a reference to nothing, a
reference with and without a namespace, selectors with one and several labels, duplicate rows, a declared topology (good and invalid), a row missing; plus a control (rows read last-wins)
that must differ.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--old',))
import atexit
import importlib.util
import json
import os
import random
import re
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
jqtime = _load('lint_jq_time_for_graph', 'lint-jq-time.py')
sp = _load('snowplow_path_for_graph', 'snowplow-path.py')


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


LIMIT, MIN_SECONDS = 2.5, 0.05
FAILED = 0


def expect(label, ok, detail=''):
    global FAILED
    FAILED += 0 if ok else 1
    print(('[PASS] ' if ok else '[FAIL] ') + label + ('' if ok else f'  {detail}'))


def defs(root):
    text = open(os.path.join(root, 'helm', 'portal', 'templates', '_graph.tpl'), encoding='utf-8').read()
    start = text.index('{{- define "compositions.graphDefs" -}}') + len('{{- define "compositions.graphDefs" -}}')
    body = text[start:text.index('{{- end -}}', start)]
    body = re.sub(r'\{\{/\*.*?\*/\}\}', '', body, flags=re.S)
    assert '{{' not in body, 'the define holds a template action the test cannot render'
    return body


def program(root):
    return '. as $d | ' + defs(root) + ' graphOf($d.objs; $d.rows)'


def make(n):
    """A composition of n resources: a third Deployments that reference a ConfigMap and a Secret, a tenth Services selecting a Deployment, the rest ConfigMaps and Secrets."""
    deploys, services = max(1, n // 3), max(1, n // 10)
    rest = max(0, n - deploys - services)
    objs, rows = [], []

    def add(kind, name, **more):
        objs.append(dict({'rkind': kind, 'rapi': 'v1', 'rname': name, 'rns': 'team-a', 'refs': [], 'sels': [], 'tlabels': None, 'istopo': False, 'topo': ''}, **more))
        rows.append({'name': name, 'ns': 'team-a', 'kind': kind, 'state': 'healthy'})
    for i in range(deploys):
        add('Deployment', f'app-{i}', refs=[{'name': f'cm-{i % max(1, rest // 2)}', 'ns': '', 'kind': 'ConfigMap', 'inferred': True, 'key': 'configMap'},
                                            {'name': f'sec-{i % max(1, rest // 2)}', 'ns': '', 'kind': 'Secret', 'inferred': True, 'key': 'secretName'}], tlabels={'app': f'app-{i}'})
    for i in range(services):
        add('Service', f'svc-{i}', sels=[{'app': f'app-{i % deploys}'}])
    for i in range(rest):
        add('ConfigMap' if i % 2 == 0 else 'Secret', f'cm-{i // 2}' if i % 2 == 0 else f'sec-{i // 2}')
    return {'objs': objs, 'rows': rows}


def random_case(rng, n):
    kinds = ['Deployment', 'Service', 'ConfigMap', 'Secret', 'Pod']
    names = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h']
    nss = ['team-a', 'team-b', '']
    states = ['healthy', 'failed', 'pending', 'drift', 'unread', 'converging', 'notFound', 'terminal', None]
    labels = [{'app': 'x'}, {'app': 'y'}, {'app': 'x', 'tier': 'web'}, {'tier': 'web'}, {'app': 'z'}]
    objs, rows = [], []
    for _ in range(n):
        kind, name, ns = rng.choice(kinds), rng.choice(names), rng.choice(nss)
        o = {'rkind': kind, 'rapi': 'v1', 'rname': name, 'rns': ns, 'refs': [], 'sels': [], 'tlabels': None, 'istopo': False, 'topo': ''}
        for _ in range(rng.choice([0, 0, 1, 2, 3])):
            o['refs'].append({'name': rng.choice(names + ['nobody']), 'ns': rng.choice(nss), 'kind': rng.choice(kinds + ['Ghost']), 'inferred': rng.random() < 0.5, 'key': rng.choice(['configMap', 'secretName', 'serviceRef'])})
        for _ in range(rng.choice([0, 0, 1, 2])):
            o['sels'].append(dict(rng.choice(labels)))
        if rng.random() < 0.5:
            o['tlabels'] = dict(rng.choice(labels))
        if rng.random() < 0.15:
            o['tnode'] = rng.choice(['n1', 'n2'])
        objs.append(o)
        if rng.random() < 0.85:
            rows.append({'name': name, 'ns': ns, 'kind': kind, 'state': rng.choice(states)})
        if rng.random() < 0.1:
            rows.append({'name': name, 'ns': ns, 'kind': kind, 'state': rng.choice(states)})     # a duplicate row: the FIRST wins
    if objs and rng.random() < 0.5:
        topo = rng.choice([{'nodes': [{'id': 'n1', 'label': 'One'}, {'id': 'n2'}], 'edges': [{'from': 'n1', 'to': 'n2', 'relation': 'uses'}]},
                           {'nodes': [{'id': 'n1'}, {'id': 'n1'}], 'edges': []}, {'nodes': [{'id': 'n1'}], 'edges': [{'from': 'n1', 'to': 'zz'}]}, 'not json'])
        objs[0]['istopo'] = True
        objs[0]['topo'] = topo if isinstance(topo, str) else json.dumps(topo)
        rows.append({'name': objs[0]['rname'], 'ns': objs[0]['rns'], 'kind': objs[0]['rkind'], 'state': 'healthy'})
    return {'objs': objs, 'rows': rows}


def reply(r):
    return ((r or {}).get('outputs') or [None])[0] if isinstance(r, dict) and 'outputs' in r else r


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
    t1, o1 = best(runner, new, make(500))
    t2, o2 = best(runner, new, make(1000))
    g1, g2 = reply(o1), reply(o2)
    expect('the graph is drawn (nodes and edges at the caps)', isinstance(g1, dict) and len(g1.get('nodes') or []) == 60 and len(g1.get('edges') or []) == 200 and isinstance(g2, dict) and len(g2.get('edges') or []) == 200, str(o1)[:160])
    if t1 < MIN_SECONDS:
        print(f'[PASS] x2 resources: {t1 * 1000:.0f} ms to {t2 * 1000:.0f} ms (too small to judge; under {MIN_SECONDS * 1000:.0f} ms)')
    else:
        expect(f'x2 the resources takes x{t2 / t1:.1f} the time ({t1 * 1000:.0f} ms to {t2 * 1000:.0f} ms; linear 2, square 4, limit {LIMIT})', t2 / t1 <= LIMIT)
    ctl = '. as $d | [ $d.objs[] | . as $x | ([ $d.objs[] | select(.rname == $x.rname) ] | length) ]'
    c1, _ = best(runner, ctl, make(500))
    c2, _ = best(runner, ctl, make(1000))
    expect(f'CONTROL: a list searched inside a loop is square (x{c2 / c1:.1f}) and the measure says red', c2 / c1 > LIMIT and c1 >= MIN_SECONDS, f'{c1 * 1000:.0f} ms to {c2 * 1000:.0f} ms')
    if a.old:
        old = program(a.old)
        rng = random.Random(20261226)
        same = diffs = 0
        for size in [0, 1, 2, 3, 5, 8, 25, 100, 250] * 8:
            x = random_case(rng, size)
            ro, rn = runner.run(old, x), runner.run(new, x)
            if json.dumps(ro, sort_keys=True) == json.dumps(rn, sort_keys=True):
                same += 1
            else:
                diffs += 1
                if diffs <= 3:
                    print(f'  DIFFERENT at {size}: old {json.dumps(ro)[:200]}\n    new {json.dumps(rn)[:200]}')
        expect(f'old and new answer the same on {same + diffs} random compositions of 0 to 250 resources (edge cases included)', diffs == 0, f'{diffs} differ')
        for size in (100, 250, 500):
            x = make(size)
            ro, rn = runner.run(old, x), runner.run(new, x)
            expect(f'old and new answer the same on the made-up composition of {size}', json.dumps(ro, sort_keys=True) == json.dumps(rn, sort_keys=True))
        # CONTROL: the rows read the other way round (the LAST of two rows of one object wins) must differ from the old answers
        assert '| reverse | map({ key: ([.name, .ns, .kind]' in new
        wrong = new.replace('$rows | reverse | map({ key: ([.name, .ns, .kind]', '$rows | map({ key: ([.name, .ns, .kind]')
        rng2 = random.Random(20261226)
        seen = 0
        for size in [8, 25, 100] * 10:
            x = random_case(rng2, size)
            seen += json.dumps(runner.run(old, x), sort_keys=True) != json.dumps(runner.run(wrong, x), sort_keys=True)
        expect(f'CONTROL: the last of two rows winning instead of the first is caught ({seen} inputs differ)', seen > 0)
        print(f'  (old at 1,000 resources: {best(runner, old, make(1000))[0] * 1000:.0f} ms; new: {t2 * 1000:.0f} ms)')
    print(f'\n{FAILED} failed')
    sys.exit(FAILED)


if __name__ == '__main__':
    main()
