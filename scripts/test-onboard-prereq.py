#!/usr/bin/env python3
"""/blueprints/onboard, step 3 (Sandbox test): the prerequisites above Run, over the chart's OWN jq.

WHAT IT PINS, because each is a way the page could say a chart is ready when nobody looked, or look where it must not:
  - The declaration is read from the CATALOG ENTRY of the registered name and the RECORD's chart.version (the record keeps no annotations), never from the newest entry:
    a newer version that declares something else does not change the answer (control: the same catalog, the record at that newer version, answers differently).
  - A chart with no entry of that name and version is "nocheck" and the page says so; an entry that declares nothing draws nothing (null). The two never look alike.
  - One read of the catalog, only for step=sandbox with a record; the other reads (namespaces, providers, CRDs, components) run only from what the entry declares.
  - No read names a Secret.
  - Met, not met, not found, can not be checked: each as the install form words it (the same copied defs).
WHAT THIS CANNOT TEST: the apiserver, snowplow's cache and how the frontend draws it. It does not read a cluster.
Usage: test-onboard-prereq.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('approve_t', os.path.join(HERE, 'test-blueprint-approve.py'))
A = importlib.util.module_from_spec(spec)
spec.loader.exec_module(A)
failures = []
DOCS, RA, STAGES, NAME, jq, tpl = A.DOCS, A.RA, A.STAGES, A.NAME, A.jq, A.tpl


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def entry(version, annotations):
    return {'name': NAME, 'version': version, 'annotations': annotations}


DECLARES = {'krateo.io/requires-crd': 'widgets.templates.krateo.io', 'krateo.io/requires-namespace': 'krateo-system',
            'krateo.io/requires-provider': 'repos.git.krateo.io', 'krateo.io/requires-snowplow': '>=1.12.0'}
NEWER = {'krateo.io/requires-crd': 'other.example.io'}


def catalog(*entries):
    return {'entries': {NAME: list(entries)}}


def dep(name, version):
    return {'metadata': {'labels': {'app.kubernetes.io/name': name, 'helm.sh/chart': f'{name}-{version}'}}}


def state(cat, version='1.4.2', step='sandbox', record='DEFAULT', extra=None):
    d = {'name': NAME, 'step': step, 'username': 'ada', 'groups': ['admins']}
    d['record'] = A.rec(version=version) if record == 'DEFAULT' else record
    d['rollout'] = A.CMAP({})
    d['approverSettings'] = A.CMAP({'approverGroups': '["admins"]'})
    d['sbxRequestError'] = [{'code': 404, 'message': 'not found'}]
    if cat is not None:
        d['prCatalog'] = cat
    d.update(extra or {})
    return jq(RA['spec']['filter'], d)['prereq']


def whole(cat, extra=None, groups=('admins',)):
    """The whole state, for the cases where what the requirements say must not change anything else."""
    d = {'name': NAME, 'step': 'sandbox', 'username': 'ada', 'groups': list(groups), 'record': A.rec(version='1.4.2'), 'rollout': A.CMAP({}),
         'approverSettings': A.CMAP({'approverGroups': '["admins"]'}), 'sbxRequestError': [{'code': 404, 'message': 'not found'}]}
    if cat is not None:
        d['prCatalog'] = cat
    d.update(extra or {})
    return jq(RA['spec']['filter'], d)


def main():
    cat = catalog(entry('1.4.2', DECLARES), entry('1.5.0', NEWER))
    # --- the reads
    it = STAGES['prCatalog']['dependsOn']['iterator']
    check('the catalog is read once, for step=sandbox with a record only',
          (jq(it, {'step': 'sandbox', 'record': A.rec()}), jq(it, {'step': 'approve', 'record': A.rec()}), jq(it, {'step': 'sandbox'})), ([{'catalog': True}], [], []))
    check('the catalog is one literal ConfigMap read', (STAGES['prCatalog']['verb'], STAGES['prCatalog']['path'].endswith('/configmaps/blueprints-catalog-index')), ('GET', True))
    check('a catalog that cannot be parsed leaves the step empty',
          jq(STAGES['prCatalog']['filter'], {'prCatalog': {'data': {'blueprints-index.json': 'not json'}}}), None)
    check('the catalog index is read from its key', jq(STAGES['prCatalog']['filter'], {'prCatalog': {'data': {'blueprints-index.json': json.dumps(cat)}}}), cat)
    d = {'name': NAME, 'step': 'sandbox', 'record': A.rec(version='1.4.2'), 'prCatalog': cat}
    for stage, want in (('reqNamespaceAccess', [{'ns': 'krateo-system'}]), ('crds', [{'crd': 'widgets.templates.krateo.io'}]), ('components', [{'component': 'snowplow'}]),
                        ('providerGroups', [{'group': 'git.krateo.io'}])):
        check(f'{stage} runs from what the registered version declares', jq(STAGES[stage]['dependsOn']['iterator'], d), want)
    d2 = dict(d, record=A.rec(version='1.5.0'))
    check('control: the record at the newer version declares something else', jq(STAGES['crds']['dependsOn']['iterator'], d2), [{'crd': 'other.example.io'}])
    check('control: no catalog, nothing is read', [jq(STAGES[s]['dependsOn']['iterator'], {'name': NAME, 'step': 'sandbox', 'record': A.rec()}) for s in ('crds', 'components', 'reqNamespaceAccess')], [[], [], []])
    for s in ('prCatalog', 'reqNamespaceAccess', 'reqNamespaces', 'providerGroups', 'providerKinds', 'providers', 'crds', 'components'):
        text = json.dumps(STAGES[s])
        check(f'{s} names no Secret', 'secrets' in text.lower(), False)

    # --- the answer
    rows = lambda p: {r['name']: r['state'] for r in p['rows']}  # noqa: E731
    p = state(cat, extra={'components': [dep('snowplow', 'v1.12.4')], 'crds': [{'metadata': {'name': 'widgets.templates.krateo.io'}, 'status': {'conditions': [{'type': 'Established', 'status': 'True'}]}}],
                          'reqNamespaces': [{'metadata': {'name': 'krateo-system'}}]})
    check('the registered version is the one read', p is not None and p['state'] != 'nocheck', True)
    r = rows(p)
    check('a component in range is met', r.get('snowplow >=1.12.0'), 'met')
    check('a CRD that is Established is found', r.get('CRD widgets.templates.krateo.io'), 'crdfound')
    check('a namespace that answered is met', r.get('Namespace krateo-system'), 'met')
    p2 = state(cat, extra={'components': [dep('snowplow', 'v1.11.0')]})
    check('a component below the range is not met', rows(p2).get('snowplow >=1.12.0'), 'notmet')
    check('and the sentence is the worst state', (p2['state'], p2['tone']), ('notmet', 'warning'))
    p3 = state(cat, extra={'componentsError': [{'code': 403}]})
    check('a component read that failed is unreadable, never missing', rows(p3).get('snowplow >=1.12.0'), 'unreadable')
    check('the CRD that was not read is not found here', rows(p3).get('CRD widgets.templates.krateo.io'), 'notfound')
    # a failed read is never "missing": a refusal, a 5xx and a timeout are "cannot be checked"; only a 404 says not found here
    for label, err, want in (('403', {'code': 403, 'reason': 'Forbidden'}, 'unchecked'), ('503', {'code': 503, 'reason': 'ServiceUnavailable'}, 'unchecked'),
                             ('timeout', {'error': 'context deadline exceeded'}, 'unchecked'), ('404', {'code': 404, 'reason': 'NotFound'}, 'notfound')):
        pe = state(cat, extra={'crdsError': [err], 'providerGroupsError': [err]})
        check(f'a provider group read that failed with {label}: ' + want, rows(pe).get('Provider repos.git.krateo.io'), want)
        check(f'a CRD read that failed with {label}: ' + want, rows(pe).get('CRD widgets.templates.krateo.io'), want)
    # THE PROVIDER KIND, answered from snowplow's own list name ("ReposList", from the plural, not "RepoList"): met / not met / empty / refused
    pg = [{'kind': 'APIGroup', 'name': 'git.krateo.io', 'preferredVersion': {'groupVersion': 'git.krateo.io/v1', 'version': 'v1'}}]
    pk = [{'kind': 'APIResourceList', 'groupVersion': 'git.krateo.io/v1', 'resources': [{'name': 'repos', 'kind': 'Repo'}]}]
    def repos(*conds): return {'apiVersion': 'git.krateo.io/v1', 'kind': 'ReposList', 'metadata': {}, 'items': [{'kind': 'Repo', 'metadata': {'name': f'r{i}'}, 'status': {'conditions': [{'type': 'Ready', 'status': c}]}} for i, c in enumerate(conds)]}
    for label, extra, want in (('a Ready object', {'providers': [repos('True')]}, 'met'), ('objects and none Ready', {'providers': [repos('False')]}, 'notmet'),
                               ('an empty list', {'providers': [repos()]}, 'notmet'), ('a list refused to the caller', {'providersError': [{'code': 403}]}, 'unchecked')):
        check(f'provider kind, {label}: ' + want, rows(state(cat, extra=dict({'providerGroups': pg, 'providerKinds': pk}, **extra))).get('Provider repos.git.krateo.io'), want)
    # The words of the row (installed, but nothing is set up yet) are the Marketplace's row, tested in test-marketplace-entry.py: the sandbox list here carries name, state, found and tone only.
    check('control: no error, nothing found: not found here', rows(state(cat, extra={'crds': []})).get('CRD widgets.templates.krateo.io'), 'notfound')
    # THE APPROVER WHO IS NOT AN ADMINISTRATOR: the CRDs are read BY NAME as the caller, so for such a person the read is a 403. It says "could not be checked", never
    # "not found here" or "not met", and it blocks nothing: the approval and the Run button are the same with or without the requirement reads (lint-caller-cluster-reads ALLOWED names this test).
    forbidden = {'crdsError': [{'code': 403, 'reason': 'Forbidden'}], 'componentsError': [{'code': 403}]}
    p403 = state(cat, extra=forbidden)
    check('403 on the CRD read: unchecked, not "not found here" and not "not met"', (rows(p403).get('CRD widgets.templates.krateo.io'), [r['state'] for r in p403['rows'] if r['name'].startswith('CRD ') and r['state'] in ('notmet', 'notfound')]), ('unchecked', []))
    check('404 on the CRD read says not found here (the CRD really is not there)', rows(state(cat, extra={'crdsError': [{'code': 404}]})).get('CRD widgets.templates.krateo.io'), 'notfound')
    base = whole(cat, extra={'components': [dep('snowplow', 'v1.12.4')]})
    for label, extra in (('403', forbidden), ('404', {'crdsError': [{'code': 404}]}), ('no answer', {}), ('503', {'crdsError': [{'code': 503}]})):
        got = whole(cat, extra=extra)
        check(f'{label} on the requirement reads: the approval and the Run button are unchanged', (got['approval'], got['sandbox']['run']), (base['approval'], base['sandbox']['run']))
    check('a person outside the approver groups: the same 403 changes nothing of their approval', (whole(cat, extra=forbidden, groups=('dev',)) or {}).get('approval'), (whole(cat, extra={'components': [dep('snowplow', 'v1.12.4')]}, groups=('dev',)) or {}).get('approval'))
    # an `operators` in the address is not a request extra of this page (it has no such step): the answer is the same with it and without it
    ops = {'entries': {NAME: [entry('1.4.2', {'krateo.io/requires-component-snowplow': '>=9.9.9'})]}}
    check('control: an operators index sent in the request changes nothing', (state(cat, extra={'operators': ops}), state(None, extra={'operators': ops})['state']), (state(cat), 'nocheck'))
    # --- no entry, no declaration
    check('no catalog read at all: the page says it cannot check', state(None)['state'], 'nocheck')
    check('an entry of another version only: the page says it cannot check', state(catalog(entry('1.9.9', DECLARES)))['state'], 'nocheck')
    check('an entry that declares nothing draws nothing', state(catalog(entry('1.4.2', {}))), None)
    check('control: nocheck and "nothing declared" are not the same answer', state(None) != state(catalog(entry('1.4.2', {}))), True)
    check('not the sandbox step: no prerequisites', state(cat, step='approve'), None)
    check('no record: no prerequisites', state(cat, record=None), None)

    # --- the record's own declaration (chart.requires) wins over the catalog, and a chart outside the catalog becomes checkable
    req = json.dumps({'requires-snowplow': '>=1.12.0'})
    rec = A.rec(version='1.4.2', extra={'chart.requires': req})
    got = state(None, record=rec, extra={'components': [dep('snowplow', 'v1.12.4')]})
    check('chart.requires on the record, no catalog: checked, not "nocheck"', (got or {}).get('state'), 'allmet')
    got = state(cat, record=rec, extra={'components': [dep('snowplow', 'v1.12.4')]})
    check('control: the record wins over a catalog entry that declares more', sorted(rows(got)), ['snowplow >=1.12.0'])
    check('chart.requires that is not JSON falls back to the catalog', state(cat, record=A.rec(version='1.4.2', extra={'chart.requires': 'nope'}))['state'] != 'nocheck', True)
    check('control: not JSON and no catalog is still "nocheck"', state(None, record=A.rec(version='1.4.2', extra={'chart.requires': 'nope'}))['state'], 'nocheck')

    # --- the catalog ConfigMap itself cannot be read: say that, not "can't be checked here"
    gone = state(None, extra={'prCatalogError': [{'code': 404, 'message': 'not found'}]})
    check('a catalog that cannot be read is "nocatalog" and names the ConfigMap', (gone['state'], gone['configMap']), ('nocatalog', 'blueprints-catalog-index'))
    check('control: no error and no entry stays "nocheck"', state(None)['state'], 'nocheck')
    check('control: the catalog read fine and has no entry for this chart stays "nocheck"', state(catalog(entry('9.9.9', {})), extra={})['state'], 'nocheck')
    check('control: the record carries chart.requires, so the unreadable catalog does not matter',
          (state(None, record=A.rec(version='1.4.2', extra={'chart.requires': req}), extra={'prCatalogError': [{'code': 404}], 'components': [dep('snowplow', 'v1.12.4')]}) or {}).get('state'), 'allmet')
    block = DOCS[('Flex', 'blueprint-sandbox-prereq-block')]
    check('the block draws the catalog sentence alone', [i['resourceRefId'] for i in tpl(block, {'prereq': gone}, 'items')], ['blueprint-sandbox-prereq-nocatalog'])
    check('its details carry the ConfigMap name as the parameter', tpl(DOCS[('Alert', 'blueprint-sandbox-prereq-nocatalog')], {'prereq': gone}, 'descriptionParams'), {'name': 'blueprints-catalog-index'})

    # --- the widgets
    # the state pill of a row: the version only when there is one, never a bare "found"
    lst = DOCS[('Listy', 'blueprint-sandbox-prereq-list')]
    def pill(st, found):
        row = tpl(lst, {'prereq': {'rows': [{'name': 'x', 'state': st, 'found': found, 'tone': 'green'}]}}, 'dataSource')[0]
        return (row['stateKey'], row['stateText'], row['stateParams'])
    P = 'app.marketplace.install.prereq-state-'
    check('pill: met with a version', pill('met', '1.2.0'), (P + 'met-found', 'Met · {found}', {'found': '1.2.0'}))
    check('pill: met without one', pill('met', '')[:2], (P + 'met-plain', 'Met'))
    check('pill: not met with a version', pill('notmet', '1.2.0'), (P + 'notmet-found', 'Not met · {found}', {'found': '1.2.0'}))
    check('pill: not met without one', pill('notmet', '')[:2], (P + 'notmet-plain', 'Not met'))
    check('pill: another state keeps its own key', pill('notfound', '')[:2], (P + 'notfound', 'Not found here'))
    for name in ('blueprint-sandbox-prereq-block', 'blueprint-sandbox-prereq', 'blueprint-sandbox-prereq-list', 'blueprint-sandbox-prereq-nocheck'):
        check(f'{name} is rendered', ('Flex' if name.endswith('block') else 'Listy' if name.endswith('list') else 'Alert', name) in [(k, n) for (k, n) in DOCS], True)
    block = DOCS[('Flex', 'blueprint-sandbox-prereq-block')]
    ids = lambda pr: [i['resourceRefId'] for i in tpl(block, {'prereq': pr}, 'items')]  # noqa: E731
    check('the block: a null answer draws nothing', ids(None), [])
    check('the block: nocheck draws its sentence alone', ids({'state': 'nocheck', 'rows': []}), ['blueprint-sandbox-prereq-nocheck'])
    check('the block: a real answer draws the sentence and the rows', ids({'state': 'notmet', 'rows': [{'name': 'x'}]}), ['blueprint-sandbox-prereq', 'blueprint-sandbox-prereq-list'])
    card = DOCS[('Card', 'blueprint-onboard-sandbox')]

    def items(phase, pr, kind=''):
        s = {'phase': phase, 'kind': kind}
        return [i['resourceRefId'] for i in tpl(card, {'sandbox': s, 'prereq': pr}, 'items')]
    pr = {'state': 'allmet', 'rows': [{'name': 'x'}]}
    none = items('none', pr)
    check('before the first Run the block sits right above the Run box', none[-2:], ['blueprint-sandbox-prereq-block', 'blueprint-sandbox-run-gated'])
    check('after a failed run (Run again) it is there too', 'blueprint-sandbox-prereq-block' in items('done', pr, 'failed'), True)
    check('after a pass with every requirement met it is left out', 'blueprint-sandbox-prereq-block' in items('done', pr, 'passed'), False)
    check('while queued or running it is not (nothing to decide)', ['blueprint-sandbox-prereq-block' in items(ph, pr) for ph in ('queued', 'running')], [False, False])
    check('control: nothing declared, no block', 'blueprint-sandbox-prereq-block' in items('none', None), False)
    return failures


if __name__ == '__main__':
    main()
    for f in failures:
        print('FAIL', f)
    print('test-onboard-prereq:', 'ok' if not failures else f'{len(failures)} failed')
    sys.exit(len(failures))
