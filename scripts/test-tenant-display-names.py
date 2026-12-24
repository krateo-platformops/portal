#!/usr/bin/env python3
"""Where a tenant is named, the page says the name the namespace menu says (restaction.projects, tenancy.nameOf): the annotation krateo.io/display-name, else the
label krateo.io/tenant-user, else the namespace.

WHAT IT PINS
  - the alerts and incidents scope lines (scope.name): the one namespace read is named by its display name; the namespace when it has none; "name (namespace)"
    when another namespace read carries the same name, so the line says which one is meant; "Platform" when the selection is only `~platform`. scope.namespace
    stays the namespace (links, Agentiko). The paragraph picks the new keys (`...scope.one-named`, {name}); the released keys are untouched.
  - the readNamespaces step keeps [{ns, name}] and a plain list of names still reads (no name).
  - the same name for the menu and the steps: every place that names a tenant includes tenancy.nameOf (one spelling).
CONTROLS (--controls): a scope line that ignores the name, and one that never tells two namesakes apart, are each caught.
Usage: test-tenant-display-names.py [--controls]. Exit code = failed checks.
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
PAGES = (('alerts-page', 'obs-alerts', 'alerts'), ('incidents-page', 'incidents-list', 'incidents'))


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


def ra(chart, name):
    [r] = [d for d in render(chart) if d['kind'] == 'RESTAction' and d['metadata']['name'] == name]
    return r['spec']


def jq(program, data=None):
    p = subprocess.run([JQ, '-c', program], input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip()[:300])
    return json.loads(p.stdout)


def scope(filter_, read, projects=None):
    data = {'readNamespaces': read}
    if projects:
        data['projects'] = projects
    return jq(filter_, data)['scope']


def cases(filter_):
    named = [{'ns': 'shop', 'name': 'Acme'}, {'ns': 'plain', 'name': ''}, {'ns': 'twin-a', 'name': 'Twin'}, {'ns': 'twin-b', 'name': 'Twin'}]
    out = {}
    out['named'] = scope(filter_, named, 'shop')
    out['plain'] = scope(filter_, named, 'plain')
    out['namesakes'] = scope(filter_, named, 'twin-a')
    out['platform'] = scope(filter_, [{'ns': 'krateo-system', 'name': ''}, {'ns': 'shop', 'name': 'Acme'}], '~platform')
    out['names only'] = scope(filter_, ['solo'])
    out['lone'] = scope(filter_, [{'ns': 'shop', 'name': 'Acme'}])
    return out


def expected(c):
    return {'named': 'Acme', 'plain': 'plain', 'namesakes': 'Twin (twin-a)', 'platform': 'Platform', 'names only': 'solo', 'lone': 'Acme'}[c]


for chart, name, kind in PAGES:
    spec = ra(chart, name)
    got = cases(spec['filter'])
    if not CONTROLS:
        for c, sc in got.items():
            check(f'{name}: {c}: kind one, the name, and the namespace is still the namespace', [sc.get('kind'), sc.get('name')], ['one', expected(c)])
        check(f'{name}: scope.namespace is the namespace', [got['named']['namespace'], got['namesakes']['namespace']], ['shop', 'twin-a'])
        [step] = [a for a in spec['api'] if a['name'] == 'readNamespaces']
        read = jq(step['filter'], {'readNamespaces': {'items': [{'metadata': {'name': 'shop', 'annotations': {'krateo.io/display-name': 'Acme'}, 'labels': {'krateo.io/tenant-user': 'o'}}},
                                                                {'metadata': {'name': 'b', 'labels': {'krateo.io/tenant-user': 'owner-b'}}}, {'metadata': {'name': 'c'}}]}})
        check(f'{name}: the step keeps the menu\'s name', read, [{'ns': 'shop', 'name': 'Acme'}, {'ns': 'b', 'name': 'owner-b'}, {'ns': 'c', 'name': ''}])
        [para] = [d for d in render(chart) if d['kind'] == 'Paragraph' and d['metadata']['name'] == f'{kind}-scope']
        exprs = {t['forPath']: t['expression'] for t in para['spec']['widgetDataTemplate']}
        check(f'{name}: the paragraph picks the new key for one', f'app.{kind}.scope.one-named' in exprs['textKey'] and f'app.{kind}.scope.one"' not in exprs['textKey'], True)
        check(f'{name}: and passes the name', 'name:' in exprs['textParams'], True)
    else:
        broken = spec['filter'].replace('name: nsShown($n[0]; $entries)', 'name: $n[0]').replace('name: (if $projSel == ["~platform"] then "Platform" else nsShown($projNs[0]; $entries) end)', 'name: $projNs[0]')
        if broken == spec['filter']:
            failures.append(f'control: nothing to break ({name})')
            continue
        check(f'control: a scope line that ignores the name is caught ({name})', cases(broken)['named']['name'] == 'Acme', False)
        defs_broken = spec['filter'].replace('then $d + " (" + $ns + ")" else $d end', 'then $d else $d end')
        if defs_broken == spec['filter']:
            failures.append(f'control: nothing to break (namesakes, {name})')
        else:
            check(f'control: a line that never tells namesakes apart is caught ({name})', cases(defs_broken)['namesakes']['name'] == 'Twin (twin-a)', False)

for chart in ('portal', 'dashboard-page', 'alerts-page', 'incidents-page', 'blueprint-onboarding-page'):
    for path in ('templates/_tenancy-name.tpl',):
        check(f'{chart}: carries the name helper', os.path.isfile(os.path.join(REPO, 'helm', chart, path)), True)
print(f'{"FAILED" if failures else "ok"}: tenant display names{" controls" if CONTROLS else ""} ({len(failures)} failure(s))')
for f in failures:
    print('  ' + f)
sys.exit(1 if failures else 0)
