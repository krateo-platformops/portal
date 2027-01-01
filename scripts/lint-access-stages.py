#!/usr/bin/env python3
"""An `access` stage of a RESTAction asks the caller's own RBAC (snowplow 1.12.92); it is not a request.

A stage that has an `access` block must not also carry `verb`, `path`, `headers` or `payload`: a coming snowplow-crds version refuses `verb` on such a
stage when the object is applied, and a leftover `verb: POST` keeps the result from being stored today. The block itself must name a verb and a resource
(an empty one is an error in snowplow, not a "no"), and must say `namespace`: a missing or empty namespace asks about the WHOLE cluster, which is what a
review of a namespaced question must never silently become, so a cluster-wide question is written with an explicit empty namespace and listed in
CLUSTER_WIDE below. Every chart is rendered; the script runs its own control first (a stage with a verb, one without a namespace, one without a resource).
Uses `helm`. Exit code = findings.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import sys

import _admin_reads as ar

FORBIDDEN = ('verb', 'path', 'headers', 'payload')
# Switched-off RESTActions are checked too: an access stage that exists only with the switch on must not escape (portal's are in _admin_reads.EXTRA_VALUES).
SWITCHES = {'observability-page': ['observability.snowplowSli=true']}
# (chart, restaction, stage) -> why its question is deliberately about the whole cluster: it names `namespace: ""` on purpose. Every entry needs a reason,
# and an entry whose stage no longer asks a cluster-wide question (or no longer exists) is a finding too, so the list cannot go stale.
ADMIN = 'the shared platform-admin gate (portal.adminAccessStage): "may this caller list every composition in every namespace?" is what an administrator IS here, a permission and never a group'
CLUSTER_WIDE = {
    ('portal', 'compositions-list', 'patchKinds'): 'whether the caller may patch a kind of composition in EVERY namespace: a yes answers for all its rows at once; a no is asked again per namespace and per name',
    ('blueprints-page', 'blueprint-controller', 'mayListAll'): 'whether the caller may list composition definitions in EVERY namespace: how many blueprints share a pool is stated only then; a part of them would be a wrong number',
    ('blueprints-page', 'controller-pool', 'mayListAll'): 'whether the caller may list composition definitions in EVERY namespace: how many blueprints share a pool is stated only then; a part of them would be a wrong number',
    ('blueprints-page', 'blueprint-controller', 'mayListComps'): 'whether the caller may list the blueprint compositions in EVERY namespace: how many compositions keep its controller running is stated only then',
    ('dashboard-page', 'dashboard-guide', 'admin'): ADMIN,
    ('dashboard-page', 'dashboard-layout', 'admin'): ADMIN,
    ('dashboard-page', 'dashboard-tenants', 'admin'): ADMIN,
    ('dashboard-page', 'tenant-trial', 'admin'): ADMIN,
    ('settings-page', 'settings-users', 'admin'): ADMIN,
    ('compositions-page', 'createable-blueprints', 'clusterAccess'): 'may the caller create this composition kind in EVERY namespace? The stage after it (nsAccess) asks per namespace only for the kinds they may not create everywhere',
    ('dashboard-page', 'createable-blueprints', 'clusterAccess'): 'may the caller create this composition kind in EVERY namespace? The stage after it (nsAccess) asks per namespace only for the kinds they may not create everywhere',
    ('portal', 'blueprints-cards', 'clusterAccess'): 'may the caller create this composition kind in EVERY namespace? The stage after it (nsAccess) asks per namespace only for the kinds they may not create everywhere',
    ('settings-page', 'access-share', 'isClusterAdmin'): 'whether the caller is a cluster administrator, which is what lets a group be typed as free text when the platform names no groups: only a cluster-scope create of clusterrolebindings says so, a namespaced grant never does. An answer that cannot be read (the stage continues on error) or is not an explicit yes is read as "not an administrator": the form then offers a person only, never a typed group',
    ('compositions-page', 'composition-share', 'isClusterAdmin'): 'whether the caller is a cluster administrator, which is what lets a group be typed as free text when the platform names no groups: only a cluster-scope create of clusterrolebindings says so, a namespaced grant never does. An answer that cannot be read (the stage continues on error) or is not an explicit yes is read as "not an administrator": the form then offers a person only, never a typed group',
    ('settings-page', 'settings-user-created', 'mayRole'): 'whether "Give access" is offered at all: the form creates a Role in a namespace the person picks later, so the gate asks for create roles at cluster scope (a cluster-wide grant); a narrower grant leaves the button off, as before',
    ('alerts-page', 'obs-alerts', 'listAll'): 'whether the caller may list alerts in EVERY namespace: the scope line says "every namespace" only on an explicit yes, otherwise it counts the namespaces the caller can read',
    ('portal', 'compositions-list', 'cdListAll'): 'whether the caller may list composition definitions in EVERY namespace: with the namespaces they may list them in, it tells "nothing is shared with this caller" from "the platform has none"; only an explicit no, with no error, counts as "may list nowhere"',
    ('incidents-page', 'incidents-list', 'listAll'): 'whether the caller may list incidents in EVERY namespace: the scope line says "every namespace" only on an explicit yes, otherwise it counts the namespaces the caller can read',
    ('marketplace-page', 'marketplace-detail', 'mayCreateNs'): 'may the caller create a Namespace: a Namespace has no namespace, so creating one is by nature a question about the whole cluster, asked of the caller own RBAC to say whether the missing namespace of an operator install can be created for them',
    ('portal', 'blueprint-palette', 'mayListCrds'): 'may the caller list CustomResourceDefinitions cluster-wide: the same request as the list above it, asked of the caller own RBAC, which is a cluster-wide list',
    ('portal', 'blueprint-palette', 'mayListCompdefs'): 'may the caller list CompositionDefinitions cluster-wide: the same request as the list above it, asked of the caller own RBAC, which is a cluster-wide list',
    ('settings-page', 'settings-user-created', 'mayBinding'): 'whether "Give access" is offered at all: the form creates a RoleBinding in a namespace the person picks later, so the gate asks for create rolebindings at cluster scope (a cluster-wide grant); a narrower grant leaves the button off, as before',
}


SEEN = set()


def cluster_scoped_get(a):
    """`get` of one Namespace or one CustomResourceDefinition by name: neither has a namespace, so the question is about that object, not about the whole cluster."""
    kind = (a.get('group', ''), a.get('resource'))
    return a.get('verb') == 'get' and kind in (('', 'namespaces'), ('apiextensions.k8s.io', 'customresourcedefinitions')) and bool(a.get('name'))


def findings(docs, chart):
    out = []
    for d in docs:
        if d.get('kind') != 'RESTAction':
            continue
        name = d['metadata']['name']
        for st in d.get('spec', {}).get('api', []) or []:
            if 'access' not in st:
                continue
            where = f"{chart}/{name}/{st.get('name')}"
            for k in FORBIDDEN:
                if k in st:
                    out.append(f'{where}: an access stage must not carry `{k}`')
            a = st['access'] or {}
            for k in ('verb', 'resource'):
                if not a.get(k):
                    out.append(f'{where}: access.{k} is empty (snowplow answers an error, not a no)')
            if cluster_scoped_get(a):
                pass  # a Namespace is itself cluster-scoped: the question names the object and has no namespace to say
            elif 'namespace' not in a:
                out.append(f'{where}: access has no `namespace`: the question would be about the whole cluster')
            elif a['namespace'] in ('', None):
                SEEN.add((chart, name, st.get('name')))
                if (chart, name, st.get('name')) not in CLUSTER_WIDE:
                    out.append(f'{where}: access.namespace is empty, which asks about the whole cluster; list the stage in CLUSTER_WIDE with its reason if that is meant, else set the namespace')
    return out


def control():
    ra = lambda stage: [{'kind': 'RESTAction', 'metadata': {'name': 'c'}, 'spec': {'api': [dict(stage, name='s')]}}]
    ok = {'access': {'verb': 'get', 'group': '', 'resource': 'pods', 'namespace': 'x'}}
    assert findings(ra(ok), 'c') == [], 'control: a correct stage is flagged'
    for label, st in (('verb', dict(ok, verb='POST')), ('path', dict(ok, path='/x')), ('payload', dict(ok, payload='{}')), ('headers', dict(ok, headers=['a: b'])),
                      ('no namespace', {'access': {'verb': 'get', 'resource': 'pods'}}), ('empty namespace', {'access': {'verb': 'get', 'resource': 'pods', 'namespace': ''}}),
                      ('no resource', {'access': {'verb': 'get', 'namespace': 'x'}}), ('no verb', {'access': {'resource': 'pods', 'namespace': 'x'}})):
        assert findings(ra(st), 'c'), f'control: a stage with {label} is not flagged'
    # Every stage-level field at once is reported once each; the access block's own verb is the question and passes; a plain stage keeps verb and path.
    allfour = dict(ok, verb='GET', path='/x', headers=[], payload='')
    got = [f for f in findings(ra(allfour), 'c') if 'must not carry' in f]
    assert len(got) == 4, f'control: all four planted together reported {len(got)}'
    assert findings(ra({'verb': 'GET', 'path': '/api/v1/pods'}), 'c') == [], 'control: a plain stage with verb and path is flagged'
    # A `get` of a Namespace by name needs no namespace (a Namespace is cluster-scoped); the same shape on a namespaced kind, or a list of namespaces, still does.
    nsget = {'access': {'verb': 'get', 'group': '', 'resource': 'namespaces', 'name': 'x'}}
    assert findings(ra(nsget), 'c') == [], 'control: a get of a Namespace by name is flagged'
    crdget = {'access': {'verb': 'get', 'group': 'apiextensions.k8s.io', 'resource': 'customresourcedefinitions', 'name': 'x.example.io'}}
    assert findings(ra(crdget), 'c') == [], 'control: a get of a CustomResourceDefinition by name is flagged'
    assert findings(ra({'access': dict(crdget['access'], verb='list', name='')}), 'c'), 'control: a list of CustomResourceDefinitions with no namespace is not flagged'
    assert findings(ra({'access': {'verb': 'get', 'group': '', 'resource': 'pods', 'name': 'x'}}), 'c'), 'control: a get of a namespaced kind with no namespace is not flagged'
    assert findings(ra({'access': {'verb': 'list', 'group': '', 'resource': 'namespaces'}}), 'c'), 'control: a list of namespaces with no namespace is not flagged'
    assert findings(ra({'access': {'verb': 'get', 'group': '', 'resource': 'namespaces'}}), 'c'), 'control: a get of namespaces with no name is not flagged'
    # A stage listed in CLUSTER_WIDE may ask a cluster-wide question; an unlisted one may not.
    wide = {'access': {'verb': 'list', 'group': 'g', 'resource': 'r', 'namespace': ''}}
    CLUSTER_WIDE[('c', 'c', 's')] = 'control'
    try:
        assert findings(ra(wide), 'c') == [], 'control: a listed cluster-wide stage is flagged'
    finally:
        del CLUSTER_WIDE[('c', 'c', 's')]
    assert findings(ra(wide), 'c'), 'control: an unlisted cluster-wide stage is not flagged'
    SEEN.clear()


def main():
    control()
    bad, n = [], 0
    for chart in ar.charts():
        docs = ar.render(chart, extra=SWITCHES.get(chart, ()))
        n += sum(1 for d in docs if d.get('kind') == 'RESTAction' for st in d.get('spec', {}).get('api', []) or [] if 'access' in st)
        bad += findings(docs, chart)
    for key, why in CLUSTER_WIDE.items():
        if not why.strip():
            bad.append('/'.join(key) + ': CLUSTER_WIDE entry has no reason')
        if key not in SEEN:
            bad.append('/'.join(key) + ': listed in CLUSTER_WIDE but no such stage asks a cluster-wide question any more (stale entry)')
    for b in bad:
        print('FAIL', b)
    print('FAIL' if bad else 'ok', f'({len(bad)} finding(s), {n} access stage(s) read)')
    return len(bad)


if __name__ == '__main__':
    sys.exit(1 if main() else 0)
