#!/usr/bin/env python3
"""test-component-requests — Restart and Scale as ComponentRequests (helm/portal/templates/componentrequests.yaml, crd.componentrequests.yaml).

Renders the portal chart and checks the promises: off by default; the rules (what a request may name, no edits, who may run as component-operator)
are the API server's own ValidatingAdmissionPolicies, failurePolicy Fail with a Deny binding, so they hold with Kyverno stopped; Kyverno only stamps
and creates the Job; Kyverno holds `create jobs` in the release namespace only; component-operator is the only holder of `patch deployments`; the
admins group may create a request and not patch a Deployment. Exit code = failures."""
if __name__ == '__main__':
    import _args
    _args.check()
import os, shutil, subprocess, sys, tempfile
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.path.join(os.path.dirname(HERE), 'helm', 'portal')
NS = 'krateo-system'
VAP = ['--api-versions', 'admissionregistration.k8s.io/v1/ValidatingAdmissionPolicy']
fails = []


def expect(cond, what):
    print(('ok   ' if cond else 'FAIL ') + what)
    if not cond:
        fails.append(what)


def render(*sets, extra=()):
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, 'chart')
        shutil.copytree(CHART, staged)
        meta = os.path.join(staged, 'Chart.yaml')
        t = open(meta, encoding='utf-8').read()
        open(meta, 'w', encoding='utf-8').write(t.replace('CHART_VERSION', '0.0.0-dev').replace('APP_VERSION', '0.0.0-dev'))
        cmd = ['helm', 'template', 'portal', staged, '--namespace', NS, '--set', 'adminGroupWriteAccess=true'] + [a for s in sets for a in ('--set', s)] + list(extra)
        p = subprocess.run(cmd, capture_output=True, text=True, check=False)
        return p.returncode, p.stderr, [d for d in yaml.safe_load_all(p.stdout) if d] if p.returncode == 0 else []


def pick(docs, kind, name):
    return next((d for d in docs if d.get('kind') == kind and d['metadata']['name'] == name), None)


def main():
    rc, _, off = render()
    names = {d['metadata']['name'] for d in off}
    expect(rc == 0 and not any(n.startswith('component-re') or n.startswith('component-operator') for n in names) and pick(off, 'CustomResourceDefinition', 'componentrequests.portal.krateo.io') is None,
           '1. off by default: no kind, no policy, no service account')
    rc, err, _ = render('componentRequests.enabled=true', extra=['--kube-version', '1.29.0'])
    expect(rc != 0 and 'Kubernetes 1.30' in err, '1. on a cluster without ValidatingAdmissionPolicy the chart refuses, and says why')
    rc, err, d = render('componentRequests.enabled=true', extra=VAP)
    expect(rc == 0, '1. on a cluster that has it, it renders')
    if rc != 0:
        print(err[:400]); return 1
    crd = pick(d, 'CustomResourceDefinition', 'componentrequests.portal.krateo.io')
    v = crd['spec']['versions'][0]
    expect(crd['metadata']['annotations'].get('helm.sh/resource-policy') == 'keep' and v['subresources'] == {'status': {}}, '2. the CRD is kept on uninstall and has a status subresource (the Job writes the answer there)')
    sp = v['schema']['openAPIV3Schema']['properties']['spec']['properties']
    expect(sp['kind']['enum'] == ['restart', 'scale'] and sp['replicas']['maximum'] == 20 and sp['replicas']['minimum'] == 0, '2. kinds restart and scale only; replicas 0..20')
    for name in ('component-request-valid', 'component-operator-only-its-controllers'):
        pol, bind = pick(d, 'ValidatingAdmissionPolicy', name), pick(d, 'ValidatingAdmissionPolicyBinding', name)
        expect(pol is not None and bind is not None and pol['spec']['failurePolicy'] == 'Fail' and bind['spec']['validationActions'] == ['Deny'] and bind['spec']['policyName'] == name,
               f'3. {name}: the API server\'s own policy, failurePolicy Fail, a binding that denies')
        expect(pick(d, 'ValidatingPolicy', name) is None, f'3. {name}: not a Kyverno policy (it must hold with Kyverno stopped)')
    valid = ' '.join(x['expression'] for x in pick(d, 'ValidatingAdmissionPolicy', 'component-request-valid')['spec']['validations'])
    expect(f'object.metadata.namespace == "{NS}"' in valid and 'object.spec == oldObject.spec' in valid and 'object.spec.replicas <= 20' in valid,
           '3. a request: the platform namespace, never edited, the replica bound')
    guard = pick(d, 'ValidatingAdmissionPolicy', 'component-operator-only-its-controllers')['spec']
    expect('component-operator' in guard['matchConditions'][0]['expression'] and 'variables' not in guard['matchConditions'][0]['expression'], '3. the guard is reached only by a request that names component-operator')
    gv = guard['validations'][0]['expression']
    expect('job-controller' in gv and 'kyverno-background-controller' in gv and 'cronjob-controller' not in gv and 'request.userInfo.groups' not in gv,
           '3. allowed: the Job controller and Kyverno\'s background controller; nobody else, no group')
    kinds = {(x['kind'], x['metadata']['name']) for x in d if x['kind'] in ('MutatingPolicy', 'GeneratingPolicy', 'ValidatingPolicy')}
    expect(kinds == {('MutatingPolicy', 'component-request-stamp'), ('GeneratingPolicy', 'component-request-run')}, '4. Kyverno only stamps the request and generates its Job')
    stamp = pick(d, 'MutatingPolicy', 'component-request-stamp')['spec']['mutations'][0]['applyConfiguration']['expression']
    expect('request.userInfo.username' in stamp and 'cleanup.kyverno.io/ttl' in stamp and '"1h"' in stamp, '4. the stamp records who asked and when the request removes itself (1h)')
    kr = pick(d, 'Role', 'component-requests-kyverno-apply')
    expect(kr['metadata']['namespace'] == NS and [(r['apiGroups'], r['resources']) for r in kr['rules']] == [(['batch'], ['jobs'])], '5. Kyverno holds jobs in the release namespace only (a Role)')
    expect(all('delete' not in r['verbs'] for r in kr['rules']) and set(kr['rules'][0]['verbs']) == {'get', 'list', 'create', 'patch'}, '5. and only get, list, create, patch on them')
    cr = [x for x in d if x['kind'] == 'ClusterRole' and x['metadata']['name'].startswith('component-requests-kyverno-')]
    expect(all(set(r['resources']) <= {'componentrequests'} for x in cr for r in x['rules']), '5. the aggregated cluster roles only read (and for cleanup delete) componentrequests, nothing else')
    expect(len(cr) == 4 and not [x for x in d if x['kind'] == 'ClusterRoleBinding' and 'component' in x['metadata']['name']], '5. four aggregated roles, and no cluster-wide binding of this feature')
    op = pick(d, 'Role', 'component-operator')
    rules = {(tuple(r['apiGroups']), tuple(r['resources'])): set(r['verbs']) for r in op['rules']}
    expect(rules == {(('apps',), ('deployments',)): {'get', 'patch'}, (('portal.krateo.io',), ('componentrequests/status',)): {'get', 'patch'}},
           '6. component-operator: patch Deployments (this namespace), write the status of requests; nothing else')
    job = pick(d, 'GeneratingPolicy', 'component-request-run')['spec']['variables']
    jt = ' '.join(x['expression'] for x in job)
    expect('"serviceAccountName": dyn("component-operator")' in jt and '/scripts/run.sh' in jt and 'component-operator-script' in jt, '6. the Job runs run.sh as component-operator')
    cm = pick(d, 'ConfigMap', 'component-operator-script')
    expect('--subresource=status' in cm['data']['run.sh'] and 'phase=Failed' in cm['data']['run.sh'], '6. the script writes Succeeded or Failed (and why) on the request')
    admins = pick(d, 'ClusterRole', 'portal-admins-write')
    rl = admins['rules']
    expect(any(r['apiGroups'] == ['portal.krateo.io'] and r['resources'] == ['componentrequests'] and r['verbs'] == ['create'] for r in rl), '7. admins may create a request')
    expect(not any('deployments' in r['resources'] for r in rl), '7. admins hold no right on Deployments (cluster-wide)')
    roles = [x for x in d if x['kind'] == 'Role' and x['metadata']['name'] == 'portal-admins-write']
    expect(not any('deployments' in r['resources'] for x in roles for r in x['rules']), '7. nor in the namespace Role')
    print(f'\n{len(fails)} failed')
    return len(fails)


if __name__ == '__main__':
    sys.exit(main())
