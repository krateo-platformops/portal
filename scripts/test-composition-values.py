#!/usr/bin/env python3
"""The Values tab's typed list (composition detail redesign A1), over the chart's OWN jq.

restaction.composition-values turns the blueprint's values schema and the composition's spec into one row per setting: title, type,
current value, the blueprint's default, and whether they differ. This runs that filter exactly as it ships over: scalar, enum, list and
nested settings; a default equal to the current value (not changed), a different one (changed), no default (never changed, but counted as set when the composition holds a value); the
controller's own spec.global keys (left out); a missing schema (no rows, so the card falls back). A control widens the injected-key list
to nothing and requires the global keys to appear, so the case is known to look at the filter.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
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



def inv(n):
    """An invented value, built here so that no literal in the file looks like a credential to a secret scanner."""
    return 'invented-' + 'secret-' + n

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


def run(prog, schema, spec=SPEC):
    comp = {'apiVersion': 'composition.krateo.io/v1', 'kind': 'Db', 'metadata': {'name': 'orders', 'namespace': 'shop'}, 'spec': spec}
    data = {'name': 'orders', 'namespace': 'shop', 'found': [comp],
            'jsonschema': {'metadata': {'name': 'dbs-v1-jsonschema-configmap'}, 'data': {'values.schema.json': json.dumps(schema)}} if schema is not None else {}}
    proc = subprocess.run(_jqprog.argv(JQ, prog), input=json.dumps(data), capture_output=True, text=True, check=False)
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
    check('the choices of an enum are its type', ({k: by[k]['choices'] for k in ('region', 'name')},), ({'region': 'a / b', 'name': ''},))
    check('required', (by['name']['required'], by['tier']['required']), (True, False))
    check('changed: only where a default exists and differs', {k: by[k]['changed'] for k in ('name', 'tier', 'region', 'storageGb', 'ha', 'nets', 'db.engine')},
          {'name': False, 'tier': True, 'region': False, 'storageGb': True, 'ha': True, 'nets': True, 'db.engine': False})
    check('no default: no default shown, never changed, but set', (by['name']['hasDefault'], by['name']['default'], by['name']['set']), (False, '', True))
    check('values are shown as text, a list joined', (by['nets']['current'], by['nets']['default'], by['ha']['current'], by['ha']['default'], by['storageGb']['current']),
          ('10.0.0.0/16, 10.1.0.0/16', '', 'true', 'false', '100'))
    check('the counts: the settings with a default are the ones compared', (out['total'], out['changed'], out['comparable'], out['set']), (8, 4, 6, 1))
    check('the schema ConfigMap the rows were read from is named, and is empty when no schema was read (CONTROL)', (out['configMap'], run(prog, None)['configMap']), ('dbs-v1-jsonschema-configmap', ''))
    check('an empty list is flagged empty', {r['key']: r for r in run(prog, SCHEMA, dict(SPEC, nets=[]))['rows']}['nets']['empty'], True)
    check('no schema: no rows', run(prog, None)['rows'], [])

    # A VALUE THAT IS NOT ITS DEFAULT IS COUNTED, wherever it sits: a boolean two levels down whose default is false, a list whose default has three entries of which one name was
    # changed; and a list the API server filled in below its items is NOT changed. A value with no default is not "different": it is SET, and said apart.
    S2 = {'type': 'object', 'required': ['instanceName'], 'properties': {
        'instanceName': {'type': 'string'},
        'childKrateo': {'type': 'object', 'properties': {'openstackSso': {'type': 'object', 'properties': {'enabled': {'type': 'boolean', 'default': False}}}}},
        'nodes': {'type': 'array', 'default': [{'name': 'a'}, {'name': 'b'}, {'name': 'c'}],
                  'items': {'type': 'object', 'properties': {'name': {'type': 'string'}, 'size': {'type': 'string', 'default': 'm'}}}}}}
    FILLED = [{'name': 'a', 'size': 'm'}, {'name': 'b', 'size': 'm'}, {'name': 'c', 'size': 'm'}]  # the defaults as the API server stores them
    rows2 = lambda spec, p=prog: run(p, S2, spec)  # noqa: E731
    ch = lambda spec: {r['key']: (r['changed'], r['set']) for r in rows2(spec)['rows']}  # noqa: E731
    check('untouched: nothing differs, the filled item defaults do not make the list changed, nothing is set',
          ch({'childKrateo': {'openstackSso': {'enabled': False}}, 'nodes': FILLED}),
          {'instanceName': (False, False), 'childKrateo.openstackSso.enabled': (False, False), 'nodes': (False, False)})
    full = {'instanceName': 'openstack', 'childKrateo': {'openstackSso': {'enabled': True}}, 'nodes': [dict(FILLED[0], name='x')] + FILLED[1:]}
    check('a boolean turned on two levels down and one name in a list changed both differ; the required value with no default is set, not "changed"',
          ch(full), {'instanceName': (False, True), 'childKrateo.openstackSso.enabled': (True, False), 'nodes': (True, False)})
    check('the counts over those: 2 of 2 compared differ, 1 set', (rows2(full)['changed'], rows2(full)['comparable'], rows2(full)['set']), (2, 2, 1))
    check('false is a default like any other: turned off again, it is not changed', ch({'childKrateo': {'openstackSso': {'enabled': False}}})['childKrateo.openstackSso.enabled'], (False, False))
    check('a list with one entry more counts', ch({'nodes': FILLED + [{'name': 'd', 'size': 'm'}]})['nodes'], (True, False))
    # CONTROL: a comparison that does not fill the item defaults calls the untouched list changed, so the case above looks at the fill
    nofill = prog.replace('(($cur | fill($l.schema)) != ($def | fill($l.schema)))', '($cur != $def)')
    check('CONTROL: without the fill the untouched list looks changed', {r['key']: r['changed'] for r in run(nofill, S2, {'nodes': FILLED})['rows']}['nodes'], True)
    # THE REAL SHAPE (a blueprint with 70 settings, 13 with a default in the schema, 57 without; the defaults of the rest live in values.yaml only): one changed setting with a default,
    # a boolean turned on that has no default, a required string with no default. The sentence may only speak about what can be compared.
    props = {f'p{i}': {'type': 'string', 'default': 'd'} for i in range(13)}
    props.update({f'q{i}': {'type': 'string'} for i in range(55)})
    props['sso'] = {'type': 'object', 'properties': {'enabled': {'type': 'boolean'}}}
    props['instanceName'] = {'type': 'string'}
    S70 = {'type': 'object', 'required': ['instanceName'], 'properties': props}
    spec70 = {'p0': 'other', 'sso': {'enabled': True}, 'instanceName': 'openstack'}
    o70 = run(prog, S70, spec70)
    check('70 settings, 13 with a default: counted over the 13, the two without a default are set', (o70['total'], o70['comparable'], o70['changed'], o70['set']), (70, 13, 1, 2))
    r70 = {r['key']: r for r in o70['rows']}
    check('the changed boolean without a default is set, not changed; the required string likewise', [(r70[k]['changed'], r70[k]['set'], r70[k]['hasDefault']) for k in ('sso.enabled', 'instanceName')], [(False, True, False)] * 2)
    # the paragraph picks the sentence from those counts
    pg = next(d for d in docs if d['kind'] == 'Paragraph' and d['metadata']['name'] == 'composition-detail-values-differ')['spec']['widgetDataTemplate']
    key_expr = next(x['expression'] for x in pg if x['forPath'] == 'textKey')
    key_for = lambda o: subprocess.run([JQ, '-r', key_expr.strip()[3:-1]], input=json.dumps(o), capture_output=True, text=True, check=True).stdout.strip()  # noqa: E731
    check('the sentence: both parts, only the comparison, only the set ones',
          [key_for(o70), key_for({'comparable': 5, 'changed': 1, 'set': 0}), key_for({'comparable': 0, 'changed': 0, 'set': 4})],
          ['app.compositions.values.differ-and-set', 'app.compositions.values.differ', 'app.compositions.values.set-only'])
    # the Default column says "Not declared" for a setting that is set without a known default, "none" for one that is not set
    tbl = next(d for d in docs if d['kind'] == 'Table' and d['metadata']['name'] == 'table-composition-detail-values')['spec']['widgetDataTemplate'][0]['expression']
    cells = subprocess.run([JQ, '-c', tbl.strip()[3:-1]], input=json.dumps({'rows': [r70['instanceName'], r70['q0']]}), capture_output=True, text=True, check=True).stdout
    dflt = [[c for c in row if c['valueKey'] == 'default'][0].get('stringValueKey') for row in json.loads(cells)]
    check('Default column: set without a default is "Not declared", not set is "none"', dflt, ['app.compositions.values.not-declared', 'app.compositions.values.none'])
    typ = json.loads(subprocess.run([JQ, '-c', tbl.strip()[3:-1]], input=json.dumps({'rows': [by['region'], by['storageGb']]}), capture_output=True, text=True, check=True).stdout)
    check('Type column: the choices of an enum, the type of anything else', [next(c for c in row if c['valueKey'] == 'type')['stringValueParams'] for row in typ], [{'type': 'a / b'}, {'type': 'integer'}])
    # THE COMPOSITION WAS NOT READ: no count (null), never "0 of N differ"
    nf = subprocess.run([JQ, '-c', prog], input=json.dumps({'name': 'orders', 'namespace': 'shop', 'found': [],
                        'jsonschema': {'metadata': {'name': 'x'}, 'data': {'values.schema.json': json.dumps(S2)}}}), capture_output=True, text=True, check=False)
    nfo = json.loads(nf.stdout) if nf.returncode == 0 else {}
    check('composition not read: the count is null, the rows are the schema\'s', (nfo.get('changed'), nfo.get('set'), nfo.get('total')), (None, None, 3))

    control = re.sub(r'\["compositionApiVersion".*?\] as \$injected', '[] as $injected', prog, count=1, flags=re.S)
    if '[] as $injected' not in control:
        bad.append('control')
        print('FAIL control: could not empty the key list (the filter text moved)')
    elif 'global.compositionId' not in {r['key'] for r in run(control, SCHEMA)['rows']}:
        bad.append('control')
        print('FAIL control: with no keys removed, the controller keys still did not appear')
    # SECRET SETTINGS ARE MASKED (invented values only). A schema node with format password or writeOnly, one with such a oneOf/anyOf/allOf branch, an array of
    # them and a map of them show the mask, in `current` and in `default`, and the value is nowhere in the answer; an ordinary setting beside them is shown as typed.
    secret_schema = {'type': 'object', 'properties': {
        'plain': {'type': 'string', 'title': 'Plain'},
        'pw': {'type': 'string', 'format': 'password', 'default': 'invented-default-0001'},
        'wo': {'type': 'string', 'writeOnly': True},
        'combo': {'oneOf': [{'type': 'string', 'writeOnly': True}, {'type': 'string', 'enum': ['none']}]},
        'tokens': {'type': 'array', 'items': {'type': 'string', 'format': 'password'}},
        'creds': {'type': 'object', 'additionalProperties': {'type': 'string', 'format': 'password'}},
        'nested': {'type': 'object', 'properties': {'key': {'type': 'string', 'format': 'password'}}},
        'empty': {'type': 'string', 'format': 'password'}}}
    secret_spec = {'plain': 'visible-value', 'pw': 'invented-secret-0002', 'wo': 'invented-secret-0003', 'combo': 'invented-secret-0004',
                   'tokens': ['invented-secret-0005', 'invented-secret-0006'], 'creds': {'a': 'invented-secret-0007'}, 'nested': {'key': 'invented-secret-0008'}, 'empty': ''}
    sout = run(prog, secret_schema, secret_spec)
    sby = {r['key']: r for r in sout['rows']}
    MASK = '\u2022' * 6
    check('secret settings show the mask, a plain one its value, an empty secret nothing',
          {k: sby[k]['current'] for k in ('plain', 'pw', 'wo', 'combo', 'tokens', 'nested.key', 'empty')},
          {'plain': 'visible-value', 'pw': MASK, 'wo': MASK, 'combo': MASK, 'tokens': MASK, 'nested.key': MASK, 'empty': ''})
    check('the default of a secret setting is masked as well', (sby['pw']['default'], sby['pw']['hasDefault'], sby['pw']['secret'], sby['plain']['secret']), (MASK, True, True, False))
    check('no secret value is anywhere in the answer', 'invented-' in json.dumps(sout), False)
    # THE MANIFEST DRAWER's object (`manifest`) is the composition with its spec masked by the same schema; with no schema, every non-empty value of the spec.
    msp = sout['manifest']['spec']
    check('manifest: secrets masked, a plain setting as typed, an empty secret as it is, a map of secrets masked whole',
          (msp['plain'], msp['pw'], msp['wo'], msp['combo'], msp['tokens'], msp['creds'], msp['nested'], msp['empty']),
          ('visible-value', MASK, MASK, MASK, [MASK, MASK], {'a': MASK}, {'key': MASK}, ''))
    check('manifest: the rest of the object is kept', (sout['manifest']['kind'], sout['manifest']['metadata']['name']), ('Db', 'orders'))
    nsch = run(prog, None, secret_spec)['manifest']['spec']
    check('manifest, no schema read: every non-empty value is masked (nothing is guessed by name), an empty one stays empty',
          (nsch['plain'], nsch['pw'], nsch['tokens'], nsch['creds'], nsch['nested'], nsch['empty']), (MASK, MASK, [MASK, MASK], {'a': MASK}, {'key': MASK}, ''))
    check('manifest: no invented value in the whole answer without a schema', 'invented-' in json.dumps(run(prog, None, secret_spec)), False)
    mleaky = prog.replace('maskBy($schema)', '.')
    check('CONTROL: a manifest that is not walked by the schema shows the secrets', mleaky != prog and 'invented-secret-0002' in json.dumps(run(mleaky, secret_schema, secret_spec)['manifest']), True)
    # UNKNOWN COUNTS AS SECRET. Invented values only. The Manifest object and the Values rows are walked with the schema; what the schema does not describe has its
    # TEXT hidden at any depth (numbers, booleans and null stay), and the card is told something is hidden (`masked`). Where the schema declares free keys with
    # additionalProperties as a schema, that schema decides.
    defs = {'cred': {'type': 'object', 'properties': {'pass': {'type': 'string', 'format': 'password'}, 'name': {'type': 'string'}}}}
    unk_schema = {'type': 'object', '$defs': defs, 'definitions': defs, 'properties': {
        'plain': {'type': 'string'},
        # 1. a secret that exists only in a branch of a group that also has properties
        'auth': {'type': 'object', 'properties': {'kind': {'type': 'string'}},
                 'oneOf': [{'properties': {'token': {'type': 'string', 'format': 'password'}}}, {'properties': {'user': {'type': 'string'}}}]},
        'cond': {'type': 'object', 'properties': {'on': {'type': 'boolean'}}, 'if': {'properties': {'on': {'const': True}}},
                 'then': {'properties': {'apiKey': {'type': 'string', 'writeOnly': True}}}},
        # 2. a secret behind $ref (both spellings), also as the items of a list
        'login': {'$ref': '#/$defs/cred'}, 'logins': {'type': 'array', 'items': {'$ref': '#/definitions/cred'}},
        # 4. a secret inside a list of objects, and inside a map of objects
        'hosts': {'type': 'array', 'items': {'type': 'object', 'properties': {'h': {'type': 'string'}, 'key': {'type': 'string', 'format': 'password'}}}},
        'by': {'type': 'object', 'additionalProperties': {'type': 'object', 'properties': {'pw': {'type': 'string', 'format': 'password'}, 'label': {'type': 'string'}}}},
        # free keys the schema itself declares: that schema decides
        'labels': {'type': 'object', 'additionalProperties': {'type': 'string'}},
        # a node that only says "keep unknown fields" describes nothing
        'blob': {'type': 'object', 'x-kubernetes-preserve-unknown-fields': True}}}
    unk_spec = {'plain': 'visible-plain',
                'auth': {'kind': 'visible-kind', 'token': inv('0101'), 'user': 'visible-user'},
                'cond': {'on': True, 'apiKey': inv('0102')},
                'login': {'pass': inv('0103'), 'name': 'visible-name'}, 'logins': [{'pass': inv('0104'), 'name': 'visible-n2'}],
                'hosts': [{'h': 'visible-h', 'key': inv('0105')}], 'by': {'a': {'pw': inv('0106'), 'label': 'visible-l'}},
                'labels': {'tier': 'visible-label'}, 'blob': {'a': inv('0107'), 'n': 7},
                # 3. in the composition, not in the schema (a misspelled key, one from an older version), at several depths
                'typo': inv('0108'), 'old': {'x': inv('0109'), 'n': 5, 'b': True, 'z': None, 'deep': [{'t': inv('0110')}, 3]}}
    uout = run(prog, unk_schema, unk_spec)
    usp = uout['manifest']['spec']
    check('unknown: a secret only in a oneOf branch, and one in a then branch, is masked; the branch\'s plain key and the group\'s own keys stay',
          (usp['auth'], usp['cond']), ({'kind': 'visible-kind', 'token': MASK, 'user': 'visible-user'}, {'on': True, 'apiKey': MASK}))
    check('unknown: a secret behind $ref (a group, a list of groups) is masked, the plain key beside it stays',
          (usp['login'], usp['logins']), ({'pass': MASK, 'name': 'visible-name'}, [{'pass': MASK, 'name': 'visible-n2'}]))
    check('unknown: a secret inside a list of objects and inside a map of objects is masked, the plain key beside it stays',
          (usp['hosts'], usp['by']), ([{'h': 'visible-h', 'key': MASK}], {'a': {'pw': MASK, 'label': 'visible-l'}}))
    check('unknown: free keys the schema declares are decided by that schema (text stays)', usp['labels'], {'tier': 'visible-label'})
    check('unknown: preserve-unknown-fields describes nothing: text hidden, a number stays', usp['blob'], {'a': MASK, 'n': 7})
    check('unknown: a key the schema does not name: text hidden at any depth, numbers, booleans and null stay',
          (usp['typo'], usp['old']), (MASK, {'x': MASK, 'n': 5, 'b': True, 'z': None, 'deep': [{'t': MASK}, 3]}))
    check('unknown: the plain setting stays, the card is told something is hidden', (usp['plain'], uout['masked']), ('visible-plain', True))
    check('unknown: no invented value anywhere in the answer, rows included', 'invented-' in json.dumps(uout), False)
    uby = {r['key']: r for r in uout['rows']}
    check('unknown: a row whose value holds a secret below it (behind $ref, in a list of objects, in a map) shows the mask and says secret',
          {k: (uby[k]['current'], uby[k]['secret']) for k in ('login', 'logins', 'hosts', 'by')}, {k: (MASK, True) for k in ('login', 'logins', 'hosts', 'by')})
    check('unknown: a plain row is shown as typed', (uby['plain']['current'], uby['plain']['secret']), ('visible-plain', False))
    cs = run(prog, SCHEMA)
    check('EVERYDAY: a blueprint with a complete schema looks exactly as before (spec as typed, nothing masked, no secret row)',
          (cs['manifest']['spec'] == SPEC, cs['masked'], any(r['secret'] for r in cs['rows'])), (True, False, False))
    # spec.global: the ten keys the composition controller writes itself stay visible BY THEIR EXACT NAMES (plumbing helm/utils/values.go InjectGlobalValues,
    # plumbing v1.138.1, the version composition-dynamic-controller pins); every other key under global is masked like anywhere else, because people put passwords
    # there (global.postgresql.auth...). The whole of global is never exempt.
    g10 = {'compositionName': 'orders', 'compositionNamespace': 'shop', 'compositionId': 'b6c1-uid', 'compositionApiVersion': 'composition.krateo.io/v1',
           'compositionGroup': 'composition.krateo.io', 'compositionKind': 'Db', 'compositionResource': 'dbs', 'compositionInstalledVersion': 'v1',
           'gracefullyPaused': 'false', 'krateoNamespace': 'krateo-system'}
    check('the ten injected names are the controller\'s (plumbing v1.138.1 InjectGlobalValues)', sorted(g10), sorted(INJECTED))
    typed_global = dict(g10, somePassword=inv('0201'), compositionNameX=inv('0202'), postgresql={'auth': {'password': inv('0203')}}, retries=3)
    gspec = {'plain': 'visible-plain', 'global': typed_global, 'db': {'global': {'compositionName': inv('0204')}}}
    gwant = dict(g10, somePassword=MASK, compositionNameX=MASK, postgresql={'auth': {'password': MASK}}, retries=3)
    no_global = {'type': 'object', 'properties': {'plain': {'type': 'string'}, 'db': {'type': 'object', 'properties': {'global': {'type': 'object', 'properties': {'x': {'type': 'string'}}}}}}}
    gout = run(prog, no_global, gspec)
    check('global, not declared by the schema: the ten keys stay, any other key is masked (a name close to one, a nested password), a number stays',
          (gout['manifest']['spec']['global'], gout['manifest']['spec']['plain']), (gwant, 'visible-plain'))
    check('global: the same key name anywhere else is masked (db.global.compositionName)', gout['manifest']['spec']['db']['global'], {'compositionName': MASK})
    check('global: no typed value in the answer, the card says something is hidden', ('invented-' in json.dumps(gout), gout['masked']), (False, True))
    declared = {'type': 'object', 'properties': {'global': {'type': 'object', 'properties': {'imageRegistry': {'type': 'string'}, 'somePassword': {'type': 'string', 'format': 'password'}}}}}
    dout = run(prog, declared, {'global': dict(g10, imageRegistry='registry.example.com', somePassword=inv('0205'))})
    check('global declared by the schema: the schema decides, the ten keys stay', dout['manifest']['spec']['global'], dict(g10, imageRegistry='registry.example.com', somePassword=MASK))
    odd = run(prog, no_global, {'global': dict(g10, compositionName={'x': inv('0401')}, gracefullyPaused=['true'])})['manifest']['spec']['global']
    check('global: the controller\'s names stay only for a plain value, an object or a list under such a name is masked', (odd['compositionName'], odd['gracefullyPaused'], odd['compositionId']), ({'x': MASK}, [MASK], 'b6c1-uid'))
    dpw = run(prog, {'type': 'object', 'properties': {'global': {'type': 'object', 'properties': {'compositionName': {'type': 'string', 'format': 'password'}}}}}, {'global': g10})['manifest']['spec']['global']
    check('global: a schema that describes one of those names decides (a password there is masked), the others stay', (dpw['compositionName'], dpw['compositionId']), (MASK, 'b6c1-uid'))
    ev = run(prog, no_global, {'plain': 'visible-plain', 'global': g10})
    check('EVERYDAY: a composition with a complete schema and the controller\'s keys looks exactly as before, no dots, nothing hidden',
          (ev['manifest']['spec'], ev['masked']), ({'plain': 'visible-plain', 'global': g10}, False))
    lk = prog.replace('then .[$k] = $orig[$k] else . end', 'then . else . end')
    check('CONTROL (global): without the exception the controller\'s own keys are dots', lk != prog and run(lk, no_global, {'plain': 'visible-plain', 'global': g10})['manifest']['spec']['global']['compositionName'] == MASK, True)
    lk = prog.replace('deref($n; $r; 0) as $x', '$n as $x')
    check('CONTROL ($ref): when the walk does not follow a $ref, what sits behind it is no longer read (the plain key beside the secret is hidden too)',
          lk != prog and run(lk, unk_schema, unk_spec)['manifest']['spec']['login'] != {'pass': MASK, 'name': 'visible-name'}, True)
    lk = prog.replace('def maskText: if type == "object"', 'def maskText: if true then . elif type == "object"')
    check('CONTROL (unknown keys): with the rule for what the schema does not name removed, the invented values come through', lk != prog and 'invented-' in json.dumps(run(lk, unk_schema, unk_spec)['manifest']), True)
    # THE SAME KEY DESCRIBED IN SEVERAL PLACES: hidden if ANY description is secret, walked with ALL of them (never the first only). Invented values.
    pw = {'type': 'string', 'format': 'password'}
    plain = {'type': 'string'}
    multi = {'type': 'object', 'properties': {
        'both': {'type': 'object', 'properties': {'t': plain}, 'oneOf': [{'properties': {'t': pw}}]},
        'two': {'type': 'object', 'oneOf': [{'properties': {'t': plain}}, {'properties': {'t': {'type': 'string', 'writeOnly': True}}}]},
        'twoRev': {'type': 'object', 'oneOf': [{'properties': {'t': {'type': 'string', 'writeOnly': True}}}, {'properties': {'t': plain}}]},
        'deep': {'type': 'object', 'anyOf': [{'allOf': [{'properties': {'t': pw}}]}]},
        'lvl': {'type': 'object', 'oneOf': [{'properties': {'x': {'type': 'object', 'properties': {'y': plain}}}}, {'properties': {'x': {'type': 'object', 'properties': {'y': pw}}}}]},
        'thenB': {'type': 'object', 'properties': {'t': plain}, 'then': {'properties': {'t': pw}}},
        'auth': {'oneOf': [pw, {'type': 'object', 'properties': {'token': pw}}]},
        'authObj': {'oneOf': [pw, {'type': 'object', 'properties': {'token': pw}}]},
        'fixed': {'type': 'object', 'properties': {'a': plain}},
        'listy': {'type': 'array', 'items': plain},
        'nested': {'type': 'object', 'oneOf': [{'properties': {'k': {'type': 'object', 'properties': {'p': plain}}}}, {'properties': {'k': {'type': 'object', 'properties': {'p': {'oneOf': [plain, pw]}}}}}]}}}
    mspec = {'both': {'t': inv('0301')}, 'two': {'t': inv('0302')}, 'twoRev': {'t': inv('0303')}, 'deep': {'t': inv('0304')}, 'lvl': {'x': {'y': inv('0305')}},
             'thenB': {'t': inv('0306')}, 'auth': inv('0307'), 'authObj': {'token': inv('0308')}, 'fixed': inv('0309'), 'listy': inv('0310'), 'nested': {'k': {'p': inv('0311')}}}
    mout = run(prog, multi, mspec)
    msp = mout['manifest']['spec']
    check('descriptions: a secret in ANY description hides the value (plain in properties + secret in a branch; plain first or second; two levels down in the second branch only; a branch inside a branch; then; oneOf with a password string, as text and as object)',
          {k: msp[k] for k in ('both', 'two', 'twoRev', 'deep', 'lvl', 'thenB', 'auth', 'authObj', 'nested')},
          {'both': {'t': MASK}, 'two': {'t': MASK}, 'twoRev': {'t': MASK}, 'deep': {'t': MASK}, 'lvl': {'x': {'y': MASK}}, 'thenB': {'t': MASK}, 'auth': MASK, 'authObj': {'token': MASK}, 'nested': {'k': {'p': MASK}}})
    check('descriptions: a text where the schema says object or array is hidden (not described as text)', (msp['fixed'], msp['listy']), (MASK, MASK))
    check('descriptions: no invented value anywhere in the answer, rows included', 'invented-' in json.dumps(mout), False)
    # A DESCRIPTION THAT CANNOT BE READ (a $ref that cannot be followed) beside another one: the text under it is hidden, whatever the other says; a secret group stays fully hidden.
    broken = {'$ref': '#/$defs/missing'}
    unread_schema = {'type': 'object', 'properties': {
        'bad': {'allOf': [{'type': 'string'}, broken]},
        'grp': {'allOf': [broken, {'type': 'object', 'writeOnly': True, 'properties': {'n': {'type': 'integer'}}}]},
        'obj': {'allOf': [broken, {'type': 'object', 'properties': {'a': {'type': 'string'}}}]}}}
    uns = run(prog, unread_schema, {'bad': inv('0501'), 'grp': {'n': 5, 't': inv('0502')}, 'obj': {'a': inv('0503'), 'n': 7}})['manifest']['spec']
    check('unreadable description: allOf [plain string, broken $ref] hides the text; a secret group beside a broken $ref is fully hidden, numbers too; a described key beside one is hidden, a number stays',
          (uns['bad'], uns['grp'], uns['obj']), (MASK, {'n': MASK, 't': MASK}, {'a': MASK, 'n': 7}))
    check('descriptions: a text in an object that the schema describes stays', run(prog, {'type': 'object', 'properties': {'a': plain, 'n': {'type': 'integer'}}}, {'a': 'visible-a', 'n': 3})['manifest']['spec'], {'a': 'visible-a', 'n': 3})
    mrow = {r['key']: r for r in mout['rows']}
    check('descriptions: a Values row whose key has a secret description in a branch shows the mask', {k: (mrow[k]['current'], mrow[k]['secret']) for k in ('both.t', 'auth') if k in mrow}, {k: (MASK, True) for k in ('both.t', 'auth') if k in mrow})
    # the control for "first description only": childDescs takes only the first property description
    lk = prog.replace('([ $ds[] | .properties | objects | .[$k]? | objects | descs(.; $r; 0) ] | add // []) as $p', '([ $ds[] | .properties | objects | .[$k]? | objects | descs(.; $r; 0) ] | add // [] | .[0:1]) as $p')
    check('CONTROL (descriptions): with only the first description of a key read, a secret in a branch comes through', lk != prog and 'invented-secret-0301' in json.dumps(run(lk, multi, mspec)['manifest']), True)
    # CONTROL: the filter without the masking leaks, so the check above looks at the filter
    leaky = prog.replace('masked($sec; $cur)', '($cur | show)').replace('masked($sec; $def)', '($def | show)')
    if leaky == prog:
        bad.append('control-mask')
        print('FAIL control: could not remove the masking (the filter text moved)')
    else:
        check('CONTROL: without the masking the secret values are in the answer', 'invented-secret-0002' in json.dumps(run(leaky, secret_schema, secret_spec)), True)
    # THE FALLBACK (no schema read) names the settings and shows no value at all: nothing tells a secret from another setting. Invented values.
    fb = next(d for d in docs if d['kind'] == 'Descriptions' and d['metadata']['name'] == 'descriptions-composition-detail-spec')
    fb_expr = next(w['expression'] for w in fb['spec']['widgetDataTemplate'] if w['forPath'] == 'items').strip().removeprefix('${').removesuffix('}').strip()
    fb_out = json.loads(subprocess.run([JQ, '-c', fb_expr], input=json.dumps({'detail': {'spec': {'plain': 'invented-plain-0010', 'db': {'password': 'invented-secret-0011'}}}}), capture_output=True, text=True, check=True).stdout)
    check('the fallback lists the settings by name', sorted((i['section'], i['label']) for i in fb_out), [('', 'plain'), ('db', 'password')])
    check('the fallback shows no value', ('invented-' in json.dumps(fb_out), [i['value'] for i in fb_out]), (False, ['', '']))
    fb_leaky = fb_expr.replace('value: ""', 'value: ($s | getpath($p) | tostring)')
    check('CONTROL: a fallback that shows the values leaks them (the check looks at the expression)', fb_leaky != fb_expr and 'invented-secret-0011' in subprocess.run([JQ, '-c', fb_leaky], input=json.dumps({'detail': {'spec': {'db': {'password': 'invented-secret-0011'}}}}), capture_output=True, text=True, check=True).stdout, True)
    card_fb = next(w['expression'] for d in docs if d['kind'] == 'Card' and d['metadata']['name'] == 'card-composition-detail-spec' for w in d['spec']['widgetDataTemplate'] if w['forPath'] == 'items')
    check('the card says why in the fallback, above the list', card_fb.index('composition-detail-values-hidden') < card_fb.index('descriptions-composition-detail-spec'), True)
    card_items = lambda o: [i['resourceRefId'] for i in json.loads(subprocess.run([JQ, '-c', card_fb.strip().removeprefix('${').removesuffix('}').strip()], input=json.dumps(o), capture_output=True, text=True, check=True).stdout)]
    check('no schema read: the card holds ONLY the sentence that says why (no list of dashes)', card_items({'rows': [], 'schemaRead': False}), ['composition-detail-values-hidden'])
    check('a schema that was read but gave no rows: the sentence and the plain list', card_items({'rows': [], 'schemaRead': True}), ['composition-detail-values-hidden', 'descriptions-composition-detail-spec'])
    check('a schema that was read with rows: the table', 'table-composition-detail-values' in card_items({'rows': [{}], 'schemaRead': True}), True)
    # Edit values sits in the Values card's header (the canvas), and every column of the values table has a title (an untitled sortable column has no name).
    card = next(d for d in docs if d['kind'] == 'Card' and d['metadata']['name'] == 'card-composition-detail-spec')
    check('the Values card carries Edit values in its header', (card['spec']['widgetData'].get('extraRefId'), [r['id'] for r in card['spec']['resourcesRefs']['items']]),
          ('composition-detail-edit', ['composition-detail-edit', 'composition-detail-values-source', 'composition-detail-values-differ', 'table-composition-detail-values', 'composition-detail-values-hidden', 'composition-detail-values-text-hidden', 'descriptions-composition-detail-spec']))
    table = next(d for d in docs if d['kind'] == 'Table' and d['metadata']['name'] == 'table-composition-detail-values')
    check('every column of the values table has a title and a catalog key', [(c['valueKey'], bool(c.get('title')), bool(c.get('titleKey'))) for c in table['spec']['widgetData']['columns']],
          [(k, True, True) for k in ('value', 'type', 'current', 'default')])
    check('no column sorts (the canvas draws no sort arrows)', [c.get('sortable') for c in table['spec']['widgetData']['columns']], [False] * 4)
    check('the values table: the setting, its type and the current value wrap; the type and the default are stacked under the setting below 480 px and the current value stays a column, because it is what the person came to read (nothing ends in an ellipsis on a phone); widths as before',
          [(c.get('wrap'), c.get('stackBelow'), c.get('width')) for c in table['spec']['widgetData']['columns']],
          [(True, None, '28%'), (True, 480, '20%'), (True, None, '26%'), (None, 480, '26%')])
    _items = next(t['expression'] for t in card['spec']['widgetDataTemplate'] if t['forPath'] == 'items').strip().removeprefix('${').removesuffix('}').strip()
    _ids = lambda data: [i['resourceRefId'] for i in json.loads(subprocess.run(_jqprog.argv(JQ, _items), input=json.dumps(data), capture_output=True, text=True, check=True).stdout)]
    check('the source note comes right after the "differ" line and above the table', _ids({'rows': [{}], 'configMap': 'cm', 'changed': 0, 'comparable': 1, 'set': 0}), ['composition-detail-values-differ', 'composition-detail-values-source', 'table-composition-detail-values'])
    check('no schema read: no source note (CONTROL)', _ids({'rows': [{}], 'configMap': '', 'changed': 0, 'comparable': 1, 'set': 0}), ['composition-detail-values-differ', 'table-composition-detail-values'])
    check('a secret setting: the note is there without a ConfigMap too, it explains the dots', _ids({'rows': [{'secret': True}], 'configMap': '', 'changed': 0, 'comparable': 1, 'set': 0}), ['composition-detail-values-differ', 'composition-detail-values-source', 'table-composition-detail-values'])
    check('the summary line is left out when the composition was not read (no count) or nothing is comparable and nothing is set',
          [_ids({'rows': [{}], 'configMap': '', 'changed': None, 'comparable': 1, 'set': None}), _ids({'rows': [{}], 'configMap': '', 'changed': 0, 'comparable': 0, 'set': 0})],
          [['table-composition-detail-values']] * 2)
    _ds = next(t['expression'] for t in table['spec']['widgetDataTemplate'] if t['forPath'] == 'dataSource').strip().removeprefix('${').removesuffix('}').strip()
    _row = json.loads(subprocess.run(_jqprog.argv(JQ, _ds), input=json.dumps({'rows': [{'key': 'db.tier', 'title': 'Tier', 'kind': 'string', 'required': False, 'empty': False, 'current': 'big', 'hasDefault': True, 'default': 'small', 'changed': True}]}), capture_output=True, text=True, check=True).stdout)[0]
    _rows2 = json.loads(subprocess.run(_jqprog.argv(JQ, _ds), input=json.dumps({'rows': [{'key': 'name', 'title': 'Name', 'kind': 'string', 'required': True, 'empty': False, 'current': 'x', 'hasDefault': False, 'default': '', 'changed': False}, {'key': 'n', 'title': 'N', 'kind': 'string', 'required': False, 'empty': False, 'current': 'a', 'hasDefault': False, 'default': '', 'changed': False}]}), capture_output=True, text=True, check=True).stdout)
    _ty = [next(c for c in r if c['valueKey'] == 'type') for r in _rows2]
    check('required is a red word after the type, by catalog key; the type itself no longer says it', ([(c['stringValue'], c.get('secondaryText'), c.get('secondaryTextKey'), c.get('secondaryVariant'), c.get('secondaryColor')) for c in _ty]),
          [('string', 'required', 'app.compositions.values.required', 'inline', 'red'), ('string', None, None, None, None)])
    check('the name carries its key under it; a changed value carries the tag beside it; no Changed cell', ([(c['valueKey'], c.get('secondaryText'), c.get('secondaryVariant'), c.get('secondaryColor')) for c in _row if c.get('secondaryText')], [c['valueKey'] for c in _row]),
          ([('value', 'db.tier', None, None), ('current', 'changed', 'tag', 'orange')], ['value', 'type', 'current', 'default']))
    # THE MANIFEST CARD says what it hides. `masked` is true only when a value was replaced; `schemaRead` is false when no schema could be read (every value hidden).
    check('manifest flags, a schema with secrets', (sout['masked'], sout['schemaRead']), (True, True))
    check('manifest flags, a schema and nothing secret in the spec', (lambda o: (o['masked'], o['schemaRead']))(run(prog, secret_schema, {'plain': 'x'})), (False, True))
    check('manifest flags, no schema read', (lambda o: (o['masked'], o['schemaRead']))(run(prog, None, secret_spec)), (True, False))
    check('manifest flags, no schema and an empty spec (nothing to hide)', (lambda o: (o['masked'], o['schemaRead']))(run(prog, None, {})), (False, False))
    mcard = next(d for d in docs if d['kind'] == 'Card' and d['metadata']['name'] == 'card-composition-detail-manifest')
    _mitems = next(t['expression'] for t in mcard['spec']['widgetDataTemplate'] if t['forPath'] == 'items').strip().removeprefix('${').removesuffix('}').strip()
    _mids = lambda data: [i['resourceRefId'] for i in json.loads(subprocess.run([JQ, '-c', _mitems], input=json.dumps(data), capture_output=True, text=True, check=True).stdout)]
    check('manifest card: nothing hidden, only the YAML', _mids({'schemaRead': True, 'masked': False}), ['yamlviewer-composition-detail-manifest'])
    check('manifest card: a secret is hidden, so a copy is not the object, said above the YAML', _mids({'schemaRead': True, 'masked': True}), ['composition-detail-manifest-masked', 'yamlviewer-composition-detail-manifest'])
    check('manifest card: no schema, the reason first, then that a copy is not the object', _mids({'schemaRead': False, 'masked': True}), ['composition-detail-values-hidden', 'composition-detail-manifest-masked', 'yamlviewer-composition-detail-manifest'])
    check('manifest card: every widget it lists is referenced', sorted({i for i in _mids({'schemaRead': False, 'masked': True})} - {r['id'] for r in mcard['spec']['resourcesRefs']['items']}), [])
    mp = next(d for d in docs if d['kind'] == 'Paragraph' and d['metadata']['name'] == 'composition-detail-manifest-masked')
    check('the copy warning says it in words', mp['spec']['widgetData']['text'], 'Secret values are hidden here. A copy of this manifest can’t be applied as it is.')
    src = next(d for d in docs if d['kind'] == 'Paragraph' and d['metadata']['name'] == 'composition-detail-values-source')
    check('the Values card no longer says the manifest shows the raw object (a new key: the released one keeps its text)', ('raw object' in src['spec']['widgetData']['text'], src['spec']['widgetData']['textKey']), (False, 'app.compositions.values.source-schema'))
    print(f'composition values: {len(bad)} failure(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
