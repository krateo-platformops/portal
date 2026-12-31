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
import _jqprog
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
    proc = subprocess.run(_jqprog.argv(JQ, prog), input=json.dumps(data), capture_output=True, text=True, check=False)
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
                  'composition': {'state': 'paused', 'stateLabel': 'Paused', 'pausedSince': '4 Nov 10:10 UTC', 'pausedAt': '2026-11-04T10:10:00Z', 'readyReason': 'ReconcilePaused'},
                  'resources': [res('ConfigMap', 'acme-feedback-oas', 'notFound', 'NotFound', '/resources/krateo-system/core/v1/configmaps/acme-feedback-oas'),
                                res('RestDefinition', 'acme-feedback-form', 'notFound', 'NotFound')]}
PAUSED_OK = dict(HEALTHY, composition={'state': 'paused', 'pausedSince': '', 'pausedAt': '', 'readyReason': 'ReconcilePaused'})
PAUSED_PENDING = dict(CONVERGING, unreadCount=0, composition={'state': 'paused', 'pausedSince': '4 Nov 10:10 UTC', 'pausedAt': '2026-11-04T10:10:00Z'})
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
    vkey = program(docs, 'Paragraph', 'composition-detail-status-verdict', 'textKey')
    vparams = program(docs, 'Paragraph', 'composition-detail-status-verdict', 'textParams')
    problems = program(docs, 'Listy', 'list-composition-detail-problems', 'dataSource')
    bad = 0

    def check(what, got, want):
        nonlocal bad
        if got != want:
            bad += 1
            print(f'FAIL {what}: got {got!r}, want {want!r}')

    K = 'app.compositions.status.verdict-'

    def verdict(data, *names):
        """The sentence is the catalog's: the key, and the figures it needs as parameters (the plurals and the wording are in the message)."""
        params = run(vparams, data)
        return run(vkey, data), {n: params[n] for n in names}

    check('verdict healthy', verdict(HEALTHY, 'total', 'lead'), (K + 'converged', {'total': 3, 'lead': 'none'}))
    # One resource reads in the singular: "all 1 resources match" was the plural message with a 1 in it. Its own key; two or more keep the old one.
    ONE = dict(HEALTHY, total=1, healthyCount=1, resources=HEALTHY['resources'][:1])
    check('verdict healthy, one resource: its own singular key', (run(vkey, ONE), run(vkey, HEALTHY)), (K + 'converged-one', K + 'converged'))
    check('verdict paused, one resource: the singular too, with the lead', verdict(dict(ONE, composition=PAUSED_OK['composition']), 'total', 'lead'), (K + 'converged-one', {'total': 1, 'lead': 'paused'}))
    check('verdict broken', verdict(BROKEN, 'bad', 'total'), (K + 'attention', {'bad': 2, 'total': 9}))
    check('verdict converging', verdict(CONVERGING, 'healthy', 'total'), (K + 'moving-rest', {'healthy': 2, 'total': 4}))
    check('verdict empty', verdict(EMPTY, 'lead'), (K + 'none', {'lead': 'none'}))
    check('problems healthy (none)', run(problems, HEALTHY), [])

    SINCE = '{moment:2026-11-04T10:10:00Z}'
    check('verdict paused, its children missing (CMP-2): the lead is a parameter, the date a {moment:} token the browser writes',
          verdict(PAUSED_MISSING, 'missing', 'total', 'lead', 'hasSince', 'since'), (K + 'missing', {'missing': 2, 'total': 2, 'lead': 'paused', 'hasSince': 'yes', 'since': SINCE}))
    check('verdict paused, all there: "all" after the lead, "All" without one is the message\'s', verdict(PAUSED_OK, 'total', 'lead', 'hasSince'), (K + 'converged', {'total': 3, 'lead': 'paused', 'hasSince': 'no'}))
    check('verdict paused, some unread: nothing is "still converging"', verdict(PAUSED_PENDING, 'healthy', 'total', 'lead', 'since'), (K + 'ready', {'healthy': 2, 'total': 4, 'lead': 'paused', 'since': SINCE}))
    check('verdict missing, not paused', verdict(MISSING, 'missing', 'total', 'lead'), (K + 'missing', {'missing': 2, 'total': 2, 'lead': 'none'}))
    # The Ready reason code (ZeroEvidence) is not in the sentence: a code never reaches the person, and the card's next-step line says why.
    check('verdict unknown health (CMP-7): the lead names no reason code', (verdict(UNKNOWN, 'healthy', 'total', 'unjudged', 'lead'), 'reason' in run(vparams, UNKNOWN), 'hasReason' in run(vparams, UNKNOWN)),
          ((K + 'unjudged', {'healthy': 0, 'total': 1, 'unjudged': 1, 'lead': 'unknown'}), False, False))
    check('verdict: no readiness is neither healthy nor converging (CMP-6)', verdict(UNJUDGED, 'healthy', 'total', 'unjudged'), (K + 'unjudged', {'healthy': 5, 'total': 59, 'unjudged': 54}))
    check('verdict: some still converging and some with no readiness', verdict(dict(CONVERGING, noReadinessCount=1), 'healthy', 'total', 'moving', 'unjudged'),
          (K + 'moving', {'healthy': 2, 'total': 4, 'moving': 2, 'unjudged': 1}))
    check('verdict empty, paused: the lead and the sentence', verdict(dict(EMPTY, composition={'state': 'paused', 'pausedAt': '2026-11-04T10:10:00Z'}), 'lead', 'hasSince'), (K + 'none', {'lead': 'paused', 'hasSince': 'yes'}))
    check('problems: missing first, each with a reason', [(p['name'], p['stateLabel'], p['why']) for p in run(problems, PAUSED_MISSING)],
          [('acme-feedback-oas', 'NotFound', 'Not in the cluster'), ('acme-feedback-form', 'NotFound', 'Not in the cluster')])
    # Audit #75: a failed composition's detail page says why, in the Ready condition's own words (the list card already did).
    why = program(docs, 'Markdown', 'composition-detail-ready-failure', 'markdown')
    fb = lambda t: ('```\n' + t + '\n```') if t else ''   # a fenced block: one frame round the whole verbatim text, wrapping inside it
    items = program(docs, 'Card', 'card-composition-detail-status', 'items')
    ready = lambda status, reason, message='': {'type': 'Ready', 'status': status, 'reason': reason, 'message': message}
    comp = lambda *conds, **status: {'detail': {'status': dict(conditions=list(conds), **status)}}
    SCHEMA = 'Helm install failed: values do not match the schema (replicas must be at least 1).'
    check('not Ready: the condition message, verbatim', run(why, comp(ready('False', 'InstallFailing', SCHEMA))), fb(SCHEMA))
    check('a message holding backticks gets a longer fence, so it cannot close the block early', run(why, comp(ready('False', 'InstallFailing', 'a ```b``` c'))), '````\na ```b``` c\n````')
    check('Ready Unknown: the message without the prefix the verdict already leads with',
          run(why, comp(ready('Unknown', 'ZeroEvidence', 'Composition health is unknown: nothing to judge'))), fb('nothing to judge'))
    check('Ready: nothing to say', run(why, comp(ready('True', 'Available', 'all good'))), '')
    check('no Ready condition: nothing to say', run(why, comp()), '')
    check('no message: a bare reason code is not an explanation', run(why, comp(ready('False', 'InstallFailing'))), '')
    # A failed upgrade writes Synced=False/ReconcileError and leaves Ready as it was: the card must still say the change failed, with the error and what to do.
    UPDMSG = 'update failed: upgrading helm chart: cannot patch x'
    synced = lambda message: {'type': 'Synced', 'status': 'False', 'reason': 'ReconcileError', 'message': message}
    check('Ready=True, Synced=False/ReconcileError: the Synced message, verbatim, in the block',
          run(why, comp(ready('True', 'Available'), synced(UPDMSG))), fb(UPDMSG))
    check('Ready=True, Synced=True: nothing to say', run(why, comp(ready('True', 'Available'), {'type': 'Synced', 'status': 'True', 'reason': 'ReconcileSuccess'})), '')
    check('a failing Ready says its own message, not the Synced one', run(why, comp(ready('False', 'Unavailable', 'a child failed'), synced(UPDMSG))), fb('a child failed'))
    sync_card = dict(comp(ready('True', 'Available'), synced(UPDMSG)), rollout={'phase': 'ready'}, failure={'sentence': 'Wait: the pass is retried.', 'condition': {'type': 'Synced'}}, cluster={'name': ''})
    check('the card labels the message (Last error, verbatim), then lists What you can do for a failed change on a Ready composition', [i['resourceRefId'] for i in run(items, sync_card) if i['resourceRefId'] in ('composition-detail-install-error-label', 'composition-detail-ready-failure', 'composition-detail-failure-label', 'composition-detail-failure')],
          ['composition-detail-install-error-label', 'composition-detail-ready-failure', 'composition-detail-failure-label', 'composition-detail-failure'])
    ok_card = dict(comp(ready('True', 'Available')), rollout={'phase': 'ready'}, failure=None, cluster={'name': ''})
    check('control: a healthy Ready composition lists neither', [i['resourceRefId'] for i in run(items, ok_card) if i['resourceRefId'] in ('composition-detail-ready-failure', 'composition-detail-failure-label', 'composition-detail-failure')], [])
    check('the chart error already printed by the install-recovery line is not said twice',
          run(why, comp(ready('False', 'InstallFailing', SCHEMA), installRecovery={'count': 3, 'reason': 'Failed'}, installFailures={'count': 3, 'lastError': 'boom'})), '')
    listed = lambda d: [i['resourceRefId'] for i in run(items, d)]
    local = dict(comp(ready('False', 'InstallFailing', SCHEMA)), cluster={'name': ''})
    remote = dict(comp(ready('False', 'InstallFailing', SCHEMA)), cluster={'name': 'prod-eu', 'hub': False})
    check('a failed local composition lists the reason under the verdict', listed(local)[:3], ['composition-detail-status-verdict', 'composition-detail-install-error-label', 'composition-detail-ready-failure'])
    check('a failed remote composition lists it too: its status is all this platform keeps (after the state paragraph, which a remote card always has)', listed(remote)[:3], ['composition-detail-status-remote', 'composition-detail-install-error-label', 'composition-detail-ready-failure'])
    check('a Ready composition lists no reason', 'composition-detail-ready-failure' in listed(dict(comp(ready('True', 'Available')), cluster={'name': ''})), False)
    # Audit #73/#74: nothing in the Status card says "all is well" in words or twice.
    main = [i['resourceRefId'] for i in next(d for d in docs if d.get('kind') == 'Flex' and d['metadata']['name'] == 'composition-detail-main')['spec']['widgetData']['items']]
    check('the status slot heads the left column on its own (the Status card, or one sentence when the composition is simply fine), with no Row of one column around it: the resource ratio is said once, the reconcile figures on the Activity tab', (main[0], any(d.get('metadata', {}).get('name') == 'composition-detail-status-row' for d in docs)), ('composition-detail-status-slot', False))
    relations = program(docs, 'Table', 'table-composition-detail-relations', 'dataSource')
    rows = run(relations, {'resources': [dict(res('Deployment', 'api', 'healthy', 'Healthy'), name='api'), dict(res('Job', 'migrate', 'failed', 'Failed'), name='migrate')]})
    cell = lambda r, k: next(c for c in r if c['valueKey'] == k)
    check('every relation says its state: a healthy one and a failed one a plain status word (canvas; replaces the empty cell of audit #73 and the tag)',
          [(cell(r, 'kind')['stringValue'], cell(r, 'state')['kind'], cell(r, 'state')['stringValue']) for r in rows],
          [('Job', 'jsonSchemaType', 'Failed'), ('Deployment', 'jsonSchemaType', 'Healthy')])  # the failed one is listed first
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
    got = run(problems, BROKEN)
    check('problems broken: failed first, then drifted, nothing healthy', [(p['kind'], p['name'], p['state']) for p in got],
          [('Deployment', 'api', 'failed'), ('ConfigMap', 'env', 'drift')])
    check('problems broken: each links to its resource', [p['navHref'] for p in got],
          ['/resources/team-a/apps/v1/deployments/api', '/resources/team-a/v1/configmaps/env'])
    check('problems converging (each not-ready resource is a row, as the approved card lists them)', sorted(p['name'] for p in run(problems, CONVERGING)), sorted(r['name'] for r in CONVERGING['resources'] if r['state'] in ('converging', 'pending')))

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
    # R7: no separate progress bar above the steps, in ANY phase (a paused composition drew the match rail, "100% match"): the verdict line says it once.
    check('card: no match rail in any phase (R7)', [('list-composition-detail-rail' in ids(items, dict(base, rollout={'phase': ph}))) for ph in ('paused', 'converging', 'ready', 'failed', 'submitted', '')], [False] * 6)
    check('card, creating: the verdict line steps aside', 'status-verdict' in ids(items, dict(base, rollout={'phase': 'converging'})), False)
    check('card, ready: the rollout block, the verdict line steps aside', ('rollout' in ids(items, dict(base, rollout={'phase': 'ready'})), 'status-verdict' in ids(items, dict(base, rollout={'phase': 'ready'}))), (True, False))
    check('card, paused: the verdict line stays (it carries since when)', 'status-verdict' in ids(items, dict(base, rollout={'phase': 'paused'})), True)
    check('card, paused: no rollout block', 'rollout' in ids(items, dict(base, rollout={'phase': 'paused'})), False)
    check('card, a remote composition: no rollout block (its children are not here)', 'rollout' in ids(items, dict(base, rollout={'phase': 'installing'}, cluster={'name': 'spoke', 'hub': False})), False)
    check('card, failed with a sentence: "what you can do" and the sentence lead the message', ids(items, dict(base, rollout={'phase': 'failed'}, failure={'sentence': 'Fix it.'}))[:4], ['rollout', 'rollout-stages', 'failure-label', 'failure'])
    check('card, no sentence for the reason (not in the table): the message stands alone', 'failure' in ids(items, dict(base, rollout={'phase': 'failed'}, failure={'sentence': ''})), False)
    check('card, failed: what the chart creates is said; not for a Ready or converging one', ('creates' in ids(items, dict(base, rollout={'phase': 'failed'}, failure={'sentence': 'x'})), 'creates' in ids(items, dict(base, rollout={'phase': 'ready'})),
          'creates' in ids(items, dict(base, rollout={'phase': 'converging'}))), (True, False, False))
    ck = lambda d: run(program(docs, 'Paragraph', 'composition-detail-creates', 'textKey'), d)  # noqa: E731
    cp = lambda d: run(program(docs, 'Paragraph', 'composition-detail-creates', 'textParams'), d)  # noqa: E731
    known = {'creates': {'known': True, 'total': 3, 'existing': 1, 'items': [{'count': 1, 'group': 'apps', 'kind': 'Deployment'}, {'count': 2, 'group': '', 'kind': 'Service'}]}}
    check('creates: known says how many, how many exist, and the list; unknown says so and is never zero', (ck(known), cp(known), ck({'creates': {'known': False}}), cp({'creates': {'known': False}})),
          ('app.compositions.creates.known', {'total': 3, 'existing': 1, 'list': '1 apps/Deployment, 2 Service'}, 'app.compositions.creates.unknown', {}))
    some = {'creates': dict(known['creates'], unreadable=2)}
    none = {'creates': {'known': False, 'unreadable': 1}}
    check('creates: an annotation that is there but cannot be read says so (some lines: the readable ones and a count; none: its own sentence), never "unknown"',
          (ck(some), cp(some)['unreadable'], ck(none), cp(none)), ('app.compositions.creates.known-some-unreadable', 2, 'app.compositions.creates.unreadable', {'unreadable': 1}))
    steps = program(docs, 'Steps', 'composition-detail-rollout-steps', 'items')
    cur = program(docs, 'Steps', 'composition-detail-rollout-steps', 'current')
    STAGES = [{'key': 'accepted', 'label': 'Accepted', 'labelKey': 'k.a', 'state': 'done'}, {'key': 'installing', 'label': 'Installing', 'labelKey': 'k.i', 'state': 'done'},
              {'key': 'installed', 'label': 'Installed', 'labelKey': 'k.n', 'state': 'done'}, {'key': 'ready', 'label': 'Ready', 'labelKey': 'k.r', 'state': 'current'}]
    LAG = {'kind': 'Deployment', 'name': 'web', 'ready': 0, 'desired': 2}
    # A resource that is not ready yet is listed (the card says "2 of 14 aren't ready", so the two must be there), with a plain reason; the unjudged ones are not.
    conv_rows = {'resources': [{'name': 'web', 'kind': 'Deployment', 'state': 'converging'}, {'name': 'api', 'kind': 'Deployment', 'state': 'pending'}, {'name': 'x', 'kind': 'ConfigMap', 'state': 'healthy'}, {'name': 'y', 'kind': 'Foo', 'state': 'noReadiness'}]}
    check('problems: converging and pending resources are listed, healthy and unjudged are not', [(p['name'], p['why']) for p in run(problems, conv_rows)], [('web', 'Still coming up'), ('api', 'Still coming up')])
    # THREE STEPS, title only: Accepted; the install or upgrade (Installing / Installed, or "Install" with a cross when it failed); Ready, which carries the share of ready resources as
    # `percent` and nothing else: no second count, no description (the resources that are not ready are the list under the steps).
    T = '2026-12-03T10:12:00Z'
    got = run(steps, {'rollout': {'stages': [dict(s, at=T) for s in STAGES], 'resources': {'ready': 12, 'total': 14}, 'lagging': LAG}})
    check('steps: three steps, each with the time its stage was reached (the canvas), no percent yet (the Steps field is not in a released frontend-crd; the list under the steps says what is not ready) and no count text',
          ([(i['title'], i['status']) for i in got], 'percent' in got[2], [('description' in g or 'descriptionKey' in g or 'titleParams' in g) for g in got], [g.get('time') for g in got]),
          ([('Accepted', 'finish'), ('Installed', 'finish'), ('Ready', 'process')], False, [False] * 3, [{'value': T, 'format': 'moment'}] * 3))
    got = run(steps, {'rollout': {'stages': [dict(s, at='') for s in STAGES], 'resources': None}})
    check('steps: a stage with no recorded time has no time (never a guess)', ['time' in g for g in got], [False] * 3)
    got = run(steps, {'rollout': {'stages': STAGES, 'resources': None}})
    check('steps: counts not known: Ready has no share, never 0 of M', ('percent' in got[2], got[2]['title']), (False, 'Ready'))
    INSTALLING = [dict(STAGES[0]), dict(STAGES[1], state='current'), dict(STAGES[2], state='pending'), dict(STAGES[3], state='pending')]
    got = run(steps, {'rollout': {'stages': INSTALLING, 'resources': {'ready': 0, 'total': 3}}})
    check('steps: while installing the middle step is the one running and Ready has no share (a plain bar, no invented percentage)', ([(i['title'], i['status']) for i in got], 'percent' in got[2], run(cur, {'rollout': {'stages': INSTALLING}})),
          ([('Accepted', 'finish'), ('Installing', 'process'), ('Ready', 'wait')], False, 1))
    check('steps: the current one is the first not done', run(cur, {'rollout': {'stages': STAGES}}), 2)
    FAILED = [dict(STAGES[0]), dict(STAGES[1], state='failed'), dict(STAGES[2], state='pending'), dict(STAGES[3], state='pending')]
    got = run(steps, {'rollout': {'stages': FAILED, 'resources': None}})
    check('steps: a failed install is one red step called Install', ([(i['title'], i['status']) for i in got], run(cur, {'rollout': {'stages': FAILED}})), ([('Accepted', 'finish'), ('Install', 'error'), ('Ready', 'wait')], 1))
    UPG = [dict(STAGES[0]), dict(STAGES[1], label='Upgrading', state='failed'), dict(STAGES[2], state='pending'), dict(STAGES[3], state='pending')]
    check('steps: a failed upgrade is called Upgrade', [i['title'] for i in run(steps, {'rollout': {'stages': UPG, 'resources': None}})], ['Accepted', 'Upgrade', 'Ready'])
    check('steps: all done points past the end', run(cur, {'rollout': {'stages': [dict(x, state='done') for x in STAGES]}}), 3)
    roll = {'rollout': {'phase': 'converging', 'percent': 66, 'resources': {'ready': 2, 'total': 3}, 'lagging': LAG}}
    edit = lambda data: run(program(docs, 'Button', 'composition-detail-edit', 'type'), data)  # noqa: E731
    check('header: one primary, Edit values is secondary while Open is the primary and primary when there is no address', (edit({'rollout': {'address': {'open': True}}}), edit({'rollout': {'address': None}}), edit({})), ('default', 'primary', 'primary'))
    flex = program(docs, 'Flex', 'composition-detail-rollout', 'items')
    check('the head: the calm headline, then the first workload short of its replicas when there is one (no bar, no steps: those come after what failed)', ([i['resourceRefId'] for i in run(flex, roll)], [i['resourceRefId'] for i in run(flex, {'rollout': {'resources': None}})],
          [i['resourceRefId'] for i in run(flex, {'rollout': dict(roll['rollout'], lagging=None)})]), (['composition-detail-rollout-headline', 'composition-detail-rollout-lagging'], ['composition-detail-rollout-headline'], ['composition-detail-rollout-headline']))
    rel = program(docs, 'Card', 'card-composition-detail-relations', 'items')
    rel_ids = lambda phase: [i['resourceRefId'] for i in run(rel, {'resources': [{'name': 'a'}], 'rollout': {'phase': phase}})]  # noqa: E731
    check('resources: the count line leads the list, and the "not created yet are not listed" note follows it only while installing or failed',
          (rel_ids('ready'), rel_ids('failed'), rel_ids('installing')),
          (['composition-detail-relations-count', 'table-composition-detail-relations'], ['composition-detail-relations-count', 'table-composition-detail-relations', 'composition-detail-relations-note'],
           ['composition-detail-relations-count', 'table-composition-detail-relations', 'composition-detail-relations-note']))
    lag = program(docs, 'Paragraph', 'composition-detail-rollout-lagging', 'textParams')
    check('the replicas line says what the dashboard says: kind/name, ready of desired', run(lag, roll), {'kind': 'deployment', 'name': 'web', 'ready': 0, 'desired': 2})
    stages = program(docs, 'Flex', 'composition-detail-rollout-stages', 'items')
    check('the stages: drawn with a rollout; with none, or when the composition could not be read, nothing (no empty frame)',
          ([i['resourceRefId'] for i in run(stages, roll)], run(stages, {'rollout': None}), run(stages, {'rollout': None, 'readFailed': 'failed'}), run(stages, dict(roll, readFailed='denied'))),
          (['composition-detail-rollout-steps'], [], [], []))
    check('the head, resources could not be read: the state from the page\'s own read, then the sentence saying the progress can\'t be read (never the state alone, never "unknown" beside a known state)',
          ([i['resourceRefId'] for i in run(flex, {'rollout': None, 'readFailed': 'failed'})], [i['resourceRefId'] for i in run(flex, {'rollout': None, 'readFailed': 'denied'})]),
          (['composition-detail-rollout-state', 'composition-detail-rollout-unreadable'], ['composition-detail-rollout-state', 'composition-detail-rollout-unreadable']))
    # The state paragraph reads composition-detail (the read the header's pill comes from) and says that rollout's headline, by its own key and figures.
    st_doc = next(d for d in docs if d['metadata']['name'] == 'composition-detail-rollout-state')
    check('the state paragraph reads composition-detail, the read the pill beside the name comes from', st_doc['spec']['apiRef']['name'], 'composition-detail')
    st = lambda path, data: run(program(docs, 'Paragraph', 'composition-detail-rollout-state', path), data)  # noqa: E731
    failed_roll = {'rollout': {'headlineKey': 'app.compositions.rollout.failed-install', 'headline': 'Installation failed', 'headlineParams': {}}}
    ready_roll = {'rollout': {'headlineKey': 'app.compositions.rollout.ready', 'headline': 'Ready', 'headlineParams': {}}}
    check('the state paragraph says the page\'s own state: failed stays failed, ready stays ready',
          [st('textKey', d) for d in (failed_roll, ready_roll)],
          ['app.compositions.rollout.failed-install', 'app.compositions.rollout.ready'])
    check('the state paragraph invents no state: with no rollout it says what the headline says then (cannot be assessed), and its literal text stays empty', (st('textKey', {}), st_doc['spec']['widgetData']['text']), ('app.compositions.rollout.unknown', ''))
    check('the unreadable sentence is a catalog key', next(d for d in docs if d['metadata']['name'] == 'composition-detail-rollout-unreadable')['spec']['widgetData']['textKey'], 'app.compositions.status.unreadable')
    # DET-1: the evidence line. 10 checked, 1 with no health signal (a Secret): 9 of 10 report, 9 healthy, the note names the 1.
    ev = lambda path, data: run(program(docs, 'Paragraph', 'composition-detail-status-evidence', path), data)  # noqa: E731
    ns = lambda path, data: run(program(docs, 'Paragraph', 'composition-detail-status-no-signal', path), data)  # noqa: E731
    ready10 = {'rollout': {'phase': 'ready', 'percent': 100, 'resources': {'ready': 9, 'total': 10}}, 'total': 10, 'healthyCount': 9, 'noReadinessCount': 1}
    check('evidence: 9 of 10 report their health, 9 healthy', (ev('textKey', ready10), ev('textParams', ready10)), ('app.compositions.status.evidence', {'evaluated': 9, 'total': 10, 'healthy': 9}))
    allhealthy = lambda t, h, **k: {'rollout': {'phase': 'ready'}, 'total': t, 'healthyCount': h, **k}  # noqa: E731
    check('evidence: every resource reports and all are healthy says it once; any difference keeps the long form',
          [ev('textKey', d) for d in (allhealthy(4, 4), allhealthy(1, 1), allhealthy(4, 3), allhealthy(4, 3, noReadinessCount=1), allhealthy(4, 4, noReadinessCount=1), allhealthy(0, 0))],
          ['app.compositions.status.evidence-all', 'app.compositions.status.evidence-all', 'app.compositions.status.evidence', 'app.compositions.status.evidence', 'app.compositions.status.evidence', 'app.compositions.status.evidence'])
    check('evidence: the count rides as total, for the one-resource form', ev('textParams', allhealthy(1, 1))['total'], 1)
    check('evidence: the no-signal note counts every bucket nothing can judge', ns('textParams', dict(ready10, noReadinessCount=1, unknownCount=1, notObservedCount=1, readyNotSetCount=1)), {'count': 4, 'kinds': ''})
    ns_in = dict(ready10, noReadinessCount=2)
    check('evidence: up to three kinds with no signal are named, in the sentence that names them',
          (ns('textKey', dict(ns_in, noSignal={'kinds': ['Bucket', 'Queue']})), ns('textParams', dict(ns_in, noSignal={'kinds': ['Bucket', 'Queue']}))),
          ('app.compositions.status.no-signal-kinds', {'count': 2, 'kinds': 'Bucket, Queue'}))
    check('evidence: with more than three kinds the plain sentence is kept (CONTROL), and with none known too',
          [ns('textKey', dict(ns_in, noSignal={'kinds': ['A', 'B', 'C', 'D']})), ns('textKey', ns_in)],
          ['app.compositions.status.no-signal', 'app.compositions.status.no-signal'])
    # A READY COMPOSITION: the headline ("Ready", running since the date), then the resource count once, no stages.
    line = program(docs, 'Flex', 'composition-detail-rollout-line', 'items')
    def expand(d, items):
        # the line is the sentence (the headline, or for a simply Ready composition the evidence line) and its time; expand it so the cases read the sentence
        out = []
        for i in items:
            if i['resourceRefId'] == 'composition-detail-rollout-line':
                out += [x for x in run(line, d) if x['resourceRefId'] != 'composition-detail-rollout-time']
            else:
                out.append(i)
        return out
    heads = lambda d: [i['resourceRefId'].removeprefix('composition-detail-') for i in expand(d, run(flex, d))]  # noqa: E731
    # THE TIME beside the sentence: "Installed {age} ago" (converging), "Started {age} ago" (installing), "Running since {date}" (a simply Ready one); mounted only when core-provider recorded it.
    tk = lambda d: run(program(docs, 'Paragraph', 'composition-detail-rollout-time', 'textKey'), d)  # noqa: E731
    tp = lambda d: run(program(docs, 'Paragraph', 'composition-detail-rollout-time', 'textParams'), d)  # noqa: E731
    TT = '2026-12-16T05:50:00Z'
    stg = lambda **at: [{'key': k, 'at': v} for k, v in at.items()]
    d_conv = {'rollout': {'phase': 'converging', 'stages': stg(installed=TT)}}
    d_inst = {'rollout': {'phase': 'installing', 'stages': stg(installing=TT)}}
    d_rdy = {'rollout': {'phase': 'ready', 'stages': []}, 'composition': {'readySince': TT}}
    check('time: the key by state', (tk(d_conv), tk(d_inst), tk(d_rdy)), ('app.compositions.rollout.time-installed-when', 'app.compositions.rollout.time-started-usually', 'app.compositions.rollout.time-running-since'))
    check('time: the tokens are written for the browser, not computed here; the relative one is the whole phrase ({ago:}), never wrapped in an "ago" of the sentence', (tp(d_conv)['when'], tp(d_rdy)['since'], 'age' in tp(d_conv)), ('{ago:' + TT + '}', '{date:' + TT + '}', False))
    # A 0-second age: the browser writes "just now" for {ago:}; the sentence "Started {when}" then reads "Started just now", never "Started just now ago".
    t0 = {'rollout': {'phase': 'installing', 'stages': stg(installing='2026-12-16T06:08:29Z')}}
    check('time: a 0-second age is still the whole-phrase token (the sentence cannot say "just now ago")', (tk(t0), tp(t0)['when']), ('app.compositions.rollout.time-started-usually', '{ago:2026-12-16T06:08:29Z}'))
    mounted = lambda d: [i['resourceRefId'] for i in run(line, d)]  # noqa: E731
    check('line: a Ready composition says since when ONCE (the headline carries the date and the age), no second time beside it', mounted(dict(d_rdy, total=3, rollout={'phase': 'ready', 'stages': [], 'resources': {'ready': 3, 'total': 3}})), ['composition-detail-rollout-headline'])
    check('line: the time is mounted when recorded and absent when not (never a blank or a made-up time)', ('composition-detail-rollout-time' in mounted(d_conv), 'composition-detail-rollout-time' in mounted({'rollout': {'phase': 'converging', 'stages': stg(installed='')}}),
          'composition-detail-rollout-time' in mounted({'rollout': {'phase': 'failed', 'stages': stg(installed=TT)}})), (True, False, False))
    # THE COUNT ONCE: in the converging state (12 of 14) the card says the count in exactly one place: the headline. The steps carry the share as `percent` (a bar), the evidence
    # line is dropped, and the list under the steps names the resources, not a count.
    conv = {'rollout': {'phase': 'converging', 'headlineKey': 'app.compositions.rollout.converging', 'headlineParams': {'ready': 12, 'total': 14}, 'resources': {'ready': 12, 'total': 14}, 'stages': STAGES}, 'total': 14, 'healthyCount': 12}
    said = [i['resourceRefId'] for i in expand(conv, run(program(docs, 'Flex', 'composition-detail-rollout', 'items'), conv))]
    check('converging 12 of 14: the head is the headline alone (no evidence line, no second count)', said, ['composition-detail-rollout-headline'])
    # The line is mounted only when it holds something other than the headline alone; otherwise the rollout mounts the headline itself. Every phase, with and without its time.
    both = []
    for ph in ('', 'submitted', 'accepted', 'installing', 'converging', 'failed', 'ready'):
        for at in (stg(), stg(installing=TT), stg(installed=TT)):
            for sync, counts, ready in ((False, None, 1), (True, None, 1), (True, {'ready': 3, 'total': 3}, 3), (False, {'ready': 3, 'total': 3}, 3)):
                for params in ({}, {'ready': 1, 'total': 3}, {'ready': 3, 'total': 3}):
                    d = {'rollout': {'phase': ph, 'stages': at, 'syncFailed': sync, 'resources': counts, 'headlineParams': params}, 'total': 3 if counts else 0, 'healthyCount': ready if counts else 0, 'composition': {'readySince': TT}}
                    alone = mounted(d) == ['composition-detail-rollout-headline']
                    first = run(flex, d)[0]['resourceRefId']
                    if first != ('composition-detail-rollout-headline' if alone else 'composition-detail-rollout-line'):
                        both.append((ph, at, sync, counts, params, first))
    check('the rollout mounts the line exactly when the line is not the headline alone', both[:3], [])
    st = run(steps, conv)
    check('converging 12 of 14: no step writes a count (the third carries the share as a bar)', [('titleParams' in i) or ('12' in i['title']) or ('14' in i['title']) for i in st], [False] * 3)
    check('the head, ready with a resource that has no signal: the headline, the evidence line and the note', heads(ready10), ['rollout-headline', 'status-evidence', 'status-no-signal'])
    check('the head, ready and all healthy: the headline over the count line', heads({'rollout': {'phase': 'ready', 'resources': {'ready': 3, 'total': 3}}, 'total': 3, 'healthyCount': 3}), ['rollout-headline', 'status-evidence'])
    check('control: ready but the resources were not counted keeps the headline (the card must say something)', heads({'rollout': {'phase': 'ready', 'resources': None}}), ['rollout-headline'])
    check('control: converging keeps the headline and drops the evidence line (the count is said once, in the headline)', heads(dict(ready10, rollout={'phase': 'converging', 'resources': {'ready': 9, 'total': 10}})), ['rollout-headline', 'status-no-signal'])
    check('a failed last change (Ready but Synced failing): the header pill says it, so the card starts with what it adds (the evidence line), not a second "failed" line',
          heads(dict(ready10, rollout={'phase': 'ready', 'syncFailed': True, 'resources': {'ready': 9, 'total': 10}})), ['status-evidence', 'status-no-signal'])
    # THE SLOT: always the boxed card (the approved drawing has one status card in every state); a Ready composition that is simply fine has the quiet one (headline, evidence line, incidents).
    slot = program(docs, 'Flex', 'composition-detail-status-slot', 'items')
    sl = lambda d: [i['resourceRefId'].removeprefix('composition-detail-') for i in expand(d, run(slot, d))]  # noqa: E731
    fine = {'rollout': {'phase': 'ready', 'resources': {'ready': 3, 'total': 3}}, 'total': 3, 'healthyCount': 3}
    check('slot: Ready, counted, all healthy, none unjudged: the quiet card (its items are the headline, the evidence line and the incidents strip)', sl(fine), ['card-composition-detail-status-quiet'])
    check('control: a resource that is not healthy brings the card back', sl(dict(fine, healthyCount=2)), ['card-composition-detail-status'])
    check('control: a resource nothing can judge brings the card back (the page must not claim health it did not read)', sl(dict(fine, noReadinessCount=1)), ['card-composition-detail-status'])
    check('control: converging, failed, installing: the card', [sl(dict(fine, rollout={'phase': p, 'resources': {'ready': 3, 'total': 3}})) for p in ('converging', 'failed', 'installing')], [['card-composition-detail-status']] * 3)
    check('control: Ready but the last change failed: the card', sl(dict(fine, rollout={'phase': 'ready', 'syncFailed': True, 'resources': {'ready': 3, 'total': 3}})), ['card-composition-detail-status'])
    check('control: resources not counted (a remote composition, or total 0): the card', (sl(dict(fine, total=0, healthyCount=0)), sl({'rollout': {'phase': 'ready', 'resources': None}})), (['card-composition-detail-status'],) * 2)
    check('control: a failed read never claims health: the card', sl(dict(fine, readFailed='failed')), ['card-composition-detail-status'])
    stg = lambda d: 'rollout-stages' in ids(items, d)  # noqa: E731
    check('card: stages only while something is under way or failed (not for a Ready composition)',
          (stg(dict(base, rollout={'phase': 'ready'})), stg(dict(base, rollout={'phase': 'converging', 'stages': [{'state': 'done'}, {'state': 'current'}]})), stg(dict(base, rollout={'phase': 'failed'})), stg(dict(base, rollout={'phase': 'installing', 'stages': [{'state': 'current'}]}))), (False, True, True, True))
    check('stages that are all done say nothing: a Ready composition whose last change failed shows none (the pill and the message say it)', stg(dict(base, rollout={'phase': 'ready', 'syncFailed': True, 'stages': [{'state': 'done'}, {'state': 'done'}]})), False)
    check('the block, ready, every resource evaluated: no no-signal note', 'composition-detail-status-no-signal' in [i['resourceRefId'] for i in run(flex, dict(ready10, noReadinessCount=0, healthyCount=10))], False)
    check('the block, converging with counts: no evidence line (the headline says the count)', 'composition-detail-status-evidence' in [i['resourceRefId'] for i in run(flex, dict(ready10, rollout=dict(ready10['rollout'], phase='converging')))], False)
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
    check('headline: while converging it says how many are NOT ready, of how many, once; the one headline style (bold, no tone)', (hl('textKey', {'rollout': {'phase': 'converging', 'headlineKey': 'app.compositions.rollout.converging', 'headlineParams': {'ready': 1, 'total': 2}}}), hl('textParams', {'rollout': {'phase': 'converging', 'headlineKey': 'app.compositions.rollout.converging', 'headlineParams': {'ready': 1, 'total': 2}}}),
          next(d for d in docs if d['metadata']['name'] == 'composition-detail-rollout-headline')['spec']['widgetData'].get('strong')), ('app.compositions.rollout.converging-pending', {'pending': 1, 'total': 2}, True))
    # A composition whose resources are ALL healthy but has not yet reported Ready: the tag says Creating (the controller's word), and the count sentence must not say "0 of 4 aren't ready".
    conv = lambda ready, total: {'rollout': {'phase': 'converging', 'headlineKey': 'app.compositions.rollout.converging', 'headlineParams': {'ready': ready, 'total': total}, 'stages': [{'key': 'installed', 'at': '2026-12-23T09:00:00Z'}]}}  # noqa: E731
    check('headline: converging with nothing pending never asks for the pending count', hlk(conv(4, 4)), 'app.compositions.rollout.converging')
    check('headline: converging with some pending still says how many are not ready (control)', (hlk(conv(3, 4)), hlp(conv(3, 4))), ('app.compositions.rollout.converging-pending', {'pending': 1, 'total': 4}))
    ids_of = lambda d: [x['resourceRefId'] for x in run(line, d)]  # noqa: E731
    check('line: converging, all healthy, no Ready yet: no count sentence and no lone time', ids_of(conv(4, 4)), [])
    check('line: converging with one pending keeps the sentence and the time (control)', ids_of(conv(3, 4)), ['composition-detail-rollout-headline', 'composition-detail-rollout-time'])
    check('line: converging with the counts unknown keeps its sentence (control)', 'composition-detail-rollout-headline' in ids_of({'rollout': {'phase': 'converging', 'headlineParams': {}}}), True)
    # P2 is for a FAILED verdict only: while it is being created, one calm line, never the failure styling.
    ipb = dict(base, failure={'sentence': 'Wait: it clears.'}, detail={'status': {'conditions': [{'type': 'Ready', 'status': 'False', 'reason': 'Creating', 'message': 'Creating the composition parts.'}]}})
    check('card, in progress: no failure sentence and no Ready message (the Ready condition is False while it is created)', [i for i in ids(items, dict(ipb, rollout={'phase': 'converging'})) if i in ('failure', 'ready-failure')], [])
    check('card, failed: the sentence and the message', [i for i in ids(items, dict(ipb, rollout={'phase': 'failed'})) if i in ('failure', 'ready-failure')], ['ready-failure', 'failure'])
    full = [i for i in ids(items, dict(ipb, rollout={'phase': 'failed'}, failure={'sentence': 'Fix it.'})) if i in ('rollout', 'ready-failure', 'failure-label', 'failure', 'rollout-stages', 'creates')]
    check('card, failed, the order: what failed (the head), the platform\'s message, what you can do, the stages, then what the blueprint creates', full, ['rollout', 'rollout-stages', 'ready-failure', 'failure-label', 'failure', 'creates'])
    card = next(d for d in docs if d['kind'] == 'Card' and d['metadata']['name'] == 'card-composition-detail-status')
    check('card: no state badge of its own (the pill beside the name and the sentence say the state once)', ([k for k in card['spec']['widgetData'] if k.startswith('extra')], [t['forPath'] for t in card['spec']['widgetDataTemplate'] if t['forPath'].startswith('extra')]), ([], []))
    check('the failure paragraph is the sentence', run(program(docs, 'Paragraph', 'composition-detail-failure', 'text'), {'failure': {'sentence': 'Wait.'}}), 'Wait.')

    print(f'composition status card: {bad} failure(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
