#!/usr/bin/env python3
"""
test-form-hidden-values: a form gives a value to every hidden field that its write reads.

WHAT HAPPENED. The Share window on a composition's page hides `scope`, and every op of its write asks `.json.scope != "kind"`. Its initialValues had no `scope`.
Since frontend 1.8.246 a hidden field that a write reads and that has no value stops the submit ("This action needs a value that isn't here"), so nobody could
share from that window. No test saw it: the values were judged in one place, the writes in another.

THE RULE is the frontend's (ui/src/widgets/Form/rootHidden.ts, 1.8.249), on every Form that every chart in helm/ renders:
  hidden    = the names in `propertiesToHide` that are properties of the form's schema. Only `propertiesToHide` hides a field: `hidden: true` in a Form stands on
              `buttonConfig.secondary` and takes away the Reset button.
  read      = `.json.<name>` in any text of a rest action's `ops` or `payloadToOverride`, without a `//` right behind it.
  missing   = hidden and read, and `initialValues` holds no value for it (absent, null or an empty text). A default in the schema does not count.
Two places where this test is stricter than the frontend: a schema that is only computed at run time is taken to have the property, and a hidden secret field counts too
(the frontend leaves it out of the hidden ones, so it would never reach the write).

WHERE THE WRITE COMES FROM THE SERVER. A widgetDataTemplate entry may write the `ops` from the answer of the form's RESTAction (the Share window does). The text of that
RESTAction is then read as well: the expressions of the ops stand in it.

WHAT CANNOT BE JUDGED HERE is listed by name in RUNTIME with its reason, never passed in silence: a form whose hidden names, or whose value for a hidden field that is read,
exist only at run time. A form that belongs there and is not listed fails, and so does an entry that no longer applies.

initialValues that are an expression are evaluated with jq over an EMPTY answer: a name the expression does not give at all is missing; a name it gives without a value is one
that only the run-time answer fills.

Runs its own controls first. Usage: test-form-hidden-values.py. Needs helm and jq. Exit code = failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
import glob
import importlib.util
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)

# '<chart>/<form>': why it can only be judged at run time.
NONE_HIDDEN = 'its RESTAction always answers `propertiesToHide: []`, so nothing is hidden'
RUNTIME = {
    'alerts-page/alert-edit': NONE_HIDDEN,
    'blueprints-page/blueprint-controller-settings': 'hidden are the profile where the platform serves none, and scale to zero for a blueprint that names a target; the write takes both from the definition that was read (`$o`) and names no field of `.json`',
    'blueprints-page/blueprint-create': 'hidden are the fields a blueprint marks "(should be hidden)"; the write names only __composition_name__ and __composition_namespace__, which are fields of the form itself',
    'compositions-page/composition-edit': 'hidden are the fields a blueprint marks "(should be hidden)"; the write sends the whole form (`.json`) and names no field',
    'portal-agents/agent-create': NONE_HIDDEN,
    'portal-agents/agent-edit': NONE_HIDDEN,
    'portal-agents/agents-policy-create': NONE_HIDDEN,
    'settings-page/access-change': 'the binding that was read gives its name and namespace; when it was not read both are empty, Save is off, and an empty name must not be written',
    'settings-page/settings-user-group': 'the page\'s own address gives the username; without one there is no account to change, and the submit is rightly refused',
    'settings-page/settings-user-password': 'the account that was read names its password Secret; when it was not read, or names none, there is nothing to write to, and the submit is rightly refused',
}

WRITE_PATH = re.compile(r'^actions(\.rest(\[\d+\](\.(ops|payloadToOverride)\b.*)?)?)?$')


def strings(node):
    if isinstance(node, str):
        return [node]
    if isinstance(node, dict):
        node = list(node.values())
    return [s for x in node for s in strings(x)] if isinstance(node, list) else []


def reads(name, texts):
    rx = re.compile(r'\.json\.' + re.escape(name) + r'(?![A-Za-z0-9_])(?![\s)]*//)')
    return any(rx.search(t) for t in texts)


def program(expression):
    e = expression.strip()
    return e[2:-1] if e.startswith('${') and e.endswith('}') else None


def on_no_answer(expression):
    """The value of a template expression over an empty answer; None when it cannot be worked out without one."""
    prog = program(expression)
    if prog is None:
        return expression
    out = subprocess.run([tbi.JQ, '-c', prog], input='{}', capture_output=True, text=True, check=False)
    lines = out.stdout.splitlines()
    return json.loads(lines[0]) if out.returncode == 0 and len(lines) == 1 else None


def properties(data, template):
    """The schema's property names, or None when the schema is only known at run time."""
    if any(p in ('schema', 'stringSchema') or p.startswith('schema.') for p in template):
        return None
    schema = data.get('schema')
    if schema is None and data.get('stringSchema'):
        schema = json.loads(data['stringSchema'])
    return set(((schema or {}).get('properties') or {}))


def judge(form, restactions):
    """(missing, runtime): the hidden fields read with no value, and why the form cannot be judged from the chart alone."""
    spec = form.get('spec') or {}
    data = spec.get('widgetData') or {}
    template = {e['forPath']: e['expression'] for e in (spec.get('widgetDataTemplate') or [])}
    missing, runtime = [], []
    if any(p.startswith('propertiesToHide') for p in template):
        runtime.append('which fields are hidden')
    texts = []
    for action in ((data.get('actions') or {}).get('rest') or []):
        texts += strings([action.get('ops'), action.get('payloadToOverride')])
    computed = [e for p, e in template.items() if WRITE_PATH.match(p)]
    if computed:
        texts += computed
        ref = spec.get('apiRef') or {}
        source = restactions.get(ref.get('name'))
        if source is None:
            runtime.append('what it writes (its RESTAction is not in the charts)')
        else:
            texts += strings(source.get('spec'))
    known = properties(data, template)
    values = copy.deepcopy(data.get('initialValues') or {})
    unreadable = False
    if 'initialValues' in template:
        values = on_no_answer(template['initialValues'])
        unreadable = not isinstance(values, dict)
    for name in data.get('propertiesToHide') or []:
        if (known is not None and name not in known) or not reads(name, texts):
            continue
        if f'initialValues.{name}' in template:
            value = on_no_answer(template[f'initialValues.{name}'])
        elif unreadable:
            value = None
        elif name not in values:
            missing.append(name)
            continue
        else:
            value = values[name]
        if value is None or value == '':
            # A fixed empty value is missing for ever; one that an expression gives is filled by the answer.
            if 'initialValues' in template or f'initialValues.{name}' in template:
                runtime.append(f'the value of {name}')
            else:
                missing.append(name)
    return missing, runtime


def check(charts, listed):
    """charts: {chart: docs}. Returns (failures, counts)."""
    failures, seen, looked, hiding = [], set(), 0, 0
    restactions = {(d.get('metadata') or {}).get('name'): d for docs in charts.values() for d in docs if d.get('kind') == 'RESTAction'}
    for chart, docs in charts.items():
        for form in (d for d in docs if d.get('kind') == 'Form'):
            looked += 1
            key = f"{chart}/{form['metadata']['name']}"
            missing, runtime = judge(form, restactions)
            hiding += 1 if (form['spec'].get('widgetData') or {}).get('propertiesToHide') or runtime else 0
            for name in missing:
                failures.append(f'{key}: `{name}` is hidden and its write reads .json.{name}, but initialValues gives it no value: the submit is refused')
            if runtime:
                seen.add(key)
                if key not in listed:
                    failures.append(f'{key}: only known at run time: {", ".join(runtime)}. Look at it by hand and list it in RUNTIME with the reason')
                else:
                    print(f'  by hand: {key}: {", ".join(runtime)} ({listed[key]})')
    failures += [f'{key} is in RUNTIME but can be judged from the chart now, or is gone: remove it' for key in listed if key not in seen]
    return failures, (looked, hiding)


def controls():
    def form(values='{ scope: "chosen" }', text='${ .json.scope != "kind" }', **data):
        base = {'schema': {'properties': {'scope': {}, 'who': {}}}, 'propertiesToHide': ['scope'], 'actions': {'rest': [{'ops': [{'when': text}]}]}}
        base.update(data)
        tpl = [] if values is None else [{'forPath': 'initialValues', 'expression': '${ ' + values + ' }'}]
        return {'kind': 'Form', 'metadata': {'name': 'f'}, 'spec': {'widgetData': base, 'widgetDataTemplate': tpl}}

    def served(filter_text):
        f = form(values='{ who: "" }', text='${ false }')
        f['spec']['apiRef'] = {'name': 'ra'}
        f['spec']['widgetDataTemplate'].append({'forPath': 'actions.rest[0].ops', 'expression': '${ .ops }'})
        return [f, {'kind': 'RESTAction', 'metadata': {'name': 'ra'}, 'spec': {'filter': filter_text}}]

    cases = [
        ('a value is there', [form()], {}, 0),
        ('no value at all', [form(values=None)], {}, 1),
        ('the expression gives other names only', [form(values='{ who: "" }')], {}, 1),
        ('a fixed empty text is no value', [form(values=None, initialValues={'scope': ''})], {}, 1),
        ('a fixed value', [form(values=None, initialValues={'scope': 'chosen'})], {}, 0),
        ('false is a value', [form(values=None, initialValues={'scope': False})], {}, 0),
        ('a schema default is no value', [form(values=None, schema={'properties': {'scope': {'default': 'chosen'}}})], {}, 1),
        ('read with a fallback', [form(values=None, text='${ (.json.scope // "chosen") }')], {}, 0),
        ('another field whose name begins the same', [form(values=None, text='${ .json.scopeName }')], {}, 0),
        ('hidden but not in the schema', [form(values=None, schema={'properties': {'who': {}}})], {}, 0),
        ('payloadToOverride is a write too', [form(values=None, actions={'rest': [{'payloadToOverride': [{'name': 'a', 'value': '${ .json.scope }'}]}]})], {}, 1),
        ('the Reset button taken away hides no field', [form(values=None, propertiesToHide=[], buttonConfig={'secondary': {'hidden': True}})], {}, 0),
        ('the write comes from the RESTAction and reads it', served('{ops: [{when: "${ .json.scope != \\"kind\\" }"}]}'), {}, 1),
        ('the write comes from the RESTAction and does not read it', served('{ops: []}'), {}, 0),
        ('a value of the answer, not listed', [form(values='{ scope: .scope }')], {}, 1),
        ('a value of the answer, listed', [form(values='{ scope: .scope }')], {'c/f': 'looked at'}, 0),
        ('a listed form that no longer needs it', [form()], {'c/f': 'looked at'}, 1),
    ]
    bad = []
    for what, docs, listed, want in cases:
        got, _ = check({'c': docs}, listed)
        if len(got) != want:
            bad.append(f'control "{what}": {len(got)} finding(s), want {want}: {got}')
    return bad


def main():
    failures = controls()
    charts = {}
    for path in sorted(glob.glob(os.path.join(REPO, 'helm', '*', 'Chart.yaml'))):
        directory = os.path.dirname(path)
        name = os.path.basename(directory)
        if not any(re.search(r'(?m)^\s*kind: Form\b', open(t, encoding='utf-8').read()) for t in glob.glob(os.path.join(directory, 'templates', '**', '*'), recursive=True) if os.path.isfile(t)):
            print(f'  no Form in the templates of {name}')
            continue
        charts[name] = tbi.render(directory)
        # A chart that hides fields in its templates and renders no such form was not looked at.
        hides = any('propertiesToHide' in open(t, encoding='utf-8').read() for t in glob.glob(os.path.join(directory, 'templates', 'form.*.yaml')))
        drawn = any('propertiesToHide' in json.dumps(d) for d in charts[name] if d.get('kind') == 'Form')
        if hides and not drawn:
            failures.append(f'{name}: its form templates hide fields, but it renders no such form with its default values, so none was looked at')
    found, (looked, hiding) = check(charts, RUNTIME)
    failures += found
    for f in failures:
        print('FAIL: ' + f)
    print(f'{"FAIL" if failures else "ok"}: {looked} forms in {len(charts)} charts, {hiding} hide a field, {len(RUNTIME)} looked at by hand, {len(failures)} failure(s)')
    return len(failures)


if __name__ == '__main__':
    sys.exit(min(main(), 255))
