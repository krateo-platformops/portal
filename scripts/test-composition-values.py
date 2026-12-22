#!/usr/bin/env python3
"""The Values tab's typed list (composition detail redesign A1), over the chart's OWN jq.

restaction.composition-values turns the blueprint's values schema and the composition's spec into one row per setting: title, type,
current value, the blueprint's default, and whether they differ. This runs that filter exactly as it ships over: scalar, enum, list and
nested settings; a default equal to the current value (not changed), a different one (changed), no default (never changed); the
controller's own spec.global keys (left out); a missing schema (no rows, so the card falls back). A control widens the injected-key list
to nothing and requires the global keys to appear, so the case is known to look at the filter.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import re
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.environ.get('COMPOSITIONS_CHART') or os.path.join(os.path.dirname(HERE), 'helm', 'compositions-page')
JQ = os.environ.get('JQ', 'jq')
INJECTED = ['compositionApiVersion', 'compositionGroup', 'compositionId', 'compositionInstalledVersion',
            'compositionKind', 'compositionName', 'compositionNamespace', 'compositionResource',
            'gracefullyPaused', 'krateoNamespace']


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        out = subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout
    return [d for d in yaml.safe_load_all(out) if isinstance(d, dict)]


INJECTED = ['compositionApiVersion', 'compositionGroup', 'compositionId', 'compositionInstalledVersion',
            'compositionKind', 'compositionName', 'compositionNamespace', 'compositionResource',
            'gracefullyPaused', 'krateoNamespace']


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        out = subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout
    return [d for d in yaml.safe_load_all(out) if isinstance(d, dict)]


SCHEMA = {'type': 'object', 'required': ['name'], 'properties': {
    'name': {'type': 'string', 'title': 'Name'},
    'tier': {'type': 'string', 'title': 'Machine size', 'default': 'small'},
    'region': {'type': 'string', 'enum': ['a', 'b'], 'default': 'a'},
    'storageGb': {'type': 'integer', 'default': 20},
    'ha': {'type': 'boolean', 'default': False},
    'nets': {'type': 'array', 'items': {'type': 'string'}, 'default': []},
    'db': {'type': 'object', 'properties': {'engine': {'type': 'string', 'default': 'pg'}}},
    'global': {'type': 'object', 'properties': {k: {'type': 'string'} for k in INJECTED + ['imageRegistry']}}}}
SPEC = {'name': 'orders', 'tier': 'large', 'region': 'a', 'storageGb': 100, 'ha': True, 'nets': ['10.0.0.0/16', '10.1.0.0/16'],
        'db': {'engine': 'pg'}, 'global': {'compositionId': 'u1', 'imageRegistry': ''}}


def run(prog, schema, spec=SPEC, crds=None):
    comp = {'apiVersion': 'composition.krateo.io/v1', 'kind': 'Db', 'metadata': {'name': 'orders', 'namespace': 'shop'}, 'spec': spec}
    data = {'name': 'orders', 'namespace': 'shop', 'found': [comp],
            'jsonschema': {'data': {'values.schema.json': json.dumps(schema)}} if schema is not None else {}}
    if crds is not None:
        data['crds'] = crds
    proc = subprocess.run([JQ, '-c', prog], input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr.strip())
    return json.loads(proc.stdout)


def main():
    docs = render()
    prog = next(d for d in docs if d['kind'] == 'RESTAction' and d['metadata']['name'] == 'composition-values')['spec']['filter']
    bad = []

    def check(label, got, want):
        if got != want:
            bad.append(label)
            print(f'FAIL {label}: got {got!r}, want {want!r}')

    out = run(prog, SCHEMA)
    by = {r['key']: r for r in out['rows']}
    check('rows: one per setting, nested walked, the controller keys left out, imageRegistry kept',
          sorted(by), ['db.engine', 'global.imageRegistry', 'ha', 'name', 'nets', 'region', 'storageGb', 'tier'])
    check('title falls back to the key', (by['tier']['title'], by['storageGb']['title']), ('Machine size', 'storageGb'))
    check('types', {k: (by[k]['kind'], by[k]['items']) for k in ('name', 'region', 'storageGb', 'ha', 'nets')},
          {'name': ('string', ''), 'region': ('enum', ''), 'storageGb': ('integer', ''), 'ha': ('boolean', ''), 'nets': ('list', 'string')})
    check('required', (by['name']['required'], by['tier']['required']), (True, False))
    check('changed: only where a default exists and differs', {k: by[k]['changed'] for k in ('name', 'tier', 'region', 'storageGb', 'ha', 'nets', 'db.engine')},
          {'name': False, 'tier': True, 'region': False, 'storageGb': True, 'ha': True, 'nets': True, 'db.engine': False})
    check('no default: no default shown, never changed', (by['name']['hasDefault'], by['name']['default']), (False, ''))
    check('values are shown as text, a list joined', (by['nets']['current'], by['nets']['default'], by['ha']['current'], by['ha']['default'], by['storageGb']['current']),
          ('10.0.0.0/16, 10.1.0.0/16', '', 'true', 'false', '100'))
    check('the counts', (out['total'], out['changed']), (8, 4))
    check('an empty list is flagged empty', {r['key']: r for r in run(prog, SCHEMA, dict(SPEC, nets=[]))['rows']}['nets']['empty'], True)
    check('no schema: no rows', run(prog, None)['rows'], [])

    control = re.sub(r'\["compositionApiVersion".*?\] as \$injected', '[] as $injected', prog, count=1, flags=re.S)
    if '[] as $injected' not in control:
        bad.append('control')
        print('FAIL control: could not empty the key list (the filter text moved)')
    elif 'global.compositionId' not in {r['key'] for r in run(control, SCHEMA)['rows']}:
        bad.append('control')
        print('FAIL control: with no keys removed, the controller keys still did not appear')
    # Edit values sits in the Values card's header (the canvas), and every column of the values table has a title (an untitled sortable column has no name).
    card = next(d for d in docs if d['kind'] == 'Card' and d['metadata']['name'] == 'card-composition-detail-spec')
    check('the Values card carries Edit values in its header', (card['spec']['widgetData'].get('extraRefId'), [r['id'] for r in card['spec']['resourcesRefs']['items']]),
          ('composition-detail-edit', ['composition-detail-edit', 'composition-detail-values-differ', 'composition-detail-values-source', 'table-composition-detail-values', 'descriptions-composition-detail-spec']))
    table = next(d for d in docs if d['kind'] == 'Table' and d['metadata']['name'] == 'table-composition-detail-values')
    check('every column of the values table has a title and a catalog key', [(c['valueKey'], bool(c.get('title')), bool(c.get('titleKey'))) for c in table['spec']['widgetData']['columns']],
          [(k, True, True) for k in ('value', 'type', 'current', 'default')])
    check('no column sorts (the canvas draws no sort arrows)', [c.get('sortable') for c in table['spec']['widgetData']['columns']], [False] * 4)
    _ds = next(t['expression'] for t in table['spec']['widgetDataTemplate'] if t['forPath'] == 'dataSource').strip().removeprefix('${').removesuffix('}').strip()
    _row = json.loads(subprocess.run([JQ, '-c', _ds], input=json.dumps({'rows': [{'key': 'db.tier', 'title': 'Tier', 'kind': 'string', 'required': False, 'empty': False, 'current': 'big', 'hasDefault': True, 'default': 'small', 'changed': True}]}), capture_output=True, text=True, check=True).stdout)[0]
    _rows2 = json.loads(subprocess.run([JQ, '-c', _ds], input=json.dumps({'rows': [{'key': 'name', 'title': 'Name', 'kind': 'string', 'required': True, 'empty': False, 'current': 'x', 'hasDefault': False, 'default': '', 'changed': False}, {'key': 'n', 'title': 'N', 'kind': 'string', 'required': False, 'empty': False, 'current': 'a', 'hasDefault': False, 'default': '', 'changed': False}]}), capture_output=True, text=True, check=True).stdout)
    _ty = [next(c for c in r if c['valueKey'] == 'type') for r in _rows2]
    check('required is a red word after the type, by catalog key; the type itself no longer says it', ([(c['stringValue'], c.get('secondaryText'), c.get('secondaryTextKey'), c.get('secondaryVariant'), c.get('secondaryColor')) for c in _ty]),
          [('string', 'required', 'app.compositions.values.required', 'inline', 'red'), ('string', None, None, None, None)])
    check('the name carries its key under it; a changed value carries the tag beside it; no Changed cell', ([(c['valueKey'], c.get('secondaryText'), c.get('secondaryVariant'), c.get('secondaryColor')) for c in _row if c.get('secondaryText')], [c['valueKey'] for c in _row]),
          ([('value', 'db.tier', None, None), ('current', 'changed', 'tag', 'orange')], ['value', 'type', 'current', 'default']))
    # WHERE THE SCHEMA WAS READ FROM: named only when it really was read, and from the kind this composition is
    SHOP = [{'kind': 'Db', 'plural': 'dbs', 'version': 'v1'}, {'kind': 'Other', 'plural': 'others', 'version': 'v9'}]
    check('the schema ConfigMap is named when the schema was read', run(prog, SCHEMA, crds=SHOP)['schemaConfigMap'], 'dbs-v1-jsonschema-configmap')
    check('CONTROL: not named when no schema was read, nor when the kind is not among the known ones', (run(prog, None, crds=SHOP)['schemaConfigMap'], run(prog, SCHEMA, crds=[SHOP[1]])['schemaConfigMap'], run(prog, SCHEMA)['schemaConfigMap']), ('', '', ''))
    note = next(d for d in docs if d['kind'] == 'Paragraph' and d['metadata']['name'] == 'composition-detail-values-source')
    check('the note carries the ConfigMap it names', json.loads(subprocess.run([JQ, '-c', next(t['expression'] for t in note['spec']['widgetDataTemplate'] if t['forPath'] == 'textParams').strip()[2:-1]], input=json.dumps({'schemaConfigMap': 'dbs-v1-jsonschema-configmap'}), capture_output=True, text=True, check=True).stdout), {'configMap': 'dbs-v1-jsonschema-configmap'})
    card = next(d for d in docs if d['kind'] == 'Card' and d['metadata']['name'] == 'card-composition-detail-spec')
    items = next(t['expression'] for t in card['spec']['widgetDataTemplate'] if t['forPath'] == 'items').strip()[2:-1]
    ids = lambda data: [i['resourceRefId'] for i in json.loads(subprocess.run([JQ, '-c', items], input=json.dumps(data), capture_output=True, text=True, check=True).stdout)]  # noqa: E731
    check('the card mounts the note only after the list, and only with a ConfigMap read', (ids({'rows': [{}], 'schemaConfigMap': 'x'}), ids({'rows': [{}], 'schemaConfigMap': ''})),
          (['composition-detail-values-differ', 'table-composition-detail-values', 'composition-detail-values-source'], ['composition-detail-values-differ', 'table-composition-detail-values']))
    print(f'composition values: {len(bad)} failure(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
