#!/usr/bin/env python3
"""The shell's docs links ConfigMap and the Agentiko licence access RESTAction (portal chart).

  portal-docs-links     the three docs keys come from values, empty by default; every signed-in person may `get` that one
                        ConfigMap by name and nothing else (Role + RoleBinding to system:authenticated, namespaced).
  agentiko-licence-access  a SelfSubjectAccessReview as the caller: verb patch on configmaps, naming the frontend's config
                        ConfigMap in the release namespace; output { allowed, evaluated }, allowed only when the review said yes.
JQ=<gojq> runs the filters on the engine snowplow uses.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.path.join(HERE, '..', 'helm', 'portal')
JQ = os.environ.get('JQ', 'jq')
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def render(*sets):
    with tempfile.TemporaryDirectory() as tmp:
        c = os.path.join(tmp, 'c')
        subprocess.run(['cp', '-r', CHART, c], check=True)
        m = os.path.join(c, 'Chart.yaml')
        t = open(m).read().replace('CHART_VERSION', '0.0.0-test')
        open(m, 'w').write(t)
        cmd = ['helm', 'template', 'a', c, '--namespace', 'krateo-system'] + [x for s in sets for x in ('--set', s)]
        p = subprocess.run(cmd, capture_output=True, text=True)
        if p.returncode:
            raise SystemExit(p.stderr[-800:])
        return [d for d in yaml.safe_load_all(p.stdout) if isinstance(d, dict)]


def named(docs, kind, name):
    return [d for d in docs if d['kind'] == kind and d['metadata']['name'] == name][0]


def jq(expr, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(expr)
    out = subprocess.run([JQ, '-c', '-f', fh.name], input=json.dumps(data), capture_output=True, text=True, check=True).stdout
    return json.loads(out)


docs = render()
cm = named(docs, 'ConfigMap', 'portal-docs-links')
check('docs links: three keys, empty by default', cm['data'], {'platformReviewUrl': '', 'installSettingsUrl': '', 'builderGuideUrl': ''})
cm = named(render('docs.builderGuideUrl=https://docs.example.org/builder'), 'ConfigMap', 'portal-docs-links')
check('docs links: a value is carried', cm['data']['builderGuideUrl'], 'https://docs.example.org/builder')
role = named(docs, 'Role', 'authenticated-get-portal-docs-links')
check('docs links: get on that one ConfigMap and nothing else', role['rules'], [{'apiGroups': [''], 'resources': ['configmaps'], 'resourceNames': ['portal-docs-links'], 'verbs': ['get']}])
rb = named(docs, 'RoleBinding', 'authenticated-get-portal-docs-links')
check('docs links: bound to system:authenticated in the release namespace', (rb['subjects'], rb['metadata']['namespace']), ([{'kind': 'Group', 'name': 'system:authenticated', 'apiGroup': 'rbac.authorization.k8s.io'}], 'krateo-system'))

ra = named(docs, 'RESTAction', 'agentiko-licence-access')['spec']
step = ra['api'][0]
attrs = json.loads(step['payload'])['spec']['resourceAttributes']
check('licence: asks to patch the frontend config ConfigMap, in the release namespace', attrs, {'group': '', 'resource': 'configmaps', 'verb': 'patch', 'namespace': 'krateo-system', 'name': 'frontend-config-vars'})
check('licence: the review is made as the caller (no endpointRef)', 'endpointRef' in step, False)
yes = jq(step['filter'], {'mayActivate': {'status': {'allowed': True}}})
no = jq(step['filter'], {'mayActivate': {'status': {'allowed': False}}})
none = jq(step['filter'], {'mayActivate': {}})
check('licence: step output', (yes, no, none), ({'allowed': True, 'evaluated': True}, {'allowed': False, 'evaluated': True}, {'allowed': False, 'evaluated': False}))
final = lambda d: jq(ra['filter'], d)
check('licence: output allowed only on a yes', (final({'mayActivate': yes}), final({'mayActivate': no}), final({})),
      ({'allowed': True, 'evaluated': True}, {'allowed': False, 'evaluated': True}, {'allowed': False, 'evaluated': False}))
check('licence: an unevaluated review is distinguishable from a refusal (the rail hides the button only on evaluated true, allowed false)', (final({'mayActivate': no}), final({})), ({'allowed': False, 'evaluated': True}, {'allowed': False, 'evaluated': False}))
check('licence: a renamed config map is followed', json.loads(named(render('licence.frontendConfigMap=fe-config-vars'), 'RESTAction', 'agentiko-licence-access')['spec']['api'][0]['payload'])['spec']['resourceAttributes']['name'], 'fe-config-vars')

if failures:
    print('FAIL: ' + str(len(failures)) + ' failure(s)')
    for f in failures:
        print('  ' + f)
    sys.exit(1)
print('ok: shell docs links and licence access (0 failure(s))')
