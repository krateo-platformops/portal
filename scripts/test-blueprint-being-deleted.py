#!/usr/bin/env python3
"""A blueprint that is being deleted says so: on its page, its header, its card, and never as failed or as being set up.

cdState (_cd-ready-reasons.tpl) reads `deleting` from metadata.deletionTimestamp or the Ready reason Deleting. The exception is a
reason that says the deletion itself needs somebody (TeardownAwaitingDecision, DeletionPolicyInvalid): that stays failed, with its
sentence. Everything that would create from such a blueprint, or change it, is greyed out with the reason. status.instances is said
only when it counts something: absent means it was not counted, never 0.

Runs the charts' own jq over rendered templates. Also: a reason no list has, with status False, reads as failed; and the generator
refuses a reason recognised ahead of core-provider's list once the list has it.
Exit code = number of failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

import _jqprog
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
REASON_KEY = 'app.blueprints.deleting.reason'
PILL_KEY = 'app.compositions.pill.deleting'
AT = '2027-01-01T10:00:00Z'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def render(chart, *sets):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        shutil.copytree(os.path.join(REPO, 'helm', chart), copy)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        proc = subprocess.run(['helm', 'template', 't', copy, *sets], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f'helm template {chart} failed:\n{proc.stderr.strip()}')
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)}


def jq(program, data):
    proc = subprocess.run(_jqprog.argv(JQ, program), input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f'jq failed: {proc.stderr.strip()[:600]}')
    return json.loads(proc.stdout)


def expr(doc, for_path):
    e = next(t['expression'] for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == for_path).strip()
    return e.removeprefix('${').removesuffix('}').strip()


def c(type_, status, reason='', message=''):
    return {'type': type_, 'status': status, 'reason': reason, 'message': message}


OK = c('Synced', 'True', 'ReconcileSuccess')
UP = c('ControllerActive', 'True', 'Running')
HEALTHY = [c('Ready', 'True', 'Available'), OK, UP]
WAITING = [c('Ready', 'False', 'WaitingForCompositions', 'm'), c('Synced', 'False', 'WaitingForCompositions', 'm'), UP]
TEARDOWN = [c('Ready', 'False', 'TeardownAwaitingDecision', 'm'), OK]
MADE_UP = [c('Ready', 'False', 'AReasonNobodyListed', 'm'), OK]

# (label, conditions, being deleted, state)
STATES = [
    ('healthy', HEALTHY, False, 'ready'),
    ('healthy, deletion asked', HEALTHY, True, 'deleting'),
    ('Ready reason Deleting', [c('Ready', 'False', 'Deleting'), OK], False, 'deleting'),
    ('a further waiting reason, deleting', WAITING, True, 'deleting'),
    ('a further waiting reason alone converges', [WAITING[0], OK], False, 'installing'),
    ('being set up, deletion asked', [c('Ready', 'False', 'Creating'), OK], True, 'deleting'),
    ('no conditions, deletion asked', [], True, 'deleting'),
    ('controller lost, deletion asked', [c('Ready', 'False', 'ControllerNotRunning'), OK], True, 'deleting'),
    ('a failed pass, deletion asked', [c('Ready', 'False', 'Deleting'), c('Synced', 'False', 'ReconcileError')], True, 'deleting'),
    ('teardown needs a decision', TEARDOWN, True, 'failed'),
    ('deletion policy not valid', [c('Ready', 'False', 'DeletionPolicyInvalid'), c('Synced', 'False', 'DeletionPolicyInvalid')], True, 'failed'),
    ('a reason nobody lists, status False', MADE_UP, False, 'failed'),
]


def main():
    bad = []

    def check(label, got, want):
        if got != want:
            bad.append(label)
            print(f'FAIL {label}:\n  got  {got!r}\n  want {want!r}')

    page = render('blueprints-page', '--set', 'namespace=krateo-blueprints')
    portal = render('portal')

    cards = next(a for a in portal[('RESTAction', 'blueprints-cards')]['spec']['api'] if a['name'] == 'compdefs')['filter']

    def item(i, conds, deleting):
        meta = {'name': f'cd{i}', 'namespace': 'ns', **({'deletionTimestamp': AT} if deleting else {})}
        return {'metadata': meta, 'spec': {'chart': {'version': '1.0.0'}}, 'status': {'conditions': conds, 'kind': 'Shop', 'resource': 'shops'}}

    out = jq(cards, {'compdefs': {'items': [item(i, conds, d) for i, (_, conds, d, _) in enumerate(STATES)]}})
    for (label, _, _, state), card in zip(STATES, out):
        want = 'failed' if state == 'drift' else state
        check(f'card, {label}', card['readyState'], want)
        if state == 'deleting':
            check(f'card, {label}: mark', (card['readyColor'], card['readyReason']), ('orange', 'Deleting'))

    grid = page[('Listy', 'blueprints-grid')]
    rows = jq(expr(grid, 'dataSource'), {'cards': out})
    for (label, _, deleting, state), row in zip(STATES, rows):
        gone = state == 'deleting'
        check(f'tile, {label}: Being deleted replaces Create', (row.get('nrDeleting'), row['creatable'] == 'false' or not gone), ('true' if gone else 'false', True))
        if gone:
            check(f'tile, {label}: the reason, and no other Not ready button',
                  (row['notReadyWhyKey'], [k for k in ('nrChart', 'nrController', 'nrInstalling', 'nrUnobserved', 'nrPaused', 'nrOther') if row[k] == 'true']), (REASON_KEY, []))
    action = [a for a in grid['spec']['widgetData']['itemTemplate']['rowActions'] if a.get('visibleWhenKey') == 'nrDeleting']
    check('tile: the button is greyed, with its reason', [(a.get('disabledWhenKey'), a.get('labelKey'), a.get('disabledReasonKey')) for a in action], [('nrDeleting', PILL_KEY, REASON_KEY)])

    header = page[('PageHeader', 'blueprint-detail-page-header')]
    for label, conds, deleting, state in STATES:
        meta = {'deletionTimestamp': AT} if deleting else {}
        pill = jq(expr(header, 'tags'), {'detail': {'metadata': meta, 'status': {'conditions': conds}}})[0]
        if state == 'deleting':
            check(f'header, {label}', (pill['label'], pill['color'], pill.get('labelKey')), ('Being deleted', 'orange', PILL_KEY))
        else:
            check(f'header, {label}: not Being deleted', pill['label'] == 'Being deleted', False)

    ra = page[('RESTAction', 'blueprint-detail')]['spec']['filter']

    def run(conds, deleting=True, instances=None):
        status = {'apiVersion': 'composition.krateo.io/v1-3-0', 'kind': 'Shop', 'resource': 'shops', 'conditions': conds}
        if instances is not None:
            status['instances'] = instances
        cd = {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition',
              'metadata': {'name': 'shop', 'namespace': 'krateo-system', **({'deletionTimestamp': AT} if deleting else {})},
              'spec': {'chart': {'repo': 'shop', 'version': '1.3.0', 'url': 'https://ex.example/charts'}}, 'status': status}
        return jq(ra, {'name': 'shop', 'namespace': 'krateo-system', 'compdef': cd, 'operators': {'entries': {}},
                       'catalog': {'entries': {'shop': [{'version': v, 'urls': ['https://ex.example/charts/shop-%s.tgz' % v]} for v in ('1.3.0', '1.4.0')]}},
                       'comps': {'items': []}})

    create = page[('Button', 'blueprint-detail-create')]
    three = run(WAITING, instances=[{'version': 'v1-0-0', 'count': 2}, {'version': 'v1-3-0', 'count': 1}, {'version': 'v1-4-0', 'count': 0}])
    check('page: the verdict', (three['verdict']['state'], three['verdict']['titleKey'], three['verdict']['descriptionKey'], three['verdict']['type']),
          ('deleting', PILL_KEY, REASON_KEY, 'warning'))
    check('page: Create is greyed out with the reason', (jq(expr(create, 'disabled'), three), jq(expr(create, 'disabledReasonKey'), three)), (True, REASON_KEY))
    for name in ('update-header', 'update-latest', 'fleet'):
        button = page[('Button', f'blueprint-detail-{name}')]
        check(f'page: {name} is greyed out with the reason', (jq(expr(button, 'disabled'), three), jq(expr(button, 'disabledReasonKey'), three)), (True, REASON_KEY))
        live = run(HEALTHY, deleting=False)
        check(f'page: {name} on a ready blueprint is as before', (jq(expr(button, 'disabled'), live), jq(expr(button, 'disabledReasonKey'), live) == REASON_KEY), (False, False))
    submit = page[('Descriptions', 'descriptions-blueprint-detail-info')] if ('Descriptions', 'descriptions-blueprint-detail-info') in page else next(d for (k, _), d in page.items() if k == 'Descriptions' and 'submitLatest' in json.dumps(d))
    line = lambda o: [r for r in jq(expr(submit, 'items'), o) if r.get('valueKey') in (REASON_KEY, 'app.blueprints.detail.versions-new-line')]
    gone_row = line({'submitLatest': {'show': True, 'deleting': True, 'version': '1.4.0', 'href': ''}})
    check('page: a new version is not submitted, and the row says why', [(r['valueKey'], 'href' in r) for r in gone_row], [(REASON_KEY, False)])
    check('page: no failure notice', three['definitionAlert'], None)
    check('page: how many are left, with the list of the kind', (three['stillExist']['count'], three['stillExist']['href']), (3, '/compositions?kind=Shop&status=all&scope=all'))
    card = page[('Card', 'card-blueprint-detail-verdict')]
    ids = lambda o: [i['resourceRefId'] for i in jq(expr(card, 'items'), o)]
    check('page: the count stands under the verdict', ids(three), ['paragraph-blueprint-detail-verdict-title', 'paragraph-blueprint-detail-verdict-meaning',
                                                                   'paragraph-blueprint-detail-verdict-instances', 'listy-blueprint-detail-facts'])
    for label, instances in (('not counted', None), ('nothing left', [{'version': 'v1-3-0', 'count': 0}])):
        none = run(WAITING, instances=instances)
        check(f'page, {label}: no number at all', (none['stillExist'], 'paragraph-blueprint-detail-verdict-instances' in ids(none)), (None, False))
    live = run(HEALTHY, deleting=False, instances=[{'version': 'v1-3-0', 'count': 4}])
    check('page: a ready blueprint is unchanged', (live['verdict']['state'], live['verdict']['createBlocked'], live['stillExist'], live['deleting']), ('ready', False, None, False))
    teardown = run(TEARDOWN)
    check('page: a teardown that needs a decision stays failed, with its sentence',
          (teardown['verdict']['state'], (teardown['definitionAlert'] or {}).get('reason')), ('failed', 'TeardownAwaitingDecision'))
    check('page: and nothing can be created from it', (teardown['verdict']['createBlocked'], jq(expr(create, 'disabledReasonKey'), teardown)),
          (True, 'app.blueprints.detail.create-blocked-failed'))
    made_up = run(MADE_UP, deleting=False)
    check('page: a reason nobody lists, status False, is failed', (made_up['verdict']['state'], made_up['definitionAlert'] is not None), ('failed', True))

    formdef = page[('RESTAction', 'blueprint-formdef')]['spec']['filter']
    schema = {'openAPIV3Schema': {'properties': {'spec': {'type': 'object', 'properties': {'size': {'type': 'string'}}}}}}
    form = jq(formdef, {'name': 'shop', 'namespace': 'krateo-system', 'namespaces': ['team-a'],
                        'compdef': {'metadata': {'name': 'shop', 'namespace': 'krateo-system', 'deletionTimestamp': AT}, 'spec': {'chart': {'version': '1.3.0'}},
                                    'status': {'apiVersion': 'composition.krateo.io/v1-3-0', 'kind': 'Shop', 'resource': 'shops'}},
                        'crd': {'spec': {'versions': [{'name': 'v1-3-0', 'schema': schema}]}}})
    check('create form: submit is off, and a notice says why', (form.get('noNamespace'), [n.get('titleKey') for n in form.get('notices', [])][:1]), (True, [REASON_KEY]))

    for chart in ('compositions-page', 'dashboard-page'):
        docs = render(chart)
        spec = docs[('RESTAction', 'createable-blueprints')]['spec']
        read = next(a for a in spec['api'] if a['name'] == 'compdefs')['filter']

        def offered(items):
            rows = jq(read, {'compdefs': {'items': items}})
            return jq(spec['filter'], {'compdefs': rows, 'namespaces': ['ns'], 'clusterAccess': [{'resource': 'shops', 'allowed': True}]})
        both = offered([item(0, HEALTHY, False), item(1, HEALTHY, True)])
        check(f'{chart}: a blueprint being deleted is not offered', ([b['name'] for b in both['blueprints']], both['onlyDeleting']), (['cd0'], False))
        alone = offered([item(1, HEALTHY, True)])
        check(f'{chart}: the only one being deleted', (alone['blueprints'], alone['none'], alone['noNamespace'], alone['onlyDeleting']), ([], True, False, True))

    gen = load('gen_reason_defs', 'gen-reason-defs.py')
    ahead = sorted(gen.CD_READY_AHEAD)
    check('generator: the reasons recognised ahead', ahead, ['WaitingForCompositions'])
    entry = lambda r: {'condition': 'Ready', 'status': 'False', 'reason': r, 'verdict': 'converging'}
    try:
        gen.cd_ready_verdict({'reasons': [entry(ahead[0])]})
        check('generator: an entry the published list has is refused', 'accepted', 'refused')
    except ValueError:
        pass
    check('generator: otherwise it is added', gen.cd_ready_verdict({'reasons': [entry('Creating')]}), {'Creating': 'converging', ahead[0]: 'converging'})

    print('FAIL' if bad else 'ok', f'({len(bad)} failure(s))')
    return len(bad)


if __name__ == '__main__':
    sys.exit(main())
