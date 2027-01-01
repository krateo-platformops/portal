#!/usr/bin/env python3
"""The composition detail page when the composition is gone or unreadable (portal#577), over the chart's own jq.

composition-detail lists CompositionDefinitions and then each composition kind, both with
continueOnError, so a deleted composition and one the caller may not read used to arrive as the same
empty object and the page drew every widget on its default ("composition", "Unknown", "created ?",
live Edit values and Refresh). The RESTAction now keeps each read's errors (errorKey, a LIST per stage)
and says which case it is:

  gone        a name and namespace were asked for, nothing matched, both reads succeeded;
  unreadable  the same, but a read failed (any status, a 403 among them): existence is not known;
  neither     a match (whatever other reads failed), or no name/namespace asked for.

The widgets only show that. This runs the RESTAction's real final filter over the three cases and then
the header, the page root, and the paragraph over each, with the present composition
unchanged.

CHART_DIR overrides the chart (the failing control runs the same cases over origin/main's).
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
CHART = os.environ.get('CHART_DIR', os.path.join(REPO, 'helm', 'compositions-page'))
JQ = os.environ.get('JQ', 'jq')


import os, sys  # noqa: E401,E402
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _liveparts import as_read  # noqa: E402

def render(*sets):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read().replace('CHART_VERSION', '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy, '--set', 'namespace=krateo-composition'] + [a for v in sets for a in ('--set', v)],
                              capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def named_any(docs, name):
    return next(d for d in docs if d.get('metadata', {}).get('name') == name)


def jq(program, data):
    if program is None:          # the chart has no such template: a failed check, not a crash
        return '<no template>'
    data = as_read(data)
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


MISSING = []


def named(docs, kind, name):
    for d in docs:
        if d.get('kind') == kind and d.get('metadata', {}).get('name') == name:
            return d
    MISSING.append(f'the chart renders no {kind} {name}')
    return {'spec': {'widgetData': {'items': []}, 'resourcesRefs': {'items': []}}}


def unwrap(expr):
    return expr.strip().removeprefix('${').removesuffix('}').strip()


def template(doc, path):
    exprs = [t['expression'] for t in doc['spec'].get('widgetDataTemplate', []) if t['forPath'] == path]
    return unwrap(exprs[-1]) if exprs else None


FORBIDDEN = {'message': 'namespaces is forbidden: User "tenant" cannot list resource "namespaces"', 'code': 403}


def plain(tags):
    """The tags without their catalog keys: the cases above are about the words and colours; the keys have their own cases."""
    return [{k: v for k, v in t.items() if k not in ('labelKey', 'labelParams')} for t in tags]


def main():
    docs = render()
    ra = named(docs, 'RESTAction', 'composition-detail')['spec']
    program = ra['filter']
    cra = named(docs, 'RESTAction', 'composition-detail-catalog')
    cprog = cra['spec']['filter']
    steps = {s['name']: s for s in ra['api']}
    failures = []

    def check(label, got, want):
        if got != want:
            failures.append(f'{label}: got {got!r}, want {want!r}')

    live = {'kind': 'K', 'apiVersion': 'composition.krateo.io/v1', 'metadata': {'name': 'demo-1125', 'namespace': 'tenant-bob',
            'creationTimestamp': '2026-11-01T10:00:00Z'}, 'status': {'conditions': [{'type': 'Ready', 'status': 'True', 'reason': 'Available'}]}}
    crds = [{'plural': 'ks', 'version': 'v1', 'kind': 'K', 'group': 'composition.krateo.io', 'cdName': 'bp', 'cdNamespace': 'krateo-system'}]

    def resolve(found=(), errors=None, name='demo-1125', namespace='tenant-bob', kinds=None, may='yes'):
        # may: what the `mayGet` access stage answered for the one kind: yes, no, or None (no answer)
        data = {'crds': crds if kinds is None else kinds, 'found': list(found), **(errors or {})}
        if may is not None:
            data['mayGet'] = [{'verb': 'list', 'group': 'composition.krateo.io', 'resource': 'ks', 'namespace': 'tenant-bob', 'allowed': may == 'yes'}]
        if name is not None:
            data['name'] = name
        if namespace is not None:
            data['namespace'] = namespace
        return jq(program, data)

    cases = {
        'deleted': resolve(),
        'unreadable: the found read was refused': resolve(errors={'foundError': [FORBIDDEN]}, may='no'),
        'not known: a read failed although the access says yes': resolve(errors={'foundError': [FORBIDDEN]}),
        'not known: the definitions read failed': resolve(errors={'crdsError': ['boom']}),
        'not known: no kind was searched (empty crds)': resolve(kinds=[], may=None),
        'a caller with no rights and an empty list is NOT gone': resolve(may='no'),
        'not known: no answer from the access stage': resolve(may=None),
        'present': resolve([live]),
        'present although another kind failed': resolve([live], errors={'foundError': [FORBIDDEN]}),
        'no name or namespace asked for (the Phase-1 walk)': resolve(name=None, namespace=None),
        'a name but no namespace': resolve(namespace=None),
        'empty error lists are not errors': resolve(errors={'crdsError': [], 'foundError': []}),
        'not known: the by-name read of a shared composition failed (it must not read as "no longer exists")': resolve(errors={'foundSharedError': [{'kind': 'Status', 'code': 500, 'message': 'etcd timed out'}]}),
        'present although the by-name read failed': resolve([live], errors={'foundSharedError': ['boom']}),
        'an empty by-name error list is not an error': resolve(errors={'foundSharedError': []}),
    }
    want = {'deleted': (True, False, False), 'unreadable: the found read was refused': (False, True, False),
            'not known: a read failed although the access says yes': (False, False, False),
            'not known: the definitions read failed': (False, False, False), 'not known: no kind was searched (empty crds)': (False, False, True),
            'a caller with no rights and an empty list is NOT gone': (False, True, False), 'not known: no answer from the access stage': (False, False, True),
            'present': (False, False, False),
            'present although another kind failed': (False, False, False),
            'no name or namespace asked for (the Phase-1 walk)': (False, False, False), 'a name but no namespace': (False, False, False),
            'empty error lists are not errors': (True, False, False),
            'not known: the by-name read of a shared composition failed (it must not read as "no longer exists")': (False, False, False),
            'present although the by-name read failed': (False, False, False), 'an empty by-name error list is not an error': (True, False, False)}
    for label, out in cases.items():
        check(f'RA flags, {label}', (out.get('gone'), out.get('unreadable'), out.get('notKnown')), want[label])

    # A bare address (no ?apiVersion and ?kind) whose nothing-found came with a failed read says it COULD NOT BE CHECKED (test-composition-share-address.py): not "doesn't exist".
    for label in ('not known: a read failed although the access says yes', 'not known: the definitions read failed',
                  'not known: the by-name read of a shared composition failed (it must not read as "no longer exists")'):
        check(f'RA notChecked, {label}', cases[label].get('notChecked'), True)
    check('RA notChecked, deleted is not', cases['deleted'].get('notChecked'), False)

    # The errors are kept, as lists, on the two reads.
    check('crds keeps its errors', steps['crds'].get('errorKey'), 'crdsError')
    check('found keeps its errors', steps['found'].get('errorKey'), 'foundError')

    deleted, refused, present = cases['deleted'], cases['unreadable: the found read was refused'], cases['present']

    # The header.
    header = named(docs, 'PageHeader', 'composition-detail-page-header')
    for label, out, tag in (('deleted', deleted, 'Not found'), ('refused', refused, 'Not readable')):
        check(f'{label}: title is the name from the link', jq(template(header, 'title'), out), 'demo-1125')
        check(f'{label}: one grey tag', plain(jq(template(header, 'tags'), out)), [{'label': tag, 'color': 'gray'}])
        check(f'{label}: no actions', jq(template(header, 'items'), out), [])
    check('present: title', jq(template(header, 'title'), present), 'demo-1125')
    check('no computed subtitle text: the line is the catalog key, the literal beside it empty', (header['spec']['widgetData'].get('subtitle'),
          [t['forPath'] for t in header['spec']['widgetDataTemplate'] if t['forPath'] == 'subtitle']), ('', []))
    meta_items = jq(template(named(docs, 'Descriptions', 'descriptions-composition-detail-details'), 'items'), present)
    check('present: the Details card carries Kind and Created (moment)',
          [(i['label'], i.get('format')) for i in meta_items if i['label'] in ('Kind', 'Created')], [('Kind', None), ('Created', 'moment')])
    check('present: tags', plain(jq(template(header, 'tags'), present)), [{'label': 'Ready', 'color': 'green'}])
    check('present: the actions stay', jq(template(header, 'items'), present), [{'resourceRefId': 'composition-detail-actions'}])
    walk = cases['no name or namespace asked for (the Phase-1 walk)']
    check('no extras: the title stays the old word', jq(template(header, 'title'), walk), 'composition')
    check('every pill word carries its catalog key, and Created by its name as a parameter',
          ([t.get('labelKey') for t in jq(template(header, 'tags'), present)], [(t.get('labelKey'), t.get('labelParams')) for t in jq(template(header, 'tags'), dict(present, detail=dict(present['detail'], metadata=dict(present['detail'].get('metadata', {}), labels={'krateo.io/created-by': 'autopilot'}))))]),
          (['app.shared.composition-state.healthy'], [('app.shared.composition-state.healthy', None), ('app.compositions.pill.created-by', {'name': 'autopilot'})]))
    check('no extras: the tag stays Unknown', plain(jq(template(header, 'tags'), walk)), [{'label': 'Unknown', 'color': 'gray'}])
    check('no extras: the actions stay', jq(template(header, 'items'), walk), [{'resourceRefId': 'composition-detail-actions'}])

    # The page root.
    page = named(docs, 'Flex', 'page-composition-detail')
    items = lambda out: [i['resourceRefId'] for i in jq(template(page, 'items'), out)]
    declared = {r['id'] for r in page['spec']['resourcesRefs']['items']}
    for label, out in (('deleted', deleted), ('refused', refused)):
        check(f'{label}: the page is the header and the one-line card', items(out), ['composition-detail-page-header', 'composition-detail-gone'])
    check('present: the page is as before', items(present),
          ['composition-detail-page-header', 'composition-detail-body'])
    check('every item the page can mount is declared', all(i in declared for o in (deleted, present) for i in items(o)), True)

    # The sentence: one static English literal, the catalog key computed (a chart may not compute the literal beside a key).
    para = named(docs, 'Paragraph', 'composition-detail-gone')
    sentence = template(para, 'textKey')
    check('the sentence is one static literal, with no computed text', (para['spec']['widgetData'].get('text'), template(para, 'text')),
          ('This composition doesn’t exist, or you can’t read it with your access.', None))
    check('deleted sentence key', jq(sentence, deleted), 'app.compositions.detail.gone')
    check('refused sentence key', jq(sentence, refused), 'app.compositions.detail.refused')
    card = named(docs, 'Card', 'card-composition-detail-gone')
    check('the card holds the sentence only: the breadcrumb is the one way back (rule P1)',
          [i['resourceRefId'] for i in card['spec']['widgetData']['items']], ['paragraph-composition-detail-gone'])
    check('the gone card may also mount the list of kinds (a choice), the Retry (could not be checked) and the button that opens the one match, and nothing else',
          [r['resource'] for r in card['spec']['resourcesRefs']['items']], ['paragraphs', 'paragraphs', 'listies', 'buttons', 'buttons'])
    check('the only Button named for the gone page is the Retry', [d['metadata']['name'] for d in docs
                                                             if d.get('kind') == 'Button' and 'gone' in d['metadata']['name']], ['composition-detail-gone-retry'])
    mount = template(card, 'items')
    check('the card mounts no Button and no list for gone, unreadable or notKnown',
          [jq(mount, x) for x in (deleted, refused)], [[{'resourceRefId': 'paragraph-composition-detail-gone'}]] * 2)

    # WHERE IT RUNS (remote-deploy frame 11). The cluster is the blueprint's targetRef, read in the CD's
    # namespace; only a Down cluster changes the page: the pill reads Unknown, one warning Alert appears
    # with frame 11's words and no time, and the Metadata card names the cluster.
    def on(cds, targets, found=(live,), cdlist=()):
        data = {'crds': cds, 'targets': targets, 'found': list(found), 'name': 'demo-1125', 'namespace': 'tenant-bob', 'cds': list(cdlist)}
        return jq(program, data)

    def labelled(cd='bp', ns='krateo-system'):
        return dict(live, metadata=dict(live['metadata'], labels={'krateo.io/composition-definition-name': cd,
                                                                  'krateo.io/composition-definition-namespace': ns}))

    base = dict(crds[0])
    hub = on([dict(base, target='')], [], [labelled()])
    healthy = on([dict(base, target='prod-eu')], [{'name': 'prod-eu', 'ns': 'krateo-system', 'conn': 'Healthy'}], [labelled()])
    down = on([dict(base, target='prod-us')], [{'name': 'prod-us', 'ns': 'krateo-system', 'conn': 'Down'},
                                               {'name': 'prod-us', 'ns': 'elsewhere', 'conn': 'Healthy'}], [labelled()])
    unlisted = on([dict(base, target='edge')], [], [labelled()])
    nocd = on([], [], [labelled()])
    check('cluster: the hub', hub['cluster'], {'name': 'This platform', 'hub': True, 'conn': '', 'down': False, 'href': '', 'openable': False})
    check('cluster: Healthy', healthy['cluster'], {'name': 'prod-eu', 'hub': False, 'conn': 'Healthy', 'down': False, 'href': '/clusters/krateo-system/prod-eu', 'openable': True})
    check('cluster: Down, from the target in the CD namespace', down['cluster'], {'name': 'prod-us', 'hub': False, 'conn': 'Down', 'down': True, 'href': '/clusters/krateo-system/prod-us', 'openable': True})
    check('cluster: no readable CD, no cluster (never the hub)', nocd['cluster'], {'name': '', 'hub': False, 'conn': '', 'down': False, 'href': '', 'openable': False})
    check('cluster: the annotation is never read, so the stages carry none',
          'krateo.io/target' in json.dumps(ra['api']), False)
    check('cluster: no Secret is read', ('secrets' in json.dumps(ra['api']).lower(), 'kubeconfig' in json.dumps(ra['api']).lower()), (False, False))
    tstep = steps['targets']
    check('cluster: targets is a caller read, per namespace, that degrades',
          (tstep['userAccessFilter']['resource'], tstep['userAccessFilter']['namespaceFrom'], tstep.get('continueOnError'), tstep.get('errorKey')),
          ('kubernetestargets', '.metadata.namespace', True, 'targetsError'))
    check('cluster: the crds stage carries the targetRef name', 'spec.deploy.targetRef.name' in steps['crds']['filter'], True)
    for label, out, tag in (('hub', hub, 'Ready'), ('Healthy', healthy, 'Ready')):
        check(f'cluster {label}: the pill is the conditions\'', plain(jq(template(header, 'tags'), out)), [{'label': tag, 'color': 'green'}])
    check('cluster Down: the pill is Unknown, gray', plain(jq(template(header, 'tags'), down)), [{'label': 'Unknown', 'color': 'gray'}])
    check('cluster: the page draws the warning only when Down',
          [items(o) for o in (hub, healthy, down)],
          [['composition-detail-page-header', 'composition-detail-body'],
           ['composition-detail-page-header', 'composition-detail-body'],
           ['composition-detail-page-header', 'composition-detail-cluster-down', 'composition-detail-body']])
    check('cluster: the warning is declared by the page', 'composition-detail-cluster-down' in declared, True)
    alert = named(docs, 'Alert', 'composition-detail-cluster-down')
    check('cluster: the Alert is a warning with frame 11\'s words, no time',
          (alert['spec']['widgetData']['type'], down['placement']['title'], down['placement']['text']),
          ('warning', 'prod-us is unreachable', 'This status was copied from the cluster before it went down and may be out of date.'))
    check('cluster: the warning shows no number', any(ch.isdigit() for ch in alert['spec']['widgetData']['description']), False)
    meta = template(named(docs, 'Descriptions', 'descriptions-composition-detail-built-from'), 'items')
    cluster_row = lambda out: [i['value'] for i in jq(meta, out) if i['label'] == 'Cluster']
    check('cluster: the Metadata row, per case',
          [cluster_row(o) for o in (hub, healthy, down, nocd)],
          [['This platform'], ['prod-eu · Healthy'], ['prod-us · Down'], []])
    # The Cluster value is catalog text on the hub ("This platform" read English in Italian); a remote cluster's own name is data and carries no key.
    cvk = lambda out: [i.get('valueKey', '') for i in jq(meta, out) if i['label'] == 'Cluster']
    check('cluster: the hub\'s "This platform" and a named cluster\'s "<name> · <state>" have a catalog key (the state through a parameter, test-composition-remote-status pins the parameters); none without a cluster', [cvk(o) for o in (hub, healthy, down, nocd)], [['app.compositions.cluster.this-platform'], ['app.compositions.cluster.named-state'], ['app.compositions.cluster.named-state'], []])
    # Events: the two empty sentences are catalog text, not English in every language.
    evp = template(named(docs, 'Listy', 'list-composition-detail-events'), 'dataSource')
    ev = lambda cid: jq(evp, {'list': [], 'compositionId': cid})[0]
    check('events: the empty list says "none", with its catalog key and English', (ev('abc')['titleKey'], ev('abc')['title']), ('app.compositions.events.none', 'No events recorded for this composition'))
    # a composition that cannot be matched to its events says so in a Paragraph (one row of the list is one line and cut the sentence), whole, with its key
    nc = named(docs, 'Paragraph', 'composition-detail-events-not-correlated')['spec']['widgetData']
    check('events: not matched is a Paragraph with the sentence and its catalog key', (nc['textKey'], nc['text']), ('app.compositions.events.not-available', 'Events can’t be matched to this composition.'))
    evcard = named(docs, 'Card', 'card-composition-detail-events')
    evitems = lambda out: [i['resourceRefId'] for i in jq(template(evcard, 'items'), out)]
    check('events: the card shows the Paragraph when there are no events and no composition-id, the list otherwise',
          (evitems({'list': [], 'compositionId': ''}), evitems({'list': [], 'compositionId': 'abc'}), evitems({'list': [{'reason': 'x'}], 'compositionId': 'abc'})),
          (['composition-detail-events-not-correlated', 'composition-detail-ask'], ['list-composition-detail-events'], ['list-composition-detail-events']))
    # Phone width: the last column of the values table is "Default", not "Blueprint default", which was cut off at the edge at 390 px.
    cols = named(docs, 'Table', 'table-composition-detail-values')['spec']['widgetData']['columns']
    check('values table: the last column header is short and keyed', (cols[-1]['title'], cols[-1]['titleKey']), ('Default', 'app.compositions.values.column-default-short'))
    actions = named(docs, 'Dropdown', 'composition-detail-more')
    acts = lambda out: [i['resourceRefId'] for i in jq(template(actions, 'items'), out)]
    check('cluster: View cluster is in the ⋯ menu for a remote cluster only',
          [('composition-detail-cluster' in acts(o)) for o in (hub, healthy, down, nocd)], [False, True, True, False])
    # DET-1: the blueprint is a link only for a caller whose own read of the definitions lists it (`cds`); else plain text, and no menu entry.
    open_bp = on([dict(base, target='prod-us')], [{'name': 'prod-us', 'ns': 'krateo-system', 'conn': 'Down'}], [labelled()], [{'name': 'bp', 'ns': 'krateo-system', 'target': 'prod-us'}])
    check('blueprint: openable only when the caller lists the definition', (down['blueprintOpenable'], open_bp['blueprintOpenable']), (False, True))
    check('blueprint: a caller who cannot list it has no menu entry', 'composition-detail-blueprint' in acts(down), False)
    meta = template(named(docs, 'Descriptions', 'descriptions-composition-detail-built-from'), 'items')
    rowof = lambda out, label: next((r for r in jq(meta, out) if r['label'] == label), {})
    check('blueprint: the Metadata row is a link for the one who can open it, plain text for the one who cannot',
          ('href' in rowof(open_bp, 'Blueprint'), rowof(open_bp, 'Blueprint').get('href'), 'href' in rowof(down, 'Blueprint')), (True, '/blueprints/krateo-system/bp', False))
    check('cluster: the Metadata row is a link when the caller lists the target, plain text when not',
          ('href' in rowof(open_bp, 'Cluster'), 'href' in rowof(unlisted, 'Cluster'), 'href' in rowof(hub, 'Cluster')), (True, False, False))
    # DET-2: the upgrade signal, as core-provider decides it (MigrationApproved): the DEFINITION serves a version (the part after the slash of status.apiVersion,
    # "v0-1-10", not the chart version "0.1.10"); a composition is behind when its krateo.io/composition-version label names another one; the approval is the
    # definition's krateo.io/upgrade-to-version with the SERVED version, and is offered only when the definition has settled and is Ready.
    def with_version(v, label='v0-1-9'):
        obj = labelled()
        return dict(obj, metadata=dict(obj['metadata'], labels=dict(obj['metadata'].get('labels') or {}, **({'krateo.io/composition-version': label} if label else {}))), status=dict(obj.get('status') or {}, helmChartVersion=v))
    def cdrec(target='0.1.10', policy='Manual', to='', served='v0-1-10', generation=3, observed=3, ready=True):
        return [{'name': 'bp', 'ns': 'krateo-system', 'target': '', 'chartVersion': target, 'policy': policy, 'upgradeTo': to, 'served': served,
                 'generation': generation, 'observedGeneration': observed, 'ready': ready, 'resourceVersion': '77'}]
    up = lambda inst='0.1.9', cds_=None, label='v0-1-9', fleet=None: jq(program, dict({'crds': [dict(base, target='')], 'targets': [], 'found': [with_version(inst, label)], 'name': 'demo-1125', 'namespace': 'tenant-bob',
                                                                                    'cds': cdrec() if cds_ is None else cds_}, **({'fleet': fleet} if fleet is not None else {})))['upgrade']  # noqa: E731
    u = up()
    check('upgrade: behind because the composition carries another version label than the one served', (u['behind'], u['served'], u['target'], u['policy'], u['installed']), (True, 'v0-1-10', '0.1.10', 'Manual', '0.1.9'))
    check('upgrade: the label equal to the served version is not behind (whatever the chart versions say)', (up(label='v0-1-10')['behind'], up('0.1.9', label='v0-1-10')['behind']), (False, False))
    check('upgrade: no label and no fleet is not behind (nothing says another version is out there)', up(label='')['behind'], False)
    check('upgrade: no served version (status.apiVersion absent) is not behind, and says unknown', (up(cds_=cdrec(served=''))['behind'], up(cds_=cdrec(served=''))['definition']), (False, 'unknown'))
    check('upgrade: another composition of the blueprint on another version makes it behind, and counts', (up(label='v0-1-10', fleet={'count': 3, 'versions': ['v0-1-10', 'v0-1-9', 'v0-1-9']})['behind'], up(label='v0-1-10', fleet={'count': 3, 'versions': ['v0-1-10', 'v0-1-9', 'v0-1-9']})['moves']), (True, 2))
    fl = {'count': 4, 'versions': ['v0-1-10', 'v0-1-10', 'v0-1-9', 'v0-1-9']}
    check('upgrade: after the approval, how many of the listable compositions are on the served version', (up(fleet=fl)['total'], up(fleet=fl)['onNew'], up()['total']), (4, 2, 0))
    check('upgrade: the target is the definition', u['cd'], {'apiVersion': 'core.krateo.io/v1alpha1', 'resource': 'compositiondefinitions', 'name': 'bp', 'namespace': 'krateo-system'})
    check('upgrade: approved only when the annotation is the SERVED version; the chart version written by hand is NOT approval', (up(cds_=cdrec(to='v0-1-10'))['approved'], up(cds_=cdrec(to='0.1.10'))['approved'], up(cds_=cdrec(to='v0-1-9'))['approved'], u['approved']), (True, False, False, False))
    check('upgrade: the write carries the resourceVersion that was read', u['resourceVersion'], '77')
    check('upgrade: the definition is settled and Ready -> ready (the approval is offered)', u['definition'], 'ready')
    check('upgrade: a stale generation with Ready still True is preparing, not ready', up(cds_=cdrec(generation=4, observed=3))['definition'], 'preparing')
    check('upgrade: no observedGeneration at all is preparing', up(cds_=cdrec(observed=None))['definition'], 'preparing')
    check('upgrade: settled but Ready=False is a problem', up(cds_=cdrec(ready=False))['definition'], 'problem')
    check('upgrade: not settled and not Ready is still preparing', up(cds_=cdrec(generation=4, observed=3, ready=False))['definition'], 'preparing')
    # The guards: the access stage's answer (null when there is none) and the compositions that would move. An `access` stage answers a list, one entry per iterator element.
    def acc(allowed, ns='krateo-system', name='bp', verb='patch', group='core.krateo.io', resource='compositiondefinitions'):
        return [{'verb': verb, 'group': group, 'resource': resource, 'namespace': ns, 'name': name, 'allowed': allowed}]
    def guarded(access, fleet, error=None):
        o = labelled()
        data = {'crds': [dict(base, target='')], 'targets': [], 'found': [dict(o, status={'helmChartVersion': '0.1.9'})], 'name': 'demo-1125', 'namespace': 'tenant-bob', 'cds': cdrec()}
        if access is not None:
            data['mayApprove'] = access
        if error is not None:
            data['mayApproveError'] = error
        if fleet is not None:
            data['fleet'] = fleet
        return jq(program, data)['upgrade']
    check('guards: allowed, denied, an empty iterator (no entry), no result at all', [guarded(a, None)['mayApprove'] for a in (acc(True), acc(False), [], None)], [True, False, None, None])
    check('guards: a failed stage (an error entry and no result) is not evaluated, never denied', guarded(None, None, error=[{'message': 'evaluation failed', 'code': 500}])['mayApprove'], None)
    check('guards: a single object is read like a one-entry list', guarded(acc(False)[0], None)['mayApprove'], False)
    check('guards: how many move (the compositions that carry another version than the one served)', (guarded(None, {'count': 4, 'versions': ['v0-1-9'] * 4})['moves'], guarded(None, [{'count': 4, 'versions': ['v0-1-9'] * 4}])['moves'], guarded(None, None)['moves']), (4, 4, 0))
    # THE COUNTS NEED THE FLEET. A failed fleet read leaves no list; "N behind" and "N on the new version" are then unknown, not 0: fleetRead says so and the alert drops the counts.
    def fleetcase(fleet, error=None):
        o = labelled()
        data = {'crds': [dict(base, target='')], 'targets': [], 'found': [dict(o, status={'helmChartVersion': '0.1.9'})], 'name': 'demo-1125', 'namespace': 'tenant-bob', 'cds': cdrec()}
        if fleet is not None:
            data['fleet'] = fleet
        if error is not None:
            data['fleetError'] = error
        return jq(program, data)['upgrade']['fleetRead']
    check('fleet: read (a list, or none asked for) -> counts known; failed (an error entry, a refusal) -> unknown; an empty error list is not an error',
          (fleetcase({'count': 4, 'versions': ['v0-1-9'] * 4}), fleetcase(None), fleetcase(None, [{'kind': 'Status', 'code': 500, 'message': 'etcd timed out'}]), fleetcase(None, ['boom']), fleetcase(None, [])),
          (True, True, False, False, True))
    # The Marketplace entry: /marketplace/<chart> for a caller who may open the Marketplace (the access review's answer); plain text otherwise.
    def mk(access, chart='web-chart'):
        o = labelled()
        data = {'crds': [dict(base, target='')], 'targets': [], 'found': [o], 'name': 'demo-1125', 'namespace': 'tenant-bob',
                'cds': [{'name': 'bp', 'ns': 'krateo-system', 'target': '', 'chart': chart, 'chartVersion': '1', 'policy': '', 'upgradeTo': ''}]}
        if access is not None:
            data['mayMarketplace'] = access
        return jq(program, data)
    check('marketplace: a link only when the caller may open it and the chart is a repo name', [mk(a)['marketplace']['href'] for a in (acc(True), acc(False), [], None)] + [mk(acc(True), chart='')['marketplace']['href']],
          ['/marketplace/web-chart', '', '', '', ''])
    meta2 = template(named(docs, 'Descriptions', 'descriptions-composition-detail-built-from'), 'items')
    mrow = lambda a: next((r for r in jq(meta2, mk(a)) if r['label'] == 'Marketplace'), {})  # noqa: E731
    check('cluster: a target the caller cannot list is Unknown', unlisted['cluster']['conn'], 'Unknown')
    check('marketplace: the Metadata row is a link for the caller who can, plain text for the one who cannot', ('href' in mrow(acc(True)), 'href' in mrow(acc(False)), mrow(None).get('value')), (True, False, 'web-chart in the Marketplace'))
    stage = next(d for d in docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'composition-detail')['spec']['api']
    st = next(s for s in stage if s['name'] == 'mayMarketplace')
    check('marketplace: an access stage (no verb, path, payload or endpointRef, so the RESTAction is still stored and pushed) asking list on the marketplace pages\' namespace, for the caller',
          ({k: st.get(k) for k in ('verb', 'path', 'payload', 'endpointRef')}, st['access'], st.get('continueOnError'), st.get('errorKey')),
          ({'verb': None, 'path': None, 'payload': None, 'endpointRef': None}, {'verb': 'list', 'group': 'widgets.templates.krateo.io', 'resource': 'flexes', 'namespace': 'krateo-marketplace'}, True, 'mayMarketplaceError'))
    # marketplacePageNamespace: the default asks about krateo-marketplace (checked above), a set value asks about that namespace, and an EMPTY value leaves the stage out of
    # both RESTActions (an empty namespace would ask about every namespace); no answer is plain text, as for a stage that failed.
    for what, sets, want in (('set', ('marketplacePageNamespace=my-market',), 'my-market'), ('empty', ('marketplacePageNamespace=',), None)):
        docs2 = render(*sets)
        got = []
        for ra_name in ('composition-detail', 'composition-detail-catalog'):
            st2 = [x for x in named(docs2, 'RESTAction', ra_name)['spec']['api'] if x['name'] == 'mayMarketplace']
            got.append(st2[0]['access']['namespace'] if st2 else None)
        check(f'marketplace: marketplacePageNamespace {what}: the stage of both RESTActions asks about {want!r}' if want else 'marketplace: an EMPTY marketplacePageNamespace leaves the mayMarketplace stage out of both RESTActions', got, [want, want])
    ap = next(s for s in stage if s['name'] == 'mayApprove')
    check('approve: an access stage asking patch on the CompositionDefinition the labels name, by name, one check, none when no definition is named',
          ({k: ap.get(k) for k in ('verb', 'path', 'payload', 'endpointRef')}, ap['access'], ap.get('continueOnError'), ap.get('errorKey'), jq(ap['dependsOn']['iterator'], {'found': [labelled()]}), jq(ap['dependsOn']['iterator'], {'found': []})),
          ({'verb': None, 'path': None, 'payload': None, 'endpointRef': None}, {'verb': 'patch', 'group': 'core.krateo.io', 'resource': 'compositiondefinitions', 'namespace': '${ .namespace }', 'name': '${ .name }'}, True, 'mayApproveError', [{'name': 'bp', 'namespace': 'krateo-system'}], []))
    # THE "RAISE A SUPPORT REQUEST" ENTRY: left out when the cluster does not serve the ZendeskRequest kind, greyed with the reason only on an explicit no from the access
    # stage, usable on no answer. The link carries only the composition's name, namespace and kind.
    zr_ok = {'kind': 'APIResourceList', 'groupVersion': 'zendesk.ogen.krateo.io/v2', 'resources': [{'name': 'zendeskrequests', 'kind': 'ZendeskRequest', 'namespaced': True}]}

    def sp(access, kind=zr_ok, kind_err=None, page=None, page_err=None):
        o = labelled()
        data = {'crds': [dict(base, target='')], 'targets': [], 'found': [o], 'name': 'demo-1125', 'namespace': 'tenant-bob', 'cds': cdrec()}
        if access is not None:
            data['maySupport'] = access
        if kind is not None:
            data['supportKind'] = kind
        if kind_err is not None:
            data['supportKindError'] = kind_err
        if page is not None:
            data['raisePage'] = page
        if page_err is not None:
            data['raisePageError'] = page_err
        return jq(program, data)
    gone404 = {'kind': 'Status', 'code': 404, 'reason': 'NotFound', 'message': 'the server could not find the requested resource'}
    check('support: served is false only when the kind is not there (a 404 either way, or a document without it); any other failure and no document are no answer',
          [sp(acc(True), kind=k, kind_err=e)['support']['served'] for k, e in
           ((zr_ok, None), (None, [gone404]), (None, ['404 page not found']), (None, [{'kind': 'Status', 'code': 500, 'message': 'etcd timed out'}]), (None, None), ({'kind': 'APIResourceList', 'resources': [{'kind': 'Other'}]}, None), ({'kind': 'APIResourceList', 'resources': []}, None))],
          [True, False, False, True, True, False, False])
    check('support: allowed, denied, an empty iterator, no result, a failed stage', [sp(a)['support']['allowed'] for a in (acc(True, ns='krateo-service-desk', name='page-request-new', verb='get', group='widgets.templates.krateo.io', resource='flexes'), acc(False), [], None)],
          [True, False, None, None])
    failed500 = [{'kind': 'Status', 'code': 500, 'message': 'etcd timed out'}]
    cases = [sp(a, page=pg, page_err=e)['support'] for a, pg, e in
             ((acc(True), True, None), (acc(True), False, None), (acc(True), None, [gone404]), (acc(False), False, None), (acc(True), None, failed500), (None, False, None), (acc(True), None, None))]
    check('support: the entry is left out only when the raise page is known not to exist (200, empty for who may open it, 404, refused, 500, review unanswered, no read)',
          ([c['served'] for c in cases], cases[3]['allowed']), ([True, False, False, True, True, True, True], False))
    rp = steps['raisePage']
    check('support: the raise page is read beside the other first reads (no dependsOn), refiltered, with its own errorKey',
          (rp['path'], rp['userAccessFilter']['resource'], 'dependsOn' in rp, rp.get('continueOnError'), rp.get('errorKey')),
          ('/apis/widgets.templates.krateo.io/v1beta1/namespaces/krateo-service-desk/flexes?fieldSelector=metadata.name%3Dpage-request-new', 'flexes', False, True, 'raisePageError'))
    check('support: a failed access stage is no answer, never a refusal', sp(None)['support']['allowed'], None)
    hrefs = sp(acc(True))['supportHref']
    check('support: the link carries the name, namespace, apiVersion and kind, and nothing else', hrefs,
          '/service-desk/new?compositionName=demo-1125&compositionNamespace=tenant-bob&compositionApiVersion=composition.krateo.io%2Fv1&compositionKind=K')
    check('support: the link names the cluster only when it is not this platform (a plain name, for the description)',
          ('compositionCluster' in hub['supportHref'], healthy['supportHref'].endswith('&compositionKind=K&compositionCluster=prod-eu'), 'compositionCluster' in nocd['supportHref']), (False, True, False))
    btn = named(docs, 'Button', 'composition-detail-support')
    for label, access, dis, reason in [('allowed', acc(True), False, ''), ('refused', acc(False), True, 'app.compositions.detail.raise-request-denied'), ('no entry', [], False, ''), ('no answer', None, False, '')]:
        out = sp(access)
        check(f'support button ({label}): greyed with the reason only on an explicit no', (jq(template(btn, 'disabled'), out), jq(template(btn, 'disabledReasonKey'), out)), (dis, reason))
    check('support button: opens the link, labelled by its key, with the life-ring icon',
          (jq(template(btn, 'actions'), sp(acc(True))), btn['spec']['widgetData']['labelKey'], btn['spec']['widgetData']['label'], btn['spec']['widgetData']['icon']),
          ({'navigate': [{'id': 'support', 'type': 'navigate', 'path': hrefs}]}, 'app.compositions.detail.support-request', 'Raise a support request', 'fa-life-ring'))
    drop = named(docs, 'Dropdown', 'composition-detail-more')
    items = lambda o: [i['resourceRefId'] for i in jq(template(drop, 'items'), o)]  # noqa: E731
    check('support entry: between Pin and Pause when the kind is served; left out when it is not',
          (items(sp(acc(True))), items(sp(acc(True), kind=None, kind_err=[gone404]))),
          (['composition-detail-blueprint', 'composition-detail-pin', 'composition-detail-share', 'composition-detail-support', 'composition-detail-pause', 'composition-detail-delete'],
           ['composition-detail-blueprint', 'composition-detail-pin', 'composition-detail-share', 'composition-detail-pause', 'composition-detail-delete']))
    check('support entry: the dropdown can reach the button', 'composition-detail-support' in [r['id'] for r in drop['spec']['resourcesRefs']['items']], True)
    sk, ms = steps['supportKind'], steps['maySupport']
    check('support: discovery of the Zendesk group version (a GET, the caller\'s own, continueOnError) and an access stage for get on the Raise a request page\'s root',
          ((sk['verb'], sk['path'], sk.get('continueOnError'), sk.get('errorKey'), 'userAccessFilter' in sk, 'endpointRef' in sk),
           (ms['access'], ms.get('continueOnError'), ms.get('errorKey'), {k: ms.get(k) for k in ('verb', 'path', 'payload', 'endpointRef')})),
          (('GET', '/apis/zendesk.ogen.krateo.io/v2', True, 'supportKindError', False, False),
           ({'verb': 'get', 'group': 'widgets.templates.krateo.io', 'resource': 'flexes', 'namespace': 'krateo-service-desk', 'name': 'page-request-new'}, True, 'maySupportError', {'verb': None, 'path': None, 'payload': None, 'endpointRef': None})))
    zd = open(os.path.join(REPO, 'helm', 'service-desk-page', 'templates', '_zendesk.tpl'), encoding='utf-8').read()
    check('support: the apiVersion is the service-desk chart\'s (group + v2)', ('zendeskGroup" -}}zendesk.ogen.krateo.io{{' in zd, 'zendeskRequestAPIVersion" -}}{{ include "servicedesk.zendeskGroup" . }}/v2' in zd), (True, True))
    check('no stage of the RESTAction is a write (a non-GET stage keeps it from being stored): every stage is a GET or an access stage', [s['name'] for s in stage if 'access' not in s and s.get('verb') != 'GET'], [])
    # WHAT THE CHART CREATES: the annotation krateo.io/creates on the catalog entry of the version the composition runs, one "<count> <group>/<Kind>" per line.
    def creates(ann, entries=None, installed='1.0.0'):
        o = labelled()
        o = dict(o, status={'helmChartVersion': installed, 'managedChildrenCount': 4})
        cat = {'entries': {'web-chart': entries if entries is not None else [{'version': '1.0.0', 'annotations': ({'krateo.io/creates': ann} if ann is not None else {})}, {'version': '2.0.0', 'annotations': {'krateo.io/creates': '9 x/Never'}}]}}
        d = {'crds': [dict(base, target='')], 'targets': [], 'found': [o], 'name': 'demo-1125', 'namespace': 'tenant-bob', 'catalog': cat,
             'cds': [{'name': 'bp', 'ns': 'krateo-system', 'target': '', 'chart': 'web-chart', 'chartVersion': '2.0.0', 'policy': '', 'upgradeTo': ''}]}
        return jq(cprog, d)['creates']
    c = creates('1 apps/Deployment\n2 v1/Service\n1 sql.cnrm.cloud.google.com/SQLInstance')
    check('creates: parsed from the entry of the version it RUNS (not the newest), with the total and how many exist now',
          (c['known'], c['items'], c['total'], c['existing']), (True, [{'group': 'apps', 'kind': 'Deployment', 'count': 1}, {'group': 'v1', 'kind': 'Service', 'count': 2}, {'group': 'sql.cnrm.cloud.google.com', 'kind': 'SQLInstance', 'count': 1}], 4, 4))
    c = creates('1 apps/Deployment\n1 core/ConfigMap\n1 core/Service')
    check('creates: the core group is written `core` by the publisher (PUBLISHING.md rule 20) and is the group-less core kind here', [(i['group'], i['kind']) for i in c['items']], [('apps', 'Deployment'), ('', 'ConfigMap'), ('', 'Service')])
    check('creates: no annotation is "not known", never zero', (creates(None)['known'], creates(None)['total']), (False, 0))
    check('creates: a catalog that holds no such chart is not known', creates(None, entries=[])['known'], False)
    check('creates: a line that does not parse is counted, an absent annotation has none', (creates('1 apps/Deployment\nnonsense here\nx y/Z')['unreadable'], creates('1 apps/Deployment')['unreadable'], creates(None)['unreadable'], creates('nothing here')['known'], creates('nothing here')['unreadable']), (2, 0, 0, False, 1))
    check('creates: a line that does not parse is left out, never guessed', [(i['kind']) for i in creates('1 apps/Deployment\nnonsense here\nx y/Z')['items']], ['Deployment'])
    # WHAT THE BLUEPRINT SAYS ABOUT ITSELF (the Built from and Details cards): description and certification from the catalog entry of the version it RUNS, and the chart.
    def built(entries, installed='1.0.0', url='oci://registry.example/charts/web-chart', prog=None, **more):
        o = dict(labelled(), status={'helmChartVersion': installed})
        d = {'crds': [dict(base, target='')], 'targets': [], 'found': [o], 'name': 'demo-1125', 'namespace': 'tenant-bob', 'catalog': {'entries': {'web-chart': entries}},
             'cds': [{'name': 'bp', 'ns': 'krateo-system', 'target': '', 'chart': 'web-chart', 'chartUrl': url, 'chartVersion': '2.0.0', 'policy': '', 'upgradeTo': ''}]}
        d.update(more)
        return jq(prog or cprog, d)
    both = [{'version': '1.0.0', 'description': 'A web app', 'certified': 'true'}, {'version': '2.0.0', 'description': 'Newer', 'certified': 'false'}]
    b = built(both)['builtFrom']
    check('built from: the description and certification are those of the version it RUNS, not the newest', (b['description'], b['certified'], b['installed']), ('A web app', True, '1.0.0'))
    check('built from: an OCI chart is its address and the installed version', b['chart'], 'oci://registry.example/charts/web-chart:1.0.0')
    check('built from: certified is only the catalog\'s "true" (absent or false is not certified)', (built([{'version': '1.0.0'}])['builtFrom']['certified'], built([{'version': '1.0.0', 'certified': 'false'}])['builtFrom']['certified']), (False, False))
    check('built from: a registry chart is its address alone, a definition with no address its chart name',
          (built(both, url='https://charts.example/repo')['builtFrom']['chart'], built(both, url='')['builtFrom']['chart']), ('https://charts.example/repo', 'web-chart'))
    check('built from: an unreadable catalog says nothing (no description, not certified)', (built([])['builtFrom']['description'], built([])['builtFrom']['certified']), ('', False))
    # APPROVED HERE: the approval is compared with the digest of the version the composition RUNS; the record is the definition's
    HX, OX = 'a' * 64, 'b' * 64
    def appr(kind='https', runs='1.0.0', defv='1.0.0', pin='', read='', entry=HX, name='bp', **over):
        rd = {'approved.by': 'bob', 'approved.digest': 'sha256:' + HX, 'approved.version': '1.0.0', 'chart.version': '1.0.0', **over}
        row = {'name': 'bp', 'ns': 'krateo-system', 'target': '', 'chart': 'web-chart' if kind == 'https' else '', 'chartUrl': 'https://charts.example/repo' if kind == 'https' else 'oci://registry.example/charts/web-chart', 'pin': pin, 'readDigest': read, 'chartVersion': defv, 'policy': '', 'upgradeTo': ''}
        return built([{'version': '1.0.0', 'digest': entry}, {'version': '2.0.0', 'digest': OX}], installed=runs, cds=[row], records=[{'name': 'blueprint-record-' + name, 'data': rd}])['builtFrom']['approved']
    check('approved here: an https chart by the entry of the version it runs, an OCI chart by its pin or by the approved version', (appr(), appr('oci'), appr('oci', pin='sha256:' + HX), appr('oci', **{'chart.version': '2.0.0'})), (True,) * 4)
    check('approved here: it runs the approved version while the definition is already at a newer, pinned one', (appr(defv='2.0.0', pin='sha256:' + OX), appr('oci', defv='2.0.0', pin='sha256:' + OX)), (True, True))
    old = {'approved.version': '', 'chart.version': ''}
    check('approved here: a record that names no version is read by the digest it pins, as on the blueprint page; CONTROL another one',
          (appr('oci', **{**old, 'chart.digest': 'sha256:' + HX}), appr('oci', **{**old, 'chart.digest': 'sha256:' + OX}), appr('oci', **old)), (True, False, False))
    check('approved here: the digest that was read decides before the version (a moved tag), only for the version the definition names',
          (appr('oci', read='sha256:' + HX), appr('oci', read='sha256:' + OX), appr('oci', defv='2.0.0', read='sha256:' + OX)), (True, False, True))
    # the records stage itself: what the reading above gets from a real list
    rstage = next(x for x in cra['spec']['api'] if x['name'] == 'records')['filter']
    cm = lambda n, **d: {'metadata': {'name': n}, 'data': d}  # noqa: E731
    check('records stage: only onboarding records, reduced to the keys the reading looks at; a missing one is empty, an unset digest stays unset',
          jq(rstage, {'records': {'items': [cm('blueprint-record-bp', **{'approved.by': 'bob', 'approved.digest': 'x', 'chart.digest': 'x', 'chart.url': 'u'}), cm('other', a='b')]}}),
          [{'name': 'blueprint-record-bp', 'data': {'approved.by': 'bob', 'approved.digest': 'x', 'approved.version': '', 'chart.version': '', 'chart.digest': 'x'}}])
    check('CONTROL approved here: another version runs, another digest pinned, no approver, or the record of another blueprint',
          (appr(runs='2.0.0', defv='2.0.0'), appr('oci', runs='2.0.0', defv='2.0.0'), appr('oci', pin='sha256:' + OX), appr(entry=OX), appr(**{'approved.by': ''}), appr(name='other')), (False,) * 6)
    rows = lambda d, name: {r['label']: r for r in jq(template(named(docs, 'Descriptions', name), 'items'), d)}  # noqa: E731
    # HOW FAR BEHIND: listed versions newer than the one it runs, by number (10 is newer than 9); Latest only when versions are listed and none is newer.
    three = [{'version': '1.0.0'}, {'version': '1.9.0'}, {'version': '1.10.0'}]
    check('built from: behind counts the listed versions newer than the installed one, numerically', (built(three)['builtFrom']['behind'], built(three, installed='1.9.0')['builtFrom']['behind'], built(three, installed='1.10.0')['builtFrom']['behind']), (2, 1, 0))
    check('built from: latest only when something is listed and nothing is newer', (built(three, installed='1.10.0')['builtFrom']['latest'], built(three)['builtFrom']['latest'], built([], installed='1.0.0')['builtFrom']['latest'], built(three, installed='')['builtFrom']['latest']), (True, False, False, False))
    check('built from: no installed version or nothing listed is never behind', (built(three, installed='')['builtFrom']['behind'], built([])['builtFrom']['behind']), (0, 0))
    vrow = lambda **kw: rows(built(three, **kw), 'descriptions-composition-detail-built-from')['Version']  # noqa: E731
    check('Version row: behind says how many, with its catalog key and count', [(r.get('note'), r.get('noteKey'), r.get('noteParams')) for r in (vrow(), vrow(installed='1.9.0'))],
          [('2 versions behind', 'app.compositions.built-from.versions-behind', {'count': 2}), ('1 version behind', 'app.compositions.built-from.versions-behind', {'count': 1})])
    check('Version row: Latest at the newest', (vrow(installed='1.10.0').get('note'), vrow(installed='1.10.0').get('noteKey')), ('Latest', 'app.compositions.built-from.latest'))
    unknown = rows(built([]), 'descriptions-composition-detail-built-from')['Version']
    check('CONTROL Version row: nothing listed, no note (neither Latest nor behind is claimed)', ('note' in unknown, 'noteKey' in unknown), (False, False))
    bf = rows(built(both), 'descriptions-composition-detail-built-from')
    check('built from card: Blueprint with the catalog\'s description, Version, Certification (Krateo certified)', (bf['Blueprint']['note'], bf['Version']['value'], bf['Certification']['value']), ('A web app', '1.0.0', 'Krateo certified'))
    check('built from card: an uncertified blueprint has no Certification row (Community is not said here)', 'Certification' in rows(built([{'version': '1.0.0'}]), 'descriptions-composition-detail-built-from'), False)
    # A read that failed leaves the Cluster row (and a Blueprint row of an unlabelled composition) empty; an empty row is left out, so the card would look as if there were nothing to show. It says Not readable instead.
    def failed_rows(errs, with_cds=False):
        o = dict(labelled(), status={'helmChartVersion': '1.0.0'})
        d = {'crds': [], 'targets': [], 'found': [o], 'name': 'demo-1125', 'namespace': 'tenant-bob', 'cds': [], **errs}
        r = jq(cprog, d)
        return r['readFailed'], {x['label']: x for x in jq(template(named(docs, 'Descriptions', 'descriptions-composition-detail-built-from'), 'items'), r)}
    rf, fr = failed_rows({'cdsError': [{'message': 'timeout'}]})
    check('built from card: a failed read of the definitions says Not readable on the Cluster row (the one the definition feeds), with its catalog key', (rf, fr.get('Cluster', {}).get('value'), fr.get('Cluster', {}).get('valueKey')), (True, 'Not readable', 'app.compositions.pill.not-readable'))
    rf, fr = failed_rows({})
    check('CONTROL built from card: with no failed read the empty Cluster row stays left out (no invented text)', (rf, 'Cluster' in fr), (False, False))
    dt = rows(built(both, prog=program), 'descriptions-composition-detail-details')
    check('details card: the chart, the kind and when it was created', (dt['Chart']['value'], dt['Kind']['value'], dt['Created']['format']), ('oci://registry.example/charts/web-chart:1.0.0', 'K', 'moment'))
    check('details card: First ready is a row only once it happened', ('First ready' in dt, 'First ready' in rows(dict(built(both, prog=program), detail=dict(built(both, prog=program)['detail'], status={'firstReadyTime': '2026-12-03T10:19:00Z'})), 'descriptions-composition-detail-details')), (False, True))
    check('details card: no Created by row, and no Helm release or Written by row while the status carries neither', sorted(set(dt) & {'Created by', 'Helm release', 'Written by'}), [])
    wst = lambda status: rows(dict(built(both, prog=program), detail=dict(built(both, prog=program)['detail'], status=status)), 'descriptions-composition-detail-details')  # noqa: E731
    full = wst({'releaseName': 'demo-1125', 'writtenBy': {'name': 'composition-dynamic-controller', 'version': '2.13.135', 'commit': '0123456789abcdef'}})
    check('details card: Helm release is status.releaseName and Written by is status.writtenBy (name, version, short commit), with their keys',
          (full['Helm release']['value'], full['Helm release']['labelKey'], full['Written by']['value'], full['Written by']['labelKey']),
          ('demo-1125', 'app.compositions.details.helm-release', 'composition-dynamic-controller 2.13.135 · 0123456', 'app.compositions.details.written-by'))
    part = wst({'writtenBy': {'name': 'composition-dynamic-controller'}, 'releaseName': ''})
    check('details card: a stamp with only a name is the name, an empty release name is no row', (part['Written by']['value'], 'Helm release' in part), ('composition-dynamic-controller', False))
    check('details card: a label or annotation named like them is never read', sorted(set(rows(dict(built(both, prog=program), detail=dict(built(both, prog=program)['detail'], metadata={'labels': {'helmRelease': 'x', 'writtenBy': 'y'}, 'annotations': {'writtenBy': 'z'}})), 'descriptions-composition-detail-details')) & {'Helm release', 'Written by'}), [])
    # APPROVED HERE (the Built from card): approved.by set and approved.digest equal to the digest of the version that runs, in the record of its definition, from the records the caller could read; no guess otherwise.
    DG = 'sha256:' + 'a' * 8
    rec = lambda **kw: [{'name': 'blueprint-record-bp', 'data': dict({'chart.digest': DG, 'chart.by': 'alice', 'validated.digest': DG, 'approved.by': 'bob', 'approved.digest': DG}, **kw)}]  # noqa: E731
    ro = {'web-chart.last-test': 'Passed 2026-12-01', 'web-chart.tested-digest': DG}
    plainRecords = [{'version': '1.0.0', 'digest': DG}]
    both_ = [{'version': '1.0.0', 'digest': DG, 'certified': 'true'}]
    ap = lambda ents, **kw: built(ents, **dict({'url': 'https://charts.example/repo'}, **kw))  # noqa: E731
    bfrows = lambda **kw: rows(ap(**kw), 'descriptions-composition-detail-built-from')  # noqa: E731
    r1 = bfrows(ents=plainRecords, records=rec(), rollout=ro)
    check('approved: approved.by set and approved.digest at the entry digest', ap(plainRecords, records=rec(), rollout=ro)['builtFrom']['approved'], True)
    check('approved row: "Approved here" with its key, and the evidence link to the blueprint page', (r1['Certification']['value'], r1['Certification'].get('valueKey'), r1['Evidence']['value'], r1['Evidence']['valueKey'], r1['Evidence']['href']),
          ('Approved here', 'app.compositions.built-from.approved-here', 'See the evidence', 'app.compositions.built-from.evidence-link', '/blueprints/krateo-system/bp'))
    r2 = bfrows(ents=both_, records=rec(), rollout=ro)
    check('certified AND approved: Krateo certified with Approved here under it', (r2['Certification']['value'], r2['Certification'].get('note'), r2['Certification'].get('noteKey')), ('Krateo certified', 'Approved here', 'app.compositions.built-from.approved-here'))
    check('certified alone: the level and the evidence link, no approval said', ('note' in bfrows(ents=both_)['Certification'], 'Evidence' in bfrows(ents=both_)), (False, True))
    for label, kw in (('a record of another digest', dict(records=rec(**{'approved.digest': 'sha256:other'}), rollout=ro)),
                      ('no record the caller could read (a refusal is not "not approved", and says nothing)', dict()),
                      ('an entry with another digest than the record', dict(records=rec(), rollout=ro, _digest='sha256:zzzz'))):
        ents = [{'version': '1.0.0', 'digest': kw.pop('_digest', DG)}]
        r = bfrows(ents=ents, **kw)
        check('not approved: ' + label, (ap(ents, **kw)['builtFrom']['approved'], 'Certification' in r, 'Evidence' in r), (False, False, False))
    check('CONTROL approved: the same evidence at the right digest IS approved', ap(plainRecords, records=rec(), rollout=ro)['builtFrom']['approved'], True)
    mk = rows(dict(built(both), marketplace={'chart': 'web-chart', 'href': '/marketplace/web-chart'}), 'descriptions-composition-detail-built-from').get('Marketplace')
    check('built from card: the Marketplace row says "<chart> in the Marketplace", with its key, parameter and link', (mk or {}).get('value') and ((mk['value'], mk['valueKey'], mk['valueParams'], mk.get('href')) if mk else None),
          ('web-chart in the Marketplace', 'app.compositions.built-from.marketplace-in', {'chart': 'web-chart'}, '/marketplace/web-chart'))
    fr = lambda status: rows(dict(built(both, prog=program), detail=dict(built(both, prog=program)['detail'], status=status)), 'descriptions-composition-detail-details').get('First ready')  # noqa: E731
    check('details card: First ready is the time when there is one', (fr({'firstReadyTime': '2026-12-03T10:19:00Z', 'conditions': [{'type': 'Ready', 'status': 'False'}]}) or {}).get('format'), 'moment')
    ft = lambda created, first: rows(dict(built(both, prog=program), detail=dict(built(both, prog=program)['detail'], metadata={'creationTimestamp': created, 'labels': {}}, status={'firstReadyTime': first})), 'descriptions-composition-detail-details')['First ready']  # noqa: E731
    K = 'app.compositions.details.first-ready-after'
    check('details card: First ready says how long after creation, in whole minutes, hours or days, with its key', [(ft(c, f).get('noteParams'), ft(c, f).get('noteKey')) for c, f in (('2026-12-03T10:12:00Z', '2026-12-03T10:19:30Z'), ('2026-12-03T10:12:00Z', '2026-12-03T10:12:20Z'), ('2026-12-03T10:00:00Z', '2026-12-03T15:30:00Z'), ('2026-12-01T10:00:00Z', '2026-12-05T11:00:00Z'))],
          [({'amount': 7, 'unit': 'minute'}, K), ({'amount': 0, 'unit': 'minute'}, K), ({'amount': 5, 'unit': 'hour'}, K), ({'amount': 4, 'unit': 'day'}, K)])
    check('CONTROL details card: no creation time, or a first-ready time before it, gives the time alone (no note, never a made-up span)', ['note' in ft(c, '2026-12-03T10:19:00Z') for c in ('', '2026-12-04T00:00:00Z')], [False, False])
    T = '2026-12-03T10:12:00Z'
    check('details card: never ready (tracked from the first install: firstInstallStartedTime, Ready not True, no first time) says Not yet, with its key',
          [(fr({'firstInstallStartedTime': T, 'conditions': [{'type': 'Ready', 'status': s}]}) or {}).get('value') for s in ('False', 'Unknown')] + [(fr({'firstInstallStartedTime': T, 'conditions': [{'type': 'Ready', 'status': 'False'}]}) or {}).get('valueKey')],
          ['Not yet', 'Not yet', 'app.compositions.details.first-ready-none'])
    # a composition from before firstReadyTime existed, failing since: the field is missing although it WAS ready, so "Not yet" would be false. Without firstInstallStartedTime (younger than firstReadyTime) it is not certain.
    old = fr({'conditions': [{'type': 'Ready', 'status': 'False'}]}) or {}
    check('details card: no first time and no install record (older than the tracking) says "not recorded" (never Not yet, never a claim about before), with its own key', (old.get('value'), old.get('valueKey')), ('Not recorded', 'app.compositions.details.first-ready-not-recorded'))
    check('CONTROL details card: it did become ready at some point, the time wins over everything', (fr({'firstReadyTime': T, 'conditions': [{'type': 'Ready', 'status': 'False'}]}) or {}).get('value'), T)
    check('details card: a read that failed (no conditions at all) is never Not yet', [fr({'firstInstallStartedTime': T}), fr({'firstInstallStartedTime': T, 'conditions': []})], [None, None])
    check('details card: Ready now but not stamped yet, or no Ready condition at all, says nothing (never "Not yet" on a guess)', (fr({'conditions': [{'type': 'Ready', 'status': 'True'}]}), fr({}), fr({'conditions': []})), (None, None, None))
    # THE RESOURCE COUNT LINE and the Workload row.
    cnt = lambda **kw: jq(template(named(docs, 'Paragraph', 'composition-detail-relations-count'), 'textParams'), dict(kw))  # noqa: E731
    check('count line: ten resources, one without a health signal', cnt(total=10, healthyCount=9, noReadinessCount=1), {'total': 10, 'evaluated': 9, 'healthy': 9, 'nosignal': 1, 'failed': 0, 'unread': 0, 'all': 10})
    check('count line: four resources, one failed', cnt(total=4, healthyCount=3, failedCount=1), {'total': 4, 'evaluated': 4, 'healthy': 3, 'nosignal': 0, 'failed': 1, 'unread': 0, 'all': 4})
    # A caller who may not read the children (the Secret-only or the all-refused case): the line must not say "0 resources managed".
    ck = lambda **kw: jq(template(named(docs, 'Paragraph', 'composition-detail-relations-count'), 'textKey'), dict(kw))  # noqa: E731
    check('count line, one resource and it is not readable by the caller: says there is one, and that its state is not visible',
          (ck(total=0, unreadCount=1), cnt(total=0, unreadCount=1)['all'], cnt(total=0, unreadCount=1)['unread']), ('app.compositions.relations.count-all-unread', 1, 1))
    check('count line, some readable, some not: both are counted', (ck(total=3, unreadCount=2), cnt(total=3, healthyCount=3, unreadCount=2)['all']), ('app.compositions.relations.count-some-unread', 5))
    check('count line, all readable: the sentence is unchanged', ck(total=3, unreadCount=0), 'app.compositions.relations.count')
    for _n in ('built-from', 'details'):
        _rows = jq(template(named(docs, 'Descriptions', f'descriptions-composition-detail-{_n}'), 'items'), {'detail': {'metadata': {'uid': 'u', 'creationTimestamp': '2026-12-01T00:00:00Z', 'labels': {'krateo.io/composition-definition-name': 'bp'}}, 'kind': 'K', 'status': {'firstReadyTime': '2026-12-02T00:00:00Z'}}, 'builtFrom': {'installed': '1.0.0', 'chart': 'oci://x:1.0.0'}})
        check(f'{_n}: every row is set in the body font, the label beside the value (labelLayout inline), not the mono rail', ({r.get('valueStyle') for r in _rows}, named(docs, 'Descriptions', f'descriptions-composition-detail-{_n}')['spec']['widgetData']['labelLayout']), ({'text'}, 'inline'))
    wl = lambda **kw: [(r['type'], r['status']) for r in jq(template(named(docs, 'Listy', 'list-composition-detail-conditions'), 'dataSource').replace('select(.top)', 'select(true)'), kw)]  # noqa: E731  (every row, wherever the card puts it: the split is test-composition-conditions' to check)
    check('conditions: a workload reported healthy is a third row, Workload True', wl(conditions=[{'type': 'Ready', 'status': 'True'}, {'type': 'Synced', 'status': 'True'}], workloadHealthy=True), [('Ready', 'True'), ('Synced', 'True'), ('Workload', 'True')])
    check('conditions: none reported (null), or already synthesized unhealthy, adds no row of its own', (wl(conditions=[{'type': 'Ready', 'status': 'True'}], workloadHealthy=None), wl(conditions=[{'type': 'Workload', 'status': 'False'}], workloadHealthy=False)), ([('Ready', 'True')], [('Workload', 'False')]))
    check('upgrade: a definition the caller cannot list is never behind', (up('0.1.9', [])['target'], up('0.1.9', [])['behind']), ('', False))
    check('cluster: the menu keeps its other items in order', acts(open_bp),
          ['composition-detail-blueprint', 'composition-detail-cluster', 'composition-detail-pin', 'composition-detail-share', 'composition-detail-support',
           'composition-detail-pause', 'composition-detail-delete'])
    check('cluster: every item it can mount is declared', all(a in {r['id'] for r in actions['spec']['resourcesRefs']['items']} for o in (hub, down) for a in acts(o)), True)
    button = named(docs, 'Button', 'composition-detail-cluster')
    check('cluster: View cluster goes to /clusters/{namespace}/{name}',
          (button['spec']['widgetData']['label'], jq(template(button, 'actions'), down)),
          ('View cluster', {'navigate': [{'id': 'cluster', 'type': 'navigate', 'path': '/clusters/krateo-system/prod-us'}]}))
    health = named(docs, 'Card', 'card-composition-detail-health')
    # the title is a literal ('Conditions') beside a COMPUTED KEY (lint-chart-keys: a key and a computed text of the same field may not both be there);
    # the catalogue's English for the mirrored key says 'Conditions (mirrored)'
    check('cluster: a remote composition\'s Conditions are said to be mirrored (by key)',
          [jq(template(health, 'titleKey'), o) for o in (hub, down)], ['app.compositions.conditions.title', 'app.compositions.conditions.title-mirrored'])

    # THE SPLIT (snowplow #1861): composition-detail reads only the Kubernetes apiserver, so snowplow can store it and refresh it by watch; the catalog (a ConfigMap
    # and the live index through an endpointRef) is read by composition-detail-catalog, and only the widgets that show catalog-derived data read that one.
    check('split: composition-detail has no external stage (an endpointRef) and no non-GET stage (an access stage, answered from RBAC, is allowed)', ([s['name'] for s in ra['api'] if s.get('endpointRef')], [(s['name'], s.get('verb')) for s in ra['api'] if 'access' not in s and (s.get('verb') or 'GET').upper() != 'GET']), ([], []))
    _by = lambda r: {s['name']: s for s in r['api']}  # noqa: E731
    _drift = lambda s: None if s is None else {k: v for k, v in s.items() if not (k == 'dependsOn' and s['name'] == 'crds')}  # noqa: E731  (crds waits for cds only where the catalog part is read by the chart both name)
    _shared = ('crds', 'targets', 'cds', 'namedkind', 'found', 'mayMarketplace')
    check('split: the discovery steps composition-detail-catalog copies are identical to composition-detail\'s (they cannot drift)', [n for n in _shared if _by(ra).get(n) is None or _drift(_by(ra).get(n)) != _drift(_by(cra['spec']).get(n))], [])
    check('split: the one difference is the wait: crds after cds, in composition-detail-catalog only', (_by(ra)['crds'].get('dependsOn'), _by(cra['spec'])['crds'].get('dependsOn')), (None, {'name': 'cds'}))
    check('split: composition-detail has no endpointRef step and no catalog step', [s['name'] for s in ra['api'] if s.get('endpointRef') or s['name'] in ('catalog', 'catalogLive0', 'catalogPart') or 'catalog' in (s.get('path') or '')], [])
    check('split: every composition-detail step is an apiserver path or an access stage', [s['name'] for s in ra['api'] if 'access' not in s and not (s.get('path') or '').startswith(('/api/', '/apis/', '${ "/api'))], [])
    check('split: composition-detail\'s filter names no catalog output (withLive, catalogLive, .catalog, entry description/certified, creates)', [w for w in ('withLive', 'catalogLive0', '.catalog', '$entry', 'krateo.io/creates', 'certified') if w in program], [])
    check('split: composition-detail-catalog keeps the catalog steps', ([s['name'] for s in cra['spec']['api'] if s['name'] == 'catalog' or s['name'].startswith(('catalogLive', 'catalogPart'))], any(s.get('endpointRef') for s in cra['spec']['api'])), (['catalog', 'catalogPart'], False))
    check('split: composition-detail-catalog reads the composition as the caller (found under a userAccessFilter, no service-account read)', ('found' in {s['name'] for s in cra['spec']['api']}, [s['name'] for s in cra['spec']['api'] if s['name'] == 'found' and not s.get('userAccessFilter')]), (True, []))
    _readers = {}
    for _d in docs:
        _ar = (_d.get('spec') or {}).get('apiRef') or {}
        if _ar.get('name') in ('composition-detail', 'composition-detail-catalog'):
            _readers.setdefault(_ar['name'], []).append(_d['metadata']['name'])
    check('split: the catalog-derived widgets (Built from, what the chart creates) read composition-detail-catalog', sorted(_readers.get('composition-detail-catalog', [])), ['composition-detail-creates', 'descriptions-composition-detail-built-from'])
    check('split: no widget that reads composition-detail uses a catalog-derived field', [n for n in _readers.get('composition-detail', []) if '.creates' in json.dumps(named_any(docs, n)) or '.builtFrom.description' in json.dumps(named_any(docs, n)) or '.builtFrom.certified' in json.dumps(named_any(docs, n))], [])
    check('split: the catalog widgets keep the cache partition of the page (keyExtras)', [sorted(named_any(docs, n)['spec']['keyExtras']) for n in _readers.get('composition-detail-catalog', [])], [['apiVersion', 'kind', 'name', 'namespace', 'plural']] * 2)

    failures.extend(MISSING)
    for f in failures:
        print('FAIL', f)
    print(f'composition gone/unreadable: {len(failures)} failure(s)')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
