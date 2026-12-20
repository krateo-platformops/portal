#!/usr/bin/env python3
"""The Alert forms and the Alert CRD agree (ALR-3).

The create form is the chart's own schema (alert-formdef's stringSchema, in the order a person answers it), so it can drift from the
Alert CRD; the edit form is the CRD's own schema, so it must keep every field an alert can carry. Against a vendored copy of the
CRD's spec schema (scripts/fixtures/alert-crd-spec.json, alert-provider 0.2.94; refresh it when the CRD changes):
  1. every field of the create form is a field of the CRD with the same type, its choices are the CRD's, and what the payload posts is
     a field of the CRD (the UI-only `__x__` keys are not);
  2. the create form leaves out ratio, labels, groupBy, a value read from rows and a range's upper bound ON PURPOSE, and says so here
     (the edit form carries them);
  3. THE EDIT FORM offers every CRD field (nothing hidden, no layout that drops one), pre-fills the alert's whole spec including those
     five, and saves as a merge-patch of spec, so a field the person does not touch is not removed.
Uses `helm` and `jq`. Exit code = number of failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)
CHART = os.path.join(HERE, '..', 'helm', 'alerts-page')
CRD_SPEC = json.load(open(os.path.join(HERE, 'fixtures', 'alert-crd-spec.json'), encoding='utf-8'))['spec']
CRD = {'spec': {'versions': [{'name': 'v1alpha1', 'schema': {'openAPIV3Schema': {'properties': {'spec': CRD_SPEC}}}}]}}
LEFT_TO_THE_EDIT_FORM = {'ratio', 'labels', 'groupBy', 'value', 'thresholdMax'}
FULL_SPEC = {'displayName': 'Checkout errors', 'source': 'logs', 'where': "ServiceName = 'checkout'", 'metricRef': {'name': 'http_requests'},
             'aggregation': 'sum', 'value': 'toFloat64OrZero(Body)', 'labels': {'code': '500'}, 'ratio': {'labels': {'code': '500'}},
             'interval': '15m', 'threshold': 0.01, 'thresholdType': 'not_between', 'thresholdMax': 0.05, 'description': 'd', 'runbook': 'https://example.test/rb',
             'groupBy': ['k8s.pod.name'], 'severity': 'High', 'consecutiveWindows': 3}


def check_create_form_fields_are_crd_fields():
    f = []
    out = tbi.resolve(CH, 'alert-formdef', {'crd': CRD, 'namespaces': {'items': [{'metadata': {'name': 'a'}}]}}, {})
    schema = json.loads(out['stringSchema'])
    props = CRD_SPEC['properties']
    for k, v in schema['properties'].items():
        if k.startswith('__'):
            continue
        if k not in props:
            f.append(f'{k} is not a field of the Alert CRD')
            continue
        if v.get('type') != props[k].get('type'):
            f.append(f'{k}: type {v.get("type")} in the form, {props[k].get("type")} in the CRD')
        if 'enum' in v and not set(v['enum']) <= set(props[k].get('enum', [])):
            f.append(f'{k}: choices {v["enum"]} are not all in the CRD {props[k].get("enum")}')
    missing = [k for k in props if k not in schema['properties'] and k not in LEFT_TO_THE_EDIT_FORM and k not in ('source', 'metricRef')]
    if missing:
        f.append(f'CRD fields the create form neither offers nor lists as left to the edit form: {missing} (a new CRD field: decide)')
    for k in LEFT_TO_THE_EDIT_FORM:
        if k in schema['properties']:
            f.append(f'{k} is on the create form (it is meant for the edit form)')
    for k in CRD_SPEC['required']:
        if k not in schema['properties']:
            f.append(f'the CRD requires {k} and the create form does not offer it')
    form = tbi.resolved_widget(CH, 'Form', 'alert-create', out, {}, 'create')['spec']['widgetData']
    payload = next(o['value'] for o in form['actions']['rest'][0]['payloadToOverride'] if o['name'] == 'spec')
    posted = set()
    for watch, extra in (('logs', {'where': 'x'}), ('metric', {'__metric_name__': 'm'})):
        posted |= set(tbi.jq(payload.strip()[2:-1] if payload.strip().startswith('${') else payload, {'json': dict({'__alert_name__': 'n', '__alert_namespace__': 'ns', '__watch__': watch, 'aggregation': 'avg', 'threshold': 1}, **extra)}))
    stray = posted - set(props)
    if stray:
        f.append(f'the payload posts fields the CRD does not have: {sorted(stray)}')
    return f


def check_edit_form_keeps_every_field():
    f = []
    out = tbi.resolve(CH, 'alert-editdef', {'crd': CRD, 'alert': {'metadata': {'name': 'a', 'namespace': 'ns'}, 'spec': FULL_SPEC}, 'mayUpdate': {'status': {'allowed': True}}}, {'name': 'a', 'namespace': 'ns'})
    wd = tbi.resolved_widget(CH, 'Form', 'alert-edit', out, {'name': 'a', 'namespace': 'ns'}, 'edit')['spec']['widgetData']
    offered = set(wd['schema']['properties'])
    if offered != set(CRD_SPEC['properties']):
        f.append(f'the edit form offers {sorted(offered)}, the CRD has {sorted(CRD_SPEC["properties"])}')
    for k in LEFT_TO_THE_EDIT_FORM:
        if k not in offered:
            f.append(f'the edit form does not offer {k}')
    if wd.get('propertiesToHide'):
        f.append(f'the edit form hides {wd["propertiesToHide"]}')
    if wd['initialValues'] != FULL_SPEC:
        f.append(f'the edit form does not pre-fill the whole spec: {wd["initialValues"]}')
    laid = {x for r in wd.get('fieldLayout', []) for x in r['fields']}
    if not laid <= offered:
        f.append(f'the layout names fields the form does not have: {sorted(laid - offered)}')
    act = wd['actions']['rest'][0]
    if (act.get('headers') or [])[:1] != ['Content-Type: application/merge-patch+json'] or [o['name'] for o in act['payloadToOverride']] != ['spec']:
        f.append(f'the edit is not a merge-patch of spec: {act}')
    # A CRD that could not be read: no form, and a reason (never an empty form that would save an empty spec).
    bad = tbi.resolve(CH, 'alert-editdef', {'crd': 'ERROR', 'alert': {'metadata': {'name': 'a'}, 'spec': FULL_SPEC}}, {'name': 'a'})
    if 'properties' in bad['schemaSpec'] or not bad['schemaSpec'].get('title'):
        f.append(f'an unreadable CRD: {bad["schemaSpec"]}')
    return f


CHECKS = [check_create_form_fields_are_crd_fields, check_edit_form_keeps_every_field]


def main():
    global CH
    CH = tbi.Chart(tbi.render(CHART))
    failed = 0
    for check in CHECKS:
        try:
            problems = check()
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{len(CHECKS) - failed} of {len(CHECKS)} checks passed')
    return failed


if __name__ == '__main__':
    sys.exit(main())
