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
import re as regex
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CHART = os.environ.get('BLUEPRINTS_CHART') or os.path.join(ROOT, 'helm', 'blueprints-page')
JQ = os.environ.get('JQ', 'jq')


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
    proc = subprocess.run([JQ, '-c', prog], input=json.dumps(data), capture_output=True, text=True, check=False)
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
           c('SchemaFullyEnforced', 'False', 'ConstraintsNotEnforced')]


def cd(conds, version='1.3.0'):
    return {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition',
            'metadata': {'name': 'shop', 'namespace': 'krateo-system', 'creationTimestamp': '2026-12-01T00:00:00Z'},
            'spec': {'chart': {'repo': 'shop', 'version': version}},
            'status': {'apiVersion': 'composition.krateo.io/v1-3-0', 'kind': 'Shop', 'resource': 'shops', 'conditions': conds}}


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
                'catalog': {'entries': {'shop': [{'version': v} for v in versions]}}, 'comps': {'items': list(comps)}}
        data.update(extra)
        return jq(ra, data)

    def tile(out, title):
        return next(f for f in out['facts'] if f['title'] == title)

    # --- the verdict ---
    out = run(HEALTHY, [comp('a', 'True'), comp('b', 'True')])
    check('healthy: verdict ready, success, Create enabled', (out['verdict']['state'], out['verdict']['type'], out['verdict']['createBlocked']), ('ready', 'success', False))
    check('healthy: the verdict names its catalog keys', (out['verdict']['titleKey'], out['verdict']['descriptionKey']),
          ('app.blueprints.detail.verdict-ready', 'app.blueprints.detail.verdict-meaning-ready'))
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
    gone = jq(ra, {'name': 'shop', 'namespace': 'krateo-system', 'compdef': {}, 'catalog': {'entries': {}}, 'comps': {'items': []}})
    check('no definition read: unknown, nothing disabled by a guess', (gone['verdict']['state'], gone['verdict']['createBlocked']), ('unknown', False))

    # --- the checklist ---
    check('healthy: the False informational condition is not a problem', (out['conditionsView']['attentionCount'], out['conditionsView']['restCount']), (0, 4))
    check('healthy: tile reads 4 of 4 healthy', (tile(out, 'Conditions')['textParams'], tile(out, 'Conditions')['color']), ({'healthy': 4, 'total': 4}, 'green'))
    cv = down['conditionsView']
    check('controller down: the failing conditions lead, each with a message', [(a['type'], a['tone']) for a in cv['attention']], [('Ready', 'failed'), ('ControllerActive', 'failed')])
    check('the platform message is the row text, the next step is a separate line', 'the controller has 0 of 1 replicas' in cv['attention'][1]['desc'], True)
    # THE NEXT STEP BY CODE: a condition's (type, status, reason) names the catalog key of its next-step sentence; core-provider's own
    # English action is the fallback line, used alone for a code the chart has no key for. Every row of the generated table is keyed.
    tpl = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'helm', 'blueprints-page', 'templates', '_reason-actions.tpl')).read()
    table = json.loads(regex.search(r'def cdReasonActions: (\{.*?\});\s*def ', tpl, regex.S).group(1).replace('\\u0027', "'"))
    keyed, bad_rows = 0, []
    for ctype, sts in table.items():
        for st, rs in sts.items():
            for reason, v in rs.items():
                if not v.get('action'):
                    continue
                row = run([c(ctype, st, reason, 'm')])['conditionsView']
                hit = [a for a in row['attention'] if a['type'] == ctype]  # the rest group lists no next step (healthy/informational rows)
                if not hit:
                    continue
                want = 'app.blueprints.next-step.' + '-'.join(regex.sub(r'(?<!^)(?=[A-Z])', '-', x).lower() if x[:1].isupper() else x.lower() for x in (ctype, st, reason))
                if hit[0]['hintKey'] != want or not hit[0]['hint']:
                    bad_rows.append((ctype, st, reason, hit[0]['hintKey']))
                keyed += 1
    check('every generated next step is keyed by type, status and reason, and keeps the English fallback', (bad_rows, keyed > 25), ([], True))
    unk = run([c('Ready', 'False', 'SomethingNew2031', 'm')])['conditionsView']['attention'][0]
    check('a code the chart has no key for has no key and no invented text', (unk['hintKey'], unk['hint']), ('', ''))
    dup = run([c('Ready', 'True', 'ScaledToZero'), c('ControllerActive', 'False', 'Unavailable', 'm')])['conditionsView']['attention'][0]
    check('the same reason under another condition is another row', dup['hintKey'], 'app.blueprints.next-step.controller-active-false-unavailable')
    check('fold label says how many are folded', (cv['foldKey'], cv['restCount']), ('app.blueprints.detail.conditions-fold-rest', 0))
    conv = run([c('Ready', 'False', 'Creating'), c('Synced', 'True', 'ReconcileSuccess')])
    check('a converging Ready is orange, not red', (conv['conditionsView']['attention'][0]['tone'], tile(conv, 'Conditions')['color']), ('converging', 'orange'))

    # --- compositions ---
    mixed = run(HEALTHY, [comp('a', 'True'), comp('b', 'True'), comp('c', 'False', reason='Unavailable')])
    check('compositions tile counts and colours the worst', (tile(mixed, 'Compositions')['textParams'], tile(mixed, 'Compositions')['detailParams'], tile(mixed, 'Compositions')['color']),
          ({'count': 3}, {'ready': 2, 'other': 1}, 'red'))
    check('roll-up: 2 of 3 Ready, red, shown', (mixed['rollup']['show'], mixed['rollup']['percent'], mixed['rollup']['color']), (True, 66, 'red'))
    check('no compositions: no bar, a "none" tile', (out and run(HEALTHY)['rollup']['show'], tile(run(HEALTHY), 'Compositions')['textKey']), (False, 'app.blueprints.detail.fact-compositions-none'))
    unread = run(HEALTHY, compsError=[{'message': 'forbidden'}])
    check('compositions not listed: no bar, and not "none"', (unread['rollup']['show'], tile(unread, 'Compositions')['detailKey']), (False, 'app.blueprints.detail.fact-compositions-unread'))

    # --- version ---
    upd = run(HEALTHY, versions=('1.3.0', '1.4.0'))
    check('newer version: the tile says so and opens the preview', (tile(upd, 'Version')['text'], tile(upd, 'Version')['detailParams'], tile(upd, 'Version')['route']),
          ('1.3.0', {'latest': '1.4.0'}, '/blueprints/krateo-system/shop?to=1.4.0'))
    check('current version: up to date, no route', ('route' in tile(out, 'Version'), tile(out, 'Version')['detailKey']), (False, 'app.blueprints.detail.fact-version-current'))

    # --- the widgets that read it ---
    create = docs[('Button', 'blueprint-detail-create')]
    check('Create is disabled from the verdict', jq(expr(create, 'disabled'), down), True)
    check('Create is enabled when the controller runs', jq(expr(create, 'disabled'), out), False)
    check('the button reads Create composition', create['spec']['widgetData']['label'], 'Create composition')
    page = docs[('Flex', 'page-blueprint-detail')]
    mounted = [i['resourceRefId'] for i in jq(expr(page, 'items'), out)]
    check('the verdict card sits between the header and the grid', mounted, ['blueprint-detail-page-header', 'card-blueprint-detail-verdict', 'blueprint-detail-grid'])
    conds_card = docs[('Card', 'card-blueprint-detail-conditions')]
    check('conditions card: only the fold when all is well', [i['resourceRefId'] for i in jq(expr(conds_card, 'items'), out)], ['collapse-blueprint-detail-conditions-rest'])
    check('conditions card: the failing list and the fold when both', [i['resourceRefId'] for i in jq(expr(conds_card, 'items'), run(HEALTHY + [c('ChartImagesRecorded', 'False', 'TooManyImages')]))],
          ['listy-blueprint-detail-conditions-attention', 'collapse-blueprint-detail-conditions-rest'])
    comps_card = docs[('Card', 'card-blueprint-detail-compositions')]
    check('compositions card: the bar leads when there are compositions', [i['resourceRefId'] for i in jq(expr(comps_card, 'items'), mixed)],
          ['progress-blueprint-detail-compositions-rollup', 'blueprint-detail-compositions'])
    check('compositions card: no bar for none', [i['resourceRefId'] for i in jq(expr(comps_card, 'items'), run(HEALTHY))], ['blueprint-detail-compositions'])
    meta = docs[('Descriptions', 'descriptions-blueprint-detail-metadata')]
    rows = jq(expr(meta, 'items'), {'detail': {'metadata': {'namespace': 'n', 'uid': 'u', 'labels': {'krateo.io/x': 'y'}}}})
    check('internal labels are not on the page', [r['label'] for r in rows], ['Namespace', 'UID'])

    # --- the roll-up caption: the catalog message `rollup-label` ("{ready} Ready, {other} not ready") must be given both numbers ---
    import re
    bar = docs[('Progress', 'blueprint-detail-compositions-rollup')]
    message = '{ready} Ready, {other} not ready'   # the EN catalog entry of app.blueprints.detail.rollup-label (frontend)
    check('roll-up: the bar names that key', bar['spec']['widgetData']['labelKey'], 'app.blueprints.detail.rollup-label')
    for label, comps_in, want in (('1 ready, 1 drifting', [comp('a', 'True'), comp('b', 'True', 'False')], '1 Ready, 1 not ready'),
                                  ('all ready', [comp('a', 'True'), comp('b', 'True')], '2 Ready, 0 not ready')):
        params = jq(expr(bar, 'labelParams'), run(HEALTHY, comps_in))
        filled = re.sub(r'\{(\w+)\}', lambda m: str(params.get(m.group(1), m.group(0))), message)
        check(f'roll-up caption, {label}: every placeholder gets its number', filled, want)

    # --- "What it creates" claims only what was recorded ---
    def contents(conds, ct):
        d = cd(conds)
        if ct is not None:
            d['status']['contents'] = ct
        return jq(ra, {'name': 'shop', 'namespace': 'krateo-system', 'compdef': d, 'catalog': {'entries': {}}, 'comps': {'items': []}})['contents']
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
    check('Create carries a literal reason beside the key', bool(create['spec']['widgetData'].get('disabledReason')), True)

    print('FAIL' if bad else 'ok', f'({len(bad)} failure(s))')
    return len(bad)


if __name__ == '__main__':
    sys.exit(main())
