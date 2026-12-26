#!/usr/bin/env python3
"""
lint-secret-overrides — no override of a Form with a secret field is one the browser refuses to send.

WHAT HAPPENED. A Form with a secret field (`format: password` or `writeOnly: true`) resolves its payloadToOverride under
the frontend's secret rules: an expression that reaches the secret is evaluated in the browser only when it is inside a
small grammar, and is otherwise refused before any request. Reset password wrote its `stringData` with a computed key
that had a jq fallback, which is outside that grammar: every attempt ended in "Not submitted".

WHAT THIS CHECKS: every chart under helm/ is rendered with its default values, and for every Form with a secret field the
frontend's own rules (scripts/frontend-secretjq) are asked about every override, with a value in every field of its
schema. A refused one fails. NOT covered: a Form whose schema a RESTAction generates at run time.

Needs helm, PyYAML and `npm ci --prefix scripts/frontend-secretjq`. Runs its own control first.
Usage: lint-secret-overrides.py [root]. Exit code = findings.
"""
if __name__ == '__main__':
    import _args
    _args.check(positionals=1)
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
SECRETJQ = os.path.join(HERE, 'frontend-secretjq')


def sample(schema):
    """A value for every field of the schema: an expression may read any of them."""
    if not isinstance(schema, dict):
        return 'x'
    if isinstance(schema.get('properties'), dict):
        return {name: sample(node) for name, node in schema['properties'].items()}
    return ['x'] if schema.get('type') == 'array' else 'x'


def plans(widget_data):
    tsx = os.path.join(SECRETJQ, 'node_modules', '.bin', 'tsx')
    if not os.path.exists(tsx):
        sys.exit(f'{tsx} is missing: run `npm ci --prefix scripts/frontend-secretjq`')
    schema = widget_data.get('schema')
    if isinstance(widget_data.get('stringSchema'), str) and widget_data['stringSchema'].strip():
        try:
            schema = json.loads(widget_data['stringSchema'])
        except ValueError:
            pass
    values = sample(schema)
    proc = subprocess.run([tsx, os.path.join(SECRETJQ, 'plan.ts')], input=json.dumps({'widgetData': widget_data, 'values': values if isinstance(values, dict) else {}}),
                          capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        sys.exit(f'plan.ts failed: {proc.stderr.strip()[:500]}')
    return json.loads(proc.stdout)


def refused(widget_data):
    out = plans(widget_data)
    if not out['secretPaths']:
        return []
    return [f"action {action['id']}: {o['name']}: {o['error']}"
            for action in out['actions'] for op in action['ops'] for o in op['overrides'] if o['mode'] == 'refused']


def control():
    """The rule still refuses what it must and admits what it must: a lint that cannot fail says nothing."""
    form = lambda value: {'schema': {'type': 'object', 'properties': {'key': {'type': 'string'}, 'password': {'type': 'string', 'format': 'password'}}},
                          'actions': {'rest': [{'id': 'submit', 'payloadToOverride': [{'name': 'stringData', 'value': value}]}]}}
    if not refused(form('${ { ((.json.key // "") | if . == "" then "password" else . end): .json.password } }')):
        sys.exit('control: a computed key with a fallback was not refused')
    if refused(form('${ { (.json.key): .json.password } }')):
        sys.exit('control: a plain computed key was refused')


def render(name, chart):
    """`helm template` of a copy whose Chart.yaml has a version: the repository's holds the placeholder a release fills in."""
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, name)
        shutil.copytree(chart, copy)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as source:
            text = source.read().replace('CHART_VERSION', '0.0.1')
        with open(meta, 'w', encoding='utf-8') as target:
            target.write(text)
        return subprocess.run(['helm', 'template', name, copy], capture_output=True, text=True, check=False)


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(HERE)
    control()
    findings, forms = [], 0
    for chart in sorted(glob.glob(os.path.join(root, 'helm', '*', ''))):
        name = os.path.basename(os.path.dirname(chart))
        # A chart with no Form template is not rendered: some need values only their release has.
        if not any('kind: Form' in open(path, encoding='utf-8').read() for path in glob.glob(os.path.join(chart, 'templates', '*'))):
            continue
        proc = render(name, chart)
        if proc.returncode != 0:
            findings.append(f'{name}: did not render: {proc.stderr.strip()[:300]}')
            continue
        for doc in yaml.safe_load_all(proc.stdout):
            if not isinstance(doc, dict) or doc.get('kind') != 'Form':
                continue
            forms += 1
            findings += [f"{name}: Form {doc['metadata']['name']}: {each}" for each in refused(doc.get('spec', {}).get('widgetData') or {})]
    for finding in findings:
        print(f'FAIL {finding}')
    print(f'lint-secret-overrides: {forms} forms, {len(findings)} findings')
    return len(findings)


if __name__ == '__main__':
    sys.exit(main())
