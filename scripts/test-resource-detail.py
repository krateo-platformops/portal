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
    ('a list with no 403 in it', req(objectError=[{'code': 404}, {'code': 500}]),
     'notfound'),
    # CONTROL: a genuine absence must still read as Not found, or the fix has just relabelled
    # every empty read as a permission problem.
    ('404 absent', req(objectError={'code': 404, 'reason': 'NotFound'}),
     'notfound'),
    ('no error at all', req(), 'notfound'),
    # CONTROL: the code decides, not the upstream's self-reported reason (#714) — a 500 that
    # calls itself Forbidden is still a server fault, not an access decision.
    ('500 calling itself Forbidden', req(objectError={'code': 500, 'reason': 'Forbidden'}),
     'notfound'),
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
    check('computed -> asks for the name to be typed', computed.get('typeToConfirm'), {'value': 'release-notes-ticket'})
    check('computed -> names the object', computed['alert']['items'], [{'label': 'LocalResource · release-notes-ticket'}])
    check('computed -> still patches the marker out', action['payload'],
          {'metadata': {'annotations': {'krateo.io/external-create-pending': None}}})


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
    check('the namespace links to Compositions', out['namespaceHref'], '/compositions?namespace=team-alpha')
    check('cluster-scoped has no namespace link', jq(program, {**found(), 'disco': {'resources': [{'name': 'deployments', 'namespaced': False, 'kind': 'Deployment'}]}})['namespaceHref'], '')
    check('found', out['state'], 'found')
    check('nothing read has no namespace link', jq(program, req())['namespaceHref'], '')
    header = [d for d in docs if d.get('kind') == 'PageHeader' and d['metadata']['name'] == 'resource-detail-page-header'][0]
    hexpr = [e for e in header['spec']['widgetDataTemplate'] if e['forPath'] == 'items'][0]['expression'].strip()[2:-1]
    ids = lambda data: [i['resourceRefId'] for i in jq(hexpr, data)]  # noqa: E731
    check('header: read, namespaced or not', (ids({'state': 'found', 'namespaceHref': '/compositions?namespace=x'}), ids({'state': 'found', 'namespaceHref': ''})), (['resource-detail-ask-agentiko'], ['resource-detail-ask-agentiko']))
    sexpr = lambda path: [e for e in header['spec']['widgetDataTemplate'] if e['forPath'] == path][0]['expression'].strip()[2:-1]  # noqa: E731
    check('subtitle: the namespace is a link, the message one key', (jq(sexpr('subtitleLinks'), {'namespaceHref': '/compositions?namespace=x', 'stateParams': {'namespace': 'x'}}), jq(sexpr('subtitleLinks'), {'namespaceHref': ''}), jq(sexpr('subtitleKey'), {'state': 'found'}), jq(sexpr('subtitleKey'), {'state': 'forbidden'})),
          ([{'token': 'namespace', 'label': 'x', 'href': '/compositions?namespace=x'}], [], 'app.resources.header.subtitle', ''))
    check('subtitle: the values the message takes', (out['subtitleParams'], jq(program, {**found(), 'object': {**found()['object'], 'metadata': {'name': 'n', 'namespace': 'team-alpha'}}})['subtitleParams']['created']),
          ({'scope': 'namespaced', 'namespace': '{namespace}', 'created': '{ago:2026-11-01T00:00:00Z}'}, 'none'))
    for st in ('notfound', 'forbidden', 'notread'):
        check(f'header: {st} -> Ask Agentiko is the disabled one', ids({'state': st}), ['resource-detail-ask-agentiko-off'])
    off = [d for d in docs if d.get('kind') == 'Button' and d['metadata']['name'] == 'resource-detail-ask-agentiko-off'][0]['spec']['widgetData']
    check('the off button is disabled and says why', (off['disabled'], bool(off['disabledReasonKey']) and 'tooltip' not in off, off['clickActionId']), (True, True, 'none'))
    page = [d for d in docs if d.get('kind') == 'Flex' and d['metadata']['name'] == 'page-resource-detail'][0]
    pexpr = [e for e in page['spec']['widgetDataTemplate'] if e['forPath'] == 'items'][0]['expression'].strip()[2:-1]
    pids = lambda data: [i['resourceRefId'] for i in jq(pexpr, data)]  # noqa: E731
    for st in ('notfound', 'forbidden', 'notread'):
        check(f'page: {st} -> its own Result, nothing else', pids({'state': st}), ['resource-detail-page-header', f'resource-detail-state-{st}'])
    check('page: read, with owners, conditions, stuck create', pids({'state': 'found', 'createPending': True, 'conditionsCount': 2, 'owners': [{}]}),
          ['resource-detail-page-header', 'resource-detail-create-pending-block', 'card-resource-detail-conditions', 'card-resource-detail-owners', 'card-resource-detail-manifest'])
    check('page: read, no owner, no card', pids({'state': 'found'}), ['resource-detail-page-header', 'card-resource-detail-manifest'])
    results = sorted(d['metadata']['name'] for d in docs if d.get('kind') == 'Result')
    check('one Result per cause', results, ['resource-detail-state-forbidden', 'resource-detail-state-notfound', 'resource-detail-state-notread'])
    refs = {r['id'] for r in page['spec']['resourcesRefs']['items']}
    check('every widget the page can mount is declared', [i for i in ('resource-detail-state-notfound', 'resource-detail-state-forbidden', 'resource-detail-state-notread', 'card-resource-detail-owners') if i not in refs], [])


def main():
    docs = render(CHART)
    program = restaction_filter(docs, 'resource-detail')
    failures = []
    ask_checks(docs, program, failures)
    clear_confirm_checks(docs, failures)
    owner_checks(docs, program, failures)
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
    print(f'{len(CASES) - (len(failures) - len(asks) - len(clears))}/{len(CASES)} cases ok; Ask Agentiko: {len(asks)} failure(s); clear confirmation: {len(clears)} failure(s)')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
