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

# ---- widgetDataTemplate expressions (portal#723): what an expression RESOLVES to is walked against the floor.
# The control plants a key the floor does not declare inside an expression and expects the finding; the same
# expression with the key removed, and one no test evaluated, must not produce one. The values come from a
# real jq run under _jqtrace, as the lint gets them from the repo's test scripts.
import json
import subprocess

ITEMS = {'type': 'object', 'properties': {'items': {'type': 'array', 'items': {'type': 'object', 'properties': {
    'label': {'type': 'string'}, 'value': {'type': 'string'}}}}}}
ITEMS_LATER = {'type': 'object', 'properties': {'items': {'type': 'array', 'items': {'type': 'object', 'properties': {
    'label': {'type': 'string'}, 'value': {'type': 'string'}, 'foldAfter': {'type': 'integer'}}}}}}
EXPR_SCHEMAS = {v: {'Descriptions': {'v1beta1': {'type': 'object', 'properties': {
    'widgetData': items, 'widgetDataTemplate': {'type': 'array'}}}}} for v, items in (('1.8.136', ITEMS), ('1.8.140', ITEMS_LATER))}


def desc(expression):
    return {'apiVersion': f'{lint.WIDGET_GROUP}/v1beta1', 'kind': 'Descriptions', 'metadata': {'name': 'd'},
            'spec': {'widgetData': {'items': []},
                     'widgetDataTemplate': [{'forPath': 'items', 'expression': '${ ' + expression + ' }'}]}}


def traced(expression, body):
    """{(chart, expression text): values} from running `body` (a test script) under _jqtrace, the lint's own way."""
    tmp = tempfile.mkdtemp()
    script = os.path.join(tmp, 'test-planted.py')
    open(script, 'w').write('import json, subprocess\n' + body)
    text = lint._jqtrace.normalise(expression)
    records, notes = lint.trace_tests([text], scripts=[script])
    assert not notes, notes
    return lint.place(records, {text: {'c'}})[0]


def expr_findings(expression, resolved, shared=(), floors=(('c', '1.8.136'),)):
    tmp = tempfile.mkdtemp()
    for chart, floor in floors:
        os.makedirs(os.path.join(tmp, 'helm', chart))
        open(os.path.join(tmp, 'helm', chart, 'Chart.yaml'), 'w').write(
            f'apiVersion: v2\nname: {chart}\nversion: 1.0.0\nannotations:\n  {lint.FLOOR_KEY}: ">= {floor}"\n')
    old, lint.REPO = lint.REPO, tmp
    stats = {}
    try:
        found = lint.floor_findings({chart: [desc(expression)] for chart, _ in floors},
                                    lambda v: (EXPR_SCHEMAS[v], None), resolved, stats, shared)[0]
    finally:
        lint.REPO = old
    return found, stats


RUN = ('p = subprocess.run(["jq", "-c", PROGRAM], input="{}", capture_output=True, text=True)\n')
PLANTED = '[ { label: "a", value: "b", foldAfter: 5 } ]'
CLEAN = '[ { label: "a", value: "b" } ]'
expr_bad = 0
for label, expression, record, want_finding, want_eval in [
        ('planted undeclared key foldAfter: refused', PLANTED, True, "'[0].foldAfter'", 1),
        ('same expression without the key: passes', CLEAN, True, None, 1),
        ('planted key but no test evaluates it: counted, not failed', PLANTED, False, None, 0)]:
    body = f'PROGRAM = {lint._jqtrace.normalise(expression)!r}\n'
    resolved = traced(expression, body + RUN) if record else {}
    found, stats = expr_findings(expression, resolved)
    ok = (not found) if want_finding is None else (len(found) == 1 and want_finding in found[0]
                                                   and 'forPath \'items\'' in found[0] and 'Descriptions/d' in found[0])
    if not ok or stats.get('evaluated', 0) != want_eval or stats.get('not_evaluated', 0) != 1 - want_eval:
        expr_bad += 1
        print(f'FAIL {label}: findings = {found!r}, stats = {stats!r}')
# A jq call that prints RAW text (-r) is not JSON: the tracer must neither crash the test nor record it; a -c call beside it still records.
RAWBODY = ('PROGRAM = "\\"app.x.y\\""\n'
           'p = subprocess.run(["jq", "-r", PROGRAM], input="{}", capture_output=True, text=True, check=True)\n'
           'assert p.stdout.strip() == "app.x.y"\n'
           'q = subprocess.run(["jq", "-cr", PROGRAM], input="{}", capture_output=True, text=True, check=True)\n'
           'r = subprocess.run(["jq", "-c", PROGRAM], input="{}", capture_output=True, text=True, check=True)\n')
tmp = tempfile.mkdtemp()
script = os.path.join(tmp, 'test-planted.py')
open(script, 'w').write('import json, subprocess\n' + RAWBODY)
recs, notes = lint.trace_tests(['"app.x.y"'], scripts=[script])
if notes or [r['value'] for r in recs] != ['app.x.y']:
    expr_bad += 1
    print(f'FAIL raw-output jq calls under the tracer: problems = {notes!r}, records = {recs!r}')
# CONTROL: the tracer without the raw-output guard (a copy with that condition removed) crashes that very test, as it did to test-composition-values.py
unguarded = os.path.join(tmp, '_jqtrace.py')
text = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '_jqtrace.py'), encoding='utf-8').read()
open(unguarded, 'w', encoding='utf-8').write(text.replace('\n                and not raw_output(args)):', '):'))
open(os.path.join(tmp, 'wanted.json'), 'w').write('["\\"app.x.y\\""]')
ctl = subprocess.run([sys.executable, unguarded, os.path.join(tmp, 'wanted.json'), os.path.join(tmp, 'o.jsonl'), script], capture_output=True, text=True)
if text == open(unguarded, encoding='utf-8').read() or ctl.returncode == 0 or 'JSONDecodeError' not in ctl.stderr:
    expr_bad += 1
    print(f'FAIL CONTROL: without the guard the raw call should crash the test: rc={ctl.returncode} {ctl.stderr[-200:]!r}')
# A test that exits non-zero under the tracer is a problem the lint fails on, with its name and exit code;
# a clean one is not. Values recorded before the failure still count.
for label, body, want in [('a test that exits 3', RUN.replace('p = ', 'p = ') + 'sys.exit(3)\n', 'test-planted.py exited 3'),
                          ('a test that crashes', 'raise RuntimeError("boom")\n', 'test-planted.py exited 1'),
                          ('a clean test', 'pass\n', None)]:
    tmp = tempfile.mkdtemp()
    script = os.path.join(tmp, 'test-planted.py')
    open(script, 'w').write('import json, subprocess, sys\nPROGRAM = "1"\n' + body)
    _, notes = lint.trace_tests([], scripts=[script])
    if (want is None and notes) or (want is not None and not (len(notes) == 1 and want in notes[0])):
        expr_bad += 1
        print(f'FAIL {label}: problems = {notes!r}')
# The SAME expression text in two charts over different data: the value a test of one chart produced says nothing
# about the other. Each test script really renders its chart (from a copy, as the repo's tests do) and runs jq.
SHARED = '.facts // []'


def chart_dir(name):
    d = os.path.join(tempfile.mkdtemp(), 'copy')
    os.makedirs(os.path.join(d, 'templates'))
    open(os.path.join(d, 'Chart.yaml'), 'w').write(f'apiVersion: v2\nname: {name}\nversion: 1.0.0\n')
    return d


def shared_records(renders, fact):
    """What a test that renders the charts `renders`, then evaluates SHARED over `fact`, leaves behind."""
    script = os.path.join(tempfile.mkdtemp(), 'test-planted.py')
    open(script, 'w').write('import json, subprocess\n'
                            + ''.join(f'subprocess.run(["helm", "template", "x", {chart_dir(c)!r}], capture_output=True, check=True)\n' for c in renders)
                            + f'subprocess.run(["jq", "-c", {SHARED!r}], input={json.dumps({"facts": [fact]})!r}, capture_output=True, text=True, check=True)\n')
    records, notes = lint.trace_tests([SHARED], scripts=[script])
    assert not notes, notes
    return records


GOOD, EXTRA = {'label': 'a', 'value': 'b'}, {'label': 'a', 'value': 'b', 'foldAfter': 5}
OWNERS = lint.expression_owners({'c': [desc(SHARED)], 'other': [desc(SHARED)]})
SAME, LATER = (('c', '1.8.136'), ('other', '1.8.136')), (('c', '1.8.136'), ('other', '1.8.140'))
for label, records, owners, floors, want_charts, want_unplaced, want_undecided in [
        ('each chart rendered by its own test, only the later one\'s value has the new key: no finding',
         shared_records(['c'], GOOD) + shared_records(['other'], EXTRA), OWNERS, LATER, [], 0, 0),
        ('this chart\'s own value carries the undeclared key: refused for it, whatever the other admits',
         shared_records(['c'], EXTRA) + shared_records(['other'], GOOD), OWNERS, LATER, ['c'], 0, 0),
        ('a test that renders both, a value neither admits: refused for both',
         shared_records(['other', 'c'], EXTRA), OWNERS, SAME, ['c', 'other'], 0, 0),
        ('a test that renders both, a value only the later one admits: no finding, counted',
         shared_records(['other', 'c'], EXTRA), OWNERS, LATER, [], 0, 1),
        ('a test that renders both, a value both admit: no finding, nothing to count',
         shared_records(['other', 'c'], GOOD), OWNERS, LATER, [], 0, 0),
        ('a shared text from a test that rendered neither: unplaced, no finding', shared_records([], EXTRA), OWNERS, SAME, [], 1, 0),
        ('a text one chart carries needs no render: refused', shared_records([], EXTRA), {SHARED: {'c'}}, SAME[:1], ['c'], 0, 0)]:
    resolved, shared, unplaced = lint.place(records, owners)
    found, stats = expr_findings(SHARED, resolved, shared, floors)
    if sorted(f.split(':', 1)[0] for f in found) != want_charts or unplaced != want_unplaced or stats.get('undecided', 0) != want_undecided:
        expr_bad += 1
        print(f'FAIL {label}: findings = {found!r}, unplaced = {unplaced}, stats = {stats!r}')
bad += expr_bad
print(f'lint-pinned-crds expressions: 13 cases, {expr_bad} failure(s)')

# the real registry: a version that was never published must not pull (helm + network)
real, why = lint.try_unpack('1.8.999')
if real is not None:
    bad += 1
    print('FAIL try_unpack(1.8.999) pulled something')
got = run_floor('>= 1.8.999', USES, lint._load_schemas)
if not any('not a released, pullable' in g for g in got):
    bad += 1
    print(f'FAIL real registry, 1.8.999: findings = {got!r}')

print(f'lint-pinned-crds floors: {len(FLOOR_CASES) + 8} cases, {bad} failure(s) in total')
sys.exit(1 if bad else 0)
