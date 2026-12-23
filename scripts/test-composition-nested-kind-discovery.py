#!/usr/bin/env python3
"""A composition whose kind the CALLER cannot discover from its CompositionDefinition is still found when the link names the kind.

The page's RESTActions learn the composition kinds from the CompositionDefinitions the caller may list. A tenant may read its
own Vcluster while the Vcluster definition sits in a namespace it cannot list, so the kind was never searched and the page
said "Not found". With ?apiVersion and ?kind the plural of THAT kind is read from the API's discovery document instead (never
taken from the URL), the instance list stays under the caller's own access filter, and nothing about the definition is learned.

Runs the chart's own jq over the stages of composition-detail, -resources, -events and -editdef, as a tenant, as an admin, and
for a bogus kind. CHART_DIR overrides the chart (the failing control runs origin/main's).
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
CHART = os.environ.get('CHART_DIR', os.path.join(REPO, 'helm', 'compositions-page'))
JQ = os.environ.get('JQ', 'jq')
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: got {got!r}, want {want!r}')


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy, '--set', 'namespace=krateo-compositions'], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip())
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


docs = render()
ra = lambda n: next(d for d in docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] == n)['spec']
VC, SS = 'composition.krateo.io/v0-36-0', 'composition.krateo.io/v0-1-0'
Q = {'name': 'acme', 'namespace': 'tenant-acme', 'apiVersion': VC, 'kind': 'Vcluster'}
BOGUS = {**Q, 'kind': 'NoSuchKind'}
DISCOVERY = {'groupVersion': VC, 'resources': [{'name': 'vclusters', 'kind': 'Vcluster', 'namespaced': True}, {'name': 'vclusters/status', 'kind': 'Vcluster'}]}
SS_CRD = {'plural': 'selfservicekrateos', 'version': 'v0-1-0', 'kind': 'SelfserviceKrateo', 'group': 'composition.krateo.io', 'cdName': 'selfservice', 'cdNamespace': 'krateo-bp-selfservice-krateo', 'target': ''}
VC_CD = {'plural': 'vclusters', 'version': 'v0-36-0', 'kind': 'Vcluster', 'group': 'composition.krateo.io', 'cdName': 'vcluster-cd', 'cdNamespace': 'krateo-system', 'target': 'prod-eu'}
vcluster = {'apiVersion': VC, 'kind': 'Vcluster', 'metadata': {'name': 'acme', 'namespace': 'tenant-acme', 'uid': '11111111-1111-4111-8111-111111111111', 'labels': {}},
            'status': {'conditions': [{'type': 'Ready', 'status': 'True', 'reason': 'Available'}]}}

for name in ('composition-detail', 'composition-resources', 'composition-events', 'composition-editdef'):
    spec = ra(name)
    steps = {s['name']: s for s in spec['api']}
    if 'namedkind' not in steps:
        failures.append(f'{name}: no namedkind stage (the kind a link names is not discovered for a caller who cannot list its definition)')
        continue
    nk = steps['namedkind']
    # The stage runs only for a link that names a composition.krateo.io kind.
    check(f'{name}: the named kind is looked up in discovery', jq(nk['dependsOn']['iterator'], Q), [{'version': 'v0-36-0'}])
    for label, extras in (('no extras', {'name': 'acme', 'namespace': 'tenant-acme'}), ('only a kind', {'name': 'acme', 'namespace': 'tenant-acme', 'kind': 'Vcluster'}),
                          ('a foreign group', {**Q, 'apiVersion': 'apps/v1'}), ('a path in the version', {**Q, 'apiVersion': 'composition.krateo.io/v1/../../x'}),
                          ('a kind that is not a word', {**Q, 'kind': 'Vcluster/../x'}), ('no namespace', {'name': 'acme', 'apiVersion': VC, 'kind': 'Vcluster'})):
        check(f'{name}: {label}: no discovery call', jq(nk['dependsOn']['iterator'], extras), [])
    # The plural comes from discovery, never from the URL, and only for that Kind (no subresource).
    check(f'{name}: the plural is the one discovery serves for the kind', [(r['plural'], r['version'], r['cdName'], r['cdNamespace'], r['target']) for r in jq(nk['filter'], {'namedkind': DISCOVERY, 'extras': Q})],
          [('vclusters', 'v0-36-0', '', '', '')])
    check(f'{name}: a kind discovery does not serve is none', jq(nk['filter'], {'namedkind': DISCOVERY, 'extras': BOGUS}), [])
    it = steps['found']['dependsOn']['iterator']
    tenant = {**Q, 'crds': [SS_CRD], 'namedkind': jq(nk['filter'], {'namedkind': DISCOVERY, 'extras': Q})}
    check(f'{name}: tenant: the named kind is searched beside the discoverable ones', sorted(k['plural'] for k in jq(it, tenant)), ['selfservicekrateos', 'vclusters'])
    check(f'{name}: tenant: it is searched under the access filter on that plural too', 'vclusters' in jq(steps['found']['userAccessFilter']['resourcesFrom'], tenant), True)
    check(f'{name}: tenant, a bogus kind: only the discoverable ones', sorted(k['plural'] for k in jq(it, {**BOGUS, 'crds': [SS_CRD], 'namedkind': []})), ['selfservicekrateos'])
    admin = {**Q, 'crds': [SS_CRD, VC_CD], 'namedkind': jq(nk['filter'], {'namedkind': DISCOVERY, 'extras': Q})}
    check(f'{name}: admin: each kind once (unchanged)', sorted(k['plural'] for k in jq(it, admin)), ['selfservicekrateos', 'vclusters'])
    check(f'{name}: no extras: unchanged', sorted(k['plural'] for k in jq(it, {'name': 'acme', 'namespace': 'tenant-acme', 'crds': [SS_CRD, VC_CD], 'namedkind': []})), ['selfservicekrateos', 'vclusters'])

# The detail page as the tenant: found has the Vcluster, the definition is unreadable.
det = ra('composition-detail')
namedrows = jq(next(s for s in det['api'] if s['name'] == 'namedkind')['filter'], {'namedkind': DISCOVERY, 'extras': Q}) if any(s['name'] == 'namedkind' for s in det['api']) else []
out = jq(det['filter'], {**Q, 'crds': [SS_CRD], 'namedkind': namedrows, 'found': [vcluster]})
check('tenant: the page resolves the nested Vcluster', (out['detail'].get('kind'), out['gone'], out['unreadable']), ('Vcluster', False, False))
check('tenant: the generated kind\'s plural is known (the actions need it)', out['gvr']['resource'], 'vclusters')
check('tenant: nothing about the unreadable definition reaches the page', any(s in json.dumps(out) for s in ('vcluster-cd', 'prod-eu', 'krateo-system')), False)
out = jq(det['filter'], {**BOGUS, 'crds': [SS_CRD], 'namedkind': [], 'found': [], 'mayGet': [{'verb': 'list', 'group': 'composition.krateo.io', 'resource': 'selfservicekrateos', 'namespace': 'ns', 'allowed': True}]})
check('tenant, a bogus kind: not found', (out['gone'], out['unreadable']), (True, False))
out = jq(det['filter'], {**Q, 'crds': [SS_CRD, VC_CD], 'namedkind': namedrows, 'found': [vcluster]})
check('admin: the page resolves it as before', (out['detail'].get('kind'), out['gone'], out['gvr']['resource']), ('Vcluster', False, 'vclusters'))

for f in failures:
    print(f'FAIL  {f}')
print(f'{"FAILED" if failures else "ok"}: nested kind discovery ({len(failures)} failure(s))')
raise SystemExit(1 if failures else 0)
