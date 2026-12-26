#!/usr/bin/env python3
"""A tenant that spans several Namespaces has ONE name wherever it is named (tenancy.ownerNamesDef).

The Namespaces of one owner (label krateo.io/tenant-user) take the explicit name (annotation krateo.io/display-name) of the FIRST of them BY NAME that carries
one, as the Tenants card does and as the rename writes. Without any explicit name the owner label names them all; a Namespace with no owner label is named by
itself. The lists are access-filtered: a person who may read only the second Namespace has the owner label (the name lives on a Namespace they may not read;
a read is not widened for a label).

Places: the namespace menu (portal projects), the alerts and incidents readNamespaces steps and their scope line (two Namespaces with the same name stay
distinguishable: "name (namespace)"), and the onboarding tenants list. CONTROLS (--controls): a per-Namespace name (the old rule) is caught.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--controls',))
import json
import os
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
CONTROLS = '--controls' in sys.argv
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, chart)
        shutil.copytree(os.path.join(REPO, 'helm', chart), dst)
        meta = os.path.join(dst, 'Chart.yaml')
        text = open(meta).read().replace('CHART_VERSION', '0.0.1').replace('APP_VERSION', '0.0.1')
        open(meta, 'w').write(text)
        done = subprocess.run(['helm', 'template', chart, dst], capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip()[:300])
    return [d for d in yaml.safe_load_all(done.stdout) if isinstance(d, dict)]


def spec(chart, name):
    [r] = [d for d in render(chart) if d['kind'] == 'RESTAction' and d['metadata']['name'] == name]
    return r['spec']


def step(chart, ra, name):
    [s] = [a for a in spec(chart, ra)['api'] if a['name'] == name]
    return s['filter']


def jq(program, data):
    p = subprocess.run([JQ, '-c', program], input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip()[:400])
    return json.loads(p.stdout)


def ns(name, owner=None, shown=None):
    meta = {'name': name}
    if owner:
        meta['labels'] = {'krateo.io/tenant-user': owner}
    if shown:
        meta['annotations'] = {'krateo.io/display-name': shown}
    return {'metadata': meta}


CASES = {
    'the first carries the name': ([ns('acme-dev', 'acme', 'Acme Payments'), ns('acme-prod', 'acme')], {'acme-dev': 'Acme Payments', 'acme-prod': 'Acme Payments'}),
    'only the second carries it': ([ns('acme-dev', 'acme'), ns('acme-prod', 'acme', 'Acme Payments')], {'acme-dev': 'Acme Payments', 'acme-prod': 'Acme Payments'}),
    'both carry different names: the first by name wins': ([ns('acme-prod', 'acme', 'B name'), ns('acme-dev', 'acme', 'A name')], {'acme-dev': 'A name', 'acme-prod': 'A name'}),
    'the name removed: both fall back to the owner label': ([ns('acme-dev', 'acme'), ns('acme-prod', 'acme')], {'acme-dev': 'acme', 'acme-prod': 'acme'}),
    'the owner label missing on the second': ([ns('acme-dev', 'acme', 'Acme Payments'), ns('acme-prod')], {'acme-dev': 'Acme Payments', 'acme-prod': ''}),
    'two owners do not share a name': ([ns('a1', 'o1', 'One'), ns('b1', 'o2'), ns('b2', 'o2', 'Two')], {'a1': 'One', 'b1': 'Two', 'b2': 'Two'}),
    'only the second is readable': ([ns('acme-prod', 'acme')], {'acme-prod': 'acme'}),
    'no owner label: a Namespace names itself': ([ns('solo', None, 'Solo name'), ns('plain')], {'solo': 'Solo name', 'plain': ''}),
}


for chart, ra, stepname in (('alerts-page', 'obs-alerts', 'readNamespaces'), ('incidents-page', 'incidents-list', 'readNamespaces')):
    f = step(chart, ra, stepname)
    if CONTROLS:
        # The name is found ONCE per owner (a map built from the list, looked up by the owner); the control keys it by the Namespace instead, so a name is no longer shared.
        broken = f.replace('map({key: .owner, value: .own})', 'map({key: .ns, value: .own})').replace('$first[$x.owner]', '$first[$x.ns]')
        check(f'control: nothing to break ({chart})', broken.count('$first[$x.ns]') == 1 and broken.count('key: .ns, value: .own') == 1, True)
        got = {e['ns']: e['name'] for e in jq(broken, {'readNamespaces': {'items': CASES['only the second carries it'][0]}})}
        check(f'control: a per-Namespace name is caught ({chart})', got == CASES['only the second carries it'][1], False)
        continue
    for label, (items, want) in CASES.items():
        got = {e['ns']: e['name'] for e in jq(f, {'readNamespaces': {'items': items}})}
        check(f'{chart} step: {label}', got, want)

# the menu: label is the shared name, the hint is the Namespace, so two Namespaces with one name stay apart
menu = spec('portal', 'projects')['filter']
if not CONTROLS:
    for label, (items, want) in CASES.items():
        out = jq(menu, {'namespaces': {'items': items}})['options']
        got = {o['value']: (o['label'] if o.get('hint') else '') for o in out}
        wantmenu = {k: (v if v and v != k else '') for k, v in want.items()}
        check(f'menu: {label}: the shared name is the label', {k: v for k, v in got.items() if v}, {k: v for k, v in wantmenu.items() if v})
    out = jq(menu, {'namespaces': {'items': CASES['the first carries the name'][0]}})['options']
    check('menu: two Namespaces with one name carry the Namespace as hint', sorted((o['label'], o['hint']) for o in out), [('Acme Payments', 'acme-dev'), ('Acme Payments', 'acme-prod')])

# the scope line: namesakes are told apart
for chart, ra in (('alerts-page', 'obs-alerts'), ('incidents-page', 'incidents-list')):
    if CONTROLS:
        continue
    f = spec(chart, ra)['filter']
    entries = [{'ns': 'acme-dev', 'name': 'Acme Payments'}, {'ns': 'acme-prod', 'name': 'Acme Payments'}]
    sc = jq(f, {'readNamespaces': entries, 'projects': 'acme-prod'})['scope']
    check(f'{chart} scope: two Namespaces with one name say which is meant', sc.get('name'), 'Acme Payments (acme-prod)')

# the onboarding tenants list: the shared name per Namespace
if not CONTROLS:
    f = step('blueprint-onboarding-page', 'blueprint-expose-options', 'tenantNamespaces')
    items = CASES['the first carries the name'][0]
    got = {r['namespace']: r['name'] for r in jq(f, {'tenantNamespaces': {'items': items}})}
    check('onboarding tenants: both Namespaces carry the shared name', got, {'acme-dev': 'Acme Payments', 'acme-prod': 'Acme Payments'})

print(f'{"FAILED" if failures else "ok"}: tenant owner names{" controls" if CONTROLS else ""} ({len(failures)} failure(s))')
for fl in failures:
    print('  ' + fl)
sys.exit(1 if failures else 0)
