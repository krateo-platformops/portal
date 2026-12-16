#!/usr/bin/env python3
"""compositions-list's "not assessable" compositions: who is in the bucket, over the RA's own jq.

WHY. core-provider reports Ready=Unknown with reason `ZeroEvidence` when none of a composition's
managed children has readiness semantics it can read (unstructured-runtime v1.12.0 condition.go).
That is permanent and healthy, so compositions-list marks it `assessable: false` and keeps it out of
the Pending figures (`assessment`, `conditionCoverage`), and its `rail` says "No signal" with the
reason (`rail.reason`, "Ready=Unknown · ZeroEvidence: <the controller's message>").

`ChildrenForbidden` (core-provider 2.13.82, cdc childhealth.go) is NOT in that bucket: the controller
was REFUSED reading every child it could not otherwise assess, an RBAC defect. Since portal#719
(owner decision 2026-12-06; core-provider#851 makes the reason class failed from 2.13.162) it is
`failed` whatever Synced says: `.state` and `.railState` are `failed`, it is assessable, it counts in
the failed figures and not in `notAssessable`, and its reason line keeps the cause. (It was set aside
as "Children unreadable" from 2026-11-10 to 2026-12-06.)

THE RULE, and the one that is easy to get wrong: the bucket is matched on the REASON, exactly as
core-provider spells it. Unknown also comes with `InventoryNotRecorded` (transient by design), and
the set of reasons is open. So an Unknown with any other reason must stay Pending. A match on
`status == "Unknown"` alone passes the 057 case and fails the defect case below.

This was test-dashboard-assessable.py. The Dashboard's stat cards, coverage list and rail that drew
these fields are gone (the Dashboard is the platform inbox now, and test-dashboard-inbox.py holds
its own ZeroEvidence rule); the RA keeps the fields, so their rule is kept here, on the RA's output.

HOW. The fixture is krateo-057's 82 compositions as read on 2026-11-08 (65 Available, 14
AvailablePartialCoverage, 1 ReconcilePaused, 2 ZeroEvidence), trimmed to the fields the RA reads.
The RA's own jq (both stages) runs over it.

Usage: test-compositions-assessable.py
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
import json
import os
import re
import subprocess
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
import importlib.util as _ilu
_gspec = _ilu.spec_from_file_location('gen_reason_defs', os.path.join(HERE, 'gen-reason-defs.py'))
_gen = _ilu.module_from_spec(_gspec)
_gspec.loader.exec_module(_gen)
# Every Ready=Unknown row of core-provider's table at the pin (the generated readyUnknown* lists and readyUnevaluated are made of them).
UNKNOWN_ROWS = [e for e in _gen.ready_entries(_gen.load_tables()[_gen.COMPOSITION]) if e['status'] == 'Unknown' and e.get('reason')]
FIXTURE = os.path.join(HERE, 'fixtures', 'dashboard-compositions-057.json')

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy_dir = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', os.path.join(REPO, 'helm', chart), copy_dir], check=True)
        meta = os.path.join(copy_dir, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy_dir], capture_output=True, text=True, check=False)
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


def query(text):
    """plumbing jqutil.MaybeQuery: the jq between `${` and its matching `}`, or None for a literal."""
    start = text.find('${')
    if start < 0:
        return None
    depth, i = 1, start + 2
    while i < len(text):
        depth += {'{': 1, '}': -1}.get(text[i], 0)
        if depth == 0:
            return text[start + 2:i].strip()
        i += 1
    return None


# --- the RA, both stages ----------------------------------------------------------------------
PORTAL = render('portal')
RA = named(PORTAL, 'compositions-list')['spec']
STAGE = next(a for a in RA['api'] if a['name'] == 'allCompositions')['filter']


def compositions_list(items, filt=None):
    projected = jq(STAGE, {'allCompositions': {'items': items}})
    return jq(filt or RA['filter'], {'allCompositions': projected})


def coverage(out, t='Ready'):
    row = next((r for r in out['conditionCoverage'] if r['type'] == t), None)
    return row and (row['label'], row['percent'], row['note'])


def rail(out):
    return {i['name']: i['rail'] for i in out['list']}


with open(FIXTURE, encoding='utf-8') as fh:
    LIVE = json.load(fh)


def unknown(name, reason):
    return {'apiVersion': 'composition.krateo.io/v0-1-0', 'kind': 'Synthetic',
            'metadata': {'name': name, 'namespace': 'krateo-system', 'uid': f'uid-{name}',
                         'creationTimestamp': '2026-11-01T00:00:00Z'},
            'status': {'conditions': [{'type': 'Ready', 'status': 'Unknown', 'reason': reason, 'message': ''},
                                      {'type': 'Synced', 'status': 'True', 'reason': 'ReconcileSuccess'}]}}


def ready_reason(item):
    return next((c['reason'] for c in item['status']['conditions'] if c['type'] == 'Ready'), None)


# core-provider 2.13.82's message for this reason (childrenForbiddenMessage + withUnreadable).
FORBIDDEN_MSG = ('Composition health is unknown: none of its 3 managed children could be health-evaluated '
                 '(3 of 3 managed children could NOT BE READ — this controller\'s ServiceAccount was refused '
                 'access, which is a gap in the generated RBAC rather than a problem with the children: '
                 'Deployment/web, Service/web, ConfigMap/web-config)')
FORBIDDEN = unknown('children-forbidden', 'ChildrenForbidden')
FORBIDDEN['status']['conditions'][0]['message'] = FORBIDDEN_MSG
DEFECTS = [unknown('inventory-not-recorded', 'InventoryNotRecorded'), unknown('some-new-reason', 'SomeNewReason')]
CREATING = unknown('creating', 'Creating')
CREATING['status']['conditions'][0]['status'] = 'False'

check('the fixture is the 057 mix', sorted({r: [ready_reason(i) for i in LIVE].count(r)
                                            for r in map(ready_reason, LIVE)}.items()),
      [('Available', 65), ('AvailablePartialCoverage', 14), ('ReconcilePaused', 1), ('ZeroEvidence', 2)])
SILENT = {'event-health', 'model-configs'}


def ready_reason_of(item):
    """The Ready reason of a compositions-list item (its conditions, as the RA keeps them)."""
    return next((c.get('reason', '') for c in item.get('conditions', []) if c.get('type') == 'Ready'), '')
check('the fixture\'s ZeroEvidence pair', sorted(i['metadata']['name'] for i in LIVE if ready_reason(i) == 'ZeroEvidence'), sorted(SILENT))

# --- 1. krateo-057 as it is -----------------------------------------------------------------------
out = compositions_list(LIVE)
# 79 of 80 healthy: the ReconcilePaused composition is Paused, not healthy (it reports Ready=True on
# purpose, and was counted healthy until root-pages slice 3a).
check('057: assessment', out['assessment'],
      {'total': 82, 'assessable': 80, 'notAssessable': 2, 'pending': 0, 'healthyPercent': 98, 'pendingPercent': 0})
check('057: the ReconcilePaused composition is paused, not healthy',
      sorted({(i['state'], i['railState']) for i in out['list'] if ready_reason_of(i) == 'ReconcilePaused'}), [('paused', 'paused')])
check('057: coverage Ready counts the assessable, and says how many it left out',
      coverage(out), ('80/80', 100, '+ 2 not assessable (no readiness signal)'))
check('057: no other coverage row carries a note', sorted(r['type'] for r in out['conditionCoverage'] if r['type'] != 'Ready' and r['note']), [])
REASONS = {n: f'Ready=Unknown · ZeroEvidence: none of its {k} managed children could be health-evaluated '
              '(no readiness semantics this controller knows how to read)'
           for n, k in [('event-health', 5), ('model-configs', 3)]}
for name in sorted(SILENT):
    check(f'057: {name} rail is No signal, with its reason', rail(out)[name],
          {'percent': 0, 'state': 'notAssessable', 'label': 'No signal', 'reason': REASONS[name]})
check('057: only the not assessable rows carry rail.reason', sorted(n for n, r in rail(out).items() if r.get('reason')), sorted(SILENT))
check('057: .state and .railState are unknown for them, as the composition page says',
      sorted({(i['state'], i['railState']) for i in out['list'] if i['name'] in SILENT}), [('unknown', 'unknown')])

# --- 2. ChildrenForbidden is failed, not set aside; other Unknowns stay Pending ------------------
out = compositions_list(LIVE + [FORBIDDEN] + DEFECTS)
SET_ASIDE = SILENT
check('defects: assessment', out['assessment'],
      {'total': 85, 'assessable': 83, 'notAssessable': 2, 'pending': 2, 'healthyPercent': 95, 'pendingPercent': 2})
check('defects: coverage Ready', coverage(out), ('80/83', 96, '+ 2 not assessable (no readiness signal)'))
item = next(i for i in out['list'] if i['name'] == 'children-forbidden')
check('defects: children-forbidden is assessable and failed', (item['assessable'], item['state'], item['railState']),
      (True, 'failed', 'failed'))
check('defects: children-forbidden rail is the failed bar, with no reason of its own', item['rail'],
      {'percent': 20, 'state': 'failed', 'label': '20%'})
check('defects: the not assessable count excludes ChildrenForbidden and includes ZeroEvidence',
      (out['assessment']['notAssessable'], sorted(i['name'] for i in out['list'] if not i['assessable'])), (2, sorted(SILENT)))
check('defects: the failed count includes ChildrenForbidden', (out['counts']['failed'], 'children-forbidden' in
      [i['name'] for i in out['list'] if i['state'] == 'failed']), (1, True))
check('defects: no state is `unreadable`', ('unreadable' in out['counts'], 'unreadable' in ({i['state'] for i in out['list']} | {i['railState'] for i in out['list']})), (False, False))
for d in DEFECTS:
    name = d['metadata']['name']
    item = next(i for i in out['list'] if i['name'] == name)
    check(f'defects: {name} is assessable and pending', (item['assessable'], item['state'], item['railState']), (True, 'pending', 'pending'))
    check(f'defects: {name} keeps its pending bar, no reason', item['rail'], {'percent': 50, 'state': 'pending', 'label': '50%'})
check('defects: only the not assessable rows carry rail.reason', sorted(n for n, r in rail(out).items() if r.get('reason')), sorted(SET_ASIDE))
item = compositions_list([CREATING])['list'][0]
check('creating: assessable and pending', (item['assessable'], item['state'], item['railState']), (True, 'pending', 'pending'))
CREATING2 = copy.deepcopy(CREATING)
CREATING2['metadata'].update(name='creating-2', uid='uid-creating-2')
out = compositions_list(LIVE + [FORBIDDEN] + DEFECTS + [CREATING, CREATING2])
check('creating: counted pending with the two other Unknowns, and pendingPercent from the same set',
      (out['assessment']['pending'], out['assessment']['pendingPercent'], out['assessment']['healthyPercent']), (4, 4, 92))
HELM_PENDING = unknown('helm-pending', 'PendingHelmOperation')
HELM_PENDING['status']['conditions'][0]['status'] = 'False'
item = compositions_list([HELM_PENDING])['list'][0]
check('pending helm operation: assessable and pending, never failed', (item['assessable'], item['state'], item['railState']), (True, 'pending', 'pending'))
for reason in ('HelmOperationInProgress', 'Deleting'):
    row = unknown(reason.lower(), reason)
    row['status']['conditions'][0]['status'] = 'False'
    item = compositions_list([row])['list'][0]
    check(f'{reason}: assessable and pending, never failed', (item['assessable'], item['state'], item['railState']), (True, 'pending', 'pending'))
only_creating = compositions_list([CREATING])['assessment']
check('only Creating: one pending, all of the assessable', (only_creating['pending'], only_creating['pendingPercent']), (1, 100))

# --- 2b. an unrecognised Ready=Unknown whose reconcile is FAILING is failed (decided 2026-11-14) -----
# alerts-page on krateo-057 read Ready=Unknown/ObserveFailed with Synced=False/ReconcileError: its helm
# upgrade was refused on every attempt, and it showed as "pending", as if it were converging. Synced=False
# is the reconcile's own verdict, so an unrecognised Unknown with it is a failure. With Synced True or
# absent it stays pending (a first observe in flight). ZeroEvidence keeps its state; ChildrenForbidden is failed with or without it (2c).
def synced_false(item):
    item = copy.deepcopy(item)
    synced = [c for c in item['status']['conditions'] if c['type'] == 'Synced']
    assert len(synced) == 1, item['metadata']['name']
    synced[0].update(status='False', reason='ReconcileError')
    return item
for reason in ('ObserveFailed', 'SomeNewReason', 'InventoryNotRecorded', 'ChildrenNotObserved'):
    item = compositions_list([synced_false(unknown(f'u-{reason.lower()}', reason))])['list'][0]
    check(f'Unknown/{reason} + Synced=False: failed', (item['state'], item['railState'], item['rail']['state']), ('failed', 'failed', 'failed'))
    item = compositions_list([unknown(f'u-{reason.lower()}', reason)])['list'][0]
    check(f'Unknown/{reason} + Synced=True: ' + ('unevaluated, so Unknown' if reason == 'ObserveFailed' else 'still pending'), (item['state'], item['railState']),
          ('unknown', 'unknown') if reason == 'ObserveFailed' else ('pending', 'pending'))
item = synced_false(unknown('u-gracefully-paused', 'ReconcileGracefullyPaused'))
item['status']['conditions'][1]['reason'] = 'SyncedGracefullyPaused'
item = compositions_list([item])['list'][0]
check('Unknown/ReconcileGracefullyPaused + Synced=False/SyncedGracefullyPaused: paused', item['state'], 'paused')
item = compositions_list([synced_false(only_silent_0 := next(i for i in LIVE if ready_reason(i) == 'ZeroEvidence'))])['list'][0]
check('Unknown/ZeroEvidence + Synced=False: still not assessable, not failed', (item['assessable'], item['state']), (False, 'unknown'))

# --- 2c. ChildrenForbidden is failed whatever Synced is (portal#719) ----------------------------------
def synced_unknown(item):
    item = copy.deepcopy(item)
    next(c for c in item['status']['conditions'] if c['type'] == 'Synced').update(status='Unknown', reason='Unknown')
    return item
def synced_absent(item):
    item = copy.deepcopy(item)
    item['status']['conditions'] = [c for c in item['status']['conditions'] if c['type'] != 'Synced']
    return item
for label, variant in [('Synced=True', FORBIDDEN), ('Synced=Unknown', synced_unknown(FORBIDDEN)),
                       ('Synced=False', synced_false(FORBIDDEN)), ('no Synced', synced_absent(FORBIDDEN))]:
    item = compositions_list([variant])['list'][0]
    check(f'Unknown/ChildrenForbidden + {label}: failed, assessable',
          (item['assessable'], item['state'], item['railState'], item['rail']['state']), (True, 'failed', 'failed', 'failed'))
    check(f'Unknown/ChildrenForbidden + {label}: the reason line keeps the cause',
          [(c['reason'], c['message']) for c in item['conditions'] if c['type'] == 'Ready'], [('ChildrenForbidden', FORBIDDEN_MSG)])

# --- 2d. Every Ready=Unknown reason in the table reads as its class says, and a changed class changes the answer ------------
# The state define reads a reason's class from the generated lists (readyUnknownHealthy/Converging/Failed) and names none (ZeroEvidence is
# the portal's own carve-out: nothing could be judged). So each table row is run with Synced=True and Synced=False; then, as a MUTATION,
# the row's class is changed in the RA's own program (the defs text it includes), and the answer must change, or the check is not
# guarding the table. The healthy class is not mutated: a paused composition reads paused whatever its class.
check('the table lists Unknown reasons of every class', sorted({e['verdict'] for e in UNKNOWN_ROWS}), ['converging', 'failed', 'healthy', 'unevaluated'])


def table_state(r, v, synced):
    if v == 'failed':
        return 'failed'
    if r == 'ZeroEvidence' or (v == 'unevaluated' and synced):
        return 'unknown'  # a reason nothing could be judged on reads Unknown, never Pending (the row says "cannot be assessed")
    if v == 'healthy':
        return None
    return 'pending' if synced else 'failed'


def state_of(r, synced, filt=None):
    item = unknown(f'tbl-{r.lower()}', r)
    if not synced:
        item = synced_false(item)
    return compositions_list([item], filt)['list'][0]['state'] if filt else compositions_list([item])['list'][0]['state']


LISTS = re.search(r'def readyUnknownHealthy: \[[^\]]*\]; def readyUnknownConverging: \[[^\]]*\]; def readyUnknownFailed: \[[^\]]*\];', RA['filter'])
assert LISTS, 'the RA program carries no readyUnknown lists: update this mutation'
for e in UNKNOWN_ROWS:
    r, v = e['reason'], e['verdict']
    for synced in (True, False):
        got, want = state_of(r, synced), table_state(r, v, synced)
        if want is None:
            check(f'table: Unknown/{r} ({v}) Synced={synced}: never failed', got != 'failed', True)
        else:
            check(f'table: Unknown/{r} ({v}) Synced={synced}', got, want)
    if v in ('failed', 'converging'):
        to = 'Converging' if v == 'failed' else 'Failed'
        frm = v.title()
        text = LISTS.group(0)
        assert f'"{r}"' in text.split(f'def readyUnknown{frm}: ')[1].split(';')[0], (r, frm)
        parts = {n: json.loads(text.split(f'def readyUnknown{n}: ')[1].split(';')[0]) for n in ('Healthy', 'Converging', 'Failed')}
        parts[frm].remove(r)
        parts[to].append(r)
        mutated = ' '.join(f'def readyUnknown{n}: {json.dumps(parts[n])};' for n in ('Healthy', 'Converging', 'Failed'))
        MUT = RA['filter'].replace(text, mutated)
        differs = any(state_of(r, sy, MUT) != table_state(r, v, sy) for sy in (True, False))
        check(f'mutation: Unknown/{r} moved {v} -> {to.lower()} in the lists changes the answer (the table checks catch it)', differs, True)

# --- 3. nothing to set aside ------------------------------------------------------------------------
NONE = [i for i in LIVE if ready_reason(i) != 'ZeroEvidence'] + DEFECTS
out = compositions_list(NONE)
check('none: nothing set aside', (out['assessment']['notAssessable'], coverage(out)), (0, ('80/82', 97, '')))
check('none: no row carries rail.reason', sorted(i['name'] for i in out['list'] if 'reason' in i['rail']), [])

# --- 4. edges -------------------------------------------------------------------------------------
out = compositions_list([])
check('empty: no division by zero', out['assessment'],
      {'total': 0, 'assessable': 0, 'notAssessable': 0, 'pending': 0, 'healthyPercent': 0, 'pendingPercent': 0})
only_silent = [i for i in LIVE if ready_reason(i) == 'ZeroEvidence']
check('all silent: nothing assessable, nothing pending',
      {k: compositions_list(only_silent)['assessment'][k] for k in ('assessable', 'notAssessable', 'pending')},
      {'assessable': 0, 'notAssessable': 2, 'pending': 0})
odd = copy.deepcopy(only_silent[0])
odd['status']['conditions'][0]['status'] = 'False'
check('ZeroEvidence on Ready=False is not set aside', compositions_list([odd])['list'][0]['assessable'], True)
check('ZeroEvidence on Ready=False carries no rail.reason', 'reason' in compositions_list([odd])['list'][0]['rail'], False)
odd = copy.deepcopy(FORBIDDEN)
odd['status']['conditions'][0]['status'] = 'False'
check('ChildrenForbidden on Ready=False is assessable, and failed',
      (compositions_list([odd])['list'][0]['assessable'], compositions_list([odd])['list'][0]['rail']['state']), (True, 'failed'))
check('Unknown/Forbidden is not ChildrenForbidden', compositions_list([unknown('forbidden', 'Forbidden')])['list'][0]['assessable'], True)
bare = copy.deepcopy(only_silent[0])
bare['status']['conditions'][0]['message'] = ''
check('ZeroEvidence with no message: the reason is the condition alone',
      compositions_list([bare])['list'][0]['rail']['reason'], 'Ready=Unknown · ZeroEvidence')
bare['status']['conditions'][0].pop('message')
check('ZeroEvidence with the message absent: the reason is the condition alone',
      compositions_list([bare])['list'][0]['rail']['reason'], 'Ready=Unknown · ZeroEvidence')
bare['status']['conditions'][0]['message'] = 'no child reports readiness'
check('ZeroEvidence with another message: kept whole',
      compositions_list([bare])['list'][0]['rail']['reason'], 'Ready=Unknown · ZeroEvidence: no child reports readiness')

# --- 5. no composition-state template still emits `unreadable` (portal#719) -------------------------
# The state is gone from the rule, so a reader that still names it is dead code that can be revived by a
# copy of an old template. The composition-architecture and composition-detail `unreadable` are the
# caller's own access (a read that was refused), a different thing, and are not composition states.
import re
HELM = os.path.join(REPO, 'helm')
STATE_FILES = ['restaction.compositions-list.yaml', 'list.blueprint-detail-compositions.yaml', 'listy.compositions-cards.yaml',
               'listy.compositions-longest.yaml', 'piechart.compositions-by-state.yaml', 'listy.obs-recon-cards.yaml',
               'piechart.obs-recon-by-state.yaml', 'table.compositions-table.yaml', 'table.obs-recon-table.yaml',
               'restaction.obs-reconciliation.yaml', 'restaction.dashboard-inbox.yaml', '_composition-state.tpl']
stale = []
for root, _, files in os.walk(HELM):
    if os.sep + 'tests' in root:
        continue
    for f in files:
        if f in STATE_FILES:
            with open(os.path.join(root, f), encoding='utf-8') as fh:
                for n, line in enumerate(fh, 1):
                    if re.search(r'"unreadable"|\bunreadable:|Children unreadable', line):
                        stale.append(f'{os.path.relpath(os.path.join(root, f), HELM)}:{n}')
check('no composition-state template emits "unreadable"', stale, [])

for line in failures:
    print(f'FAIL  {line}')
print(f'{"FAILED" if failures else "ok"}: compositions-list not-assessable bucket ({len(failures)} failure(s))')
raise SystemExit(1 if failures else 0)
