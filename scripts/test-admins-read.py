#!/usr/bin/env python3
"""test-admins-read — the `admins` group reads everything the cluster serves EXCEPT credentials, read-only.

The platform owner decided 2026-12-14 (reversing 2026-12-11) that admins read every served resource but credentials.
RBAC has no deny rule, so the rules are computed from API discovery by a Kyverno ClusterPolicy (mutateExisting on a
ClusterRole the chart seeds WITHOUT rules) and kept current as CRDs and APIServices change. `adminGroupReadAccess`
renders it for a platform that runs with enableAdminUser off. This guard checks what the chart RENDERS and runs the
policy's own discovery queries (the jmesPath of its two apiCalls) over a fixture of discovery documents:

  1. the seeded ClusterRole has NO `rules` key (the policy owns it; helm's three-way merge never resets it);
  2. the rules the policy writes are exactly two, both get/list/watch: core `""` resources = the policy's
     `coreResources`, every other group = its `servedGroups`, resources `*`; no write verb ever, no `*` apiGroup, no
     literal resource or group list in the patch (nothing hand-listed);
  3. the discovery queries, run on the fixture, drop core `secrets`, every subresource, every denied group (the five
     credential groups the owner named), and keep pods, configmaps, ExternalSecret's group, a CRD group that appears
     later, and the basic authn group (it holds a passwordRef, a REFERENCE, not the password);
  4. the policy fires on CustomResourceDefinition AND APIService events (create, update, delete), re-runs when the
     policy changes (mutateExistingOnPolicyUpdate), targets only the one ClusterRole, and never blocks a CRD write
     (failurePolicy Ignore);
  5. Kyverno's grant: read the triggers, and on clusterroles ONLY the one role by resourceNames
     (get, update, patch, escalate); no other write verb on anything;
  6. the ClusterRoleBinding targets only Group `admins` (the group rbac.admin-rbac.yaml and rbac.admins-write.yaml
     bind) and the seeded ClusterRole; with the deny-list unset the chart refuses to render;
  7. flag off: nothing renders; enableAdminUser on, flag off: the cluster-admin binding is unchanged.

Then it proves the checks can fail: each in-memory mutation of the render (a write verb, a literal `secrets`, a `*`
group, a hand-listed rule, a deny-list entry dropped from a query, a trigger dropped, the Kyverno grant widened, a
rules key added to the seeded role, a changed subject, ...) must produce a finding. A guard that has never been seen
to fail is a guard that might not look. Run it with --repo <checkout of main> to see it fail on the old rule.

Needs PyYAML and jmespath (pip3 install --user pyyaml jmespath).

Usage: test-admins-read.py [--repo DIR]   (DIR = another checkout, e.g. main, to see the guard fail there)
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--repo',))
import copy
import json
import sys

import jmespath

import _admin_reads as ar

ADMINS_GROUP = 'admins'
NAME = 'x-admins-read'
WRITE = {'create', 'update', 'patch', 'delete', 'deletecollection', 'escalate', 'bind', 'impersonate', 'approve',
         'sign', 'use', '*'}
READ = ['get', 'list', 'watch']
# The credential groups the owner named (2026-12-14): their resources are never readable by `admins`.
DENIED_GROUPS = ['generators.external-secrets.io', 'k8s.keycloak.org', 'oidc.authn.krateo.io', 'ldap.authn.krateo.io',
                 'oauth.authn.krateo.io']
KEPT_GROUPS = ['external-secrets.io', 'basic.authn.krateo.io', 'apps', 'composition.krateo.io', 'late.example.com']

# Discovery documents the way the apiserver serves them (/api/v1 and /apis), with what must be dropped and kept.
API_V1 = {'kind': 'APIResourceList', 'groupVersion': 'v1', 'resources': [
    {'name': 'pods', 'verbs': ['create', 'delete', 'get', 'list', 'patch', 'update', 'watch']},
    {'name': 'pods/exec', 'verbs': ['create', 'get']},
    {'name': 'pods/log', 'verbs': ['get']},
    {'name': 'configmaps', 'verbs': ['create', 'delete', 'get', 'list', 'patch', 'update', 'watch']},
    {'name': 'secrets', 'verbs': ['create', 'delete', 'get', 'list', 'patch', 'update', 'watch']},
    {'name': 'namespaces', 'verbs': ['create', 'delete', 'get', 'list', 'patch', 'update', 'watch']},
    {'name': 'namespaces/status', 'verbs': ['get', 'patch', 'update']},
    {'name': 'bindings', 'verbs': ['create']},
    {'name': 'serviceaccounts/token', 'verbs': ['create']},
]}
KEEP_CORE = ['configmaps', 'namespaces', 'pods']
APIS = {'kind': 'APIGroupList', 'groups': [{'name': g, 'versions': [{'groupVersion': g + '/v1', 'version': 'v1'}]}
                                          for g in DENIED_GROUPS + KEPT_GROUPS]}


def role_and_binding(docs, name):
    role = next((d for d in docs if d['kind'] == 'ClusterRole' and d['metadata']['name'] == name), None)
    bind = next((d for d in docs if d['kind'] == 'ClusterRoleBinding' and d['metadata']['name'] == name), None)
    return role, bind


def policy_of(docs, name):
    return next((d for d in docs if d['kind'] == 'ClusterPolicy' and d['metadata']['name'] == name), None)


def query(rule, ctx_name, doc):
    """Run the jmesPath of the policy's apiCall context entry `ctx_name` over `doc`."""
    for c in rule.get('context') or []:
        if c['name'] == ctx_name:
            return jmespath.search(c['apiCall']['jmesPath'], doc)
    return None


def check(docs, name):
    f = []
    role, bind = role_and_binding(docs, name)
    pol = policy_of(docs, name)
    kyv = next((d for d in docs if d['kind'] == 'ClusterRole' and d['metadata']['name'] == name + '-kyverno'), None)
    if role is None:
        return [f'no ClusterRole {name} rendered with adminGroupReadAccess=true']
    # (1) the seeded role carries no rules: the policy owns them.
    if 'rules' in role:
        f.append(f'ClusterRole {name} must be seeded WITHOUT `rules` (the policy owns them), got {role["rules"]}')
    # (6) binding
    if bind is None:
        f.append(f'no ClusterRoleBinding {name} rendered')
    else:
        if [(s.get('kind'), s.get('name'), s.get('apiGroup')) for s in bind.get('subjects') or []] != \
                [('Group', ADMINS_GROUP, 'rbac.authorization.k8s.io')]:
            f.append(f'ClusterRoleBinding {name} must bind exactly Group {ADMINS_GROUP}, got {bind.get("subjects")}')
        if (bind['roleRef'].get('kind'), bind['roleRef'].get('name')) != ('ClusterRole', name):
            f.append(f'ClusterRoleBinding {name} must reference ClusterRole {name}, got {bind["roleRef"]}')
    if pol is None:
        return f + [f'no ClusterPolicy {name} rendered: nothing computes the role']
    spec = pol['spec']
    rules = spec.get('rules') or []
    if len(rules) != 1:
        return f + [f'the policy must have exactly one rule, got {len(rules)}']
    rule = rules[0]
    # (4) triggers, target, failure policy
    trig = {}
    for a in (rule.get('match') or {}).get('any') or []:
        for k in a['resources'].get('kinds') or []:
            trig[k] = set(a['resources'].get('operations') or [])
    for k in ('CustomResourceDefinition', 'APIService'):
        if trig.get(k) != {'CREATE', 'UPDATE', 'DELETE'}:
            f.append(f'the policy must fire on {k} CREATE, UPDATE and DELETE, got {sorted(trig.get(k, []))}')
    if set(trig) - {'CustomResourceDefinition', 'APIService'}:
        f.append(f'the policy fires on more than CRD and APIService events: {sorted(trig)}')
    mu = rule.get('mutate') or {}
    if mu.get('mutateExistingOnPolicyUpdate') is not True:
        f.append('mutateExistingOnPolicyUpdate must be true (a deny-list change re-runs the policy)')
    tg = [(t.get('kind'), t.get('name')) for t in mu.get('targets') or []]
    if tg != [('ClusterRole', name)]:
        f.append(f'the policy must target only ClusterRole {name}, got {tg}')
    if spec.get('failurePolicy') != 'Ignore':
        f.append(f'failurePolicy must be Ignore (a Kyverno outage must not block a CRD write), got {spec.get("failurePolicy")}')
    # (2) the rules the policy writes
    patch = ((mu.get('patchStrategicMerge') or {}).get('rules')) or []
    if len(patch) != 2:
        f.append(f'the policy must write exactly two rules (core, other groups), got {len(patch)}')
    else:
        core, other = patch
        for r in patch:
            bad = WRITE & set(r.get('verbs', []))
            if bad:
                f.append(f'the policy writes verb(s) {sorted(bad)} on {r.get("resources")}')
            if r.get('verbs') != READ:
                f.append(f'every rule must be exactly {READ}, got {r.get("verbs")}')
            if r.get('resourceNames') or r.get('nonResourceURLs'):
                f.append(f'rule has resourceNames or nonResourceURLs: {r}')
        if core.get('apiGroups') != [''] or core.get('resources') != '{{ coreResources }}':
            f.append(f'the core rule must be apiGroups [""] with resources {{{{ coreResources }}}}, got {core}')
        if other.get('apiGroups') != '{{ servedGroups }}' or other.get('resources') != ['*']:
            f.append(f'the group rule must be apiGroups {{{{ servedGroups }}}} with resources ["*"], got {other}')
        if 'secrets' in json.dumps(patch):
            f.append('the policy patch names secrets literally (nothing may be hand-listed)')
    # (3) the discovery queries, run on the fixture
    core_out = query(rule, 'coreResources', API_V1)
    if core_out != KEEP_CORE:
        f.append(f'coreResources over the fixture must be {KEEP_CORE} (no secrets, no subresource, none without get/list), got {core_out}')
    groups_out = query(rule, 'servedGroups', APIS)
    want_groups = sorted(KEPT_GROUPS)
    if groups_out != want_groups:
        f.append(f'servedGroups over the fixture must be {want_groups} (no denied credential group), got {groups_out}')
    # (5) Kyverno's grant
    if kyv is None:
        f.append(f'no ClusterRole {name}-kyverno rendered (Kyverno could not write the role)')
    else:
        if (kyv['metadata'].get('labels') or {}).get('rbac.kyverno.io/aggregate-to-background-controller') != 'true':
            f.append('the Kyverno grant must be aggregated into the background controller')
        for r in kyv.get('rules') or []:
            groups, res, verbs = r.get('apiGroups', []), r.get('resources', []), set(r.get('verbs', []))
            if verbs & WRITE:
                if not (groups == ['rbac.authorization.k8s.io'] and res == ['clusterroles']
                        and r.get('resourceNames') == [name]):
                    f.append(f'Kyverno may write only ClusterRole {name} (resourceNames), got {r}')
                elif verbs != {'get', 'update', 'patch', 'escalate'}:
                    f.append(f'the Kyverno write grant must be exactly get/update/patch/escalate, got {sorted(verbs)}')
            elif verbs - set(READ) or '*' in groups or '*' in res:
                f.append(f'Kyverno read grant is not plain get/list/watch: {r}')
        reads = {(g, x) for r in kyv.get('rules') or [] if not set(r['verbs']) & WRITE
                 for g in r['apiGroups'] for x in r['resources']}
        for need in (('apiextensions.k8s.io', 'customresourcedefinitions'), ('apiregistration.k8s.io', 'apiservices')):
            if need not in reads:
                f.append(f'Kyverno cannot read the trigger {need}')
    return f


def render_fails(extra):
    try:
        ar.render('portal', ar.REPO, extra)
    except SystemExit as e:
        return str(e)
    return None


def main():
    argv = sys.argv[1:]
    repo = argv[argv.index('--repo') + 1] if '--repo' in argv else ar.REPO
    fails = []

    on = ar.render('portal', repo, ['adminGroupReadAccess=true', 'enableAdminUser=false'])
    found = check(on, NAME)
    fails += found
    if [d for d in on if d['kind'] == 'ClusterRoleBinding' and d['roleRef']['name'] == 'cluster-admin']:
        fails.append('enableAdminUser=false must render no cluster-admin binding')

    # (7) flag off / admin user on
    off = ar.render('portal', repo, ['adminGroupReadAccess=false', 'enableAdminUser=false'])
    if role_and_binding(off, NAME) != (None, None) or policy_of(off, NAME) is not None:
        fails.append('adminGroupReadAccess=false must render no ClusterRole and no policy')
    both = ar.render('portal', repo, ['adminGroupReadAccess=false', 'enableAdminUser=true'])
    ca = [d for d in both if d['kind'] == 'ClusterRoleBinding' and d['roleRef']['name'] == 'cluster-admin']
    if len(ca) != 1 or ca[0]['subjects'][0]['name'] != ADMINS_GROUP:
        fails.append('enableAdminUser=true must still render its cluster-admin binding for admins')

    # (6) the deny-list is required: unset it and the chart refuses to render (it never renders an unfiltered role).
    if repo == ar.REPO:
        for label, extra in (('no denied groups', ['adminReadDenyGroups=null']),
                             ('secrets not denied', ['adminReadDenyCoreResources={}']),):
            if render_fails(['adminGroupReadAccess=true'] + extra) is None:
                fails.append(f'with {label} the chart must refuse to render')

    # Controls: every mutation must be caught, or the guard above proves nothing.
    if not found:
        def mut(fn):
            d = copy.deepcopy(on)
            fn(d)
            return check(d, NAME)

        def get(d, kind, nm=NAME):
            return next(x for x in d if x['kind'] == kind and x['metadata']['name'] == nm)

        def pol_rule(d):
            return get(d, 'ClusterPolicy')['spec']['rules'][0]

        def patch(d):
            return pol_rule(d)['mutate']['patchStrategicMerge']['rules']

        def ctx(d, n):
            return next(c for c in pol_rule(d)['context'] if c['name'] == n)['apiCall']

        controls = {
            'seed the role with the old */* rule': lambda d: get(d, 'ClusterRole').update(
                rules=[{'apiGroups': ['*'], 'resources': ['*'], 'verbs': READ}]),
            'seed the role with an empty rules list': lambda d: get(d, 'ClusterRole').update(rules=[]),
            'add a write verb (delete) to the core rule': lambda d: patch(d)[0]['verbs'].append('delete'),
            'add a write verb (create) to the group rule': lambda d: patch(d)[1]['verbs'].append('create'),
            'drop the watch verb': lambda d: patch(d)[0]['verbs'].remove('watch'),
            'hand-list core resources including secrets': lambda d: patch(d)[0].update(resources=['pods', 'secrets']),
            'hand-list the groups': lambda d: patch(d)[1].update(apiGroups=['apps']),
            'wildcard group in the group rule': lambda d: patch(d)[1].update(apiGroups=['*']),
            'add a third rule': lambda d: patch(d).append({'apiGroups': [''], 'resources': ['pods'], 'verbs': ['patch']}),
            'add nonResourceURLs': lambda d: patch(d)[0].update(nonResourceURLs=['/metrics']),
            'let core secrets through the query': lambda d: ctx(d, 'coreResources').update(
                jmesPath=ctx(d, 'coreResources')['jmesPath'].replace('"secrets"', '"x"')),
            'let subresources through the query': lambda d: ctx(d, 'coreResources').update(
                jmesPath=ctx(d, 'coreResources')['jmesPath'].replace("!contains(name, '/') && ", '')),
            'let a denied group through the query': lambda d: ctx(d, 'servedGroups').update(
                jmesPath=ctx(d, 'servedGroups')['jmesPath'].replace('"k8s.keycloak.org",', '')),
            'let another denied group through the query': lambda d: ctx(d, 'servedGroups').update(
                jmesPath=ctx(d, 'servedGroups')['jmesPath'].replace(',"oauth.authn.krateo.io"', '')),
            'deny a group that must stay readable': lambda d: ctx(d, 'servedGroups').update(
                jmesPath=ctx(d, 'servedGroups')['jmesPath'].replace('"k8s.keycloak.org"', '"k8s.keycloak.org","external-secrets.io"')),
            'drop the CRD trigger': lambda d: pol_rule(d)['match']['any'].pop(0),
            'drop the APIService trigger': lambda d: pol_rule(d)['match']['any'].pop(1),
            'drop the DELETE operation': lambda d: pol_rule(d)['match']['any'][0]['resources']['operations'].remove('DELETE'),
            'trigger on every Namespace too': lambda d: pol_rule(d)['match']['any'].append(
                {'resources': {'kinds': ['Namespace'], 'operations': ['CREATE', 'UPDATE', 'DELETE']}}),
            'no re-run on policy update': lambda d: pol_rule(d)['mutate'].update(mutateExistingOnPolicyUpdate=False),
            'target another ClusterRole': lambda d: pol_rule(d)['mutate']['targets'][0].update(name='cluster-admin'),
            'failurePolicy Fail': lambda d: get(d, 'ClusterPolicy')['spec'].update(failurePolicy='Fail'),
            'Kyverno may write every clusterrole': lambda d: get(d, 'ClusterRole', NAME + '-kyverno')['rules'][2].pop('resourceNames'),
            'Kyverno may delete the role': lambda d: get(d, 'ClusterRole', NAME + '-kyverno')['rules'][2]['verbs'].append('delete'),
            'Kyverno may write secrets': lambda d: get(d, 'ClusterRole', NAME + '-kyverno')['rules'].append(
                {'apiGroups': [''], 'resources': ['secrets'], 'verbs': ['update']}),
            'Kyverno loses the CRD read': lambda d: get(d, 'ClusterRole', NAME + '-kyverno')['rules'].pop(0),
            'Kyverno not aggregated': lambda d: get(d, 'ClusterRole', NAME + '-kyverno')['metadata']['labels'].clear(),
            'change the subject to another group': lambda d: get(d, 'ClusterRoleBinding')['subjects'][0].update(name='devs'),
            'change the subject to a user': lambda d: get(d, 'ClusterRoleBinding')['subjects'][0].update(kind='User'),
            'add a subject': lambda d: get(d, 'ClusterRoleBinding')['subjects'].append(
                {'kind': 'Group', 'name': 'system:authenticated', 'apiGroup': 'rbac.authorization.k8s.io'}),
            'point the binding at another role': lambda d: get(d, 'ClusterRoleBinding')['roleRef'].update(name='cluster-admin'),
            'drop the policy': lambda d: d.remove(get(d, 'ClusterPolicy')),
        }
        for label, fn in controls.items():
            if not mut(fn):
                fails.append(f'CONTROL FAILED: the guard did not notice: {label}')
        print(f'controls: {len(controls) - sum(1 for x in fails if x.startswith("CONTROL FAILED"))}/{len(controls)} mutations caught')

    for x in fails:
        print('  ' + x)
    print(f'test-admins-read: {len(fails)} finding(s)')
    return len(fails)


if __name__ == '__main__':
    sys.exit(1 if main() else 0)
