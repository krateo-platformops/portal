#!/usr/bin/env python3
"""test-admins-read — the `admins` read-only ClusterRole covers every cluster read an admin page makes, and
grants nothing else.

`adminGroupReadAccess` gives the `admins` group a READ-ONLY ClusterRole in place of cluster-admin for a
platform that runs with enableAdminUser off. Its rules are generated from the rendered charts
(scripts/derive-admin-reads.py), so this guard re-derives the read set and checks the RENDERED role:

  1. it exists, and a ClusterRoleBinding binds it to Group `admins`;
  2. it misses no derived read (a page that starts reading a new kind fails here, not on a demo cluster);
  3. it grants no write verb, no `*`, no Secrets, no nonResourceURLs, no `*` resource, and nothing the pages
     do not read (rendered rules == derived rules, so the generated block cannot go stale either way);
  4. flag off: no ClusterRole renders; enableAdminUser on, flag off: the cluster-admin binding is unchanged.

Then it proves the checks can fail: each of eight in-memory mutations of the rendered role (drop a read, drop a
verb, add `delete`, add Secrets, add `*`, narrow a whole-kind read to resourceNames, add an unread kind) must
produce a finding. A guard that has never been seen to fail is a guard that might not look.

Usage: test-admins-read.py [--repo DIR]   (DIR = another checkout, e.g. main, to see the guard fail there)
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--repo',))
import copy
import sys

import _admin_reads as ar

WRITE = {'create', 'update', 'patch', 'delete', 'deletecollection', 'escalate', 'bind', 'impersonate', 'approve',
         'sign', 'use', '*'}


# The one group whose plural is chosen by the data: every composition kind a CompositionDefinition registers
# lives in it, and it holds no Secrets. A `*` resource anywhere else is a finding.
WILDCARD_RESOURCE_GROUPS = {'composition.krateo.io'}


def role_and_binding(docs, name):
    role = next((d for d in docs if d['kind'] == 'ClusterRole' and d['metadata']['name'] == name), None)
    bind = next((d for d in docs if d['kind'] == 'ClusterRoleBinding' and d['metadata']['name'] == name), None)
    return role, bind


def check(role, bind, reads, name):
    f = []
    if role is None:
        return [f'no ClusterRole {name} rendered with adminGroupReadAccess=true']
    if bind is None or bind['roleRef']['name'] != name or bind['roleRef']['kind'] != 'ClusterRole' or \
            [(s['kind'], s['name']) for s in bind.get('subjects', [])] != [('Group', 'admins')]:
        f.append(f'ClusterRoleBinding {name} must bind exactly Group admins to ClusterRole {name}')
    rl = role.get('rules') or []
    # The platform-admin gate (snowplow #1730) asks for the literal wildcard; get/list/watch only.
    if {'apiGroups': ['composition.krateo.io'], 'resources': ['*'], 'verbs': ['get', 'list', 'watch']} not in rl:
        f.append('the rule {apiGroups: [composition.krateo.io], resources: ["*"], verbs: [get, list, watch]} '
                 'is required by the platform-admin gate and is absent')
    f += [f'MISSING read: {m}' for m in ar.missing(rl, reads)]
    for r in rl:
        bad = WRITE & set(r.get('verbs', []))
        if bad:
            f.append(f'grants {sorted(bad)} on {r.get("resources")}')
        wild = '*' in r.get('resources', []) and not set(r.get('apiGroups', [])) <= WILDCARD_RESOURCE_GROUPS
        if 'secrets' in r.get('resources', []) or wild or '*' in r.get('apiGroups', []):
            f.append(f'grants secrets or a wildcard: {r}')
        if r.get('nonResourceURLs'):
            f.append(f'grants nonResourceURLs: {r}')
    if rl != ar.rules(reads):
        f.append('rendered rules differ from the derived rules (stale or hand-edited block): run '
                 'scripts/derive-admin-reads.py --write')
    return f


def check_exemptions():
    """The read exemption (see _admin_reads.py) is narrow and can fail in both directions, on the Access requests page's own render (with the Agent clients tab on)."""
    f = []
    docs = ar.render('access-requests-page')
    # (RESTAction, the one kind it exempts, a sibling kind of the same group that must still be derived)
    for ra_name, key, sibling in (('access-requests', ('identity.krateo.io', 'accessrequests'), 'accessrequestsubmissions'),
                                  ('agent-client-requests', ('identity.krateo.io', 'agentclientrequests'), 'agentclientrequestsubmissions')):
        label = f'{ra_name}: '
        only = [d for d in docs if d['kind'] != 'RESTAction' or d['metadata']['name'] == ra_name]
        reads, _, _, exempted, bad = ar.derive_docs(only)
        if key in reads or bad or [(e[1], e[2]) for e in exempted] != [key]:
            f.append(f'{label}the page chart\'s exemption is not honoured as declared: reads={sorted(reads)} exempted={exempted} bad={bad}')

        def derived(fn, ra_name=ra_name):
            d = copy.deepcopy(only)
            fn(next(x for x in d if x['kind'] == 'RESTAction' and x['metadata']['name'] == ra_name))
            r, _, _, _, b = ar.derive_docs(d)
            return r, b

        group, plural = key
        r, b = derived(lambda ra: ra['metadata']['annotations'].pop(ar.EXEMPT_ANN))
        if key not in r:
            f.append(f'{label}CONTROL FAILED: without the exemption the {plural} read is not derived (so the guard would not fail)')
        r, b = derived(lambda ra: ra['metadata']['annotations'].pop(ar.EXEMPT_REASON_ANN))
        if key not in r or not b:
            f.append(f'{label}CONTROL FAILED: an exemption with no reason must exempt nothing and be a finding')
        r, b = derived(lambda ra: ra['metadata']['annotations'].update({ar.EXEMPT_ANN: f'{group}/{plural},example.io/gadgets'}))
        if key in r or not any('example.io/gadgets' in x for x in b):
            f.append(f'{label}CONTROL FAILED: a stale exemption (nothing reads it) must be a finding')
        r, b = derived(lambda ra: ra['spec']['api'].append({'name': 'other', 'path': '/api/v1/namespaces/x/pods', 'verb': 'GET'}))
        if ('', 'pods') not in r or key in r:
            f.append(f'{label}CONTROL FAILED: the exemption must cover only {group}/{plural}, not another read of the same RESTAction')
        r, b = derived(lambda ra: ra['spec']['api'].append({'name': 'other', 'path': f'/apis/{group}/v1alpha1/namespaces/x/{sibling}', 'verb': 'GET'}))
        if (group, sibling) not in r:
            f.append(f'{label}CONTROL FAILED: a sibling kind of the exempt group must still be derived')
    return f


def main():
    argv = sys.argv[1:]
    repo = argv[argv.index('--repo') + 1] if '--repo' in argv else ar.REPO
    reads, dynamic, secrets = ar.derive(repo)
    print(f'derived {len(reads)} (group, resource) reads from {len(ar.charts())} charts; '
          f'{len(dynamic)} dynamic-GVR stages not covered by design; {len(secrets)} secret reads')
    fails = [f'a RESTAction reads Secrets: {s}' for s in secrets]
    fails += [f'bad read exemption: {b}' for b in ar.BAD_EXEMPTIONS]
    for ra, g, res, reason in ar.EXEMPTED:
        print(f'exempt: {ra} reads {g or "core"}/{res} outside admins-read: {reason}')
    fails += check_exemptions()

    name = 'x-admins-read'
    on = ar.render('portal', repo, ['adminGroupReadAccess=true', 'enableAdminUser=false'])
    role, bind = role_and_binding(on, name)
    found = check(role, bind, reads, name)
    fails += found
    cluster_admin = [d for d in on if d['kind'] == 'ClusterRoleBinding' and d['roleRef']['name'] == 'cluster-admin']
    if cluster_admin:
        fails.append('enableAdminUser=false must render no cluster-admin binding')

    off = ar.render('portal', repo, ['adminGroupReadAccess=false', 'enableAdminUser=false'])
    if role_and_binding(off, name) != (None, None):
        fails.append('adminGroupReadAccess=false must render no ClusterRole')
    both = ar.render('portal', repo, ['adminGroupReadAccess=false', 'enableAdminUser=true'])
    ca = [d for d in both if d['kind'] == 'ClusterRoleBinding' and d['roleRef']['name'] == 'cluster-admin']
    if len(ca) != 1 or ca[0]['subjects'][0]['name'] != 'admins':
        fails.append('enableAdminUser=true must still render its cluster-admin binding for admins')

    # Controls: every mutation must be caught, or the guard above proves nothing.
    if role is not None:
        def mut(fn):
            r = copy.deepcopy(role)
            fn(r['rules'])
            return check(r, bind, reads, name)
        incidents = lambda rl: next(r for r in rl if 'incidents' in r['resources'])
        controls = {
            'drop the incidents read': lambda rl: incidents(rl)['resources'].remove('incidents'),
            'drop the list verb': lambda rl: incidents(rl)['verbs'].remove('list'),
            'add delete': lambda rl: incidents(rl)['verbs'].append('delete'),
            'add secrets': lambda rl: rl.append({'apiGroups': [''], 'resources': ['secrets'], 'verbs': ['get']}),
            'add a wildcard': lambda rl: rl.append({'apiGroups': ['*'], 'resources': ['*'], 'verbs': ['get']}),
            'narrow a whole-kind read to resourceNames': lambda rl: incidents(rl).update(resourceNames=['x']),
            'drop the composition.krateo.io wildcard': lambda rl: rl.remove(
                next(r for r in rl if r['resources'] == ['*'])),
            'add a kind no page reads': lambda rl: rl.append(
                {'apiGroups': ['example.io'], 'resources': ['widgets'], 'verbs': ['get', 'list', 'watch']}),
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
