#!/usr/bin/env python3
"""
prove-share-by-name — the rights the "Share a composition" form writes, proved against a REAL apiserver (a kind cluster), as the people they are for.

NOT a CI check and not run on a laptop: it sets up, proves and tears down everything by itself on the cluster you name. It needs `kubectl`
and, for the persona taken from the chart, `helm`. It touches only objects named lg-share-* / lgshare*, in namespaces lg-share-a and lg-share-b,
and removes them at the end (also when a check fails). It refuses to run when the cluster already has any of those.

Usage:  prove-share-by-name.py --kubeconfig FILE --context NAME --portal-chart helm/portal  [--keep]
Both --kubeconfig and --context are required: nothing is taken from the environment. Exit code = failed checks.

WHO. People are IMPERSONATED (--as, --as-group); the caller needs the right to impersonate (a cluster administrator has it).
  lg-bob      holds only what a by-name Role gives (the three levels, one at a time)
  lg-carol    holds only what a one-kind Role gives (second scope)
  lg-limited  may create Roles and RoleBindings in lg-share-a and GET composition lgalpha: the apiserver must refuse her a grant of more
  lg-ta       a tenant administrator holding ONLY what the portal chart gives the admins group: the composition rules of rbac.admins-write
              (rendered from --portal-chart: create, patch, delete, no update) and its roles/rolebindings rules, plus read of the composition
              kinds and of RBAC (what rbac.admins-read aggregates: get, list, watch). A tenant's own role must hold at least that to share.
WHAT. Two stand-in composition kinds in group composition.krateo.io: lgwidgets (Widget) and lggadgets (Gadget); compositions lgalpha, lgbeta.
  By name (the form's Role): apiGroups [composition.krateo.io], resources [lgwidgets], resourceNames [lgalpha], verbs by level, ownerReference to
  the composition (no blockOwnerDeletion). One-kind (second scope): resources [lgwidgets] in one namespace, verbs get, list, watch (+ patch, delete
  by level), NO resourceNames, NO ownerReference, never create, never '*'.
Every line prints PASS/FAIL, the question asked and the apiserver's answer (status words), so the output is the evidence.
"""
import argparse
import json
import subprocess
import sys
import time

GROUP = 'composition.krateo.io'
NSA, NSB = 'lg-share-a', 'lg-share-b'
P = {'bob': 'lg-bob', 'carol': 'lg-carol', 'limited': 'lg-limited', 'ta': 'lg-ta'}
TA_GROUP = 'lg-share-admins'
ARGS = None
fails = []
lines = []


def kc(*a, as_user=None, groups=(), inp=None, check=False):
    cmd = ['kubectl', '--kubeconfig', ARGS.kubeconfig, '--context', ARGS.context]
    if as_user:
        cmd += ['--as', as_user] + [x for g in groups for x in ('--as-group', g)]
    cmd += list(a)
    p = subprocess.run(cmd, input=inp, capture_output=True, text=True)
    if check and p.returncode != 0:
        raise SystemExit(f'kubectl {" ".join(a)} failed:\n{p.stderr}')
    return p.returncode, (p.stdout + p.stderr).strip()


def say(ok, what, evidence=''):
    line = f'[{"PASS" if ok else "FAIL"}] {what}' + (f'  -> {evidence}' if evidence else '')
    print(line, flush=True)
    lines.append(line)
    if not ok:
        fails.append(what)


def word(out):
    """The status word of an answer, short enough to read in a log."""
    low = out.lower()
    for w in ('forbidden', 'not found', 'already exists', 'invalid', 'unauthorized'):
        if w in low:
            return w
    return (out.splitlines() or ['ok'])[0][:100]


def can(user, verb, res, ns=NSA, name=None, groups=()):
    """A real request as `user` through dry-run=server where it would write: authorized by the apiserver exactly as for real."""
    tgt = [f'{res}.{GROUP}'] + ([name] if name else [])
    if verb == 'get':
        rc, out = kc('get', *tgt, '-n', ns, '-o', 'name', as_user=user, groups=groups)
    elif verb == 'list':
        rc, out = kc('get', f'{res}.{GROUP}', '-n', ns, '-o', 'name', as_user=user, groups=groups)
    elif verb == 'watch':
        rc, out = kc('get', f'{res}.{GROUP}', '-n', ns, '--watch-only', '--request-timeout=2s', '-o', 'name', as_user=user, groups=groups)
        return ('forbidden' not in out.lower()), word(out)
    elif verb == 'patch':
        rc, out = kc('patch', *tgt, '-n', ns, '--type=merge', '-p', '{"metadata":{"labels":{"lg":"x"}}}', '--dry-run=server', as_user=user, groups=groups)
    elif verb == 'delete':
        rc, out = kc('delete', *tgt, '-n', ns, '--dry-run=server', as_user=user, groups=groups)
    elif verb == 'update':
        rc0, cur = kc('get', *tgt, '-n', ns, '-o', 'json')
        rc, out = kc('replace', '-f', '-', '--dry-run=server', as_user=user, groups=groups, inp=cur)
    elif verb == 'create':
        obj = {'apiVersion': f'{GROUP}/v1', 'kind': 'Widget' if res == 'lgwidgets' else 'Gadget', 'metadata': {'name': 'lg-new', 'namespace': ns}, 'spec': {}}
        rc, out = kc('create', '-f', '-', '--dry-run=server', as_user=user, groups=groups, inp=json.dumps(obj))
    else:
        raise ValueError(verb)
    return rc == 0, word(out)


def expect_can(user, verb, res, want, ns=NSA, name=None, groups=(), label=None):
    got = (None, '')
    for _ in range(6):     # RBAC caches settle within a second or two
        got = can(user, verb, res, ns, name, groups)
        if got[0] == want:
            break
        time.sleep(1)
    say(got[0] == want, label or f'{user} {verb} {res}{"/" + name if name else ""} in {ns}: {"allowed" if want else "refused"}', got[1])


def role(name, ns, rules, owner=None, labels=None):
    md = {'name': name, 'namespace': ns, 'labels': labels or {}}
    if owner:
        md['ownerReferences'] = [owner]
    return {'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'Role', 'metadata': md, 'rules': rules}


def binding(name, ns, user):
    return {'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'RoleBinding', 'metadata': {'name': name, 'namespace': ns},
            'roleRef': {'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'Role', 'name': name},
            'subjects': [{'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'User', 'name': user}]}


def apply(obj, as_user=None, groups=()):
    return kc('apply', '-f', '-', as_user=as_user, groups=groups, inp=json.dumps(obj))


def uid(res, name, ns=NSA):
    return kc('get', f'{res}.{GROUP}', name, '-n', ns, '-o', 'jsonpath={.metadata.uid}', check=True)[1]


def owner(res, kind, name, ns=NSA):
    return {'apiVersion': f'{GROUP}/v1', 'kind': kind, 'name': name, 'uid': uid(res, name, ns)}


def by_name(name, who, comp, verbs, ns=NSA, as_user=None, groups=()):
    """What the form writes: one Role and one RoleBinding for one composition, owned by it."""
    r = role(name, ns, [{'apiGroups': [GROUP], 'resources': ['lgwidgets'], 'resourceNames': [comp], 'verbs': verbs}],
             owner('lgwidgets', 'Widget', comp, ns), {'krateo.io/shared-composition': 'true'})
    rc, out = apply(r, as_user, groups)
    if rc:
        return rc, out
    return apply(binding(name, ns, who), as_user, groups)


def crd(plural, kind):
    return {'apiVersion': 'apiextensions.k8s.io/v1', 'kind': 'CustomResourceDefinition', 'metadata': {'name': f'{plural}.{GROUP}'},
            'spec': {'group': GROUP, 'scope': 'Namespaced', 'names': {'plural': plural, 'singular': plural[:-1], 'kind': kind, 'listKind': kind + 'List'},
                     'versions': [{'name': 'v1', 'served': True, 'storage': True, 'schema': {'openAPIV3Schema': {'type': 'object', 'x-kubernetes-preserve-unknown-fields': True}}}]}}


def comp(res, kind, name, ns):
    return {'apiVersion': f'{GROUP}/v1', 'kind': kind, 'metadata': {'name': name, 'namespace': ns}, 'spec': {}}


def chart_rules(portal):
    """The chart's own admin write rules, rendered: what a tenant administrator holds."""
    import yaml
    p = subprocess.run(['helm', 'template', 'portal', portal, '--show-only', 'templates/rbac.admins-write.yaml',
                        '--set', 'adminGroupWriteAccess=true', '--set', 'groups.admins[0]=' + TA_GROUP], capture_output=True, text=True)
    if p.returncode:
        raise SystemExit('helm template of rbac.admins-write failed:\n' + p.stderr)
    docs = [d for d in yaml.safe_load_all(p.stdout) if d and d.get('kind') == 'ClusterRole']
    rules = docs[0]['rules']
    keep = [r for r in rules if GROUP in r.get('apiGroups', []) or 'rbac.authorization.k8s.io' in r.get('apiGroups', [])]
    return keep


def setup():
    rc, out = kc('get', 'ns', NSA, NSB)
    if rc == 0:
        raise SystemExit('refusing: namespace lg-share-a or lg-share-b already exists')
    rc, out = kc('get', 'crd', f'lgwidgets.{GROUP}', f'lggadgets.{GROUP}')
    if rc == 0:
        raise SystemExit('refusing: the stand-in CRDs already exist')
    for ns in (NSA, NSB):
        kc('create', 'namespace', ns, check=True)
    for plural, kind in (('lgwidgets', 'Widget'), ('lggadgets', 'Gadget')):
        kc('apply', '-f', '-', inp=json.dumps(crd(plural, kind)), check=True)
    kc('wait', '--for=condition=Established', f'crd/lgwidgets.{GROUP}', f'crd/lggadgets.{GROUP}', '--timeout=60s', check=True)
    time.sleep(2)
    for res, kind, name, ns in (('lgwidgets', 'Widget', 'lgalpha', NSA), ('lgwidgets', 'Widget', 'lgbeta', NSA), ('lgwidgets', 'Widget', 'lgalpha', NSB),
                                ('lggadgets', 'Gadget', 'lggamma', NSA)):
        kc('apply', '-f', '-', inp=json.dumps(comp(res, kind, name, ns)), check=True)
    ta_rules = chart_rules(ARGS.portal_chart) + [
        {'apiGroups': [GROUP], 'resources': ['*'], 'verbs': ['get', 'list', 'watch']},                        # what rbac.admins-read aggregates for these kinds
        {'apiGroups': ['rbac.authorization.k8s.io'], 'resources': ['roles', 'rolebindings'], 'verbs': ['get', 'list', 'watch']}]
    kc('apply', '-f', '-', check=True, inp=json.dumps({'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'ClusterRole', 'metadata': {'name': 'lg-share-ta'}, 'rules': ta_rules}))
    kc('apply', '-f', '-', check=True, inp=json.dumps({'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'ClusterRoleBinding', 'metadata': {'name': 'lg-share-ta'},
        'roleRef': {'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'ClusterRole', 'name': 'lg-share-ta'},
        'subjects': [{'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'Group', 'name': TA_GROUP}]}))
    lim = role('lg-share-limited', NSA, [
        {'apiGroups': ['rbac.authorization.k8s.io'], 'resources': ['roles', 'rolebindings'], 'verbs': ['create', 'get', 'list']},
        {'apiGroups': [GROUP], 'resources': ['lgwidgets'], 'resourceNames': ['lgalpha'], 'verbs': ['get']}])
    apply(lim)
    apply(binding('lg-share-limited', NSA, P['limited']))
    return ta_rules


def teardown():
    kc('delete', 'clusterrolebinding/lg-share-ta', 'clusterrole/lg-share-ta', '--ignore-not-found')
    kc('delete', 'ns', NSA, NSB, '--ignore-not-found', '--wait=false')
    kc('delete', 'crd', f'lgwidgets.{GROUP}', f'lggadgets.{GROUP}', '--ignore-not-found', '--wait=false')


def prove_by_name():
    print('\n== By name: the three levels, one person (lg-bob), composition lgalpha only')
    bob = P['bob']
    for level, verbs in (('open', ['get']), ('change', ['get', 'patch']), ('delete', ['get', 'patch', 'delete'])):
        kc('delete', 'role/lg-share-bob', 'rolebinding/lg-share-bob', '-n', NSA, '--ignore-not-found')
        rc, out = by_name('lg-share-bob', bob, 'lgalpha', verbs)
        say(rc == 0, f'[{level}] the Role and RoleBinding are written (verbs {verbs})', word(out) if rc else '')
        want = {'get': True, 'patch': 'patch' in verbs, 'delete': 'delete' in verbs}
        for v, w in want.items():
            expect_can(bob, v, 'lgwidgets', w, name='lgalpha', label=f'[{level}] {v} lgalpha: {"allowed" if w else "refused"}')
        expect_can(bob, 'get', 'lgwidgets', False, name='lgbeta', label=f'[{level}] get lgbeta (another composition, same namespace): refused')
        expect_can(bob, 'list', 'lgwidgets', False, label=f'[{level}] list the kind: refused (resourceNames never gives list)')
        expect_can(bob, 'create', 'lgwidgets', False, label=f'[{level}] create: refused')
        expect_can(bob, 'get', 'lgwidgets', False, ns=NSB, name='lgalpha', label=f'[{level}] get lgalpha in the other namespace: refused')
        expect_can(bob, 'update', 'lgwidgets', False, name='lgalpha', label=f'[{level}] replace (PUT, verb update): refused. Documents the limit: the portal only PATCHes')

    print('\n== A composition deleted and created again under the same name gives the person nothing (ownerReference)')
    kc('delete', 'role/lg-share-bob', 'rolebinding/lg-share-bob', '-n', NSA, '--ignore-not-found')
    by_name('lg-share-bob', bob, 'lgalpha', ['get', 'patch', 'delete'])
    expect_can(bob, 'get', 'lgwidgets', True, name='lgalpha', label='before: bob may get lgalpha')
    kc('delete', 'lgwidgets.' + GROUP, 'lgalpha', '-n', NSA, check=True)
    kc('apply', '-f', '-', inp=json.dumps(comp('lgwidgets', 'Widget', 'lgalpha', NSA)), check=True)
    gone = False
    for _ in range(60):
        rc, _out = kc('get', 'role/lg-share-bob', '-n', NSA)
        if rc != 0:
            gone = True
            break
        time.sleep(1)
    say(gone, 'the Role of the deleted composition was garbage-collected (within 60 s)')
    expect_can(bob, 'get', 'lgwidgets', False, name='lgalpha', label='after: bob may NOT get the new lgalpha')

    print('\n== Revoke removes exactly one grant; two grants for one person do not overwrite each other')
    for c in ('lgalpha', 'lgbeta'):
        rc, out = by_name(f'lg-share-bob-{c}', bob, c, ['get'])
        say(rc == 0, f'grant {c}', word(out) if rc else '')
    rc, out = kc('get', 'roles', '-n', NSA, '-l', 'krateo.io/shared-composition=true', '-o', 'name')
    say(sorted(out.split()) == ['role.rbac.authorization.k8s.io/lg-share-bob-lgalpha', 'role.rbac.authorization.k8s.io/lg-share-bob-lgbeta'], 'two Roles exist, neither overwrote the other', ' '.join(out.split()))
    kc('delete', 'role/lg-share-bob-lgalpha', 'rolebinding/lg-share-bob-lgalpha', '-n', NSA)
    expect_can(bob, 'get', 'lgwidgets', False, name='lgalpha', label='after revoking lgalpha: refused')
    expect_can(bob, 'get', 'lgwidgets', True, name='lgbeta', label='lgbeta still allowed')
    kc('delete', 'role/lg-share-bob-lgbeta', 'rolebinding/lg-share-bob-lgbeta', '-n', NSA, '--ignore-not-found')


def prove_escalation():
    print('\n== The apiserver refuses a grant of more than the grantor holds')
    lim = P['limited']
    rc, out = by_name('lg-share-esc-open', 'lg-x', 'lgalpha', ['get'], as_user=lim)
    say(rc == 0, 'lg-limited (holds get on lgalpha) may grant get', word(out) if rc else '')
    rc, out = by_name('lg-share-esc-patch', 'lg-x', 'lgalpha', ['get', 'patch'], as_user=lim)
    say(rc != 0 and 'forbidden' in out.lower(), 'lg-limited may NOT grant patch (she holds none)', word(out))
    rc, out = by_name('lg-share-esc-beta', 'lg-x', 'lgbeta', ['get'], as_user=lim)
    say(rc != 0 and 'forbidden' in out.lower(), 'lg-limited may NOT grant get on lgbeta (she holds none)', word(out))
    kc('delete', 'role/lg-share-esc-open', 'rolebinding/lg-share-esc-open', '-n', NSA, '--ignore-not-found')

    print('\n== The tenant administrator, holding only what the chart gives')
    ta, g = P['ta'], (TA_GROUP,)
    for level, verbs in (('open', ['get']), ('change', ['get', 'patch']), ('delete', ['get', 'patch', 'delete'])):
        rc, out = by_name(f'lg-share-ta-{level}', 'lg-x', 'lgalpha', verbs, as_user=ta, groups=g)
        say(rc == 0, f'[{level}] the administrator may write the Role and RoleBinding', word(out) if rc else '')
        kc('delete', f'role/lg-share-ta-{level}', f'rolebinding/lg-share-ta-{level}', '-n', NSA, '--ignore-not-found')
    rc, out = by_name('lg-share-ta-update', 'lg-x', 'lgalpha', ['get', 'update'], as_user=ta, groups=g)
    say(rc != 0 and 'forbidden' in out.lower(), 'a Role naming `update` is REFUSED for the administrator (the chart gives no update)', word(out))
    kc('delete', 'role/lg-share-ta-update', 'rolebinding/lg-share-ta-update', '-n', NSA, '--ignore-not-found')
    expect_can(ta, 'update', 'lgwidgets', False, name='lgalpha', groups=g, label='the administrator cannot replace (PUT) a composition either')
    expect_can(ta, 'patch', 'lgwidgets', True, name='lgalpha', groups=g, label='the administrator can patch it (what the portal does)')


def prove_kind():
    print('\n== Second scope: every composition of ONE kind in ONE namespace (lg-carol), no names, no ownerReference')
    carol = P['carol']
    for level, extra in (('open', []), ('change', ['patch']), ('delete', ['patch', 'delete'])):
        kc('delete', 'role/lg-share-carol', 'rolebinding/lg-share-carol', '-n', NSA, '--ignore-not-found')
        r = role('lg-share-carol', NSA, [{'apiGroups': [GROUP], 'resources': ['lgwidgets'], 'verbs': ['get', 'list', 'watch'] + extra}], labels={'krateo.io/shared-kind': 'true'})
        rc, out = apply(r)
        apply(binding('lg-share-carol', NSA, carol))
        say(rc == 0, f'[{level}] Role written, verbs {["get", "list", "watch"] + extra}, no resourceNames, no ownerReference')
        for v, w in (('get', True), ('list', True), ('watch', True), ('patch', 'patch' in extra), ('delete', 'delete' in extra), ('create', False), ('update', False)):
            expect_can(carol, v, 'lgwidgets', w, name='lgalpha' if v in ('get', 'patch', 'delete', 'update') else None,
                       label=f'[{level}] {v} on a widget in {NSA}: {"allowed" if w else "refused"}')
        expect_can(carol, 'list', 'lggadgets', False, label=f'[{level}] a second kind (gadgets) in the same namespace: list refused')
        expect_can(carol, 'get', 'lggadgets', False, name='lggamma', label=f'[{level}] get a gadget: refused')
        expect_can(carol, 'list', 'lgwidgets', False, ns=NSB, label=f'[{level}] the same kind in another namespace: list refused')
        expect_can(carol, 'get', 'lgwidgets', False, ns=NSB, name='lgalpha', label=f'[{level}] get in the other namespace: refused')
    print('\n   What carol sees of the API, with no right on the CompositionDefinitions')
    rc, out = kc('auth', 'can-i', 'get', '/apis/composition.krateo.io', as_user=carol)
    print(f'   kubectl auth can-i get /apis/composition.krateo.io  ->  {out}')
    rc, out = kc('get', '--raw', f'/apis/{GROUP}/v1', as_user=carol)
    print(f'   GET /apis/{GROUP}/v1 as carol  ->  rc={rc} {out[:160].replace(chr(10), " ")}')
    say(rc == 0, 'carol can read the version document of the composition group (discovery), so the portal can find the kind')
    rc, out = kc('get', 'compositiondefinitions.core.krateo.io', '-A', as_user=carol)
    say(rc != 0, 'carol holds nothing on the CompositionDefinitions (the case this scope is for)', word(out))
    print('\n   A composition created AFTER the grant is covered (a kind-wide grant has no owner and no names)')
    # level at this point: delete (the last loop turn). Create a NEW composition, never seen before, and read it as carol.
    kc('apply', '-f', '-', inp=json.dumps(comp('lgwidgets', 'Widget', 'lgnew', NSA)), check=True)
    expect_can(carol, 'get', 'lgwidgets', True, name='lgnew', label='a composition created after the grant: carol may get it')
    expect_can(carol, 'patch', 'lgwidgets', True, name='lgnew', label='a composition created after the grant: carol may patch it (level delete)')
    expect_can(carol, 'get', 'lgwidgets', False, ns=NSB, name='lgnew', label='the new composition name in the other namespace: refused')
    print('\n   Revoke: delete the binding first, then the Role (the order the portal uses)')
    kc('delete', 'rolebinding/lg-share-carol', '-n', NSA, check=True)
    expect_can(carol, 'get', 'lgwidgets', False, name='lgnew', label='after the binding is gone: carol may NOT get the new composition (Role alone gives nothing)')
    kc('delete', 'role/lg-share-carol', '-n', NSA, check=True)
    for v in ('get', 'list', 'watch', 'patch', 'delete'):
        expect_can(carol, v, 'lgwidgets', False, name='lgalpha' if v in ('get', 'patch', 'delete') else None, label=f'after revoke: {v} refused')
    kc('delete', f'lgwidgets.{GROUP}', 'lgnew', '-n', NSA, '--ignore-not-found')
    print('\n   The tenant administrator writes a one-kind grant (escalation check)')
    ta, g = P['ta'], (TA_GROUP,)
    r = role('lg-share-ta-kind', NSA, [{'apiGroups': [GROUP], 'resources': ['lgwidgets'], 'verbs': ['get', 'list', 'watch', 'patch', 'delete']}])
    rc, out = apply(r, ta, g)
    say(rc == 0, 'the administrator may write a one-kind Role with get, list, watch, patch, delete', word(out) if rc else '')
    r['rules'][0]['verbs'] = ['get', 'list', 'watch', 'update']
    rc, out = apply(r, ta, g)
    say(rc != 0 and 'forbidden' in out.lower(), 'a one-kind Role naming update is refused for the administrator', word(out))
    rc, out = apply(role('lg-share-lim-kind', NSA, [{'apiGroups': [GROUP], 'resources': ['lgwidgets'], 'verbs': ['get', 'list', 'watch']}]), P['limited'])
    say(rc != 0 and 'forbidden' in out.lower(), 'lg-limited (get on one name only) may NOT grant list/watch on the whole kind', word(out))


def main():
    global ARGS
    ap = argparse.ArgumentParser()
    ap.add_argument('--kubeconfig', required=True)
    ap.add_argument('--context', required=True)
    ap.add_argument('--portal-chart', required=True)
    ap.add_argument('--keep', action='store_true')
    ARGS = ap.parse_args()
    print(f'cluster: context {ARGS.context}')
    try:
        rules = setup()
        print('tenant administrator holds (from the chart):')
        for r in rules:
            print('   ', json.dumps(r))
        prove_by_name()
        prove_escalation()
        prove_kind()
    finally:
        if not ARGS.keep:
            teardown()
    print(f'\n{len(lines) - len(fails)} of {len(lines)} checks passed')
    return len(fails)


if __name__ == '__main__':
    sys.exit(main())
