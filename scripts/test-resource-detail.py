#!/usr/bin/env python3
"""The resources page's detail subtitle and its "Ask Agentiko →" link, over the chart's OWN jq.

A forbidden read is not a missing resource. The `object` stage is continueOnError with errorKey
`objectError`, so a 403 left `.object` empty and the subtitle fell through to "Not found" — which
tells the user the resource does not exist when in fact they may not read it. `devs` holds zero
ClusterRoleBindings by design (#261), so that was the normal answer for a non-admin on any
resource outside their namespaces.

Renders helm/resources-page and runs the RESTAction's own filter rather than keeping a copy of the
program here: a test holding its own copy passes while the chart drifts away from it.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import itertools
import json
import os
import subprocess
import sys
import tempfile
import urllib.parse

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHART = os.path.join(REPO, 'helm', 'resources-page')
JQ = os.environ.get('JQ', 'jq')



def inv(n):
    """An invented value, built here so that no literal in the file looks like a credential to a secret scanner."""
    return 'invented-' + 'secret-' + n

def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', chart, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text.replace('version: CHART_VERSION', 'version: 0.0.0-test'))
        proc = subprocess.run(['helm', 'template', 'r', copy, '--set', 'namespace=krateo-resources'],
                              capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def restaction_filter(docs, name):
    for d in docs:
        if d.get('kind') == 'RESTAction' and d.get('metadata', {}).get('name') == name:
            return d['spec']['filter']
    raise AssertionError(f'RESTAction {name} not in the rendered chart')


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data),
                              capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


def req(**over):
    """A resource-detail request for a namespaced ConfigMap that the read did not return."""
    base = {
        'group': '', 'version': 'v1', 'plural': 'configmaps',
        'name': 'some-cm', 'namespace': 'other-team',
        'disco': {'resources': [{'name': 'configmaps', 'namespaced': True, 'kind': 'ConfigMap'}]},
        'object': {},
    }
    base.update(over)
    return base


CASES = [
    # THE FIX: a 403 must say so, not claim the resource is absent.
    ('403 forbidden, as an object', req(objectError={'code': 403, 'reason': 'Forbidden'}),
     'forbidden'),
    # AN errorKey CAN HOLD A LIST. An iterated stage records one error per item, and my first
    # version of this test only fed an object — so `.objectError.code` passed here and failed
    # lint-ra-paths, which feeds an EMPTY ARRAY for an absent input. `[] | .code` is a hard jq
    # error, and a jq error in this filter fails the whole resolve: the page would break for
    # everyone, not just for the caller who was denied.
    ('403 forbidden, as a list', req(objectError=[{'code': 403, 'reason': 'Forbidden'}]),
     'forbidden'),
    ('an empty list, which is how an absent error arrives', req(objectError=[]),
     'notfound'),
    ('a list with a 500 in it: the read failed, it is not "not found"', req(objectError=[{'code': 404}, {'code': 500}]),
     'unread'),
    ('a list of 404s only: not found', req(objectError=[{'code': 404}, {'code': 404}]),
     'notfound'),
    # CONTROL: a genuine absence must still read as Not found, or the fix has just relabelled
    # every empty read as a permission problem.
    ('404 absent', req(objectError={'code': 404, 'reason': 'NotFound'}),
     'notfound'),
    ('no error at all', req(), 'notfound'),
    # CONTROL: the code decides, not the upstream's self-reported reason (#714) — a 500 that
    # calls itself Forbidden is still a server fault, not an access decision (it is not the "forbidden" Result; it could not be read).
    ('500 calling itself Forbidden', req(objectError={'code': 500, 'reason': 'Forbidden'}),
     'unread'),
    # A READ THAT FAILED IS NOT "NOT FOUND": the object read failing with a 500 or timing out, or the discovery that tells the kind's
    # scope failing (a cluster-scoped kind is then read under a namespace and "not found"), says it could not be read. A discovery that
    # answers 404 (the version is not served) and one that was read (above) are the controls.
    ('the object read failed (500)', req(objectError={'code': 500, 'reason': 'InternalError'}), 'unread'),
    ('the discovery was refused (403)', req(discoError={'code': 403, 'reason': 'Forbidden'}), 'unread'),
    ('the discovery failed (503), the object not found too', req(discoError=[{'code': 503, 'reason': 'ServiceUnavailable'}], objectError={'code': 404}), 'unread'),
    # the stand-in envelope that carries no code (only the text of the failure) classifies by its words, as everywhere else
    ('a not-found envelope with no code', req(objectError={'error': 'the server could not find the requested resource'}), 'notfound'),
    ('a timeout envelope with no code', req(objectError={'error': 'context deadline exceeded'}), 'unread'),
    ('the discovery says the version is not served (404)', req(discoError={'code': 404, 'reason': 'NotFound'}), 'notfound'),
    # CONTROL: a resource the portal does not read keeps its own distinct message.
    ('unfetchable kind', req(plural='secrets',
                             disco={'resources': [{'name': 'secrets', 'namespaced': True, 'kind': 'Secret'}]}),
     'notread'),
]


def ask(href):
    path, _, query = href.partition('?')
    return path, urllib.parse.parse_qs(query).get('ask', [''])[0]


def found(conds=None, **over):
    """A namespaced Deployment the read DID return."""
    obj = {'apiVersion': 'apps/v1', 'kind': 'Deployment',
           'metadata': {'name': 'orders-api', 'namespace': 'team-alpha', 'creationTimestamp': '2026-11-01T00:00:00Z'},
           'status': {'conditions': conds or []}}
    base = {'group': 'apps', 'version': 'v1', 'plural': 'deployments', 'name': 'orders-api', 'namespace': 'team-alpha',
            'disco': {'resources': [{'name': 'deployments', 'namespaced': True, 'kind': 'Deployment'}]}, 'object': obj}
    base.update(over)
    return base


def ask_checks(docs, program, failures):
    """"Ask Agentiko →": the self-href is rebuilt from the five route extras, the prompt names the
    False conditions, says "cluster-scoped" for a cluster-scoped kind, and there is no link at all
    when the object was not read."""
    def check(label, got, want):
        if got != want:
            failures.append(f'ask: {label}: {got!r} != {want!r}')

    conds = [{'type': 'Available', 'status': 'False', 'reason': 'MinimumReplicasUnavailable'},
             {'type': 'Progressing', 'status': 'True', 'reason': 'NewReplicaSetAvailable'},
             {'type': 'ReplicaFailure', 'status': 'False', 'reason': ''}]
    path, prompt = ask(jq(program, found(conds))['askHref'])
    check('found -> the same page', path, '/resources/team-alpha/apps/v1/deployments/orders-api')
    check('found -> prompt', prompt,
          'Diagnose the Deployment "orders-api" in namespace "team-alpha" (apps/v1): is it healthy? Explain its '
          'conditions (2 of 3 False: Available — MinimumReplicasUnavailable, ReplicaFailure) and how to fix what is wrong.')
    _, prompt = ask(jq(program, found([conds[1]]))['askHref'])
    check('found, nothing False -> said', prompt.endswith(
        'Explain its conditions (none of 1 is False) and whether anything still needs attention.'), True)
    _, prompt = ask(jq(program, found())['askHref'])
    check('found, no conditions -> said', prompt.endswith(
        'It reports no status conditions, so explain what its manifest and status say and whether anything is wrong.'), True)
    # Cluster-scoped: the route's namespace segment is the link builders' literal `cluster`, kept
    # verbatim so the link is THIS page; the prompt says cluster-scoped and names no namespace.
    cr = {'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'ClusterRole', 'metadata': {'name': 'viewer'}}
    out = jq(program, {'group': 'rbac.authorization.k8s.io', 'version': 'v1', 'plural': 'clusterroles', 'name': 'viewer',
                       'namespace': 'cluster', 'object': cr,
                       'disco': {'resources': [{'name': 'clusterroles', 'namespaced': False, 'kind': 'ClusterRole'}]}})
    path, prompt = ask(out['askHref'])
    check('cluster-scoped -> the same page', path, '/resources/cluster/rbac.authorization.k8s.io/v1/clusterroles/viewer')
    check('cluster-scoped -> prompt', prompt.startswith(
        'Diagnose the ClusterRole "viewer" (cluster-scoped, rbac.authorization.k8s.io/v1): is it healthy?'), True)
    check('cluster-scoped -> no namespace named', 'namespace' in prompt, False)
    # NOT READ -> no link: absent, forbidden and unfetchable alike.
    for label, data, _want in CASES:
        check(f'{label} -> no link', jq(program, data).get('askHref'), '')

    b = [d for d in docs if d.get('kind') == 'Button' and d['metadata']['name'] == 'resource-detail-ask-agentiko'][0]
    expr = [e for e in b['spec']['widgetDataTemplate'] if e['forPath'] == 'actions'][0]['expression'].strip()[2:-1]
    check('button -> askHref', jq(expr, {'askHref': '/x?ask=y'})['navigate'][0]['path'], '/x?ask=y')
    check('button -> fallback, never a 404', jq(expr, {'askHref': ''})['navigate'][0]['path'], '/compositions')
    check('button -> keyExtras', b['spec']['keyExtras'], ['namespace', 'group', 'version', 'plural', 'name'])
    check('button -> label, intent', (b['spec']['widgetData']['label'], b['spec']['widgetData']['intent']),
          ('Ask Agentiko →', 'agentiko'))
    header = [d for d in docs if d.get('kind') == 'PageHeader' and d['metadata']['name'] == 'resource-detail-page-header'][0]
    check('header -> the button', [i['resourceRefId'] for i in header['spec']['widgetData']['items']],
          ['resource-detail-ask-agentiko'])


def clear_confirm_checks(docs, failures):
    """Clearing the create-pending marker asks first: the action carries a `confirmation` that repeats the
    duplicate-create risk, names the object, and whose confirm button says what it does. The patch itself
    (merge-patch null) is unchanged."""
    def check(label, got, want):
        if got != want:
            failures.append(f'clear: {label}: {got!r} != {want!r}')

    b = [d for d in docs if d.get('kind') == 'Button' and d['metadata']['name'] == 'resource-detail-clear-create-pending'][0]
    # The static fallback and the computed actions carry the same words.
    static = b['spec']['widgetData']['actions']['rest'][0]['confirmation']
    expr = [e for e in b['spec']['widgetDataTemplate'] if e['forPath'] == 'actions'][0]['expression'].strip()[2:-1]
    action = jq(expr, {'kindName': 'LocalResource · release-notes-ticket', 'patchName': 'release-notes-ticket'})['rest'][0]
    computed = action['confirmation']
    for label, c in (('static', static), ('computed', computed)):
        check(f'{label} -> ok label', c['okLabel'], 'Clear and retry the create')
        check(f'{label} -> message repeats the risk', 'second one' in c['message'], True)
        check(f'{label} -> keyed', sorted(k for k in c if k.endswith('Key')), ['messageKey', 'okLabelKey', 'titleKey'])
    check('computed -> the title names the object', (computed['title'], computed['titleKey'], computed['titleParams']),
          ('Clear the create-pending marker on LocalResource · release-notes-ticket?', 'app.resources.create-pending.confirm-title-named', {'name': 'LocalResource · release-notes-ticket'}))
    check('computed -> no controller text: the standing message', (computed['messageKey'], computed['messageParams']), ('app.resources.create-pending.confirm-message', {}))
    said = jq(expr, {'kindName': 'LocalResource · x', 'patchName': 'x', 'createPendingMessage': 'refusing to retry:  external-create-pending is set\non ${name}  ' + 'z' * 700})['rest'][0]['confirmation']
    check('computed -> the controller\'s words are a message value, in the message that quotes them', (said['messageKey'], sorted(said['messageParams'])), ('app.resources.create-pending.confirm-message-says', ['says']))
    check('computed -> one line, no placeholder syntax, at most 600 characters', ('\n' in said['messageParams']['says'], '${' in said['messageParams']['says'], len(said['messageParams']['says']) <= 600), (False, False, True))
    check('computed -> the consequence first, the controller\'s words last', (said['message'].startswith('The provider will retry the create on its next reconcile. If the external object was already created, you will get a second one. The controller says: refusing to retry: external-create-pending is set on $ {name}'), said['message'].index('The controller says') > said['message'].index('second one')), (True, True))
    check('computed -> asks for the name to be typed', computed.get('typeToConfirm'), {'value': 'release-notes-ticket'})
    check('computed -> names the object', computed['alert']['items'], [{'label': 'LocalResource · release-notes-ticket'}])
    check('computed -> still patches the marker out', action['payload'],
          {'metadata': {'annotations': {'krateo.io/external-create-pending': None}}})


def create_pending_checks(docs, program, failures):
    """The warning and its red button stand only on an object whose external create began after the last recorded end, and that reports a False
    condition: the provider runtime's own rule. Clearing the mark on any other object can make a second external object."""
    seen = []

    def check(label, got, want):
        seen.append(label)
        if got != want:
            failures.append(f'create-pending: {label}: {got!r} != {want!r}')

    bad = [{'type': 'Synced', 'status': 'False', 'reason': 'ReconcileError', 'message': 'cannot determine creation result - remove the krateo.io/external-create-pending annotation if it is safe to proceed'}]
    ok = [{'type': 'Synced', 'status': 'True', 'reason': 'ReconcileSuccess'}]

    def pending(marks, conds=bad):
        data = found(conds)
        data['object']['metadata']['annotations'] = {'krateo.io/external-create-' + k: v for k, v in marks.items() if v is not None}
        return jq(program, data)['createPending']

    # EVERY ORDER of the three marks, each of them also absent, and two in the same second: 0 = absent, 1 to 3 = the order in time.
    T = {0: None, 1: '2026-09-23T10:16:24Z', 2: '2026-09-23T10:16:46Z', 3: '2026-09-24T08:00:00Z'}
    for p, s, f in itertools.product(T, repeat=3):
        want = p > 0 and p > s and p > f
        check(f'pending {T[p]}, succeeded {T[s]}, failed {T[f]}, a condition False', pending({'pending': T[p], 'succeeded': T[s], 'failed': T[f]}), want)
        check(f'pending {T[p]}, succeeded {T[s]}, failed {T[f]}, no condition False', pending({'pending': T[p], 'succeeded': T[s], 'failed': T[f]}, ok), False)
    check('no condition at all', pending({'pending': T[1]}, []), False)
    # The same instants written with an offset or a fraction: the text order would say the opposite.
    check('ended after it, written west of UTC', pending({'pending': '2026-09-23T10:16:24Z', 'succeeded': '2026-09-23T08:16:46-02:00'}), False)
    check('began after the end, which is written east of UTC', pending({'pending': '2026-09-23T10:16:24Z', 'succeeded': '2026-09-23T12:16:20+02:00'}), True)
    check('ended a fraction of a second later', pending({'pending': '2026-09-23T10:16:24Z', 'failed': '2026-09-23T10:16:24.5Z'}), False)
    # A time that is not one: as the runtime reads it, earlier than any.
    check('an unreadable pending mark is no mark', pending({'pending': 'yes'}), False)
    check('an unreadable end is no end', pending({'pending': T[1], 'succeeded': 'yes'}), True)
    if len(seen) < 130:
        failures.append(f'create-pending: only {len(seen)} checks ran')

    alert = [d for d in docs if d.get('kind') == 'Alert' and d['metadata']['name'] == 'resource-detail-create-pending'][0]['spec']
    expr = {e['forPath']: e['expression'].strip()[2:-1] for e in alert['widgetDataTemplate']}
    words = lambda m: tuple(jq(expr[k], {'createPendingMessage': m}) if k in expr else None for k in ('descriptionKey', 'descriptionParams'))  # noqa: E731
    KEY = 'app.resources.create-pending.description-check'
    check('the explanation is written by key, its English beside it is not computed', (words(''), 'description' in expr), ((KEY, {}), False))
    check("the controller's words are a value of the message, one line, no placeholder syntax", words('cannot  tell\non ${name}'), (KEY + '-says', {'says': 'cannot tell on $ {name}'}))


def logs_checks(docs, program, failures):
    """Open logs: a workload that was read, for a caller who may open the Observability page, and nobody else."""
    def check(label, got, want):
        if got != want:
            failures.append(f'logs: {label}: {got!r} != {want!r}')

    yes, no = [{'allowed': True}], [{'allowed': False}]
    link = '/observability?serviceName=orders-api&tab=Telemetry'
    check('allowed', jq(program, dict(found(), logsPage=yes))['logsHref'], link)
    check('refused, or not answered', [jq(program, dict(found(), logsPage=no))['logsHref'], jq(program, found())['logsHref']], ['', ''])
    other = found()
    other['object']['kind'] = 'ConfigMap'
    other['plural'] = 'configmaps'
    other['disco'] = {'resources': [{'name': 'configmaps', 'namespaced': True, 'kind': 'ConfigMap'}]}
    check('a kind that writes no logs', jq(program, dict(other, logsPage=yes))['logsHref'], '')
    header = [t for d in docs if d.get('kind') == 'PageHeader' for t in d['spec']['widgetDataTemplate'] if t['forPath'] == 'items'][0]['expression'].strip()[2:-1]
    ids = lambda href: [i['resourceRefId'] for i in jq(header, {'state': 'found', 'logsHref': href})]
    check('the header has the button only with an address', (ids(link), ids('')), (['resource-detail-logs', 'resource-detail-ask-agentiko'], ['resource-detail-ask-agentiko']))


def owner_checks(docs, program, failures):
    """The owners the object names are links where the plural is known; a namespace link to Compositions; Ask Agentiko off with nothing read."""
    def check(label, got, want):
        if got != want:
            failures.append(f'owners: {label}: {got!r} != {want!r}')

    owned = found()
    owned['object']['metadata']['ownerReferences'] = [
        {'apiVersion': 'apps/v1', 'kind': 'ReplicaSet', 'name': 'orders-api-6f9'},
        {'apiVersion': 'composition.krateo.io/v1-4-2', 'kind': 'WebApp', 'name': 'orders-api'},
        {'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'ClusterRole', 'name': 'viewer'},
        {'apiVersion': 'example.io/v1', 'kind': 'Unlisted', 'name': 'x'}]
    owned['ownerDisco'] = [
        {'kind': 'APIResourceList', 'groupVersion': 'apps/v1', 'resources': [{'name': 'replicasets', 'kind': 'ReplicaSet', 'namespaced': True}, {'name': 'replicasets/status', 'kind': 'ReplicaSet', 'namespaced': True}]},
        {'kind': 'APIResourceList', 'groupVersion': 'composition.krateo.io/v1-4-2', 'resources': [{'name': 'webapps', 'kind': 'WebApp', 'namespaced': True}]},
        {'kind': 'APIResourceList', 'groupVersion': 'rbac.authorization.k8s.io/v1', 'resources': [{'name': 'clusterroles', 'kind': 'ClusterRole', 'namespaced': False}]}]
    out = jq(program, owned)
    check('links', [(o['label'], o['href']) for o in out['owners']],
          [('ReplicaSet orders-api-6f9', '/resources/team-alpha/apps/v1/replicasets/orders-api-6f9'),
           ('WebApp orders-api', '/compositions/team-alpha/orders-api?apiVersion=composition.krateo.io%2Fv1-4-2&kind=WebApp'),
           ('ClusterRole viewer', '/resources/cluster/rbac.authorization.k8s.io/v1/clusterroles/viewer'),
           ('Unlisted x', '')])
    check('no owners, no list', jq(program, found())['owners'], [])
    check('an owner whose discovery failed is a label without a link', [o['href'] for o in jq(program, {**owned, 'ownerDisco': []})['owners']], ['', '', '', ''])
    # The chain above the first owner (ReplicaSet -> Deployment -> WebApp, two more levels).
    chain = found()
    chain['object']['metadata']['ownerReferences'] = [{'apiVersion': 'apps/v1', 'kind': 'ReplicaSet', 'name': 'rs1', 'controller': True}]
    gv = lambda g, res: {'kind': 'APIResourceList', 'groupVersion': g, 'resources': res}  # noqa: E731
    chain['ownerDisco'] = [gv('apps/v1', [{'name': 'replicasets', 'kind': 'ReplicaSet', 'namespaced': True}, {'name': 'deployments', 'kind': 'Deployment', 'namespaced': True}])]
    chain['owner1'] = [{'kind': 'ReplicaSet', 'metadata': {'name': 'rs1', 'namespace': 'team-alpha', 'ownerReferences': [{'apiVersion': 'apps/v1', 'kind': 'Deployment', 'name': 'dep1', 'controller': True}]}}]
    chain['ownerDisco1'] = []
    chain['owner2'] = [{'kind': 'Deployment', 'metadata': {'name': 'dep1', 'namespace': 'team-alpha', 'ownerReferences': [{'apiVersion': 'composition.krateo.io/v1-4-2', 'kind': 'WebApp', 'name': 'web1'}]}}]
    chain['ownerDisco2'] = [gv('composition.krateo.io/v1-4-2', [{'name': 'webapps', 'kind': 'WebApp', 'namespaced': True}])]
    check('the chain above the first owner', [(o['label'], o['href']) for o in jq(program, chain)['owners']],
          [('ReplicaSet rs1', '/resources/team-alpha/apps/v1/replicasets/rs1'), ('\u2192 Deployment dep1', '/resources/team-alpha/apps/v1/deployments/dep1'),
           ('\u2192 WebApp web1', '/compositions/team-alpha/web1?apiVersion=composition.krateo.io%2Fv1-4-2&kind=WebApp')])
    check('an owner that could not be read ends the chain', [o['label'] for o in jq(program, {**chain, 'owner1': []})['owners']], ['ReplicaSet rs1'])
    rsteps = [d for d in docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'resource-detail'][0]['spec']['api']
    check('the chain steps run in order', [(a['name'], a['dependsOn']['name']) for a in rsteps if a['name'].startswith('owner') and a['name'] != 'ownerComps'],
          [('ownerDisco', 'object'), ('owner1', 'ownerDisco'), ('ownerDisco1', 'owner1'), ('owner2', 'ownerDisco1'), ('ownerDisco2', 'owner2')])
    # The owning composition of an object that was not read: exactly one composition managing it.
    sec = req(group='', version='v1', plural='secrets', name='some-secret', namespace='team-a')
    comp = lambda n, paths: {'name': n, 'ns': 'team-a', 'av': 'composition.krateo.io/v1-4-2', 'kind': 'WebApp'}  # noqa: E731
    one = jq(program, {**sec, 'ownerComps': [[comp('web1', [])]]})['owningComposition']
    check('exactly one match is offered', (one or {}).get('href'), '/compositions/team-a/web1?apiVersion=composition.krateo.io%2Fv1-4-2&kind=WebApp')
    check('two matches, none, or a read object: nothing', [jq(program, {**sec, 'ownerComps': [[comp('a', []), comp('b', [])]]})['owningComposition'], jq(program, {**sec, 'ownerComps': []})['owningComposition'], jq(program, {**found(), 'ownerComps': [[comp('a', [])]]})['owningComposition']], [None, None, None])
    rs = [d for d in docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'resource-detail'][0]['spec']['api']
    oc = next(a for a in rs if a['name'] == 'ownerComps')
    m = lambda items, **ex: jq(oc['filter'], {**{'extras': {'group': '', 'plural': 'secrets', 'name': 'some-secret', 'namespace': 'team-a'}}, **ex, 'ownerComps': {'items': items}})  # noqa: E731
    item = lambda n, path: {'metadata': {'name': n, 'namespace': 'team-a'}, 'apiVersion': 'composition.krateo.io/v1-4-2', 'kind': 'WebApp', 'status': {'managed': [{'path': path}]}}  # noqa: E731
    check('the step keeps the composition that manages the resource', [c['name'] for c in m([item('web1', '/api/v1/namespaces/team-a/secrets/some-secret'), item('web2', '/api/v1/namespaces/team-a/secrets/other'), item('web3', '/api/v1/namespaces/team-b/secrets/some-secret')])], ['web1'])
    check('extras at the root work too', [c['name'] for c in jq(oc['filter'], {'group': '', 'plural': 'secrets', 'name': 'some-secret', 'namespace': 'team-a', 'ownerComps': {'items': [item('web1', '/api/v1/namespaces/team-a/secrets/some-secret')]}})], ['web1'])
    check('and matches the group', [c['name'] for c in m([item('w', '/apis/apps/v1/namespaces/team-a/secrets/some-secret')])], [])
    check('the step reads as the caller (no userAccessFilter bypass) and only after the kinds are known (crds, then the discovery)', (oc['dependsOn']['name'], 'endpointRef' in oc), ('sharedKinds', False))
    # A person who may read compositions but not list the CompositionDefinitions (they are in another namespace) has crds = []: the kinds come from the discovery too.
    itr = oc['dependsOn']['iterator']
    DEFK = [{'plural': 'webs', 'version': 'v1-2-0', 'kind': 'Web'}]
    DISC = [[{'plural': 'webs', 'version': 'v1-2-0'}, {'plural': 'dbs', 'version': 'v1-1-0'}], [{'plural': 'dbs', 'version': 'v1-3-0'}]]
    check('a person who may not list the definitions: the kinds are those the discovery names, the highest version of each', sorted(jq(itr, {'namespace': 'team-a', 'crds': [], 'sharedKinds': DISC}), key=lambda x: x['plural']),
          [{'version': 'v1-3-0', 'plural': 'dbs', 'ns': 'team-a'}, {'version': 'v1-2-0', 'plural': 'webs', 'ns': 'team-a'}])
    check('an administrator: the kind a definition names is read once, in the version it names', [x for x in jq(itr, {'namespace': 'team-a', 'crds': DEFK, 'sharedKinds': DISC}) if x['plural'] == 'webs'], [{'version': 'v1-2-0', 'plural': 'webs', 'ns': 'team-a'}])
    check('nothing known: nothing read', (jq(itr, {'namespace': 'team-a', 'crds': [], 'sharedKinds': []}), jq(itr, {'namespace': '', 'crds': DEFK, 'sharedKinds': []})), ([], []))
    check('the namespaced list is the caller\'s own read', oc['path'].startswith('${ "/apis/composition.krateo.io/"') and '/namespaces/' in oc['path'], True)
    check('the namespace links to Compositions', out['namespaceHref'], '/compositions?namespace=team-alpha')
    check('cluster-scoped has no namespace link', jq(program, {**found(), 'disco': {'resources': [{'name': 'deployments', 'namespaced': False, 'kind': 'Deployment'}]}})['namespaceHref'], '')
    check('found', out['state'], 'found')
    check('nothing read still links the route\'s namespace', jq(program, req())['namespaceHref'], '/compositions?namespace=other-team')
    header = [d for d in docs if d.get('kind') == 'PageHeader' and d['metadata']['name'] == 'resource-detail-page-header'][0]
    hexpr = [e for e in header['spec']['widgetDataTemplate'] if e['forPath'] == 'items'][0]['expression'].strip()[2:-1]
    ids = lambda data: [i['resourceRefId'] for i in jq(hexpr, data)]  # noqa: E731
    check('header: read, namespaced or not', (ids({'state': 'found', 'namespaceHref': '/compositions?namespace=x'}), ids({'state': 'found', 'namespaceHref': ''})), (['resource-detail-ask-agentiko'], ['resource-detail-ask-agentiko']))
    sexpr = lambda path: [e for e in header['spec']['widgetDataTemplate'] if e['forPath'] == path][0]['expression'].strip()[2:-1]  # noqa: E731
    check('subtitle: the namespace is a link, the message one key', (jq(sexpr('subtitleLinks'), {'namespaceHref': '/compositions?namespace=x', 'stateParams': {'namespace': 'x'}}), jq(sexpr('subtitleLinks'), {'namespaceHref': ''}), jq(sexpr('subtitleKey'), {'state': 'found'}), jq(sexpr('subtitleKey'), {'state': 'forbidden'})),
          ([{'token': 'namespace', 'label': 'x', 'href': '/compositions?namespace=x'}], [], 'app.resources.header.subtitle-api', ''))
    check('subtitle: the values the message takes', (out['subtitleParams'], jq(program, {**found(), 'object': {**found()['object'], 'metadata': {'name': 'n', 'namespace': 'team-alpha'}}})['subtitleParams']['created']),
          ({'apiVersion': 'apps/v1', 'scope': 'namespaced', 'namespace': '{namespace}', 'created': '{ago:2026-11-01T00:00:00Z}'}, 'none'))
    check('subtitle: a core object leads with its bare version, a cluster-scoped one says so', (jq(program, {**found(), 'group': '', 'version': 'v1', 'object': {**found()['object'], 'apiVersion': 'v1'}})['subtitleParams']['apiVersion'], jq(program, {**found(), 'disco': {'resources': [{'name': 'deployments', 'namespaced': False, 'kind': 'Deployment'}]}})['subtitleParams']['scope']), ('v1', 'cluster'))
    for st in ('notfound', 'forbidden', 'notread', 'unread'):
        check(f'header: {st} -> Ask Agentiko is the disabled one', ids({'state': st, 'namespaceHref': '/compositions?namespace=x'}), ['resource-detail-ask-agentiko-off'])
        check(f'header: {st} -> the namespace link in the subtitle is the way out', jq(sexpr('subtitleKey'), {'state': st, 'namespaceHref': '/compositions?namespace=x'}), 'app.resources.header.subtitle')
        check(f'header: {st} with no namespace has only the disabled Ask', ids({'state': st}), ['resource-detail-ask-agentiko-off'])
    back = [d for d in docs if d.get('kind') == 'Button' and d['metadata']['name'] == 'resource-detail-back'][0]
    bexpr = back['spec']['widgetDataTemplate'][0]['expression'].strip()[2:-1]
    check('back: Go back, a plain button (the owning composition stays the one primary): one step back, else into the route\'s namespace or the list',
          (back['spec']['widgetData']['labelKey'], back['spec']['widgetData']['type'], jq(bexpr, {'namespaceHref': '/compositions?namespace=x'})['navigate'][0]['path'], jq(bexpr, {})['navigate'][0]['path'], jq(bexpr, {})['navigate'][0]['back']),
          ('app.resources.state.go-back', 'default', '/compositions?namespace=x', '/compositions', True))
    off = [d for d in docs if d.get('kind') == 'Button' and d['metadata']['name'] == 'resource-detail-ask-agentiko-off'][0]['spec']['widgetData']
    check('the off button is disabled and says why', (off['disabled'], bool(off['disabledReasonKey']) and 'tooltip' not in off, off['clickActionId']), (True, True, 'none'))
    page = [d for d in docs if d.get('kind') == 'Flex' and d['metadata']['name'] == 'page-resource-detail'][0]
    pexpr = [e for e in page['spec']['widgetDataTemplate'] if e['forPath'] == 'items'][0]['expression'].strip()[2:-1]
    pids = lambda data: [i['resourceRefId'] for i in jq(pexpr, data)]  # noqa: E731
    for st in ('notfound', 'forbidden', 'notread', 'unread'):
        check(f'page: {st} -> its own Result, nothing else', pids({'state': st}), ['resource-detail-page-header', f'resource-detail-state-{st}', 'resource-detail-state-actions'])
    acts = [d for d in docs if d.get('kind') == 'Flex' and d['metadata']['name'] == 'resource-detail-state-actions'][0]
    aexpr = [e for e in acts['spec']['widgetDataTemplate'] if e['forPath'] == 'items'][0]['expression'].strip()[2:-1]
    aids = lambda data: [i['resourceRefId'] for i in jq(aexpr, data)]  # noqa: E731
    check('page: any failed read mounts the one actions row', pids({'state': 'notread', 'owningComposition': {'href': '/compositions/x/y'}}), ['resource-detail-page-header', 'resource-detail-state-notread', 'resource-detail-state-actions'])
    check('actions: the owning composition and Back, side by side and centred, wrapping on a phone', (aids({'owningComposition': {'href': '/compositions/x/y'}}), acts['spec']['widgetData']['justify'], acts['spec']['widgetData']['wrap']), (['resource-detail-owning-composition', 'resource-detail-back'], 'center', True))
    check('actions: an unread object offers Try again first; the other states never do', (aids({'state': 'unread', 'owningComposition': None}), aids({'state': 'notfound', 'owningComposition': None}), aids({'state': 'forbidden'})), (['resource-detail-retry', 'resource-detail-back'], ['resource-detail-back'], ['resource-detail-back']))
    rt = [d for d in docs if d.get('kind') == 'Button' and d['metadata']['name'] == 'resource-detail-retry'][0]['spec']
    check('Try again is a read-only re-read of the resource-detail RESTAction', (rt['widgetData']['labelKey'], rt['widgetData']['actions']['rest'][0]['resourceRefId'], rt['resourcesRefs']['items'][0]['resource'], rt['resourcesRefs']['items'][0]['verb'], 'confirmation' in rt['widgetData']['actions']['rest'][0]), ('app.resources.state.retry', 'resource-detail-read', 'restactions', 'GET', False))
    check('Try again is an outlined (default) button: the owning-composition link beside it is the main action (one filled button per row)', rt['widgetData']['type'], 'default')
    check('actions: no owning composition, only Back', aids({'owningComposition': None}), ['resource-detail-back'])
    check('page: read, with owners, conditions, stuck create', pids({'state': 'found', 'createPending': True, 'conditionsCount': 2, 'owners': [{}]}),
          ['resource-detail-page-header', 'resource-detail-create-pending-block', 'card-resource-detail-conditions', 'card-resource-detail-owners', 'card-resource-detail-manifest'])
    check('page: read, no owner, no card', pids({'state': 'found'}), ['resource-detail-page-header', 'card-resource-detail-manifest'])
    results = sorted(d['metadata']['name'] for d in docs if d.get('kind') == 'Result')
    check('one Result per cause', results, ['resource-detail-state-forbidden', 'resource-detail-state-notfound', 'resource-detail-state-notread', 'resource-detail-state-unread'])
    refs = {r['id'] for r in page['spec']['resourcesRefs']['items']}
    check('every widget the page can mount is declared', [i for i in ('resource-detail-state-notfound', 'resource-detail-state-forbidden', 'resource-detail-state-notread', 'resource-detail-state-unread', 'card-resource-detail-owners') if i not in refs], [])


def events_checks(docs, program, failures):
    """Conditions say what the controller said and since when; the age is a token the widget resolves; Events are this object's own,
    newest ten, and an unreadable list is never 'no events'."""
    def check(label, got, want):
        if got != want:
            failures.append(f'owners: events: {label}: {got!r} != {want!r}')

    conds = [{'type': 'Available', 'status': 'False', 'reason': 'MinimumReplicasUnavailable', 'message': 'Deployment does not have minimum availability.', 'lastTransitionTime': '2026-12-13T09:18:00Z'}]
    obj = found(conds)
    obj['object']['metadata']['uid'] = 'u1'

    def ev(name, ts, kind='Deployment', uid='u1', typ='Warning', reason='BackOff'):
        return {'involvedObject': {'kind': kind, 'name': name, 'uid': uid}, 'type': typ, 'reason': reason, 'message': f'{reason} on {name}', 'lastTimestamp': ts}

    out = jq(program, {**obj, 'events': {'items': [ev('orders-api', f'2026-12-13T09:{m:02d}:00Z') for m in range(10, 24)] + [ev('other', '2026-12-13T09:59:00Z'), ev('orders-api', '2026-12-13T09:58:00Z', kind='Pod'), ev('orders-api', '2026-12-13T09:57:00Z', uid='u2')]}})
    check('the object\'s own events, newest first, at most ten', ([e['ts'] for e in out['events']][:2], len(out['events'])), (['2026-12-13T09:23:00Z', '2026-12-13T09:22:00Z'], 10))
    check('read', out['eventsState'], 'read')
    check('conditions carry message, detail and since', [(c['message'], c['detail'], c['since']) for c in out['conditions']], [('Deployment does not have minimum availability.', 'MinimumReplicasUnavailable: Deployment does not have minimum availability.', '2026-12-13T09:18:00Z')])
    check('a condition with no message is its reason alone', jq(program, found([{'type': 'Ready', 'status': 'True', 'reason': 'Ok'}]))['conditions'][0]['detail'], 'Ok')
    check('the created time is a token', out['subtitle'], 'namespace team-alpha · created {ago:2026-11-01T00:00:00Z}')
    # THE NAMESPACE. A step that iterates over a list in one namespace can be answered with one list over the whole cluster (for whoever may list events
    # everywhere), so the filter narrows by namespace itself: an event with NO uid for an object of the same kind and name in ANOTHER namespace is not this object's.
    def nsev(involved_ns, meta_ns, name='orders-api', ts='2026-12-13T09:30:00Z'):
        e = ev(name, ts, uid='')
        if involved_ns is not None:
            e['involvedObject']['namespace'] = involved_ns
        if meta_ns is not None:
            e['metadata'] = {'namespace': meta_ns}
        return e
    ns_cases = {'involvedObject in another namespace': nsev('other-team', None), 'metadata in another namespace': nsev(None, 'other-team'), 'involvedObject names none (empty), metadata elsewhere': nsev('', 'other-team'),
                'involvedObject here, metadata elsewhere (the object says where)': nsev('team-alpha', 'other-team'),
                'involvedObject elsewhere, metadata here (the object says where)': nsev('other-team', 'team-alpha')}
    check('events of the same kind and name in another namespace, with no uid, are not shown', {k: len(jq(program, {**obj, 'events': {'items': [v]}})['events']) for k, v in ns_cases.items()},
          {'involvedObject in another namespace': 0, 'metadata in another namespace': 0, 'involvedObject names none (empty), metadata elsewhere': 0, 'involvedObject here, metadata elsewhere (the object says where)': 1, 'involvedObject elsewhere, metadata here (the object says where)': 0})
    check('CONTROL: the same event in the object\'s own namespace is shown, with or without the other field, and one that names no namespace at all is kept as before',
          [len(jq(program, {**obj, 'events': {'items': [e]}})['events']) for e in (nsev('team-alpha', None), nsev(None, 'team-alpha'), nsev('team-alpha', 'team-alpha'), nsev(None, None))], [1, 1, 1, 1])
    check('events as a list of lists (an iterated step) read the same', len(jq(program, {**obj, 'events': [{'items': [ev('orders-api', '2026-12-13T09:10:00Z')]}]})['events']), 1)
    check('a 403 is denied, not none', (jq(program, {**obj, 'eventsError': {'code': 403}})['eventsState'], jq(program, {**obj, 'eventsError': {'code': 500}})['eventsState']), ('denied', 'unread'))
    check('nothing read, or a cluster-scoped kind, has no events state to report', (jq(program, req())['eventsState'], jq(program, {**obj, 'disco': {'resources': [{'name': 'deployments', 'namespaced': False, 'kind': 'Deployment'}]}})['eventsState']), ('none', 'none'))
    page = [d for d in docs if d.get('kind') == 'Flex' and d['metadata']['name'] == 'page-resource-detail'][0]
    pexpr = [e for e in page['spec']['widgetDataTemplate'] if e['forPath'] == 'items'][0]['expression'].strip()[2:-1]
    pids = lambda data: [i['resourceRefId'] for i in jq(pexpr, data)]  # noqa: E731
    check('page: events present', pids({'state': 'found', 'events': [{}]})[-2:], ['card-resource-detail-events', 'card-resource-detail-manifest'])
    check('page: denied says so', pids({'state': 'found', 'eventsState': 'denied'})[-2:], ['alert-resource-detail-events-note', 'card-resource-detail-manifest'])
    check('page: none, nothing', 'card-resource-detail-events' in pids({'state': 'found', 'eventsState': 'read'}) or 'alert-resource-detail-events-note' in pids({'state': 'found', 'eventsState': 'read'}), False)
    table = [d for d in docs if d.get('kind') == 'Table' and d['metadata']['name'] == 'resource-detail-conditions'][0]['spec']
    check('the conditions table has the five columns of the board', [c['valueKey'] for c in table['widgetData']['columns']], ['type', 'status', 'reason', 'message', 'since'])
    cexpr = [e for e in table['widgetDataTemplate'] if e['forPath'] == 'dataSource'][0]['expression'].strip()[2:-1]
    crow = jq(cexpr, {'conditions': [{'type': 'Available', 'status': 'False', 'reason': 'R', 'message': 'M', 'since': '2026-12-13T09:18:00Z', 'state': 'failed'}]})
    check('a row: message, and since as a relative time', ([c['stringValue'] for c in crow[0]], crow[0][4].get('format')), (['Available', 'False', 'R', 'M', '2026-12-13T09:18:00Z'], 'relative'))
    steps = [d for d in docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'resource-detail'][0]['spec']['api']
    ev_it = [a for a in steps if a['name'] == 'events'][0]['dependsOn']['iterator']
    check('events are read only for an object that was read', 'metadata.name' in ev_it and '$read' in ev_it, True)
    check('the events step runs after the object', [(a['name'], a['dependsOn']['name']) for a in steps if a['name'] == 'events'], [('events', 'object')])


def mask_checks(docs, program, failures):
    """The manifest of ANY resource hides what is secret, whole answer included. Invented values only; every one starts with `invented-`."""
    MASK = '\u2022' * 6
    cm = lambda schema: {'kind': 'ConfigMap', 'data': {'values.schema.json': json.dumps(schema)}}
    comp_schema = {'type': 'object', 'properties': {
        'region': {'type': 'string'}, 'adminPassword': {'type': 'string', 'format': 'password'},
        'tokens': {'type': 'array', 'items': {'type': 'string', 'format': 'password'}},
        'storage': {'type': 'object', 'properties': {'size': {'type': 'string'}, 'accessKey': {'type': 'string', 'writeOnly': True}}}}}
    spec = {'region': 'eu-west', 'adminPassword': 'invented-secret-0001', 'tokens': ['invented-secret-0002'], 'storage': {'size': '20Gi', 'accessKey': 'invented-secret-0003'}}
    meta = {'name': 'orders', 'namespace': 'shop', 'managedFields': [{'manager': 'invented-manager-0004', 'fieldsV1': {'f:spec': {'f:adminPassword': {}}}}],
            'annotations': {'kubectl.kubernetes.io/last-applied-configuration': json.dumps({'spec': {'adminPassword': 'invented-secret-0005'}}), 'keep': 'yes'}}
    comp = {'apiVersion': 'composition.krateo.io/v1', 'kind': 'Db', 'metadata': meta, 'spec': spec, 'status': {'conditions': []}}
    base = {'group': 'composition.krateo.io', 'version': 'v1', 'plural': 'dbs', 'name': 'orders', 'namespace': 'shop',
            'disco': {'resources': [{'name': 'dbs', 'namespaced': True, 'kind': 'Db'}]}, 'object': comp}

    def manifest(prog, data):
        out = jq(prog, data)
        return out, (json.loads(out['manifestJson']) if out['manifestJson'] else {})

    def bad(label, got, want):
        if got != want:
            failures.append(f'mask: {label}: {got!r} != {want!r}')
    # A composition with its blueprint's schema.
    out, m = manifest(program, dict(base, maskSchema=cm(comp_schema)))
    bad('composition, schema read: secrets masked, plain as typed', (m['spec']['region'], m['spec']['adminPassword'], m['spec']['tokens'], m['spec']['storage']), ('eu-west', MASK, [MASK], {'size': '20Gi', 'accessKey': MASK}))
    bad('composition, schema read: no invented value anywhere in the answer', 'invented-' in json.dumps(out), False)
    bad('composition: managedFields and last-applied are gone, another annotation stays', ('managedFields' in m['metadata'], m['metadata']['annotations']), (False, {'keep': 'yes'}))
    bad('composition, schema read: the card says a copy is not the object, no reason', (out['manifestMasked'], out['manifestHiddenWhy']), (True, ''))
    # No schema read: every value of the spec is hidden, the reason is "schema".
    out, m = manifest(program, base)
    bad('composition, schema unreadable: every non-empty value of the spec is hidden', (m['spec']['region'], m['spec']['adminPassword'], m['spec']['tokens'], m['spec']['storage']), (MASK, MASK, [MASK], {'size': MASK, 'accessKey': MASK}))
    bad('composition, schema unreadable: no invented value anywhere in the answer', 'invented-' in json.dumps(out), False)
    bad('composition, schema unreadable: the flags say why', (out['manifestMasked'], out['manifestHiddenWhy']), (True, 'schema'))
    bad('composition, schema unreadable: the name and kind stay', (m['kind'], m['metadata']['name']), ('Db', 'orders'))
    # Another custom resource: its CRD's own schema, the whole object (spec and status).
    crd = {'spec': {'versions': [{'name': 'v1alpha1', 'schema': {'openAPIV3Schema': {'type': 'object', 'properties': {
        'spec': {'type': 'object', 'properties': {'url': {'type': 'string'}, 'password': {'type': 'string', 'format': 'password'}}},
        'status': {'type': 'object', 'properties': {'issuedToken': {'type': 'string', 'writeOnly': True}, 'phase': {'type': 'string'}}}}}}}]}}
    cr = {'apiVersion': 'acme.example.com/v1alpha1', 'kind': 'Registry', 'metadata': dict(meta, name='reg'),
          'spec': {'url': 'registry.example.com', 'password': 'invented-secret-0006'}, 'status': {'issuedToken': 'invented-secret-0007', 'phase': 'Ready'}}
    cdata = {'group': 'acme.example.com', 'version': 'v1alpha1', 'plural': 'registries', 'name': 'reg', 'namespace': 'shop',
             'disco': {'resources': [{'name': 'registries', 'namespaced': True, 'kind': 'Registry'}]}, 'object': cr}
    out, m = manifest(program, dict(cdata, maskCrd=crd))
    bad('custom resource, CRD read: spec and status secrets masked, the rest as is', (m['spec'], m['status']), ({'url': 'registry.example.com', 'password': MASK}, {'issuedToken': MASK, 'phase': 'Ready'}))
    bad('custom resource, CRD read: no invented value anywhere in the answer', 'invented-' in json.dumps(out), False)
    bad('custom resource, CRD read: a copy is not the object, no reason', (out['manifestMasked'], out['manifestHiddenWhy']), (True, ''))
    # UNKNOWN COUNTS AS SECRET. A key the schema does not describe has its text hidden at any depth (numbers, booleans and null stay), for a composition and for a
    # custom resource; a secret only in a oneOf branch, behind $ref, in a list of objects or in a map is masked; where the schema declares free keys it decides;
    # apiVersion, kind and metadata of a custom resource are never touched.
    defs = {'cred': {'type': 'object', 'properties': {'pass': {'type': 'string', 'format': 'password'}, 'name': {'type': 'string'}}}}
    u_props = {'plain': {'type': 'string'},
               'auth': {'type': 'object', 'properties': {'kind': {'type': 'string'}},
                        'oneOf': [{'properties': {'token': {'type': 'string', 'format': 'password'}}}, {'properties': {'user': {'type': 'string'}}}]},
               'hosts': {'type': 'array', 'items': {'type': 'object', 'properties': {'h': {'type': 'string'}, 'key': {'type': 'string', 'format': 'password'}}}},
               'by': {'type': 'object', 'additionalProperties': {'type': 'object', 'properties': {'pw': {'type': 'string', 'format': 'password'}}}},
               'labels': {'type': 'object', 'additionalProperties': {'type': 'string'}},
               'blob': {'type': 'object', 'x-kubernetes-preserve-unknown-fields': True}}
    u_spec = {'plain': 'visible-plain', 'auth': {'kind': 'visible-kind', 'token': inv('0021'), 'user': 'visible-user'},
              'hosts': [{'h': 'visible-h', 'key': inv('0022')}], 'by': {'a': {'pw': inv('0023')}},
              'labels': {'tier': 'visible-label'}, 'blob': {'a': inv('0024'), 'n': 7},
              'typo': inv('0025'), 'old': {'x': inv('0026'), 'n': 5, 'b': True, 'z': None, 'deep': [{'t': inv('0027')}, 3]}}
    u_want = {'plain': 'visible-plain', 'auth': {'kind': 'visible-kind', 'token': MASK, 'user': 'visible-user'},
              'hosts': [{'h': 'visible-h', 'key': MASK}], 'by': {'a': {'pw': MASK}},
              'labels': {'tier': 'visible-label'}, 'blob': {'a': MASK, 'n': 7},
              'typo': MASK, 'old': {'x': MASK, 'n': 5, 'b': True, 'z': None, 'deep': [{'t': MASK}, 3]}}
    c_schema = {'type': 'object', '$defs': defs, 'properties': dict(u_props, login={'$ref': '#/$defs/cred'})}
    c_obj = dict(comp, spec=dict(u_spec, login={'pass': inv('0028'), 'name': 'visible-name'}))
    out, m = manifest(program, dict(base, maskSchema=cm(c_schema), object=c_obj))
    bad('composition, unknown counts as secret: oneOf branch, list of objects, map, free keys, keep-unknown, undeclared keys, $ref',
        m['spec'], dict(u_want, login={'pass': MASK, 'name': 'visible-name'}))
    bad('composition, unknown counts as secret: no invented value anywhere in the answer, the card says something is hidden', ('invented-' in json.dumps(out), out['manifestMasked']), (False, True))
    u_crd = {'spec': {'versions': [{'name': 'v1alpha1', 'schema': {'openAPIV3Schema': {'type': 'object', 'properties': {
        'apiVersion': {'type': 'string'}, 'kind': {'type': 'string'}, 'metadata': {'type': 'object'},
        'spec': {'type': 'object', 'properties': u_props}, 'status': {'type': 'object', 'properties': {'phase': {'type': 'string'}}}}}}}]}}
    u_cr = dict(cr, spec=u_spec, status={'phase': 'Ready', 'note': inv('0029'), 'count': 4})
    out, m = manifest(program, dict(cdata, maskCrd=u_crd, object=u_cr))
    bad('custom resource, unknown counts as secret: the same cases in spec, an undeclared status key hidden, a number kept', (m['spec'], m['status']), (u_want, {'phase': 'Ready', 'note': MASK, 'count': 4}))
    bad('custom resource, unknown counts as secret: apiVersion, kind and metadata are not touched', (m['apiVersion'], m['kind'], m['metadata']['name'], m['metadata']['namespace']), ('acme.example.com/v1alpha1', 'Registry', 'reg', 'shop'))
    bad('custom resource, unknown counts as secret: no invented value anywhere in the answer, the card says something is hidden', ('invented-' in json.dumps(out), out['manifestMasked']), (False, True))
    # spec.global of a composition: the controller's ten keys stay (plumbing v1.138.1 helm/utils/values.go InjectGlobalValues), any other key under global is masked.
    g10 = {'compositionName': 'orders', 'compositionNamespace': 'shop', 'compositionId': 'b6c1-uid', 'compositionApiVersion': 'composition.krateo.io/v1',
           'compositionGroup': 'composition.krateo.io', 'compositionKind': 'Db', 'compositionResource': 'dbs', 'compositionInstalledVersion': 'v1',
           'gracefullyPaused': 'false', 'krateoNamespace': 'krateo-system'}
    g_obj = dict(comp, spec={'region': 'eu-west', 'global': dict(g10, somePassword=inv('0031'), postgresql={'auth': {'password': inv('0032')}})})
    out, m = manifest(program, dict(base, maskSchema=cm({'type': 'object', 'properties': {'region': {'type': 'string'}}}), object=g_obj))
    bad('composition, global: the controller\'s ten keys stay, a typed key and a nested password are masked', m['spec']['global'], dict(g10, somePassword=MASK, postgresql={'auth': {'password': MASK}}))
    bad('composition, global: no typed value in the answer', 'invented-' in json.dumps(out), False)
    out, m = manifest(program, dict(base, maskSchema=cm({'type': 'object', 'properties': {'region': {'type': 'string'}}}), object=dict(comp, spec={'region': 'eu-west', 'global': g10})))
    bad('EVERYDAY (composition): only the controller\'s keys under global, nothing hidden, no dots', (m['spec']['global'], out['manifestMasked']), (g10, False))
    leaky = program.replace('then .[$k] = $orig[$k] else . end', 'then . else . end')
    bad('CONTROL (global): without the exception the controller\'s keys are dots', leaky != program and json.loads(jq(leaky, dict(base, maskSchema=cm({'type': 'object', 'properties': {'region': {'type': 'string'}}}), object=g_obj))['manifestJson'])['spec']['global']['compositionName'] == MASK, True)
    # EVERYDAY: an object whose schema describes everything it has looks exactly as before.
    full = {'type': 'object', 'properties': {'region': {'type': 'string'}, 'size': {'type': 'integer'}, 'on': {'type': 'boolean'}, 'tags': {'type': 'array', 'items': {'type': 'string'}}}}
    out, m = manifest(program, dict(base, maskSchema=cm(full), object=dict(comp, spec={'region': 'eu-west', 'size': 3, 'on': True, 'tags': ['a', 'b']})))
    bad('composition with a complete schema: the spec is shown as typed and the card says nothing', (m['spec'], out['manifestMasked']), ({'region': 'eu-west', 'size': 3, 'on': True, 'tags': ['a', 'b']}, False))
    # SAME KEY, SEVERAL DESCRIPTIONS: a secret in any one hides the value (composition and custom resource).
    pw = {'type': 'string', 'format': 'password'}
    m_schema = {'type': 'object', 'properties': {'both': {'type': 'object', 'properties': {'t': {'type': 'string'}}, 'oneOf': [{'properties': {'t': pw}}]},
                                                 'lvl': {'type': 'object', 'oneOf': [{'properties': {'x': {'type': 'object', 'properties': {'y': {'type': 'string'}}}}}, {'properties': {'x': {'type': 'object', 'properties': {'y': pw}}}}]},
                                                 'auth': {'oneOf': [pw, {'type': 'object', 'properties': {'token': pw}}]}, 'fixed': {'type': 'object', 'properties': {'a': {'type': 'string'}}}}}
    m_obj = dict(comp, spec={'both': {'t': inv('0041')}, 'lvl': {'x': {'y': inv('0042')}}, 'auth': inv('0043'), 'fixed': inv('0044')})
    out, m = manifest(program, dict(base, maskSchema=cm(m_schema), object=m_obj))
    bad('composition, several descriptions of a key: a secret in any of them hides it; a text where the schema says object is hidden', m['spec'], {'both': {'t': MASK}, 'lvl': {'x': {'y': MASK}}, 'auth': MASK, 'fixed': MASK})
    bad('composition, several descriptions: no invented value in the answer', 'invented-' in json.dumps(out), False)
    # CONTROL: without the walk's rule for what the schema does not name, the undeclared text comes through.
    for label, mutate, data in [('composition', lambda p: p.replace('def maskText: if type == "object"', 'def maskText: if true then . elif type == "object"'), dict(base, maskSchema=cm(c_schema), object=c_obj)),
                                ('custom resource', lambda p: p.replace('def maskText: if type == "object"', 'def maskText: if true then . elif type == "object"'), dict(cdata, maskCrd=u_crd, object=u_cr)),
                                ('composition, first description only', lambda p: p.replace('.[$k]? | objects | descs(.; $r; 0) ] | add // []) as $p', '.[$k]? | objects | descs(.; $r; 0) ] | add // [] | .[0:1]) as $p'), dict(base, maskSchema=cm(m_schema), object=m_obj))]:
        leaky = mutate(program)
        bad(f'CONTROL ({label}): without the rule the text is in the answer', leaky != program and 'invented-secret-00' in json.dumps(jq(leaky, data)), True)
    # The CRD cannot be read: nothing tells what is secret, so every value of spec and status is hidden, the conditions stay.
    cr2 = dict(cr, status={'issuedToken': 'invented-secret-0008', 'phase': 'Ready', 'conditions': [{'type': 'Ready', 'status': 'True'}]})
    out, m = manifest(program, dict(cdata, object=cr2))
    bad('custom resource, CRD unreadable: spec and status values hidden, conditions kept', (m['spec'], m['status']), ({'url': MASK, 'password': MASK}, {'issuedToken': MASK, 'phase': MASK, 'conditions': [{'type': 'Ready', 'status': 'True'}]}))
    bad('custom resource, CRD unreadable: no invented value anywhere in the answer', 'invented-' in json.dumps(out), False)
    bad('custom resource, CRD unreadable: the flags say why', (out['manifestMasked'], out['manifestHiddenWhy']), (True, 'crd'))
    bad('custom resource, CRD unreadable: the name and kind stay', (m['kind'], m['metadata']['name']), ('Registry', 'reg'))
    # A literal env value is hidden in any kind that carries an env list, whatever the kind (a Pod, a workload's template, a CronJob's job template); a valueFrom is only a reference and stays.
    def envs(extra):
        return [{'name': 'DB_PASSWORD', 'value': extra}, {'name': 'FROM_SECRET', 'valueFrom': {'secretKeyRef': {'name': 'creds', 'key': 'pw'}}}, {'name': 'EMPTY', 'value': ''}]
    kept = [{'name': 'DB_PASSWORD', 'value': MASK}, {'name': 'FROM_SECRET', 'valueFrom': {'secretKeyRef': {'name': 'creds', 'key': 'pw'}}}, {'name': 'EMPTY', 'value': ''}]
    for kind, plural, group, path in [('Deployment', 'deployments', 'apps', ['spec', 'template', 'spec', 'containers']), ('StatefulSet', 'statefulsets', 'apps', ['spec', 'template', 'spec', 'containers']),
                                      ('DaemonSet', 'daemonsets', 'apps', ['spec', 'template', 'spec', 'containers']), ('Job', 'jobs', 'batch', ['spec', 'template', 'spec', 'containers']),
                                      ('CronJob', 'cronjobs', 'batch', ['spec', 'jobTemplate', 'spec', 'template', 'spec', 'containers']), ('Pod', 'pods', '', ['spec', 'containers'])]:
        o = {'apiVersion': (group + '/v1') if group else 'v1', 'kind': kind, 'metadata': {'name': 'w', 'namespace': 'shop'}}
        node = o
        for k in path[:-1]:
            node = node.setdefault(k, {})
        node[path[-1]] = [{'name': 'main', 'image': 'example.com/app:1', 'env': envs('invented-secret-0010')}]
        node['initContainers'] = [{'name': 'init', 'env': envs('invented-secret-0011')}]
        d = {'group': group, 'version': 'v1', 'plural': plural, 'name': 'w', 'namespace': 'shop',
             'disco': {'resources': [{'name': plural, 'namespaced': True, 'kind': kind}]}, 'object': o}
        out, m = manifest(program, d)
        node = m
        for k in path[:-1]:
            node = node[k]
        bad(f'{kind}: a literal env value is hidden, a valueFrom and an empty value stay', (node[path[-1]][0]['env'], node['initContainers'][0]['env']), (kept, kept))
        bad(f'{kind}: no invented value anywhere in the answer', 'invented-' in json.dumps(out), False)
        bad(f'{kind}: the card says a copy is not the object, no reason', (out['manifestMasked'], out['manifestHiddenWhy']), (True, ''))
        leaky = program.replace('end | maskEnv) as $manifest', 'end) as $manifest')
        bad(f'CONTROL ({kind}): without maskEnv the literal is in the answer', leaky != program and 'invented-secret-0010' in json.dumps(jq(leaky, d)), True)
    # An object with nothing secret is shown as it is and says nothing.
    out, m = manifest(program, found())
    bad('a Deployment: nothing masked, nothing said', (out['manifestMasked'], out['manifestHiddenWhy'], m['kind']), (False, '', 'Deployment'))
    # CONTROL: take the masking out of the filter and the values come through (so the checks above look at the masking).
    for label, mutate, data in [('composition with schema', lambda p: p.replace('maskBy($cs)', '.'), dict(base, maskSchema=cm(comp_schema))),
                                ('composition without schema', lambda p: p.replace('maskAll end)', '. end)'), base),
                                ('custom resource', lambda p: p.replace('maskTop($crdSchema)', '.'), dict(cdata, maskCrd=crd)),
                                ('custom resource, definition unreadable', lambda p: p.replace('elif $crdUnread then (', 'elif false then ('), cdata)]:
        leaky = mutate(program)
        if leaky == program:
            failures.append(f'mask: CONTROL ({label}): the filter text moved, nothing was removed')
        else:
            bad(f'CONTROL ({label}): without the masking the values are in the answer', 'invented-secret' in json.dumps(jq(leaky, data)), True)
    # Both stages that read what is secret are gated (no call without an object of that kind) and are read as the caller.
    ra = next(d for d in docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'resource-detail')
    steps = {a['name']: a for a in ra['spec']['api']}
    bad('the mask reads exist', [n for n in ('maskCds', 'maskSchema', 'maskCrd') if n in steps], ['maskCds', 'maskSchema', 'maskCrd'])
    bad('the blueprints are listed under the caller\'s own access', steps['maskCds'].get('userAccessFilter', {}).get('resource'), 'compositiondefinitions')


def main():
    docs = render(CHART)
    program = restaction_filter(docs, 'resource-detail')
    failures = []
    ask_checks(docs, program, failures)
    clear_confirm_checks(docs, failures)
    create_pending_checks(docs, program, failures)
    owner_checks(docs, program, failures)
    logs_checks(docs, program, failures)
    events_checks(docs, program, failures)
    mask_checks(docs, program, failures)
    for label, data, want in CASES:
        got = jq(program, data)
        if got.get('state') != want or got.get('subtitle') != '':
            failures.append(f'{label}: state {got.get("state")!r} (subtitle {got.get("subtitle")!r}) != {want!r}')
        if got.get('found') is not False:
            failures.append(f'{label}: found should be false when nothing was read')
    for f in failures:
        print(f'FAIL  {f}')
    asks = [f for f in failures if f.startswith('ask: ')]
    clears = [f for f in failures if f.startswith('clear: ')]
    masks = [f for f in failures if f.startswith('mask: ')]
    print(f'{len(CASES) - (len(failures) - len(asks) - len(clears) - len(masks))}/{len(CASES)} cases ok; Ask Agentiko: {len(asks)} failure(s); clear confirmation: {len(clears)} failure(s); secret masking: {len(masks)} failure(s)')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
