#!/usr/bin/env python3
"""test-admins-read — the `admins` group reads everything the cluster serves EXCEPT credentials, read-only.

The platform owner decided 2026-12-14 (reversing 2026-12-11) that admins read every served resource but credentials.
RBAC has no deny rule, so the rules are computed from API discovery by a Job (helm/portal/files/admins-read/compute.sh) that a
Kyverno GeneratingPolicy starts when a CRD is created or updated, and for every CRD that exists when the policy is created or
changed. (A Kyverno CEL policy cannot read discovery, and Kyverno 1.20 no longer runs the legacy ClusterPolicy that did.)
`adminGroupReadAccess` renders it for a platform that runs with enableAdminUser off. This guard has two halves:

  RENDER (helm template of the chart):
  1. the seeded ClusterRole has NO `rules` key (the Job owns it; helm's three-way merge never resets it);
  2. the ClusterRoleBinding targets only Group `admins` and the seeded role; with the deny-list or image unset the chart refuses;
  3. the policy is a GeneratingPolicy on CRD CREATE and UPDATE and nothing else, fills the role for the CRDs that exist when it is
     created (generateExisting), does not put a finished Job back (synchronize off), never blocks a CRD write (a GeneratingPolicy is registered as Ignore and has no failurePolicy field), and starts a Job, under the lowest free of 32 names, only while none is open (not deleted, not finished), whose ServiceAccount is the compute one, in the release namespace; a second policy, selected by a label on ConfigMap <role>-deny (the lists of the values), starts the same Job when the lists change;
  4. the Job's grant: read CRDs, and get/update/patch/escalate on ONLY this ClusterRole (resourceNames); get/delete on the 32 names a Job may take, get on the one deny ConfigMap; no Secret, no wildcard; Kyverno's background controller gets Jobs in the release namespace only, and CRD reads;
  5. no legacy kyverno.io/v1 policy and no Kyverno grant to write a ClusterRole;
  6. flag off: nothing renders; enableAdminUser on, flag off: the cluster-admin binding is unchanged.

  BEHAVIOUR (the REAL compute.sh run against a fake kubectl over fixtures, scripts/_admin_read_compute.py):
  7. the role gets exactly the readable top-level resources of the core group and of every served version of every group, get/list/watch,
     minus core secrets, every subresource (pods/exec, a VM console), every denied group; a version whose API is down adds nothing;
  8. a group served at several versions, each kind at its own version (composition.krateo.io), is covered at every version;
  9. a CRD that is established but not yet served is waited for: no write ever lacks it;
 10. a CRD that arrives while the Job computes is covered: the Job deletes its own Job after it wrote and BEFORE its last look at the CRDs, sees the change, computes and writes again; a stale writer is refused and read again; a current role is not rewritten; stale rules are replaced, never appended to;
     a CRD that never gets served makes the Job fail without writing.

Then it proves the checks can fail: each in-memory mutation of the render, and each edit of the script, must produce a finding.
A guard that has never been seen to fail is a guard that might not look.

Usage: test-admins-read.py [--repo DIR]   (DIR = another checkout, e.g. main, to see the guard fail there)
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--repo',))
import concurrent.futures
import copy
import json
import os
import re
import sys
import tempfile

import _admin_read_compute as cc
import _admin_reads as ar

ADMINS_GROUP = 'admins'
NAME = 'x-admins-read'
NS = ar.NS
WRITE = {'create', 'update', 'patch', 'delete', 'deletecollection', 'escalate', 'bind', 'impersonate', 'approve',
         'sign', 'use', '*'}
READ = ['get', 'list', 'watch']
JOBNAMES = [f'{NAME}-compute-{i}' for i in range(32)]
DENIED_GROUPS = ['generators.external-secrets.io', 'k8s.keycloak.org', 'oidc.authn.krateo.io', 'ldap.authn.krateo.io',
                 'oauth.authn.krateo.io']
DENY_CORE = ['secrets']


def fixture():
    """A served API: core with the cases that must be dropped, kinds at several versions, a denied group, a CRD group."""
    core = cc.res('pods', 'configmaps', 'secrets', 'namespaces', extra=[
        {'name': 'pods/exec', 'verbs': ['create', 'get']}, {'name': 'pods/log', 'verbs': ['get']},
        {'name': 'bindings', 'verbs': ['create']}, {'name': 'serviceaccounts/token', 'verbs': ['create']}])
    groups = {
        # each blueprint kind at its own version: the preferred version lists one kind only
        'composition.krateo.io': {'v0-1-107': cc.res('observabilities'), 'v1-8-304': cc.res('portals'), 'v2-0-1': cc.res('vclusters', 'tenants')},
        'kyverno.io': {'v2': cc.res('policyexceptions'), 'v1': cc.res('clusterpolicies', 'policies')},
        'apps': {'v1': cc.res('deployments')},
        'external-secrets.io': {'v1': cc.res('externalsecrets', 'secretstores')},
        'basic.authn.krateo.io': {'v1': cc.res('users')},
        'late.example.com': {'v1': cc.res('widgets', extra=[{'name': 'widgets/console', 'verbs': ['get']}, {'name': 'approvals', 'verbs': ['create']}])},
        'metrics.k8s.io': {'v1beta1': None},      # an aggregated API that is down
        'k8s.keycloak.org': {'v2': cc.res('keycloaks')},
        'oidc.authn.krateo.io': {'v1alpha1': cc.res('oidcconfigs')},
        'generators.external-secrets.io': {'v1': cc.res('passwords')},
    }
    crds = [cc.crd('composition.krateo.io', p) for p in ('observabilities', 'portals', 'vclusters', 'tenants')] + \
           [cc.crd('late.example.com', 'widgets'), cc.crd('external-secrets.io', 'externalsecrets'),
            cc.crd('k8s.keycloak.org', 'keycloaks')]
    return cc.cluster(core, groups, crds)


def expected(state, deny_groups=DENIED_GROUPS, deny_core=DENY_CORE):
    """The {(group, resource)} the role must grant, computed here from the fixture, independently of the script."""
    readable = lambda rs: {r['name'] for r in rs if '/' not in r['name'] and ({'get', 'list'} & set(r.get('verbs', [])))}  # noqa: E731
    out = {('', n) for n in readable(state['api_v1']['resources']) if n not in deny_core}
    for g in state['apis']['groups']:
        if g['name'] in deny_groups:
            continue
        for v in g['versions']:
            doc = state['group_versions'].get(v['groupVersion'])
            out |= {(g['name'], n) for n in readable(doc['resources'])} if doc else set()
    return out


def behaviour(script=None):
    """The findings of the compute script over the scenarios (the real script, a fake kubectl)."""
    f = []

    def run(state, **kw):
        return cc.run(state, kw.pop('deny_groups', DENIED_GROUPS), kw.pop('deny_core', DENY_CORE), script=script, role=NAME, **kw)

    if "trap '' TERM" not in open(script or cc.SCRIPT, encoding='utf-8').read():
        f.append('the pod must ignore TERM: it outlives its deleted Job for the last look at the CRDs')
    # 7, 8: the whole computation
    st = fixture()
    rc, out, rules, log = run(st)
    if rc != 0:
        return [f'the script failed on the fixture: {out[-300:]}']
    want = expected(st)
    got = cc.granted(rules)
    if want - got:
        f.append(f'kinds the cluster serves that the role would not cover: {sorted(want - got)}')
    if got - want:
        f.append(f'kinds the role would cover that it must not: {sorted(got - want)}')
    if any(r['verbs'] != READ for r in rules or []) or not rules:
        f.append(f'every rule must be exactly {READ}, got {[r["verbs"] for r in rules or []]}')
    if any(set(r) - {'apiGroups', 'resources', 'verbs'} for r in rules or []):
        f.append('a rule carries resourceNames or nonResourceURLs')
    if ('', 'secrets') in got or any(g in DENIED_GROUPS for g, _ in got):
        f.append('the role reaches core secrets or a denied group')
    if any('/' in r for _, r in got):
        f.append('the role reaches a subresource')
    if sum(1 for r in rules or [] if r['apiGroups'] == ['']) != 1:
        f.append('the core group must be exactly one rule')
    # the Job closes (deletes its own Job) after the write and BEFORE its last look at the CRDs: that order is what loses no event
    if not closes_before_last_look(log):
        f.append(f'the Job must delete its own Job after it wrote and before its last look at the CRDs, got {log[-6:]}')
    # a different deny-list is honoured (the lists are the values', not the script's)
    rc, out, rules2, _ = run(st, deny_groups=['apps'], deny_core=['secrets', 'configmaps'])
    g2 = cc.granted(rules2)
    if ('apps', 'deployments') in g2 or ('', 'configmaps') in g2 or ('k8s.keycloak.org', 'keycloaks') not in g2:
        f.append('the deny-lists come from the environment: apps and configmaps denied, keycloak (now not denied) kept')
    # 9: established CRD not yet served: no write lacks it
    st = fixture()
    st['lag'] = 2
    st['lag_groups'] = ['late.example.com']
    rc, out, rules, log = run(st)
    writes = [x for x in log if x.startswith('replace ')]
    if rc != 0 or not writes or any('late.example.com' not in w for w in writes):
        f.append(f'a CRD established but not yet in discovery must be waited for, not written without (rc {rc}, writes {len(writes)})')
    # a CRD that never becomes served: fail, never write
    st = fixture()
    st['lag'] = 10 ** 6
    st['lag_groups'] = ['late.example.com']
    rc, out, rules, log = run(st)
    if rc == 0 or [x for x in log if x.startswith('replace ')]:
        f.append(f'a CRD never served must fail the Job without writing (rc {rc})')
    # a denied CRD that is not served is not waited for
    st = fixture()
    st['apis']['groups'] = [g for g in st['apis']['groups'] if g['name'] != 'k8s.keycloak.org']
    rc, out, rules, log = run(st)
    if rc != 0:
        f.append('an established CRD of a DENIED group that is not served must not hold the Job')
    # an established CRD with no served version is never in discovery: it must not hold the Job
    st = fixture()
    st['crds'].append(cc.crd('unserved.example.com', 'ghosts', served=False))
    rc, out, rules, log = run(st)
    if rc != 0 or want - cc.granted(rules):
        f.append(f'an established CRD that serves no version must not hold the Job (rc {rc})')
    # 10: a CRD arriving while the Job computes
    st = fixture()
    nxt = fixture()
    nxt['crds'].append(cc.crd('new.example.com', 'gadgets'))
    nxt['apis']['groups'].append({'name': 'new.example.com', 'preferredVersion': {'groupVersion': 'new.example.com/v1', 'version': 'v1'},
                                  'versions': [{'groupVersion': 'new.example.com/v1', 'version': 'v1'}]})
    nxt['group_versions']['new.example.com/v1'] = {'resources': cc.res('gadgets')}
    st['events'] = [{'after_writes': 1, 'crds': nxt['crds'], 'apis': nxt['apis'], 'group_versions': nxt['group_versions']}]
    rc, out, rules, log = run(st)
    nwrites = len([x for x in log if x.startswith('replace ')])
    if nwrites != 2 or ('new.example.com', 'gadgets') not in cc.granted(rules) or not closes_before_last_look(log):
        f.append(f'a CRD that arrives while the Job computes must be covered (close, look, write again): writes {nwrites}')
    # a deny-list change while the Job computes is seen by its last look (the ConfigMap is in the fingerprint) and computed again
    st = fixture()
    st['cm_events'] = [{'after_reads': 3, 'data': {'DENY_GROUPS': json.dumps(DENIED_GROUPS + ['apps']), 'DENY_CORE': json.dumps(DENY_CORE)}}]
    rc, out, rules, log = run(st)
    if rc != 0 or ('apps', 'deployments') in cc.granted(rules) or not closes_before_last_look(log):
        f.append(f'a deny-list change while the Job computes must be computed again, not lost (rc {rc})')
    # a stale writer is refused and reads again
    st = fixture()
    st['conflicts'] = 2
    rc, out, rules, log = run(st)
    if rc != 0 or want - cc.granted(rules) or log.count('replace-conflict') != 2:
        f.append(f'a refused write (Conflict) must be read again and retried (rc {rc})')
    # under churn a Job can be refused many times (a Job found with 9 refusals in 53 on kind): it never gives up, a give-up loses its event
    st = fixture()
    st['conflicts'] = 25
    rc, out, rules, log = run(st)
    if rc != 0 or want - cc.granted(rules) or log.count('replace-conflict') != 25:
        f.append(f'a Job refused many times in a row must keep reading and writing until it is accepted, never give up (rc {rc})')
    # another writer changes the role between the read and the write: the write is refused, not applied over it
    st = fixture()
    st['interfere'] = 1
    rc, out, rules, log = run(st)
    if rc != 0 or log.count('replace-stale') != 1 or want - cc.granted(rules):
        f.append(f'a write over a role another writer changed meanwhile must be refused and read again (rc {rc}, refused {log.count("replace-stale")})')
    # a current role is not rewritten; stale rules are replaced
    st = fixture()
    rc, out, rules, log = run(st)
    rc2, out2, rules2, log2 = run(st, initial_rules=rules)
    if [x for x in log2 if x.startswith('replace ')]:
        f.append('a role that is already current must not be written again')
    rc3, _, rules3, _ = run(st, initial_rules=[{'apiGroups': ['*'], 'resources': ['*'], 'verbs': ['*']}])
    if rules3 != rules:
        f.append(f'stale rules must be replaced, never appended to: {rules3}')
    # the note a failed run left on the role goes with the next good write, even when the rules did not change
    info = {}
    st = fixture()
    rc, _, rules, _ = run(st)
    run(st, initial_rules=rules, annotations={'krateo.io/compute-error': 'exit 1: x'}, info=info)
    if 'krateo.io/compute-error' in ((info.get('role') or {}).get('metadata') or {}).get('annotations', {}):
        f.append('a good write must remove the compute-error note from the role')
    # a Job that fails frees its name and says so on the role; the next good run removes it
    st = fixture()
    st['lag'] = 10 ** 6
    st['lag_groups'] = ['late.example.com']
    rc, out, rules, log = run(st)
    if not any(x.startswith('annotate clusterrole') and 'krateo.io/compute-error' in x for x in log) or not any(x.startswith('delete job') for x in log):
        f.append('a failing Job must delete its own Job and annotate the role with krateo.io/compute-error')
    return f


def closes_before_last_look(log):
    """After every write, the Job deletes its Job before it reads the CRDs again."""
    for i, x in enumerate(log):
        if x.startswith('replace '):
            rest = log[i + 1:]
            d = next((k for k, y in enumerate(rest) if y.startswith('delete job')), None)
            g = next((k for k, y in enumerate(rest) if y == 'get-crds'), None)
            if d is None or (g is not None and g < d):
                return False
    return True


def role_and_binding(docs, name):
    role = next((d for d in docs if d['kind'] == 'ClusterRole' and d['metadata']['name'] == name), None)
    bind = next((d for d in docs if d['kind'] == 'ClusterRoleBinding' and d['metadata']['name'] == name), None)
    return role, bind


def pick(docs, kind, name):
    return next((d for d in docs if d['kind'] == kind and d['metadata']['name'] == name), None)


def check(docs, name, script_text):
    f = []
    role, bind = role_and_binding(docs, name)
    if role is None:
        return [f'no ClusterRole {name} rendered with adminGroupReadAccess=true']
    # 1
    if 'rules' in role:
        f.append(f'ClusterRole {name} must be seeded WITHOUT `rules` (the Job owns them), got {role["rules"]}')
    # 2
    if bind is None:
        f.append(f'no ClusterRoleBinding {name} rendered')
    else:
        if [(s.get('kind'), s.get('name'), s.get('apiGroup')) for s in bind.get('subjects') or []] != \
                [('Group', ADMINS_GROUP, 'rbac.authorization.k8s.io')]:
            f.append(f'ClusterRoleBinding {name} must bind exactly Group {ADMINS_GROUP}, got {bind.get("subjects")}')
        if (bind['roleRef'].get('kind'), bind['roleRef'].get('name')) != ('ClusterRole', name):
            f.append(f'ClusterRoleBinding {name} must reference ClusterRole {name}, got {bind["roleRef"]}')
    # 5: nothing legacy
    if any(d['kind'] == 'ClusterPolicy' or str(d.get('apiVersion', '')).startswith('kyverno.io/') for d in docs
           if 'admins-read' in d['metadata'].get('name', '')):
        f.append('a legacy kyverno.io policy is rendered: Kyverno 1.20 does not run it')
    if pick(docs, 'ClusterRole', name + '-kyverno') is None or any(
            set(r['verbs']) & WRITE for r in pick(docs, 'ClusterRole', name + '-kyverno')['rules']):
        f.append(f'ClusterRole {name}-kyverno must exist and only read (the trigger kind): Kyverno never writes a ClusterRole')
    # 3: the policies: one on CRDs, one on the deny-list ConfigMap, both starting the SAME Job
    pol = pick(docs, 'GeneratingPolicy', name)
    dpol = pick(docs, 'GeneratingPolicy', name + '-deny')
    if pol is None:
        return f + [f'no GeneratingPolicy {name} rendered: nothing computes the role']
    if dpol is None:
        f.append(f'no GeneratingPolicy {name}-deny rendered: a change of the deny-lists would recompute only where a policy change re-runs a policy')
    for pl in (pol, dpol):
        if pl is None:
            continue
        pn = pl['metadata']['name']
        if pl['apiVersion'] != 'policies.kyverno.io/v1':
            f.append(f'{pn} must be policies.kyverno.io/v1, got {pl["apiVersion"]}')
        spec = pl['spec']
        ev = spec.get('evaluation') or {}
        if (ev.get('generateExisting') or {}).get('enabled') is not True:
            f.append(f'{pn}: generateExisting must be on: the role is filled for what exists when the policy is created or changed (install, upgrade)')
        if (ev.get('synchronize') or {}).get('enabled') is not False:
            f.append(f'{pn}: synchronize must be off: a finished Job must not be put back')
        if 'failurePolicy' in spec:
            f.append(f'{pn}: a GeneratingPolicy has no failurePolicy (the apiserver refuses the field; Kyverno registers its webhook as Ignore, which is what keeps a Kyverno outage from blocking a write)')
        if [g['expression'] for g in spec.get('generate') or []] != [f'generator.Apply("{NS}", variables.job)']:
            f.append(f'{pn} must generate only the Job, in {NS}: {spec.get("generate")}')
        jobx = next((v['expression'] for v in spec.get('variables') or [] if v['name'] == 'job'), '')
        for need, why in ((f'"serviceAccountName": dyn("{name}-compute")', 'run as the compute ServiceAccount'),
                          ('"/scripts/compute.sh"', 'run the script'), (f'"ROLE"), "value": dyn("{name}")', 'name the role'),
                          (f'"name": dyn("{name}-compute-" + string(variables.free[0]))', 'carry the lowest free name'),
                          (f'"JOB"), "value": dyn("{name}-compute-" + string(variables.free[0]))', 'know its own name (it deletes itself to close)'),
                          (f'"DENY_CM"), "value": dyn("{name}-deny")', 'name the ConfigMap with the deny-lists'),
                          (f'"NAMESPACE"), "value": dyn("{NS}")', 'know its namespace'),
                          ('"terminationGracePeriodSeconds": dyn(120)', 'outlive its Job for the last look'),
                          ('"runAsNonRoot": dyn(true)', 'run unprivileged'), ('"allowPrivilegeEscalation": dyn(false)', 'forbid privilege escalation')):
            if need not in jobx:
                f.append(f'{pn}: the Job must {why}')
        if any(x in jobx for x in ('secretKeyRef', 'secretName', '"secret"')):
            f.append(f'{pn}: the Job template mounts or reads a Secret')
        vx = {v['name']: v['expression'] for v in spec.get('variables') or []}
        if 'deletionTimestamp' not in vx.get('open', '') or '"Complete", "Failed"' not in vx.get('open', '') \
                or 'variables.open || size(variables.free) == 0 ? []' not in jobx:
            f.append(f'{pn}: a Job is started only while none is open (not deleted, not finished)')
        if f'!variables.mine.exists(j, j.metadata.name == "{name}-compute-" + string(i))' not in vx.get('free', '') or '[0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31]' not in vx.get('free', ''):
            f.append(f'{pn}: a new Job takes the lowest of 32 names no Job holds (so a closed Job that lingers never holds it up)')
    spec = pol['spec']
    rr = (spec.get('matchConstraints') or {}).get('resourceRules') or []
    if rr != [{'apiGroups': ['apiextensions.k8s.io'], 'apiVersions': ['v1'], 'operations': ['CREATE', 'UPDATE'], 'resources': ['customresourcedefinitions']}]:
        f.append(f'the policy must fire on CustomResourceDefinition CREATE and UPDATE and nothing else (an APIService trigger is inert under Kyverno\'s default resourceFilters), got {rr}')
    if dpol is not None:
        mc = dpol['spec'].get('matchConstraints') or {}
        if mc.get('resourceRules') != [{'apiGroups': [''], 'apiVersions': ['v1'], 'operations': ['CREATE', 'UPDATE'], 'resources': ['configmaps']}] \
                or mc.get('objectSelector') != {'matchLabels': {'krateo.io/admins-read-deny': 'true'}}:
            f.append(f'{name}-deny must fire on ConfigMap CREATE/UPDATE selected by the label krateo.io/admins-read-deny (never on every ConfigMap), got {mc}')
    dcm = pick(docs, 'ConfigMap', name + '-deny')
    if dcm is None or json.loads(dcm['data'].get('DENY_GROUPS', 'null')) != DENIED_GROUPS_VALUES or json.loads(dcm['data'].get('DENY_CORE', 'null')) != DENY_CORE \
            or (dcm['metadata'].get('labels') or {}).get('krateo.io/admins-read-deny') != 'true' or dcm['metadata'].get('namespace') != NS:
        f.append(f'ConfigMap {name}-deny must carry the deny-lists of the values, the selector label, in {NS}')
    cm = pick(docs, 'ConfigMap', name + '-compute-script')
    if cm is None or cm['data'].get('compute.sh') != script_text:
        f.append(f'ConfigMap {name}-compute-script must carry compute.sh as it is in the repo')
    # 4: the Job's grant
    comp = pick(docs, 'ClusterRole', name + '-compute')
    want = [{'apiGroups': ['apiextensions.k8s.io'], 'resources': ['customresourcedefinitions'], 'verbs': ['get', 'list']},
            {'apiGroups': ['rbac.authorization.k8s.io'], 'resources': ['clusterroles'], 'resourceNames': [name], 'verbs': ['get', 'update', 'patch', 'escalate']}]
    if comp is None or comp['rules'] != want:
        f.append(f'the Job may only read CRDs and get/update/patch/escalate ClusterRole {name} (resourceNames), got {(comp or {}).get("rules")}')
    cb = pick(docs, 'ClusterRoleBinding', name + '-compute')
    if cb is None or cb['roleRef']['name'] != name + '-compute' or [(s['kind'], s['name']) for s in cb['subjects']] != [('ServiceAccount', name + '-compute')]:
        f.append('the compute ClusterRole must be bound to the compute ServiceAccount only')
    jr = pick(docs, 'Role', name + '-compute')
    if jr is None or jr['rules'] != [{'apiGroups': ['batch'], 'resources': ['jobs'], 'resourceNames': JOBNAMES, 'verbs': ['get', 'delete']},
                                     {'apiGroups': [''], 'resources': ['configmaps'], 'resourceNames': [name + '-deny'], 'verbs': ['get']}]:
        f.append(f'the Job may only get/delete its own 32 Job names and get the one deny ConfigMap (resourceNames), got {(jr or {}).get("rules")}')
    ky = pick(docs, 'Role', name + '-kyverno-jobs')
    if ky is None or ky['rules'] != [{'apiGroups': ['batch'], 'resources': ['jobs'], 'verbs': ['get', 'list', 'create', 'patch']}] or ky['metadata'].get('namespace') != NS:
        f.append(f'Kyverno gets Jobs by a Role in {NS} (get, list, create, patch), got {(ky or {}).get("rules")}')
    kc = pick(docs, 'ClusterRole', name + '-kyverno')
    if kc is not None and kc['rules'] != [{'apiGroups': ['apiextensions.k8s.io'], 'resources': ['customresourcedefinitions'], 'verbs': ['get', 'list', 'watch']}]:
        f.append(f'the aggregated Kyverno grant must be the CRD read and nothing else, got {kc["rules"]}')
    lab = (kc or {'metadata': {}})['metadata'].get('labels') or {}
    for c in ('background', 'admission', 'reports'):
        if lab.get(f'rbac.kyverno.io/aggregate-to-{c}-controller') != 'true':
            f.append(f'the CRD read must be aggregated into the {c} controller')
    # no Secret, no wildcard anywhere in what this feature grants
    mine = [d for d in docs if d['kind'] in ('ClusterRole', 'Role') and d['metadata']['name'] in (name + '-compute', name + '-kyverno-jobs', name + '-kyverno')]
    for d in mine:
        for r in d.get('rules') or []:
            if 'secrets' in r.get('resources', []) or '*' in r.get('resources', []) or '*' in r.get('apiGroups', []):
                f.append(f'{d["metadata"]["name"]} grants secrets or a wildcard: {r}')
    return f


DENIED_GROUPS_VALUES = None


def render_fails(extra):
    try:
        ar.render('portal', ar.REPO, extra)
    except SystemExit as e:
        return str(e)
    return None


def main():
    global DENIED_GROUPS_VALUES
    argv = sys.argv[1:]
    repo = argv[argv.index('--repo') + 1] if '--repo' in argv else ar.REPO
    script_path = os.path.join(repo, 'helm', 'portal', 'files', 'admins-read', 'compute.sh')
    fails = []
    DENIED_GROUPS_VALUES = DENIED_GROUPS
    sets = ['adminGroupReadAccess=true', 'enableAdminUser=false', 'adminReadDenyGroups={%s}' % ','.join(DENIED_GROUPS)]
    on = ar.render('portal', repo, sets)
    script_text = open(script_path, encoding='utf-8').read() if os.path.exists(script_path) else ''
    found = check(on, NAME, script_text)
    fails += found
    if [d for d in on if d['kind'] == 'ClusterRoleBinding' and d['roleRef']['name'] == 'cluster-admin']:
        fails.append('enableAdminUser=false must render no cluster-admin binding')
    behav = behaviour(script_path) if os.path.exists(script_path) else ['compute.sh is missing']
    fails += behav

    # 6: flag off / admin user on
    off = ar.render('portal', repo, ['adminGroupReadAccess=false', 'enableAdminUser=false'])
    if role_and_binding(off, NAME) != (None, None) or any('admins-read' in d['metadata'].get('name', '') for d in off):
        fails.append('adminGroupReadAccess=false must render nothing of the admins read role')
    both = ar.render('portal', repo, ['adminGroupReadAccess=false', 'enableAdminUser=true'])
    ca = [d for d in both if d['kind'] == 'ClusterRoleBinding' and d['roleRef']['name'] == 'cluster-admin']
    if len(ca) != 1 or ca[0]['subjects'][0]['name'] != ADMINS_GROUP:
        fails.append('enableAdminUser=true must still render its cluster-admin binding for admins')

    # 2: the deny-list and the image are required: unset and the chart refuses to render (it never renders an unfiltered role).
    if repo == ar.REPO:
        for label, extra in (('no denied groups', ['adminReadDenyGroups=null']),
                             ('secrets not denied', ['adminReadDenyCoreResources={}']),
                             ('no image', ['adminReadImage=']),):
            if render_fails(['adminGroupReadAccess=true'] + extra) is None:
                fails.append(f'with {label} the chart must refuse to render')

    # Controls: every mutation must be caught, or the guard above proves nothing.
    if not found and not behav:
        def mut(fn):
            d = copy.deepcopy(on)
            fn(d)
            return check(d, NAME, script_text)

        def get(d, kind, nm=NAME):
            return next(x for x in d if x['kind'] == kind and x['metadata']['name'] == nm)

        def var(d, n):
            return next(v for v in get(d, 'GeneratingPolicy')['spec']['variables'] if v['name'] == n)

        def vsub(n, old, new):
            def fn(d):
                v = var(d, n)
                assert old in v['expression'], f'mutation target {old!r} not in variable {n}'
                v['expression'] = v['expression'].replace(old, new)
            return fn

        controls = {
            'seed the role with the old */* rule': lambda d: get(d, 'ClusterRole').update(rules=[{'apiGroups': ['*'], 'resources': ['*'], 'verbs': READ}]),
            'seed the role with an empty rules list': lambda d: get(d, 'ClusterRole').update(rules=[]),
            'change the subject to another group': lambda d: get(d, 'ClusterRoleBinding')['subjects'][0].update(name='devs'),
            'change the subject to a user': lambda d: get(d, 'ClusterRoleBinding')['subjects'][0].update(kind='User'),
            'add a subject': lambda d: get(d, 'ClusterRoleBinding')['subjects'].append({'kind': 'Group', 'name': 'system:authenticated', 'apiGroup': 'rbac.authorization.k8s.io'}),
            'point the binding at another role': lambda d: get(d, 'ClusterRoleBinding')['roleRef'].update(name='cluster-admin'),
            'drop the policy': lambda d: d.remove(get(d, 'GeneratingPolicy')),
            'the legacy ClusterPolicy comes back': lambda d: d.append({'apiVersion': 'kyverno.io/v1', 'kind': 'ClusterPolicy', 'metadata': {'name': NAME}, 'spec': {}}),
            'trigger on CREATE only': lambda d: get(d, 'GeneratingPolicy')['spec']['matchConstraints']['resourceRules'][0].update(operations=['CREATE']),
            'trigger on every Namespace too': lambda d: get(d, 'GeneratingPolicy')['spec']['matchConstraints']['resourceRules'].append(
                {'apiGroups': [''], 'apiVersions': ['v1'], 'operations': ['CREATE'], 'resources': ['namespaces']}),
            'add an inert APIService trigger': lambda d: get(d, 'GeneratingPolicy')['spec']['matchConstraints']['resourceRules'].append(
                {'apiGroups': ['apiregistration.k8s.io'], 'apiVersions': ['v1'], 'operations': ['CREATE', 'UPDATE'], 'resources': ['apiservices']}),
            'no fill of the CRDs that exist when the policy is created': lambda d: get(d, 'GeneratingPolicy')['spec']['evaluation']['generateExisting'].update(enabled=False),
            'synchronize on (a finished Job comes back)': lambda d: get(d, 'GeneratingPolicy')['spec']['evaluation']['synchronize'].update(enabled=True),
            'a failurePolicy field (refused by the apiserver)': lambda d: get(d, 'GeneratingPolicy')['spec'].update(failurePolicy='Fail'),
            'the Job runs as another ServiceAccount': vsub('job', f'dyn("{NAME}-compute")', 'dyn("default")'),
            'the Job runs as root': vsub('job', '"runAsNonRoot": dyn(true)', '"runAsNonRoot": dyn(false)'),
            'the Job reads its deny-lists from another ConfigMap': vsub('job', f'"DENY_CM"), "value": dyn("{NAME}-deny")', '"DENY_CM"), "value": dyn("other")'),
            'the Job may read every ConfigMap': lambda d: get(d, 'Role', NAME + '-compute')['rules'][1].pop('resourceNames'),
            'a denied group is dropped from the deny ConfigMap': lambda d: get(d, 'ConfigMap', NAME + '-deny')['data'].update(DENY_GROUPS='["x.example.com"]'),
            'secrets are not denied': lambda d: get(d, 'ConfigMap', NAME + '-deny')['data'].update(DENY_CORE='[]'),
            'the deny ConfigMap loses its selector label': lambda d: get(d, 'ConfigMap', NAME + '-deny')['metadata']['labels'].clear(),
            'no policy watches the deny-lists': lambda d: d.remove(get(d, 'GeneratingPolicy', NAME + '-deny')),
            'the deny policy fires on every ConfigMap': lambda d: get(d, 'GeneratingPolicy', NAME + '-deny')['spec']['matchConstraints'].pop('objectSelector'),
            'the deny policy fires on CREATE only': lambda d: get(d, 'GeneratingPolicy', NAME + '-deny')['spec']['matchConstraints']['resourceRules'][0].update(operations=['CREATE']),
            'the deny policy is not filled at install': lambda d: get(d, 'GeneratingPolicy', NAME + '-deny')['spec']['evaluation']['generateExisting'].update(enabled=False),
            'the Job mounts a Secret': vsub('job', '"emptyDir": dyn({})', '"secret": dyn({})'),
            'a Job is started whatever is open (a pile of Jobs)': vsub('job', 'variables.open ||', 'false ||'),
            'a deleted Job still counts as open (its event is lost)': vsub('open', '!has(j.metadata.deletionTimestamp)', 'true'),
            'a finished Job counts as open': vsub('open', '"Complete", "Failed"', '"X"'),
            'a new Job must have the name of one already there': vsub('free', '!variables.mine.exists', 'variables.mine.exists'),
            'only one name (a closing Job holds the trigger up)': vsub('free', '[0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31]', '[0]'),
            'the Job may not outlive its Job for the last look': vsub('job', '"terminationGracePeriodSeconds": dyn(120)', '"terminationGracePeriodSeconds": dyn(1)'),
            'the Job may write every clusterrole': lambda d: get(d, 'ClusterRole', NAME + '-compute')['rules'][1].pop('resourceNames'),
            'the Job may delete the role': lambda d: get(d, 'ClusterRole', NAME + '-compute')['rules'][1]['verbs'].append('delete'),
            'the Job loses escalate (cannot write a role that grants more than it holds)': lambda d: get(d, 'ClusterRole', NAME + '-compute')['rules'][1]['verbs'].remove('escalate'),
            'the Job may read secrets': lambda d: get(d, 'ClusterRole', NAME + '-compute')['rules'].append({'apiGroups': [''], 'resources': ['secrets'], 'verbs': ['get']}),
            'the Job may write CRDs': lambda d: get(d, 'ClusterRole', NAME + '-compute')['rules'][0]['verbs'].append('update'),
            'the compute role is bound to every ServiceAccount': lambda d: get(d, 'ClusterRoleBinding', NAME + '-compute')['subjects'].append(
                {'kind': 'ServiceAccount', 'name': 'default', 'namespace': NS}),
            'the Job may delete every Job': lambda d: get(d, 'Role', NAME + '-compute')['rules'][0].pop('resourceNames'),
            'the Job may delete only one name': lambda d: get(d, 'Role', NAME + '-compute')['rules'][0]['resourceNames'].pop(),
            'the Job may create Jobs': lambda d: get(d, 'Role', NAME + '-compute')['rules'][0]['verbs'].append('create'),
            'Kyverno gets Jobs cluster-wide': lambda d: get(d, 'Role', NAME + '-kyverno-jobs')['metadata'].pop('namespace'),
            'Kyverno may delete Jobs': lambda d: get(d, 'Role', NAME + '-kyverno-jobs')['rules'][0]['verbs'].append('delete'),
            'Kyverno may write ClusterRoles': lambda d: get(d, 'ClusterRole', NAME + '-kyverno')['rules'].append(
                {'apiGroups': ['rbac.authorization.k8s.io'], 'resources': ['clusterroles'], 'verbs': ['update', 'escalate']}),
            'Kyverno may write secrets': lambda d: get(d, 'ClusterRole', NAME + '-kyverno')['rules'].append(
                {'apiGroups': [''], 'resources': ['secrets'], 'verbs': ['update']}),
            'Kyverno admission cannot read the trigger': lambda d: get(d, 'ClusterRole', NAME + '-kyverno')['metadata']['labels'].pop('rbac.kyverno.io/aggregate-to-admission-controller'),
            'the script in the ConfigMap is not the one in the repo': lambda d: get(d, 'ConfigMap', NAME + '-compute-script')['data'].update({'compute.sh': 'exit 0\n'}),
        }
        for label, fn in controls.items():
            if not mut(fn):
                fails.append(f'CONTROL FAILED: the render check did not notice: {label}')

        def edit(old, new, count=1):
            def fn(text):
                assert old in text, f'script mutation target {old!r} not in compute.sh'
                return text.replace(old, new, count)
            return fn

        script_controls = {
            'secrets are not filtered out of the core group': edit('index($n) | not)] | sort", ', 'index($n) | not)] | sort", ') and edit('select(. as \\$n | \\$deny | index(\\$n) | not)', 'select(true)'),
            'denied groups are not filtered out': edit('select(.name as $n | $deny | index($n) | not) | .versions', 'select(true) | .versions'),
            'subresources are let through': edit('(.name | contains("/") | not) and ', ''),
            'resources nobody can read are let through': edit('((.verbs // []) | (index("get") != null or index("list") != null))', 'true'),
            'a write verb is added': edit('VERBS=\'["get","list","watch"]\'', 'VERBS=\'["get","list","watch","delete"]\''),
            'only the first version of each group': edit('.versions[].groupVersion', '.versions[0].groupVersion'),
            'only the preferred version of each group': edit('.versions[].groupVersion', '.preferredVersion.groupVersion'),
            'an API that is down breaks the run': edit("    [ -n \"$res\" ] || res='[]'\n", ''),
            'a CRD that serves no version is waited for': edit('    | select(any(.spec.versions[]?; .served == true))\n', ''),
            'no wait for a CRD that is not yet served': edit('[ -z "$miss" ] && break', 'break'),
            'a denied CRD that is not served is waited for': edit('select(.spec.group as $g | $deny | index($g) | not)', 'select(true)'),
            'the Job never closes (deletes its Job) before its last look': edit('  kubectl delete job "$JOB" --ignore-not-found --wait=false >/dev/null\n  after', '  after'),
            'the Job closes only after its last look': edit('  kubectl delete job "$JOB" --ignore-not-found --wait=false >/dev/null\n  after=$(fingerprint)', '  after=$(fingerprint)\n  kubectl delete job "$JOB" --ignore-not-found --wait=false >/dev/null'),
            'a failing Job keeps its name': edit('  kubectl delete job "$JOB" --ignore-not-found --wait=false >/dev/null 2>&1 || true\n}', '  :\n}'),
            'a failing Job says nothing on the role': edit('kubectl annotate clusterrole "$ROLE" "krateo.io/compute-error=exit $rc: $LAST_ERR" --overwrite >/dev/null 2>&1 || true', ':'),
            'a good write keeps the error note': edit(' | del(.metadata.annotations["krateo.io/compute-error"])', ''),
            'the Job does not look again after closing': edit('[ "$after" = "$before" ] && { echo "done"; exit 0; }', 'exit 0'),
            'the write has no resourceVersion (a stale writer wins)': edit('| del(.metadata.managedFields)', '| del(.metadata.managedFields, .metadata.resourceVersion)'),
            'a Job gives up after ten refused writes (the event is lost)': edit('    echo "write refused (the role changed): again"\n', '    conflicts=$((${conflicts:-0} + 1)); [ "$conflicts" -lt 10 ] || die "could not write $ROLE"\n    echo "write refused (the role changed): again"\n'),
            'a refused write ends the Job (the event is lost)': edit('    continue\n  fi', '    exit 1\n  fi'),
            'a deny-list change is not in the last look': edit("  kubectl get configmap \"$DENY_CM\" -n \"$NAMESPACE\" -o jsonpath='{.metadata.resourceVersion}'\n", ''),
            'the deny-lists are read once per Job, not per pass': edit('  DENY_GROUPS=$(kubectl get', '  [ -n "${DENY_GROUPS:-}" ] || DENY_GROUPS=$(kubectl get'),
            'rules are appended to the old ones': edit(".rules = $rules", ".rules = ((.rules // []) + $rules)"),
        }
        def one(item):
            label, fn = item
            try:
                mutated = fn(open(script_path, encoding='utf-8').read())
            except AssertionError as e:
                return f'CONTROL BROKEN (the mutation no longer applies): {label}: {e}'
            with tempfile.NamedTemporaryFile('w', suffix='.sh', delete=False) as t_:
                t_.write(mutated)
            try:
                return None if behaviour(t_.name) else f'CONTROL FAILED: the behaviour check did not notice: {label}'
            finally:
                os.unlink(t_.name)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            fails += [x for x in ex.map(one, script_controls.items()) if x]
        total = len(controls) + len(script_controls)
        print(f'controls: {total - sum(1 for x in fails if x.startswith("CONTROL"))}/{total} mutations caught')

    for x in fails:
        print('  ' + x)
    print(f'test-admins-read: {len(fails)} finding(s)')
    return len(fails)


if __name__ == '__main__':
    sys.exit(1 if main() else 0)
