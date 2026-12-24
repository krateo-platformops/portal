#!/usr/bin/env python3
"""The composition header's health pill, over the chart's OWN jq.

The pill has to read Ready's REASON, because the status alone misreads two states:

  Creating   is False, but converging rather than broken. Its workloads are usually unhealthy too,
             so the workloadHealthy branch must not reach it first.
  Paused     is True on a composition nothing is reconciling.

THE STRINGS BELOW ARE THE VALUES core-provider EMITS, copied from childhealth.go and condition.go and
seen live on the demo cluster. A Go identifier is not a value: `ReasonReconcilePausedReady` emits
`ReconcilePaused`, and no reason is called `Paused`. A misspelling here would pass silently, because
the fallback for an unrecognised reason is simply the old pill.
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
REPO = os.path.dirname(HERE)
import importlib.util as _ilu
_gspec = _ilu.spec_from_file_location('gen_reason_defs', os.path.join(HERE, 'gen-reason-defs.py'))
_gen = _ilu.module_from_spec(_gspec)
_gspec.loader.exec_module(_gen)
# Every Ready=Unknown row of core-provider's table at the pin (the generated readyUnknown* lists and readyUnevaluated are made of them).
UNKNOWN_ROWS = [e for e in _gen.ready_entries(_gen.load_tables()[_gen.COMPOSITION]) if e['status'] == 'Unknown' and e.get('reason')]
CHART = os.path.join(REPO, 'helm', 'compositions-page')
JQ = os.environ.get('JQ', 'jq')

# (Ready status, Ready reason, workloadHealthy) -> the pill
CASES = [
    ('True', 'Available', True, 'Ready', 'green'),
    ('True', 'Available', None, 'Ready', 'green'),
    ('True', 'AvailablePartialCoverage', True, 'Ready', 'green'),
    ('True', 'Available', False, 'Degraded', 'orange'),
    ('False', 'Creating', None, 'Creating', 'orange'),
    # core-provider #828: the chart projects some of its parts not ready. Converging, so the attention colour, never red, whatever the
    # workload says (it is the reason's own label, ahead of the workloadHealthy branch).
    ('False', 'Degraded', None, 'Degraded', 'orange'),
    ('False', 'Degraded', False, 'Degraded', 'orange'),
    ('False', 'Degraded', True, 'Degraded', 'orange'),
    ('False', 'Creating', False, 'Creating', 'orange'),
    # PendingHelmOperation: core-provider writes it only inside its grace period (a helm operation in
    # flight); past the grace it rolls the release back and normal conditions replace it. Converging,
    # so orange Pending, never red (decided 2026-11-15).
    ('False', 'PendingHelmOperation', None, 'Pending', 'orange'),
    ('False', 'PendingHelmOperation', False, 'Pending', 'orange'),
    # The other two Ready=False reasons core-provider's generated table marks converging.
    ('False', 'HelmOperationInProgress', None, 'Pending', 'orange'),
    ('False', 'HelmOperationInProgress', False, 'Pending', 'orange'),
    ('False', 'Deleting', None, 'Deleting', 'orange'),
    ('False', 'Deleting', False, 'Deleting', 'orange'),
    ('True', 'ReconcilePaused', True, 'Paused', 'gray'),
    ('True', 'ReconcileGracefullyPaused', None, 'Paused', 'gray'),
    ('True', 'ReconcilePaused', False, 'Paused', 'gray'),
    ('False', 'Unavailable', None, 'NotReady', 'red'),
    # The management-policy reasons (core-provider#598). A create or a recovery the policy withholds will
    # not happen by itself, so it is failed, never Creating or Pending; an update it withholds leaves a
    # healthy composition at its installed chart, so it reads Ready.
    ('False', 'CreateWithheldByPolicy', None, 'NotReady', 'red'),
    ('False', 'RecoveryWithheldByPolicy', None, 'NotReady', 'red'),
    ('True', 'UpdateWithheldByPolicy', None, 'Ready', 'green'),
    # Ready False with an unhealthy workload is Not ready, as the list and the Status card say (one state ladder: compositionVerdict); Unhealthy is only the reason of the Workload condition.
    ('False', 'Unavailable', False, 'NotReady', 'red'),
    ('Unknown', 'ZeroEvidence', None, 'Unknown', 'gray'),
    ('Unknown', 'ChildrenForbidden', None, 'NotReady', 'red'),
    # core-provider #821: the RBAC grant is not in place (COMPOSITION_CONTROLLER_RBAC_GRANT=wait). Gray Unknown, never red, never Creating;
    # the release keeps running, so a healthy or an unhealthy workload does not turn it into NotReady either.
    ('Unknown', 'GrantNotSettled', None, 'Unknown', 'gray'),
    ('Unknown', 'GrantNotSettled', True, 'Unknown', 'gray'),
    (None, None, None, 'Unknown', 'gray'),
]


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
        proc = subprocess.run(['helm', 'template', 'c', copy, '--set', 'namespace=krateo-composition'],
                              capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def tags_program():
    header = next(d for d in render() if d.get('metadata', {}).get('name') == 'composition-detail-page-header')
    expr = next(t['expression'] for t in header['spec']['widgetDataTemplate'] if t['forPath'] == 'tags')
    return expr.strip().removeprefix('${').removesuffix('}').strip()


def pill(program, status, reason, healthy, synced=None):
    conditions = [] if status is None else [{'type': 'Ready', 'status': status, 'reason': reason}]
    if synced is not None:
        conditions.append({'type': 'Synced', 'status': synced[0], 'reason': synced[1]})
    data = {'detail': {'status': {'conditions': conditions}}, 'workloadHealthy': healthy}
    proc = subprocess.run(_jqprog.argv(JQ, program), input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f'jq failed: {proc.stderr.strip()}')
    return json.loads(proc.stdout)[0]


def rail_failures():
    """The Status card carries no state badge of its own: the pill beside the name and the sentence under the title say the state once, and Synced is a condition, read under Conditions and metadata."""
    card = next(d for d in render() if d.get('kind') == 'Card' and d['metadata']['name'].endswith('composition-detail-status'))
    extra = [k for k in card['spec']['widgetData'] if k.startswith('extra')] + [t['forPath'] for t in card['spec']['widgetDataTemplate'] if t['forPath'].startswith('extra')]
    if extra:
        print(f'FAIL the Status card carries a badge of its own: {extra}')
    print('Status card: no badge of its own' if not extra else 'Status card: badge present')
    return 1 if extra else 0


def exception_failures():
    ra = next(d for d in render() if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'composition-architecture')
    text = ra['spec']['filter']
    start = text.index('def exception:')
    # exception reads the shared converging set (portal.readyReasonDefs, rendered at the filter's top).
    defs = next(line for line in text.splitlines() if line.strip().startswith('def readyFalseConverging:'))
    body = defs + '\n' + text[start:text.index('end;', start) + len('end;')]
    cases = [
        # The FlowChart CRD allows exactly NotReady and NotSynced: converging and paused carry none.
        ([('Synced', 'False', 'ReconcilePaused')], None),
        ([('Synced', 'False', 'ReconcileGracefullyPaused')], None),
        ([('Synced', 'False', 'ReconcileError')], 'NotSynced'),
        ([('Synced', 'False', 'ManagementPolicyInvalid')], 'NotSynced'),
        ([('Synced', 'False', 'DeletionPolicyInvalid')], 'NotSynced'),
        # An invalid management policy acts as observe: create withheld (failed) and the spec error both show.
        ([('Ready', 'False', 'CreateWithheldByPolicy'), ('Synced', 'False', 'ManagementPolicyInvalid')], 'NotSynced'),
        ([('Ready', 'False', 'Creating')], None),
        ([('Ready', 'False', 'PendingHelmOperation')], None),
        ([('Ready', 'False', 'HelmOperationInProgress')], None),
        ([('Ready', 'False', 'Deleting')], None),
        ([('Ready', 'False', 'Creating'), ('Synced', 'False', 'ReconcileError')], 'NotSynced'),
        ([('Ready', 'False', 'Unavailable')], 'NotReady'),
        ([('Ready', 'True', 'Available'), ('Synced', 'True', 'ReconcileSuccess')], None),
    ]
    bad = 0
    for conds, label in cases:
        data = {'status': {'conditions': [{'type': t, 'status': st, 'reason': r} for t, st, r in conds]}}
        out = subprocess.run(_jqprog.argv(JQ, body + ' exception | if . == null then null else .label end'),
                             input=json.dumps(data), capture_output=True, text=True, check=True).stdout
        if json.loads(out) != label:
            bad += 1
            print(f'FAIL exception {conds}: got {out.strip()}, want {label}')
    print(f'{len(cases) - bad}/{len(cases)} architecture exceptions ok')
    return bad


def main():
    program = tags_program()
    failures = rail_failures() + exception_failures()
    for status, reason, healthy, label, color in CASES:
        got = pill(program, status, reason, healthy)
        if (got['label'], got['color']) != (label, color):
            failures += 1
            print(f'FAIL Ready={status}/{reason} workloadHealthy={healthy}: '
                  f'got {got["label"]}/{got["color"]}, want {label}/{color}')
    # An unrecognised Unknown whose reconcile fails is NotReady, not Unknown (decided 2026-11-14).
    for status, reason, synced, label, color in [
            ('Unknown', 'ObserveFailed', ('False', 'ReconcileError'), 'NotReady', 'red'),
            ('Unknown', 'SomeNewReason', ('False', 'ReconcileError'), 'NotReady', 'red'),
            ('Unknown', 'ObserveFailed', ('True', 'ReconcileSuccess'), 'Unknown', 'gray'),
            # core-provider #835: its Synced=False is always an unrelated fault on the composition, so failed; with Synced=True it waits.
            ('Unknown', 'ChildrenNotObserved', ('False', 'ReconcileError'), 'NotReady', 'red'),
            # the header pill prints Unknown for a waiting Unknown, as for ObserveFailed; the list state is pending (test-compositions-assessable)
            ('Unknown', 'ChildrenNotObserved', ('True', 'ReconcileSuccess'), 'Unknown', 'gray'),
            # core-provider #836: Paused wins over the Synced=False that pausing writes.
            ('Unknown', 'ReconcileGracefullyPaused', ('False', 'SyncedGracefullyPaused'), 'Paused', 'gray'),
            ('Unknown', 'ZeroEvidence', ('False', 'ReconcileError'), 'Unknown', 'gray'),
            ('Unknown', 'ChildrenForbidden', ('False', 'ReconcileError'), 'NotReady', 'red'),
            ('Unknown', 'ChildrenForbidden', ('True', 'ReconcileSuccess'), 'NotReady', 'red')]:
        got = pill(program, status, reason, None, synced)
        if (got['label'], got['color']) != (label, color):
            failures += 1
            print(f'FAIL Ready={status}/{reason} Synced={synced}: got {got["label"]}/{got["color"]}, want {label}/{color}')
    # Every Ready=Unknown reason in core-provider's table reads as its class says (the pill reads the generated lists).
    for row in UNKNOWN_ROWS:
        r, v = row['reason'], row['verdict']
        for synced in (('True', 'ReconcileSuccess'), ('False', 'ReconcileError')):
            got = pill(program, 'Unknown', r, None, synced)
            failed_label = got['label'] == 'NotReady'
            if v == 'failed':
                ok = failed_label
            elif r == 'ZeroEvidence':
                ok = got['label'] == 'Unknown'
            elif v == 'healthy':
                ok = not failed_label
            else:
                ok = failed_label == (synced[0] == 'False')
            if not ok:
                failures += 1
                print(f'FAIL table Ready=Unknown/{r} ({v}) Synced={synced[0]}: pill reads {got["label"]}/{got["color"]}')
    # MUTATION: a table row's class changed in the pill's own program (the defs it includes) must change the answer, or the checks above
    # are not guarding the table. failed <-> converging only: a paused composition reads Paused whatever its class.
    import re
    lists = re.search(r'def readyUnknownHealthy: \[[^\]]*\]; def readyUnknownConverging: \[[^\]]*\]; def readyUnknownFailed: \[[^\]]*\];', program)
    assert lists, 'the pill program carries no readyUnknown lists: update this mutation'
    base = {n: json.loads(lists.group(0).split(f'def readyUnknown{n}: ')[1].split(';')[0]) for n in ('Healthy', 'Converging', 'Failed')}
    for row in UNKNOWN_ROWS:
        r, v = row['reason'], row['verdict']
        if v not in ('failed', 'converging'):
            continue
        frm, to = ('Failed', 'Converging') if v == 'failed' else ('Converging', 'Failed')
        parts = {n: list(x) for n, x in base.items()}
        parts[frm].remove(r)
        parts[to].append(r)
        mutant = program.replace(lists.group(0), ' '.join(f'def readyUnknown{n}: {json.dumps(parts[n])};' for n in ('Healthy', 'Converging', 'Failed')))
        changed = any(pill(mutant, 'Unknown', r, None, sy)['label'] != pill(program, 'Unknown', r, None, sy)['label']
                      for sy in (('True', 'ReconcileSuccess'), ('False', 'ReconcileError')))
        if not changed:
            failures += 1
            print(f'FAIL mutation: Ready=Unknown/{r} moved {v} -> {to.lower()} in the pill program does not change the pill (the table checks would not catch it)')
    # A failed upgrade leaves Ready as it was (core-provider 2.13.176: Synced=False/ReconcileError only), so the title says it beside Ready, from the rollout's own headline.
    def tags(rollout, ready='True'):
        data = {'detail': {'status': {'conditions': [{'type': 'Ready', 'status': ready, 'reason': 'Available'}]}}, 'workloadHealthy': True, 'rollout': rollout}
        out = subprocess.run(_jqprog.argv(JQ, program), input=json.dumps(data), capture_output=True, text=True, check=False)
        return json.loads(out.stdout) if out.returncode == 0 else out.stderr
    FU = {'phase': 'ready', 'headline': 'The last change failed', 'headlineKey': 'app.compositions.rollout.last-change-failed', 'syncFailed': True}
    for label, got, want in [
            ('Ready beside a failed change', [(t['label'], t['color'], t.get('labelKey')) for t in tags(FU)], [('Ready', 'green', 'app.shared.composition-state.healthy'), ('The last change failed', 'red', 'app.compositions.rollout.last-change-failed')]),
            ('a healthy composition has the one pill', [t['label'] for t in tags({'phase': 'ready', 'headline': 'Ready', 'headlineKey': 'app.compositions.rollout.ready'})], ['Ready']),
            ('a failed phase does not repeat itself', [t['label'] for t in tags({**FU, 'phase': 'failed'}, ready='False')], ['NotReady'])]:
        if got != want:
            failures += 1
            print(f'FAIL {label}: got {got}, want {want}')
    print(f'{len(CASES)} pill cases, {failures} failure(s) in all')
    return min(failures, 125)


if __name__ == '__main__':
    sys.exit(main())
