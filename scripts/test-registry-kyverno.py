#!/usr/bin/env python3
"""The Marketplace registry fetcher's Kyverno parts and its network fence, rendered with helm (marketplace.registries.kyverno.enabled=true).

What it checks, without a Kyverno (the CEL itself is run by the kind proof in the PR, not here):
  1. the policies match the right kinds and operations, in the release namespace only;
  2. a fetch Job's name stays within 63 characters at the longest registry name the CRD admits (30) and five digits of generation,
     and carries the first 8 characters of the object's uid;
  3. the Job is applied only when no Job of that name exists, so an UPDATE that changes nothing in the spec (or a new image) does not
     patch an immutable pod template;
  4. created-by: CREATE stamps the requester, UPDATE puts the stored value back, and a value typed when none was stored is removed;
  5. the egress NetworkPolicy: link-local always blocked, blockedCidrs added, DNS open, and it selects the label the CronJob's pods AND
     the generated Jobs' pods carry;
  6. Kyverno's background controller gets Jobs by a Role in the release namespace (subject from values), never by a ClusterRole;
  7. a fetcher image holding a quote or a backslash stays a valid CEL string literal;
  8. the CRDs refuse a name over 30 characters.
Exit 1 on any failure.
"""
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
    dns, rest = spec['egress'][0], spec['egress'][1]
    expect(sorted((p['port'], p['protocol']) for p in dns['ports']) == [(53, 'TCP'), (53, 'UDP')] and 'to' not in dns, '5. DNS goes to any address, on port 53')
    v4 = next(b['ipBlock'] for b in rest['to'] if b['ipBlock']['cidr'] == '0.0.0.0/0')
    expect(v4['except'] == ['169.254.0.0/16'], '5. link-local is blocked by default and nothing else is')
    v4b = next(b['ipBlock'] for b in pick(render('marketplace.registries.blockedCidrs={10.0.0.0/8,192.168.0.0/16}'), 'NetworkPolicy', 'marketplace-registry-fetcher')['spec']['egress'][1]['to'] if b['ipBlock']['cidr'] == '0.0.0.0/0')
    expect(v4b['except'] == ['169.254.0.0/16', '10.0.0.0/8', '192.168.0.0/16'], '5. blockedCidrs are added to the link-local range')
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
    print(f'{len(FAILS)} failed')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import _args
    _args.check()
    sys.exit(main())
