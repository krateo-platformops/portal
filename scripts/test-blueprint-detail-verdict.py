#!/usr/bin/env python3
"""The blueprint page's verdict, four facts, conditions checklist and composition roll-up (BPD-1, portal#866).

The top of /blueprints/{namespace}/{name} answers "is it healthy, and can I create from it?" first. blueprint-detail
computes, from the CompositionDefinition's conditions and the compositions created from it:
  verdict          one state (ready, blocked, failed, drift, installing, unobserved, paused, unknown) with its catalog
                   keys; `blocked` is ControllerActive False for any reason but ScaledToZero (an idle opted-in controller),
                   and is the one state that disables Create.
  facts            conditions, controller, compositions, version.
  conditionsView   the conditions that need attention first; every other condition in one folded group. A False that
                   core-provider writes on a healthy definition (AuthnMappingApplied, SchemaFullyEnforced, ...) is never
                   "needing attention".
  rollup           the Ready share of the compositions, shown only when they were read and there is at least one.
This runs the filter and the widgets' templates as the chart renders them. BLUEPRINTS_CHART=<dir> without the change is the
failing control. Uses `helm` and `jq`. Exit code = failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import _jqprog
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CHART = os.environ.get('BLUEPRINTS_CHART') or os.path.join(ROOT, 'helm', 'blueprints-page')
JQ = os.environ.get('JQ', 'jq')


import os, sys  # noqa: E401,E402
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _liveparts import as_read  # noqa: E402

def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', chart, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        out = subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(out) if isinstance(d, dict)}


def jq(prog, data):
    data = as_read(data)
    proc = subprocess.run(_jqprog.argv(JQ, prog), input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr.strip()[:600])
    return json.loads(proc.stdout)


def expr(doc, for_path):
    e = next(t['expression'] for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == for_path).strip()
    assert e.startswith('${') and e.endswith('}'), e[:40]
    return e[2:-1]


def c(type_, status, reason='', message=''):
    return {'type': type_, 'status': status, 'reason': reason, 'message': message}


HEALTHY = [c('Ready', 'True', 'Available'), c('Synced', 'True', 'ReconcileSuccess'), c('ControllerActive', 'True', 'Available'),
           c('SchemaFullyEnforced', 'Unknown', 'SchemaInferred')]


def cd(conds, version='1.3.0', scale_to_zero=None, api_version='composition.krateo.io/v1-3-0'):
    spec = {'chart': {'repo': 'shop', 'version': version, 'url': 'https://ex.example/charts'}}
    if scale_to_zero is not None:
        spec['controller'] = {'scaleToZero': scale_to_zero}
    return {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition',
            'metadata': {'name': 'shop', 'namespace': 'krateo-system', 'creationTimestamp': '2026-12-01T00:00:00Z'},
            'spec': spec,
            'status': {'apiVersion': api_version, 'kind': 'Shop', 'resource': 'shops', 'conditions': conds}}


def comp(name, ready, synced='True', reason='Available'):
    return {'apiVersion': 'composition.krateo.io/v1-3-0', 'kind': 'Shop',
            'metadata': {'name': name, 'namespace': 'shop', 'creationTimestamp': '2026-12-02T00:00:00Z'},
            'status': {'conditions': [c('Ready', ready, reason), c('Synced', synced, 'ReconcileSuccess')]}}


def main():
    docs = render(CHART)
    bad = []

    def check(label, got, want):
        if got != want:
            bad.append(label)
            print(f'FAIL {label}:\n  got  {got!r}\n  want {want!r}')

    ra = docs[('RESTAction', 'blueprint-detail')]['spec']['filter']

    def run(conds, comps=(), versions=('1.3.0',), **extra):
        data = {'name': 'shop', 'namespace': 'krateo-system', 'compdef': cd(conds),
                'operators': {'entries': {}}, 'catalog': {'entries': {'shop': [{'version': v, 'urls': ['https://ex.example/charts/shop-%s.tgz' % v]} for v in versions]}}, 'comps': {'items': list(comps)}}
        data.update(extra)
        return jq(ra, data)

    def tile(out, title):
        return next(f for f in out['facts'] if f['title'] == title)

    # --- the verdict ---
    out = run(HEALTHY, [comp('a', 'True'), comp('b', 'True')])
    check('healthy: verdict ready, success, Create enabled', (out['verdict']['state'], out['verdict']['type'], out['verdict']['createBlocked']), ('ready', 'success', False))
    check('healthy: the verdict names its catalog keys', (out['verdict']['titleKey'], out['verdict']['descriptionKey']),
          ('app.blueprints.detail.verdict-ready', ''))  # a healthy blueprint says one sentence: the meaning line added nothing
    down = run([c('Ready', 'False', 'Unavailable', 'x'), c('ControllerActive', 'False', 'ControllerNotRunning', 'the controller has 0 of 1 replicas')])
    check('controller down: blocked, danger, Create disabled', (down['verdict']['state'], down['verdict']['type'], down['verdict']['createBlocked']), ('blocked', 'danger', True))
    check('controller down: the tile says Not running with the platform message', (tile(down, 'Controller')['textKey'], tile(down, 'Controller')['detail'], tile(down, 'Controller')['color']),
          ('app.blueprints.detail.fact-controller-down', 'the controller has 0 of 1 replicas', 'red'))
    idle = run([c('Ready', 'True', 'ScaledToZero'), c('Synced', 'True', 'ReconcileSuccess'), c('ControllerActive', 'False', 'ScaledToZero')])
    check('scaled to zero is not blocked', (idle['verdict']['state'], idle['verdict']['createBlocked']), ('ready', False))
    check('a failed Ready: Create is disabled too, it would fail', (lambda o: (o['verdict']['state'], o['verdict']['createBlocked']))(run([c('Ready', 'False', 'ChartUnreadable'), c('Synced', 'True', 'ReconcileSuccess')])), ('failed', True))
    check('paused', run([c('Ready', 'True', 'Available'), c('Synced', 'False', 'ReconcilePaused')])['verdict']['state'], 'paused')
    check('drift', run([c('Ready', 'True', 'Available'), c('Synced', 'False', 'ReconcileError')])['verdict']['state'], 'drift')
    check('no conditions yet: installing', run([])['verdict']['state'], 'installing')
    gone = jq(ra, {'name': 'shop', 'namespace': 'krateo-system', 'compdef': {}, 'operators': {'entries': {}}, 'catalog': {'entries': {}}, 'comps': {'items': []}})
    check('no definition read: unknown, nothing disabled by a guess', (gone['verdict']['state'], gone['verdict']['createBlocked']), ('unknown', False))

    # --- the checklist ---
    check('healthy: the False informational condition is not a problem', (out['conditionsView']['attentionCount'], out['conditionsView']['restCount']), (0, 4))
    check('healthy: tile reads 3 of 3 healthy, the informational condition has no verdict', (tile(out, 'Conditions')['textKey'], tile(out, 'Conditions')['textParams'], tile(out, 'Conditions')['color']), ('app.blueprints.detail.fact-conditions-verdict', {'healthy': 3, 'total': 3}, 'green'))
    check('healthy with an informational condition: the tile says only how many (the names are in the card)', (tile(out, 'Conditions')['detailKey'], tile(out, 'Conditions')['detailParams']), ('app.blueprints.detail.fact-conditions-ok-informational', {'count': 1}))
    many = run(HEALTHY + [c('AuthnMappingApplied', 'False', 'AuthnNotInstalled'), c('ApiRefRBACComplete', 'False', 'Missing')])
    check('three informational conditions: one key, the count of them', (tile(many, 'Conditions')['detailKey'], tile(many, 'Conditions')['detailParams'], tile(many, 'Conditions')['textParams']), ('app.blueprints.detail.fact-conditions-ok-informational', {'count': 3}, {'healthy': 3, 'total': 3}))
    cvm = many['conditionsView']
    check('the figures add up: healthy + failing + informational = all conditions, and the link counts the rows behind it', (tile(many, 'Conditions')['textParams']['healthy'] + cvm['attentionCount'] + tile(many, 'Conditions')['detailParams']['count'], cvm['restCount'] + cvm['attentionCount'] + cvm['hintCount'], len(cvm['rest'])), (6, 6, cvm['restCount']))
    plain = run([x for x in HEALTHY if x['type'] != 'SchemaFullyEnforced'])
    check('healthy, nothing informational, three conditions not all reported: the plain sentence', (tile(plain, 'Conditions')['detailKey'], tile(plain, 'Conditions')['textParams']), ('app.blueprints.detail.fact-conditions-ok', {'healthy': 3, 'total': 3}))
    three = run([x for x in HEALTHY if x['type'] != 'SchemaFullyEnforced'] + [c('SchemaFullyEnforced', 'True', 'Enforced'), c('ValuesSchemaAuthored', 'True', 'Authored')])
    check('healthy: schema, controller and values schema, as reported', (tile(three, 'Conditions')['detail'], tile(three, 'Conditions')['detailParams']),
          ('Schema enforced, controller active, values schema authored.', {'schema': 'yes', 'controller': 'yes', 'authored': 'yes'}))
    two = run(HEALTHY + [c('PodsScheduled', 'False', 'Unschedulable'), c('ReplicasAvailable', 'False', 'Unavailable')])
    check('failing conditions: "2 failing" and how many are healthy', (tile(two, 'Conditions')['text'], tile(two, 'Conditions')['textKey'], tile(two, 'Conditions')['detailKey'], tile(two, 'Conditions')['detailParams']),
          ('2 failing', 'app.blueprints.detail.fact-conditions-failing', 'app.blueprints.detail.fact-conditions-rest', {'healthy': 3, 'total': 5}))
    cv = down['conditionsView']
    check('controller down: the failing conditions lead, each with a message', [(a['type'], a['tone']) for a in cv['attention']], [('Ready', 'failed'), ('ControllerActive', 'failed')])
    check('the platform message and the generated next step are both there', 'the controller has 0 of 1 replicas' in cv['attention'][1]['desc'], True)
    check('fold label says how many are folded', (cv['foldKey'], cv['restCount']), ('app.blueprints.detail.conditions-fold-others', 0))
    conv = run([c('Ready', 'False', 'Creating'), c('Synced', 'True', 'ReconcileSuccess')])
    check('a converging Ready is orange, not red', (conv['conditionsView']['attention'][0]['tone'], tile(conv, 'Conditions')['color']), ('converging', 'orange'))

    # --- compositions ---
    mixed = run(HEALTHY, [comp('a', 'True'), comp('b', 'True'), comp('c', 'False', reason='Unavailable')])
    check('compositions tile counts, says how many are ready and colours the worst', (tile(mixed, 'Compositions')['text'], tile(mixed, 'Compositions')['textParams'], tile(mixed, 'Compositions')['detailParams'], tile(mixed, 'Compositions')['color']),
          ('3 · 2 Ready', {'count': 3, 'ready': 2}, {'converging': 0, 'failing': 1}, 'red'))
    conv_comps = run(HEALTHY, [comp(f'r{i}', 'True') for i in range(6)] + [comp('c', 'False', reason='Creating')])
    check('7 compositions, 6 Ready, 1 converging: "None failing" follows', (tile(conv_comps, 'Compositions')['text'], tile(conv_comps, 'Compositions')['detail'], tile(conv_comps, 'Compositions')['color']),
          ('7 · 6 Ready', '1 is pending. None failing.', 'orange'))
    check('no composition Ready: "none Ready"', tile(run(HEALTHY, [comp('x', 'False', reason='Unavailable')]), 'Compositions')['text'], '1 · none Ready')
    vc = comp('v', 'True'); vc['status']['helmChartVersion'] = '1.3.0'
    lst = docs[('Listy', 'blueprint-detail-compositions')]['spec']['widgetData']['itemTemplate']
    check('a composition row is one line: namespace inline beside the name, the chart version at the end; the version is empty when unknown',
          (sorted((c['namespace'], c['version']) for c in run(HEALTHY, [vc, comp('w', 'True')])['compositions']), lst.get('subPrimaryText'), lst.get('subPrimaryPlacement'), lst.get('trailingText')),
          ([('shop', ''), ('shop', '1.3.0')], '{namespace}', 'inline', '{version}'))
    rows = {c['readyColor']: (c['stateText'], c['stateKey']) for c in conv_comps['compositions']}
    leg = {x['labelParams']['state']: x['label'].split(' ', 1)[1] for x in jq(expr(docs[('Progress', 'blueprint-detail-compositions-rollup')], 'segments'), conv_comps)}
    check('one word for one state: the legend names a state as its rows do, and the row key is the shared state key',
          ({s: w for s, (w, _) in rows.items()}, {s: k for s, (_, k) in rows.items()}), (leg, {'healthy': 'app.shared.composition-state.healthy', 'pending': 'app.shared.composition-state.pending'}))
    check('roll-up: 2 of 3 Ready, red, shown', (mixed['rollup']['show'], mixed['rollup']['percent'], mixed['rollup']['color']), (True, 66, 'red'))
    check('no compositions: no bar, a "none" tile', (out and run(HEALTHY)['rollup']['show'], tile(run(HEALTHY), 'Compositions')['textKey']), (False, 'app.blueprints.detail.fact-compositions-none'))
    unread = run(HEALTHY, compsError=[{'code': 503, 'reason': 'ServiceUnavailable', 'message': 'unavailable'}])
    check('compositions not listed: no bar, a dash and no sentence in the tile', (unread['rollup']['show'], tile(unread, 'Compositions')['text'], tile(unread, 'Compositions').get('detail')), (False, '—', None))
    shared_unread = run(HEALTHY, compsSharedError=[{'code': 503, 'reason': 'ServiceUnavailable', 'message': 'unavailable'}])
    check('shared compositions not read: the same as the list not read (no bar, a dash)', (shared_unread['rollup']['show'], tile(shared_unread, 'Compositions')['text']), (False, '—'))
    denied = run(HEALTHY, compsError=[{'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}])
    comps_c = docs[('Card', 'card-blueprint-detail-compositions')]
    check('compositions: a failed read says try again, a refused read says you cannot see them', ([i['resourceRefId'] for i in jq(expr(comps_c, 'items'), unread)], [i['resourceRefId'] for i in jq(expr(comps_c, 'items'), denied)]),
          (['blueprint-detail-compositions-unread'], ['blueprint-detail-compositions-denied']))

    # --- version ---
    upd = run(HEALTHY, versions=('1.3.0', '1.4.0'))
    check('the version is the fourth fact', [f['title'] for f in upd['facts']], ['Conditions', 'Controller', 'Compositions', 'Version'])
    check('newer version: says so', (tile(upd, 'Version')['text'], tile(upd, 'Version')['detailKey'], tile(upd, 'Version')['detailParams'], tile(upd, 'Version')['color']),
          ('1.3.0', 'app.blueprints.detail.fact-version-update-link', {'latest': '1.4.0', 'changes': '{changes}'}, 'orange'))
    check('newest version: up to date', tile(out, 'Version')['detailKey'], 'app.blueprints.detail.fact-version-current')
    # The live registry could not be read: the catalog alone is the whole index, so "up to date" is not said in green. A 404 (not served) and a
    # read that worked are the controls.
    live_err = run(HEALTHY, catalogLive0Error=[{'code': 503, 'reason': 'ServiceUnavailable', 'message': 'unavailable'}])
    check('live registry unread: the version is gray and says so', (tile(live_err, 'Version')['color'], tile(live_err, 'Version')['detailKey']), ('gray', 'app.blueprints.detail.fact-version-current-unchecked'))
    check('live registry not served (404): no part was ever filled, so up to date is not claimed', (tile(run(HEALTHY, catalogLive0Error=[{'code': 404, 'reason': 'NotFound', 'message': 'x'}]), 'Version')['color'],), ('gray',))
    check('live registry unread, a newer version in the catalog: still says it is available', tile(run(HEALTHY, versions=('1.3.0', '1.4.0'), catalogLive0Error=[{'code': 503, 'reason': 'ServiceUnavailable', 'message': 'unavailable'}]), 'Version')['detailKey'], 'app.blueprints.detail.fact-version-update-link')
    check('no catalog entry: the version alone', (tile(run(HEALTHY, versions=()), 'Version')['text'], 'detailKey' in tile(run(HEALTHY, versions=()), 'Version')), ('1.3.0', False))

    # --- the widgets that read it ---
    create = docs[('Button', 'blueprint-detail-create')]
    check('Create is disabled from the verdict', jq(expr(create, 'disabled'), down), True)
    check('Create is enabled when the controller runs', jq(expr(create, 'disabled'), out), False)
    check('the button reads Create composition', create['spec']['widgetData']['label'], 'Create composition')
    page = docs[('Flex', 'page-blueprint-detail')]
    mounted = [i['resourceRefId'] for i in jq(expr(page, 'items'), out)]
    check('the verdict card sits between the header and the grid', mounted, ['blueprint-detail-page-header', 'card-blueprint-detail-verdict', 'blueprint-detail-grid'])
    conds_card = docs[('Card', 'card-blueprint-detail-conditions')]
    check('conditions card: the headline and the fold when all is well', [i['resourceRefId'] for i in jq(expr(conds_card, 'items'), out)], ['listy-blueprint-detail-conditions-summary', 'collapse-blueprint-detail-conditions-rest'])
    summ = docs[('Listy', 'blueprint-detail-conditions-summary')]
    row1 = lambda o: jq(expr(summ, 'dataSource'), o)[0]
    check('conditions headline: a check before "4 of 4 healthy", green', (row1(out)['titleKey'], row1(out)['titleParams'], row1(out)['icon'], row1(out)['tone']), ('app.blueprints.detail.fact-conditions-verdict', {'healthy': 3, 'total': 3}, 'fa-check', 'success'))
    sick2 = run(HEALTHY + [c('PodsScheduled', 'False', 'Unschedulable')])
    # The headline carries its English sentence as the literal, so a catalog without the key (an older frontend) still reads it.
    check('conditions headline: the English literal beside the key (healthy, failing, converging)', (row1(out)['title'], row1(sick2)['title'], row1(conv)['title']),
          ('3 of 3 healthy', '1 failing, 3 healthy', '1 needs attention, 1 healthy'))
    check('conditions headline: a cross and the failing and healthy counts, red; a converging one is a warning', (row1(sick2)['titleKey'], row1(sick2)['titleParams'], row1(sick2)['icon'], row1(sick2)['tone'], row1(conv)['tone']),
          ('app.blueprints.detail.conditions-summary-failing', {'count': 1, 'healthy': 3}, 'fa-xmark', 'danger', 'warning'))
    check('the conditions that need attention carry a cross, a clock or a question mark', (sick2['conditionsView']['attention'][0]['icon'], conv['conditionsView']['attention'][0]['icon']), ('fa-xmark', 'fa-clock'))
    check('conditions card: the failing list and the fold when both', [i['resourceRefId'] for i in jq(expr(conds_card, 'items'), run(HEALTHY + [c('ChartImagesRecorded', 'False', 'TooManyImages')]))],
          ['listy-blueprint-detail-conditions-summary', 'listy-blueprint-detail-conditions-attention', 'collapse-blueprint-detail-conditions-rest'])
    # Since when (portal#551): each condition says how long it has been in its state, as the composition page's
    # list does: the browser writes the {date:<ISO>} token as a relative time with the full date on hover.
    at = lambda **kw: dict(c(kw.pop('t'), kw.pop('s'), kw.pop('r', ''), kw.pop('m', '')), **kw)
    timed = run([at(t='Ready', s='True', r='Available', lastTransitionTime='2026-12-20T08:00:00Z'),
                 at(t='Synced', s='True', r='ReconcileSuccess', lastTransitionTime='2026-12-21T09:30:00Z'),
                 at(t='PodsScheduled', s='False', r='Unschedulable', lastTransitionTime='2026-12-22T10:15:00Z'),
                 at(t='SchemaFullyEnforced', s='False', r='SchemaNotEnforced', lastTransitionTime='2026-12-19T07:00:00Z'),
                 c('ControllerActive', 'True', 'Available')])
    cvt = timed['conditionsView']
    every = {r['type']: r['since'] for r in cvt['attention'] + cvt['hints'] + cvt['rest']}
    check('since: every condition, wherever it is listed, carries its last transition as a date token (none where the object has none)', every,
          {'Ready': '{date:2026-12-20T08:00:00Z}', 'Synced': '{date:2026-12-21T09:30:00Z}', 'PodsScheduled': '{date:2026-12-22T10:15:00Z}',
           'SchemaFullyEnforced': '{date:2026-12-19T07:00:00Z}', 'ControllerActive': ''})
    check('since: a failing condition is among the attention rows, with its token', [(a['type'], a['since']) for a in cvt['attention'] if a['type'] == 'PodsScheduled'], [('PodsScheduled', '{date:2026-12-22T10:15:00Z}')])
    check('since: a transition time that is not a string gives no token', [r['since'] for r in run([at(t='Ready', s='True', r='Available', lastTransitionTime=12), c('Synced', 'True', 'ReconcileSuccess')])['conditionsView']['rest']], ['', ''])
    check('since: an attention row reads "Type · State · <since>", the since part left out when there is none',
          ([a['head'] for a in cvt['attention'] if a['type'] == 'PodsScheduled'], [a['head'] for a in run([c('Ready', 'False', 'Unavailable')])['conditionsView']['attention']]),
          (['PodsScheduled · False · {date:2026-12-22T10:15:00Z}'], ['Ready · False']))
    check('since: the attention list draws that line', docs[('Listy', 'blueprint-detail-conditions-attention')]['spec']['widgetData']['itemTemplate']['primaryText'], '{head}')
    rest_tpl = docs[('Collapse', 'blueprint-detail-conditions-rest')]['spec']['widgetData']['itemTemplate']
    check('since: the folded rows draw it beside the state word', (rest_tpl.get('subSecondaryText'), rest_tpl.get('secondaryText')), ('{since}', '{status}'))
    comps_card = docs[('Card', 'card-blueprint-detail-compositions')]
    check('compositions card: the roll-up bar leads the list', [i['resourceRefId'] for i in jq(expr(comps_card, 'items'), mixed)],
          ['progress-blueprint-detail-compositions-rollup', 'blueprint-detail-compositions'])
    check('compositions card: its count sits on the card', (jq(expr(comps_card, 'extraKey'), mixed), jq(expr(comps_card, 'extraParams'), mixed), jq(expr(comps_card, 'extraKey'), run(HEALTHY))),
          ('app.blueprints.detail.fact-compositions-count', {'count': 3}, ''))
    seg = lambda o: [(x['label'], x['color'], round(x['percent']), x['labelKey'], x['labelParams']) for x in jq(expr(docs[('Progress', 'blueprint-detail-compositions-rollup')], 'segments'), o)]
    check('the roll-up bar is one bar in parts with a legend, one entry per state present, named as the row names it', (seg(mixed), seg(conv_comps)), ([('2 Ready', 'green', 67, 'app.blueprints.detail.rollup-state', {'count': 2, 'state': 'healthy'}), ('1 Not ready', 'red', 33, 'app.blueprints.detail.rollup-state', {'count': 1, 'state': 'failed'})],
           [('6 Ready', 'green', 86, 'app.blueprints.detail.rollup-state', {'count': 6, 'state': 'healthy'}), ('1 Pending', 'orange', 14, 'app.blueprints.detail.rollup-state', {'count': 1, 'state': 'pending'})]))
    check('compositions card: no bar and no empty list for none, it says nothing runs yet', [i['resourceRefId'] for i in jq(expr(comps_card, 'items'), run(HEALTHY))], ['blueprint-detail-compositions-none'])
    fld = docs[('Listy', 'blueprint-detail-facts')]
    fl = fld['spec']
    link = fl['widgetData']['itemTemplate']['subPrimaryTextLinks']
    act = jq(expr(fld, 'actions'), {'namespace': 'krateo-system', 'name': 'shop', 'latestVersion': '1.4.0'})
    check('"See what changes" is a caption link that runs the impact preview (this page with ?to=<latest>), its text a catalog key',
          (link, act['navigate'], fl['widgetData']['actions']['navigate'][0]['id']),
          ([{'token': 'changes', 'label': 'See what changes', 'labelKey': 'app.blueprints.detail.fact-version-see-changes', 'actionId': 'preview'}],
           [{'id': 'preview', 'type': 'navigate', 'path': '/blueprints/krateo-system/shop?to=1.4.0'}], 'preview'))
    check('the Metadata card (internal labels, uid) is gone', ('Card', 'card-blueprint-detail-metadata') in docs, False)


    # --- "What it creates" claims only what was recorded ---
    def contents(conds, ct):
        d = cd(conds)
        if ct is not None:
            d['status']['contents'] = ct
        return jq(ra, {'name': 'shop', 'namespace': 'krateo-system', 'compdef': d, 'operators': {'entries': {}}, 'catalog': {'entries': {}}, 'comps': {'items': []}})['contents']
    check('rendered with no resources: says so', contents(HEALTHY, {'chartVersion': '1.3.0', 'kinds': []})['state'], 'empty')
    check('a contents object with no kinds is not a render result: not available', contents(HEALTHY, {'chartVersion': '1.3.0'})['state'], 'none')
    unload = [c('Ready', 'False', 'ChartUnreadable'), c('Synced', 'True', 'ReconcileSuccess')]
    check('chart cannot be loaded: "could not be read", never "creates nothing"', (contents(unload, {'chartVersion': '1.3.0', 'kinds': []})['state'], contents(unload, {'chartVersion': '1.3.0', 'kinds': []})['title']), ('unknown', 'Could not be read.'))
    check('a recorded list stays', contents(unload, {'chartVersion': '1.3.0', 'kinds': [{'kind': 'Deployment', 'apiVersion': 'apps/v1', 'count': 1}]})['state'], 'known')
    check('no contents at all: not available', contents(HEALTHY, None)['state'], 'none')
    check('the controller being down does not change a rendered empty list', contents([c('Ready', 'False', 'Unavailable'), c('ControllerActive', 'False', 'ControllerNotRunning')], {'chartVersion': '1.3.0', 'kinds': []})['state'], 'empty')
    # --- Create's reason ---
    reason = expr(create, 'disabledReasonKey')
    check('Create explains itself: controller or failed', (jq(reason, down), jq(reason, run([c('Ready', 'False', 'ChartUnreadable')]))),
          ('app.blueprints.detail.create-blocked-controller', 'app.blueprints.detail.create-blocked-failed'))
    # --- what core-provider really writes for a controller that is rolling out or has been lost (ControllerActive stays True: replicas are declared) ---
    creating = run([c('Ready', 'False', 'Creating', 'rolling out'), c('Synced', 'True', 'ReconcileSuccess'), c('ControllerActive', 'True', 'Running')])
    lost = run([c('Ready', 'False', 'ControllerNotRunning', 'ImagePullBackOff'), c('Synced', 'True', 'ReconcileSuccess'), c('ControllerActive', 'True', 'Running')])
    check('Ready False/Creating: not healthy, so Create is disabled with the "still setting up" reason (the CRD may not be Established yet)',
          (creating['verdict']['state'], creating['verdict']['createBlocked'], jq(reason, creating)), ('installing', True, 'app.blueprints.detail.create-blocked-installing'))
    # --- a blueprint whose controller is waking up can be used: Create stays on while a controller that is allowed to rest wakes up ---
    # (Ready False/Creating, ControllerActive True, the kind already generated); a first installation, a controller that is not running, and a blueprint with no
    # scale-to-zero stay blocked. core-provider keeps the CRD served during the wake and accepts a second create, which waits.
    SYN = c('Synced', 'True', 'ReconcileSuccess')
    wake = lambda conds, **kw: run(conds, compdef=cd(conds, **kw))
    waking = wake([c('Ready', 'False', 'Creating', 'waking'), SYN, c('ControllerActive', 'True', 'Running')], scale_to_zero=True)
    check('waking (scale to zero, Creating, controller active, kind generated): Create stays usable, the pill still reads installing',
          (waking['verdict']['state'], waking['verdict']['createBlocked']), ('installing', False))
    check('first installation (no generated kind yet): still blocked',
          wake([c('Ready', 'False', 'Creating', 'first'), SYN, c('ControllerActive', 'True', 'Running')], scale_to_zero=True, api_version='')['verdict']['createBlocked'], True)
    check('waking for more than two minutes (ControllerNotRunning): blocked',
          wake([c('Ready', 'False', 'ControllerNotRunning', 'pod does not start'), SYN, c('ControllerActive', 'True', 'Running')], scale_to_zero=True)['verdict']['createBlocked'], True)
    check('cannot be scaled up (ControllerActive False/Unavailable): blocked',
          wake([c('Ready', 'False', 'Unavailable'), SYN, c('ControllerActive', 'False', 'Unavailable')], scale_to_zero=True)['verdict']['createBlocked'], True)
    check('resting (Ready True, ControllerActive False/ScaledToZero): usable',
          wake([c('Ready', 'True', 'ScaledToZero'), SYN, c('ControllerActive', 'False', 'ScaledToZero')], scale_to_zero=True)['verdict']['createBlocked'], False)
    check('an ordinary blueprint (no scale-to-zero field) that is Creating: blocked, as before',
          wake([c('Ready', 'False', 'Creating', 'rolling out'), SYN, c('ControllerActive', 'True', 'Running')])['verdict']['createBlocked'], True)
    check('scale to zero declared false and Creating: blocked',
          wake([c('Ready', 'False', 'Creating', 'rolling out'), SYN, c('ControllerActive', 'True', 'Running')], scale_to_zero=False)['verdict']['createBlocked'], True)
    check('Creating but ControllerActive is not True (no answer yet): blocked',
          wake([c('Ready', 'False', 'Creating', 'x'), SYN], scale_to_zero=True)['verdict']['createBlocked'], True)
    dep = lambda n: {'kind': 'Deployment', 'spec': {'replicas': 1}, 'status': {'readyReplicas': n}}
    up = run(HEALTHY, ctrlDeploy=dep(1))
    check('a running controller says how many pods are ready, on which cluster (the tile is never bare)', (tile(up, 'Controller')['text'], tile(up, 'Controller')['detail'], tile(up, 'Controller')['detailKey'], tile(up, 'Controller')['detailParams']),
          ('Running', '1 of 1 pods ready on This platform (hub).', 'app.blueprints.detail.fact-controller-pods-hub', {'ready': 1, 'desired': 1}))
    lost_pods = run([c('Ready', 'False', 'ControllerNotRunning', 'ImagePullBackOff'), c('Synced', 'True', 'ReconcileSuccess'), c('ControllerActive', 'True', 'Running')], ctrlDeploy=dep(0))
    check('a lost controller shows the pods too, not the condition message', (tile(lost_pods, 'Controller')['text'], tile(lost_pods, 'Controller')['detail']), ('Not running', '0 of 1 pods ready on This platform (hub).'))
    check('a controller that is rolling out is "Starting", not "Running"', (tile(creating, 'Controller')['text'], tile(creating, 'Controller')['color']), ('Starting', 'orange'))
    check('a controller lost for good (ControllerNotRunning) is "Not running" in red, though ControllerActive is True; the verdict, the tile and Create agree',
          (tile(lost, 'Controller')['text'], tile(lost, 'Controller')['color'], tile(lost, 'Controller').get('detail'), lost['verdict']['type'], lost['verdict']['createBlocked'], lost['verdict']['controllerDown']),
          ('Not running', 'red', None, 'danger', True, True))  # the full message is the Conditions card's, not repeated in the tile
    # --- a failed definition keeps what a failing blueprint most needs: the Status facts, the Conditions card, and a disabled Create that says why ---
    page_items = lambda o: [i['resourceRefId'] for i in jq(expr(docs[('Flex', 'page-blueprint-detail')], 'items'), o)]
    right_items = lambda o: [i['resourceRefId'] for i in jq(expr(docs[('Flex', 'blueprint-detail-col-right')], 'items'), o)]
    check('failed definition: the red notice, then the Status card; no failed-line paragraph', [r for r in page_items(lost) if r in ('alert-blueprint-detail-definition-failed', 'card-blueprint-detail-verdict', 'blueprint-detail-failed-line')],
          ['alert-blueprint-detail-definition-failed', 'card-blueprint-detail-verdict'])
    check('failed definition: all four facts, the Conditions one first ("1 failing")', [f['title'] for f in lost['facts']], ['Conditions', 'Controller', 'Compositions', 'Version'])
    lost_about = dict(lost, about={'show': True, 'rows': []})
    check('failed definition: the right column holds the evidence, then About; the Conditions card stands on the left, above Versions (no evidence card, no inputs: the sparse case)', (right_items(lost_about)[0], right_items(lost_about)[-1], 'card-blueprint-detail-about' in [i['resourceRefId'] for i in jq(expr(docs[('Flex', 'blueprint-detail-col-left')], 'items'), lost_about)]), ('card-blueprint-detail-evidence', 'card-blueprint-detail-about', False))
    left_items = lambda o: [i['resourceRefId'] for i in jq(expr(docs[('Flex', 'blueprint-detail-col-left')], 'items'), o)]
    check('failed definition: the Conditions card stands on the left, above the controller card and Versions, and not in the right column', (left_items(lost_about)[-3:], 'card-blueprint-detail-conditions' in right_items(lost_about)), (['card-blueprint-detail-conditions', 'card-blueprint-controller', 'card-blueprint-detail-info'], False))
    calm, attn = {'conditionsView': {'attentionCount': 0}}, {'conditionsView': {'attentionCount': 2}}
    check('the Versions card ends the wide left column and never stands in the right one (the two columns end together)', (left_items(calm)[-1], 'card-blueprint-detail-info' in right_items(calm), 'card-blueprint-detail-info' in right_items(attn)), ('card-blueprint-detail-info', False, False))
    check('failed definition: Create is drawn, disabled, and says the controller is not running', (lost['verdict']['createBlocked'], jq(reason, lost)), (True, 'app.blueprints.detail.create-blocked-controller'))
    check('the Status card under the notice holds the facts only (the notice already says the sentence)', [i['resourceRefId'] for i in jq(expr(docs[('Card', 'card-blueprint-detail-verdict')], 'items'), lost)], ['listy-blueprint-detail-facts'])
    check('Create carries a literal reason beside the key', bool(create['spec']['widgetData'].get('disabledReason')), True)

    # the verdict row shows its sentence and meaning through the keys the RESTAction emits beside the literals
    vt = docs[('Paragraph', 'blueprint-detail-verdict-title')]
    vm = docs[('Paragraph', 'blueprint-detail-verdict-meaning')]
    check('the verdict is the first line, coloured by its state, and reads its key from the data', (jq(expr(vt, 'textKey'), down), jq(expr(vt, 'type'), down), jq(expr(vt, 'type'), out), jq(expr(vt, 'type'), conv), jq(expr(vm, 'textKey'), down)),
          ('app.blueprints.detail.verdict-blocked', 'danger', 'success', 'warning', 'app.blueprints.detail.verdict-meaning-blocked'))
    vcard = docs[('Card', 'card-blueprint-detail-verdict')]
    check('the Status card has no eyebrow title; a healthy one has no meaning line; a failed definition keeps the facts only, unless its controller does not run: then what that means for new and existing compositions stays',
          ('title' in vcard['spec']['widgetData'], [i['resourceRefId'] for i in jq(expr(vcard, 'items'), out)], [i['resourceRefId'] for i in jq(expr(vcard, 'items'), run([c('Ready', 'True', 'Available'), c('ControllerActive', 'False', 'ControllerNotRunning', 'x')]))], [i['resourceRefId'] for i in jq(expr(vcard, 'items'), {'definitionAlert': {'title': 'x'}, 'verdict': down['verdict']})],
           [i['resourceRefId'] for i in jq(expr(vcard, 'items'), {'definitionAlert': {'title': 'x'}, 'verdict': dict(down['verdict'], state='failed')})]),
          (False, ['paragraph-blueprint-detail-verdict-title', 'listy-blueprint-detail-facts'], ['paragraph-blueprint-detail-verdict-title', 'paragraph-blueprint-detail-verdict-meaning', 'listy-blueprint-detail-facts'], ['paragraph-blueprint-detail-verdict-title', 'paragraph-blueprint-detail-verdict-meaning', 'listy-blueprint-detail-facts'], ['listy-blueprint-detail-facts']))
    check('a failed definition still shows its certification evidence', run([c('Ready', 'False', 'ControllerNotRunning', 'x'), c('ControllerActive', 'False', 'ControllerNotRunning', 'x')])['evidence']['show'], True)
    check('the facts tiles do not navigate (a clickable tile keeps antd\'s frame)', 'navigateTo' in docs[('Listy', 'blueprint-detail-facts')]['spec']['widgetData']['itemTemplate'], False)
    out = run([c('Ready', 'True', 'Available')])
    check('the verdict carries its keys beside the literals', (out['verdict']['titleKey'], out['verdict']['descriptionKey']), ('app.blueprints.detail.verdict-ready', ''))  # a healthy blueprint says one sentence: the meaning line added nothing

    # one filled button on the page: Create composition; Ask Agentiko is the default style
    check('Ask Agentiko is not filled, Create composition is', (docs[('Button', 'blueprint-detail-ask-agentiko')]['spec']['widgetData'].get('type'), docs[('Button', 'blueprint-detail-create')]['spec']['widgetData'].get('type')), ('default', 'primary'))

    print('FAIL' if bad else 'ok', f'({len(bad)} failure(s))')
    return len(bad)


if __name__ == '__main__':
    sys.exit(main())
