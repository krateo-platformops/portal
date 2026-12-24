#!/usr/bin/env python3
"""The edit form of a person who holds a composition by name: unknown counts as secret.

That person cannot list CompositionDefinitions, so the blueprint's own values schema (the ConfigMap) is not theirs. The form's schema then comes from
the cluster's OpenAPI document of the kind, which carries no mark for a secret. So, in the RESTAction and only for that schema:
  - every free text (a string without enum, an int-or-string, a field without a type) is marked writeOnly, loses its default and its VALUE;
  - a list or a map that holds text at any depth is left out of the schema and of the values, and is named in a notice;
  - a text field that has a value is not required (left empty it keeps its value); one without a value stays required;
  - numbers, booleans and enums keep their value; nested objects are walked;
  - NO text value appears anywhere in the answer (the whole answer is searched for each value).
A schema read from the ConfigMap is left as it is. CHART_DIR variables override the chart, so a control runs the same cases over another tree.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import subprocess
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
CHART = os.environ.get('COMPOSITIONS_PAGE_DIR', os.path.join(REPO, 'helm', 'compositions-page'))
GROUP = 'composition.krateo.io'
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: got {got!r}, want {want!r}')


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy, '--set', 'namespace=krateo-compositions'], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


EDIT = next(d for d in render() if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'composition-editdef')['spec']


def jq(data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(EDIT['filter'])
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()[:600]}')
        return proc.stdout, json.loads(proc.stdout)
    finally:
        os.unlink(path)


SPEC = {'type': 'object', 'required': ['name', 'empty', 'tags'], 'properties': {
    'name': {'type': 'string'},
    'empty': {'type': 'string', 'default': 'admin'},
    'flavour': {'type': 'string', 'enum': ['small', 'large']},
    'port': {'type': 'integer', 'default': 80},
    'on': {'type': 'boolean'},
    'size': {'x-kubernetes-int-or-string': True},
    'tags': {'type': 'array', 'items': {'type': 'string'}},
    'ports': {'type': 'array', 'items': {'type': 'integer'}},
    'labels': {'type': 'object', 'additionalProperties': {'type': 'string'}},
    'counts': {'type': 'object', 'additionalProperties': {'type': 'integer'}},
    'db': {'type': 'object', 'required': ['user'], 'properties': {
        'user': {'type': 'string'}, 'pw': {'type': 'string', 'format': 'password'},
        'hosts': {'type': 'array', 'items': {'type': 'object', 'properties': {'h': {'type': 'string'}}}}}}}}
TEXT = {'name': 'TXT-name', 'size': 'TXT-size', 'tags': ['TXT-tag'], 'labels': {'k': 'TXT-label'},
        'db': {'user': 'TXT-user', 'pw': 'TXT-pw', 'hosts': [{'h': 'TXT-host'}]}, 'stray': 'TXT-stray'}
VALUES = dict(TEXT, flavour='small', port=81, on=True, ports=[1, 2], counts={'c': 3})


def comp(spec):
    return {'apiVersion': f'{GROUP}/v1', 'kind': 'K', 'metadata': {'name': 'x', 'namespace': 'a', 'labels': {}}, 'spec': spec, 'status': {}}


def scene(spec_schema, values, configmap=None):
    d = {'name': 'x', 'namespace': 'a', 'found': [], 'foundShared': [comp(values)], 'wfound': [], 'wfoundShared': [], 'crds': [], 'labelserved': [],
         'namedkind': [{'plural': 'ks', 'version': 'v1', 'kind': 'K', 'group': GROUP, 'cdName': '', 'cdNamespace': ''}],
         'openapi': {'components': {'schemas': {'k': {'x-kubernetes-group-version-kind': [{'group': GROUP, 'version': 'v1', 'kind': 'K'}],
                                                       'properties': {'spec': spec_schema}}}}}}
    if configmap is not None:
        d['jsonschema'] = {'data': {'values.schema.json': json.dumps(configmap)}}
    return d


raw, out = jq(scene(SPEC, VALUES))
props = out['schemaSpec'].get('properties', {})
check('values: numbers, booleans, enums keep their value', {k: out['values'].get(k) for k in ('flavour', 'port', 'on', 'ports', 'counts')},
      {'flavour': 'small', 'port': 81, 'on': True, 'ports': [1, 2], 'counts': {'c': 3}})
check('values: nothing else is in them (text, a list or map of text, a key the schema does not name)', sorted(out['values']), ['counts', 'db', 'flavour', 'on', 'port', 'ports'])
check('values: the nested object stays as an object with its non-text values only', out['values'].get('db'), {})
for secret in ('TXT-name', 'TXT-size', 'TXT-tag', 'TXT-label', 'TXT-user', 'TXT-pw', 'TXT-host', 'TXT-stray'):
    check('the answer never contains ' + secret, secret in raw, False)
for k in ('name', 'empty', 'size'):
    check(f'schema: free text {k} is writeOnly', props.get(k, {}).get('writeOnly'), True)
check('schema: the default of a free text is gone (it would be saved over the stored value)', 'default' in props.get('empty', {}), False)
check('schema: a free text inside an object is writeOnly', props['db']['properties']['user'].get('writeOnly'), True)
check('schema: a password field stays secret', props['db']['properties']['pw'].get('writeOnly') is True or props['db']['properties']['pw'].get('format') == 'password', True)
check('schema: an enum stays an enum, visible', props['flavour'], {'type': 'string', 'enum': ['small', 'large']})
check('schema: numbers and booleans are untouched', [props['port'], props['on']], [{'type': 'integer', 'default': 80}, {'type': 'boolean'}])
check('schema: a list of numbers stays', props['ports'], {'type': 'array', 'items': {'type': 'integer'}})
check('schema: a map of numbers stays', props['counts'], {'type': 'object', 'additionalProperties': {'type': 'integer'}})
for k in ('tags', 'labels'):
    check(f'schema: {k} (text inside a list or map) is left out', k in props, False)
check('schema: a list holding text deep in an object is left out of the nested object', 'hosts' in props['db']['properties'], False)
check('schema: required: a text with a value is no longer required, the left-out ones are gone, one with no value stays',
      out['schemaSpec'].get('required'), ['empty'])
check('schema: the nested required follows (user has a value)', 'required' in props['db'], False)
titles = {n['titleKey']: n for n in out['notices'] if n.get('titleKey')}
check('notice: text hidden', 'app.compositions.edit.text-hidden' in titles, True)
check('notice: fields left out are named', (titles.get('app.compositions.edit.fields-not-shown') or {}).get('titleParams'), {'fields': 'db.hosts, labels, tags'})
check('notices have a title (the English literal)', all(n.get('title') for n in out['notices']), True)

# no schema at all (neither the ConfigMap nor the OpenAPI document answered): the values are hidden the same way, nothing is shown unknown
nos = scene(SPEC, VALUES)
nos['openapi'] = {}
raw, out = jq(nos)
check('no schema at all: no text value in the answer', any(t in raw for t in ('TXT-name', 'TXT-user', 'TXT-pw', 'TXT-host', 'TXT-stray')), False)

# the ConfigMap's own schema says which fields are secret: nothing is hidden by this rule
cm = {'type': 'object', 'properties': {'name': {'type': 'string'}, 'pw': {'type': 'string', 'format': 'password'}}}
raw, out = jq(scene(SPEC, VALUES, cm))
check('ConfigMap schema: text values stay as before', out['values'].get('name'), 'TXT-name')
keys_ = [n.get('titleKey') for n in out['notices'] if n.get('titleKey')]
check('ConfigMap schema: no "text values are hidden" notice (the schema says which are secret)', 'app.compositions.edit.text-hidden' in keys_, False)
named_ = ((([n for n in out['notices'] if n.get('titleKey') == 'app.compositions.edit.fields-not-shown'] or [{}])[0]).get('titleParams') or {}).get('fields', '')
check('ConfigMap schema: what the schema does not name is left out and named, what it names is not', [k for k in ('name', 'pw') if k in named_.split(', ')], [])
check('ConfigMap schema: a text key the schema does not name is named', 'tags' in named_.split(', ') or 'stray' in named_.split(', ') or named_ != '', True)

# nothing to hide, nothing to say
raw, out = jq(scene({'type': 'object', 'properties': {'port': {'type': 'integer'}, 'flavour': {'type': 'string', 'enum': ['a']}}}, {'port': 1, 'flavour': 'a'}))
check('no free text: no notice', [n.get('titleKey') for n in out['notices'] if n.get('titleKey')], [])
check('no free text: values as they are', out['values'], {'port': 1, 'flavour': 'a'})

# THE OPEN CASE: the composition was read, but neither the ConfigMap nor the OpenAPI document gave a schema. Save is off, with the reason.
def keys_of(o):
    return [n.get('titleKey') for n in o['notices']]


for label, edit in (('both refused (no ConfigMap, empty OpenAPI)', lambda d: d.update(openapi={})),
                    ('both timed out (error strings)', lambda d: d.update(openapi='ERROR', jsonschema='ERROR')),
                    ('ConfigMap malformed, OpenAPI empty', lambda d: d.update(openapi={}, jsonschema={'data': {'values.schema.json': 'not json'}}))):
    d = scene(SPEC, VALUES)
    edit(d)
    raw, o = jq(d)
    check(label + ': Save is off', o['submitDisabled'], True)
    check(label + ': the notice says why, keyed', (keys_of(o), [p.get('textKey') for p in o['notices'][0].get('paragraphs', [])]),
          (['app.compositions.edit.schema-unread-title'], ['app.compositions.edit.schema-unread']))
    check(label + ': no field to draw (and, with no schema read at all, no value either)', (o['schemaSpec'], o['values'] if 'malformed' not in label else {}), ({}, {}))
    check(label + ': no text value in the answer', any(t in raw for t in ('TXT-name', 'TXT-user', 'TXT-pw', 'TXT-host', 'TXT-stray')), False)
raw, o = jq(scene(SPEC, VALUES))
check('only the OpenAPI answered: Save stays on, the text-hidden notice, not the open case', (o['submitDisabled'], 'app.compositions.edit.schema-unread-title' in keys_of(o), 'app.compositions.edit.text-hidden' in keys_of(o)), (False, False, True))
d = scene(SPEC, VALUES, SPEC)
d['openapi'] = {}
raw, o = jq(d)
check('only the ConfigMap answered: Save stays on, no notice about a missing schema', (o['submitDisabled'], 'app.compositions.edit.schema-unread-title' in keys_of(o)), (False, False))
d = scene(SPEC, VALUES)
d.update(openapi={}, foundShared=[], found=[])
raw, o = jq(d)
check('a composition that was not found is not the open case (as before)', (o['submitDisabled'], 'app.compositions.edit.schema-unread-title' in keys_of(o)), (False, False))

if failures:
    print('FAIL: composition edit hidden text')
    for f in failures:
        print(' -', f)
    raise SystemExit(1)
print('ok: composition edit hidden text (0 failures)')
