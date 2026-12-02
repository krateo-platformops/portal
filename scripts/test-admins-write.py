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
  6. flag off renders nothing; the read role's flag renders nothing of this role.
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
    if cr != aw.rules(derived):
        f.append('ClusterRole rules differ from the derived rules (stale or hand-edited): run '
                 'scripts/derive-admin-writes.py --write')
    if nr != aw.rules(nsderived.get('krateo-system', {})):
        f.append('Role rules differ from the derived rules (stale or hand-edited): run '
                 'scripts/derive-admin-writes.py --write')
    if not aw.allows(cr, 'authorization.k8s.io', 'subjectaccessreviews', 'create'):
        f.append('the access preview needs create on subjectaccessreviews')
    if not any('secrets' in r['resources'] for r in cr):
        f.append('no Secret create rule although two actions create a Secret')
    return f


def main():
    argv = sys.argv[1:]
    repo = argv[argv.index('--repo') + 1] if '--repo' in argv else ar.REPO
    writes, uncovered, unresolved, actions, nswrites, excluded = aw.derive(repo)
    print(f'derived {len(writes)} cluster (group, resource) writes from {len(actions)} actions; '
          f'{len(uncovered)} data-driven writes deliberately not granted; {len(excluded)} per-person writes excluded')
    fails = [f'UNRESOLVED write (place it or add it to DATA_DRIVEN): {u}' for u in unresolved]
    owned = {k: v for k, v in nswrites.items() if k in aw.OWNED_NAMESPACES}

    on = ar.render('portal', repo, ['adminGroupWriteAccess=true', 'adminGroupReadAccess=false', 'enableAdminUser=false'])
    found = check(on, writes, owned)
    fails += found
    off = ar.render('portal', repo, ['adminGroupWriteAccess=false', 'adminGroupReadAccess=true', 'enableAdminUser=false'])
    if any(d['metadata']['name'] == NAME for d in off if d['kind'] in ('ClusterRole', 'Role', 'ClusterRoleBinding', 'RoleBinding')):
        fails.append('adminGroupWriteAccess=false must render none of this role')

    if not found:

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
        if not any(x.startswith('CONTROL') for x in fails):
            print(f'controls: {len(controls)}/{len(controls)} mutations caught')

    for x in fails:
        print('  ' + x)
    print(f'test-admins-write: {len(fails)} finding(s)')
    return len(fails)


if __name__ == '__main__':
    sys.exit(1 if main() else 0)
