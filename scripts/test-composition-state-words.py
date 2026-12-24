#!/usr/bin/env python3
"""ONE composition, three places that say its state: the page header's pill (pageheader.composition-detail), the Status card's first line
(composition-resources' rollout headline, or its verdict for a paused / unassessable one) and the Compositions list row (table.compositions-table:
the Status cell and the Reconcile tag). They read ONE ladder (portal.compositionStateDefs: compositionVerdict) and must never contradict each other.

THE TABLE below is the contract, one row per case, with the word each place prints. The card may be MORE PRECISE than the pill ("Upgrade failed" under
"Not ready"), never a different verdict. A state the shared ladder can produce that no row covers makes this test red (a new state needs an entry), and
every word the pill prints must be one of the approved state words (WORDS).

CONTROL: run against the tree before this change (the pill had its own ladder), the "workload unhealthy" row is red: the pill said "Unhealthy" for a
composition the list and the card called "Not ready".
Usage: test-composition-state-words.py [--print] (prints the actual table instead of checking). Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--print',), valued=())
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
CHART = os.path.join(REPO, 'helm', 'compositions-page')
JQ = os.environ.get('JQ', 'jq')
PRINT = '--print' in sys.argv


def cond(t, s, r='', m=''):
    return {'type': t, 'status': s, 'reason': r, 'message': m}


RT, SY = cond('Ready', 'True', 'Available'), cond('Synced', 'True', 'ReconcileSuccess')
# name, conditions, workloadHealthy, has status.managed (installed before), (healthy resources, total resources)
CASES = [
    ('Ready True, 3 of 3 resources', [RT, SY], None, True, (3, 3)),
    ('Ready True, no resources registered', [RT, SY], None, True, (0, 0)),
    ('Ready False ReconcileError', [cond('Ready', 'False', 'ReconcileError', 'x'), SY], None, True, (0, 0)),
    ('Ready False ReconcileError, Synced False too', [cond('Ready', 'False', 'ReconcileError', 'x'), cond('Synced', 'False', 'ReconcileError')], None, True, (0, 0)),
    ('Ready False ReconcileError, 3 of 3 resources healthy', [cond('Ready', 'False', 'ReconcileError', 'x'), SY], None, True, (3, 3)),
    ('Ready False InstallFailing', [cond('Ready', 'False', 'InstallFailing', 'x'), SY], None, True, (0, 0)),
    ('Ready False InstallFailing, never installed', [cond('Ready', 'False', 'InstallFailing', 'x'), SY], None, False, (0, 0)),
    ('Ready False Degraded', [cond('Ready', 'False', 'Degraded', 'x'), SY], None, True, (1, 3)),
    ('Ready False Degraded, no managed key', [cond('Ready', 'False', 'Degraded', 'x'), SY], None, False, (1, 3)),
    ('Ready False Creating', [cond('Ready', 'False', 'Creating', 'x'), SY], None, True, (1, 3)),
    ('Ready False Creating, no managed key', [cond('Ready', 'False', 'Creating', 'x'), SY], None, False, (0, 0)),
    ('Ready True, Synced False', [RT, cond('Synced', 'False', 'ReconcileError', 'x')], None, True, (3, 3)),
    ('Paused, Ready True', [cond('Ready', 'True', 'ReconcilePaused'), SY], None, True, (3, 3)),
    ('Paused, Ready False', [cond('Ready', 'False', 'ReconcilePaused'), SY], None, True, (3, 3)),
    ('no conditions', [], None, False, (0, 0)),
    ('Ready False ReconcileError, workload unhealthy', [cond('Ready', 'False', 'ReconcileError', 'x'), SY], False, True, (1, 3)),
    ('Ready True, workload unhealthy', [RT, SY], False, True, (1, 3)),
    ('Ready Unknown ZeroEvidence', [cond('Ready', 'Unknown', 'ZeroEvidence'), SY], None, True, (0, 0)),
    ('Ready False HelmOperationInProgress', [cond('Ready', 'False', 'HelmOperationInProgress'), SY], None, True, (0, 0)),
]

# The words. Each state of the shared ladder has ONE pill word and ONE list word; the card's first line may be more precise (the set of its words is per case).
PILL_FOR_STATE = {'healthy': {'Ready'}, 'drift': {'Ready'}, 'failed': {'Not ready'}, 'degraded': {'Degraded'}, 'paused': {'Paused'},
                  'unknown': {'Unknown'}, 'pending': {'Pending', 'Creating', 'Deleting', 'Unknown'}}
LIST_RECONCILE_FOR_STATE = {'healthy': 'Converged', 'drift': 'Drift', 'failed': 'Failed', 'degraded': 'Degraded', 'paused': 'Paused', 'unknown': 'Unknown', 'pending': 'Pending'}
# A card line must be compatible with the state (it may say more, never the opposite): words that would CONTRADICT each state.
CARD_FORBIDDEN = {'failed': {'Ready', 'Installing', 'Waiting for Krateo to accept it'},
                  'healthy': {'Not ready', 'Installation failed', 'Upgrade failed'},
                  'drift': {'Not ready', 'Installation failed', 'Upgrade failed'},
                  'degraded': {'Accepted, installation has not started', 'Ready', 'Not ready', 'Installation failed'},
                  'paused': {'Ready', 'Not ready', 'Installation failed'},
                  'pending': {'Ready', 'Not ready', 'Accepted, installation has not started'},
                  'unknown': {'Ready', 'Not ready'}}
# What each case must print: (pill, list reconcile tag, card first line). None = the card shows its verdict sentence instead (paused / unassessable).
EXPECT = {
    "Ready True, 3 of 3 resources": ["Ready", ["Ready", "Synced"], "Converged", "Ready"],
    "Ready True, no resources registered": ["Ready", ["Ready", "Synced"], "Converged", "Ready"],
    "Ready False ReconcileError": ["Not ready", ["Not ready"], "Failed", "Not ready"],
    "Ready False ReconcileError, Synced False too": ["Not ready", ["Not ready"], "Failed", "Not ready"],
    "Ready False ReconcileError, 3 of 3 resources healthy": ["Not ready", ["Not ready"], "Failed", "Not ready"],
    "Ready False InstallFailing": ["Not ready", ["Not ready"], "Failed", "Upgrade failed"],
    "Ready False InstallFailing, never installed": ["Not ready", ["Not ready"], "Failed", "Installation failed"],
    "Ready False Degraded": ["Degraded", ["Degraded", "Synced"], "Degraded", "Installed, 1 of 3 resources ready"],
    "Ready False Degraded, no managed key": ["Degraded", ["Degraded", "Synced"], "Degraded", "Installed, 1 of 3 resources ready"],
    "Ready False Creating": ["Creating", ["33"], "Pending", "Installed, 1 of 3 resources ready"],
    "Ready False Creating, no managed key": ["Creating", ["Creating"], "Pending", "Creating"],
    "Ready True, Synced False": ["Ready", ["Ready", "Not in sync"], "Drift", "pill"],
    "Paused, Ready True": ["Paused", ["Paused", "Synced"], "Paused", "verdict"],
    "Paused, Ready False": ["Paused", ["Paused", "Synced"], "Paused", "verdict"],
    "no conditions": ["Unknown", ["Waiting"], "Pending", "Waiting for Krateo to accept it"],
    "Ready False ReconcileError, workload unhealthy": ["Not ready", ["Not ready"], "Failed", "Not ready"],
    "Ready True, workload unhealthy": ["Degraded", ["Degraded", "Synced", "Unhealthy"], "Degraded", "Degraded: ready, but a workload is not healthy"],
    "Ready Unknown ZeroEvidence": ["Unknown", ["Unknown", "Synced"], "Unknown", "verdict"],
    "Ready False HelmOperationInProgress": ["Pending", ["Upgrading"], "Pending", "Upgrading"],
}


def render_defs():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'c')
        shutil.copytree(CHART, copy)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        names = ['portal.readyReasonDefs', 'portal.compositionStateDefs', 'portal.reasonActionsDefs', 'portal.installRecoveryDefs', 'portal.readyFailureDefs', 'portal.compositionRolloutDefs', 'compositions.statusVerdictDefs']
        open(os.path.join(copy, 'templates', 'zz-defs.yaml'), 'w').write('apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: zz-defs\ndata:\n  defs: |\n' + ''.join('{{ include "%s" . | indent 4 }}\n' % n for n in names))
        proc = subprocess.run(['helm', 'template', 'c', copy, '--set', 'namespace=krateo-composition'], capture_output=True, text=True)
        if proc.returncode:
            raise SystemExit('helm template failed: ' + proc.stderr[-600:])
    return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


DOCS = render_defs()
DEFS = next(d for d in DOCS if d['metadata']['name'] == 'zz-defs')['data']['defs']
HEADER = next(d for d in DOCS if d.get('kind') == 'PageHeader' and d['metadata']['name'] == 'composition-detail-page-header')
PILL = next(t['expression'] for t in HEADER['spec']['widgetDataTemplate'] if t['forPath'] == 'tags').strip()[2:-1]
TABLE = next(d for d in DOCS if d.get('kind') == 'Table' and d['metadata']['name'] == 'compositions-table')
HEADLINE = next(d for d in DOCS if d.get('kind') == 'Paragraph' and d['metadata']['name'] == 'composition-detail-rollout-headline')
HEADKEY = next(t['expression'] for t in HEADLINE['spec']['widgetDataTemplate'] if t['forPath'] == 'textKey').strip()[2:-1]
LIST = next(t['expression'] for t in TABLE['spec']['widgetDataTemplate'] if t['forPath'] == 'dataSource').strip()[2:-1]


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        p = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True)
    finally:
        os.unlink(path)
    if p.returncode:
        raise SystemExit('jq failed: ' + p.stderr[:500])
    return json.loads(p.stdout)


WORD = {'NotReady': 'Not ready'}
WORD_STATE = {'Ready': 'healthy', 'NotReady': 'failed', 'Paused': 'paused', 'Degraded': 'degraded', 'Unknown': 'unknown', 'Pending': 'pending', 'Creating': 'pending', 'Deleting': 'pending'}   # the state a pill word names


def run_case(conds, wh, managed, res):
    st = {'conditions': conds}
    if wh is not None:
        st['workloadHealthy'] = wh
    if managed:
        st['managed'] = []
    verdict = jq(DEFS + ' compositionVerdict', {'conditions': conds, 'wh': wh})
    base = jq(DEFS + ' compositionRollout(null)', {'status': st})
    tags = jq(PILL, {'detail': {'status': st, 'metadata': {}}, 'rollout': base, 'workloadHealthy': wh, 'placement': {}})
    pill = WORD.get(tags[0]['label'], tags[0]['label'])
    healthy, total = res
    rarg = json.dumps({'ready': healthy, 'total': total, 'lagging': None} if total > 0 else None)
    ro = jq(DEFS + ' {status: .} | compositionRollout(' + rarg + ')', st)
    ph = ro['phase']
    card = 'verdict' if ph not in ('submitted', 'accepted', 'installing', 'converging', 'failed', 'ready') else ro['headline']
    if ph == 'ready' and ro['syncFailed'] and ro['resources'] is not None and total > 0:
        card = 'pill'
    lconds = conds + ([cond('Workload', 'False', 'Unhealthy')] if wh is False else [])  # the list's conditions carry the synthesised Workload one, as the detail does
    row = {'name': 'c', 'ns': 'ns', 'kind': 'K', 'conditions': lconds, 'railState': verdict['state'], 'rollout': ro, 'ts': '2026-01-01T00:00:00Z'}
    out = jq(LIST, {'filtered': [row]})
    cells = {c['valueKey']: c for c in out[0]}
    status = cells['status']
    if status['kind'] == 'conditions':
        words = [p['type'] for p in json.loads(status['stringValue'])]
    else:
        words = [status['stringValue']]
    extra = {'pillKey': tags[0].get('labelKey', ''), 'wordKey': jq(DEFS + ' "' + WORD_STATE[tags[0]['label']] + '" | compositionStateKey', None), 'headlineKey': ro['headlineKey'], 'headline': ro['headline'], 'pillLabel': tags[0]['label']}
    return verdict['state'], pill, words, cells['reconcile']['stringValue'], card, status['kind'], extra


def main():
    failures = []
    rows = {}
    seen_states = set()
    for name, conds, wh, managed, res in CASES:
        state, pill, lst, rec, card, lkind, extra = run_case(conds, wh, managed, res)
        rows[name] = [pill, lst, rec, card]
        seen_states.add(state)
        if PRINT:
            print(json.dumps(name) + ': ' + json.dumps([pill, lst, rec, card]) + ',')
            continue
        if pill not in PILL_FOR_STATE[state]:
            failures.append(f'{name}: the pill says {pill!r} but the shared state is {state!r} (allowed {sorted(PILL_FOR_STATE[state])})')
        if lkind == 'conditions' and lst[0] != pill:
            failures.append(f'{name}: the list row leads with {lst[0]!r} but the pill says {pill!r} (the first word of the Status cell is the shared state word)')
        # one word, one KEY: the pill takes its key from the shared list (compositionStateKey), never a list of its own (the same state had two words: Degradata / Degradato)
        if extra['pillLabel'] not in ('Creating', 'Deleting') and extra['pillKey'] != extra['wordKey']:
            failures.append(f'{name}: the pill says {pill!r} with the key {extra["pillKey"]!r}, the shared key of that word is {extra["wordKey"]!r}')
        # the card's first word is the pill's when the card names the degraded state
        if extra['headlineKey'] == 'app.compositions.rollout.ready-degraded' and not extra['headline'].startswith(pill):
            failures.append(f'{name}: the card starts {extra["headline"]!r}, its first word must be the pill word {pill!r}')
        if rec != LIST_RECONCILE_FOR_STATE[state]:
            failures.append(f'{name}: the list row says {rec!r} but the shared state is {state!r}')
        if card in CARD_FORBIDDEN[state]:
            failures.append(f'{name}: the card says {card!r}, which contradicts the state {state!r}')
        if name in EXPECT and EXPECT[name] != rows[name]:
            failures.append(f'{name}: {rows[name]} != {EXPECT[name]}')
    if PRINT:
        return 0
    # the three places read the one ladder: every state it can produce has an entry
    ladder = set(re.findall(r'"(healthy|drift|failed|degraded|paused|unknown|pending)"', DEFS.split('def compositionVerdict')[1].split('def compositionNeedsAttention')[0]))
    for s in sorted(ladder - set(PILL_FOR_STATE)):
        failures.append(f'a state of the shared ladder with no entry in this table: {s}')
    for s in sorted(ladder - seen_states):
        failures.append(f'a state of the shared ladder no case reaches: {s}')
    # a composition whose rollout could not be worked out (the read gave no row and no error) must not read Ready on the card: it says what is certain (Ready cannot be assessed)
    nokey = jq(HEADKEY, {})
    if nokey != 'app.compositions.rollout.unknown':
        failures.append(f'the card headline with no rollout says {nokey!r}, it must say app.compositions.rollout.unknown (never Ready)')
    # no second ladder in the header
    if 'compositionVerdict' not in PILL or 'Unhealthy' in PILL:
        failures.append('the page header pill has its own ladder again (it must read compositionVerdict and never print Unhealthy)')
    for f in failures:
        print('FAIL', f)
    print(f'test-composition-state-words: {len(CASES)} cases, {len(failures)} failure(s)')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
