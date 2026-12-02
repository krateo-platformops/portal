#!/usr/bin/env python3
"""The /services page (S10, W1), over the chart's OWN jq.

The page is one RESTAction (services-list) and widgets that template themselves from its answer. This
renders helm/services-page and runs the real programs (each stage's filter, the final filter and every
widgetDataTemplate expression) rather than keeping copies here.

WHAT IT PINS, because each is a way the page could lie:
  - A row per service record, sorted by name; the id is under the name; a service with no rollout entry
    reads "Not tested" and "Not rolled out" (a 404 on service-rollout is normal, not an error).
  - A rollout read that FAILED (not a 404) shows a dash in those two cells, never an invented state.
  - A failed read of the records is never an empty list: the page says it could not read them ("denied"
    for a 403, said apart), and shows Try again; the list and the empty sentence are not drawn.
  - A list that is really empty says so, and says what to do.
  - The caller who may create a BuilderPublish somewhere sees Onboard a service enabled; one who may
    create it nowhere sees it DISABLED with the reason as tooltip AND the read-only note in the page; a
    read of that permission that failed says nothing and leaves Onboard enabled.
  - Placement: Administration group, nav-order 33, nav-path /services.

WHAT THIS CANNOT TEST: the userAccessFilter itself (snowplow's refilter against a live apiserver) and
whether the apiserver lets a non-admin read the service records. It covers the chart's half: what the
page SAYS about what it got back.

Usage: test-services-root.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=(), valued=())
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
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def render():
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, 'services-page')
        shutil.copytree(os.path.join(REPO, 'helm', 'services-page'), dst)
        chart = os.path.join(dst, 'Chart.yaml')
        text = open(chart).read().replace('CHART_VERSION', '0.0.1')
        open(chart, 'w').write(text)
        out = subprocess.run(['helm', 'template', 'services-page', dst], capture_output=True, text=True, check=True).stdout
    docs = {}
    for d in yaml.safe_load_all(out):
        if d:
            docs[(d['kind'], d['metadata']['name'])] = d
    return docs


def jq(program, data):
    p = subprocess.run([JQ, '-c', program], input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f'jq failed: {p.stderr.strip()[:300]}')
    return json.loads(p.stdout)


def expr(e):
    e = e.strip()
    assert e.startswith('${') and e.endswith('}'), e
    return e[2:-1]


def tpl(doc, data, path):
    for t in doc['spec'].get('widgetDataTemplate', []):
        if t['forPath'] == path:
            return jq(expr(t['expression']), data)
    raise KeyError(path)


def answer(docs, services=None, records='UNSET', rollout=None, onboard_ns=None, errors=None):
    """What snowplow hands the final filter: each stage's filter applied to its response."""
    ra = docs[('RESTAction', 'services-list')]
    stages = {s['name']: s for s in ra['spec']['api']}
    errors = errors or {}
    d = dict(errors)
    d['services'] = jq(stages['services']['filter'], {'services': services}) if services is not None else None
    if records != 'UNSET':
        d['records'] = records
    if rollout is not None:
        d['rollout'] = jq(stages['rollout']['filter'], {'rollout': rollout})
    if onboard_ns is not None:
        d['onboardNs'] = jq(stages['onboardNs']['filter'], {'onboardNs': onboard_ns})
    d = {k: v for k, v in d.items() if v is not None}
    return jq(ra['spec']['filter'], d)


def cd(service, served='0.3.46'):
    return {'metadata': {'name': f'{service}-cd', 'namespace': 'krateo-system', 'labels': {'krateo.io/cmp-service': service}},
            'spec': {'chart': {'version': served}}}


def rec(service, rv='100', contract='v1', validated=None, chart='0.3.46'):
    data = {'chart.url': 'oci://example/chart', 'chart.version': chart, 'descriptor.path': f'{service}/descriptor.yaml',
            'descriptor.commit': '9f3c2ab', 'contract.version': contract}
    if validated:
        data['validated.version'] = validated
    return {'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': f'cmp-service-{service}', 'namespace': 'krateo-system', 'resourceVersion': rv}, 'data': data}


def items(*cds):
    return {'items': list(cds)}


def ro(**kv):
    return {'data': kv}


def ns(*names):
    return {'items': [{'metadata': {'name': n}} for n in names]}


def main():
    docs = render()
    root = docs[('Flex', 'page-services')]
    ann = root['metadata']['annotations']
    check('nav group', ann['krateo.io/nav-group'], 'Administration')
    check('nav order', ann['krateo.io/nav-order'], '33')
    check('nav path', ann['krateo.io/nav-path'], '/services')

    ra = docs[('RESTAction', 'services-list')]
    stages = {s['name']: s for s in ra['spec']['api']}
    check('registered services are the labelled CompositionDefinitions', stages['services']['path'],
          '/apis/core.krateo.io/v1alpha1/compositiondefinitions?labelSelector=krateo.io%2Fcmp-service')
    check('records are read as the caller', any('endpointRef' in s for s in stages.values()), False)
    check('records are one GET per service, by name', jq(stages['records']['dependsOn']['iterator'].replace('\n', ' '),
          {'services': [{'service': 'openstack', 'served': '0.3.46'}, {'service': 'Bad_Name', 'served': 'x'}]}),
          [{'g': '', 'v': 'v1', 'ns': 'krateo-system', 'pl': 'configmaps', 'nm': 'cmp-service-openstack'}])

    passed = ro(**{'openstack.stage': 'all', 'openstack.last-test': 'Passed;run1;2026-11-12T09:41:00Z', 'openstack.tested-rv': '100'})

    # the one onboarded service, tested and fully rolled out
    a = answer(docs, items(cd('openstack')), rec('openstack'), passed, ns('krateo-system'))
    check('one row', a['count'], 1)
    row = a['rows'][0]
    check('row service', (row['service'], row['chartVersion'], row['contractVersion'], row['behind']), ('openstack', '0.3.46', 'v1', ''))
    check('row test', row['test'], {'label': 'Passed', 'color': 'green', 'at': '2026-11-12T09:41:00Z'})
    check('row stage', row['stage'], {'label': 'Stage 3 · All tenants', 'color': 'green'})
    check('not failed', (a['failed'], a['denied'], a['mayOnboard']), (False, False, True))

    # failed test, stage 2 with three tenants
    failed = ro(**{'openstack.stage': 'selected', 'openstack.tenants': 'a,b,c', 'openstack.last-test': 'Failed;run2;2026-12-01T16:20:00Z', 'openstack.tested-rv': '100'})
    row = answer(docs, items(cd('openstack')), rec('openstack'), failed, ns('x'))['rows'][0]
    check('failed test', (row['test']['label'], row['test']['color']), ('Failed', 'red'))
    check('stage 2', (row['stage']['label'], row['stage']['color']), ('Stage 2 · 3 tenants', 'blue'))
    one = ro(**{'openstack.stage': 'selected', 'openstack.tenants': 'a'})
    check('stage 2, one tenant', answer(docs, items(cd('openstack')), rec('openstack'), one, ns('x'))['rows'][0]['stage']['label'], 'Stage 2 · 1 tenant')

    # a record changed since the run: the old result is not the new version's
    row = answer(docs, items(cd('openstack')), rec('openstack', rv='101', validated='0.3.47'), passed, ns('x'))['rows'][0]
    check('stale test', (row['test']['label'], row['test']['color']), ('Not tested for 0.3.47', 'orange'))
    check('behind', row['behind'], '0.3.47 validated, not rolled out')

    # no rollout entry: never tested, stage 1; and no rollout ConfigMap at all (404 is normal)
    row = answer(docs, items(cd('openstack')), rec('openstack'), ro(), ns('x'))['rows'][0]
    check('no entry', (row['test']['label'], row['stage']['label']), ('Never tested', 'Stage 1 · Admins only'))
    row = answer(docs, items(cd('openstack')), rec('openstack'), None, ns('x'),
                 {'rolloutError': [{'kind': 'Status', 'code': 404, 'message': 'configmaps "service-rollout" not found'}]})['rows'][0]
    check('404 rollout', (row['test']['label'], row['stage']['label']), ('Never tested', 'Stage 1 · Admins only'))

    # a rollout read that failed: a dash, never an invented state
    row = answer(docs, items(cd('openstack')), rec('openstack'), None, ns('x'),
                 {'rolloutError': [{'kind': 'Status', 'code': 500, 'message': 'boom'}]})['rows'][0]
    check('unread rollout', (row['test']['label'], row['stage']['label']), ('—', '—'))

    # garbage in last-test is "never tested", never a crash
    row = answer(docs, items(cd('openstack')), rec('openstack'), ro(**{'openstack.last-test': 'garbage'}), ns('x'))['rows'][0]
    check('junk entry', row['test']['label'], 'Never tested')

    # records match by their OWN name, whatever shape the stage left: none, one, many in any order
    two = items(cd('zed'), cd('alpha', '1.0.0'))
    a = answer(docs, two, 'UNSET', ro(), ns('x'))
    check('no records: dash contract', [r['contractVersion'] for r in a['rows']], ['', ''])
    a = answer(docs, two, rec('zed', contract='v2'), ro(), ns('x'))
    check('one record, matched by name', {r['service']: r['contractVersion'] for r in a['rows']}, {'alpha': '', 'zed': 'v2'})
    a = answer(docs, two, [rec('zed', contract='v2'), rec('alpha', contract='v1')], ro(), ns('x'))
    check('many records, any order', {r['service']: r['contractVersion'] for r in a['rows']}, {'alpha': 'v1', 'zed': 'v2'})
    check('sorted', [r['service'] for r in a['rows']], ['alpha', 'zed'])

    # a failed read is never an empty list
    for code, denied in ((500, False), (403, True)):
        a = answer(docs, None, 'UNSET', None, ns('x'), {'servicesError': [{'kind': 'Status', 'code': code, 'message': 'x'}]})
        check(f'failed {code}', (a['failed'], a['denied'], a['count']), (True, denied, 0))
    items_root = tpl(root, a, 'items')
    check('failed shows the sentence, not the list', [i['resourceRefId'] for i in items_root], ['services-page-header', 'services-unavailable'])
    alert = docs[('Alert', 'services-unavailable-alert')]
    check('denied words', 'not allowed' in tpl(alert, a, 'description'), True)
    a500 = answer(docs, None, 'UNSET', None, ns('x'), {'servicesError': ['boom']})
    check('failed words', tpl(alert, a500, 'description'), 'The request to the cluster failed. Nothing was changed.')
    check('retry reads the list again', docs[('Button', 'services-retry')]['spec']['resourcesRefs']['items'][0]['name'], 'services-list')

    # empty list
    a = answer(docs, items(), 'UNSET', ro(), ns('x'))
    check('empty count', a['count'], 0)
    card = docs[('Card', 'services-list-card')]
    check('empty shows the sentence', [i['resourceRefId'] for i in tpl(card, a, 'items')], ['services-empty'])
    check('empty extra', tpl(card, a, 'extra'), '0 services')
    check('one service extra', tpl(card, answer(docs, items(cd('a')), 'UNSET', ro(), ns('x')), 'extra'), '1 service')

    # the permission to onboard
    header_btn = docs[('Button', 'onboard-service')]
    admin = answer(docs, items(cd('a')), 'UNSET', ro(), ns('krateo-system'))
    check('admin: enabled', tpl(header_btn, admin, 'disabled'), False)
    check('admin: no note', [i['resourceRefId'] for i in tpl(root, admin, 'items')], ['services-page-header', 'services-list-card'])
    viewer = answer(docs, items(cd('a')), 'UNSET', ro(), ns())
    check('viewer: disabled', tpl(header_btn, viewer, 'disabled'), True)
    check('viewer: reason', tpl(header_btn, viewer, 'tooltip'), 'Only platform admins can onboard services.')
    check('viewer: note drawn', [i['resourceRefId'] for i in tpl(root, viewer, 'items')], ['services-page-header', 'services-readonly', 'services-list-card'])
    unknown = answer(docs, items(cd('a')), 'UNSET', ro(), None, {'onboardNsError': [{'code': 500, 'message': 'x'}]})
    check('unknown permission: still offered', (tpl(header_btn, unknown, 'disabled'), unknown['mayOnboard']), (False, True))
    check('unknown permission: no note', 'services-readonly' in [i['resourceRefId'] for i in tpl(root, unknown, 'items')], False)

    # the table cells: the time is its own column, in the browser's zone
    table = docs[('Table', 'services-table')]
    cells = tpl(table, answer(docs, items(cd('openstack')), rec('openstack', rv='100', validated='0.3.47'), passed, ns('x')), 'dataSource')
    check('one table row', len(cells), 1)
    by = {c['valueKey']: c for c in cells[0]}
    check('service cell', (by['service']['stringValue'], by['service']['secondaryText']), ('openstack', 'openstack'))
    check('version cell', (by['chartVersion']['stringValue'], by['chartVersion']['secondaryText']), ('0.3.46', '0.3.47 validated, not rolled out'))
    check('test cell', (by['test']['kind'], by['test']['stringValue'], by['test']['color']), ('tag', 'Passed', 'green'))
    check('tested cell', (by['tested']['stringValue'], by['tested']['format']), ('2026-11-12T09:41:00Z', 'moment'))
    check('stage cell', (by['stage']['kind'], by['stage']['stringValue'], by['stage']['color']), ('tag', 'Stage 3 · All tenants', 'green'))
    check('column keys', [c['valueKey'] for c in table['spec']['widgetData']['columns']], ['service', 'chartVersion', 'contractVersion', 'test', 'tested', 'stage'])

    for f in failures:
        print('FAIL', f)
    print(f'test-services-root: {len(failures)} failure(s)')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
