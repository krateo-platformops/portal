#!/usr/bin/env python3
"""
test-platform-review — /reviews and its proposal and run pages, evaluated end to end.

WHAT IT GUARDS. The Platform Review pages are three RESTActions of jq (platform-reviews,
review-proposal, review-run) and ~40 widgets of jq over nightly-review's Proposal and ReviewRun CRs.
`helm template` evaluates none of it. The rules the pages must keep, each pinned below by what a
reader would see:
  - a superseded proposal is not a row: it is counted on the proposal that replaced it, following the
    chain to its end; a legacy proposal without spec.subject stands alone; rows are newest first, except while only proposals waiting for a decision are listed: those come oldest first;
  - confidence and observedCount never reach the list, and the detail page labels them as the model's;
  - "Kind not served" only for a yaml change whose kind discovery positively does not serve; markdown
    and diff read "Kind check n/a"; an unanswered discovery read renders nothing;
  - TargetResolved=False/NotFoundOrPrivate reads "Target unverified", never as a missing repository;
  - Refused (historical) is excluded from every list, and the superseded line says so;
  - THE DASHBOARD (mockup A4; decisions of 2026-11-13): the header (no subtitle), the toolbar (Kind,
    Target repo, New today and the 24h / 7d / 30d range on 18/24, the search on 6/24), the five
    figures, then the proposals card (2/3) beside the charts (1/3). Kind, Target repo and New today
    count the proposals in the picked state under every OTHER filter, and the search (title,
    subject, kind, target repo) narrows the whole page; a facet with one value is left out unless
    applied (Q2); no confidence anywhere, neither facet nor statistic (Q3). The state chips (Open
    by default = Proposed + Change request open, Proposed, Change request open, Merged, Rejected, Failed, All) count every
    proposal the filters match and pick what the cards (or, ?view=table, the Full list) show; each
    figure and card wears its phase's colour (the figures' map is the cards'), the last run its
    run colour; Merged and Rejected count the decisions in the range; the trend has one point per
    bucket and series (hourly for 24h, daily otherwise, ending now); the side cards are left out
    when empty; every route keeps every other param; Ask Agentiko keeps them and names the view;
  - a Failed run's Result is status.error; evidence[].query is never rendered;
  - "Run review now" POSTs the Job `kubectl create job --from=cronjob/nightly-review` creates: the
    CronJob's jobTemplate.spec verbatim, cronjob.kubernetes.io/instantiate: manual, the CronJob as
    controller owner, named <cronjob>-manual-<n>; no CronJob read, no button;
  - the change-request claim, as the form would POST it, satisfies builder-publish's values schema
    with builder review and repository.create false, and the action retires once the claim exists;
  - decisions: Reject PATCHes exactly {spec: {decision: {phase: Rejected, reason}}} and Open change
    request follows the claim with {spec: {decision: {phase: PrOpen, claim}}}; neither sends
    decidedBy/decidedAt; both bodies meet nightly-review 0.1.23's spec.decision schema and CEL rule
    (vendored in fixtures/); spec.decision is read before status except when status is Merged; the
    actions follow the effective phase (Proposed: Open change request and Reject; PrOpen: Reject;
    Rejected, Merged, Superseded: neither), and a claim with no decision offers "Record as change
    request open".

HOW. helm/portal is rendered (test-builder-install.py's render), and each RESTAction is resolved
over fixtures shaped like the the demo cluster objects (nightly-review 0.1.22) by a model of snowplow's
resolver: extras seed the dict; a stage's iterator runs over the whole dict and its path over each
element; a step filter sees {<stage>: response}; the first result is stored as-is and later
filter-produced arrays are spliced; a failed call appends its error string under the stage's
errorKey. Iterator stages are resolved in both item orders and must agree. Widget expressions are
then evaluated over the RA output with the route's extras merged underneath.

With --crds DIR (a frontend-crds chart), every Platform Review widget, as resolved for every
fixture, is validated against its CRD, closed the way the apiserver's strict validation closes it.

Uses the `jq` binary; JQ=gojq runs the same checks on it.
Usage: test-platform-review.py [--crds DIR]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds',), positionals=1)
import copy
import datetime
import importlib.util
import json
import re
import os
import sys
from urllib.parse import parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)
_spec = importlib.util.spec_from_file_location('counts', os.path.join(HERE, 'chart-counts.py'))
counts = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(counts)

NS = tbi.NS
RAS = ('platform-reviews', 'review-proposal', 'review-run', 'review-run-state', 'review-status-actions')


# ---------------------------------------------------------------------------------------------
# A model of snowplow's RESTAction resolution, with dependsOn iterators
# ---------------------------------------------------------------------------------------------

def expr(s):
    s = s.strip()
    return s[2:-1] if s.startswith('${') and s.endswith('}') else None


# Every path a resolve requested, as (RESTAction, step, path), in order.
DIALS = []


def by_path(response):
    """An iterator step's response keyed by the path it answers, or None when it answers any path."""
    if isinstance(response, dict) and response and all(k.startswith('/') for k in response):
        return response
    return None


def resolve(chart, name, responses, extras, reverse=False):
    """`responses` maps a step to its raw response, 'ERROR:<message>' for a failed call, or, for an
    iterator step, a dict of path -> response / 'ERROR:<message>'. A step with no entry is not served.
    An iterator (an input gate included) yields its elements, and none for a non-array, as snowplow's
    createRequestOptions does (resolvers/restactions/api/setup.go:43-62)."""
    ra = chart.get('RESTAction', name)
    data = copy.deepcopy(extras)
    for step in ra['spec']['api']:
        sname, key = step['name'], step.get('errorKey', 'error')
        if sname not in responses:
            continue
        if 'access' in step:
            # An access review as the caller has no path to dial: its answer is the response ({'allowed': True|False}, or 'ERROR:<message>').
            raw = responses[sname]
            if isinstance(raw, str) and raw.startswith('ERROR:'):
                data.setdefault(key, []).append(raw[6:])
            else:
                data[sname] = raw
            continue
        it = (step.get('dependsOn') or {}).get('iterator')
        if it:
            items = tbi.jq(it, data)
            items = items if isinstance(items, list) else []
            if reverse:
                items = list(reversed(items))
            for item in items:
                path = tbi.jq(expr(step['path']), item)
                DIALS.append((name, sname, path))
                keyed = by_path(responses[sname])
                raw = (keyed.get(path, 'ERROR:the server could not find the requested resource')
                       if keyed is not None else responses[sname])
                if isinstance(raw, str) and raw.startswith('ERROR:'):
                    data.setdefault(key, []).append(raw[6:])
                    continue
                out = tbi.jq(step['filter'], {sname: raw}) if step.get('filter') else raw
                if sname in data and isinstance(out, list):
                    data[sname] = (data[sname] if isinstance(data[sname], list) else [data[sname]]) + out
                elif sname not in data:
                    data[sname] = out
            continue
        raw = responses[sname]
        DIALS.append((name, sname, tbi.jq(expr(step['path']), data) if expr(step['path']) else step['path']))
        if isinstance(raw, str) and raw.startswith('ERROR:'):
            if not step.get('continueOnError'):
                raise RuntimeError(f'{name}: step {sname} failed and does not continue on error')
            data.setdefault(key, []).append(raw[6:])
            continue
        data[sname] = tbi.jq(step['filter'], {sname: raw}) if step.get('filter') else raw
    return tbi.jq(ra['spec']['filter'], data)


def resolved(chart, name, responses, extras):
    a = resolve(chart, name, responses, extras)
    b = resolve(chart, name, responses, extras, reverse=True)
    if a != b:
        raise AssertionError(f'{name} resolves differently with its iterator items reversed')
    return a


def review_widgets(chart):
    """Every widget CR on the Platform Review pages."""
    out = []
    for d in chart.docs:
        if d.get('apiVersion', '').startswith('widgets.templates.krateo.io/'):
            n = d['metadata']['name']
            if n.startswith(('review', 'reviews-', 'page-review')) or n == 'platform-proposals':
                out.append(d)
    return out


def resolve_widgets(chart, ra_name, output, extras, label):
    """Resolve and record (for --crds) every review widget reading `ra_name`; static ones too."""
    got = {}
    for d in review_widgets(chart):
        ref = (d['spec'].get('apiRef') or {}).get('name')
        if ref not in (ra_name, None):
            continue
        doc = tbi.resolved_widget(chart, d['kind'], d['metadata']['name'], output if ref else {}, extras,
                                  f'{label}: {d["kind"]} {d["metadata"]["name"]}')
        got[d['metadata']['name']] = doc['spec'].get('widgetData', {})
    return got


# ---------------------------------------------------------------------------------------------
# Fixtures, shaped like the demo cluster (nightly-review 0.1.22)
# ---------------------------------------------------------------------------------------------

PROM = ('apiVersion: monitoring.coreos.com/v1\nkind: PrometheusRule\nmetadata:\n  name: snowplow-sar\n'
        'spec:\n  groups: []\n')
FORM = 'apiVersion: widgets.templates.krateo.io/v1beta1\nkind: Form\nmetadata:\n  name: x\n'


def proposal(name, created, title, kind='Alert', fmt='yaml', content=PROM, subject=None, phase='Proposed',
             superseded_by=None, target_reason=None, run='rr-20260929-1328', repo='krateo-platformops/snowplow',
             **status):
    spec = {'kind': kind, 'title': title, 'rationale': f'why {name}', 'confidence': 'high',
            'fingerprint': name[2:], 'producedBy': {'runRef': run, 'agent': 'krateo-autopilot'},
            'target': {'repo': repo, 'path': f'deploy/{name}.yaml'},
            'change': {'format': fmt, 'content': content},
            'evidence': [{'source': 'clickhouse', 'summary': '15302 ERROR logs', 'observedCount': 15302,
                          'query': 'SELECT invented FROM nowhere'},
                         {'source': 'clickhouse', 'summary': 'more', 'observedCount': 12},
                         {'source': 'kubernetes', 'summary': 'events'}]}
    if subject:
        spec['subject'] = subject
    st = {'phase': phase, **status}
    if superseded_by:
        st['supersededBy'] = superseded_by
    if target_reason:
        ok = target_reason == 'RepoFound'
        st['conditions'] = [{'type': 'TargetResolved', 'status': 'True' if ok else (
            'Unknown' if target_reason.startswith('Check') else 'False'), 'reason': target_reason,
            'message': f'No public repository {repo}. It does not exist, or it is private.'}]
    return {'apiVersion': 'review.krateo.io/v1alpha1', 'kind': 'Proposal',
            'metadata': {'name': name, 'namespace': NS, 'creationTimestamp': created}, 'spec': spec, 'status': st}


def run(name, phase, started, finished, **status):
    st = {'phase': phase, 'startedAt': started, 'finishedAt': finished, **status}
    return {'apiVersion': 'review.krateo.io/v1alpha1', 'kind': 'ReviewRun',
            'metadata': {'name': name, 'namespace': NS, 'creationTimestamp': started[:19] + 'Z'},
            'spec': {'window': {'from': '2026-09-28T13:28:41Z', 'to': '2026-09-29T13:28:41Z'},
                     'sources': ['clickhouse', 'kagent-sessions', 'kubernetes']},
            'status': st}


PROPOSALS = [
    # one finding, three nights: a -> b -> c (c open)
    proposal('p-aaaa000000000001', '2026-09-27T02:00:50Z', 'SAR alert v1', subject='snowplow/sar-unauthorized',
             phase='Superseded', superseded_by='p-bbbb000000000002'),
    proposal('p-bbbb000000000002', '2026-09-28T02:00:50Z', 'SAR alert v2', subject='snowplow/sar-unauthorized',
             phase='Superseded', superseded_by='p-cccc000000000003'),
    proposal('p-cccc000000000003', '2026-09-29T02:00:50Z', 'SAR alert v3', subject='snowplow/sar-unauthorized'),
    # legacy (no subject), newest
    proposal('p-dddd000000000004', '2026-09-29T13:29:42Z', 'Legacy widget fix', kind='Widget', content=FORM),
    # markdown, target unverified
    proposal('p-eeee000000000005', '2026-09-29T19:34:58Z', 'Doc for chart-inspector', kind='Documentation',
             fmt='markdown', content='# Troubleshooting\n\n```sh\nkubectl get x\n```\n',
             subject='installer-chart-inspector/unable-to-template-chart', target_reason='NotFoundOrPrivate',
             run='rr-20260929-1933', repo='krateo-platformops/installer-chart-inspector'),
    # target check unanswered: renders nothing
    proposal('p-ffff000000000006', '2026-09-29T19:34:57Z', 'Policy', kind='Policy',
             content='apiVersion: policies.krateo.io/v1alpha1\nkind: AgentLifecyclePolicy\n',
             subject='tk-swarm-ro/idle', target_reason='CheckFailed', run='rr-20260929-1933'),
    # historical Refused
    proposal('p-9999000000000009', '2026-09-28T08:51:52Z', 'Refused alert', phase='Refused', run='rr-20260928-0849'),
]

SQL = "SELECT ServiceName, count() AS n\nFROM otel_logs\nWHERE Timestamp BETWEEN '2026-09-28 19:33:39' AND '2026-09-29 19:33:39'"
RUNS = [
    run('rr-20260929-1933', 'Completed', '2026-09-29T19:33:39.449183+00:00', '2026-09-29T19:34:58.187783+00:00',
        expiresAt='2026-10-29T19:34:58.187790+00:00', summary='The platform had three failure clusters.',
        proposals={'created': 2, 'superseded': 0, 'deduplicated': 0,
                   'refs': ['p-eeee000000000005', 'p-ffff000000000006']},
        model={'inputTokens': 7535, 'outputTokens': 8433, 'totalTokens': 15968},
        steps=[{'name': 'gather', 'phase': 'Succeeded', 'message': 'answered: clickhouse, kagent-sessions, kubernetes',
                'startedAt': '2026-09-29T19:33:39.5+00:00', 'finishedAt': '2026-09-29T19:34:09.8+00:00'},
               {'name': 'ask', 'phase': 'Succeeded'},
               {'name': 'publish', 'phase': 'Skipped', 'message': 'dryRun: pull requests are opened from the portal, per proposal'}],
        evidence={'clickhouse': {'ok': True, 'queried': 1, 'returned': 56, 'queries': {'logVolumeByService': SQL}},
                  'kagent-sessions': {'ok': True, 'queried': 1, 'returned': 15, 'agentsDeployed': 16,
                                      'agentsActiveInWindow': 4, 'agentsIdle7d': 5, 'agentsNeverUsed': 1,
                                      'scope': 'all-users metadata (SELECT on session only; cannot read event/task)'},
                  'kubernetes': {'ok': True, 'queried': 1, 'returned': 25}}),
    run('rr-20260928-0849', 'PartiallyCompleted', '2026-09-28T08:49:19.403648+00:00', '2026-09-28T08:51:53.104318+00:00',
        expiresAt='2026-10-28T08:51:53.104346+00:00', proposals={'created': 0, 'refused': 2},
        conditions=[{'type': 'ValidationNotes', 'status': 'True', 'reason': 'Notes',
                     'message': "REFUSED proposal[0] (Alert): not in the allowlist | REFUSED proposal[1] (Alert): not in the allowlist"}],
        evidence={'clickhouse': {'ok': False, 'queried': 2, 'returned': 45,
                                 'error': 'errorPatternsByService: Read timed out. (read timeout=120); '},
                  'kagent-sessions': {'ok': True, 'empty': True, 'queried': 1, 'returned': 0,
                                      'note': 'kagent returned an empty session list'},
                  'kubernetes': {'ok': True, 'queried': 1, 'returned': 24}}),
    run('rr-20260926-0200', 'Failed', '2026-09-26T02:00:09.825572+00:00', '2026-09-26T02:42:58.712161+00:00',
        error="ConnectionError: HTTPConnectionPool(host='autopilot.krateo-system.svc', port=8080): Read timed out."),
]

APIS = {'groups': [{'name': 'widgets.templates.krateo.io',
                    'versions': [{'groupVersion': 'widgets.templates.krateo.io/v1beta1'}]},
                   {'name': 'review.krateo.io', 'versions': [{'groupVersion': 'review.krateo.io/v1alpha1'}]}]}
KINDS = {'/apis/widgets.templates.krateo.io/v1beta1': {
    'kind': 'APIResourceList', 'groupVersion': 'widgets.templates.krateo.io/v1beta1',
    'resources': [{'name': 'forms', 'kind': 'Form'}, {'name': 'forms/status', 'kind': 'Form'},
                  {'name': 'tables', 'kind': 'Table'}]}}
BP = {'status': {'apiVersion': 'composition.krateo.io/v1-8-53', 'resource': 'builderpublishes'}}


def list_responses(**over):
    r = {'proposals': {'items': PROPOSALS}, 'runs': {'items': RUNS}, 'apis': APIS, 'kinds': KINDS,
         'served': {'kind': 'APIResourceList', 'groupVersion': 'review.krateo.io/v1alpha1', 'resources': []}}
    r.update(over)
    return r


def detail_responses(name, **over):
    p = [x for x in PROPOSALS if x['metadata']['name'] == name]
    r = {'proposal': p[0] if p else 'ERROR:proposals.review.krateo.io "%s" not found' % name,
         'all': {'items': PROPOSALS}, 'apis': APIS, 'kinds': KINDS, 'bp': BP,
         'claim': 'ERROR:builderpublishes.composition.krateo.io "x" not found', 'prs': {'items': []}}
    r.update(over)
    return r


def null_params(o, path=''):
    """Every `*Params` dict (a message's values) that holds a null, as a path. The widget schema refuses a null where it expects a value, so the page would not render."""
    out = []
    if isinstance(o, dict):
        for k, v in o.items():
            if k.endswith('Params') and isinstance(v, dict):
                out += [f'{path}/{k}/{n}' for n, x in v.items() if x is None]
            out += null_params(v, f'{path}/{k}')
    elif isinstance(o, list):
        for i, v in enumerate(o):
            out += null_params(v, f'{path}/{i}')
    return out


def expect(f, what, got, want):
    if got != want:
        f.append(f'{what}: got {got!r}, want {want!r}')


def apply_overrides(payload, overrides, values):
    """The frontend's buildPayload step 3-4: each `${ … }` evaluated over {json: values}, then set."""
    body = copy.deepcopy(payload)
    for o in overrides or []:
        v = tbi.jq(expr(o['value']), {'json': values})
        keys = [int(k) if k.isdigit() else k for k in o['name'].replace('[', '.').replace(']', '').split('.')]
        tgt = body
        for k in keys[:-1]:
            tgt = tgt[k] if isinstance(tgt, list) else tgt.setdefault(k, {})
        tgt[keys[-1]] = v
    return body


def ref_template(chart, kind, name, ref_id, output):
    doc = chart.get(kind, name)
    t = [x['template'] for x in doc['spec']['resourcesRefsTemplate'] if x['template']['id'] == ref_id][0]
    return {k: (tbi.jq(expr(v), output) if isinstance(v, str) and expr(v) is not None else v) for k, v in t.items()}


def cells(row):
    return {c['valueKey']: c for c in row}


# ---------------------------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------------------------

def check_list_groups_by_finding_oldest_first_while_waiting(chart):
    f = []
    out = resolved(chart, 'platform-reviews', list_responses(), {})
    names = [r['name'] for r in out['rows']]
    expect(f, 'open rows, oldest group first (what has waited longest comes first), superseded collapsed, Refused excluded', names,
           ['p-cccc000000000003', 'p-dddd000000000004', 'p-ffff000000000006', 'p-eeee000000000005'])
    c = [r for r in out['rows'] if r['name'] == 'p-cccc000000000003'][0]
    expect(f, 'the chain a -> b -> c is counted on c', c['superseded'], '2 earlier')
    d = [r for r in out['rows'] if r['name'] == 'p-dddd000000000004'][0]
    expect(f, 'a legacy proposal has no subject', d['subject'], '—')
    for r in out['rows']:
        for k in ('confidence', 'observed', 'observedCount', 'priority'):
            expect(f, f'{r["name"]} carries no {k}', k in r, False)
    expect(f, 'Refused counted for the superseded line', out['refused'], 1)
    expect(f, 'evidence sources summarised', c['sources'], 'clickhouse ×2 · kubernetes')
    w = resolve_widgets(chart, 'platform-reviews', out, {}, 'list')
    ds = w['platform-proposals']['dataSource']
    expect(f, 'table rows', len(ds), 4)
    expect(f, 'rows navigate by name', w['platform-proposals']['rowNavigateTo'], '/reviews/proposals/{name}')
    expect(f, 'every row carries its name cell', all(cells(r)['name']['stringValue'] for r in ds), True)
    # The Status tag, the Kind tag and the Superseded count are named by key: a state, a kind, and "{count} earlier" with its count.
    expect(f, 'a row\'s Status is named by the state key, its Kind by the kind key',
           [(cells(r)['phase']['stringValue'], cells(r)['phase']['stringValueKey'], cells(r)['kind']['stringValueKey']) for r in ds][:1],
           [(cells(ds[0])['phase']['stringValue'], 'app.reviews.proposal-state.' + {'Proposed': 'waiting', 'PrOpen': 'change-open', 'Merged': 'merged', 'Rejected': 'rejected', 'Failed': 'failed'}[out['rows'][0]['phase']],
             cells(ds[0])['kind']['stringValueKey'])])
    expect(f, 'a truncated Proposal title carries the full text as a tooltip (keyboard reachable)',
           all(cells(r)['title']['tooltip'] == cells(r)['title']['stringValue'] for r in ds), True)
    # Five columns, so the table fits the list card beside the side panels; the rest is on the cards and the proposal's page.
    expect(f, 'the full table has the five columns that fit its card', [c['valueKey'] for c in w['platform-proposals']['columns']],
           ['title', 'kind', 'checks', 'phase', 'created'])
    expect(f, 'header counter', w['reviews-page-header']['counter'], 4)
    expect(f, 'the superseded line is one keyed message with both counts as plural values', (w['reviews-superseded']['textKey'], w['reviews-superseded']['textParams']),
           ('app.reviews.superseded.line', {'superseded': 2, 'inView': 'no', 'refused': 1, 'both': 'yes'}))
    expect(f, 'page items (no banner on a Completed latest run)',
           [i['resourceRefId'] for i in w['page-reviews']['items']],
           ['reviews-page-header', 'reviews-status', 'reviews-toolbar', 'reviews-stats', 'reviews-main'])
    expect(f, 'the superseded line sits under the cards', [i['resourceRefId'] for i in w['reviews-list-card']['items']],
           ['reviews-state-chips', 'reviews-cards', 'reviews-superseded'])
    return f


def check_kind_and_target_checks(chart):
    f = []
    pills = lambda out: {r['name']: [p['type'] for p in json.loads(r['checks'])] for r in out['rows']}
    got = pills(resolved(chart, 'platform-reviews', list_responses(), {}))
    expect(f, 'PrometheusRule: its group-version is not served', got['p-cccc000000000003'], ['Kind not served'])
    expect(f, 'Form in a served group-version: no pill', got['p-dddd000000000004'], [])
    expect(f, 'markdown: neutral n/a and Target unverified', got['p-eeee000000000005'], ['Kind check n/a', 'Target unverified'])
    expect(f, 'TargetResolved Unknown/CheckFailed renders nothing', got['p-ffff000000000006'], ['Kind not served'])
    got = pills(resolved(chart, 'platform-reviews', list_responses(apis='ERROR:connection refused'), {}))
    expect(f, 'discovery unreachable: no kind claim for yaml', got['p-cccc000000000003'], [])
    got = pills(resolved(chart, 'platform-reviews', list_responses(kinds={}), {}))
    expect(f, 'group-version served but its list errored: no claim', got['p-dddd000000000004'], [])
    out = resolved(chart, 'platform-reviews', list_responses(), {})
    for r in out['rows']:
        expect(f, f'{r["name"]}: no "missing" wording', 'issing' in r['checks'], False)
    return f


def check_recent_runs(chart):
    f = []
    out = resolved(chart, 'platform-reviews', list_responses(), {})
    rows = {r['name']: r for r in out['recentRuns']}
    expect(f, 'runs newest first', [r['name'] for r in out['recentRuns']],
           ['rr-20260929-1933', 'rr-20260928-0849', 'rr-20260926-0200'])
    expect(f, 'a Failed run shows status.error', rows['rr-20260926-0200']['result'], RUNS[2]['status']['error'])
    expect(f, 'a Completed run shows its count', rows['rr-20260929-1933']['result'], '2 proposed')
    expect(f, 'took', rows['rr-20260929-1933']['took'], '1 min 19 s')
    expect(f, 'sources not read', rows['rr-20260928-0849']['notRead'],
           'clickhouse: errorPatternsByService: Read timed out. (read timeout=120) · kagent-sessions: kagent returned an empty session list')
    expect(f, 'no ValidationNotes on the list', any('otes' in k for k in out['recentRuns'][0]), False)
    expect(f, 'a row\'s caption: what it wrote first (it was the part cut off), then when; the duration is on the run\'s page', rows['rr-20260929-1933']['caption'],
           '2 proposed · 2026-09-29 19:33 UTC')
    cp = rows['rr-20260929-1933']
    expect(f, 'the caption is a keyed message with each count a plural value, and the phase is keyed',
           (cp['captionKey'], cp['captionParams']['state'], cp['captionParams']['created'], cp['captionParams']['when'], cp['phaseKey']),
           ('app.reviews.runs.summary', 'done', 2, '{moment:2026-09-29T19:33:39Z}', 'app.reviews.run-phase.completed'))
    w = resolve_widgets(chart, 'platform-reviews', out, {}, 'recent-runs')
    tpl = w['reviews-runs']['itemTemplate']
    expect(f, 'a row opens its run', tpl['navigateTo'], '/reviews/runs/{name}')
    expect(f, 'a row wears its run colour (rv_run_color)', {r['phase']: tpl['color']['map'][r['phase']] for r in out['recentRuns']},
           {r['phase']: r['phaseColor'] for r in out['recentRuns']})
    expect(f, 'the card is drawn', 'reviews-runs-card' in items(w, 'reviews-side'), True)
    many = [run(f'rr-2026092{i}-0200', 'Completed', f'2026-09-2{i}T02:00:00+00:00', f'2026-09-2{i}T02:01:00+00:00') for i in range(9)]
    expect(f, 'the six newest', len(resolved(chart, 'platform-reviews', list_responses(runs={'items': many}), {})['recentRuns']), 6)
    out = resolved(chart, 'platform-reviews', list_responses(runs={'items': []}), {})
    expect(f, 'no run: no card', 'reviews-runs-card' in items(resolve_widgets(chart, 'platform-reviews', out, {}, 'no-runs'), 'reviews-side'), False)
    out = resolved(chart, 'platform-reviews', list_responses(runs='ERROR:dial tcp: i/o timeout'), {})
    w = resolve_widgets(chart, 'platform-reviews', out, {}, 'runs-unread')
    expect(f, 'runs unread: no Recent runs card (the notice above says so once), and no "Runs failed" series that would read 0',
           ('reviews-runs-card' in items(w, 'reviews-side'), 'Runs failed' in {x['series'] for x in out['trend']}), (False, False))
    legend = lambda wd: [x['value'] for x in wd['reviews-trend']['legendLabels']]  # noqa: E731
    expect(f, 'runs unread: the legend does not name the series that has no bar', legend(w), ['Proposed', 'Decided'])
    out_ok = resolved(chart, 'platform-reviews', list_responses(), {})
    expect(f, 'CONTROL runs read: the card and the "Runs failed" series are there',
           ('reviews-runs-card' in items(resolve_widgets(chart, 'platform-reviews', out_ok, {}, 'runs-read'), 'reviews-side'), 'Runs failed' in {x['series'] for x in out_ok['trend']}), (True, True))
    expect(f, 'CONTROL runs read: the legend names all three series', legend(resolve_widgets(chart, 'platform-reviews', out_ok, {}, 'runs-read-legend')), ['Proposed', 'Decided', 'Runs failed'])
    return f


def check_figures_are_smaller_so_a_word_fits(chart):
    """The last run's figure is a WORD (Completata, and in Italian Completata in parte), not a number: at the tile's full size it ran past the tile's border at 1240.
    The tiles are one Listy, and a figure's size is the strip's (tileSize), so the strip draws a smaller figure; the word is the tile's value, as drawn."""
    f = []
    out = resolved(chart, 'platform-reviews', list_responses(), {})
    w = resolve_widgets(chart, 'platform-reviews', out, {}, 'stats')['reviews-stats']
    expect(f, 'the strip draws a smaller figure', w['itemTemplate'].get('tileSize'), 'compact')
    expect(f, 'the last run is still a word, by key', (w['dataSource'][-1]['value'], w['dataSource'][-1]['valueKey']), ('Completed', 'app.reviews.run-phase.completed'))
    return f


def check_banner_and_empty_states(chart):
    f = []
    out = resolved(chart, 'platform-reviews', list_responses(
        proposals='ERROR:the server could not find the requested resource (404)', runs='ERROR:404 not found',
        apis=APIS), {})
    expect(f, 'not installed', out['banner']['title'], 'The nightly review is not installed on this cluster')
    w = resolve_widgets(chart, 'platform-reviews', out, {}, 'not-installed')
    expect(f, 'not installed: no filter bar, no overview', [i['resourceRefId'] for i in w['page-reviews']['items']],
           ['reviews-page-header-plain', 'reviews-status'])
    rs = resolved(chart, 'review-run-state', list_responses(
        proposals='ERROR:the server could not find the requested resource (404)', runs='ERROR:404 not found', apis=APIS), {})
    expect(f, 'review-run-state: not installed says the same', (rs['installed'], rs['banner']['title']), (False, 'The nightly review is not installed on this cluster'))
    wst = resolve_widgets(chart, 'review-run-state', rs, {}, 'status-not-installed')
    expect(f, 'the status container holds the banner and the actions', [i['resourceRefId'] for i in wst['reviews-status']['items']], ['reviews-banner', 'reviews-status-actions'])
    sa_resp = dict(proposals='ERROR:the server could not find the requested resource (404)', runs='ERROR:404 not found', apis=APIS)
    sa = resolved(chart, 'review-status-actions', list_responses(docs={'data': {'platformReviewUrl': 'https://docs.example.test/review'}}, **sa_resp), {})
    wsa = resolve_widgets(chart, 'review-status-actions', sa, {}, 'status-actions')
    expect(f, 'not installed: copy a request for the admin, and the docs link when there is an https one',
           ([i['resourceRefId'] for i in wsa['reviews-status-actions']['items']], wsa['reviews-copy-request']['actions']['copy'][0]['text'].startswith('Please install the nightly review'),
            wsa['reviews-docs-link']['actions']['navigate'][0]['path']),
           (['reviews-copy-request', 'reviews-docs-link'], True, 'https://docs.example.test/review'))
    expect(f, 'the docs link is the canvas\'s "How to install it"', (wsa['reviews-docs-link']['label'], wsa['reviews-docs-link']['labelKey']), ('How to install it', 'app.reviews.docs-link.install'))
    sa2 = resolved(chart, 'review-status-actions', list_responses(docs={'data': {'platformReviewUrl': 'javascript:alert(1)'}}, **sa_resp), {})
    expect(f, 'a docs value that is not https is never a link', (sa2['docsUrl'], [i['resourceRefId'] for i in resolve_widgets(chart, 'review-status-actions', sa2, {}, 'status-actions-2')['reviews-status-actions']['items']]), ('', ['reviews-copy-request']))
    sa3 = resolved(chart, 'review-status-actions', list_responses(docs='ERROR:404 not found', **sa_resp), {})
    expect(f, 'no docs ConfigMap: no link, the copy stays', sa3['docsUrl'], '')
    sa4 = resolved(chart, 'review-status-actions', list_responses(proposals='ERROR:proposals.review.krateo.io is forbidden: User "u" cannot list (403)'), {})
    expect(f, 'refused: the request asks for read access', (sa4['kind'], 'read access' in sa4['adminRequest']), ('denied', True))
    rs_ok = resolved(chart, 'review-run-state', list_responses(runs={'items': [RUNS[0]]}), {})
    expect(f, 'a completed latest run: nothing to say, the container is empty', (rs_ok['banner'], resolve_widgets(chart, 'review-run-state', rs_ok, {}, 'status-ok')['reviews-status']['items']), (None, []))
    out = resolved(chart, 'platform-reviews', list_responses(
        proposals='ERROR:proposals.review.krateo.io is forbidden: User "u" cannot list (403)'), {})
    expect(f, 'denied is content', out['banner']['title'], 'Your role cannot read review proposals')
    # WHAT THE SENTENCE MAY CLAIM. Snowplow answers 403 to a caller without a rule for a kind whether the kind is served or not, so a refusal alone says neither "not
    # installed" nor "your role cannot": the discovery read of the group (the `served` step) is what tells. Three states, each with the 403 the person really gets.
    forbidden = 'ERROR:forbidden: user not authorized to list proposals.review.krateo.io (403)'
    absent = 'ERROR:the server could not find the requested resource'
    for ra in ('platform-reviews', 'review-run-state'):
        o1 = resolved(chart, ra, list_responses(proposals=forbidden, runs=forbidden, served=absent), {})
        expect(f, ra + ': refused, and the group is not served: not installed (known from discovery)', (o1['installed'], o1['denied'], o1['banner']['kind']), (False, False, 'notinstalled'))
        o2 = resolved(chart, ra, list_responses(proposals=forbidden, runs=forbidden), {})
        expect(f, ra + ': refused, and the group is served: the person has no right (known)', (o2['installed'], o2['denied'], o2['banner']['kind']), (True, True, 'denied'))
        o3 = resolved(chart, ra, list_responses(proposals=forbidden, runs=forbidden, served='ERROR:dial tcp: i/o timeout'), {})
        expect(f, ra + ': refused, discovery unanswered: neither is known, so it says it cannot be read, and names no role',
               (o3['installed'], o3['denied'], o3['banner']['kind'], 'role' in o3['banner']['title'].lower() + o3['banner']['description'].lower()), (True, False, 'unread', False))
        o4 = resolved(chart, ra, list_responses(proposals=forbidden, runs=forbidden, served={'kind': 'Status', 'code': 403}), {})
        expect(f, ra + ': refused, discovery answered something that is not the group: not read as served', o4['banner']['kind'], 'unread')
    w3 = resolve_widgets(chart, 'review-run-state', resolved(chart, 'review-run-state', list_responses(proposals=forbidden, runs=forbidden, served='ERROR:dial tcp: i/o timeout'), {}), {}, 'unread')
    expect(f, 'unread: its own catalog keys, not the runs one', (w3['reviews-banner']['titleKey'], w3['reviews-banner']['descriptionKey']),
           ('app.reviews.banner-proposals-unread.title', 'app.reviews.banner-proposals-unread.body'))
    sa5 = resolved(chart, 'review-status-actions', list_responses(proposals=forbidden, served=absent), {})
    sa6 = resolved(chart, 'review-status-actions', list_responses(proposals=forbidden, served='ERROR:dial tcp: i/o timeout'), {})
    expect(f, 'status actions: not installed asks for an install; unread offers no request', (sa5['kind'], sa6['kind']), ('notinstalled', ''))
    out = resolved(chart, 'platform-reviews', list_responses(runs={'items': []}), {})
    expect(f, 'no run yet', out['banner']['title'], 'No review has run yet')
    out = resolved(chart, 'platform-reviews', list_responses(runs={'items': [RUNS[2]]}), {})
    expect(f, 'latest failed', (out['banner']['type'], out['banner']['title']), ('error', 'The last review failed: rr-20260926-0200'))
    out = resolved(chart, 'platform-reviews', list_responses(runs={'items': [RUNS[2]]}), {'state': 'merged'})
    w = resolve_widgets(chart, 'platform-reviews', out, {'state': 'merged'}, 'failed-latest')
    expect(f, 'nothing merged: said in place of the cards', (items(w, 'reviews-list-card')[:2], w['reviews-empty']['text']),
           (['reviews-state-chips', 'reviews-empty'], 'No proposal merged in the last 7 days.'))
    out = resolved(chart, 'platform-reviews', list_responses(runs={'items': [RUNS[2]]}), {'state': 'rejected', 'range': '24h'})
    w = resolve_widgets(chart, 'platform-reviews', out, {'state': 'rejected', 'range': '24h'}, 'none-rejected')
    expect(f, 'nothing rejected: the range said', w['reviews-empty']['text'], 'No proposal rejected in the last 24 hours.')
    decided = PROPOSALS + [proposal('p-1111000000000010', '2026-09-29T20:00:00Z', 'Merged one', phase='Merged',
                                    decidedBy='admin', decidedAt=RECENT,
                                    pullRequest={'url': 'https://github.com/o/r/pull/7', 'number': 7, 'state': 'merged'})]
    out = resolved(chart, 'platform-reviews', list_responses(proposals={'items': decided}), {'state': 'merged'})
    w = resolve_widgets(chart, 'platform-reviews', out, {'state': 'merged'}, 'decided')
    expect(f, 'the Merged chip: the merged proposal, its pull request the outcome', [(r['name'], r['outcome']) for r in out['rows']],
           [('p-1111000000000010', 'https://github.com/o/r/pull/7')])
    expect(f, 'a decided card opens the proposal', [(c['phaseLabel'], c['cta']) for c in w['reviews-cards']['dataSource']],
           [('Merged', 'Open proposal')])
    # A proposals read that failed for any other reason: the page is drawn, and says so, never 0.
    out = resolved(chart, 'platform-reviews', list_responses(proposals='ERROR:dial tcp: i/o timeout'), {})
    w = resolve_widgets(chart, 'platform-reviews', out, {}, 'proposals-unread')
    expect(f, 'proposals unread: the figures are "—", in orange',
           [(t['value'], t['detail'], t['tone']) for t in w['reviews-stats']['dataSource'][:4]], [('', 'could not be read', 'unread')] * 4)
    expect(f, 'proposals unread: those figures orange and highlighted',
           [(t['color'], t['highlight']) for t in w['reviews-stats']['dataSource'][:4]], [('orange', True)] * 4)
    expect(f, 'proposals unread: no proposal figure is a link', {t['route'] for t in w['reviews-stats']['dataSource'][:4]}, {''})
    expect(f, 'proposals unread: the card says why', (items(w, 'reviews-list-card'), w['reviews-empty']['text'], w['reviews-empty']['type']),
           (['reviews-state-chips', 'reviews-empty'], 'The proposals could not be read (the read timed out), so nothing on this page counts them.', 'warning'))
    expect(f, 'proposals unread: no chart data', (w['reviews-trend']['data'], items(w, 'reviews-side')),
           ([], ['reviews-trend-card', 'reviews-runs-card']))
    return f


# The nightly-review CronJob as the demo cluster serves it (nightly-review 0.1.29), env cut to a few entries.
CRONJOB = {
    'apiVersion': 'batch/v1', 'kind': 'CronJob',
    'metadata': {'name': 'nightly-review', 'namespace': NS, 'uid': '25fc3c34-e6c4-4c14-8111-5e78b79e1c28',
                 'labels': {'app.kubernetes.io/managed-by': 'Helm'}},
    'spec': {'schedule': '0 2 * * *', 'successfulJobsHistoryLimit': 3, 'failedJobsHistoryLimit': 3,
             'jobTemplate': {'metadata': {}, 'spec': {
                 'activeDeadlineSeconds': 3600, 'backoffLimit': 0,
                 'template': {'metadata': {}, 'spec': {
                     'restartPolicy': 'Never', 'serviceAccountName': 'nightly-review',
                     'containers': [{'name': 'review', 'image': 'ghcr.io/krateo-platformops/nightly-review:0.1.29',
                                     'env': [{'name': 'WINDOW_HOURS', 'value': '24'},
                                             {'name': 'TARGET_CHECK_TOKEN', 'valueFrom': {'secretKeyRef': {
                                                 'key': 'token', 'name': 'gh-token', 'optional': True}}}]}]}}}}},
    'status': {'lastScheduleTime': '2026-10-05T02:00:00Z'},
}


def check_run_review_now(chart):
    f = []
    out = resolved(chart, 'platform-reviews', list_responses(cronjob=CRONJOB), {})
    w = resolve_widgets(chart, 'platform-reviews', out, {}, 'run-now')
    # "Ask Agentiko →" sits immediately left of the primary it does not take (P6).
    expect(f, 'header actions', [i['resourceRefId'] for i in w['reviews-header-actions']['items']],
           ['reviews-ask-agentiko', 'reviews-run-now'])
    expect(f, 'the last run is the last figure', w['reviews-stats']['dataSource'][-1],
           {'title': 'Last run (all kinds)', 'titleKey': 'app.reviews.stats.last-run', 'value': 'Completed', 'valueKey': 'app.reviews.run-phase.completed', 'detail': 'rr-20260929-1933 · 2026-09-29 19:33 UTC', 'detailKey': 'app.reviews.stats.last-run-detail', 'detailParams': {'name': 'rr-20260929-1933', 'when': '{moment:2026-09-29T19:33:39Z}'}, 'tone': 'Completed', 'route': '/reviews/runs/rr-20260929-1933',
            'color': '', 'highlight': False})
    rs_out = resolved(chart, 'review-run-state', list_responses(cronjob=CRONJOB), {})
    ws = resolve_widgets(chart, 'review-run-state', rs_out, {}, 'run-now-state')
    act = ws['reviews-run-now']['actions']['rest'][0]
    body = act['payload']
    expect(f, 'a batch/v1 Job', (body['apiVersion'], body['kind']), ('batch/v1', 'Job'))
    expect(f, 'spec is the jobTemplate spec, verbatim', body['spec'], CRONJOB['spec']['jobTemplate']['spec'])
    expect(f, 'instantiate annotation', body['metadata']['annotations'], {'cronjob.kubernetes.io/instantiate': 'manual'})
    expect(f, 'controller owner is the CronJob', body['metadata']['ownerReferences'],
           [{'apiVersion': 'batch/v1', 'kind': 'CronJob', 'name': 'nightly-review',
             'uid': CRONJOB['metadata']['uid'], 'controller': True}])
    expect(f, 'sent as JSON', act['headers'], ['Content-Type: application/json'])
    expect(f, 'targets the create-job ref', act['resourceRefId'], 'create-review-job')
    expect(f, 'success says it started and where the run appears, by key (the Job name is in the Recent runs list)', (act['successMessage'], act['successMessageKey']),
           ('The review was started. Its run appears under Recent runs once it starts.', 'app.reviews.run-now.success'))
    t = chart.get('Button', 'reviews-run-now')['spec']['resourcesRefsTemplate'][0]
    els = tbi.jq(expr(t['iterator']), rs_out)
    expect(f, 'one ref with the CronJob', len(els), 1)
    ref = {k: (tbi.jq(expr(v), els[0]) if isinstance(v, str) and expr(v) is not None else v) for k, v in t['template'].items()}
    expect(f, 'POST jobs in the CronJob namespace', (ref['apiVersion'], ref['resource'], ref['namespace'], ref['verb']),
           ('batch/v1', 'jobs', NS, 'POST'))
    expect(f, 'the ref carries the stem only: a time in it would be the same for every click', ref['name'], 'nightly-review-manual')
    expect(f, 'the Job\'s name is written at the click: the seconds are a {unix} token', act.get('payloadToOverride'),
           [{'name': 'metadata.name', 'value': 'nightly-review-manual-{unix}'}])
    if len('nightly-review-manual-') + 10 > 63:
        f.append('job name would exceed 63 characters')
    out = resolved(chart, 'platform-reviews', list_responses(
        cronjob='ERROR:cronjobs.batch "nightly-review" is forbidden: User "u" cannot get (403)'), {})
    w = resolve_widgets(chart, 'platform-reviews', out, {}, 'run-now-denied')
    # No CronJob, no "Run review now" — but Ask Agentiko stays, outside that condition.
    expect(f, 'no CronJob: the button is still drawn', w['reviews-header-actions']['items'],
           [{'resourceRefId': 'reviews-ask-agentiko'}, {'resourceRefId': 'reviews-run-now'}])
    # The button binds review-run-state: no CronJob, disabled with its reason named by key, and no ref to POST.
    rs_denied = resolved(chart, 'review-run-state', list_responses(
        cronjob='ERROR:cronjobs.batch "nightly-review" is forbidden: User "u" cannot get (403)'), {})
    w_denied = resolve_widgets(chart, 'review-run-state', rs_denied, {}, 'run-now-denied-button')
    expect(f, 'no CronJob: disabled, reason by key', (w_denied['reviews-run-now']['disabled'], w_denied['reviews-run-now']['disabledReasonKey']),
           (True, 'app.reviews.run-now.disabled-access'))
    expect(f, 'no CronJob, no ref', tbi.jq(expr(t['iterator']), rs_denied), [])
    # While a run is in progress: "Running...", disabled, and the banner says which step. Both bind to review-run-state.
    run = {'metadata': {'name': 'rr-now', 'creationTimestamp': '2026-09-30T02:00:00Z'},
           'status': {'phase': 'Running', 'startedAt': '2026-09-30T02:00:03Z', 'steps': [{'name': 'gather', 'phase': 'Completed'}, {'name': 'ask', 'phase': 'Running'}]}}
    rs_run = resolved(chart, 'review-run-state', list_responses(cronjob=CRONJOB, runs={'items': [run]}), {})
    wr = resolve_widgets(chart, 'review-run-state', rs_run, {}, 'running')
    expect(f, 'running: the button says so and is off', (wr['reviews-run-now']['labelKey'], wr['reviews-run-now']['disabled']), ('app.reviews.run-now.running', True))
    expect(f, 'running: the reason is that a run is in progress', wr['reviews-run-now']['disabledReasonKey'], 'app.reviews.run-now.disabled-running')
    expect(f, 'running: the banner names the step', (rs_run['running'], rs_run['banner']['kind'], rs_run['banner']['params']['step']), (True, 'running-step', 'ask'))
    expect(f, 'a readable CronJob, not running: the button is on', ws['reviews-run-now']['disabled'], False)
    # The run list could not be read: whether a review is running is not known. A second Job started beside a running one records itself as not run (the nightly review's own guard) and
    # becomes the newest run, which would hide the real one from the banner and re-enable the button; so the button is off with its reason, and the banner says the runs were not read
    # (it used to say "No review has run yet" with the button on).
    rs_unread = resolved(chart, 'review-run-state', list_responses(cronjob=CRONJOB, runs='ERROR:dial tcp: i/o timeout'), {})
    wu = resolve_widgets(chart, 'review-run-state', rs_unread, {}, 'runs-unread-button')
    expect(f, 'runs unread: the banner says so, not "No review has run yet"', (rs_unread['runsUnread'], rs_unread['banner']['kind']), (True, 'runs-unread'))
    expect(f, 'runs unread: the button is off and says why', (wu['reviews-run-now']['disabled'], wu['reviews-run-now']['disabledReasonKey']), (True, 'app.reviews.run-now.disabled-unread'))
    expect(f, 'runs unread: the banner is named by its keys', (wu['reviews-banner']['titleKey'], wu['reviews-banner']['descriptionKey'], wu['reviews-banner']['type']),
           ('app.reviews.banner-unread.title', 'app.reviews.banner-unread.body', 'warning'))
    rs_none = resolved(chart, 'review-run-state', list_responses(cronjob=CRONJOB, runs={'items': []}), {})
    wn = resolve_widgets(chart, 'review-run-state', rs_none, {}, 'no-runs-button')
    expect(f, 'CONTROL runs read and empty: "No review has run yet" and the button stays on', (rs_none['runsUnread'], rs_none['banner']['kind'], wn['reviews-run-now']['disabled']), (False, 'norun', False))
    rs_both = resolved(chart, 'platform-reviews', list_responses(cronjob=CRONJOB, runs='ERROR:dial tcp: i/o timeout'), {})
    expect(f, 'runs unread: the list page says the same', rs_both['banner']['kind'], 'runs-unread')
    return f


def check_proposal_detail(chart):
    f = []
    ex = {'name': 'p-cccc000000000003'}
    out = resolved(chart, 'review-proposal', detail_responses(ex['name']), ex)
    expect(f, 'found', out['found'], True)
    expect(f, 'model count is the formatted number alone', out['evidenceRows'][0]['counted'], '15,302')
    expect(f, 'the Count cell carries the plain number (the viewer\'s language groups it)', out['evidenceRows'][0]['countedNumber'], 15302)
    expect(f, 'no count invented', out['evidenceRows'][2]['counted'], '—')
    expect(f, 'evidence[].query never reaches the page', 'invented' in json.dumps(out), False)
    facts = {x['label']: x['value'] for x in out['facts']}
    expect(f, 'confidence is the model\'s', facts['Model says'], 'high (unverified)')
    expect(f, 'kind alert', out['kindAlert'].startswith('The change is a monitoring.coreos.com/v1 PrometheusRule.'), True)
    expect(f, 'a replacing proposal has no notice (the Earlier proposals card says it)', out['lineageAlert'], '')
    expect(f, 'earlier rows', [r['name'] for r in out['earlierRows']], ['p-bbbb000000000002', 'p-aaaa000000000001'])
    expect(f, 'yaml renders fenced', out['changeMarkdown'].startswith('```yaml\n'), True)
    w = resolve_widgets(chart, 'review-proposal', out, ex, 'proposal')
    expect(f, 'page items', [i['resourceRefId'] for i in w['page-review-proposal']['items']],
           ['review-proposal-header', 'review-proposal-kind', 'review-proposal-body'])
    expect(f, 'actions', [i['resourceRefId'] for i in w['review-proposal-actions']['items']],
           ['review-proposal-ask', 'review-proposal-reject', 'review-proposal-open-pr', 'review-proposal-more'])
    expect(f, 'the run link sits under "⋯"', [i['resourceRefId'] for i in w['review-proposal-more']['items']],
           ['review-proposal-run'])
    expect(f, 'run link', w['review-proposal-run']['actions']['navigate'][0]['path'], '/reviews/runs/rr-20260929-1328')
    expect(f, 'ask stays on the page', w['review-proposal-ask']['actions']['navigate'][0]['path'].startswith(
        '/reviews/proposals/p-cccc000000000003?ask='), True)
    expect(f, 'no priority tag', any('riority' in t['label'] for t in w['review-proposal-header']['tags']), False)

    ex = {'name': 'p-bbbb000000000002'}
    out = resolved(chart, 'review-proposal', detail_responses(ex['name']), ex)
    expect(f, 'superseded: lineage names the replacement', out['lineageAlert'].startswith('Superseded by p-cccc000000000003'), True)
    expect(f, 'superseded: no Open change request', out['canOpen'], False)
    resolve_widgets(chart, 'review-proposal', out, ex, 'superseded')
    # The earlier proposals come from the same list: an unread list is not "none earlier" and gives no count.
    ex = {'name': 'p-cccc000000000003'}
    out = resolved(chart, 'review-proposal', detail_responses(ex['name']), ex)
    expect(f, 'CONTROL earlier proposals, list read: rows, a count, not unread', (out['earlierUnread'], len(out['earlierRows']) > 0, out['lineageParams']['count'] == len(out['earlierRows'])), (False, True, True))
    w_er = resolve_widgets(chart, 'review-proposal', out, ex, 'earlier-read')['review-proposal-earlier']
    expect(f, 'CONTROL earlier card, list read: the count key', w_er['extraKey'], 'app.reviews.proposal-earlier.count')
    out_eu = resolved(chart, 'review-proposal', detail_responses(ex['name'], all='ERROR:dial tcp: i/o timeout'), ex)
    w_eu = resolve_widgets(chart, 'review-proposal', out_eu, ex, 'earlier-unread')['review-proposal-earlier']
    expect(f, 'earlier proposals, list unread: no rows, no count key at all (a null is refused by the widget schema), the card says it could not be read', (out_eu['earlierUnread'], out_eu['earlierRows'], out_eu['lineageParams'].get('count', 'absent'), w_eu['extraKey']), (True, [], 'absent', 'app.reviews.proposal-earlier.unread'))
    all_eu = resolve_widgets(chart, 'review-proposal', out_eu, ex, 'earlier-unread-all')
    expect(f, 'earlier proposals, list unread: no message of the output or of any widget carries a null value', (null_params(out_eu), null_params(all_eu)), ([], []))
    # The replacing proposal is named by the proposal itself; whether it still exists is read from the list. A failed list is not "no longer exists".
    ex = {'name': 'p-bbbb000000000002'}
    out_unread = resolved(chart, 'review-proposal', detail_responses(ex['name'], all='ERROR:dial tcp: i/o timeout'), ex)
    w_lu = resolve_widgets(chart, 'review-proposal', out_unread, ex, 'lineage-unread')['review-proposal-lineage']
    expect(f, 'superseded, list unread: it does not say the replacement no longer exists', ('no longer exists' in out_unread['lineageAlert'], out_unread['lineageKind'], w_lu['descriptionKey']),
           (False, 'superseded-unread', 'app.reviews.lineage.superseded-by-unread'))
    expect(f, 'a superseded proposal\'s state pill is named by key (the notice says the same word), a waiting one by its own', (out_unread['phaseLabelKey'], out['phaseLabelKey']), ('app.reviews.lineage.superseded-title', 'app.reviews.proposal-state.waiting'))
    gone = [x for x in PROPOSALS if x['metadata']['name'] != 'p-cccc000000000003']
    out_gone = resolved(chart, 'review-proposal', detail_responses(ex['name'], all={'items': gone}), ex)
    expect(f, 'CONTROL superseded, list read, the replacement really is gone: "no longer exists"', (out_gone['lineageKind'], 'no longer exists' in out_gone['lineageAlert']), ('superseded-missing', True))

    ex = {'name': 'p-eeee000000000005'}
    out = resolved(chart, 'review-proposal', detail_responses(ex['name']), ex)
    expect(f, 'markdown renders as markdown', out['changeMarkdown'].startswith('# Troubleshooting'), True)
    expect(f, 'markdown: no kind alert', out['kindAlert'], '')
    expect(f, 'target unverified alert', 'did not resolve' in out['targetAlert'], True)
    expect(f, 'the notice says it, so no Target check row', 'Target check' in [x['label'] for x in out['facts']], False)
    w_tu = resolve_widgets(chart, 'review-proposal', out, ex, 'target-unverified-alert')['review-proposal-target']
    expect(f, 'the target alert is named by key, with the repository and the resolver message', (w_tu['titleKey'], w_tu['descriptionKey'], sorted(w_tu['descriptionParams'])),
           ('app.reviews.target-unverified.title', 'app.reviews.target-unverified.body', ['message', 'repo']))
    resolve_widgets(chart, 'review-proposal', out, ex, 'markdown')

    ex = {'name': 'p-nope'}
    out = resolved(chart, 'review-proposal', detail_responses(ex['name']), ex)
    expect(f, 'not found is content', (out['found'], out['title']), (False, 'Proposal not found'))
    w = resolve_widgets(chart, 'review-proposal', out, ex, 'missing')
    expect(f, 'missing page items', [i['resourceRefId'] for i in w['page-review-proposal']['items']],
           ['review-proposal-header', 'review-proposal-missing'])
    return f


def check_change_request_claim(chart):
    """The claim the form POSTs: the fixed half templated from the proposal, the two edited fields
    applied the way the frontend's buildPayload applies payloadToOverride, then checked against the
    builder-publish values schema (a BuilderPublish's spec IS the chart's values)."""
    import jsonschema
    f = []
    ex = {'name': 'p-cccc000000000003'}
    out = resolved(chart, 'review-proposal', detail_responses(ex['name']), ex)
    w = resolve_widgets(chart, 'review-proposal', out, ex, 'claim')['review-open-pr-form']
    act = w['actions']['rest'][0]
    expect(f, 'initial values', w['initialValues'], {'repository': 'krateo-platformops/snowplow',
                                                     'file': 'deploy/p-cccc000000000003.yaml'})
    expect(f, 'two writes: the claim, then the decision', [o['resourceRefId'] for o in act['ops']],
           ['create-builder-publish', 'decide-pr-open'])
    conf = act.get('confirmation') or {}
    expect(f, 'the submit names the repository it goes to, filled from the form at submit',
           (conf.get('title'), conf.get('titleKey'), conf.get('titleParams'), conf.get('okLabelKey')),
           ('Open the change request in ${repository}?', 'app.reviews.open-pr.confirm-title', {'repo': '${repository}'}, 'app.reviews.open-pr.label'))
    expect(f, 'a verified target carries no warning', 'alert' in conf, False)
    out_u = resolved(chart, 'review-proposal', detail_responses(ex['name']), ex)
    out_u['targetAlertState'] = 'unverified'
    conf_u = resolve_widgets(chart, 'review-proposal', out_u, ex, 'claim unverified')['review-open-pr-form']['actions']['rest'][0].get('confirmation') or {}
    expect(f, 'an unverified target says so in the confirmation',
           (conf_u.get('alert') or {}).get('messageKey'), 'app.reviews.open-pr.confirm-unverified')
    values = {'repository': 'krateo-platformops/observability', 'file': 'alerts/sar.yaml'}
    body = apply_overrides(act['ops'][0]['payload'], act['ops'][0].get('payloadToOverride'), values)
    decision = apply_overrides(act['ops'][1]['payload'], act['ops'][1].get('payloadToOverride'), values)
    expect(f, 'PrOpen body, no decidedBy/decidedAt', decision,
           {'spec': {'decision': {'phase': 'PrOpen', 'claim': 'review-cccc000000000003'}}})
    ref = ref_template(chart, 'Form', 'review-open-pr-form', 'decide-pr-open', out)
    expect(f, 'PrOpen target', (ref['apiVersion'], ref['resource'], ref['name'], ref['verb']),
           ('review.krateo.io/v1alpha1', 'proposals', 'p-cccc000000000003', 'PATCH'))
    # The CLAIM ref's name. Asserted because omitting it broke the form twice over (frontend#475):
    # snowplow synthesises the ref's payload from these fields, so no name meant metadata.name: "",
    # and buildPayload merges the ref payload OVER the op's — the empty string won. The /call path
    # also lost its name=, which snowplow rejects on every verb including a collection POST. This
    # suite checked decide-pr-open's name and never the claim's, which is how it shipped.
    claim_ref = ref_template(chart, 'Form', 'review-open-pr-form', 'create-builder-publish', out)
    expect(f, 'claim target carries its own name', claim_ref.get('name'), 'review-cccc000000000003')
    expect(f, 'claim target verb', claim_ref['verb'], 'POST')
    spec = body['spec']
    expect(f, 'claim name', (body['metadata']['name'], spec['name']), ('review-cccc000000000003',) * 2)
    expect(f, 'builder', spec['builder'], 'review')
    expect(f, 'never creates a repository', spec['repository'], {'create': False})
    expect(f, 'edited target', (spec['target']['namespace'], spec['target']['repo']), ('krateo-platformops', 'observability'))
    expect(f, 'edited file', spec['files'][0]['path'], 'alerts/sar.yaml')
    expect(f, 'content verbatim', spec['files'][0]['content'], PROM)
    schema = json.load(open(os.path.join(HERE, '..', 'helm', 'builder-publish', 'values.schema.json')))
    for err in jsonschema.Draft7Validator(schema).iter_errors(spec):
        f.append(f'claim spec vs builder-publish values.schema.json: {"/".join(map(str, err.path))}: {err.message[:160]}')
    expect(f, 'POST target is the discovered GVR', w.get('bpApiVersion', out['bpApiVersion']), 'composition.krateo.io/v1-8-53')

    claim = {'kind': 'BuilderPublish', 'metadata': {'name': 'review-cccc000000000003'}, 'spec': {'branch': 'review/alert-cccc00000000'}}
    pr = {'metadata': {'labels': {'krateo.io/publish': 'review-cccc000000000003'}},
          'status': {'number': 12, 'state': 'open', 'html_url': 'https://github.com/krateo-platformops/observability/pull/12'}}
    out = resolved(chart, 'review-proposal', detail_responses(ex['name'], claim=claim, prs={'items': [pr]}), ex)
    expect(f, 'claim exists: the action retires', out['canOpen'], False)
    facts = {x['label']: x['value'] for x in out['facts']}
    expect(f, 'change request read back', (facts.get('Change request', '').startswith('Change request #12') and 'waiting for its merge' in facts.get('Change request', '')), True)
    expect(f, 'change request is a link', [x.get('href') for x in out['facts'] if x['label'] == 'Change request'], ['https://github.com/krateo-platformops/observability/pull/12'])
    resolve_widgets(chart, 'review-proposal', out, ex, 'claimed')
    # A read that failed is not "no change request": the claim or the pull request list that could not be read says so, and does not offer to open one.
    # The controls: the claim answering "not found" is the normal case before the action, and an empty pull request list is a real "not opened yet".
    UNREAD = 'app.reviews.change-request.unread'
    chg = lambda o: [(x['value'], x.get('valueKey')) for x in o['facts'] if x['label'] == 'Change request']
    for label, over in (('claim refused', {'claim': 'ERROR:builderpublishes.composition.krateo.io is forbidden: User cannot get resource'}),
                        ('claim read broke', {'claim': 'ERROR:the server is currently unable to handle the request'})):
        out = resolved(chart, 'review-proposal', detail_responses(ex['name'], **over), ex)
        expect(f, f'{label}: the change request is unread, and the action is not offered', (chg(out), out['canOpen']), ([('could not be read', UNREAD)], False))
    out = resolved(chart, 'review-proposal', detail_responses(ex['name'], claim=claim, prs='ERROR:the server is currently unable to handle the request'), ex)
    expect(f, 'pull requests unreadable: not "not opened yet"', chg(out), [('could not be read', UNREAD)])
    out = resolved(chart, 'review-proposal', detail_responses(ex['name'], claim='ERROR:the server is currently unable to handle the request'), ex)
    btn = resolve_widgets(chart, 'review-proposal', out, ex, 'claim unread')['review-proposal-open-pr']
    expect(f, 'claim unread: the button is drawn, greyed, with its reason (a locked action is visible and says why)',
           ([i['resourceRefId'] for i in resolve_widgets(chart, 'review-proposal', out, ex, 'claim unread (actions)')['review-proposal-actions']['items']].count('review-proposal-open-pr'),
            btn['disabled'], btn['disabledReasonKey']), (1, True, 'app.reviews.open-pr.blocked-unread'))
    out = resolved(chart, 'review-proposal', detail_responses(ex['name']), ex)
    btn = resolve_widgets(chart, 'review-proposal', out, ex, 'claim not found')['review-proposal-open-pr']
    expect(f, 'control: the button is enabled', (btn['disabled'], out['openUnread']), (False, False))
    expect(f, 'control: the claim not found is no change request, and the action is offered', (chg(out), out['canOpen']), ([], True))
    out = resolved(chart, 'review-proposal', detail_responses(ex['name'], claim=claim, prs={'items': []}), ex)
    expect(f, 'control: a claim with no pull request yet says so', [v for v, _ in chg(out)][0].endswith('not opened yet'), True)
    return f


def check_run_detail(chart):
    f = []
    ex = {'name': 'rr-20260929-1933'}
    out = resolved(chart, 'review-run', {'run': RUNS[0], 'all': {'items': PROPOSALS}, 'apis': APIS, 'kinds': KINDS}, ex)
    expect(f, 'steps', [(s['title'], s['status']) for s in out['steps']],
           [('Gather', 'finish'), ('Ask Agentiko', 'finish'), ('Publish', 'wait')])
    expect(f, 'queries as issued', SQL in out['queriesMarkdown'], True)
    expect(f, 'proposals of this run', [r['name'] for r in out['proposalRows']], ['p-eeee000000000005', 'p-ffff000000000006'])
    facts = {x['label']: x['value'] for x in out['facts']}
    expect(f, 'tokens', facts['Tokens'], '7535 in · 8433 out · 15968 total')
    expect(f, 'no model name row', 'Model' in facts, False)
    w = resolve_widgets(chart, 'review-run', out, ex, 'run-completed')
    # RUN-1 (UX audit, 2026-11-25): horizontal, "Succeeded" broke one letter per line.
    expect(f, 'steps run down the page', w['review-run-steps-list'].get('orientation'), 'vertical')
    expect(f, 'completed page items', [i['resourceRefId'] for i in w['page-review-run']['items']],
           ['review-run-header', 'review-run-summary', 'review-run-steps', 'review-run-body', 'review-run-queries', 'review-run-facts'])

    ex = {'name': 'rr-20260928-0849'}
    out = resolved(chart, 'review-run', {'run': RUNS[1], 'all': {'items': PROPOSALS}, 'apis': APIS, 'kinds': KINDS}, ex)
    expect(f, 'validation notes', out['notesMarkdown'].count('\n- ') + 1, 2)
    expect(f, 'partial alert', out['alert']['type'], 'warning')
    w = resolve_widgets(chart, 'review-run', out, ex, 'run-partial')
    expect(f, 'partial page items', [i['resourceRefId'] for i in w['page-review-run']['items']],
           ['review-run-header', 'review-run-alert', 'review-run-body', 'review-run-notes', 'review-run-facts'])

    ex = {'name': 'rr-20260926-0200'}
    out = resolved(chart, 'review-run', {'run': RUNS[2], 'all': {'items': PROPOSALS}, 'apis': APIS, 'kinds': KINDS}, ex)
    expect(f, 'failed alert is status.error', out['alert']['description'], RUNS[2]['status']['error'])
    resolve_widgets(chart, 'review-run', out, ex, 'run-failed')

    ex = {'name': 'rr-nope'}
    out = resolved(chart, 'review-run', {'run': 'ERROR:reviewruns "rr-nope" not found', 'all': {'items': []}, 'apis': APIS}, ex)
    expect(f, 'missing run is content', out['title'], 'Review run not found')
    resolve_widgets(chart, 'review-run', out, ex, 'run-missing')
    return f


def ask(href):
    """(the path and query the link opens with ?ask removed, the decoded prompt)."""
    path, _, query = href.partition('?')
    params = parse_qs(query, keep_blank_values=True)
    prompt = params.pop('ask', [''])
    kept = '&'.join(f'{k}={v[0]}' for k, v in params.items())
    return (path + ('?' + kept if kept else ''), prompt[0])


def check_agentiko_asks(chart):
    """"Ask Agentiko →" on /reviews and on a run: the prompt is about what the page read, and a
    proposals read that failed — not installed, refused, or anything else — is said as such, never
    as "no open proposals"."""
    f = []
    out = resolved(chart, 'platform-reviews', list_responses(cronjob=CRONJOB), {})
    href, prompt = ask(out['askHref'])
    expect(f, 'list: self page, no filter to keep', href, '/reviews')
    expect(f, 'list: the open proposals, oldest first, with kind and phase', prompt,
           'Help me work through the nightly-review proposals waiting for a decision: 4 are waiting for a decision — '
           '1. "SAR alert v3" (Alert, Waiting for a decision) 2. "Legacy widget fix" (Widget, Waiting for a decision) '
           '3. "Policy" (Policy, Waiting for a decision) 4. "Doc for chart-inspector" (Documentation, Waiting for a decision). '
           'The last review run is rr-20260929-1933 (Completed, started 2026-09-29 19:33 UTC). '
           'Check each against the platform\'s telemetry, and say which I should act on first, which to reject, and why.')
    w = resolve_widgets(chart, 'platform-reviews', out, {}, 'ask')
    nav = w['reviews-ask-agentiko']['actions']['navigate'][0]
    expect(f, 'button: the RA\'s link', nav['path'], out['askHref'])
    expect(f, 'button: label and intent', (w['reviews-ask-agentiko']['label'], w['reviews-ask-agentiko']['intent']),
           ('Ask Agentiko →', 'agentiko'))
    expect(f, 'button, no data: the page', tbi.jq(expr(chart.get('Button', 'reviews-ask-agentiko')['spec']['widgetDataTemplate'][0]['expression']), {})['navigate'][0]['path'], '/reviews')

    many = [proposal(f'p-{i:04d}aaaaaaaaaaaa', f'2026-09-2{i % 9}T02:00:50Z', 'x' * 150, subject=f's/{i}') for i in range(10)]
    _, prompt = ask(resolved(chart, 'platform-reviews', list_responses(proposals={'items': many}), {})['askHref'])
    expect(f, 'list: eight at most, a title cut at 110', ('8. "' in prompt, '9. "' in prompt, '"' + 'x' * 109 + '…"' in prompt), (True, False, True))

    # Empty: no open proposal, and the last run named.
    _, prompt = ask(resolved(chart, 'platform-reviews', list_responses(proposals={'items': []}), {})['askHref'])
    expect(f, 'list, empty', prompt, 'No nightly-review proposal is waiting for a decision. The last review run is rr-20260929-1933 '
           '(Completed, started 2026-09-29 19:33 UTC). Check the platform\'s telemetry and tell me whether that matches '
           'what you see, or whether the review missed something.')
    _, prompt = ask(resolved(chart, 'platform-reviews', list_responses(proposals={'items': []}, runs={'items': []}), {})['askHref'])
    expect(f, 'list, never run', prompt, 'No nightly-review proposal is waiting for a decision. No review run is recorded. '
           'Explain what the nightly review reads, and when its first proposals will appear.')
    _, prompt = ask(resolved(chart, 'platform-reviews', list_responses(runs='ERROR:dial tcp: i/o timeout'), {})['askHref'])
    expect(f, 'list, runs unread: said, not "no run"', 'The review runs could not be read (the read timed out).' in prompt, True)

    # The three failed reads of the proposals, each worded for its remedy.
    for label, err, want in (
            ('not installed', 'ERROR:the server could not find the requested resource (404)',
             'The nightly review is not installed on this cluster: it serves no review.krateo.io API, so there are no '
             'proposals to read. Explain what the nightly review does and what installing it would take.'),
            ('refused', 'ERROR:proposals.review.krateo.io is forbidden: User "u" cannot list (403)',
             'I cannot read the nightly review\'s proposals on this platform (access was denied). Explain what access I need and who can grant it.'),
            ('failed', 'ERROR:dial tcp: i/o timeout',
             'The nightly review\'s proposals could not be read (the read timed out). Explain what that error means '
             'and what to check.')):
        out = resolved(chart, 'platform-reviews', list_responses(proposals=err), {})
        _, prompt = ask(out['askHref'])
        expect(f, f'list, {label}', prompt, want)
        expect(f, f'list, {label}: no claim about proposals', 'waiting for a decision' in prompt, False)
        w = resolve_widgets(chart, 'platform-reviews', out, {}, f'ask-{label}')
        expect(f, f'list, {label}: both buttons are still drawn', w['reviews-header-actions']['items'], [{'resourceRefId': 'reviews-ask-agentiko'}, {'resourceRefId': 'reviews-run-now'}])

    # The run page: what it did, what it did not read, what it wrote.
    for ex, run_doc, want in (
            ({'name': 'rr-20260929-1933'}, RUNS[0],
             'Explain nightly-review run rr-20260929-1933: it completed; 0 of 3 evidence sources were not read, and it wrote '
             '2 proposals. What did it find, how far can I trust it given what it did not read, and what should I do with its proposals?'),
            ({'name': 'rr-20260928-0849'}, RUNS[1],
             'Explain nightly-review run rr-20260928-0849: it completed, but saw only part of the platform; 1 of 3 evidence '
             'sources were not read (clickhouse), 1 returned nothing (kagent-sessions), and it wrote 1 proposal. What did it '
             'find, how far can I trust it given what it did not read, and what should I do with its proposals?'),
            ({'name': 'rr-20260926-0200'}, RUNS[2],
             'Explain nightly-review run rr-20260926-0200: it failed (' + RUNS[2]['status']['error'] + '); 0 of 0 evidence '
             'sources were not read, and it wrote 0 proposals. What did it find, how far can I trust it given what it did not '
             'read, and what should I do with its proposals?')):
        out = resolved(chart, 'review-run', {'run': run_doc, 'all': {'items': PROPOSALS}, 'apis': APIS, 'kinds': KINDS}, ex)
        href, prompt = ask(out['askHref'])
        expect(f, f'run {ex["name"]}: self page', href, '/reviews/runs/' + ex['name'])
        expect(f, f'run {ex["name"]}: prompt', prompt, want)
        w = resolve_widgets(chart, 'review-run', out, ex, f'ask-run-{ex["name"]}')
        expect(f, f'run {ex["name"]}: header carries the button', [i['resourceRefId'] for i in w['review-run-header']['items']],
               ['review-run-ask-agentiko'])
        expect(f, f'run {ex["name"]}: button path', w['review-run-ask-agentiko']['actions']['navigate'][0]['path'], out['askHref'])
    out = resolved(chart, 'review-run', {'run': RUNS[0], 'all': 'ERROR:dial tcp: i/o timeout', 'apis': APIS, 'kinds': KINDS},
                   {'name': 'rr-20260929-1933'})
    expect(f, 'run: proposals unread -> said', 'its proposals could not be listed' in ask(out['askHref'])[1], True)
    ex = {'name': 'rr-nope'}
    out = resolved(chart, 'review-run', {'run': 'ERROR:reviewruns "rr-nope" not found', 'all': {'items': []}, 'apis': APIS}, ex)
    expect(f, 'run not found: no link', out['askHref'], '')
    w = resolve_widgets(chart, 'review-run', out, ex, 'ask-run-missing')
    expect(f, 'run not found: the button falls back to /reviews', w['review-run-ask-agentiko']['actions']['navigate'][0]['path'], '/reviews')
    expect(f, 'run button keyExtras', chart.get('Button', 'review-run-ask-agentiko')['spec'].get('keyExtras'), ['name'])
    return f


def check_steps_gated_on_input(chart):
    """Without a name — snowplow's Phase-1 walk resolves these pages with no extras — the proposal,
    the claim and the run are not requested at all (they used to GET …/proposals/, …/reviewruns/
    and …/builderpublishes/review-), and the pages render their not-found state. With a name the
    requests are the ones they always were; without `bp` the claim is not guessed at a version."""
    f = []
    gated = {('review-proposal', 'proposal'), ('review-proposal', 'claim'), ('review-run', 'run')}
    for ex in ({}, {'name': ''}):
        del DIALS[:]
        out = resolved(chart, 'review-proposal', detail_responses('p-nope'), ex)
        run = resolved(chart, 'review-run', {'run': RUNS[0], 'all': {'items': PROPOSALS}, 'apis': APIS, 'kinds': KINDS}, ex)
        expect(f, f'{ex}: gated steps requested', sorted({d[1] for d in DIALS if d[:2] in gated}), [])
        expect(f, f'{ex}: proposal page', (out['found'], out['title']), (False, 'Proposal not found'))
        expect(f, f'{ex}: run page', (run['found'], run['title']), (False, 'Review run not found'))
        w = resolve_widgets(chart, 'review-proposal', out, ex, f'no name {ex}')
        expect(f, f'{ex}: proposal page items', [i['resourceRefId'] for i in w['page-review-proposal']['items']],
               ['review-proposal-header', 'review-proposal-missing'])
        resolve_widgets(chart, 'review-run', run, ex, f'run, no name {ex}')
    del DIALS[:]
    ex = {'name': 'p-cccc000000000003'}
    resolve(chart, 'review-proposal', detail_responses(ex['name']), ex)
    resolve(chart, 'review-run', {'run': RUNS[0], 'all': {'items': PROPOSALS}, 'apis': APIS, 'kinds': KINDS},
            {'name': RUNS[0]['metadata']['name']})
    expect(f, 'named: requests', sorted(d[2] for d in DIALS if d[:2] in gated), sorted([
        f'/apis/review.krateo.io/v1alpha1/namespaces/{NS}/proposals/p-cccc000000000003',
        f'/apis/composition.krateo.io/v1-8-53/namespaces/{NS}/builderpublishes/review-cccc000000000003',
        f'/apis/review.krateo.io/v1alpha1/namespaces/{NS}/reviewruns/{RUNS[0]["metadata"]["name"]}']))
    del DIALS[:]
    resolve(chart, 'review-proposal', detail_responses(ex['name'], bp='ERROR:compositiondefinitions "builder-publish" not found'), ex)
    expect(f, 'no bp: claim requested', [d[2] for d in DIALS if d[1] == 'claim'], [])
    return f


DECISION = json.load(open(os.path.join(HERE, 'fixtures', 'nightly-review-0.1.23-decision.json')))['schema']


def decision_problems(body, what):
    """A PATCH body against nightly-review 0.1.23's spec.decision: the only key a person may write,
    its schema, the PrOpen-needs-claim CEL rule, and no identity fields (admission stamps those)."""
    import jsonschema
    f = []
    expect(f, f'{what}: touches only spec.decision', (list(body), list(body.get('spec', {}))), (['spec'], ['decision']))
    dec = body.get('spec', {}).get('decision', {})
    for err in jsonschema.Draft7Validator(tbi.strict(copy.deepcopy(DECISION))).iter_errors(dec):
        f.append(f'{what}: {"/".join(map(str, err.path))}: {err.message[:160]}')
    if dec.get('phase') == 'PrOpen' and not dec.get('claim'):
        f.append(f'{what}: PrOpen without claim is refused by the CRD CEL rule')
    for k in ('decidedBy', 'decidedAt'):
        expect(f, f'{what}: never sends {k}', k in dec, False)
    return f


def actions_for(chart, responses, ex):
    out = resolved(chart, 'review-proposal', responses, ex)
    w = resolve_widgets(chart, 'review-proposal', out, ex, f'actions-{out.get("phase")}')
    # The visible actions in order; "more(...)" is the "⋯" menu with the items it holds.
    short = lambda items: [i['resourceRefId'].replace('review-proposal-', '') for i in items]
    return out, w, [f"more({','.join(short(w['review-proposal-more']['items']))})" if a == 'more' else a
                    for a in short(w['review-proposal-actions']['items'])]


def check_decisions(chart):
    f = []
    ex = {'name': 'p-cccc000000000003'}
    base = [p for p in PROPOSALS if p['metadata']['name'] == ex['name']][0]

    def with_decision(decision=None, status_phase=None):
        p = copy.deepcopy(base)
        if decision is not None:
            p['spec']['decision'] = decision
        if status_phase:
            p['status']['phase'] = status_phase
        return p

    # Buttons by effective phase: Proposed both, PrOpen Reject only, Rejected / Merged / Superseded neither.
    claim = {'kind': 'BuilderPublish', 'metadata': {'name': 'review-cccc000000000003'}, 'spec': {}}
    cases = [
        ('no decision (pre-0.1.23 CRD)', None, None, {}, ['ask', 'reject', 'open-pr', 'more(run)'], 'Proposed'),
        ('PrOpen', {'phase': 'PrOpen', 'claim': 'review-cccc000000000003', 'decidedBy': 'admin',
                    'decidedAt': '2026-09-30T08:00:00Z'}, None, {'claim': claim}, ['ask', 'reject', 'more(run)'], 'PrOpen'),
        ('Rejected', {'phase': 'Rejected', 'reason': 'not here', 'decidedBy': 'admin',
                      'decidedAt': '2026-09-29T22:00:00Z'}, None, {}, ['ask', 'more(run)'], 'Rejected'),
        ('Merged wins over PrOpen', {'phase': 'PrOpen', 'claim': 'review-cccc000000000003'}, 'Merged', {'claim': claim},
         ['ask', 'more(run)'], 'Merged'),
        ('Superseded', None, 'Superseded', {}, ['ask', 'more(run)'], 'Superseded'),
        ('claim but no decision: record it', None, None, {'claim': claim}, ['ask', 'reject', 'more(run,record)'], 'Proposed'),
    ]
    for label, dec, st, over, want, phase in cases:
        p = with_decision(dec, st)
        out, w, got = actions_for(chart, detail_responses(ex['name'], proposal=p, **over), ex)
        expect(f, f'{label}: effective phase', out['phase'], phase)
        # The pill says change request, whatever the provider calls it; the phase stays the identifier.
        expect(f, f'{label}: the pill', [t['label'] for t in w['review-proposal-header']['tags']][1],
               {'PrOpen': 'Change request open', 'Proposed': 'Waiting for a decision'}.get(phase, phase))
        expect(f, f'{label}: actions', got, want)

    # Decision row: from spec.decision first, then status.
    out, _, _ = actions_for(chart, detail_responses(ex['name'], proposal=with_decision(cases[2][1])), ex)
    expect(f, 'Rejected decision row', {x['label']: x['value'] for x in out['facts']}['Decision'],
           'Rejected by admin · 2026-09-29 22:00 UTC · not here')
    p = with_decision({'phase': 'Rejected', 'reason': 'not here'})
    out, _, _ = actions_for(chart, detail_responses(ex['name'], proposal=p), ex)
    expect(f, 'before admission stamps it', {x['label']: x['value'] for x in out['facts']}['Decision'], 'Rejected · not here')
    p = with_decision(None); p['status'].update(phase='Rejected', decidedBy='mirror', reason='from status')
    out, _, _ = actions_for(chart, detail_responses(ex['name'], proposal=p), ex)
    expect(f, 'status is the fallback', {x['label']: x['value'] for x in out['facts']}['Decision'], 'Rejected by mirror · from status')

    # The state chips: a spec.decision moves the row at once, before nightly-review mirrors it.
    props = [with_decision(dict(cases[2][1], decidedAt=RECENT)) if x['metadata']['name'] == ex['name'] else x for x in PROPOSALS]
    out = resolved(chart, 'platform-reviews', list_responses(proposals={'items': props}), {'state': 'rejected'})
    expect(f, 'Rejected moves to the Rejected chip', [r['name'] for r in out['rows']], [ex['name']])
    expect(f, 'decided row', (out['rows'][0]['decidedBy'], out['rows'][0]['outcome']), ('admin', 'not here'))
    expect(f, 'and out of Open', ex['name'] in [r['name'] for r in resolved(chart, 'platform-reviews', list_responses(proposals={'items': props}), {})['rows']], False)
    resolve_widgets(chart, 'platform-reviews', out, {'state': 'rejected'}, 'rejected-list')
    props = [with_decision(cases[1][1]) if x['metadata']['name'] == ex['name'] else x for x in PROPOSALS]
    out = resolved(chart, 'platform-reviews', list_responses(proposals={'items': props}), {'state': 'propen'})
    row = [r for r in out['rows'] if r['name'] == ex['name']][0]
    expect(f, 'PrOpen stays in its own state', (row['phase'], row['phaseColor']), ('PrOpen', 'blue'))

    # An invalid target blocks Open change request (disabled, with its reason); unverified does not.
    inv = copy.deepcopy(base); inv['spec']['target'] = {'repo': 'not a repo', 'path': 'values.yaml'}
    inv.setdefault('status', {})['conditions'] = [{'type': 'TargetResolved', 'status': 'False', 'reason': 'InvalidRepo', 'message': 'not an owner/name repository'}]
    _, w_inv, _ = actions_for(chart, detail_responses(ex['name'], proposal=inv), ex)
    expect(f, 'invalid target: Open change request disabled with its reason', (w_inv['review-proposal-open-pr']['disabled'], w_inv['review-proposal-open-pr']['disabledReasonKey']),
           (True, 'app.reviews.open-pr.blocked-target'))
    out_inv = resolved(chart, 'review-proposal', detail_responses(ex['name'], proposal=inv), ex)
    w_ti = resolve_widgets(chart, 'review-proposal', out_inv, ex, 'target-invalid-alert')['review-proposal-target']
    expect(f, 'the target alert is a warning: it blocks the main action', w_ti['type'], 'warning')
    expect(f, 'the invalid target alert is named by key', (w_ti['titleKey'], w_ti['descriptionKey'], w_ti['descriptionParams']['repo']),
           ('app.reviews.target-invalid.title', 'app.reviews.target-invalid.body', 'not a repo'))
    expect(f, 'invalid target: the page says in a sentence, not only in a tooltip, that no change request can be opened',
           ('cannot be opened from this proposal' in out_inv['targetAlert'], 'Correct it in the change request dialog' in out_inv['targetAlert']), (True, False))
    _, w_ok2, _ = actions_for(chart, detail_responses(ex['name']), ex)
    expect(f, 'a valid target: enabled', w_ok2['review-proposal-open-pr']['disabled'], False)
    mp = {p['label']: p for p in out_inv['facts']}['Model says']
    expect(f, 'the model\'s confidence word is a select value, lower-cased, with the raw word beside it', (mp['valueKey'], mp['valueParams']), ('app.reviews.fact-model-says.value', {'confidence': mp['valueParams']['confidence'], 'level': mp['valueParams']['confidence'].lower()}))
    # The same rule on the platform review list: the card's Open change request is disabled for an invalid target, with the reason.
    first_row = resolved(chart, 'platform-reviews', list_responses(), {})['rows'][0]['name']
    lst_inv = [copy.deepcopy(p) for p in PROPOSALS]
    pick_i = [i for i, p in enumerate(lst_inv) if p['metadata']['name'] == first_row][0]
    lst_inv[pick_i].setdefault('status', {})['conditions'] = [{'type': 'TargetResolved', 'status': 'False', 'reason': 'InvalidRepo', 'message': 'x'}]
    o_lst = resolved(chart, 'platform-reviews', list_responses(proposals={'items': lst_inv}), {})
    flags = {r['name']: r['targetBlocked'] for r in o_lst['rows']}
    blocked = [r['name'] for r in o_lst['rows'] if r['targetBlocked'] == 'true']
    expect(f, 'list: only the invalid-target proposal is blocked', (blocked, sorted(set(r['targetBlocked'] for r in o_lst['rows']))), ([first_row], ['false', 'true']))
    act = [a2 for a2 in chart.get('Listy', 'reviews-cards')['spec']['widgetData']['itemTemplate']['rowActions'] if a2['actionId'] == 'open-pr'][0]
    expect(f, 'list: the card actions are outlined, so Run review now stays the page\'s one primary', [a2.get('type') for a2 in chart.get('Listy', 'reviews-cards')['spec']['widgetData']['itemTemplate']['rowActions']], ['default', 'default'])
    ta = chart.get('Table', 'platform-proposals')['spec']['widgetData']
    expect(f, 'the full table offers the same two actions, on a row that can be decided; Open change request disabled for an invalid target',
           ([(a2['actionId'], a2.get('visibleWhenKey'), a2.get('disabledWhenKey')) for a2 in ta['rowActions']], sorted(ta['actions']['openDrawer'][i]['resourceRefId'] for i in (0, 1))),
           ([('open-pr', 'canDecide', 'targetBlocked'), ('reject', 'canDecide', None)], ['review-open-pr', 'review-reject']))
    expect(f, 'list: the card action reads the flag and says why', (act['disabledWhenKey'], act['disabledReasonKey']), ('targetBlocked', 'app.reviews.open-pr.blocked-target'))
    expect(f, 'earlier proposals say how long ago, as the list does', 'format:"ago"' in chart.get('Table', 'review-proposal-earlier-table')['spec']['widgetDataTemplate'][0]['expression'].replace(' ', ''), True)
    expect(f, 'Reject says it is final', 'cannot be reopened' in chart.get('Paragraph', 'review-reject-intro')['spec']['widgetData']['text'], True)
    wdrawer = resolve_widgets(chart, 'review-proposal', out_for_drawer := resolved(chart, 'review-proposal', detail_responses(ex['name']), ex), ex, 'open-pr-drawer')
    expect(f, 'Open change request drawer previews the change it will commit', [i['resourceRefId'] for i in wdrawer['review-open-pr']['items']][:4],
           ['review-open-pr-intro', 'review-open-pr-facts', 'review-open-pr-preview', 'review-proposal-change-content'])
    # Reject: the exact bodies, with and without a reason, and the target.
    out, w, _ = actions_for(chart, detail_responses(ex['name']), ex)
    act = w['review-reject-form']['actions']['rest'][0]
    expect(f, 'Reject is a merge-patch', act['headers'], ['Content-Type: application/merge-patch+json'])
    body = apply_overrides(act['payload'], act.get('payloadToOverride'), {'reason': 'Alerts here are Alert CRs'})
    expect(f, 'Reject body', body, {'spec': {'decision': {'phase': 'Rejected', 'reason': 'Alerts here are Alert CRs'}}})
    f += decision_problems(body, 'Reject')
    body = apply_overrides(act['payload'], act.get('payloadToOverride'), {})
    expect(f, 'Reject without a reason omits it', body, {'spec': {'decision': {'phase': 'Rejected'}}})
    f += decision_problems(body, 'Reject, no reason')
    expect(f, 'reason is optional, bounded like the CRD',
           (w['review-reject-form']['schema'].get('required'), w['review-reject-form']['schema']['properties']['reason']['maxLength']),
           (None, DECISION['properties']['reason']['maxLength']))
    ref = ref_template(chart, 'Form', 'review-reject-form', 'reject-proposal', out)
    expect(f, 'Reject target', (ref['apiVersion'], ref['resource'], ref['name'], ref['namespace'], ref['verb']),
           ('review.krateo.io/v1alpha1', 'proposals', ex['name'], NS, 'PATCH'))

    # PrOpen: as the second op after the claim, and from the record fallback.
    ops = w['review-open-pr-form']['actions']['rest'][0]['ops']
    body = apply_overrides(ops[1]['payload'], ops[1].get('payloadToOverride'), {'repository': 'o/r', 'file': 'f'})
    expect(f, 'PrOpen body after the claim', body, {'spec': {'decision': {'phase': 'PrOpen', 'claim': 'review-cccc000000000003'}}})
    f += decision_problems(body, 'PrOpen after the claim')
    expect(f, 'the claim op comes first', [o['resourceRefId'] for o in ops], ['create-builder-publish', 'decide-pr-open'])
    out, w, _ = actions_for(chart, detail_responses(ex['name'], claim=claim), ex)
    rec = w['review-proposal-record']['actions']['rest'][0]
    expect(f, 'record fallback body', rec['payload'], {'spec': {'decision': {'phase': 'PrOpen', 'claim': 'review-cccc000000000003'}}})
    f += decision_problems(rec['payload'], 'record fallback')
    expect(f, 'record fallback is a merge-patch', rec['headers'], ['Content-Type: application/merge-patch+json'])
    ref = ref_template(chart, 'Button', 'review-proposal-record', 'record-pr-open', out)
    expect(f, 'record target', (ref['resource'], ref['name'], ref['verb']), ('proposals', ex['name'], 'PATCH'))
    return f


# ---------------------------------------------------------------------------------------------
# The dashboard: layout, facets, states and cards, figures, search, charts, the table view
# ---------------------------------------------------------------------------------------------

# ONE clock for the fixtures, the expectations and the filters: the RESTAction's jq `now` answers NOW
# (tbi.CLOCK), so no hour or day boundary can fall between two readings of the wall clock.
# PLATFORM_REVIEW_NOW (ISO 8601, e.g. 2026-11-29T06:00:00.5Z) pins it to test a boundary.
if os.environ.get('PLATFORM_REVIEW_NOW'):
    NOW = datetime.datetime.fromisoformat(os.environ['PLATFORM_REVIEW_NOW'].replace('Z', '+00:00'))
else:
    NOW = datetime.datetime.now(datetime.timezone.utc)
tbi.CLOCK = NOW.timestamp()
TODAY = NOW.strftime('%Y-%m-%d')
# Decided three hours ago: inside every range, so Merged and Rejected list it.
RECENT = (NOW - datetime.timedelta(hours=3)).strftime('%Y-%m-%dT%H:%M:%SZ')
RKX = ['projects', 'kind', 'repo', 'today', 'q', 'view', 'state', 'range']
MD = {'fmt': 'markdown', 'content': '# notes\n'}
OVP = [
    proposal('p-a1', TODAY + 'T01:00:00Z', 'Alert on kagent upsert failures', kind='Alert', repo='org/obs', subject='s/a1'),
    proposal('p-a2', '2026-11-01T01:00:00Z', 'Alert on pruned fields', kind='Alert', repo='org/obs', subject='s/a2'),
    proposal('p-a3', '2026-10-01T01:00:00Z', 'Exclude cert-manager from expiry', kind='Alert', repo='org/obs', subject='s/a3', phase='PrOpen'),
    proposal('p-a4', '2026-09-01T01:00:00Z', 'Alert on gateway timeouts', kind='Alert', repo='org/agent', subject='s/a4'),
    proposal('p-d1', TODAY + 'T02:00:00Z', 'Document the endpoint Secret', kind='Documentation', repo='org/obs', subject='s/d1', **MD),
    proposal('p-d2', '2026-11-02T00:00:00Z', 'Document trace filters', kind='Documentation', repo='', subject='s/d2', **MD),
    proposal('p-w1', '2026-11-03T00:00:00Z', 'Pod sizing page', kind='Widget', content=FORM, repo='org/portal', subject='s/w1'),
    # superseded: two Alert proposals (a chain onto p-a1), one Documentation
    proposal('p-a0', '2026-08-01T00:00:00Z', 'Alert v0', kind='Alert', repo='org/obs', subject='s/a1', phase='Superseded', superseded_by='p-a1'),
    proposal('p-a00', '2026-07-01T00:00:00Z', 'Alert v00', kind='Alert', repo='org/obs', subject='s/a1', phase='Superseded', superseded_by='p-a0'),
    proposal('p-d0', '2026-08-02T00:00:00Z', 'Doc v0', kind='Documentation', repo='org/obs', subject='s/d1', phase='Superseded', superseded_by='p-d1', **MD),
    # decided, and a historical Refused
    proposal('p-m1', '2026-10-05T00:00:00Z', 'Merged alert', kind='Alert', repo='org/obs', subject='s/m1', phase='Merged',
             decidedAt=RECENT, pullRequest={'url': 'https://github.com/o/r/pull/9', 'number': 9, 'state': 'merged'}),
    proposal('p-r1', '2026-10-06T00:00:00Z', 'Rejected doc', kind='Documentation', repo='org/obs', subject='s/r1', phase='Rejected', reason='no',
             decidedAt=RECENT, **MD),
    proposal('p-x1', '2026-09-28T00:00:00Z', 'Refused alert', phase='Refused'),
]


def ov(chart, extras=None, **over):
    r = list_responses(proposals={'items': OVP}, cronjob=CRONJOB)
    r.update(over)
    ex = extras or {}
    out = resolved(chart, 'platform-reviews', r, ex)
    return out, resolve_widgets(chart, 'platform-reviews', out, ex, f'overview {ex}')


def fcounts(out, key):
    return {v['value']: v['count'] for v in [x for x in out['facets'] if x['key'] == key][0]['values']}


def items(w, name):
    return [i['resourceRefId'] for i in w[name]['items']]


def check_overview_facets(chart):
    f = []
    out, w = ov(chart)
    expect(f, 'kind counts', fcounts(out, 'kind'), {'Alert': 3, 'Documentation': 2, 'Widget': 1})
    expect(f, 'repo counts; a proposal naming none is "(no target repo)"', fcounts(out, 'repo'),
           {'org/obs': 3, 'org/agent': 1, 'org/portal': 1, '(no target repo)': 1})
    expect(f, 'new today counts', fcounts(out, 'today'), {'1': 2, '0': 4})
    expect(f, 'no Confidence facet (Q3)', [x['key'] for x in out['facets']], ['kind', 'repo', 'today'])
    expect(f, 'the bar: Kind, Target repo, New today, the range', items(w, 'reviews-filter-bar'),
           ['reviews-kind', 'reviews-repo', 'reviews-today-toggle', 'reviews-range-group'])
    expect(f, 'the Kind Select', [(o['value'], o['count']) for o in w['reviews-kind']['options']], [('Alert', 3), ('Documentation', 2), ('Widget', 1)])
    expect(f, 'the Kind Select is URL-bound and multiple', (w['reviews-kind']['queryParam'], w['reviews-kind']['mode']), ('kind', 'multiple'))
    out, w = ov(chart, {'kind': 'Alert'})
    expect(f, '?kind=Alert: the kind counts ignore their own filter', fcounts(out, 'kind'), {'Alert': 3, 'Documentation': 2, 'Widget': 1})
    expect(f, '?kind=Alert: the repo counts apply it', fcounts(out, 'repo'), {'org/obs': 2, 'org/agent': 1, 'org/portal': 0, '(no target repo)': 0})
    expect(f, '?kind=Alert: the today counts apply it', fcounts(out, 'today'), {'1': 1, '0': 2})
    expect(f, '?kind=Alert: the rows', [r['name'] for r in out['rows']], ['p-a4', 'p-a2', 'p-a1'])
    # Hidden: one kind over every open proposal; every one new today.
    one = [proposal(f'p-o{i}', TODAY + f'T0{i}:00:00Z', f'Alert {i}', kind='Alert', repo=f'org/{i % 2}', subject=f's/o{i}') for i in range(4)]
    out, w = ov(chart, proposals={'items': one})
    expect(f, 'one kind, all new today: Kind and New today hidden', [(x['key'], x['show']) for x in out['facets']],
           [('kind', False), ('repo', True), ('today', False)])
    expect(f, 'the bar: Target repo and the range', items(w, 'reviews-filter-bar'), ['reviews-repo', 'reviews-range-group'])
    out, w = ov(chart, {'kind': 'Alert'}, proposals={'items': one})
    expect(f, 'a hidden facet shows while applied', items(w, 'reviews-filter-bar'), ['reviews-kind', 'reviews-repo', 'reviews-range-group'])
    out, w = ov(chart, {'state': 'merged'})
    expect(f, '?state=merged: the facets count the merged ones', fcounts(out, 'kind'), {'Alert': 1})
    return f


def check_overview_layout(chart):
    f = []
    out, w = ov(chart)
    expect(f, 'the page', items(w, 'page-reviews'), ['reviews-page-header', 'reviews-status', 'reviews-toolbar', 'reviews-stats', 'reviews-main'])
    hdr = w['reviews-page-header']
    expect(f, 'header: the subtitle is only the oldest waiting, its buttons kept', (hdr.get('subtitleKey'), items(w, 'reviews-header-actions')),
           ('app.reviews.header.oldest', ['reviews-ask-agentiko', 'reviews-run-now']))
    expect(f, 'the toolbar: the filters left, the search in a quarter, stacked when narrow',
           [(i['resourceRefId'], i['size'], i['xs'], i['lg']) for i in w['reviews-toolbar']['items']],
           [('reviews-filter-bar', 18, 24, 18), ('reviews-search-wrap', 6, 24, 6)])
    expect(f, 'the filters: Kind, Target repo, New today, the time range', items(w, 'reviews-filter-bar'),
           ['reviews-kind', 'reviews-repo', 'reviews-today-toggle', 'reviews-range-group'])
    expect(f, 'the time range: its label and the URL-bound switch', (items(w, 'reviews-range-group'), w['reviews-range-label']['text']),
           (['reviews-range-label', 'reviews-range'], 'Decided in the last'))
    r = w['reviews-range']
    expect(f, 'the range: ?range=, 24h 7d 30d, 7d when absent',
           (r['queryParam'], [o['value'] for o in r['options']], r['defaultValue'], r['ariaLabel']), ('range', ['24h', '7d', '30d'], '7d', 'Time range'))
    expect(f, 'the search wrap holds the search', items(w, 'reviews-search-wrap'), ['reviews-search'])
    s = w['reviews-search']
    expect(f, 'the search writes ?q= on Enter, at the standard size', (s['queryParam'], s['allowClear'], s['size'], s['placeholder']),
           ('q', True, 'middle', 'Search proposals · press Enter'))
    expect(f, 'two thirds and one third, stacked when narrow',
           [(i['resourceRefId'], i['size'], i['xs'], i['lg']) for i in w['reviews-main']['items']],
           [('reviews-list-card', 16, 24, 16), ('reviews-side', 8, 24, 8)])
    card = w['reviews-list-card']
    expect(f, 'the proposals card: state chips, the cards, the superseded line; Summary | Full list top right',
           (card['title'], card['titleVariant'], items(w, 'reviews-list-card'), card['extraRefId']),
           ('Proposals', 'eyebrow', ['reviews-state-chips', 'reviews-cards', 'reviews-superseded'], 'reviews-view'))
    v = w['reviews-view']
    expect(f, 'the view: Summary | Full list on ?view=, Summary when absent',
           (v['queryParam'], [(o['value'], o['label']) for o in v['options']], v['defaultValue']),
           ('view', [('summary', 'Summary'), ('table', 'Full list')], 'summary'))
    expect(f, 'the charts', items(w, 'reviews-side'), ['reviews-trend-card', 'reviews-by-state-card', 'reviews-by-kind-card', 'reviews-runs-card'])
    expect(f, 'each chart in an eyebrow card', [(w[c]['title'], w[c]['titleVariant'], items(w, c)) for c in items(w, 'reviews-side')],
           [('Proposed vs decided', 'eyebrow', ['reviews-trend']), ('By state', 'eyebrow', ['reviews-by-state']),
            ('Waiting, by kind', 'eyebrow', ['reviews-by-kind']), ('Recent runs', 'eyebrow', ['reviews-runs'])])
    tpl = w['reviews-state-chips']['itemTemplate']
    expect(f, 'reviews-state-chips: chips that navigate', (tpl['rowVariant'], tpl['navigateTo']), ('chip', '{route}'))
    out, w = ov(chart, {'view': 'table'})
    expect(f, '?view=table: the Full list instead of the cards', items(w, 'reviews-list-card'),
           ['reviews-state-chips', 'platform-proposals', 'reviews-superseded'])
    out, w = ov(chart, {'kind': 'Alert'})
    expect(f, 'a filter applied: its chips under the toolbar', items(w, 'page-reviews'),
           ['reviews-page-header', 'reviews-status', 'reviews-toolbar', 'reviews-active-filters', 'reviews-stats', 'reviews-main'])
    out, w = ov(chart, proposals={'items': []}, runs={'items': []})
    expect(f, 'nothing at all: the trend alone, the empty line', (items(w, 'reviews-side'), items(w, 'reviews-list-card'), w['reviews-empty']['text']),
           (['reviews-trend-card'], ['reviews-state-chips', 'reviews-empty'], 'There are no proposals.'))
    return f


CARD_COLOURS = {'Proposed': 'gray', 'PrOpen': 'blue', 'Merged': 'gray', 'Rejected': 'gray', 'Failed': 'red'}
RUN_COLOURS = {'Completed': 'gray', 'PartiallyCompleted': 'orange', 'Running': 'blue', 'Pending': 'gray', 'Failed': 'red'}


def check_overview_figures(chart):
    f = []
    out, w = ov(chart)
    expect(f, 'the five figures, no confidence (Q3)', [(t['title'], t['value'], re.sub(r'\{age:[^}]*\}', '{age}', t['detail']), t['tone']) for t in w['reviews-stats']['dataSource']], [
        ('Waiting for a decision', '6', 'oldest waiting: {age}', 'Proposed'), ('Change request open', '1', 'waiting for its merge', 'PrOpen'),
        ('Merged', '1', 'decided in the last 7 days', 'Merged'), ('Rejected', '1', 'decided in the last 7 days', 'Rejected'),
        ('Last run (all kinds)', 'Completed', 'rr-20260929-1933 · 2026-09-29 19:33 UTC', 'Completed')])
    tpl = w['reviews-stats']['itemTemplate']
    cmap = w['reviews-cards']['itemTemplate']['color']['map']
    expect(f, 'statistic tiles', (tpl['rowVariant'], tpl['primaryText'], tpl['secondaryText'], tpl['subPrimaryText']),
           ('statistic', '{title}', '{value}', '{detail}'))
    expect(f, 'the strip takes colour and border from the data (portal.tileDefs)', (tpl['color'], tpl.get('highlight')),
           ({'value': '{color}'}, '{highlight}'))
    expect(f, 'a proposal waiting is work, not a fault: the four proposal figures neutral at any count; a completed run too',
           [(t['value'], t['color'], t['highlight']) for t in w['reviews-stats']['dataSource']],
           [('6', '', False), ('1', '', False), ('1', '', False), ('1', '', False), ('Completed', '', False)])
    expect(f, 'the cards\' colours are the table\'s Status tag (rv_phase_color)', cmap, CARD_COLOURS)
    expect(f, 'the run rows are rv_run_color', w['reviews-runs']['itemTemplate']['color']['map'], RUN_COLOURS)
    out, w = ov(chart, {'kind': 'Alert'})
    expect(f, '?kind=Alert: the figures count the filtered set, the last run every kind\'s',
           [t['value'] for t in w['reviews-stats']['dataSource']], ['3', '1', '1', '0', 'Completed'])
    expect(f, '?kind=Alert: the header counter stays every proposal waiting for a decision', w['reviews-page-header']['counter'], 6)
    out, w = ov(chart, runs={'items': [RUNS[2]]})
    last = lambda w: (w['reviews-stats']['dataSource'][-1]['color'], w['reviews-stats']['dataSource'][-1]['highlight'])
    expect(f, 'a failed last run: red (its run row\'s colour), highlighted', last(w), (RUN_COLOURS['Failed'], True))
    out, w = ov(chart, runs={'items': [RUNS[1]]})
    expect(f, 'a partial last run: orange (its run row\'s colour), highlighted', last(w), (RUN_COLOURS['PartiallyCompleted'], True))
    out, w = ov(chart, runs='ERROR:dial tcp: i/o timeout')
    expect(f, 'runs unread: "—", in orange, highlighted', w['reviews-stats']['dataSource'][-1],
           {'title': 'Last run (all kinds)', 'titleKey': 'app.reviews.stats.last-run', 'value': '', 'detail': 'could not be read', 'detailKey': 'app.reviews.stats.unread', 'tone': 'unread', 'route': '',
            'color': 'orange', 'highlight': True})
    out, w = ov(chart, runs={'items': []})
    expect(f, 'no run yet: "—", said, neutral', w['reviews-stats']['dataSource'][-1],
           {'title': 'Last run (all kinds)', 'titleKey': 'app.reviews.stats.last-run', 'value': '', 'detail': 'no review has run yet', 'detailKey': 'app.reviews.stats.no-run', 'tone': 'none', 'route': '',
            'color': '', 'highlight': False})
    expect(f, 'the tiles navigate to their route', tpl.get('navigateTo'), '{route}')
    ex = {'q': 'a', 'view': 'table', 'range': '30d', 'kind': 'Alert', 'today': '1', 'state': 'merged'}
    out, w = ov(chart, ex)
    chip = {c['label']: c['route'] for c in out['stateChips']}
    expect(f, 'a state tile routes as its state chip (q, view, range, kind, today kept); the last run opens its run',
           [(t['title'], t['route']) for t in w['reviews-stats']['dataSource']],
           [('Waiting for a decision', chip['Waiting for a decision']), ('Change request open', chip['Change request open']), ('Merged', chip['Merged']),
            ('Rejected', chip['Rejected']), ('Last run (all kinds)', '/reviews/runs/rr-20260929-1933')])
    expect(f, 'the routes keep every param', chip['Change request open'], '/reviews?kind=Alert&today=1&q=a&view=table&state=propen&range=30d')
    out, _ = ov(chart, {}, proposals={'items': []})
    expect(f, 'a state at 0 is still a link', [t['route'] for t in out['stats']][:4],
           ['/reviews', '/reviews?state=propen', '/reviews?state=merged', '/reviews?state=rejected'])
    for rng, merged, rejected in (('24h', '1', '0'), ('7d', '1', '1'), ('30d', '2', '2')):
        o, w = timed(chart, {'range': rng})
        text = {'24h': 'decided in the last 24 hours', '7d': 'decided in the last 7 days', '30d': 'decided in the last 30 days'}[rng]
        expect(f, f'{rng}: Merged and Rejected in the range', [(t['value'], t['detail']) for t in o['stats'][2:4]],
               [(merged, text), (rejected, text)])
        expect(f, f'{rng}: Waiting and Change request open are now', [t['value'] for t in o['stats'][:2]], ['3', '1'])
    # A tile, its chip and the list it opens agree: Merged and Rejected list only what was decided in
    # the range (decidedAt, as the tile reads it), on the cards and on the Full list. A merge with no
    # readable decidedAt is in no range. Waiting and Change request open are current states: they agree too.
    undated = proposal('p-tm3', iso(40 * DAY), 'Merged, no date', subject='t/m3', phase='Merged')
    want = {'24h': {'merged': ['p-tm1'], 'rejected': []}, '7d': {'merged': ['p-tm1'], 'rejected': ['p-tr1']},
            '30d': {'merged': ['p-tm1', 'p-tm2'], 'rejected': ['p-tr1', 'p-tr2']}}
    tiles = {'proposed': 'Waiting for a decision', 'propen': 'Change request open', 'merged': 'Merged', 'rejected': 'Rejected'}
    chips = {'proposed': 'Waiting for a decision', 'propen': 'Change request open', 'merged': 'Merged', 'rejected': 'Rejected'}
    for rng in ('24h', '7d', '30d'):
        for state in tiles:
            got = {}
            for view in ('', 'table'):
                ex = {'range': rng, 'state': state, 'view': view}
                o, w = ov(chart, ex, proposals={'items': TIMED + [undated]}, runs={'items': TIMED_RUNS})
                tile = [t for t in w['reviews-stats']['dataSource'] if t['title'] == tiles[state]][0]
                chip = [c for c in w['reviews-state-chips']['dataSource'] if c['label'] == chips[state]][0]
                listed = ([cells(r)['name']['stringValue'] for r in w['platform-proposals']['dataSource']] if view
                          else [c['name'] for c in w['reviews-cards']['dataSource']]) if o['matched'] else []
                got[view or 'cards'] = (tile['value'], chip['count'], sorted(listed))
            if state in want[rng]:
                names = want[rng][state]
                expect(f, f'{rng} {state}: tile == chip == cards == table, decided in the range only', got,
                       {v: (str(len(names)), len(names), names) for v in ('cards', 'table')})
            else:
                n = got['cards'][1]
                expect(f, f'{rng} {state}: tile == chip == cards == table', [(a, b, len(c)) for a, b, c in got.values()],
                       [(str(n), n, n)] * 2)
    return f


def check_overview_states_and_cards(chart):
    f = []
    out, w = ov(chart, {'projects': 'team-a'})
    expect(f, 'the state chips: Waiting for a decision first and active (one state per chip), each counting every proposal the filters match',
           [(c['label'], c['count'], c['active'], c['route']) for c in w['reviews-state-chips']['dataSource']],
           [('Waiting for a decision', 6, True, '/reviews?projects=team-a'),
            ('Change request open', 1, False, '/reviews?projects=team-a&state=propen'), ('Merged', 1, False, '/reviews?projects=team-a&state=merged'),
            ('Rejected', 1, False, '/reviews?projects=team-a&state=rejected'), ('Failed', 0, False, '/reviews?projects=team-a&state=failed'),
            ('All', 9, False, '/reviews?projects=team-a&state=all')])
    expect(f, 'Waiting for a decision: grouped by finding, oldest first', [r['name'] for r in out['rows']],
           ['p-a4', 'p-a2', 'p-d2', 'p-w1', 'p-a1', 'p-d1'])
    c = [x for x in w['reviews-cards']['dataSource'] if x['title'] == 'Document the endpoint Secret'][0]
    expect(f, 'a card: title, phase, kind, target, the finding, the day, what it replaces',
           (c['title'], c['phaseLabel'], c['kind'], c['target'], c['body'].startswith('proposed {ago:' + TODAY) and c['body'].endswith('replaces 1 earlier · s/d1'), c['cta'], c['canDecide']),
           ('Document the endpoint Secret', 'Waiting for a decision', 'Documentation', 'org/obs', True, 'Open proposal', 'true'))
    expect(f, 'the card says its evidence count', c['evidenceCount'], 3)
    # A card names what a person reads by catalog key: the kind, and each check that did not pass (as a value of the
    # body message, since a param cannot be translated). A kind or phase outside the known ones carries no key and shows raw.
    expect(f, 'a card names its kind, its line and its check pill by key', (c['kindKey'], c['bodyKey'], c['checkKey'], c['checkParams'], c['checkColor']),
           ('app.reviews.proposal-kind.documentation', 'app.reviews.card.body-figures', 'app.reviews.card.checks', {'kindCheck': 'na', 'targetCheck': 'none'}, 'gray'))
    expect(f, 'the check pill is the card\'s extraTag, its words by key', (w['reviews-cards']['itemTemplate']['extraTag'].get('textKeyField'), w['reviews-cards']['itemTemplate']['extraTag'].get('textParamsField')), ('checkKey', 'checkParams'))
    expect(f, 'the check is out of the line, the figures come before the subject', c['body'].startswith('proposed {ago:') and 'Kind check' not in c['body'], True)
    expect(f, 'every proposal kind the CRD allows has a key', sorted({x['kindKey'] for x in w['reviews-cards']['dataSource'] if x['kindKey']}),
           sorted({'app.reviews.proposal-kind.' + x['kind'].lower() for x in w['reviews-cards']['dataSource'] if x['kind'] in ('Alert', 'Widget', 'Prompt', 'Policy', 'Documentation')}))
    unk = copy.deepcopy(OVP[0]); unk['spec']['kind'] = 'Brandnew'; unk['metadata']['name'] = 'p-unk'
    unk_cards = ov(chart, {'projects': 'team-a'}, proposals={'items': [unk]})[1]['reviews-cards']['dataSource']
    expect(f, 'a kind the chart does not know shows as it is, with no key', [(x['kind'], x['kindKey']) for x in unk_cards], [('Brandnew', None)])
    for ph, key in (('Pending', 'pending'), ('Running', 'running'), ('Completed', 'completed'), ('PartiallyCompleted', 'partially-completed'), ('Failed', 'failed')):
        run = {'metadata': {'name': 'rr-x', 'creationTimestamp': '2026-09-30T02:00:00Z'}, 'status': {'phase': ph, 'startedAt': '2026-09-30T02:00:03Z'}}
        last = ov(chart, {}, runs={'items': [run]})[1]['reviews-stats']['dataSource'][-1]
        expect(f, f'last run {ph}: the value is named by key', (last['value'], last['valueKey']), (ph, 'app.reviews.run-phase.' + key))
    tpl = w['reviews-cards']['itemTemplate']
    expect(f, 'the kind slot reads its words from the item\'s kindKey (kind is not a translatable stem, so the slot says it)', tpl.get('subPrimaryTextKeyField'), 'kindKey')
    expect(f, 'a card opens the proposal', (tpl['rowVariant'], tpl['navigateTo'], tpl['cardCta'], tpl['secondaryText'], tpl['color']['value']),
           ('card', '/reviews/proposals/{name}', 'Open proposal', '{label}', '{phase}'))
    expect(f, 'a Change request open card says so, in blue', [(x['phaseLabel'], tpl['color']['map'][x['phase']], x['canDecide']) for x in ov(chart, {'state': 'propen'})[1]['reviews-cards']['dataSource'] if x['name'] == 'p-a3'],
           [('Change request open', 'blue', 'false')])
    expect(f, 'every row\'s phaseColor is its card colour', all(tpl['color']['map'][r['phase']] == r['phaseColor'] for r in out['rows']), True)
    expect(f, 'no confidence on a card (Q3)', 'onfidence' in json.dumps(w['reviews-cards']), False)
    for ex, want in (({'state': 'propen'}, ['p-a3']), ({'state': 'MERGED'}, ['p-m1']), ({'state': 'rejected'}, ['p-r1']),
                     ({'state': 'proposed', 'kind': 'Alert'}, ['p-a4', 'p-a2', 'p-a1'])):
        expect(f, f'{ex}: the rows', [r['name'] for r in ov(chart, ex)[0]['rows']], want)
    out, w = ov(chart, {'state': 'all'})
    expect(f, 'All: every state', (out['matched'], [c['active'] for c in out['stateChips']][-1]), (9, True))
    out, w = ov(chart, {'state': 'bogus'})
    expect(f, 'an unknown state lists nothing, the chips still drawn, none active',
           (out['rows'], len(out['stateChips']), any(c['active'] for c in out['stateChips']), w['reviews-empty']['text']),
           ([], 6, False, 'No proposal is in this state.'))
    out, w = ov(chart, {'state': 'failed'})
    expect(f, 'an empty state: said', (items(w, 'reviews-list-card')[:2], w['reviews-empty']['text']),
           (['reviews-state-chips', 'reviews-empty'], 'No proposal failed.'))
    out, w = ov(chart, {'kind': 'Alert'})
    expect(f, 'superseded under the filter: the two Alert ones', (out['supersededInView'], w['reviews-superseded']['textParams']),
           (2, {'superseded': 2, 'inView': 'yes', 'refused': 1, 'both': 'yes'}))
    many = [proposal(f'p-m{i:02d}', f'2026-10-{i + 1:02d}T00:00:00Z', f'Alert {i}', subject=f's/m{i}') for i in range(30)]
    out, w = ov(chart, proposals={'items': many})
    expect(f, 'past 24: the first 24 as cards, a line for the rest', (len(w['reviews-cards']['dataSource']), out['more'],
           items(w, 'reviews-list-card'), (w['reviews-more']['text'], w['reviews-more']['textKey'], w['reviews-more']['textParams'])),
           (24, 6, ['reviews-state-chips', 'reviews-cards', 'reviews-more'], ('24 of 30 are shown here, 8 to a page. The Full list has all 30.', 'app.reviews.more.sentence', {'shown': 24, 'perPage': 8, 'total': 30})))
    out, w = ov(chart, {'view': 'table'}, proposals={'items': many})
    expect(f, 'the Full list has all of them', len(w['platform-proposals']['dataSource']), 30)
    return f


def check_overview_search(chart):
    f = []
    out, w = ov(chart, {'q': '  DOCUMENT '})
    expect(f, 'case-insensitive, trimmed: title, subject or kind', (out['q'], [r['name'] for r in out['rows']]), ('DOCUMENT', ['p-d2', 'p-d1']))
    expect(f, 'the facet counts follow it', fcounts(out, 'kind'), {'Alert': 0, 'Documentation': 2, 'Widget': 0})
    expect(f, 'the state counts follow it', [(c['label'], c['count']) for c in out['stateChips']],
           [('Waiting for a decision', 2), ('Change request open', 0), ('Merged', 0), ('Rejected', 1), ('Failed', 0), ('All', 3)])
    expect(f, 'the figures follow it', [t['value'] for t in out['stats'][:2]], ['2', '0'])
    expect(f, 'the charts follow it', (out['byState'], [k['name'] for k in out['byKind']]),
           ([{'state': 'Waiting for a decision', 'count': 2}, {'state': 'Rejected', 'count': 1}], ['Documentation']))
    expect(f, 'every route keeps it, trimmed', (out['stateChips'][1]['route'], out['byKind'][0]['href']),
           ('/reviews?q=DOCUMENT&state=propen', '/reviews?kind=Documentation&q=DOCUMENT'))
    expect(f, 'the range and the view are URL-bound switches: no routes built', ('viewChips' in out, 'rangeChips' in out), (False, False))
    href, prompt = ask(out['askHref'])
    expect(f, 'Ask Agentiko keeps it and says the view is searched', (href, '(search "DOCUMENT")' in prompt), ('/reviews?q=DOCUMENT', True))
    expect(f, 'the active search is a removable chip, then Clear all',
           [(c['label'], c['href'], c.get('removable', False)) for c in out['chips']],
           [('Search: DOCUMENT', '/reviews', True), ('Clear all', '/reviews', False)])
    expect(f, 'the chips are catalog messages with their parts',
           [(c['labelKey'], c.get('labelParams')) for c in out['chips']], [('app.shared.filters.search', {'q': 'DOCUMENT'}), ('app.shared.filters.clear-all', None)])
    with_kind = ov(chart, {'q': 'document', 'kind': 'Documentation'})[0]
    expect(f, 'beside a facet chip: the facet, the search, then Clear all',
           [(c['label'], c['href']) for c in with_kind['chips']],
           [('Kind: Documentation', '/reviews?q=document'), ('Search: document', '/reviews?kind=Documentation'), ('Clear all', '/reviews')])
    expect(f, 'by target repo too', [r['name'] for r in ov(chart, {'q': 'org/portal'})[0]['rows']], ['p-w1'])
    out, w = ov(chart, {'q': 'zzz'})
    expect(f, 'nothing matches: said', (items(w, 'reviews-list-card')[:2], w['reviews-empty']['text']),
           (['reviews-state-chips', 'reviews-empty'], 'No proposal matches "zzz".'))
    expect(f, 'nothing matches: the prompt says so, not "no proposals"', ask(out['askHref'])[1].startswith(
        'None of the 6 nightly-review proposals waiting for a decision is in the view on screen (search "zzz").'), True)
    out, w = ov(chart, {'kind': 'Policy'})
    expect(f, 'a filter matching nothing: said', w['reviews-empty']['text'], 'No proposal matches these filters.')
    return f


def iso(delta):
    return (NOW - delta).strftime('%Y-%m-%dT%H:%M:%SZ')


H, DAY = datetime.timedelta(hours=1), datetime.timedelta(days=1)
TIMED = [
    proposal('p-t1', iso(2 * H), 'Two hours old', subject='t/1'),
    proposal('p-t2', iso(30 * H), 'Thirty hours old', kind='Widget', content=FORM, subject='t/2'),
    proposal('p-t3', iso(3 * DAY), 'Three days old', subject='t/3', phase='PrOpen'),
    proposal('p-t4', iso(10 * DAY), 'Ten days old', subject='t/4'),
    # decided: merged 5 h and 12 d ago (the service's status.decidedAt; the PrOpen decision before it
    # must not count), rejected 2 d and 20 d ago (spec.decision); all proposed 40 d ago.
    proposal('p-tm1', iso(40 * DAY), 'Merged recently', subject='t/m1', phase='Merged', decidedAt=iso(5 * H)),
    proposal('p-tm2', iso(40 * DAY), 'Merged earlier', subject='t/m2', phase='Merged', decidedAt=iso(12 * DAY)),
    proposal('p-tr1', iso(40 * DAY), 'Rejected recently', subject='t/r1', phase='Rejected'),
    proposal('p-tr2', iso(40 * DAY), 'Rejected earlier', subject='t/r2', phase='Rejected'),
]
TIMED[4]['spec']['decision'] = {'phase': 'PrOpen', 'claim': 'review-tm1', 'decidedAt': iso(35 * DAY)}
TIMED[6]['spec']['decision'] = {'phase': 'Rejected', 'decidedAt': iso(2 * DAY)}
TIMED[7]['spec']['decision'] = {'phase': 'Rejected', 'decidedAt': iso(20 * DAY)}
TIMED_RUNS = [run('rr-t1', 'Failed', iso(1 * H), iso(1 * H)), run('rr-t2', 'Completed', iso(1 * DAY), iso(1 * DAY)),
              run('rr-t3', 'Failed', iso(4 * DAY), iso(4 * DAY))]


def timed(chart, extras=None):
    return ov(chart, extras, proposals={'items': TIMED}, runs={'items': TIMED_RUNS})


def check_overview_trend_and_charts(chart):
    f = []
    out0, w0 = ov(chart, {'state': 'all'})
    expect(f, 'every state the pie draws and every series the trend draws has a legend entry by key (the data keeps the raw value)',
           ({x['state'] for x in out0['byState']} <= {l['value'] for l in w0['reviews-by-state']['legendLabels']},
            {x['series'] for x in out0['trend']} <= {l['value'] for l in w0['reviews-trend']['legendLabels']},
            all(l['labelKey'] for l in w0['reviews-by-state']['legendLabels'] + w0['reviews-trend']['legendLabels'])), (True, True, True))
    expect(f, 'the open-by-kind bars name each kind by key', [(x['name'], x['nameKey']) for x in out0['byKind']][:1],
           [(out0['byKind'][0]['name'], 'app.reviews.proposal-kind.' + out0['byKind'][0]['name'].lower())])
    for rng, unit, n, want in (('24h', 'hour', 24, (1, 1, 1)), ('7d', 'day', 7, (3, 2, 2)), ('30d', 'day', 30, (4, 4, 2))):
        o, w = timed(chart, {'range': rng})
        by = {s: [p for p in o['trend'] if p['series'] == s] for s in ('Proposed', 'Decided', 'Runs failed')}
        size = 3600 if unit == 'hour' else 86400
        expect(f, f'{rng}: one point per bucket and series, per {unit}', ([len(v) for v in by.values()], o['trendUnit']), ([n] * 3, unit))
        pts = by['Proposed']
        expect(f, f'{rng}: the buckets are consecutive and end now',
               ({b['t'] - a['t'] for a, b in zip(pts, pts[1:])}, pts[-1]['t'] <= NOW.timestamp() < pts[-1]['t'] + size), ({size}, True))
        expect(f, f'{rng}: proposed, decided and failed runs in the range', tuple(sum(p['v'] for p in v) for v in by.values()), want)
        lc = w['reviews-trend']
        expect(f, f'{rng}: the chart', (lc['xTimeUnit'], lc['xField'], lc['yField'], lc['colorField'], len(lc['data'])), (unit, 't', 'v', 'series', 3 * n))
        expect(f, f'{rng}: a bar chart', chart.get('BarChart', 'reviews-trend')['kind'], 'BarChart')
        f += counts.problems(f'{rng}: Proposed vs decided', lc, title='count',
                             colors={'Proposed': CARD_COLOURS['Proposed'], 'Decided': 'blue', 'Runs failed': RUN_COLOURS['Failed']},
                             resolve_rows=lambda rows, o=o, rng=rng: tbi.resolved_widget(chart, 'BarChart', 'reviews-trend', dict(o, trend=rows), {'range': rng},
                                                                                       f'BarChart reviews-trend ({rng}, counts)')['spec']['widgetData'])
    # A decision is blue, not Merged's gray, which is Proposed's line.
    expect(f, 'the trend\'s lines have a colour each', w['reviews-trend']['colorMap'],
           {'Proposed': CARD_COLOURS['Proposed'], 'Decided': 'blue', 'Runs failed': RUN_COLOURS['Failed']})
    o, w = timed(chart, {'range': '1y'})
    expect(f, 'an unknown range is 7d', (o['range'], o['trendUnit'], len(o['trend'])), ('7d', 'day', 21))
    out, w = ov(chart)
    pie = w['reviews-by-state']
    expect(f, 'by state: a slice per state with proposals', pie['data'],
           [{'state': 'Waiting for a decision', 'count': 6}, {'state': 'Change request open', 'count': 1}, {'state': 'Merged', 'count': 1}, {'state': 'Rejected', 'count': 1}])
    # A donut is read by telling its slices apart (audit finding 55): the cards and the table paint Proposed, Merged and
    # Rejected one gray, so each state has a hue of its own here, and no two states share one.
    expect(f, 'by state: a hue of its own per state', pie['colorMap'],
           {'Waiting for a decision': 'violet', 'Change request open': 'blue', 'Merged': 'green', 'Rejected': 'gray', 'Failed': 'red'})
    expect(f, 'by state: no two states share a colour', len(set(pie['colorMap'].values())), len(pie['colorMap']))
    out, w = ov(chart, {'projects': 'team-a', 'kind': 'Alert', 'state': 'merged'})
    expect(f, 'open by kind: every filter but kind, a bar against the largest, a row opens that kind\'s open ones',
           [(k['name'], k['count'], k['percent'], k['href']) for k in w['reviews-by-kind']['dataSource']],
           [('Alert', 3, 100, '/reviews?projects=team-a&kind=Alert'), ('Documentation', 2, 66, '/reviews?projects=team-a&kind=Documentation'),
            ('Widget', 1, 33, '/reviews?projects=team-a&kind=Widget')])
    tpl = w['reviews-by-kind']['itemTemplate']
    expect(f, 'open by kind: bars that navigate', (tpl['navigateTo'], tpl['bar']['percent'], tpl['bar']['label']), ('{href}', '{percent}', '{count}'))
    out, w = ov(chart, proposals={'items': [p for p in OVP if p['status']['phase'] not in ('Proposed', 'PrOpen')]})
    expect(f, 'no open proposal: no by-kind card', 'reviews-by-kind-card' in items(w, 'reviews-side'), False)
    return f


def check_full_list_shows_all(chart):
    f = []
    act = lambda o: [c['label'] for c in o['stateChips'] if c['active']]
    out, w = ov(chart, {'view': 'table'})
    allN = [c['count'] for c in out['stateChips'] if c['label'] == 'All'][0]
    expect(f, 'Full list with no ?state shows every proposal', (out['state'], out['matched'], len(w['platform-proposals']['dataSource'])), ('all', allN, allN))
    expect(f, 'Full list with no ?state: All is the active chip', act(out), ['All'])
    out, w = ov(chart, {})
    expect(f, 'Summary with no ?state defaults to Waiting for a decision', (out['state'], act(out)), ('proposed', ['Waiting for a decision']))
    out, w = ov(chart, {'view': 'table', 'state': 'proposed'})
    expect(f, 'Full list with ?state=proposed: the picked state applies and is active',
           (act(out), out['matched']), (['Waiting for a decision'], [c['count'] for c in out['stateChips'] if c['label'] == 'Waiting for a decision'][0]))
    _, prompt = ask(ov(chart, {'view': 'table'})[0]['askHref'])
    expect(f, 'Ask Agentiko on the Full list names the state on screen (All), not the open ones', prompt.startswith(
        'Review the nightly-review proposals in the view on screen (state: All): '), True)
    chips = {c['label']: c['route'] for c in ov(chart, {'view': 'table'})[0]['stateChips']}
    expect(f, 'Full list: the Waiting chip names its state, the All chip is the default and leaves it out',
           (chips['Waiting for a decision'], chips['All']), ('/reviews?view=table&state=proposed', '/reviews?view=table'))
    return f


def check_overview_today_and_table(chart):
    f = []
    out, w = ov(chart, {'projects': 'team-a'})
    expect(f, 'New today: a chip with its count, writing ?today=1', w['reviews-today-toggle']['dataSource'],
           [{'label': 'New today', 'labelKey': 'app.reviews.filters.new-today', 'count': 2, 'active': False, 'href': '/reviews?projects=team-a&today=1'}])
    out, w = ov(chart, {'projects': 'team-a', 'today': '1'})
    expect(f, '?today=1: the proposals of today', [r['name'] for r in out['rows']], ['p-a1', 'p-d1'])
    expect(f, '?today=1: the chip active, removing it', w['reviews-today-toggle']['dataSource'][0],
           {'label': 'New today', 'labelKey': 'app.reviews.filters.new-today', 'count': 2, 'active': True, 'href': '/reviews?projects=team-a'})
    expect(f, '?today=1: an applied-filter chip too', [c['label'] for c in out['chips']], ['New today: yes', 'Clear all'])
    ex = {'projects': 'team-a', 'kind': 'Alert', 'view': 'table', 'range': '30d'}
    out, w = ov(chart, ex)
    expect(f, '?view=table with no ?state: the table holds what the filters match, every state (p-m1 is Merged)', [cells(r)['name']['stringValue'] for r in w['platform-proposals']['dataSource']],
           ['p-a1', 'p-a2', 'p-m1', 'p-a3', 'p-a4'])
    href, prompt = ask(ov(chart, dict(ex, view='', range=''))[0]['askHref'])
    expect(f, 'Ask Agentiko keeps every filter param', href, '/reviews?projects=team-a&kind=Alert')
    expect(f, 'and the prompt names the view', prompt,
           'Help me work through the nightly-review proposals waiting for a decision in the view on screen (Kind: Alert): 3 of 6 waiting for a decision — '
           '1. "Alert on gateway timeouts" (Alert, Waiting for a decision) 2. "Alert on pruned fields" (Alert, Waiting for a decision) '
           '3. "Alert on kagent upsert failures" (Alert, Waiting for a decision). '
           'The last review run is rr-20260929-1933 (Completed, started 2026-09-29 19:33 UTC). '
           'Check each against the platform\'s telemetry, and say which I should act on first, which to reject, and why.')
    o_all, w_all = ov(chart, ex)
    expect(f, 'the prompt counts what the page counts: its total is the header counter, the same proposals the first figure counts',
           (f' of {w_all["reviews-page-header"]["counter"]} waiting for a decision' in prompt, 'open' in prompt.split('—')[0]), (True, False))
    href, prompt = ask(ov(chart, {'state': 'merged', 'range': '24h'})[0]['askHref'])
    expect(f, 'a decided state: kept, and the prompt reviews it', (href, prompt.startswith(
        'Review the nightly-review proposals in the view on screen (state: Merged in the last 24 hours): 1 of 9 — 1. "Merged alert" (Alert, Merged).')),
        ('/reviews?state=merged&range=24h', True))
    _, prompt = ask(ov(chart, {'kind': 'Policy', 'today': '1'})[0]['askHref'])
    expect(f, 'an empty view: said, with the filter', prompt,
           'None of the 6 nightly-review proposals waiting for a decision is in the view on screen (Kind: Policy; new today). '
           'The last review run is rr-20260929-1933 (Completed, started 2026-09-29 19:33 UTC). Tell me whether that filter hides anything I should look at.')
    names = []
    for d in chart.docs:
        n = d.get('metadata', {}).get('name', '')
        if d.get('apiVersion', '').startswith('widgets.templates.krateo.io/') and (n.startswith('reviews-') or n in ('page-reviews', 'platform-proposals')):
            names.append(n)
            expect(f, f'{d["kind"]} {n} declares every filter key', d['spec'].get('keyExtras'), RKX)
    expect(f, 'the new widgets are among them', {'reviews-toolbar', 'reviews-stats', 'reviews-main', 'reviews-side', 'reviews-trend',
           'reviews-by-state', 'reviews-by-kind', 'reviews-runs', 'reviews-cards', 'reviews-range', 'reviews-view'} - set(names), set())
    expect(f, 'the page root names them', chart.get('Flex', 'page-reviews')['metadata']['annotations'].get('krateo.io/filter-keys'), ','.join(RKX))
    return f

def check_a_refused_right_greys_the_decisions(chart):
    """An explicit no greys Open change request, Reject and Record with the reason, on the page, in the table and on the cards; an allowed or unanswered review changes nothing."""
    f = []
    ex, key = {'name': 'p-cccc000000000003'}, 'app.reviews.decide.denied'
    no, yes = [{'allowed': False}], [{'allowed': True}]
    for label, over, open_no, reject_no in (('refused', {'mayDecide': no, 'mayPublish': no}, True, True), ('only publishing refused', {'mayDecide': yes, 'mayPublish': no}, True, False),
                                            ('allowed', {'mayDecide': yes, 'mayPublish': yes}, False, False), ('unanswered', {}, False, False), ('review failed', {'mayDecide': 'ERROR:boom', 'mayPublish': 'ERROR:boom'}, False, False)):
        out = resolved(chart, 'review-proposal', detail_responses(ex['name'], **over), ex)
        w = resolve_widgets(chart, 'review-proposal', out, ex, f'right {label}')
        o, r, rec = (w['review-proposal-' + n] for n in ('open-pr', 'reject', 'record'))
        expect(f, f'{label}: the page (open, reject, record)', (o['disabled'], r['disabled'], rec['disabled']), (open_no, reject_no, reject_no))
        expect(f, f'{label}: the reason of Open', o.get('disabledReasonKey') == key, open_no)
        expect(f, f'{label}: Reject and Record carry their reason', (r['disabledReasonKey'], rec['disabledReasonKey']), (key, key))
        expect(f, f'{label}: both actions stay mounted', {'review-proposal-reject', 'review-proposal-open-pr'} <= {i['resourceRefId'] for i in w['review-proposal-actions']['items']}, True)
        out = resolved(chart, 'platform-reviews', list_responses(**over), {})
        w = resolve_widgets(chart, 'platform-reviews', out, {}, f'list right {label}')
        want = (key if open_no else '', key if reject_no else '')
        cells = [{c['valueKey']: c.get('stringValue') for c in row} for row in w['platform-proposals']['dataSource']]
        expect(f, f'{label}: every table row', {(c['openReasonKey'], c['rejectReasonKey']) for c in cells}, {want})
        expect(f, f'{label}: every card', {(c['openReasonKey'], c['rejectReasonKey']) for c in w['reviews-cards']['dataSource']}, {want})
        for name in ('platform-proposals', 'reviews-cards'):
            acts = {a['actionId']: a.get('disabledReasonKeyField') for a in (w[name].get('rowActions') or w[name]['itemTemplate']['rowActions'])}
            expect(f, f'{name}: the actions read the row\'s reason', (acts['open-pr'], acts['reject']), ('openReasonKey', 'rejectReasonKey'))
    return f


CHECKS = [
    check_a_refused_right_greys_the_decisions,
    check_list_groups_by_finding_oldest_first_while_waiting,
    check_kind_and_target_checks,
    check_recent_runs,
    check_figures_are_smaller_so_a_word_fits,
    check_banner_and_empty_states,
    check_run_review_now,
    check_agentiko_asks,
    check_proposal_detail,
    check_change_request_claim,
    check_run_detail,
    check_decisions,
    check_steps_gated_on_input,
    check_overview_facets,
    check_overview_layout,
    check_overview_figures,
    check_overview_states_and_cards,
    check_overview_search,
    check_overview_trend_and_charts,
    check_overview_today_and_table,
    check_full_list_shows_all,
]


def main():
    args = sys.argv[1:]
    crds_dir = None
    if '--crds' in args:
        i = args.index('--crds')
        crds_dir = args[i + 1]
        del args[i:i + 2]
    chart = tbi.Chart(tbi.render(args[0]) if args else tbi.render_portal_and_pages())
    failed = 0
    for check in CHECKS:
        try:
            problems = check(chart)
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    total = len(CHECKS)
    if crds_dir:
        total += 1
        problems = tbi.validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} resolved widgets validate against their CRDs')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}{"" if crds_dir else "; resolved widgets NOT validated (no --crds)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
