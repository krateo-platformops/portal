#!/usr/bin/env python3
"""The Alerts of /blueprints/onboard, as the page assembles them, are admitted by the Alert CRD at the chart's own floor.

WHAT HAPPENED. alert.blueprint-onboard-failed set `rows` to [{label, value}] objects and alert.blueprint-validate-result to [{label: "Error", value}];
the Alert schema has `rows` as an array of STRINGS (objects go in `rowItems`), so the widget failed to render ("rows[0] must be a string") in a
page the chart's other checks called green: lint-pinned-crds checks the field NAMES a template targets, and the page tests read the evaluated
value without asking the schema whether it is the right TYPE.

WHAT THIS CHECKS. For each Alert of the chart whose forPath expressions are evaluated over the page's own state (a failure, no failure, validation errors, a failed
sandbox run), the widgetData is assembled as the apiserver and the frontend would see it (the authored widgetData with each top-level forPath
replaced by its evaluated value) and validated, as JSON Schema, against the Alert CRD of frontend-crds AT THE CHART'S DECLARED FLOOR
(`krateo.io/requires-frontend-crd`), pulled from the OCI registry like lint-pinned-crds does. A control proves the check can fail: the objects the
chart used to send are refused.
Usage: test-onboarding-alerts-schema.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
import importlib.util
import os
import re
import sys

import jsonschema
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def load(name, fname):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, fname))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


O = load('onboard_t', 'test-blueprint-onboard.py')
S = load('sandbox_t', 'test-blueprint-sandbox.py')
P = load('pinned_crds', 'lint-pinned-crds.py')
A = S.A
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def floor():
    meta = yaml.safe_load(open(os.path.join(REPO, 'helm', 'blueprint-onboarding-page', 'Chart.yaml')).read().replace('CHART_VERSION', '0.0.1'))
    return re.sub(r'^[^0-9]*', '', meta['annotations']['krateo.io/requires-frontend-crd'])


def alert_schema(version):
    sch, why = P._load_schemas(version)
    if sch is None:
        raise SystemExit(f'could not pull frontend-crds {version}: {why}')
    spec = sch['Alert']['v1beta1']
    return spec['properties']['widgetData']


def assembled(name, state):
    """The authored widgetData with each top-level forPath replaced by its value over `state`."""
    doc = A.DOCS[('Alert', name)]
    wd = copy.deepcopy(doc['spec'].get('widgetData') or {})
    for t in doc['spec'].get('widgetDataTemplate', []):
        if '.' in t['forPath'] or '[' in t['forPath']:
            continue
        wd[t['forPath']] = A.jq(A.expr(t['expression']), state)
    return wd


def errors(schema, wd):
    v = jsonschema.Draft7Validator(schema)
    return sorted(f"{'.'.join(str(p) for p in e.absolute_path)}: {e.message[:90]}" for e in v.iter_errors(wd))


def main():
    version = floor()
    schema = alert_schema(version)
    # the page's own states
    failed = O.state({'url': O.URL, 'version': '9'}, resolve={'error': 'x509: certificate signed by unknown authority'})
    nofail = O.state({})
    verr = A.jq(O.RA['spec']['filter'], {'name': 'blueprint-a', 'step': 'validate', 'username': 'admin-a', 'record': O.record(),
                                         'validate': {'error': "chart values don't meet the specifications of the schema\n- at '/replicas': got 0, want >= 1\n- at '/message': missing property"}})
    sfail = S.sstate(req=S.request(), jb=S.job(started=True, active=0), rollout=S.result('Failed', reason='install:not-ready:deployment/web'))
    cases = [('blueprint-onboard-failed', 'a failed resolve', failed), ('blueprint-onboard-failed', 'no failure', nofail),
             ('blueprint-validate-result', 'validation errors', verr), ('blueprint-sandbox-failed', 'a failed sandbox run', sfail)]
    # the states say what they should (a fixture that were empty would pass anything)
    check('fixture: the failed resolve carries a detail', bool((failed.get('failure') or {}).get('detail')), True)
    check('fixture: no failure carries none', (nofail.get('failure') or {}).get('detail') or '', '')
    check('fixture: the validation state carries errors', len((verr.get('validation') or {}).get('errors') or []) >= 2, True)
    for name, label, st in cases:
        wd = assembled(name, st)
        check(f'{name}, {label}: widgetData admitted by the Alert CRD of frontend-crds {version}', errors(schema, wd), [])
        check(f'{name}, {label}: rows are strings', all(isinstance(r, str) for r in wd.get('rows', [])), True)
    check('the failed resolve draws its detail verbatim as one row', assembled('blueprint-onboard-failed', failed).get('rows'), ['x509: certificate signed by unknown authority'])
    check('no failure draws no row', assembled('blueprint-onboard-failed', nofail).get('rows'), [])
    check('every validation error is one row, verbatim', assembled('blueprint-validate-result', verr).get('rows'), verr['validation']['errors'])
    # the control: what the chart used to send is refused by the same check
    bad = assembled('blueprint-onboard-failed', failed)
    bad['rows'] = [{'label': 'Details', 'value': 'x'}]
    check('control: rows as {label, value} objects are refused by the schema', bool(errors(schema, bad)), True)
    print(f'frontend-crds {version}; Alert schema; {len(cases)} states checked')
    for f in failures:
        print('FAIL', f)
    print(f'test-onboarding-alerts-schema: {len(failures)} failure(s)')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
