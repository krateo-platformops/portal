#!/usr/bin/env python3
"""Who may change groups (helm/groups-page, `managerGroups`).

Renders the chart and checks: empty (the default) renders no cluster-scoped object and nothing bound to anybody new; one and two groups give one
ClusterRole and one ClusterRoleBinding with the exact rules; a name with a slash is taken as written; no wildcard; the values schema refuses an empty name.
Usage: test-groups-managers.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import os
import shutil
import subprocess
import sys
import tempfile

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RULES = [{'apiGroups': ['identity.krateo.io'], 'resources': ['groups'], 'verbs': ['get', 'list', 'create', 'update', 'delete']},
         {'apiGroups': ['identity.krateo.io'], 'resources': ['groups/people'], 'verbs': ['list', 'create', 'delete']}]


def render(chart, values):
    with tempfile.NamedTemporaryFile('w', suffix='.yaml') as f:
        yaml.safe_dump(values, f)
        f.flush()
        p = subprocess.run(['helm', 'template', 'rel', chart, '-n', 'krateo-system', '-f', f.name], capture_output=True, text=True)
    return p.returncode, [d for d in yaml.safe_load_all(p.stdout) if isinstance(d, dict)] if p.returncode == 0 else p.stderr


def main():
    bad = 0

    def check(what, got, want):
        nonlocal bad
        if got != want:
            bad += 1
            print(f'FAIL {what}: got {got!r}, want {want!r}')

    with tempfile.TemporaryDirectory() as tmp:
        chart = os.path.join(tmp, 'groups-page')
        shutil.copytree(os.path.join(REPO, 'helm', 'groups-page'), chart)
        meta = os.path.join(chart, 'Chart.yaml')
        with open(meta) as f:
            text = f.read()
        with open(meta, 'w') as f:
            f.write(text.replace('CHART_VERSION', '0.0.0'))
        cluster = lambda docs: [d for d in docs if d['kind'] in ('ClusterRole', 'ClusterRoleBinding')]  # noqa: E731
        rc, default = render(chart, {})
        check('default renders', rc, 0)
        check('default: the chart renders its page objects (the check looks at something)', len(default) > 10, True)
        check('default: no cluster role and no cluster binding', cluster(default), [])
        rc, empty = render(chart, {'managerGroups': []})
        check('an empty list: the same objects as the default', empty, default)
        for groups in (['platform-admins'], ['platform-admins', '/platform/group managers']):
            rc, docs = render(chart, {'managerGroups': groups})
            check(f'{groups} renders', rc, 0)
            added = [d for d in docs if d not in default]
            check(f'{groups}: two objects added, nothing else changed', (sorted(d['kind'] for d in added), len(docs)), (['ClusterRole', 'ClusterRoleBinding'], len(default) + 2))
            role = next(d for d in added if d['kind'] == 'ClusterRole')
            binding = next(d for d in added if d['kind'] == 'ClusterRoleBinding')
            check(f'{groups}: the rules', role['rules'], RULES)
            check(f'{groups}: the subjects, names as written', [(s['kind'], s['name']) for s in binding['subjects']], [('Group', g) for g in groups])
            check(f'{groups}: the binding names the role', binding['roleRef']['name'], role['metadata']['name'])
            check(f'{groups}: the name carries the release', role['metadata']['name'], 'rel-groups-managers')
            check(f'{groups}: no wildcard', [v for r in role['rules'] for k in ('apiGroups', 'resources', 'verbs') for v in r[k] if '*' in v], [])
        rc, out = render(chart, {'managerGroups': ['']})
        check('the schema refuses an empty name', (rc != 0, 'managerGroups' in str(out)), (True, True))
    print(f'groups managers: {bad} failure(s)')
    return bad


if __name__ == '__main__':
    sys.exit(main())
