#!/usr/bin/env python3
"""The /clusters/{namespace}/{name} detail page, over the chart's OWN jq.

The page is one RESTAction (cluster-detail) read by a dozen widgets: the diagnosis Alerts, Overview and
Prerequisites, the blueprints, the compositions read from the HUB, and the Edit credentials and Retire
forms. This renders helm/clusters-page and runs the real programs (the RESTAction's steps and final
filter and every widgetDataTemplate) rather than keeping copies here: a test holding its own copy of the
jq passes while the chart drifts.

WHAT IT PINS, because each is a way the page could lie or a write could land wrong:
  - A cluster is a (namespace, name). Two KubernetesTargets of one name in two namespaces get two
    different pages; a blueprint counts toward a cluster only from the cluster's own namespace; the
    route carries both, and the old one-segment route is gone from every link in the chart.
  - The diagnosis keys on Ready.reason (CredentialsUnreadable, AuthFailed, Unreachable, VersionTooOld)
    and falls back, for a core-provider that writes none, to the two message prefixes it wrote, claiming
    no more than the prefix says. The message is always the detail, verbatim.
  - RemoteChartUnreachable is a blueprint's, not the cluster's: the page says so, names the blueprints
    and tags their rows. AuthnUnreachable is a hint, never drawn for a Down cluster.
  - The compositions are read from the HUB, as the caller, and attributed by the labels naming their
    blueprint. Nothing dials a spoke: no endpointRef, no `-endpoint` Secret, no cluster-compositions.
    On a Down cluster the card says "status may be stale", with no time, and the statuses read Unknown.
  - Retire: in use disables the primary and lists the impact; empty asks for the typed name (a pattern
    that matches that name and no other) and DELETEs the one KubernetesTarget, as the caller. It never
    touches a blueprint, a composition or a Secret.
  - The only writes the chart makes to a cluster are one PATCH and one DELETE of kubernetestargets, both
    addressed by the route's (namespace, name), and the chart ships no Role for them: the caller's own.
  - Edit and Retire are left out for a caller the authorizer refuses, and kept when it could not say.
  - A failed read is told apart from a cluster that is not there.

WHAT THIS CANNOT TEST: the userAccessFilter itself, the authorizer, and the apiserver's last word on a
write. This file covers the chart's half: what the page SAYS about what it got back and what its writes
SAY they will do.

With --crds DIR or --floor, every widget resolved here is validated against its CRD.
Usage: test-cluster-detail.py [--crds DIR | --floor]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--floor',), valued=('--crds',))
import copy
import glob
import datetime
import importlib.util
import json
import os
import re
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
EXTRAS_KEYS = ['namespace', 'name']

NOW = datetime.datetime(2026, 12, 1, 10, 0, 0, tzinfo=datetime.timezone.utc)
tbi.CLOCK = NOW.timestamp()


def ts(seconds_ago):
    return (NOW - datetime.timedelta(seconds=seconds_ago)).strftime('%Y-%m-%dT%H:%M:%SZ')


class Err:
    """A failed step: snowplow appends it to the step's errorKey list."""
    def __init__(self, value):
        self.value = value


class Raw:
    """A step whose response is one object (a SelfSubjectAccessReview), not a list."""
    def __init__(self, value):
        self.value = value


UNAVAILABLE_503 = {'kind': 'Status', 'apiVersion': 'v1', 'status': 'Failure', 'code': 503, 'reason': 'ServiceUnavailable', 'message': 'upstream timeout'}
DISCOVERY = 'target discovery failed: Get "https://34.89.12.7/version": dial tcp 34.89.12.7:443: i/o timeout'
EXPLICIT = 'kubeconfig user "admin" gets its credential from exec; remove users[0].user.exec'
CREDENTIALS = 'cannot build target clients: secret "prod-us-kubeconfig" key "kubeconfig" not found'
REJECTED = 'target discovery failed: the server has asked for the client to provide credentials'
SAR_YES = Raw({'status': {'allowed': True}})
SAR_NO = Raw({'status': {'allowed': False}})


def expect(f, what, got, want):
    if got != want:
        f.append(f'{what}: got {got!r}, want {want!r}')


def target(name, conn='', version='', probed_ago=None, ns='krateo-system', msg='', down_ago=None, reason=None, ready=None,
           secret=None, secret_ns=None, key='kubeconfig', rv=None, used_by=None,
           pc_reason=None, pc=None, deleting=False, finalizer=True, abandon=None, seed=None, seed_msg=''):
    """A KubernetesTarget as the apiserver serves it. A Down one carries Ready=False and the message
    core-provider writes; `reason` is its structured Ready.reason (2.13.155), absent for an older one."""
    st = {'connectionStatus': conn, 'version': version}
    if probed_ago is not None:
        st['lastProbeTime'] = ts(probed_ago)
    if rv:
        st['kubeconfigSecretResourceVersion'] = rv
    if ready is None:
        ready = 'False' if (conn == 'Down' or reason == 'VersionTooOld') else ('True' if conn == 'Healthy' else '')
    if ready:
        c = {'type': 'Ready', 'status': ready, 'lastTransitionTime': ts(down_ago if down_ago is not None else 3600)}
        if reason is not None:
            c['reason'] = reason
        elif ready == 'False':
            c['reason'] = 'Unavailable'
        if msg:
            c['message'] = msg
        st['conditions'] = [c]
    if used_by is not None:
        st['usedBy'] = used_by
    if pc_reason is not None:
        st.setdefault('conditions', []).append({'type': 'ProjectedCredentials', 'status': 'False' if pc_reason == 'ProjectedCredentialsLive' else ('Unknown' if pc_reason == 'ProjectedCredentialsUnknown' else 'True'),
                                                'reason': pc_reason, 'message': 'free text, never a contract'})
    if pc is not None:
        st['projectedCredentials'] = pc
    if seed is not None:
        st.setdefault('conditions', []).append({'type': 'SeedOwnership', 'reason': seed, 'message': seed_msg,
                                                'status': {'SeedObjectsOwned': 'True', 'SeedObjectsNotOwned': 'False'}.get(seed, 'Unknown')})
    meta = {'name': name, 'namespace': ns, 'creationTimestamp': ts(86400 * 3)}
    if deleting:
        meta['deletionTimestamp'] = ts(30)
    if finalizer and (deleting or pc_reason is not None):
        meta['finalizers'] = ['core.krateo.io/projected-credentials']
    if abandon is not None:
        meta['annotations'] = {'core.krateo.io/abandon-projected-credentials': abandon}
    return {'metadata': meta,
            'spec': {'kubeconfigRef': {'name': secret or name + '-kubeconfig', 'namespace': secret_ns or ns, 'key': key}}, 'status': st}


def cd(name, tgt, conn='', ns='krateo-system', kind=None, ver='1.4.2', plural=None, api='composition.krateo.io/v1-2-0',
       ready=None, reason=None, msg=''):
    st = {'target': {'connectionStatus': conn, 'version': ''}}
    if kind is not None:
        st.update({'kind': kind, 'resource': plural or kind.lower() + 's', 'apiVersion': api})
    if ready is not None:
        c = {'type': 'Ready', 'status': ready, 'reason': reason or ('Available' if ready == 'True' else 'Unavailable')}
        if msg:
            c['message'] = msg
        st['conditions'] = [c]
    spec = {'chart': {'version': ver}}
    if tgt is not None:
        spec['deploy'] = {'targetRef': {'name': tgt}}
    return {'metadata': {'name': name, 'namespace': ns}, 'spec': spec, 'status': st}


def comp(name, kind, blueprint, ns='krateo-system', bp_ns=None, ready='True', reason='Available', created_ago=3600,
         api=None, label=True):
    conds = []
    if ready is not None:
        conds.append({'type': 'Ready', 'status': ready, 'reason': reason})
    if api:
        conds.append({'type': 'ApiResolved', 'status': 'True' if api == 'True' else 'False', 'reason': 'Resolved' if api == 'True' else api})
    labels = {'krateo.io/composition-definition-name': blueprint, 'krateo.io/composition-definition-namespace': bp_ns or ns} if label else {}
    return {'apiVersion': 'composition.krateo.io/v1-0-0', 'kind': kind, 'metadata': {'name': name, 'namespace': ns, 'creationTimestamp': ts(created_ago), 'labels': labels},
            'status': {'conditions': conds}}


def expr(s):
    s = (s or '').strip()
    return s[2:-1] if s.startswith('${') and s.endswith('}') else None


def resolve(chart, responses, extras):
    """snowplow's resolution of RESTAction cluster-detail: a step's response under its name, its own
    filter over it, an iterator step once per element, a failed continueOnError step leaving only its
    errorKey list. `responses` maps a step name to raw items, Raw, Err, or (for `compositions`) a dict of
    path -> raw items. Returns (output, the paths it dialled)."""
    ra = chart.get('RESTAction', 'cluster-detail')
    data = copy.deepcopy(extras)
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
                # An `access` stage (snowplow #1730): the caller's own RBAC, no request; one `{verb, group, resource, namespace, name, allowed}` per element.
                # `responses[name]` is Raw (the answer: status.allowed), an Err (the stage failed: an error entry, no result) or absent (no answer).
                blk = {k: (tbi.jq(expr(v), el) if isinstance(v, str) and v.strip().startswith('${') else v) for k, v in step['access'].items()}
                dialled.append((name, 'access:%s:%s:%s:%s' % (blk['verb'], blk['resource'], blk.get('namespace'), blk.get('name', ''))))
                raw = responses.get(name)
                if isinstance(raw, Err):
                    data.setdefault(key, []).append(raw.value)
                elif isinstance(raw, Raw):
                    collected.append([dict({k: blk.get(k, '') for k in ('verb', 'group', 'resource', 'namespace', 'name')}, allowed=raw.value['status']['allowed'] is True)])
                continue
            path = tbi.jq(expr(step['path']), el) if expr(step['path']) else step['path']
            if it:
                dialled.append((name, path))
            if name not in responses:
                continue
            raw = responses[name]
            if isinstance(raw, dict) and 'by_path' in raw:
                raw = raw['by_path'].get(path, [])
            if isinstance(raw, Err):
                assert step.get('continueOnError'), f'{name} fails without continueOnError'
                data.setdefault(key, []).append(raw.value)
                continue
            if isinstance(raw, Raw):
                collected.append(tbi.jq(step['filter'], {name: raw.value}))
                continue
            collected.append(tbi.jq(step['filter'], {name: {'items': raw}}) if step.get('filter') else raw)
        if it:
            if collected:
                data[name] = [x for part in collected for x in part] if all(isinstance(p, list) for p in collected) else collected
        elif collected:
            data[name] = collected[0]
    return tbi.jq(ra['spec']['filter'], data), dialled


def run(chart, targets, cds=(), comps=None, ns='krateo-system', name='prod-us', patch=SAR_YES, delete=SAR_YES, may_list_defs=None):
    resp = {'targets': targets, 'compdefs': list(cds) if not isinstance(cds, Err) else cds,
            'compositions': {'by_path': comps or {}}, 'mayPatch': patch, 'mayDelete': delete}
    if may_list_defs is not None:
        resp['mayListDefs'] = may_list_defs
    return resolve(chart, resp, {'namespace': ns, 'name': name})


def widget_data(chart, kind, wname, out, extras, label):
    return tbi.resolved_widget(chart, kind, wname, out, extras, label)['spec']['widgetData']


def ids(items):
    return [i['resourceRefId'] for i in items]


def ex(ns='krateo-system', name='prod-us'):
    return {'namespace': ns, 'name': name}


PATHS = {'webs': '/apis/composition.krateo.io/v1-2-0/webs', 'apis': '/apis/composition.krateo.io/v1-2-0/apis',
         'caches': '/apis/composition.krateo.io/v1-2-0/caches'}


def down_fleet(reason=None, msg=DISCOVERY):
    """prod-us, Down, with two blueprints and three compositions on it."""
    targets = [target('prod-us', 'Down', 'v1.36.1', probed_ago=14 * 60, msg=msg, down_ago=14 * 60, reason=reason)]
    cds = [cd('payments-api', 'prod-us', 'Down', kind='Api'), cd('fireworks-app', 'prod-us', 'Down', kind='Cache')]
    comps = {PATHS['apis']: [comp('checkout-prod', 'Api', 'payments-api', created_ago=12 * 86400),
                             comp('ledger-prod', 'Api', 'payments-api', created_ago=9 * 86400)],
             PATHS['caches']: [comp('fireworks-eu', 'Cache', 'fireworks-app', created_ago=3 * 86400)]}
    return targets, cds, comps


KEBAB = {'CredentialsUnreadable': 'credentials-unreadable', 'CredentialsNotExplicit': 'credentials-not-explicit', 'AuthFailed': 'auth-failed', 'Unreachable': 'unreachable'}


def lines(notice):
    """A notice's lines: its paragraphs' English (catalog messages) when it has them, else its description."""
    return [p['text'] for p in notice['paragraphs']] if 'paragraphs' in notice else notice['description']


def check_each_reason(chart):
    f = []
    cases = [
        ('CredentialsUnreadable', CREDENTIALS, 'error', 'The kubeconfig Secret for prod-us cannot be used',
         'whoever manages the Secret or its ExternalSecret'),
        ('CredentialsNotExplicit', EXPLICIT, 'error', 'The kubeconfig for prod-us doesn’t hold its own credential',
         'whoever manages the Secret or its ExternalSecret'),
        ('AuthFailed', REJECTED, 'error', 'The cluster rejected the credential for prod-us', 'the cluster owner'),
        ('Unreachable', DISCOVERY, 'error', 'prod-us cannot be reached', 'the cluster owner or the network team'),
    ]
    for reason, msg, typ, title, who in cases:
        targets, cds, comps = down_fleet(reason=reason, msg=msg)
        out, _ = run(chart, targets, cds, comps)
        dx = out['diagnosis']
        expect(f, f'{reason}: shown, with its type and title', (dx['show'], dx['type'], dx['title']), (True, typ, title))
        expect(f, f'{reason}: says who fixes it', f'Who fixes it: {who}.' in dx['description'], True)
        expect(f, f'{reason}: the message is the detail, verbatim', dx['details'], msg)
        expect(f, f'{reason}: the reason is the tag', dx['tag'], reason)
        expect(f, f'{reason}: steps', len(dx['rows']) >= 2, True)
        expect(f, f'{reason}: the stale line is in the text', '3 compositions on this cluster show the status copied before it went down; it may be out of date.' in dx['description'], True)
        expect(f, f'{reason}: the cause', out['cause'], reason)
        al = widget_data(chart, 'Alert', 'cluster-detail-diagnosis', out, ex(), f'diagnosis ({reason})')
        expect(f, f'{reason}: the Alert draws it', (al['type'], al['titleKey'], al['titleParams'], al['details'], al['tag'], al['rowItems'] == dx['rowItems'] and [r['text'] for r in al['rowItems']] == dx['rows'], al['showIcon']),
               (typ, f'app.clusters.diagnosis.{KEBAB[reason]}-title', {'name': 'prod-us'}, msg, reason, True, True))
        expect(f, f'{reason}: the description is a key with its values, the sentence stays as the literal in the data',
               (al['descriptionKey'], al['descriptionParams']['name'], al['descriptionParams']['stale']), (f'app.clusters.diagnosis.{KEBAB[reason]}-description', 'prod-us', 3))
        page = widget_data(chart, 'Flex', 'page-cluster-detail', out, ex(), f'page ({reason})')
        expect(f, f'{reason}: the page leads with the diagnosis',
               ids(page['items']), ['cluster-detail-page-header', 'cluster-detail-diagnosis', 'cluster-detail-top',
                                    'cluster-detail-blueprints-card', 'cluster-detail-compositions-card'])
    # The Secret named in the text is the one the target names, not a guess.
    t = [target('prod-us', 'Down', 'v1.36.1', msg=CREDENTIALS, reason='CredentialsUnreadable', secret='my-kc', secret_ns='team-secrets', key='kc.yaml')]
    out, _ = run(chart, t)
    expect(f, 'CredentialsUnreadable names the Secret, namespace and key the target holds',
           ('team-secrets/my-kc' in out['diagnosis']['description'], any('kc.yaml' in r for r in out['diagnosis']['rows']),
            any('team-secrets' in r for r in out['diagnosis']['rows'])), (True, True, True))
    expect(f, 'the keyed steps carry the same Secret namespace and key as their English text',
           [(r['textKey'], r.get('textParams')) for r in out['diagnosis']['rowItems']],
           [('app.clusters.step.secret-exists', {'namespace': 'team-secrets'}), ('app.clusters.step.key-holds-kubeconfig', {'key': 'kc.yaml'}),
            ('app.clusters.step.externalsecret-ready', {})])
    # VersionTooOld: Ready False on a HEALTHY connection, a warning, not an error.
    t = [target('lab-35', 'Healthy', 'v1.35.5', probed_ago=30, reason='VersionTooOld', msg='Kubernetes v1.35.5 is below 1.36')]
    out, _ = run(chart, t, name='lab-35')
    dx = out['diagnosis']
    expect(f, 'VersionTooOld: a warning that names the version', (dx['show'], dx['type'], dx['title'], 'lab-35 reports v1.35.5.' in dx['description'], dx['tag'], dx['details']),
           (True, 'warning', 'lab-35 is below Kubernetes 1.36', True, 'VersionTooOld', 'Kubernetes v1.35.5 is below 1.36'))
    expect(f, 'VersionTooOld: the pill is orange Below 1.36 (the root\'s)', (out['healthLabel'], out['healthColor']), ('Below 1.36', 'orange'))
    al = widget_data(chart, 'Alert', 'cluster-detail-diagnosis', out, ex(name='lab-35'), 'diagnosis (VersionTooOld)')
    expect(f, 'VersionTooOld: the Alert is a warning', al['type'], 'warning')
    # A Down cluster below the floor is Down first: the connection is the problem to fix.
    t = [target('prod-us', 'Down', 'v1.35.1', msg=DISCOVERY, reason='Unreachable')]
    out, _ = run(chart, t)
    expect(f, 'Down and below the floor: the cause is the connection', out['cause'], 'Unreachable')
    expect(f, 'Down and below the floor: the version row is unmet', out['prerequisites'][0]['state'], 'unmet')
    return f


def check_the_diagnosis_carries_its_buttons(chart):
    """CLU-1: the diagnosis was text with a sentence that said "Ask Agentiko to diagnose it." (words, even with
    Agentiko off). It is now an alert with its buttons under it, in a Card (an Alert has no slot for one):
    Edit credentials where the credential is the cause and the caller may patch the target, and Ask Agentiko to
    diagnose for every fault (the Button locks itself when Agentiko is off). The sentence is gone from the rows."""
    f = []
    # Which cause gets which button, and for whom.
    cases = [('CredentialsUnreadable', CREDENTIALS, SAR_YES, True, True), ('AuthFailed', REJECTED, SAR_YES, True, True),
             ('CredentialsNotExplicit', EXPLICIT, SAR_YES, True, True), ('CredentialsNotExplicit', EXPLICIT, SAR_NO, False, True),
             ('Unreachable', DISCOVERY, SAR_YES, False, True), ('CredentialsUnreadable', CREDENTIALS, SAR_NO, False, True),
             ('AuthFailed', REJECTED, Err(UNAVAILABLE_503), True, True)]
    for reason, msg, patch, want_edit, want_ask in cases:
        targets, cds, comps = down_fleet(reason=reason, msg=msg)
        out, _ = run(chart, targets, cds, comps, patch=patch)
        what = f'{reason}, patch {"refused" if patch is SAR_NO else "allowed or unknown"}'
        expect(f, f'{what}: the actions (Edit, Ask)', {k: v for k, v in out['diagnosis']['actions'].items() if k in ('edit', 'ask')}, {'edit': want_edit, 'ask': want_ask})
        al = widget_data(chart, 'Alert', 'cluster-detail-diagnosis', out, ex(), f'diagnosis alert ({what})')
        want = (['cluster-detail-diagnosis-edit'] if want_edit else []) + (['cluster-detail-diagnosis-recheck'] if out['diagnosis']['actions']['recheck'] else []) + ['cluster-detail-diagnosis-ask']
        expect(f, f'{what}: the buttons are INSIDE the alert (actions, frontend B5)', ids(al['actions']), want)
    # The Down cause no one can name asks Agentiko; it has no sentence about it any more.
    out, _ = run(chart, *down_fleet(reason='Down', msg='the cluster is down'))
    expect(f, 'no row says, in words, "Ask Agentiko to diagnose it."', any('Ask Agentiko' in r for r in out['diagnosis']['rows']), False)
    # Edit credentials is the credential's, never the version's or the network's.
    out, _ = run(chart, [target('lab-35', 'Healthy', 'v1.35.5', probed_ago=30, reason='VersionTooOld', msg='below')], name='lab-35')
    expect(f, 'VersionTooOld: Ask yes, Edit credentials no', {k: v for k, v in out['diagnosis']['actions'].items() if k in ('edit', 'ask')}, {'edit': False, 'ask': True})
    # Waiting for the first probe is not a fault: no buttons, the card is the alert alone.
    out, _ = run(chart, [target('edge-milan', ns='krateo-system')], name='edge-milan')
    expect(f, 'not probed yet: no buttons', {k: v for k, v in out['diagnosis']['actions'].items() if k in ('edit', 'ask', 'recheck')}, {'edit': False, 'ask': False, 'recheck': False})
    al = widget_data(chart, 'Alert', 'cluster-detail-diagnosis', out, ex(name='edge-milan'), 'diagnosis alert (not probed)')
    expect(f, 'not probed yet: the alert has no actions', al['actions'], [])
    # A cluster being retired cannot have its credentials edited.
    out, _ = run(chart, [target('prod-us', 'Down', 'v1.36.1', msg=CREDENTIALS, reason='CredentialsUnreadable', deleting=True)])
    expect(f, 'being retired: no Edit credentials', out['diagnosis']['actions']['edit'], False)
    # The buttons themselves.
    targets, cds, comps = down_fleet(reason='AuthFailed', msg=REJECTED)
    out, _ = run(chart, targets, cds, comps)
    ask = widget_data(chart, 'Button', 'cluster-detail-diagnosis-ask', out, ex(), 'diagnosis ask')
    expect(f, 'Ask: the Agentiko role, so the Button locks itself when it is off, and a plain navigate to the seeded page',
           (ask['intent'], ask['labelKey'], ask['actions']['navigate'][0]['path'].startswith('/clusters/krateo-system/prod-us?ask=')),
           ('agentiko', 'app.clusters.diagnosis.ask-agentiko', True))
    edit = widget_data(chart, 'Button', 'cluster-detail-diagnosis-edit', out, ex(), 'diagnosis edit')
    header = chart.get('Button', 'cluster-detail-edit')['spec']
    expect(f, 'Edit: the same drawer and form as the header\'s button, as the primary',
           (edit['type'], edit['actions'], chart.get('Button', 'cluster-detail-diagnosis-edit')['spec']['resourcesRefs']),
           ('primary', header['widgetData']['actions'], header['resourcesRefs']))
    return f


def check_unmet_prerequisites_say_where_to_fix_them(chart):
    """CLU-1: an unmet prerequisite says where it is fixed in the SAME sentence as the fact (one unmet-* message per reason). Met and unknown ones say no more."""
    f = []
    out, _ = run(chart, [target('lab-35', 'Down', 'v1.35.1', msg=DISCOVERY, reason='Unreachable')], name='lab-35')
    by = {p['label']: p for p in out['prerequisites']}
    v = by['Kubernetes 1.36 or later']
    expect(f, 'the version is the cluster\'s: the fact, then nothing to change on the page as the fix',
           (v['detail'], v['detailKey'], v['detailParams'], v['fix'], v['fixKey']),
           ('v1.35.1 is below 1.36', 'app.clusters.prereq.detail-version-below', {'version': 'v1.35.1', 'floor': '1.36'},
            'Upgrade the cluster; there is nothing to change on this page.', 'app.clusters.prereq.fix-version'))
    a = by['API server reachable']
    expect(f, 'the API server is the cluster side: the fact, then the fix', (a['detailKey'], a['fixKey'], 'cluster side' in a['fix']), ('app.clusters.prereq.detail-api-none', 'app.clusters.prereq.fix-api', True))
    expect(f, 'an unknown prerequisite says nothing more', (by['Credential readable and accepted']['state'], by['Credential readable and accepted']['detailKey'], by['Credential readable and accepted']['fix']),
           ('unknown', 'app.clusters.prereq.detail-cred-unknown', ''))
    out, _ = run(chart, *down_fleet(reason='CredentialsUnreadable', msg=CREDENTIALS))
    by = {p['label']: p for p in out['prerequisites']}
    c = by['Credential readable and accepted']
    expect(f, 'an unusable credential points at Edit credentials', ('Edit credentials' in c['fix'], c['detailKey'], c['fixKey']), (True, 'app.clusters.prereq.detail-cred-unusable', 'app.clusters.prereq.fix-credential'))
    out, _ = run(chart, [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40)], name='prod-eu')
    expect(f, 'a healthy cluster has no fix to say', [p['fix'] for p in out['prerequisites']], ['', '', '', '', ''])
    lst = widget_data(chart, 'Listy', 'cluster-detail-prereqs', out, ex(name='prod-eu'), 'prerequisites')
    it = chart.get('Listy', 'cluster-detail-prereqs')['spec']['widgetData']['itemTemplate']
    expect(f, 'every slot is keyed per row (frontend A10)', (it['primaryTextKeyField'], it['subPrimaryTextKeyField'], it['subPrimaryTextParamsField'], it['descriptionKeyField'], it['secondaryTextKeyField']), ('labelKey', 'detailKey', 'detailParams', 'fixKey', 'stateKey'))
    expect(f, 'every row carries its keys and values', [(p['labelKey'], p['detailKey'], p['stateKey']) for p in out['prerequisites']][:2], [('app.clusters.prereq.label-version', 'app.clusters.prereq.detail-version-value', 'app.clusters.prereq.state-met'), ('app.clusters.prereq.label-api', 'app.clusters.prereq.detail-api-answered', 'app.clusters.prereq.state-met')])
    expect(f, 'the row shows the text with the fix', chart.get('Listy', 'cluster-detail-prereqs')['spec']['widgetData']['itemTemplate']['subPrimaryText'], '{detail}')
    expect(f, 'the label takes its params', chart.get('Listy', 'cluster-detail-prereqs')['spec']['widgetData']['itemTemplate']['primaryTextParamsField'], 'labelParams')
    return f


def check_the_first_step_is_the_one_the_card_says(chart):
    """CLU-2: the cluster's card on /clusters says the first step of the diagnosis, and it is the SAME sentence the cluster
    page leads its steps with: both read one define (clusters.diagnosisDefs), so they cannot drift."""
    f = []
    for reason, msg in (('CredentialsUnreadable', CREDENTIALS), ('AuthFailed', REJECTED), ('Unreachable', DISCOVERY)):
        out, _ = run(chart, *down_fleet(reason=reason, msg=msg))
        steps = out['diagnosis']['rows']
        step = steps[0]
        expect(f, f'{reason}: the page leads with a step, then the others', (len(steps) >= 2, step in steps), (True, True))
    # The page's first step is the define's, from the cause alone.
    out, _ = run(chart, [target('t', 'Down', 'v1.36.0', msg='something else', reason='SomethingNew')], name='t')
    expect(f, 'an unrecognised Down: the one step is to read the message', out['diagnosis']['rows'], ['Read the message under Details.'])
    t = [target('self', 'Healthy', 'v1.36.2', probed_ago=20, ready='False', reason='TargetIsHub', msg='x')]
    out, _ = run(chart, t, [], {}, name='self')
    expect(f, 'TargetIsHub: the local blueprint first, then the remote case', [r[:38] for r in out['diagnosis']['rows']],
           ['Deploy here with a local blueprint: le', 'If a remote cluster was meant, edit th'])
    return f


def check_recheck_now_and_open_in_compositions(chart):
    """CLU-2: Re-check now writes ONE annotation (core.krateo.io/probe-requested-at, core-provider#921) as the caller and is
    disabled while the echo (status.lastProbeRequest) lags it; "Open in Compositions" keeps the cluster filter."""
    f = []
    targets, cds, comps = down_fleet(reason='Unreachable')
    out, _ = run(chart, targets, cds, comps)
    expect(f, 'a fault a fix can clear, a caller who may patch: Re-check now, between Edit and Ask', out['diagnosis']['actions'],
           {'edit': False, 'ask': True, 'recheck': True, 'recheckPending': False})
    row = widget_data(chart, 'Alert', 'cluster-detail-diagnosis', out, ex(), 'diagnosis alert (recheck)')
    expect(f, 'the buttons, in order, inside the alert', ids(row['actions']), ['cluster-detail-diagnosis-recheck', 'cluster-detail-diagnosis-ask'])
    b = widget_data(chart, 'Button', 'cluster-detail-diagnosis-recheck', out, ex(), 'recheck button')
    act = b['actions']['rest'][0]
    expect(f, 'it merge-patches the one annotation and nothing else, written at CLICK time ({now}, frontend B6)',
           (act['headers'], act['payloadToOverride']),
           (['Content-Type: application/merge-patch+json'], [{'name': 'metadata.annotations["core.krateo.io/probe-requested-at"]', 'value': '{now}'}]))
    expect(f, 'no jq time in the page: the click writes it', 'now' in json.dumps(chart.get('Button', 'cluster-detail-diagnosis-recheck')['spec'].get('widgetDataTemplate', [])), False)
    expect(f, 'idle: enabled, "Re-check now"', (b.get('disabled'), b['label'], b['labelKey']), (False, 'Re-check now', 'app.clusters.diagnosis.recheck'))
    ref = chart.get('Button', 'cluster-detail-diagnosis-recheck')['spec']['resourcesRefsTemplate']
    expect(f, 'ONE write: a PATCH of the target named by the route', [(r['template']['verb'], r['template']['resource'], r['template']['name'], r['template']['namespace']) for r in ref],
           [('PATCH', 'kubernetestargets', '${ .name }', '${ .namespace }')])
    # The echo lags: requested, not yet answered -> disabled; answered -> enabled again; never requested -> enabled.
    for req, echo, pending in (('2026-12-14T10:00:00Z', '', True), ('2026-12-14T10:00:00Z', '2026-12-14T09:00:00Z', True),
                               ('2026-12-14T10:00:00Z', '2026-12-14T10:00:00Z', False), ('', '', False)):
        t = target('prod-us', 'Down', 'v1.36.1', probed_ago=60, msg=DISCOVERY, reason='Unreachable')
        ann = {'core.krateo.io/probe-requested-at': req} if req else {}
        t['metadata']['annotations'] = ann
        if echo:
            t['status']['lastProbeRequest'] = echo
        out, _ = run(chart, [t])
        b = widget_data(chart, 'Button', 'cluster-detail-diagnosis-recheck', out, ex(), f'recheck (requested {req!r}, echo {echo!r})')
        expect(f, f'requested {req!r}, echo {echo!r}', (out['diagnosis']['actions']['recheckPending'], b['disabled'], b['labelKey']),
               (pending, pending, 'app.clusters.diagnosis.rechecking' if pending else 'app.clusters.diagnosis.recheck'))
    # Who gets it: not a caller who may not patch, not a cause a probe cannot clear, not a cluster being retired.
    out, _ = run(chart, targets, cds, comps, patch=SAR_NO)
    expect(f, 'may not patch: no Re-check now', out['diagnosis']['actions']['recheck'], False)
    out, _ = run(chart, [target('lab-35', 'Healthy', 'v1.35.5', probed_ago=30, reason='VersionTooOld', msg='below')], name='lab-35')
    expect(f, 'below 1.36: a probe does not clear it', out['diagnosis']['actions']['recheck'], False)
    out, _ = run(chart, [target('prod-us', 'Down', 'v1.36.1', msg=DISCOVERY, reason='Unreachable', deleting=True)])
    expect(f, 'being retired: none', out['diagnosis']['actions']['recheck'], False)
    # Open in Compositions.
    out, _ = run(chart, targets, cds, comps)
    o = widget_data(chart, 'Button', 'cluster-detail-compositions-open', out, ex(), 'open in compositions')
    expect(f, 'it opens Compositions on this cluster, every scope and status', o['actions']['navigate'][0]['path'], '/compositions?cluster=prod-us&scope=all&status=all')
    cap = widget_data(chart, 'Markdown', 'cluster-detail-compositions-caption', out, ex(), 'caption')
    expect(f, 'the caption says how many of how many are shown, and the cap, as parameters of a catalog message',
           (cap['markdownKey'], cap['markdownParams']), ('app.clusters.detail.compositions-caption', {'shown': 3, 'total': 3, 'max': 100}))
    card = widget_data(chart, 'Card', 'card-cluster-detail-compositions', out, ex(), 'compositions card')
    expect(f, 'the card ends with the caption while something is listed', ids(card['items']), ['cluster-detail-compositions', 'cluster-detail-compositions-caption'])
    out2, _ = run(chart, [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40)], name='prod-eu')
    card = widget_data(chart, 'Card', 'card-cluster-detail-compositions', out2, ex(name='prod-eu'), 'compositions card (none)')
    expect(f, 'with none listed there is no caption', ids(card['items']), ['cluster-detail-compositions'])
    expect(f, 'the card carries it in its header', chart.get('Card', 'card-cluster-detail-compositions')['spec']['widgetData']['extraRefId'], 'cluster-detail-compositions-open')
    return f


def check_credentials_not_explicit(chart):
    """core-provider 2.13.183: Ready=False, reason CredentialsNotExplicit, Down. Named with its own title and steps; an unknown reason is NOT it; a healthy target has nothing."""
    f = []
    out, _ = run(chart, [target('prod-us', 'Down', 'v1.36.1', msg=EXPLICIT, reason='CredentialsNotExplicit', secret='my-kc', secret_ns='team-secrets', key='kc.yaml')])
    dx = out['diagnosis']
    expect(f, 'its own title, sentence and keys',
           (dx['title'], dx['titleKey'], dx['descriptionKey'], dx['description'].startswith('core-provider refused team-secrets/my-kc and never contacted the cluster: the kubeconfig gets its credential from a sign-in command or a file, and only a credential stored in the Secret is accepted. Who fixes it:')),
           ('The kubeconfig for prod-us doesn’t hold its own credential', 'app.clusters.diagnosis.credentials-not-explicit-title', 'app.clusters.diagnosis.credentials-not-explicit-description', True))
    expect(f, 'its own steps, each a key', [i['textKey'] for i in dx['rowItems']],
           ['app.clusters.step.credential-inline', 'app.clusters.step.remove-named-field', 'app.clusters.step.externalsecret-ready'])
    by = {p['label']: p for p in out['prerequisites']}
    expect(f, 'the credential prerequisite is unmet and points at Edit credentials', (by['Credential readable and accepted']['state'], 'Edit credentials' in by['Credential readable and accepted']['fix']), ('unmet', True))
    # Control: a reason this chart does not know is not this diagnosis, and a healthy target has none.
    out, _ = run(chart, [target('prod-us', 'Down', 'v1.36.1', msg=EXPLICIT, reason='SomeFutureReason')])
    expect(f, 'control: an unknown reason is the generic Down, not CredentialsNotExplicit', (out['cause'], out['diagnosis']['titleKey']), ('Down', 'app.clusters.diagnosis.down-title'))
    out, _ = run(chart, [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40)], name='prod-eu')
    expect(f, 'control: a healthy target has no diagnosis', out['diagnosis']['show'], False)
    return f


def check_the_steps_are_keyed_items(chart):
    """CLU-2/B10: the diagnosis steps are keyed items with their values (Alert rowItems), one catalog key each, so Italian has them."""
    f = []
    out, _ = run(chart, [target('prod-us', 'Down', 'v1.36.1', msg=CREDENTIALS, reason='CredentialsUnreadable', secret='my-kc', secret_ns='team-secrets', key='kc.yaml')])
    items = out['diagnosis']['rowItems']
    expect(f, 'CredentialsUnreadable: three steps, each a key with its values',
           [(i['textKey'], i['textParams']) for i in items],
           [('app.clusters.step.secret-exists', {'namespace': 'team-secrets'}), ('app.clusters.step.key-holds-kubeconfig', {'key': 'kc.yaml'}), ('app.clusters.step.externalsecret-ready', {})])
    expect(f, 'the literal beside each key is the English sentence', items[0]['text'], 'Check the Secret exists in team-secrets.')
    out, _ = run(chart, [target('prod-us', 'Down', 'v1.36.1', msg=DISCOVERY, reason='Unreachable', secret='kc')])
    expect(f, 'Unreachable names the Secret as a value', out['diagnosis']['rowItems'][2]['textParams'], {'secret': 'team-krateo-system/kc'.replace('team-', '') if False else 'krateo-system/kc'})
    al = widget_data(chart, 'Alert', 'cluster-detail-diagnosis', out, ex(), 'diagnosis alert (rowItems)')
    expect(f, 'the Alert gets rowItems and NO rows (rowItems draw after rows: both would show each step twice)', ('rows' in al, len(al['rowItems'])), (False, 3))
    out, _ = run(chart, [target('edge-milan', ns='krateo-system')], name='edge-milan')
    expect(f, 'waiting for the first probe has no steps', out['diagnosis']['rowItems'], [])
    return f


def check_the_authn_prerequisite(chart):
    """CLU-2 (Cluster_Detail change 4): the authn row answers from what the compositions ON this cluster say (ApiResolved, AuthnUnreachable):
    unmet with a link to the blueprint that needs it, met when some composition resolves its API, not known when nothing says (a Down cluster's copied
    statuses, an unreadable list, no composition reporting ApiResolved)."""
    f = []
    t = [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40)]
    cds = [cd('payments-api', 'prod-eu', 'Healthy', kind='Api'), cd('web', 'prod-eu', 'Healthy', kind='Web')]
    def row_of(o):
        return {p['label']: p for p in o['prerequisites']}['authn reachable']
    out, _ = run(chart, t, cds, {PATHS['apis']: [comp('a1', 'Api', 'payments-api', api='AuthnUnreachable')], PATHS['webs']: [comp('w1', 'Web', 'web')]}, name='prod-eu')
    r = row_of(out)
    expect(f, 'a composition cannot reach authn: unmet, says how many, links to its blueprint', (r['state'], r['detail'], r['link']),
           ('unmet', '1 composition cannot reach it', '/blueprints/krateo-system/payments-api'))
    out, _ = run(chart, t, cds, {PATHS['apis']: [comp('a1', 'Api', 'payments-api', api='True')]}, name='prod-eu')
    expect(f, 'one resolves its API: met, no link', (row_of(out)['state'], row_of(out)['link']), ('met', ''))
    out, _ = run(chart, t, cds, {PATHS['webs']: [comp('w1', 'Web', 'web')]}, name='prod-eu')
    expect(f, 'none reports ApiResolved: not known', row_of(out)['state'], 'unknown')
    out, _ = run(chart, [target('prod-us', 'Down', 'v1.36.1', msg=DISCOVERY, reason='Unreachable')], cds, {PATHS['apis']: [comp('a1', 'Api', 'payments-api', api='AuthnUnreachable')]})
    expect(f, 'a Down cluster: not known, the copied statuses are not evidence', (row_of(out)['state'], row_of(out)['link']), ('unknown', ''))
    out, _ = run(chart, t, Err(UNAVAILABLE_503), {}, name='prod-eu')
    expect(f, 'the compositions could not be read: not known', row_of(out)['state'], 'unknown')
    return f


def check_a_target_that_is_the_hub(chart):
    """core-provider 2.13.156 (#767): Ready=False, reason TargetIsHub, connection Healthy. A warning, the cause,
    who fixes it; it is also what the register wizard's Verify step (this page) shows. An older core-provider
    writes no such reason and the page is as it was."""
    f = []
    msg = 'the target\'s kube-system UID equals the hub\'s'
    t = [target('self', 'Healthy', 'v1.36.2', probed_ago=20, ready='False', reason='TargetIsHub', msg=msg)]
    out, _ = run(chart, t, [], {}, name='self')
    dx = out['diagnosis']
    expect(f, 'shown, a warning, with the title', (dx['show'], dx['type'], dx['title'], out['cause']), (True, 'warning', "self is this platform's own cluster", 'TargetIsHub'))
    expect(f, 'it says who fixes it', 'Who fixes it: whoever registered it.' in dx['description'], True)
    expect(f, 'it says to use a local blueprint', any('local blueprint' in r for r in dx['rows']), True)
    expect(f, 'the message is the detail, the reason the tag', (dx['details'], dx['tag']), (msg, 'TargetIsHub'))
    al = widget_data(chart, 'Alert', 'cluster-detail-diagnosis', out, ex(name='self'), 'diagnosis (TargetIsHub)')
    expect(f, 'the Alert draws it', (al['type'], al['titleKey'], al['tag']), ('warning', 'app.clusters.diagnosis.target-is-hub-title', 'TargetIsHub'))
    page = widget_data(chart, 'Flex', 'page-cluster-detail', out, ex(name='self'), 'page (TargetIsHub)')
    expect(f, 'the page carries the diagnosis under the header', ids(page['items'])[:2], ['cluster-detail-page-header', 'cluster-detail-diagnosis'])
    out, _ = run(chart, [target('self', 'Healthy', 'v1.36.2', probed_ago=20)], [], {}, name='self')
    expect(f, 'an older core-provider: no diagnosis', (out['diagnosis']['show'], out['cause']), (False, ''))
    return f


def check_seed_ownership_is_a_diagnosis_row_never_a_blocker(chart):
    """core-provider 2.13.156 (#767): the SeedOwnership condition. NotOwned warns and lists the objects (the message
    as it is), Unknown is an info row, Owned or no condition says nothing. It blocks neither Retire nor deploy."""
    f = []
    listing = 'ConfigMap krateo-system/core-provider-cm\nClusterRole /krateo-reader'
    t = [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40, seed='SeedObjectsNotOwned', seed_msg=listing)]
    out, _ = run(chart, t, [], {}, name='prod-eu')
    sa = out['seedAlert']
    expect(f, 'NotOwned: a warning, tagged by the reason', (sa['show'], sa['type'], sa['tag']), (True, 'warning', 'SeedObjectsNotOwned'))
    expect(f, 'NotOwned: says it did not create them and will not update or delete them, and who fixes it',
           ("it didn't create and won't update or delete them" in sa['description'], 'Who fixes it: an operator.' in sa['description']), (True, True))
    expect(f, 'NotOwned: the objects are the message, verbatim', sa['details'], listing)
    expect(f, 'NotOwned: the adoption steps are named as text, not linked', ('docs/kubernetestarget-reasons.md' in ' '.join(sa['rows']), 'http' in json.dumps(sa)), (True, False))
    expect(f, 'NotOwned: not a blocker (Retire and the cluster are as before)', (out['retire']['blocked'], out['may'], out['diagnosis']['show']),
           (False, {'edit': True, 'retire': True}, False))
    al = widget_data(chart, 'Alert', 'cluster-detail-seed-alert', out, ex(name='prod-eu'), 'seed alert (NotOwned)')
    expect(f, 'NotOwned: the Alert', (al['type'], al['details'], al['tag']), ('warning', listing, 'SeedObjectsNotOwned'))
    page = widget_data(chart, 'Flex', 'page-cluster-detail', out, ex(name='prod-eu'), 'page (NotOwned)')
    expect(f, 'NotOwned: on the page, under the header', ids(page['items'])[:2], ['cluster-detail-page-header', 'cluster-detail-seed-alert'])
    # Unknown: info, the message verbatim.
    t = [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40, seed='SeedOwnershipUnknown', seed_msg='listing the seed objects failed')]
    out, _ = run(chart, t, [], {}, name='prod-eu')
    sa = out['seedAlert']
    expect(f, 'Unknown: info, with the message', (sa['show'], sa['type'], sa['details'], out['retire']['blocked']), (True, 'info', 'listing the seed objects failed', False))
    # Owned, and no condition at all (an older core-provider): nothing.
    for label, kw in (('owned', {'seed': 'SeedObjectsOwned'}), ('absent', {})):
        out, _ = run(chart, [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40, **kw)], [], {}, name='prod-eu')
        page = widget_data(chart, 'Flex', 'page-cluster-detail', out, ex(name='prod-eu'), f'page ({label})')
        expect(f, f'{label}: nothing drawn', (out['seedAlert']['show'], 'cluster-detail-seed-alert' in ids(page['items'])), (False, False))
    # It sits beside another cause: a Down cluster with objects not owned shows both.
    t = [target('prod-eu', 'Down', 'v1.36.2', msg=DISCOVERY, reason='Unreachable', seed='SeedObjectsNotOwned', seed_msg=listing)]
    out, _ = run(chart, t, [], {}, name='prod-eu')
    expect(f, 'beside a diagnosis: both are shown', (out['diagnosis']['show'], out['seedAlert']['show']), (True, True))
    return f


def check_an_older_core_provider_with_no_reason(chart):
    f = []
    cases = [
        (CREDENTIALS, 'CredentialsUnreadable', 'The kubeconfig Secret for prod-us cannot be used'),
        (DISCOVERY, 'DiscoveryFailed', 'prod-us could not be probed'),
        (REJECTED, 'DiscoveryFailed', 'prod-us could not be probed'),
        ('something core-provider never wrote', 'Down', 'prod-us is Down'),
        ('', 'Down', 'prod-us is Down'),
    ]
    for msg, cause, title in cases:
        t = [target('prod-us', 'Down', 'v1.36.1', msg=msg, ready='False')]
        # An older core-provider writes Ready=False/Unavailable for every failure.
        out, _ = run(chart, t)
        expect(f, f'no reason, {msg[:28]!r}: cause and title', (out['cause'], out['diagnosis']['title']), (cause, title))
        expect(f, f'no reason, {msg[:28]!r}: no reason tag is invented', out['diagnosis']['tag'], '')
        expect(f, f'no reason, {msg[:28]!r}: the message is the detail', out['diagnosis']['details'], msg)
    t = [target('prod-us', 'Down', 'v1.36.1', msg=DISCOVERY, ready='False')]
    out, _ = run(chart, t)
    expect(f, 'the discovery prefix does not claim unreachable or rejected',
           ('does not say which' in out['diagnosis']['description'], 'cannot be reached' in out['diagnosis']['title']), (True, False))
    t = [target('prod-us', 'Down', 'v1.36.1', ready='False')]
    out, _ = run(chart, t)
    expect(f, 'a Down cluster with no message says none was recorded', 'recorded no reason' in out['diagnosis']['description'], True)
    # Below the floor, read from status.version, with no reason: still a warning.
    t = [target('lab-35', 'Healthy', 'v1.35.5', probed_ago=30)]
    out, _ = run(chart, t, name='lab-35')
    expect(f, 'below 1.36 by version alone', (out['diagnosis']['show'], out['diagnosis']['type'], out['cause']), (True, 'warning', 'VersionTooOld'))
    # An unparseable version is not "below".
    t = [target('x', 'Healthy', 'dev-build', probed_ago=30)]
    out, _ = run(chart, t, name='x')
    expect(f, 'an unparseable version is not below the floor', (out['diagnosis']['show'], out['healthLabel']), (False, 'Healthy'))
    return f


def check_a_healthy_cluster_has_nothing_to_diagnose(chart):
    f = []
    t = [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40, reason='Available', rv='48213')]
    cds = [cd('web', 'prod-eu', 'Healthy', kind='Web', ready='True')]
    comps = {PATHS['webs']: [comp('w1', 'Web', 'web', created_ago=100), comp('w2', 'Web', 'web', ready='False', reason='Unavailable', created_ago=200),
                             comp('w3', 'Web', 'web', ready='False', reason='Creating', created_ago=300), comp('w4', 'Web', 'web', ready=None, created_ago=400),
                             comp('w5', 'Web', 'web', reason='ReconcilePaused', created_ago=500)]}
    out, _ = run(chart, t, cds, comps, name='prod-eu')
    expect(f, 'nothing to diagnose', (out['diagnosis']['show'], out['chartAlert']['show'], out['authnAlert']['show'], out['cause']), (False, False, False, ''))
    expect(f, 'pill', (out['healthLabel'], out['healthColor']), ('Healthy', 'green'))
    expect(f, 'every prerequisite is met', [(p['label'], p['state'], p['stateLabel'], p['color']) for p in out['prerequisites']],
           [('Kubernetes 1.36 or later', 'met', 'Met', 'green'), ('API server reachable', 'met', 'Met', 'green'),
            ('Credential readable and accepted', 'met', 'Met', 'green'), ('Blueprint charts reachable from the cluster', 'met', 'Met', 'green'), ('authn reachable', 'unknown', 'Not known', 'gray')])
    expect(f, 'the Secret version is the one the target records', out['prerequisites'][2]['detail'], 'Used for the last probe (Secret version 48213)')
    expect(f, 'subtitle: the namespace and the last probe, as a token', out['subtitle'], f'krateo-system · last probe {{ago:{ts(40)}}}')
    expect(f, 'the real statuses, newest first', [(c['name'], c['readyLabel'], c['readyColor']) for c in out['compositions']],
           [('w1', 'Ready', 'green'), ('w2', 'Not ready', 'red'), ('w3', 'Creating', 'blue'), ('w4', 'Unknown', 'gray'), ('w5', 'Paused', 'slate')])
    expect(f, 'no stale tag on a healthy cluster', out['stale'], False)
    card = widget_data(chart, 'Card', 'card-cluster-detail-compositions', out, ex(name='prod-eu'), 'compositions card (healthy)')
    expect(f, 'card: no tag, a count line (a message with the count)', (card['extraKey'], card['headerLeftKey'], card['headerLeftParams']['count']), ('', 'app.clusters.detail.compositions-head-count', 5))
    page = widget_data(chart, 'Flex', 'page-cluster-detail', out, ex(name='prod-eu'), 'page (healthy)')
    expect(f, 'page: no diagnosis', ids(page['items']), ['cluster-detail-page-header', 'cluster-detail-top', 'cluster-detail-blueprints-card',
                                                         'cluster-detail-compositions-card'])
    # Never probed (a cluster registered a moment ago): the prerequisites are "not known", not met, and the
    # page says no probe has run, as an INFO notice that names no failure and no one to fix it (the register
    # wizard's Verify step lands here).
    out, _ = run(chart, [target('edge-milan', ns='krateo-system')], name='edge-milan')
    expect(f, 'never probed: unknown, not met', [p['state'] for p in out['prerequisites']], ['unknown', 'unknown', 'unknown', 'unknown', 'unknown'])
    expect(f, 'never probed: the subtitle', out['subtitle'], 'krateo-system · not probed yet')
    dx = out['diagnosis']
    expect(f, 'never probed: an info notice that names the wait, not a failure',
           (dx['show'], dx['type'], dx['title'], dx['rows'], dx['details'], dx['tag'], 'Who fixes it' in dx['description'], 'Reload this page' in dx['description']),
           (True, 'info', 'edge-milan is registered. Waiting for its first probe.', [], '', '', False, True))
    alert = widget_data(chart, 'Alert', 'cluster-detail-diagnosis', out, ex(name='edge-milan'), 'diagnosis (not probed)')
    expect(f, 'never probed: the Alert is info', (alert['type'], alert['titleKey'], alert['titleParams']), ('info', 'app.clusters.diagnosis.not-probed-title', {'name': 'edge-milan'}))
    # A probe that recorded anything (here a Down one with a message) is not "not probed".
    out, _ = run(chart, [target('edge-milan', 'Down', msg=DISCOVERY, probed_ago=60)], name='edge-milan')
    expect(f, 'a probed cluster is never "waiting for its first probe"', out['cause'], 'DiscoveryFailed')
    return f


def check_the_blueprint_side_and_the_authn_hint(chart):
    f = []
    t = [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40)]
    cds = [cd('payments-api', 'prod-eu', 'Healthy', kind='Api', ready='False', reason='RemoteChartUnreachable',
              msg='chart "oci://registry.krateo-system.svc.cluster.local:5000/pay" is cluster-local'),
           cd('web', 'prod-eu', 'Healthy', kind='Web', ready='True'),
           cd('billing', 'prod-eu', 'Healthy', kind='Bill', ready='False', reason='Unavailable', msg='controller not ready')]
    comps = {PATHS['apis']: [comp('a1', 'Api', 'payments-api', api='AuthnUnreachable')], PATHS['webs']: [comp('w1', 'Web', 'web')]}
    out, _ = run(chart, t, cds, comps, name='prod-eu')
    ca = out['chartAlert']
    expect(f, 'RemoteChartUnreachable on a blueprint of this cluster: shown, an error, on the blueprint',
           (ca['show'], ca['type'], ca['title'], ca['tag']), (True, 'error', 'The chart is not reachable from prod-eu', 'RemoteChartUnreachable'))
    expect(f, 'it says it is on the blueprint, and who fixes it', ('on the blueprint, not on the cluster' in ca['description'], 'Who fixes it: an administrator.' in ca['description']), (True, True))
    chart_pre = {p['label']: p for p in out['prerequisites']}['Blueprint charts reachable from the cluster']
    expect(f, 'the unmet chart prerequisite links to the blueprint to fix (frontend A2 linkTo); a met or credential one has no link',
           (chart_pre['link'], {p['label']: p['link'] for p in out['prerequisites'] if p['label'] != 'Blueprint charts reachable from the cluster'}),
           ('/blueprints/krateo-system/payments-api', {'Kubernetes 1.36 or later': '', 'API server reachable': '', 'Credential readable and accepted': '', 'authn reachable': '/blueprints/krateo-system/payments-api'}))
    pr = widget_data(chart, 'Listy', 'cluster-detail-prereqs', out, ex(name='prod-eu'), 'prerequisites (link)')
    expect(f, 'the Listy draws it as a link at the row end', (pr['itemTemplate']['linkTo'], pr['itemTemplate']['linkTextKey']), ('{link}', 'app.clusters.prereq.open-blueprint'))
    expect(f, 'it names the blueprint, and only that one (Unavailable is not a chart problem)', ca['rows'][-1], 'Affected: payments-api.')
    expect(f, 'the CD message is the detail', ca['details'], 'payments-api: chart "oci://registry.krateo-system.svc.cluster.local:5000/pay" is cluster-local')
    expect(f, 'the cluster itself has no diagnosis', out['diagnosis']['show'], False)
    prereq = out['prerequisites'][3]
    expect(f, 'charts prerequisite: unmet, counted', (prereq['state'], prereq['detail']), ('unmet', '1 of 3 blueprints cannot reach their chart'))
    expect(f, 'blueprint rows carry the tag, others their connection',
           {b['name']: (b['state'], b['stateLabel']) for b in out['blueprints']},
           {'payments-api': ('ChartUnreachable', 'Chart unreachable'), 'web': ('Healthy', 'Healthy'), 'billing': ('Healthy', 'Healthy')})
    tbl = widget_data(chart, 'Table', 'cluster-detail-blueprints-table', out, ex(name='prod-eu'), 'blueprints table')
    expect(f, '"Blueprints that deploy here": Blueprint, Namespace, State', [c['title'] for c in tbl['columns']], ['Blueprint', 'Namespace', 'State'])
    rows = {r[0]['stringValue']: {c['valueKey']: c for c in r} for r in tbl['dataSource']}
    expect(f, 'the table opens each blueprint by its namespace and name', (tbl['rowNavigateTo'], rows['payments-api']['route']['stringValue']), ('{route}', '/blueprints/krateo-system/payments-api'))
    expect(f, 'the State tag says the word and is red for an unreachable chart, green for a healthy one',
           (rows['payments-api']['state']['stringValue'], rows['payments-api']['state']['color'], rows['web']['state']['color']), ('Chart unreachable', 'red', 'green'))
    expect(f, 'the compositions table says Kind, not Type', [c['title'] for c in widget_data(chart, 'Table', 'cluster-detail-compositions', out, ex(name='prod-eu'), 'compositions table')['columns']], ['Name', 'Namespace', 'Kind', 'Status', 'Created'])
    al = widget_data(chart, 'Alert', 'cluster-detail-chart-alert', out, ex(name='prod-eu'), 'chart alert')
    expect(f, 'chart Alert', (al['type'], al['titleKey'], al['titleParams']), ('error', 'app.clusters.alert.chart-title', {'name': 'prod-eu'}))
    # AuthnUnreachable on a composition of this cluster.
    an = out['authnAlert']
    expect(f, 'AuthnUnreachable: a warning that names the composition', (an['show'], an['type'], an['rows'][-1]), (True, 'warning', 'Affected: a1.'))
    expect(f, 'authn hint offers authnUrl', any('authnUrl' in r for r in an['rows']), True)
    page = widget_data(chart, 'Flex', 'page-cluster-detail', out, ex(name='prod-eu'), 'page (both alerts)')
    expect(f, 'page: the blueprint alert, then the authn hint, under the header', ids(page['items'])[:3],
           ['cluster-detail-page-header', 'cluster-detail-chart-alert', 'cluster-detail-authn-alert'])
    widget_data(chart, 'Alert', 'cluster-detail-authn-alert', out, ex(name='prod-eu'), 'authn alert')
    # A Down cluster's mirrored statuses are old: no authn hint from them.
    t = [target('prod-eu', 'Down', 'v1.36.2', msg=DISCOVERY, reason='Unreachable')]
    out, _ = run(chart, t, cds, comps, name='prod-eu')
    expect(f, 'Down: no authn hint from a stale status', out['authnAlert']['show'], False)
    # A chart problem of ANOTHER cluster's blueprint, or of the same name in another namespace, is not this one's.
    t = [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40)]
    other = [cd('payments-api', 'prod-eu', 'Healthy', ns='team-payments', kind='Api', ready='False', reason='RemoteChartUnreachable'),
             cd('elsewhere', 'prod-us', 'Healthy', kind='Api', ready='False', reason='RemoteChartUnreachable')]
    out, _ = run(chart, t, other, {}, name='prod-eu')
    expect(f, 'another namespace\'s or another cluster\'s blueprint is not this cluster\'s problem', (out['chartAlert']['show'], out['blueprintCount']), (False, 0))
    # A failed blueprint read is "not known", not "all met".
    out, _ = run(chart, t, Err(UNAVAILABLE_503), {}, name='prod-eu')
    expect(f, 'blueprints unread: not known, and a dash', (out['prerequisites'][3]['state'], out['blueprintCount']), ('unknown', None))
    # A person who may read the cluster but may not LIST the blueprints gets an empty `compdefs` and no error: the page must not say "no blueprint", "none" or "no composition runs here".
    out, _ = run(chart, t, [], {}, name='prod-eu', may_list_defs=SAR_NO)
    expect(f, 'may not list the blueprints: not known, dashes, and the sentences that say "none" are the could-not-read ones',
           (out['prerequisites'][3]['state'], out['prerequisites'][3]['detail'], out['blueprintCount'], out['compositionsHead']),
           ('unknown', 'The blueprints could not be read', None, 'The compositions could not be read.'))
    out, _ = run(chart, t, [], {}, name='prod-eu', may_list_defs=SAR_YES)
    expect(f, 'CONTROL may list them and there are none: the page says none, and 0', (out['prerequisites'][3]['detail'], out['blueprintCount'], out['compositionsHead']),
           ('No blueprint targets this cluster yet', 0, 'No composition runs on this cluster yet.'))
    out, _ = run(chart, t, [], {}, name='prod-eu')
    expect(f, 'CONTROL no answer from the check: as before, a missing answer never blocks', (out['prerequisites'][3]['detail'], out['blueprintCount']), ('No blueprint targets this cluster yet', 0))
    return f


def check_the_private_chart_rule_is_gone(chart):
    """core-provider 2.13.156 projects chart credentials (both forms) to a target, so a private blueprint
    on a remote cluster is no longer a warning here, and nothing in any chart still says it is."""
    f = []
    t = [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40)]
    pub = cd('web', 'prod-eu', 'Healthy', kind='Web', ready='True')
    priv = cd('secret-app', 'prod-eu', 'Healthy', kind='Sec', ready='True')
    priv['spec']['chart']['credentials'] = {'username': 'u', 'passwordRef': {'name': 'pw', 'namespace': 'x', 'key': 'k'}}
    priv2 = cd('pull-app', 'prod-eu', 'Healthy', kind='Pul', ready='True')
    priv2['spec']['chart']['credentials'] = {'pullSecretRef': {'name': 'ps', 'namespace': 'x'}}
    out, _ = run(chart, t, [pub, priv, priv2], {}, name='prod-eu')
    expect(f, 'a private blueprint adds no warning row, in either credentials form', [p['state'] for p in out['prerequisites']], ['met', 'met', 'met', 'met', 'unknown'])
    expect(f, 'no row is about private charts', [p['label'] for p in out['prerequisites'] if 'rivate' in p['label']], [])
    rendered = json.dumps(out)
    expect(f, 'nothing in the output says a private chart cannot be pulled', ('core-provider#759' in rendered, 'rivate chart' in rendered), (False, False))
    for chart_name in ('portal', 'blueprints-page', 'marketplace-page', 'clusters-page'):
        text = ''.join(open(p).read() for p in glob.glob(os.path.join(REPO, 'helm', chart_name, 'templates', '*')))
        expect(f, f'{chart_name}: privateChartRule, privateChartInstallNotice, the row and the marker are gone',
               [k for k in ('privateChartRule', 'privateChartInstallNotice', 'Private charts pullable', 'core-provider#759') if k in text], [])
    return f


PC_SECRETS = [{'namespace': 'krateo-system', 'name': 'pull-a', 'definitions': [{'namespace': 'krateo-system', 'name': 'alpha'}, {'namespace': 'team-b', 'name': 'beta'}]},
              {'namespace': 'krateo-system', 'name': 'pull-b', 'definitions': [{'namespace': 'krateo-system', 'name': 'gamma'}]}]


def check_retire_vs_projected_credentials(chart):
    f = []
    live = {'count': 2, 'truncated': False, 'secrets': PC_SECRETS}
    # LIVE: blocked, the copies listed (names only), the instruction, and no field to type into.
    t = [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40, pc_reason='ProjectedCredentialsLive', pc=live)]
    out, _ = run(chart, t, [], {}, name='prod-eu')
    r = out['retire']
    expect(f, 'live: blocked, with a warning that names the copies', (r['blocked'], [(n['type'], n['title']) for n in r['notices']]),
           (True, [('warning', 'Credential copies are still on prod-eu')]))
    d = r['notices'][0]['description']
    expect(f, 'live: each Secret with the blueprints that use it, then the instruction', d[1:],
           ['krateo-system/pull-a (used by blueprint krateo-system/alpha, team-b/beta)', 'krateo-system/pull-b (used by blueprint krateo-system/gamma)',
            'Move or delete these blueprints first, then retire.'])
    expect(f, 'live: no "as of the last check", the cluster is reachable', 'last check' in json.dumps(d), False)
    form = widget_data(chart, 'Form', 'cluster-detail-retire-form', out, ex(name='prod-eu'), 'retire form (live copies)')
    expect(f, 'live: the primary is disabled', form['submitDisabled'], True)
    expect(f, 'live: the empty-cluster "Retiring removes it" notice is not shown', [n['title'] for n in r['notices'] if 'no blueprints' in n['title']], [])
    # LIVE and in use: both notices, the credentials first.
    out, _ = run(chart, t, [cd('web', 'prod-eu', 'Healthy', kind='Web')], {}, name='prod-eu')
    expect(f, 'live and in use: both reasons are told', [n['title'] for n in out['retire']['notices']], ['Credential copies are still on prod-eu', 'prod-eu is still in use'])
    # TRUNCATED: "and N more", from the exact count.
    many = [{'namespace': 'krateo-system', 'name': f'pull-{i:03d}', 'definitions': [{'namespace': 'krateo-system', 'name': f'bp-{i}'}]} for i in range(100)]
    t = [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40, pc_reason='ProjectedCredentialsLive', pc={'count': 130, 'truncated': True, 'secrets': many})]
    out, _ = run(chart, t, [], {}, name='prod-eu')
    d = out['retire']['notices'][0]['description']
    expect(f, 'truncated: ten Secrets, then "and 120 more", then the instruction', (len(d), d[-2], d[-1], d[1].split(' ')[0]),
           (13, 'and 120 more', 'Move or delete these blueprints first, then retire.', 'krateo-system/pull-000'))
    # UNKNOWN: the last readable list, said as such; still blocked.
    t = [target('prod-eu', 'Down', 'v1.36.2', msg=DISCOVERY, reason='Unreachable', pc_reason='ProjectedCredentialsUnknown', pc=live)]
    out, _ = run(chart, t, [], {}, name='prod-eu')
    r = out['retire']
    expect(f, 'unknown: blocked, a warning', (r['blocked'], [(n['type'], n['title']) for n in r['notices']]), (True, [('warning', 'Credential copies may still be on prod-eu')]))
    d = r['notices'][0]['description']
    expect(f, 'unknown: "as of the last check", and the last list', ('as of the last check' in d[0], d[1].startswith('krateo-system/pull-a'), d[-1]),
           (True, True, 'Move or delete these blueprints first, then retire.'))
    t = [target('prod-eu', 'Down', msg=DISCOVERY, reason='Unreachable', pc_reason='ProjectedCredentialsUnknown')]
    out, _ = run(chart, t, [], {}, name='prod-eu')
    expect(f, 'unknown with no list recorded: still blocked, and says so', (out['retire']['blocked'], out['retire']['notices'][0]['description'][-1]), (True, 'No list was recorded.'))
    # THE REASON WINS over the field: a stale list under NoProjectedCredentials does not block.
    t = [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40, pc_reason='NoProjectedCredentials', pc=live)]
    out, _ = run(chart, t, [], {}, name='prod-eu')
    expect(f, 'NoProjectedCredentials: today\'s behaviour, whatever the field holds', (out['retire']['blocked'], [n['title'] for n in out['retire']['notices']]),
           (False, ['prod-eu has no blueprints and no compositions you can see']))
    # ABSENT condition (an older core-provider): today's behaviour.
    out, _ = run(chart, [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40)], [], {}, name='prod-eu')
    expect(f, 'no condition: not blocked, the usual notice', (out['retire']['blocked'], [n['title'] for n in out['retire']['notices']]),
           (False, ['prod-eu has no blueprints and no compositions you can see']))
    # ABANDONED: stated plainly, with the reason; Retire is not blocked; the portal never offers the annotation.
    t = [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40, pc_reason='ProjectedCredentialsAbandoned', abandon='the cluster is gone for good')]
    out, _ = run(chart, t, [], {}, name='prod-eu')
    r = out['retire']
    expect(f, 'abandoned: said plainly, with the reason, and not blocked', (r['blocked'], r['notices'][0]['title'], 'Reason given: the cluster is gone for good' in r['notices'][0]['description'][0]),
           (False, 'Credential copies were left on the cluster on purpose', True))
    t = [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40, pc_reason='ProjectedCredentialsAbandoned', abandon='')]
    out, _ = run(chart, t, [], {}, name='prod-eu')
    expect(f, 'abandoned with no reason given: still said, no empty "Reason given"', 'Reason given' in json.dumps(out['retire']['notices']), False)
    # NEVER OFFERED: no widget of the chart mentions the annotation, and no write sets it.
    named = sorted(os.path.basename(p) for p in glob.glob(os.path.join(CHART_DIR, 'templates', '*')) if 'abandon-projected-credentials' in open(p).read())
    expect(f, 'the annotation is only READ, by the RESTAction projection: no widget, form or button names it', named, ['restaction.cluster-detail.yaml'])
    expect(f, 'no write payload carries an annotation', 'annotations' in json.dumps(chart.get('Form', 'cluster-detail-retire-form')['spec']) or 'annotations' in json.dumps(chart.get('Form', 'cluster-detail-edit-form')['spec']), False)
    return f


def check_a_target_being_deleted(chart):
    f = []
    live = {'count': 2, 'truncated': False, 'secrets': PC_SECRETS}
    t = [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40, deleting=True, pc_reason='ProjectedCredentialsLive', pc=live)]
    out, _ = run(chart, t, [], {}, name='prod-eu')
    ra = out['retiringAlert']
    expect(f, 'terminating: the alert says what it waits for', (ra['show'], ra['type'], ra['title']),
           (True, 'warning', 'Retiring: waiting for credential copies to be removed'))
    expect(f, 'terminating: the copies still there are listed', ra['rows'][0:2], ['Still copied:', 'krateo-system/pull-a (used by blueprint krateo-system/alpha, team-b/beta)'])
    expect(f, 'terminating: no Edit, no Retire, greyed or not', (out['may'], out['denied']), ({'edit': False, 'retire': False}, {'edit': False, 'retire': False}))
    page = widget_data(chart, 'Flex', 'page-cluster-detail', out, ex(name='prod-eu'), 'page (terminating)')
    expect(f, 'terminating: the page carries the alert under the header', ids(page['items'])[:2], ['cluster-detail-page-header', 'cluster-detail-retiring-alert'])
    al = widget_data(chart, 'Alert', 'cluster-detail-retiring-alert', out, ex(name='prod-eu'), 'retiring alert')
    expect(f, 'terminating: the Alert', (al['type'], al['titleKey']), ('warning', 'app.clusters.alert.retiring-finalizing-title'))
    acts = widget_data(chart, 'Flex', 'cluster-detail-actions', out, ex(name='prod-eu'), 'actions (terminating)')
    expect(f, 'terminating: the actions row offers neither', ids(acts['items']), [i for i in ids(acts['items']) if i not in ('cluster-detail-edit', 'cluster-detail-more')])
    # a target that is not being deleted carries no alert, and keeps its controls
    out, _ = run(chart, [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40)], [], {}, name='prod-eu')
    expect(f, 'not deleting: no alert, controls kept', (out['retiringAlert']['show'], out['may']), (False, {'edit': True, 'retire': True}))
    page = widget_data(chart, 'Flex', 'page-cluster-detail', out, ex(name='prod-eu'), 'page (not terminating)')
    expect(f, 'not deleting: the alert is not on the page', 'cluster-detail-retiring-alert' in ids(page['items']), False)
    # unreachable while terminating: the list is "as of the last check"
    t = [target('prod-eu', 'Down', msg=DISCOVERY, reason='Unreachable', deleting=True, pc_reason='ProjectedCredentialsUnknown', pc=live)]
    out, _ = run(chart, t, [], {}, name='prod-eu')
    expect(f, 'terminating and unreachable: as of the last check', out['retiringAlert']['rows'][0], 'As of the last check (the cluster could not be reached):')
    # abandoned while terminating: said plainly, with the reason
    t = [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40, deleting=True, pc_reason='ProjectedCredentialsAbandoned', abandon='decommissioned')]
    out, _ = run(chart, t, [], {}, name='prod-eu')
    expect(f, 'terminating and abandoned: said, with the reason', out['retiringAlert']['details'], 'Credential copies were left on the cluster on purpose. Reason given: decommissioned')
    return f


def check_compositions_come_from_the_hub(chart):
    f = []
    targets, cds, comps = down_fleet(reason='Unreachable')
    out, dialled = run(chart, targets, cds, comps)
    expect(f, 'on a Down cluster the card is tagged, with no time', out['stale'], True)
    card = widget_data(chart, 'Card', 'card-cluster-detail-compositions', out, ex(), 'compositions card (Down)')
    expect(f, 'card: the tag and the line, as messages', (card['extraKey'], card['extraVariant'], card['extraStatus'], card['headerLeftKey'], card['headerLeftParams']['count']),
           ('app.clusters.detail.stale-tag', 'tag', 'gold', 'app.clusters.detail.compositions-head-count', 3))
    expect(f, 'statuses read Unknown, newest first', [(c['name'], c['readyLabel'], c['readyColor']) for c in out['compositions']],
           [('fireworks-eu', 'Unknown', 'gray'), ('ledger-prod', 'Unknown', 'gray'), ('checkout-prod', 'Unknown', 'gray')])
    tbl = widget_data(chart, 'Table', 'cluster-detail-compositions', out, ex(), 'compositions table')
    expect(f, 'table: columns', [c['title'] for c in tbl['columns']], ['Name', 'Namespace', 'Kind', 'Status', 'Created'])
    first = {c['valueKey']: c for c in tbl['dataSource'][0]}
    expect(f, 'table: a row', (first['name']['stringValue'], first['namespace']['stringValue'], first['kind']['stringValue'],
                               first['status']['stringValue'], first['status']['color'], first['created']['format']),
           ('fireworks-eu', 'krateo-system', 'Cache', 'Unknown', 'gray', 'relative'))
    expect(f, 'table: a row opens the composition by the route the RA built (verbatim)', tbl['rowNavigateTo'], '{route}')
    expect(f, 'the route is /compositions/<ns>/<name>?apiVersion=<group/version>&kind=<Kind>, URL-encoded',
           out['compositions'][0]['route'].startswith('/compositions/krateo-system/') and '?apiVersion=composition.krateo.io%2Fv1-0-0&kind=' in out['compositions'][0]['route'], True)
    # THE READ: the hub, the caller's own, one LIST per Kind of THIS cluster's blueprints.
    expect(f, 'it lists the hub, one LIST per generated Kind of this cluster\'s blueprints',
           sorted(p for n, p in dialled if n == 'compositions'), sorted([PATHS['apis'], PATHS['caches']]))
    ra = chart.get('RESTAction', 'cluster-detail')
    for step in ra['spec']['api']:
        expect(f, f'step {step["name"]}: no endpointRef (nothing dials a spoke)', 'endpointRef' in step, False)
        if step['name'] in ('targets', 'compdefs', 'compositions'):
            expect(f, f'step {step["name"]}: read as the caller (userAccessFilter, per namespace)',
                   (step.get('userAccessFilter') or {}).get('namespaceFrom'), '.metadata.namespace')
    # The attribution is by the labels naming the blueprint: another cluster's, another namespace's and an
    # unlabelled composition are not on this cluster.
    comps2 = {PATHS['apis']: [comp('mine', 'Api', 'payments-api'),
                              comp('same-blueprint-name-elsewhere', 'Api', 'payments-api', ns='team-payments', bp_ns='team-payments'),
                              comp('unlabelled', 'Api', 'payments-api', label=False),
                              comp('another-cluster', 'Api', 'other-cd')]}
    targets = [target('prod-us', 'Healthy', 'v1.36.1', probed_ago=60)]
    cds2 = [cd('payments-api', 'prod-us', 'Healthy', kind='Api'), cd('other-cd', 'prod-eu', 'Healthy', kind='Api')]
    out, dialled = run(chart, targets, cds2, comps2)
    expect(f, 'attribution by the blueprint\'s labels', [c['name'] for c in out['compositions']], ['mine'])
    expect(f, 'only this cluster\'s Kind is read', [p for n, p in dialled if n == 'compositions'], [PATHS['apis']])
    # A cluster with no blueprint dials nothing.
    out, dialled = run(chart, targets, [], {})
    expect(f, 'no blueprint, no read', [p for n, p in dialled if n == 'compositions'], [])
    expect(f, 'no composition: said, and the card says so', (out['compositionsHead'], out['compositionCount']), ('No composition runs on this cluster yet.', 0))
    # A failed read is not "none".
    resp = {'targets': targets, 'compdefs': cds2, 'compositions': Err(UNAVAILABLE_503), 'mayPatch': SAR_YES, 'mayDelete': SAR_YES}
    out, _ = resolve(chart, resp, ex())
    expect(f, 'compositions unread: a dash and a sentence, never a 0', (out['compositionCount'], out['compositionsHead']), (None, 'The compositions could not be read.'))
    # The most there are: 100, newest first, and the line says how many.
    many = {PATHS['apis']: [comp(f'c{i:03d}', 'Api', 'payments-api', created_ago=i * 60) for i in range(130)]}
    out, _ = run(chart, targets, cds2, many)
    expect(f, 'capped at 100, newest first', (len(out['compositions']), out['compositions'][0]['name'], out['compositionCount']), (100, 'c000', 130))
    expect(f, 'the line says it', out['compositionsHead'], 'The 100 newest of 130, read from this platform as you.')
    # Nothing the old page needed survives.
    for kind, name in (('RESTAction', 'cluster-compositions'), ('Card', 'card-cluster-detail-live'), ('Table', 'cluster-detail-live'),
                       ('Paragraph', 'cluster-detail-live-status')):
        try:
            chart.get(kind, name)
            f.append(f'{kind} {name} is still rendered: the spoke read-back should be gone')
        except LookupError:
            pass
    text = json.dumps(chart.docs)
    expect(f, 'no `-endpoint` Secret is named anywhere in the chart', '-endpoint' in text, False)
    expect(f, 'no endpointRef anywhere in the chart', 'endpointRef' in text, False)
    expect(f, 'no spoke read-back value is read', ('spoke' + 'Readback') in text, False)
    return f


def check_two_same_named_clusters(chart):
    f = []
    targets = [target('prod', 'Healthy', 'v1.36.2', probed_ago=30, ns='krateo-system'),
               target('prod', 'Down', 'v1.36.0', probed_ago=900, ns='team-payments', msg=DISCOVERY, reason='Unreachable')]
    cds = [cd('web', 'prod', 'Healthy', ns='krateo-system', kind='Web'), cd('pay-a', 'prod', 'Down', ns='team-payments', kind='Pay'),
           cd('pay-b', 'prod', 'Down', ns='team-payments', kind='Pay')]
    comps = {PATHS['webs']: [comp('w1', 'Web', 'web')],
             '/apis/composition.krateo.io/v1-2-0/pays': [comp('p1', 'Pay', 'pay-a', ns='team-payments'), comp('p2', 'Pay', 'pay-b', ns='team-payments')]}
    a, da = run(chart, targets, cds, comps, ns='krateo-system', name='prod')
    b, db = run(chart, targets, cds, comps, ns='team-payments', name='prod')
    expect(f, 'the same name, two pages: namespace and health differ',
           ((a['namespace'], a['healthLabel'], a['version']), (b['namespace'], b['healthLabel'], b['version'])),
           (('krateo-system', 'Healthy', 'v1.36.2'), ('team-payments', 'Down', 'v1.36.0')))
    expect(f, 'each counts its own namespace\'s blueprints and compositions', ((a['blueprintCount'], a['compositionCount']), (b['blueprintCount'], b['compositionCount'])),
           ((1, 1), (2, 2)))
    expect(f, 'each lists its own blueprints', ([x['name'] for x in a['blueprints']], [x['name'] for x in b['blueprints']]), (['web'], ['pay-a', 'pay-b']))
    expect(f, 'each reads only its own Kinds', ([p for n, p in da if n == 'compositions'], [p for n, p in db if n == 'compositions']),
           ([PATHS['webs']], ['/apis/composition.krateo.io/v1-2-0/pays']))
    expect(f, 'only the Down one has a diagnosis', (a['diagnosis']['show'], b['diagnosis']['show']), (False, True))
    expect(f, 'the Overview names the namespace', ([i['value'] for i in a['overview'] if i['label'] == 'Namespace'], [i['value'] for i in b['overview'] if i['label'] == 'Namespace']),
           (['krateo-system'], ['team-payments']))
    expect(f, 'the Ask link carries the namespace', (a['askHref'].partition('?')[0], b['askHref'].partition('?')[0]),
           ('/clusters/krateo-system/prod', '/clusters/team-payments/prod'))
    # A namespace that holds no such cluster: not found, said so, no cards.
    c, _ = run(chart, targets, cds, comps, ns='other', name='prod')
    expect(f, 'a third namespace holds no such cluster', (c['found'], c['healthLabel'], c['missing']['title']), (False, 'NotFound', 'No such cluster'))
    expect(f, 'it names the namespace asked', 'in other' in c['missing']['subTitle'], True)
    page = widget_data(chart, 'Flex', 'page-cluster-detail', c, ex('other', 'prod'), 'page (not found)')
    expect(f, 'not found: the header and the sentence, no cards', ids(page['items']), ['cluster-detail-page-header', 'cluster-detail-missing'])
    res = widget_data(chart, 'Result', 'cluster-detail-missing', c, ex('other', 'prod'), 'missing result')
    expect(f, 'result', (res['status'], res['title']), ('info', 'No such cluster'))
    hdr = widget_data(chart, 'PageHeader', 'cluster-detail-page-header', c, ex('other', 'prod'), 'header (not found)')
    acts = widget_data(chart, 'Flex', 'cluster-detail-actions', c, ex('other', 'prod'), 'header actions (not found)')
    expect(f, 'not found: the header has Ask only, no Edit, no menu', (ids(hdr['items']), ids(acts['items'])), (['cluster-detail-actions'], ['cluster-detail-ask-agentiko']))
    expect(f, 'not found: a gray NotFound pill', hdr['tags'], [{'label': 'NotFound', 'color': 'gray', 'labelKey': 'app.clusters.pill.not-found'}])
    # A failed read is not "no such cluster".
    out, _ = resolve(chart, {'targets': Err(UNAVAILABLE_503), 'compdefs': [], 'mayPatch': SAR_YES, 'mayDelete': SAR_YES}, ex())
    expect(f, 'a failed read says so', (out['found'], out['missing']['status'], out['missing']['title']), (False, 'error', 'The cluster could not be read.'))
    expect(f, 'it says the class, never the error text', ('the read timed out' in out['missing']['subTitle'], 'upstream timeout' in out['missing']['subTitle']), (True, False))
    # Route params are sanitised to the characters a name can hold.
    out, _ = run(chart, targets, cds, comps, ns='krateo-system', name='prod"; drop')
    expect(f, 'a crafted name is stripped, not trusted', (out['found'], out['name']), (False, 'proddrop'))
    return f


def check_retire_in_use(chart):
    f = []
    targets, cds, comps = down_fleet(reason='Unreachable')
    cds = cds + [cd('extra-a', 'prod-us', 'Down', kind='Cache'), cd('extra-b', 'prod-us', 'Down', kind='Cache')]
    comps[PATHS['caches']] += [comp('fw2', 'Cache', 'fireworks-app')]
    out, _ = run(chart, targets, cds, comps)
    r = out['retire']
    expect(f, 'in use: blocked', (r['blocked'], r['title']), (True, 'Retire prod-us'))
    expect(f, 'one warning notice, with the impact list', [(n['type'], n['title']) for n in r['notices']], [('warning', 'prod-us is still in use')])
    expect(f, 'the impact: counts and the first two names, then +N', lines(r['notices'][0]),
           ['Move or remove these first. Nothing is deleted from this dialog.',
            '4 blueprints: payments-api, fireworks-app, +2',
            lines(r['notices'][0])[2],
            'This is what your role can see; it may not list everything.'])
    expect(f, 'compositions line names a count and names', lines(r['notices'][0])[2].startswith('4 compositions: '), True)
    form = widget_data(chart, 'Form', 'cluster-detail-retire-form', out, ex(), 'retire form (in use)')
    expect(f, 'form: the primary is disabled, and says Retire cluster', (form['submitDisabled'], form['buttonConfig']['primary']['label']), (True, 'Retire cluster'))
    expect(f, 'form: the notice is the impact', [n['title'] for n in form['notices']], ['prod-us is still in use'])
    expect(f, 'form: while Retire is refused the primary is disabled whatever is typed', form['submitDisabled'], True)
    expect(f, 'form: the title is a message with the name', (form['titleKey'], form['titleParams']), ('app.clusters.retire.title', {'name': 'prod-us'}))
    # Even a Down cluster with blueprints but no compositions is in use.
    out, _ = run(chart, targets, [cd('only-bp', 'prod-us', 'Down', kind='Api')], {})
    expect(f, 'a blueprint alone is use', out['retire']['blocked'], True)
    # Another namespace's blueprint of the same name is not use.
    out, _ = run(chart, targets, [cd('only-bp', 'prod-us', 'Down', ns='team-payments', kind='Api')], {})
    expect(f, 'a blueprint of another namespace is not use', out['retire']['blocked'], False)
    return f


def check_retire_empty(chart):
    f = []
    t = [target('edge-milan', 'Healthy', 'v1.36.0', probed_ago=60, ns='team-payments', secret='milan-kc')]
    out, _ = run(chart, t, [], {}, ns='team-payments', name='edge-milan')
    r = out['retire']
    expect(f, 'empty: not blocked', r['blocked'], False)
    expect(f, 'an info notice, and the Secret is left alone', [(n['type'], n['title']) for n in r['notices']],
           [('info', 'edge-milan has no blueprints and no compositions you can see')])
    expect(f, 'it says the Secret is not touched', 'The kubeconfig Secret team-payments/milan-kc is not touched.' in r['notices'][0]['description'][0], True)
    form = widget_data(chart, 'Form', 'cluster-detail-retire-form', out, ex('team-payments', 'edge-milan'), 'retire form (empty)')
    expect(f, 'form: enabled, and the typed name is the Form\'s own typedConfirmation', (form['submitDisabled'], form['typedConfirmation']),
           (False, {'prompt': 'Type the cluster name to confirm', 'promptKey': 'app.clusters.retire.confirm-prompt', 'text': 'edge-milan'}))
    out2, _ = run(chart, [target('prod.eu', 'Healthy', 'v1.36.0', probed_ago=60)], [], {}, name='prod.eu')
    expect(f, 'a dot in the name is compared as typed', widget_data(chart, 'Form', 'cluster-detail-retire-form', out2, ex(name='prod.eu'), 'retire form (dot)')['typedConfirmation']['text'], 'prod.eu')
    act = form['actions']['rest'][0]
    expect(f, 'the submit is one rest action that navigates to /clusters on success', (act['id'], act['resourceRefId'], act['onSuccessNavigateTo']),
           ('retire', 'delete-target', '/clusters'))
    expect(f, 'its body names the one target, so the engine addresses the right one', act['payload']['metadata'], {'name': 'edge-milan', 'namespace': 'team-payments'})
    expect(f, 'its confirmation says nothing else is deleted', act['confirmation']['message'],
           'This removes the cluster from the registry. Nothing else is deleted: no blueprint, no composition, and not the kubeconfig Secret.')
    ref = chart.get('Form', 'cluster-detail-retire-form')['spec']['resourcesRefsTemplate']
    expect(f, 'ONE write: a DELETE of kubernetestargets, by the route\'s name and namespace',
           [(r['template']['verb'], r['template']['resource'], r['template']['apiVersion'], r['template']['name'], r['template']['namespace']) for r in ref],
           [('DELETE', 'kubernetestargets', 'core.krateo.io/v1alpha1', '${ .name }', '${ .namespace }')])
    expect(f, 'it sends no cascade: no deleteOptions, no payloadToOverride', ('payloadToOverride' in act, 'propagationPolicy' in json.dumps(act)), (False, False))
    return f


def check_edit_credentials(chart):
    f = []
    t = [target('prod-us', 'Down', 'v1.36.1', msg=CREDENTIALS, secret='old-kc', secret_ns='team-secrets', key='kc.yaml')]
    out, _ = run(chart, t)
    expect(f, 'the form opens on the current reference', out['edit'], {'unread': False, 'secretName': 'old-kc', 'secretNamespace': 'team-secrets', 'secretKey': 'kc.yaml'})
    form = widget_data(chart, 'Form', 'cluster-detail-edit-form', out, ex(), 'edit form')
    expect(f, 'initial values', form['initialValues'], {'secretName': 'old-kc', 'secretNamespace': 'team-secrets', 'secretKey': 'kc.yaml'})
    expect(f, 'three typed fields, all required', (sorted(form['schema']['properties']), sorted(form['schema']['required'])),
           (['secretKey', 'secretName', 'secretNamespace'], ['secretKey', 'secretName', 'secretNamespace']))
    expect(f, 'save is disabled until something changes', form['submitDisabledWhenPristine'], True)
    expect(f, 'it says the Secret is never read', 'never reads the Secret' in form['notices'][0]['title'], True)
    act = form['actions']['rest'][0]
    expect(f, 'a merge-patch', [h for h in act['headers']], ['Content-Type: application/merge-patch+json'])
    expect(f, 'it overrides the three fields of kubeconfigRef and nothing else', [o['name'] for o in act['payloadToOverride']],
           ['spec.kubeconfigRef.name', 'spec.kubeconfigRef.namespace', 'spec.kubeconfigRef.key'])
    expect(f, 'the body names the target, so the engine addresses the right one', act['payload']['metadata'], {'name': 'prod-us', 'namespace': 'krateo-system'})
    expect(f, 'confirmation', act['confirmation']['title'], 'Change the credentials for prod-us?')
    ref = chart.get('Form', 'cluster-detail-edit-form')['spec']['resourcesRefsTemplate']
    expect(f, 'ONE write: a PATCH of kubernetestargets, by the route\'s name and namespace',
           [(r['template']['verb'], r['template']['resource'], r['template']['name'], r['template']['namespace']) for r in ref],
           [('PATCH', 'kubernetestargets', '${ if (.edit.unread != false) then "" else .name end }', '${ if (.edit.unread != false) then "" else .namespace end }')])
    # The Secret NAMES are typed: nothing reads a Secret.
    ra_text = json.dumps(chart.get('RESTAction', 'cluster-detail'))
    expect(f, 'the RESTAction reads no Secret', '/secrets' in ra_text or '"secrets"' in ra_text or 'resource: secrets' in ra_text, False)
    return f


def check_controls_follow_the_authorizer(chart):
    f = []
    targets, cds, comps = down_fleet(reason='Unreachable')
    cases = [('may both', SAR_YES, SAR_YES, ['cluster-detail-ask-agentiko', 'cluster-detail-edit', 'cluster-detail-more']),
             ('may edit only', SAR_YES, SAR_NO, ['cluster-detail-ask-agentiko', 'cluster-detail-edit', 'cluster-detail-more']),
             ('may delete only', SAR_NO, SAR_YES, ['cluster-detail-ask-agentiko', 'cluster-detail-edit', 'cluster-detail-more']),
             ('may neither', SAR_NO, SAR_NO, ['cluster-detail-ask-agentiko', 'cluster-detail-edit', 'cluster-detail-more']),
             ('authorizer could not say', Err(UNAVAILABLE_503), Err(UNAVAILABLE_503), ['cluster-detail-ask-agentiko', 'cluster-detail-edit', 'cluster-detail-more'])]
    for label, patch, delete, want in cases:
        out, _ = run(chart, targets, cds, comps, patch=patch, delete=delete)
        hdr = widget_data(chart, 'Flex', 'cluster-detail-actions', out, ex(), f'header actions ({label})')
        expect(f, f'{label}: the header\'s actions', ids(hdr['items']), want)
        dd = widget_data(chart, 'Dropdown', 'cluster-detail-more', out, ex(), f'menu ({label})')
        expect(f, f'{label}: the menu holds Retire only when the header mounts it', ids(dd['items']),
               ['cluster-detail-retire'] if 'cluster-detail-more' in want else [])
        for b, sar, key in (('edit', patch, 'app.clusters.card.edit-denied'), ('retire', delete, 'app.clusters.retire.denied')):
            w = widget_data(chart, 'Button', f'cluster-detail-{b}', out, ex(), f'{b} ({label})')
            expect(f, f'{label}: {b} is greyed only on an explicit no, with its reason', (w['disabled'], w['disabledReasonKey']), (sar is SAR_NO, key))
    out, _ = run(chart, targets, cds, comps)
    hd = widget_data(chart, 'PageHeader', 'cluster-detail-page-header', out, ex(), 'header')
    expect(f, 'the pill and the second line', (hd['tags'], hd['subtitleKey'], hd['subtitleParams'], hd['title']),
           ([{'label': 'Down', 'color': 'red', 'labelKey': 'app.clusters.pill.down'}], 'app.clusters.header.subtitle-down',
            {'namespace': 'krateo-system', 'since': f'{{moment:{ts(14 * 60)}}}'}, 'prod-us'))
    for kind, name in (('Button', 'cluster-detail-edit'), ('Button', 'cluster-detail-retire'), ('Button', 'cluster-detail-ask-agentiko')):
        widget_data(chart, kind, name, out, ex(), f'{name}')
    retire = chart.get('Button', 'cluster-detail-retire')['spec']['widgetData']
    expect(f, 'Retire is danger-styled and opens a Drawer (a Modal is never closed by a successful write)',
           (retire['danger'], retire['actions']['openDrawer'][0]['type'], retire['actions']['openDrawer'][0]['resourceRefId'], 'openModal' in retire['actions']),
           (True, 'openDrawer', 'retire-form', False))
    edit = chart.get('Button', 'cluster-detail-edit')['spec']['widgetData']
    expect(f, 'Edit opens the drawer', (edit['actions']['openDrawer'][0]['type'], edit['actions']['openDrawer'][0]['resourceRefId']), ('openDrawer', 'edit-form'))
    return f


def check_overview_and_asks(chart):
    f = []
    targets, cds, comps = down_fleet(reason='Unreachable')
    out, _ = run(chart, targets, cds, comps)
    expect(f, 'overview rows', [(i['label'], i['value']) for i in out['overview']],
           [('Namespace', 'krateo-system'), ('Kubeconfig Secret', 'krateo-system/prod-us-kubeconfig (key kubeconfig)'), ('K8s version', 'v1.36.1'),
            ('Last probe', ts(14 * 60)), ('Probes', 'every 30 s while Down'), ('Blueprints', '2'), ('Compositions', '3')])
    d = widget_data(chart, 'Descriptions', 'descriptions-cluster-detail-overview', out, ex(), 'overview')
    expect(f, 'the last probe is a time the browser writes', [(i['label'], i.get('format')) for i in d['items'] if i['label'] == 'Last probe'], [('Last probe', 'ago')])
    expect(f, 'an absent fact is a dash and has no format', [i for i in d['items'] if i['label'] == 'Probes' and 'format' in i], [])
    out, _ = run(chart, [target('edge', ns='krateo-system')], [], {}, name='edge')
    expect(f, 'never probed: dashes, not guesses', [(i['label'], i['value']) for i in out['overview'] if i['label'] in ('K8s version', 'Last probe', 'Probes')],
           [('K8s version', '—'), ('Last probe', '—'), ('Probes', '—')])
    # The Ask prompt keeps its wording and now carries the route's namespace and the message.
    out, _ = run(chart, [target('prod-us', 'Down', 'v1.36.1', msg='', ready='False', down_ago=100)], [cd('a', 'prod-us', 'Down', kind='A'), cd('b', 'prod-us', 'Healthy', kind='B')], {})
    path, _, qs = out['askHref'].partition('?')
    prompt = urllib.parse.parse_qs(qs)['ask'][0]
    expect(f, 'the Ask link is this page, with its namespace', path, '/clusters/krateo-system/prod-us')
    expect(f, 'the Ask prompt', prompt, 'Diagnose cluster "prod-us": its connection is Down (last probe ' + ts(86400 * 3) + '), Kubernetes v1.36.1, and 2 blueprints target it (1 report it Down). Is it reachable and healthy? If not, explain why and how to restore it.')
    out, _ = run(chart, [target('prod-us', 'Down', 'v1.36.1', msg=DISCOVERY, probed_ago=60)], [], {})
    prompt = urllib.parse.parse_qs(out['askHref'].partition('?')[2])['ask'][0]
    expect(f, 'the prompt carries the message when there is one', f'Its Ready message is: {DISCOVERY}.' in prompt, True)
    out, _ = run(chart, [], [], {}, name='nope')
    expect(f, 'not found: no link, so the Button falls back to /clusters', out['askHref'], '')
    return f


def check_links_and_routes(chart):
    f = []
    root = chart.get('Flex', 'page-cluster-detail')
    expect(f, 'the route is /clusters/{namespace}/{name}', root['metadata']['annotations']['krateo.io/nav-path'], '/clusters/{namespace}/{name}')
    # Every widget the page reaches declares both route params as keyExtras (lint-keyextras checks it from the
    # repo root; this keeps the local reading honest, on the widgets this page ADDED).
    for d in chart.docs:
        if str(d.get('apiVersion', '')).startswith('widgets.templates.krateo.io') and 'cluster-detail' in d['metadata']['name']:
            # The edit Form is also reached from /clusters (a card's Edit credentials), so it takes that page's filter params too.
            want = EXTRAS_KEYS + ['health', 'q', 'view'] if d['metadata']['name'] == 'cluster-detail-edit-form' else EXTRAS_KEYS
            expect(f, f'{d["kind"]} {d["metadata"]["name"]} keyExtras', d['spec'].get('keyExtras'), want)
    # No one-segment link to a cluster survives anywhere in the chart's rendered text.
    text = json.dumps(chart.docs)
    # A hit is a one-segment path; `/clusters/<ns>/<name>` has a second segment and is fine.
    one_segment = [m for m in re.findall(r'/clusters/([A-Za-z0-9{][^"\\/?\s]*)(/[^"\\/?\s]*)?', text) if m[1] == '' and m[0] != 'register']
    expect(f, 'no one-segment /clusters/{name} link or route is left in the chart', one_segment, [])
    return f


def check_rbac_is_the_callers(chart):
    f = []
    rules = []
    for d in chart.docs:
        if d.get('kind') in ('Role', 'ClusterRole'):
            for r in d.get('rules') or []:
                rules.append((d['kind'], d['metadata']['name'], tuple(r.get('apiGroups') or []), tuple(r.get('resources') or []), tuple(r.get('verbs') or [])))
    expect(f, 'no ClusterRole is shipped (the reads are the caller\'s, per namespace)', [r for r in rules if r[0] == 'ClusterRole'], [])
    expect(f, 'no rule of this chart names kubernetestargets or a verb that writes',
           [r for r in rules if 'kubernetestargets' in r[3] or set(r[4]) & {'create', 'patch', 'update', 'delete', 'deletecollection', '*'}], [])
    expect(f, 'the rules are the page readers\': widgets get/list, restactions get',
           sorted({(r[2], r[3], r[4]) for r in rules}),
           [(('templates.krateo.io',), ('restactions',), ('get',)), (('widgets.templates.krateo.io',), ('*',), ('get', 'list'))])
    # The chart's whole write surface is one PATCH and one DELETE of kubernetestargets (the register form's
    # POST is the third).
    writes = []
    for d in chart.docs:
        spec = d.get('spec') or {}
        for r in (spec.get('resourcesRefs') or {}).get('items', []) + [t['template'] for t in spec.get('resourcesRefsTemplate') or []]:
            if r.get('verb') in ('POST', 'PUT', 'PATCH', 'DELETE'):
                writes.append((d['metadata']['name'], r['verb'], r.get('resource')))
    expect(f, 'every write of the chart', sorted(writes), [('cluster-detail-diagnosis-recheck', 'PATCH', 'kubernetestargets'), ('cluster-detail-edit-form', 'PATCH', 'kubernetestargets'),
                                                          ('cluster-detail-retire-form', 'DELETE', 'kubernetestargets'),
                                                          ('register-cluster', 'POST', 'kubernetestargets')])
    return f


def check_the_chart_leaves_the_old_spoke_values_behind(chart):
    f = []
    values = open(os.path.join(CHART_DIR, 'values.yaml'), encoding='utf-8').read()
    schema = json.load(open(os.path.join(CHART_DIR, 'values.schema.json'), encoding='utf-8'))
    expect(f, 'values.yaml no longer carries the spoke read-back namespace', ('spoke' + 'Readback') in values, False)
    expect(f, 'neither does the schema', sorted(schema['properties']), ['namespace', 'readerGroups', 'serviceDeskNamespace'])
    return f


def used_by(count, names=None, truncated=False):
    """status.usedBy as core-provider 2.13.155 writes it: definitions only, sorted, at most 100 names."""
    names = names if names is not None else [f'def-{i:03d}' for i in range(min(count, 100))]
    return {'definitionCount': count, 'definitions': [{'name': n} for n in names], 'truncated': truncated, 'observedAt': ts(30)}


def check_used_by_is_the_definition_count_when_present(chart):
    f = []
    # ABSENT (a core-provider before 2.13.155): the scan of the definitions the caller may list, as ever.
    targets, cds, comps = down_fleet(reason='Unreachable')
    out, _ = run(chart, targets, cds, comps)
    expect(f, 'absent: the scan counts (2 definitions)', (out['blueprintCount'], [i['value'] for i in out['overview'] if i['label'] == 'Blueprints']), (2, ['2']))
    # PRESENT: the count is usedBy's and the scan's is not shown beside it. 7 definitions, the caller sees 2.
    targets[0] = target('prod-us', 'Down', 'v1.36.1', probed_ago=14 * 60, msg=DISCOVERY, down_ago=14 * 60, reason='Unreachable',
                        used_by=used_by(7, ['alpha', 'bravo', 'charlie', 'delta', 'echo', 'foxtrot', 'golf']))
    out, _ = run(chart, targets, cds, comps)
    expect(f, 'present: one figure, usedBy\'s', (out['blueprintCount'], [i['value'] for i in out['overview'] if i['label'] == 'Blueprints']), (7, ['7']))
    desc = lines(out['retire']['notices'][0])
    expect(f, 'retire names usedBy\'s definitions and not the scan\'s', desc[1], '7 blueprints: alpha, bravo, charlie, delta, echo, foxtrot, golf')
    expect(f, 'the scan\'s names are nowhere in the impact', any('payments-api' in line for line in desc), False)
    expect(f, 'the compositions line still comes from the hub scan (usedBy counts definitions only)', desc[2].startswith('3 compositions: '), True)
    # TRUNCATED: 100 names for 130 definitions; the sentence shows eight and "and N more", the count is the true one.
    targets[0] = target('prod-us', 'Down', 'v1.36.1', probed_ago=14 * 60, msg=DISCOVERY, down_ago=14 * 60, reason='Unreachable',
                        used_by=used_by(130, truncated=True))
    out, _ = run(chart, targets, cds, comps)
    expect(f, 'truncated: the true count', out['blueprintCount'], 130)
    expect(f, 'truncated: eight names and "and N more"', lines(out['retire']['notices'][0])[1],
           '130 blueprints: def-000, def-001, def-002, def-003, def-004, def-005, def-006, def-007 and 122 more')
    # PRESENT AND ZERO beats a scan that sees definitions: never both. No composition to keep it in use.
    targets[0] = target('prod-us', 'Down', 'v1.36.1', probed_ago=14 * 60, msg=DISCOVERY, down_ago=14 * 60, reason='Unreachable', used_by=used_by(0))
    out, _ = run(chart, targets, cds, {})
    expect(f, 'zero in usedBy is zero, whatever the scan sees', (out['blueprintCount'], out['retire']['blocked']), (0, False))
    # PRESENT, and the definitions cannot be read by the caller: usedBy still blocks Retire, which the scan could not.
    targets[0] = target('prod-us', 'Down', 'v1.36.1', probed_ago=14 * 60, msg=DISCOVERY, down_ago=14 * 60, reason='Unreachable', used_by=used_by(2, ['a', 'b']))
    out, _ = run(chart, targets, Err(UNAVAILABLE_503), {})
    expect(f, 'definitions unread: usedBy is the count and blocks Retire', (out['blueprintCount'], out['retire']['blocked'], lines(out['retire']['notices'][0])[1]),
           (2, True, '2 blueprints: a, b'))
    # ABSENT and unread: a dash, as before.
    out, _ = run(chart, [target('prod-us', 'Down', 'v1.36.1', msg=DISCOVERY)], Err(UNAVAILABLE_503), {})
    expect(f, 'absent and unread: a dash, never a 0', (out['blueprintCount'], [i['value'] for i in out['overview'] if i['label'] == 'Blueprints']), (None, ['—']))
    return f


def check_two_definitions_of_one_kind_list_apart(chart):
    """One chart on two clusters, both definitions serving one kind: each cluster lists its own composition, and one applied by hand
    (no labels) is on no cluster: the owner is not recorded."""
    f = []
    targets = [target('cluster-a', 'Healthy', 'v1.36.2', probed_ago=60), target('cluster-b', 'Down', 'v1.36.1', probed_ago=900, msg=DISCOVERY, down_ago=900)]
    cds = [cd('def-a', 'cluster-a', 'Healthy', kind='Api'), cd('def-b', 'cluster-b', 'Down', kind='Api')]
    hand = comp('comp-c', 'Api', 'x', label=False)
    hand['status']['placement'] = {'mode': 'Remote', 'target': 'cluster-b', 'state': 'TargetUnreachable'}
    comps = {PATHS['apis']: [comp('comp-a', 'Api', 'def-a'), comp('comp-b', 'Api', 'def-b'), hand]}
    for cluster, want in (('cluster-a', ['comp-a']), ('cluster-b', ['comp-b'])):
        out, _ = run(chart, targets, cds, comps, name=cluster)
        got = sorted(c['name'] for c in out['compositions'])
        expect(f, f'{cluster}: its own compositions', (got, out['compositionCount']), (sorted(want), len(want)))
    return f


def al_keys(chart, out):
    return widget_data(chart, 'Alert', 'cluster-detail-retiring-alert', out, ex(name='prod-eu'), 'retiring alert (keys)')


def check_every_text_on_the_page_is_a_catalog_message(chart):
    """The words of the page are catalog messages (EN, IT) with their values as params; the English beside them is the fallback. The
    Kubernetes floor is ONE value (the shared helper's), passed as {floor} to every message that names it."""
    f = []
    floor = '1.36'
    # the alerts: a key and its params, steps as rowItems
    live = {'count': 2, 'truncated': False, 'secrets': PC_SECRETS}
    out, _ = run(chart, [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40, seed='SeedObjectsNotOwned', seed_msg='x')], [], {}, name='prod-eu')
    sa = out['seedAlert']
    expect(f, 'seed alert: keys', (sa['titleKey'], sa['titleParams'], sa['descriptionKey'], [r['textKey'] for r in sa['rowItems']]),
           ('app.clusters.alert.seed-not-owned-title', {'name': 'prod-eu'}, 'app.clusters.alert.seed-not-owned-description',
            ['app.clusters.alert.seed-step-adopt', 'app.clusters.alert.seed-step-leave']))
    al = widget_data(chart, 'Alert', 'cluster-detail-seed-alert', out, ex(name='prod-eu'), 'seed alert')
    expect(f, 'seed alert: the widget carries them', (al['titleKey'], al['descriptionKey'], len(al['rowItems'])), ('app.clusters.alert.seed-not-owned-title', 'app.clusters.alert.seed-not-owned-description', 2))
    t = [target('prod-eu', 'Down', msg=DISCOVERY, reason='Unreachable', deleting=True, pc_reason='ProjectedCredentialsLive', pc=live)]
    out, _ = run(chart, t, [], {}, name='prod-eu')
    ra = out['retiringAlert']
    expect(f, 'retiring alert: keys', (ra['titleKey'], ra['descriptionKey'], ra['rowItems'][0]['textKey']),
           ('app.clusters.alert.retiring-finalizing-title', 'app.clusters.alert.retiring-finalizing-description', 'app.clusters.alert.retiring-still-copied'))
    expect(f, 'retiring alert: the copied Secret line is a message with the blueprints as values', ra['rowItems'][1],
           {'text': 'krateo-system/pull-a (used by blueprint krateo-system/alpha, team-b/beta)', 'textKey': 'app.clusters.alert.copied-secret',
            'textParams': {'secret': 'krateo-system/pull-a', 'count': 2, 'names': 'krateo-system/alpha, team-b/beta'}})
    expect(f, 'retiring alert: no plain rows beside the keyed ones', 'rows' in al_keys(chart, out), False)
    # the header's second line, the overview, the missing result
    out, _ = run(chart, [target('prod-us', 'Down', msg=DISCOVERY, reason='Unreachable', down_ago=3600, secret='kc', secret_ns='krateo-system')])
    expect(f, 'header: down since, with the time as a token', (out['subtitleKey'], out['subtitleParams']['namespace'], out['subtitleParams']['since'].startswith('{moment:')),
           ('app.clusters.header.subtitle-down', 'krateo-system', True))
    by = {i['label']: i for i in out['overview']}
    expect(f, 'the Kubernetes prerequisite names the floor as a value', [(p['labelKey'], p['labelParams']) for p in out['prerequisites']][0], ('app.clusters.prereq.label-version', {'floor': floor}))
    expect(f, 'overview: every label is a key', all(i.get('labelKey') for i in out['overview']), True)
    expect(f, 'overview: the secret and probe cadence are messages', (by['Kubeconfig Secret']['valueKey'], by['Kubeconfig Secret']['valueParams'], by['Probes']['valueKey']),
           ('app.clusters.overview-field.secret-value', {'secret': 'krateo-system/kc', 'key': 'kubeconfig'}, 'app.clusters.overview-field.probes-down'))
    out, _ = run(chart, [], name='nope')
    expect(f, 'missing: a message with its values', (out['missing']['titleKey'], out['missing']['subTitleKey'], out['missing']['subTitleParams']),
           ('app.clusters.missing.title', 'app.clusters.missing.not-found', {'name': 'nope', 'namespace': 'krateo-system'}))
    res = widget_data(chart, 'Result', 'cluster-detail-missing', out, ex(name='nope'), 'missing')
    expect(f, 'missing: the widget carries them', (res['titleKey'], res['subTitleKey']), ('app.clusters.missing.title', 'app.clusters.missing.not-found'))
    t, cds, comps = down_fleet()
    out, _ = run(chart, t, cds, comps)
    expect(f, 'the blueprint and composition rows carry state keys', ([b['stateKey'] for b in out['blueprints']], sorted({c['readyLabelKey'] for c in out['compositions']})),
           (['app.clusters.pill.down', 'app.clusters.pill.down'], ['app.shared.composition-state.unknown']))
    # the floor, ONE value, in every message that names it
    out, _ = run(chart, [target('lab-35', 'Healthy', 'v1.35.1', probed_ago=40, reason='VersionTooOld', ready='False')], name='lab-35')
    dx = out['diagnosis']
    expect(f, 'below the floor: the diagnosis passes {floor}', (dx['titleKey'], dx['titleParams'], dx['descriptionParams']['floor'], dx['rowItems'][0]['textParams']),
           ('app.clusters.diagnosis.version-too-old-title', {'name': 'lab-35', 'floor': floor}, floor, {'floor': floor}))
    pill = widget_data(chart, 'PageHeader', 'cluster-detail-page-header', out, ex(name='lab-35'), 'header (below)')
    expect(f, 'below the floor: the pill passes {floor}', pill['tags'], [{'label': 'Below ' + floor, 'color': 'orange', 'labelKey': 'app.clusters.why.below', 'labelParams': {'floor': floor}}])
    return f


def check_the_header_does_not_repeat_the_alert_s_edit_credentials(chart):
    """While the diagnosis alert offers Edit credentials (the credential is the cause), the header does not: one button, where the cause is read."""
    f = []
    out, _ = run(chart, *down_fleet(reason='CredentialsUnreadable', msg=CREDENTIALS))
    expect(f, 'credential cause: the alert has Edit credentials, the header has Ask and the menu only',
           (out['diagnosis']['actions']['edit'], ids(widget_data(chart, 'Flex', 'cluster-detail-actions', out, ex(), 'header (credential cause)')['items'])),
           (True, ['cluster-detail-ask-agentiko', 'cluster-detail-more']))
    out, _ = run(chart, *down_fleet(reason='Unreachable', msg=DISCOVERY))
    expect(f, 'another cause: the alert has none, so the header keeps Edit credentials',
           (out['diagnosis']['actions']['edit'], ids(widget_data(chart, 'Flex', 'cluster-detail-actions', out, ex(), 'header (unreachable)')['items'])),
           (False, ['cluster-detail-ask-agentiko', 'cluster-detail-edit', 'cluster-detail-more']))
    out, _ = run(chart, [target('prod-eu', 'Healthy', 'v1.36.2', probed_ago=40)], name='prod-eu')
    expect(f, 'a healthy cluster: the header keeps Edit credentials',
           ids(widget_data(chart, 'Flex', 'cluster-detail-actions', out, ex(name='prod-eu'), 'header (healthy)')['items']),
           ['cluster-detail-ask-agentiko', 'cluster-detail-edit', 'cluster-detail-more'])
    return f


CHECKS = [check_the_header_does_not_repeat_the_alert_s_edit_credentials, check_every_text_on_the_page_is_a_catalog_message, check_two_definitions_of_one_kind_list_apart, check_each_reason, check_credentials_not_explicit, check_the_diagnosis_carries_its_buttons, check_unmet_prerequisites_say_where_to_fix_them, check_the_first_step_is_the_one_the_card_says, check_the_steps_are_keyed_items, check_the_authn_prerequisite, check_recheck_now_and_open_in_compositions, check_seed_ownership_is_a_diagnosis_row_never_a_blocker, check_a_target_that_is_the_hub, check_an_older_core_provider_with_no_reason, check_a_healthy_cluster_has_nothing_to_diagnose,
          check_the_blueprint_side_and_the_authn_hint, check_the_private_chart_rule_is_gone, check_retire_vs_projected_credentials, check_a_target_being_deleted, check_compositions_come_from_the_hub, check_two_same_named_clusters,
          check_retire_in_use, check_retire_empty, check_edit_credentials, check_controls_follow_the_authorizer,
          check_overview_and_asks, check_links_and_routes, check_rbac_is_the_callers, check_the_chart_leaves_the_old_spoke_values_behind,
          check_used_by_is_the_definition_count_when_present]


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
