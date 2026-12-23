#!/usr/bin/env python3
"""No RESTAction answer carries a composition's secret to anyone, nor its text to a person who has no schema to say which text is secret.

This feeds EVERY RESTAction of the portal charts a composition with recognisable values in its spec (a text MARK and a password PASS, each at the top,
in a nested object, in a list of objects and in a map; the last-applied annotation too), as the raw answer of every stage that could carry it (the stage's
own filter runs first, then the RESTAction's), and searches the whole answer, for three people:
  by name         holds `get` on this one composition: no list, no definitions, no values schema: NEITHER value may appear anywhere;
  readable schema may list, reads the blueprint's ConfigMap (the schema marks the passwords): PASS may appear nowhere, MARK is shown where it was;
  administrator   the same as readable schema, with every list answering.
A RESTAction that shows a value on purpose is listed in ALLOWED with the reason. HELM_DIR overrides the charts' folder, so a control runs the same
search over another tree.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import shutil
import subprocess
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
HELM = os.environ.get('HELM_DIR', os.path.join(REPO, 'helm'))
JQ = os.environ.get('JQ', 'jq')
MARK = 'SECRET-MARK-1'
PASS = 'PASSWORD-MARK-4'
GROUP = 'composition.krateo.io'
# RESTAction -> why it may carry the value (none today)
ALLOWED = {}
# the RESTActions that show a composition: their filter must ANSWER over the scene, or "no value found" would only mean "no answer"
MUST_ANSWER = {'compositions-page/composition-detail', 'compositions-page/composition-editdef', 'compositions-page/composition-values', 'resources-page/resource-detail'}

failures = []
notes = []


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        shutil.copytree(os.path.join(HELM, chart), copy)
        meta = os.path.join(copy, 'Chart.yaml')
        if not os.path.exists(meta):
            return []
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy, '--set', 'namespace=krateo-compositions'], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            notes.append(f'{chart}: helm template failed, not searched')
            return []
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict) and d.get('kind') == 'RESTAction']


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True, check=False)
        return proc.stdout if proc.returncode == 0 else None
    finally:
        os.unlink(path)


SPEC = {'name': MARK, 'pw': PASS, 'nested': {'pw': PASS, 'x': MARK}, 'hosts': [{'h': MARK, 'pw': PASS}], 'labels': {'k': MARK}, 'port': 81}
SCHEMA = {'type': 'object', 'properties': {
    'name': {'type': 'string'}, 'pw': {'type': 'string', 'format': 'password'}, 'port': {'type': 'integer'},
    'nested': {'type': 'object', 'properties': {'pw': {'type': 'string', 'writeOnly': True}, 'x': {'type': 'string'}}},
    'hosts': {'type': 'array', 'items': {'type': 'object', 'properties': {'h': {'type': 'string'}, 'pw': {'type': 'string', 'format': 'password'}}}},
    'labels': {'type': 'object', 'additionalProperties': {'type': 'string'}}}}
COMP = {'apiVersion': f'{GROUP}/v1', 'kind': 'K',
        'metadata': {'name': 'x', 'namespace': 'a', 'uid': 'u1', 'creationTimestamp': '2026-12-01T10:00:00Z',
                     'annotations': {'kubectl.kubernetes.io/last-applied-configuration': json.dumps({'spec': SPEC})},
                     'labels': {'krateo.io/composition-definition-name': 'bp', 'krateo.io/composition-definition-namespace': 'ns-bp', 'krateo.io/composition-version': 'v1'}},
        'spec': SPEC, 'status': {'conditions': [{'type': 'Ready', 'status': 'True', 'reason': 'Available'}], 'managed': []}}
CD = {'metadata': {'name': 'bp', 'namespace': 'ns-bp'}, 'status': {'resource': 'ks', 'apiVersion': f'{GROUP}/v1', 'kind': 'K'}}
NAMED = [{'plural': 'ks', 'version': 'v1', 'kind': 'K', 'group': GROUP, 'cdName': '', 'cdNamespace': ''}]
EXTRAS = {'name': 'x', 'namespace': 'a', 'apiVersion': f'{GROUP}/v1', 'kind': 'K', 'group': GROUP, 'version': 'v1', 'plural': 'ks'}
WHO = {'by name': dict(lister=False, schema=False), 'readable schema': dict(lister=True, schema=True), 'administrator': dict(lister=True, schema=True)}


def stage_inputs(st, who):
    """The raw answer a stage gets. A person who holds one composition by name is answered NOTHING by a `list` read (the access filter keeps no
    item) and no definition, and the composition by a read under `get` by name; a person who lists gets every list answered."""
    uaf = st.get('userAccessFilter') or {}
    path = str(st.get('path') or '')
    if st['name'] == 'object':
        return COMP
    if st['name'] == 'disco':
        return {'resources': [{'name': 'ks', 'kind': 'K', 'namespaced': True}]}
    if 'configmaps' in path:
        return {'data': {'values.schema.json': json.dumps(SCHEMA)}} if who['schema'] else {}
    if path.endswith('compositiondefinitions'):
        return {'items': [CD] if who['lister'] else []}
    reads = 'composition.krateo.io' in path or uaf.get('group') == GROUP
    listed = uaf.get('verb') == 'list'
    return {'items': [COMP] if reads and (who['lister'] or not listed) else [], 'metadata': {}, 'data': {}}


def run_action(ra, who):
    spec = ra['spec']
    scene = dict(EXTRAS, extras=EXTRAS, crds=[], namedkind=NAMED if not who['lister'] else [])
    for st in spec.get('api') or []:
        name = st['name']
        raw = dict(scene)
        raw[name] = stage_inputs(st, who)
        out = None
        if st.get('filter'):
            out = jq(st['filter'], raw)
        if out is not None:
            try:
                scene[name] = json.loads(out)
            except ValueError:
                scene[name] = None
        elif not st.get('filter'):
            scene[name] = raw[name]
        else:
            scene[name] = None
    answers = []
    if spec.get('filter'):
        out = jq(spec['filter'], scene)
        if out is not None:
            answers.append(out)
    return answers


seen_answers = set()
charts = sorted(c for c in os.listdir(HELM) if os.path.isdir(os.path.join(HELM, c)))
count = 0
rendered = {}
for chart in charts:
    rendered[chart] = render(chart)
shown_in = {}
for who_name, who in WHO.items():
    for chart, ras in rendered.items():
        for ra in ras:
            name = f"{chart}/{ra['metadata']['name']}"
            if who_name == 'by name':
                count += 1
            final = (run_action(ra, who) or [''])[0] if ra['spec'].get('filter') else ''
            if name in MUST_ANSWER:
                seen_answers.add(name)
                try:
                    json.loads(final)
                except ValueError:
                    failures.append(f'{who_name}: {name}: the filter gave no answer over the scene, so nothing was searched')
            if name in ALLOWED:
                continue
            if PASS in final:
                failures.append(f'{who_name}: {name}: the answer carries a password')
            if who_name == 'by name' and MARK in final:
                failures.append(f'{who_name}: {name}: the answer carries a text value')
            if MARK in final:
                shown_in.setdefault(who_name, []).append(name)
# the schema does its work: a person who can read it sees what is not secret on the pages that show the object (the control against hiding everything)
for who_name in ('readable schema', 'administrator'):
    for name in ('compositions-page/composition-detail', 'resources-page/resource-detail'):
        if name not in shown_in.get(who_name, []):
            failures.append(f'{who_name}: {name}: a text that is not secret is no longer shown (everything is hidden)')
# the schema stage of the detail page reads the owning definition's ConfigMap, and only when a definition is listable
DETAIL = next(ra for ra in rendered['compositions-page'] if ra['metadata']['name'] == 'composition-detail')['spec']
crd_row = {'plural': 'ks', 'version': 'v1', 'kind': 'K', 'group': GROUP, 'cdName': 'bp', 'cdNamespace': 'ns-bp'}
other_row = dict(crd_row, cdName='other', cdNamespace='ns-other')
stage = {s['name']: s for s in DETAIL['api']}
if 'jsonschema' not in stage:
    failures.append('composition-detail: no jsonschema stage')
else:
    got = jq(stage['jsonschema']['dependsOn']['iterator'], dict(EXTRAS, found=[COMP], foundShared=[], crds=[other_row, crd_row]))
    if got is None or json.loads(got) != [dict(crd_row, version='v1')]:
        failures.append(f'composition-detail: the ConfigMap read is the owning definition\'s: got {got!r}')
    got = jq(stage['jsonschema']['dependsOn']['iterator'], dict(EXTRAS, found=[], foundShared=[COMP], crds=[]))
    if got is None or json.loads(got) != []:
        failures.append(f'composition-detail: with no definition listable nothing is read: got {got!r}')
# what the schema does not describe counts as secret for the person who CAN read it: one case per position, a text mark in each
EX = 'UNDECLARED-MARK-5'
DOTS = '\u2022' * 6   # a value somebody really typed: the form keeps it, because the rule (not the look of the value) says what is masked
SCH = {'type': 'object', 'definitions': {'cred': {'type': 'string', 'format': 'password'}},
       'properties': {'title': {'type': 'string'}, 'dots': {'type': 'string'}, 'viaRef': {'$ref': '#/definitions/cred'},
                      'grp': {'type': 'object', 'properties': {'a': {'type': 'string'}}, 'oneOf': [{'properties': {'tok': {'type': 'string', 'format': 'password'}}}]},
                      'free': {'type': 'object'}, 'list': {'type': 'array'},
                      'rows': {'type': 'array', 'items': {'type': 'object', 'properties': {'k': {'type': 'string', 'format': 'password'}}}},
                      # plain in properties, secret in a oneOf branch
                      'both': {'type': 'object', 'properties': {'t': {'type': 'string'}}, 'oneOf': [{'properties': {'t': {'type': 'string', 'format': 'password'}}}]},
                      # plain in the first branch, secret in the second
                      'two': {'type': 'object', 'oneOf': [{'properties': {'t': {'type': 'string'}}}, {'properties': {'t': {'type': 'string', 'writeOnly': True}}}]},
                      # a branch inside a branch
                      'deep': {'type': 'object', 'anyOf': [{'allOf': [{'properties': {'t': {'type': 'string', 'format': 'password'}}}]}]},
                      # a password in one variant and a group in another: the whole node is secret, given as a string
                      'auth': {'oneOf': [{'type': 'string', 'format': 'password'}, {'type': 'object', 'properties': {'token': {'type': 'string', 'format': 'password'}}}]},
                      # the same node, given as an object
                      'auth2': {'oneOf': [{'type': 'string', 'format': 'password'}, {'type': 'object', 'properties': {'token': {'type': 'string', 'format': 'password'}}}]},
                      # a secret two levels down, in the second branch only
                      'lvl': {'type': 'object', 'oneOf': [{'properties': {'x': {'type': 'object', 'properties': {'y': {'type': 'string'}}}}},
                                                          {'properties': {'x': {'type': 'object', 'properties': {'y': {'type': 'string', 'format': 'password'}}}}}]}}}
VAL = {'title': 'shown', 'viaRef': EX, 'grp': {'a': 'shown', 'tok': EX, 'undeclared': EX}, 'undeclared': EX, 'free': {'x': EX, 'n': 3},
       'list': [EX], 'rows': [{'k': EX, 'other': EX}], 'port': 81,
       'both': {'t': EX}, 'two': {'t': EX}, 'deep': {'t': EX}, 'lvl': {'x': {'y': EX}}, 'auth': EX, 'auth2': {'token': EX}, 'dots': DOTS}
det = dict(EXTRAS, found=[dict(COMP, spec=VAL)], foundShared=[], crds=[crd_row], jsonschema={'data': {'values.schema.json': json.dumps(SCH)}})
out = jq(DETAIL['filter'], det)
shown = json.dumps((json.loads(out) if out else {}).get('detail', {}).get('spec'))
if EX in shown or 'shown' not in shown or '81' not in shown:
    failures.append(f'readable schema, what it does not describe: the detail spec carries an undeclared or secret text, or hides too much: {shown}')
EDITDEF = next(ra for ra in rendered['compositions-page'] if ra['metadata']['name'] == 'composition-editdef')['spec']
out = jq(EDITDEF['filter'], det)
shown = json.dumps((json.loads(out) if out else {}).get('values'))
if (json.loads(shown) or {}).get('dots') != DOTS:
    failures.append(f'the form drops a real value that looks like the mask: {shown}')
if EX in shown or 'shown' not in shown:
    failures.append(f'readable schema, what it does not describe: the form values carry an undeclared or secret text, or hide too much: {shown}')
# what the form does not carry is KEPT on save: the save is a merge patch (a key the payload lacks is left as it is; scripts/prove-edit-hidden-text-kind.sh
# proves that on an API server), and the form has neither a value nor a field for the hidden keys, so the payload cannot carry them
out_form = json.loads(out) if out else {}
for key in ('undeclared',):
    if key in json.dumps(out_form.get('schemaSpec', {})):
        failures.append(f'the edit form has a field for {key}, a key it hides: its save could replace the stored value')
form_yaml = open(os.path.join(HELM, 'compositions-page', 'templates', 'form.composition-edit.yaml'), encoding='utf-8').read()
if 'application/merge-patch+json' not in form_yaml:
    failures.append('the edit form no longer saves by merge patch: a key it does not carry would be lost')
for note in notes:
    print('note:', note)
for who in sorted(MUST_ANSWER - seen_answers):
    failures.append(f'{who}: not found in the charts')
if count == 0:
    failures.append('no RESTAction was searched')
if failures:
    print('FAIL: composition secrets in answers')
    for f in failures:
        print(' -', f)
    raise SystemExit(1)
print(f'ok: composition secrets in answers ({count} RESTActions searched for three people, 0 failures)')
