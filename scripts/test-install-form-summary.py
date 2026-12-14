#!/usr/bin/env python3
"""The Marketplace install form says what installing does, what the chart declares it needs, and says a
refusal in one sentence, over the chart's OWN jq.

WHAT IT PINS (MKT-2):
  - Every install form opens with a summary notice. A blueprint "registers" and creates no cloud resource;
    a controller is "registered" and deploys. Neither states a count of resources: the index carries no
    such list, and core-provider records it only after the install, so the summary says so.
  - The prerequisites are the chart's own krateo.io/requires-<component> annotations, listed as declared
    and said to be NOT checked from here; a `-reason` annotation is shown with its component and is not a
    prerequisite of its own. A chart that declares none says that. A chart with no index entry (a builder
    publish) says nothing about them: no declaration was read, so "none declared" would be a claim.
  - A refusal of either writer is one plain sentence chosen from the response (forbidden, already exists,
    not accepted, anything else), never the server's text.
  - The target-cluster notices are still there, after the intro.

A control feeds the same chart an index without annotations and must not list any prerequisite.
Usage: test-install-form-summary.py. JQ=gojq runs the same on gojq. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)


def entry(name, annotations=None):
    return {'name': name, 'version': '1.0.0', 'urls': [f'https://krateo-blueprints.github.io/charts/blueprints/{name}-1.0.0.tgz'],
            **({'annotations': annotations} if annotations is not None else {})}


def formdef(chart, name, blueprints, crds=None):
    resp = copy.deepcopy(tbi.MERGED)
    resp['catalog'] = tbi.snapshot_catalog(blueprints)
    if crds is not None:
        resp['crds'] = crds
    return tbi.resolve(chart, 'blueprint-install-formdef', resp, {'name': name})


def expect(f, what, got, want):
    if got != want:
        f.append(f'{what}: got {got!r}, want {want!r}')


def check_the_summary_says_what_installing_does(chart):
    f = []
    out = formdef(chart, 'bp', {'bp': [entry('bp', {})]})
    first = out['notices'][0]
    expect(f, 'blueprint summary key', first.get('titleKey'), 'app.marketplace.install.summary-blueprint')
    expect(f, 'blueprint summary tone', first.get('type'), 'info')
    if 'no cloud resource' not in first['title']:
        f.append(f'the blueprint summary does not say it creates no cloud resource: {first["title"]!r}')
    for n in out['notices']:
        if any(ch.isdigit() for ch in n['title']) and 'summary' in n.get('titleKey', ''):
            f.append(f'the summary states a count it cannot know: {n["title"]!r}')
    return f


def check_a_controller_is_registered_not_installed(chart):
    f = []
    resp = copy.deepcopy(tbi.MERGED)
    resp['builderCds']['items'] = resp['builderCds']['items'] + [
        tbi.local_resource('publish-petstore', 'controller', 'compositiondefinition.yaml', '/',
                           tbi.registration_file('petstore', 'oci://ghcr.io/krateo-blueprints/charts/petstore', '0.1.0'))]
    resp['publishes'] = {'items': resp['builderCds']['items']}
    out = tbi.resolve(chart, 'blueprint-install-formdef', resp, {'name': 'petstore'})
    expect(f, 'noun', out['noun'], 'controller')
    expect(f, 'controller summary key', out['notices'][0].get('titleKey'), 'app.marketplace.install.summary-controller')
    for n in out['notices']:
        if 'prerequisite' in n['title']:
            f.append(f'a chart with no index entry says something about prerequisites: {n["title"]!r}')
    return f


def dep(name, chart_label=None, version=None):
    labels = {'app.kubernetes.io/name': name}
    if chart_label: labels['helm.sh/chart'] = chart_label
    if version: labels['app.kubernetes.io/version'] = version
    return {'metadata': {'name': name, 'namespace': 'krateo-system', 'labels': labels}}


def prereq_notice(out):
    return [n for n in out['notices'] if n.get('titleKey') == 'app.marketplace.install.prereq-summary']


def formdef_c(chart, name, blueprints, components=None, crds=None, failed=False):
    resp = copy.deepcopy(tbi.MERGED)
    resp['catalog'] = tbi.snapshot_catalog(blueprints)
    if crds is not None: resp['crds'] = crds
    resp['components'] = 'ERROR' if failed else ([{'items': components}] if components is not None else None)
    if resp['components'] is None: del resp['components']
    return tbi.resolve(chart, 'blueprint-install-formdef', resp, {'name': name})


def check_component_ranges_are_checked_as_the_caller(chart):
    f = []
    ann = {'krateo.io/requires-oasgen-provider': '>= 0.67.0', 'krateo.io/requires-oasgen-provider-reason': 'the generated CRDs need it',
           'krateo.io/requires-keycloak-config-kog': '>= 0.16.0', 'krateo.io/requires-oasgen-provider-crd': '>= 9', 'krateo.io/maturity': 'stable'}
    deps = [dep('oasgen-provider', 'oasgen-provider-0.70.1'), dep('keycloak-config-kog', 'keycloak-config-kog-0.9.0')]
    out = formdef_c(chart, 'bp', {'bp': [entry('bp', ann)]}, deps)
    [n] = prereq_notice(out)
    expect(f, 'counts', n['titleParams'], {'met': 1, 'notmet': 1, 'notfound': 0, 'unreadable': 0, 'declared': 1})
    expect(f, 'warning when one is not met', n['type'], 'warning')
    expect(f, 'lines say what was found', n['description'],
           ['keycloak-config-kog: >= 0.16.0 · not met, found 0.9.0', 'oasgen-provider: >= 0.67.0 · met, found 0.70.1 (the generated CRDs need it)', 'oasgen-provider-crd: >= 9 · declared, not checked'])
    nf = formdef_c(chart, 'bp', {'bp': [entry('bp', {'krateo.io/requires-x': '>= 1'})]}, [])
    expect(f, 'no Deployment -> not found here', prereq_notice(nf)[0]['titleParams']['notfound'], 1)
    bad = formdef_c(chart, 'bp', {'bp': [entry('bp', {'krateo.io/requires-x': '>= 1'})]}, failed=True)
    expect(f, 'a refused list -> could not be read, info not warning', (prereq_notice(bad)[0]['titleParams']['unreadable'], prereq_notice(bad)[0]['type']), (1, 'info'))
    expect(f, 'the install is never blocked', out['schemaSpec']['required'][:2], ['name', 'namespace'])
    return f


def check_no_declaration_is_said_and_not_guessed(chart):
    f = []
    for label, bps in (('annotations present, none required', {'bp': [entry('bp', {'krateo.io/maturity': 'stable'})]}),
                       ('no annotations at all', {'bp': [entry('bp')]})):
        out = formdef(chart, 'bp', bps)
        keys = [n.get('titleKey') for n in out['notices']]
        expect(f, f'notices when {label}', keys, ['app.marketplace.install.summary-blueprint', 'app.marketplace.install.prereq-none'])
    out = formdef(chart, 'bp', {})                      # the name is in no index: nothing was read
    expect(f, 'notices for a name in no index', [n.get('titleKey') for n in out['notices']], ['app.marketplace.install.summary-blueprint'])
    return f


def check_what_a_composition_creates_comes_from_the_annotation(chart):
    f = []
    ann = {'krateo.io/creates': '1 apps/Deployment\n2 core/ConfigMap\n1 core/Service\n'}
    out = formdef(chart, 'bp', {'bp': [entry('bp', ann)]})
    keys = [n.get('titleKey') for n in out['notices']]
    expect(f, 'notices with creates', keys, ['app.marketplace.install.summary-blueprint', 'app.marketplace.install.creates', 'app.marketplace.install.prereq-none'])
    n = out['notices'][1]
    expect(f, 'params', n['titleParams'], {'count': 4, 'kinds': 3})
    expect(f, 'lines', n['description'], ['1 apps/Deployment', '2 core/ConfigMap', '1 core/Service'])
    absent = formdef(chart, 'bp', {'bp': [entry('bp', {})]})
    expect(f, 'absent is unknown, never zero', [x.get('titleKey') for x in absent['notices']], ['app.marketplace.install.summary-blueprint', 'app.marketplace.install.prereq-none'])
    junk = formdef(chart, 'bp', {'bp': [entry('bp', {'krateo.io/creates': 'nothing here'})]})
    expect(f, 'an unreadable value is unknown too', [x.get('titleKey') for x in junk['notices']], ['app.marketplace.install.summary-blueprint', 'app.marketplace.install.prereq-none'])
    return f


def check_required_crds_are_checked_as_the_caller(chart):
    f = []
    est = lambda n, ok: {'metadata': {'name': n}, 'status': {'conditions': [{'type': 'Established', 'status': 'True' if ok else 'False'}]}}
    bp = {'bp': [entry('bp', {'krateo.io/requires-crd': 'a.example.io, b.example.io'})]}
    out = formdef(chart, 'bp', bp, [est('a.example.io', True), est('b.example.io', False)])
    [n] = prereq_notice(out)
    expect(f, 'one notice, a warning when one CRD is missing', (n['type'], n['titleParams'], n['description']),
           ('warning', {'met': 1, 'notmet': 0, 'notfound': 1, 'unreadable': 0, 'declared': 0}, ['CRD a.example.io: found and Established', 'CRD b.example.io: not found here']))
    ok = formdef(chart, 'bp', bp, [est('a.example.io', True), est('b.example.io', True)])
    expect(f, 'all met is info', (prereq_notice(ok)[0]['type'], prereq_notice(ok)[0]['titleParams']['met']), ('info', 2))
    expect(f, 'a declared CRD is not also "none declared"', [x['titleKey'] for x in ok['notices'] if 'prereq-none' in x.get('titleKey', '')], [])
    it = chart.get('RESTAction', 'blueprint-install-formdef')['spec']['api']
    cit = [x for x in it if x['name'] == 'crds'][0]['dependsOn']['iterator']
    cat = {'entries': {'bp': [entry('bp', {'krateo.io/requires-crd': 'a.example.io, Bad Name;x'})]}}
    expect(f, 'iterator keeps valid names', tbi.jq(cit, {'name': 'bp', 'catalog': cat}), [{'crd': 'a.example.io'}])
    return f


def check_a_refusal_is_one_plain_sentence(chart):
    f = []
    form = chart.get('Form', 'blueprint-install')['spec']['widgetData']['actions']['rest']
    cases = [({'code': 403, 'reason': 'Forbidden', 'message': 'SENTINEL compositiondefinitions.core.krateo.io is forbidden: User "x" cannot create'}, 'not allowed'),
             ({'code': 409, 'reason': 'AlreadyExists', 'message': 'SENTINEL already exists'}, 'already exists'),
             ({'code': 422, 'reason': 'Invalid', 'message': 'SENTINEL spec.chart.url: Required value'}, 'did not accept'),
             ({'code': 400, 'reason': 'BadRequest', 'message': 'SENTINEL'}, 'did not accept'),
             ({'code': 500, 'reason': 'InternalError', 'message': 'SENTINEL dial tcp 10.0.0.1:443'}, 'Try again'),
             ({'message': 'SENTINEL'}, 'Try again')]
    for action in form:
        expr = action['errorMessage']
        for response, want in cases:
            got = tbi.jq(expr[2:-1], {'json': {}, 'response': response})
            if want not in got:
                f.append(f'{action["id"]} {response.get("code")}: {got!r} lacks {want!r}')
            if 'SENTINEL' in got:
                f.append(f'{action["id"]} {response.get("code")}: the server text reached the sentence: {got!r}')
    expect(f, 'both writers carry it', sorted(a['id'] for a in form if a.get('errorMessage')), ['submit', 'submit-projected'])
    return f


def check_the_cluster_notices_follow_the_intro(chart):
    f = []
    resp = copy.deepcopy(tbi.MERGED)
    resp['catalog'] = tbi.snapshot_catalog({'bp': [entry('bp', {})]})
    resp['targets'] = {'items': [{'metadata': {'name': 'edge', 'namespace': tbi.NS}, 'status': {}}]}
    out = tbi.resolve(chart, 'blueprint-install-formdef', resp, {'name': 'bp'})
    types = [n['type'] for n in out['notices']]
    if 'warning' not in types:
        f.append(f'the cluster left out is not named any more: {out["notices"]}')
    elif types.index('warning') < 2:
        f.append(f'the cluster notice comes before the intro: {types}')
    return f


CHECKS = [check_the_summary_says_what_installing_does, check_a_controller_is_registered_not_installed,
          check_component_ranges_are_checked_as_the_caller, check_no_declaration_is_said_and_not_guessed,
          check_what_a_composition_creates_comes_from_the_annotation, check_required_crds_are_checked_as_the_caller, check_a_refusal_is_one_plain_sentence, check_the_cluster_notices_follow_the_intro]


def main():
    chart = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'marketplace-page')))
    failed = 0
    for check in CHECKS:
        try:
            problems = check(chart)
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError, ValueError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{len(CHECKS) - failed} of {len(CHECKS)} checks passed ({tbi.JQ})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
