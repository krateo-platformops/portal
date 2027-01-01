#!/usr/bin/env python3
"""The compositions table's Coverage cell, and that its cells still match its columns.

WHY COVERAGE EXISTS. core-provider's rollup reports Ready=True with reason
`AvailablePartialCoverage` when most children could not be health-evaluated — so the green pill is
correct and carries far less evidence than the identical pill on a fully-read composition. On
The demo cluster that was 30 of 85 compositions, with portal-agents at 118 of 121 children unevaluated.

THE RULE THE CELL ENCODES, and the one that is easy to get wrong: the three scalars are ABSENT when
the rollup did not run, and absent is not zero. `(.evaluated // 0) == (.managed // 0)` is true of a
composition nobody assessed and reads as perfect coverage. So presence is checked before equality,
and both "no reading" and "full reading" render blank — a number here always means "look".

AND THE ALIGNMENT. A Table renders `dataSource` cells positionally against `columns`. A cell list
that disagrees with the column list does not error: every row silently shifts. Adding a column
without its cell, or a cell without its column, is a one-line change that nothing else here
catches, so the agreement is asserted rather than eyeballed.

CHILDREN FORBIDDEN. Ready=Unknown with reason `ChildrenForbidden` (core-provider 2.13.82) means the
controller was refused reading the children: an RBAC defect, not a composition converging. It is
`failed` (portal#719, core-provider#851), whatever Synced says: the table's reconcile tag says "Failed"
(red), it is in the NotReady chip and the Needs attention figure, it leaves the Pending chip and the
Observability Pending stat, and there is no `unreadable` state or ?status=unreadable chip any more.

UNKNOWN. ZeroEvidence (no child publishes a readiness the controller can read) is `unknown`, as the
composition's own page says (decided 2026-11-24): neither Pending nor Needs attention. Every other
Unknown stays Pending.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import re
import subprocess
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', os.path.join(REPO, 'helm', chart), copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template {chart} failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def named(docs, name):
    for d in docs:
        if d.get('metadata', {}).get('name') == name:
            return d
    raise AssertionError(f'{name} not in the rendered chart')


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data),
                              capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


def unwrap(expr):
    expr = expr.strip()
    assert expr.startswith('${') and expr.endswith('}'), expr
    return expr[2:-1]


# --- the coverage rule, read out of the RA rather than restated here ----------------------------
ra = named(render('portal'), 'compositions-list')['spec']['filter']
# A REPORTED FAILURE, not an assert: if this stops matching, the test must say so in the same
# vocabulary as every other failure rather than ending in a traceback. I found that out by
# controlling it — the control changed the expression, the regex stopped matching, and the script
# died with an AssertionError that my own grep for 'FAIL' did not see. A test whose failure is
# invisible to the thing reading its output is the shape this whole file exists to prevent.
match = re.search(r'coverage: (\(if \(?\.evaluated.*?end\))', ra)
if match is None:
    print('FAIL  the coverage expression is no longer recognisable in compositions-list — '
          'if it was renamed or restructured, update this test; it is not asserting anything now')
    raise SystemExit(1)
coverage = match.group(1)

for data, want, label in [
    ({'evaluated': 3, 'managed': 121}, '3/121', 'partial shows the number'),
    ({'evaluated': 0, 'managed': 121}, '0/121', 'nothing evaluated still shows the number'),
    ({'evaluated': 12, 'managed': 12}, '', 'full coverage is blank'),
    # THE ONE THAT MATTERS: absent is not zero. `// 0` here would render this as full coverage.
    ({}, '', 'ABSENT scalars are blank, not 0/0'),
    ({'evaluated': 0, 'managed': 0}, '', 'zero and equal is blank'),
    ({'managed': 121}, '', 'half-absent is blank rather than guessed'),
    ({'evaluated': 121, 'managed': 121, 'unreadable': 0}, '', 'unreadable=0 with full coverage is blank'),
]:
    check(f'coverage: {label}', jq(coverage, data), want)

# --- the columns and the cells must agree, in order ---------------------------------------------
table = named(render('compositions-page'), 'compositions-table')
columns = [c['valueKey'] for c in table['spec']['widgetData']['columns']]
source = unwrap(next(e['expression'] for e in table['spec']['widgetDataTemplate']
                     if e['forPath'] == 'dataSource'))

row = {
    'av': 'composition.krateo.io/v0-1-0', 'conditions': [
        {'reason': 'AvailablePartialCoverage', 'status': 'True', 'type': 'Ready'},
        {'reason': 'ReconcileSuccess', 'status': 'True', 'type': 'Synced'},
    ],
    'coverage': '3/121', 'kind': 'PortalAgents', 'name': 'portal-agents', 'ns': 'krateo-system',
    'railState': 'healthy', 'state': 'healthy', 'ts': '2026-11-04T10:00:00Z', 'uid': 'u1',
}
rows = jq(source, {'filtered': [row], 'list': [row]})
# `route` is the one cell that is not a column: the row's complete page route, which rowNavigateTo uses verbatim.
# The row-menu data rides in hidden cells (no column): the owner blueprint and the write target of Pause and Resume.
HIDDEN = ['blueprintNs', 'blueprintName', 'hasBlueprint', 'apiVersion', 'resource', 'canPause', 'canPauseDown', 'canResume', 'pauseReasonKey', 'resumeReasonKey']
cells = [c['valueKey'] for c in rows[0] if c['valueKey'] != 'route' and c['valueKey'] not in HIDDEN]
check('cells match columns in order', cells, columns)
_wd = table['spec']['widgetData']
_comp = jq(next(e['expression'] for e in table['spec']['widgetDataTemplate'] if e['forPath'] == 'columns').strip()[2:-1], {'filtered': [row], 'list': [row]})
check('Status and Created sort on the server, in the static columns and in the computed ones', ([(c['valueKey'], c.get('sortKey')) for c in _wd['columns'] if c.get('sortKey')], [(c['valueKey'], c.get('sortKey')) for c in _comp if c.get('sortKey')]), ([('status', 'status'), ('age', 'created')],) * 2)
check('the row menu\'s data is the hidden cells after them', [c['valueKey'] for c in rows[0] if c['valueKey'] in HIDDEN], HIDDEN)
routes = lambda rs: [c['stringValue'] for c in rs[0] if c['valueKey'] == 'route']
check('the row route names the composition kind (URL-encoded)', routes(jq(source, {'filtered': [dict(row, av='composition.krateo.io/v1-0-0')], 'list': []})),
      ['/compositions/krateo-system/portal-agents?apiVersion=composition.krateo.io%2Fv1-0-0&kind=PortalAgents'])
check('a row with no apiVersion links without a kind', routes(jq(source, {'filtered': [{k: v for k, v in row.items() if k != 'av'}], 'list': []})), ['/compositions/krateo-system/portal-agents'])
check('coverage cell carries the number', [c['stringValue'] for c in rows[0] if c['valueKey'] == 'coverage'], ['3/121'])

blank = dict(row, coverage='')
blank_rows = jq(source, {'filtered': [blank], 'list': [blank]})
check('coverage cell is empty when the RA says blank',
      [c['stringValue'] for c in blank_rows[0] if c['valueKey'] == 'coverage'], [''])
check('a blank coverage does not change the cell count', len(blank_rows[0]), len(columns) + 1 + len(HIDDEN))

# A condition's REASON decides the words, because the status alone misreads two states. These are
# the values core-provider emits, and the paused pair is the shape seen live on the demo cluster.
def pills(conditions, rail='healthy'):
    one = dict(row, conditions=conditions, railState=rail)
    got = jq(source, {'filtered': [one], 'list': [one]})[0]
    cell = next(c for c in got if c['valueKey'] == 'status')
    tag = next(c for c in got if c['valueKey'] == 'reconcile')
    return [(p['type'], p['color']) for p in json.loads(cell['stringValue'])], (tag['stringValue'], tag['color'])


def pill_keys(conditions, rail='healthy'):
    one = dict(row, conditions=conditions, railState=rail)
    got = jq(source, {'filtered': [one], 'list': [one]})[0]
    cell = next(c for c in got if c['valueKey'] == 'status')
    tag = next(c for c in got if c['valueKey'] == 'reconcile')
    return [(p['type'], p.get('typeKey'), p.get('typeParams')) for p in json.loads(cell['stringValue'])], tag['stringValueKey']


check('every pill names its catalog key beside its English word, and no pill is a Kubernetes code',
      pill_keys([{'type': 'Ready', 'status': 'False', 'reason': 'Unavailable'}, {'type': 'Synced', 'status': 'False', 'reason': 'ReconcileError'},
                 {'type': 'Workload', 'status': 'False', 'reason': 'x'}, {'type': 'RBACComplete', 'status': 'False', 'reason': 'x'}], 'failed'),
      ([('Not ready', 'app.shared.composition-state.failed', None), ('Not in sync', 'app.compositions.pill.not-synced', None),
        ('Not RBACComplete', 'app.compositions.pill.condition-false', {'condition': 'RBACComplete'}), ('Unhealthy', 'app.compositions.pill.unhealthy', None)],
       'app.compositions.pill.failed'))


PAUSED = [{'reason': 'ReconcilePaused', 'status': 'True', 'type': 'Ready'},
          {'reason': 'ReconcilePaused', 'status': 'False', 'type': 'Synced'}]
check('paused reads as one Paused pill, not Ready beside NotSynced', pills(PAUSED, 'paused'),
      ([('Paused', 'gray')], ('Paused', 'gray')))
check('gracefully paused reads the same', pills([{'reason': 'ReconcileGracefullyPaused', 'status': 'True', 'type': 'Ready'},
      {'reason': 'ReconcileGracefullyPaused', 'status': 'False', 'type': 'Synced'}], 'paused'),
      ([('Paused', 'gray')], ('Paused', 'gray')))
check('creating is amber, and Synced keeps its own pill',
      pills([{'reason': 'Creating', 'status': 'False', 'type': 'Ready'},
             {'reason': 'ReconcileSuccess', 'status': 'True', 'type': 'Synced'}], 'pending'),
      ([('Creating', 'orange'), ('Synced', 'green')], ('Pending', 'orange')))
check('a pending helm operation is an amber Pending, not NotReady',
      pills([{'reason': 'PendingHelmOperation', 'status': 'False', 'type': 'Ready'},
             {'reason': 'ReconcileSuccess', 'status': 'True', 'type': 'Synced'}], 'pending'),
      ([('Pending', 'orange'), ('Synced', 'green')], ('Pending', 'orange')))
check('a helm operation in progress is an amber Pending',
      pills([{'reason': 'HelmOperationInProgress', 'status': 'False', 'type': 'Ready'}], 'pending'),
      ([('Pending', 'orange')], ('Pending', 'orange')))
check('deleting is an amber Deleting',
      pills([{'reason': 'Deleting', 'status': 'False', 'type': 'Ready'}], 'pending'),
      ([('Deleting', 'orange')], ('Pending', 'orange')))
check('unavailable is still NotReady',
      pills([{'reason': 'Unavailable', 'status': 'False', 'type': 'Ready'}], 'failed'),
      ([('Not ready', 'red')], ('Failed', 'red')))
check('unknown is still gray',
      pills([{'reason': 'ZeroEvidence', 'status': 'Unknown', 'type': 'Ready'}], 'pending'),
      ([('Unknown', 'gray')], ('Pending', 'orange')))
# The Status cell leads with the shared state's word (compositionStateWord), as the page header's pill does: a Ready=Unknown that the ladder calls failed is Not ready, red,
# the same word as the reconcile tag beside it (it read the raw condition, Unknown gray, before).
check('children forbidden reads Failed, red, in the reconcile tag, and Not ready, red, in the Status cell',
      pills([{'reason': 'ChildrenForbidden', 'status': 'Unknown', 'type': 'Ready'}], 'failed'),
      ([('Not ready', 'red')], ('Failed', 'red')))

# --- the Cluster cell (remote-deploy frame 10): the hub is text, a remote cluster a Tag coloured by its
# connection, and a Down cluster turns the Status cell into one gray Unknown pill (the conditions are a
# copy taken before it went down).
check('the Cluster column sits after Namespace', columns[columns.index('ns') + 1], 'cluster')


def cluster_cells(**kw):
    one = dict(row, **kw)
    got = jq(source, {'filtered': [one], 'list': [one]})[0]
    cell = next(c for c in got if c['valueKey'] == 'cluster')
    status = next(c for c in got if c['valueKey'] == 'status')
    tag = next(c for c in got if c['valueKey'] == 'reconcile')
    return ((cell['kind'], cell['stringValue'], cell.get('color')),
            [(p['type'], p['color']) for p in json.loads(status['stringValue'])], (tag['stringValue'], tag['color']))


check('hub: plain text', cluster_cells(cluster='This platform', clusterHub=True, clusterConn='', clusterDown=False)[0],
      ('jsonSchemaType', 'This platform', None))
check('Healthy cluster: a green Tag', cluster_cells(cluster='prod-eu', clusterHub=False, clusterConn='Healthy', clusterDown=False, clusterTone='green')[0],
      ('tag', 'prod-eu', 'green'))
check('Unknown connection: a gray Tag', cluster_cells(cluster='edge', clusterHub=False, clusterConn='Unknown', clusterDown=False)[0],
      ('tag', 'edge', 'gray'))
check('no cluster known: blank text', cluster_cells(cluster='', clusterHub=False, clusterConn='', clusterDown=False)[0],
      ('jsonSchemaType', '', None))
check('rows from before the field: blank text, never a crash', cluster_cells()[0], ('jsonSchemaType', '', None))
check('Down cluster: a red Tag, Status one gray Unknown pill, Reconcile Unknown',
      cluster_cells(cluster='prod-us', clusterHub=False, clusterConn='Down', clusterDown=True, clusterTone='red', statusUntrusted=True, railState='unknown', state='unknown'),
      (('tag', 'prod-us', 'red'), [('Unknown', 'gray')], ('Unknown', 'gray')))
# The composition's own placement (core-provider 2.13.155): the tag names the label, its colour is the tone, and a
# status that is not a current reading (statusUntrusted) is one gray Unknown pill, with or without a Down cluster.
check('a problem placement: an orange Tag naming it, Status one gray Unknown pill',
      cluster_cells(cluster='prod-eu', clusterHub=False, clusterConn='Healthy', clusterDown=False, clusterTone='orange', statusUntrusted=True,
                    placeShow=True, placeLabel='Blueprint not on cluster', railState='unknown', state='unknown'),
      (('tag', 'prod-eu · Blueprint not on cluster', 'orange'), [('Unknown', 'gray')], ('Unknown', 'gray')))
check('a state with no copy of its own: a gray Tag naming the state, the conditions kept',
      cluster_cells(cluster='prod-eu', clusterHub=False, clusterConn='Healthy', clusterDown=False, clusterTone='gray', statusUntrusted=False,
                    placeShow=True, placeLabel='Pending')[0:2],
      (('tag', 'prod-eu · Pending', 'gray'), [('Ready', 'green'), ('Synced', 'green')]))
check('a healthy cluster leaves the Status cell as the conditions',
      cluster_cells(cluster='prod-eu', clusterHub=False, clusterConn='Healthy', clusterDown=False, clusterTone='green')[1], [('Ready', 'green'), ('Synced', 'green')])

# The RA filter is where a composition is counted, so the dashboard's numbers come from here.
portal = render('portal')
ra = named(portal, 'compositions-list')
ra_filter = ra['spec']['filter']


def state_of(conditions, **extra):
    item = {'uid': 'u', 'name': 'n', 'ns': 'krateo-system', 'ts': '2026-11-04T10:00:00Z', 'kind': 'K',
            'conditions': conditions, **extra}
    out = jq(ra_filter, {'allCompositions': [item]})
    only = out['list'][0]
    return only['state'], only['railState']


check('available is healthy', state_of([{'reason': 'Available', 'status': 'True', 'type': 'Ready'},
      {'reason': 'ReconcileSuccess', 'status': 'True', 'type': 'Synced'}]), ('healthy', 'healthy'))
check('creating is pending, not failed', state_of([{'reason': 'Creating', 'status': 'False', 'type': 'Ready'}]),
      ('pending', 'pending'))
check('a pending helm operation is pending, not failed',
      state_of([{'reason': 'PendingHelmOperation', 'status': 'False', 'type': 'Ready'}]), ('pending', 'pending'))
for reason in ('HelmOperationInProgress', 'Deleting'):
    check(f'{reason} is pending, not failed',
          state_of([{'reason': reason, 'status': 'False', 'type': 'Ready'}]), ('pending', 'pending'))
check('unavailable is failed', state_of([{'reason': 'Unavailable', 'status': 'False', 'type': 'Ready'}]),
      ('failed', 'failed'))
# Paused is its own state (root-pages slice 3a): it reports Ready=True on purpose, and was counted healthy.
check('paused is not drift, and not healthy', state_of(PAUSED), ('paused', 'paused'))
check('a real drift is still drift', state_of([{'reason': 'Available', 'status': 'True', 'type': 'Ready'},
      {'reason': 'ReconcileError', 'status': 'False', 'type': 'Synced'}]), ('healthy', 'drift'))
check('no evidence is unknown, neither pending nor attention', state_of([{'reason': 'ZeroEvidence', 'status': 'Unknown', 'type': 'Ready'}]),
      ('unknown', 'unknown'))
for synced in (None, 'True', 'Unknown', 'False'):
    check(f'children forbidden is failed, not pending (Synced={synced})',
          state_of([{'reason': 'ChildrenForbidden', 'status': 'Unknown', 'type': 'Ready'}]
                   + ([{'reason': 'R', 'status': synced, 'type': 'Synced'}] if synced else [])), ('failed', 'failed'))
check('inventory not recorded stays pending',
      state_of([{'reason': 'InventoryNotRecorded', 'status': 'Unknown', 'type': 'Ready'}]), ('pending', 'pending'))
check('a near-miss spelling stays pending',
      state_of([{'reason': 'Forbidden', 'status': 'Unknown', 'type': 'Ready'}]), ('pending', 'pending'))
check('children forbidden on Ready=False is failed',
      state_of([{'reason': 'ChildrenForbidden', 'status': 'False', 'type': 'Ready'}]), ('failed', 'failed'))

# --- where a ChildrenForbidden composition is counted and filtered: the Compositions chips + filter, and the
# Observability Pending stat. One of each Ready shape that lands in Pending or near it.
def comp(name, status, reason):
    return {'uid': name, 'name': name, 'ns': 'krateo-system', 'ts': '2026-11-04T10:00:00Z', 'kind': 'K',
            'conditions': [{'reason': reason, 'status': status, 'type': 'Ready'}]}


MIX = [comp('available', 'True', 'Available'), comp('zero-evidence', 'Unknown', 'ZeroEvidence'),
       comp('forbidden', 'Unknown', 'ChildrenForbidden'), comp('inventory', 'Unknown', 'InventoryNotRecorded'),
       comp('creating', 'False', 'Creating'), comp('unavailable', 'False', 'Unavailable')]


def listing(items, **params):
    return jq(ra_filter, {'allCompositions': items, **params})


out = listing(MIX)
check('counts: pending leaves children forbidden and no evidence out, keeps the other Unknowns and Creating',
      (out['counts']['pending'], out['counts'].get('unreadable'), out['counts'].get('unknown'), out['counts']['failed']), (2, None, 1, 2))
check('?status=pending lists no ChildrenForbidden composition',
      sorted(i['name'] for i in listing(MIX, status='pending')['filtered']), ['creating', 'inventory'])
check('?status=unknown lists exactly what can’t be assessed', [i['name'] for i in listing(MIX, status='unknown')['filtered']], ['zero-evidence'])
check('and Needs attention does not', 'zero-evidence' in [i['name'] for i in listing(MIX, status='attention')['filtered']], False)
check('?status=failed lists ChildrenForbidden with the other failure',
      sorted(i['name'] for i in listing(MIX, status='failed')['filtered']), ['forbidden', 'unavailable'])
check('?status=unreadable is no state: it lists nothing', [i['name'] for i in listing(MIX, status='unreadable')['filtered']], [])
check('?status=all still lists every composition', len(listing(MIX, status='all')['filtered']), len(MIX))

# The state chips (the /incidents dashboard's layout): the states some composition is in, in triage
# order, each with its count, plus Needs attention and All around them.


def states(out):
    return [(c['label'], c['key'], c['count']) for c in out['stateChips'] if c['key'] not in ('attention', 'all')]


check('State: ChildrenForbidden is counted in NotReady, there is no Children unreadable chip, triage order kept',
      states(out), [('Not ready', 'failed', 2), ('Unknown', 'unknown', 1), ('Pending', 'pending', 2), ('Ready', 'healthy', 1)])
check('State: ?status=failed lists them, and the others stay counted',
      (sorted(i['name'] for i in listing(MIX, status='failed')['filtered']), states(listing(MIX, status='failed'))[0]),
      (sorted(['unavailable', 'forbidden']), ('Not ready', 'failed', 2)))

# /observability's Reconciliation tab reads the compositions itself (obs-reconciliation) and states them
# as compositions-list does, so its Pending figure is /compositions' Pending: Creating and
# InventoryNotRecorded, never ChildrenForbidden (failed) nor what has no evidence (Unknown).
obs_filter = named(render('observability-page'), 'obs-reconciliation')['spec']['filter']


def obs_figure(items, title):
    return next(s['value'] for s in jq(obs_filter, {'comps': items})['stats'] if s['title'] == title)


check('observability Pending leaves children forbidden and no evidence out (Creating and InventoryNotRecorded stay)',
      obs_figure(MIX, 'Pending'), str(out['counts']['pending']))
check('observability Pending is unchanged without a ChildrenForbidden composition',
      obs_figure([i for i in MIX if i['name'] != 'forbidden'], 'Pending'), str(out['counts']['pending']))
check('observability Needs attention counts the ChildrenForbidden one (failed), as /compositions does',
      obs_figure(MIX, 'Needs attention'), str(len(listing(MIX, status='attention')['filtered'])))

# --- THE STATUS CELL FOLLOWS THE ROLLOUT (portal.compositionRollout / compositionFailure) -----------------------------------
# One cell kind per row, chosen in the RA: a composition still being created or updated reads as a meter (a bar, when core-provider
# wrote the counts) or an orange tag (when it did not: no bar says 0% of nothing); one that needs attention reads as a NotReady tag with
# the first sentence of why under it; every other row keeps today's pills. End to end: raw compositions through the list RA's own stage
# and filter, then the table's own expression.
_ra = named(render('portal'), 'compositions-list')['spec']
_stage = next(a for a in _ra['api'] if a['name'] == 'allCompositions')['filter']


def _raw(name, conds, **status):
    return {'apiVersion': 'composition.krateo.io/v1-0-0', 'kind': 'Web',
            'metadata': {'name': name, 'namespace': 'ns1', 'uid': 'u-' + name, 'creationTimestamp': '2026-12-14T09:00:00Z'},
            'status': dict(status, conditions=conds)}


def _c(t, st, reason='', message=''):
    return {'type': t, 'status': st, 'reason': reason, 'message': message}


def status_cell(comp):
    staged = jq(_stage, {'allCompositions': {'items': [comp]}})
    listed = jq(_ra['filter'], {'allCompositions': staged, 'status': 'all'})
    got = jq(source, {'filtered': listed['filtered'], 'list': listed['list']})[0]
    return next(c for c in got if c['valueKey'] == 'status'), got


_cell, _all = status_cell(_raw('a', [_c('Ready', 'False', 'Creating')], managed=[{'path': 'x'}], healthyChildrenCount=2, managedChildrenCount=3))
check('converging with counts: a meter, filled to the percent, with the COMPACT label (a narrow cell), its catalog key and counts, and the full headline on hover', (_cell['kind'], _cell['stringValue'], _cell['label'], _cell['labelKey'], _cell['labelParams'], _cell['tooltip']),
      ('meter', '66', '2 of 3 ready', 'app.compositions.rollout.compact-converging', {'ready': 2, 'total': 3}, 'Installed, 2 of 3 resources ready'))
_cell, _all = status_cell(_raw('b', [_c('Ready', 'False', 'Creating')], managed=[{'path': 'x'}]))
check('converging without counts (an older core-provider): a tag, no bar', (_cell['kind'], _cell['stringValue'], _cell['stringValueKey'], _cell['color']),
      ('tag', 'Waiting for resources', 'app.compositions.rollout.compact-converging-unknown', 'orange'))
check('and the cell count still matches the columns', [c['valueKey'] for c in _all if c['valueKey'] != 'route' and c['valueKey'] not in HIDDEN], columns)
_cell, _ = status_cell(_raw('c', [_c('Ready', 'False', 'HelmOperationInProgress', 'installing')]))
check('installing: a tag with the catalog key and its params', (_cell['kind'], _cell['stringValueKey'], _cell['stringValueParams'], _cell['stringValue']),
      ('tag', 'app.compositions.rollout.compact-installing', {}, 'Installing'))
_cell, _ = status_cell(_raw('d', [_c('Ready', 'False', 'Creating')], managed=[{'path': 'x'}], healthyChildrenCount=0, managedChildrenCount=4))
check('0 of 4 is a bar at 0 and says so (healthyChildrenCount is 0, written)', (_cell['kind'], _cell['stringValue'], _cell['label']), ('meter', '0', '0 of 4 ready'))
_cell, _ = status_cell(_raw('d2', [_c('Ready', 'False', 'Creating')], managed=[{'path': 'x'}], managedChildrenCount=4))
check('healthyChildrenCount ABSENT (CRD not regenerated yet) with managedChildrenCount present: the phase only, never 0 of 4, no bar', (_cell['kind'], _cell['stringValue'], _cell['stringValueKey']), ('tag', 'Waiting for resources', 'app.compositions.rollout.compact-converging-unknown'))
_cell, _ = status_cell(_raw('e', [_c('Ready', 'False', 'Unavailable', 'a child failed. See its events.')], managed=[{'path': 'x'}]))
check('failed: a red NotReady tag, what the platform said under it, whole', (_cell['kind'], _cell['stringValue'], _cell['color'], _cell['stringValueKey'], bool(_cell['secondaryText']), '. ' in _cell['secondaryText']),
      ('tag', 'Not ready', 'red', 'app.shared.composition-state.failed', True, True))
_cell, _ = status_cell(_raw('f', [_c('Ready', 'False', 'AReasonNotInTheTable', 'the controller said this. And more.')]))
check('the NotReady reason line is its first clause, short enough for a narrow cell', status_cell(_raw('k2', [_c('Ready', 'False', 'Unavailable', 'x')]))[0]['secondaryText'].count(','), 0)
# The Status column is sized to what its pills measure, in the viewer's language (Table `sizeToContent`, frontend 1.8.220): Pronta + Allineata are wider than
# Ready + Synced, and one fixed width had to fit the widest (it was 150 px, measured, which left ~40 px of slack in English). It carries no `width`, which would win over
# the measurement. Name is pinned to the left edge (`fixed`), so the row's name stays in view while the table scrolls sideways at a phone's width.
_cols = {c['valueKey']: c for c in table['spec']['widgetData']['columns']}
check('the Status column is sized to its content, with no width of its own', (_cols['status'].get('sizeToContent'), _cols['status'].get('width')), (True, None))
check('the Name column is pinned to the left edge', _cols['name'].get('fixed'), 'left')
# Every column but Name is as wide as its widest cell and header measure in the viewer's language (the rule of the Settings users table), so no
# column holds slack while another truncates. Name and Cluster hold free text, so they are the flexible ones, and both wrap rather than truncate.
check('every column but Name is sized to its content, Name alone is flexible', {k: bool(c.get('sizeToContent')) for k, c in _cols.items()},
      {'name': False, 'status': True, 'kind': True, 'ns': True, 'cluster': False, 'coverage': True, 'reconcile': True, 'age': True, 'statusChanged': True})
check('Name and Cluster wrap: the name is the row\'s identity and breaks at its hyphens, an owner message is free text, both read in full', (_cols['cluster'].get('wrap'), _cols['name'].get('wrap')), (True, True))
check('the NotReady reason line is not cut by the RA (the Table clamps it at two lines, the whole text on hover)', status_cell(_raw('k', [_c('Ready', 'False', 'AReasonNotInTheTable', 'x' * 300)]))[0]['secondaryText'], 'x' * 300)
check('failed with a reason the table does not list: the message stands, whole', _cell['secondaryText'], 'the controller said this. And more.')
# A failed composition whose condition has no message and a reason the table does not hold: no line under the tag at all, never a lone '.'.
_cell, _ = status_cell(_raw('nm', [_c('Ready', 'False', 'Failed')]))
check('failed with no sentence and no message: the tag alone, no secondaryText (never a lone dot)', (_cell['kind'], _cell['stringValue'], 'secondaryText' in _cell), ('tag', 'Not ready', False))
_cell, _ = status_cell(_raw('g', [_c('Ready', 'True', 'Available'), _c('Synced', 'True', 'ReconcileSuccess')], managed=[{'path': 'x'}]))
check('ready: today\'s pills, unchanged', (_cell['kind'], [p['type'] for p in json.loads(_cell['stringValue'])]), ('conditions', ['Ready', 'Synced']))
_cell, _ = status_cell(_raw('h', [_c('Ready', 'True', 'ReconcilePaused'), _c('Synced', 'False', 'ReconcilePaused')]))
check('paused: today\'s Paused pill', (_cell['kind'], [p['type'] for p in json.loads(_cell['stringValue'])]), ('conditions', ['Paused']))
_cell, _ = status_cell(_raw('j', [_c('Ready', 'False', 'Degraded', 'Some parts are not ready.')], managed=[{'path': 'x'}]))
check('degraded (Ready=False, Degraded) keeps its pill: it was ready before, it is not being rolled out', _cell['kind'], 'conditions')
_cell, _ = status_cell(_raw('i', [_c('Ready', 'True', 'Available')], managed=[{'path': 'x'}], workloadHealthy=False))
check('ready but a workload is unhealthy: not in progress, today\'s pills', _cell['kind'], 'conditions')

# The Coverage column exists only when a row has a reading (a column of dashes is noise), and the columns the widget draws are those the
# expression returns: same order and same sizes as the static list, with Coverage in the middle or not at all.
_cols_expr = unwrap(next(e['expression'] for e in table['spec']['widgetDataTemplate'] if e['forPath'] == 'columns'))
_static = table['spec']['widgetData']['columns']
_keys = lambda out: [c['valueKey'] for c in out]
_without = jq(_cols_expr, {'filtered': [{'coverage': ''}, {}]})
_with = jq(_cols_expr, {'filtered': [{'coverage': ''}, {'coverage': '3/5'}]})
check('no row has a coverage reading: the column is not drawn', _keys(_without), [k for k in columns if k != 'coverage'])
check('one row has a coverage reading: the column is drawn, in its place', _keys(_with), columns)
check('the computed columns are the static ones, sizes included', _with, _static)
check('the computed columns pin and size the same way', [(c['valueKey'], c.get('fixed'), c.get('sizeToContent'), c.get('width')) for c in _with if c['valueKey'] in ('name', 'status')], [('name', 'left', None, None), ('status', None, True, None)])
# Which one, and is it healthy: the same order kubectl prints (NAME, then STATUS). Status is the second column with and without Coverage, so at a
# phone's width the pills are in the first view of the in-card scroll.
check('Status is the second column, Name the first, with and without Coverage', [_keys(_without)[:2], _keys(_with)[:2], columns[:2]], [['name', 'status']] * 3)
check('Namespace, Coverage and Created hold their widest (Italian) header and sort icon: the headers always read whole, the cells give way',
      {c['valueKey']: c.get('minWidth') for c in _static if c['valueKey'] in ('ns', 'coverage', 'age')}, {'ns': 96, 'coverage': 96, 'age': 100})

for line in failures:
    print(f'FAIL  {line}')
print(f'{"FAILED" if failures else "ok"}: compositions table — {len(columns)} columns, coverage rule'
      f' ({len(failures)} failure(s))')
raise SystemExit(1 if failures else 0)
