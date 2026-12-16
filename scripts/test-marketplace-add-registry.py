#!/usr/bin/env python3
"""test-marketplace-add-registry — the Marketplace header's "Add new registry" (primary), drawn only for someone who may create registries.

  1. The access stage asks for create on marketplaceregistries (marketplace.krateo.io) in the release namespace, as the caller;
  2. only an explicit true draws the button: false, an empty or odd answer and a stage that failed all draw nothing (the page keeps
     Ask Agentiko alone), so nobody meets a button that ends in a refusal;
  3. the button is primary and opens the Add registry form in Settings; the header holds the slot beside Ask Agentiko, and there is ONE
     primary on the page.

Run: python3 scripts/test-marketplace-add-registry.py [--crds <frontend-crds templates dir>] [rendered.yaml]
"""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tbi = _load('tbi', 'test-builder-install.py')
expect = tbi.expect
CHART = None
RA = 'marketplace-registry-access'


def check_access_stage():
    f = []
    ra = CHART.get('RESTAction', RA)
    stages = [st for st in ra['spec']['api'] if 'access' in st]
    expect(f, 'one access stage: create marketplaceregistries, in the release namespace', [st['access'] for st in stages],
           [{'verb': 'create', 'group': 'marketplace.krateo.io', 'resource': 'marketplaceregistries', 'namespace': stages[0]['access']['namespace']}])
    expect(f, 'it carries no path (the caller\'s own RBAC is asked, nothing is read) and a failure does not fail the RESTAction',
           ('path' in stages[0], stages[0].get('continueOnError')), (False, True))
    return f


def check_only_an_explicit_true_draws_the_button():
    f = []
    answers = {'allowed': {'mayAdd': [{'allowed': True}]}, 'denied': {'mayAdd': [{'allowed': False}]}, 'empty': {'mayAdd': []},
               'failed': {'mayAddError': {'code': 500}}, 'odd': {'mayAdd': 'yes'}, 'string true': {'mayAdd': [{'allowed': 'true'}]}, 'none': {}}
    got = {}
    for label, data in answers.items():
        out = tbi.resolve(CHART, RA, data, {})
        slot = tbi.resolved_widget(CHART, 'Flex', 'marketplace-add-registry-slot', out, {}, f'add slot ({label})')['spec']['widgetData']
        got[label] = [i['resourceRefId'] for i in slot['items']]
    expect(f, 'allowed draws the button, every other answer nothing', got,
           {k: (['marketplace-add-registry'] if k == 'allowed' else []) for k in answers})
    return f


def check_button_and_header():
    f = []
    b = CHART.get('Button', 'marketplace-add-registry')['spec']['widgetData']
    expect(f, 'the button is primary, labelled Add new registry, and opens the Add registry form', (b['type'], b['label'], b['labelKey'], b['actions']['navigate'][0]['path']),
           ('primary', 'Add new registry', 'app.marketplace.action.add-registry', '/settings/marketplace/registries/new'))
    hd = CHART.get('PageHeader', 'marketplace-page-header')['spec']['widgetData']
    expect(f, 'the header holds Ask Agentiko and the slot', [i['resourceRefId'] for i in hd['items']], ['marketplace-ask-agentiko', 'marketplace-add-registry-slot'])
    expect(f, 'the header may hold flexes', 'flexes' in hd['allowedResources'], True)
    ask = CHART.get('Button', 'marketplace-ask-agentiko')['spec']['widgetData']
    expect(f, 'ONE primary on the page: Ask Agentiko is not one', ask.get('type') == 'primary', False)
    return f


CHECKS = [check_access_stage, check_only_an_explicit_true_draws_the_button, check_button_and_header]


def main():
    global CHART
    args = sys.argv[1:]
    crds_dir = None
    if '--crds' in args:
        i = args.index('--crds')
        crds_dir = args[i + 1]
        del args[i:i + 2]
    CHART = tbi.Chart(tbi.render(args[0]) if args else tbi.render_portal_and_pages())
    failed = 0
    for check in CHECKS:
        try:
            problems = check()
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    total = len(CHECKS)
    if crds_dir:
        total += 1
        problems = tbi.validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} resolved widgets validate against their CRDs')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}{"" if crds_dir else "; resolved widgets NOT validated (no --crds)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
