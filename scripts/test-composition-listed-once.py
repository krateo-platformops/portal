#!/usr/bin/env python3
"""A composition kind is read once for a list, not once per definition version.

Two definitions of one kind at two versions share ONE CRD (core-provider docs/design/composition-version-management.md, section 3), and
with conversion None a list at any served version returns every stored object. A stage that read once per definition version listed each
composition twice: in the compositions list, in its counts, on the dashboard, in the search and in the reconciliation view. The kind is read
once, at its highest version by numbers (v0-2-170 after v0-2-99). With one definition nothing changes.

Runs the stages' own iterators (jq) over the rendered charts. CHART_DIR variables override the charts, so a control runs the same cases over
origin/main's.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import subprocess
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
CHARTS = {c: os.environ.get(c.upper().replace('-', '_') + '_DIR', os.path.join(REPO, 'helm', c))
          for c in ('portal', 'dashboard-page', 'search-page', 'observability-page', 'blueprints-page', 'clusters-page', 'resources-page')}
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: got {got!r}, want {want!r}')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHARTS[chart], copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy, '--set', 'namespace=krateo-compositions'], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def stage(docs, ra, name):
    spec = next(d for d in docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] == ra)['spec']
    return next(s for s in spec['api'] if s['name'] == name)


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()[:500]}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


OLD, NEW = 'v0-2-99', 'v0-2-170'
two = [{'plural': 'ks', 'version': OLD, 'kind': 'K'}, {'plural': 'ks', 'version': NEW, 'kind': 'K'}, {'plural': 'zs', 'version': 'v1-0-0', 'kind': 'Z'}]
one = [{'plural': 'ks', 'version': NEW, 'kind': 'K'}]
want_two = [{'plural': 'ks', 'version': NEW, 'kind': 'K'}, {'plural': 'zs', 'version': 'v1-0-0', 'kind': 'Z'}]
same_plural_other_kind = [{'plural': 'ks', 'version': OLD, 'kind': 'K'}, {'plural': 'ks', 'version': NEW, 'kind': 'Other'}]

for chart, ra, name in (('portal', 'compositions-list', 'allCompositions'), ('dashboard-page', 'dashboard-inbox', 'allCompositions'),
                        ('dashboard-page', 'dashboard-guide', 'allCompositions'), ('search-page', 'global-search', 'comps'),
                        ('observability-page', 'obs-reconciliation', 'comps')):
    docs = render(chart)
    it = stage(docs, ra, name)['dependsOn']['iterator']
    check(f'{ra}: two definitions of one kind are read once, at the highest version by numbers (170, not 99 by text); another kind stays', jq(it, {'crds': two}), want_two)
    check(f'{ra}: one definition is read once, as before', jq(it, {'crds': one}), one)
    check(f'{ra}: no definition, no read', jq(it, {'crds': []}), [])
    check(f'{ra}: the same plural for two kinds is two reads', len(jq(it, {'crds': same_plural_other_kind})), 2)

# The counts that were read once per definition version too: the blueprint page's peer compositions, the cluster page and the clusters list.
# (Two reads of one CRD list every composition twice, and the page counts per definition by the labels each composition carries.)
ks_old, ks_new = {'plural': 'ks', 'version': OLD}, {'plural': 'ks', 'version': NEW}
zs = {'plural': 'zs', 'version': 'v1-0-0'}
it = stage(render('blueprints-page'), 'blueprint-detail', 'peerComps')['dependsOn']['iterator']
origin = {'status': {'resource': 'ks', 'apiVersion': f'composition.krateo.io/{NEW}'}}
check('blueprint-detail peerComps: peers on two versions of one kind are read once, at the highest', jq(it, {'peers': [ks_old, ks_new], 'compdef': origin}), [ks_new])
check('blueprint-detail peerComps: the origin on the older version, a peer on the newer: once', jq(it, {'peers': [ks_new], 'compdef': {'status': {'resource': 'ks', 'apiVersion': f'composition.krateo.io/{OLD}'}}}), [ks_new])
check('blueprint-detail peerComps: another kind stays', jq(it, {'peers': [ks_old, zs], 'compdef': origin}), [ks_new, zs])
check('blueprint-detail peerComps: no peer, the origin alone: one read', jq(it, {'peers': [], 'compdef': origin}), [ks_new])
check('blueprint-detail peerComps: nothing, no read', jq(it, {'peers': [], 'compdef': {}}), [])
cd_rows = lambda *v: [{'target': 'c1', 'namespace': 'n', 'plural': p, 'version': ver} for p, ver in v]
it = stage(render('clusters-page'), 'cluster-detail', 'compositions')['dependsOn']['iterator']
check('cluster-detail: two definitions of one kind on this cluster are read once, at the highest', jq(it, {'name': 'c1', 'namespace': 'n', 'compdefs': cd_rows(('ks', OLD), ('ks', NEW))}), [ks_new])
check('cluster-detail: another cluster\'s definition is not read', jq(it, {'name': 'c1', 'namespace': 'n', 'compdefs': cd_rows(('ks', OLD)) + [{'target': 'c2', 'namespace': 'n', 'plural': 'ks', 'version': NEW}]}), [ks_old])
check('cluster-detail: another kind stays', jq(it, {'name': 'c1', 'namespace': 'n', 'compdefs': cd_rows(('ks', OLD), ('ks', NEW), ('zs', 'v1-0-0'))}), [ks_new, zs])
it = stage(render('clusters-page'), 'clusters-list', 'compositions')['dependsOn']['iterator']
check('clusters-list: two definitions of one kind are read once, at the highest', jq(it, {'compdefs': [ks_old, ks_new]}), [ks_new])
check('clusters-list: one definition: as before', jq(it, {'compdefs': [ks_new]}), [ks_new])
check('clusters-list: no definition, no read', jq(it, {'compdefs': []}), [])

# The owning composition of a resource (resources-page): the compositions of the route's namespace, one list per kind. Two reads of one kind
# gave the same composition twice, and the page offers the owner only when exactly one composition matches.
it = stage(render('resources-page'), 'resource-detail', 'ownerComps')['dependsOn']['iterator']
check('resource-detail ownerComps: two definitions of one kind are one read in the namespace, at the highest version', jq(it, {'namespace': 'n', 'crds': two}),
      [{'version': NEW, 'plural': 'ks', 'ns': 'n'}, {'version': 'v1-0-0', 'plural': 'zs', 'ns': 'n'}])
check('resource-detail ownerComps: no namespace, no read', jq(it, {'namespace': '', 'crds': two}), [])
check('resource-detail ownerComps: one definition: as before', jq(it, {'namespace': 'n', 'crds': one}), [{'version': NEW, 'plural': 'ks', 'ns': 'n'}])

if failures:
    print('FAIL: composition listed once')
    for f in failures:
        print(' -', f)
    raise SystemExit(1)
print('ok: composition listed once (0 failures)')
