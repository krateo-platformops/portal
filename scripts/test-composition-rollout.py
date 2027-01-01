#!/usr/bin/env python3
"""portal.compositionRollout (P1) and portal.compositionFailure (P2): the shared rollout projections.

WHY. A person who has just created a composition asks "is it working yet?" and three places answer it: the
Compositions list's Status cell, the composition's own page, and the Dashboard's first-visit card. Each read the
conditions itself. P1 and P2 are computed ONCE (helm/portal/templates/_composition-rollout.tpl, copied byte-identical
to the page charts by scripts/test-copied-helpers.py) and the pages only bind them.

THE RULES under test are core-provider's, read from its cdc code and not inferred:
  accepted    status.conditions exists
  installing  Ready reason HelmOperationInProgress or PendingHelmOperation only
  installed   the status.managed KEY is present, even as []. NOT Ready reason Creating (also written after failed attempts)
  failure     Ready=False with InstallFailing, HooksMayNotHaveRun or CreateWithheldByPolicy shows over Installed on an upgrade
  resources   status.healthyChildrenCount over status.managedChildrenCount when both are written (core-provider#917), else no count

HOW. The projections run as jq, from the defs the chart renders, over fixtures for every phase. Then the Compositions
list RA's own two stages run over raw compositions, to show the fields arrive on each item and nothing else moved.

Usage: test-composition-rollout.py
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import shutil
import subprocess
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get('ROLLOUT_TEST_ROOT') or os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def sub_chart(src, dst):
    shutil.copytree(src, dst)
    meta = os.path.join(dst, 'Chart.yaml')
    with open(meta, encoding='utf-8') as fh:
        text = fh.read()
    for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
        text = text.replace(ph, '0.0.0-test')
    with open(meta, 'w', encoding='utf-8') as fh:
        fh.write(text)


def helm(chart_dir, *extra):
    proc = subprocess.run(['helm', 'template', 'c', chart_dir, *extra], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f'helm template failed:\n{proc.stderr.strip()}')
    return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


# --- the defs, as the chart renders them -------------------------------------------------------------
NAMES = ['readyReasonDefs', 'compositionStateDefs', 'reasonActionsDefs', 'installRecoveryDefs', 'readyFailureDefs', 'compositionRolloutDefs']
TMP = tempfile.mkdtemp()
scratch = os.path.join(TMP, 'defs')
os.makedirs(os.path.join(scratch, 'templates'))
for fn in os.listdir(os.path.join(REPO, 'helm', 'portal', 'templates')):
    if fn.endswith('.tpl'):
        shutil.copy(os.path.join(REPO, 'helm', 'portal', 'templates', fn), os.path.join(scratch, 'templates', fn))
with open(os.path.join(scratch, 'Chart.yaml'), 'w') as fh:
    fh.write('apiVersion: v2\nname: defs\nversion: 0.0.0\n')
with open(os.path.join(scratch, 'templates', 'defs.yaml'), 'w') as fh:
    fh.write('apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: defs\ndata:\n')
    for n in NAMES:
        fh.write(f'  {n}: {{{{ include "portal.{n}" . | toJson }}}}\n')
DEFS = '\n'.join(helm(scratch)[0]['data'][n] for n in NAMES)
for n in NAMES:
    check(f'{n} has no single quote (it opens a jq program inside a quoted YAML string)', "'" in helm(scratch)[0]['data'][n], False)


def rollout(comp, res=None):
    return jq(DEFS + '\n. as $in | $in.comp | compositionRollout($in.res)', {'comp': comp, 'res': res})


def failure(comp):
    return jq(DEFS + '\n.comp | compositionFailure', {'comp': comp})


def cond(t, status, reason='', message=''):
    return {'type': t, 'status': status, 'reason': reason, 'message': message}


def comp(conds=None, **status):
    st = dict(status)
    if conds is not None:
        st['conditions'] = conds
    return {'metadata': {'name': 'c', 'namespace': 'n'}, 'status': st}


def stage_states(r):
    return [s['state'] for s in r['stages']]


READY = [cond('Ready', 'True', 'Available'), cond('Synced', 'True', 'ReconcileSuccess')]

# --- 1. every phase ---------------------------------------------------------------------------------
r = rollout(comp())
check('no conditions: phase', r['phase'], 'submitted')
check('no conditions: stages', stage_states(r), ['current', 'pending', 'pending', 'pending'])
check('no conditions: no resources, no percent, no address', (r['resources'], r['percent'], r['address']), (None, None, None))

r = rollout(comp([cond('Ready', 'False', 'Creating', 'creating')]))
check('Creating alone is accepted, not installed', (r['phase'], stage_states(r)), ('accepted', ['done', 'pending', 'pending', 'pending']))

for reason in ('HelmOperationInProgress', 'PendingHelmOperation'):
    r = rollout(comp([cond('Ready', 'False', reason)]))
    check(f'installing via {reason}', (r['phase'], r['upgrade'], stage_states(r), r['headline']),
          ('installing', False, ['done', 'current', 'pending', 'pending'], 'Installing'))
for op in ({'phase': 'install', 'startedAt': '2026-12-14T10:00:00Z'}, {'phase': 'uninstall', 'startedAt': '2026-12-14T10:00:00Z'}):
    r = rollout(comp([cond('Ready', 'False', 'Creating')], helmOperation=op))
    check(f'an orphaned helmOperation ({op["phase"]}, no returnedAt) is NOT installing', (r['phase'], stage_states(r)), ('accepted', ['done', 'pending', 'pending', 'pending']))

for op in ({'phase': 'install', 'startedAt': 'x'}, {'phase': 'uninstall', 'startedAt': 'x'}):
    r = rollout(comp(READY, managed=[], helmOperation=op))
    check(f'orphaned {op["phase"]} record on a Ready composition is not installing', (r['phase'], r['upgrade']), ('ready', False))
r = rollout(comp([cond('Ready', 'False', 'Creating')], managed=[]))
check('installed with managed=[] (the key, not its content)', (r['phase'], stage_states(r), r['resources']),
      ('converging', ['done', 'done', 'done', 'current'], None))
check('Creating with the managed key is installed, without it is not',
      (rollout(comp([cond('Ready', 'False', 'Creating')]))['stages'][2]['state'], r['stages'][2]['state']), ('pending', 'done'))

r = rollout(comp([cond('Ready', 'False', 'Creating')], managed=[{'a': 1}], healthyChildrenCount=3, managedChildrenCount=5))
check('converging N of M from the list-side fields', (r['phase'], r['resources'], r['percent'], r['headline']),
      ('converging', {'ready': 3, 'total': 5}, 60, 'Installed, 3 of 5 resources ready'))
r = rollout(comp([cond('Ready', 'False', 'Creating')], managed=[{'a': 1}], managedChildrenCount=5))
check('only one of the two counts: no count is made up', (r['resources'], r['percent'], r['headline']),
      (None, None, 'Installed, waiting for its resources to be ready'))
r = rollout(comp([cond('Ready', 'False', 'Creating')], managed=[{'a': 1}], healthyChildrenCount=1, managedChildrenCount=5), {'ready': 4, 'total': 8, 'lagging': {'kind': 'Deployment', 'name': 'web', 'ready': 1, 'desired': 3, 'x': 1}})
check('the detail page resources win, and lagging is passed through', (r['resources'], r['percent'], r['lagging']),
      ({'ready': 4, 'total': 8}, 50, {'kind': 'Deployment', 'name': 'web', 'ready': 1, 'desired': 3}))

# A step reads "failed" only when core-provider says something failed (a failed Ready reason: Unavailable is "a child failed"); a resource that is only still
# progressing is Ready=False Creating, and the last step is then in progress, never failed.
r = rollout(comp([cond('Ready', 'False', 'Creating', 'waiting for the Deployment web: 0 of 2 replicas available'), cond('Synced', 'True', 'ReconcileSuccess')], managed=[{'a': 1}]))
check('only progressing (Creating): the last step is in progress, none failed', (r['phase'], stage_states(r)), ('converging', ['done', 'done', 'done', 'current']))
r = rollout(comp([cond('Ready', 'False', 'Unavailable', 'a child failed'), cond('Synced', 'True', 'ReconcileSuccess')], managed=[{'a': 1}]))
check('a failed Ready reason (Unavailable): the last step failed', (r['phase'], stage_states(r)), ('failed', ['done', 'done', 'done', 'failed']))

r = rollout(comp(READY, managed=[{'a': 1}]))
check('ready', (r['phase'], r['state'], stage_states(r), r['percent'], r['headline']), ('ready', 'healthy', ['done'] * 4, 100, 'Ready'))
check('Ready=True with no managed key is still installed (Ready is proof)', rollout(comp(READY))['stages'][2]['state'], 'done')
r = rollout(comp(READY, workloadHealthy=False))
check('ready but a workload is unhealthy: phase stays ready, state says degraded', (r['phase'], r['state'], r['headline']), ('ready', 'degraded', 'Degraded: ready, but a workload is not healthy'))
r = rollout(comp([cond('Ready', 'True', 'Available'), cond('Synced', 'False', 'ReconcileError')]))
check('ready but drifted', (r['phase'], r['state']), ('ready', 'drift'))
r = rollout(comp([cond('Ready', 'True', 'ReconcilePaused')]))
check('paused wins', (r['phase'], r['state'], r['headline']), ('paused', 'paused', 'Paused'))
r = rollout(comp([cond('Ready', 'Unknown', 'ZeroEvidence')], managed=[{'a': 1}]))
check('ZeroEvidence is unknown, never converging', (r['phase'], r['state']), ('unknown', 'unknown'))

# failure overrides
for reason in ('InstallFailing', 'HooksMayNotHaveRun', 'CreateWithheldByPolicy'):
    r = rollout(comp([cond('Ready', 'False', reason, 'm')]))
    check(f'first install failing via {reason}', (r['phase'], r['upgrade'], stage_states(r), r['headline']),
          ('failed', False, ['done', 'failed', 'pending', 'pending'], 'Installation failed'))
    r = rollout(comp([cond('Ready', 'False', reason, 'm')], managed=[]))
    check(f'upgrade failing via {reason} shows over Installed', (r['phase'], r['upgrade'], stage_states(r), r['headline']),
          ('failed', True, ['done', 'failed', 'pending', 'pending'], 'Upgrade failed'))
r = rollout(comp([cond('Ready', 'False', 'Unavailable', 'a child failed')], managed=[{'a': 1}]))
check('another failed reason on a running composition marks Ready failed, not Installing', (r['phase'], stage_states(r), r['headline']),
      ('failed', ['done', 'done', 'done', 'failed'], 'Not ready'))
r = rollout(comp([cond('Ready', 'False', 'HelmOperationInProgress')], managed=[]))
check('upgrade in progress shows over Installed', (r['phase'], r['upgrade'], stage_states(r), r['headline']),
      ('installing', True, ['done', 'current', 'pending', 'pending'], 'Upgrading'))
r = rollout(comp([cond('Ready', 'False', 'InstallFailing', 'm')], managed=[]))
r1 = rollout(comp([cond('Ready', 'False', 'InstallFailing', 'm')]))
r2 = rollout(comp([cond('Ready', 'False', 'Unavailable', 'a child failed')], managed=[{'a': 1}]))
check('the second stage reads Upgrading only on an upgrade (in progress or failed); a first install and a failure at Ready keep Installing',
      [(x['stages'][1]['label'], x['stages'][1]['labelKey']) for x in (r, r1, r2)],
      [('Upgrading', 'app.compositions.rollout.stage-upgrading'), ('Installing', 'app.compositions.rollout.stage-installing'), ('Installing', 'app.compositions.rollout.stage-installing')])
# R7 (2026-12-16, composition Status card): the three steps are Accepted, Installed, Ready. The third was once "Getting ready"; the ruling wins.
check('the stages are Accepted, Installing/Installed, Ready: the last is Ready, by the existing key',
      [(x['label'], x['labelKey']) for x in rollout(comp(READY))['stages'][3:]],
      [('Ready', 'app.compositions.rollout.stage-ready')])
r = rollout(comp(READY, managed=[], helmOperation={'phase': 'upgrade', 'startedAt': 'x'}))
check('a helmOperation record alone does not make a Ready composition installing', r['phase'], 'ready')

# A failed UPGRADE (core-provider 2.13.176): the runtime writes Synced=False/ReconcileError and does not write Ready, which keeps its last value. So Ready=True with that Synced is a real case,
# and the page says the last change failed (never "upgrade", never from the message text).
UPD = cond('Synced', 'False', 'ReconcileError', 'update failed: upgrading helm chart: cannot patch x')
for label, conds, st in [('Ready=True', [cond('Ready', 'True', 'Available'), UPD], {'managed': [{'a': 1}]}),
                         ('Ready=True, no status.managed', [cond('Ready', 'True', 'Available'), UPD], {}),
                         ('a converging Ready', [cond('Ready', 'False', 'Degraded', 'a child is not ready'), UPD], {'managed': [{'a': 1}]}),
                         ('a message that is not an Update', [cond('Ready', 'True', 'Available'), cond('Synced', 'False', 'ReconcileError', 'observe failed: boom')], {'managed': [{'a': 1}]})]:
    r = rollout(comp(conds, **st))
    check(f'{label} with Synced=False/ReconcileError: the last change failed, the stages stay as the conditions give them',
          (r['headline'], r['headlineKey'], r['upgrade'], r['syncFailed']), ('The last change failed', 'app.compositions.rollout.last-change-failed', False, True))
check('control: a Ready composition with Synced=True is not syncFailed', rollout(comp([cond('Ready', 'True', 'Available'), cond('Synced', 'True', 'ReconcileSuccess')], managed=[{'a': 1}]))['syncFailed'], False)
r = rollout(comp([cond('Ready', 'True', 'Available'), UPD], managed=[{'a': 1}]))
check('the stages of a Ready composition stay done', stage_states(r), ['done', 'done', 'done', 'done'])
r = rollout(comp([cond('Ready', 'False', 'InstallFailing', 'm'), cond('Synced', 'False', 'ReconcileError', 'create failed: x')]))
check('a failing first install keeps its own words when Synced fails too', (r['phase'], r['headline']), ('failed', 'Installation failed'))
r = rollout(comp([cond('Ready', 'True', 'ReconcilePaused'), UPD]))
check('paused wins over a reconcile error', r['phase'], 'paused')
r = rollout(comp([cond('Ready', 'True', 'Available'), cond('Synced', 'True', 'ReconcileSuccess')], managed=[{'a': 1}]))
check('control: a healthy Ready and Synced composition says Ready', (r['headline'], r['upgrade']), ('Ready', False))
f = failure(comp([cond('Ready', 'True', 'Available'), UPD], managed=[{'a': 1}]))
check('failure: Ready=True with a failed reconcile names the Synced condition, its table sentence and its message verbatim',
      (f['condition'], bool(f['sentence']), f['message']), ({'type': 'Synced', 'status': 'False', 'reason': 'ReconcileError'}, True, 'update failed: upgrading helm chart: cannot patch x'))
check('failure: the sentence carries its shared catalog key, so the Italian page shows the Italian sentence', f['sentenceKey'], 'app.shared.reason-composition.synced-false-reconcile-error')
check('control: Ready=True and Synced=True has no failure', failure(comp(READY, managed=[{'a': 1}])), None)
FAILING = cond('Ready', 'False', 'InstallFailing', 'm')
for typ, reason, cause in (('ChartRenderable', 'ValuesSchemaViolation', 'values'), ('ChartRenderable', 'TemplateRefused', 'refused'), ('ChartRenderable', 'UnservedKind', 'kind'), ('RBACComplete', 'GrantRefused', 'rights'), ('RBACComplete', 'ApplyFailed', 'grant')):
    check(f'{typ} {reason}: the failed creation names that cause', rollout(comp([FAILING, cond(typ, 'False', reason, 'x')]))['stopCause'], cause)
check('the Ready reason itself can be the cause, on a creation and on an upgrade', [rollout(comp([cond('Ready', 'False', r_)], **kw))['stopCause'] for r_, kw in (('CreateWithheldByPolicy', {}), ('HooksMayNotHaveRun', {'managed': [{'a': 1}]}))], ['policy', 'hooks'])
check('no condition names a cause (the message is never read for one): none is claimed', rollout(comp([cond('Ready', 'False', 'InstallFailing', 'values do not match the schema')]))['stopCause'], '')
check('a cause on a composition that did not fail to install is not a stop', [rollout(comp(c_, **kw))['stopCause'] for c_, kw in (([cond('Ready', 'False', 'Unavailable', 'x'), cond('ChartRenderable', 'False', 'UnservedKind')], {'managed': [{'a': 1}]}), (READY + [cond('ChartRenderable', 'False', 'UnservedKind')], {}), ([cond('Ready', 'Unknown', 'HelmOperationInProgress'), cond('ChartRenderable', 'False', 'UnservedKind')], {}))], ['', '', ''])
f = failure(comp([FAILING]))
check('a failing install: saving the corrected value is enough, by its own key', (f['sentenceKey'], 'saving the corrected value is enough' in f['sentence']), ('app.compositions.failed.install-next', True))
f = failure(comp([cond('Ready', 'False', 'InstallFailing', 'Install failed 3 times'), UPD]))
check('failure: a Ready that is failing is the condition, not Synced', f['condition']['type'], 'Ready')

r = rollout(comp([cond('Ready', 'False', 'Creating')], managed=[{'a': 1}], healthyChildrenCount=3, managedChildrenCount=5))
check('converging N of M from the list-side fields', (r['phase'], r['resources'], r['percent'], r['headline']),
      ('converging', {'ready': 3, 'total': 5}, 60, 'Installed, 3 of 5 resources ready'))
r = rollout(comp([cond('Ready', 'False', 'Creating')], managed=[{'a': 1}], managedChildrenCount=5))
check('only one of the two counts: no count is made up', (r['resources'], r['percent'], r['headline']),
      (None, None, 'Installed, waiting for its resources to be ready'))
r = rollout(comp([cond('Ready', 'False', 'Creating')], managed=[{'a': 1}], healthyChildrenCount=1, managedChildrenCount=5), {'ready': 4, 'total': 8, 'lagging': {'kind': 'Deployment', 'name': 'web', 'ready': 1, 'desired': 3, 'x': 1}})
check('the detail page resources win, and lagging is passed through', (r['resources'], r['percent'], r['lagging']),
      ({'ready': 4, 'total': 8}, 50, {'kind': 'Deployment', 'name': 'web', 'ready': 1, 'desired': 3}))

r = rollout(comp(READY, managed=[{'a': 1}]))
check('ready', (r['phase'], r['state'], stage_states(r), r['percent'], r['headline']), ('ready', 'healthy', ['done'] * 4, 100, 'Ready'))
check('Ready=True with no managed key is still installed (Ready is proof)', rollout(comp(READY))['stages'][2]['state'], 'done')
r = rollout(comp(READY, workloadHealthy=False))
check('ready but a workload is unhealthy: phase stays ready, state says degraded', (r['phase'], r['state'], r['headline']), ('ready', 'degraded', 'Degraded: ready, but a workload is not healthy'))
r = rollout(comp([cond('Ready', 'True', 'Available'), cond('Synced', 'False', 'ReconcileError')]))
check('ready but drifted', (r['phase'], r['state']), ('ready', 'drift'))
r = rollout(comp([cond('Ready', 'True', 'ReconcilePaused')]))
check('paused wins', (r['phase'], r['state'], r['headline']), ('paused', 'paused', 'Paused'))
r = rollout(comp([cond('Ready', 'Unknown', 'ZeroEvidence')], managed=[{'a': 1}]))
check('ZeroEvidence is unknown, never converging', (r['phase'], r['state']), ('unknown', 'unknown'))

# failure overrides
for reason in ('InstallFailing', 'HooksMayNotHaveRun', 'CreateWithheldByPolicy'):
    r = rollout(comp([cond('Ready', 'False', reason, 'm')]))
    check(f'first install failing via {reason}', (r['phase'], r['upgrade'], stage_states(r), r['headline']),
          ('failed', False, ['done', 'failed', 'pending', 'pending'], 'Installation failed'))
    r = rollout(comp([cond('Ready', 'False', reason, 'm')], managed=[]))
    check(f'upgrade failing via {reason} shows over Installed', (r['phase'], r['upgrade'], stage_states(r), r['headline']),
          ('failed', True, ['done', 'failed', 'pending', 'pending'], 'Upgrade failed'))
r = rollout(comp([cond('Ready', 'False', 'Unavailable', 'a child failed')], managed=[{'a': 1}]))
check('another failed reason on a running composition marks Ready failed, not Installing', (r['phase'], stage_states(r), r['headline']),
      ('failed', ['done', 'done', 'done', 'failed'], 'Not ready'))
r = rollout(comp([cond('Ready', 'False', 'HelmOperationInProgress')], managed=[]))
check('upgrade in progress shows over Installed', (r['phase'], r['upgrade'], stage_states(r), r['headline']),
      ('installing', True, ['done', 'current', 'pending', 'pending'], 'Upgrading'))
r = rollout(comp([cond('Ready', 'False', 'InstallFailing', 'm')], managed=[]))
r1 = rollout(comp([cond('Ready', 'False', 'InstallFailing', 'm')]))
r2 = rollout(comp([cond('Ready', 'False', 'Unavailable', 'a child failed')], managed=[{'a': 1}]))
check('the second stage reads Upgrading only on an upgrade (in progress or failed); a first install and a failure at Ready keep Installing',
      [(x['stages'][1]['label'], x['stages'][1]['labelKey']) for x in (r, r1, r2)],
      [('Upgrading', 'app.compositions.rollout.stage-upgrading'), ('Installing', 'app.compositions.rollout.stage-installing'), ('Installing', 'app.compositions.rollout.stage-installing')])
r = rollout(comp(READY, managed=[], helmOperation={'phase': 'upgrade', 'startedAt': 'x'}))
check('a helmOperation record alone does not make a Ready composition installing', r['phase'], 'ready')

r = rollout(comp([cond('Ready', 'False', 'Creating')], managed=[{'a': 1}], healthyChildrenCount=3, managedChildrenCount=5))
check('headline key, params and English fallback', (r['headlineKey'], r['headlineParams'], r['headline']),
      ('app.compositions.rollout.converging', {'ready': 3, 'total': 5}, 'Installed, 3 of 5 resources ready'))
check('compact label for a narrow cell', (r['compactKey'], r['compact']), ('app.compositions.rollout.compact-converging', '3 of 5 ready'))
check('every phase has a key and a non-empty English fallback', all(x['headlineKey'] and x['headline'] for x in [rollout(comp()), rollout(comp(READY)), rollout(comp([cond('Ready', 'False', 'InstallFailing')])), rollout(comp([cond('Ready', 'True', 'ReconcilePaused')]))]), True)
f = failure(comp([cond('Ready', 'False', 'Unavailable', 'a child failed')], managed=[{'a': 1}]))
from_table = bool(f['sentence'])
check('Unavailable (failed, not an install reason): P2 carries the reason table sentence when the table has one', (f['reason'], f['message'], from_table), ('Unavailable', 'a child failed', from_table))
check('Unavailable: its sentence is the table\'s, not empty', from_table, True)

# state agrees with the portal's one definition, for every Ready reason a page can meet
for conds, want in [([cond('Ready', 'False', 'Degraded')], 'degraded'), ([cond('Ready', 'False', 'Creating')], 'pending'),
                    ([cond('Ready', 'Unknown', 'ChildrenForbidden')], 'failed'), ([cond('Ready', 'False', 'SomethingNew')], 'failed')]:
    check(f'state {want} for {conds[0]["reason"]}', rollout(comp(conds))['state'], want)

# --- 2. the address ---------------------------------------------------------------------------------
check('no status.url: no address', rollout(comp(READY))['address'], None)
check('https, serving: opens', rollout(comp(READY, url='https://app.example.com', urlLabel='Visit'))['address'],
      {'url': 'https://app.example.com', 'label': 'Visit', 'open': True})
check('no label reads Open', rollout(comp(READY, url='https://a.example.com'))['address']['label'], 'Open')
check('http is shown but never opened', rollout(comp(READY, url='http://a.example.com'))['address']['open'], False)
check('not serving (installing): shown, not opened', rollout(comp([cond('Ready', 'False', 'HelmOperationInProgress')], url='https://a.example.com'))['address']['open'], False)
check('Creating hides the address', rollout(comp([cond('Ready', 'False', 'Creating')], url='https://a.example.com'))['address'], None)
check('Degraded still serves', rollout(comp([cond('Ready', 'False', 'Degraded')], url='https://a.example.com'))['address']['open'], True)
check('a stale address (url unrefreshed) is not opened', rollout(comp(READY, url='https://a.example.com', unrefreshedFields=['url']))['address']['open'], False)
check('a whole-resolve failure is stale', rollout(comp(READY + [cond('ApiResolved', 'False', 'ResolveFailed')], url='https://a.example.com'))['address']['open'], False)
check('a partial resolve is not stale', rollout(comp(READY + [cond('ApiResolved', 'False', 'ApiPartiallyResolved')], url='https://a.example.com'))['address']['open'], True)

# --- 3. P2: why it is not Ready ---------------------------------------------------------------------
check('Ready: no failure', failure(comp(READY)), None)
check('no Ready condition: no failure', failure(comp([cond('Synced', 'True')])), None)
f = failure(comp([cond('Ready', 'False', 'HooksMayNotHaveRun', 'the post-install hook did not run')]))
check('a listed reason has its sentence, and its message verbatim', (f['reason'], f['message'], bool(f['sentence'])),
      ('HooksMayNotHaveRun', 'the post-install hook did not run', True))
f = failure(comp([cond('Ready', 'False', 'AReasonNotInTheTable', 'something the controller said')]))
check('an unknown reason says its message only', (f['sentence'], f['message'], f['retries'], f['lastError']), ('', 'something the controller said', None, ''))
f = failure(comp([cond('Ready', 'Unknown', 'X', 'Composition health is unknown: nothing readable')]))
check('the "health is unknown" lead-in is dropped, as the detail page does', f['message'], 'nothing readable')
f = failure(comp([cond('Ready', 'False', 'InstallFailing', 'install failed 3 times')],
                 installRecovery={'count': 3, 'lastAt': '2026-12-14T10:05:00Z', 'reason': 'Failed'},
                 installFailures={'count': 3, 'lastAt': '2026-12-14T10:05:00Z', 'lastError': 'values do not match the schema'}))
check('InstallFailing: the chart error is the lastError, the message is not repeated', (f['lastError'], f['message'], f['retries']['count']),
      ('values do not match the schema', '', 3))
check('retries line', f['retries']['line'].startswith('Install retried 3 times'), True)
check('the retries sentence is the catalog\'s: a key and its facts as arguments, the English line its fallback',
      (f['retries']['lineKey'], f['retries']['lineParams']), ('app.compositions.failure.retried', {'count': 3, 'hasAt': 'yes', 'at': '{moment:2026-12-14T10:05:00Z}', 'reason': 'failed'}))
f = failure(comp([cond('Ready', 'False', 'Creating', 'working')], installRecovery={'count': 1, 'reason': 'Interrupted'}))
check('retries without a lastError (not yet InstallFailing)', (f['lastError'], f['retries']['count']), ('', 1))
check('no time of the last retry: hasAt no, no token; an interrupted attempt', (f['retries']['lineParams']['hasAt'], f['retries']['lineParams']['at'], f['retries']['lineParams']['reason']), ('no', '', 'interrupted'))

# --- 4. the Compositions list: the fields arrive, additively -----------------------------------------
def raw(name, conds, **status):
    return {'apiVersion': 'composition.krateo.io/v1-0-0', 'kind': 'Web',
            'metadata': {'name': name, 'namespace': 'ns1', 'uid': 'u-' + name, 'creationTimestamp': '2026-12-14T09:00:00Z',
                         'labels': {'krateo.io/composition-definition-name': 'web', 'krateo.io/composition-definition-namespace': 'ns1'}},
            'status': dict(status, conditions=conds)}


portal_dir = os.path.join(TMP, 'portal')
sub_chart(os.path.join(REPO, 'helm', 'portal'), portal_dir)
RA = next(d for d in helm(portal_dir) if d['metadata']['name'] == 'compositions-list')['spec']
STAGE = next(a for a in RA['api'] if a['name'] == 'allCompositions')['filter']
ITEMS = [raw('ready', READY, managed=[{'x': 1}], url='https://ready.example.com', healthyChildrenCount=2, managedChildrenCount=2),
         raw('creating', [cond('Ready', 'False', 'HelmOperationInProgress', 'installing')]),
         raw('converging', [cond('Ready', 'False', 'Creating', 'converging')], managed=[{'x': 1}], healthyChildrenCount=1, managedChildrenCount=4),
         raw('failing', [cond('Ready', 'False', 'InstallFailing', 'failed')], installRecovery={'count': 3}, installFailures={'count': 3, 'lastError': 'boom'})]
staged = jq(STAGE, {'allCompositions': {'items': ITEMS}})
out = jq(RA['filter'], {'allCompositions': staged})
by = {i['name']: i for i in out['list']}
check('list: every item has a rollout and a failure key', all('rollout' in i and 'failure' in i for i in out['list']), True)
check('list: the trimmed status is not leaked onto the item', any('st' in i for i in out['list']), False)
check('list: ready', (by['ready']['rollout']['phase'], by['ready']['rollout']['address']['open'], by['ready']['failure']), ('ready', True, None))
check('list: creating', (by['creating']['rollout']['phase'], by['creating']['rollout']['stages'][1]['state']), ('installing', 'current'))
check('list: converging carries the count core-provider wrote', (by['converging']['rollout']['phase'], by['converging']['rollout']['resources'], by['converging']['rollout']['percent']),
      ('converging', {'ready': 1, 'total': 4}, 25))
check('list: failing', (by['failing']['rollout']['phase'], by['failing']['failure']['lastError'], by['failing']['failure']['retries']['count']), ('failed', 'boom', 3))
check('list: the existing fields are unchanged', sorted((i['name'], i['state'], i['railState']) for i in out['list']),
      [('converging', 'pending', 'pending'), ('creating', 'pending', 'pending'), ('failing', 'failed', 'failed'), ('ready', 'healthy', 'healthy')])
# no healthy/managed counts from an older core-provider: the list shows the phase only
old = jq(RA['filter'], {'allCompositions': jq(STAGE, {'allCompositions': {'items': [raw('old', [cond('Ready', 'False', 'Creating')], managed=[{'x': 1}], managedChildrenCount=4)]}})})
check('list: an older core-provider, no count', old['list'][0]['rollout']['resources'], None)

shutil.rmtree(TMP, ignore_errors=True)
if failures:
    for f in failures:
        print('[FAIL]', f)
    raise SystemExit(len(failures))
print('[PASS] compositionRollout and compositionFailure: every phase, the failure overrides, the address rules, and the list wiring')
