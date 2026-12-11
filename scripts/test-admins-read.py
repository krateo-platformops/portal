#!/usr/bin/env python3
"""test-admins-read — the `admins` group reads EVERYTHING, read-only, and nothing more.

The platform owner decided 2026-12-11 that admins read everything, Secrets included: members of `admins` can read every
Secret in the cluster. `adminGroupReadAccess` renders that grant in place of cluster-admin for a platform that
runs with enableAdminUser off. This guard checks the RENDERED role and binding:

  1. the ClusterRole grants exactly get/list/watch on */*: one rule, apiGroups ["*"], resources ["*"], verbs
     [get, list, watch], with no resourceNames, no nonResourceURLs and no other rule;
  2. no write verb ever appears in it (create, update, patch, delete, deletecollection, escalate, bind,
     impersonate, approve, sign, use, or `*`), reported on its own so a write is named as a write;
  3. the ClusterRoleBinding targets only Group `admins` (the group rbac.admin-rbac.yaml and
     rbac.admins-write.yaml bind; it is a literal in the chart, not a value) and the ClusterRole it names;
  4. flag off: no ClusterRole renders; enableAdminUser on, flag off: the cluster-admin binding is unchanged.

Then it proves the checks can fail: each in-memory mutation of the rendered role or binding (add a write verb,
narrow the resources, narrow the apiGroups, drop a verb, add a second rule, add nonResourceURLs, add resourceNames,
change the subject, add a subject, point the binding at another role) must produce a finding. A guard that has
never been seen to fail is a guard that might not look.

Usage: test-admins-read.py [--repo DIR]   (DIR = another checkout, e.g. main, to see the guard fail there)
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--repo',))
import copy
import sys

import _admin_reads as ar

ADMINS_GROUP = 'admins'
WRITE = {'create', 'update', 'patch', 'delete', 'deletecollection', 'escalate', 'bind', 'impersonate', 'approve',
         'sign', 'use', '*'}
WANT_RULES = [{'apiGroups': ['*'], 'resources': ['*'], 'verbs': ['get', 'list', 'watch']}]


def role_and_binding(docs, name):
    role = next((d for d in docs if d['kind'] == 'ClusterRole' and d['metadata']['name'] == name), None)
    bind = next((d for d in docs if d['kind'] == 'ClusterRoleBinding' and d['metadata']['name'] == name), None)
    return role, bind


def check(role, bind, name):
    f = []
    if role is None:
        return [f'no ClusterRole {name} rendered with adminGroupReadAccess=true']
    rl = role.get('rules') or []
    for r in rl:                                              # (b) no write verb, whatever else is wrong
        bad = WRITE & set(r.get('verbs', []))
        if bad:
            f.append(f'grants write verb(s) {sorted(bad)} on {r.get("resources")}')
    if rl != WANT_RULES:                                      # (a) exactly get/list/watch on */*
        f.append(f'rules must be exactly {WANT_RULES}, got {rl}')
    if bind is None:                                          # (c) the binding targets only the admins group
        f.append(f'no ClusterRoleBinding {name} rendered')
    else:
        if [(s.get('kind'), s.get('name'), s.get('apiGroup')) for s in bind.get('subjects') or []] != \
                [('Group', ADMINS_GROUP, 'rbac.authorization.k8s.io')]:
            f.append(f'ClusterRoleBinding {name} must bind exactly Group {ADMINS_GROUP}, got {bind.get("subjects")}')
        if (bind['roleRef'].get('kind'), bind['roleRef'].get('name')) != ('ClusterRole', name):
            f.append(f'ClusterRoleBinding {name} must reference ClusterRole {name}, got {bind["roleRef"]}')
    return f


def main():
    argv = sys.argv[1:]
    repo = argv[argv.index('--repo') + 1] if '--repo' in argv else ar.REPO
    fails = []

    name = 'x-admins-read'
    on = ar.render('portal', repo, ['adminGroupReadAccess=true', 'enableAdminUser=false'])
    role, bind = role_and_binding(on, name)
    found = check(role, bind, name)
    fails += found
    if [d for d in on if d['kind'] == 'ClusterRoleBinding' and d['roleRef']['name'] == 'cluster-admin']:
        fails.append('enableAdminUser=false must render no cluster-admin binding')

    off = ar.render('portal', repo, ['adminGroupReadAccess=false', 'enableAdminUser=false'])
    if role_and_binding(off, name) != (None, None):
        fails.append('adminGroupReadAccess=false must render no ClusterRole')
    both = ar.render('portal', repo, ['adminGroupReadAccess=false', 'enableAdminUser=true'])
    ca = [d for d in both if d['kind'] == 'ClusterRoleBinding' and d['roleRef']['name'] == 'cluster-admin']
    if len(ca) != 1 or ca[0]['subjects'][0]['name'] != ADMINS_GROUP:
        fails.append('enableAdminUser=true must still render its cluster-admin binding for admins')

    # Controls: every mutation must be caught, or the guard above proves nothing.
    if role is not None and bind is not None:
        def mut(fn):
            r, b = copy.deepcopy(role), copy.deepcopy(bind)
            fn(r, b)
            return check(r, b, name)
        controls = {
            'add a write verb (delete)': lambda r, b: r['rules'][0]['verbs'].append('delete'),
            'add a write verb (create)': lambda r, b: r['rules'][0]['verbs'].append('create'),
            'add a second rule with a write verb': lambda r, b: r['rules'].append(
                {'apiGroups': [''], 'resources': ['pods'], 'verbs': ['patch']}),
            'narrow the resources': lambda r, b: r['rules'][0].update(resources=['pods']),
            'narrow the apiGroups': lambda r, b: r['rules'][0].update(apiGroups=['']),
            'narrow with resourceNames': lambda r, b: r['rules'][0].update(resourceNames=['x']),
            'drop the watch verb': lambda r, b: r['rules'][0]['verbs'].remove('watch'),
            'add nonResourceURLs': lambda r, b: r['rules'].append({'nonResourceURLs': ['/metrics'], 'verbs': ['get']}),
            'drop the rule': lambda r, b: r.update(rules=[]),
            'change the subject to another group': lambda r, b: b['subjects'][0].update(name='devs'),
            'change the subject to a user': lambda r, b: b['subjects'][0].update(kind='User'),
            'add a subject': lambda r, b: b['subjects'].append(
                {'kind': 'Group', 'name': 'system:authenticated', 'apiGroup': 'rbac.authorization.k8s.io'}),
            'point the binding at another role': lambda r, b: b['roleRef'].update(name='cluster-admin'),
        }
        for label, fn in controls.items():
            if not mut(fn):
                fails.append(f'CONTROL FAILED: the guard did not notice: {label}')
        if not found:
            print(f'controls: {len(controls)}/{len(controls)} mutations caught')

    for x in fails:
        print('  ' + x)
    print(f'test-admins-read: {len(fails)} finding(s)')
    return len(fails)


if __name__ == '__main__':
    sys.exit(1 if main() else 0)
