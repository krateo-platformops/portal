#!/usr/bin/env python3
"""
test-group-names: a group is a VALUE and, in an object NAME, a safe string.

An identity provider may send groups as full paths ("/admins", "/acme/dev"). Two things have to hold, and this renders the real charts to prove both:

  1. THE GROUPS THE PORTAL'S OWN BINDINGS GRANT TO ARE VALUES (portal `groups.admins|devs|sre`, settings-page `groups.admins|devs`), defaulting
     to today's names. With a path set, every Group subject, every basic User's `groups` and every settings form/RESTAction comparison follows it,
     and no literal `admins`, `devs` or `sre` subject is left behind.
  2. AN OBJECT NAMED FROM A GROUP (a Role, RoleBinding or ClusterRole: `<group>-read-reviews-pages`) never carries a "/" or any character an object
     name cannot: `portal.groupObjectName` leaves a plain name as it was (so every default renders the same bytes) and turns anything else into its
     words plus a short sha256 of the whole string, so "/a.b" and "/a/b" are two names. The subject keeps the raw string.

`scripts/render-diff.py` holds the other half: every chart at its defaults renders byte-identical to main.
Usage: test-group-names.py. Exit code = failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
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
PATHS = ['/admins', '/acme/dev', '/a.b', '/a/b', 'Dev_Team', 'a b']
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
    # 1. The helper.
    got = dict(zip(PATHS + ['admins', 'devs', 'a:b_c.d-e'], names_for(PATHS + ['admins', 'devs', 'a:b_c.d-e'])))
    check('a plain group name is unchanged: admins, devs, a:b_c.d-e, Dev_Team', all(got[g] == g for g in ('admins', 'devs', 'a:b_c.d-e', 'Dev_Team')), got)
    check('"/a.b" and "/a/b" are two names', got['/a.b'] != got['/a/b'], got)
    check('no unsafe string keeps a character a name cannot hold', all(LEGAL.match(got[g]) for g in ('/admins', '/acme/dev', '/a.b', '/a/b', 'a b')), got)
    check('"/acme/dev" reads as its words, then its hash', re.fullmatch(r'acme-dev-[0-9a-f]{8}', got['/acme/dev']) is not None, got['/acme/dev'])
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
    # 3. The portal's own bindings.
    out, docs = helm('portal', ['groups.admins=/admins', 'groups.devs=/dev', 'groups.sre=/sre'],
                      ['adminGroupWriteAccess=true', 'adminGroupReadAccess=true', 'enableDemoSystemNamespace=true', 'enableIncidentResponse=true', 'enableCyberjokerUser=true'])
    got_subjects = {n for _k, n in subjects(docs)}
    check('portal: the admins, devs and sre bindings follow the values', {'/admins', '/dev', '/sre'} <= got_subjects, got_subjects)
    check('portal: no admins, devs or sre subject is left as a literal', not ({'admins', 'devs', 'sre'} & got_subjects), got_subjects)
    users = {d['metadata']['name']: d['spec'].get('groups') for d in docs if d.get('kind') == 'User'}
    check('portal: the basic admin and cyberjoker users belong to the groups the bindings grant', users.get('admin') == ['/admins'] and users.get('cyberjoker') == ['/dev'], users)
    # 4. Settings: the comparisons and the choices the forms write.
    out, docs = helm('settings-page', ['groups.admins=/admins', 'groups.devs=/dev'])
    lit = [d['metadata']['name'] for d in docs if d.get('kind') in ('RESTAction', 'Form') and re.search(r'"admins"|"devs"|value: (admins|devs)\n|- (admins|devs)\n', yaml.safe_dump(d))]
    check('settings-page: no RESTAction or Form compares or writes a literal admins or devs', not lit, lit)
    print(f'group names: {len(failures)} failure(s)')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
