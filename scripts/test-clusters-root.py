#!/usr/bin/env python3
"""The /clusters root, over the chart's OWN jq.

The root is the compositions root's pattern over one RESTAction (clusters-list): Health chips and a
search, five figures, a table or cards on the left, Down-longest and By-health on the right, and a
sentence in place of all of it when nothing is registered or the registry could not be read. This
renders helm/clusters-page and runs the real programs (the RESTAction's steps and final filter and
every widgetDataTemplate) rather than keeping copies here: a test holding its own copy of the jq
passes while the chart drifts.

WHAT IT PINS, because each is a way the page could lie:
  - A cluster is a (namespace, name): a blueprint counts toward a cluster, and rolls its health up
    into it, only from the cluster's own namespace, which is the only place core-provider resolves a
    targetRef. Placement is per blueprint; the krateo.io/target annotation is ignored.
  - Compositions are the instances of those blueprints' Kinds in the blueprint's namespace, each
    counted once in the figure; a Kind shared by blueprints may be counted on each of their clusters.
  - WHY is the target's Ready message. The short label comes from the TWO known prefixes
    (`cannot build target clients`, `target discovery failed`) and nothing else; any other message is
    shown as it is; the full message is the tooltip. A healthy cluster says when it was probed, or
    that it is below Kubernetes 1.36 (read from status.version), as an orange tag.
  - The chips (Needs attention by default, Down, Unknown, Healthy, All), their counts, routes and
    which is selected; the figures' colour and highlight above 0 only; routes that keep ?q and ?view
    and leave the defaults out of the URL.
  - A registry nobody registered, a failed read, a kind that is not served and a denied read each say
    so in place of the page, distinctly, and a failed read is never an empty registry.
  - The partial-permission warning is EVIDENCE (a blueprint the caller can read names a cluster the
    list does not hold), is said once, and is never drawn when a read failed.
  - A count that could not be read is a dash and an empty figure captioned "could not be read",
    never a 0.

WHAT THIS CANNOT TEST: the userAccessFilter itself. Whether snowplow drops the clusters, blueprints
and compositions a caller may not list is snowplow's refilter against a live apiserver. This file
covers the chart's half: what the page SAYS about what it got back.

With --crds DIR or --floor, every widget resolved here is validated against its CRD.
Usage: test-clusters-root.py [--crds DIR | --floor]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--floor',), valued=('--crds',))
import copy
import datetime
import importlib.util
import json
import os
import sys
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def _load(mod, file):
    spec = importlib.util.spec_from_file_location(mod, os.path.join(HERE, file))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


tbi = _load('tbi', 'test-builder-install.py')
CHART_DIR = os.environ.get('CLUSTERS_CHART') or os.path.join(REPO, 'helm', 'clusters-page')
EXTRAS_KEYS = ['health', 'q', 'view']

# ONE clock for the fixtures AND the filter: 2026-12-01T10:00:00Z.
NOW = datetime.datetime(2026, 12, 1, 10, 0, 0, tzinfo=datetime.timezone.utc)
tbi.CLOCK = NOW.timestamp()


def ts(seconds_ago):
    return (NOW - datetime.timedelta(seconds=seconds_ago)).strftime('%Y-%m-%dT%H:%M:%SZ')


def status(code, reason, message):
    return {'kind': 'Status', 'apiVersion': 'v1', 'status': 'Failure', 'code': code, 'reason': reason, 'message': message}


class Err:
    """A failed step: snowplow appends it to the step's errorKey list (a Status object or a string)."""
    def __init__(self, value):
        self.value = value


UNAVAILABLE_503 = status(503, 'ServiceUnavailable', 'upstream timeout')
NOT_SERVED = status(404, 'NotFound', 'the server could not find the requested resource')
DENIED = status(403, 'Forbidden', 'kubernetestargets.core.krateo.io is forbidden: User "erin" cannot list resource "kubernetestargets"')

REJECTED_MSG = 'the cluster rejected the credential'
DISCOVERY = 'target discovery failed: Get "https://10.0.0.1/version": dial tcp 10.0.0.1:443: i/o timeout'
CREDENTIALS = 'cannot build target clients: secret "prod-kc" not found'


def expect(f, what, got, want):
    if got != want:
        f.append(f'{what}: got {got!r}, want {want!r}')


def target(name, conn='', version='', probed_ago=None, ns='krateo-system', msg='', down_ago=None, ready=None, kc=None, reason=None, used_by=None):
    """A KubernetesTarget as the apiserver serves it. A Down one carries Ready=False/Unavailable and the
    message core-provider writes; a Healthy one Ready=True/Available."""
    st = {'connectionStatus': conn, 'version': version}
    if probed_ago is not None:
        st['lastProbeTime'] = ts(probed_ago)
    if ready is None:
        ready = 'False' if conn == 'Down' else ('True' if conn == 'Healthy' else '')
    if ready:
        c = {'type': 'Ready', 'status': ready, 'reason': reason or ('Unavailable' if ready == 'False' else 'Available'),
             'lastTransitionTime': ts(down_ago if down_ago is not None else 3600)}
        if msg:
            c['message'] = msg
        st['conditions'] = [c]
    if used_by is not None:
        st['usedBy'] = used_by
    return {'metadata': {'name': name, 'namespace': ns, 'creationTimestamp': ts(86400 * 3)},
            'spec': {'kubeconfigRef': {'name': kc or name + '-kc'}}, 'status': st}


def cd(name, tgt, conn='', ns='krateo-system', kind=None, ver='', plural=None, api='composition.krateo.io/v1-2-0'):
    st = {'target': {'connectionStatus': conn, 'version': ver}}
    if kind is not None:
        st.update({'kind': kind, 'resource': plural or kind.lower() + 's', 'apiVersion': api})
    spec = {'chart': {'version': '1.4.2'}}
    if tgt is not None:
        spec['deploy'] = {'targetRef': {'name': tgt}}
    return {'metadata': {'name': name, 'namespace': ns}, 'spec': spec, 'status': st}


def comp(uid, kind, ns='krateo-system', cdns=None, placement=None, labelled=True):
    """An instance. It names its definition by the labels core-provider writes (the definition is kind.lower() in the
    instance's namespace unless cdns says otherwise); labelled=False is one applied by hand, which carries status.placement only."""
    lbl = {'krateo.io/composition-definition-name': kind.lower(), 'krateo.io/composition-definition-namespace': cdns or ns} if labelled else {}
    out = {'kind': kind, 'metadata': {'uid': uid, 'name': uid, 'namespace': ns, 'labels': lbl}}
    if placement:
        out['status'] = {'placement': placement}
    return out


def expr(s):
    s = (s or '').strip()
    return s[2:-1] if s.startswith('${') and s.endswith('}') else None


def resolve(chart, responses, extras=None):
    """snowplow's resolution of RESTAction clusters-list: a step's response under its name, its own
    filter over it, an iterator step once per element, a failed continueOnError step leaving only its
    errorKey list. `responses` maps a step name to raw items, Err, or (for `compositions`) a dict of
    path -> raw items. Returns (output, the paths it dialled)."""
    ra = chart.get('RESTAction', 'clusters-list')
    data = copy.deepcopy(extras or {})
    dialled = []
    for step in ra['spec']['api']:
        name, key = step['name'], step.get('errorKey', 'error')
        it = (step.get('dependsOn') or {}).get('iterator')
        elements = [data]
        if it:
            elements = tbi.jq(it, data)
            elements = elements if isinstance(elements, list) else []
        collected = []
        for el in elements:
            if 'access' in step:
                # An `access` stage (snowplow #1730): the caller's own RBAC, no request. One entry per element, `{verb, group, resource, namespace, name, allowed}`;
                # `responses` maps (namespace, name) to allowed (bool), an Err (the stage failed: an error entry and no result) or absent (no answer).
                blk = {k: (tbi.jq(expr(v), el) if isinstance(v, str) and v.strip().startswith('${') else v) for k, v in step['access'].items()}
                dialled.append('access:%s:%s:%s' % (blk['verb'], blk['resource'], blk.get('name', '')))
                ans = (responses.get(name) or {}).get((el['namespace'], el['name'])) if it else responses.get(name)
                if isinstance(ans, Err):
                    data.setdefault(key, []).append(ans.value)
                elif ans is not None:
                    collected.append([{'verb': blk['verb'], 'group': blk['group'], 'resource': blk['resource'], 'namespace': blk['namespace'], 'name': blk.get('name', ''), 'allowed': ans}])
                continue
            path = tbi.jq(expr(step['path']), el) if expr(step['path']) else step['path']
            if it:
                dialled.append(path)
            if name not in responses:
                continue
            raw = responses[name]
            if isinstance(raw, dict) and 'by_path' in raw:
                raw = raw['by_path'].get(path, [])
            if isinstance(raw, Err):
                assert step.get('continueOnError'), f'{name} fails without continueOnError'
                data.setdefault(key, []).append(raw.value)
                continue
            out = tbi.jq(step['filter'], {name: {'items': raw}}) if step.get('filter') else raw
            collected.append(out)
        if it:
            if collected or 'access' in step:
                data[name] = [x for part in collected for x in part]
        elif collected:
            data[name] = collected[0]
    return tbi.jq(ra['spec']['filter'], data), dialled


def widget_data(chart, kind, name, out, extras, label):
    return tbi.resolved_widget(chart, kind, name, out, extras, label)['spec']['widgetData']


def ids(items):
    return [i['resourceRefId'] for i in items]


def fleet():
    """Five clusters in two namespaces, the mixed-health case: prod-eu Healthy; prod-us Down with the
    discovery message; staging Healthy in another namespace; edge-milan never probed; lab-35 Healthy
    but on Kubernetes 1.35. Blueprints and compositions as the namespace rule needs them."""
    targets = [
        target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40),
        target('prod-us', 'Down', 'v1.36.1', probed_ago=14 * 60, msg=DISCOVERY, down_ago=14 * 60),
        target('staging', 'Healthy', 'v1.36.0', probed_ago=60, ns='team-payments'),
        target('edge-milan', ns='team-payments'),
        target('lab-35', 'Healthy', 'v1.35.5', probed_ago=30),
    ]
    cds = [
        cd('web', 'prod-eu', 'Healthy', kind='Web'), cd('db', 'prod-eu', 'Healthy', kind='Db'),
        cd('api', 'prod-us', 'Down', kind='Api'), cd('cache', 'prod-us', 'Down', kind='Cache'),
        cd('pay', 'staging', 'Healthy', ns='team-payments', kind='Pay'),
        cd('lab', 'lab-35', 'Healthy', kind='Lab'),
        # NAMESPACE RULE: this blueprint names prod-eu from ANOTHER namespace, where core-provider
        # cannot resolve it, so it counts toward no cluster.
        cd('stray', 'prod-eu', 'Healthy', ns='team-payments', kind='Stray'),
        cd('local-only', None, kind='Localk'),
    ]
    comps = {
        '/apis/composition.krateo.io/v1-2-0/webs': [comp('w1', 'Web'), comp('w2', 'Web'), comp('w3', 'Web', ns='other', cdns='other')],
        '/apis/composition.krateo.io/v1-2-0/dbs': [comp('d1', 'Db'), comp('d2', 'Db'), comp('d3', 'Db')],
        '/apis/composition.krateo.io/v1-2-0/apis': [comp('a1', 'Api'), comp('a2', 'Api'), comp('a3', 'Api')],
        '/apis/composition.krateo.io/v1-2-0/caches': [],
        '/apis/composition.krateo.io/v1-2-0/pays': [comp('p1', 'Pay', ns='team-payments'), comp('p2', 'Pay', ns='team-payments'),
                                                    comp('p3', 'Pay', ns='team-payments')],
        '/apis/composition.krateo.io/v1-2-0/labs': [],
        '/apis/composition.krateo.io/v1-2-0/strays': [comp('s1', 'Stray', ns='team-payments')],
    }
    return targets, cds, comps


def run(chart, targets, cds, comps=None, extras=None, register=('krateo-system',), may_patch=None, may_list_defs=None):
    # `register` is the registerNs step: the namespaces where the caller may create kubernetestargets
    # (the userAccessFilter's output), or an Err for a read that failed.
    resp = {'targets': targets, 'compdefs': cds, 'compositions': {'by_path': comps or {}},
            'registerNs': register if isinstance(register, Err) else [{'metadata': {'name': n}} for n in register]}
    if may_patch is not None:
        resp['mayPatchEach'] = may_patch
    if may_list_defs is not None:
        resp['mayListDefs'] = may_list_defs
    if isinstance(targets, Err):
        resp['targets'] = targets
    if isinstance(cds, Err):
        resp['compdefs'] = cds
    if isinstance(comps, Err):
        resp['compositions'] = comps
    return resolve(chart, resp, extras)


def dialled_reviews(chart):
    """What the mayPatchEach stage asks per cluster: an access stage (no verb, path, payload or endpointRef, so the RESTAction stays stored and pushed) for patch on kubernetestargets, by name."""
    step = [x for x in chart.get('RESTAction', 'clusters-list')['spec']['api'] if x['name'] == 'mayPatchEach'][0]
    a = step['access']
    bare = not any(k in step for k in ('verb', 'path', 'payload', 'endpointRef', 'headers'))
    return [('PATCH-access' if (bare, a['verb'], a['group'], a.get('name')) == (True, 'patch', 'core.krateo.io', '${ .name }') else 'wrong', a['resource'])]


def row(out, name):
    return [r for r in out['rows'] if r['name'] == name][0]


def check_mixed_health(chart):
    f = []
    targets, cds, comps = fleet()
    out, dialled = run(chart, targets, cds, comps, {'health': 'all'})
    expect(f, 'rows: Down first, then Unknown, then Healthy, by name', [r['name'] for r in out['rows']],
           ['prod-us', 'edge-milan', 'lab-35', 'prod-eu', 'staging'])
    expect(f, 'health labels', {r['name']: r['healthLabel'] for r in out['rows']},
           {'prod-us': 'Down', 'edge-milan': 'Unknown', 'lab-35': 'Below 1.36', 'prod-eu': 'Healthy', 'staging': 'Healthy'})
    expect(f, 'namespaces', {r['name']: r['namespace'] for r in out['rows']},
           {'prod-us': 'krateo-system', 'edge-milan': 'team-payments', 'lab-35': 'krateo-system', 'prod-eu': 'krateo-system', 'staging': 'team-payments'})
    # THE NAMESPACE RULE: stray (team-payments) names prod-eu (krateo-system) and counts nowhere.
    expect(f, 'blueprint counts', {r['name']: r['blueprintCount'] for r in out['rows']},
           {'prod-us': 2, 'edge-milan': 0, 'lab-35': 1, 'prod-eu': 2, 'staging': 1})
    # Compositions: the instances of the blueprints' Kinds in the blueprint's namespace (w3 is in
    # another namespace; s1 belongs to a blueprint that resolves nowhere).
    expect(f, 'composition counts', {r['name']: r['compositionCount'] for r in out['rows']},
           {'prod-us': 3, 'edge-milan': 0, 'lab-35': 0, 'prod-eu': 5, 'staging': 3})
    # each Kind is read twice: once for the caller's list right, once for the compositions they hold by name (the twin stage); both answers are merged, each composition once
    expect(f, 'only remote blueprints\' Kinds are read, each by the list and by the name',
           sorted(d for d in dialled if not d.startswith('access:')), sorted(['/apis/composition.krateo.io/v1-2-0/' + p for p in
                                    ('webs', 'dbs', 'apis', 'caches', 'pays', 'labs', 'strays')] * 2))
    expect(f, 'and one access check per cluster, patch by name, and the one question whether the caller may list the blueprints', sorted(d for d in dialled if d.startswith('access:')), sorted(['access:list:compositiondefinitions:'] + ['access:patch:kubernetestargets:' + n for n in ('prod-us', 'edge-milan', 'lab-35', 'prod-eu', 'staging')]))
    expect(f, 'versions as the target reports them', {r['name']: r['version'] for r in out['rows']},
           {'prod-us': 'v1.36.1', 'edge-milan': '', 'lab-35': 'v1.35.5', 'prod-eu': 'v1.36.2', 'staging': 'v1.36.0'})
    expect(f, 'below 1.36 is read from the version', {r['name']: r['belowFloor'] for r in out['rows']},
           {'prod-us': False, 'edge-milan': False, 'lab-35': True, 'prod-eu': False, 'staging': False})
    why = {r['name']: r['why'] for r in out['rows']}
    expect(f, 'Down: the short label from the known prefix, the full message as the tooltip text',
           (why['prod-us']['label'], why['prod-us']['text'], why['prod-us']['tag']), ('Discovery failed', DISCOVERY, False))
    expect(f, 'Unknown with no probe', (why['edge-milan']['label'], why['edge-milan']['text']), ('Not probed yet', ''))
    expect(f, 'Healthy says when it was probed', (why['prod-eu']['label'], why['staging']['label']), ('Probed {ago:' + ts(40) + '}', 'Probed {ago:' + ts(60) + '}'))
    expect(f, 'the probe time is the ISO the browser writes, never an age jq computed', (why['prod-eu']['at'], why['staging']['at']), (ts(40), ts(60)))
    tbl = widget_data(chart, 'Table', 'clusters-table', out, {'health': 'all'}, 'table why (probe time)')
    wcell = {r[0]['stringValue']: [c for c in r if c['valueKey'] == 'why'][0] for r in tbl['dataSource']}
    expect(f, 'the Table writes the probe time in the browser: the ISO, format ago (a Table cell takes no token)',
           (wcell['prod-eu']['stringValue'], wcell['prod-eu'].get('format')), (ts(40), 'ago'))
    expect(f, 'a Down row keeps its text and the tooltip', (wcell['prod-us']['stringValue'], wcell['prod-us'].get('format')), ('Discovery failed', None))
    expect(f, 'Healthy below the floor is an orange tag',
           (why['lab-35']['label'], why['lab-35']['tag'], why['lab-35']['color']), ('Below 1.36', True, 'orange'))
    expect(f, 'Below 1.36 explains itself in the tooltip text', 'v1.35.5' in why['lab-35']['text'], True)
    expect(f, 'a Down cluster is Down since Ready went False, not since the probe',
           row(out, 'prod-us')['downSince'], ts(14 * 60))
    # `stray` (team-payments) names prod-eu, which team-payments does not hold: a cluster the list
    # does not show, by the namespace rule, so the warning names it.
    expect(f, 'a blueprint naming a cluster its own namespace does not hold is evidence',
           (out['partial']['show'], 'prod-eu (team-payments)' in out['partial']['description']), (True, True))
    # There are no chips: the five figures are the filter. Under ?health=all none is the picked one.
    expect(f, 'the health states are the figures, none picked under All',
           [(t['title'], t['value'], t['selected']) for t in out['stats']],
           [('Needs attention', '2', False), ('Down', '1', False), ('Unknown', '1', False), ('Healthy', '3', False), ('Compositions remote', '11', False)])
    expect(f, 'tile routes leave the default (Needs attention) out of the URL, Compositions remote is plain',
           [t['route'] for t in out['stats']],
           ['/clusters', '/clusters?health=down', '/clusters?health=unknown', '/clusters?health=healthy', ''])
    expect(f, 'no chips and no By health in the data any more', ('chips' in out, 'byHealth' in out), (False, False))
    # The default is Needs attention: Down and Unknown, nothing Healthy.
    dflt, _ = run(chart, targets, cds, comps)
    expect(f, 'no ?health= -> Needs attention', (dflt['health'], [r['name'] for r in dflt['rows']], dflt['matched']),
           ('attention', ['prod-us', 'edge-milan'], 2))
    expect(f, 'the picked tile is Needs attention, and is outlined whatever its colour',
           [(t['title'], t['selected'], t['highlight']) for t in dflt['stats']],
           [('Needs attention', True, True), ('Down', False, True), ('Unknown', False, False), ('Healthy', False, False), ('Compositions remote', False, True)])
    expect(f, 'the clusters it leaves out, and the one route that shows them all', (dflt['hidden'], dflt['showAllRoute']), (3, '/clusters?health=all'))
    o, _ = run(chart, targets, cds, comps, {'health': 'all'})
    expect(f, 'under All nothing is left out', o['hidden'], 0)
    for h, want in (('down', ['prod-us']), ('unknown', ['edge-milan']), ('healthy', ['lab-35', 'prod-eu', 'staging'])):
        o, _ = run(chart, targets, cds, comps, {'health': h})
        expect(f, f'?health={h}', [r['name'] for r in o['rows']], want)
    # The figures.
    expect(f, 'figures: value and caption',
           [(s['title'], s['value'], s['caption']) for s in out['stats']],
           [('Needs attention', '2', 'Down or Unknown'), ('Down', '1', 'prod-us'), ('Unknown', '1', 'never probed'),
            ('Healthy', '3', 'oldest probe {ago:' + ts(60) + '}'), ('Compositions remote', '11', '3 on a Down cluster')])
    expect(f, 'figures: colour and highlight above 0 only (Down red, Compositions remote orange)',
           [(s['title'], s['color'], s['highlight']) for s in out['stats']],
           [('Needs attention', '', False), ('Down', 'red', True), ('Unknown', '', False), ('Healthy', '', False), ('Compositions remote', 'orange', True)])
    expect(f, 'Down longest: how long, and how many compositions are on it', out['downLongest'],
           [{'name': 'prod-us', 'href': '/clusters/krateo-system/prod-us', 'why': 'Down for {age:' + ts(14 * 60) + '} · 3 compositions on it',
             'whyKey': 'app.clusters.longest.why', 'whyParams': {'state': 'down', 'since': '{age:' + ts(14 * 60) + '}', 'count': 3}}])
    # Nothing down: zeros are neutral and plain, the figure says none.
    calm = [target('a', 'Healthy', 'v1.36.0', probed_ago=10), target('b', 'Healthy', 'v1.37.1', probed_ago=20)]
    o, _ = run(chart, calm, [], {}, {'health': 'all'})
    st = {s['title']: s for s in o['stats']}
    expect(f, 'a 0 is neutral and plain, whatever its tone',
           [(t, st[t]['value'], st[t]['color'], st[t]['highlight']) for t in ('Down', 'Unknown', 'Compositions remote')],
           [('Down', '0', '', False), ('Unknown', '0', '', False), ('Compositions remote', '0', '', False)])
    expect(f, 'nothing Down: no Down-longest card to draw', o['downLongest'], [])
    expect(f, 'default view of a calm fleet is the sentence, not an empty table',
           (run(chart, calm, [], {})[0]['emptyTitle'], run(chart, calm, [], {})[0]['matched']), ('No cluster needs attention.', 0))
    return f


def check_why_labels_are_the_two_known_prefixes(chart):
    f = []
    cases = [
        ('cannot build target clients: x', 'Credentials unreadable'),
        ('target discovery failed: x', 'Discovery failed'),
        # Any other message is shown as it is: no classification by string match beyond the two.
        ('something core-provider says tomorrow: x', 'something core-provider says tomorrow: x'),
        # The prefix is a PREFIX: the same words inside a message are not the known failure.
        ('x: target discovery failed', 'x: target discovery failed'),
    ]
    for msg, want in cases:
        out, _ = run(chart, [target('t', 'Down', 'v1.36.0', probed_ago=5, msg=msg)], [], {}, {'health': 'all'})
        w = out['rows'][0]['why']
        expect(f, f'Down {msg!r}', (w['label'], w['text']), (want, msg))
    out, _ = run(chart, [target('t', 'Down', 'v1.36.0', probed_ago=5, msg='')], [], {}, {'health': 'all'})
    expect(f, 'Down with no message', out['rows'][0]['why']['label'], 'No reason recorded')
    out, _ = run(chart, [target('t', '', msg='waiting for the first probe', ready='Unknown')], [], {}, {'health': 'all'})
    expect(f, 'Unknown with a message shows it as it is', out['rows'][0]['why']['label'], 'waiting for the first probe')
    out, _ = run(chart, [target('t', 'Healthy', 'garbage', probed_ago=5)], [], {}, {'health': 'all'})
    expect(f, 'an unparseable version is not "below"', out['rows'][0]['belowFloor'], False)
    for ver, want in (('v1.35.9', True), ('v1.36.0', False), ('v1.36.0-gke.1', False), ('1.35.0', True), ('v1.9.0', True), ('v2.0.0', False), ('v1.100.0', False)):
        out, _ = run(chart, [target('t', 'Healthy', ver, probed_ago=5)], [], {}, {'health': 'all'})
        expect(f, f'below 1.36: {ver}', out['rows'][0]['belowFloor'], want)
    # A target whose own probe has not run, but whose blueprints report it Down.
    out, _ = run(chart, [target('t')], [cd('x', 't', 'Down')], {}, {'health': 'all'})
    expect(f, 'Down by its blueprints says so',
           (out['rows'][0]['healthLabel'], out['rows'][0]['why']['label']), ('Down', 'Blueprints report it Down'))
    return f


def check_structured_reasons_and_the_older_fallback(chart):
    """core-provider's structured reasons (proposed, 2.13.155 at the earliest): the reason names the
    Why label when present; no reason (an older core-provider) falls back to the message prefixes and
    to status.version. VersionTooOld is Ready=False on a Healthy connection: the pill says Below 1.36."""
    f = []
    msg = 'x: y'
    cases = [
        ('CredentialsUnreadable', 'Down', 'Credentials unreadable', 'Down'),
        ('AuthFailed', 'Down', 'Credential rejected', 'Down'),
        ('Unreachable', 'Down', 'Unreachable', 'Down'),
        ('CredentialsNotExplicit', 'Down', 'Credential not in the Secret', 'Down'),
    ]
    for reason, conn, label, pill in cases:
        # the message must NOT decide when a reason is there: give it the OTHER prefix's words
        out, _ = run(chart, [target('t', conn, 'v1.36.0', probed_ago=5, msg='cannot build target clients: z', reason=reason)], [], {}, {'health': 'all'})
        r = out['rows'][0]
        expect(f, reason, (r['healthLabel'], r['why']['label'], r['why']['text']), (pill, label, 'cannot build target clients: z'))
    # core-provider 2.13.183: a kubeconfig whose credential is not in the Secret. Its Why label is catalog-keyed, the card's first step is its own, and an unknown reason is still the message.
    out, _ = run(chart, [target('t', 'Down', 'v1.36.0', probed_ago=5, msg='refused: users[0].exec', reason='CredentialsNotExplicit')], [], {}, {'health': 'all'})
    r = out['rows'][0]
    expect(f, 'CredentialsNotExplicit: the Why label has its own key, the cause its own step, the card edits the credential',
           (r['why']['key'], r['cause'], r['credentialCause'], r['step']),
           ('app.clusters.why.credentials-not-explicit', 'CredentialsNotExplicit', True, 'Store the credential in the Secret: a token, a client certificate and its key (client-certificate-data and client-key-data), or a token and a server.'))
    out, _ = run(chart, [target('t', 'Down', 'v1.36.0', probed_ago=5, msg='something new said', reason='SomeFutureReason')], [], {}, {'health': 'all'})
    r = out['rows'][0]
    expect(f, 'an unknown reason: the message, no credential cause', (r['why']['label'], r['credentialCause']), ('something new said', False))
    out, _ = run(chart, [target('t', 'Healthy', 'v1.37.0', probed_ago=5, ready='False', reason='VersionTooOld', msg='Kubernetes v1.35.2 is below 1.36')], [], {}, {'health': 'all'})
    r = out['rows'][0]
    expect(f, 'VersionTooOld on a Healthy connection (the version itself says nothing)',
           (r['health'], r['healthLabel'], r['healthColor'], r['why']['label'], r['why']['tag'], r['why']['color'], r['why']['text']),
           ('healthy', 'Below 1.36', 'orange', 'Below 1.36', True, 'orange', 'Kubernetes v1.35.2 is below 1.36'))
    tbl = widget_data(chart, 'Table', 'clusters-table', out, {'health': 'all'}, 'table (VersionTooOld)')
    cells = {c['valueKey']: c for c in tbl['dataSource'][0]}
    expect(f, 'table: the Health pill is the orange Below 1.36', (cells['health']['stringValue'], cells['health']['color']), ('Below 1.36', 'orange'))
    out, _ = run(chart, [target('t', 'Healthy', 'v1.37.0', probed_ago=5, ready='False', reason='TargetIsHub', msg='kube-system UID equals the hub\'s')], [], {}, {'health': 'all'})
    r = out['rows'][0]
    expect(f, 'TargetIsHub: its own Why label, with the message as the tooltip', (r['why']['label'], r['why']['tag'], r['why']['color'], r['why']['text']),
           ("This platform's own cluster", True, 'orange', "This is the platform's own cluster: deploy here with a local blueprint. kube-system UID equals the hub's"))
    out, _ = run(chart, [target('t', 'Healthy', 'v1.37.0', probed_ago=5, reason='Available')], [], {}, {'health': 'all'})
    expect(f, 'Available is Healthy, probed', (out['rows'][0]['healthLabel'], out['rows'][0]['why']['label']), ('Healthy', 'Probed {ago:' + ts(5) + '}'))
    # No reason at all (an older core-provider): the message prefixes and the version, as before.
    old = target('t', 'Down', 'v1.36.0', probed_ago=5, msg=DISCOVERY)
    for c in old['status']['conditions']:
        c.pop('reason')
    out, _ = run(chart, [old], [], {}, {'health': 'all'})
    expect(f, 'no reason: the prefix fallback', out['rows'][0]['why']['label'], 'Discovery failed')
    old = target('t', 'Healthy', 'v1.35.1', probed_ago=5)
    for c in old['status']['conditions']:
        c.pop('reason')
    out, _ = run(chart, [old], [], {}, {'health': 'all'})
    expect(f, 'no reason: below 1.36 from status.version', (out['rows'][0]['healthLabel'], out['rows'][0]['why']['label']), ('Below 1.36', 'Below 1.36'))
    # An unknown reason is not a label: the message prefix decides, then the message.
    out, _ = run(chart, [target('t', 'Down', 'v1.36.0', probed_ago=5, msg='something else', reason='SomethingNew')], [], {}, {'health': 'all'})
    expect(f, 'an unrecognised reason falls back to the message', out['rows'][0]['why']['label'], 'something else')
    return f


def check_search_and_routes(chart):
    f = []
    targets, cds, comps = fleet()
    out, _ = run(chart, targets, cds, comps, {'health': 'all', 'q': ' PROD '})
    expect(f, 'search is case-insensitive over name, narrows the whole page', [r['name'] for r in out['rows']], ['prod-us', 'prod-eu'])
    expect(f, 'search narrows the figures', [s['value'] for s in out['stats']][:4], ['1', '1', '0', '1'])
    expect(f, 'routes keep the search (trimmed)', out['stats'][1]['route'], '/clusters?health=down&q=PROD')
    out, _ = run(chart, targets, cds, comps, {'health': 'all', 'q': 'team-payments'})
    expect(f, 'search matches the namespace', [r['name'] for r in out['rows']], ['edge-milan', 'staging'])
    out, _ = run(chart, targets, cds, comps, {'health': 'all', 'q': 'Below 1.36'})
    expect(f, 'search matches the why label', [r['name'] for r in out['rows']], ['lab-35'])
    out, _ = run(chart, targets, cds, comps, {'q': 'nothing like it'})
    expect(f, 'a search that matches nothing says so', (out['matched'], out['emptyTitle'], out['emptyText']),
           (0, 'No cluster matches "nothing like it".', 'Clear the search to see every cluster.'))
    out, _ = run(chart, targets, cds, comps, {'health': 'all', 'view': 'table', 'q': 'prod'})
    expect(f, 'routes keep the table view', out['stats'][0]['route'], '/clusters?view=table&q=prod')
    expect(f, 'routes keep the cards view, with a health', out['stats'][1]['route'], '/clusters?health=down&view=table&q=prod')
    expect(f, 'the view is echoed', out['view'], 'table')
    expect(f, 'one card per cluster: where it is, and the why',
           [(c['name'], c['label'], c['meta'], c['foot'], c['tone'], c['href']) for c in out['cards']][:2],
           [('prod-us', 'Down', 'krateo-system · v1.36.1 · 3 compositions', 'Discovery failed', 'failed', '/clusters/krateo-system/prod-us'),
            ('prod-eu', 'Healthy', 'krateo-system · v1.36.2 · 5 compositions', 'Probed {ago:' + ts(40) + '}', 'healthy', '/clusters/krateo-system/prod-eu')])
    expect(f, 'each card says the first step of its diagnosis ("Next:"), none for a healthy one',
           [(c['name'], c['next']) for c in out['cards']][:2],
           [('prod-us', 'Check the API server address in the kubeconfig is still the cluster’s address.'), ('prod-eu', '')])
    expect(f, 'the card line is a keyed sentence (frontend A10): the same step key as the cluster page, with its values',
           [(c['name'], c['nextKey'], c['nextParams']) for c in out['cards']][:2], [('prod-us', 'app.clusters.step.api-address', {}), ('prod-eu', '', {})])
    expect(f, 'tile titles and captions are keyed (frontend A10), with their values',
           [(t['titleKey'], t['captionKey']) for t in out['stats']],
           [('app.clusters.tile.title-attention', 'app.clusters.tile.caption-attention'), ('app.clusters.tile.title-down', 'app.clusters.tile.caption-down-names'),
            ('app.clusters.tile.title-unknown', 'app.clusters.tile.caption-unknown-none'), ('app.clusters.tile.title-healthy', 'app.clusters.tile.caption-healthy-oldest'),
            ('app.clusters.tile.title-remote', 'app.clusters.tile.caption-remote-down')])
    expect(f, 'the Down caption passes the names and how many more; the remote caption the count', (out['stats'][1]['captionParams'], out['stats'][4]['captionParams']), ({'names': 'prod-us', 'more': 0}, {'count': 3}))
    cards2 = {c['name']: c for c in out['cards']}
    expect(f, 'a card meta line is one key with namespace, version and the composition count', (cards2['prod-us']['metaKey'], cards2['prod-us']['metaParams']),
           ('app.clusters.card.meta', {'namespace': 'krateo-system', 'version': 'v1.36.1', 'compositions': 3}))
    expect(f, 'a card why line: a known reason is a key; Probed carries its time token as a value; an unknown message has no key',
           (cards2['prod-us']['footKey'], cards2['prod-eu']['footKey'], cards2['prod-eu']['footParams']['probed'].startswith('{ago:')),
           ('app.clusters.why.discovery-failed', 'app.clusters.why.probed', True))
    cred = {c['name']: c['credentialCause'] for c in out['cards']}
    expect(f, 'Edit credentials shows on a card only for a credential cause (the Listy reads the string "true")', (cred['prod-us'], cred['prod-eu']), ('false', 'false'))
    ac, _ = run(chart, [target('auth', 'Down', 'v1.36.0', probed_ago=5, msg=REJECTED_MSG, reason='AuthFailed'), target('net', 'Down', 'v1.36.0', probed_ago=5, msg=DISCOVERY, reason='Unreachable')], [], {}, {'health': 'all'})
    expect(f, 'AuthFailed: Edit credentials; Unreachable: none', {c['name']: c['credentialCause'] for c in ac['cards']}, {'auth': 'true', 'net': 'false'})
    # The caller's own access, per cluster: a NO disables the action with its reason, a yes or an unevaluated review leaves it enabled.
    for label, mp, want in (('refused on one', {('krateo-system', 'auth'): False, ('krateo-system', 'net'): True}, {'auth': 'true', 'net': 'false'}),
                            ('allowed', {('krateo-system', 'auth'): True}, {'auth': 'false', 'net': 'false'}),
                            ('the review could not be evaluated', {('krateo-system', 'auth'): Err(UNAVAILABLE_503)}, {'auth': 'false', 'net': 'false'}),
                            ('never asked', None, {'auth': 'false', 'net': 'false'})):
        o, d = run(chart, [target('auth', 'Down', 'v1.36.0', probed_ago=5, msg=REJECTED_MSG, reason='AuthFailed'), target('net', 'Down', 'v1.36.0', probed_ago=5, msg=DISCOVERY, reason='Unreachable')], [], {}, {'health': 'all'}, may_patch=mp)
        expect(f, f'Edit credentials, {label}: cannotPatch per card', {c['name']: c['cannotPatch'] for c in o['cards']}, want)
    # An access stage answers per element, and each entry names its own namespace and name: the same cluster name in two namespaces is two answers, never one.
    two = [target('twin', 'Down', 'v1.36.0', probed_ago=5, msg=REJECTED_MSG, reason='AuthFailed'), target('twin', 'Down', 'v1.36.0', probed_ago=5, msg=REJECTED_MSG, reason='AuthFailed', ns='team-payments')]
    o, d = run(chart, two, [], {}, {'health': 'all'}, may_patch={('krateo-system', 'twin'): False, ('team-payments', 'twin'): True})
    expect(f, 'Edit credentials: the answer of each namespace is matched on its own namespace and name', {(c['namespace'], c['name']): c['cannotPatch'] for c in o['cards']},
           {('krateo-system', 'twin'): 'true', ('team-payments', 'twin'): 'false'})
    o, d = run(chart, two, [], {}, {'health': 'all'}, may_patch={('krateo-system', 'twin'): Err(UNAVAILABLE_503), ('team-payments', 'twin'): False})
    expect(f, 'Edit credentials: one check failed (an error entry, no result) leaves that card enabled and does not touch the other', {(c['namespace'], c['name']): c['cannotPatch'] for c in o['cards']},
           {('krateo-system', 'twin'): 'false', ('team-payments', 'twin'): 'true'})
    o, d = run(chart, [], [], {}, {'health': 'all'}, may_patch={})
    expect(f, 'Edit credentials: no cluster is no check (an empty iterator answers an empty list) and no card; the one question about the blueprints stays', ([x for x in d if x.startswith('access:')], o['cards']), (['access:list:compositiondefinitions:'], []))
    expect(f, 'one review per cluster, as the caller, patch on that target (the request the edit form makes)',
           [d for d in dialled_reviews(chart)], [('PATCH-access', 'kubernetestargets')])
    lc = widget_data(chart, 'Listy', 'clusters-cards', ac, {'health': 'all'}, 'cards (edit credentials)')
    it = lc['itemTemplate']
    expect(f, 'the card action is Edit credentials, visible by credentialCause, and opens the edit form with the row as its route params',
           (it['rowActions'][0]['actionId'], it['rowActions'][0]['visibleWhenKey'], lc['actions']['openDrawer'][0]['resourceRefId'], lc['actions']['openDrawer'][0]['extras']),
           ('edit-creds', 'credentialCause', 'edit-form', {'namespace': 'namespace', 'name': 'name'}))
    cause = {r['name']: (r['cause'], r['credentialCause']) for r in out['rows']}
    expect(f, 'the cause is the one the cluster page reads (a Down cluster with the older prefix, a healthy one with none)',
           (cause['prod-us'], cause['prod-eu']), (('DiscoveryFailed', False), ('', False)))
    out, _ = run(chart, targets, cds, comps, {'health': 'nope'})
    expect(f, 'a ?health= that is not one', (out['healthValid'], out['matched'], out['emptyTitle']),
           (False, 0, 'That isn’t a health state'))
    for h, title in (('down', 'No cluster is Down.'), ('unknown', 'No cluster’s health is Unknown.'), ('healthy', 'No cluster is Healthy.')):
        t = {'down': [target('a', 'Healthy', 'v1.36.0', probed_ago=5)], 'unknown': [target('a', 'Healthy', 'v1.36.0', probed_ago=5)],
             'healthy': [target('a', 'Down', 'v1.36.0', probed_ago=5, msg=DISCOVERY)]}[h]
        out, _ = run(chart, t, [], {}, {'health': h})
        expect(f, f'an empty {h} chip', (out['matched'], out['emptyTitle']), (0, title))
    return f


def check_empty_registry(chart):
    f = []
    out, _ = run(chart, [], [], {})
    expect(f, 'nothing registered: counts, not failed', (out['registry'], out['failed'], out['matched']), (0, False, 0))
    expect(f, 'the sentence says what the registry is for; the how-to is the checklist beside it, not this sentence',
           (out['emptyTitle'], 'Everything runs on this platform' in out['emptyText'], 'Kubernetes 1.36' in out['emptyText'], 'Register cluster' in out['emptyText']),
           ('No cluster is registered yet.', True, False, False))
    expect(f, 'an unlisted cluster is not claimed away', 'may not list' in out['emptyText'], True)
    expect(f, 'the Ask prompt says so', urllib.parse.parse_qs(out['askHref'].partition('?')[2])['ask'][0].startswith('No cluster is registered on this platform yet.'), True)
    # The page root: header, then the checklist card. No toolbar, no figures.
    page = widget_data(chart, 'Flex', 'page-clusters', out, {}, 'page (nothing registered)')
    expect(f, 'page: header, then the checklist', ids(page['items']), ['clusters-page-header', 'clusters-empty-checklist'])
    hdr = widget_data(chart, 'PageHeader', 'clusters-page-header', out, {}, 'header (nothing registered)')
    expect(f, 'nothing registered: the header has no Register cluster, the checklist has its own button', (ids(hdr['items']), 'register-cluster' in ids(widget_data(chart, 'Card', 'clusters-empty-checklist', out, {}, 'checklist (header)')['items'])), (['clusters-ask-agentiko'], True))
    targets, cds, comps = fleet()
    out2, _ = run(chart, targets, cds, comps)
    expect(f, 'something registered: the header keeps Register cluster', ids(widget_data(chart, 'PageHeader', 'clusters-page-header', out2, {}, 'header (registered)')['items']), ['clusters-ask-agentiko', 'register-cluster'])
    res = widget_data(chart, 'Result', 'clusters-empty', out, {}, 'empty')
    expect(f, 'result (the one built in jq): info, titled, with the text', (res['status'], res['title'], res['subTitle'] == out['emptyText']), ('info', 'No cluster is registered yet.', True))
    intro = widget_data(chart, 'Result', 'clusters-empty-intro', out, {}, 'empty intro')
    expect(f, 'intro (static, keyed): the same title and sentence, with the catalog keys',
           (intro['status'], intro['title'], intro['subTitle'] == out['emptyText'], intro['titleKey'], intro['subTitleKey']),
           ('info', 'No cluster is registered yet.', True, 'app.clusters.empty.title', 'app.clusters.empty.subtitle'))
    # The checklist: the sentence, the steps with the exact command, and the button inside the message.
    card = widget_data(chart, 'Card', 'clusters-empty-checklist', out, {}, 'checklist')
    expect(f, 'checklist: the sentence, the steps, then the button', ids(card['items']), ['clusters-empty-intro', 'clusters-empty-steps', 'register-cluster'])
    steps = widget_data(chart, 'Markdown', 'clusters-empty-steps', out, {}, 'steps')
    cmd = steps['markdownParams']['command']
    expect(f, 'the steps carry the exact command, from the one define, as a parameter and in the fallback text',
           (cmd.splitlines()[0].startswith('kubectl create secret generic '), '--from-file=kubeconfig=' in cmd, cmd in steps['markdown'], '{command}' in steps['markdown'],
            steps['markdownKey']), (True, True, True, False, 'app.clusters.empty.steps'))
    expect(f, 'the command\'s key is the register form\'s default Secret key',
           ('secretKey: \\"kubeconfig\\"' in json.dumps(chart.get('Form', 'register-cluster')), '--from-file=kubeconfig=' in cmd), (True, True))
    return f


def check_a_failed_read_is_not_an_empty_registry(chart):
    f = []
    for label, err, status_, title, subtitle_has in (
            ('503', UNAVAILABLE_503, 'error', 'The clusters couldn’t be read.', 'Nothing was changed'),
            ('404', NOT_SERVED, 'info', 'Remote clusters are not available on this platform', 'manages remote clusters'),
            ('403', DENIED, 'warning', 'Your access to clusters couldn’t be confirmed', 'doesn’t mean there are no clusters')):
        out, _ = run(chart, Err(err), [cd('x', 'prod-us', 'Down')], {})
        expect(f, f'{label}: failed', (out['failed'], out['registry']), (True, 0))
        expect(f, f'{label}: the sentence', (out['unavailable']['status'], out['unavailable']['title']), (status_, title))
        expect(f, f'{label}: says why', subtitle_has in out['unavailable']['subTitle'], True)
        page = widget_data(chart, 'Flex', 'page-clusters', out, {}, f'page ({label})')
        expect(f, f'{label}: the page is the header and the sentence, no chips, no figures, no warning',
               ids(page['items']), ['clusters-page-header', 'clusters-unavailable'])
        res = widget_data(chart, 'Result', 'clusters-unavailable', out, {}, f'unavailable ({label})')
        expect(f, f'{label}: result', (res['status'], res['title']), (status_, title))
        expect(f, f'{label}: no warning is claimed over a failed read', out['partial']['show'], False)
    out, _ = run(chart, Err(UNAVAILABLE_503), [], {})
    expect(f, 'the 503 sentence is the frame\'s', out['unavailable']['subTitle'],
           'Nothing was changed. Reload the page in a minute; if it stays like this, tell an administrator.')
    prompt = urllib.parse.parse_qs(out['askHref'].partition('?')[2])['ask'][0]
    expect(f, 'the Ask prompt asks about the error', prompt,
           'The cluster registry could not be read (the read timed out). Explain what that error means and what an administrator has to fix.')
    return f


def check_partial_permission(chart):
    f = []
    # prod-us and prod-eu are visible; two blueprints the caller can read name clusters it cannot list.
    targets = [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40)]
    cds = [cd('web', 'prod-eu', 'Healthy', kind='Web'), cd('api', 'prod-us', 'Down', kind='Api'), cd('api2', 'prod-us', 'Down', kind='Api2'),
           cd('pay', 'staging', 'Healthy', ns='team-payments', kind='Pay')]
    out, _ = run(chart, targets, cds, {})
    expect(f, 'evidence: a blueprint names a cluster the list does not hold', out['partial']['show'], True)
    expect(f, 'the warning names each cluster once, with its namespace, and who fixes it', out['partial']['description'],
           'Blueprints you can see deploy to 2 clusters that this list does not show: prod-us (krateo-system), staging (team-payments). '
           'Your role may not be able to list clusters in those namespaces, or a cluster may have been removed. '
           'Ask an administrator for read access to Clusters in krateo-system and team-payments.')
    expect(f, 'it is a count of evidence, not of the registry', out['registry'], 1)
    page = widget_data(chart, 'Flex', 'page-clusters', out, {}, 'page (partial)')
    expect(f, 'page: the warning above the toolbar', ids(page['items']),
           ['clusters-page-header', 'clusters-partial', 'clusters-ask-access', 'clusters-toolbar', 'clusters-active-search', 'clusters-stats', 'clusters-main'])
    al = widget_data(chart, 'Alert', 'clusters-partial', out, {}, 'partial alert')
    expect(f, 'alert: a warning with its title, a fallback sentence and the message that carries the clusters as values',
           (al['type'], al['title'], al['description'].startswith('Blueprints you can see deploy to clusters'), al['descriptionParams'] == out['partial']['descriptionParams']),
           ('warning', 'You may not see every cluster', True, True))
    # One namespace.
    out, _ = run(chart, targets, [cd('api', 'prod-us', 'Down', kind='Api')], {})
    expect(f, 'one namespace says "that namespace"', 'in that namespace' in out['partial']['description'] and
           out['partial']['description'].endswith('Clusters in krateo-system.'), True)
    # No evidence, no warning.
    out, _ = run(chart, targets, [cd('web', 'prod-eu', 'Healthy', kind='Web')], {})
    expect(f, 'every named cluster is listed: no warning', out['partial']['show'], False)
    out, _ = run(chart, targets, [cd('lonely', 'prod-eu', 'Healthy', ns='team-payments', kind='Stray')], {})
    expect(f, 'the same name in another namespace is another cluster, so a hidden one', out['partial']['show'], True)
    out, _ = run(chart, targets, [], {})
    expect(f, 'no blueprint, no evidence: undecidable, so no warning', out['partial']['show'], False)
    # A failed blueprint read leaves every cluster "missing": say nothing.
    out, _ = run(chart, targets, Err(UNAVAILABLE_503), {})
    expect(f, 'a failed blueprint read: no warning', out['partial']['show'], False)
    many = [cd(f'b{i}', f'c{i}', 'Down', kind=f'K{i}') for i in range(7)]
    out, _ = run(chart, targets, many, {})
    expect(f, 'seven hidden: five named, the rest counted', 'c4 (krateo-system) and 2 more.' in out['partial']['description'], True)
    expect(f, 'the warning is a catalog message: the title, the sentence, and its values (count, clusters, more, namespaces)',
           (out['partial']['titleKey'], out['partial']['descriptionKey'], out['partial']['descriptionParams']['count'], out['partial']['descriptionParams']['more'], out['partial']['descriptionParams']['namespaceCount']),
           ('app.clusters.partial.title', 'app.clusters.partial.description', 7, 2, 1))
    al = widget_data(chart, 'Alert', 'clusters-partial', out, {}, 'partial alert (keys)')
    expect(f, 'the widget carries them', (al['titleKey'], al['descriptionKey'], al['descriptionParams']['clusters']), ('app.clusters.partial.title', 'app.clusters.partial.description', 'c0 (krateo-system), c1 (krateo-system), c2 (krateo-system), c3 (krateo-system), c4 (krateo-system)'))
    return f


def check_definitions_not_listable_are_unread_not_zero(chart):
    """A person who may read clusters but may not LIST the blueprints gets an empty `compdefs` (the user-access filter answers [] with no error), and the figures that
    depend on the definitions read 0 and "No composition ...". The caller's own access review (the stage mayListDefs, the one blueprints-list-state asks) tells the two apart."""
    f = []
    targets, _, _ = fleet()
    unread = {n: (None, None) for n in ('prod-us', 'edge-milan', 'lab-35', 'prod-eu', 'staging')}
    out, _ = run(chart, targets, [], {}, {'health': 'all'}, may_list_defs=False)
    expect(f, 'may not list the blueprints, none read: dashes, never 0', {r['name']: (r['blueprintCount'], r['compositionCount']) for r in out['rows']}, unread)
    st = {s['title']: s for s in out['stats']}
    expect(f, 'may not list the blueprints: Compositions remote could not be read', (st['Compositions remote']['value'], st['Compositions remote']['caption']), ('', 'could not be read'))
    out, _ = run(chart, targets, [], {}, {'health': 'all'}, may_list_defs=True)
    expect(f, 'CONTROL may list them and there are none: the figures are 0', {r['name']: (r['blueprintCount'], r['compositionCount']) for r in out['rows']}['prod-eu'], (0, 0))
    out_none, _ = run(chart, targets, [], {}, {'health': 'all'})
    expect(f, 'CONTROL no answer from the check: as before (0), a missing answer never blocks', {r['name']: (r['blueprintCount'], r['compositionCount']) for r in out_none['rows']}['prod-eu'], (0, 0))
    return f


def check_unread_counts_are_dashes(chart):
    f = []
    targets, cds, comps = fleet()
    out, _ = run(chart, targets, Err(UNAVAILABLE_503), {}, {'health': 'all'})
    expect(f, 'blueprints unread: a dash, never a 0',
           {r['name']: (r['blueprintCount'], r['compositionCount']) for r in out['rows']},
           {n: (None, None) for n in ('prod-us', 'edge-milan', 'lab-35', 'prod-eu', 'staging')})
    st = {s['title']: s for s in out['stats']}
    expect(f, 'Compositions remote could not be read', (st['Compositions remote']['value'], st['Compositions remote']['caption'],
                                                          st['Compositions remote']['color'], st['Compositions remote']['highlight']),
           ('', 'could not be read', 'orange', True))
    expect(f, 'health falls back to the probe alone', {r['name']: r['healthLabel'] for r in out['rows']}['prod-eu'], 'Healthy')
    prompt = urllib.parse.parse_qs(out['askHref'].partition('?')[2])['ask'][0]
    expect(f, 'the Ask prompt says the blueprints could not be read', 'could not be read (the read timed out), so each cluster' in prompt, True)
    out, _ = run(chart, targets, cds, Err(UNAVAILABLE_503), {'health': 'all'})
    expect(f, 'compositions unread, blueprints read: counts stay, compositions are dashes',
           {r['name']: (r['blueprintCount'], r['compositionCount']) for r in out['rows']}['prod-eu'], (2, None))
    tbl = widget_data(chart, 'Table', 'clusters-table', out, {'health': 'all'}, 'table (compositions unread)')
    cells = {c['valueKey']: c for c in tbl['dataSource'][3]}
    expect(f, 'the table shows dashes', (cells['blueprints']['stringValue'], cells['compositions']['stringValue']), ('2', '—'))
    return f


def check_widgets_draw_what_the_data_says(chart):
    f = []
    targets, cds, comps = fleet()
    ex = {'health': 'all'}
    out, _ = run(chart, targets, cds, comps, ex)
    page = widget_data(chart, 'Flex', 'page-clusters', out, ex, 'page (mixed)')
    expect(f, 'page: header, the warning (the stray blueprint), toolbar, figures, main', ids(page['items']),
           ['clusters-page-header', 'clusters-partial', 'clusters-ask-access', 'clusters-toolbar', 'clusters-active-search', 'clusters-stats', 'clusters-main'])
    card = widget_data(chart, 'Card', 'clusters-list-card', out, ex, 'list card (cards)')
    expect(f, 'card: the cards by default, as /compositions', ids(card['items']), ['clusters-cards'])
    ctable = widget_data(chart, 'Card', 'clusters-list-card', out | {'view': 'table'}, ex, 'list card (table)')
    expect(f, 'card: with ?view=table, the table', ids(ctable['items']), ['clusters-table'])
    empty = run(chart, [target('a', 'Healthy', 'v1.36.0', probed_ago=5)], [], {}, {})[0]
    cempty = widget_data(chart, 'Card', 'clusters-list-card', empty, {}, 'list card (empty chip)')
    expect(f, 'card: a chip with none says why', ids(cempty['items']), ['clusters-empty', 'clusters-show-all'])
    main = widget_data(chart, 'Row', 'clusters-main', out, ex, 'main (a cluster is Down)')
    expect(f, 'main: the clusters and the Down-longest card, two thirds and one', [(i['resourceRefId'], i['size']) for i in main['items']],
           [('clusters-list-card', 16), ('clusters-down-longest-card', 8)])
    calm = run(chart, [target('a', 'Healthy', 'v1.36.0', probed_ago=5)], [], {}, ex)[0]
    main = widget_data(chart, 'Row', 'clusters-main', calm, ex, 'main (nothing Down)')
    expect(f, 'main: nothing Down, the clusters take the whole width', [(i['resourceRefId'], i['size']) for i in main['items']], [('clusters-list-card', 24)])
    for gone in ('clusters-by-health-card', 'clusters-side', 'clusters-health-chips', 'clusters-health-group'):
        try:
            chart.get({'clusters-by-health-card': 'Card', 'clusters-side': 'Flex', 'clusters-health-chips': 'Listy', 'clusters-health-group': 'Flex'}[gone], gone)
            expect(f, f'{gone} is gone', True, False)
        except (LookupError, KeyError):
            pass
    downv = run(chart, targets, cds, comps, {'health': 'down'})[0]
    show = widget_data(chart, 'Markdown', 'clusters-show-all', downv, ex | {'health': 'down'}, 'show all')
    expect(f, 'Show all: the count and the route are parameters, the text is the fallback', (show['markdownKey'], show['markdownParams'], show['markdown']),
           ('app.clusters.list.show-all', {'count': 4, 'route': '/clusters?health=all'}, 'Some clusters are hidden by this filter. [Show all](/clusters?health=all)'))
    withall = run(chart, targets, cds, comps, {})[0]
    lc = widget_data(chart, 'Card', 'clusters-list-card', withall, ex, 'list card (hidden)')
    expect(f, 'the list card ends with Show all while the state leaves clusters out', ids(lc['items']), ['clusters-cards', 'clusters-show-all'])
    lc = widget_data(chart, 'Card', 'clusters-list-card', run(chart, targets, cds, comps, {'health': 'all'})[0], ex, 'list card (all)')
    expect(f, 'under All no Show all', ids(lc['items']), ['clusters-cards'])
    tbl = widget_data(chart, 'Table', 'clusters-table', out, ex, 'table')
    expect(f, 'table: columns', [c['title'] for c in tbl['columns']], ['Name', 'Health', 'Namespace', 'Kubernetes', 'Blueprints', 'Compositions', 'Why'])
    first = {c['valueKey']: c for c in tbl['dataSource'][0]}
    expect(f, 'table: the Down row', (first['name']['stringValue'], first['health']['stringValue'], first['health']['color'],
                                      first['namespace']['stringValue'], first['version']['stringValue'],
                                      first['blueprints']['stringValue'], first['compositions']['stringValue']),
           ('prod-us', 'Down', 'red', 'krateo-system', 'v1.36.1', '2', '3'))
    expect(f, 'table: Why is the short label, the full message its tooltip',
           (first['why']['stringValue'], first['why']['tooltip'], first['why']['kind']), ('Discovery failed', DISCOVERY, 'jsonSchemaType'))
    lab = {c['valueKey']: c for c in [r for r in tbl['dataSource'] if r[0]['stringValue'] == 'lab-35'][0]}
    expect(f, 'table: Below 1.36 is an orange tag', (lab['why']['kind'], lab['why']['stringValue'], lab['why']['color']), ('tag', 'Below 1.36', 'orange'))
    eu = {c['valueKey']: c for c in [r for r in tbl['dataSource'] if r[0]['stringValue'] == 'prod-eu'][0]}
    expect(f, 'table: a Probed label has no tooltip of its own', 'tooltip' in eu['why'], False)
    mil = {c['valueKey']: c for c in [r for r in tbl['dataSource'] if r[0]['stringValue'] == 'edge-milan'][0]}
    expect(f, 'table: no version is a dash', mil['version']['stringValue'], '—')
    expect(f, 'table: a row opens the cluster by namespace and name', tbl['rowNavigateTo'], '/clusters/{namespace}/{name}')
    expect(f, 'table: every row carries both route params as cells, so the placeholders resolve',
           [r for r in tbl['dataSource'] if not {'name', 'namespace'} <= {c['valueKey'] for c in r}], [])
    stats = widget_data(chart, 'Listy', 'clusters-stats', out, ex, 'stats')
    expect(f, 'stats: five tiles, the health states first', [s['title'] for s in stats['dataSource']],
           ['Needs attention', 'Down', 'Unknown', 'Healthy', 'Compositions remote'])
    dl = widget_data(chart, 'Listy', 'clusters-down-longest', out, ex, 'down longest')
    expect(f, 'down longest: a row', [(d['name'], d['href']) for d in dl['dataSource']], [('prod-us', '/clusters/krateo-system/prod-us')])
    cards = widget_data(chart, 'Listy', 'clusters-cards', out, ex, 'cards')
    expect(f, 'cards: five', len(cards['dataSource']), 5)
    sv = widget_data(chart, 'Segmented', 'clusters-view', out, ex, 'view switch')
    expect(f, 'view switch: the compositions root\'s param, default and values', (sv['queryParam'], sv['defaultValue'], [o['value'] for o in sv['options']]), ('view', 'summary', ['summary', 'table']))
    widget_data(chart, 'Input', 'clusters-search', out, ex, 'search')
    widget_data(chart, 'PageHeader', 'clusters-page-header', out, ex, 'header')
    return f


def check_header_and_asks_are_unchanged(chart):
    f = []
    header = chart.get('PageHeader', 'clusters-page-header')['spec']['widgetData']
    expect(f, 'header: Ask Agentiko, then Register cluster as the single primary', ids(header['items']),
           ['clusters-ask-agentiko', 'register-cluster'])
    reg = chart.get('Button', 'register-cluster')['spec']['widgetData']
    ask = chart.get('Button', 'clusters-ask-agentiko')['spec']['widgetData']
    expect(f, 'Register is primary and Ask is outlined (it turns primary only when Register is left out: see the test of the type template)', (reg['type'], ask.get('type')), ('primary', 'default'))
    return f


def check_register_follows_the_authorizer(chart):
    """The Register entry is the caller's own access, asked of the authorizer (the namespaces where the caller may
    create kubernetestargets), and is greyed out with its reason only on an explicit no. A read that failed says nothing,
    so the entry stays. The empty registry's sentence stops pointing at a button that is not there."""
    f = []
    targets, cds, comps = fleet()
    cases = [('may register in a namespace', ('krateo-system',), True, ['clusters-ask-agentiko', 'register-cluster']),
             ('may register in several', ('krateo-system', 'team-payments'), True, ['clusters-ask-agentiko', 'register-cluster']),
             ('may register nowhere', (), False, ['clusters-ask-agentiko', 'register-cluster']),
             ('the authorizer could not say', Err(UNAVAILABLE_503), True, ['clusters-ask-agentiko', 'register-cluster'])]
    for label, register, may, want in cases:
        out, _ = run(chart, targets, cds, comps, register=register)
        expect(f, f'{label}: mayRegister', out['mayRegister'], may)
        hdr = widget_data(chart, 'PageHeader', 'clusters-page-header', out, {}, f'header ({label})')
        expect(f, f'{label}: the header\'s actions', ids(hdr['items']), want)
        reg = widget_data(chart, 'Button', 'register-cluster', out, {}, f'Register ({label})')
        expect(f, f'{label}: Register is greyed only on an explicit no, with its reason', (reg['disabled'], reg['disabledReasonKey']), (not may, 'app.clusters.empty.no-permission'))
    for label, register, want in (('nowhere to register', (), ['clusters-empty-intro', 'clusters-empty-steps', 'clusters-empty-no-permission']),
                                  ('may register', ('krateo-system',), ['clusters-empty-intro', 'clusters-empty-steps', 'register-cluster']),
                                  ('the authorizer could not say', Err(UNAVAILABLE_503), ['clusters-empty-intro', 'clusters-empty-steps', 'register-cluster'])):
        out, _ = run(chart, [], [], {}, register=register)
        card = widget_data(chart, 'Card', 'clusters-empty-checklist', out, {}, f'checklist ({label})')
        expect(f, f'{label} and nothing registered: the checklist ends in the button, or in the sentence that says there is none', ids(card['items']), want)
        expect(f, f'{label}: the sentence never points at a button above', 'above' in out['emptyText'], False)
    para = chart.get('Paragraph', 'clusters-empty-no-permission')['spec']['widgetData']
    expect(f, 'the no-permission sentence is as it was, with a key', (para['text'], para['textKey']),
           ('Your role may not register a cluster; ask an administrator to.', 'app.clusters.empty.no-permission'))
    return f


def check_every_widget_declares_the_filter_keys(chart):
    """lint-keyextras covers this from the repo root; this keeps the local reading honest too."""
    f = []
    root = chart.get('Flex', 'page-clusters')
    expect(f, 'filter-keys annotation', root['metadata']['annotations']['krateo.io/filter-keys'], ','.join(EXTRAS_KEYS))
    expect(f, 'root keyExtras', root['spec']['keyExtras'], EXTRAS_KEYS)
    for d in chart.docs:
        if str(d.get('apiVersion', '')).startswith('widgets.templates.krateo.io') and d['metadata']['name'].startswith('clusters-') \
                and not d['metadata']['name'].startswith('clusters-register'):
            expect(f, f'{d["kind"]} {d["metadata"]["name"]} keyExtras', d['spec'].get('keyExtras'), EXTRAS_KEYS)
    return f


def check_used_by_is_the_blueprint_count_when_present(chart):
    f = []
    targets, cds, comps = fleet()
    counts = lambda out: {r['name']: r['blueprintCount'] for r in out['rows']}
    out, _ = run(chart, targets, cds, comps, {'health': 'all'})
    absent = counts(out)
    expect(f, 'absent everywhere (a core-provider before 2.13.155): the scan of the definitions the caller may list',
           absent, {'prod-us': 2, 'prod-eu': 2, 'staging': 1, 'edge-milan': 0, 'lab-35': 1})
    ub = lambda n, names=None, trunc=False: {'definitionCount': n, 'definitions': [{'name': x} for x in (names or [])], 'truncated': trunc, 'observedAt': ts(30)}
    # prod-eu carries usedBy (5 definitions; the caller can see 2 of them), prod-us carries usedBy 0 (the scan sees 2),
    # lab-35 a truncated list; the others carry none. A target with usedBy shows ITS count, one without the scan's.
    mixed = [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40, used_by=ub(5, ['a', 'b', 'c', 'd', 'e'])),
             target('prod-us', 'Down', 'v1.36.1', probed_ago=14 * 60, msg=DISCOVERY, down_ago=14 * 60, used_by=ub(0)),
             targets[2], targets[3],
             target('lab-35', 'Healthy', 'v1.35.5', probed_ago=30, used_by=ub(130, ['x'] * 100, True))]
    out, _ = run(chart, mixed, cds, comps, {'health': 'all'})
    expect(f, 'usedBy where present, the scan where not; never both', counts(out),
           {'prod-us': 0, 'prod-eu': 5, 'staging': 1, 'edge-milan': 0, 'lab-35': 130})
    tbl = widget_data(chart, 'Table', 'clusters-table', out, {'health': 'all'}, 'table (usedBy)')
    cells = {r[0]['stringValue']: {c['valueKey']: c['stringValue'] for c in r} for r in tbl['dataSource']}
    expect(f, 'the table shows the same figure', {n: c['blueprints'] for n, c in cells.items()},
           {'prod-us': '0', 'prod-eu': '5', 'staging': '1', 'edge-milan': '0', 'lab-35': '130'})
    # A definition-less read does not blank a count usedBy supplies; one without usedBy still goes to a dash.
    out, _ = run(chart, mixed, Err(UNAVAILABLE_503), {}, {'health': 'all'})
    expect(f, 'definitions unread: usedBy still counts, the scan\'s dash stays a dash', counts(out),
           {'prod-us': 0, 'prod-eu': 5, 'staging': None, 'edge-milan': None, 'lab-35': 130})
    # Health is not usedBy's to say: prod-eu is Healthy by its own probe, and a usedBy of 5 does not make a never-probed
    # target Healthy through the definitions it cannot see.
    never = [target('edge-milan', ns='team-payments', used_by=ub(3, ['a', 'b', 'c']))]
    out, _ = run(chart, never, [], {}, {'health': 'all'})
    expect(f, 'a never-probed target with usedBy stays Unknown', {r['name']: (r['healthLabel'], r['blueprintCount']) for r in out['rows']},
           {'edge-milan': ('Unknown', 3)})
    return f


def shared_kind_fleet():
    """One chart on two clusters: a definition per cluster, BOTH serving the one kind. One instance each, and a third applied by
    hand (no definition labels) whose status.placement names cluster-b."""
    targets = [target('cluster-a', 'Healthy', 'v1.36.2', probed_ago=40), target('cluster-b', 'Down', 'v1.36.1', probed_ago=900, msg=DISCOVERY, down_ago=900)]
    cds = [cd('def-a', 'cluster-a', 'Healthy', kind='Shared'), cd('def-b', 'cluster-b', 'Down', kind='Shared')]
    items = [dict(comp('comp-a', 'Shared'), metadata={'uid': 'comp-a', 'name': 'comp-a', 'namespace': 'krateo-system',
                                                      'labels': {'krateo.io/composition-definition-name': 'def-a', 'krateo.io/composition-definition-namespace': 'krateo-system'}}),
             dict(comp('comp-b', 'Shared'), metadata={'uid': 'comp-b', 'name': 'comp-b', 'namespace': 'krateo-system',
                                                      'labels': {'krateo.io/composition-definition-name': 'def-b', 'krateo.io/composition-definition-namespace': 'krateo-system'}})]
    return targets, cds, items


def check_two_definitions_of_one_kind_count_apart(chart):
    """A composition is on the cluster ITS definition names, not on every cluster of the definitions that share its kind."""
    f = []
    targets, cds, items = shared_kind_fleet()
    path = '/apis/composition.krateo.io/v1-2-0/shareds'
    out, _ = run(chart, targets, cds, {path: items}, {'health': 'all'})
    expect(f, 'each cluster counts its own composition', {r['name']: r['compositionCount'] for r in out['rows']}, {'cluster-a': 1, 'cluster-b': 1})
    expect(f, 'remote total counts each once, one of them on a Down cluster',
           [(s['value'], s['caption']) for s in out['stats'] if s['title'] == 'Compositions remote'], [('2', '1 on a Down cluster')])
    expect(f, 'Down longest: one composition on the Down cluster', [(d['name'], d['why'].endswith(' · 1 composition on it')) for d in out['downLongest']], [('cluster-b', True)])
    # Applied by hand: no labels. The owner is NOT RECORDED, so it is on no cluster, whatever its placement names.
    hand = dict(comp('comp-c', 'Shared', labelled=False), status={'placement': {'mode': 'Remote', 'target': 'cluster-b', 'state': 'TargetUnreachable'}})
    out, _ = run(chart, targets, cds, {path: items + [hand]}, {'health': 'all'})
    expect(f, 'an instance without labels is on no cluster', {r['name']: r['compositionCount'] for r in out['rows']}, {'cluster-a': 1, 'cluster-b': 1})
    return f


CHECKS = [check_mixed_health, check_two_definitions_of_one_kind_count_apart, check_why_labels_are_the_two_known_prefixes, check_structured_reasons_and_the_older_fallback, check_search_and_routes, check_empty_registry,
          check_a_failed_read_is_not_an_empty_registry, check_partial_permission, check_unread_counts_are_dashes, check_definitions_not_listable_are_unread_not_zero,
          check_widgets_draw_what_the_data_says, check_header_and_asks_are_unchanged, check_register_follows_the_authorizer, check_every_widget_declares_the_filter_keys,
          check_used_by_is_the_blueprint_count_when_present]


def main():
    args = sys.argv[1:]
    crds_dir = None
    if '--crds' in args:
        crds_dir = args[args.index('--crds') + 1]
    elif '--floor' in args:
        pinned = _load('pinned', 'lint-pinned-crds.py')
        version, crds_dir = pinned.floor_crds('clusters-page')
        print(f'validating against frontend-crds {version}, the floor clusters-page declares')
    chart = tbi.Chart(tbi.render(CHART_DIR))
    failed = 0
    for check in CHECKS:
        try:
            problems = check(chart)
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError, ValueError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    total = len(CHECKS)
    if crds_dir:
        total += 1
        problems = tbi.validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} resolved widgets validate against their CRDs')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}{"" if crds_dir else "; resolved widgets NOT validated (no --crds / --floor)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
