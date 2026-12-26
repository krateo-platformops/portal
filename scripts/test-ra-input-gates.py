#!/usr/bin/env python3
"""
test-ra-input-gates — a RESTAction step that needs its page's input makes no call without it.

WHAT IT GUARDS. snowplow resolves every widget with NO request extras on its Phase-1 walk
(internal/handlers/dispatchers/phase1_walk.go, "extras=nil at prewarm"). A step whose path is
built from the route params used to dial a half-built path then — `…/builderpublishes/review-`,
`/apis/none.krateo.io/v1/none`, `/api/v1/namespaces//configmaps/-architecture` were measured on
The demo cluster — and continueOnError hid every 404. Each of those steps is now GATED: a
`dependsOn.iterator` that yields nothing when the input is absent, which snowplow turns into zero
requests (resolvers/restactions/api/setup.go:43-62, resolve.go:467-472). See lint-ra-paths.py for
the idiom; that lint checks every RESTAction statically. This checks the gated ones by resolving
them:
  - with no extras (and every input-free step served): no gated step is requested, the final
    filter still evaluates (the page renders its empty state), and every widget reading the
    RESTAction resolves over that output — validated against its CRD with --crds;
  - with the extras a page passes: the gated steps request exactly the paths (and POST bodies)
    listed below — what they requested before the gate, except where a path was wrong (named in
    the case).

HOW. helm/portal and helm/portal-agents are rendered (test-builder-install.py's render) and each
RESTAction is resolved by a model of snowplow's resolver: steps in dependsOn order (sort.go); an
iterator yields its elements, none for a non-array; payload and headers are evaluated against the
element, and the PATH is rendered by snowplow's own renderer (snowplow-path.py: internal/pathtemplate
built from the snowplow the installer pins), which escapes every value spliced into it — a path it
refuses makes no request; a step filter sees {extras, <stage>: response}; the first response is stored as-is,
later filter-produced arrays are spliced; an unserved request fails, recorded under the errorKey.
Two things snowplow does to the requests are modelled too, because the page broke on them while
this test passed (portal 1.8.56: the composition detail page resolved no composition):
  - the cluster-list collapse (resolvers/restactions/api/cluster_list.go:156): an iterator whose
    FIRST element renders a namespaced LIST (/…/namespaces/<ns>/<plural>) is replaced, for a caller
    who may list that kind cluster-wide, by ONE cluster-scope list of that first element's kind
    (the GVR is derived from element 0 alone, :664-740). Its cell is warm on a running portal
    (compositions-list keeps one per kind), so the collapse is taken;
  - a userAccessFilter keeps only the items in namespaces the caller may read (refilter.go).
Each case runs as an admin (collapse on, every namespace) unless it names a tenant's namespaces.

Uses the `jq` binary; JQ=gojq runs the same checks on it. Needs `go` and `git` for snowplow's path
renderer (SNOWPLOW_SRC=<checkout> skips the clone of the pinned tag); the same checkout's built-in
jq modules are passed as -L, so a filter's `include "quantity";` is snowplow's module.
Usage: test-ra-input-gates.py [--crds DIR]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds',))
import copy
import importlib.util
import json
import os
import re
import sys
from urllib.parse import quote

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)
_spec = importlib.util.spec_from_file_location('spath', os.path.join(HERE, 'snowplow-path.py'))
spath = importlib.util.module_from_spec(_spec)       # snowplow's own path renderer (snowplow#1123)
_spec.loader.exec_module(spath)

NS = tbi.NS


def query(s):
    s = (s or '').strip()
    return s[2:-1] if s.startswith('${') and s.endswith('}') else None


def ordered(steps):
    """snowplow's topologicalSort (resolvers/restactions/api/sort.go): after the step named."""
    names, done, out = {s['name'] for s in steps}, set(), []
    while len(out) < len(steps):
        before = len(out)
        for s in steps:
            dep = (s.get('dependsOn') or {}).get('name') or ''
            if s['name'] not in done and (dep == '' or dep in done or dep not in names):
                done.add(s['name'])
                out.append(s)
        if len(out) == before:
            raise RuntimeError('cyclic dependsOn')
    return out


def store(d, key, value, filtered):
    if key not in d:
        d[key] = value
        return
    got = d[key] if isinstance(d[key], list) else [d[key]]
    d[key] = got + value if (filtered and isinstance(value, list)) else got + [value]


def apiserver_path(path):
    """(prefix, namespace, resource, name) of an apiserver path, None for any other
    (cache.ParseAPIServerPathToDep)."""
    p = (path or '').split('?')[0].rstrip('/').split('/')
    if len(p) < 3 or p[0] != '' or p[1] not in ('api', 'apis'):
        return None
    head = 3 if p[1] == 'api' else 4           # /api/<v> | /apis/<g>/<v>
    prefix, rest = '/'.join(p[:head]), p[head:]
    if not rest:
        return None
    if rest[0] == 'namespaces' and len(rest) >= 3:
        return prefix, rest[1], rest[2], (rest[3] if len(rest) > 3 else '')
    return prefix, '', rest[0], (rest[1] if len(rest) > 1 else '')


def collapsed(step, paths, caller):
    """The requests snowplow makes for an iterator stage's `paths` (cluster_list.go:156, :664)."""
    first = apiserver_path(paths[0]) if paths else None
    if caller['namespaces'] is not None or step.get('endpointRef') or first is None:
        return paths
    prefix, ns, resource, name = first
    if ns == '' or name != '':                 # already cluster-scope, or a GET by name
        return paths
    return [f'{prefix}/{resource}']


ADMIN = {'namespaces': None}


def tenant(grants):
    """A caller who may list each API group only in the namespaces given: {group: [namespace]}."""
    return {'namespaces': {g: set(ns) for g, ns in grants.items()}}


def refiltered(step, resp, caller):
    """userAccessFilter: the items in namespaces where the caller may read the filter's group."""
    uaf = step.get('userAccessFilter')
    if not uaf or caller['namespaces'] is None or not isinstance(resp, dict):
        return resp
    allowed = caller['namespaces'].get(uaf.get('group'), set())
    return dict(resp, items=[i for i in resp.get('items') or []
                             if (i.get('metadata') or {}).get('namespace') in allowed])


def resolve(ra, extras, responses, caller=ADMIN):
    """(requests, dict, output). `responses` maps a step to its response for any path, or to
    {path: response}; a request with no response fails."""
    d, requests = copy.deepcopy(extras), []
    for step in ordered(ra['spec']['api']):
        name, it = step['name'], (step.get('dependsOn') or {}).get('iterator')
        if it:
            try:
                items = tbi.jq(it, d)
            except RuntimeError as exc:
                # An iterator over an absent upstream key is zero requests, as for an empty one
                # (snowplow support/jq iteration.go IsBenignNilIteration); any other error is a fault.
                if not re.search(r'iterate over:? null', str(exc), re.I):     # jq and gojq wordings
                    raise
                items = []
            items = items if isinstance(items, list) else []
        else:
            items = [d]
        calls = []
        for item in items:
            if 'access' in step:
                # An `access` stage (snowplow 1.12.92) dials nothing: the caller's own RBAC is asked once per iterator element, the
                # attributes being the stage's `access` block rendered over the element. No path, and the block stands for the payload.
                calls.append(('', {k: (tbi.jq(query(v), item) if isinstance(v, str) and query(v) is not None else v) for k, v in step['access'].items()}))
                continue
            try:
                path = spath.render(step.get('path'), item)
            except spath.Refused:
                continue           # snowplow skips the dial (setup.go:227-255): no request
            payload = step.get('payload')
            if payload is not None and query(payload) is not None:
                payload = tbi.jq(query(payload), item)      # an object, or the JSON text of one (tojson)
                payload = json.loads(payload) if isinstance(payload, str) else payload
            calls.append((path, payload))
        if it and 'access' not in step and (step.get('verb') or 'GET') == 'GET':
            calls = [(p, None) for p in collapsed(step, [p for p, _ in calls], caller)]
        for path, payload in calls:
            requests.append((name, path, payload))
            resp = responses.get(name)
            if isinstance(resp, dict) and resp and all(k.startswith('/') for k in resp):
                resp = resp.get(path)
            if resp is None:
                if not step.get('continueOnError'):
                    return requests, d, None       # snowplow truncates the resolve (R-3)
                d.setdefault(step.get('errorKey', 'error'), []).append(f'{path}: not found')
                continue
            if isinstance(resp, dict) and '__status__' in resp:
                # A non-2xx answer from an external endpoint: snowplow records the Failure envelope
                # it shapes from the response (external_fetch.go nonOKStatus: the status line's code,
                # the body's first 2048 bytes as message) under the errorKey; no response is stored.
                if not step.get('continueOnError'):
                    return requests, d, None
                d.setdefault(step.get('errorKey', 'error'), []).append(resp['__status__'])
                continue
            pig = {name: refiltered(step, copy.deepcopy(resp), caller)}
            if extras:
                pig['extras'] = extras
            store(d, name, tbi.jq(step['filter'], pig) if step.get('filter') else resp, bool(step.get('filter')))
    try:
        return requests, d, tbi.jq(ra['spec']['filter'], d)
    except ValueError:       # zero values: snowplow fails the resolve ("yielded no value")
        raise RuntimeError('the final filter yielded no value') from None


# ---------------------------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------------------------

def compdef(name, ns=NS, api=None, resource=None, chart=None):
    cd = {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition',
          'metadata': {'name': name, 'namespace': ns, 'creationTimestamp': '2026-09-01T10:00:00Z'},
          'spec': {'chart': chart or {'url': 'oci://ghcr.io/krateo-blueprints/charts/' + name, 'version': '0.1.0'}}}
    if api:
        cd['status'] = {'apiVersion': api, 'resource': resource, 'kind': 'KeystoneDemo',
                        'conditions': [{'type': 'Ready', 'status': 'True'}]}
    return cd


CD = compdef('keystone', api='composition.krateo.io/v0-1-0', resource='keystonedemoes')
CD_TENANT = compdef('keystone', ns='krateo-blueprints', api='composition.krateo.io/v0-1-0', resource='keystonedemoes')
CD_UNRECONCILED = compdef('keystone')
UID = '0f5e6c4e-3b1a-4c2d-9e8f-123456789abc'
COMP = {'apiVersion': 'composition.krateo.io/v0-1-0', 'kind': 'KeystoneDemo',
        'metadata': {'name': 'c1', 'namespace': 'team-a', 'uid': UID},
        'status': {'managed': [], 'conditions': []}}
DRAFT = {'data': {'chart.json': json.dumps({'rawTemplates': {'templates/cm.yaml': 'kind: ConfigMap'},
                                            'values': {'a': 1}})}}
CONTROLLER_DRAFT = {'data': {'draft.json': json.dumps({'restDefinitions': [{'kind': 'RestDefinition'}],
                                                          'oas': {'configmap://ns/cm/k': 'openapi: 3.0.0'}})}}
EMPTY = {'items': []}

# RESTAction -> {gated: its gated steps, free: responses of its input-free steps,
#                cases: [(label, extras, responses of the gated steps, the gated requests expected)]}
# A request is (step, path) or (step, path, payload).


def answer(allowed, verb, ns, name=None):
    """What an `access` stage returns: a list with one {verb, group, resource, namespace, name, allowed} per iterator element."""
    entry = {'verb': verb, 'group': 'core.krateo.io', 'resource': 'compositiondefinitions', 'namespace': ns, 'allowed': allowed}
    return [dict(entry, name=name) if name else entry]


def marketplace_answer(allowed):
    """What the `mayMarketplace` stage returns: whether the caller may list the Marketplace's page widgets."""
    return [{'verb': 'list', 'group': 'widgets.templates.krateo.io', 'resource': 'flexes', 'namespace': 'krateo-marketplace', 'allowed': allowed}]


def access_req(verb, ns, name=None):
    """The request an `access` stage stands for: no path, the attributes it asks about."""
    a = {'verb': verb, 'group': 'core.krateo.io', 'resource': 'compositiondefinitions', 'namespace': ns}
    return a if name is None else dict(a, name=name)


def blueprint_controls(ra, extras, out, caller=ADMIN):
    """blueprint-detail's `may`: a control is hidden only on an explicit no from its probe."""
    if ra != 'blueprint-detail':
        return None
    want = {'uninstall': True, 'update': True, 'fleet': True, 'marketplace': True}
    if extras.get('namespace') == 'krateo-bp-x':
        want = {'uninstall': False, 'update': False, 'fleet': False, 'marketplace': False}
    if out.get('may') != want:
        return f'may {out.get("may")} != {want}'
    return None


GATES = {
    'review-proposal': {
        'gated': ['proposal', 'claim'],
        'free': {'all': EMPTY, 'apis': {'groups': []}, 'kinds': [], 'prs': EMPTY,
                 'bp': {'status': {'apiVersion': 'composition.krateo.io/v1-8-55', 'resource': 'builderpublishes'}}},
        'cases': [('named', {'name': 'p-abc'}, {'proposal': {'kind': 'Proposal', 'metadata': {'name': 'p-abc'}, 'spec': {}}}, [
            ('proposal', f'/apis/review.krateo.io/v1alpha1/namespaces/{NS}/proposals/p-abc'),
            ('claim', f'/apis/composition.krateo.io/v1-8-55/namespaces/{NS}/builderpublishes/review-abc')])],
    },
    'review-run': {
        'gated': ['run'],
        'free': {'all': EMPTY, 'apis': {'groups': []}, 'kinds': []},
        'cases': [('named', {'name': 'rr-1'}, {},
                   [('run', f'/apis/review.krateo.io/v1alpha1/namespaces/{NS}/reviewruns/rr-1')])],
    },
    'alert-detail': {
        'gated': ['alert'],
        'free': {'reports': EMPTY},
        'cases': [
            ('named', {'name': 'a1', 'namespace': 'team-a'}, {},
             [('alert', '/apis/observability.krateo.io/v1alpha1/namespaces/team-a/alerts/a1')]),
            ('no namespace: the release namespace, as before', {'name': 'a1'}, {},
             [('alert', f'/apis/observability.krateo.io/v1alpha1/namespaces/{NS}/alerts/a1')])],
    },
    'alert-editdef': {
        'gated': ['alert'],
        'free': {'crd': {'spec': {'versions': [{'name': 'v1alpha1', 'schema': {'openAPIV3Schema': {
            'properties': {'spec': {'type': 'object', 'properties': {}}}}}}]}}},
        'cases': [('named', {'name': 'a1', 'namespace': 'team-a'}, {},
                   [('alert', '/apis/observability.krateo.io/v1alpha1/namespaces/team-a/alerts/a1')])],
    },
    'blueprint-detail': {
        'gated': ['compdef', 'comps', 'mayDelete', 'mayPatch'],
        'free': {'catalog': tbi.catalog_configmap(), 'mayCreate': answer(True, 'create', NS), 'mayMarketplace': marketplace_answer(True)},
        'check': blueprint_controls,
        'cases': [
            ('named', {'namespace': NS, 'name': 'keystone'},
             {'compdef': CD, 'comps': EMPTY, 'mayDelete': answer(True, 'delete', NS, 'keystone'), 'mayPatch': answer(True, 'patch', NS, 'keystone')}, [
                ('compdef', f'/apis/core.krateo.io/v1alpha1/namespaces/{NS}/compositiondefinitions/keystone'),
                ('comps', '/apis/composition.krateo.io/v0-1-0/keystonedemoes'),
                ('mayDelete', '', access_req('delete', NS, 'keystone')),
                ('mayPatch', '', access_req('patch', NS, 'keystone'))]),
            # The tenant on demo (2026-11-16): may read the blueprint, may not change it.
            ('tenant: may not uninstall, update, deploy to fleet or open the Marketplace', {'namespace': 'krateo-bp-x', 'name': 'keystone'},
             {'compdef': CD, 'comps': EMPTY, 'mayDelete': answer(False, 'delete', 'krateo-bp-x', 'keystone'), 'mayPatch': answer(False, 'patch', 'krateo-bp-x', 'keystone'), 'mayCreate': answer(False, 'create', NS), 'mayMarketplace': marketplace_answer(False)}, [
                ('compdef', '/apis/core.krateo.io/v1alpha1/namespaces/krateo-bp-x/compositiondefinitions/keystone'),
                ('comps', '/apis/composition.krateo.io/v0-1-0/keystonedemoes'),
                ('mayDelete', '', access_req('delete', 'krateo-bp-x', 'keystone')),
                ('mayPatch', '', access_req('patch', 'krateo-bp-x', 'keystone'))]),
            # A probe that fails is not a no: the controls stay, and the apiserver still decides.
            ('the probes failed: every control stays', {'namespace': NS, 'name': 'keystone'},
             {'compdef': CD, 'comps': EMPTY, 'mayCreate': None, 'mayMarketplace': None}, [
                ('compdef', f'/apis/core.krateo.io/v1alpha1/namespaces/{NS}/compositiondefinitions/keystone'),
                ('comps', '/apis/composition.krateo.io/v0-1-0/keystonedemoes'),
                ('mayDelete', '', access_req('delete', NS, 'keystone')),
                ('mayPatch', '', access_req('patch', NS, 'keystone'))]),
            ('unreconciled CD: no instances to list, and no /apis/none.krateo.io/v1/none',
             {'namespace': NS, 'name': 'keystone'},
             {'compdef': CD_UNRECONCILED, 'mayDelete': answer(True, 'delete', NS, 'keystone'), 'mayPatch': answer(True, 'patch', NS, 'keystone')}, [
                ('compdef', f'/apis/core.krateo.io/v1alpha1/namespaces/{NS}/compositiondefinitions/keystone'),
                ('mayDelete', '', access_req('delete', NS, 'keystone')),
                ('mayPatch', '', access_req('patch', NS, 'keystone'))])],
    },
    'blueprint-formdef': {
        'gated': ['compdef', 'jsonschema', 'crd'],
        'free': {'namespaces': EMPTY},
        'cases': [
            ('named, CD outside the release namespace', {'namespace': 'krateo-blueprints', 'name': 'keystone'},
             {'compdef': CD_TENANT}, [
                ('compdef', '/apis/core.krateo.io/v1alpha1/namespaces/krateo-blueprints/compositiondefinitions/keystone'),
                ('jsonschema', '/api/v1/namespaces/krateo-blueprints/configmaps/keystonedemoes-v0-1-0-jsonschema-configmap'),
                ('crd', '/apis/apiextensions.k8s.io/v1/customresourcedefinitions/keystonedemoes.composition.krateo.io')]),
            ('unreconciled CD: no --jsonschema-configmap, no customresourcedefinitions/.',
             {'namespace': NS, 'name': 'keystone'}, {'compdef': CD_UNRECONCILED}, [
                ('compdef', f'/apis/core.krateo.io/v1alpha1/namespaces/{NS}/compositiondefinitions/keystone')])],
    },
    'fleet-rollout-formdef': {
        'gated': ['compdef'],
        'free': {'targets': EMPTY},
        'cases': [('named', {'namespace': NS, 'name': 'keystone'}, {'compdef': CD}, [
            ('compdef', f'/apis/core.krateo.io/v1alpha1/namespaces/{NS}/compositiondefinitions/keystone')])],
    },
    'upgrade-impact': {
        'gated': ['compdef', 'impact'],
        'free': {},
        'cases': [('named', {'namespace': NS, 'name': 'keystone', 'to': '0.2.0'}, {'compdef': CD, 'impact': {}}, [
            ('compdef', f'/apis/core.krateo.io/v1alpha1/namespaces/{NS}/compositiondefinitions/keystone'),
            ('impact', '/diff', {'base': {'url': 'oci://ghcr.io/krateo-blueprints/charts/keystone', 'version': '0.1.0'},
                                 'head': {'url': 'oci://ghcr.io/krateo-blueprints/charts/keystone', 'version': '0.2.0'},
                                 'values': {}, 'releaseName': 'keystone', 'namespace': NS})])],
    },
    'blueprint-render-draft': {
        'gated': ['draft', 'render'],
        'free': {},
        'cases': [
            ('named', {'namespace': NS, 'name': 'draft-1'}, {'draft': DRAFT, 'render': {'objects': []}}, [
                ('draft', f'/api/v1/namespaces/{NS}/configmaps/draft-1'),
                ('render', '/render', {'rawTemplates': {'templates/cm.yaml': 'kind: ConfigMap'}, 'values': {'a': 1}})]),
            ('a draft with no chart is not rendered (the filter already said so)', {'namespace': NS, 'name': 'draft-1'},
             {'draft': {'data': {}}}, [('draft', f'/api/v1/namespaces/{NS}/configmaps/draft-1')])],
    },
    'controller-render-draft': {
        'gated': ['draft', 'render'],
        'free': {},
        'cases': [
            ('named', {'namespace': NS, 'name': 'ctl-1'}, {'draft': CONTROLLER_DRAFT, 'render': {'crds': []}}, [
                ('draft', f'/api/v1/namespaces/{NS}/configmaps/ctl-1'),
                ('render', '/render', {'restDefinitions': [{'kind': 'RestDefinition'}], 'oas': {'configmap://ns/cm/k': 'openapi: 3.0.0'}})]),
            ('a draft with no RestDefinition is not rendered (the filter already said so)', {'namespace': NS, 'name': 'ctl-1'},
             {'draft': {'data': {}}}, [('draft', f'/api/v1/namespaces/{NS}/configmaps/ctl-1')])],
    },
    'component-detail': {
        'gated': ['dep'],
        'free': {'pods': EMPTY, 'events': EMPTY},
        'cases': [('named', {'name': 'snowplow'}, {'dep': {'metadata': {'name': 'snowplow'}}}, [
            ('dep', f'/apis/apps/v1/namespaces/{NS}/deployments/snowplow')])],
    },
    'composition-architecture': {
        'gated': ['arch', 'comp', 'objs'],
        'free': {},
        'cases': [
            ('page extras', {'namespace': 'team-a', 'name': 'c1'}, {},
             [('arch', '/api/v1/namespaces/team-a/configmaps/c1-architecture')]),
            ('CDC extras', {'compositionNamespace': 'team-a', 'compositionName': 'c1'}, {},
             [('arch', '/api/v1/namespaces/team-a/configmaps/c1-architecture')])],
    },
    # /observability/traces/{traceId}: a ClickHouse query keyed on the route param. Its injection
    # cases live in test-observability-traces.py; this pins the gate itself.
    'obs-trace-detail': {
        'gated': ['spans'],
        'free': {},
        'cases': [
            ('named', {'traceId': '4f1c9e2a7b3d4c5e8f9a0b1c2d3ea07e'}, {'spans': {'data': []}}, [
                ('spans', '/?query=' + quote(
                    "SELECT toUnixTimestamp64Micro(Timestamp) AS start_us, SpanId AS span_id, "
                    "ParentSpanId AS parent_id, ServiceName AS svc, SpanName AS span, Duration AS dur_ns, "
                    "StatusCode AS status, StatusMessage AS msg, "
                    "coalesce(nullIf(SpanAttributes['http.response.status_code'], ''), "
                    "nullIf(SpanAttributes['http.status_code'], ''), SpanAttributes['http.status']) AS http, "
                    "SpanAttributes['jwt.sub'] AS sub FROM otel_traces "
                    "WHERE TraceId = '4f1c9e2a7b3d4c5e8f9a0b1c2d3ea07e' AND Timestamp > now() - INTERVAL 7 DAY "
                    "ORDER BY Timestamp ASC, SpanId ASC LIMIT 1000 FORMAT JSON", safe=''))]),
            ('not a trace id: no request', {'traceId': "4f1c9e2a7b3d4c5e8f9a0b1c2d3ea0' OR '1'='1"}, {}, [])],
    },
    'kog-oas-operations': {
        'gated': ['cm'],
        'free': {'bp': {}},
        'cases': [
            ('named', {'oas': 'github-oas'}, {}, [('cm', f'/api/v1/namespaces/{NS}/configmaps/github-oas')]),
            ('named, namespace', {'oas': 'github-oas', 'ns': 'team-a'}, {},
             [('cm', '/api/v1/namespaces/team-a/configmaps/github-oas')])],
    },
    'resource-detail': {
        'gated': ['disco', 'object'],
        'free': {},
        'cases': [
            ('namespaced core kind', {'group': '', 'version': 'v1', 'plural': 'pods', 'namespace': 'team-a', 'name': 'p1'},
             {'disco': {'resources': [{'name': 'pods', 'namespaced': True, 'kind': 'Pod'}]}},
             [('disco', '/api/v1'), ('object', '/api/v1/namespaces/team-a/pods/p1')]),
            ('cluster-scoped kind: read at the cluster path, whatever namespace the route carried',
             {'group': 'rbac.authorization.k8s.io', 'version': 'v1', 'plural': 'clusterroles', 'namespace': 'x', 'name': 'admin'},
             {'disco': {'resources': [{'name': 'clusterroles', 'namespaced': False, 'kind': 'ClusterRole'}]}},
             [('disco', '/apis/rbac.authorization.k8s.io/v1'),
              ('object', '/apis/rbac.authorization.k8s.io/v1/clusterroles/admin')]),
            ('namespaced kind with no namespace: no /namespaces//', {'group': '', 'version': 'v1', 'plural': 'pods', 'name': 'p1'},
             {'disco': {'resources': [{'name': 'pods', 'namespaced': True, 'kind': 'Pod'}]}},
             [('disco', '/api/v1')])],
    },
    'agent-detail': {
        'gated': ['agent'],
        'free': {'models': EMPTY, 'servers': EMPTY, 'peers': EMPTY, 'routes': EMPTY, 'deployments': EMPTY,
                 'policies': EMPTY},
        'cases': [('named', {'namespace': 'team-a', 'name': 'k8s-agent'}, {}, [
            ('agent', '/apis/kagent.dev/v1alpha2/namespaces/team-a/agents/k8s-agent')])],
    },
}

# dashboard-inbox reads the ResourceQuotas of the ONE namespace ?projects names (the capacity card):
# no request without a single valid namespace. An admin may list resourcequotas cluster-wide, so
# snowplow's cluster-list collapse serves the whole cluster's list, and the output keeps only that
# namespace's; a tenant of team-a is served the namespaced list itself.
def dash_quota(name, ns, pods_hard, pods_used):
    return {'apiVersion': 'v1', 'kind': 'ResourceQuota', 'metadata': {'name': name, 'namespace': ns},
            'spec': {'hard': {'pods': pods_hard}}, 'status': {'hard': {'pods': pods_hard}, 'used': {'pods': pods_used}}}


DASH_QUOTAS = {'/api/v1/resourcequotas': {'items': [dash_quota('q', 'team-b', '5', '1'), dash_quota('q', 'team-a', '10', '3')]},
               '/api/v1/namespaces/team-a/resourcequotas': {'items': [dash_quota('q', 'team-a', '10', '3')]}}


def dash_capacity(ra, extras, out, caller=ADMIN):
    """dashboard-inbox: the capacity is the scoped namespace's quota, and only with one namespace."""
    one = extras.get('projects') in ('team-a',)
    got = out.get('capacity')
    if not one:
        return None if got is None else f'capacity {got} without exactly one namespace'
    rows = [(r.get('label'), r.get('value')) for r in (got or {}).get('rows') or []]
    if (got or {}).get('namespace') != 'team-a' or rows != [('Pods', '3 of 10')]:
        return f'capacity {got}'
    return None


GATES['dashboard-inbox'] = {
    'gated': ['quotas'],
    'free': dict({'gate' + g: {'metadata': {'name': 'page-' + g.lower()}}
                  for g in ('Incidents', 'Alerts', 'Agents', 'Reviews', 'Compositions')},
                 **{s: EMPTY for s in ('incidents', 'alerts', 'proposals', 'agents', 'servers', 'routes', 'policies',
                                       'crds', 'definitions')}),
    'check': dash_capacity,
    'cases': [('one namespace, as a tenant of team-a: exactly its quotas', {'projects': 'team-a'}, {'quotas': DASH_QUOTAS},
               [('quotas', '/api/v1/namespaces/team-a/resourcequotas')], tenant({'': ['team-a']})),
              ("one namespace, as an admin: snowplow's cluster-list collapse, narrowed to it", {'projects': 'team-a'},
               {'quotas': DASH_QUOTAS}, [('quotas', '/api/v1/resourcequotas')]),
              ('two namespaces: no request', {'projects': 'team-a,team-b'}, {'quotas': DASH_QUOTAS}, []),
              ('an empty scope: no request', {'projects': ''}, {'quotas': DASH_QUOTAS}, []),
              ('not a namespace name: no request', {'projects': '../team-a'}, {'quotas': DASH_QUOTAS}, [])],
}

# composition-detail and the three RESTActions shaped like it find the composition by listing every
# composition kind. The fixture is what snowplow serves on a running portal: more than one kind, the
# composition's own NOT first (on the demo cluster it is one of 46), a composition of the same name in
# another namespace, and every list readable cluster-wide by an admin and per namespace by a tenant.
# 1.8.56 listed each kind per namespace; the collapse turned that into one list of the first kind,
# and the page found nothing while the requests this test checked were all generated.
CD_OTHER = compdef('aaa-other', api='composition.krateo.io/v0-0-9', resource='agentgatewaycontrollers')
CD_OTHER['status']['kind'] = 'AgentgatewayController'
OTHER = {'apiVersion': 'composition.krateo.io/v0-0-9', 'kind': 'AgentgatewayController',
         'metadata': {'name': 'gw', 'namespace': NS, 'uid': '11111111-2222-4333-8444-555555555555'}}
MANAGED = '/api/v1/namespaces/team-a/configmaps/c1-values'
OWNER = {'krateo.io/composition-definition-name': 'keystone', 'krateo.io/composition-definition-namespace': NS}
COMP_MANAGED = dict(COMP, status={'managed': [{'apiVersion': 'v1', 'resource': 'configmaps', 'name': 'c1-values',
                                                'path': MANAGED}], 'conditions': []},
                    metadata=dict(COMP['metadata'], labels=OWNER))
TWIN = {'apiVersion': COMP['apiVersion'], 'kind': COMP['kind'],
        'metadata': {'name': 'c1', 'namespace': 'team-b', 'uid': '99999999-8888-4777-8666-555555555555', 'labels': OWNER},
        'status': {'managed': [{'path': '/api/v1/namespaces/team-b/configmaps/c1-values'}], 'conditions': []}}
FOUND = {
    '/apis/composition.krateo.io/v0-0-9/agentgatewaycontrollers': {'items': [OTHER]},
    f'/apis/composition.krateo.io/v0-0-9/namespaces/{NS}/agentgatewaycontrollers': {'items': [OTHER]},
    '/apis/composition.krateo.io/v0-0-9/namespaces/team-a/agentgatewaycontrollers': EMPTY,
    '/apis/composition.krateo.io/v0-1-0/keystonedemoes': {'items': [COMP_MANAGED, TWIN]},
    '/apis/composition.krateo.io/v0-1-0/namespaces/team-a/keystonedemoes': {'items': [COMP_MANAGED]},
}
LISTS = [('found', '/apis/composition.krateo.io/v0-0-9/agentgatewaycontrollers'),
         ('found', '/apis/composition.krateo.io/v0-1-0/keystonedemoes')]


def found_subject(ra, extras, out, caller=ADMIN):
    """composition-detail's output is the composition the extras name, or nothing when the caller may
    not read it; the other three show what they found in their requests."""
    if ra != 'composition-detail':
        return None
    subject = next((c for c in (COMP_MANAGED, TWIN) if c['metadata']['namespace'] == extras['namespace']), None)
    if caller['namespaces'] is not None and \
            extras['namespace'] not in caller['namespaces'].get('composition.krateo.io', set()):
        subject = None
    meta, gvr = (out.get('detail') or {}).get('metadata') or {}, out.get('gvr') or {}
    want = (subject['metadata']['uid'], 'keystonedemoes', 'keystone') if subject else (None, '', '')
    if (meta.get('uid'), gvr.get('resource'), out.get('blueprintName')) != want:
        return f'resolved {meta.get("namespace")}/{meta.get("name")} {meta.get("uid")}, gvr {gvr}'
    return None


class PerfQuery:
    """Equal to the path of the ClickHouse query that names ONE composition: c1 in the given namespace."""
    def __init__(self, ns):
        self.ns = ns

    def __eq__(self, path):
        return isinstance(path, str) and '%27c1%27' in path and f'%27{self.ns}%27' in path

    def __repr__(self):
        return f'<a ClickHouse query naming c1 in {self.ns}>'


TENANT = tenant({'core.krateo.io': [NS], 'composition.krateo.io': ['team-a']})
for _ra, _gated, _more in (('composition-detail', ['found'], {}),
                           ('composition-editdef', ['found', 'jsonschema'], {}),
                           ('composition-events', ['found', 'getEvents'], {'allcrds': EMPTY}),
                           ('composition-resources', ['found', 'resources'], {}),
                           ('composition-reconcile-perf', ['found', 'perf'], {})):
    _then = []
    if _ra == 'composition-events':
        _then.append(('getEvents', f'/events?limit=200&composition_id={UID}'))
    if _ra == 'composition-editdef':
        _then.append(('jsonschema', f'/api/v1/namespaces/{NS}/configmaps/keystonedemoes-v0-1-0-jsonschema-configmap'))
    if _ra == 'composition-resources':
        _then.append(('resources', MANAGED))
    if _ra == 'composition-reconcile-perf':
        # THE CLICKHOUSE READ USES THE PLATFORM'S CREDENTIAL, so it is made only for a composition the caller may list:
        # the same `found` as composition-events, then one query naming exactly that composition (the name and the namespace
        # as the sanitised, percent-encoded SQL literals). For the tenant asking about another namespace's composition: none.
        _then = [('perf', PerfQuery('team-a'))]
    if _ra == 'composition-reconcile-perf':
        _then_b = [('perf', PerfQuery('team-b'))]
    else:
        _then_b = [(s, p.replace(UID, TWIN['metadata']['uid']).replace('team-a', 'team-b')) for s, p in _then]
    # NOT-READ CASE: getEvents must dial NOTHING, which is a change from what this line asserted.
    #
    # It used to expect ('getEvents', '/events?limit=200') — the UNFILTERED window — because the
    # old iterator fell back to it when no uid could be resolved. For this case that is exactly
    # the wrong thing: the subject is a composition in another namespace that the tenant CANNOT
    # read, so there is no uid, and the fallback dialled a cluster-wide events query. getEvents
    # carries `endpointRef: sse-proxy-internal-endpoint`, so that dial does NOT use the caller's
    # credential — it uses the proxy's. A caller who may not read the composition should not be
    # the reason a privileged, unscoped events query is issued.
    #
    # snowplow#1123 forced the path to stop carrying its own query, and the iterator now yields
    # nothing without a UUID-shaped uid. The stage does not run, continueOnError leaves the card
    # on its honest empty state, and no unscoped dial happens. Hence [].
    _then_none = []
    _responses = {'found': FOUND, 'getEvents': {'events': []}, 'perf': {'data': []},
                  'resources': {MANAGED: {}, MANAGED.replace('team-a', 'team-b'): {}}}
    GATES[_ra] = {'gated': _gated, 'free': dict({'crds': {'items': [CD_OTHER, CD]}}, **_more),
                  'check': found_subject,
                  'cases': [('named, as an admin', {'namespace': 'team-a', 'name': 'c1'}, _responses, LISTS + _then),
                            ('named, as a tenant of team-a', {'namespace': 'team-a', 'name': 'c1'}, _responses,
                             LISTS + _then, TENANT),
                            ("another namespace's composition of that name, as an admin",
                             {'namespace': 'team-b', 'name': 'c1'}, _responses, LISTS + _then_b),
                            ("another namespace's composition of that name, as a tenant of team-a: not read",
                             {'namespace': 'team-b', 'name': 'c1'}, _responses, LISTS + _then_none, TENANT)]}


# ---------------------------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------------------------

def gated_requests(ra, reqs, gated):
    return [r if r[2] is not None else r[:2] for r in reqs if r[0] in gated]


def check_no_input(charts):
    """No extras: no gated step is requested, the output evaluates, and its widgets resolve."""
    f = []
    for name, spec in sorted(GATES.items()):
        chart = charts[name]
        ra = chart.get('RESTAction', name)
        for extras in ({}, {'name': '', 'namespace': ''}):
            try:
                reqs, _, out = resolve(ra, extras, dict(spec['free']))
            except RuntimeError as exc:
                f.append(f'{name} {extras}: {exc}')
                continue
            got = gated_requests(ra, reqs, spec['gated'])
            if got:
                f.append(f'{name} {extras}: requested {got}')
            if out is None:
                f.append(f'{name} {extras}: the resolve was truncated')
                continue
            for d in chart.docs:
                if d.get('apiVersion', '').startswith('widgets.templates.krateo.io/') and \
                        ((d.get('spec') or {}).get('apiRef') or {}).get('name') == name:
                    try:
                        tbi.resolved_widget(chart, d['kind'], d['metadata']['name'], out, extras,
                                            f'{name} no input: {d["kind"]} {d["metadata"]["name"]}')
                    except RuntimeError as exc:
                        f.append(f'{name} {extras}: {d["kind"]} {d["metadata"]["name"]}: {exc}')
    return f


def check_with_input(charts):
    """With the page's extras: exactly the requests listed, each well-formed, and what they find is
    the page's subject."""
    f = []
    for name, spec in sorted(GATES.items()):
        ra = charts[name].get('RESTAction', name)
        for label, extras, responses, want, *caller in spec['cases']:
            reqs, _, out = resolve(ra, extras, dict(spec['free'], **responses), *caller)
            got = gated_requests(ra, reqs, spec['gated'])
            if want is None:      # a ClickHouse query: one request, naming both inputs
                ok = len(got) == 1 and "%27c1%27" in got[0][1] and "%27team-a%27" in got[0][1]
                if not ok:
                    f.append(f'{name} {label}: {got}')
            elif got != want:
                f.append(f'{name} {label}:\n          got  {got}\n          want {want}')
            if out is None:
                f.append(f'{name} {label}: the resolve was truncated')
            elif spec.get('check') and spec['check'](name, extras, out, *caller):
                f.append(f'{name} {label}: {spec["check"](name, extras, out, *caller)}')
    return f


def check_degraded_reads(charts):
    """A read the page cannot do still resolves to something it can render (a filter with no value
    fails the whole resolve): alert-editdef with its CRD read failing is a form that says why."""
    f = []
    chart = charts['alert-editdef']
    ra = chart.get('RESTAction', 'alert-editdef')
    extras = {'name': 'a1', 'namespace': 'team-a'}
    alert = {'metadata': {'name': 'a1', 'namespace': 'team-a'}, 'spec': {'displayName': 'x'}}
    for label, crd in (('CRD read failed', None), ('CRD serves no v1alpha1', {'spec': {'versions': [{'name': 'v2'}]}})):
        responses = {'alert': alert, 'mayUpdate': {'allowed': True}} if crd is None else {'alert': alert, 'crd': crd, 'mayUpdate': {'allowed': True}}
        try:
            _, _, out = resolve(ra, extras, responses)
        except RuntimeError as exc:
            f.append(f'alert-editdef, {label}: {exc}')
            continue
        schema = (out or {}).get('schemaSpec') or {}
        if schema.get('title') != 'The form can’t be shown' or not schema.get('description'):
            f.append(f'alert-editdef, {label}: schemaSpec {schema}')
        if out.get('values') != alert['spec'] or out.get('gvr', {}).get('name') != 'a1':
            f.append(f'alert-editdef, {label}: values/gvr {out.get("values")} {out.get("gvr")}')
        tbi.resolved_widget(chart, 'Form', 'alert-edit', out, extras, f'alert-editdef, {label}: Form alert-edit')
    return f



def nav_namespaces(*names):
    """A /api/v1/namespaces LIST response. The UAF prunes it by .metadata.namespace, so each
    namespace object carries its own name there as well as in .name (refilter.go reads the
    namespace of the ITEM; for a Namespace object the two are the same thing)."""
    return {'items': [{'metadata': {'name': n, 'namespace': n}} for n in names]}


def nav_flexes(chart, extra=()):
    """The page roots a LIST of flexes returns, per namespace: every nav-declaring Flex the chart
    renders (so adding a page to the chart extends this test's input), plus any `extra` roots
    planted in another namespace as a page chart installed there would be. An `extra` root is
    (namespace, name, annotations) or (namespace, name, annotations, labels)."""
    out = {}
    for d in chart.docs:
        if d.get('kind') != 'Flex' or not d.get('apiVersion', '').startswith('widgets.templates.krateo.io/'):
            continue
        md = d['metadata']
        if not ((md.get('annotations') or {}).get('krateo.io/nav-path') or ''):
            continue
        out.setdefault(md['namespace'], []).append({'metadata': {
            'name': md['name'], 'namespace': md['namespace'],
            'annotations': md.get('annotations') or {}}})
    for ns, name, annotations, *labels in extra:
        md = {'name': name, 'namespace': ns, 'annotations': annotations}
        if labels:
            md['labels'] = labels[0]
        out.setdefault(ns, []).append({'metadata': md})
    return out


NAV_GROUP = 'widgets.templates.krateo.io'
# The builders' scratch namespace (previewSandbox.namespace). Never a page source — see the
# `the preview sandbox is never listed` case.
NS_SANDBOX = 'krateo-preview'
NAV_PATH = '/apis/widgets.templates.krateo.io/v1beta1/namespaces/%s/flexes'
NAV_CLUSTER_PATH = '/apis/widgets.templates.krateo.io/v1beta1/flexes'


def check_nav_discovery(charts):
    """THE SIDEBAR IS THE ONE PAGE THERE IS NO FALLING BACK FROM.

    sidebar-nav no longer takes its namespaces from values (#261 removed the `tiers` trio): it
    discovers them, through snowplow's userAccessFilter, as the namespaces where THE CALLER may
    list page roots. That makes the whole sidebar depend on one UAF stage — a path with live
    defects (snowplow#777, #659) — so every way that stage can go is checked here:

      - a caller who may read only the release namespace gets exactly what the pre-#261 nav gave
        them (the regression gate: the single-namespace install must be unchanged);
      - a page root installed into a SECOND namespace reaches the sidebar, with its own namespace
        in `refs` (the thing the tiers model could never do: a fourth namespace was invisible);
      - the namespaces stage FAILING leaves the release namespace's pages, not a blank sidebar
        (the `if length > 0 then . else [release] end` fallback in the iterator);
      - a caller who may read page roots NOWHERE gets an empty sidebar and not a failed resolve
        (an unserved LIST is an errorKey, and the final filter must still yield its one value);
      - a page root labelled `krateo.io/purpose=preview-draft` is never an entry or a ref, for an
        admin's collapsed cluster-scope list as for a tenant's fan-out, in any namespace;
      - an admin, for whom snowplow replaces the fan-out with ONE cluster-scope list
        (cluster_list.go:156 — gate 5 permits it only for a caller who may list cluster-wide),
        sees the union, which for that caller is what the per-namespace walk would have returned.
    """
    f = []
    chart = charts['blueprint-formdef']            # the portal chart
    ra = chart.get('RESTAction', 'sidebar-nav')
    other = ('team-a', 'page-team-a-thing', {'krateo.io/nav-path': '/team-a-thing',
                                             'krateo.io/nav-label': 'Team A thing',
                                             'krateo.io/nav-order': '500'})
    roots = nav_flexes(chart, extra=[other])
    # HOME is the namespace holding most nav roots. It used to be the release namespace, because
    # every page lived with the shell; after #261 the shell renders NO nav root at all and each
    # page has its own namespace, so the check derives its subject rather than assuming one. The
    # assertion is unchanged in substance: a caller who may read exactly one page namespace sees
    # exactly that namespace's pages.
    HOME = max((ns for ns in roots if ns != other[0]), key=lambda n: len(roots[n]))
    serve = {ns: {'items': items} for ns, items in roots.items()}
    everywhere = {'items': [i for items in roots.values() for i in items]}
    cluster_ns = nav_namespaces(*sorted(set(roots) | {NS, 'team-a', 'kube-system'}))

    class Refusing(dict):
        # a path with no entry is a page list the apiserver answered 404 to: a Failure envelope WITH its code (sidebar-nav treats 403 and 404 as
        # an answer and anything else as a failed read). The harness's bare "not found" string is a read that failed, which is another case.
        def get(self, key, default=None):
            return super().get(key) if key in self else {'__status__': {'kind': 'Status', 'status': 'Failure', 'code': 404, 'message': 'not found'}}

    def run(label, caller, ns_resp, pages):
        pages = Refusing(pages) if label in ('the namespaces stage failed', 'no namespace is readable') else pages
        try:
            reqs, _, out = resolve(ra, {}, {'namespaces': ns_resp, 'pages': pages}
                                   if ns_resp is not None else {'pages': pages}, caller)
        except RuntimeError as exc:
            f.append(f'sidebar-nav, {label}: {exc}')
            return None, None, None
        if out is None:
            # snowplow truncated the resolve (a step with no continueOnError whose call was not
            # served): the nav resolves to NOTHING, which is the blank sidebar this all exists to
            # prevent. Never a skipped assertion.
            f.append(f'sidebar-nav, {label}: the resolve was truncated — the sidebar is blank')
        return reqs, None, out

    nowhere = tenant({NAV_GROUP: []})

    _, _, base = run('one page namespace only', tenant({NAV_GROUP: [HOME]}), cluster_ns,
                      {NAV_PATH % HOME: serve[HOME]})
    if base is not None:
        if not base.get('items') or not base.get('refs'):
            f.append(f'sidebar-nav, one page namespace only: {len(base.get("items") or [])} items, '
                     f'{len(base.get("refs") or [])} refs — the sidebar is empty')
        if any(r['namespace'] != HOME for r in base.get('refs') or []):
            f.append(f'sidebar-nav, one page namespace only: a ref outside {HOME}')
        if any(i.get('path') == other[2]['krateo.io/nav-path'] for i in base.get('items') or []):
            f.append('sidebar-nav, one page namespace only: served a page from a namespace the '
                     'caller cannot read')

    reqs, _, out = run('two namespaces', tenant({NAV_GROUP: [HOME, 'team-a']}), cluster_ns,
                       {NAV_PATH % ns: serve[ns] for ns in (HOME, 'team-a')})
    if out is not None:
        paths = sorted(p for n, p, _ in reqs if n == 'pages')
        if paths != sorted(NAV_PATH % ns for ns in (HOME, 'team-a')):
            f.append(f'sidebar-nav, two namespaces: listed {paths}')
        if not any(i.get('path') == '/team-a-thing' for i in out['items']):
            f.append('sidebar-nav, two namespaces: the page installed in team-a is not in the nav')
        if {'id': other[1], 'name': other[1], 'namespace': 'team-a'} not in out['refs']:
            f.append("sidebar-nav, two namespaces: team-a's root has no ref carrying its namespace")
        if base is not None and len(out['items']) != len(base['items']) + 1:
            f.append(f'sidebar-nav, two namespaces: {len(out["items"])} items, expected '
                     f'{len(base["items"]) + 1}')

    # THE RELEASE-NAMESPACE FALLBACK IS NOW VESTIGIAL, AND THAT IS THE POINT OF THIS CASE.
    #
    # sidebar-nav's iterator falls back to the RELEASE namespace when the userAccessFilter stage
    # yields nothing (1.8.75): `if length > 0 then . else [release] end`. That was a real safety
    # net while the pages lived with the shell — a snowplow-side failure cost the pages in other
    # namespaces and left the release namespace's.
    #
    # After #261 the shell renders NO nav root at all. So the fallback now lists a namespace with
    # no pages in it, and a userAccessFilter failure means an EMPTY SIDEBAR rather than a reduced
    # one. There is no longer a single namespace worth falling back to, because the pages are
    # distributed by design.
    #
    # This asserts the real behaviour rather than the old intent: the fallback still dials exactly
    # the release namespace (so the stage is still gated and still makes one well-formed request,
    # which is what lint-ra-paths cares about) and the result is empty. If someone later gives the
    # nav a better degraded mode, this case should fail and be rewritten — it is the record of a
    # known, accepted gap, not of desired behaviour.
    reqs, _, out = run('the namespaces stage failed', tenant({NAV_GROUP: [HOME]}), None,
                       {NAV_PATH % HOME: serve[HOME]})
    if out is not None:
        if [p for n, p, _ in reqs if n == 'pages'] != [NAV_PATH % NS]:
            f.append(f'sidebar-nav, the namespaces stage failed: the fallback dialled '
                     f'{[p for n, p, _ in reqs if n == "pages"]}, not the release namespace')
        if out.get('items') or out.get('refs'):
            f.append(f'sidebar-nav, the namespaces stage failed: expected an EMPTY sidebar (the '
                     f'release namespace holds no page since #261) but got '
                     f'{len(out["items"])} items')

    # DENIED, not empty: the fallback still dials the release namespace and the apiserver refuses
    # it (`pages` carries no userAccessFilter — it is the caller's own LIST). A path-keyed
    # `responses` with no entry for that path is how this model spells a request nobody served.
    _, _, out = run('no namespace is readable', nowhere, cluster_ns, {'/served-to-nobody': {}})
    if out is not None and (out.get('items') or out.get('refs')):
        f.append(f'sidebar-nav, no namespace is readable: {out}')

    # THE PREVIEW SANDBOX IS NOT A PAGE SOURCE. 1.8.75 listed it and admins got ten scratch pages in
    # the sidebar on the demo cluster — Demo Day, Pod sizing, Probe and SEVEN entries labelled `Event
    # sites`, every one a `page-…-<hash>` preview CR in krateo-preview. Only admins saw them,
    # because only admins may list flexes there: discovery worked as designed and the design was
    # wrong. The fixture is shaped like what was actually there, duplicate label included, because
    # the duplicate is what made it obvious in the UI and a single entry would not have.
    sandbox = NS_SANDBOX
    sb_roots = [(sandbox, f'page-dry-event-sites-{i}-b2da9489',
                 {'krateo.io/nav-path': f'/dry-event-sites-{i}', 'krateo.io/nav-label': 'Event sites',
                  'krateo.io/nav-order': '100'}) for i in range(1, 6)]
    sb_roots.append((sandbox, 'page-probe-ds-b2da9489',
                     {'krateo.io/nav-path': '/probe-ds', 'krateo.io/nav-label': 'Probe',
                      'krateo.io/nav-order': '100'}))
    sb = nav_flexes(chart, extra=[other] + sb_roots)
    _, _, out = run('the preview sandbox is never listed', tenant({NAV_GROUP: [HOME, sandbox]}),
                    nav_namespaces(HOME, sandbox),
                    {NAV_PATH % ns: {'items': sb[ns]} for ns in sb})
    if out is not None:
        leaked = [i for i in out['items'] if (i.get('path') or '').startswith(('/dry-event-sites', '/probe-ds'))]
        if leaked:
            f.append(f'sidebar-nav, the preview sandbox is never listed: {len(leaked)} scratch '
                     f'page(s) reached the nav: {[i.get("path") for i in leaked]}')
        if any(r['namespace'] == sandbox for r in out['refs']):
            f.append('sidebar-nav, the preview sandbox is never listed: a ref in the sandbox')
        if base is not None and len(out['items']) != len(base['items']):
            f.append(f'sidebar-nav, the preview sandbox is never listed: {len(out["items"])} items, '
                     f'expected {HOME}\'s {len(base["items"])}')

    # NO PREVIEW DRAFT IS A PAGE ROOT, WHEREVER IT IS LISTED FROM. The case above holds only for a
    # caller snowplow fans out for. An admin gets ONE cluster-scope list (the collapse), and that
    # list carries the sandbox's flexes, so the namespace exclusion never runs for them: a stale
    # draft root, page-demoday-b2da9489 in krateo-preview, was in every admin's sidebar on the demo cluster
    # with that exclusion live. The fixture is that root, labelled as the builder preview labels
    # every CR it writes; a second draft sits in team-a, a namespace nothing excludes, so the case
    # fails for a fix keyed on a namespace name. A root whose purpose label says anything else is
    # still a page.
    draft_labels = {'krateo.io/purpose': 'preview-draft', 'krateo.io/draft-owner': 'admin',
                    'krateo.io/preview-session': 'unattributed'}
    drafts = [
        (NS_SANDBOX, 'page-demoday-b2da9489',
         {'krateo.io/nav-path': '/demoday', 'krateo.io/nav-label': 'Demo Day'}, draft_labels),
        ('team-a', 'page-team-a-draft-b2da9489',
         {'krateo.io/nav-path': '/team-a-draft', 'krateo.io/nav-label': 'Team A draft', 'krateo.io/nav-order': '500'},
         draft_labels)]
    kept = ('team-a', 'page-team-a-labelled', {'krateo.io/nav-path': '/team-a-labelled',
                                               'krateo.io/nav-label': 'Team A labelled'},
            {'krateo.io/purpose': 'page'})
    with_drafts = nav_flexes(chart, extra=[other, kept] + drafts)
    draft_paths = ('/demoday', '/team-a-draft')
    for label, caller, ns_resp, pages in [
            ('admin (cluster-list collapse)', ADMIN, cluster_ns,
             {NAV_CLUSTER_PATH: {'items': [i for items in with_drafts.values() for i in items]}}),
            ('a tenant in team-a', tenant({NAV_GROUP: [HOME, 'team-a']}), cluster_ns,
             {NAV_PATH % ns: {'items': with_drafts[ns]} for ns in (HOME, 'team-a')})]:
        reqs, _, out = run(f'no preview draft, {label}', caller, ns_resp, pages)
        if out is None:
            continue
        if label.startswith('admin') and [p for n, p, _ in reqs if n == 'pages'] != [NAV_CLUSTER_PATH]:
            f.append(f'sidebar-nav, no preview draft, {label}: the fixture did not take the collapse '
                     f'({[p for n, p, _ in reqs if n == "pages"]}), so it proves nothing about it')
        leaked = [i.get('path') for i in out['items'] if i.get('path') in draft_paths]
        if leaked:
            f.append(f'sidebar-nav, no preview draft, {label}: draft root(s) in the nav: {leaked}')
        if any(r['name'] in {d[1] for d in drafts} for r in out['refs']):
            f.append(f'sidebar-nav, no preview draft, {label}: a ref to a draft root')
        if not any(i.get('path') == '/team-a-labelled' for i in out['items']):
            f.append(f'sidebar-nav, no preview draft, {label}: a root labelled another purpose was dropped')
        if not any(i.get('path') == '/team-a-thing' for i in out['items']):
            f.append(f'sidebar-nav, no preview draft, {label}: lost the unlabelled team-a page')

    reqs, _, out = run('admin (cluster-list collapse)', ADMIN, cluster_ns,
                       {NAV_CLUSTER_PATH: everywhere})
    if out is not None:
        paths = [p for n, p, _ in reqs if n == 'pages']
        if paths != [NAV_CLUSTER_PATH]:
            f.append(f'sidebar-nav, admin: expected one cluster-scope list, got {paths}')
        if not any(i.get('path') == '/team-a-thing' for i in out['items']):
            f.append('sidebar-nav, admin: the collapse lost the page installed in team-a')
        # NOT base+1 any more: /incidents, /alerts and /marketplace are their own charts in their
        # own namespaces (#261), so the union an admin can read legitimately carries their roots
        # too. Assert the RELATIONSHIP rather than a count — everything the release namespace
        # offers, plus every root in another namespace, and nothing invented.
        if base is not None:
            base_paths = {i.get('path') for i in base['items']}
            got_paths = {i.get('path') for i in out['items']}
            missing = base_paths - got_paths
            if missing:
                f.append(f'sidebar-nav, admin: lost {sorted(missing)[:4]} that the release '
                         f'namespace alone offers')
            want_other = {(a or {}).get('krateo.io/nav-path')
                          for ns, _n, a in [other] if ns != NS}
            if not want_other <= got_paths:
                f.append(f'sidebar-nav, admin: missing the out-of-namespace page(s) '
                         f'{sorted(want_other - got_paths)}')
            # A root contributes its nav-path AND every comma-separated krateo.io/nav-alias, so
            # the legitimate set is both. (A divider has no path and drops out with the None.)
            declared = set()
            for items in roots.values():
                for r in items:
                    a = r['metadata']['annotations'] or {}
                    declared.add(a.get('krateo.io/nav-path'))
                    declared |= {x for x in (a.get('krateo.io/nav-alias') or '').split(',') if x}
            invented = got_paths - declared - {None}
            if invented:
                f.append(f'sidebar-nav, admin: invented path(s) {sorted(invented)[:4]}')
    return f


def check_edit_form_loads_field_options(charts):
    """The composition Edit form reads the same values.schema.json as the create form, so a field
    with `x-krateo-options` needs the same GET ref there: composition-editdef emits one per source
    (a bare name in the CompositionDefinition's namespace), and form.composition-edit iterates it."""
    chart = charts['composition-editdef']
    ra = chart.get('RESTAction', 'composition-editdef')
    schema = {'type': 'object', 'properties': {
        'region': {'type': 'string', 'x-krateo-options': {'ref': 'regions'}},
        'ns': {'type': 'string', 'x-krateo-options': {'ref': f'{NS}/form-options-namespaces'}},
        'bad': {'type': 'string', 'x-krateo-options': {'ref': 'Not A Name!'}}}}
    responses = {'crds': {'items': [CD_OTHER, CD]}, 'found': FOUND,
                 'jsonschema': {'data': {'values.schema.json': json.dumps(schema)}}}
    _, _, out = resolve(ra, {'namespace': 'team-a', 'name': 'c1'}, responses)
    problems = []
    want = [{'id': f'{NS}/form-options-namespaces', 'name': 'form-options-namespaces', 'namespace': NS},
            {'id': 'regions', 'name': 'regions', 'namespace': NS}]
    if out.get('optionRefs') != want:
        problems.append(f'optionRefs: {out.get("optionRefs")!r}, want {want!r}')
    if sorted(e['name'] for e in out.get('autocomplete') or []) != ['ns', 'region']:
        problems.append(f'autocomplete: {out.get("autocomplete")!r}: without an entry the field renders plain')
    form = chart.get('Form', 'composition-edit')
    paths = {e.get('forPath') for e in form['spec'].get('widgetDataTemplate') or []}
    if not {'autocomplete', 'dependencies'} <= paths:
        problems.append('form.composition-edit does not carry the field lists into widgetData')
    iterators = [e for e in form['spec'].get('resourcesRefsTemplate') or [] if 'optionRefs' in (e.get('iterator') or '')]
    if len(iterators) != 1 or iterators[0]['template'].get('verb') != 'GET' or iterators[0]['template'].get('resource') != 'restactions':
        problems.append('form.composition-edit has no GET restactions ref per optionRefs entry')
    return problems


def check_alert_about_card(charts):
    """The alert detail page (audit ALD-1): the Details card is the description, then, when no model
    analyses its incidents (its alert analysed by a person, or no analysis agent installed), a line
    saying so in incidents-page's words, by incidents-page's rules, then what it watches. A failure the
    page would otherwise hide is an amber warning above the card: an alert HyperDX never accepted, a
    row alert firing with no open incident, a failed or empty analysis. A metric or value alert opens
    no incident, so its firing is not one; neither is a paused alert's."""
    ra = charts['alert-detail'].get('RESTAction', 'alert-detail')
    desc = 'A container keeps crashing.'
    synced = {'hyperdxAlertId': 'h1'}
    incident = lambda state, **status: {'metadata': {'name': 'i1', 'labels': {'observability.krateo.io/alert': 'a1'}},
                                        'spec': {'triggeredAt': '2026-11-09T10:00:00Z'},
                                        'status': {'state': state, **status}}
    def by_person(inc):
        inc['metadata']['labels']['observability.krateo.io/analysis'] = 'human'
        return inc
    no_agent = lambda message, status='True': {'type': 'AnalysisUnavailable', 'status': status,
                                               'reason': 'NoAnalysisAgent', 'message': message}
    person = '**Analyzed by a person.** This alert is analyzed by a person: no model reads what it matched, so no analysis or fix is proposed here.'
    # name: (spec, status, incidents, the Details notice, the run warning, the analysis warning)
    cases = {
        'healthy: the description alone': ({'description': desc}, {**synced, 'state': 'OK'}, [], None, None, None),
        'healthy, no description: what it watches': ({}, {**synced, 'state': 'OK'}, [], None, None, None),
        'not accepted by HyperDX': ({'description': desc}, {'state': 'PENDING', 'error': 'x'}, [], None,
                                    ('Not running', "HyperDX hasn’t accepted this alert, so nothing checks it. The Manifest tab shows the error."), None),
        'not accepted, no error': ({'description': desc}, {'state': 'PENDING'}, [], None,
                                   ('Not running', "HyperDX hasn’t accepted this alert, so nothing checks it."), None),
        'firing, no incident': ({'description': desc}, {**synced, 'state': 'ALERT'}, [], None,
                                None, None),
        'firing, an open incident': ({'description': desc}, {**synced, 'state': 'ALERT'},
                                     [incident('Open', rootCause={'statement': 'r'})], None, None, None),
        'metric alert firing, no incident': ({'description': desc, 'metricRef': {'name': 'm'}, 'aggregation': 'max'},
                                             {**synced, 'state': 'ALERT'}, [], None, None, None),
        'value alert firing, no incident': ({'description': desc, 'value': 'v', 'aggregation': 'sum'},
                                            {**synced, 'state': 'ALERT'}, [], None, None, None),
        'analysis failed': ({'description': desc}, {**synced, 'state': 'ALERT'}, [incident('Open', error='boom')], None, None,
                            ('The latest analysis failed', None)),
        'analysis produced nothing': ({'description': desc}, {**synced, 'state': 'ALERT'}, [incident('Open')], None, None,
                                      ('The latest analysis produced no result', None)),
        'analysis still running': ({'description': desc}, {**synced, 'state': 'ALERT'}, [incident('Analyzing')], None, None, None),
        # No model analyses it (incidents-page's incident-detail rules and words): not a failure.
        'analyzed by a person, alert-provider\'s reason in status.error': (
            {'description': desc}, {**synced, 'state': 'ALERT'},
            [by_person(incident('Open', error='This alert is analysed by a person, so no model reads it.'))], person, None, None),
        'analyzed by a person, resolved': (
            {'description': desc}, {**synced, 'state': 'OK'}, [by_person(incident('Resolved', error='x'))], person, None, None),
        'no analysis agent, its message': (
            {'description': desc}, {**synced, 'state': 'ALERT'},
            [incident('Open', conditions=[no_agent('No analysis agent is installed; a person investigates.')])],
            '**No analysis on this platform.** No analysis agent is installed; a person investigates.', None, None),
        'no analysis agent, no message': (
            {'description': desc}, {**synced, 'state': 'ALERT'}, [incident('Verifying', conditions=[no_agent('')])],
            '**No analysis on this platform.** No analysis agent is installed here: a person looks into this incident.', None, None),
        'no analysis agent, read on Open and Verifying only': (
            {'description': desc}, {**synced, 'state': 'OK'}, [incident('Resolved', error='boom', conditions=[no_agent('m')])], None, None,
            ('The latest analysis failed', None)),
        'AnalysisUnavailable False: an ordinary failure': (
            {'description': desc}, {**synced, 'state': 'ALERT'},
            [incident('Open', error='boom', conditions=[no_agent('m', status='False')])], None, None,
            ('The latest analysis failed', None)),
    }
    problems = []

    def warning(w):
        return None if w is None else (w.get('title'), w.get('text'))
    for name, (spec, status, incidents, notice, run, analysis) in cases.items():
        alert = {'metadata': {'name': 'a1'}, 'spec': {'interval': '5m', 'threshold': 1, 'thresholdType': 'above', **spec},
                 'status': status}
        _, _, out = resolve(ra, {'name': 'a1', 'namespace': 'team-a'},
                            {'alert': alert, 'incidents': {'items': incidents}, 'reports': EMPTY, 'mayCreate': {'allowed': True}})   # a creator (tenant mode: scripts/test-alerts-tenant.py)
        metric = (spec.get('metricRef') or {}).get('name')
        # What it watches is a fact of the card (test-alerts-filter), not a line of the description.
        want = '\n\n'.join(x for x in (spec.get('description'), notice) if x)
        if out.get('detailsMd') != want:
            problems.append(f'{name}: detailsMd is {out.get("detailsMd")!r}, wants {want!r}')
        got = (warning(out.get('runWarning')), warning(out.get('analysisWarning')))
        if got != (run, analysis):
            problems.append(f'{name}: the warnings are {got!r}, want {(run, analysis)!r}')
        sections = out.get('sections') or {}
        # Firing with no incident opened is its own section (noIncident: logs for a creator, ask for anyone else), pinned in test-alert-detail-facts.
        if (sections.get('runWarning'), sections.get('analysisWarning')) != (run is not None, analysis is not None):
            problems.append(f'{name}: sections {sections!r} do not match the warnings')
    alert = {'metadata': {'name': 'a1', 'annotations': {'krateo.io/paused': 'true'}},
             'spec': {'description': desc}, 'status': {**synced, 'state': 'ALERT'}}
    _, _, out = resolve(ra, {'name': 'a1', 'namespace': 'team-a'}, {'alert': alert, 'incidents': EMPTY, 'reports': EMPTY})
    if out.get('runWarning') is not None or out.get('detailsMd') != desc:
        problems.append(f'paused and firing: {out.get("runWarning")!r} / {out.get("detailsMd")!r}, wants no warning and the description')
    return problems


def main():
    args = sys.argv[1:]
    crds_dir = None
    if '--crds' in args:
        i = args.index('--crds')
        crds_dir = args[i + 1]
        del args[i:i + 2]
    # dashboard-inbox's filter includes snowplow's `quantity` module: the pinned snowplow's copy.
    tbi.JQ_LIBS.append(spath.jq_modules())
    portal = tbi.Chart(tbi.render_portal_and_pages())
    agents = tbi.Chart(tbi.render(os.path.join(HERE, '..', 'helm', 'portal-agents')))
    charts = {name: (agents if name == 'agent-detail' else portal) for name in GATES}
    failed, total = 0, 0
    for check in (check_no_input, check_with_input, check_degraded_reads, check_nav_discovery,
                  check_edit_form_loads_field_options, check_alert_about_card):
        total += 1
        try:
            problems = check(charts)
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    if crds_dir:
        total += 1
        problems = tbi.validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} resolved widgets validate against their CRDs')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}, {len(GATES)} RESTActions, paths rendered by '
          f'snowplow {spath.renderer().source}'
          f'{"" if crds_dir else "; resolved widgets NOT validated (no --crds)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
