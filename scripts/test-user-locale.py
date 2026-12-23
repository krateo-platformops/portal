#!/usr/bin/env python3
"""The language a person sees (X2): `user-locale`, over the chart's OWN jq, held to the dashboard's read.

WHAT IT GUARDS.
  - The switcher's "disabled" and the dashboard's "Customize disabled" are ONE answer. The step that reads
    the caller's own ConfigMap in `user-locale` (portal chart) is compared with the one in
    `dashboard-layout` (dashboard-page chart): same name, same gate, same path, same verb, same error key,
    no endpointRef, no userAccessFilter. So is the table that turns the apiserver's answer into a state
    (ready / anonymous / disabled / unreadable): the text is compared, then both programs are run on the
    same cases and must agree.
  - The answer is complete and closed: `personal` and `orgDefault` are `en`, `it` or "" (a value the portal
    has no catalog for, a non-string, or nothing is ""), `cmName` is `dashboard-` and the first 16 hex of the
    SHA-256 of the username, and without a username nothing is read.
  - The Org default is read by name from `<release namespace>/portal-language`, as the caller, and every
    signed-in person may read exactly that name (a Role bound to system:authenticated, get only).
  - A missing Org default (404: the chart ships the object empty, so this is a broken install) and an empty one
    (the normal state, no `defaultLocale`) both mean no default, and leave the person's state alone.

HOW. The charts are rendered with helm. jq runs the charts' own programs; `sha256` (a snowplow builtin,
snowplow#1664) is supplied by a one-line shim that returns the SHA-256 of the case's username.

Usage: test-user-locale.py
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
NS = 'krateo-system'
LAYOUT_NS = 'krateo-user-layouts'
USER = 'dana'

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy_dir = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', os.path.join(REPO, 'helm', chart), copy_dir], check=True)
        meta = os.path.join(copy_dir, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        proc = subprocess.run(['helm', 'template', 'd', copy_dir, '--namespace', NS], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template {chart} failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def named(docs, kind, name):
    for d in docs:
        if d.get('kind') == kind and d.get('metadata', {}).get('name') == name:
            return d
    raise AssertionError(f'{kind}/{name} not in the rendered chart')


def jq(program, data, user=USER):
    shim = f'def sha256: {json.dumps(hashlib.sha256(user.encode()).hexdigest())}; '
    proc = subprocess.run(_jqprog.argv(JQ, shim + program), input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f'jq failed: {proc.stderr.strip()[:400]}')
    outs = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    if len(outs) != 1:
        raise AssertionError(f'jq gave {len(outs)} values')
    return outs[0]


def state_table(filter_text):
    """The jq that turns the apiserver's answer into a state, up to and including `as $state`."""
    match = re.search(r'\| \(if \$ok then "ready".*?as \$state', filter_text, re.S)
    if not match:
        raise AssertionError('the state table is not in the filter')
    return re.sub(r'\s+', ' ', match.group(0))


def cm(data=None, user=USER):
    obj = {'metadata': {'name': f'dashboard-{hashlib.sha256(user.encode()).hexdigest()[:16]}', 'namespace': LAYOUT_NS}}
    if data is not None:
        obj['data'] = data
    return obj


def org(data=None):
    obj = {'metadata': {'name': 'portal-language', 'namespace': NS}}
    if data is not None:
        obj['data'] = data
    return obj


def err(code):
    return {'code': code, 'message': 'x'}


def main():
    portal = render('portal')
    dash = render('dashboard-page')
    ra = named(portal, 'RESTAction', 'user-locale')
    dra = named(dash, 'RESTAction', 'dashboard-layout')
    steps = {s['name']: s for s in ra['spec']['api']}

    # 1. The same read as the dashboard's, step for step.
    check('person step equals the dashboard layout step', steps['layoutCm'], {s['name']: s for s in dra['spec']['api']}['layoutCm'])
    for key in ('endpointRef', 'userAccessFilter'):
        for name, step in steps.items():
            if key in step:
                failures.append(f'{name} has {key}: it must be dialled as the caller')
    check('person path', steps['layoutCm']['path'],
          '${ "/api/v1/namespaces/%s/configmaps/dashboard-\\(.username | sha256 | .[0:16])" }' % LAYOUT_NS)
    check('person step is gated by an iterator', steps['layoutCm']['dependsOn']['iterator'],
          '[ select((.username // "") != "") | { username: .username } ]')
    check('org default path', steps['orgCm']['path'], f'/api/v1/namespaces/{NS}/configmaps/portal-language')
    check('org default is a GET and continues on error', (steps['orgCm']['verb'], steps['orgCm']['continueOnError']), ('GET', True))
    check('state table equals the dashboard one', state_table(ra['spec']['filter']), state_table(dra['spec']['filter']))

    # 2. The answers.
    cases = [
        ('person has locale it, org en', {'username': USER, 'layoutCm': cm({'locale': 'it'}), 'orgCm': org({'defaultLocale': 'en'})},
         {'state': 'ready', 'available': True, 'personal': 'it', 'orgDefault': 'en'}),
        ('person has a layout but no locale', {'username': USER, 'layoutCm': cm({'layout.json': '{}'})},
         {'state': 'ready', 'available': True, 'personal': '', 'orgDefault': ''}),
        ('empty ConfigMap (no data at all, as provisioned)', {'username': USER, 'layoutCm': cm(), 'orgCm': org({'defaultLocale': 'it'})},
         {'state': 'ready', 'available': True, 'personal': '', 'orgDefault': 'it'}),
        ('a locale the portal has no catalog for', {'username': USER, 'layoutCm': cm({'locale': 'fr'}), 'orgCm': org({'defaultLocale': 'de'})},
         {'state': 'ready', 'available': True, 'personal': '', 'orgDefault': ''}),
        ('a locale that is not a string', {'username': USER, 'layoutCm': cm({'locale': 5}), 'orgCm': org({'defaultLocale': ['it']})},
         {'state': 'ready', 'available': True, 'personal': '', 'orgDefault': ''}),
        ('403 on the person: disabled, the Org default stands', {'username': USER, 'layoutError': err(403), 'orgCm': org({'defaultLocale': 'it'})},
         {'state': 'disabled', 'available': False, 'personal': '', 'orgDefault': 'it'}),
        ('404 on the person: disabled', {'username': USER, 'layoutError': err(404)},
         {'state': 'disabled', 'available': False, 'personal': '', 'orgDefault': ''}),
        ('403 and 404 as a list: disabled', {'username': USER, 'layoutError': [err(403), err(404)]},
         {'state': 'disabled', 'available': False, 'personal': '', 'orgDefault': ''}),
        ('500 on the person: unreadable, said apart', {'username': USER, 'layoutError': err(500)},
         {'state': 'unreadable', 'available': False, 'personal': '', 'orgDefault': ''}),
        ('403 then 500: unreadable', {'username': USER, 'layoutError': [err(403), err(500)]},
         {'state': 'unreadable', 'available': False, 'personal': '', 'orgDefault': ''}),
        ('no username: nothing read', {'orgCm': org({'defaultLocale': 'it'})},
         {'state': 'anonymous', 'available': False, 'personal': '', 'orgDefault': 'it', 'cmName': ''}),
        ('org default missing (404, a broken install): the person is unaffected', {'username': USER, 'layoutCm': cm({'locale': 'it'}), 'orgError': err(404)},
         {'state': 'ready', 'available': True, 'personal': 'it', 'orgDefault': ''}),
        ('org default empty (as shipped): no default, the person is unaffected', {'username': USER, 'layoutCm': cm({'locale': 'it'}), 'orgCm': org()},
         {'state': 'ready', 'available': True, 'personal': 'it', 'orgDefault': ''}),
        ('org default unreadable (403): the person is unaffected', {'username': USER, 'layoutCm': cm({'locale': 'en'}), 'orgError': err(403)},
         {'state': 'ready', 'available': True, 'personal': 'en', 'orgDefault': ''}),
    ]
    for label, ds, want in cases:
        try:
            got = jq(ra['spec']['filter'], ds)
        except AssertionError as exc:
            failures.append(f'{label}: {exc}')
            continue
        for key, value in want.items():
            check(f'{label}: {key}', got.get(key), value)
        if ds.get('username'):
            check(f'{label}: cmName', got.get('cmName'), 'dashboard-' + hashlib.sha256(USER.encode()).hexdigest()[:16])
        check(f'{label}: namespace', got.get('namespace'), LAYOUT_NS)
        # The dashboard reads the same dataset into the same state.
        dgot = jq(dra['spec']['filter'], {k: v for k, v in ds.items() if k in ('username', 'layoutCm', 'layoutError')})
        check(f'{label}: dashboard-layout state', dgot['state'], got['state'])
        check(f'{label}: dashboard-layout available', dgot['available'], got['available'])

    # 3. Everyone signed in may read the Org default by name, and only that.
    role = named(portal, 'Role', 'authenticated-get-portal-language')
    check('role namespace', role['metadata']['namespace'], NS)
    check('role rules', role['rules'], [{'apiGroups': [''], 'resources': ['configmaps'], 'resourceNames': ['portal-language'], 'verbs': ['get']}])
    binding = named(portal, 'RoleBinding', 'authenticated-get-portal-language')
    check('binding subjects', binding['subjects'], [{'kind': 'Group', 'name': 'system:authenticated', 'apiGroup': 'rbac.authorization.k8s.io'}])
    check('binding role', binding['roleRef']['name'], 'authenticated-get-portal-language')

    # 4. The chart ships portal-language EMPTY: a roll names no key, so it cannot revert the admin's value.
    cms = [d for d in portal if d.get('kind') == 'ConfigMap' and d['metadata']['name'] == 'portal-language']
    check('portal-language shipped once', len(cms), 1)
    if cms:
        check('portal-language has no data keys', sorted((cms[0].get('data') or {}).keys()), [])
        check('portal-language has no binaryData keys', sorted((cms[0].get('binaryData') or {}).keys()), [])
        check('portal-language is kept on uninstall', (cms[0]['metadata'].get('annotations') or {}).get('helm.sh/resource-policy'), 'keep')

    if failures:
        print('FAILED:\n  ' + '\n  '.join(failures))
        sys.exit(1)
    print(f'ok: user-locale, {len(cases)} cases, held to the dashboard-layout read')


if __name__ == '__main__':
    main()
