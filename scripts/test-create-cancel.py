#!/usr/bin/env python3
"""The create form's Cancel returns to where the person started (CMP-2, portal#834).

The blueprint page's Create names itself in ?from; blueprint-formdef turns that into `cancelTo`, honouring only an in-app path (one slash,
then a path: never //host, a scheme, a space or a backslash) and otherwise the blueprints list, the old fixed target; the Form's secondary
(Cancel) button navigates to it. Runs the chart's own jq. BLUEPRINTS_CHART=<dir> is the control. Uses `helm` and `jq`. Exit code = failures.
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
ROOT = os.path.dirname(HERE)
CHART = os.environ.get('BLUEPRINTS_CHART') or os.path.join(ROOT, 'helm', 'blueprints-page')
JQ = os.environ.get('JQ', 'jq')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', chart, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        out = subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(out) if isinstance(d, dict)}


def jq(prog, data):
    proc = subprocess.run(_jqprog.argv(JQ, prog), input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr.strip()[:600])
    return json.loads(proc.stdout)


def expr(doc, for_path):
    e = next(t['expression'] for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == for_path).strip()
    assert e.startswith('${') and e.endswith('}'), e[:40]
    return e[2:-1]


import json
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CHART = os.environ.get('BLUEPRINTS_CHART') or os.path.join(ROOT, 'helm', 'blueprints-page')
JQ = os.environ.get('JQ', 'jq')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', chart, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        out = subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(out) if isinstance(d, dict)}


def jq(prog, data):
    proc = subprocess.run(_jqprog.argv(JQ, prog), input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr.strip()[:600])
    return json.loads(proc.stdout)


def expr(doc, for_path):
    e = next(t['expression'] for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == for_path).strip()
    assert e.startswith('${') and e.endswith('}'), e[:40]
    return e[2:-1]




def main():
    docs = render(CHART)
    bad = []

    def check(label, got, want):
        if got != want:
            bad.append(label)
            print(f'FAIL {label}:\n  got  {got!r}\n  want {want!r}')

    ra = docs[('RESTAction', 'blueprint-formdef')]['spec']['filter']
    cd = {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition', 'metadata': {'name': 'shop', 'namespace': 'krateo-system'},
          'spec': {'chart': {'repo': 'shop', 'version': '1.0.0'}},
          'status': {'apiVersion': 'composition.krateo.io/v1-0-0', 'kind': 'Shop', 'resource': 'shops', 'conditions': [{'type': 'Ready', 'status': 'True', 'reason': 'Available'}]}}
    crd = {'spec': {'versions': [{'name': 'v1-0-0', 'schema': {'openAPIV3Schema': {'properties': {'spec': {'type': 'object', 'properties': {'size': {'type': 'integer'}}}}}}}]}}

    def cancel(frm):
        data = {'name': 'shop', 'namespace': 'krateo-system', 'username': 'u', 'compdef': cd, 'crd': crd}
        if frm is not None:
            data['from'] = frm
        return jq(ra, data).get('cancelTo')

    check('no ?from: the blueprints list', cancel(None), '/blueprints')
    for frm in ('/blueprints/krateo-system/shop', '/compositions', '/compositions?kind=Shop&status=all', '/marketplace/shop'):
        check(f'an in-app path is honoured: {frm}', cancel(frm), frm)
    for frm in ('//evil.example/x', 'https://evil.example', 'javascript:alert(1)', '/a b', '/a\\b', '', '/', '/' + 'a' * 600, 'compositions'):
        check(f'refused, back to the list: {frm[:30]!r}', cancel(frm), '/blueprints')

    form = docs[('Form', 'blueprint-create')]
    check('the form is keyed by ?from', 'from' in form['spec']['keyExtras'], True)
    check('Cancel navigates to cancelTo, falling back to the list', (jq(expr(form, 'buttonConfig.secondary.navigateTo'), {'cancelTo': '/compositions'}), jq(expr(form, 'buttonConfig.secondary.navigateTo'), {})), ('/compositions', '/blueprints'))
    check('Cancel is still a Cancel with a static fallback', form['spec']['widgetData']['buttonConfig']['secondary']['navigateTo'], '/blueprints')
    check('Cancel goes back to where the person started (navigateBack), the ?from path being the fallback for a deep link', form['spec']['widgetData']['buttonConfig']['secondary']['navigateBack'], True)
    create = docs[('Button', 'blueprint-detail-create')]
    path = jq(expr(create, 'actions'), {'namespace': 'krateo-system', 'name': 'shop'})['navigate'][0]['path']
    check('the blueprint page Create names itself', path, '/blueprints/krateo-system/shop/new?from=%2Fblueprints%2Fkrateo-system%2Fshop')

    print('FAIL' if bad else 'ok', f'({len(bad)} failure(s))')
    return len(bad)


if __name__ == '__main__':
    sys.exit(main())
