#!/usr/bin/env python3
"""
test-incident-page — the incident page's layout, evaluated end to end.

WHAT IT GUARDS:
  - the title: the alert's display name with a decorative emoji dropped and its punctuation (an em
    dash) kept, one space between words.
  - the chips under the title: the alert link, its state, "since", and "Nth incident from this
    alert" (counting earlier incidents only); no composition chip.
  - the Summary: Why, Fix and Who fixes it, as label/value rows.
  - one Reasoning card, its tabs in order: Reasoning trace, Evidence · N, Gaps & assumptions,
    each only with its data.
  - Evidence: "Log lines & metrics" (each source that is not one readable object: its ref, its
    excerpt in full, its kind) above "Resources" (# · Type · Name · Namespace, a row per cited
    object, then the objects read and not cited). One numbering across all of it, log rows
    first, the uncited objects last, and the trace cites by it; an index outside status.sources is dropped. An object ref reads as
    <gvr>/<namespace>/<name>, tolerating "k8s:", "core/" and a missing empty namespace.
  - Gaps & assumptions as two plain lists, not a warning.
  - How to fix: each step opens on its last run (no exit code, no sentence explaining the step);
    an applyAction keeps the one line saying what Apply writes. The script follows inline.
  - the bottom tabs: Incident, Alert (while it exists), each one object.

HOW. As test-incident-tickets: the chart is rendered, incident-detail is resolved over a fixture
shaped like kind-krateo-4's sre-telemetry-pipeline-stalled-20261112-131436, and the widgets are
evaluated over its output.

With --crds DIR or --floor, every widget resolved here is validated against its CRD.
Usage: test-incident-page.py [--crds DIR | --floor]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--floor',), valued=('--crds',))
import copy
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def _load(mod, file):
    spec = importlib.util.spec_from_file_location(mod, os.path.join(HERE, file))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


tit = _load('tit', 'test-incident-tickets.py')
tbi, expect, Err, ids = tit.tbi, tit.expect, tit.Err, tit.ids

NS = 'krateo-system'
ALERT = 'sre-telemetry-pipeline-stalled'
NAME = f'{ALERT}-20261112-131436'
EX = {'name': NAME, 'namespace': NS}

CH = 'krateo-clickstack-clickhouse-clickhouse-0-0-0'
NODE = 'krateo-4-control-plane'
# Index → number shown: log rows (1, 3, 5, 6) take 1-4, object rows (0, 2, 4) take 5-7.
SOURCES = [
    {'type': 'object', 'ref': f'observability.krateo.io/v1alpha1/alerts/{NS}/{ALERT}',
     'excerpt': "spec: {interval: '15m', threshold: 100, thresholdType: below}, status: {state: OK}"},
    {'type': 'metrics', 'ref': 'Log records per 15 minutes in otel_logs',
     'excerpt': '2026-11-12 13:15:00 count: 10954; no rows between 11:05 and 13:00'},
    {'type': 'object', 'ref': f'k8s:core/v1/pods/{NS}/{CH}', 'excerpt': 'Ready: True, Restart Count: 2'},
    {'type': 'logs', 'ref': 'Previous logs of the otel-collector-deployment pod',
     'excerpt': 'Error: cannot start pipelines: dial tcp: lookup krateo-clickstack-clickhouse-clickhouse-headless.krateo-system.svc: no such host'},
    {'type': 'object', 'ref': f'v1/nodes//{NODE}', 'excerpt': 'Allocatable pods: 250'},
    {'type': 'object', 'ref': f'pod/otel-collector-agent-qzpfv in {NS}', 'excerpt': 'State: Running'},
    {'type': 'events', 'ref': 'BackOff events for pod otel-collector-agent-qzpfv', 'excerpt': 'Back-off restarting failed container'},
]


def incident(name=NAME, created='2026-11-12T13:14:42Z', **status):
    st = {
        'state': 'Open', 'completedAt': '2026-11-12T13:26:46Z',
        'rootCause': {'statement': 'The dead-man switch fired because the cluster had been up for less than its 15-minute window.',
                      'confidence': '0.95', 'category': 'config', 'owner': 'krateo',
                      'ownerEvidence': [{'kind': 'config', 'ref': f'observability.krateo.io/Alert/{NS}/{ALERT}',
                                         'note': 'Default Alert CR deployed by Krateo observability stack without a post-boot grace period.'}]},
        'analyzedResources': [
            {'gvr': 'observability.krateo.io/v1alpha1/alerts', 'name': ALERT, 'namespace': NS,
             'whatWasRead': 'spec and status (threshold 100 below, interval 15m, stat'},
            {'gvr': 'composition.krateo.io/v0-1-45/krateoobservabilities', 'name': 'krateo-observability', 'namespace': NS},
            {'gvr': 'v1/pods', 'name': CH, 'namespace': NS},
            {'gvr': 'v1/nodes', 'name': NODE}],
        'sources': SOURCES,
        'missingContext': ['Logs between 11:05Z and 13:00Z are absent.'],
        'assumptions': ['The composition controller may recreate the Alert.'],
        'reasoningTrace': [{'step': 1, 'statement': 'The alert counts logs over 15 minutes.', 'evidenceRefs': [0]},
                           {'step': 2, 'statement': 'The cluster was stopped from 11:05 to 13:00.', 'evidenceRefs': [3, 1, 1, 9]},
                           {'step': 3, 'statement': 'Nothing cited.', 'evidenceRefs': []},
                           {'step': 4, 'statement': 'ClickHouse and the node are healthy.', 'evidenceRefs': [4, 2, 6]}],
        'howToFix': {'precondition': '#!/usr/bin/env bash\n# Holds while the alert exists.\nexit 1\n',
                     'apply': f'#!/usr/bin/env bash\n# Delete the spurious dead-man switch alert {ALERT}.\nkubectl delete alerts.observability.krateo.io {ALERT} -n {NS}\n',
                     'verify': '#!/usr/bin/env bash\n# Fixed once the alert is gone.\nexit 0\n',
                     'rollback': '#!/usr/bin/env bash\n# Undo apply.\nexit 0\n',
                     'applyAction': {'verb': 'delete', 'apiVersion': 'observability.krateo.io/v1alpha1', 'resource': 'alerts',
                                     'namespace': NS, 'name': ALERT}},
        'lastChecks': {'precondition': {'exit': 1, 'since': '2026-11-12T13:26:49Z'}},
    }
    st.update(status)
    return {'apiVersion': 'observability.krateo.io/v1alpha1', 'kind': 'Incident',
            'metadata': {'name': name, 'namespace': NS, 'uid': f'uid-{name}', 'creationTimestamp': created,
                         'labels': {'observability.krateo.io/alert': ALERT},
                         'managedFields': [{'manager': 'kubectl'}]},
            'spec': {'alertRef': {'name': ALERT, 'namespace': NS}, 'triggeredAt': created},
            'status': st}


def alert():
    return {'apiVersion': 'observability.krateo.io/v1alpha1', 'kind': 'Alert',
            'metadata': {'name': ALERT, 'namespace': NS, 'managedFields': [{'manager': 'helm'}]},
            'spec': {'displayName': 'Telemetry pipeline stalled', 'interval': '15m', 'threshold': 100, 'thresholdType': 'below'},
            'status': {'state': 'OK', 'okSince': '2026-11-12T13:15:36.197669+00:00'}}


# Three earlier incidents of the same alert, and a later one that must not move the number.
EARLIER = [incident(f'{ALERT}-2026111{d}-0900', f'2026-11-1{d}T09:00:00Z') for d in (0, 1)] + \
          [incident(f'{ALERT}-20261112-0952', '2026-11-12T09:52:34Z')]
LATER = [incident(f'{ALERT}-20261112-1600', '2026-11-12T16:00:00Z')]

WIDGETS = (('Flex', 'page-incident-detail'), ('Flex', 'incident-detail-chips'), ('Paragraph', 'incident-alert-ordinal'),
           ('Paragraph', 'incident-alert-text'), ('Paragraph', 'incident-started'), ('Paragraph', 'incident-alert-oksince'), ('Collapse', 'incident-manifests'),
           ('Card', 'incident-summary-card'), ('Descriptions', 'incident-summary-desc'), ('Card', 'incident-why-card'), ('Card', 'incident-sec-remediation-card'),
           ('Tabs', 'incident-why-tabs'), ('Timeline', 'incident-trace'), ('Flex', 'incident-evidence'), ('Descriptions', 'incident-evidence-resource-facts'),
           ('Paragraph', 'incident-evidence-caption'), ('Paragraph', 'incident-evidence-logs-title'), ('Listy', 'incident-evidence-logs'),
           ('Paragraph', 'incident-evidence-resources-title'), ('Table', 'incident-evidence-resources'),
           ('Markdown', 'incident-gaps'), ('Tabs', 'incident-detail-tabs'), ('YamlViewer', 'incident-manifest'),
           ('YamlViewer', 'incident-alert-manifest')) + \
          tuple(x for i in range(5) for x in (('Flex', f'incident-rem-step-{i}'), ('Markdown', f'incident-rem-step-md-{i}')))


def page(inc, label, siblings=(), alert_obj=None, chart=None):
    responses = {'incident': inc, 'incidents': {'items': [inc] + list(siblings)},
                 'incidentApplies': Err('the server could not find the requested resource'),
                 'tickets': Err(tit.NO_CRD),
                 'alert': alert_obj if alert_obj is not None else Err(f'alerts.observability.krateo.io "{ALERT}" not found')}
    out, _ = tit.resolve(chart, responses, EX)
    w = {n: tbi.resolved_widget(chart, k, n, out, EX, f'{label}: {k} {n}')['spec'].get('widgetData', {}) for k, n in WIDGETS}
    return out, w


def check_chips(chart):
    f = []
    out, w = page(incident(), 'chips', EARLIER + LATER, alert(), chart)
    expect(f, 'chips: alert link, state, since, ordinal; no composition',
           ids(w['incident-detail-chips']['items']),
           ['incident-alert-link', 'incident-alert-state', 'incident-alert-oksince', 'incident-alert-ordinal', 'incident-started'])
    unknown = alert()
    unknown['status'] = {'hyperdxAlertId': 'hdx-1'}
    out, w = page(incident(), 'unknown alert state', EARLIER + LATER, unknown, chart)
    expect(f, 'an alert whose state is not known draws no pill', ('incident-alert-state' in ids(w['incident-detail-chips']['items']), out['alertStateLabel']), (False, ''))
    expect(f, 'ordinal counts earlier incidents only', w['incident-alert-ordinal']['text'], '4th incident from this alert')
    out, w = page(incident(), 'first', LATER, alert(), chart)
    expect(f, 'the first one', w['incident-alert-ordinal']['text'], 'First incident from this alert')
    expect(f, 'no separator widget between the facts: a widget of its own was left at a line end when the line wrapped', [i for i in ids(w['incident-detail-chips']['items']) if 'sep' in i], [])
    expect(f, 'the facts are set apart by a large gap, and the plain-text ones are in the small size of the Next step line',
           (w['incident-detail-chips'].get('gap'), [w[n].get('size') for n in ('incident-alert-ordinal', 'incident-started')]), ('large', ['small', 'small']))
    for k in ('ref', 'refRoute'):
        if k in out:
            f.append(f'incident-detail still emits {k}')
    return f


def check_chips_in_the_viewers_language(chart):
    """The alert that no longer exists is ONE statement, not a name beside a "not found" tag; every chip names its catalog
    key and its values; the start is a chip in the line under the title, a time the browser writes; the raw objects are a
    folded panel (a Collapse with no defaultActiveKey), not a tab card that is always open."""
    f = []
    out, w = page(incident(), 'gone', EARLIER + LATER, None, chart)
    expect(f, 'alert gone: the statement, no state tag, no link', ids(w['incident-detail-chips']['items']),
           ['incident-alert-text', 'incident-alert-ordinal', 'incident-started'])
    t = w['incident-alert-text']
    expect(f, 'alert gone: one sentence with its name, by key',
           (t['text'], t['textKey'], t['textParams']),
           (f'The alert {ALERT} no longer exists', 'app.incidents.detail.alert-gone', {'name': ALERT}))
    out, w = page(incident(), 'there', EARLIER + LATER, alert(), chart)
    t = w['incident-alert-text']
    expect(f, 'alert there: "Alert: name" by key', (t['text'], t['textKey']), ('Alert: Telemetry pipeline stalled', 'app.incidents.detail.alert-label'))
    st = w['incident-started']
    expect(f, 'started: a time token in the viewer\'s zone, by key',
           (st['text'].startswith('Started {moment:'), st['textKey'], list(st['textParams'])), (True, 'app.incidents.detail.started', ['when']))
    o = w['incident-alert-ordinal']
    expect(f, 'ordinal: by key with its number', (o['textKey'], o['textParams']), ('app.incidents.detail.ordinal-nth', {'n': 4}))
    ok = w['incident-alert-oksince']
    expect(f, 'OK since: by key with a time token', (ok['textKey'], list(ok['textParams'])), ('app.incidents.detail.alert-ok-since', ['when']))
    col = w['incident-manifests']
    expect(f, 'the raw objects are folded: one panel, no defaultActiveKey', ([i['resourceRefId'] for i in col['items']], 'defaultActiveKey' in col),
           (['incident-detail-tabs'], False))
    expect(f, 'the page holds the folded panel, not the open tabs card', ids(w['page-incident-detail']['items'])[-1], 'incident-manifests')
    return f


def check_display_name(chart):
    """The title is the alert's display name: a decorative emoji dropped (why the sanitizer exists),
    punctuation such as the em dash kept, whitespace runs collapsed, trimmed."""
    f = []
    for shown, want in (('Krateo — provider cannot reach its target', 'Krateo — provider cannot reach its target'),
                        ('🚨  Telemetry pipeline stalled ', 'Telemetry pipeline stalled')):
        a = alert()
        a['spec']['displayName'] = shown
        out, _ = page(incident(), f'name {shown}', alert_obj=a, chart=chart)
        expect(f, f'title from {shown!r}', (out['title'], out['alertName']), (want, want))
    return f


def check_ordinal_suffixes(chart):
    f = []
    for n, want in ((2, '2nd'), (3, '3rd'), (11, '11th'), (12, '12th'), (13, '13th'), (21, '21st'), (22, '22nd'), (111, '111th')):
        earlier = [incident(f'{ALERT}-e{i:03d}', f'2026-10-01T{i // 60:02d}:{i % 60:02d}:00Z') for i in range(n - 1)]
        out, _ = tit.resolve(chart, {'incident': incident(), 'incidents': {'items': [incident()] + earlier}}, EX)
        expect(f, f'#{n}', out['ordinalLabel'], f'{want} incident from this alert')
    return f


def check_summary(chart):
    f = []
    out, w = page(incident(), 'summary', alert_obj=alert(), chart=chart)
    expect(f, 'summary rows', w['incident-summary-desc']['items'],
           [{'label': 'Why', 'labelKey': 'app.incidents.summary.why', 'value': 'The dead-man switch fired because the cluster had been up for less than its 15-minute window.'},
            {'label': 'Fix', 'labelKey': 'app.incidents.summary.fix', 'value': f'Delete the spurious dead-man switch alert {ALERT}.'},
            {'label': 'Who fixes it', 'labelKey': 'app.incidents.summary.owner', 'value': 'Krateo: the fix belongs in a component Krateo ships',
             'valueKey': 'app.incidents.summary.owner-krateo'}])
    expect(f, 'one column', w['incident-summary-desc']['column'], 1)
    return f


def check_summary_fix(chart):
    """The Fix line names the fix whatever form it has: a script, one API write, or both. "None" only for neither."""
    f = []
    patch = {'verb': 'patch', 'apiVersion': 'apps/v1', 'resource': 'deployments', 'namespace': 'alex', 'name': 'orders-api',
             'payload': {'spec': {'replicas': 2}}}
    node = {'verb': 'patch', 'apiVersion': 'v1', 'resource': 'nodes', 'name': NODE, 'payload': {'spec': {'unschedulable': False}}}
    stale = [{'type': 'ApplyActionStale', 'status': 'True', 'message': 'not served'}]
    K = 'app.incidents.summary.'
    write = {'word': 'update', 'obj': 'deployments/orders-api', 'scope': 'namespaced', 'nsName': 'alex'}
    for label, st, want in (
            ('a write only', {'howToFix': {'applyAction': patch}}, ('Update deployments/orders-api in alex. See How to fix.', K + 'fix-write', write)),
            ('a cluster-scoped write', {'howToFix': {'applyAction': node}},
             (f'Update nodes/{NODE}. See How to fix.', K + 'fix-write', {'word': 'update', 'obj': f'nodes/{NODE}', 'scope': 'cluster', 'nsName': ''})),
            ('a write that is out of date', {'howToFix': {'applyAction': patch}, 'conditions': stale},
             ('A fix was proposed, but it’s out of date. See How to fix.', K + 'fix-stale', None)),
            ('a script with a comment and a write', {'howToFix': {'apply': '#!/bin/sh\n# Scale it.\nx\n', 'applyAction': patch}}, ('Scale it.', None, None)),
            ('a script without a comment and a write', {'howToFix': {'apply': 'x\n', 'applyAction': patch}},
             ('Update deployments/orders-api in alex. See How to fix.', K + 'fix-write', write)),
            ('a script without a comment', {'howToFix': {'apply': 'x\n'}}, ('See the apply script under How to fix.', K + 'fix-see-script', None)),
            ('a write that cannot be sent (no payload)', {'howToFix': {'applyAction': {**patch, 'payload': None}}}, ('None proposed yet.', K + 'fix-none', None)),
            ('no fix', {'howToFix': {}}, ('None proposed yet.', K + 'fix-none', None))):
        _, w = page(incident(**st), f'summary fix: {label}', alert_obj=alert(), chart=chart)
        row = [i for i in w['incident-summary-desc']['items'] if i.get('labelKey') == K + 'fix'][0]
        expect(f, label, (row['value'], row.get('valueKey'), row.get('valueParams')), want)
    return f


def rows(w):
    return [{c['valueKey']: c['stringValue'] for c in r} for r in w['incident-evidence-resources']['dataSource']]


def check_reasoning(chart):
    f = []
    out, w = page(incident(), 'reasoning', alert_obj=alert(), chart=chart)
    root = ids(w['page-incident-detail']['items'])
    expect(f, 'one Reasoning card, after the Summary', root[root.index('incident-summary-card') + 1], 'incident-why-card')
    expect(f, 'the card holds only its tabs', ids(w['incident-why-card']['items']), ['incident-why-tabs'])
    expect(f, 'card title', w['incident-why-card']['title'], 'Reasoning')
    expect(f, 'tabs', [(t['label'], t['resourceRefId']) for t in w['incident-why-tabs']['items']],
           [('Reasoning trace', 'incident-trace'), ('Evidence · 8', 'incident-evidence'), ('Gaps & assumptions', 'incident-gaps')])
    # The trace is a sequence of findings on a Timeline: "step N" beside the rail, the statement as the
    # node; no step state, so none can look active (UX audit INC-6).
    trace = w['incident-trace']
    expect(f, 'trace: one node per step, "step N" beside the rail, no state',
           ([i['title'] for i in trace['items']], [sorted(i) for i in trace['items']], trace['mode']),
           (['step 1', 'step 2', 'step 3', 'step 4'], [['content', 'contentKey', 'contentParams', 'title', 'titleKey', 'titleParams']] * 4, 'start'))
    expect(f, 'a step\'s statement and the evidence it cites are one catalog message, so the Italian page says Evidenze and the agent\'s own words pass as they are',
           [(i['contentKey'], i['contentParams']) for i in trace['items']][:2],
           [('app.incidents.trace.content', {'kind': 'said', 'said': 'The alert counts logs over 15 minutes.', 'hasRefs': 'yes', 'refs': '5'}),
            ('app.incidents.trace.content', {'kind': 'said', 'said': 'The cluster was stopped from 11:05 to 13:00.', 'hasRefs': 'yes', 'refs': '1, 2'})])
    expect(f, 'a step label is a catalog message with its number, so the Italian page says passo N', [(i['titleKey'], i['titleParams']) for i in trace['items']], [('app.incidents.fix-step.eyebrow-step', {'n': n}) for n in (1, 2, 3, 4)])
    # A step the model wrote no statement for is not a bare "step N" (audit finding 61): the node says so, and
    # names the evidence it cites when it cites any.
    _, bare = page(incident(reasoningTrace=[{'step': 1, 'statement': '', 'evidenceRefs': [0]}, {'step': 2}]),
                   'steps without a statement', alert_obj=alert(), chart=chart)
    expect(f, 'a step with no statement says so, and its evidence',
           [(i['title'], i['content']) for i in bare['incident-trace']['items']],
           [('step 1', 'No statement was recorded for this step. It cites Evidence 5.'),
            ('step 2', 'No statement was recorded for this step.')])
    expect(f, 'gaps as two lists', w['incident-gaps']['markdown'],
           '**Could not see**\n\n- Logs between 11:05Z and 13:00Z are absent.\n\n'
           '**Assumed**\n\n- The composition controller may recreate the Alert.')
    # The Incident tab shows the whole object; everywhere else they are gone.
    shown = json.dumps({k: v for k, v in w.items() if k not in ('incident-manifest', 'incident-alert-manifest')})
    expect(f, 'no owner evidence, category, confidence or What was read outside the Incident tab',
           [x for x in ('post-boot grace period', '0.95', '"config"', 'interval 15m, stat') if x in shown], [])
    # Only gaps: the card still renders, with that tab alone.
    out, w = page(incident(sources=[], analyzedResources=[], reasoningTrace=[]), 'gaps only', alert_obj=alert(), chart=chart)
    expect(f, 'gaps only: one tab', [t['label'] for t in w['incident-why-tabs']['items']], ['Gaps & assumptions'])
    expect(f, 'a single tab is its content, with no tab bar', ids(w['incident-why-card']['items']), ['incident-gaps'])
    out, w1 = page(incident(sources=[x for x in SOURCES if x['type'] == 'object'][:1], analyzedResources=[], reasoningTrace=[], missingContext=[], assumptions=[]),
                   'one resource', alert_obj=alert(), chart=chart)
    expect(f, 'one resource: the card holds the evidence', ids(w1['incident-why-card']['items']), ['incident-evidence'])
    base = incident()
    base['status']['rootCause'] = {'statement': base['status']['rootCause']['statement']}
    out, wf = page(base, 'fix only', alert_obj=None, chart=chart)
    expect(f, 'a root-cause sentence used as the title loses its closing full stop', (out['title'].endswith('.'), out['title'].endswith('window')), (False, True))
    expect(f, 'the Summary would be the Fix line alone: no Summary card, and How to fix does not repeat the line (its step 2 says it)',
           ([i for i in ids(wf['page-incident-detail']['items']) if i == 'incident-summary-card'], ids(wf['incident-sec-remediation-card']['items'])),
           ([], ['incident-rem-widget']))
    out, w2 = page(incident(sources=[x for x in SOURCES if x['type'] == 'object'][:2], analyzedResources=[], reasoningTrace=[], missingContext=[], assumptions=[]),
                   'two resources', alert_obj=alert(), chart=chart)
    expect(f, 'two resources: the table, with its # column, and no facts line', (ids(w2['incident-evidence']['items']), [c['valueKey'] for c in w2['incident-evidence-resources']['columns']], out['resourceFacts']),
           (['incident-evidence-caption', 'incident-evidence-resources'], ['num', 'name', 'type', 'namespace'], []))
    expect(f, 'one resource: facts, not a table', (ids(w1['incident-evidence']['items']), [i['label'] for i in w1['incident-evidence-resource-facts']['items']]),
           (['incident-evidence-caption', 'incident-evidence-resource-facts'], ['Name', 'Type', 'Namespace']))
    # Nothing to reason with: no card.
    out, w = page(incident(sources=[], analyzedResources=[], reasoningTrace=[], missingContext=[], assumptions=[]),
                  'none', alert_obj=alert(), chart=chart)
    expect(f, 'nothing: no Reasoning card', 'incident-why-card' in ids(w['page-incident-detail']['items']), False)
    return f


def check_evidence(chart):
    f = []
    out, w = page(incident(), 'evidence', alert_obj=alert(), chart=chart)
    expect(f, 'two blocks, each under its title', ids(w['incident-evidence']['items']),
           ['incident-evidence-caption', 'incident-evidence-logs-title', 'incident-evidence-logs', 'incident-evidence-resources-title', 'incident-evidence-resources'])
    expect(f, 'titles', (w['incident-evidence-logs-title']['text'], w['incident-evidence-resources-title']['text'],
                         w['incident-evidence-logs-title']['variant']), ('Log lines & metrics', 'Resources', 'eyebrow'))
    expect(f, 'log rows: numbered first, excerpt in full, kind as a tag', w['incident-evidence-logs']['dataSource'],
           [{'title': f'1. {SOURCES[1]["ref"]}', 'excerpt': SOURCES[1]['excerpt'], 'kind': 'Metrics'},
            {'title': f'2. {SOURCES[3]["ref"]}', 'excerpt': SOURCES[3]['excerpt'], 'kind': 'Logs'},
            {'title': f'3. {SOURCES[5]["ref"]}', 'excerpt': SOURCES[5]['excerpt'], 'kind': 'Resource'},
            {'title': f'4. {SOURCES[6]["ref"]}', 'excerpt': SOURCES[6]['excerpt'], 'kind': 'Events'}])
    if w['incident-evidence-logs']['itemTemplate'].get('ellipsis'):
        f.append('log rows are cut to one line')
    expect(f, 'resources columns', [c['title'] for c in w['incident-evidence-resources']['columns']], ['#', 'Name', 'Type', 'Namespace'])
    expect(f, 'resource rows: cited objects numbered, then the uncited read', [(r['num'], r['type'], r['name'], r['namespace'], r['route']) for r in rows(w)],
           [('5', 'alerts', ALERT, NS, f'/resources/{NS}/observability.krateo.io/v1alpha1/alerts/{ALERT}'),
            ('6', 'Pod', CH, NS, f'/resources/{NS}/core/v1/pods/{CH}'),
            ('7', 'Node', NODE, '—', f'/resources/cluster/core/v1/nodes/{NODE}'),
            ('8', 'krateoobservabilities', 'krateo-observability', NS, f'/compositions/{NS}/krateo-observability?apiVersion=composition.krateo.io%2Fv0-1-45&plural=krateoobservabilities')])
    expect(f, 'trace cites the numbers shown, sorted, duplicates and out-of-range dropped',
           [s['content'].rpartition(' · ')[2] if ' · Evidence ' in s['content'] else '' for s in w['incident-trace']['items']],
           ['Evidence 5', 'Evidence 1, 2', '', 'Evidence 4, 6, 7'])
    # The caption over the evidence counts what the rows count: a log excerpt and a metric excerpt each, and the resources read.
    expect(f, 'the caption counts logs, metrics and resources from the rows', (w['incident-evidence-caption']['textKey'], w['incident-evidence-caption']['textParams']),
           ('app.incidents.evidence.caption', {'logs': 1, 'metrics': 1, 'resources': 4, 'hasSources': 'yes', 'both': 'yes', 'total': 2, 'hasResources': 'yes', 'joiner': 'yes'}))
    # Only objects, or only log lines: one block, still titled.
    only_logs = [x for x in SOURCES if x['type'] != 'object']
    out, w = page(incident(sources=only_logs, analyzedResources=[], reasoningTrace=[]), 'logs only', alert_obj=alert(), chart=chart)
    expect(f, 'logs only: one block, no heading of its own', ids(w['incident-evidence']['items']), ['incident-evidence-caption', 'incident-evidence-logs'])
    expect(f, 'logs only: the caption names no metric and no resource', w['incident-evidence-caption']['textParams'],
           {'logs': 1, 'metrics': 1, 'resources': 0, 'hasSources': 'yes', 'both': 'yes', 'total': 2, 'hasResources': 'no', 'joiner': 'no'})
    out, w = page(incident(sources=[SOURCES[3]], analyzedResources=[], reasoningTrace=[]), 'one log', alert_obj=alert(), chart=chart)
    expect(f, 'one log excerpt alone: no metric is written, nothing is "and"-ed', w['incident-evidence-caption']['textParams'],
           {'logs': 1, 'metrics': 0, 'resources': 0, 'hasSources': 'yes', 'both': 'no', 'total': 1, 'hasResources': 'no', 'joiner': 'no'})
    out, w = page(incident(sources=[SOURCES[6]], analyzedResources=[], reasoningTrace=[]), 'events only', alert_obj=alert(), chart=chart)
    expect(f, 'events alone back nothing the caption counts: no caption line at all', 'incident-evidence-caption' in ids(w['incident-evidence']['items']), False)
    out, w = page(incident(sources=[], analyzedResources=[], reasoningTrace=[]), 'no evidence', alert_obj=alert(), chart=chart)
    expect(f, 'no evidence: nothing is counted, and no caption is placed', (out['evidenceCounts'], 'incident-evidence' in ids(w['incident-why-card']['items'])), ({'logs': 0, 'metrics': 0, 'resources': 0}, False))
    out, w = page(incident(sources=[], reasoningTrace=[]), 'read only', alert_obj=alert(), chart=chart)
    expect(f, 'no sources: the resources read, numbered from 1',
           ([t['label'] for t in w['incident-why-tabs']['items']][:1], [r['num'] for r in rows(w)]), (['Evidence · 4'], ['1', '2', '3', '4']))
    return f


def check_object_refs(chart):
    """Which refs read as one object: only a type-object source in <gvr>/<namespace>/<name>."""
    f = []
    cases = [('object', 'apps/v1/deployments/shop/web', ('Deployment', 'web', 'shop', '/resources/shop/apps/v1/deployments/web')),
             ('object', 'v1/nodes/node-1', ('Node', 'node-1', '—', '/resources/cluster/core/v1/nodes/node-1')),
             ('object', 'composition.krateo.io/v0-1-45/krateoobservabilities/krateo-system/krateo-observability',
              ('krateoobservabilities', 'krateo-observability', 'krateo-system', '/compositions/krateo-system/krateo-observability?apiVersion=composition.krateo.io%2Fv0-1-45&plural=krateoobservabilities')),
             ('object', 'kubectl get deployments.apps web -n shop', None),
             ('object', 'installer/chart/files/component-pins.yaml:4880', None),
             ('object', 'observability.krateo.io/Alert/krateo-system/sre-pod-crashloop', None),
             ('object', 'v1/pods/Shop/Web', None),
             ('logs', 'v1/pods/shop/web-1', None)]
    for typ, ref, want in cases:
        out, w = page(incident(sources=[{'type': typ, 'ref': ref, 'excerpt': 'x'}], analyzedResources=[], reasoningTrace=[]),
                      f'ref {ref}', alert_obj=alert(), chart=chart)
        # One resource reads as facts (Name with its link, Type, Namespace), not as a one-row table.
        fx = out['resourceFacts']
        got = [(fx[1]['value'], fx[0]['value'], fx[2]['value'], fx[0].get('href'))] if fx and 'incident-evidence-resource-facts' in ids(w['incident-evidence']['items']) else []
        expect(f, f'{typ} {ref!r}', got, [want] if want else [])
    return f


def check_how_to_fix(chart):
    f = []
    out, w = page(incident(), 'fix', alert_obj=alert(), chart=chart)
    md = [w[f'incident-rem-step-md-{i}']['markdown'] for i in range(5)]
    fix = incident()['status']['howToFix']
    fenced = {k: '```bash\n' + fix[k].rstrip('\n') + '\n```' for k in ('precondition', 'apply', 'verify', 'rollback')}
    expect(f, 'precondition: its last run, then its script', md[0],
           '**Last run:** still holds · since 2026-11-12 13:26 UTC\n\n' + fenced['precondition'])
    expect(f, 'apply: what Apply writes, its last run, its script', md[1],
           f'Apply will **delete** `alerts/{ALERT}` in `{NS}`.\n\n**Last run:** not applied yet\n\n' + fenced['apply'])
    for st, key, text in (('Open', 'app.incidents.fix-step.body', 'not applied yet'), ('Verifying', 'app.incidents.fix-step.body-elsewhere', 'not applied from here'),
                          ('Resolved', 'app.incidents.fix-step.body-elsewhere', 'not applied from here'), ('Closed', 'app.incidents.fix-step.body-elsewhere', 'not applied from here')):
        o, _ = page(incident(state=st), f'apply step {st}', EARLIER + LATER, alert(), chart)
        ap = next(x for x in o['fixSteps'] if x['key'] == 'apply')
        expect(f, f'{st}: an apply that never ran from here says so past Open', (ap['mdKey'], text in ap['md']), (key, True))
    expect(f, 'verify: its last run, then its script', md[2], '**Last run:** never\n\n' + fenced['verify'])
    expect(f, 'close: before the verify script has passed it says so, and nothing is closed for you', md[3],
           'The Close button appears here once the verify script passes. Nothing is closed for you: a resolved incident stays Resolved until you close it.')
    expect(f, 'rollback: its script alone', md[4], fenced['rollback'])
    expect(f, 'apply step: the text, then its action', ids(w['incident-rem-step-1']['items']), ['incident-rem-step-md-1', 'incident-rem-apply-actions'])
    expect(f, 'other steps: the text alone', [ids(w[f'incident-rem-step-{i}']['items']) for i in (0, 2, 3, 4)],
           [[f'incident-rem-step-md-{i}'] for i in (0, 2, 3, 4)])
    expect(f, 'no Show script widgets', [d['metadata']['name'] for d in chart.docs
                                         if 'incident-rem-script-btn' in d['metadata']['name'] or 'incident-rem-script-md' in d['metadata']['name']], [])
    for word in ('controller runs', 'sandbox', 'exit **', 'exit 1 ·', 'Undoes apply. Run it'):
        if any(word in m for m in md):
            f.append(f'a step still explains itself: {word!r}')
    # The marks (UX audit INC-6). The precondition runs only while Open, where "still holds" (exit 1)
    # is the answer that says the fix is still needed: a finished step, never a red one.
    expect(f, 'Open, precondition still holds: finished, apply is the step at hand',
           [s['status'] for s in out['fixStepsForWidget']], ['finish', 'process', 'wait', 'wait', 'wait'])
    out, _ = page(incident(state='Verifying', lastChecks={'precondition': {'exit': 1, 'since': '2026-11-12T13:26:49Z'},
                                                         'apply': {'exit': 0, 'since': '2026-11-12T13:30:00Z'}}),
                  'verifying', alert_obj=alert(), chart=chart)
    expect(f, 'Verifying: the precondition\'s last "still holds" (from while Open) is no error; verify is the running check',
           [s['status'] for s in out['fixStepsForWidget']][:3], ['finish', 'finish', 'process'])
    # No precondition script: nothing to check, so that step is not "now"; only Review & apply is.
    out, _ = page(incident(howToFix=dict(fix, precondition=''), lastChecks={}), 'no precondition', alert_obj=alert(), chart=chart)
    expect(f, 'Open, no precondition script: the apply step is the only one at hand',
           [s['status'] for s in out['fixStepsForWidget']], ['finish', 'process', 'wait', 'wait', 'wait'])
    # A step with no script says so.
    out, w = page(incident(howToFix=dict(fix, verify='')), 'no verify', alert_obj=alert(), chart=chart)
    expect(f, 'no script: said, and no "Last run" above it (there is nothing that ran)', w['incident-rem-step-md-2']['markdown'], '_No verify script._')
    expect(f, 'no script: the localized body says no last run either', w['incident-rem-step-md-2']['markdownParams']['last'], 'none')
    out, w = page(incident(howToFix=dict(fix, precondition=''), lastChecks={}), 'no precondition text', alert_obj=alert(), chart=chart)
    expect(f, 'no precondition script: said, with no "Last run"', w['incident-rem-step-md-0']['markdown'], '_No precondition script._')
    expect(f, 'CONTROL: a step with a script keeps its Last run', ('**Last run:**' in w['incident-rem-step-md-1']['markdown'], w['incident-rem-step-md-1']['markdownParams']['last']), (True, 'notapplied'))
    return f


def check_bottom_tabs(chart):
    f = []
    out, w = page(incident(), 'tabs', alert_obj=alert(), chart=chart)
    expect(f, 'Incident, Alert', [t['label'] for t in w['incident-detail-tabs']['items']][:2], ['Incident', 'Alert'])
    inc = json.loads(w['incident-manifest']['json'])
    al = json.loads(w['incident-alert-manifest']['json'])
    expect(f, 'one object each, managedFields stripped',
           (inc['kind'], inc['metadata'].get('managedFields'), al['kind'], al['metadata'].get('managedFields')),
           ('Incident', None, 'Alert', None))
    out, w = page(incident(), 'alert gone', chart=chart)
    expect(f, 'alert gone: no Alert tab', [t['label'] for t in w['incident-detail-tabs']['items']][:2], ['Incident'])
    return f


def main():
    args = sys.argv[1:]
    crds_dir = None
    if '--crds' in args:
        crds_dir = args[args.index('--crds') + 1]
    elif '--floor' in args:
        pinned = _load('pinned', 'lint-pinned-crds.py')
        version, crds_dir = pinned.floor_crds('incidents-page')
        print(f'validating against frontend-crds {version}, the floor incidents-page declares')
    chart = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'incidents-page')))
    runs = [check_chips, check_chips_in_the_viewers_language, check_display_name, check_ordinal_suffixes, check_summary, check_summary_fix, check_reasoning, check_evidence, check_object_refs,
            check_how_to_fix, check_bottom_tabs]
    failed = 0
    for check in runs:
        try:
            problems = check(chart)
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError, ValueError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    total = len(runs)
    if crds_dir:
        total += 1
        problems = tbi.validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} resolved widgets validate against their CRDs')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}{"" if crds_dir else "; resolved widgets NOT validated (no --crds / --floor)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
