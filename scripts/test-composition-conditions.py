#!/usr/bin/env python3
"""A composition's conditions are coloured by what they mean, and a paused one says so, over the chart's OWN jq.

UX review round 3: a paused composition showed Ready=True in green and Synced=False in red, both
ReconcilePaused, which read as broken. Approved mockup: https://claude.ai/artifact/2DzX7yxTtVAb72mTgs1YE7
(section 1, and 1b option A for the note). This runs the shipped expressions of
list-composition-detail-conditions (row `tone`), paragraph composition-detail-paused (the note) and
card-composition-detail-health (whether the note leads the card) over:

  paused (the demo cluster acme-feedback-controller)   both rows `paused`; the note says since when
  healthy                                         Available / ReconcileSuccess -> healthy
  converging                                      Ready=False Creating (core-provider policy run C4) -> converging, never failed
  failing                                         Synced=False ReconcileError, Workload=False -> failed
  not observed                                    Ready=Unknown -> unknown (gray)
A control: colouring by the raw status again must fail the paused case.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import json
import os
import re
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.environ.get('COMPOSITIONS_CHART') or os.path.join(os.path.dirname(HERE), 'helm', 'compositions-page')
JQ = os.environ.get('JQ', 'jq')


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        out = subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout
    return [d for d in yaml.safe_load_all(out) if isinstance(d, dict)]


def expr(doc, for_path):
    e = next(t['expression'] for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == for_path).strip()
    assert e.startswith('${') and e.endswith('}'), e[:40]
    return e[2:-1]


def jq(prog, data):
    proc = subprocess.run(_jqprog.argv(JQ, prog), input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr.strip())
    return json.loads(proc.stdout)


def c(type_, status, reason, at='2026-11-04T10:10:16Z', message=''):
    return {'type': type_, 'status': status, 'reason': reason, 'lastTransitionTime': at, 'message': message}


PAUSED = [c('Ready', 'True', 'ReconcilePaused'), c('Synced', 'False', 'ReconcilePaused')]
ROWS = [
    ('paused', PAUSED, [('Ready', 'paused'), ('Synced', 'paused')]),
    ('healthy', [c('Ready', 'True', 'Available'), c('Synced', 'True', 'ReconcileSuccess')], [('Ready', 'healthy'), ('Synced', 'healthy')]),
    ('converging', [c('Ready', 'False', 'Creating', message='1 of 2 managed children are not ready'),
                    c('Synced', 'True', 'ReconcileSuccess')], [('Ready', 'converging'), ('Synced', 'healthy')]),
    # Ready and Workload False are red; every other condition is drawn by core-provider's own weight (Synced=False ReconcileError is a warning, orange).
    ('failing', [c('Ready', 'True', 'Available'), c('Synced', 'False', 'ReconcileError'),
                 c('Workload', 'False', 'Unhealthy')], [('Ready', 'healthy'), ('Synced', 'warning'), ('Workload', 'failed')]),
    ('release failed', [c('Ready', 'False', 'ReleaseFailed'), c('Synced', 'True', 'ReconcileSuccess')], [('Ready', 'failed'), ('Synced', 'healthy')]),
    # core-provider #828: Ready=False/Degraded is converging (orange), never failed (red).
    ('degraded by the chart', [c('Ready', 'False', 'Degraded', message='cache: 0 of 2 replicas ready'), c('Synced', 'True', 'ReconcileSuccess')],
     [('Ready', 'converging'), ('Synced', 'healthy')]),
    ('not observed', [c('Ready', 'Unknown', 'NotObserved')], [('Ready', 'unknown')]),
    # core-provider #821 (COMPOSITION_CONTROLLER_RBAC_GRANT=wait): the grant is not in place, so the controller cannot say whether the
    # chart renders and leaves the running release as it is. Both Unknown: gray, never red.
    ('grant not settled', [c('Ready', 'Unknown', 'GrantNotSettled', message='the grant has been pending for 6m'),
                           c('ChartRenderable', 'Unknown', 'GrantNotSettled'), c('Synced', 'True', 'ReconcileSuccess')],
     [('ChartRenderable', 'info'), ('Ready', 'unknown'), ('Synced', 'healthy')]),
    # Core-provider's own weight decides every condition that is not Ready or Workload: a False with no row there is info (gray), never red.
    ('false with no row', [c('Ready', 'True', 'Available'), c('Synced', 'True', 'ReconcileSuccess'), c('Mystery', 'False', 'Odd')],
     [('Mystery', 'info'), ('Ready', 'healthy'), ('Synced', 'healthy')]),
    ('three that matter lead', [c('Zeta', 'True', 'Fine'), c('Workload', 'False', 'Unhealthy'), c('Synced', 'True', 'ReconcileSuccess'), c('Ready', 'True', 'Available'), c('Alpha', 'True', 'Fine')],
     [('Alpha', 'healthy'), ('Ready', 'healthy'), ('Synced', 'healthy'), ('Workload', 'failed'), ('Zeta', 'healthy')]),
]

# The page the approved drawing shows: Ready failed, Synced and two more in trouble, then the ones that need nothing or could not be checked.
DRAWN = [c('Ready', 'False', 'ReleaseFailed', message='release orders-db failed: timed out waiting for the condition'),
         c('Synced', 'False', 'ReconcileError', message='the last reconcile failed and will be retried'),
         c('ChartRenderable', 'False', 'TemplateRefused', message='template refused: orders-db/templates/networkpolicy.yaml'),
         c('FieldsDeclared', 'False', 'UndeclaredFields', message='Deployment/orders-api: spec.template.spec.extraField'),
         c('ObjectsChecked', 'Unknown', 'NotChecked', message='ConfigMap/orders-config could not be checked: its kind has no published schema'),
         c('ApiResolved', 'True', 'Resolved')]


def main():
    docs = render()
    by = {(d['kind'], d['metadata']['name']): d for d in docs}
    lst = by[('Listy', 'list-composition-detail-conditions')]
    col = by[('Collapse', 'composition-detail-conditions-rest')]
    rows_prog = expr(lst, 'dataSource')
    rest_prog = expr(col, 'items')
    note_prog = expr(by[('Paragraph', 'composition-detail-paused')], 'textParams')
    card = by[('Card', 'card-composition-detail-health')]
    items_prog = expr(card, 'items')
    color = lst['spec']['widgetData']['itemTemplate']['color']
    bad = []

    def check(label, got, want):
        if got != want:
            bad.append(label)
            print(f'FAIL {label}: got {got!r}, want {want!r}')

    def split(conds, workload=None):
        data = {'conditions': conds}
        if workload is not None:
            data['workloadHealthy'] = workload
        top = jq(rows_prog, data)
        folds = jq(rest_prog, data)
        return top, (folds[0]['dataSource'] if folds else []), folds

    told = {'rollout': {'phase': 'failed', 'stages': []}, 'failure': {'message': 'boom', 'lastError': ''}}
    failing = [c('Ready', 'False', 'InstallFailing', message='boom'), c('Synced', 'False', 'ReconcileError', message='other')]
    row = {r['type']: r for r in jq(rows_prog, {'conditions': failing, **told})}
    check('a failed Ready the Status section explains is told once: no message, no advice again; the other rows keep theirs',
          (row['Ready']['descriptionKey'], row['Ready']['hint'], 'boom' in json.dumps(row['Ready']), row['Synced']['description']), ('app.compositions.conditions.told-in-status', '', False, 'other'))
    row = {r['type']: r for r in jq(rows_prog, {'conditions': failing, 'rollout': {'phase': 'failed', 'stages': []}, 'failure': {'message': '', 'lastError': ''}})}
    check('nothing in the Status section: the row keeps its own message', (row['Ready']['description'], 'descriptionKey' in row['Ready']), ('boom', False))

    tmpl = lst['spec']['widgetData']['itemTemplate']
    top, rest, folds = split([c('Ready', 'True', 'Available', message='ok', at='2026-12-03T10:00:00Z'), {'type': 'Synced', 'status': 'True'}])
    check('compact check list: "Type · reason" on the left, the browser-written date on the right, the message beneath',
          (tmpl['primaryText'], tmpl['secondaryText'], 'secondaryTextAsTag' in tmpl, [(r['title'], r['since'], r['description']) for r in top]),
          ('{title}', '{since}', False, [('Ready · Available', '{date:2026-12-03T10:00:00Z}', 'ok'), ('Synced', '', '')]))
    check('the message line reads the item\'s `description`, a field the frontend translates (a key beside `desc` is ignored)', tmpl['subPrimaryText'], '{description}')
    check('the message wraps, whole (no ellipsis)', 'ellipsis' in tmpl, False)
    check('the sentence for the reason is a detail line under the message, its words by the key the row carries',
          (tmpl['subSecondaryText'], tmpl['subSecondaryTextKeyField'], tmpl['subSecondaryPlacement']), ('{hint}', 'hintKey', 'detail'))
    check('colour follows tone', color['value'], '{tone}')
    check('tone palette', color['map'], {'healthy': 'green', 'failed': 'red', 'converging': 'orange', 'warning': 'orange', 'paused': 'gray', 'error': 'red', 'info': 'gray'})
    fold = col['spec']['widgetData']
    check('the fold: same row look as the list, closed, the bordered panel (not a link)', (fold['itemTemplate'], fold['defaultActiveKey'], fold.get('size'), 'ghost' in fold, 'headerVariant' in fold), (tmpl, [], 'small', False, False))
    for label, conds, want in ROWS:
        top, rest, _ = split(conds)
        check(f'{label}: tones', sorted((r['type'], r['tone']) for r in top + rest), sorted(want))
        check(f'{label}: True/False kept', sorted(r['status'] for r in top + rest), sorted(x['status'] for x in conds))
        check(f'{label}: nothing lost or doubled', len(top) + len(rest), len(conds))
        if label == 'three that matter lead':
            check(f'{label}: order of the leading rows', [r['type'] for r in top], ['Ready', 'Synced', 'Workload'])
            check(f'{label}: the rest follow in their own order', [r['type'] for r in rest], ['Zeta', 'Alpha'])

    top, rest, folds = split(DRAWN, workload=True)
    check('drawn page: leading rows', [r['title'] for r in top], ['Ready · ReleaseFailed', 'Synced · ReconcileError', 'ChartRenderable · TemplateRefused', 'FieldsDeclared · UndeclaredFields'])
    check('drawn page: the rows behind the fold', [r['title'] for r in rest], ['Workload · Healthy', 'ObjectsChecked · NotChecked', 'ApiResolved · Resolved'])
    check('drawn page: tones', [r['tone'] for r in top + rest], ['failed', 'warning', 'warning', 'warning', 'healthy', 'unknown', 'healthy'])
    check('drawn page: a condition that could not be checked is gray, never red', [r['tone'] for r in rest if r['type'] == 'ObjectsChecked'], ['unknown'])
    check('drawn page: the message stays the condition\'s own, verbatim', [r['description'] for r in top[:2]],
          ['release orders-db failed: timed out waiting for the condition', 'the last reconcile failed and will be retried'])
    check('drawn page: a reason core-provider has a sentence for carries it and its key',
          (top[1]['hint'].startswith('An admin') or len(top[1]['hint']) > 10, top[1]['hintKey']), (True, 'app.shared.reason-composition.synced-false-reconcile-error'))
    check('drawn page: the sentence for an undeclared field is there too (the table core-provider words)', top[3]['hintKey'], 'app.shared.reason-composition.fields-declared-false-undeclared-fields')
    check('drawn page: the fold says how many, by key with its count, and its rows', [(f['key'], f['label'], f['labelKey'], f['labelParams']) for f in folds],
          [('rest', '3 other conditions', 'app.compositions.conditions.others', {'count': 3})])
    _, _, one = split([c('Ready', 'True', 'Available'), c('Synced', 'True', 'ReconcileSuccess'), c('ApiResolved', 'True', 'Resolved')])
    check('one other condition: singular', [f['label'] for f in one], ['1 other condition'])
    top, rest, none = split([c('Ready', 'True', 'Available'), c('Synced', 'True', 'ReconcileSuccess')])
    check('nothing behind the fold: no fold', (none, [r['type'] for r in top]), ([], ['Ready', 'Synced']))
    top, _, _ = split(ROWS[0][1])
    check('paused: no sentence repeated on both rows (the note leads the card)', [r.get('hint') for r in top], [None, None])
    top, _, _ = split(ROWS[1][1])
    check('healthy: no "Nothing to do" sentence', [r.get('hint') for r in top], [None, None])
    top, _, _ = split([c('Ready', 'Unknown', 'NotObserved'), c('Synced', 'True', 'ReconcileSuccess')])
    check('not observed: a gray row that leads still says what to do', top[0]['hintKey'].startswith('app.shared.reason-composition.ready-unknown-not-observed'), True)

    detail = lambda conds, paused: {'detail': {'metadata': {'annotations': {'krateo.io/paused': 'true'} if paused else {}},
                                               'status': {'conditions': conds}}}
    check('note: since when, as a moment token the browser writes (a key and its parameters, not a sentence)', jq(note_prog, detail(PAUSED, True)),
          {'hasSince': 'yes', 'since': '{moment:2026-11-04T10:10:16Z}'})
    check('note: no ReconcilePaused condition yet', jq(note_prog, detail([c('Ready', 'True', 'Available')], True)),
          {'hasSince': 'no', 'since': ''})
    pw = by[('Paragraph', 'composition-detail-paused')]['spec']['widgetData']
    check('note: the sentence is a catalog key', pw['textKey'], 'app.compositions.detail.paused-note')
    ids = lambda out: [i['resourceRefId'] for i in out]
    check('card: paused leads with the note', ids(jq(items_prog, detail(PAUSED, True))),
          ['paragraph-composition-detail-paused', 'list-composition-detail-conditions', 'collapse-composition-detail-conditions-rest'])
    check('card: not paused, the rows then the fold', ids(jq(items_prog, detail(ROWS[1][1], False))),
          ['list-composition-detail-conditions', 'collapse-composition-detail-conditions-rest'])
    refs = {r['id'] for r in card['spec']['resourcesRefs']['items']}
    check('card: all refs declared', sorted(refs), ['collapse-composition-detail-conditions-rest', 'list-composition-detail-conditions', 'paragraph-composition-detail-paused'])
    check('card: no cut-off height any more (the fold does the folding)', sorted(k for k in card['spec']['widgetData'] if k in ('collapsedHeight', 'expandLabel', 'collapseLabel')), [])

    # CONTROLS ON THE NEW TREE: each break below must turn a check above red (the drawn page, as the checks read it).
    drawn = {'conditions': DRAWN, 'workloadHealthy': True}
    want_top = ['Ready · ReleaseFailed', 'Synced · ReconcileError', 'ChartRenderable · TemplateRefused', 'FieldsDeclared · UndeclaredFields']
    want_tones = ['failed', 'warning', 'warning', 'warning', 'healthy', 'unknown', 'healthy']

    def caught(label, mutated, original, probe):
        if mutated == original:
            bad.append(f'control {label}')
            print(f'FAIL control {label}: the break did not change the program')
            return
        if probe(mutated) == probe(original):
            bad.append(f'control {label}')
            print(f'FAIL control {label}: the break was not seen by the drawn page')

    tones_of = lambda prog: [r['tone'] for r in jq(prog, drawn)]  # noqa: E731
    top_of = lambda prog: [r['title'] for r in jq(prog, drawn)]  # noqa: E731
    all_false_red = rows_prog.replace('if $d == "error" or $d == "warning" or $d == "info" then $d elif', 'if false then $d elif').replace('elif $s == "False" then "info"', 'elif $s == "False" then "failed"')
    caught('every False red', all_false_red, rows_prog, tones_of)
    check('control: with every False red the drawn page is read differently', tones_of(all_false_red) != tones_of(rows_prog), True)
    unknown_leads = rows_prog.replace('IN("failed", "error", "warning", "converging")', 'IN("failed", "error", "warning", "converging", "unknown")')
    caught('an Unknown in front of the fold', unknown_leads, rows_prog, top_of)
    check('control: with the Unknown in front, the leading rows are not the drawn four', top_of(unknown_leads) == want_top, False)
    off_by_one = rest_prog.replace('labelParams: { count: ($rest | length) }', 'labelParams: { count: (($rest | length) + 1) }')
    caught('the count off by one', off_by_one, rest_prog, lambda prog: [f['labelParams'] for f in jq(prog, drawn)])
    check('control: with the count off by one the fold does not say 3', [f['labelParams'] for f in jq(off_by_one, drawn)] == [{'count': 3}], False)

    control = re.sub(r'if \$r == "ReconcilePaused" then "paused"\s+elif', 'if', rows_prog, count=1)
    if control == rows_prog or [r['tone'] for r in jq(control, {'conditions': PAUSED})] == ['paused', 'paused']:
        bad.append('control')
        print('FAIL control: colouring by the raw status did not change the paused case')
    # Control for the split: with every row leading, the drawn page has nothing behind the fold, so the checks above could not pass.
    everything = rows_prog.replace('select(.top)', 'select(true)')
    if everything == rows_prog or len(jq(everything, {'conditions': DRAWN, 'workloadHealthy': True})) != len(DRAWN) + 1:
        bad.append('control split')
        print('FAIL control split: leading every row did not change the page')

    print(f'composition conditions: {len(ROWS)} row cases + the drawn page + note + card, {len(bad)} failure(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
