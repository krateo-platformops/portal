#!/usr/bin/env python3
"""lint-pinned-crds: the widgetDataTemplate target walk (undeclared_target) and the per-chart floor
check (floor_findings), case by case.

The floor cases pin the split of responsibility: the lint validates each chart at ITS OWN declared floor
and refuses a floor that is a placeholder or not a released version; it does not refuse a chart for being
ahead of installer main's pin (installer's check-chart-requires-floors.py owns that at pin time).

The gate checked only what a chart AUTHORS, so a field written through widgetDataTemplate (blueprints-page's
Form `notices`, frontend 1.8.68) passed at a floor that does not declare it. These cases pin what the walk
reports and what it tolerates, with the same rules as undeclared(): a preserve-unknown or opaque node admits
anything below it, additionalProperties admits any name, and an index steps into `items`.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('lint_pinned_crds', os.path.join(HERE, 'lint-pinned-crds.py'))
lint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lint)

WD = {'type': 'object', 'properties': {
    'notice': {'type': 'string'},
    'schema': {'type': 'object', 'x-kubernetes-preserve-unknown-fields': True},
    'labels': {'type': 'object', 'additionalProperties': {'type': 'string'}},
    'payload': {'type': 'object'},
    'actions': {'type': 'object', 'properties': {'rest': {'type': 'array', 'items': {'type': 'object', 'properties': {
        'payload': {'type': 'object', 'x-kubernetes-preserve-unknown-fields': True},
        'payloadToOverride': {'type': 'array', 'items': {'type': 'object', 'properties': {'value': {'type': 'string'}}}}}}}}},
}}

CASES = [
    ('declared top level', 'notice', None),
    ('undeclared top level: the notices case', 'notices', 'widgetData.notices'),
    ('below a preserve-unknown node', 'schema.anything.at.all', None),
    ('a name under additionalProperties', 'labels.team', None),
    ('below an opaque object', 'payload.metadata.labels', None),
    ('indexed into items, declared', 'actions.rest[0].payloadToOverride[2].value', None),
    ('indexed into items, undeclared', 'actions.rest[0].successMesage', 'widgetData.actions.rest[0].successMesage'),
    ('below a preserve-unknown item field', 'actions.rest[0].payload.metadata.annotations', None),
    ('undeclared under a declared object', 'actions.navigate', 'widgetData.actions.navigate'),
]

bad = 0
for label, fp, want in CASES:
    got = lint.undeclared_target(fp, WD)
    if got != want:
        bad += 1
        print(f'FAIL {label}: undeclared_target({fp!r}) = {got!r}, want {want!r}')
print(f'lint-pinned-crds targets: {len(CASES)} cases, {bad} failure(s)')

# ---- per-chart floors. Fake CRD sets: 1.8.97 predates `ellipsis`, 1.8.118 and 1.8.123 declare it.
import tempfile

BASE = {'type': 'object', 'properties': {'label': {'type': 'string'}}}
WITH = {'type': 'object', 'properties': {'label': {'type': 'string'}, 'ellipsis': {'type': 'boolean'}}}
SCHEMAS = {'1.8.97': {'Button': {'v1beta1': BASE}}, '1.8.118': {'Button': {'v1beta1': WITH}},
           '1.8.123': {'Button': {'v1beta1': WITH}}}


def fake_load(version):
    return (SCHEMAS[version], None) if version in SCHEMAS else (None, 'not found: manifest unknown')


def widget(spec):
    return {'apiVersion': f'{lint.WIDGET_GROUP}/v1beta1', 'kind': 'Button', 'metadata': {'name': 'b'}, 'spec': spec}


def run_floor(annotation, docs, load=fake_load):
    """floor_findings over one chart whose Chart.yaml carries `annotation` (None = no annotation)."""
    tmp = tempfile.mkdtemp()
    os.makedirs(os.path.join(tmp, 'helm', 'c'))
    ann = '' if annotation is None else f'annotations:\n  {lint.FLOOR_KEY}: "{annotation}"\n'
    open(os.path.join(tmp, 'helm', 'c', 'Chart.yaml'), 'w').write('apiVersion: v2\nname: c\nversion: 1.0.0\n' + ann)
    old, lint.REPO = lint.REPO, tmp
    try:
        return lint.floor_findings({'c': docs}, load)[0]
    finally:
        lint.REPO = old


USES = [widget({'ellipsis': True})]
FLOOR_CASES = [
    # (label, annotation, docs, load, substring every finding set must contain; None = no findings)
    ('floor 1.8.123 uses a field added in 1.8.118 (ahead of any installer pin): passes', '>= 1.8.123', USES, fake_load, None),
    ('floor 1.8.97 uses that field: refused', '>= 1.8.97', USES, fake_load, 'DECLARED FLOOR'),
    ('floor 1.8.97, field not used: passes', '>= 1.8.97', [widget({'label': 'x'})], fake_load, None),
    ('placeholder floor: refused', '>= 1.8.FRONTEND_ALERT_DETAILS', USES, fake_load, 'is not ">= X.Y.Z"'),
    ('unpullable floor 1.8.999: refused', '>= 1.8.999', USES, fake_load, 'not a released, pullable'),
    ('widgets and no floor: refused', None, USES, fake_load, 'declares no'),
    ('no widgets and no floor: passes', None, [], fake_load, None),
    ('floor not of the form >= X.Y.Z: refused', '^1.8.0', USES, fake_load, 'is not ">= X.Y.Z"'),
]
for label, ann, docs, load, want in FLOOR_CASES:
    got = run_floor(ann, docs, load)
    ok = (not got) if want is None else any(want in g for g in got)
    if not ok or (want is not None and not got):
        bad += 1
        print(f'FAIL {label}: findings = {got!r}')

# the real registry: a version that was never published must not pull (helm + network)
real, why = lint.try_unpack('1.8.999')
if real is not None:
    bad += 1
    print('FAIL try_unpack(1.8.999) pulled something')
got = run_floor('>= 1.8.999', USES, lint._load_schemas)
if not any('not a released, pullable' in g for g in got):
    bad += 1
    print(f'FAIL real registry, 1.8.999: findings = {got!r}')

print(f'lint-pinned-crds floors: {len(FLOOR_CASES) + 2} cases, {bad} failure(s) in total')
sys.exit(1 if bad else 0)
