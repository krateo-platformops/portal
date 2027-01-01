#!/usr/bin/env python3
"""
test-admins-read-cluster: the roles the admins policy writes are checked by the API server. Here a real API server runs the
expressions that test-admins-read.py compares as text.

It renders rbac.admins-read.yaml, applies the ValidatingAdmissionPolicy, its binding and the writer's ClusterRole to a throwaway
kind cluster, and writes ClusterRoles as an account that has the writer's ClusterRole. Some writes must be accepted, the others
refused BY THIS POLICY (its name is in the answer). Then the binding is removed and the refused writes must go through, so a
refusal can not come from anywhere else. Every case is a create and an update, and a server-side dry run.

Custom roles and the admins' read roles work together: the two shapes krateo-capability-roles writes for a custom role are read from
the PUBLISHED chart, at the version scripts/capability-chart.yaml names (the one place it is set). Its policy's own expression is evaluated by the API server and must give
exactly the objects this test then writes as that account. A chart that cannot be downloaded is reported as NOT CHECKED, with exit code 2, and is neither a wrong shape nor a pass.

--upstream asks one question and needs no cluster: does the latest installer release still pin that version? The daily run of
ready-reasons.yaml asks it; no pull request does. It fails only when the shapes have changed; a version that moved with the same
shapes is a notice, and what could not be fetched is a warning that says NOT CHECKED.

Needs kind, kubectl, helm, docker and PyYAML. Usage: test-admins-read-cluster.py [--upstream]
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--upstream',))
import copy
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLUSTER = os.environ.get('KIND_CLUSTER_NAME') or 'portal-admins-read-%d' % os.getpid()
# the same pin as test-server-dry-run.py
KIND_NODE_IMAGE = os.environ.get(
    'KIND_NODE_IMAGE',
    'mirror.gcr.io/kindest/node:v1.37.0@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5')
REL = 'x'
NAME = f'{REL}-admins-read'
POLICY = f'{NAME}-roles'
WRITER = f'{REL}-kyverno-background-role-writer'
ACCOUNT = 'system:serviceaccount:policies:writer'
AGG, GL = 'portal.krateo.io/aggregate-to-admins-read', 'portal.krateo.io/admins-read-group'
READ = ['get', 'list', 'watch']
CAPABILITY_FILE = 'scripts/capability-chart.yaml'


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def render(tmp, *values):
    """The read template alone, with the chart's helpers and its default values."""
    src, dst = f'{REPO}/helm/portal', tempfile.mkdtemp(dir=tmp)
    os.mkdir(f'{dst}/templates')
    for x in ('values.yaml', 'values.schema.json'):
        shutil.copy(f'{src}/{x}', dst)
    for x in os.listdir(f'{src}/templates'):
        if x.startswith('_') or x == 'rbac.admins-read.yaml':
            shutil.copy(f'{src}/templates/{x}', f'{dst}/templates')
    with open(f'{src}/Chart.yaml') as fh, open(f'{dst}/Chart.yaml', 'w') as out:
        out.write(fh.read().replace('CHART_VERSION', '0.0.0').replace('APP_VERSION', '0.0.0'))
    r = run(['helm', 'template', REL, dst, '--kube-version', '1.37.0', '--set', 'adminGroupReadAccess=true', *[a for v in values for a in ('--set', v)]])
    if r.returncode:
        raise SystemExit('helm template failed:\n' + r.stderr[-1500:])
    return [d for d in yaml.safe_load_all(r.stdout) if d]


def kyverno_labels(policy):
    """Some of the labels Kyverno puts on what a GeneratingPolicy generates: every key under its prefix is accepted."""
    return {'app.kubernetes.io/managed-by': 'kyverno', 'generate.kyverno.io/policy-name': policy, 'generate.kyverno.io/trigger-uid': 'u'}


def read(version, group):
    """The ClusterRole the admins policy's template writes for one API group."""
    return {'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'ClusterRole',
            'metadata': {'name': f'{NAME}-api-{version}.{group}', 'annotations': {GL: group}, 'labels': {
                AGG: REL, GL: hashlib.sha256(group.encode()).hexdigest()[:32],
                **kyverno_labels(NAME)}},
            'rules': [{'apiGroups': [group], 'resources': ['*'], 'verbs': READ}]}


def custom(name, request='r', ids=('a', 'b'), title=''):
    """The custom role krateo-capability-roles' policy writes, without Kyverno's labels."""
    return {'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'ClusterRole',
            'metadata': {'name': name, 'labels': {'krateo.io/custom-role': 'true', 'krateo.io/aggregated-role': 'true'},
                         'annotations': {'krateo.io/custom-role-request': request, **({'krateo.io/title': title} if title else {})}},
            'aggregationRule': {'clusterRoleSelectors': [{'matchLabels': {'krateo.io/capability-id': i}} for i in ids]}}


def companion(name):
    """The role that lets somebody bind the custom role `name`, as the same policy writes it."""
    return {'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'ClusterRole',
            'metadata': {'name': name + '-bind', 'labels': {'krateo.io/custom-role-bind': 'true'}},
            'rules': [{'apiGroups': ['rbac.authorization.k8s.io'], 'resources': ['clusterroles'], 'verbs': ['bind'], 'resourceNames': [name]}]}


def stamped(doc):
    d = copy.deepcopy(doc)
    d['metadata']['labels'].update(kyverno_labels('c-custom-roles'))
    return d


def changed(doc, fn):
    d = copy.deepcopy(doc)
    fn(d)
    return d


def rule(**kw):
    return lambda d: d['rules'][0].update(kw)


def more_rules(*r):
    return lambda d: d.update(rules=(d.get('rules') or []) + list(r))


def label(key, value='true'):
    return lambda d: d['metadata']['labels'].update({key: value})


def selectors(*s):
    return lambda d: d.update(aggregationRule={'clusterRoleSelectors': list(s)})


def cap(i, **more):
    return {'matchLabels': {'krateo.io/capability-id': i, **more}}


SECRETS = {'apiGroups': [''], 'resources': ['secrets'], 'verbs': ['get']}
# one new object and one stored in the cluster, of each kind of role
NEW = {'read': read('v1', 'apps'), 'custom': stamped(custom('krateo-custom-role-new-0a1b2c3d')), 'bind': stamped(companion('krateo-custom-role-new-0a1b2c3d'))}
STORED = {'read': read('v1', 'stored.example.com'), 'custom': stamped(custom('krateo-custom-role-stored-0a1b2c3d')), 'bind': stamped(companion('krateo-custom-role-stored-0a1b2c3d'))}
LABELS = {f'the label {k}': label(k) for k in (
    'rbac.authorization.k8s.io/aggregate-to-admin', 'rbac.authorization.k8s.io/aggregate-to-view', 'rbac.kyverno.io/aggregate-to-background-controller',
    'rbac.kyverno.io/aggregate-to-admission-controller', 'policies.kyverno.io/a', 'krateo.io/capability-id', 'krateo.io/capability', 'a')}
# what a create and an update of each kind may not contain
REFUSED = {
    'read': {
        'a rule on another group than the name': rule(apiGroups=['batch']), 'the core group': rule(apiGroups=['']), 'every group': rule(apiGroups=['*']),
        'two groups': lambda d: d['rules'][0]['apiGroups'].append('batch'), 'a write verb': rule(verbs=['get', 'delete']), 'every verb': rule(verbs=['*']),
        'one resource': rule(resources=['deployments']), 'resourceNames': rule(resourceNames=['a']), 'a second rule': more_rules(SECRETS),
        'nonResourceURLs': more_rules({'nonResourceURLs': ['/metrics'], 'verbs': ['get']}), 'no rule': lambda d: d.update(rules=[]),
        'an aggregationRule': selectors(cap('a')), 'another release': label(AGG, 'other'), 'the label of a custom role': label('krateo.io/custom-role'),
        'a group label that is no hash': label(GL, 'apps'), 'no labels': lambda d: d['metadata'].update(labels={}), **LABELS},
    'custom': {
        'a rule of its own': more_rules(SECRETS), 'no aggregationRule': lambda d: d.pop('aggregationRule'),
        'a selector on another label': selectors({'matchLabels': {'a': 'b'}}), 'a selector on our label': selectors({'matchLabels': {AGG: REL}}),
        'a selector with two labels': selectors(cap('a', b='c')), 'a selector with an empty value': selectors(cap('')),
        'a selector of everything': selectors({}), 'a selector with an expression': selectors({**cap('a'), 'matchExpressions': [{'key': 'a', 'operator': 'Exists'}]}),
        'a selector that is only an expression': selectors({'matchExpressions': [{'key': 'krateo.io/capability-id', 'operator': 'Exists'}]}),
        'one good selector and one bad': selectors(cap('a'), {'matchLabels': {'a': 'b'}}),
        'the read label': label(AGG, REL), 'the label of its companion': label('krateo.io/custom-role-bind'),
        'no label of an aggregated role': lambda d: d['metadata']['labels'].pop('krateo.io/aggregated-role'),
        'no label of a custom role': lambda d: d['metadata']['labels'].pop('krateo.io/custom-role'), **LABELS},
    'bind': {
        'another verb': rule(verbs=['bind', 'escalate']), 'every verb': rule(verbs=['*']), 'another API group': rule(apiGroups=['*']), 'another resource': rule(resources=['clusterroles', 'roles']),
        'another role': rule(resourceNames=['cluster-admin']), 'one more role': lambda d: d['rules'][0]['resourceNames'].append('cluster-admin'),
        'every role': lambda d: d['rules'][0].pop('resourceNames'), 'a second rule': more_rules(SECRETS), 'nonResourceURLs': more_rules({'nonResourceURLs': ['*'], 'verbs': ['get']}),
        'no rule': lambda d: d.update(rules=[]), 'an aggregationRule': selectors(cap('a')), 'the read label': label(AGG, REL),
        'the label of a custom role': label('krateo.io/custom-role'), 'the label of an aggregated role': label('krateo.io/aggregated-role'),
        'no label of a companion': lambda d: d['metadata']['labels'].pop('krateo.io/custom-role-bind'), **LABELS}}


def named(doc, name):
    return changed(doc, lambda d: d['metadata'].update(name=name))


CREATE_ACCEPTED = {
    'a read role': NEW['read'], 'a read role of a group with a long name': read('v1alpha1', 'a.long.group.name.' + 'x' * 60 + '.example.com'),
    'a read role of a denied group, with its own hash': read('v1alpha1', 'k8s.keycloak.org'),
    'a custom role': NEW['custom'], **{f'a later label of Kyverno\'s own on {k}': changed(d, label('generate.kyverno.io/later', 'a')) for k, d in NEW.items()},
    'a custom role of one capability': stamped(custom('krateo-custom-role-one-0a1b2c3d', ids=['a'])), 'a companion': NEW['bind']}
CREATE_REFUSED = {
    'a custom role without the prefix': stamped(custom('foo-0a1b2c3d')), 'a companion of a role without the prefix': stamped(companion('foo-0a1b2c3d')),
    'a role of no kind': named(NEW['read'], 'some-role'), 'the name of the aggregated role': named(NEW['read'], NAME),
    'a read role of a denied group without its hash': changed(read('v1alpha1', 'k8s.keycloak.org'), label(GL, 'a' * 32)),
    'a read role of a group in adminReadAggregatedApis': read('v1beta1', 'metrics.k8s.io'),
    'a custom role with a name of another form': named(NEW['custom'], 'krateo-custom-role-new'), 'a custom role named like a companion': named(NEW['custom'], 'krateo-custom-role-new-0a1b2c3d-bind'),
    'a custom role named like a read role': named(NEW['custom'], f'{NAME}-api-v1.apps'),
    'a companion with a name of another form': named(stamped(companion('cluster-admin')), 'cluster-admin-bind'), 'a companion named like a custom role': named(NEW['bind'], 'krateo-custom-role-new-0a1b2c3d')}
FOREIGN = [{'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'ClusterRole', 'metadata': {'name': n}, 'rules': []} for n in ('foreign', 'krateo-custom-role-foreign-0a1b2c3d', 'krateo-custom-role-foreign-0a1b2c3d-bind')]


class Cluster:
    def __init__(self, tmp):
        self.config = f'{tmp}/kubeconfig'

    def k(self, *args, doc=None):
        return run(['kubectl', '--kubeconfig', self.config, *args], input='\n---\n'.join(json.dumps(d) for d in doc) if doc else None)

    def must(self, *args, doc=None):
        r = self.k(*args, doc=doc)
        if r.returncode:
            raise SystemExit(f'kubectl {" ".join(args[:3])} failed:\n{r.stderr[-800:]}')
        return r

    def rules_of(self, doc):
        return json.loads(self.must('get', 'clusterrole', doc['metadata']['name'], '-o', 'json').stdout).get('rules') or []

    def write(self, verb, doc):
        return self.k(verb, '--as', ACCOUNT, '--dry-run=server', '-f', '-', doc=[doc])


def refused(r):
    return r.returncode != 0 and f"ValidatingAdmissionPolicy '{POLICY}'" in r.stderr


def wait_for(what, test):
    for _ in range(90):
        if test():
            return
        time.sleep(1)
    raise SystemExit(f'{what}: not after 90 seconds')


def cases(c, f, check_on):
    """Every case once. With the policy: accepted or refused as listed. Without its binding: all accepted."""
    n = 0

    def one(what, r, want):
        nonlocal n
        n += 1
        ok = refused(r) if want == 'refused' else r.returncode == 0
        if not ok:
            f.append(f'{"with" if check_on else "without"} the binding, {what}: must be {want}, got {r.returncode} {r.stderr.strip()[-300:]}')
    no = 'refused' if check_on else 'accepted'
    for what, doc in CREATE_ACCEPTED.items():
        one(f'create {what}', c.write('create', doc), 'accepted')
    for what, doc in CREATE_REFUSED.items():
        one(f'create {what}', c.write('create', doc), no)
    for kind, changes in REFUSED.items():
        for what, fn in changes.items():
            one(f'create {kind}: {what}', c.write('create', changed(NEW[kind], fn)), no)
            one(f'update {kind}: {what}', c.write('replace', changed(STORED[kind], fn)), no)
        one(f'update {kind}: nothing changed', c.write('replace', STORED[kind]), 'accepted')
        one(f'delete {kind}', c.k('delete', 'clusterrole', STORED[kind]['metadata']['name'], '--as', ACCOUNT, '--dry-run=server'), 'accepted')
        for other in STORED:
            if other != kind:
                one(f'update {kind} into {other}', c.write('replace', named(STORED[other], STORED[kind]['metadata']['name'])), no)
    # a custom role's rules are filled by the API server's own controller: an update may carry them as they are, and nothing else
    filled = c.rules_of(STORED['custom'])
    if not filled:
        f.append('the stored custom role has no rules: the case of unchanged rules looks at nothing')
    one('update custom: the rules it has', c.write('replace', changed(STORED['custom'], lambda d: d.update(rules=filled))), 'accepted')
    one('update custom: other capabilities', c.write('replace', changed(STORED['custom'], selectors(cap('a'), cap('b'), cap('c')))), 'accepted')
    one('update custom: the rules it has and one more', c.write('replace', changed(STORED['custom'], lambda d: d.update(rules=filled + [SECRETS]))), no)
    for doc in FOREIGN:
        who = doc['metadata']['name']
        one(f'update {who}', c.write('replace', doc), no)
        one(f'delete {who}', c.k('delete', 'clusterrole', who, '--as', ACCOUNT, '--dry-run=server'), no)
        kind = 'bind' if who.endswith('-bind') else 'custom'
        one(f'update {who} into {kind}', c.write('replace', named(STORED[kind], who) if kind == 'custom' else stamped(companion(who[:-5]))), no)
    # an expression that costs too much refuses the write: a large custom role stays far below the limit
    large = c.rules_of(LARGE)
    if len(large) < 2000:
        f.append(f'the large custom role has only {len(large)} rules')
    one('update a custom role with 50 selectors and 2000 rules', c.write('replace', changed(LARGE, lambda d: d.update(rules=large))), 'accepted')
    # other accounts are not affected
    one('create a role of no kind, another account', c.k('create', '--dry-run=server', '-f', '-', doc=[CREATE_REFUSED['a role of no kind']]), 'accepted')
    return n


LARGE = stamped(custom('krateo-custom-role-large-0a1b2c3d', ids=['large'] + [f'c{i}' for i in range(49)]))
CAPABILITIES = [
    {'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'ClusterRole', 'metadata': {'name': f'capability-{i}', 'labels': {'krateo.io/capability-id': i}},
     'rules': [{'apiGroups': [f'g{n}.example.com'], 'resources': ['things'], 'verbs': ['get']} for n in range(size)]} for i, size in (('a', 2), ('large', 2000))]


def cel(v):
    """A CEL literal; every value is dyn, because a map in CEL has one type of value."""
    if isinstance(v, dict):
        return '{' + ', '.join(f'{json.dumps(k)}: dyn({cel(x)})' for k, x in v.items()) + '}'
    if isinstance(v, (list, tuple)):
        return '[' + ', '.join(f'dyn({cel(x)})' for x in v) + ']'
    return json.dumps(v)


class NotChecked(Exception):
    """Something this test needs could not be fetched: nothing is known about the shapes."""


def pinned_chart():
    with open(f'{REPO}/{CAPABILITY_FILE}', encoding='utf-8') as fh:
        d = yaml.safe_load(fh)
    repo, chart = d['chart'].rsplit('/', 1)
    return repo, chart, str(d['version'])


def shape_variables(tmp, version):
    """The variables of the published chart's policy that writes custom roles."""
    repo, chart, _ = pinned_chart()
    dst = f'{tmp}/published-{version}'
    for wait in (3, 10, 30, 0):
        r = run(['helm', 'pull', f'{repo}/{chart}', '--version', version, '--untar', '-d', dst])
        if r.returncode == 0:
            break
        shutil.rmtree(dst, ignore_errors=True)
        time.sleep(wait)
    else:
        raise NotChecked(f'{chart} {version} could not be downloaded from {repo}: {r.stderr.strip()[-300:]}')
    r = run(['helm', 'template', 'c', f'{dst}/{chart}', '--kube-version', '1.37.0', '--set', 'customRoles.enabled=true'])
    if r.returncode:
        raise SystemExit(f'rendering {chart} {version} failed:\n{r.stderr[-800:]}')
    docs = [d for d in yaml.safe_load_all(r.stdout) if d]
    writers = [d for d in docs if d['kind'] == 'GeneratingPolicy' and 'aggregationRule' in json.dumps(d)]
    if len(writers) != 1:
        raise SystemExit(f'{chart} {version}: expected one policy that writes custom roles, got {[d["metadata"]["name"] for d in writers]}')
    return {v['name']: v['expression'] for v in writers[0]['spec']['variables']}


def upstream():
    """Whether the custom roles of the latest installer release still have the shapes this repository checks against. Fails only when they differ."""
    spec = importlib.util.spec_from_file_location('dryrun', f'{REPO}/scripts/test-server-dry-run.py')
    dryrun = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dryrun)
    _, chart, ours = pinned_chart()
    try:
        try:
            theirs = str((dryrun.installer_pins().get(chart) or {}).get('version') or '')
        except SystemExit as x:
            raise NotChecked(str(x)) from x
        if not theirs:
            raise NotChecked(f'the latest installer release pins no version of {chart}')
        if theirs == ours:
            print(f'{chart} {ours}: the latest installer release pins the same version')
            return 0
        with tempfile.TemporaryDirectory() as tmp:
            old, new = shape_variables(tmp, ours), shape_variables(tmp, theirs)
    except NotChecked as x:
        print('::warning::NOT CHECKED: ' + ' '.join(str(x).split()))
        return 0
    moved = f'{chart} has moved from {ours} to {theirs} in the latest installer release'
    differ = [x for x in ('title', 'roleName', 'role') if ' '.join(old.get(x, '').split()) != ' '.join(new.get(x, '').split())]
    if not differ:
        print(f'::notice::{moved}; the shapes of a custom role are the same. Raise the version in {CAPABILITY_FILE} at the next occasion.')
        return 0
    print(f'::error::{moved}, and its policy writes custom roles by other expressions ({", ".join(differ)}). What to do: set version {theirs} in {CAPABILITY_FILE} '
          'and open a pull request; if test-admins-read-cluster.py is red there, change the two shapes in it and in helm/portal/templates/rbac.admins-read.yaml '
          'to what the chart writes now.')
    return 1


def published(c, tmp, f):
    """What the published capability chart's policy writes for two requests, evaluated by the API server, is custom() and companion()."""
    _, chart, version = pinned_chart()
    var = shape_variables(tmp, version)
    prefix = re.match(r'\s*"([^"]+)"', var['roleName']).group(1)
    ids, want, uids = ['a', 'b'], [], {}
    for name, title in (('plain', ''), ('titled', 'A title')):
        c.must('apply', '-f', '-', doc=[{'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': name, 'namespace': 'default'}, 'data': {'capabilities': json.dumps(ids), **({'title': title} if title else {})}}])
        uids[name] = c.must('get', 'configmap', name, '-n', 'default', '-o', 'jsonpath={.metadata.uid}').stdout
        role = f'{prefix}{name}-{uids[name][:8]}'
        want.append((name, [custom(role, name, ids, title), companion(role)]))

    def policy(expected):
        return [{'apiVersion': 'admissionregistration.k8s.io/v1', 'kind': 'ValidatingAdmissionPolicy', 'metadata': {'name': 'published-shapes'}, 'spec': {
            'failurePolicy': 'Fail', 'matchConstraints': {'resourceRules': [{'apiGroups': [''], 'apiVersions': ['v1'], 'operations': ['UPDATE'], 'resources': ['configmaps']}]},
            'matchConditions': [{'name': 'ours', 'expression': 'object.metadata.namespace == "default" && object.metadata.name in ["plain", "titled"]'}],
            'variables': [{'name': 'ids', 'expression': json.dumps(ids)}, {'name': 'ok', 'expression': 'true'}, *[{'name': x, 'expression': var[x]} for x in ('title', 'roleName', 'role')]],
            'validations': [{'expression': f'object.metadata.name != "{n}" || variables.role == {cel(w)}', 'message': f'shape of {n}'} for n, w in expected]}},
            {'apiVersion': 'admissionregistration.k8s.io/v1', 'kind': 'ValidatingAdmissionPolicyBinding', 'metadata': {'name': 'published-shapes'}, 'spec': {'policyName': 'published-shapes', 'validationActions': ['Deny']}}]

    def answer(name):
        return c.k('annotate', 'configmap', name, '-n', 'default', '--overwrite', '--dry-run=server', 'a=b')
    # the control first: with one word changed the comparison must refuse, for this reason
    c.must('apply', '-f', '-', doc=policy([(n, changed(w, lambda d: d[1]['rules'][0].update(verbs=['get']))) for n, w in want]))
    wait_for('the comparison of the shapes is in force', lambda: all(f'shape of {n}' in answer(n).stderr for n in uids))
    c.must('apply', '-f', '-', doc=policy(want))
    for name in uids:
        end, r = time.time() + 60, answer(name)
        while r.returncode and time.time() < end:
            time.sleep(1)
            r = answer(name)
        if r.returncode:
            f.append(f'{chart} {version} writes another shape than this chart accepts ({name}): {r.stderr.strip()[-400:]}')
    # and as that account, with the chart's own names
    for name, docs_ in want:
        for d in docs_:
            r = c.write('create', stamped(d))
            if r.returncode:
                f.append(f'{d["metadata"]["name"]} of the published chart is not accepted: {r.stderr.strip()[-300:]}')
    print(f'{chart} {version}: the shapes of {len(want)} requests compared')


def main():
    f, n, unchecked = [], 0, ''
    with tempfile.TemporaryDirectory() as tmp:
        c = Cluster(tmp)
        docs = render(tmp)
        wanted = [d for d in docs if d['kind'] in ('ValidatingAdmissionPolicy', 'ValidatingAdmissionPolicyBinding') or d['metadata']['name'] == WRITER]
        if len(wanted) != 3:
            raise SystemExit(f'expected the policy, its binding and {WRITER}, got {[d["metadata"]["name"] for d in wanted]}')
        try:
            r = run(['kind', 'create', 'cluster', '--name', CLUSTER, '--image', KIND_NODE_IMAGE, '--kubeconfig', c.config, '--wait', '120s'])
            if r.returncode:
                raise SystemExit('kind create cluster failed:\n' + r.stderr[-800:])
            c.must('create', '-f', '-', doc=wanted + CAPABILITIES + FOREIGN + list(STORED.values()) + [LARGE] + [
                {'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'ClusterRoleBinding', 'metadata': {'name': 'writer'},
                 'subjects': [{'kind': 'ServiceAccount', 'name': 'writer', 'namespace': 'policies'}],
                 'roleRef': {'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'ClusterRole', 'name': WRITER}}])
            wait_for('the custom roles have their rules', lambda: c.rules_of(STORED['custom']) and len(c.rules_of(LARGE)) >= 2000)
            wait_for('the policy is in force', lambda: refused(c.write('create', CREATE_REFUSED['a role of no kind'])))
            n += cases(c, f, True)
            try:
                published(c, tmp, f)
            except NotChecked as x:
                unchecked = str(x)
            warn = c.must('get', 'validatingadmissionpolicy', POLICY, '-o', 'jsonpath={.status.typeChecking.expressionWarnings}').stdout
            if warn:
                f.append(f'the API server warns about the expressions: {warn[:600]}')
            # control for the two cases of the prefix
            loose = json.loads(json.dumps([d for d in docs if d['kind'] == 'ValidatingAdmissionPolicy']).replace('"^krateo-custom-role-'.replace('"', '\\"'), '\\"^'))
            if loose == [d for d in docs if d['kind'] == 'ValidatingAdmissionPolicy']:
                raise SystemExit('the control without the prefix changed nothing')
            c.must('replace', '-f', '-', doc=loose)
            for what in ('a custom role without the prefix', 'a companion of a role without the prefix'):
                wait_for(f'control: {what} is accepted', lambda: c.write('create', CREATE_REFUSED[what]).returncode == 0)
                n += 1
            # an empty adminReadAggregatedApis is an empty list in the expressions
            none = [d for d in render(tmp, 'adminReadAggregatedApis=null') if d['kind'] == 'ValidatingAdmissionPolicy']
            c.must('replace', '-f', '-', doc=none)
            wait_for('no aggregated group is refused any more', lambda: c.write('create', CREATE_REFUSED['a read role of a group in adminReadAggregatedApis']).returncode == 0)
            n += 1
            c.must('delete', 'validatingadmissionpolicybinding', POLICY)
            wait_for('the binding is gone', lambda: c.write('create', CREATE_REFUSED['a role of no kind']).returncode == 0)
            n += cases(c, f, False)
        finally:
            run(['kind', 'delete', 'cluster', '--name', CLUSTER])
    for x in f:
        print('  ' + x)
    if unchecked:
        print(f'NOT CHECKED: the shapes of the published custom roles. {unchecked}')
    print(f'test-admins-read-cluster: {n} writes, {len(f)} finding(s)' + (', the published shapes NOT CHECKED' if unchecked else ''))
    return 1 if f else 2 if unchecked else 0


if __name__ == '__main__':
    try:
        sys.exit(upstream() if '--upstream' in sys.argv[1:] else main())
    except NotChecked as why:
        print(f'NOT CHECKED: {why}')
        sys.exit(2)
