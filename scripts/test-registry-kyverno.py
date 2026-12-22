#!/usr/bin/env python3
"""The Marketplace registry fetcher's Kyverno parts and its network fence, rendered with helm (marketplace.registries.kyverno.enabled=true).

What it checks, without a Kyverno (the CEL itself is run by the kind proof in the PR, not here):
  1. the policies match the right kinds and operations, in the release namespace only;
  2. a fetch Job's name stays within 63 characters at the longest registry name the CRD admits (30) and five digits of generation,
     and carries the first 8 characters of the object's uid;
  3. the Job is applied only when no Job of that name exists, so an UPDATE that changes nothing in the spec (or a new image) does not
     patch an immutable pod template;
  4. created-by: CREATE stamps the requester, UPDATE puts the stored value back, and a value typed when none was stored is removed;
  4b. a ValidatingPolicy denies any change of created-by on UPDATE;
  5. the egress NetworkPolicy: the metadata addresses always blocked, blockedCidrs split by IP family, DNS only to the cluster DNS pods (+ dns.cidrs),
     apiServerCidrs allowed by their own rule, tmp memory-backed in the CronJob and both Jobs; and it selects the label the CronJob's pods AND
     the generated Jobs' pods carry;
  6. Kyverno's background controller gets Jobs by a Role in the release namespace (subject from values), never by a ClusterRole;
  7. a fetcher image holding a quote or a backslash stays a valid CEL string literal;
  8. the CRDs refuse a name over 30 characters.
Exit 1 on any failure.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHART = os.path.join(ROOT, 'helm', 'portal')
NS = 'krateo-system'
FAILS = []


def expect(ok, what):
    print(('ok   ' if ok else 'FAIL ') + what)
    if not ok:
        FAILS.append(what)


def render_fail(*sets, kube=None):
    """The stderr of a render that must stop, or None if it rendered."""
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, 'chart')
        shutil.copytree(CHART, staged)
        meta = os.path.join(staged, 'Chart.yaml')
        t = open(meta, encoding='utf-8').read()
        open(meta, 'w', encoding='utf-8').write(t.replace('CHART_VERSION', '0.0.0-dev').replace('APP_VERSION', '0.0.0-dev'))
        base = ['marketplace.registries.enabled=true', 'marketplace.registries.kyverno.enabled=true']
        extra = ['--kube-version', kube] if kube else []
        proc = subprocess.run(['helm', 'template', 'portal', staged, '--namespace', NS] + extra + [a for s_ in base + list(sets) for a in ('--set', s_)], capture_output=True, text=True, check=False)
        return proc.stderr if proc.returncode != 0 else None


def render(*sets):
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, 'chart')
        shutil.copytree(CHART, staged)
        meta = os.path.join(staged, 'Chart.yaml')
        t = open(meta, encoding='utf-8').read()
        open(meta, 'w', encoding='utf-8').write(t.replace('CHART_VERSION', '0.0.0-dev').replace('APP_VERSION', '0.0.0-dev'))
        base = ['marketplace.registries.enabled=true', 'marketplace.registries.kyverno.enabled=true']
        proc = subprocess.run(['helm', 'template', 'portal', staged, '--namespace', NS] + [a for s in base + list(sets) for a in ('--set', s)],
                              capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            print(proc.stderr[:600])
            sys.exit(2)
        return [d for d in yaml.safe_load_all(proc.stdout) if d]


def pick(docs, kind, name):
    return next((d for d in docs if d.get('kind') == kind and d['metadata']['name'] == name), None)


def main():
    docs = render()
    # 1
    for k, res in (('registry', 'marketplaceregistries'), ('probe', 'registryprobes')):
        gp = pick(docs, 'GeneratingPolicy', f'marketplace-{k}-fetch')
        rule = gp['spec']['matchConstraints']['resourceRules'][0]
        expect(rule['resources'] == [res] and rule['operations'] == ['CREATE', 'UPDATE'] and rule['apiGroups'] == ['marketplace.krateo.io'], f'1. {k} policy matches {res} on CREATE and UPDATE')
        expect(any(f'"{NS}"' in c['expression'] for c in gp['spec']['matchConditions']), f'1. {k} policy only acts in the release namespace')
        vs = {v['name']: v['expression'] for v in gp['spec']['variables']}
        # 2
        jn = vs['jobname']
        m = re.match(r'^\s*"registry-(\w+)-" \+ string\(object\.metadata\.name\) \+ "-" \+ string\(object\.metadata\.generation\) \+ "-" \+ string\(object\.metadata\.uid\)\.substring\(0, 8\)\s*$', jn)
        expect(bool(m), f'2. {k} job name is kind + name + generation + uid[0:8] ({jn.strip()[:60]})')
        if m:
            longest = len(f'registry-{m.group(1)}-') + 30 + 1 + 5 + 1 + 8
            expect(longest <= 63, f'2. {k} job name at 30 characters of name and 5 digits of generation is {longest} <= 63')
        # 3
        expect('resource.List("batch/v1", "jobs", "%s")' % NS in vs['exists'] and 'variables.jobname' in vs['exists'], f'3. {k} policy looks for a Job of that name')
        expect(vs['job'].lstrip().startswith('variables.exists ? [] : ['), f'3. {k} policy applies no Job when one exists')
        flat = re.sub(r'\s+', ' ', vs['job'])
        lab = '"labels": dyn({"app.kubernetes.io/name": dyn("marketplace-registry-fetch")})'
        expect(flat.count(lab) == 2 and flat.index(lab) < flat.index('"spec"') < flat.rindex(lab), f'5. {k} Job and its pod template both carry the fetch label')
    # 4
    mp = pick(docs, 'MutatingPolicy', 'marketplace-registry-created-by')
    rule = mp['spec']['matchConstraints']['resourceRules'][0]
    expect(rule['operations'] == ['CREATE', 'UPDATE'] and rule['resources'] == ['marketplaceregistries'], '4. created-by is on CREATE and UPDATE of a registry')
    ms = mp['spec']['mutations']
    ap = ms[0]['applyConfiguration']['expression']
    expect(ms[0]['patchType'] == 'ApplyConfiguration' and 'request.operation == "CREATE"' in ap and 'request.userInfo.username' in ap and 'oldObject.metadata.annotations["marketplace.krateo.io/created-by"]' in ap,
           '4. CREATE stamps the requester, UPDATE puts the stored value back')
    jp = ms[1]['jsonPatch']['expression']
    expect(ms[1]['patchType'] == 'JSONPatch' and 'request.operation == "UPDATE"' in jp and '"remove"' in jp and 'marketplace.krateo.io~1created-by' in jp and '!(has(oldObject.metadata.annotations)' in jp,
           '4. a created-by typed on an UPDATE when none was stored is removed')
    # 5
    np_ = pick(docs, 'NetworkPolicy', 'marketplace-registry-fetcher')
    spec = np_['spec']
    cron = pick(docs, 'CronJob', 'marketplace-registry-fetch')
    label = cron['spec']['jobTemplate']['spec']['template']['metadata']['labels']
    expect(spec['podSelector']['matchLabels'] == label == {'app.kubernetes.io/name': 'marketplace-registry-fetch'}, '5. the policy selects the label the CronJob pods carry')
    expect(spec['policyTypes'] == ['Egress'], '5. egress only')
    np_of = lambda *sets: pick(render(*sets), 'NetworkPolicy', 'marketplace-registry-fetcher')['spec']['egress']
    def blocks(egress):
        rest = egress[-1]
        return {b['ipBlock']['cidr']: b['ipBlock'].get('except', []) for b in rest['to']}
    ALWAYS4, ALWAYS6 = ['169.254.0.0/16', '100.100.100.200/32', '168.63.129.16/32'], ['fe80::/10', 'fd00:ec2::254/128']
    eg = spec['egress']
    dns, rest = eg[0], eg[-1]
    NS_KS = {'namespaceSelector': {'matchLabels': {'kubernetes.io/metadata.name': 'kube-system'}}}
    expect(sorted((p['port'], p['protocol']) for p in dns['ports']) == [(53, 'TCP'), (53, 'UDP')]
           and dns['to'] == [dict(NS_KS, podSelector={'matchLabels': {'k8s-app': 'kube-dns'}}), dict(NS_KS, podSelector={'matchLabels': {'k8s-app': 'node-local-dns'}}), {'ipBlock': {'cidr': '169.254.20.10/32'}}],
           '5. DNS goes to the kube-dns pods, the node-local-dns pods and 169.254.20.10/32 (node-local cache), on port 53 only, UDP and TCP')
    expect(len(eg) == 2 and all('ports' not in r for r in eg[1:]), '5. nothing else but DNS and the open rule by default (no apiServerCidrs rule)')
    expect(blocks(eg) == {'0.0.0.0/0': ALWAYS4, '::/0': ALWAYS6}, '5. metadata addresses are always blocked, one set per family (AWS IPv6 fd00:ec2::254, Alibaba 100.100.100.200, Azure 168.63.129.16, 169.254.0.0/16, fe80::/10)')
    e4 = blocks(np_of('marketplace.registries.blockedCidrs={10.0.0.0/8,192.168.0.0/16}'))
    expect(e4 == {'0.0.0.0/0': ALWAYS4 + ['10.0.0.0/8', '192.168.0.0/16'], '::/0': ALWAYS6}, '5. IPv4 blockedCidrs go under 0.0.0.0/0 only')
    e6 = blocks(np_of('marketplace.registries.blockedCidrs={fc00::/7}'))
    expect(e6 == {'0.0.0.0/0': ALWAYS4, '::/0': ALWAYS6 + ['fc00::/7']}, '5. an IPv6 blockedCidrs entry goes under ::/0 only (under 0.0.0.0/0 the apiserver refuses the policy)')
    em = blocks(np_of('marketplace.registries.blockedCidrs={10.0.0.0/8,fc00::/7,172.16.0.0/12,2001:db8::/32}'))
    expect(em == {'0.0.0.0/0': ALWAYS4 + ['10.0.0.0/8', '172.16.0.0/12'], '::/0': ALWAYS6 + ['fc00::/7', '2001:db8::/32']}, '5. a mixed list is split by family, in order')
    ed = np_of('marketplace.registries.dns.namespace=openshift-dns', 'marketplace.registries.dns.podLabels.dns\\.operator\\.openshift\\.io/daemonset-dns=default', 'marketplace.registries.dns.podLabels.k8s-app=null',
                'marketplace.registries.dns.port=5353', 'marketplace.registries.dns.cidrs=null')[0]
    expect(ed['to'][0]['namespaceSelector']['matchLabels'] == {'kubernetes.io/metadata.name': 'openshift-dns'} and ed['to'][0]['podSelector']['matchLabels'] == {'dns.operator.openshift.io/daemonset-dns': 'default'}
           and sorted(p['port'] for p in ed['ports']) == [5353, 5353] and not any('ipBlock' in t for t in ed['to']),
           '5. namespace, pod labels, port and addresses come from values (OpenShift: openshift-dns, 5353)')
    expect(all('169.254.20.10' not in json.dumps(e['to']) for e in np_of('marketplace.registries.dns.cidrs=null')[1:]), '5. the node-local address is allowed for DNS only: not in the open rule')
    ea = np_of('marketplace.registries.blockedCidrs={10.0.0.0/8}', 'marketplace.registries.apiServerCidrs={10.0.0.1/32}')
    expect(len(ea) == 3 and ea[1] == {'to': [{'ipBlock': {'cidr': '10.0.0.1/32'}}]} and 'ports' not in ea[1], '5. apiServerCidrs are allowed by their own rule, whatever blockedCidrs lists')
    # 5a: a cluster whose network treats the API server's address as the node itself: only a rule by port reaches it
    PORT = ('marketplace.registries.apiServerEgress=port', 'marketplace.registries.apiServerPorts={6443}')
    ep = np_of('marketplace.registries.blockedCidrs={10.0.0.0/8}', *PORT)
    expect(len(ep) == 3 and ep[1] == {'ports': [{'port': 6443, 'protocol': 'TCP'}]}, '5a. apiServerEgress port: one rule with the port and no `to`')
    expect(ep[0] == dns and blocks(ep) == {'0.0.0.0/0': ALWAYS4 + ['10.0.0.0/8'], '::/0': ALWAYS6}, '5a. DNS and the blocked ranges are what they are by address')
    expect(np_of('marketplace.registries.apiServerEgress=address') == eg, '5a. address, said or not, is the same policy')

    refused = lambda needle, *sets: needle in (render_fail(*sets) or '')
    R = 'marketplace.registries.'
    expect(refused('apiServerPorts is empty', R + 'apiServerEgress=port'), '5a. port without a port is refused')
    expect(refused('apiServerCidrs is set too', *PORT, R + 'apiServerCidrs={10.0.0.1/32}'), '5a. port with addresses is refused')
    expect(refused('the ports would be ignored', R + 'apiServerPorts={6443}'), '5a. ports with address (the default) are refused')
    for bad in ('443', '80', '53', '0', '70000'):
        expect(refused('only ports from 1024 to 65535', R + 'apiServerEgress=port', R + 'apiServerPorts={6443,%s}' % bad), f'5a. port {bad} is refused, also beside a good one: it would open every address, metadata included')
    expect(refused('apiServerEgress', R + 'apiServerEgress=both', R + 'apiServerPorts={6443}'), '5a. any other choice is refused')
    expect(render_fail(*PORT) is None, '5a. control: the good pair renders')
    # 5b: the credentials' curl config never reaches the node's disk
    for what, pod in (('the CronJob', cron['spec']['jobTemplate']['spec']['template']['spec']),):
        tmpv = next(v for v in pod['volumes'] if v['name'] == 'tmp')
        expect(tmpv == {'name': 'tmp', 'emptyDir': {'medium': 'Memory', 'sizeLimit': '256Mi'}}, f'5b. tmp of {what} is memory-backed and size-limited')
    gp_text = ' '.join(re.sub(r'\s+', ' ', v['expression']) for gp in docs if gp.get('kind') == 'GeneratingPolicy' for v in gp['spec']['variables'])
    expect(gp_text.count('"emptyDir": dyn({"medium": dyn("Memory"), "sizeLimit": dyn("256Mi")})') == 2 and '"emptyDir": dyn({})' not in gp_text, '5b. tmp of both generated Jobs is memory-backed and size-limited')
    # 5c: limits, and a deadline on every Job
    want = {'requests': {'cpu': '50m', 'memory': '128Mi'}, 'limits': {'cpu': '500m', 'memory': '768Mi'}}
    expect(cron['spec']['jobTemplate']['spec']['template']['spec']['containers'][0]['resources'] == want and cron['spec']['jobTemplate']['spec']['activeDeadlineSeconds'] == 600,
           '5c. the CronJob container has requests and limits, and the Job a deadline (600 s)')
    expect(gp_text.count('"activeDeadlineSeconds": dyn(600)') == 2 and gp_text.count('"resources": dyn({"limits":{"cpu":"500m","memory":"768Mi"},"requests":{"cpu":"50m","memory":"128Mi"}})') == 2,
           '5c. both generated Jobs carry the same resources and the deadline')
    d2 = render('marketplace.registries.jobDeadlineSeconds=90', 'marketplace.registries.resources.limits.memory=1Gi', 'marketplace.registries.tmpSizeLimit=64Mi')
    c2 = pick(d2, 'CronJob', 'marketplace-registry-fetch')['spec']['jobTemplate']['spec']
    expect(c2['activeDeadlineSeconds'] == 90 and c2['template']['spec']['containers'][0]['resources']['limits']['memory'] == '1Gi' and [v for v in c2['template']['spec']['volumes'] if v['name'] == 'tmp'][0]['emptyDir']['sizeLimit'] == '64Mi',
           '5c. deadline, limits and the volume size are values')
    # 4b-4e: the two refusals are the API server's own (ValidatingAdmissionPolicy), one enforcer; Kyverno keeps only the created-by STAMP
    G, I = 'marketplace-registry-fetcher-sa-only-its-controllers', 'marketplace-registry-created-by-immutable'
    expect(all(pick(docs, 'ValidatingPolicy', n) is None for n in (G, I)), '4b. Kyverno holds no copy of the two refusals (one rule, not two)')
    mp = pick(docs, 'MutatingPolicy', 'marketplace-registry-created-by')
    expect(mp['spec'].get('failurePolicy') == 'Fail', '4c. the created-by stamp says failurePolicy Fail')
    ng, ni = pick(docs, 'ValidatingAdmissionPolicy', G), pick(docs, 'ValidatingAdmissionPolicy', I)
    expect(ng is not None and ni is not None, '4d. both refusals are ValidatingAdmissionPolicy, so they hold with Kyverno stopped')
    expect(ng['spec']['failurePolicy'] == 'Fail' and ni['spec']['failurePolicy'] == 'Fail', '4d. both say failurePolicy Fail')
    expect(all(pick(docs, 'ValidatingAdmissionPolicyBinding', n) and pick(docs, 'ValidatingAdmissionPolicyBinding', n)['spec']['validationActions'] == ['Deny'] for n in (G, I)),
           '4d. each has a binding that denies')
    rr = {tuple(r['resources']): r['operations'] for r in ng['spec']['matchConstraints']['resourceRules']}
    expect(rr == {('jobs', 'cronjobs'): ['CREATE', 'UPDATE'], ('pods',): ['CREATE', 'UPDATE']}, '4d. Jobs, CronJobs and Pods are judged on CREATE and on UPDATE')
    nv = ng['spec']['validations'][0]['expression']
    mc = ng['spec']['matchConditions'][0]['expression']
    users = ['system:serviceaccount:kube-system:cronjob-controller', 'system:serviceaccount:kube-system:job-controller', 'system:serviceaccount:kyverno:kyverno-background-controller']
    expect(all(f'"{u}"' in nv for u in users), '4d. allowed: the CronJob and Job controllers and Kyverno\'s background controller')
    expect('authorizer.group("").resource("secrets").namespace("krateo-system").check("list").allowed()' in nv and 'deployerUsers' not in nv and 'system:masters' not in nv,
           '4e. the fetcher\'s own CronJob may be created or changed only by someone who can list Secrets in the credentials namespace; no list of names')
    nv2 = pick(render('marketplace.registries.credentialsNamespace=creds'), 'ValidatingAdmissionPolicy', G)['spec']['validations'][0]['expression']
    expect('namespace("creds").check("list")' in nv2, '4e. with credentialsNamespace set, the right is asked in that namespace')
    expect(nv.index('authorizer') > nv.index('object.metadata.name == "marketplace-registry-fetch"'), '4e. the CronJob name alone lets nobody through: the Secrets right is an AND')
    expect('request.operation == "CREATE" ||' in mc and 'oldObject.spec.jobTemplate.spec.template.spec' in mc and 'oldObject.spec.template.spec' in mc and 'oldObject.spec :' in mc,
           '4e. an UPDATE of a Job, CronJob or Pod is judged only if its pod spec (incl. the service account) differs from oldObject')
    cb = ni['spec']
    expect(cb['matchConstraints']['resourceRules'][0]['operations'] == ['CREATE', 'UPDATE'] and any('userInfo.username' in v_['expression'] for v_ in cb['validations']),
           '4e. created-by: also checked on CREATE (absent, or the requester, which Kyverno\'s own stamp is)')
    expect('variables' not in mc, '4e. the match condition does not read variables (the API server refuses that)')
    gd3 = pick(render('marketplace.registries.kyverno.fetcherGuard.allowedUsers={u1}'), 'ValidatingAdmissionPolicy', G)
    expect('"u1"' in gd3['spec']['validations'][0]['expression'] and 'job-controller' not in gd3['spec']['validations'][0]['expression'], '4e. allowedUsers replaces the list')
    expect(pick(render('marketplace.registries.kyverno.fetcherGuard.enabled=false'), 'ValidatingAdmissionPolicy', G) is None, '4e. the guard can be turned off')
    # 4f: what the render refuses, and what it allows
    expect(not [d for d in docs if d['kind'] == 'Namespace' and d['metadata']['name'] != 'demo-system'], '4f. the registries feature creates no namespace')
    expect(not [d for d in docs if d['kind'] == 'Role' and d['metadata']['name'] == 'marketplace-registry-fetcher-credentials'], '4f. no credentials namespace: no Role that reads Secrets')
    withns = render('marketplace.registries.credentialsNamespace=creds')
    expect(any(d['kind'] == 'Role' and d['metadata']['name'] == 'marketplace-registry-fetcher-credentials' and d['metadata']['namespace'] == 'creds' for d in withns), '4f. a set namespace gets the Role that reads its Secrets')
    for sets, kube, needle, what in (
            (['marketplace.registries.credentialsNamespace=' + NS], None, 'is the release namespace', 'the release namespace as the credentials namespace'),
            ([], 'v1.29.9', 'needs Kubernetes 1.30 or later', 'a cluster below Kubernetes 1.30')):
        err = render_fail(*sets, kube=kube)
        expect(err is not None and needle in err, f'4f. the render stops on {what}' + ('' if err is None or needle in err else f' ({err[:120]})'))
    err = render_fail('marketplace.registries.credentialsNamespace=' + NS)
    expect(err is not None and 'list Secrets' in err and 'namespace of its own' in err, '4f. the message says to use a namespace of its own and what the deploying identity needs')
    expect(render_fail('marketplace.registries.credentialsNamespace=') is None, '4f. an empty credentials namespace renders (no private registry)')
    off = render_fail('marketplace.registries.enabled=false', 'marketplace.registries.credentialsNamespace=' + NS, kube='v1.29.9')
    expect(off is None, '4f. with the feature off nothing is checked')
    # 6
    role = pick(docs, 'Role', 'marketplace-registries-kyverno-jobs')
    rb = pick(docs, 'RoleBinding', 'marketplace-registries-kyverno-jobs')
    expect(role['metadata']['namespace'] == NS and role['rules'] == [{'apiGroups': ['batch'], 'resources': ['jobs'], 'verbs': ['get', 'list', 'create', 'patch']}], '6. jobs are granted by a Role in the release namespace: get, list, create, patch')
    expect(rb['subjects'] == [{'kind': 'ServiceAccount', 'name': 'kyverno-background-controller', 'namespace': 'kyverno'}], '6. bound to Kyverno\'s background ServiceAccount by default')
    rb2 = pick(render('marketplace.registries.kyverno.serviceAccount.namespace=policy', 'marketplace.registries.kyverno.serviceAccount.name=bg'), 'RoleBinding', 'marketplace-registries-kyverno-jobs')
    expect(rb2['subjects'][0]['name'] == 'bg' and rb2['subjects'][0]['namespace'] == 'policy', '6. the subject comes from values')
    cr = pick(docs, 'ClusterRole', 'marketplace-registries-kyverno-background')
    expect(all('jobs' not in r['resources'] for r in cr['rules']) and all(set(r['verbs']) <= {'get', 'list', 'watch'} for r in cr['rules']), '6. the aggregated ClusterRole reads the two kinds and touches no Job')
    # 7
    for image in ('alpine/k8s:1.36.8@sha256:' + 'a' * 64, 'reg.example/k"s:1\\x'):
        d = render('marketplace.registries.fetcherImage=' + image.replace('\\', '\\\\').replace(',', '\\,'))
        vs = {v['name']: v['expression'] for v in pick(d, 'GeneratingPolicy', 'marketplace-registry-fetch')['spec']['variables']}
        m = re.search(r'"image": dyn\((".*?[^\\]")\),\n', vs['job'])
        lit = m.group(1) if m else ''
        # a CEL string literal: decode the escapes the way CEL does for the ones Go's quote emits
        decoded = re.sub(r'\\(["\\])', r'\1', lit[1:-1])
        expect(bool(m) and decoded == image, f'7. image {image[:30]!r} stays one CEL string literal')
        cj = pick(d, 'CronJob', 'marketplace-registry-fetch')['spec']['jobTemplate']['spec']['template']['spec']['containers'][0]['image']
        expect(cj == image, f'7. and the CronJob carries it unchanged')
    # 8
    for crd in docs:
        if crd.get('kind') == 'CustomResourceDefinition' and crd['spec']['group'] == 'marketplace.krateo.io':
            rules = crd['spec']['versions'][0]['schema']['openAPIV3Schema'].get('x-kubernetes-validations', [])
            expect(any('size() <= 30' in r['rule'] for r in rules), f"8. {crd['spec']['names']['kind']} refuses a name over 30 characters")
    # 8b: the CRDs refuse an address with ?, #, @ or a backslash at once (the script refuses them too), and accept a plain one
    for crd in docs:
        if crd.get('kind') == 'CustomResourceDefinition' and crd['spec']['group'] == 'marketplace.krateo.io':
            pat = crd['spec']['versions'][0]['schema']['openAPIV3Schema']['properties']['spec']['properties']['url']['pattern']
            bad = ['https://a.example/x?y=1', 'https://a.example/x#f', 'https://u@a.example/x', 'https://a.example\\x', 'https://a.example/a b', 'ftp://a.example']
            good = ['https://a.example', 'http://127.0.0.1:8080/charts/v1']
            expect(not any(re.search(pat, u) for u in bad) and all(re.search(pat, u) for u in good), f"8b. {crd['spec']['names']['kind']} url pattern refuses ?, #, @, backslash, space")
    print(f'{len(FAILS)} failed')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import _args
    _args.check()
    sys.exit(main())
