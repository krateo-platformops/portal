#!/usr/bin/env python3
"""The composition detail Status card (approved redesign, step 1), over the chart's OWN jq.

The card answers "is it OK, and if not, what" in one place. Its three computed lines all read
composition-resources, so they must agree with each other and with the bar beside them:

  verdict   one sentence: nothing readable yet / N of M need attention / all M match / K of M ready
  reason    why it is not Ready, the Ready condition's own message (audit #75)
  problems  ONLY failed, then drifted, resources, each with its kind, name, state and link

Renders helm/compositions-page, takes each widget's widgetDataTemplate expression exactly as it ships,
and runs it with jq over representative composition-resources outputs. A control re-runs the problems
expression with its filter widened to every resource and requires that to FAIL the healthy case, so the
cases are known to look at the filter.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
CHART = os.path.join(REPO, 'helm', 'compositions-page')
JQ = os.environ.get('JQ', 'jq')


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        chart = os.path.join(copy, 'Chart.yaml')
        with open(chart, encoding='utf-8') as handle:
            text = handle.read().replace('CHART_VERSION', '0.0.0')
        with open(chart, 'w', encoding='utf-8') as handle:
            handle.write(text)
        out = subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout
    return [d for d in yaml.safe_load_all(out) if d]


def program(docs, kind, name, path):
    doc = next(d for d in docs if d.get('kind') == kind and d['metadata']['name'] == name)
    expr = next(t['expression'] for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == path)
    return expr.strip().removeprefix('${').removesuffix('}').strip()


def run(prog, data):
    proc = subprocess.run([JQ, '-c', prog], input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f'jq failed: {proc.stderr.strip()}')
    return json.loads(proc.stdout)


def res(kind, name, state, label, href=''):
    return {'kind': kind, 'name': name, 'state': state, 'stateLabel': label, 'navHref': href}


HEALTHY = {'total': 3, 'healthyCount': 3, 'failedCount': 0, 'driftCount': 0, 'pendingCount': 0, 'convergingCount': 0, 'unreadCount': 0, 'converged': True,
           'resources': [res('Deployment', 'api', 'healthy', 'Healthy'), res('Service', 'api', 'healthy', 'Healthy'), res('Ingress', 'api', 'healthy', 'Healthy')]}
BROKEN = {'total': 9, 'healthyCount': 7, 'failedCount': 1, 'driftCount': 1, 'pendingCount': 0, 'convergingCount': 0, 'unreadCount': 0, 'converged': False,
          'resources': [res('ConfigMap', 'env', 'drift', 'NotSynced', '/resources/team-a/v1/configmaps/env'),
                        res('Deployment', 'api', 'failed', 'Unavailable', '/resources/team-a/apps/v1/deployments/api'),
                        res('Service', 'api', 'healthy', 'Healthy')]}
CONVERGING = {'total': 4, 'healthyCount': 2, 'failedCount': 0, 'driftCount': 0, 'pendingCount': 1, 'convergingCount': 1, 'unreadCount': 1, 'converged': False,
              'resources': [res('Deployment', 'api', 'converging', 'Progressing'), res('Job', 'migrate', 'pending', 'Pending')]}
EMPTY = {'total': 0, 'healthyCount': 0, 'resources': []}
# Visual audit CMP-2: paused, both children deleted. It read "0 of 2 resources ready, the rest still
# converging", "2 converging", both "Pending", under an amber gauge.
PAUSED_MISSING = {'total': 2, 'healthyCount': 0, 'failedCount': 0, 'driftCount': 0, 'pendingCount': 0, 'convergingCount': 0,
                  'notFoundCount': 2, 'unreadCount': 0, 'converged': False, 'convergencePercent': 0,
                  'composition': {'state': 'paused', 'stateLabel': 'Paused', 'pausedSince': '4 Nov 10:10 UTC', 'readyReason': 'ReconcilePaused'},
                  'resources': [res('ConfigMap', 'acme-feedback-oas', 'notFound', 'NotFound', '/resources/krateo-system/core/v1/configmaps/acme-feedback-oas'),
                                res('RestDefinition', 'acme-feedback-form', 'notFound', 'NotFound')]}
PAUSED_OK = dict(HEALTHY, composition={'state': 'paused', 'pausedSince': '', 'readyReason': 'ReconcilePaused'})
PAUSED_PENDING = dict(CONVERGING, unreadCount=0, composition={'state': 'paused', 'pausedSince': '4 Nov 10:10 UTC'})
# Visual audit CMP-7: nothing can assess it (Ready=Unknown, ZeroEvidence); its one child has no readiness.
UNKNOWN = {'total': 1, 'healthyCount': 0, 'failedCount': 0, 'driftCount': 0, 'pendingCount': 0, 'convergingCount': 0, 'noReadinessCount': 1,
           'unreadCount': 0, 'converged': False, 'convergencePercent': 0,
           'composition': {'state': 'unknown', 'readyReason': 'ZeroEvidence'}, 'resources': [res('Bundle', 'krateo-internal-ca', 'noReadiness', 'NoReadyCondition')]}
# Visual audit CMP-6: 5 of 59 children can be judged; the other 54 publish no readiness. It read
# "All 59 resources match" and "59 healthy".
UNJUDGED = {'total': 59, 'healthyCount': 5, 'failedCount': 0, 'driftCount': 0, 'pendingCount': 0, 'convergingCount': 0, 'noReadinessCount': 54,
            'unreadCount': 0, 'converged': False, 'convergencePercent': 8, 'composition': {'state': 'healthy'}, 'resources': []}
MISSING = dict(PAUSED_MISSING, composition={'state': 'failed'})


def main():
    docs = render()
    verdict = program(docs, 'Paragraph', 'composition-detail-status-verdict', 'text')
    problems = program(docs, 'Listy', 'list-composition-detail-problems', 'dataSource')
    rail = program(docs, 'Listy', 'list-composition-detail-rail', 'dataSource')
    rail_map = next(d for d in docs if d.get('kind') == 'Listy' and d['metadata']['name'] == 'list-composition-detail-rail')['spec']['widgetData']['itemTemplate']['bar']['color']['map']
    bad = 0

    def check(what, got, want):
        nonlocal bad
        if got != want:
            bad += 1
            print(f'FAIL {what}: got {got!r}, want {want!r}')

    check('verdict healthy', run(verdict, HEALTHY), 'All 3 resources match the desired state')
    check('verdict broken', run(verdict, BROKEN), '2 of 9 resources need attention')
    check('verdict converging', run(verdict, CONVERGING), '2 of 4 resources ready, the rest still converging')
    check('verdict empty', run(verdict, EMPTY), 'This composition manages no resources it can read yet')
    check('problems healthy (none)', run(problems, HEALTHY), [])

    check('verdict paused, its children missing (CMP-2)', run(verdict, PAUSED_MISSING), 'Paused since 4 Nov 10:10 UTC; 2 of 2 resources are missing')
    check('verdict paused, all there', run(verdict, PAUSED_OK), 'Paused; all 3 resources match the desired state')
    check('verdict paused, some unread: nothing is "still converging"', run(verdict, PAUSED_PENDING), 'Paused since 4 Nov 10:10 UTC; 2 of 4 resources ready')
    check('verdict missing, not paused', run(verdict, MISSING), '2 of 2 resources are missing')
    check('verdict unknown health (CMP-7)', run(verdict, UNKNOWN), 'Health Unknown (ZeroEvidence); 0 of 1 resources healthy; 1 has no readiness to check')
    check('verdict: no readiness is neither healthy nor converging (CMP-6)', run(verdict, UNJUDGED), '5 of 59 resources healthy; 54 have no readiness to check')
    check('problems: missing first, each with a reason', [(p['name'], p['stateLabel'], p['why']) for p in run(problems, PAUSED_MISSING)],
          [('acme-feedback-oas', 'NotFound', 'Not in the cluster'), ('acme-feedback-form', 'NotFound', 'Not in the cluster')])
    # Audit #75: a failed composition's detail page says why, in the Ready condition's own words (the list card already did).
    why = program(docs, 'Paragraph', 'composition-detail-ready-failure', 'text')
    tone = program(docs, 'Paragraph', 'composition-detail-ready-failure', 'type')
    items = program(docs, 'Card', 'card-composition-detail-status', 'items')
    ready = lambda status, reason, message='': {'type': 'Ready', 'status': status, 'reason': reason, 'message': message}
    comp = lambda *conds, **status: {'detail': {'status': dict(conditions=list(conds), **status)}}
    SCHEMA = 'Helm install failed: values do not match the schema (replicas must be at least 1).'
    check('not Ready: the condition message, verbatim', run(why, comp(ready('False', 'InstallFailing', SCHEMA))), SCHEMA)
    check('not Ready: drawn as an error', run(tone, comp(ready('False', 'InstallFailing', SCHEMA))), 'danger')
    check('Ready Unknown: the message without the prefix the verdict already leads with',
          (run(why, comp(ready('Unknown', 'ZeroEvidence', 'Composition health is unknown: nothing to judge'))), run(tone, comp(ready('Unknown', 'ZeroEvidence', 'x')))),
          ('nothing to judge', 'secondary'))
    check('Ready: nothing to say', run(why, comp(ready('True', 'Available', 'all good'))), '')
    check('no Ready condition: nothing to say', run(why, comp()), '')
    check('no message: a bare reason code is not an explanation', run(why, comp(ready('False', 'InstallFailing'))), '')
    check('the chart error already printed by the install-recovery line is not said twice',
          run(why, comp(ready('False', 'InstallFailing', SCHEMA), installRecovery={'count': 3, 'reason': 'Failed'}, installFailures={'count': 3, 'lastError': 'boom'})), '')
    listed = lambda d: [i['resourceRefId'] for i in run(items, d)]
    local = dict(comp(ready('False', 'InstallFailing', SCHEMA)), cluster={'name': ''})
    remote = dict(comp(ready('False', 'InstallFailing', SCHEMA)), cluster={'name': 'prod-eu', 'hub': False})
    check('a failed local composition lists the reason under the verdict', listed(local)[:2], ['composition-detail-status-verdict', 'composition-detail-ready-failure'])
    check('a failed remote composition lists it too: its status is all this platform keeps', listed(remote)[0], 'composition-detail-ready-failure')
    check('a Ready composition lists no reason', 'composition-detail-ready-failure' in listed(dict(comp(ready('True', 'Available')), cluster={'name': ''})), False)
    # Audit #73/#74: nothing in the Status card says "all is well" in words or twice.
    row = [i['resourceRefId'] for i in next(d for d in docs if d.get('kind') == 'Row' and d['metadata']['name'] == 'composition-detail-status-row')['spec']['widgetData']['items']]
    check('the Status card is the whole row: the resource ratio is said once, the reconcile figures on the Activity tab', row, ['card-composition-detail-status'])
    relations = program(docs, 'Listy', 'list-composition-detail-relations', 'dataSource')
    rows = run(relations, {'resources': [dict(res('Deployment', 'api', 'healthy', 'Healthy'), name='api'), dict(res('Job', 'migrate', 'failed', 'Failed'), name='migrate')]})
    check('a healthy relation has a dot and no label; a failed one keeps its label (audit #73)', [(r['kind'], r['label']) for r in rows], [('Deployment', ''), ('Job', 'Failed')])
    # status.failedFields (core-provider >= 2.13.174): one warning line, only while it names a field.
    ff = program(docs, 'Paragraph', 'composition-detail-failed-fields', 'textParams')
    ff_doc = next(d for d in docs if d.get('kind') == 'Paragraph' and d['metadata']['name'] == 'composition-detail-failed-fields')['spec']['widgetData']
    check('failedFields: a warning with a catalog key and an English text true without its params',
          (ff_doc['type'], ff_doc['textKey'], ff_doc['text']), ('warning', 'app.compositions.failed-fields.line', 'Some status fields could not be computed.'))
    with_fields = lambda **kw: {'detail': {'status': dict(conditions=[ready('True', 'Available')], **kw)}, 'cluster': {'name': ''}}
    shown = lambda d: 'composition-detail-failed-fields' in listed(d)
    check('failedFields absent: nothing shown (never a "fine" signal)', shown(with_fields()), False)
    check('failedFields []: nothing shown', shown(with_fields(failedFields=[])), False)
    check('failedFields one field: shown, verbatim', (shown(with_fields(failedFields=['access.url'])), run(ff, with_fields(failedFields=['access.url']))), (True, {'fields': 'access.url'}))
    check('failedFields two fields: shown, sorted and de-duplicated', run(ff, with_fields(failedFields=['b.x', 'access.url', 'b.x'])), {'fields': 'access.url, b.x'})
    check('failedFields beside unrefreshedFields: both lists may name one path; the line names it', run(ff, with_fields(failedFields=['url'], unrefreshedFields=['url'])), {'fields': 'url'})
    check('failedFields malformed (a string, non-string elements): nothing shown', (shown(with_fields(failedFields='url')), shown(with_fields(failedFields=[1, None, '']))), (False, False))
    remote_ff = dict(with_fields(failedFields=['access.url']), cluster={'name': 'remote-a', 'hub': False})
    check('failedFields on a remote composition: shown too', shown(remote_ff), True)
    gauge = lambda d: (lambda r: (r['railState'], rail_map.get(r['railState'])))(run(rail, d)[0])
    check('gauge paused: gray, not the amber of progress', gauge(PAUSED_MISSING), ('paused', 'gray'))
    check('gauge unknown health: gray', gauge(UNKNOWN), ('unknown', 'gray'))
    check('gauge missing, not paused: a failure', gauge(MISSING), ('failed', 'red'))
    check('gauge converging: unchanged', gauge(CONVERGING), ('pending', 'orange'))
    got = run(problems, BROKEN)
    check('problems broken: failed first, then drifted, nothing healthy', [(p['kind'], p['name'], p['state']) for p in got],
          [('Deployment', 'api', 'failed'), ('ConfigMap', 'env', 'drift')])
    check('problems broken: each links to its resource', [p['navHref'] for p in got],
          ['/resources/team-a/apps/v1/deployments/api', '/resources/team-a/v1/configmaps/env'])
    check('problems converging (none: converging is not a problem)', run(problems, CONVERGING), [])

    # Control: with the filter widened to every resource, the healthy case must stop being empty.
    widened = problems.replace('select(.state == "failed")', 'select(true)')
    if widened == problems or run(widened, HEALTHY) == []:
        bad += 1
        print('FAIL control: widening the problems filter did not change the healthy case, so the cases do not look at it')


    # THE ROLLOUT BLOCK (portal.compositionRollout / compositionFailure). While a composition is being created, updated or has failed to be,
    # the card leads with the stages and the resources bar, and the old one-line verdict (which says the same figures) steps aside.
    items = program(docs, 'Card', 'card-composition-detail-status', 'items')

    def ids(prog, data):
        return [i['resourceRefId'].removeprefix('composition-detail-') for i in run(prog, data)]
    base = {'detail': {'status': {'conditions': [{'type': 'Ready', 'status': 'False', 'reason': 'Creating', 'message': ''}]}}, 'cluster': {'name': '', 'hub': True}}
    check('card, creating: the rollout block leads', ids(items, dict(base, rollout={'phase': 'converging'}))[0], 'rollout')
    check('card, creating: the match rail steps aside too (the resources bar says it), the problems stay', ('list-composition-detail-rail' in ids(items, dict(base, rollout={'phase': 'converging'})), 'list-composition-detail-problems' in ids(items, dict(base, rollout={'phase': 'converging'}))), (False, True))
    check('card, ready: the rollout block (headline, evidence, bar, stages) leads and the rail steps aside, the problems stay', (ids(items, dict(base, rollout={'phase': 'ready'}))[0], 'list-composition-detail-rail' in ids(items, dict(base, rollout={'phase': 'ready'})), 'list-composition-detail-problems' in ids(items, dict(base, rollout={'phase': 'ready'}))), ('rollout', False, True))
    check('card, paused: the rail stays', 'list-composition-detail-rail' in ids(items, dict(base, rollout={'phase': 'paused'})), True)
    check('card, creating: the verdict line steps aside', 'status-verdict' in ids(items, dict(base, rollout={'phase': 'converging'})), False)
    check('card, ready: the rollout block, the verdict line steps aside', ('rollout' in ids(items, dict(base, rollout={'phase': 'ready'})), 'status-verdict' in ids(items, dict(base, rollout={'phase': 'ready'}))), (True, False))
    check('card, paused: the verdict line stays (it carries since when)', 'status-verdict' in ids(items, dict(base, rollout={'phase': 'paused'})), True)
    check('card, paused: no rollout block', 'rollout' in ids(items, dict(base, rollout={'phase': 'paused'})), False)
    check('card, a remote composition: no rollout block (its children are not here)', 'rollout' in ids(items, dict(base, rollout={'phase': 'installing'}, cluster={'name': 'spoke', 'hub': False})), False)
    check('card, failed with a sentence: "what you can do" and the sentence lead the message', ids(items, dict(base, rollout={'phase': 'failed'}, failure={'sentence': 'Fix it.', 'condition': {'type': 'Ready', 'status': 'False', 'reason': 'InstallFailing'}}))[:3], ['rollout', 'failure-label', 'failure'])
    check('card, no sentence for the reason (not in the table): the message stands alone', 'failure' in ids(items, dict(base, rollout={'phase': 'failed'}, failure={'sentence': ''})), False)
    check('card, failed: what the chart creates is said; not for a Ready or converging one', ('creates' in ids(items, dict(base, rollout={'phase': 'failed'}, failure={'sentence': 'x'})), 'creates' in ids(items, dict(base, rollout={'phase': 'ready'})),
          'creates' in ids(items, dict(base, rollout={'phase': 'converging'}))), (True, False, False))
    ck = lambda d: run(program(docs, 'Paragraph', 'composition-detail-creates', 'textKey'), d)  # noqa: E731
    cp = lambda d: run(program(docs, 'Paragraph', 'composition-detail-creates', 'textParams'), d)  # noqa: E731
    known = {'creates': {'known': True, 'total': 3, 'existing': 1, 'items': [{'count': 1, 'group': 'apps', 'kind': 'Deployment'}, {'count': 2, 'group': '', 'kind': 'Service'}]}}
    check('creates: known says how many, how many exist, and the list; unknown says so and is never zero', (ck(known), cp(known), ck({'creates': {'known': False}}), cp({'creates': {'known': False}})),
          ('app.compositions.creates.known', {'total': 3, 'existing': 1, 'list': '1 apps/Deployment, 2 Service'}, 'app.compositions.creates.unknown', {}))
    steps = program(docs, 'Steps', 'composition-detail-rollout-steps', 'items')
    cur = program(docs, 'Steps', 'composition-detail-rollout-steps', 'current')
    STAGES = [{'key': 'accepted', 'label': 'Accepted', 'labelKey': 'k.a', 'state': 'done'}, {'key': 'installing', 'label': 'Installing', 'labelKey': 'k.i', 'state': 'done'},
              {'key': 'installed', 'label': 'Installed', 'labelKey': 'k.n', 'state': 'done'}, {'key': 'ready', 'label': 'Ready', 'labelKey': 'k.r', 'state': 'current'}]
    LAG = {'kind': 'Deployment', 'name': 'web', 'ready': 0, 'desired': 2}
    # STAGE TIMES (core-provider: creationTimestamp, firstInstallStartedTime, firstInstalledTime, firstReadyTime). A stage with a time says it as a token the browser
    # writes; a finished stage with none (a composition older than the tracking) says "before tracking", never an invented time; the first stage is always dated.
    T = '2026-12-03T10:12:00Z'
    timed = [dict(STAGES[0], at=T), dict(STAGES[1], at=''), dict(STAGES[2], at='2026-12-03T10:17:00Z'), dict(STAGES[3], state='done', at='2026-12-03T10:19:00Z')]
    got = run(steps, {'rollout': {'stages': timed, 'resources': None, 'lagging': None}})
    check('stage times: a dated stage carries its time as the item\'s `time` (the browser writes it, localized), and no description', [(g.get('time'), 'description' in g) for g in (got[0], got[2], got[3])],
          [({'value': T, 'format': 'date'}, False), ({'value': '2026-12-03T10:17:00Z', 'format': 'date'}, False), ({'value': '2026-12-03T10:19:00Z', 'format': 'date'}, False)])
    check('stage times: a finished stage with no time says before tracking, never a time', (got[1].get('descriptionKey'), got[1].get('description')), ('app.compositions.rollout.before-tracking', 'before tracking'))
    check('stage times: a stage not reached has no line', 'descriptionKey' in run(steps, {'rollout': {'stages': [dict(STAGES[0], at=T), dict(STAGES[1], state='pending', at=''), dict(STAGES[2], state='pending', at=''), dict(STAGES[3], state='pending', at='')], 'resources': None, 'lagging': None}})[1], False)
    # core-provider #930's semantics: firstInstallStartedTime is stamped only on a true first install (never a retry), firstInstalledTime when an install succeeds (never an upgrade).
    # So: Installed without Started is possible (the first attempt predates tracking); and in a rare crash window firstInstalledTime stays absent although the install succeeded.
    desc = lambda stages: [(g.get('descriptionKey') or (g.get('time') or {}).get('value'), g.get('description')) for g in run(steps, {'rollout': {'stages': stages, 'resources': None, 'lagging': None}})]  # noqa: E731
    BT = ('app.compositions.rollout.before-tracking', 'before tracking')
    check('stage times: Installed with a time but no Started (the first attempt predates tracking): Installing reads before tracking, Installed its time',
          desc([dict(STAGES[0], at=T), dict(STAGES[1], at=''), dict(STAGES[2], at='2026-12-03T10:17:00Z'), dict(STAGES[3], state='pending', at='')])[1:3],
          [BT, ('2026-12-03T10:17:00Z', None)])
    check('stage times: the crash window (Ready, Installed done, firstInstalledTime never written): Installed reads before tracking, never not installed, and Ready keeps its time',
          desc([dict(STAGES[0], at=T), dict(STAGES[1], at='2026-12-03T10:13:00Z'), dict(STAGES[2], at=''), dict(STAGES[3], state='done', at='2026-12-03T10:19:00Z')])[2:4],
          [BT, ('2026-12-03T10:19:00Z', None)])
    check('stage times: an install still running has Started dated and nothing under Installed (not reached)',
          [d[0] for d in desc([dict(STAGES[0], at=T), dict(STAGES[1], state='current', at='2026-12-03T10:13:00Z'), dict(STAGES[2], state='pending', at=''), dict(STAGES[3], state='pending', at='')])],
          [T, '2026-12-03T10:13:00Z', None, None])
    check('stage times: a failed install stage is not "before tracking" (it did not finish)', desc([dict(STAGES[0], at=T), dict(STAGES[1], state='failed', at=''), dict(STAGES[2], state='pending', at=''), dict(STAGES[3], state='pending', at='')])[1][0], None)
    lagged = run(steps, {'rollout': {'stages': [dict(s, at=T) for s in STAGES], 'resources': {'ready': 2, 'total': 3}, 'lagging': LAG}})
    check('stage times: the lagging workload line is not overwritten by a time', lagged[3].get('descriptionKey'), 'app.compositions.rollout.lagging')
    got = run(steps, {'rollout': {'stages': STAGES, 'resources': {'ready': 2, 'total': 3}, 'lagging': LAG}})
    check('steps: four stages; the fourth reads Resources ready N of M as a catalog message, with the lagging workload under it',
          ([(i['title'], i['status']) for i in got], got[3]['titleKey'], got[3]['titleParams'], got[3]['description'], got[3]['descriptionKey'], got[3]['descriptionParams']),
          ([('Accepted', 'finish'), ('Installing', 'finish'), ('Installed', 'finish'), ('Resources ready: 2 of 3', 'process')], 'app.compositions.rollout.resources-ready', {'ready': 2, 'total': 3},
           'deployment/web: 0 of 2 replicas available', 'app.compositions.rollout.lagging', {'kind': 'deployment', 'name': 'web', 'ready': 0, 'desired': 2}))
    got = run(steps, {'rollout': {'stages': STAGES, 'resources': {'ready': 2, 'total': 3}, 'lagging': None}})
    check('steps: no lagging workload, no line under the fourth', ('description' in got[3], 'descriptionKey' in got[3]), (False, False))
    got = run(steps, {'rollout': {'stages': STAGES, 'resources': None}})
    check('steps: counts not known: the fourth is plain Ready, never 0 of M', (got[3]['title'], got[3]['titleKey'], 'titleParams' in got[3]), ('Ready', 'k.r', False))
    check('steps: the current one is the first not done', run(cur, {'rollout': {'stages': STAGES}}), 3)
    FAILED = [dict(STAGES[0]), dict(STAGES[1], state='failed'), dict(STAGES[2], state='pending'), dict(STAGES[3], state='pending')]
    check('steps: a failed stage is an error step', [i['status'] for i in run(steps, {'rollout': {'stages': FAILED, 'resources': None}})], ['finish', 'error', 'wait', 'wait'])
    check('steps: all done points past the end', run(cur, {'rollout': {'stages': [dict(x, state='done') for x in STAGES]}}), 4)
    bar = lambda path, data: run(program(docs, 'Progress', 'composition-detail-rollout-resources', path), data)  # noqa: E731
    roll = {'rollout': {'phase': 'converging', 'percent': 66, 'resources': {'ready': 2, 'total': 3}, 'lagging': LAG}}
    check('bar: the percent, active while converging, an exception when failed', (bar('percent', roll), bar('status', roll), bar('status', {'rollout': {'phase': 'failed'}})), (66, 'active', 'exception'))
    check('bar: a full bar is a success bar, one tone: the active shimmer reads as a second colour at 100%', (bar('status', {'rollout': {'phase': 'ready', 'percent': 100}}), bar('status', {'rollout': {'phase': 'converging', 'percent': 99}})), ('success', 'active'))
    edit = lambda data: run(program(docs, 'Button', 'composition-detail-edit', 'type'), data)  # noqa: E731
    check('header: one primary, Edit values is secondary while Open is the primary and primary when there is no address', (edit({'rollout': {'address': {'open': True}}}), edit({'rollout': {'address': None}}), edit({})), ('default', 'primary', 'primary'))
    flex = program(docs, 'Flex', 'composition-detail-rollout', 'items')
    check('the block: the calm headline, the bar only when the counts are known, then the stages', ([i['resourceRefId'] for i in run(flex, roll)], [i['resourceRefId'] for i in run(flex, {'rollout': {'resources': None}})]),
          (['composition-detail-rollout-headline', 'composition-detail-rollout-resources', 'composition-detail-rollout-steps'], ['composition-detail-rollout-headline', 'composition-detail-rollout-steps']))
    # DET-1: the evidence line. 10 checked, 1 with no health signal (a Secret): 9 of 10 report, 9 healthy, the note names the 1.
    ev = lambda path, data: run(program(docs, 'Paragraph', 'composition-detail-status-evidence', path), data)  # noqa: E731
    ns = lambda path, data: run(program(docs, 'Paragraph', 'composition-detail-status-no-signal', path), data)  # noqa: E731
    ready10 = {'rollout': {'phase': 'ready', 'percent': 100, 'resources': {'ready': 9, 'total': 10}}, 'total': 10, 'healthyCount': 9, 'noReadinessCount': 1}
    check('evidence: 9 of 10 report their health, 9 healthy', (ev('textKey', ready10), ev('textParams', ready10)), ('app.compositions.status.evidence', {'evaluated': 9, 'total': 10, 'healthy': 9}))
    check('evidence: the no-signal note counts every bucket nothing can judge', ns('textParams', dict(ready10, noReadinessCount=1, unknownCount=1, notObservedCount=1, readyNotSetCount=1)), {'count': 4})
    check('the block, ready with a resource that has no signal: headline, evidence, note, bar, stages', [i['resourceRefId'].removeprefix('composition-detail-') for i in run(flex, ready10)],
          ['rollout-headline', 'status-evidence', 'status-no-signal', 'rollout-resources', 'rollout-steps'])
    check('the block, ready, every resource evaluated: no no-signal note', 'composition-detail-status-no-signal' in [i['resourceRefId'] for i in run(flex, dict(ready10, noReadinessCount=0, healthyCount=10))], False)
    check('the block, converging with counts: the evidence line is there too', 'composition-detail-status-evidence' in [i['resourceRefId'] for i in run(flex, dict(ready10, rollout=dict(ready10['rollout'], phase='converging')))], True)
    check('the block, failed: no evidence line (the failure says what happened)', 'composition-detail-status-evidence' in [i['resourceRefId'] for i in run(flex, dict(ready10, rollout=dict(ready10['rollout'], phase='failed')))], False)
    hl = lambda path, data: run(program(docs, 'Paragraph', 'composition-detail-rollout-headline', path), data)  # noqa: E731
    # DET-1 item: a Ready composition's headline says since when, by time tokens the browser writes (never an age computed here).
    hlk = lambda data: run(program(docs, 'Paragraph', 'composition-detail-rollout-headline', 'textKey'), data)  # noqa: E731
    hlp = lambda data: run(program(docs, 'Paragraph', 'composition-detail-rollout-headline', 'textParams'), data)  # noqa: E731
    since = '2026-12-03T11:00:00Z'
    ready_h = {'rollout': {'headlineKey': 'app.compositions.rollout.ready', 'headlineParams': {}}, 'composition': {'readySince': since}}
    check('headline: Ready since a time says so, as tokens', (hlk(ready_h), hlp(ready_h)), ('app.compositions.rollout.ready-since', {'since': '{date:' + since + '}', 'age': '{age:' + since + '}'}))
    check('headline: Ready with no known time is the plain word', hlk(dict(ready_h, composition={'readySince': ''})), 'app.compositions.rollout.ready')
    check('headline: a degraded or converging one keeps its own words, never "running since"', hlk(dict(ready_h, rollout={'headlineKey': 'app.compositions.rollout.ready-degraded', 'headlineParams': {}})), 'app.compositions.rollout.ready-degraded')
    check('headline: a catalog message with its counts, in the secondary tone', (hl('textKey', {'rollout': {'headlineKey': 'app.compositions.rollout.converging', 'headlineParams': {'ready': 1, 'total': 2}}}), hl('textParams', {'rollout': {'headlineParams': {'ready': 1, 'total': 2}}}),
          next(d for d in docs if d['metadata']['name'] == 'composition-detail-rollout-headline')['spec']['widgetData']['type']), ('app.compositions.rollout.converging', {'ready': 1, 'total': 2}, 'secondary'))
    # P2 is for a FAILED verdict only: while it is being created, one calm line, never the failure styling.
    ipb = dict(base, failure={'sentence': 'Wait: it clears.'}, detail={'status': {'conditions': [{'type': 'Ready', 'status': 'False', 'reason': 'Creating', 'message': 'Creating the composition parts.'}]}})
    check('card, in progress: no failure sentence and no Ready message (the Ready condition is False while it is created)', [i for i in ids(items, dict(ipb, rollout={'phase': 'converging'})) if i in ('failure', 'ready-failure')], [])
    cond = lambda reason: {'type': 'Ready', 'status': 'False', 'reason': reason}
    failed = lambda reason: [i for i in ids(items, dict(ipb, rollout={'phase': 'failed'}, failure={'sentence': 'Wait.', 'condition': cond(reason)})) if i in ('failure', 'failure-fallback', 'ready-failure')]
    check('card, failed, a reason the catalog keys: the keyed sentence and the message', failed('InstallFailing'), ['failure', 'ready-failure'])
    check('card, failed, a reason the catalog has no key for: the English fallback and the message, never the keyed one', failed('ARejectionFromANewerCoreProvider'), ['failure-fallback', 'ready-failure'])
    check('the keyed paragraph names the catalog key of the (Ready, status, reason) and keeps its literal empty',
          (run(program(docs, 'Paragraph', 'composition-detail-failure', 'textKey'), {'failure': {'condition': cond('InstallFailing')}}),
           run(program(docs, 'Paragraph', 'composition-detail-failure', 'textKey'), {'failure': {'condition': cond('ARejectionFromANewerCoreProvider')}}),
           next(d for d in docs if d['metadata']['name'] == 'composition-detail-failure')['spec']['widgetData']['text']),
          ('app.compositions.next-step.ready-false-installfailing', '', ''))
    check('the same code under another condition is another key (the table is keyed on kind, type, status and reason)',
          run(program(docs, 'Paragraph', 'composition-detail-failure', 'textKey'), {'failure': {'condition': {'type': 'Synced', 'status': 'False', 'reason': 'ReconcileError'}}}),
          'app.compositions.next-step.synced-false-reconcileerror')
    check('the fallback paragraph is core-provider\'s sentence', run(program(docs, 'Paragraph', 'composition-detail-failure-fallback', 'text'), {'failure': {'sentence': 'Wait.'}}), 'Wait.')

    print(f'composition status card: {bad} failure(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
