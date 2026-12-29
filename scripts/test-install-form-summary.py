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


def merged():
    """The answers of a platform that serves no composition kind yet: its discovery is readable, so Install is free and these
    tests read the summary. Kinds already taken, and a discovery that cannot be read, are test-marketplace-registries' cases."""
    return {**copy.deepcopy(tbi.MERGED), 'servedGroups': {'groups': []}, 'servedKinds': []}


def formdef(chart, name, blueprints, crds=None):
    resp = merged()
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
    resp = merged()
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
    resp = merged()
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
    pr = out['prereq']
    expect(f, 'the worst state is the sentence, counted: one is not met', (pr['state'], pr['count'], pr['tone']), ('notmet', 1, 'warning'))
    expect(f, 'a row per requirement: what it needs, then its state with the version found',
           [(r['name'], r['state'], r['found'], r['tone']) for r in pr['rows']],
           [('keycloak-config-kog >= 0.16.0', 'notmet', '0.9.0', 'orange'), ('oasgen-provider >= 0.67.0', 'met', '0.70.1', 'green'), ('oasgen-provider-crd >= 9', 'declared', '', 'gray')])
    nf = formdef_c(chart, 'bp', {'bp': [entry('bp', {'krateo.io/requires-x': '>= 1'})]}, [])
    expect(f, 'no Deployment -> not found here', (nf['prereq']['state'], nf['prereq']['count']), ('notfound', 1))
    two = formdef_c(chart, 'bp', {'bp': [entry('bp', {'krateo.io/requires-x': '>= 1', 'krateo.io/requires-y': '>= 1'})]}, [])
    expect(f, 'the sentence counts what exists', two['prereq']['count'], 2)
    allmet = formdef_c(chart, 'bp', {'bp': [entry('bp', {'krateo.io/requires-x': '>= 1'})]}, [dep('x', 'x-2.0.0')])
    expect(f, 'everything met is a quiet line', (allmet['prereq']['state'], allmet['prereq']['tone']), ('allmet', 'success'))
    bad = formdef_c(chart, 'bp', {'bp': [entry('bp', {'krateo.io/requires-x': '>= 1'})]}, failed=True)
    b = bad['prereq']
    expect(f, 'a refused list: one sentence, no number, info, with Retry', (b['state'], b['tone'], b['retry']), ('unreadable', 'info', True))
    expect(f, 'a prerequisite not met or not found offers the re-check too (install the missing part, then check again); control: everything met offers none', (pr['retry'], nf['prereq']['retry'], two['prereq']['retry'], allmet['prereq']['retry']), (True, True, True, False))
    expect(f, 'no notice of the form carries the prerequisites any more', [x.get('titleKey') for x in out['notices'] if 'prereq' in x.get('titleKey', '')], [])
    expect(f, 'the install is never blocked', out['schemaSpec']['required'][:2], ['name', 'namespace'])
    return f


def check_no_declaration_is_said_and_not_guessed(chart):
    f = []
    for label, bps in (('annotations present, none required', {'bp': [entry('bp', {'krateo.io/maturity': 'stable'})]}),
                       ('no annotations at all', {'bp': [entry('bp')]})):
        out = formdef(chart, 'bp', bps)
        expect(f, f'a chart that declares none says nothing about prerequisites ({label})', (out['prereq'], [n.get('titleKey') for n in out['notices']]), (None, ['app.marketplace.install.summary-blueprint']))
    out = formdef(chart, 'bp', {})                      # the name is in no index: nothing was read
    # the form has no chart to install (no entry gives no address or version): it says the name is not in the catalog, first; the person types both, and the form requires both (test-catalog-step-unread, section 8)
    expect(f, 'notices for a name in no index', ([n.get('titleKey') for n in out['notices']], out['prereq'], out['submitDisabled']), (['app.marketplace.detail.not-in-catalog', 'app.marketplace.install.summary-blueprint'], None, False))
    expect(f, 'a name in no index: the address and the version are required', (out['schemaSpec']['properties'].get('chart') or {}).get('required'), ['url', 'version'])
    return f


def check_what_a_composition_creates_comes_from_the_annotation(chart):
    f = []
    ann = {'krateo.io/creates': '1 apps/Deployment\n2 core/ConfigMap\n1 core/Service\n'}
    out = formdef(chart, 'bp', {'bp': [entry('bp', ann)]})
    keys = [n.get('titleKey') for n in out['notices']]
    expect(f, 'notices with creates', keys, ['app.marketplace.install.summary-blueprint', 'app.marketplace.install.creates'])
    n = out['notices'][1]
    expect(f, 'params', n['titleParams'], {'count': 4, 'kinds': 3})
    expect(f, 'lines', n['description'], ['1 apps/Deployment', '2 ConfigMap', '1 Service'])
    absent = formdef(chart, 'bp', {'bp': [entry('bp', {})]})
    expect(f, 'absent is unknown, never zero', [x.get('titleKey') for x in absent['notices']], ['app.marketplace.install.summary-blueprint'])
    junk = formdef(chart, 'bp', {'bp': [entry('bp', {'krateo.io/creates': 'nothing here'})]})
    expect(f, 'an annotation that is there but cannot be read says so, in its own sentence (never the plain "unknown")',
           [(x.get('type'), x.get('titleKey')) for x in junk['notices']], [('info', 'app.marketplace.install.summary-blueprint'), ('warning', 'app.marketplace.detail.creates-unreadable')])
    some = formdef(chart, 'bp', {'bp': [entry('bp', {'krateo.io/creates': '1 apps/Deployment\nnonsense here\nx y/Z\n\n2 core/ConfigMap'})]})
    expect(f, 'some lines readable: the readable ones are shown and the unreadable ones are counted',
           [(x.get('titleKey'), x.get('titleParams')) for x in some['notices']],
           [('app.marketplace.install.summary-blueprint', None), ('app.marketplace.install.creates', {'count': 3, 'kinds': 2}), ('app.marketplace.detail.creates-unreadable-some', {'count': 2})])
    expect(f, 'CONTROL: a fully readable annotation adds no warning', [x.get('type') for x in out['notices']], ['info', 'info'])
    ctl = formdef(chart, 'bp', {'bp': [entry('bp', {'krateo.io/creates': '   \n\n'})]})
    expect(f, 'CONTROL: blank lines are nothing, not unreadable lines', [x.get('titleKey') for x in ctl['notices']], ['app.marketplace.install.summary-blueprint'])
    return f


def check_required_crds_are_checked_as_the_caller(chart):
    f = []
    est = lambda n, ok: {'metadata': {'name': n}, 'status': {'conditions': [{'type': 'Established', 'status': 'True' if ok else 'False'}]}}
    bp = {'bp': [entry('bp', {'krateo.io/requires-crd': 'a.example.io, b.example.io'})]}
    out = formdef(chart, 'bp', bp, [est('a.example.io', True), est('b.example.io', False)])
    pr = out['prereq']
    expect(f, 'a CRD that is missing is the sentence, counted', (pr['state'], pr['count'], pr['tone']), ('notfound', 1, 'warning'))
    expect(f, 'one row of resource kinds (no operator declares them: no source), partial because one is there, saying how many are missing',
           [(r['title'], r['titleKey'], r['state'], r['tone'], r['missing'], r['count'], r['sub'], r['defsVisible']) for r in pr['rows']],
           [('2 resource kinds', 'app.marketplace.detail.row-crds', 'partial', 'orange', 1, 2, 'a, b (example.io)', 'false')])
    ok = formdef(chart, 'bp', bp, [est('a.example.io', True), est('b.example.io', True)])
    expect(f, 'all found is the quiet line', (ok['prereq']['state'], ok['prereq']['tone']), ('allmet', 'success'))
    it = chart.get('RESTAction', 'blueprint-install-formdef')['spec']['api']
    cit = [x for x in it if x['name'] == 'crds'][0]['dependsOn']['iterator']
    cat = {'entries': {'bp': [entry('bp', {'krateo.io/requires-crd': 'a.example.io, Bad Name;x'})]}}
    expect(f, 'iterator keeps valid names', tbi.jq(cit, {'name': 'bp', 'catalog': cat}), [{'crd': 'a.example.io'}])
    # ONE ROW PER SOURCE: kinds grouped by the operator that declares them, with the chart and one button to its install page when the catalog holds it.
    ack = {'name': 'ack', 'version': '1.0.0', 'urls': ['https://x/operators/ack-1.0.0.tgz'], 'annotations': {'krateo.io/kind': 'operator', 'krateo.io/definitions-chart': 'ack-crds', 'krateo.io/requires-crd': 'a.example.io, b.example.io'}}
    defs = {'name': 'ack-crds', 'version': '1.0.0', 'urls': ['https://x/operators/ack-crds-1.0.0.tgz'], 'annotations': {'krateo.io/kind': 'definitions'}}
    def src(ops, crds):
        resp = merged(); resp['catalog'] = tbi.snapshot_catalog(bp, ops); resp['operators'] = resp['catalog']; resp['crds'] = crds
        return tbi.resolve(chart, 'blueprint-install-formdef', resp, {'name': 'bp'})['prereq']
    key = lambda pr: [(r['title'], r['titleKey'], r['titleParams'], r['state'], r['sub'], r['defsVisible'], r['actionPath']) for r in pr['rows']]
    pr = src({'ack': [ack], 'ack-crds': [defs]}, [])
    expect(f, 'kinds from one source: one row with its chart, the names, and the button to that chart install page',
           key(pr), [('2 resource kinds, from ack-crds', 'app.marketplace.detail.row-crds-from', {'count': 2, 'chart': 'ack-crds'}, 'notfound', 'a, b (example.io)', 'true', 'marketplace/ack-crds/install')])
    expect(f, 'the sentence counts that one row', (pr['state'], pr['count']), ('notfound', 1))
    expect(f, 'CONTROL: the catalog holds no such chart: the row names it, no button', [(r['defsVisible'], r['actionPath']) for r in src({'ack': [ack]}, [])['rows']], [('false', '')])
    expect(f, 'CONTROL: all found: green, no button', [(r['state'], r['tone'], r['defsVisible']) for r in src({'ack': [ack], 'ack-crds': [defs]}, [est('a.example.io', True), est('b.example.io', True)])['rows']], [('crdfound', 'green', 'false')])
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
    for action in [a for a in form if not a.get('ops')]:
        expr = action['errorMessage']
        for response, want in cases:
            got = tbi.jq(expr[2:-1], {'json': {}, 'response': response})
            if want not in got:
                f.append(f'{action["id"]} {response.get("code")}: {got!r} lacks {want!r}')
            if 'SENTINEL' in got:
                f.append(f'{action["id"]} {response.get("code")}: the server text reached the sentence: {got!r}')
    expect(f, 'each single writer carries it (the plain one and the one that confirms a waiting version)', sorted(a['id'] for a in form if a.get('errorMessage')), ['submit', 'submit-waiting'])
    # The projected install is a set of two writes: the frontend reads the failed write's words only, so each says its own.
    for op in [a for a in form if a['id'] == 'submit-projected'][0]['ops']:
        expect(f, f'submit-projected {op["resourceRefId"]}: a sentence for 403, 409 and everything else', [c.get('status') for c in op['errorMessageCases']], ['403', '409', '4xx'])
    return f


def check_the_cluster_notices_follow_the_intro(chart):
    f = []
    resp = merged()
    resp['catalog'] = tbi.snapshot_catalog({'bp': [entry('bp', {})]})
    resp['targets'] = {'items': [{'metadata': {'name': 'edge', 'namespace': tbi.NS}, 'status': {}}]}
    out = tbi.resolve(chart, 'blueprint-install-formdef', resp, {'name': 'bp'})
    types = [n['type'] for n in out['notices']]
    if 'warning' not in types:
        f.append(f'the cluster left out is not named any more: {out["notices"]}')
    elif types.index('warning') < 1:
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
