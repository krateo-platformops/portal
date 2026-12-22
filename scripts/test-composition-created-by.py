#!/usr/bin/env python3
"""Who created a composition: the stamping policy and the row that shows it (compositions-page chart).

  1. The Kyverno MutatingPolicy renders only when `creatorStamp.enabled` (default off, as the agents' stamp), matches every kind of the group
     composition.krateo.io on CREATE and UPDATE (apiVersions and resources "*"), and does not fail closed (a Kyverno outage must not stop
     compositions from being created, updated or deleted).
  2. The page's "Created by" row, over the chart's own jq: a person's username as typed in the stamp; a service account as a controller (never a person);
     no stamp, no row.
  3. When the kyverno CLI is on the path (or KYVERNO names it), the policy is RUN over cases: a create by a person, by a service account, a create that
     brings its own stamp (overwritten with the real one), and an update that leaves the stamp alone. The CLI gives an UPDATE the same object as its old
     object, so a change of the stamp by an update cannot be expressed there; that rule is the same CEL as the registry policy's, proved on kind.
     Without the CLI this part is reported as skipped, and `--require-kyverno` makes that a failure.

Usage: test-composition-created-by.py [--require-kyverno]. Needs helm and jq. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--require-kyverno',))
import json
import os
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.path.join(os.path.dirname(HERE), 'helm', 'compositions-page')
JQ = os.environ.get('JQ', 'jq')
fails = []


def expect(what, got, want):
    if got != want:
        fails.append(f'{what}: got {got!r}, want {want!r}')


def render(*sets):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        shutil.copytree(CHART, copy)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read().replace('CHART_VERSION', '0.0.0').replace('APP_VERSION', '0.0.0')
        open(meta, 'w', encoding='utf-8').write(text)
        args = ['helm', 'template', 'rel', copy] + [a for s in sets for a in ('--set', s)]
        done = subprocess.run(args, capture_output=True, text=True)
        if done.returncode != 0:
            raise SystemExit(f'helm template failed: {done.stderr.strip()[:500]}')
    return [d for d in yaml.safe_load_all(done.stdout) if d]


def jq(program, data):
    p = subprocess.run([JQ, '-c', program], input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f'jq failed: {p.stderr.strip()[:400]}')
    return json.loads(p.stdout)


def main():
    off = [d for d in render() if d['kind'] == 'MutatingPolicy']
    on = [d for d in render('creatorStamp.enabled=true') if d['kind'] == 'MutatingPolicy']
    expect('CONTROL: the policy is not rendered by default', off, [])
    expect('enabled: exactly one policy', [d['metadata']['name'] for d in on], ['composition-created-by'])
    pol = on[0]
    rule = pol['spec']['matchConstraints']['resourceRules'][0]
    expect('it matches every kind of the composition group, on create and update, main resource only',
           (rule['apiGroups'], rule['apiVersions'], rule['resources'], sorted(rule['operations'])), (['composition.krateo.io'], ['*'], ['*'], ['CREATE', 'UPDATE']))
    expect('it does not fail closed: a Kyverno outage must not stop every composition', pol['spec']['failurePolicy'], 'Ignore')
    expr = pol['spec']['mutations'][0]['applyConfiguration']['expression']
    expect('the policy is called only on a create or when the stamp differs from the stored one', ('matchConditions' in pol['spec'], 'oldObject' in pol['spec']['matchConditions'][0]['expression'] and 'CREATE' in pol['spec']['matchConditions'][0]['expression']), (True, True))
    expect('a create writes the request user over whatever the object brought (no "+(...)" keep-existing anchor)', ('request.userInfo.username' in expr, '+(' in expr), (True, False))

    # THE ROW
    det = [d for d in render() if d['kind'] == 'Descriptions' and d['metadata']['name'] == 'descriptions-composition-detail-details'][0]
    items = next(t['expression'] for t in det['spec']['widgetDataTemplate'] if t['forPath'] == 'items').strip()[2:-1]
    row = lambda ann: [i for i in jq(items, {'detail': {'metadata': {'annotations': ann, 'labels': {}}}, 'builtFrom': {}}) if i['label'] == 'Created by']
    expect('a person: the username as stamped', row({'krateo.io/created-by': 'alex.rivera'}), [{'label': 'Created by', 'labelKey': 'app.compositions.details.created-by', 'value': 'alex.rivera', 'valueStyle': 'text'}])
    sa = row({'krateo.io/created-by': 'system:serviceaccount:krateo-system:flux-applier'})
    expect('a service account: a controller with its name, never the account string as a person', [(r['valueKey'], r['valueParams'], r['value']) for r in sa],
           [('app.compositions.details.created-by-controller', {'name': 'flux-applier'}, 'Controller flux-applier')])
    expect('CONTROL: no stamp, no row', (row({}), row({'krateo.io/created-by': ''}), row(None)), ([], [], []))
    expect('CONTROL: another annotation is not read', row({'krateo.io/created-by-x': 'someone'}), [])

    # THE HEADER LINE: the same stamp under the name, in the catalog's words
    hdr = [d for d in render() if d['kind'] == 'PageHeader' and d['metadata']['name'] == 'composition-detail-page-header'][0]
    htp = lambda path: next(t['expression'] for t in hdr['spec']['widgetDataTemplate'] if t['forPath'] == path).strip()[2:-1]
    line = lambda ann, **kw: (jq(htp('subtitle'), dict({'detail': {'metadata': {'annotations': ann}}}, **kw)), jq(htp('subtitleKey'), dict({'detail': {'metadata': {'annotations': ann}}}, **kw)), jq(htp('subtitleParams'), {'detail': {'metadata': {'annotations': ann}}}))
    expect('header, a person: Created by and the username', line({'krateo.io/created-by': 'alex.rivera'}), ('Created by alex.rivera', 'app.compositions.header.created-by', {'kind': 'person', 'name': 'alex.rivera'}))
    expect('header, a service account: a controller with its name', line({'krateo.io/created-by': 'system:serviceaccount:krateo-system:flux-applier'}), ('Created by controller flux-applier', 'app.compositions.header.created-by', {'kind': 'controller', 'name': 'flux-applier'}))
    expect('CONTROL: no stamp, an empty one, a missing composition: no line and no key', [line(a, **k)[:2] for a, k in (({}, {}), ({'krateo.io/created-by': ''}, {}), ({'krateo.io/created-by': 'alex.rivera'}, {'gone': True}), ({'krateo.io/created-by': 'alex.rivera'}, {'unreadable': True}))], [('', '')] * 4)

    # THE POLICY RUN
    cli = os.environ.get('KYVERNO') or shutil.which('kyverno')
    if not cli:
        if '--require-kyverno' in sys.argv:
            fails.append('the kyverno CLI is not available (--require-kyverno)')
        else:
            print('SKIPPED the policy run: no kyverno CLI on the path (set KYVERNO or install it); --require-kyverno makes this a failure')
        return
    with tempfile.TemporaryDirectory() as tmp:
        def w(name, doc):
            with open(os.path.join(tmp, name), 'w', encoding='utf-8') as fh:
                yaml.safe_dump(doc, fh)
        w('policy.yaml', pol)
        def res(name, ann=None):
            meta = {'name': name, 'namespace': 'team-a'}
            if ann is not None:
                meta['annotations'] = ann
            return {'apiVersion': 'composition.krateo.io/v1-0-0', 'kind': 'Postgres', 'metadata': meta, 'spec': {'size': 'small'}}
        cases = [('by-person', 'alex.rivera', None, 'CREATE', 'alex.rivera'),
                 ('by-sa', 'system:serviceaccount:krateo-system:flux-applier', None, 'CREATE', 'system:serviceaccount:krateo-system:flux-applier'),
                 ('brings-own', 'alex.rivera', {'krateo.io/created-by': 'someone.else'}, 'CREATE', 'alex.rivera'),
                 # The CLI gives an UPDATE the same object twice, so the stamp does not differ and Kyverno is not called: the condition skips it.
                 ('update-skipped', 'other.person', {'krateo.io/created-by': 'alex.rivera'}, 'UPDATE', 'alex.rivera', 'skip', True),
                 # CONTROL: the same update against the policy WITHOUT its condition does run, and keeps the stamp: it is the condition that skips it.
                 ('update-runs-without-condition', 'other.person', {'krateo.io/created-by': 'alex.rivera'}, 'UPDATE', 'alex.rivera', 'pass', False)]
        for name, user, ann, op, want, *more in cases:
            expected, with_condition = (more + ['pass', True])[:2] if more else ('pass', True)
            case = os.path.join(tmp, name)
            os.makedirs(case)
            for fname, doc in (('resource.yaml', res(name, ann)), ('userinfo.yaml', {'apiVersion': 'cli.kyverno.io/v1alpha1', 'kind': 'UserInfo', 'metadata': {'name': 'u'}, 'userInfo': {'username': user, 'groups': ['system:authenticated']}})):
                with open(os.path.join(case, fname), 'w', encoding='utf-8') as fh:
                    yaml.safe_dump(doc, fh)
            variant = json.loads(json.dumps(pol))
            if not with_condition:
                variant['spec'].pop('matchConditions')
            with open(os.path.join(case, 'policy.yaml'), 'w', encoding='utf-8') as fh:
                yaml.safe_dump(variant, fh)
            os.makedirs(os.path.join(case, 'crds'))
            with open(os.path.join(case, 'crds', 'postgres.yaml'), 'w', encoding='utf-8') as fh:
                yaml.safe_dump({'apiVersion': 'apiextensions.k8s.io/v1', 'kind': 'CustomResourceDefinition', 'metadata': {'name': 'postgreses.composition.krateo.io'},
                                'spec': {'group': 'composition.krateo.io', 'scope': 'Namespaced', 'names': {'kind': 'Postgres', 'plural': 'postgreses', 'singular': 'postgres'},
                                         'versions': [{'name': 'v1-0-0', 'served': True, 'storage': True, 'schema': {'openAPIV3Schema': {'type': 'object', 'x-kubernetes-preserve-unknown-fields': True}}}]}}, fh)
            with open(os.path.join(case, 'cluster.yaml'), 'w', encoding='utf-8') as fh:
                yaml.safe_dump({'apiVersion': 'cli.kyverno.io/v1alpha1', 'kind': 'ClusterResource', 'metadata': {'name': 'cluster'}, 'spec': {'crds': ['crds/postgres.yaml'], 'resources': [{'apiVersion': 'v1', 'kind': 'Namespace', 'metadata': {'name': 'team-a'}}]}}, fh)
            patched = res(name, {'krateo.io/created-by': want})
            with open(os.path.join(case, 'patched.yaml'), 'w', encoding='utf-8') as fh:
                yaml.safe_dump(patched, fh)
            test = {'apiVersion': 'cli.kyverno.io/v1alpha1', 'kind': 'Test', 'metadata': {'name': name}, 'policies': ['policy.yaml'], 'resources': ['resource.yaml'], 'clusterResources': ['cluster.yaml'], 'userinfo': 'userinfo.yaml',
                    'results': [{'policy': 'composition-created-by', 'isMutatingPolicy': True, 'kind': 'Postgres', 'resources': [name], 'result': expected, **({'patchedResources': 'patched.yaml'} if expected == 'pass' else {}), **({'operation': op} if op != 'CREATE' else {})}]}
            with open(os.path.join(case, 'kyverno-test.yaml'), 'w', encoding='utf-8') as fh:
                yaml.safe_dump(test, fh)
            done = subprocess.run([cli, 'test', case], capture_output=True, text=True)
            expect(f'policy run, {name}: {expected}, the stamp is {want!r}', (done.returncode, 'Fail' in done.stdout), (0, False))
            if done.returncode != 0:
                print(done.stdout[-800:], done.stderr[-400:])
        # CONTROL: the harness can fail. The same create with the wrong expected stamp must be refused by the CLI.
        case = os.path.join(tmp, 'by-person')
        wrong = res('by-person', {'krateo.io/created-by': 'not.the.user'})
        with open(os.path.join(case, 'patched.yaml'), 'w', encoding='utf-8') as fh:
            yaml.safe_dump(wrong, fh)
        done = subprocess.run([cli, 'test', case], capture_output=True, text=True)
        expect('CONTROL: a wrong expected stamp makes the CLI fail (the cases above can fail)', done.returncode != 0, True)


main()
for m in fails:
    print('FAIL:', m)
print(f'{len(fails)} failed')
sys.exit(1 if fails else 0)
