#!/usr/bin/env python3
"""The install form and the clusters (deploy.targetRef): when the chart can deploy on a cluster of its own choosing, the form says whether that choice
could be offered. The `targets` read is cut by a userAccessFilter, so without the right to list clusters it is an EMPTY list and no error; an `access`
stage (list kubernetestargets) tells "no cluster is registered" from "you cannot see the clusters".
  none: no notice (nothing to choose);  some: the cluster field, no unread notice;  not visible: the unread notice;  read failed: the unread notice;
  a chart without a target field: no notice, whatever the clusters.
Usage: test-install-form-targets.py. Needs helm and jq. Exit code = failed checks."""
if __name__ == '__main__':
    import _args
    _args.check()
import copy, importlib.util, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
_s = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_s); _s.loader.exec_module(tbi)
fails = []
def expect(what, got, want):
    if got != want: fails.append(f'{what}: got {got!r}, want {want!r}')

chart = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'marketplace-page')))
UNREAD = 'app.shared.target-health.notice-unread-title'
DENIED = 'app.shared.target-health.notice-denied-title'
HUB = 'app.marketplace.install.field-deploy-cluster'
def target(name='prod-us'):
    return {'metadata': {'name': name, 'namespace': 'krateo-system'}, 'status': {'connectionStatus': 'Healthy', 'version': 'v1.36.2', 'conditions': [{'type': 'Ready', 'status': 'True'}]}}
def run(targets, may=None, schema=True, name='aws-ec2-instance'):
    r = copy.deepcopy(tbi.CLOSED)
    r['targets'] = targets
    if may is not None: r['mayListTargets'] = may
    if not schema: r['crd']['spec']['versions'][0]['schema']['openAPIV3Schema']['properties']['spec']['properties'].pop('deploy')
    f = tbi.resolve(chart, 'blueprint-install-formdef', r, {'name': name})
    return ([n.get('titleKey') for n in f['notices']], HUB in str(f.get('schemaSpec')))
# the right is asked where the form reads the clusters: the release namespace (a namespaced Role), not cluster-wide
import re
ra = chart.get('RESTAction', 'blueprint-install-formdef')['spec']
offered_ns = re.search(r'targetChoices\(\$allTargets; "([^"]+)"\)', ra['filter']).group(1)
stage = [x for x in chart.get('RESTAction', 'blueprint-install-formdef')['spec']['api'] if x['name'] == 'mayListTargets'][0]
expect('mayListTargets asks list kubernetestargets in the release namespace', (stage['access']['verb'], stage['access']['resource'], stage['access'].get('namespace')), ('list', 'kubernetestargets', offered_ns))
expect('...and the namespace is set (not cluster-wide)', bool(stage['access'].get('namespace')), True)
yes, no = [{'allowed': True}], [{'allowed': False}]
n, field = run({'items': []}, yes);   expect('none registered (may list): no notice, no cluster field', (UNREAD in n or DENIED in n, field), (False, False))
n, field = run({'items': [target()]}, yes); expect('some: the cluster field, no unread notice', (UNREAD in n or DENIED in n, field), (False, True))
n, field = run({'items': [target()]}, no);  expect('some visible although the cluster-wide right is no (namespaced right): offered, not unread', (UNREAD in n or DENIED in n, field), (False, True))
n, field = run({'items': []}, no);    expect('not visible (the list is empty and the caller may not list): the denied notice, not the unread one', (DENIED in n, UNREAD in n, field), (True, False, False))
n, field = run('ERROR:forbidden', yes); expect('read failed: the unread notice', (UNREAD in n, field), (True, False))
n, field = run({'items': []}, 'ERROR:x'); expect('the right could not be checked and the list is empty: nothing said (unknown is not "no")', (UNREAD in n or DENIED in n, field), (False, False))
for label, args in (('none', ({'items': []}, yes)), ('not visible', ({'items': []}, no)), ('read failed', ('ERROR:forbidden', yes))):
    n, field = run(*args, schema=False); expect(f'a chart without a target field, {label}: no notice', (UNREAD in n or DENIED in n, field), (False, False))
for f in fails: print('FAIL:', f)
print(f'{len(fails)} failed')
sys.exit(len(fails))
