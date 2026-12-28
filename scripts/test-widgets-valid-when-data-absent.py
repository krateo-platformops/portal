#!/usr/bin/env python3
"""A widget's template emits a value its CRD admits even when the answer it reads has nothing in the field.

WHY. snowplow checks every widget it resolves against its CRD, and `null` or an empty string where the CRD wants an object or at
least one character refuses the whole widget. A sweep of every widget as three callers found these: they are not drawn in that state
(the parent shows them only when the data is there), so a person did not see them, but a state added later would. The expression now
says what it means when the data is absent: `{}` for a payload, `""` and `{}` for a key and its params, a string for a value.

WHAT THIS PINS, each over the chart's OWN expression with an answer that has none of the field:
  - the four onboarding buttons' `actions.rest[0].payload` (contract off, opt in, re-test, sandbox run) is an object;
  - the Validate summary's items[].value are all strings;
  - the retire form's typedConfirmation.text has at least one character;
  - the SLO maintenance paragraphs' textKey is a string and textParams an object;
  - the operator Delete's confirmation, when the page has no installed operator, still carries title, message and okLabel (the CRD
    requires them);
  - the alert create form's CRD step does not stop the answer when the Alert type is not installed (continueOnError with an errorKey).
WHAT THIS CANNOT TEST: that a person sees the same words; these widgets are not drawn in these states.
Usage: test-widgets-valid-when-data-absent.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: got {got!r}, want {want!r}')


def chart_of(name):
    return tbi.Chart(tbi.render(os.path.join(REPO, 'helm', name)))


def out(chart, kind, name, path, data):
    return tbi.jq(chart.expression(kind, name, path), data)


onb = chart_of('blueprint-onboarding-page')
for btn in ('blueprint-contract-off', 'blueprint-contract-optin', 'blueprint-contract-rerun', 'blueprint-sandbox-run'):
    got = out(onb, 'Button', btn, 'actions.rest[0].payload', {'contract': None, 'sandbox': None, 'name': 'x'})
    check(f'{btn}: payload with no record is an object', type(got).__name__, 'dict')
rec = out(onb, 'Descriptions', 'blueprint-validate-recorded', 'items', {'validation': {'recorded': {}}})
check('validate summary: every value is a string', sorted({type(i['value']).__name__ for i in rec}), ['str'])
rec = out(onb, 'Descriptions', 'blueprint-validate-recorded', 'items', {})
check('validate summary with nothing: every value is a string', sorted({type(i['value']).__name__ for i in rec}), ['str'])

cl = chart_of('clusters-page')
tc = out(cl, 'Form', 'cluster-detail-retire-form', 'typedConfirmation', {'name': ''})
check('retire form with no name: the typed text has a character', len(tc['text']) >= 1, True)
tc = out(cl, 'Form', 'cluster-detail-retire-form', 'typedConfirmation', {'name': 'prod'})
check('retire form with a name: it is the name', tc['text'], 'prod')

obs = chart_of('observability-page')
for name, key in (('obs-slo-maintenance-avail', 'avail'), ('obs-slo-maintenance-burn', 'burn'), ('obs-slo-maintenance-not-applied', 'notApplied')):
    for data in ({}, {'maintenance': {key: None}}):
        tk = out(obs, 'Paragraph', name, 'textKey', data)
        tp = out(obs, 'Paragraph', name, 'textParams', data)
        check(f'{name}: textKey is a string with no note', type(tk).__name__, 'str')
        check(f'{name}: textParams is an object with no note', type(tp).__name__, 'dict')
    note = {'maintenance': {key: {'text': 't', 'textKey': 'k', 'textParams': {'minutes': 3}}}}
    check(f'{name}: a note is passed through', (out(obs, 'Paragraph', name, 'textKey', note), out(obs, 'Paragraph', name, 'textParams', note)), ('k', {'minutes': 3}))

mp = chart_of('marketplace-page')
filt = mp.get('RESTAction', 'marketplace-detail')['spec']['filter']
m = re.search(r'opDeleteConfirmation: \(if \(\$isOp \| not\) or \(\$inst == null\) then (\{[^}]*\}) else', filt)
check('operator Delete confirmation when there is no operator is written out', bool(m), True)
if m:
    for required in ('title', 'message', 'okLabel'):
        check(f'operator Delete confirmation with no operator has {required}', required in m.group(1), True)

al = chart_of('alerts-page')
step = [s for s in al.get('RESTAction', 'alert-formdef')['spec']['api'] if s['name'] == 'crd'][0]
check('alert create: a missing Alert type does not stop the whole answer', (step.get('continueOnError'), step.get('errorKey')), (True, 'crdError'))

# The same caller who may load the widgets but may NOT read the Alert CRD (a 403: no `crd`, a `crdError`), or a cluster without it (a 404), or an error
# text where the CRD should be: the answer must still carry every field the form reads (snowplow refuses a widget with a null one), say why there is no form
# and lock Save. A CRD that came leaves the form as it was.
alert_filter = al.get('RESTAction', 'alert-formdef')['spec']['filter']
afc = al.get('Form', 'alert-create')
for label, data in (('403 on the CRD', {'username': 'u', 'crdError': {'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}}),
                    ('404 on the CRD', {'username': 'u', 'crdError': [{'code': 404, 'reason': 'NotFound', 'message': 'not found'}]}),
                    ('nothing at all', {'username': 'u'}),
                    ('an error text for the CRD', {'username': 'u', 'crd': 'forbidden', 'crdError': 'forbidden'})):
    try:
        got = tbi.jq(alert_filter, data)
    except Exception as exc:  # noqa: BLE001 - a jq error is the finding
        failures.append(f'alert create, {label}: the filter fails: {str(exc)[:120]}')
        continue
    schema = got.get('stringSchema') if isinstance(got, dict) else None
    check(f'alert create, {label}: a schema string and initial values, none null', (type(schema).__name__, type(got.get('initialValues')).__name__ if isinstance(got, dict) else None), ('str', 'dict'))
    if isinstance(schema, str):
        import json as _json
        parsed = _json.loads(schema)
        check(f'alert create, {label}: a form with no fields that says why', (parsed.get('properties'), bool(parsed.get('title'))), ({}, True))
    check(f'alert create, {label}: schemaMissing is true', got.get('schemaMissing'), True)
    for path in ('submitDisabled', 'disabled'):
        check(f'alert create, {label}: {path} is true', tbi.jq(afc and al.expression('Form', 'alert-create', path), got), True)
ok = tbi.jq(alert_filter, {'username': 'u', 'namespaces': ['a'], 'crd': {'spec': {'versions': [{'name': 'v1alpha1', 'schema': {'openAPIV3Schema': {'properties': {'spec': {'properties': {'threshold': {'type': 'number'}}}}}}}]}}})
check('alert create, with the CRD: schemaMissing is false and Save is on', (ok['schemaMissing'], tbi.jq(al.expression('Form', 'alert-create', 'submitDisabled'), ok)), (False, False))

# The error-budget lines when no availability row was read (empty tables).
for name in ('obs-slo-avail-api-budget', 'obs-slo-avail-ui-budget'):
    for data in ({}, {'availability': []}):
        check(f'{name}: textKey is a string with no row', type(out(obs, 'Paragraph', name, 'textKey', data)).__name__, 'str')
        check(f'{name}: textParams is an object with no row', type(out(obs, 'Paragraph', name, 'textParams', data)).__name__, 'dict')

# The Operator's Delete with nothing read: a whole confirmation (snowplow counts an empty word as missing), and the button locked.
mkt = chart_of('marketplace-page')
for data in ({}, {'opDeleteConfirmation': {'title': '', 'message': '', 'okLabel': ''}, 'opGvr': {}}):
    c = out(mkt, 'Button', 'marketplace-operator-delete', 'actions.rest[0].confirmation', data)
    check('operator delete with no operator: title, message and okLabel have words', [bool(c.get(k)) for k in ('title', 'message', 'okLabel')], [True, True, True])
    check('operator delete with no operator: the button is locked', out(mkt, 'Button', 'marketplace-operator-delete', 'disabled', data), True)

# The share drawer of a composition that was not read: the form keeps a whole readFirst, sends nothing, and cannot be submitted.
com = chart_of('compositions-page')
got = tbi.resolve(com, 'composition-share', {}, {})
check('share with no composition: readFirst is an object with its reads', (type(got['readFirst']).__name__, len((got['readFirst'] or {}).get('reads') or []) > 0), ('dict', True))
check('share with no composition: nothing to write', got['ops'], [])
check('share with no composition: Share is off', out(com, 'Form', 'composition-share', 'submitDisabled', got), True)

for f in failures:
    print('FAIL', f)
print(f'test-widgets-valid-when-data-absent: {len(failures)} failure(s)')
sys.exit(1 if failures else 0)
