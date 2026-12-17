#!/usr/bin/env python3
"""test-admins-read — the `admins` group reads everything the cluster serves EXCEPT credentials, read-only.

The platform owner decided 2026-12-14 (reversing 2026-12-11) that admins read every served resource but credentials.
RBAC has no deny rule, so the rules are computed from API discovery by a Kyverno ClusterPolicy (mutateExisting on a
ClusterRole the chart seeds WITHOUT rules) and kept current as CRDs and APIServices change. `adminGroupReadAccess`
renders it for a platform that runs with enableAdminUser off. This guard checks what the chart RENDERS and runs the
policy's own discovery queries (the jmesPath of its two apiCalls) over a fixture of discovery documents:

  1. the seeded ClusterRole has NO `rules` key (the policy owns it; helm's three-way merge never resets it);
  2. the rules the policy writes are exactly two, both get/list/watch: core `""` resources = the policy's
     `coreResources`, every other group = one rule per version of `servedGroupVersions`; no write verb ever, no `*`
     apiGroup, no literal resource or group list in the patch (nothing hand-listed);
  3. the discovery queries, run on the fixture, drop core `secrets`, every subresource (of core and of each group: a GET-able VM console), every denied group (the five
     credential groups the owner named), and keep pods, configmaps, ExternalSecret's group, a CRD group that appears
     later, and the basic authn group (it holds a passwordRef, a REFERENCE, not the password);
  3b. the whole computation, run on a served API (DISCOVERY): EVERY kind of a group is covered although each kind is
     served at its own version and discovery prefers a version that holds only one of them (composition.krateo.io: every
     blueprint has its own version), and nothing of the deny-list is;
  4. two rules compute the same role from one shared helper and differ only in their trigger: the CRD-events rule
     matches every CRD (no `operations`: a policy-change re-run evaluates the match with none) except the policy's own
     CRD and NEVER re-runs on a policy change; the policy-change rule matches exactly ONE CRD (clusterpolicies.kyverno.io)
     and is the only one that re-runs, so a policy change queues one request, not one per CRD; webhookConfiguration.
     matchConditions drops a CRD write that changes nothing before Kyverno is called and lets a policy-change re-run
     through; nothing else triggers (an APIService trigger would be inert: Kyverno's default resourceFilters exclude
     APIService); one ClusterRole is the target; a CRD write is never blocked (failurePolicy Ignore);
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
import re
import sys

import jmespath
import yaml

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
APIS = {'kind': 'APIGroupList', 'groups': [
    {'name': g, 'preferredVersion': {'groupVersion': g + '/v1', 'version': 'v1'},
     'versions': [{'groupVersion': g + '/v1', 'version': 'v1'}]} for g in DENIED_GROUPS + KEPT_GROUPS]}
# /apis/<group>/<version>: a CRD group's resources, a subresource that a GET reaches (a VM console), one nobody can read.
GROUP_RES = {'kind': 'APIResourceList', 'groupVersion': 'late.example.com/v1', 'resources': [
    {'name': 'widgets', 'verbs': ['create', 'delete', 'get', 'list', 'patch', 'update', 'watch']},
    {'name': 'widgets/status', 'verbs': ['get', 'patch', 'update']},
    {'name': 'widgets/console', 'verbs': ['get']},
    {'name': 'approvals', 'verbs': ['create']},
]}
KEEP_GROUP_RES = ['widgets']

POLICY_CRD = 'clusterpolicies.kyverno.io'
# The apiserver evaluates it before it calls Kyverno; Kyverno evaluates it again on a policy-change re-run, where there is
# no operation and no old object. `!= 'UPDATE'` is what lets that re-run through (and a create).
MATCH_EXPR = "request.operation != 'UPDATE' || object.spec != oldObject.spec"

RW = ['create', 'delete', 'get', 'list', 'patch', 'update', 'watch']


def _res(*names):
    return [x for n in names for x in ({'name': n, 'verbs': RW}, {'name': n + '/status', 'verbs': ['get', 'patch', 'update']})]


# A served API: {group: (preferred version, {version: [resources]})}. composition.krateo.io is the case that matters: a
# group whose kinds each live at their own version, so the preferred one lists a single kind. kyverno.io serves one kind
# at two versions and another only at a version that is not preferred.
DISCOVERY = {
    'composition.krateo.io': ('v0-1-107', {'v0-1-107': _res('observabilities'), 'v1-8-304': _res('portals'),
                                           'v0-3-46': _res('installers'), 'v2-0-1': _res('vclusters', 'tenants')}),
    'kyverno.io': ('v2', {'v2': _res('policyexceptions'), 'v1': _res('clusterpolicies', 'policies'), 'v2beta1': _res('policyexceptions')}),
    'apps': ('v1', {'v1': _res('deployments')}),
    'k8s.keycloak.org': ('v2', {'v2': _res('keycloaks'), 'v1': _res('keycloakrealmimports')}),
    'oidc.authn.krateo.io': ('v1alpha1', {'v1alpha1': _res('oidcconfigs')}),
}


def computed(rule, fe):
    """The {(group, resource)} the policy's step 2 grants over DISCOVERY, run the way Kyverno runs it: the list, then per
    element the apiCall of its urlPath, the precondition (a non-empty list) and the group the patch names."""
    groups = {'kind': 'APIGroupList', 'groups': [
        {'name': g, 'preferredVersion': {'groupVersion': f'{g}/{p}', 'version': p},
         'versions': [{'groupVersion': f'{g}/{v}', 'version': v} for v in vs]} for g, (p, vs) in DISCOVERY.items()]}
    served = {f'/apis/{g}/{v}': {'kind': 'APIResourceList', 'groupVersion': f'{g}/{v}', 'resources': r}
              for g, (_, vs) in DISCOVERY.items() for v, r in vs.items()}
    call = next((c['apiCall'] for c in fe.get('context') or [] if c['name'] == 'groupResources'), {})
    out = set()
    for el in query(rule, fe.get('list'), groups) or []:
        def val(m, el=el):
            e = m.group(1)
            sp = re.fullmatch(r"split\(element\.(\w+), '/'\)\[0\]", e)
            if sp:
                return str(el.get(sp.group(1))).split('/')[0]
            return str(el.get(e[len('element.'):])) if e.startswith('element.') else m.group(0)
        url = re.sub(r'\{\{\s*(.*?)\s*\}\}', val, call.get('urlPath', ''))
        names = jmespath.search(call['jmesPath'], served[url]) if url in served else call.get('default')
        group = re.search(r'apiGroups: \["(.*?)"\]', fe.get('patchesJson6902', ''))
        if names and group:
            g = re.sub(r'\{\{\s*(.*?)\s*\}\}', val, group.group(1))
            out |= {(g, n) for n in names}
    return out


WANT_COMPUTED = {(g, r['name']) for g, (_, vs) in DISCOVERY.items() if g not in DENIED_GROUPS
                 for rs in vs.values() for r in rs if '/' not in r['name']}


def role_and_binding(docs, name):
    role = next((d for d in docs if d['kind'] == 'ClusterRole' and d['metadata']['name'] == name), None)
    bind = next((d for d in docs if d['kind'] == 'ClusterRoleBinding' and d['metadata']['name'] == name), None)
    return role, bind


def policy_of(docs, name):
    return next((d for d in docs if d['kind'] == 'ClusterPolicy' and d['metadata']['name'] == name), None)


def steps(fe):
    """The JSON6902 patch of a foreach step, with `{{ var }}` read as the string @@var@@."""
    try:
        txt = re.sub(r'"?\{\{\s*([^}]*?)\s*\}\}"?', lambda m: '"@@' + m.group(1) + '@@"', fe.get('patchesJson6902', ''))
        return yaml.safe_load(txt)
    except Exception as e:  # noqa: BLE001
        return f'unparseable: {e}'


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
    by = {r.get('name'): r for r in rules}
    if len(rules) != 2 or set(by) != {'admins-read-rules', 'admins-read-on-policy-change'}:
        return f + [f'the policy must have exactly two rules, admins-read-rules (CRD events) and admins-read-on-policy-change, got {[r.get("name") for r in rules]}']
    rule, rerun = by['admins-read-rules'], by['admins-read-on-policy-change']
    # (4) triggers, target, failure policy
    # (4a) CRD events: every CRD, except the one the second rule owns; NO re-run on a policy change (that would queue one
    #      request per CRD on the cluster, each computing the same role).
    trig = {}
    for a in (rule.get('match') or {}).get('any') or []:
        if a['resources'].get('names'):
            f.append(f'the CRD-events rule must match every CRD (no `names`), got {a["resources"]["names"]}')
        for k in a['resources'].get('kinds') or []:
            trig[k] = set(a['resources'].get('operations') or [])
    if trig.get('CustomResourceDefinition') != set():
        f.append(f'the policy must fire on CustomResourceDefinition with NO `operations` (a re-run on policy change evaluates the match with none, and would skip it), got {trig.get("CustomResourceDefinition")}')
    if set(trig) - {'CustomResourceDefinition'}:
        f.append(f'the policy fires on more than CRD events (an APIService trigger is inert under Kyverno\'s default resourceFilters): {sorted(trig)}')
    mu = rule.get('mutate') or {}
    if mu.get('mutateExistingOnPolicyUpdate') is not False:
        f.append(f'the CRD-events rule must set mutateExistingOnPolicyUpdate: false (a re-run on policy change would queue one request for every CRD), got {mu.get("mutateExistingOnPolicyUpdate")}')
    excl = [n for a in (rule.get('exclude') or {}).get('any') or [] for n in a['resources'].get('names') or []]
    if excl != [POLICY_CRD]:
        f.append(f'the CRD-events rule must exclude only {POLICY_CRD} (the second rule owns it, so one change queues once), got {excl}')
    # (4b) policy changes: exactly ONE rule re-runs, and it matches exactly ONE CRD (one request per policy change).
    rtrig = [(k, tuple(a['resources'].get('names') or []), tuple(a['resources'].get('operations') or []))
             for a in (rerun.get('match') or {}).get('any') or [] for k in a['resources'].get('kinds') or []]
    if rtrig != [('CustomResourceDefinition', (POLICY_CRD,), ())]:
        f.append(f'the policy-change rule must match exactly CustomResourceDefinition {POLICY_CRD} with no `operations`, got {rtrig}')
    rmu = rerun.get('mutate') or {}
    if rmu.get('mutateExistingOnPolicyUpdate') is not True:
        f.append('the policy-change rule must set mutateExistingOnPolicyUpdate: true (a deny-list change re-runs the policy)')
    if [r['name'] for r in rules if (r.get('mutate') or {}).get('mutateExistingOnPolicyUpdate') is True] != ['admins-read-on-policy-change']:
        f.append('exactly one rule may re-run on a policy change')
    if (rerun.get('match') or {}).get('all') or (rule.get('match') or {}).get('all') or (rerun.get('exclude') or {}):
        f.append('the rules\' match may only be `any`, and the policy-change rule has no exclude')
    # (4c) the two rules compute the same thing: everything but the trigger is identical (one shared helper).
    same = lambda r: {k: v for k, v in r.items() if k not in ('name', 'match', 'exclude')}  # noqa: E731
    a, b = copy.deepcopy(same(rule)), copy.deepcopy(same(rerun))
    a['mutate'].pop('mutateExistingOnPolicyUpdate', None)
    b['mutate'].pop('mutateExistingOnPolicyUpdate', None)
    if a != b:
        f.append('the two rules must compute the same role: context, targets and foreach must be identical')
    # (4d) the apiserver drops a CRD write that changes nothing before Kyverno is called (webhook matchConditions); a
    #      policy-change re-run, which has no operation and no old object, must still pass it.
    mc = (spec.get('webhookConfiguration') or {}).get('matchConditions') or []
    if [c.get('expression') for c in mc] != [MATCH_EXPR]:
        f.append(f'webhookConfiguration.matchConditions must be exactly one condition, `{MATCH_EXPR}` (created, or spec changed; passes with no operation), got {[c.get("expression") for c in mc]}')
    tg = [(t.get('kind'), t.get('name')) for t in mu.get('targets') or []]
    if tg != [('ClusterRole', name)]:
        f.append(f'the policy must target only ClusterRole {name}, got {tg}')
    if spec.get('failurePolicy') != 'Ignore':
        f.append(f'failurePolicy must be Ignore (a Kyverno outage must not block a CRD write), got {spec.get("failurePolicy")}')
    # (2) the rules the policy writes: step 1 replaces `rules` with the core rule, step 2 appends one rule per group
    fe = mu.get('foreach') or []
    if len(fe) != 2 or any(k in mu for k in ('patchStrategicMerge', 'patchesJson6902')):
        return f + [f'the policy must write its rules through exactly two foreach steps and no other patch, got {len(fe)}']
    p1, p2 = steps(fe[0]), steps(fe[1])
    written = []
    if p1 is None or len(p1) != 1 or p1[0].get('op') != 'add' or p1[0].get('path') != '/rules' or len(p1[0].get('value') or []) != 1:
        f.append(f'step 1 must be one `add /rules` of exactly the core rule, got {p1}')
    else:
        core = p1[0]['value'][0]
        written.append(core)
        if core.get('apiGroups') != [''] or core.get('resources') != '@@coreResources@@':
            f.append(f'the core rule must be apiGroups [""] with resources {{{{ coreResources }}}}, got {core}')
    if fe[0].get('list') != '`[1]`':
        f.append(f'step 1 must run once (list `[1]`), got {fe[0].get("list")}')
    if p2 is None or len(p2) != 1 or p2[0].get('op') != 'add' or p2[0].get('path') != '/rules/-':
        f.append(f'step 2 must be one `add /rules/-`, got {p2}')
    else:
        grp = p2[0]['value']
        written.append(grp)
        if grp.get('apiGroups') != ["@@split(element.groupVersion, '/')[0]@@"] or grp.get('resources') != '@@groupResources@@':
            f.append(f'the group rule must name the group of element.groupVersion with resources {{{{ groupResources }}}}, got {grp}')
    if fe[1].get('list') != 'servedGroupVersions':
        f.append(f'step 2 must iterate servedGroupVersions, got {fe[1].get("list")}')
    for r in written:
        bad = WRITE & set(r.get('verbs', []))
        if bad:
            f.append(f'the policy writes verb(s) {sorted(bad)} on {r.get("resources")}')
        if r.get('verbs') != READ:
            f.append(f'every rule must be exactly {READ}, got {r.get("verbs")}')
        if r.get('resourceNames') or r.get('nonResourceURLs'):
            f.append(f'rule has resourceNames or nonResourceURLs: {r}')
    if 'secrets' in json.dumps(fe) or '"*"' in json.dumps(fe) or "'*'" in json.dumps(fe):
        f.append('the policy patch names secrets or a wildcard literally (nothing may be hand-listed)')
    # (3) the discovery queries, run on the fixture
    core_out = query(rule, 'coreResources', API_V1)
    if core_out != KEEP_CORE:
        f.append(f'coreResources over the fixture must be {KEEP_CORE} (no secrets, no subresource, none without get/list), got {core_out}')
    groups_out = query(rule, 'servedGroupVersions', APIS)
    want_groups = [{'groupVersion': g + '/v1'} for g in sorted(KEPT_GROUPS)]
    if groups_out != want_groups:
        f.append(f'servedGroupVersions over the fixture must be {want_groups} (no denied credential group), got {groups_out}')
    gctx = next((c['apiCall'] for c in fe[1].get('context') or [] if c['name'] == 'groupResources'), None)
    if gctx is None or gctx.get('urlPath') != '/apis/{{ element.groupVersion }}':
        f.append(f'step 2 must read each group version at /apis/<group>/<version>, got {gctx}')
    else:
        gout = jmespath.search(gctx['jmesPath'], GROUP_RES)
        if gout != KEEP_GROUP_RES:
            f.append(f'a group\'s resources over the fixture must be {KEEP_GROUP_RES} (no subresource, nothing unreadable), got {gout}')
        if gctx.get('default') != []:
            f.append(f'a group that cannot be read must contribute nothing (default []), got {gctx.get("default")}')
        # (3b) the whole computation over a served API
        got = computed(rule, fe[1])
        if WANT_COMPUTED - got:
            f.append(f'kinds the cluster serves that the role would not cover: {sorted(WANT_COMPUTED - got)}')
        if got - WANT_COMPUTED:
            f.append(f'kinds the role would cover that it must not: {sorted(got - WANT_COMPUTED)}')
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
        for need in (('apiextensions.k8s.io', 'customresourcedefinitions'), ('rbac.authorization.k8s.io', 'clusterroles')):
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

        def pol_rule(d, i=0):
            return get(d, 'ClusterPolicy')['spec']['rules'][i]

        def fe(d, i):
            return pol_rule(d)['mutate']['foreach'][i]

        def sub(i, old, new):
            def fn(d):
                s = fe(d, i)['patchesJson6902']
                assert old in s, f'mutation target {old!r} not in step {i}'
                fe(d, i)['patchesJson6902'] = s.replace(old, new)
            return fn

        def ctx(d, n):
            return next(c for c in pol_rule(d)['context'] if c['name'] == n)['apiCall']

        def gctx(d):
            return fe(d, 1)['context'][0]['apiCall']

        controls = {
            'seed the role with the old */* rule': lambda d: get(d, 'ClusterRole').update(
                rules=[{'apiGroups': ['*'], 'resources': ['*'], 'verbs': READ}]),
            'seed the role with an empty rules list': lambda d: get(d, 'ClusterRole').update(rules=[]),
            'add a write verb (delete) to the core rule': sub(0, '[get, list, watch]', '[get, list, watch, delete]'),
            'add a write verb (create) to the group rule': sub(1, '[get, list, watch]', '[get, list, watch, create]'),
            'drop the watch verb': sub(1, '[get, list, watch]', '[get, list]'),
            'hand-list core resources including secrets': sub(0, '{{ coreResources }}', '[pods, secrets]'),
            'hand-list a wildcard of resources in a group': sub(1, '{{ groupResources }}', '["*"]'),
            'wildcard group in the group rule': sub(1, '''["{{ split(element.groupVersion, '/')[0] }}"]''', '["*"]'),
            'append to nothing: replace the rules with each group': sub(1, '/rules/-', '/rules'),
            'step 1 appends: stale rules survive': sub(0, 'path: /rules', 'path: /rules/-'),
            'add nonResourceURLs to the core rule': sub(0, 'verbs: [get, list, watch]', 'verbs: [get, list, watch]\n    nonResourceURLs: ["/metrics"]'),
            'let core secrets through the query': lambda d: ctx(d, 'coreResources').update(
                jmesPath=ctx(d, 'coreResources')['jmesPath'].replace('"secrets"', '"x"')),
            'let subresources through the core query': lambda d: ctx(d, 'coreResources').update(
                jmesPath=ctx(d, 'coreResources')['jmesPath'].replace("!contains(name, '/') && ", '')),
            'let subresources through the group query (a VM console)': lambda d: gctx(d).update(
                jmesPath=gctx(d)['jmesPath'].replace("!contains(name, '/') && ", '')),
            'a group query that returns every name, readable or not': lambda d: gctx(d).update(
                jmesPath="resources[?!contains(name, '/')].name | sort(@)"),
            'a group that cannot be read breaks the whole run': lambda d: gctx(d).pop('default'),
            'read only the version each group prefers (kinds served at another version disappear)':
                lambda d: ctx(d, 'servedGroupVersions').update(jmesPath=ctx(d, 'servedGroupVersions')['jmesPath'].replace(
                    'versions[].{groupVersion: groupVersion}', '{groupVersion: preferredVersion.groupVersion}')),
            'read only the first version of each group':
                lambda d: ctx(d, 'servedGroupVersions').update(jmesPath=ctx(d, 'servedGroupVersions')['jmesPath'].replace(
                    'versions[].{', 'versions[:1].{').replace('} | sort_by', '}[] | sort_by')),
            'let a denied group through the query': lambda d: ctx(d, 'servedGroupVersions').update(
                jmesPath=ctx(d, 'servedGroupVersions')['jmesPath'].replace('"k8s.keycloak.org",', '')),
            'let another denied group through the query': lambda d: ctx(d, 'servedGroupVersions').update(
                jmesPath=ctx(d, 'servedGroupVersions')['jmesPath'].replace(',"oauth.authn.krateo.io"', '')),
            'deny a group that must stay readable': lambda d: ctx(d, 'servedGroupVersions').update(
                jmesPath=ctx(d, 'servedGroupVersions')['jmesPath'].replace('"k8s.keycloak.org"', '"k8s.keycloak.org","external-secrets.io"')),
            'drop the CRD trigger': lambda d: pol_rule(d)['match']['any'].pop(0),
            'drop the CRD trigger of the policy-change rule': lambda d: pol_rule(d, 1)['match']['any'].pop(0),
            'add an inert APIService trigger': lambda d: pol_rule(d)['match']['any'].append(
                {'resources': {'kinds': ['APIService']}}),
            'pin the trigger to operations (skipped on a policy-change re-run)': lambda d: pol_rule(d)['match']['any'][0]['resources'].update(operations=['CREATE', 'UPDATE']),
            'trigger on every Namespace too': lambda d: pol_rule(d)['match']['any'].append(
                {'resources': {'kinds': ['Namespace']}}),
            'no re-run on policy update': lambda d: pol_rule(d, 1)['mutate'].update(mutateExistingOnPolicyUpdate=False),
            'the CRD-events rule re-runs on a policy change too (one request per CRD)': lambda d: pol_rule(d)['mutate'].update(mutateExistingOnPolicyUpdate=True),
            'the CRD-events rule leaves the flag unset': lambda d: pol_rule(d)['mutate'].pop('mutateExistingOnPolicyUpdate'),
            'the policy-change rule matches every CRD': lambda d: pol_rule(d, 1)['match']['any'][0]['resources'].pop('names'),
            'the policy-change rule matches two CRDs': lambda d: pol_rule(d, 1)['match']['any'][0]['resources']['names'].append('gateways.gateway.networking.k8s.io'),
            'the policy-change rule matches a CRD by wildcard': lambda d: pol_rule(d, 1)['match']['any'][0]['resources'].update(names=['*.kyverno.io']),
            'the policy-change rule names operations': lambda d: pol_rule(d, 1)['match']['any'][0]['resources'].update(operations=['CREATE']),
            'a third rule re-runs on a policy change': lambda d: get(d, 'ClusterPolicy')['spec']['rules'].append(copy.deepcopy(pol_rule(d, 1))),
            'the CRD-events rule matches only one CRD': lambda d: pol_rule(d)['match']['any'][0]['resources'].update(names=['x.example.com']),
            'the CRD-events rule does not exclude the policy CRD (queues twice)': lambda d: pol_rule(d).pop('exclude'),
            'the CRD-events rule excludes another CRD': lambda d: pol_rule(d)['exclude']['any'][0]['resources'].update(names=['x.example.com']),
            'the second rule computes something else (drift)': lambda d: pol_rule(d, 1)['mutate']['foreach'][1].update(list='coreResources'),
            'the second rule targets another role': lambda d: pol_rule(d, 1)['mutate']['targets'][0].update(name='cluster-admin'),
            'the second rule drops a context entry': lambda d: pol_rule(d, 1)['context'].pop(0),
            'no matchConditions (an unchanged CRD write queues a request)': lambda d: get(d, 'ClusterPolicy')['spec'].pop('webhookConfiguration'),
            'matchConditions empty': lambda d: get(d, 'ClusterPolicy')['spec']['webhookConfiguration'].update(matchConditions=[]),
            'matchConditions that also drops a policy-change re-run (needs an UPDATE)': lambda d: get(d, 'ClusterPolicy')['spec']['webhookConfiguration']['matchConditions'][0].update(
                expression="request.operation == 'UPDATE' && object.spec != oldObject.spec"),
            'matchConditions that ignores a spec change': lambda d: get(d, 'ClusterPolicy')['spec']['webhookConfiguration']['matchConditions'][0].update(
                expression="request.operation != 'UPDATE'"),
            'matchConditions that compares the whole object (every status write passes)': lambda d: get(d, 'ClusterPolicy')['spec']['webhookConfiguration']['matchConditions'][0].update(
                expression="request.operation != 'UPDATE' || object != oldObject"),
            'a second matchCondition': lambda d: get(d, 'ClusterPolicy')['spec']['webhookConfiguration']['matchConditions'].append(
                {'name': 'x', 'expression': 'true'}),
            'target another ClusterRole': lambda d: pol_rule(d)['mutate']['targets'][0].update(name='cluster-admin'),
            'failurePolicy Fail': lambda d: get(d, 'ClusterPolicy')['spec'].update(failurePolicy='Fail'),
            'Kyverno may write every clusterrole': lambda d: get(d, 'ClusterRole', NAME + '-kyverno')['rules'][2].pop('resourceNames'),
            'Kyverno may delete the role': lambda d: get(d, 'ClusterRole', NAME + '-kyverno')['rules'][2]['verbs'].append('delete'),
            'Kyverno may write secrets': lambda d: get(d, 'ClusterRole', NAME + '-kyverno')['rules'].append(
                {'apiGroups': [''], 'resources': ['secrets'], 'verbs': ['update']}),
            'Kyverno loses the ClusterRole read (cannot find its target)': lambda d: get(d, 'ClusterRole', NAME + '-kyverno')['rules'].pop(1),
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
