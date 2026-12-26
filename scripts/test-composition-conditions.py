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
  failing                                         Workload=False -> failed (red); Ready=False with a failed verdict -> failed
  every other condition                           core-provider's `display` for (type/status/reason) (compDisplay, generated from ready-reasons.json): none -> green when True,
                                                  info -> gray, warning -> orange, error -> red. Synced=False/ReconcileError is a warning (orange, the page's "Drift"), the
                                                  new FieldsDeclared False is a warning and its Unknown an info; a False with no row in the table is info, never red (only
                                                  Ready decides the state). No condition's name is in the page's expression.
  not observed                                    Ready=Unknown -> unknown (gray)
A control: colouring by the raw status again must fail the paused case.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import json
import os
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
    ('paused', PAUSED, ['paused', 'paused']),
    ('healthy', [c('Ready', 'True', 'Available'), c('Synced', 'True', 'ReconcileSuccess')], ['healthy', 'healthy']),
    ('converging', [c('Ready', 'False', 'Creating', message='1 of 2 managed children are not ready'),
                    c('Synced', 'True', 'ReconcileSuccess')], ['converging', 'healthy']),
    ('failing', [c('Ready', 'True', 'Available'), c('Synced', 'False', 'ReconcileError'),
                 c('Workload', 'False', 'Unhealthy')], ['healthy', 'warning', 'failed']),
    ('Ready failed by its verdict', [c('Ready', 'False', 'Unavailable'), c('Synced', 'True', 'ReconcileSuccess')], ['failed', 'healthy']),
    # What core-provider says about each, by its `display` (35 rows): no condition's name is in the page.
    ('chart fields: a warning and an info', [c('Ready', 'True', 'Available'), c('Synced', 'True', 'ReconcileSuccess'), c('FieldsDeclared', 'False', 'UndeclaredFields', message='Deployment/web: spec.foo'),
                                              c('FieldsDeclared', 'Unknown', 'NotChecked'), c('FieldsDeclared', 'True', 'AllDeclared')], ['healthy', 'healthy', 'warning', 'info', 'healthy']),
    ('a False of a type nobody listed is not red', [c('Ready', 'True', 'Available'), c('Synced', 'True', 'ReconcileSuccess'), c('SomethingNew', 'False', 'Whatever')], ['healthy', 'healthy', 'info']),
    ('a False with a known type and a reason nobody listed is not red', [c('Ready', 'True', 'Available'), c('Synced', 'True', 'ReconcileSuccess'), c('ChartRenderable', 'False', 'SomeNewReason')], ['healthy', 'healthy', 'info']),
    ('a reasonless False row (ApiResolved)', [c('Ready', 'True', 'Available'), c('Synced', 'True', 'ReconcileSuccess'), {'type': 'ApiResolved', 'status': 'False', 'message': 'x'}], ['healthy', 'healthy', 'warning']),
    ('a refused apply is a warning, a terminating namespace an info', [c('Ready', 'True', 'Available'), c('RBACComplete', 'False', 'ApplyFailed'), c('RBACComplete', 'False', 'NamespaceTerminating')], ['healthy', 'warning', 'info']),
    # core-provider #828: Ready=False/Degraded is converging (orange), never failed (red).
    ('degraded by the chart', [c('Ready', 'False', 'Degraded', message='cache: 0 of 2 replicas ready'), c('Synced', 'True', 'ReconcileSuccess')],
     ['converging', 'healthy']),
    ('not observed', [c('Ready', 'Unknown', 'NotObserved')], ['unknown']),
    # core-provider #821 (COMPOSITION_CONTROLLER_RBAC_GRANT=wait): the grant is not in place, so the controller cannot say whether the
    # chart renders and leaves the running release as it is. Both Unknown: gray, never red.
    ('grant not settled', [c('Ready', 'Unknown', 'GrantNotSettled', message='the grant has been pending for 6m'),
                           c('ChartRenderable', 'Unknown', 'GrantNotSettled'), c('Synced', 'True', 'ReconcileSuccess')],
     ['unknown', 'healthy', 'info']),
    # DET-3: the three that matter lead (Ready, Synced, Workload), the rest follow in their own order.
    ('three that matter lead', [c('Zeta', 'True', 'Fine'), c('Workload', 'False', 'Unhealthy'), c('Synced', 'True', 'ReconcileSuccess'), c('Ready', 'True', 'Available'), c('Alpha', 'True', 'Fine')],
     ['healthy', 'healthy', 'failed', 'healthy', 'healthy']),
]


def main():
    docs = render()
    by = {(d['kind'], d['metadata']['name']): d for d in docs}
    rows_prog = expr(by[('Listy', 'list-composition-detail-conditions')], 'dataSource')
    note_prog = expr(by[('Paragraph', 'composition-detail-paused')], 'textParams')
    card = by[('Card', 'card-composition-detail-health')]
    items_prog = expr(card, 'items')
    color = by[('Listy', 'list-composition-detail-conditions')]['spec']['widgetData']['itemTemplate']['color']
    bad = []

    def check(label, got, want):
        if got != want:
            bad.append(label)
            print(f'FAIL {label}: got {got!r}, want {want!r}')

    tmpl = by[('Listy', 'list-composition-detail-conditions')]['spec']['widgetData']['itemTemplate']
    got = jq(rows_prog, {'conditions': [{'type': 'Ready', 'status': 'True', 'reason': 'Available', 'message': 'ok', 'lastTransitionTime': '2026-12-03T10:00:00Z'}, {'type': 'Synced', 'status': 'True'}]})
    check('compact check list: "Type · reason" on the left, the browser-written date on the right, the message beneath', (tmpl['primaryText'], tmpl['secondaryText'], 'secondaryTextAsTag' in tmpl, [(r['title'], r['since'], r['description']) for r in got]),
          ('{title}', '{since}', False, [('Ready · Available', '{date:2026-12-03T10:00:00Z}', 'ok'), ('Synced', '', '')]))
    check('the message line reads the item\'s `description`, a field the frontend translates (a key beside `desc` is ignored)', tmpl['subPrimaryText'], '{description}')
    check('colour follows tone', color['value'], '{tone}')
    check('tone palette', color['map'], {'healthy': 'green', 'failed': 'red', 'converging': 'orange', 'paused': 'gray', 'error': 'red', 'warning': 'orange', 'info': 'gray'})
    check('no condition type is named in the page\'s expression, but Ready and Workload', sorted({t for t in ('FieldsDeclared', 'Synced', 'ChartRenderable', 'RBACComplete', 'ApiResolved') if f'"{t}"' in rows_prog}), [])
    for label, conds, want in ROWS:
        got = jq(rows_prog, {'conditions': conds})
        check(f'{label}: tones', [r['tone'] for r in got], want)
        if label == 'three that matter lead':
            check(f'{label}: order', [r['type'] for r in got], ['Ready', 'Synced', 'Workload', 'Zeta', 'Alpha'])
        check(f'{label}: True/False kept', sorted(r['status'] for r in got), sorted(x['status'] for x in conds))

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
          ['paragraph-composition-detail-paused', 'list-composition-detail-conditions'])
    check('card: not paused, conditions only', ids(jq(items_prog, detail(ROWS[1][1], False))),
          ['list-composition-detail-conditions'])
    refs = {r['id'] for r in card['spec']['resourcesRefs']['items']}
    check('card: both refs declared', sorted(refs), ['list-composition-detail-conditions', 'paragraph-composition-detail-paused'])

    control = rows_prog.replace('if $r == "ReconcilePaused" then "paused" elif', 'if', 1)
    if control == rows_prog or [r['tone'] for r in jq(control, {'conditions': PAUSED})] == ['paused', 'paused']:
        bad.append('control')
        print('FAIL control: colouring by the raw status did not change the paused case')

    # Controls. A filter that ignores the display reads a False as red again; a table that says `error` for a row draws it red.
    ignoring = rows_prog.replace('compDisplay[', 'null | .[', 1)
    if ignoring == rows_prog or [r['tone'] for r in jq(ignoring, {'conditions': ROWS[3][1]})] == ['healthy', 'warning', 'failed']:
        bad.append('control display ignored')
        print('FAIL control: a filter that ignores compDisplay gave the same tones')
    loud = rows_prog.replace('def compDisplay: {', 'def compDisplay: {"Zeta/False/Boom": "error", ', 1)
    if loud == rows_prog or [r['tone'] for r in jq(loud, {'conditions': [c('Zeta', 'False', 'Boom')]})] != ['error']:
        bad.append('control error row')
        print('FAIL control: a table row with display error is not drawn red')
    print(f'composition conditions: {len(ROWS)} row cases + note + card, {len(bad)} failure(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
