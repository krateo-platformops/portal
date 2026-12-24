#!/usr/bin/env python3
"""test-admins-read — the `admins` group reads everything the cluster serves EXCEPT credentials, read-only.

Rebuilt 2026-12-20 as an AGGREGATED role (the legacy Kyverno ClusterPolicy that rebuilt one ClusterRole from API discovery on
every CRD event queued 200+ UpdateRequests on that one object and starved every other Kyverno background policy). Now:

  * ClusterRole `<r>-admins-read` has an aggregationRule and NO rules; Kubernetes fills it from every ClusterRole labelled
    portal.krateo.io/aggregate-to-admins-read=<release> whose portal.krateo.io/admins-read-group label is NOT the hash of a
    denied group (the selector is rendered from adminReadDenyGroups);
  * ClusterRole `<r>-admins-read-core`: the core resources minus adminReadDenyCoreResources (secrets), and apiregistration.k8s.io;
  * ClusterRole `<r>-admins-read-compositions`: composition.krateo.io, the group the pages read compositions from; labelled with the
    group hash like a generated role (the deny-list applies), named outside `<r>-admins-read-api-*` (the names the policy writes);
  * a policies.kyverno.io/v1 GeneratingPolicy creates one ClusterRole per APIService (CREATE and UPDATE, synchronized).

This guard checks what the chart RENDERS and then SIMULATES the cluster with the render: Kubernetes' label-selector semantics
and aggregation, a generated role per APIService the way the policy's template writes it, over a fixture of groups:

  1. the aggregated role has the aggregationRule, no `rules`, one selector (release label In, group label NotIn the
     denied groups' hashes); the hash Helm renders is the one the policy computes (first 32 hex of sha256), whatever the
     length of the group name (a label value holds 63 characters; a group name is not bound by that);
  2. the core role: exactly the pinned core list minus the deny list; never secrets; get/list/watch;
     (with --kubeconfig: the pinned list is compared with `kubectl api-resources --api-group=''` of that cluster);
  3. the GeneratingPolicy: trigger APIService, operations exactly [CREATE, UPDATE] (a write of the APIService re-evaluates its
     role; its status is a subresource and is not matched), its name (a rename leaves the generated roles without an owner), synchronize on, the generated role named after the trigger (one APIService, one role), apiGroups = the
     trigger's group, get/list/watch only, labelled for the aggregation with the group hash, the core APIService (which
     has no spec.group) skipped without an evaluation error;
  4. simulation: a denied group is never readable (also one whose name is far longer than 63 characters), secrets never,
     a group that appears later is readable through its generated role, a role whose APIService is gone is not
     (its role goes with it), a role without the aggregate label is not aggregated;
  5. Kyverno's grants: read APIServices; write ClusterRoles (the only write verbs, on clusterroles only); no secrets;
  6. the ClusterRoleBinding targets only Group `admins`; deny-list unset or without `secrets`: the chart refuses to render;
  7. flag off: nothing renders; enableAdminUser on, flag off: the cluster-admin binding is unchanged.

Then it proves the checks can fail: each in-memory mutation of the render must produce a finding. A guard that has never
been seen to fail is a guard that might not look. --repo <checkout of main> shows it fail on the old design.

Needs PyYAML. Usage: test-admins-read.py [--repo DIR] [--kubeconfig FILE [--context CTX]]
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--repo', '--kubeconfig', '--context'))
import copy
import hashlib
import subprocess
import sys

import yaml

import _admin_reads as ar

ADMINS_GROUP = 'admins'
REL = 'x'
NAME = f'{REL}-admins-read'
COMP_GROUP = 'composition.krateo.io'


def reader(name):
    """The read-only ClusterRole for Kyverno's admission and reports controllers (the APIService trigger)."""
    return name.removesuffix('-admins-read') + '-kyverno-apiservice-reader'


def writer(name):
    """The ClusterRole that lets Kyverno's background controller write the generated roles (named for what it is, not as a right of the administrators)."""
    return name.removesuffix('-admins-read') + '-kyverno-background-role-writer'
AGG = 'portal.krateo.io/aggregate-to-admins-read'
GL = 'portal.krateo.io/admins-read-group'
READ = ['get', 'list', 'watch']
DENIED_GROUPS = ['generators.external-secrets.io', 'k8s.keycloak.org', 'oidc.authn.krateo.io', 'ldap.authn.krateo.io',
                 'oauth.authn.krateo.io']
# A denied group (set as an adminReadDenyGroups value in `on`) whose name is far longer than a label value (63): it must be excluded all the same.
LONG_GROUP = 'very-long-credential-group-name.' + 'x' * 60 + '.configuration.credentials.example.com'
# The core group's get/list resources, no subresource (kubectl api-resources --api-group='' --verbs=get,list).
CORE = ['componentstatuses', 'configmaps', 'endpoints', 'events', 'limitranges', 'namespaces', 'nodes',
        'persistentvolumeclaims', 'persistentvolumes', 'pods', 'podtemplates', 'replicationcontrollers',
        'resourcequotas', 'secrets', 'serviceaccounts', 'services']
STATIC_RULES = [{'apiGroups': [''], 'resources': [r for r in CORE if r != 'secrets'], 'verbs': READ},
                {'apiGroups': ['metrics.k8s.io'], 'resources': ['nodes', 'pods'], 'verbs': READ},
                {'apiGroups': ['apiregistration.k8s.io'], 'resources': ['*'], 'verbs': READ}]
# APIService groups of a cluster: built-in, CRD, aggregated; the denied ones among them.
SERVED = ['apps', 'batch', 'rbac.authorization.k8s.io', 'apiextensions.k8s.io', 'composition.krateo.io', 'external-secrets.io',
          'basic.authn.krateo.io'] + DENIED_GROUPS + [LONG_GROUP]
# Service-backed APIServices (extension apiservers): one listed in values (metrics.k8s.io: nodes, pods), one not.
SERVICE_BACKED = ['metrics.k8s.io', 'subresources.unlisted.example.com']
SKIP_EXPR = 'has(object.spec.group) && object.spec.group != ""'
LOCAL_EXPR = '!has(object.spec.service)'
HASH_EXPR = 'hash.sha256(object.spec.group).substring(0, 32)'
REPO = ar.REPO


def h(group):
    return hashlib.sha256(group.encode()).hexdigest()[:32]


def get(docs, kind, name=None):
    return next((d for d in docs if d['kind'] == kind and (name is None or d['metadata']['name'] == name)), None)


# ---- a model of the cluster: label selectors, aggregation, and the policy's generation --------------------------------
def selects(selector, labels):
    for e in selector.get('matchExpressions') or []:
        has, val = e['key'] in labels, labels.get(e['key'])
        op, vals = e['operator'], e.get('values') or []
        if (op == 'In' and not (has and val in vals)) or (op == 'NotIn' and has and val in vals) \
                or (op == 'Exists' and not has) or (op == 'DoesNotExist' and has):
            return False
    return all(labels.get(k) == v for k, v in (selector.get('matchLabels') or {}).items())


def generated(pol, apiservice):
    """The ClusterRole the policy's template writes for an APIService {'name', 'group'} (group None: the core's `v1.`, which has
    no spec.group); None when a matchCondition skips it."""
    spec = pol['spec']
    conds = {c['expression'] for c in spec.get('matchConditions') or []}
    if SKIP_EXPR in conds and not apiservice['group']:
        return None
    if LOCAL_EXPR in conds and apiservice.get('service'):
        return None
    tv = spec['generate'][0]['template']['value']
    expr = {v['name']: v['expression'] for v in spec.get('variables') or []}
    grp = apiservice['group'] or ''
    sub = {'object.metadata.name': apiservice['name'], 'object.spec.group': grp,
           'variables.groupHash': h(grp) if expr.get('groupHash') == HASH_EXPR else 'unknown'}
    for k, v in sub.items():
        tv = tv.replace('((' + k + '))', v)
    return yaml.safe_load(tv)


def readable(cluster_roles, agg_role):
    """{(group, resource, verb)} granted by the aggregated role: the union of the rules of the roles its selectors pick."""
    out = set()
    for cr in cluster_roles:
        if any(selects(s, cr['metadata'].get('labels') or {}) for s in (agg_role.get('aggregationRule') or {}).get('clusterRoleSelectors') or []):
            for r in cr.get('rules') or []:
                for g in r['apiGroups']:
                    for res in r['resources']:
                        for v in r['verbs']:
                            out.add((g, res, v))
    return out


def can(grants, group, resource, verb='get'):
    return (group, resource, verb) in grants or (group, '*', verb) in grants


def simulate(docs, name, f):
    agg, core, pol = get(docs, 'ClusterRole', name), get(docs, 'ClusterRole', name + '-core'), get(docs, 'GeneratingPolicy', name)
    if not (agg and core and pol):
        return
    # The cluster: the rendered static role + the role the policy generates for each APIService + roles that are not ours.
    apiservices = [{'name': 'v1.' + g, 'group': g} for g in SERVED] + [{'name': 'v1.', 'group': None}] + \
        [{'name': 'v1.' + g, 'group': g, 'service': True} for g in SERVICE_BACKED]
    roles = [core] + [r for r in (generated(pol, a) for a in apiservices) if r] + [
        {'metadata': {'name': 'other', 'labels': {}}, 'rules': [{'apiGroups': ['unlabelled.example.com'], 'resources': ['*'], 'verbs': READ}]},
        {'metadata': {'name': 'other-release', 'labels': {AGG: 'someone-else'}}, 'rules': [{'apiGroups': ['elsewhere.example.com'], 'resources': ['*'], 'verbs': READ}]}]
    comp = get(docs, 'ClusterRole', name + '-compositions')
    # compositions are readable from the chart's own role alone, before the policy has written anything; not when the group is denied
    if comp is None or not can(readable([core, comp], agg), COMP_GROUP, 'widgets', 'list'):
        f.append(f'simulation: {COMP_GROUP} must be readable without any generated role')
    if can(readable([core], agg), COMP_GROUP, 'widgets', 'list'):
        f.append(f'simulation: {COMP_GROUP} is readable without its role, so this check proves nothing')
    roles += [comp] if comp else []
    grants = readable(roles, agg)
    for g in SERVED:
        denied = g in DENIED_GROUPS or g == LONG_GROUP
        if can(grants, g, 'anything', 'get') == denied:
            f.append(f'simulation: group {g[:50]} must be {"unreadable" if denied else "readable"}')
    if can(grants, '', 'secrets') or can(grants, '', 'secrets', 'list'):
        f.append('simulation: core secrets are readable')
    for r in ('pods', 'configmaps', 'nodes'):
        if not can(grants, '', r, 'list'):
            f.append(f'simulation: core {r} is not readable')
    # a service-backed APIService gets no generated role: the listed one reads exactly its resources, the unlisted one nothing
    for r in ('nodes', 'pods'):
        if not can(grants, 'metrics.k8s.io', r, 'list'):
            f.append(f'simulation: the listed aggregated API metrics.k8s.io must be readable for {r}')
    for r in ('nodes/proxy', 'pods/exec', 'anything'):
        if can(grants, 'metrics.k8s.io', r, 'get'):
            f.append(f'simulation: metrics.k8s.io must be readable for exactly nodes and pods, {r} is readable too')
    if can(grants, 'subresources.unlisted.example.com', 'console', 'get') or can(grants, 'subresources.unlisted.example.com', 'x', 'list'):
        f.append('simulation: a service-backed APIService that is not listed is readable')
    if not can(grants, 'apiregistration.k8s.io', 'apiservices', 'list'):
        f.append('simulation: apiregistration.k8s.io (no APIService object of its own) is not readable')
    for g in ('unlabelled.example.com', 'elsewhere.example.com'):
        if can(grants, g, 'x', 'get'):
            f.append(f'simulation: a role that is not this release\'s is aggregated ({g})')
    # a group that appears later: the policy generates its role, the aggregation picks it up
    new = generated(pol, {'name': 'v1.late.example.com', 'group': 'late.example.com'})
    if not can(readable(roles + [new], agg), 'late.example.com', 'widgets', 'list'):
        f.append('simulation: a group that appears later is not readable through its generated role')
    # its APIService is gone: its role goes with it (synchronize) and nothing else grants the group
    if can(readable(roles, agg), 'late.example.com', 'widgets', 'list'):
        f.append('simulation: a group whose APIService is gone is still readable')
    # a generated role without the aggregate label is not aggregated
    bare = copy.deepcopy(new)
    bare['metadata']['labels'].pop(AGG, None)
    if can(readable(roles + [bare], agg), 'late.example.com', 'widgets', 'list'):
        f.append('simulation: a role without the aggregate label is aggregated')
    if {v for (_, _, v) in grants} - set(READ):
        f.append(f'simulation: verbs beyond {READ}: {sorted({v for (_, _, v) in grants} - set(READ))}')
    names = [r['metadata']['name'] for r in roles if r['metadata']['name'].startswith(name + '-api-')]
    if len(names) != len(set(names)) or len(names) != len(SERVED):
        f.append(f'simulation: one role per LOCAL APIService expected, got {len(names)} names for {len(SERVED)} local APIServices')


def check(docs, name, cluster_core=None):
    f = []
    agg, core, bind = get(docs, 'ClusterRole', name), get(docs, 'ClusterRole', name + '-core'), get(docs, 'ClusterRoleBinding', name)
    pol, kyv, kread = get(docs, 'GeneratingPolicy', name), get(docs, 'ClusterRole', writer(name)), get(docs, 'ClusterRole', reader(name))
    if agg is None:
        return [f'no ClusterRole {name} rendered with adminGroupReadAccess=true']
    if get(docs, 'ClusterPolicy') is not None:
        f.append('a legacy kyverno.io/v1 ClusterPolicy is rendered (the policy must be policies.kyverno.io/v1)')
    # (1) the aggregated role
    if 'rules' in agg:
        f.append(f'ClusterRole {name} must have NO `rules` (the aggregation controller owns them), got {agg["rules"]}')
    sels = (agg.get('aggregationRule') or {}).get('clusterRoleSelectors') or []
    if len(sels) != 1 or sels[0].get('matchLabels'):
        f.append(f'the aggregationRule must have exactly one selector made of matchExpressions, got {sels}')
    else:
        ex = {e['key']: e for e in sels[0].get('matchExpressions') or []}
        if set(ex) != {AGG, GL}:
            f.append(f'the selector must test exactly {AGG} and {GL}, got {sorted(ex)}')
        else:
            if (ex[AGG]['operator'], ex[AGG].get('values')) != ('In', [REL]):
                f.append(f'{AGG} must be In [{REL}], got {ex[AGG]}')
            if ex[GL]['operator'] != 'NotIn' or sorted(ex[GL].get('values') or []) != sorted(h(g) for g in DENIED_GROUPS + [LONG_GROUP]):
                f.append(f'{GL} must be NotIn the first 32 hex of sha256 of each denied group, got {ex[GL]}')
    # (6) binding
    if bind is None:
        f.append(f'no ClusterRoleBinding {name} rendered')
    else:
        if [(s.get('kind'), s.get('name'), s.get('apiGroup')) for s in bind.get('subjects') or []] != \
                [('Group', ADMINS_GROUP, 'rbac.authorization.k8s.io')]:
            f.append(f'ClusterRoleBinding {name} must bind exactly Group {ADMINS_GROUP}, got {bind.get("subjects")}')
        if (bind['roleRef'].get('kind'), bind['roleRef'].get('name')) != ('ClusterRole', name):
            f.append(f'ClusterRoleBinding {name} must reference ClusterRole {name}, got {bind["roleRef"]}')
    # (2) the static role
    if core is None:
        f.append(f'no ClusterRole {name}-core rendered')
    else:
        lb = core['metadata'].get('labels') or {}
        if lb.get(AGG) != REL:
            f.append(f'{name}-core must carry {AGG}={REL}, or it is never aggregated')
        if GL in lb:
            f.append(f'{name}-core must not carry {GL}')
        if core.get('rules') != STATIC_RULES:
            f.append(f'{name}-core must be exactly {STATIC_RULES} (the core resources but secrets, then apiregistration.k8s.io); got {core.get("rules")}')
        if cluster_core is not None:
            missing = sorted(set(cluster_core) - set(CORE))
            if missing:
                f.append(f'core resources this cluster serves that the chart does not list (add them to the template and to CORE here): {missing}')
    # (2b) the static role of the compositions' group
    comp = get(docs, 'ClusterRole', name + '-compositions')
    if comp is None:
        f.append(f'no ClusterRole {name}-compositions rendered')
    else:
        if comp['metadata'].get('labels') != {AGG: REL, GL: h(COMP_GROUP)}:
            f.append(f'{name}-compositions must carry exactly {AGG}={REL} and {GL}=<hash of {COMP_GROUP}>, got {comp["metadata"].get("labels")}')
        if comp.get('rules') != [{'apiGroups': [COMP_GROUP], 'resources': ['*'], 'verbs': READ}]:
            f.append(f'{name}-compositions must be one rule: {COMP_GROUP}, resources ["*"], verbs {READ}; got {comp.get("rules")}')
        if comp['metadata']['name'].startswith(name + '-api-'):
            f.append('the static role must not have a name the policy writes')
    # (3) the GeneratingPolicy. Its name is pinned: Kyverno finds the roles it generated by it.
    if pol is None:
        return f + [f'no GeneratingPolicy {name} rendered: nothing generates the per-group roles']
    if not pol['apiVersion'].startswith('policies.kyverno.io/'):
        f.append(f'the policy must be policies.kyverno.io/v1, got {pol["apiVersion"]}')
    spec = pol['spec']
    rr = (spec.get('matchConstraints') or {}).get('resourceRules') or []
    if len(rr) != 1 or rr[0].get('resources') != ['apiservices'] or rr[0].get('apiGroups') != ['apiregistration.k8s.io']:
        f.append(f'the policy must match only apiservices of apiregistration.k8s.io, got {rr}')
    elif rr[0].get('operations') != ['CREATE', 'UPDATE']:
        f.append(f'the policy must match CREATE and UPDATE (a write of an APIService re-evaluates its role), got {rr[0].get("operations")}')
    ev = spec.get('evaluation') or {}
    if (ev.get('synchronize') or {}).get('enabled') is not True:
        f.append('synchronize must be enabled: a role goes when its APIService does')
    if (ev.get('generateExisting') or {}).get('enabled') is not True:
        f.append('generateExisting must be enabled: the APIServices that exist when the policy is installed need their roles')
    if (ev.get('orphanDownstreamOnPolicyDelete') or {}).get('enabled'):
        f.append('orphanDownstreamOnPolicyDelete must not be enabled: the roles go with the policy')
    if not any(c['expression'] == SKIP_EXPR for c in spec.get('matchConditions') or []):
        f.append(f'a matchCondition `{SKIP_EXPR}` must skip the core APIService (no spec.group: reading it is an evaluation error that Kyverno retries every second)')
    if not any(c['expression'] == LOCAL_EXPR for c in spec.get('matchConditions') or []):
        f.append(f'a matchCondition `{LOCAL_EXPR}` must skip service-backed APIServices (a GET on an extension apiserver\'s subresource can be an action)')
    if len(spec.get('generate') or []) != 1 or (spec['generate'][0].get('template') or {}).get('interpolate') != 'cel':
        f.append('the policy must have one CEL-interpolated template')
    else:
        role = generated(pol, {'name': 'v1.apps', 'group': 'apps'})
        if role is None or role.get('kind') != 'ClusterRole':
            f.append(f'the template must write a ClusterRole, got {role}')
        else:
            if role['metadata']['name'] != f'{name}-api-v1.apps':
                f.append(f'the generated role must be named after its APIService (one APIService, one role), got {role["metadata"]["name"]}')
            lb = role['metadata'].get('labels') or {}
            if lb.get(AGG) != REL or lb.get(GL) != h('apps'):
                f.append(f'the generated role must carry {AGG}={REL} and {GL}=<32 hex of sha256(group)>, got {lb}')
            if any(len(str(v)) > 63 for v in lb.values()):
                f.append(f'a label value is over 63 characters: {lb}')
            if (role['metadata'].get('annotations') or {}).get(GL) != 'apps':
                f.append('the generated role keeps the group name in an annotation')
            if role.get('rules') != [{'apiGroups': ['apps'], 'resources': ['*'], 'verbs': READ}]:
                f.append(f'the generated role must be one rule: apiGroups [the trigger group], resources ["*"], verbs {READ}; got {role.get("rules")}')
        if generated(pol, {'name': 'v1.', 'group': None}) is not None:
            f.append('the core APIService must be skipped: the static core role covers it')
    # (5) Kyverno's grants
    if kyv is None or kread is None:
        f.append(f'ClusterRoles {writer(name)} and {reader(name)} must be rendered (Kyverno\'s grants)')
    else:
        want_bg = {('apiregistration.k8s.io', 'apiservices'): {'get', 'list', 'watch'},
                   ('rbac.authorization.k8s.io', 'clusterroles'): {'get', 'list', 'watch', 'create', 'update', 'delete', 'escalate'}}
        got = {}
        for r in kyv.get('rules') or []:
            if r.get('resourceNames') or r.get('nonResourceURLs'):
                f.append(f'unexpected resourceNames / nonResourceURLs in {kyv["metadata"]["name"]}: {r}')
            for g in r['apiGroups']:
                for res in r['resources']:
                    got.setdefault((g, res), set()).update(r['verbs'])
        if got != want_bg:
            f.append(f'the background controller\'s grant must be exactly {want_bg}, got {got}')
        if (kyv['metadata'].get('labels') or {}).get('rbac.kyverno.io/aggregate-to-background-controller') != 'true':
            f.append(f'{kyv["metadata"]["name"]} must be aggregated into the background controller')
        kl = kread['metadata'].get('labels') or {}
        if kl.get('rbac.kyverno.io/aggregate-to-admission-controller') != 'true' or kl.get('rbac.kyverno.io/aggregate-to-reports-controller') != 'true':
            f.append(f'{kread["metadata"]["name"]} must be aggregated into the admission and reports controllers')
        if [(r['apiGroups'], r['resources'], r['verbs']) for r in kread.get('rules') or []] != [(['apiregistration.k8s.io'], ['apiservices'], READ)]:
            f.append(f'{kread["metadata"]["name"]} must only read apiservices, got {kread.get("rules")}')
    if get(docs, 'ClusterRole', name + '-kyverno') is not None:
        f.append(f'the old name {name}-kyverno is still rendered: it read like a right of the administrators')
    if get(docs, 'ClusterRole', name + '-kyverno-read') is not None:
        f.append(f'the old name {name}-kyverno-read is still rendered')
    for r_ in (kyv, kread):
        if r_ is not None and not (r_['metadata'].get('annotations') or {}).get('krateo.io/purpose'):
            f.append(f'{r_["metadata"]["name"]} carries no krateo.io/purpose sentence (what for, bound to nobody)')
    if any(d.get('kind') in ('ClusterRoleBinding', 'RoleBinding') and any(r.get('name') in (writer(name), reader(name)) for r in [d.get('roleRef') or {}]) for d in docs):
        f.append(f'{writer(name)} must be bound to nobody, only aggregated into the background controller')
    simulate(docs, name, f)
    return f


def render_fails(extra):
    try:
        ar.render('portal', REPO, extra)
        return False
    except SystemExit:
        return True


def main():
    global REPO
    argv = sys.argv[1:]
    if '--repo' in argv:
        REPO = argv[argv.index('--repo') + 1]
    cluster_core = None
    if '--kubeconfig' in argv:
        cmd = ['kubectl', '--kubeconfig', argv[argv.index('--kubeconfig') + 1]]
        if '--context' in argv:
            cmd += ['--context', argv[argv.index('--context') + 1]]
        out = subprocess.run(cmd + ['api-resources', '--api-group=', '--verbs=get,list', '-o', 'name'], capture_output=True, text=True)
        if out.returncode:
            print('kubectl api-resources failed:\n' + out.stderr[-500:])
            return 1
        cluster_core = [x for x in out.stdout.split() if x]
        print(f'cluster core resources: {len(cluster_core)}')
    base = ['adminGroupReadAccess=true', 'enableAdminUser=false', 'adminGroupWriteAccess=false']
    dflt = ar.render('portal', REPO, base)
    dsel = (((get(dflt, 'ClusterRole', NAME) or {}).get('aggregationRule') or {}).get('clusterRoleSelectors') or [{}])[0].get('matchExpressions') or []
    dex = {e['key']: e for e in dsel}
    if sorted((dex.get(GL) or {}).get('values') or []) != sorted(h(g) for g in DENIED_GROUPS):
        fails0 = ['the values.yaml deny-list (the five credential groups) must be what the selector excludes by default']
    else:
        fails0 = []
    on = ar.render('portal', REPO, base + ['adminReadDenyGroups={' + ','.join(DENIED_GROUPS + [LONG_GROUP]) + '}'])
    fails = fails0 + [f'on: {x}' for x in check(on, NAME, cluster_core)]
    # a denied group of 100+ characters, through helm (the value is what the operator sets)
    longdocs = on
    lsel = (((get(longdocs, 'ClusterRole', NAME) or {}).get('aggregationRule') or {}).get('clusterRoleSelectors') or [{}])[0].get('matchExpressions') or []
    ex = {e['key']: e for e in lsel}
    if h(LONG_GROUP) not in (ex.get(GL) or {}).get('values', []) or any(len(v) > 63 for v in (ex.get(GL) or {}).get('values', [])):
        fails.append(f'a denied group of {len(LONG_GROUP)} characters must be in the selector as a hash of at most 63 characters')
    # a denied apiregistration.k8s.io leaves the static role
    noreg = ar.render('portal', REPO, base + ['adminReadDenyGroups={apiregistration.k8s.io,k8s.keycloak.org}'])
    if ((get(noreg, 'ClusterRole', NAME + '-core') or {}).get('rules')) != STATIC_RULES[:2]:
        fails.append('a denied apiregistration.k8s.io must not be in the static role')
    # the policy's UPDATE trigger needs an admission policy that admits the roles it writes: the floor is declared, with its reason
    ann = yaml.safe_load(open(f'{REPO}/helm/portal/Chart.yaml')).get('annotations') or {}
    if ann.get('krateo.io/requires-krateo-capability-roles') != '>= 0.11.0' or not ann.get('krateo.io/requires-krateo-capability-roles-reason'):
        fails.append('Chart.yaml must declare krateo.io/requires-krateo-capability-roles ">= 0.11.0" with its -reason')
    # a denied compositions group: no static role either
    nocomp = ar.render('portal', REPO, base + ['adminReadDenyGroups={composition.krateo.io,k8s.keycloak.org}'])
    if get(nocomp, 'ClusterRole', NAME + '-compositions') is not None or get(nocomp, 'ClusterRoleBinding', NAME) is None:
        fails.append('a denied composition.krateo.io must leave out exactly its static role')
    agg = ['adminReadAggregatedApis[0].group=metrics.k8s.io']
    for what, extra in (('a denied group', ['adminReadAggregatedApis[0].group=k8s.keycloak.org', 'adminReadAggregatedApis[0].resources={x}']),
                        ('a `*` resource', agg + ['adminReadAggregatedApis[0].resources={*}']),
                        ('a subresource', agg + ['adminReadAggregatedApis[0].resources={nodes/proxy}']),
                        ('no resources', agg)):
        if not render_fails(base + extra):
            fails.append(f'adminReadAggregatedApis with {what} must refuse to render')
    none = ar.render('portal', REPO, base + ['adminReadAggregatedApis=null'])
    if (get(none, 'ClusterRole', NAME + '-core') or {}).get('rules') != [STATIC_RULES[0], STATIC_RULES[2]]:
        fails.append('with adminReadAggregatedApis unset the static role must hold only the core and apiregistration rules')
    if not render_fails(base + ['adminReadDenyGroups=null']):
        fails.append('adminGroupReadAccess with no adminReadDenyGroups must refuse to render')
    if not render_fails(base + ['adminReadDenyCoreResources={configmaps}']):
        fails.append('adminReadDenyCoreResources without `secrets` must refuse to render')
    off = ar.render('portal', REPO, ['adminGroupReadAccess=false', 'enableAdminUser=false', 'adminGroupWriteAccess=false'])
    if [d['metadata']['name'] for d in off if d['metadata']['name'].endswith('admins-read') or '-admins-read-' in d['metadata']['name'] and d['kind'] in ('ClusterRole', 'ClusterRoleBinding', 'GeneratingPolicy')]:
        fails.append('flag off: an admins-read object renders')
    both = ar.render('portal', REPO, ['adminGroupReadAccess=false', 'enableAdminUser=true', 'adminGroupWriteAccess=false'])
    if not any(d['kind'] == 'ClusterRoleBinding' and d['roleRef']['name'] == 'cluster-admin' for d in both):
        fails.append('enableAdminUser on, flag off: the cluster-admin binding must render')

    if '--repo' not in argv:
        def mut(fn):
            d = copy.deepcopy(on)
            fn(d)
            return bool(check(d, NAME))

        def sel(d):
            return get(d, 'ClusterRole', NAME)['aggregationRule']['clusterRoleSelectors'][0]['matchExpressions']

        def tmpl(old, new):
            def fn(d):
                g = get(d, 'GeneratingPolicy', NAME)['spec']['generate'][0]['template']
                assert old in g['value'], f'mutation target {old!r} not in the template'
                g['value'] = g['value'].replace(old, new)
            return fn

        def kyv(i):
            return lambda d: get(d, 'ClusterRole', writer(NAME))['rules'][i]

        def pspec(d):
            return get(d, 'GeneratingPolicy', NAME)['spec']

        controls = {
            'seed the aggregated role with rules': lambda d: get(d, 'ClusterRole', NAME).update(rules=[{'apiGroups': ['*'], 'resources': ['*'], 'verbs': READ}]),
            'drop the aggregationRule': lambda d: get(d, 'ClusterRole', NAME).pop('aggregationRule'),
            'drop the deny selector': lambda d: sel(d).pop(1),
            'deny selector In instead of NotIn': lambda d: sel(d)[1].update(operator='In'),
            'a denied group dropped from the selector': lambda d: sel(d)[1]['values'].pop(0),
            'a denied group selected by its raw name (a long name does not fit a label)': lambda d: sel(d)[1]['values'].__setitem__(0, DENIED_GROUPS[0]),
            'a hash cut to a different length': lambda d: sel(d)[1]['values'].__setitem__(0, sel(d)[1]['values'][0][:30]),
            'the aggregate selector matches every release': lambda d: sel(d)[0].update(values=['x', 'y']),
            'the aggregate selector dropped': lambda d: sel(d).pop(0),
            'secrets in the static role': lambda d: get(d, 'ClusterRole', NAME + '-core')['rules'][0]['resources'].append('secrets'),
            'a write verb in the static role': lambda d: get(d, 'ClusterRole', NAME + '-core')['rules'][0]['verbs'].append('delete'),
            'a core resource missing': lambda d: get(d, 'ClusterRole', NAME + '-core')['rules'][0]['resources'].remove('pods'),
            'apiregistration.k8s.io not covered': lambda d: get(d, 'ClusterRole', NAME + '-core')['rules'].pop(1),
            'static role not aggregated': lambda d: get(d, 'ClusterRole', NAME + '-core')['metadata'].pop('labels'),
            'trigger on CREATE only': lambda d: pspec(d)['matchConstraints']['resourceRules'][0].update(operations=['CREATE']),
            'trigger on DELETE too': lambda d: pspec(d)['matchConstraints']['resourceRules'][0].update(operations=['CREATE', 'UPDATE', 'DELETE']),
            'trigger on the status subresource': lambda d: pspec(d)['matchConstraints']['resourceRules'][0].update(resources=['apiservices', 'apiservices/status']),
            'the policy renamed': lambda d: get(d, 'GeneratingPolicy', NAME)['metadata'].update(name=NAME + '-v2'),
            'the compositions role dropped': lambda d: d.remove(get(d, 'ClusterRole', NAME + '-compositions')),
            'the compositions role not aggregated': lambda d: get(d, 'ClusterRole', NAME + '-compositions')['metadata']['labels'].pop(AGG),
            'the compositions role without the group label (the deny-list would not reach it)': lambda d: get(d, 'ClusterRole', NAME + '-compositions')['metadata']['labels'].pop(GL),
            'a write verb in the compositions role': lambda d: get(d, 'ClusterRole', NAME + '-compositions')['rules'][0]['verbs'].append('delete'),
            'every group in the compositions role': lambda d: get(d, 'ClusterRole', NAME + '-compositions')['rules'][0]['apiGroups'].__setitem__(0, '*'),
            'the compositions role named like a generated one': lambda d: get(d, 'ClusterRole', NAME + '-compositions')['metadata'].update(name=NAME + '-api-compositions'),
            'trigger on CustomResourceDefinition': lambda d: pspec(d)['matchConstraints']['resourceRules'][0].update(apiGroups=['apiextensions.k8s.io'], resources=['customresourcedefinitions']),
            'no synchronize': lambda d: pspec(d)['evaluation'].pop('synchronize'),
            'no generateExisting': lambda d: pspec(d)['evaluation'].pop('generateExisting'),
            'service-backed APIServices generated too': lambda d: pspec(d)['matchConditions'].pop(1),
            'a subresource listed for the aggregated API': lambda d: get(d, 'ClusterRole', NAME + '-core')['rules'][1]['resources'].append('nodes/proxy'),
            'every resource of the aggregated API': lambda d: get(d, 'ClusterRole', NAME + '-core')['rules'][1]['resources'].__setitem__(0, '*'),
            'the listed aggregated API dropped': lambda d: get(d, 'ClusterRole', NAME + '-core')['rules'].pop(1),
            'core APIService not skipped': lambda d: pspec(d).pop('matchConditions'),
            'core APIService skipped with an expression that errors on it': lambda d: pspec(d)['matchConditions'][0].update(expression='object.spec.group != ""'),
            'a generated role named after the group (versions collide)': tmpl('((object.metadata.name))', '((object.spec.group))'),
            'a write verb in the generated role': tmpl('verbs: [get, list, watch]', 'verbs: [get, list, watch, delete]'),
            'generated role grants every group': tmpl('apiGroups: [((object.spec.group))]', 'apiGroups: ["*"]'),
            'generated role without the aggregate label': tmpl('portal.krateo.io/aggregate-to-admins-read: "x"', 'x: "y"'),
            'generated role labelled with the raw group (63-character limit)': tmpl('((variables.groupHash))', '((object.spec.group))'),
            'group hash cut differently': lambda d: pspec(d)['variables'][0].update(expression='hash.sha256(object.spec.group).substring(0, 40)'),
            'group hash of another algorithm': lambda d: pspec(d)['variables'][0].update(expression='hash.md5(object.spec.group)'),
            'the legacy ClusterPolicy again': lambda d: d.append({'apiVersion': 'kyverno.io/v1', 'kind': 'ClusterPolicy', 'metadata': {'name': NAME}}),
            'Kyverno may write secrets': lambda d: get(d, 'ClusterRole', writer(NAME))['rules'].append({'apiGroups': [''], 'resources': ['secrets'], 'verbs': ['update']}),
            'Kyverno may write role bindings': lambda d: kyv(1)(d)['resources'].append('clusterrolebindings'),
            'Kyverno may write apiservices': lambda d: kyv(0)(d)['verbs'].append('delete'),
            'Kyverno loses delete (a role outlives its APIService)': lambda d: kyv(1)(d)['verbs'].remove('delete'),
            'Kyverno gains patch (unused)': lambda d: kyv(1)(d)['verbs'].append('patch'),
            'Kyverno loses update (drift is never healed)': lambda d: kyv(1)(d)['verbs'].remove('update'),
            'Kyverno loses escalate': lambda d: kyv(1)(d)['verbs'].remove('escalate'),
            'Kyverno not aggregated': lambda d: get(d, 'ClusterRole', writer(NAME))['metadata']['labels'].clear(),
            'the read grant not aggregated': lambda d: get(d, 'ClusterRole', reader(NAME))['metadata']['labels'].clear(),
            'the read grant writes': lambda d: get(d, 'ClusterRole', reader(NAME))['rules'][0]['verbs'].append('create'),
            'change the subject to another group': lambda d: get(d, 'ClusterRoleBinding', NAME)['subjects'][0].update(name='devs'),
            'change the subject to a user': lambda d: get(d, 'ClusterRoleBinding', NAME)['subjects'][0].update(kind='User'),
            'add a subject': lambda d: get(d, 'ClusterRoleBinding', NAME)['subjects'].append(
                {'kind': 'Group', 'name': 'system:authenticated', 'apiGroup': 'rbac.authorization.k8s.io'}),
            'point the binding at another role': lambda d: get(d, 'ClusterRoleBinding', NAME)['roleRef'].update(name='cluster-admin'),
            'drop the policy': lambda d: d.remove(get(d, 'GeneratingPolicy', NAME)),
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
