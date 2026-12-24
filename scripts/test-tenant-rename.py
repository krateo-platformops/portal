#!/usr/bin/env python3
"""Rename a tenant from the Dashboard's Tenants card (chart value tenancy.rename.enabled, off by default), over the chart's OWN jq.

WHAT IT GUARDS.
  - OFF IS OFF. With the value unset or false nothing of the feature is rendered: no access stage, no field on a row, no row action, no drawer
    widget, and the Table's allowedResources stays empty.
  - WHERE A RENAME WRITES. One check per tenant, on the Namespace a rename writes to: the first Namespace by name that carries the annotation,
    else the first by name (the row's nameTarget). The check is an `access` stage (verb patch, resource namespaces, cluster scope, the Namespace's
    name), and for a caller who is not an admin nothing is asked.
  - THE LOCK. The row's action is greyed out ONLY on an explicit NO for that Namespace; a yes, no answer, a failed stage, or an answer for
    another Namespace leave it on (the apiserver decides).
  - THE DRAWER. The row hands the drawer the Namespace as `renameNs`; the drawer reads that one Namespace as the caller and shows the form only
    while it can be read (a 404, a 403, any other failure and a name that is no Namespace name are said, never offered), and an extra with a
    slash or a dot-dot never reaches the path.
  - THE WRITE. ONE merge PATCH on that Namespace with the caller's own credential, whose only content is metadata.annotations["krateo.io/display-name"]:
    the name typed, trimmed, or null (the annotation is removed) when nothing is typed; no other field of the Namespace can be reached, and the form
    is exempt from the admins' write grant, with its reason.
  - THE NAME. The pattern is the platform guard's (letters, digits, spaces and . , & ' ’ ( ) / -, 1 to 64 characters, a letter or a digit first and
    a letter, a digit, . or ) last).
  - With --crds DIR, every widget, as authored and as resolved, validates against the frontend CRDs.

HOW. The chart is rendered with helm; each stage's own filter and iterator run over the objects the apiserver would return, then the RESTAction's
filter, then each widget's widgetDataTemplate. snowplow's jq modules are on the search path (snowplow-path.py).

--controls runs the same cases against copies of the chart with ONE rule deliberately broken each, and fails unless the case that guards that rule
fails (and fails ONLY on its own rule's cases): a case that passes with its rule gone guards nothing.

Usage: test-tenant-rename.py [--crds DIR] [--controls]
"""
import argparse
import copy
import importlib.util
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
MUTATION = os.environ.get('RENAME_MUTATION', '')
ON = ['tenancy.rename.enabled=true']

# (name, file, old, new, the cases that must fail when the rule is gone)
MUTATIONS = [
    ('the check asks every Namespace, not the target', 'restaction.dashboard-tenants.yaml',
     '| group_by(if .tenant != "" then .tenant else .ns end)[] | ([ .[] | select((.shown // "") != "") ] | sort_by(.ns) | first) as $named | { name: (if $named != null then $named.ns else ([ .[].ns ] | unique | first) end) } ]',
     '| .[] | { name: .ns } ]', ['target']),
    ('the check goes to the first Namespace even when another carries the name', 'restaction.dashboard-tenants.yaml',
     '{ name: (if $named != null then $named.ns else ([ .[].ns ] | unique | first) end) } ]', '{ name: ([ .[].ns ] | unique | first) } ]', ['target']),
    ('the check asks for update, not patch', 'restaction.dashboard-tenants.yaml', '        verb: patch\n        group: ""\n        resource: namespaces', '        verb: update\n        group: ""\n        resource: namespaces', ['check']),
    ('anything but an explicit NO locks', 'restaction.dashboard-tenants.yaml',
     '| select(.name == $nameTarget) | .allowed ] | first),', '| select(.name == $nameTarget) | .allowed ] | first // false),', ['lock']),
    ('the answer of another Namespace counts', 'restaction.dashboard-tenants.yaml', '$renameAnswers[] | select(.name == $nameTarget) | .allowed ] | first)', '$renameAnswers[] | .allowed ] | first)', ['lock']),
    ('the lock reads true as locked', 'card.dashboard-tenants.yaml', '(if .mayRename == false then "true" else "false" end)', '(if .mayRename == true then "true" else "false" end)', ['lock']),
    ('the drawer takes no Namespace', 'card.dashboard-tenants.yaml', '        extras:\n          renameNs: renameNs\n', '', ['drawer']),
    ('the form is offered for a Namespace that cannot be read', 'flex.dashboard-tenant-rename.yaml', 'if .state == "ready" then', 'if true then', ['drawer states']),
    ('an extra is sent to the path as it is', 'restaction.dashboard-tenant-rename.yaml', 'if test("^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$") then . else "invalid-name" end', '.', ['drawer path']),
    ('a 403 reads as gone', 'restaction.dashboard-tenant-rename.yaml', 'elif $c == 404 then "gone" elif $c == 403 then "denied"', 'elif $c == 404 or $c == 403 then "gone" elif false then "denied"', ['drawer states']),
    ('the typed name is not trimmed', 'form.dashboard-tenant-rename.yaml', '| gsub("^\\\\s+|\\\\s+$"; "")', '', ['write']),
    ('an empty name is sent as an empty string', 'form.dashboard-tenant-rename.yaml', 'if . == "" then null else . end', '.', ['write']),
    ('the write reaches more than the annotation', 'form.dashboard-tenant-rename.yaml', '            - name: metadata.annotations\n', '            - name: metadata\n', ['write']),
    ('the write is not a merge patch', 'form.dashboard-tenant-rename.yaml', "'Content-Type: application/merge-patch+json'", "'Content-Type: application/json'", ['write']),
    ('the write goes to a fixed Namespace', 'form.dashboard-tenant-rename.yaml', '        name: ${ .ns }\n        verb: PATCH', '        name: default\n        verb: PATCH', ['write']),
    ('the form is not exempt from the admins write grant', 'form.dashboard-tenant-rename.yaml', '    "krateo.io/admin-write-exempt": "rename-namespace"\n', '', ['exempt']),
    ('the name pattern lets a dash lead', 'form.dashboard-tenant-rename.yaml', '"^[\\\\p{L}\\\\p{N}]([', '"^[\\\\p{L}\\\\p{N}-]([', ['pattern']),
    ('the rule is told again under the field', 'form.dashboard-tenant-rename.yaml', '        textKey: app.dashboard.tenants.rename-name-help\n', '        textKey: app.dashboard.tenants.rename-name-help\n      - name: name\n        text: Letters, digits, spaces and . , & \' ’ ( ) / -\n', ['help']),
    ('the rule is not said when the name is refused', 'form.dashboard-tenant-rename.yaml', '        patternMessageKey: app.dashboard.tenants.rename-name-pattern\n', '', ['help']),
    ('the rename action is the main button', 'card.dashboard-tenants.yaml', '      type: default\n', '', ['look']),
    ('the Cancel button is hidden', 'form.dashboard-tenant-rename.yaml', '    buttonConfig:\n      primary:\n', '    buttonConfig:\n      secondary:\n        hidden: true\n      primary:\n', ['cancel']),
    ('the name has no length limit', 'form.dashboard-tenant-rename.yaml', '          maxLength: 64\n', '', ['pattern']),
    ('the check is made with the feature off', 'restaction.dashboard-tenants.yaml', '{{- if (((.Values.tenancy).rename).enabled | default false) }}\n    {{/* May the caller RENAME', '{{- if true }}\n    {{/* May the caller RENAME', ['off']),
]

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def run(label, fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - reported, counted, and the run goes on
        failures.append(f'{label}: {type(exc).__name__}: {str(exc).strip()[:400]}')


def render(chart, sets=()):
    with tempfile.TemporaryDirectory() as tmp:
        copy_dir = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', os.path.join(REPO, 'helm', chart), copy_dir], check=True)
        meta = os.path.join(copy_dir, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        if MUTATION:
            name, fname, old, new, _expect = next(m for m in MUTATIONS if m[0] == MUTATION)
            path = os.path.join(copy_dir, 'templates', fname)
            with open(path, encoding='utf-8') as fh:
                src = fh.read()
            if src.count(old) != 1:
                raise RuntimeError(f'mutation {name!r}: the text to break occurs {src.count(old)} times in {fname}, not once')
            with open(path, 'w', encoding='utf-8') as fh:
                fh.write(src.replace(old, new))
        proc = subprocess.run(['helm', 'template', 'd', copy_dir, '--namespace', NS] + [a for kv in sets for a in ('--set', kv)], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template {chart} failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def named(docs, kind, name):
    for d in docs:
        if d.get('kind') == kind and d.get('metadata', {}).get('name') == name:
            return d
    raise AssertionError(f'{kind}/{name} not in the rendered chart')


def has(docs, kind, name):
    return any(d.get('kind') == kind and d.get('metadata', {}).get('name') == name for d in docs)


_spec = importlib.util.spec_from_file_location('spath', os.path.join(HERE, 'snowplow-path.py'))
spath = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(spath)


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-L', spath.jq_modules(), '-f', path], input=json.dumps(data), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()[:300]}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


def query(text):
    start = text.find('${')
    if start < 0:
        return None
    depth, i = 1, start + 2
    while i < len(text):
        depth += {'{': 1, '}': -1}.get(text[i], 0)
        if depth == 0:
            return text[start + 2:i].strip()
        i += 1
    return None


def ns_obj(name, tenant=None, user=None, shown=None):
    labels = {}
    if tenant is not None:
        labels['krateo.io/tenant'] = tenant
    if user is not None:
        labels['krateo.io/tenant-user'] = user
    meta = {'name': name, 'labels': labels}
    if shown is not None:
        meta['annotations'] = {'krateo.io/display-name': shown}
    return {'metadata': meta}


CRDS = [{'metadata': {'name': 'demos', 'namespace': NS}, 'status': {'resource': 'demos', 'apiVersion': 'composition.krateo.io/v1'}}]
# acme: two Namespaces, the SECOND by name carries the name; globex: two without one; solo: a tenant with no tenant-user label.
FIXTURE = [ns_obj('a-dev', 'true', 'acme'), ns_obj('a-prod', 'true', 'acme', shown='Acme Retail'), ns_obj('g-1', 'true', 'globex'), ns_obj('g-2', 'true', 'globex'), ns_obj('solo', 'true')]

DASH = []
OFF = []
RA = {}
STAGES = {}
CASES = {}


def load(sets=ON):
    DASH[:] = render('dashboard-page', sets)
    OFF[:] = render('dashboard-page', ())
    RA.clear()
    RA.update(named(DASH, 'RESTAction', 'dashboard-tenants')['spec'])
    STAGES.clear()
    STAGES.update({s['name']: s for s in RA['api']})


def tenants(namespaces=FIXTURE, answers=None, admin=True, spec=None, stages=None):
    """One resolve of dashboard-tenants with the rename check: `answers` is what the access stage would put at .mayRename (a list, in iterator order),
    None for no answer at all."""
    spec = spec or RA
    stages = stages or STAGES
    d = {}
    d['crds'] = jq(stages['crds']['filter'], {'crds': {'items': CRDS}})
    d['allCompositions'] = jq(stages['allCompositions']['filter'], {'allCompositions': {'items': []}})
    d['admin'] = [{'verb': 'list', 'group': 'composition.krateo.io', 'resource': '*', 'namespace': '', 'name': '', 'allowed': admin}]
    for name, raw in (('namespaces', {'items': list(namespaces)}), ('quotas', {'items': []})):
        if jq(stages[name]['dependsOn']['iterator'], d):
            d[name] = jq(stages[name]['filter'], {name: raw})
    if answers is not None:
        d['mayRename'] = answers
    return d, jq(spec['filter'], d)


def resolved(name, kind, out, docs=None):
    doc = named(docs or DASH, kind, name)
    data = copy.deepcopy(doc['spec']['widgetData'])
    for entry in doc['spec'].get('widgetDataTemplate') or []:
        program = query(entry['expression'])
        put(data, entry['forPath'], jq(program, out) if program else entry['expression'])
    return data


def put(data, path, value):
    """Set `a.b[0].c` in data, as the frontend's forPath does."""
    parts = [p for p in re.split(r'\.|\[(\d+)\]', path) if p]
    cur = data
    for i, part in enumerate(parts):
        last = i == len(parts) - 1
        key = int(part) if part.isdigit() else part
        if last:
            cur[key] = value
        else:
            if isinstance(cur, dict) and key not in cur:
                cur[key] = [] if parts[i + 1].isdigit() else {}
            cur = cur[key]


def case(label):
    def wrap(fn):
        CASES[label] = fn
        return fn
    return wrap


def ans(name, allowed):
    return {'verb': 'patch', 'group': '', 'resource': 'namespaces', 'namespace': '', 'name': name, 'allowed': allowed}


@case('off')
def _():
    for kind, name in (('Flex', 'dashboard-tenant-rename'), ('Form', 'dashboard-tenant-rename-form'), ('Alert', 'dashboard-tenant-rename-unavailable-gone'), ('Alert', 'dashboard-tenant-rename-unavailable-denied'), ('Alert', 'dashboard-tenant-rename-unavailable-failed'), ('RESTAction', 'dashboard-tenant-rename')):
        check(f'off: {kind}/{name} is not rendered', has(OFF, kind, name), False)
    ra = named(OFF, 'RESTAction', 'dashboard-tenants')['spec']
    check('off: no access stage for the rename', [s['name'] for s in ra['api'] if s['name'] == 'mayRename'], [])
    table = named(OFF, 'Table', 'dashboard-tenants-table')['spec']['widgetData']
    check('off: no Rename row action', [a['actionId'] for a in table.get('rowActions') or [] if a['actionId'] == 'rename'], [])
    stages = {s['name']: s for s in ra['api']}
    d, out = tenants(spec=ra, stages=stages)
    check('off: a row carries no rename field', sorted(set(out['rows'][0]) & {'current', 'mayRename'}), [])
    check('off: the Rename cells are not drawn', sorted({c['valueKey'] for row in resolved('dashboard-tenants-table', 'Table', out, OFF)['dataSource'] for c in row} & {'renameNs', 'cannotRename'}), [])


@case('check')
def _():
    stage = STAGES['mayRename']
    check('check: an access stage, patch on the Namespace by name, at cluster scope',
          stage['access'], {'verb': 'patch', 'group': '', 'resource': 'namespaces', 'namespace': '', 'name': '${ .name }'})
    check('check: it waits on the Namespaces read', stage['dependsOn']['name'], 'namespaces')
    check('check: a failed stage is an errorKey, not a failed RESTAction', (stage.get('continueOnError'), stage.get('errorKey')), (True, 'mayRenameError'))


@case('target')
def _():
    d, _out = tenants()
    check('target: one check per tenant, on the Namespace a rename writes to (the one with the name; else the first by name)',
          sorted(e['name'] for e in jq(STAGES['mayRename']['dependsOn']['iterator'], d)), ['a-prod', 'g-1', 'solo'])
    d, out = tenants(admin=False)
    check('target: for a caller who is not an admin nothing is asked', jq(STAGES['mayRename']['dependsOn']['iterator'], d), [])
    d, out = tenants(answers=[])
    check('target: the row says which Namespace it writes to', {r['name']: r['nameTarget'] for r in out['rows']}, {'Acme Retail': 'a-prod', 'globex': 'g-1', 'solo': 'solo'})


@case('lock')
def _():
    def locks(answers):
        _d, out = tenants(answers=answers)
        return {r['name']: r['mayRename'] for r in out['rows']}
    check('lock: an answer per target locks only the one that said NO',
          locks([ans('a-prod', True), ans('g-1', False), ans('solo', True)]), {'Acme Retail': True, 'globex': False, 'solo': True})
    check('lock: no answer at all leaves every row open', locks(None), {'Acme Retail': None, 'globex': None, 'solo': None})
    check('lock: the answer of another Namespace of the tenant is not the target\'s', locks([ans('g-2', False)]), {'Acme Retail': None, 'globex': None, 'solo': None})
    check('lock: answers nested per iteration read the same', locks([[ans('a-prod', False)], [ans('g-1', True)], [ans('solo', False)]]),
          {'Acme Retail': False, 'globex': True, 'solo': False})
    _d, out = tenants(answers=[ans('a-prod', False), ans('g-1', True)])
    rows = {c['tenant']['stringValue']: c for c in [{c['valueKey']: c for c in row} for row in resolved('dashboard-tenants-table', 'Table', out)['dataSource']]}
    check('lock: the cell the action reads is true only after an explicit NO', {k: v['cannotRename']['stringValue'] for k, v in rows.items()},
          {'Acme Retail': 'true', 'globex': 'false', 'solo': 'false'})
    check('lock: the cell the drawer reads is the Namespace the check was about', {k: v['renameNs']['stringValue'] for k, v in rows.items()},
          {'Acme Retail': 'a-prod', 'globex': 'g-1', 'solo': 'solo'})
    check('lock: the row says the name now (the annotation, "" when there is none)', {r['name']: r['current'] for r in out['rows']}, {'Acme Retail': 'Acme Retail', 'globex': '', 'solo': ''})


@case('drawer')
def _():
    table = named(DASH, 'Table', 'dashboard-tenants-table')['spec']['widgetData']
    rename = [a for a in table['rowActions'] if a['actionId'] == 'rename'][0]
    check('drawer: the action is greyed out by the cell, with a reason that has a key', (rename['disabledWhenKey'], bool(rename['disabledReason']), rename['disabledReasonKey']),
          ('cannotRename', True, 'app.dashboard.tenants.rename-denied'))
    drawer = table['actions']['openDrawer'][0]
    check('drawer: it opens the drawer widget with the row\'s Namespace', (drawer['id'], drawer['type'], drawer['resourceRefId'], drawer['extras']),
          ('rename', 'openDrawer', 'dashboard-tenant-rename', {'renameNs': 'renameNs'}))
    refs = {i['id']: i for i in named(DASH, 'Table', 'dashboard-tenants-table')['spec']['resourcesRefs']['items']}
    check('drawer: the Table lists the drawer widget it opens, as a Flex', (refs['dashboard-tenant-rename']['resource'], refs['dashboard-tenant-rename']['name']), ('flexes', 'dashboard-tenant-rename'))
    org = render('dashboard-page', ON + ['tenancy.word=organization'])
    t2 = named(org, 'Table', 'dashboard-tenants-table')['spec']['widgetData']
    check('drawer: the organization word has its own keys',
          (t2['actions']['openDrawer'][0]['titleKey'], [a for a in t2['rowActions'] if a['actionId'] == 'rename'][0]['disabledReasonKey']),
          ('app.dashboard.tenants.rename-title-organization', 'app.dashboard.tenants.rename-denied-organization'))


@case('drawer path')
def _():
    program = query(STAGES_RENAME()['api'][0]['path'])
    for extra, want in (('a-prod', '/api/v1/namespaces/a-prod'), ('a/b', '/api/v1/namespaces/invalid-name'), ('..', '/api/v1/namespaces/invalid-name'), ('', '/api/v1/namespaces/invalid-name'),
                        ('A-B', '/api/v1/namespaces/invalid-name'), ('a-prod?watch=true', '/api/v1/namespaces/invalid-name')):
        check(f'drawer path: {extra!r}', jq(program, {'renameNs': extra}), want)


def STAGES_RENAME():
    return named(DASH, 'RESTAction', 'dashboard-tenant-rename')['spec']


@case('drawer states')
def _():
    spec = STAGES_RENAME()
    ns = {'metadata': {'name': 'a-prod', 'annotations': {'krateo.io/display-name': 'Acme Retail'}}}

    def read(extra, **dict_):
        return jq(spec['filter'], dict(renameNs=extra, **dict_))
    check('drawer states: a readable Namespace, with its name now', read('a-prod', ns=ns), {'ns': 'a-prod', 'state': 'ready', 'current': 'Acme Retail'})
    check('drawer states: a Namespace with no name set', read('a-prod', ns={'metadata': {'name': 'a-prod'}}), {'ns': 'a-prod', 'state': 'ready', 'current': ''})
    check('drawer states: 404 is gone', read('a-prod', nsError={'code': 404})['state'], 'gone')
    check('drawer states: 403 is denied, not gone', read('a-prod', nsError={'code': 403})['state'], 'denied')
    check('drawer states: another failure is failed', read('a-prod', nsError={'code': 500})['state'], 'failed')
    check('drawer states: no extra at all is failed', read('')['state'], 'failed')
    check('drawer states: an answer about another Namespace is never taken for this one', read('a-prod', ns={'metadata': {'name': 'other'}})['state'], 'failed')
    flex = named(DASH, 'Flex', 'dashboard-tenant-rename')['spec']
    program = query(flex['widgetDataTemplate'][0]['expression'])
    check('drawer states: the form only for a Namespace that was read',
          {s: jq(program, {'state': s})[0]['resourceRefId'] for s in ('ready', 'gone', 'denied', 'failed')},
          {'ready': 'dashboard-tenant-rename-form', 'gone': 'dashboard-tenant-rename-unavailable-gone', 'denied': 'dashboard-tenant-rename-unavailable-denied', 'failed': 'dashboard-tenant-rename-unavailable-failed'})
    keys = {s: named(DASH, 'Alert', f'dashboard-tenant-rename-unavailable-{s}')['spec']['widgetData']['descriptionKey'] for s in ('gone', 'denied', 'failed')}
    texts = [named(DASH, 'Alert', f'dashboard-tenant-rename-unavailable-{s}')['spec']['widgetData']['description'] for s in ('gone', 'denied', 'failed')]
    check('drawer states: the three sentences differ', len(set(texts)), 3)
    check('drawer states: each reason has its own sentence', keys, {'gone': 'app.dashboard.tenants.rename-unavailable-gone', 'denied': 'app.dashboard.tenants.rename-unavailable-denied', 'failed': 'app.dashboard.tenants.rename-unavailable-failed'})


@case('write')
def _():
    form = named(DASH, 'Form', 'dashboard-tenant-rename-form')['spec']
    act = form['widgetData']['actions']['rest'][0]
    check('write: one merge patch, addressed by the template', (act['type'], act['headers'], act['resourceRefId']), ('rest', ['Content-Type: application/merge-patch+json'], 'rename-namespace'))
    ref = form['resourcesRefsTemplate'][0]['template']
    check('write: on the Namespace named by the drawer, never on another object', (ref['id'], ref['apiVersion'], ref['resource'], ref['name'], ref['verb']), ('rename-namespace', 'v1', 'namespaces', '${ .ns }', 'PATCH'))
    check('write: the body only carries the target\'s own address', jq(query(form['widgetDataTemplate'][1]['expression']), {'ns': 'a-prod'}), {'apiVersion': 'v1', 'kind': 'Namespace', 'metadata': {'name': 'a-prod'}})
    over = act['payloadToOverride']
    check('write: the only field the form overrides is the annotations', [o['name'] for o in over], ['metadata.annotations'])
    program = query(over[0]['value'])
    for typed, want in (('Acme Retail', 'Acme Retail'), ('  Acme Retail \n', 'Acme Retail'), ('', None), ('   ', None), (None, None)):
        check(f'write: {typed!r}', jq(program, {'json': {'name': typed}}), {'krateo.io/display-name': want})
    check('write: the form opens on the name now', jq(query(form['widgetDataTemplate'][0]['expression']), {'current': 'Acme Retail'}), {'name': 'Acme Retail'})
    check('write: nothing is sent until the name differs', form['widgetData']['submitDisabledWhenPristine'], True)


@case('exempt')
def _():
    meta = named(DASH, 'Form', 'dashboard-tenant-rename-form')['metadata']['annotations']
    check('exempt: the action is exempt from the admins write grant, by the id of its resource ref',
          (meta.get('krateo.io/admin-write-exempt'), bool(meta.get('krateo.io/admin-write-exempt-reason'))), ('rename-namespace', True))


@case('cleared')
def _():
    # the annotation is gone after an empty save: the card falls back to the user label, or to the first namespace's own name
    before = [ns_obj('a-dev', 'true', 'acme'), ns_obj('a-prod', 'true', 'acme', shown='Acme Retail'), ns_obj('solo', 'true')]
    after = [ns_obj('a-dev', 'true', 'acme'), ns_obj('a-prod', 'true', 'acme'), ns_obj('solo', 'true')]
    _d, rows = tenants(namespaces=before, answers=[])
    check('cleared: before, the row carries the name', sorted(r['name'] for r in rows['rows']), ['Acme Retail', 'solo'])
    _d, rows = tenants(namespaces=after, answers=[])
    check('cleared: after, the user label, else the namespace name', sorted(r['name'] for r in rows['rows']), ['acme', 'solo'])
    check('cleared: and the drawer opens empty', [r['current'] for r in rows['rows'] if r['name'] == 'acme'], [''])


@case('help')
def _():
    wd = named(DASH, 'Form', 'dashboard-tenant-rename-form')['spec']['widgetData']
    prop = wd['schema']['properties']['name']
    check('help: the field carries no description above it', 'description' in prop, False)
    check('help: one help text under the field, keyed', [(h['name'], h['textKey']) for h in wd['fieldHelp']], [('name', 'app.dashboard.tenants.rename-name-help')])
    check('help: only the three short sentences, not the rule', wd['fieldHelp'][0]['text'].count('. '), 2)
    check('help: the rule is not in the help', 'Letters' in wd['fieldHelp'][0]['text'], False)
    vm = wd['validationMessages'][0]
    check('help: the rule is the pattern\'s message, keyed', (vm['name'], vm['patternMessage'].startswith('Letters, digits, spaces'), vm['patternMessageKey']), ('name', True, 'app.dashboard.tenants.rename-name-pattern'))


@case('cancel')
def _():
    # a Form opened in a drawer draws its own footer: Cancel on the left, the primary button filled. The form must not hide that Cancel.
    wd = named(DASH, 'Form', 'dashboard-tenant-rename-form')['spec']['widgetData']
    check('cancel: the form does not hide its secondary button', (wd['buttonConfig'].get('secondary') or {}).get('hidden', False), False)


@case('look')
def _():
    tbl = named(DASH, 'Table', 'dashboard-tenants-table')['spec']['widgetData']
    check('look: the rename action is drawn outlined, not as the one filled button', [(a['actionId'], a.get('type')) for a in tbl['rowActions'] if a['actionId'] == 'rename'], [('rename', 'default')])


@case('pattern')
def _():
    schema = named(DASH, 'Form', 'dashboard-tenant-rename-form')['spec']['widgetData']['schema']['properties']['name']
    pat, limit = schema['pattern'], schema['maxLength']
    check('pattern: at most 64 characters', limit, 64)
    for text, ok in (('Alpha Retail', True), ('Shop (EU)', True), ('a', True), ('9', True), ('Ünïcode 1', True), ('Acme.', True), ('Acme (EU)', True), ('R&D / ops', True), ('a' * 64, True),
                     ('-lead', False), (' lead', False), ('trail-', False), ('trail ', False), ('Acme <b>', False), ('semi;colon', False)):
        check(f'pattern: {text!r}', jq_test(text, pat), ok)


def jq_test(text, pat):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write('.p as $p | .t | test($p)')
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps({'t': text, 'p': pat}), capture_output=True, text=True, check=False)
        return proc.stdout.strip() == 'true'
    finally:
        os.unlink(path)


def strict(schema):
    if isinstance(schema, dict):
        schema = {k: strict(v) for k, v in schema.items()}
        if schema.get('type') == 'object' and 'properties' in schema \
                and not schema.get('x-kubernetes-preserve-unknown-fields') and 'additionalProperties' not in schema:
            schema['additionalProperties'] = False
        if schema.get('x-kubernetes-int-or-string'):
            schema.pop('type', None)
            schema['anyOf'] = [{'type': 'integer'}, {'type': 'string'}]
        return schema
    if isinstance(schema, list):
        return [strict(x) for x in schema]
    return schema


def crd_case(crds_dir):
    import glob
    import jsonschema
    crds = {}
    for path in glob.glob(os.path.join(crds_dir, '**', '*.yaml'), recursive=True):
        with open(path, encoding='utf-8') as fh:
            for doc in yaml.safe_load_all(fh):
                if isinstance(doc, dict) and doc.get('kind') == 'CustomResourceDefinition':
                    crds[doc['spec']['names']['kind']] = doc
    counted = [0]

    def validate(label, doc):
        counted[0] += 1
        crd = crds.get(doc['kind'])
        if crd is None:
            failures.append(f'{label}: no CRD for kind {doc["kind"]} in {crds_dir}')
            return
        served = [v for v in crd['spec']['versions'] if v['name'] == doc['apiVersion'].split('/')[1]]
        schema = strict(copy.deepcopy(served[0]['schema']['openAPIV3Schema']))
        schema.setdefault('properties', {}).update({'metadata': {'type': 'object'}, 'apiVersion': {'type': 'string'}, 'kind': {'type': 'string'}})
        for err in sorted(jsonschema.Draft7Validator(schema).iter_errors(doc), key=lambda e: list(e.path)):
            failures.append(f'{label}: {"/".join(map(str, err.path))}: {err.message[:200]}')

    _d, rows = tenants(answers=[ans('a-prod', False), ans('g-1', True)])
    for d in [x for x in DASH if x.get('apiVersion', '').startswith('widgets.templates.krateo.io') and x['metadata']['name'] in ('dashboard-tenants-table', 'dashboard-tenant-rename', 'dashboard-tenant-rename-form', 'dashboard-tenant-rename-unavailable-gone', 'dashboard-tenant-rename-unavailable-denied', 'dashboard-tenant-rename-unavailable-failed')]:
        validate(f'authored {d["kind"]} {d["metadata"]["name"]}', d)
    doc = copy.deepcopy(named(DASH, 'Table', 'dashboard-tenants-table'))
    doc['spec']['widgetData'] = resolved('dashboard-tenants-table', 'Table', rows)
    validate('resolved Table dashboard-tenants-table', doc)
    for state in ('ready', 'gone'):
        out = {'ns': 'a-prod', 'state': state, 'current': 'Acme Retail'}
        for kind, name in (('Flex', 'dashboard-tenant-rename'), ('Form', 'dashboard-tenant-rename-form'), ('Alert', 'dashboard-tenant-rename-unavailable-gone')):
            doc = copy.deepcopy(named(DASH, kind, name))
            doc['spec']['widgetData'] = resolved(name, kind, out)
            validate(f'resolved[{state}] {kind} {name}', doc)
    return counted[0]


def run_cases(crds=None):
    failures.clear()
    run('render the chart', load)
    if failures:
        return {'render the chart': failures[:]}
    by_case = {}
    for label, fn in CASES.items():
        before = len(failures)
        run(label, fn)
        by_case[label] = failures[before:]
    if crds:
        before = len(failures)
        run('widgets against the CRDs', lambda: print(f'{crd_case(crds)} widget(s) validated against the CRDs'))
        by_case['crds'] = failures[before:]
    return by_case


def controls():
    base = run_cases()
    broken = {k: v for k, v in base.items() if v}
    if broken:
        for k, v in broken.items():
            for line in v:
                print(f'FAIL  [unmutated] {k}: {line}')
        return 1
    bad = []
    for name, _f, _o, _n, expect in MUTATIONS:
        env = dict(os.environ, RENAME_MUTATION=name)
        proc = subprocess.run([sys.executable, __file__, '--json'], env=env, capture_output=True, text=True, check=False)
        try:
            got = json.loads(proc.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            bad.append(f'{name}: the mutated run produced no result: {proc.stderr.strip()[:300] or proc.stdout.strip()[:300]}')
            continue
        failed = sorted(k for k, v in got.items() if v)
        missing = [e for e in expect if e not in failed]
        extra = [k for k in failed if k not in expect]
        status = 'ok' if not missing and not extra else 'BAD'
        print(f'  control {status}: "{name}" -> fails {failed}')
        if missing:
            bad.append(f'{name}: the guarding case(s) {missing} still PASS with the rule broken')
        if extra:
            bad.append(f'{name}: broke {extra}, which do not guard it (the control is not isolated)')
    for line in bad:
        print(f'FAIL  {line}')
    print(f'{"FAILED" if bad else "ok"}: tenant rename controls ({len(MUTATIONS)} rule(s) broken one at a time, {len(bad)} problem(s))')
    return 1 if bad else 0


parser = argparse.ArgumentParser()
parser.add_argument('--crds')
parser.add_argument('--controls', action='store_true')
parser.add_argument('--json', action='store_true')
args = parser.parse_args()

if args.controls:
    raise SystemExit(controls())

result = run_cases(args.crds)
if args.json:
    print(json.dumps(result))
    raise SystemExit(0)
for label, lines in result.items():
    for line in lines:
        print(f'FAIL  {label}: {line}')
bad = sum(1 for lines in result.values() if lines)
print(f'{"FAILED" if bad else "ok"}: tenant rename ({len(result)} case(s), {bad} failing)')
raise SystemExit(1 if bad else 0)
