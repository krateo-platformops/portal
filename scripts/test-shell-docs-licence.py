#!/usr/bin/env python3
"""The shell's docs links ConfigMap and the Agentiko licence access RESTAction (portal chart).

  portal-docs-links     the three docs keys come from values, empty by default; every signed-in person may `get` that one
                        ConfigMap by name and nothing else (Role + RoleBinding to system:authenticated, namespaced).
  agentiko-licence-access  an `access` stage (the caller's own RBAC, snowplow 1.12.92): verb patch on configmaps, naming the frontend's
                        config ConfigMap in the release namespace; output { allowed, evaluated }, allowed only when it said yes.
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
check('licence: a bare access stage (no verb, path, headers or payload; the RESTAction stays stored and pushed)', [k for k in ('verb', 'path', 'headers', 'payload', 'endpointRef') if k in step], [])
check('licence: asks to patch the frontend config ConfigMap, in the release namespace', step['access'],
      {'verb': 'patch', 'group': '', 'resource': 'configmaps', 'namespace': 'krateo-system', 'name': 'frontend-config-vars'})
ans = lambda allowed: [{'verb': 'patch', 'group': '', 'resource': 'configmaps', 'namespace': 'krateo-system', 'name': 'frontend-config-vars', 'allowed': allowed}]
final = lambda d: jq(ra['filter'], d)
check('licence: output allowed only on a yes', (final({'mayActivate': ans(True)}), final({'mayActivate': ans(False)}), final({})),
      ({'allowed': True, 'evaluated': True}, {'allowed': False, 'evaluated': True}, {'allowed': False, 'evaluated': False}))
check('licence: no answer (the stage failed) is distinguishable from a refusal (the rail hides the button only on evaluated true, allowed false)',
      (final({'mayActivate': ans(False)}), final({}), final({'mayActivate': []})), ({'allowed': False, 'evaluated': True}, {'allowed': False, 'evaluated': False}, {'allowed': False, 'evaluated': False}))
check('licence: a renamed config map is followed', named(render('licence.frontendConfigMap=fe-config-vars'), 'RESTAction', 'agentiko-licence-access')['spec']['api'][0]['access']['name'], 'fe-config-vars')

if failures:
    print('FAIL: ' + str(len(failures)) + ' failure(s)')
    for f in failures:
        print('  ' + f)
    sys.exit(1)
print('ok: shell docs links and licence access (0 failure(s))')
