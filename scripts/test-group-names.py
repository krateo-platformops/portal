#!/usr/bin/env python3
"""
test-group-names: a group is a VALUE and, in an object NAME, a safe string.

An identity provider may send groups as full paths ("/admins", "/acme/dev"). Two things have to hold, and this renders the real charts to prove both:

  1. THE GROUPS THE PORTAL'S OWN BINDINGS GRANT TO ARE VALUES, each role a LIST (portal `groups.admins|devs|sre`, settings-page `groups.admins|devs`),
     defaulting to today's names. A list carries the bare name and the full path at once, for the window while an install moves from one to the other:
     one Group subject per name, every basic User in all of them, the settings comparisons true for either name, and the Users forms writing the
     whole list of the chosen role. No literal `admins`, `devs` or `sre` subject is left behind.
  2. AN OBJECT NAMED FROM A GROUP (a Role, RoleBinding or ClusterRole: `<group>-read-reviews-pages`) never carries a "/": `portal.groupObjectName`
     (keycloak-provider's sanitiser, byte for byte) leaves a string with no "/" as it was (so every default renders the same bytes) and turns one
     with a "/" into its words plus a short sha256 of the whole string, so "/a-b" and "/a/b" are two names. The subject keeps the raw string.

`scripts/render-diff.py` holds the other half: every chart at its defaults renders byte-identical to main.
Usage: test-group-names.py. Exit code = failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
HELM = os.path.join(HERE, '..', 'helm')
LEGAL = re.compile(r'^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$')
failures = []


def check(what, ok, detail=''):
    print(f'[{"PASS" if ok else "FAIL"}] {what}' + ('' if ok else f': {detail}'))
    if not ok:
        failures.append(what)


def helm(chart, sets=(), flags=()):
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, 'chart')
        shutil.copytree(os.path.join(HELM, chart), staged)
        meta = os.path.join(staged, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text.replace('CHART_VERSION', '0.0.0-dev').replace('APP_VERSION', '0.0.0-dev'))
        proc = subprocess.run(['helm', 'template', 'rel', staged, '--namespace', 'krateo-system'] + [a for s in sets for a in ('--set-string', s)] + [a for s in flags for a in ('--set', s)],
                              capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise SystemExit(f'helm template {chart} failed:\n{proc.stderr.strip()}')
        return proc.stdout, [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def names_for(strings):
    """The helper's answer for each string, by rendering a throwaway chart that holds only the portal's copy of it."""
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, 'templates'))
        shutil.copy(os.path.join(HELM, 'portal', 'templates', '_group-name.tpl'), os.path.join(tmp, 'templates'))
        with open(os.path.join(tmp, 'Chart.yaml'), 'w', encoding='utf-8') as fh:
            fh.write('apiVersion: v2\nname: probe\nversion: 0.0.0\n')
        with open(os.path.join(tmp, 'templates', 'out.yaml'), 'w', encoding='utf-8') as fh:
            fh.write('kind: ConfigMap\napiVersion: v1\nmetadata:\n  name: probe\ndata:\n{{- range $i, $g := .Values.groups }}\n  g{{ $i }}: {{ include "portal.groupObjectName" $g | quote }}\n{{- end }}\n')
        values = os.path.join(tmp, 'v.yaml')
        with open(values, 'w', encoding='utf-8') as fh:
            yaml.safe_dump({'groups': strings}, fh)
        proc = subprocess.run(['helm', 'template', 'probe', tmp, '-f', values], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise SystemExit(f'helm template probe failed:\n{proc.stderr.strip()}')
        data = next(yaml.safe_load_all(proc.stdout))['data']
        return [data[f'g{i}'] for i in range(len(strings))]


def subjects(docs):
    """(kind of the doc, group name) of every Group subject."""
    out = []
    for doc in docs:
        for sub in doc.get('subjects') or []:
            if sub.get('kind') == 'Group':
                out.append((doc.get('kind'), sub.get('name')))
    return out


def main():
    # 1. The helper: keycloak-provider's sanitiser, byte for byte (one audit grep finds every owner of a path-derived binding).
    vectors = {'admins': 'admins', '/admins': 'admins-40bbcd59', '/acme/dev': 'acme-dev-efbac2ff', '/a-b': 'a-b-590bb8f6', '/a/b': 'a-b-662b7b62',
               '/Acme/Dev': 'acme-dev-3adbc4e4', '/äöü': 'g-b89339fa', 'Dev_Team': 'Dev_Team', 'a:b_c.d-e': 'a:b_c.d-e'}
    got = dict(zip(vectors, names_for(list(vectors))))
    check('the sanitiser answers its vectors: ' + ', '.join(f'{k}={v}' for k, v in vectors.items()), got == vectors, got)
    check('"/a-b" and "/a/b" are two names', got['/a-b'] != got['/a/b'], got)
    check('a string with a "/" always comes back a legal name', all(LEGAL.match(got[g]) for g in vectors if '/' in g), got)
    # 2. A page chart's RBAC, with paths as reader groups.
    out, docs = helm('reviews-page', ['readerGroups={/acme/dev,/a.b,/a/b,admins}'])
    names = [d['metadata']['name'] for d in docs if d.get('kind') in ('Role', 'RoleBinding')]
    check('reviews-page: no Role or RoleBinding name holds a "/"', all('/' not in n for n in names), names)
    check('reviews-page: "/a.b" and "/a/b" get distinct Roles', len(names) == len(set(n for n in names)) * 2, names)
    check('reviews-page: the subjects keep the raw group strings', sorted({n for _k, n in subjects(docs)}) == sorted(['/acme/dev', '/a.b', '/a/b', 'admins']), subjects(docs))
    check('reviews-page: the plain group keeps its name', 'admins-read-reviews-pages' in names, names)
    out, docs = helm('settings-page', ['readerGroups={/acme/dev}', 'editorGroups={/acme/dev}'])
    bad = [d['metadata']['name'] for d in docs if d.get('kind') in ('Role', 'RoleBinding') and '/' in d['metadata']['name']]
    check('settings-page: none of its five group-named RBAC files names an object with a "/"', not bad, bad)
    # 3. The portal's own bindings, with the window (the bare name and the path at once) and with the path alone.
    portal_flags = ['adminGroupWriteAccess=true', 'adminGroupReadAccess=true', 'enableDemoSystemNamespace=true', 'enableIncidentResponse=true', 'enableCyberjokerUser=true']
    for label, lists in (('the window', {'admins': ['admins', '/admins'], 'devs': ['devs', '/dev'], 'sre': ['sre', '/sre']}),
                         ('the path alone', {'admins': ['/admins'], 'devs': ['/dev'], 'sre': ['/sre']})):
        sets = [f'groups.{role}[{i}]={name}' for role, names in lists.items() for i, name in enumerate(names)]
        out, docs = helm('portal', sets, portal_flags)
        by_role = {}
        for doc in docs:
            for sub in doc.get('subjects') or []:
                if sub.get('kind') == 'Group' and sub.get('name') in {n for names in lists.values() for n in names}:
                    by_role.setdefault((doc['kind'], doc['metadata'].get('namespace', ''), doc['metadata']['name']), []).append(sub['name'])
        want = {n for names in lists.values() for n in names}
        check(f'portal, {label}: every name of every role is a Group subject', {n for v in by_role.values() for n in v} == want, by_role)
        check(f'portal, {label}: a binding carries ALL of its role\'s names, one subject each, none twice', all(len(v) == len(set(v)) for v in by_role.values()), by_role)
        check(f'portal, {label}: no admins, devs or sre subject is left as a literal unless the list names it',
              not ({'admins', 'devs', 'sre'} - want & {n for _k, n in subjects(docs)}), subjects(docs))
        users = {d['metadata']['name']: d['spec'].get('groups') for d in docs if d.get('kind') == 'User'}
        check(f'portal, {label}: the basic admin and cyberjoker users belong to the whole list', users.get('admin') == lists['admins'] and users.get('cyberjoker') == lists['devs'], users)
    # 3b. Page-group object names, per element: the bare name and the path are two objects.
    out, docs = helm('reviews-page', ['readerGroups={admins,/admins}'])
    roles = sorted(d['metadata']['name'] for d in docs if d.get('kind') == 'Role')
    check('reviews-page, the window: the bare name and the path get distinct objects', len(roles) == 2 and roles[0] != roles[1], roles)
    # 4. Settings, with the window: what it compares, and what the forms write. The jq is the rendered chart's own, run with the jq binary.
    win = ['groups.admins[0]=admins', 'groups.admins[1]=/admins', 'groups.devs[0]=devs', 'groups.devs[1]=/devs']
    out, docs = helm('settings-page', win)
    by = {(d['kind'], d['metadata']['name']): d for d in docs}
    binding = by[('RESTAction', 'settings-admins-binding')]['spec']['filter']
    account = by[('RESTAction', 'settings-user-account')]['spec']['filter']

    def jq(program, data):
        proc = subprocess.run(_jqprog.argv('jq', program), input=json.dumps(data), capture_output=True, text=True, check=False)
        return json.loads(proc.stdout) if proc.returncode == 0 and proc.stdout.strip() else proc.stderr.strip()

    def bound(name):
        return jq(binding, {'bindings': {'items': [{'roleRef': {'kind': 'ClusterRole', 'name': 'cluster-admin'}, 'subjects': [{'kind': 'Group', 'name': name}]}]}})['state']
    check('settings, the window: the admin binding is read for either name, and not for another', (bound('admins'), bound('/admins'), bound('admin')) == ('bound', 'bound', 'notBound'), (bound('admins'), bound('/admins'), bound('admin')))

    def account_of(groups):
        got = jq(account, {'bindings': {'items': []}, 'basicUsers': [{'name': 'u', 'groups': groups}], 'username': 'u'})
        return (got['group'], got['otherGroups']) if isinstance(got, dict) else got
    check('settings, the window: a user is an administrator by either name, a developer by either, and keeps other groups',
          (account_of(['/admins', 'x']), account_of(['admins']), account_of(['/devs']), account_of(['devs', 'y']), account_of(['z']), account_of(['admins', '/admins', 'devs']))
          == (('admins', ['x']), ('admins', []), ('devs', []), ('devs', ['y']), ('none', ['z']), ('admins', [])),
          [account_of(['/admins', 'x']), account_of(['admins']), account_of(['/devs']), account_of(['devs', 'y']), account_of(['z']), account_of(['admins', '/admins', 'devs'])])

    def written(value, **json_in):
        expr = value.strip()
        assert expr.startswith('${') and expr.endswith('}'), expr
        return jq(expr[2:-1].strip(), {'json': json_in})
    create_value = next(o['value'] for r in by[('Form', 'settings-user-create')]['spec']['widgetData']['actions']['rest'] for o in r.get('ops', []) for o in o.get('payloadToOverride', []) if o.get('name') == 'spec.groups')
    check('settings create form, the window: a chosen role writes its whole list; none writes nothing',
          (written(create_value, group='admins'), written(create_value, group='devs'), written(create_value, group='none')) == (['admins', '/admins'], ['devs', '/devs'], None),
          (written(create_value, group='admins'), written(create_value, group='devs'), written(create_value, group='none')))
    group_value = next(o['value'] for o in by[('Form', 'settings-user-group')]['spec']['widgetData']['actions']['rest'][0]['ops'][0]['payloadToOverride'] if o.get('name') == 'spec.groups')
    check('settings group form, the window: the chosen role\'s whole list, with the groups the form does not offer kept',
          (written(group_value, group='admins', otherGroups=['x']), written(group_value, group='none', otherGroups=[]), written(group_value, group='none', otherGroups=['x']))
          == (['x', 'admins', '/admins'], None, ['x']),
          (written(group_value, group='admins', otherGroups=['x']), written(group_value, group='none', otherGroups=[]), written(group_value, group='none', otherGroups=['x'])))
    out, docs = helm('settings-page', ['groups.admins[0]=/admins', 'groups.devs[0]=/devs'])
    by = {(d['kind'], d['metadata']['name']): d for d in docs}
    check('settings, the path alone: the comparison reads the path, not the bare name',
          jq(by[('RESTAction', 'settings-admins-binding')]['spec']['filter'], {'bindings': {'items': [{'roleRef': {'kind': 'ClusterRole', 'name': 'cluster-admin'}, 'subjects': [{'kind': 'Group', 'name': 'admins'}]}]}})['state'] == 'notBound', '')
    print(f'group names: {len(failures)} failure(s)')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
