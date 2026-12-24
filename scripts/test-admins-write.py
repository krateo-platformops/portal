#!/usr/bin/env python3
"""test-admins-write — the `admins` write role covers every write an admin page offers and grants nothing else.

`adminGroupWriteAccess` renders ClusterRole <release>-admins-write (+ binding to Group admins) and a Role in
krateo-system, GENERATED from the rendered charts (scripts/derive-admin-writes.py). This guard re-derives the write
set and checks what the chart RENDERS:

  1. the roles and bindings exist and bind exactly Group admins;
  2. no derived write is missing (a page that gains a new action fails here, not on a demo cluster);
  3. nothing extra: rendered rules == derived rules; no get/list/watch, no `*` verb, no `*` resource (only
     composition.krateo.io, whose kinds are runtime CRDs), no `*` group, no escalate/bind/impersonate;
  4. Secrets are `create` only, with no resourceNames, and exist because an action creates one;
  5. no unresolved write (a new action the derivation cannot place must be added to DATA_DRIVEN on purpose);
  6. flag off renders nothing; the read role's flag renders nothing of this role;
  7. adminWriteBlueprintRecords stands alone: with adminGroupWriteAccess off it renders exactly the records Role and RoleBinding (no ClusterRole);
     both flags render the write role plus those two; neither renders nothing;
  8. creating namespaces has a switch of its own, adminCreateNamespaces: without it no rendered role of this chart lets `admins` create
     a namespace; with it and adminGroupWriteAccess exactly one more ClusterRole (create on namespaces, nothing else) and its binding;
     with it alone nothing.
Then ten in-memory mutations of the rendered roles must each produce a finding.

Usage: test-admins-write.py [--repo DIR]   (DIR = another checkout, e.g. main, to see the guard fail there)
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--repo',))
import copy
import sys

import _admin_reads as ar
import _admin_writes as aw
import yaml

FORBIDDEN_VERBS = {'get', 'list', 'watch', '*', 'escalate', 'bind', 'impersonate', 'approve', 'sign', 'use',
                   'deletecollection'}
NAME = 'x-admins-write'
NAME_R = 'x-admins-write-blueprint-records'
NAME_NS = 'x-admins-create-namespaces'
RECORDS_NS = 'krateo-blueprint-records'


def pick(docs, kind):
    return next((d for d in docs if d['kind'] == kind and d['metadata']['name'] == NAME), None)


def check_rules(rl, label):
    f = []
    for r in rl:
        bad = FORBIDDEN_VERBS & set(r.get('verbs', []))
        if bad:
            f.append(f'{label}: grants {sorted(bad)} on {r.get("resources")}')
        if '*' in r.get('apiGroups', []) or r.get('nonResourceURLs'):
            f.append(f'{label}: wildcard group or nonResourceURLs: {r}')
        if '*' in r.get('resources', []) and r['apiGroups'] != [aw.COMPOSITION_GROUP]:
            f.append(f'{label}: wildcard resource outside {aw.COMPOSITION_GROUP}: {r}')
        if 'secrets' in r.get('resources', []) and (r['verbs'] != ['create'] or r.get('resourceNames')):
            f.append(f'{label}: secrets must be create-only with no resourceNames: {r}')
    return f


def check(docs, derived, nsderived):
    f = []
    crole, cbind, role, rbind = (pick(docs, k) for k in ('ClusterRole', 'ClusterRoleBinding', 'Role', 'RoleBinding'))
    if crole is None or role is None:
        return [f'no ClusterRole/Role {NAME} rendered with adminGroupWriteAccess=true']
    for b, kind, n in ((cbind, 'ClusterRole', NAME), (rbind, 'Role', NAME)):
        if b is None or b['roleRef'] != {'kind': kind, 'name': n, 'apiGroup': 'rbac.authorization.k8s.io'} or \
                [(s['kind'], s['name']) for s in b.get('subjects', [])] != [('Group', 'admins')]:
            f.append(f'binding for {kind} {n} must bind exactly Group admins')
    cr, nr = crole.get('rules') or [], role.get('rules') or []
    f += [f'MISSING write: {m}' for m in aw.missing(cr, derived)]
    f += [f'MISSING write (krateo-system Role): {m}' for m in aw.missing(nr, nsderived.get('krateo-system', {}))]
    f += check_rules(cr, 'ClusterRole') + check_rules(nr, 'Role')
    if any(r['resources'] == ['configmaps'] or 'deployments' in r['resources'] for r in cr):
        f.append('ConfigMap/Deployment writes belong in the krateo-system Role, never the ClusterRole')
    for rules, what in ((cr, 'ClusterRole'), (nr, 'Role')):
        if any(set(r['resources']) & {'jobs', 'cronjobs', 'pods', 'statefulsets', 'daemonsets', 'replicasets'} and set(r['verbs']) & {'create', 'patch', 'update', 'delete'} for r in rules):
            f.append(f'{what}: no rule of this chart may give create, patch, update or delete on jobs, cronjobs, pods, statefulsets, daemonsets or replicasets')
    if cr != aw.rules(derived):
        f.append('ClusterRole rules differ from the derived rules (stale or hand-edited): run '
                 'scripts/derive-admin-writes.py --write')
    if nr != aw.rules(nsderived.get('krateo-system', {})):
        f.append('Role rules differ from the derived rules (stale or hand-edited): run '
                 'scripts/derive-admin-writes.py --write')
    for v in ('create', 'patch', 'delete'):
        if not aw.allows(cr, 'marketplace.krateo.io', 'marketplaceregistries', v):
            f.append(f'the registries page needs {v} on marketplaceregistries')
    if any(r['resources'] == ['marketplaceregistries'] and r.get('resourceNames') for r in cr):
        f.append('marketplaceregistries rule must not be limited by resourceNames (a new registry has no name yet)')
    if not aw.allows(cr, 'authorization.k8s.io', 'subjectaccessreviews', 'create'):
        f.append('the access preview needs create on subjectaccessreviews')
    if not any('secrets' in r['resources'] for r in cr):
        f.append('no Secret create rule in the ClusterRole although the controller builder creates a Secret in a namespace chosen at click time')
    if not any('secrets' in r['resources'] for r in nr):
        f.append('no Secret create rule in the krateo-system Role although user-create creates its Secret there')
    return f


def check_records(docs, nsderived):
    """The OPT-IN Role for the onboarding records (a namespace another chart owns): it exists, binds exactly Group admins in that
    namespace, and its rules are exactly what the records page's writes derive."""
    f = []
    role = next((d for d in docs if d['kind'] == 'Role' and d['metadata']['name'] == NAME_R), None)
    bind = next((d for d in docs if d['kind'] == 'RoleBinding' and d['metadata']['name'] == NAME_R), None)
    if role is None or bind is None:
        return [f'no Role/RoleBinding {NAME_R} rendered with adminWriteBlueprintRecords=true']
    if role['metadata'].get('namespace') != RECORDS_NS or bind['metadata'].get('namespace') != RECORDS_NS:
        f.append(f'the records Role and binding must live in {RECORDS_NS}')
    if [(s['kind'], s['name']) for s in bind.get('subjects', [])] != [('Group', 'admins')]:
        f.append('the records binding must bind exactly Group admins')
    rl = role.get('rules') or []
    derived = nsderived.get(RECORDS_NS, {})
    f += [f'MISSING write (records Role): {m}' for m in aw.missing(rl, derived)]
    f += check_rules(rl, 'records Role')
    if rl != aw.rules(derived):
        f.append('records Role rules differ from the derived rules (stale or hand-edited): run scripts/derive-admin-writes.py --write')
    if not derived:
        f.append('the onboarding page writes a record, so a records write must be derived')
    return f


def ns_creators(docs):
    """Every role of this render that lets somebody create a namespace (a wildcard included), whatever its name."""
    return sorted((d['kind'], d['metadata']['name']) for d in docs if d['kind'] in ('ClusterRole', 'Role') and any(
        {'namespaces', '*'} & set(r.get('resources') or []) and {'', '*'} & set(r.get('apiGroups') or []) and {'create', '*'} & set(r.get('verbs') or [])
        for r in d.get('rules') or []))


def check_namespaces(docs):
    """The SWITCHED role: create on namespaces and nothing else, bound to exactly Group admins, and the only role that gives it."""
    f = []
    role = next((d for d in docs if d['kind'] == 'ClusterRole' and d['metadata']['name'] == NAME_NS), None)
    bind = next((d for d in docs if d['kind'] == 'ClusterRoleBinding' and d['metadata']['name'] == NAME_NS), None)
    if role is None or bind is None:
        return [f'no ClusterRole/ClusterRoleBinding {NAME_NS} rendered with adminGroupWriteAccess and adminCreateNamespaces']
    if role.get('rules') != [{'apiGroups': [''], 'resources': ['namespaces'], 'verbs': ['create']}]:
        f.append(f'{NAME_NS} must be create on namespaces and nothing else: {role.get("rules")}')
    if bind['roleRef'] != {'kind': 'ClusterRole', 'name': NAME_NS, 'apiGroup': 'rbac.authorization.k8s.io'} or \
            [(s['kind'], s['name']) for s in bind.get('subjects', [])] != [('Group', 'admins')]:
        f.append(f'binding for {NAME_NS} must bind exactly Group admins')
    if ns_creators(docs) != [('ClusterRole', NAME_NS)]:
        f.append(f'only {NAME_NS} may give create on namespaces, got {ns_creators(docs)}')
    return f


def check_exemptions(writes):
    """The write exemption (see _admin_writes.py): honoured as declared, narrow, and able to fail. Both decision tables of the Access requests page
    (People, and Agent clients with the flag on)."""
    import copy
    f = []
    page = ar.render('access-requests-page')
    for kind, table, item, plural in (('Button', 'access-request-review-approve', 'decide-access-request', 'accessrequests'),
                                      ('Button', 'access-request-review-new-trial', 'decide-access-request', 'accessrequests'),
                                      ('Button', 'access-request-review-standard', 'decide-access-request', 'accessrequests'),
                                      ('Form', 'access-request-review-reject', 'decide-access-request', 'accessrequests'),
                                      ('Table', 'access-requests-decided', 'reopen-access-request', 'accessrequests'),
                                      ('Table', 'agent-clients-waiting', 'decide-agent-client-request', 'agentclientrequests')):
        label = f'{table}: '
        if ('identity.krateo.io', plural) in writes:
            f.append(f'{label}the exempt decision write (patch identity.krateo.io/{plural}) is derived into the admins-write role')
        w = next(d for d in page if d['kind'] == kind and d['metadata']['name'] == table)
        ids = [i['id'] for i in aw._items(w)]
        if ids != [item] or aw.exemption_of(w, ids)[0] != {item} or aw.exemption_of(w, ids)[2]:
            f.append(f'{label}the page chart\'s exemption is not honoured as declared: items={ids}')

        def ex(fn, w=w, ids=ids):
            d = copy.deepcopy(w)
            fn(d['metadata']['annotations'])
            return aw.exemption_of(d, ids)

        if ex(lambda a: a.pop(aw.EXEMPT_ANN))[0]:
            f.append(f'{label}CONTROL FAILED: without the annotation nothing may be exempt')
        got = ex(lambda a: a.pop(aw.EXEMPT_REASON_ANN))
        if got[0] or not got[2]:
            f.append(f'{label}CONTROL FAILED: an exemption with no reason must exempt nothing and be a finding')
        got = ex(lambda a: a.update({aw.EXEMPT_ANN: f'{item},other-item'}))
        if not any('other-item' in b for b in got[2]):
            f.append(f'{label}CONTROL FAILED: a stale exemption (an item the widget lacks) must be a finding')
        if 'some-other-item' in ex(lambda a: None)[0]:
            f.append(f'{label}CONTROL FAILED: the exemption must cover only the named item')
    return f


def main():
    argv = sys.argv[1:]
    repo = argv[argv.index('--repo') + 1] if '--repo' in argv else ar.REPO
    writes, uncovered, unresolved, actions, nswrites, excluded = aw.derive(repo)
    print(f'derived {len(writes)} cluster (group, resource) writes from {len(actions)} actions; '
          f'{len(uncovered)} data-driven writes deliberately not granted; {len(excluded)} per-person writes excluded')
    fails = [f'UNRESOLVED write (place it or add it to DATA_DRIVEN): {u}' for u in unresolved]
    fails += [f'bad write exemption: {b}' for b in aw.BAD_EXEMPTIONS]
    fails += check_exemptions(writes)
    owned = {k: v for k, v in nswrites.items() if k in aw.OWNED_NAMESPACES}
    writes, switched = aw.split_switched(writes)
    if switched != {('', 'namespaces'): {('', 'namespaces'): {'create': None}}}:
        fails.append(f'the Create namespace button must derive the switched write (create on namespaces), got {switched}')

    on = ar.render('portal', repo, ['adminGroupWriteAccess=true', 'adminGroupReadAccess=false', 'enableAdminUser=false'])
    found = check(on, writes, owned)
    fails += found
    rec_on = ar.render('portal', repo, ['adminGroupWriteAccess=true', 'adminWriteBlueprintRecords=true', 'adminGroupReadAccess=false', 'enableAdminUser=false'])
    rec_found = check_records(rec_on, nswrites)
    fails += rec_found
    # The creation of namespaces has a switch of its own.
    base = ['adminGroupReadAccess=false', 'enableAdminUser=false']
    ns_on = ar.render('portal', repo, ['adminGroupWriteAccess=true', 'adminCreateNamespaces=true'] + base)
    ns_found = check_namespaces(ns_on)
    fails += ns_found
    fails += [f'adminCreateNamespaces must not change the write role: {m}' for m in check(ns_on, writes, owned)]
    names = lambda docs: sorted((d['kind'], d['metadata'].get('namespace', ''), d['metadata']['name']) for d in docs)
    if names(ns_on) != sorted(names(on) + [('ClusterRole', '', NAME_NS), ('ClusterRoleBinding', '', NAME_NS)]):
        fails.append('adminCreateNamespaces must add exactly one ClusterRole and its binding')
    if ns_creators(on):
        fails.append(f'without adminCreateNamespaces no role may give create on namespaces, got {ns_creators(on)}')
    ns_alone = ar.render('portal', repo, ['adminGroupWriteAccess=false', 'adminCreateNamespaces=true'] + base)
    ns_none = ar.render('portal', repo, ['adminGroupWriteAccess=false', 'adminCreateNamespaces=false'] + base)
    if ns_creators(ns_alone) or names(ns_alone) != names(ns_none):
        fails.append('adminCreateNamespaces without adminGroupWriteAccess must render nothing')
    if any(d['metadata']['name'] == NAME_R for d in on):
        fails.append('the records Role must not render unless adminWriteBlueprintRecords is on (its namespace belongs to another chart)')
    # The records grant stands ALONE (adminWriteBlueprintRecords, no adminGroupWriteAccess): exactly its Role and RoleBinding, nothing of
    # the cluster-wide admins-write role. With both flags on, the render is the write role's plus those two, unchanged.
    rec_alone = ar.render('portal', repo, ['adminGroupWriteAccess=false', 'adminWriteBlueprintRecords=true', 'adminGroupReadAccess=false', 'enableAdminUser=false'])
    fails += check_records(rec_alone, nswrites)
    mine = [(d['kind'], d['metadata']['name']) for d in rec_alone if d['metadata']['name'] in (NAME, NAME_R)]
    if sorted(mine) != [('Role', NAME_R), ('RoleBinding', NAME_R)]:
        fails.append(f'adminWriteBlueprintRecords=true alone must render exactly the records Role and RoleBinding, got {mine}')
    fails += [f'adminWriteBlueprintRecords=true alone must not render {d["kind"]} {d["metadata"]["name"]}' for d in rec_alone
              if d['kind'] in ('ClusterRole', 'ClusterRoleBinding') and d['metadata']['name'].startswith('x-admins-write')]
    both_names = sorted((d['kind'], d['metadata']['name']) for d in rec_on if d['metadata']['name'].startswith('x-admins-write'))
    want = sorted([(d['kind'], d['metadata']['name']) for d in on if d['metadata']['name'].startswith('x-admins-write')] + [('Role', NAME_R), ('RoleBinding', NAME_R)])
    if both_names != want:
        fails.append(f'both flags must render the write role plus the records Role and RoleBinding, got {both_names}')
    neither = ar.render('portal', repo, ['adminGroupWriteAccess=false', 'adminWriteBlueprintRecords=false', 'adminGroupReadAccess=false', 'enableAdminUser=false'])
    if any(d['metadata']['name'].startswith('x-admins-write') for d in neither):
        fails.append('neither flag must render any admins-write object')
    off = ar.render('portal', repo, ['adminGroupWriteAccess=false', 'adminGroupReadAccess=true', 'enableAdminUser=false'])
    if any(d['metadata']['name'] == NAME for d in off if d['kind'] in ('ClusterRole', 'Role', 'ClusterRoleBinding', 'RoleBinding')):
        fails.append('adminGroupWriteAccess=false must render none of this role')

    if not found and not rec_found:

        def mut(fn, target='c'):
            docs = copy.deepcopy(on)
            fn(pick(docs, 'ClusterRole' if target == 'c' else 'Role')['rules'])
            return check(docs, writes, owned)
        first = lambda rl, res: next(r for r in rl if res in r['resources'])
        controls = {
            'drop alerts create': lambda rl: first(rl, 'alerts')['verbs'].remove('create'),
            'drop a whole resource': lambda rl: first(rl, 'incidents')['resources'].remove('incidents'),
            'add get': lambda rl: first(rl, 'incidents')['verbs'].append('get'),
            'add a wildcard verb': lambda rl: first(rl, 'incidents')['verbs'].append('*'),
            'secrets get': lambda rl: first(rl, 'secrets').update(verbs=['create', 'get']),
            'secrets named': lambda rl: first(rl, 'secrets').update(resourceNames=['x']),
            'add escalate': lambda rl: rl.append({'apiGroups': ['rbac.authorization.k8s.io'], 'resources': ['roles'],
                                                  'verbs': ['escalate']}),
            'add a wildcard resource': lambda rl: rl.append({'apiGroups': ['apps'], 'resources': ['*'], 'verbs': ['patch']}),
            'add a write no action uses': lambda rl: rl.append({'apiGroups': ['example.io'], 'resources': ['widgets'],
                                                                'verbs': ['create']}),
            'cluster-wide configmap delete': lambda rl: rl.append({'apiGroups': [''], 'resources': ['configmaps'],
                                                                   'verbs': ['delete']}),
        }
        for label, fn in controls.items():
            if not mut(fn):
                fails.append(f'CONTROL FAILED: the guard did not notice: {label}')
        if not rec_found:
            def mut_rec(fn):
                docs = copy.deepcopy(rec_on)
                fn(next(d for d in docs if d['kind'] == 'Role' and d['metadata']['name'] == NAME_R))
                return check_records(docs, nswrites)
            rec_controls = {
                'records: drop create': lambda r: r['rules'][0]['verbs'].remove('create'),
                'records: add get': lambda r: r['rules'][0]['verbs'].append('get'),
                'records: add delete': lambda r: r['rules'][0]['verbs'].append('delete'),
                'records: a wildcard resource': lambda r: r['rules'].append({'apiGroups': [''], 'resources': ['*'], 'verbs': ['create']}),
                'records: wrong namespace': lambda r: r['metadata'].update(namespace='krateo-system'),
                'records: grant another resource': lambda r: r['rules'].append({'apiGroups': [''], 'resources': ['secrets'], 'verbs': ['create']}),
            }
            for label, fn in rec_controls.items():
                if not mut_rec(fn):
                    fails.append(f'CONTROL FAILED: the guard did not notice: {label}')
        if not ns_found:
            def mut_ns(fn):
                docs = copy.deepcopy(ns_on)
                fn(docs, next(d for d in docs if d['kind'] == 'ClusterRole' and d['metadata']['name'] == NAME_NS))
                return check_namespaces(docs)
            ns_controls = {
                'namespaces: add delete': lambda docs, r: r['rules'][0]['verbs'].append('delete'),
                'namespaces: grant another resource': lambda docs, r: r['rules'][0]['resources'].append('nodes'),
                'namespaces: no role': lambda docs, r: docs.remove(r),
                'namespaces: bound to another group': lambda docs, r: next(d for d in docs if d['kind'] == 'ClusterRoleBinding' and d['metadata']['name'] == NAME_NS)['subjects'][0].update(name='devs'),
                'namespaces: the write role gives it too': lambda docs, r: pick(docs, 'ClusterRole')['rules'].append({'apiGroups': [''], 'resources': ['namespaces'], 'verbs': ['create']}),
            }
            for label, fn in ns_controls.items():
                if not mut_ns(fn):
                    fails.append(f'CONTROL FAILED: the guard did not notice: {label}')
            controls.update(ns_controls)
        if not any(x.startswith('CONTROL') for x in fails):
            print(f'controls: {len(controls)}/{len(controls)} mutations caught')

    for x in fails:
        print('  ' + x)
    print(f'test-admins-write: {len(fails)} finding(s)')
    return len(fails)


if __name__ == '__main__':
    sys.exit(1 if main() else 0)
