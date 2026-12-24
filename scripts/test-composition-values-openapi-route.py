#!/usr/bin/env python3
"""The Values card reads the schema by the same two routes as the edit form, and hides exactly as much.

A person who holds a composition by name cannot read the blueprint's ConfigMap; the cluster's OpenAPI document of the kind then gives the schema, and it marks no
secret. composition-editdef and composition-values take that route through ONE helper (compositions.openapiStage, compositions.schemaRouteDefs) and the same rule
(compositions.hideTextDefs): a free text counts as secret, a list or a map of text is left out. For the same input, over the chart's own jq, this checks that:
  - the card shows rows with the OpenAPI schema where it used to show none; text rows are masked, numbers, booleans and enums keep their value;
  - NO text value appears anywhere in the card's answer (searched in the whole answer), and none that the edit form hides: a value the edit form does not show is not shown;
  - a key the schema does not name is not in the manifest;
  - the sentence "values are not shown because ..." is for the case where both routes fail; partly hidden text says so in a sentence of the card's own (`textHidden`);
  - a schema read from the ConfigMap is untouched (nothing masked beyond what it marks, no text-hidden notice).
CHART_DIR variables override the chart, so a control runs the same cases over another tree.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import json
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.environ.get('COMPOSITIONS_PAGE_DIR', os.path.join(os.path.dirname(HERE), 'helm', 'compositions-page'))
JQ = os.environ.get('JQ', 'jq')
GROUP = 'composition.krateo.io'
bad = []


def check(label, got, want):
    if got != want:
        bad.append(label)
        print(f'FAIL {label}: got {got!r}, want {want!r}')


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        text = open(os.path.join(copy, 'Chart.yaml'), encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(os.path.join(copy, 'Chart.yaml'), 'w', encoding='utf-8').write(text)
        out = subprocess.run(['helm', 'template', 'c', copy, '--set', 'namespace=krateo-compositions'], capture_output=True, text=True, check=True).stdout
    return [d for d in yaml.safe_load_all(out) if isinstance(d, dict)]


DOCS = render()
RA = {n: next(d for d in DOCS if d['kind'] == 'RESTAction' and d['metadata']['name'] == n)['spec'] for n in ('composition-editdef', 'composition-values')}


def jq(name, data):
    proc = subprocess.run(_jqprog.argv(JQ, RA[name]['filter']), input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f'{name}: jq failed: {proc.stderr.strip()[:500]}')
    return proc.stdout, json.loads(proc.stdout)


SPEC = {'type': 'object', 'required': ['name'], 'properties': {
    'name': {'type': 'string'},
    'flavour': {'type': 'string', 'enum': ['small', 'large']},
    'port': {'type': 'integer', 'default': 80},
    'on': {'type': 'boolean'},
    'size': {'x-kubernetes-int-or-string': True},
    'tags': {'type': 'array', 'items': {'type': 'string'}},
    'ports': {'type': 'array', 'items': {'type': 'integer'}},
    'labels': {'type': 'object', 'additionalProperties': {'type': 'string'}},
    'db': {'type': 'object', 'properties': {'user': {'type': 'string'}, 'pw': {'type': 'string', 'format': 'password'}, 'replicas': {'type': 'integer'}}}}}
VALUES = {'name': 'TXT-name', 'flavour': 'small', 'port': 81, 'on': True, 'size': 'TXT-size', 'tags': ['TXT-tag'], 'ports': [1, 2], 'labels': {'k': 'TXT-label'},
          'db': {'user': 'TXT-user', 'pw': 'TXT-pw', 'replicas': 3}, 'stray': 'TXT-stray', 'strayNumber': 7}
TEXTS = ['TXT-name', 'TXT-size', 'TXT-tag', 'TXT-label', 'TXT-user', 'TXT-pw', 'TXT-stray']
COMP = {'apiVersion': f'{GROUP}/v1', 'kind': 'K', 'metadata': {'name': 'x', 'namespace': 'a', 'labels': {}}, 'spec': VALUES, 'status': {}}


def scene(openapi=True, configmap=None, found=True):
    d = {'name': 'x', 'namespace': 'a', 'found': [], 'foundShared': [COMP] if found else [], 'wfound': [], 'wfoundShared': [], 'crds': [], 'labelserved': [],
         'namedkind': [{'plural': 'ks', 'version': 'v1', 'kind': 'K', 'group': GROUP, 'cdName': '', 'cdNamespace': ''}]}
    d['openapi'] = ({'components': {'schemas': {'k': {'x-kubernetes-group-version-kind': [{'group': GROUP, 'version': 'v1', 'kind': 'K'}],
                                                      'properties': {'spec': SPEC}}}}} if openapi else {})
    if configmap is not None:
        d['jsonschema'] = {'metadata': {'name': 'ks-v1-jsonschema-configmap'}, 'data': {'values.schema.json': json.dumps(configmap)}}
    return d


# 1. Only the OpenAPI route answers: the card has rows, and shows nothing the edit form hides.
d = scene()
cardraw, card = jq('composition-values', d)
formraw, form = jq('composition-editdef', d)
rows = {r['key']: r for r in card['rows']}
check('openapi route: the card read a schema and has rows (it had none before)', (card['schemaRead'], card['viaOpenapi'], len(card['rows']) > 0), (True, True, True))
check('openapi route: one row per setting the edit form draws (a list or a map of text is left out of both)',
      sorted(rows), sorted(k for k in ['name', 'flavour', 'port', 'on', 'size', 'ports', 'db.user', 'db.pw', 'db.replicas']))
check('openapi route: numbers, booleans and enums keep their value', {k: rows[k]['current'] for k in ('flavour', 'port', 'on', 'ports', 'db.replicas')},
      {'flavour': 'small', 'port': '81', 'on': 'true', 'ports': '1, 2', 'db.replicas': '3'})
check('openapi route: every free text row is masked and marked secret', {k: (rows[k]['secret'], rows[k]['current'].count('\u2022') > 0) for k in ('name', 'size', 'db.user', 'db.pw')},
      {k: (True, True) for k in ('name', 'size', 'db.user', 'db.pw')})
for t in TEXTS:
    check('openapi route: the card never contains ' + t, t in cardraw, False)
    check('openapi route: the edit form never contains ' + t, t in formraw, False)
# the card shows no value that the edit form hides: every value the form shows is one the card may show, and every non-text value on the card is one the form shows
shown_by_form = json.dumps(form['values'], sort_keys=True)
card_values = {k: r['current'] for k, r in rows.items() if not r['secret']}
check('openapi route: the card shows only what the edit form shows (the non-secret rows are the form\'s values)',
      sorted(card_values), sorted(k for k in ('flavour', 'port', 'on', 'ports', 'db.replicas')))
check('openapi route: the form shows the same numbers, booleans and enums', (form['values'].get('flavour'), form['values'].get('port'), form['values'].get('on'), form['values'].get('ports'), form['values']['db'].get('replicas')),
      ('small', 81, True, [1, 2], 3))
check('openapi route: the manifest holds the keys the schema names and not the stray ones, text masked',
      (sorted(card['manifest']['spec']), card['manifest']['spec']['db']), (['db', 'flavour', 'name', 'on', 'port', 'ports', 'size'], {'user': '\u2022\u2022\u2022\u2022\u2022\u2022', 'pw': '\u2022\u2022\u2022\u2022\u2022\u2022', 'replicas': 3}))
check('openapi route: the partly hidden text is said (the edit form says the same)', (card['textHidden'], card['masked'], form['notices'][0]['titleKey'] if form['notices'] else None),
      (True, True, 'app.compositions.edit.text-hidden'))

# 2. Both routes fail (the composition was read): the card falls back with the sentence, as before; no value in it.
for label, sc in (('both refused', scene(openapi=False)), ('both timed out', dict(scene(), openapi='ERROR', jsonschema='ERROR'))):
    raw, c = jq('composition-values', sc)
    check(label + ': no schema read, no rows, the "not shown because" case', (c['schemaRead'], c['rows'], c['textHidden'], c['viaOpenapi']), (False, [], False, False))
    for t in TEXTS:
        check(label + ': the card never contains ' + t, t in raw, False)

# 3. A schema read from the ConfigMap is used as it is.
raw, c = jq('composition-values', scene(openapi=False, configmap=SPEC))
check('configmap: used as it is (not the sanitised copy): no text-hidden notice, the list of text is a row', (c['viaOpenapi'], c['textHidden'], 'tags' in {r['key'] for r in c['rows']}), (False, False, True))

# 4. The card lists the one paragraph for partly hidden text, and the fallback sentence only when no rows and no schema.
card_doc = next(d for d in DOCS if d['kind'] == 'Card' and d['metadata']['name'] == 'card-composition-detail-spec')
expr = next(x['expression'] for x in card_doc['spec']['widgetDataTemplate'] if x['forPath'] == 'items')
def items(answer):
    prog = expr.strip()
    assert prog.startswith('${') and prog.endswith('}')
    proc = subprocess.run(_jqprog.argv(JQ, prog[2:-1]), input=json.dumps(answer), capture_output=True, text=True, check=True)
    return [i['resourceRefId'] for i in json.loads(proc.stdout)]
ids = items(card)
check('the card: partly hidden text first, the list after, never the "not shown because" sentence', ('composition-detail-values-text-hidden' == ids[0], 'composition-detail-values-hidden' in ids), (True, False))
check('the card: both routes failed -> the sentence, no text-hidden paragraph', items({'rows': [], 'schemaRead': False, 'textHidden': False}), ['composition-detail-values-hidden'])
para = next(d for d in DOCS if d['kind'] == 'Paragraph' and d['metadata']['name'] == 'composition-detail-values-text-hidden')['spec']['widgetData']
check('the paragraph has its own key (the edit form keeps its own sentence, which tells to leave a field empty)', (para['textKey'], 'empty' in para['text']), ('app.compositions.values.text-hidden', False))
check('every widget the card lists is referenced', sorted(set(ids) - {r['id'] for r in card_doc['spec']['resourcesRefs']['items']}), [])
# 5. One definition: neither RESTAction carries its own copy of the route.
for n in RA:
    check(n + ' has the openapi stage from the helper (exactly one)', sum(1 for s in RA[n]['api'] if s['name'] == 'openapi'), 1)
check('the two openapi stages are the same stage', RA['composition-editdef']['api'][[s['name'] for s in RA['composition-editdef']['api']].index('openapi')],
      RA['composition-values']['api'][[s['name'] for s in RA['composition-values']['api']].index('openapi')])
print(f'composition values openapi route: {len(bad)} failure(s)')
sys.exit(1 if bad else 0)
