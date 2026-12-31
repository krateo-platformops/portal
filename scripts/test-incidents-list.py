#!/usr/bin/env python3
"""
test-incidents-list — /incidents, the dashboard and its "Ask Agentiko →", over the chart's own jq.

WHAT IT GUARDS.
THE DASHBOARD (mockup A4):
  - the state is the page's one filter: absent it is Open; ?status= is read in any case, `all` lists
    every incident, and a value that is no state lists nothing, with the chips still there;
  - the chips: Open, Analyzing, Verifying, Resolved, Closed, All, the live states and All counting
    every incident, Resolved and Closed their range's, the picked one active; each donut slice is
    its chip's count;
  - RESOLVED IS THE RANGE'S: the Resolved figure, its chip's count and the rows it lists (cards and
    table) are the incidents resolved in the range (resolution.at in the window, not before
    triggeredAt): one number, an incident resolved earlier or with no resolution.at left out, and
    the empty line and the prompt say "in the last …"; CLOSED likewise, by its resolution.at; every route on the page (state, range and view chips) keeps the other params
    and the ?projects= scope, and leaves out a param at its default;
  - the five figures count every incident: Open, Analyzing, Verifying now; Resolved and the median
    Time to resolve (triggered to resolution.at) in the range; a failed read is "—", never 0;
  - a state figure (Open, Analyzing, Verifying, Resolved) opens the list filtered to its state: the
    route of its state chip, every other param kept, zero or not; Time to resolve and a failed read
    are not clickable;
  - ?range=: 7d when absent; 24h buckets the opened-vs-resolved chart per hour, 7d and 30d per day,
    one point per bucket and series ending now; the time to resolve per week covers 8 weeks, a week
    with nothing resolved has no point;
  - the layout: the header (no subtitle), the range, the figures, then the row: the incidents card
    (chips, then the cards, or ?view=table the table, or a line when there is nothing to list or the
    read failed) on two thirds, the charts on one third, the "Firing, not investigated" card only
    while there are such alerts or their read failed;
  - a card says the state (its colour, and its tile's mark: a triangle while Open, a check once Resolved), the category, the cause, and in its footer when it opened
    (a Listy time token over triggeredAt, the browser's) and which of its alert's incidents it is
    ("24th from this alert"); the object the analysis read is the table's Target, not the card's;
    a wrench marks an Open incident whose fix can be applied;
  - THE NUMBER IS THE INCIDENT PAGE'S: each row's ordinal is its place among its alert's incidents,
    by time then name, counted over every incident whatever the state on screen, and incident-detail's
    ordinalLabel gives every incident the same number (one rule, portal.incidentOrdinalDefs); an
    incident with no alert has none, and its footer says only when it opened;
  - an alert's display name loses a decorative emoji but keeps its punctuation (an em dash), with
    whitespace runs collapsed: it is the card title and the table's Incident.
THE PROMPT. incidents-list builds the header button's `askHref`: /incidents with every param and the
?projects= scope kept, and a prompt about the state on screen:
  - Open (the default) and the other active states: a triage of that state's incidents (title, root
    cause, the DAY each was triggered), at most eight; a done state (Resolved, Closed) asks for a
    review; a state with no incidents says so; All gives the per-state counts, the alerts firing
    with no incident, and the open incidents;
  - A FAILED READ IS NOT A QUIET PLATFORM: an Incident list that could not be read asks what the error
    means, and an alerts read that failed is never "no alert is firing". snowplow accumulates an
    errorKey as a LIST whose elements are strings or the apiserver's Status object
    (resolve.go accumulateErrorKey); both shapes are fed here;
  - the alerts firing with no incident: each says why it has none, off alert-provider's
    OpensIncidents condition (a metric or value alert opens no incidents, a counting alert has not
    opened one yet, listed first), and opens Agentiko on it; its prompt says when the alert never
    opens one; a paused alert is not listed.
The fixtures of the figures and the charts are dated relative to now, so they hold on any day.
Every widget is resolved over the same output, and with --crds every resolved widget is validated
against its CRD.

Uses the `jq` binary; JQ=gojq runs the same checks on it.
Usage: test-incidents-list.py [--crds DIR]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds',))
import datetime
import importlib.util
import json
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

CHART = os.path.join(HERE, '..', 'helm', 'incidents-page')
TAIL = ' Tell me which to work on first, whether any share a cause, and the next step for each — grounded in the evidence on this page.'
KX = ['projects', 'status', 'range', 'view', 'q']
# ONE clock for the fixtures, the expectations and the filter's jq `now` (tbi.one_clock): INCIDENTS_LIST_NOW (or TEST_NOW) pins it to test a boundary.
NOW = tbi.one_clock('INCIDENTS_LIST_NOW')


def ago(hours):
    return (NOW - datetime.timedelta(hours=hours)).strftime('%Y-%m-%dT%H:%M:%SZ')


def incident(name, state, triggered, alert=None, cause=None, error=None, resolved=None, category=None,
             analyzed=None, fix=None):
    st = {} if state is None else {'state': state}
    if cause:
        st['rootCause'] = {'statement': cause}
        if category:
            st['rootCause']['category'] = category
    if error:
        st['error'] = error
    if resolved:
        st['resolution'] = {'by': 'verify' if state == 'Resolved' else 'user', 'at': resolved}
    if analyzed:
        st['analyzedResources'] = analyzed
    if fix:
        st['howToFix'] = fix
    meta = {'name': name, 'creationTimestamp': triggered}
    if alert:
        meta['labels'] = {'observability.krateo.io/alert': alert}
    return {'metadata': meta, 'spec': {'triggeredAt': triggered}, 'status': st}


def alert(name, display, state='ALERT', opens=None, typ=None, paused=False):
    st = {'state': state}
    if typ:
        st['type'] = typ
    if opens:  # (status, reason, message): alert-provider's OpensIncidents condition
        st['conditions'] = [{'type': 'Ready', 'status': 'True', 'reason': 'Available'},
                            {'type': 'OpensIncidents', 'status': opens[0], 'reason': opens[1], 'message': opens[2]}]
    meta = {'name': name}
    if paused:
        meta['annotations'] = {'krateo.io/paused': 'true'}
    return {'metadata': meta, 'spec': {'displayName': display}, 'status': st}


AGG = 'It compares an aggregated value; only an alert that counts log lines or spans opens incidents.'


INCIDENTS = [
    incident('inc-lat', 'Open', '2026-11-08T10:00:00Z', alert='api-latency', cause='connection pool exhausted on orders-db'),
    incident('inc-disk', 'Open', '2026-11-06T09:00:00Z', alert='disk', cause='PVC data-pg-0 at 97%'),
    incident('inc-new', None, '2026-11-09T11:00:00Z', alert='crashloop'),                 # Analyzing
    incident('inc-ver', 'Verifying', '2026-11-07T08:00:00Z', alert='api-latency', cause='rolled back orders-api'),
    incident('inc-res', 'Resolved', '2026-11-05T07:00:00Z', alert='disk', cause='log volume filled /var', resolved=ago(2)),
]
ALERTS = [alert('api-latency', 'API latency p95'), alert('disk', 'Disk pressure', 'OK'), alert('crashloop', 'Pod crashloop'),
          alert('restarts', 'Pod restarts')]                                              # firing, no incident


def responses(**over):
    r = {'incidents': {'items': INCIDENTS}, 'alerts': {'items': ALERTS}}
    r.update(over)
    return r


def resolve(resp, extras, read=None, all_ns=False, answer='stage'):
    """incidents-list over `resp`: a step's response, or a list of errors (as snowplow accumulates
    them under the errorKey) for a failed call."""
    ra = CH.get('RESTAction', 'incidents-list')
    data = dict(extras)
    for step in ra['spec']['api']:
        raw = resp.get(step['name'])
        if isinstance(raw, list):
            data[step['errorKey']] = raw
        elif raw is not None:
            data[step['name']] = raw
    # the namespaces the caller may READ incidents in (the readNamespaces stage's filtered answer); by default the namespaces the incidents are in
    if read is None:
        inc = resp.get('incidents')
        read = sorted({(i.get('metadata') or {}).get('namespace') for i in (inc.get('items', []) if isinstance(inc, dict) else []) if (i.get('metadata') or {}).get('namespace')})
    # may the caller list incidents cluster-wide (the access stage's answer); answer='none' = the stage gave no answer, 'error' = it failed
    if answer in ('empty-list', 'empty-object', 'no-allowed'):
        data['listAll'] = {'empty-list': [], 'empty-object': {}, 'no-allowed': [{'status': 'x'}]}[answer]
    elif answer == 'stage':
        data['listAll'] = {'allowed': bool(all_ns)}
    elif answer == 'error':
        data['listAllError'] = ['boom']
    if read == 'ERROR':
        data['readNamespacesError'] = ['forbidden']
    else:
        data['readNamespaces'] = read
    return tbi.jq(ra['spec']['filter'], data)


def ask(href):
    path, _, query = href.partition('?')
    params = parse_qs(query, keep_blank_values=True)
    prompt = params.pop('ask', [''])
    kept = '&'.join(f'{k}={v[0]}' for k, v in params.items())
    return (path + ('?' + kept if kept else ''), prompt[0])


def expect(f, what, got, want):
    if got != want:
        f.append(f'{what}: got {got!r}, want {want!r}')


def empty_said(wd):
    """The key an empty-state Paragraph names and its range, which the catalog message turns into a sentence."""
    return (wd['textKey'], (wd.get('textParams') or {}).get('range', ''))


def widget_data(kind, name, out, extras=None):
    return tbi.resolved_widget(CH, kind, name, out, extras or {}, f'{kind} {name}')['spec']['widgetData']


def items_of(kind, name, out, extras=None):
    return [i['resourceRefId'] for i in widget_data(kind, name, out, extras)['items']]


def check_default_is_open():
    f = []
    out = resolve(responses(), {'projects': 'krateo-system'})
    expect(f, 'no ?status: Open', (out['status'], [r['name'] for r in out['rows']]), ('open', ['inc-lat', 'inc-disk']))
    href, prompt = ask(out['askHref'])
    expect(f, 'self page, scope kept, the default left out', href, '/incidents?projects=krateo-system')
    expect(f, 'the prompt is about the open ones', prompt,
           'Triage my open incidents: 2 of 5 incidents. They are: 1. "API latency p95" — connection pool exhausted on '
           'orders-db (triggered 2026-11-08) 2. "Disk pressure" — PVC data-pg-0 at 97% (triggered 2026-11-06).' + TAIL)
    expect(f, 'the chips: All first (as on the other pages), then Open, every incident counted, Open active',
           [(c['label'], c['count'], c['active']) for c in out['chips']],
           [('All', 5, False), ('Open', 2, True), ('Analyzing', 1, False), ('Verifying', 1, False),
            ('Resolved', 1, False)])
    expect(f, 'every chip names its catalog key beside its English label (the frontend shows the key in the viewer language)',
           [(c['label'], c['labelKey']) for c in out['chips']],
           [('All', 'app.incidents.state.all'), ('Open', 'app.incidents.state.open'), ('Analyzing', 'app.incidents.state.analyzing'),
            ('Verifying', 'app.incidents.state.verifying'), ('Resolved', 'app.incidents.state.resolved')])
    expect(f, 'the chips keep the scope', [c['route'] for c in out['chips']],
           ['/incidents?projects=krateo-system&status=all', '/incidents?projects=krateo-system',
            '/incidents?projects=krateo-system&status=analyzing', '/incidents?projects=krateo-system&status=verifying',
            '/incidents?projects=krateo-system&status=resolved'])
    expect(f, 'the per-alert links are untouched', [a['askHref'].split('?ask=')[0] for a in out['awaiting']], ['/incidents'])
    many = [incident(f'i{i}', 'Open', f'2026-11-{i + 10:02d}T00:00:00Z', cause='x' * 200) for i in range(10)]
    _, prompt = ask(resolve(responses(incidents={'items': many}), {})['askHref'])
    expect(f, 'eight at most', ('8. "' in prompt, '9. "' in prompt), (True, False))
    # With no alert, the title IS the root cause: it is cut at 110 and not repeated as the cause.
    expect(f, 'a cause equal to the title is not repeated', '"' + 'x' * 109 + '…" (triggered ' in prompt, True)
    long_cause = [incident('i-long', 'Open', '2026-11-10T00:00:00Z', alert='api-latency', cause='y' * 200)]
    _, prompt = ask(resolve(responses(incidents={'items': long_cause}), {})['askHref'])
    expect(f, 'a root cause is cut at 160', '"API latency p95" — ' + 'y' * 159 + '… (triggered 2026-11-10)' in prompt, True)
    return f


def check_status_param():
    f = []
    out = resolve(responses(), {'status': 'all'})
    href, prompt = ask(out['askHref'])
    expect(f, 'all: every incident', (out['matched'], href), (5, '/incidents?status=all'))
    expect(f, 'all: the counts, the alerts, the open ones', prompt,
           'Triage my incidents: 2 open, 1 verifying, 1 still being analyzed, and 1 alert firing with no incident '
           '(Pod restarts). The open ones are: 1. "API latency p95" — connection pool exhausted on orders-db '
           '(triggered 2026-11-08) 2. "Disk pressure" — PVC data-pg-0 at 97% (triggered 2026-11-06).' + TAIL)
    href, prompt = ask(resolve(responses(), {'status': 'Resolved'})['askHref'])
    expect(f, 'resolved, any case: kept', href, '/incidents?status=resolved')
    expect(f, 'resolved: a review', prompt,
           'Review my incidents resolved in the last 7 days: 1 of 5 incidents. It is: 1. "Disk pressure" — log volume filled /var '
           '(triggered 2026-11-05). Tell me whether any looks resolved without its cause being fixed, and whether any '
           'is likely to come back — grounded in the evidence on this page.')
    out = resolve(responses(), {'status': 'closed'})
    href, prompt = ask(out['askHref'])
    expect(f, 'empty state: kept', href, '/incidents?status=closed')
    expect(f, 'empty state: says so', prompt,
           'No incident was closed in the last 7 days; my 5 incidents are in other states or closed before that, with 1 alert '
           'firing with no incident (Pod restarts). Tell me whether anything here needs attention — grounded in the evidence on this page.')
    expect(f, 'empty state: the line in place of the cards', items_of('Card', 'incidents-list-card', out, {'status': 'closed'}),
           ['incidents-status-chips', 'incidents-empty'])
    expect(f, 'empty state: the line says the range', empty_said(widget_data('Paragraph', 'incidents-empty', out)), ('app.incidents.empty.closed', '7d'))
    out = resolve(responses(), {'status': 'foo', 'projects': 'krateo-system'})
    href, prompt = ask(out['askHref'])
    expect(f, 'not a state: no rows, no chip active', (out['rows'], [c['active'] for c in out['chips']]), ([], [False] * 5))
    expect(f, 'not a state: kept', href, '/incidents?projects=krateo-system&status=foo')
    expect(f, 'not a state: the prompt says nothing is in it', prompt,
           'No incident is in the state "foo"; my 5 incidents are in other states, with 1 alert firing with no incident '
           '(Pod restarts). Tell me whether anything here needs attention — grounded in the evidence on this page.')
    return f


def check_empty_and_failed():
    f = []
    out = resolve(responses(incidents={'items': []}), {}, all_ns=True)   # a caller who may list incidents everywhere and sees none: a really quiet platform
    _, prompt = ask(out['askHref'])
    expect(f, 'no incidents, an alert firing', prompt,
           'There are no incidents on this platform, and 3 alerts firing with no incident (API latency p95, Pod '
           'crashloop, Pod restarts). Tell me which alert to investigate first and why — grounded in the evidence on this page.')
    expect(f, 'no incidents: the line', empty_said(widget_data('Paragraph', 'incidents-empty', out)), ('app.incidents.empty.none', '7d'))
    # NOTHING SHARED IS NOT A QUIET PLATFORM (walk, 28 Dec): the namespaces the caller may list incidents in were read and there are none, cluster-wide is no, and no row came back.
    nope = resolve(responses(incidents={'items': []}), {}, read=[])
    expect(f, 'nothing shared: no chip carries a count (a 0 would claim a quiet platform)', [(c['label'], c['count']) for c in nope['chips']], [('All', None), ('Open', None)])
    expect(f, 'nothing shared: every figure says it could not be read', [(s['title'], s['value'], s['detail']) for s in nope['stats']][:1], [('Open', '', 'could not be read')])
    for st in ({}, {'status': 'closed'}):
        o = resolve(responses(incidents={'items': []}), st, read=[])
        expect(f, f'nothing shared {st or "(default)"}: the body is the refused-read alert (read-failed title, denied body), never "There are no incidents."',
               (items_of('Card', 'incidents-list-card', o), (widget_data('Alert', 'incidents-no-access', o)['titleKey'], widget_data('Alert', 'incidents-no-access', o)['descriptionKey']), widget_data('Alert', 'incidents-no-access', o).get('actions')),
               (['incidents-status-chips', 'incidents-no-access'], ('app.incidents.read-failed.title', 'app.incidents.read-failed.denied'), None))
        expect(f, f'nothing shared {st or "(default)"}: the charts are not drawn', 'incidents-charts' in items_of('Flex', 'page-incidents', o), False)
    # NO ANSWER IS NOT "NONE": empty, nowhere to list, and the cluster-wide question unanswered (missing or failed) = a failed read (its sentence, its Retry), never a 0.
    for label, ans in (('the cluster-wide question got no answer', 'none'), ('the cluster-wide question failed', 'error'),
                       ('the answer is []', 'empty-list'), ('the answer is {}', 'empty-object'), ('the answer has no allowed', 'no-allowed')):
        o = resolve(responses(incidents={'items': []}), {}, read=[], answer=ans)
        al = widget_data('Alert', 'incidents-read-failed', o)
        expect(f, f'{label}: the failed-read state (alert with Retry), not "none" and not "not visible"; the page has no chart',
               (o['failed'], items_of('Card', 'incidents-list-card', o), [a['resourceRefId'] for a in al['actions']], 'incidents-charts' in items_of('Flex', 'page-incidents', o), o['noAccess']),
               (True, ['incidents-read-failed'], ['incidents-retry'], True, False))
    rows_ok = resolve(responses(), {}, read=[], answer='none')
    expect(f, 'at least one row: the rows, whatever the access question says', rows_ok['failed'], False)
    really_empty = resolve(responses(incidents={'items': []}), {}, all_ns=True)
    expect(f, 'allowed and empty: stays "There are no incidents.", charts as before',
           (items_of('Card', 'incidents-list-card', really_empty), 'incidents-charts' in items_of('Flex', 'page-incidents', really_empty)),
           (['incidents-status-chips', 'incidents-empty'], True))
    failed5 = resolve(responses(incidents=['dial tcp: i/o timeout']), {}, read=[])
    expect(f, 'a failed read (5xx) says it could not be read, not "not visible"', items_of('Card', 'incidents-list-card', failed5), ['incidents-read-failed'])
    for label, kw in (('the namespaces could not be read', {'read': 'ERROR'}), ('a namespace is shared', {'read': ['krateo-system']}), ('cluster-wide', {'all_ns': True})):
        o = resolve(responses(incidents={'items': []}), {}, **kw)
        expect(f, f'{label}: the zero stays a zero', [c['count'] for c in o['chips'] if c['label'] == 'All'], [0])
    expect(f, 'no incidents: Open alone, a 0 and not a dash; the figures with nothing to say are not drawn', [(s['title'], s['value']) for s in out['stats']], [('Open', '0')])
    expect(f, 'no incidents: every figure neutral and plain, a 0 never red or orange',
           [(s['color'], s['highlight']) for s in out['stats']], [('', False)])
    _, prompt = ask(resolve(responses(incidents={'items': []}, alerts={'items': []}), {})['askHref'])
    expect(f, 'nothing at all', prompt,
           'There are no incidents on this platform, and no alert firing without an incident. Tell me whether anything '
           'on this page needs attention.')
    status = {'kind': 'Status', 'status': 'Failure', 'code': 403, 'reason': 'Forbidden',
              'message': 'incidents.observability.krateo.io is forbidden: User "erin" cannot list resource'}
    for label, errs, said in (('a Status object', [status], 'access was denied'),
                              ('a string', ['dial tcp: i/o timeout'], 'the read timed out')):
        out = resolve(responses(incidents=errs), {'status': 'verifying'})
        href, prompt = ask(out['askHref'])
        expect(f, f'failed read ({label}): flagged', (out['failed'], out['readError']), (True, said))
        expect(f, f'failed read ({label}): asks about the error', prompt,
               'The incidents on this page could not be read (' + said + '). Explain what that error means and what to check.')
        expect(f, f'failed read ({label}): keeps the state', href, '/incidents?status=verifying')
        expect(f, f'failed read ({label}): every figure "could not be read", never 0',
               {(s['value'], s['detail'], s['tone']) for s in out['stats']}, {('', 'could not be read', 'unread')})
        expect(f, f'failed read ({label}): every figure orange and highlighted',
               {(s['color'], s['highlight']) for s in out['stats']}, {('orange', True)})
        al = widget_data('Alert', 'incidents-read-failed', out)
        slug = {'access was denied': 'denied', 'the read timed out': 'unreachable'}[said]
        expect(f, f'failed read ({label}): the card shows the alert, not the empty line',
               items_of('Card', 'incidents-list-card', out), ['incidents-read-failed'])
        expect(f, f'failed read ({label}): said in a warning, its cause by class behind Details, never the backend\'s words',
               (al['type'], al['titleKey'], al['detailsKey'], 'forbidden' in json.dumps(al), 'timeout' in json.dumps(al)),
               ('warning', 'app.incidents.read-failed.title', 'app.incidents.read-failed.' + slug + '-code', False, False))
        expect(f, f'failed read ({label}): Retry unless the read was refused (nobody can retry a refusal)',
               [a['resourceRefId'] for a in al['actions']], [] if slug == 'denied' else ['incidents-retry'])
        expect(f, f'failed read ({label}): no chart drawn from it',
               [widget_data(k, n, out)['data'] for k, n in (('PieChart', 'incidents-by-state'), ('BarChart', 'incidents-trend'),
                                                             ('LineChart', 'incidents-ttr'))], [[], [], []])
        # Nothing was read: no chip carries a count, the awaiting card does not claim whether its alerts are investigated, and an empty
        # "opened vs resolved" card is not drawn (the notice above already says it).
        aw = widget_data('Card', 'incidents-awaiting-unread-card', out)
        expect(f, f'failed read ({label}): the row draws that card, not the one that claims they are not investigated',
               items_of('Row', 'incidents-awaiting-row', out), ['incidents-awaiting-unread-card'])
        expect(f, f'failed read ({label}): the awaiting card says only that the alerts fire',
               (aw['title'], aw['titleKey']), ('Firing', 'app.incidents.cards.awaiting-unread'))
        expect(f, f'failed read ({label}): no opened-vs-resolved card', widget_data('Row', 'incidents-charts', out)['items'], [])
    btn = tbi.resolved_widget(CH, 'Button', 'incidents-retry', resolve(responses(incidents=['dial tcp: i/o timeout']), {}), {}, 'retry')['spec']
    expect(f, 'Retry reads incidents-list again', (btn['widgetData']['label'], btn['widgetData']['labelKey'], btn['resourcesRefs']['items'][0]['name']),
           ('Retry', 'app.incidents.read-failed.retry', 'incidents-list'))
    ok = resolve(responses(), {})
    expect(f, 'CONTROL: a read that worked keeps its chips, the awaiting title and the opened-vs-resolved card',
           ('incidents-status-chips' in items_of('Card', 'incidents-list-card', ok), widget_data('Card', 'incidents-awaiting-card', ok)['titleKey'],
            'incidents-trend-card' in items_of('Row', 'incidents-charts', ok)), (True, 'app.incidents.cards.awaiting', True))
    expect(f, 'CONTROL: a read that worked is never the alert', items_of('Card', 'incidents-list-card', ok)[-1], 'incidents-cards')
    out = resolve(responses(alerts=['dial tcp: i/o timeout']), {'status': 'all'})
    _, prompt = ask(out['askHref'])
    expect(f, 'alerts unread: never "no alert firing"', 'no alert firing' in prompt, False)
    expect(f, 'alerts unread: said', 'an unknown number of alerts firing with no incident (the alerts could not be read)' in prompt, True)
    expect(f, 'alerts unread: the card shows, and says so', (
        'incidents-awaiting-card' in items_of('Row', 'incidents-awaiting-row', out),
        widget_data('Listy', 'incidents-awaiting', out)['header']),
        (True, 'The alerts could not be read, so an alert firing without an incident would not show here.'))
    out = resolve(responses(), {})
    expect(f, 'healthy read: not failed', (out['failed'], out['readError']), (False, ''))
    return f


# Dated relative to now. Resolved: r1 in 2 h (12 h ago), r2 in 40 min (3 days ago), r3 in 6 h (20 days ago).
TIMED = [
    incident('o1', 'Open', ago(3), alert='a', cause='c1', category='permission',
             analyzed=[{'gvr': 'v1/pods', 'name': 'web-0'}, {'gvr': 'composition.krateo.io/v1/fireworksapps', 'name': 'fw-prod'}],
             fix={'applyAction': {'verb': 'patch', 'apiVersion': 'v1', 'resource': 'secrets', 'name': 's', 'payload': {}}}),
    incident('o2', 'Open', ago(50), alert='a', cause='c2', analyzed=[{'gvr': 'apps/v1/deployments', 'name': 'snowplow'}]),
    incident('o3', 'Open', ago(60), alert='a', cause='c3', fix={'apply': 'kubectl rollout restart deploy/x'}),
    incident('a1', 'Analyzing', ago(1), alert='a'),
    incident('v1', 'Verifying', ago(5), alert='a', cause='c4', fix={'apply': 'x'}),
    incident('r1', 'Resolved', ago(14), alert='a', cause='c5', resolved=ago(12)),
    incident('r2', 'Resolved', ago(72 + 40 / 60), alert='a', cause='c6', resolved=ago(72)),
    incident('r3', 'Resolved', ago(486), alert='a', cause='c7', resolved=ago(480)),
    incident('c1', 'Closed', ago(30), alert='a', cause='c8', resolved=ago(29)),
]


def timed(extras=None):
    return resolve(responses(incidents={'items': TIMED}, alerts={'items': [alert('a', 'A', 'OK')]}), extras or {})


def check_figures_and_charts():
    f = []
    out = timed()
    expect(f, '7d: the five figures', [(s['title'], s['value'], s['detail'], s['tone']) for s in out['stats']],
           [('Open', '3', '1 opened in the last 24 hours', 'open'), ('Analyzing', '1', 'root-cause analysis running', 'analyzing'),
            ('Verifying', '1', 'fix applied, checks running', 'verifying'), ('Resolved', '2', 'in the last 7 days', 'resolved'),
            ('Time to resolve', '1 h 20 min', 'median over the last 7 days', 'resolved')])
    expect(f, '7d: a tile names its title key and its detail key; the Open one carries the count',
           [(s['title'], s['titleKey'], s.get('detailKey')) for s in out['stats']],
           [('Open', 'app.incidents.state.open', 'app.incidents.stats.detail-opened-n'), ('Analyzing', 'app.incidents.state.analyzing', 'app.incidents.stats.detail-analyzing'),
            ('Verifying', 'app.incidents.state.verifying', 'app.incidents.stats.detail-verifying'),
            ('Resolved', 'app.incidents.state.resolved', 'app.incidents.stats.detail-resolved-7d'),
            ('Time to resolve', 'app.incidents.stats.title-time-to-resolve', 'app.incidents.stats.detail-median-7d')])
    expect(f, 'the Open tile\'s caption count', [s.get('detailParams') for s in out['stats']][0], {'count': 1})
    # Verifying is not always in progress: ChecksUnknown=True means the checks stopped with no verdict.
    gave_up = incident('v2', 'Verifying', ago(200), alert='a', cause='c9', fix={'apply': 'x'})
    gave_up['status']['conditions'] = [{'type': 'ChecksUnknown', 'status': 'True', 'reason': 'VerifyNoVerdict'}]
    cleared = incident('v3', 'Verifying', ago(6), alert='a', cause='c10', fix={'apply': 'x'})
    cleared['status']['conditions'] = [{'type': 'ChecksUnknown', 'status': 'False', 'reason': 'Verdict'}]
    caption = lambda items: next((s['detail'] for s in resolve(responses(incidents={'items': items}, alerts={'items': [alert('a', 'A', 'OK')]}), {})['stats'] if s['title'] == 'Verifying'), '')
    expect(f, 'Verifying: what its checks are doing, never "running" once they gave up',
           [caption([gave_up]), caption([gave_up, TIMED[4]]), caption([cleared]), caption([TIMED[0]])],
           ['fix applied, checks gave no verdict', '1 with checks running, 1 with no verdict', 'fix applied, checks running', ''])
    # No analysis agent (alert-provider >= 0.2.88): the cause says so, never "analysis failed".
    no_agent = incident('n1', 'Open', ago(2), alert='a', error='leftover')
    no_agent['status']['conditions'] = [{'type': 'AnalysisUnavailable', 'status': 'True', 'reason': 'NoAnalysisAgent'}]
    failed = incident('n2', 'Open', ago(2), alert='a', error='model timed out')
    causes = {r['name']: r['cause'] for r in resolve(responses(incidents={'items': [no_agent, failed]}, alerts={'items': [alert('a', 'A', 'OK')]}), {'status': 'all'})['rows']}
    expect(f, 'no analysis agent is said as such; a real failure stays one', causes, {'n1': 'no analysis agent', 'n2': 'analysis failed'})
    stats = widget_data('Listy', 'incidents-stats', out)
    cards = widget_data('Listy', 'incidents-cards', out)
    expect(f, 'the strip takes colour and border from the data (portal.tileDefs)',
           (stats['itemTemplate']['color'], stats['itemTemplate'].get('highlight')), ({'value': '{color}'}, '{highlight}'))
    cmap = cards['itemTemplate']['color']['map']
    expect(f, 'above 0, each unresolved state wears its card colour, highlighted; Resolved and Time to resolve neutral',
           [(s['title'], s['color'], s['highlight']) for s in out['stats']],
           [('Open', cmap['Open'], True), ('Analyzing', cmap['Analyzing'], True), ('Verifying', cmap['Verifying'], True),
            ('Resolved', '', False), ('Time to resolve', '', False)])
    three = resolve(responses(incidents={'items': [incident(f'o{i}', 'Open', ago(2), alert='a') for i in range(3)]},
                              alerts={'items': [alert('a', 'A', 'OK')]}), {})
    expect(f, 'Open at 3: red and highlighted', [(s['value'], s['color'], s['highlight']) for s in three['stats']][0], ('3', 'red', True))
    out30 = timed({'range': '30d'})
    expect(f, '30d: Resolved and Time to resolve widen', [s['value'] for s in out30['stats'][3:]], ['3', '2 h'])
    out24 = timed({'range': '24h'})
    expect(f, '24h', [(s['value'], s['detail']) for s in out24['stats'][3:]],
           [('1', 'in the last 24 hours'), ('2 h', 'median over the last 24 hours')])
    expect(f, 'nothing resolved in the range: no Resolved figure and no Time to resolve one (nothing to say)',
           [s['title'] for s in resolve(responses(incidents={'items': TIMED[:5]}), {})['stats']],
           ['Open', 'Analyzing', 'Verifying'])
    for rng, unit, n in (('24h', 'hour', 24), ('7d', 'day', 7), ('30d', 'day', 30)):
        o = timed({'range': rng})
        pts = o['trend']
        opened = [p for p in pts if p['series'] == 'Opened']
        resolved = [p for p in pts if p['series'] == 'Resolved']
        expect(f, f'{rng}: one point per bucket and series, per {unit}', (len(opened), len(resolved), o['trendUnit']), (n, n, unit))
        expect(f, f'{rng}: the buckets are consecutive and end now',
               ({b['t'] - a['t'] for a, b in zip(opened, opened[1:])}, opened[-1]['t'] <= NOW.timestamp() < opened[-1]['t'] + (3600 if unit == 'hour' else 86400)),
               ({3600 if unit == 'hour' else 86400}, True))
        want_opened = {'24h': 4, '7d': 8, '30d': 9}[rng]
        want_resolved = {'24h': 1, '7d': 2, '30d': 3}[rng]
        expect(f, f'{rng}: opened and resolved in the range', (sum(p['v'] for p in opened), sum(p['v'] for p in resolved)),
               (want_opened, want_resolved))
        bars = widget_data('BarChart', 'incidents-trend', o, {'range': rng})
        expect(f, f'{rng}: the chart labels {unit}s', bars['xTimeUnit'], unit)
        f += counts.problems(f'{rng}: Opened vs resolved', bars, title='incidents', colors={'Opened': 'red', 'Resolved': 'gray'},
                             resolve_rows=lambda rows, o=o: widget_data('BarChart', 'incidents-trend', dict(o, trend=rows)))
    # Each resolved incident's week (epoch weeks, as the RESTAction buckets them) and minutes.
    by_week = {}
    for hours, minutes in ((12, 120), (72, 40), (480, 360)):
        at = (NOW - datetime.timedelta(hours=hours)).replace(microsecond=0).timestamp()
        by_week.setdefault(int(at // 604800) * 604800, []).append(minutes)
    # CHART-3: the weekly medians in the largest unit that keeps the longest readable. Here the
    # longest is 6 h: hours. Under 2 h, minutes; from 3 days, days.
    want = [{'t': t, 'v': round(sum(ms) / len(ms) / 60 * 10) / 10} for t, ms in sorted(by_week.items())]
    expect(f, 'per week: the median of each week with something resolved, in hours', (out['ttrWeekly'], out['ttrUnit']), (want, 'hours'))
    expect(f, 'the chart names the unit on its axis', widget_data('LineChart', 'incidents-ttr', out)['axis']['y']['title'], 'hours')
    # CHART-3: the chart has all 8 weeks; a week with nothing resolved is no data (a median of nothing),
    # never left out or drawn as 0; the current week is still filling. A line, unsmoothed.
    ttr = widget_data('LineChart', 'incidents-ttr', out)
    w0 = (int(NOW.timestamp()) // 604800 - 7) * 604800
    weeks = [w0 + i * 604800 for i in range(8)]
    measured = {p['t']: p['v'] for p in want}
    expect(f, 'time to resolve: all 8 weeks, in order', [p['t'] for p in ttr['data']], weeks)
    expect(f, 'time to resolve: a week with something resolved keeps its median', [p['v'] for p in ttr['data'] if p['t'] in measured],
           [measured[t] for t in weeks if t in measured])
    expect(f, 'time to resolve: a week with nothing resolved is no data',
           [(p['v'], p.get('slot')) for p in ttr['data'] if p['t'] not in measured and p['t'] != weeks[-1]],
           [(None, 'missing')] * len([t for t in weeks[:-1] if t not in measured]))
    expect(f, 'time to resolve: the current week is still filling', ttr['data'][-1].get('slot'), 'partial' if weeks[-1] in measured else 'missing')
    expect(f, 'time to resolve: a line, unsmoothed, with a slot field', (ttr.get('shapeField'), ttr.get('area'), ttr.get('slotField')), (None, None, 'slot'))
    expect(f, 'time to resolve: nothing resolved in 8 weeks, 8 weeks of no data',
           [p.get('slot') for p in widget_data('LineChart', 'incidents-ttr', dict(out, ttrWeekly=[]))['data']], ['missing'] * 8)
    quick = resolve(responses(incidents={'items': [TIMED[6]]}, alerts={'items': [alert('a', 'A', 'OK')]}), {'range': '30d'})
    expect(f, 'under 2 h: minutes', (quick['ttrWeekly'][0]['v'], quick['ttrUnit']), (40, 'minutes'))
    slow = incident('s1', 'Resolved', ago(24 * 30), alert='a', cause='c', resolved=ago(24))
    long_ = resolve(responses(incidents={'items': [slow]}, alerts={'items': [alert('a', 'A', 'OK')]}), {'range': '30d'})
    expect(f, 'from 3 days: days', (long_['ttrWeekly'][0]['v'], long_['ttrUnit'], widget_data('LineChart', 'incidents-ttr', long_)['axis']['y']['title']),
           (29.0, 'days', 'days'))
    expect(f, 'the TTR card shows the median', widget_data('Card', 'incidents-ttr-card', out)['extra'], '1 h 20 min')
    expect(f, 'by state: Open first, a slice per state with incidents; Resolved is the figure\'s 2, not every one ever',
           widget_data('PieChart', 'incidents-by-state', out)['data'],
           [{'state': 'Open', 'count': 3}, {'state': 'Analyzing', 'count': 1}, {'state': 'Verifying', 'count': 1},
            {'state': 'Resolved', 'count': 2}, {'state': 'Closed', 'count': 1}])
    return f


def check_no_model_analysis():
    """An incident no model analyses is not a failed analysis. An alert labelled
    observability.krateo.io/analysis=human (copied to its incidents) is analysed by a person, by
    design, and alert-provider writes its reason into status.error: the cause says who analyses it,
    in every state (a label does not change). Any other label value leaves a failure a failure."""
    f = []
    human_only = 'This alert is analysed by a person: no model reads what it matched.'
    rows = []
    for name, state, label in (('h1', 'Open', 'human'), ('h2', 'Closed', 'human'), ('m1', 'Open', 'model')):
        inc = incident(name, state, ago(2), alert='a', error=human_only if label == 'human' else 'model timed out')
        inc['metadata']['labels']['observability.krateo.io/analysis'] = label
        rows.append(inc)
    out = resolve(responses(incidents={'items': rows}, alerts={'items': [alert('a', 'A', 'OK')]}), {'status': 'all'})
    expect(f, 'analysed by a person, open or closed; another label value still failed',
           {r['name']: r['cause'] for r in out['rows']}, {'h1': 'analyzed by a person', 'h2': 'analyzed by a person', 'm1': 'analysis failed'})
    return f


def check_routes():
    f = []
    ex = {'projects': 'krateo-system', 'status': 'resolved', 'range': '30d', 'view': 'table'}
    out = resolve(responses(), ex)
    # The range and the view are URL-bound Segmented switches: the frontend writes the param and keeps
    # the others, so incidents-list builds no route for them; the chart owns the param, the options
    # and the default.
    expect(f, 'no range or view routes built', ('rangeChips' in out, 'viewChips' in out), (False, False))
    rng = widget_data('Segmented', 'incidents-range', out, ex)
    expect(f, 'the range: ?range=, 24h 7d 30d, 7d when absent',
           (rng['queryParam'], [o['value'] for o in rng['options']], rng['defaultValue'], rng['ariaLabel']), ('range', ['24h', '7d', '30d'], '7d', 'Time range'))
    view = widget_data('Segmented', 'incidents-view', out, ex)
    expect(f, 'the view: Summary | Full list on ?view=, Summary when absent',
           (view['queryParam'], [(o['value'], o['label']) for o in view['options']], view['defaultValue']),
           ('view', [('summary', 'Summary'), ('table', 'Full list')], 'summary'))
    expect(f, 'state chips keep range and view', [c['route'] for c in out['chips']][:2],
           ['/incidents?projects=krateo-system&range=30d&view=table', '/incidents?projects=krateo-system&status=open&range=30d&view=table'])
    href, _ = ask(out['askHref'])
    expect(f, 'Ask Agentiko keeps every param, in the page order', href, '/incidents?projects=krateo-system&status=resolved&range=30d&view=table')
    expect(f, 'an unknown range is 7d', resolve(responses(), {'range': '1y'})['range'], '7d')
    tpl = widget_data('Listy', 'incidents-status-chips', out, ex)['itemTemplate']
    expect(f, 'incidents-status-chips: chips that navigate', (tpl['rowVariant'], tpl['navigateTo']), ('chip', '{route}'))
    return f


def check_search():
    f = []
    out = resolve(responses(), {'q': ' ORDERS '})
    expect(f, 'case-insensitive, trimmed: the open ones that match', (out['q'], [r['name'] for r in out['rows']]), ('ORDERS', ['inc-lat']))
    expect(f, 'the counts follow it', (out['counts']['open'], out['counts']['verifying'], out['counts']['analyzing'], out['counts']['all']), (1, 1, 0, 2))
    expect(f, 'the figures follow it (Analyzing 0 is not drawn)', [(s['title'], s['value']) for s in out['stats'][:3]], [('Open', '1'), ('Verifying', '1')])
    expect(f, 'by target and by alert too',
           ([r['name'] for r in timed({'q': 'snowplow'})['rows']], [r['name'] for r in resolve(responses(), {'q': 'disk', 'status': 'all'})['rows']]),
           (['o2'], ['inc-disk', 'inc-res']))
    expect(f, 'every route keeps it', [c['route'] for c in out['chips']][:2],
           ['/incidents?status=all&q=ORDERS', '/incidents?q=ORDERS'])
    href, prompt = ask(out['askHref'])
    expect(f, 'Ask Agentiko keeps it and says so', (href, prompt.endswith(' These are only the incidents matching the search "ORDERS".')),
           ('/incidents?q=ORDERS', True))
    none = resolve(responses(), {'q': 'zzz'})
    expect(f, 'nothing matches: said', (widget_data('Paragraph', 'incidents-empty', none, {'q': 'zzz'})['textKey'], widget_data('Paragraph', 'incidents-empty', none, {'q': 'zzz'})['textParams']['q']), ('app.incidents.empty.no-match', 'zzz'))
    expect(f, 'nothing matches: the prompt says it, not "no incidents"', ask(none['askHref'])[1].startswith('No incident matches the search "zzz"; 5 incidents do not'), True)
    expect(f, 'the awaiting alerts are not searched', [a['name'] for a in none['awaiting']], [a['name'] for a in resolve(responses(), {})['awaiting']])
    return f


def check_layout():
    f = []
    out = resolve(responses(), {})
    expect(f, 'the page', items_of('Flex', 'page-incidents', out),
           ['incidents-page-header', 'incidents-scope', 'incidents-toolbar', 'incidents-active-search', 'incidents-stats', 'incidents-awaiting-row', 'incidents-list-card', 'incidents-charts'])
    bar = widget_data('Row', 'incidents-toolbar', out)
    expect(f, 'the toolbar: the range left, the search in a quarter (as on /marketplace), stacked when narrow',
           [(i['resourceRefId'], i['size'], i['xs']) for i in bar['items']], [('incidents-range-group', 18, 24), ('incidents-search-wrap', 6, 24)])
    expect(f, 'the search wrap holds the search', items_of('Flex', 'incidents-search-wrap', out), ['incidents-search'])
    search = widget_data('Input', 'incidents-search', out)
    expect(f, 'the search writes ?q= on Enter, at the standard size', (search['queryParam'], search['allowClear'], search['size']), ('q', True, 'middle'))
    aw = widget_data('Row', 'incidents-awaiting-row', out)
    expect(f, 'an alert firing without an incident: its card, full width, straight under the figures and above the list',
           [(i['resourceRefId'], i['size']) for i in aw['items']], [('incidents-awaiting-card', 24)])
    nothing = resolve(responses(alerts={'items': [alert('disk', 'Disk pressure', 'OK')]}), {})
    expect(f, 'no alert firing and none unread: the row has no items, so it is not drawn', widget_data('Row', 'incidents-awaiting-row', nothing)['items'], [])
    row = widget_data('Row', 'incidents-charts', out)
    expect(f, 'more than one state has incidents, one week has a median: by state and opened vs resolved, in halves from 992px, one under the other when narrow',
           [(i['resourceRefId'], i['xs'], i['lg']) for i in row['items']],
           [('incidents-by-state-card', 24, 12), ('incidents-trend-card', 24, 12)])
    expect(f, 'the row\'s cards are the same height', row['alignment'], 'stretch')
    two = timed({})
    expect(f, 'two weeks with a median: the weekly chart is drawn, the three share the row in thirds',
           (two['hasTtrWeeks'], [(i['resourceRefId'], i['lg']) for i in widget_data('Row', 'incidents-charts', two)['items']]),
           (True, [('incidents-by-state-card', 8), ('incidents-trend-card', 8), ('incidents-ttr-card', 8)]))
    expect(f, 'one week only: no line to draw, so no chart (the tile says the median)', out['hasTtrWeeks'], False)
    pie = widget_data('PieChart', 'incidents-by-state', out)
    expect(f, 'the donut and its legend name the states that have incidents, and only those',
           ([d['state'] for d in pie['data']], [l['value'] for l in pie['legendLabels']]),
           ([d['state'] for d in pie['data']], [d['state'] for d in pie['data']]))
    one = resolve(responses(alerts={'items': [alert('disk', 'Disk pressure', 'OK')]}, incidents={'items': [incident('a', 'Open', '2026-11-08T10:00:00Z', alert='disk', cause='x')]}), {})
    expect(f, 'one state only: no by-state card (the Open tile says it), the others share the row',
           [(i['resourceRefId'], i['lg']) for i in widget_data('Row', 'incidents-charts', one)['items']], [('incidents-trend-card', 24)])
    quiet = resolve(responses(alerts={'items': [alert('disk', 'Disk pressure', 'OK')]}, incidents={'items': []}), {})
    expect(f, 'nothing at all: the trend alone, the whole width', [(i['resourceRefId'], i['lg']) for i in widget_data('Row', 'incidents-charts', quiet)['items']],
           [('incidents-trend-card', 24)])
    card = widget_data('Card', 'incidents-list-card', out)
    expect(f, 'the incidents card: chips, then the cards; Summary | Full list top right',
           ([i['resourceRefId'] for i in card['items']], card['extraRefId']),
           (['incidents-status-chips', 'incidents-cards'], 'incidents-view'))
    tbl = resolve(responses(), {'view': 'table'})
    expect(f, '?view=table: the table instead', items_of('Card', 'incidents-list-card', tbl, {'view': 'table'}),
           ['incidents-status-chips', 'incidents-table'])
    for kind, name in (('Flex', 'incidents-range-group'), ('Paragraph', 'incidents-range-label'), ('Listy', 'incidents-stats'),
                       ('Card', 'incidents-by-state-card'), ('Card', 'incidents-trend-card'), ('Card', 'incidents-awaiting-card'), ('Card', 'incidents-awaiting-unread-card'),
                       ('Listy', 'incidents-awaiting')):
        widget_data(kind, name, out)
    hdr = widget_data('PageHeader', 'incidents-page-header', out)
    expect(f, 'header: the button alone, and the line from the list\'s own headerLine', [i['resourceRefId'] for i in hdr['items']], ['incidents-ask-agentiko'])
    hl = out.get('headerLine')
    quiet = hl is None or (hl['total'] + hl['open'] + hl['awaiting']) == 0
    expect(f, 'header: the line is the catalog message with the three counts and the range', (hdr.get('subtitle'), hdr.get('subtitleKey', ''), hdr.get('subtitleParams', {})),
           ('', '', {}) if quiet else ('', 'app.incidents.header.line', {'total': hl['total'], 'open': hl['open'], 'awaiting': hl['awaiting'], 'range': hl['range']}))
    btn = tbi.resolved_widget(CH, 'Button', 'incidents-ask-agentiko', out, {}, 'ask button')['spec']
    expect(f, 'button: the RA\'s link', btn['widgetData']['actions']['navigate'][0]['path'], out['askHref'])
    expect(f, 'button: label and intent', (btn['widgetData']['label'], btn['widgetData']['intent']), ('Ask Agentiko →', 'agentiko'))
    expect(f, 'button, no data: the list', tbi.widget(CH, 'Button', 'incidents-ask-agentiko', 'actions', {}, {})['navigate'][0]['path'], '/incidents')
    return f


def check_cards_and_table():
    f = []
    out = timed()
    cards = widget_data('Listy', 'incidents-cards', out)
    tpl = cards['itemTemplate']
    expect(f, 'a card per incident, opening it', (tpl['rowVariant'], tpl['navigateTo'], tpl['secondaryText'], tpl['description']),
           ('card', '/incidents/{namespace}/{name}', '{cardState}', '{cause}'))
    # INC-3: the footer is when it opened and its number; the target is the table's alone.
    expect(f, 'the footer: opened (a time token, with a fallback path) and the number',
           tpl['subSecondaryText'], 'Opened {ago:{triggeredAt|age}}{fromAlert}')
    expect(f, 'the card names no target', any('target' in str(v) for v in tpl.values()), False)
    rows = {r['name']: r for r in cards['dataSource']}
    expect(f, 'the open ones, newest first', list(rows), ['o1', 'o2', 'o3'])
    expect(f, 'target: the composition the analysis read, else the first object',
           [rows[n]['target'] for n in ('o1', 'o2', 'o3')], ['fireworksapps/fw-prod', 'deployments/snowplow', ''])
    expect(f, 'category, capitalized', [rows[n]['category'] for n in ('o1', 'o2')], ['Permission', ''])
    expect(f, 'a wrench where a fix can be applied (applyAction or an apply script)',
           [rows[n]['fixIcon'] for n in ('o1', 'o2', 'o3')], ['fa-wrench', '', 'fa-wrench'])
    ver = widget_data('Listy', 'incidents-cards', timed({'status': 'verifying'}), {'status': 'verifying'})['dataSource']
    expect(f, 'no wrench once it is not Open', [r['fixIcon'] for r in ver], [''])
    expect(f, 'cards: two columns from xl with several cards, one full-width card with a single one',
           (widget_data('Listy', 'incidents-cards', timed({}), {})['grid']['xl'],
            widget_data('Listy', 'incidents-cards', timed({'status': 'verifying'}), {'status': 'verifying'})['grid']['xl']), (2, 1))
    expect(f, 'the state pill on a card only where states mix (All); under one state the chip says it',
           ([r['cardState'] for r in resolve(responses(), {'status': 'open'})['rows']][:2], [r['cardStateKey'] for r in resolve(responses(), {'status': 'open'})['rows']][:2],
            sorted({r['cardState'] for r in resolve(responses(), {'status': 'all'})['rows']})[:2], [r['cardStateKey'] for r in resolve(responses(), {'status': 'all'})['rows']][:1] != ['']),
           (['', ''], ['', ''], ['Analyzing', 'Open'], True))
    # INC-7: the tile's mark is the state's, so a Resolved card shows no warning triangle.
    expect(f, 'the tile mark is the row\'s', tpl['icon'], '{stateIcon}')
    every = widget_data('Listy', 'incidents-cards', resolve(responses(), {'status': 'all'}), {'status': 'all'})['dataSource']
    expect(f, 'a mark per state', sorted({(r['state'], r['stateIcon']) for r in every}),
           [('Analyzing', 'fa-magnifying-glass'), ('Open', 'fa-triangle-exclamation'), ('Resolved', 'fa-circle-check'),
            ('Verifying', 'fa-hourglass-half')])
    closed = resolve(responses(incidents={'items': [incident('c1', 'Closed', ago(30), alert='disk', resolved=ago(2))]}), {'status': 'closed'})
    expect(f, 'a Closed card: the cross', [r['stateIcon'] for r in closed['rows']], ['fa-circle-xmark'])
    table = widget_data('Table', 'incidents-table', out, {'view': 'table'})
    expect(f, 'the table: every column, but Severity while no incident in the list carries one', ([c['valueKey'] for c in table['columns']], [[c['valueKey'] for c in row][0] for row in table['dataSource']][:1]),
           (['title', 'cause', 'category', 'target', 'state', 'age'], ['title']))
    first = {c['valueKey']: c.get('stringValue') for c in table['dataSource'][0]}
    expect(f, 'the table row', (first['title'], first['category'], first['target'], first['state']), ('A', 'Permission', 'fireworksapps/fw-prod', 'Open'))
    expect(f, 'the state pill names its word by key', [(c['stringValue'], c.get('stringValueKey')) for c in table['dataSource'][0] if c['valueKey'] == 'state'], [('Open', 'app.incidents.state-word.open')])
    return f


def check_open_incident_of_an_alert_that_is_over_is_gray():
    """Decision of 24 Dec: an Open incident is gray once its alert is over (the word stays "Open"), red only while the alert is active. An alert that
    could not be read, one that no longer exists, one that is not evaluated or paused, and an incident with no alert are not "over": red."""
    f = []
    def al(state, evaluated=True, paused=False):
        a = alert('a', 'A', state=state, paused=paused)
        if evaluated:
            a['status']['hyperdxAlertId'] = 'h1'
        return a
    def tone(alerts, alert_name='a', failed=False):
        resp = {'incidents': {'items': [incident('i1', 'Open', ago(30), alert=alert_name)]}, 'alerts': ['boom'] if failed else {'items': alerts}}
        out = resolve(resp, {'status': 'open'})
        row = out['rows'][0]
        return (row['state'], row['stateTone'])
    cases = [('alert OK, evaluated', tone([al('OK')]), ('Open', 'OpenOver')),
             ('alert firing', tone([al('ALERT')]), ('Open', 'Open')),
             ('alert pending', tone([al('PENDING')]), ('Open', 'Open')),
             ('alert OK but not evaluated', tone([al('OK', evaluated=False)]), ('Open', 'Open')),
             ('alert OK but paused', tone([al('OK', paused=True)]), ('Open', 'Open')),
             ('the alert no longer exists', tone([]), ('Open', 'Open')),
             ('the alerts could not be read', tone([], failed=True), ('Open', 'Open')),
             ('an incident with no alert', tone([al('OK')], alert_name=None), ('Open', 'Open'))]
    for label, got, want in cases:
        expect(f, 'Open incident, ' + label + ': the word stays, the tone says gray or red', got, want)
    # the other states keep their own colour whatever the alert does
    res = resolve({'incidents': {'items': [incident('v1', 'Verifying', ago(30), alert='a'), incident('r1', 'Resolved', ago(30), alert='a', resolved=ago(2))]}, 'alerts': {'items': [al('OK')]}}, {'status': 'all'})
    expect(f, 'Verifying and Resolved are not touched', sorted((r['state'], r['stateTone']) for r in res['rows']), [('Resolved', 'Resolved'), ('Verifying', 'Verifying')])
    # the counts do not change with the colour
    c_over = resolve({'incidents': {'items': [incident('i1', 'Open', ago(30), alert='a')]}, 'alerts': {'items': [al('OK')]}}, {'status': 'open'})['counts']
    c_red = resolve({'incidents': {'items': [incident('i1', 'Open', ago(30), alert='a')]}, 'alerts': {'items': [al('ALERT')]}}, {'status': 'open'})['counts']
    expect(f, 'the filter counts are the same, over or firing', c_over, c_red)
    # the line that says WHY: back to OK (with the time the alert carries), still firing, and nothing for an alert not read, not evaluated, paused or gone
    def line(alerts, alert_name='a', failed=False, state='Open'):
        resp = {'incidents': {'items': [incident('i1', state, ago(30), alert=alert_name)]}, 'alerts': ['boom'] if failed else {'items': alerts}}
        row = resolve(resp, {'status': 'all'})['rows'][0]
        return (row['alertLineKey'], row['alertLine'], row['alertLineParams']['when'] != '')
    ok_t = al('OK'); ok_t['status']['okSince'] = '2026-12-24T03:00:00Z'
    ok_s = al('OK'); ok_s['status']['stateSince'] = '2026-12-24T04:00:00Z'
    expect(f, 'alert back to OK with okSince: the sentence with the time', line([ok_t]), ('app.incidents.cards.alert-over', 'Alert back to OK {when} · waiting for a person', True))
    expect(f, 'alert back to OK, only stateSince: the time is that', line([ok_s])[0:1] + line([ok_s])[2:], ('app.incidents.cards.alert-over', True))
    expect(f, 'alert back to OK, no time at all: the sentence without a time, none made up', line([al('OK')]), ('app.incidents.cards.alert-over-nowhen', 'Alert back to OK · waiting for a person', False))
    expect(f, 'alert still firing', line([al('ALERT')]), ('app.incidents.cards.alert-firing', 'Alert still firing', False))
    for label, got in (('pending', line([al('PENDING')])), ('not evaluated', line([al('OK', evaluated=False)])), ('paused', line([al('OK', paused=True)])), ('gone', line([])),
                       ('unreadable', line([], failed=True)), ('no alert', line([al('OK')], alert_name=None)), ('Verifying, not Open', line([al('OK')], state='Verifying'))):
        expect(f, 'no line for an alert ' + label, got[:2], ('', ''))
    # the TABLE's cell is the short text; a dash (no text) only where none is planned, and where the alert could not be READ it says so
    def cell(alerts, alert_name='a', failed=False, state='Open'):
        resp = {'incidents': {'items': [incident('i1', state, ago(30), alert=alert_name)]}, 'alerts': ['boom'] if failed else {'items': alerts}}
        row = resolve(resp, {'status': 'all'})['rows'][0]
        return (row['alertCellKey'], row['alertCell'])
    expect(f, 'table cell: back to OK with a time', cell([ok_t]), ('app.incidents.table.alert-over', 'Back to OK {when}'))
    expect(f, 'table cell: back to OK without a time', cell([al('OK')]), ('app.incidents.table.alert-over-nowhen', 'Back to OK'))
    expect(f, 'table cell: still firing', cell([al('ALERT')]), ('app.incidents.table.alert-firing', 'Still firing'))
    expect(f, 'table cell: the alert could not be read says so', cell([], failed=True), ('app.incidents.table.alert-unread', "Couldn’t be read"))
    for label, got in (('pending', cell([al('PENDING')])), ('not evaluated', cell([al('OK', evaluated=False)])), ('paused', cell([al('OK', paused=True)])), ('gone', cell([])),
                       ('no alert', cell([al('OK')], alert_name=None)), ('Verifying, not Open', cell([al('OK')], state='Verifying')), ('unreadable but no alert named', cell([], alert_name=None, failed=True))):
        expect(f, 'table cell: no text (a dash) for an alert ' + label, got, ('', ''))
    # the scope line never says "no namespace" above incidents it shows
    rows_ns = incident('i9', 'Open', ago(30), alert='a'); rows_ns['metadata']['namespace'] = 'team-a'
    sc = resolve({'incidents': {'items': [rows_ns]}, 'alerts': {'items': [al('OK')]}}, {'status': 'all'}, read=[])['scope']['kind']
    sc0 = resolve({'incidents': {'items': []}, 'alerts': {'items': []}}, {'status': 'all'}, read=[])['scope']['kind']
    expect(f, 'incidents shown and an empty namespace list: the scope is the namespaces of the incidents; with none at all it says none', (sc, sc0), ('one', 'empty'))
    # the card and the table colour from the tone
    cards = CH.get('Listy', 'incidents-cards')['spec']['widgetData']['itemTemplate']
    expect(f, 'the card draws the alert line in its own slot (statusNote), keyed, not in the cause or the Affected line',
           (cards['statusNote'], cards['statusNoteKeyField'], cards['statusNoteParamsField'], cards['description'], cards['descriptionNote']), ('{alertLine}', 'alertLineKey', 'alertLineParams', '{cause}', '{affectedNote}'))
    tcols = {c['valueKey']: c for c in CH.get('Table', 'incidents-table')['spec']['widgetData']['columns']}
    expect(f, 'the table has an Alert column; on a phone the five secondary columns stack under the title and the state stays a column of its own', (tcols['alert']['titleKey'], [(k, tcols[k].get('stackBelow')) for k in ('cause', 'category', 'target', 'alert', 'age')], tcols['state'].get('stackBelow'), tcols['title'].get('stackBelow')), ('app.incidents.table.column-alert', [(k, 520) for k in ('cause', 'category', 'target', 'alert', 'age')], None, None))
    expect(f, 'the card: the tile (and so its tag) is coloured by the tone, OpenOver gray', (cards['color']['value'], cards['color']['map']['Open'], cards['color']['map']['OpenOver']), ('{stateTone}', 'red', 'gray'))
    out = resolve({'incidents': {'items': [incident('i1', 'Open', ago(30), alert='a')]}, 'alerts': {'items': [al('OK')]}}, {'status': 'open', 'view': 'table'})
    table = widget_data('Table', 'incidents-table', out, {'view': 'table'})
    expect(f, 'the table: the state tag is gray and still says Open', [(c['stringValue'], c['color']) for c in table['dataSource'][0] if c['valueKey'] == 'state'], [('Open', 'gray')])
    ac = [c for c in table['columns'] if c['valueKey'] == 'alert']
    expect(f, 'the resolved table has the Alert column and its cell says the sentence by key', (len(ac), ac[0].get('stackBelow'), [(c.get('stringValueKey'), c.get('stringValue')) for c in table['dataSource'][0] if c['valueKey'] == 'alert']), (1, 520, [('app.incidents.table.alert-over-nowhen', 'Back to OK')]))
    return f


def check_severity_is_text_and_absent_when_unknown():
    """INC-3: severity (a planned status.severity from the observability provider) is a text tag in the table's first
    column, in words and colour; an incident that carries none shows nothing there, never a guess."""
    f = []
    def with_sev(name, sev):
        i = incident(name, 'Open', '2026-11-08T10:00:00Z', alert='disk', cause='x')
        if sev is not None:
            i['status']['severity'] = sev
        return i
    out = resolve(responses(incidents={'items': [with_sev('a', 'critical'), with_sev('b', 'High'), with_sev('c', 'MEDIUM'),
                                                 with_sev('d', 'low'), with_sev('e', None), with_sev('f', 'urgent')]}), {'view': 'table'})
    table = widget_data('Table', 'incidents-table', out, {'view': 'table'})
    expect(f, 'the column says Severity', (table['columns'][0]['title'], table['columns'][0]['titleKey']),
           ('Severity', 'app.incidents.table.column-severity'))
    expect(f, 'with a severity in the list the column follows the incident (the first column) and every row has its cell', ([c['valueKey'] for c in table['columns']][:2], {row[0]['valueKey'] for row in table['dataSource']}), (['sev', 'title'], {'sev'}))
    got = []
    for row in table['dataSource']:
        cells = {c['valueKey']: c for c in row}
        got.append((cells['sev']['kind'], cells['sev']['stringValue'], cells['sev'].get('stringValueKey'), cells['sev'].get('color')))
    K = 'app.incidents.severity.'
    expect(f, 'each word with its key and colour; none or an unknown value reads Not set, never Low', sorted(got),
           sorted([('tag', 'Critical', K + 'critical', 'red'), ('tag', 'High', K + 'high', 'orange'), ('tag', 'Medium', K + 'medium', 'blue'),
                   ('tag', 'Low', K + 'low', 'gray'), ('jsonSchemaType', 'Not set', K + 'unset', 'faint'), ('jsonSchemaType', 'Not set', K + 'unset', 'faint')]))
    return f


def check_columns_without_values_are_absent():
    """A column in which no incident of the list has a value (Category, Target) is not drawn, as Severity is not:
    a column that says a dash on every row says nothing. One value brings the column, and its cell on every row."""
    f = []
    ex = {'view': 'table'}
    def cols(items):
        out = resolve(responses(incidents={'items': items}), ex)
        t = widget_data('Table', 'incidents-table', out, ex)
        return [c['valueKey'] for c in t['columns']], {tuple(c['valueKey'] for c in row) for row in t['dataSource']}
    bare = [incident('a', 'Open', '2026-11-08T10:00:00Z', alert='disk', cause='x'), incident('b', 'Open', '2026-11-08T11:00:00Z', alert='disk', cause='y')]
    keys, rows = cols(bare)
    expect(f, 'no category, no target, no severity: the incident, the root cause, the state, the age',
           (keys, rows), (['title', 'cause', 'state', 'age'], {('title', 'cause', 'state', 'age', 'name', 'namespace')}))
    withcat = [incident('a', 'Open', '2026-11-08T10:00:00Z', alert='disk', cause='x', category='config'), bare[1]]
    keys, rows = cols(withcat)
    expect(f, 'one category brings the column, and a cell on every row', (keys, {r[2] for r in rows}), (['title', 'cause', 'category', 'state', 'age'], {'category'}))
    return f


def check_awaiting():
    f = []
    alerts = [alert('disk-free', 'ClickHouse disk below 20% free', opens=('False', 'AggregatedValue', AGG), typ='Metric'),
              alert('cost', 'LLM spend over budget', opens=('False', 'AggregatedValue', AGG), typ='LogValue'),
              alert('pull', 'Image pull failing', opens=('True', 'CountsRecords', 'A firing opens an incident.'), typ='Logs'),
              alert('muted', 'Muted alert', paused=True, opens=('False', 'Paused', 'Paused.'), typ='Logs'),
              alert('older', 'Older provider')]  # no condition: an alert-provider before OpensIncidents
    out = resolve(responses(incidents={'items': []}, alerts={'items': alerts}), {})
    expect(f, 'why each has no incident, the not-yet ones first, paused left out',
           [(a['name'], a['detail']) for a in out['awaiting']],
           [('Image pull failing', 'Incident not opened yet'), ('Older provider', ''),
            ('ClickHouse disk below 20% free', 'Metric · opens no incidents'), ('LLM spend over budget', 'Value · opens no incidents')])
    # A planned maintenance window: the CURRENT one is status.suppressedBy (alert-provider 0.2.99), never the condition's message.
    MSG = 'suppressed for maintenance: from-the-message'
    def sup(name, display, by=None, msg=MSG):
        a = alert(name, display, opens=('False', 'MaintenanceWindow', msg), typ='Logs')
        if by is not None:
            a['status']['suppressedBy'] = by
        return a
    mw = sup('open', 'Disk pressure', {'window': 'nightly-scale-down'})
    mw2 = sup('until', 'Queue depth', {'window': 'nightly-scale-down', 'until': '2026-12-19T03:00:00Z'})
    mw2['status']['lastSuppressed'] = {'window': 'a-past-one', 'at': '2026-11-09T01:00:00Z'}
    mw3 = sup('absent', 'No field', None)
    mw4 = sup('else', 'Says else', None, msg='the provider says something else')
    odd = alert('odd', 'Odd reason', opens=('False', 'SomethingNew', 'because the provider says so'), typ='Logs')
    out2 = resolve(responses(incidents={'items': []}, alerts={'items': [mw, mw2, mw3, mw4, odd]}), {})
    by = {a['name']: a for a in out2['awaiting']}
    expect(f, 'a window still open: names it, no until', (by['Disk pressure']['detail'], by['Disk pressure']['detailKey'], by['Disk pressure']['detailParams']),
           ('Suppressed for maintenance: nightly-scale-down', 'app.incidents.awaiting.detail-maintenance', {'window': 'nightly-scale-down', 'until': ''}))
    expect(f, 'a window with until: the until key, the instant as a moment token; lastSuppressed does not name the current window',
           (by['Queue depth']['detailKey'], by['Queue depth']['detailParams'], by['Queue depth']['detail']),
           ('app.incidents.awaiting.detail-maintenance-until', {'window': 'nightly-scale-down', 'until': '{moment:2026-12-19T03:00:00Z}'},
            'Suppressed for maintenance: nightly-scale-down, until {moment:2026-12-19T03:00:00Z}'))
    expect(f, 'MaintenanceWindow with no suppressedBy invents no window (the message is not parsed)', (by['No field']['detail'], by['No field']['detailKey'], by['No field']['detailParams']),
           ('Opens no incidents', 'app.incidents.awaiting.detail-no-incidents', {'window': '', 'until': ''}))
    expect(f, 'a MaintenanceWindow message that says something else is not shown as a window nor parsed', (by['Says else']['detail'], by['Says else']['detailKey']),
           ('Opens no incidents', 'app.incidents.awaiting.detail-no-incidents'))
    expect(f, 'a reason the chart does not know shows the condition\'s own message, unkeyed', (by['Odd reason']['detail'], 'detailKey' in by['Odd reason']), ('because the provider says so', False))
    prompts = {a['name']: ask(a['askHref'])[1] for a in out['awaiting']}
    expect(f, 'a metric alert\'s prompt says it never opens one', prompts['ClickHouse disk below 20% free'],
           'Investigate the "ClickHouse disk below 20% free" observability alert — it is firing but has no open incident. '
           'It never opens one: ' + AGG + ' Run a root-cause analysis and give me the concrete next steps.')
    expect(f, 'a counting alert\'s prompt is unchanged', prompts['Image pull failing'],
           'Investigate the "Image pull failing" observability alert — it is firing but has no open incident. '
           'Run a root-cause analysis and give me the concrete next steps.')
    lst = widget_data('Listy', 'incidents-awaiting', out)
    expect(f, 'the list: alert, why, a row opens the alert\'s page',
           ([(a['name'], a['detail']) for a in lst['dataSource']], lst['itemTemplate']['navigateTo'], lst['header']),
           ([(a['name'], a['detail']) for a in out['awaiting']], '{alertRoute}', ''))
    import re
    expect(f, 'each row names its alert\'s page, /alerts/<namespace>/<name>',
           sorted(bool(re.fullmatch(r'/alerts/[^/]+/' + x['metadata']['name'], a['alertRoute'])) for a, x in
                  zip(sorted(out['awaiting'], key=lambda r: r['alertRoute']), sorted([x for x in alerts if x['metadata']['name'] != 'muted'], key=lambda x: '/' + x['metadata']['name']))),
           [True] * len(out['awaiting']))
    tpl = lst['itemTemplate']
    expect(f, 'Open alert and Investigate are both visible buttons on the row, nothing in a menu; Open alert is a plain button, not the Agentiko entry point, so it stays usable with Agentiko off (issue #839)',
           (tpl['rowActionsDisplay'], [(r['actionId'], r['labelKey'], r['type'], r.get('intent')) for r in tpl['rowActions']]),
           ('buttons', [('open-alert', 'app.incidents.awaiting.action-open-alert', 'default', None),
                        ('investigate', 'app.incidents.awaiting.action-investigate', 'default', 'agentiko')]))
    expect(f, 'Open alert goes to the row\'s own alert page, Investigate opens the rail',
           [(n['id'], n['pathValueKey']) for n in lst['actions']['navigate']], [('open-alert', 'alertRoute'), ('investigate', 'askHref')])
    expect(f, 'since-when is a keyed line from the row\'s own fields',
           (tpl['subSecondaryText'], tpl['subSecondaryTextKeyField'], tpl['subSecondaryTextParamsField']),
           ('{sinceText}', 'sinceTextKey', 'sinceTextParams'))
    expect(f, 'an Alert without stateSince has no since line', [a['sinceTextKey'] for a in out['awaiting']], [''] * len(out['awaiting']))
    timed = [dict(x, status=dict(x['status'], stateSince='2026-11-08T10:00:00Z')) if x['spec']['displayName'] == 'Image pull failing' else x for x in alerts]
    out2 = resolve(responses(incidents={'items': []}, alerts={'items': timed}), {})
    row = next(a for a in out2['awaiting'] if a['name'] == 'Image pull failing')
    expect(f, 'a firing Alert says since when, the time written by the browser',
           (row['sinceTextKey'], row['sinceTextParams']['when'], row['sinceText']),
           ('app.incidents.awaiting.firing-since', '{moment:2026-11-08T10:00:00Z}', 'Firing since {moment:2026-11-08T10:00:00Z}'))
    expect(f, 'every row carries the label key Investigate shows',
           [(a['label'], a['labelKey']) for a in out['awaiting']],
           [('Investigate →', 'app.incidents.awaiting.action-investigate')] * len(out['awaiting']))
    return f


# Display names as alert authors write them. The sanitizer exists to drop a decorative emoji
# (7f414fb, "strip the leading emoji"); punctuation such as the em dash is part of the name.
NAMES = [('Krateo — composition reconcile errors', 'Krateo — composition reconcile errors'),
         ('🚨 Pod crash-looping', 'Pod crash-looping'),
         ('⚠️  Disk  full ', 'Disk full'),
         ('👩🏽‍💻 Dev box', 'Dev box'),
         ('Café · ünïcode – ok', 'Café · ünïcode – ok')]


def check_display_names():
    f = []
    alerts = [alert(f'a{i}', shown, 'OK') for i, (shown, _) in enumerate(NAMES)]
    incs = [incident(f'i{i}', 'Open', ago(10 + i), alert=f'a{i}', cause='c') for i in range(len(NAMES))]
    out = resolve(responses(incidents={'items': incs}, alerts={'items': alerts}), {})
    got = {r['alert']: r['title'] for r in out['rows']}
    for i, (shown, want) in enumerate(NAMES):
        expect(f, f'display name {shown!r}: the emoji dropped, the punctuation kept, one space, trimmed', got.get(f'a{i}'), want)
    titles = [c['title'] for c in widget_data('Listy', 'incidents-cards', out)['dataSource']]
    expect(f, 'and so does the card title', NAMES[0][1] in titles, True)
    return f


def check_filter_keys():
    f = []
    for d in CH.docs:
        if d.get('apiVersion', '').startswith('widgets.templates.krateo.io/') and d['metadata']['name'].startswith(('incidents-', 'page-incidents')):
            expect(f, f'{d["kind"]} {d["metadata"]["name"]} declares every page param', d['spec'].get('keyExtras'), KX)
    root = CH.get('Flex', 'page-incidents')
    expect(f, 'the page root names them', root['metadata']['annotations'].get('krateo.io/filter-keys'), ','.join(KX))
    return f


def check_resolved_in_range():
    f = []
    for rng, want in (('24h', ['r1']), (None, ['r1', 'r2']), ('30d', ['r1', 'r2', 'r3'])):
        ex = {'status': 'resolved', **({'range': rng} if rng else {})}
        incs = TIMED + [incident('r-noat', 'Resolved', ago(2), alert='a', cause='c9')]  # Resolved, no resolution.at
        out = resolve(responses(incidents={'items': incs}, alerts={'items': [alert('a', 'A', 'OK')]}), ex)
        tile = {s['title']: s['value'] for s in out['stats']}['Resolved']
        chip = {c['label']: c['count'] for c in out['chips']}['Resolved']
        cards = [r['name'] for r in widget_data('Listy', 'incidents-cards', out, ex)['dataSource']]
        table = widget_data('Table', 'incidents-table', out, {**ex, 'view': 'table'})['dataSource']
        names = [{c['valueKey']: c.get('stringValue') for c in row}['name'] for row in table]
        expect(f, f'{rng or "7d"}: Resolved figure == chip count == cards == table rows, only the range\'s',
               (tile, chip, cards, names, out['matched']), (str(len(want)), len(want), want, want, len(want)))
        expect(f, f'{rng or "7d"}: the live chips and All count every incident; Closed, its range\'s (c1, closed 29 h ago)',
               [(c['label'], c['count']) for c in out['chips'] if c['label'] != 'Resolved'],
               [('All', 10), ('Open', 3), ('Analyzing', 1), ('Verifying', 1)] + ([] if rng == '24h' else [('Closed', 1)]))
    out = resolve(responses(incidents={'items': TIMED[:5] + TIMED[7:]}, alerts={'items': [alert('a', 'A', 'OK')]}),
                  {'status': 'resolved'})  # only r3, 20 days ago
    expect(f, 'none resolved in the range: zero, the empty line says the range',
           ({s['title']: s['value'] for s in out['stats']}.get('Resolved', 'not drawn'), out['rows'], items_of('Card', 'incidents-list-card', out, {'status': 'resolved'}),
            empty_said(widget_data('Paragraph', 'incidents-empty', out, {'status': 'resolved'}))),
           ('not drawn', [], ['incidents-status-chips', 'incidents-empty'], ('app.incidents.empty.resolved', '7d')))
    out24 = resolve(responses(incidents={'items': TIMED[:5]}), {'status': 'resolved', 'range': '24h'})
    expect(f, '24h: the empty line follows the range',
           empty_said(widget_data('Paragraph', 'incidents-empty', out24, {'status': 'resolved', 'range': '24h'})), ('app.incidents.empty.resolved', '24h'))
    _, prompt = ask(out['askHref'])
    expect(f, 'none resolved in the range: the prompt says so', prompt,
           'No incident was resolved in the last 7 days; my 7 incidents are in other states or resolved before that, with '
           'no alert firing without an incident. Tell me whether anything here needs attention — grounded in the evidence on this page.')
    return f


def check_closed_in_range():
    """UX audit INC-4: with 7d picked, the Resolved figure and chip said 3 while the donut's Resolved
    slice and the Closed chip counted every incident ever. Both states an incident ends in are the
    range's: the Closed chip, its cards and table, and each donut slice are the chip's own count."""
    f = []
    closed = [incident('k1', 'Closed', ago(30), alert='a', cause='k1', resolved=ago(20)),
              incident('k2', 'Closed', ago(200), alert='a', cause='k2', resolved=ago(100)),
              incident('k3', 'Closed', ago(800), alert='a', cause='k3', resolved=ago(700)),
              incident('k-noat', 'Closed', ago(2), alert='a', cause='k4')]  # Closed, no resolution.at: in no range
    incs = TIMED[:8] + closed
    for rng, want in (('24h', ['k1']), (None, ['k1', 'k2']), ('30d', ['k1', 'k2', 'k3'])):
        ex = {'status': 'closed', **({'range': rng} if rng else {})}
        out = resolve(responses(incidents={'items': incs}, alerts={'items': [alert('a', 'A', 'OK')]}), ex)
        chip = {c['label']: c['count'] for c in out['chips']}
        cards = [r['name'] for r in widget_data('Listy', 'incidents-cards', out, ex)['dataSource']]
        table = widget_data('Table', 'incidents-table', out, {**ex, 'view': 'table'})['dataSource']
        names = [{c['valueKey']: c.get('stringValue') for c in row}['name'] for row in table]
        expect(f, f'{rng or "7d"}: Closed chip count == cards == table rows, only the range\'s',
               (chip['Closed'], cards, names, out['matched']), (len(want), want, want, len(want)))
        donut = {d['state']: d['count'] for d in widget_data('PieChart', 'incidents-by-state', out, ex)['data']}
        expect(f, f'{rng or "7d"}: each donut slice is its chip\'s count (no slice for a zero)',
               donut, {c['label']: c['count'] for c in out['chips'] if c['label'] != 'All' and c['count'] > 0})
        expect(f, f'{rng or "7d"}: All is every incident', chip['All'], len(incs))
    return f


def check_full_list_shows_all():
    f = []
    act = lambda o: [c['label'] for c in o['chips'] if c['active']]
    out = resolve(responses(), {'view': 'table'})
    expect(f, 'Full list with no ?status shows every incident', (out['status'], len(out['rows'])), ('all', 5))
    expect(f, 'Full list with no ?status: All is the active chip', act(out), ['All'])
    out = resolve(responses(), {})
    expect(f, 'Summary with no ?status still defaults to Open', (out['status'], len(out['rows']), act(out)), ('open', 2, ['Open']))
    out = resolve(responses(), {'view': 'table', 'status': 'resolved'})
    expect(f, 'Full list with ?status=resolved: the picked state applies and is active', (len(out['rows']), act(out)), (1, ['Resolved']))
    out = resolve(responses(), {'view': 'table', 'status': 'open'})
    expect(f, 'Full list with ?status=open: Open applies and is active', (len(out['rows']), act(out)), (2, ['Open']))
    chips = {c['label']: c['route'] for c in resolve(responses(), {'view': 'table'})['chips']}
    expect(f, 'Full list: the Open chip names its state, the All chip is the default and leaves it out',
           (chips['Open'], chips['All']), ('/incidents?status=open&view=table', '/incidents?view=table'))
    return f


def check_tile_routes():
    f = []
    ex = {'projects': 'krateo-system', 'status': 'verifying', 'range': '30d', 'view': 'table', 'q': 'a b'}
    out = timed(ex)
    ex_all = {k: v for k, v in ex.items() if k != 'q'}  # with the search nothing matches: no figure but Open is drawn
    out_all = timed(ex_all)
    chip = {c['label']: c['route'] for c in out_all['chips']}
    expect(f, 'a state figure routes as its chip (view, range, projects kept); Time to resolve does not',
           [(s['title'], s['route']) for s in out_all['stats']],
           [(t, chip.get(t, '/incidents?projects=krateo-system&status=open&range=30d&view=table')) for t in ('Open', 'Analyzing', 'Verifying', 'Resolved')] + [('Time to resolve', '')])
    expect(f, 'Open is the Summary default, not the Full list one: it is named in the table view, the rest kept', out['stats'][0]['route'],
           '/incidents?projects=krateo-system&status=open&range=30d&view=table&q=a%20b')
    zero = resolve(responses(incidents={'items': []}), {}, all_ns=True)
    expect(f, 'a zero Open figure still routes (the others are not drawn at 0)', [s['route'] for s in zero['stats']], ['/incidents'])
    failed = resolve(responses(incidents=['dial tcp: i/o timeout']), ex)
    expect(f, 'a failed read is not clickable', [s['route'] for s in failed['stats']], [''] * 5)
    tpl = widget_data('Listy', 'incidents-stats', out, ex)['itemTemplate']
    expect(f, 'the figures navigate to their route', (tpl['rowVariant'], tpl['navigateTo']), ('statistic', '{route}'))
    return f


def ordinal_label(inc, items):
    """incident-detail's ordinalLabel for `inc`, over the same namespace list."""
    ra = CH.get('RESTAction', 'incident-detail')
    data = {'name': inc['metadata']['name'], 'namespace': 'krateo-system', 'incident': inc,
            'incidents': {'items': items}, 'incidentApplies': {'items': []}}
    return tbi.jq(ra['spec']['filter'], data)['ordinalLabel']


def check_ordinal():
    """INC-3: "24th from this alert" on the card, the number the incident's own page gives it."""
    f = []
    cert = [incident(f'cert-{i:02d}', 'Open' if i % 3 else 'Resolved', ago(200 - i * 5), alert='cert',
                     cause=f'cause {i}', resolved=None if i % 3 else ago(1)) for i in range(1, 25)]
    # Two of one alert at the same second: by name, as on the incident page.
    tie = [incident('tie-b', 'Open', '2026-11-20T10:00:00Z', alert='tie'), incident('tie-a', 'Open', '2026-11-20T10:00:00Z', alert='tie')]
    lone = incident('lone', 'Open', ago(3), cause='no alert names it')
    items = cert + tie + [lone]
    out = resolve(responses(incidents={'items': items}), {'status': 'all'})
    rows = {r['name']: r for r in out['rows']}
    expect(f, 'the newest of 24: 24th', (rows['cert-24']['ordinal'], rows['cert-24']['fromAlert']), ('24th', ' · 24th from this alert'))
    expect(f, 'suffixes', [rows[f'cert-{i:02d}']['ordinal'] for i in (1, 2, 3, 11, 12, 13, 21, 22, 23)],
           ['1st', '2nd', '3rd', '11th', '12th', '13th', '21st', '22nd', '23rd'])
    expect(f, 'a tie: by name', (rows['tie-a']['ordinal'], rows['tie-b']['ordinal']), ('1st', '2nd'))
    expect(f, 'no alert: no number, and the footer says only when it opened',
           (rows['lone']['ordinal'], rows['lone']['fromAlert'], rows['lone']['triggeredAt'] != ''), ('', '', True))
    # Counted over every incident, not the state on screen: the Resolved ones still come before.
    open_rows = {r['name']: r['ordinal'] for r in resolve(responses(incidents={'items': items}), {})['rows']}
    expect(f, 'Open on screen: the place among all of the alert\'s incidents', open_rows.get('cert-23'), '23rd')
    # One rule: the incident page numbers every incident the same.
    for inc in [cert[0], cert[10], cert[23], tie[0], tie[1], lone]:
        n = inc['metadata']['name']
        want = '' if rows[n]['ordinal'] == '' else ('First incident from this alert' if rows[n]['ordinal'] == '1st'
                                                   else f'{rows[n]["ordinal"]} incident from this alert')
        expect(f, f'{n}: the incident page gives the same number', ordinal_label(inc, items), want)
    w = widget_data('Listy', 'incidents-cards', out, {'status': 'all'})
    first = next(r for r in w['dataSource'] if r['name'] == 'cert-24')
    expect(f, 'the footer, as the browser gets it before the token is written',
           w['itemTemplate']['subSecondaryText'].replace('{triggeredAt|age}', first['triggeredAt']).replace('{fromAlert}', first['fromAlert']),
           'Opened {ago:' + first['triggeredAt'] + '} · 24th from this alert')
    return f



# --- every namespace the caller may read (a tenant sees its own, an admin all) -----------------------------------------
def in_ns(items, ns):
    return [dict(i, metadata=dict(i['metadata'], namespace=ns)) for i in items]


def uaf(items, readable):
    """What snowplow's userAccessFilter does with the cluster-wide list: keep the items in namespaces the caller may list."""
    return [i for i in items if i['metadata'].get('namespace') in readable]


TENANT_INC = in_ns([incident('inc-web', 'Open', '2026-11-08T10:00:00Z', alert='api-latency', cause='image pull failed')], 'team-a')
OTHER_INC = in_ns([incident('inc-web', 'Open', '2026-11-08T11:00:00Z', alert='api-latency', cause='disk full on team-b volume'),
                   incident('inc-db', 'Open', '2026-11-08T12:00:00Z', alert='api-latency', cause='team-b secret leak risk')], 'team-b')
NS_ALERTS = in_ns([alert('api-latency', 'Latency of team A')], 'team-a') + in_ns([alert('api-latency', 'Latency of team B')], 'team-b')


def check_tenant_reads_its_namespace_only():
    f = []
    ra = CH.get('RESTAction', 'incidents-list')
    steps = {st['name']: st for st in ra['spec']['api']}
    for name, res in (('incidents', 'incidents'), ('alerts', 'alerts')):
        st = steps[name]
        expect(f, f'{name}: the cluster-wide list, no namespace written in the path', st['path'], f'/apis/observability.krateo.io/v1alpha1/{res}')
        expect(f, f'{name}: refiltered to what the caller may list', st['userAccessFilter'],
               {'verb': 'list', 'group': 'observability.krateo.io', 'resource': res, 'namespaceFrom': '.metadata.namespace'})
    raw = {'incidents': {'items': TENANT_INC + OTHER_INC}, 'alerts': {'items': NS_ALERTS}}
    mine = {'incidents': {'items': uaf(raw['incidents']['items'], {'team-a'})}, 'alerts': {'items': uaf(raw['alerts']['items'], {'team-a'})}}
    out = resolve(mine, {})
    expect(f, 'the tenant: only its own incident, whatever other namespaces hold', [(r['namespace'], r['name']) for r in out['rows']], [('team-a', 'inc-web')])
    expect(f, 'the tenant: the title is its own alert\'s, never another namespace\'s', [r['title'] for r in out['rows']], ['Latency of team A'])
    expect(f, 'the tenant: the figures count its incident only', (out['counts']['all'], out['counts']['open']), (1, 1))
    expect(f, 'the tenant: the page names its namespace', out['scope'], {'kind': 'one', 'namespace': 'team-a', 'name': 'team-a', 'count': 1})
    expect(f, 'the tenant: no namespace on the card (one namespace, the line says it)', widget_data('Listy', 'incidents-cards', out)['dataSource'][0]['tag'], '')
    expect(f, 'the tenant: no card names another tenant\'s text anywhere', 'team-b' in json.dumps(out), False)
    # the CONTROL: the filter is what keeps them out. Unfiltered, the other tenant's incidents are in the output.
    leak = resolve(raw, {})
    expect(f, 'control: without the filter the other namespace would show', sorted((r['namespace'], r['name']) for r in leak['rows']),
           [('team-a', 'inc-web'), ('team-b', 'inc-db'), ('team-b', 'inc-web')])
    return f


def check_admin_reads_every_namespace():
    f = []
    raw = {'incidents': {'items': TENANT_INC + OTHER_INC}, 'alerts': {'items': NS_ALERTS}}
    out = resolve(raw, {})
    expect(f, 'an administrator: every namespace, newest first', [(r['namespace'], r['name']) for r in out['rows']], [('team-b', 'inc-db'), ('team-b', 'inc-web'), ('team-a', 'inc-web')])
    expect(f, 'the same incident name in two namespaces is two incidents, each with its own alert title',
           sorted((r['namespace'], r['title']) for r in out['rows'] if r['name'] == 'inc-web'), [('team-a', 'Latency of team A'), ('team-b', 'Latency of team B')])
    expect(f, 'an alert\'s places are counted per namespace: team-b\'s inc-web is its 1st, inc-db its 2nd; team-a\'s inc-web its 1st',
           sorted((r['namespace'], r['name'], r['ordinal']) for r in out['rows']), [('team-a', 'inc-web', '1st'), ('team-b', 'inc-db', '2nd'), ('team-b', 'inc-web', '1st')])
    expect(f, 'the page says how many namespaces it reads', out['scope'], {'kind': 'many', 'namespace': '', 'count': 2})
    expect(f, 'a card names its namespace when the list spans more than one', [c['tag'] for c in widget_data('Listy', 'incidents-cards', out)['dataSource']], [' · '.join(x) if x[0] else x[1] for x in [('', 'team-b'), ('', 'team-b'), ('', 'team-a')]])
    expect(f, 'every card opens its own namespace\'s incident', sorted(r['namespace'] + '/' + r['name'] for r in out['rows']), ['team-a/inc-web', 'team-b/inc-db', 'team-b/inc-web'])
    sc = widget_data('Paragraph', 'incidents-scope', out)
    expect(f, 'the line is a catalog message', (sc['textKey'], sc['textParams']), ('app.incidents.scope.many', {'namespace': '', 'name': '', 'count': 2}))
    one = widget_data('Paragraph', 'incidents-scope', resolve({'incidents': {'items': TENANT_INC}, 'alerts': {'items': NS_ALERTS[:1]}}, {}))
    expect(f, 'one namespace is named', (one['textKey'], one['textParams']), ('app.incidents.scope.one-named', {'namespace': 'team-a', 'name': 'team-a', 'count': 1}))
    nothing = resolve({'incidents': {'items': []}, 'alerts': {'items': []}}, {})
    expect(f, 'no incident anywhere and no readable namespace: the honest line, keyed', (nothing['scope']['kind'], widget_data('Paragraph', 'incidents-scope', nothing)['textKey'], items_of('Flex', 'page-incidents', nothing)[:2]), ('empty', 'app.incidents.scope.none', ['incidents-page-header', 'incidents-scope']))
    # scope from the READ SET: a readable namespace with no incident is still named; many are counted; an unreadable read set falls back to the rows
    one = resolve({'incidents': {'items': []}, 'alerts': {'items': []}}, {}, read=['team-c'])
    expect(f, 'no incident in the one readable namespace: the line names it', (one['scope'], widget_data('Paragraph', 'incidents-scope', one)['textKey'], items_of('Flex', 'page-incidents', one)[:2]), ({'kind': 'one', 'namespace': 'team-c', 'name': 'team-c', 'count': 1}, 'app.incidents.scope.one-named', ['incidents-page-header', 'incidents-scope']))
    allns = resolve({'incidents': {'items': []}, 'alerts': {'items': []}}, {}, read=['a', 'b', 'c'], all_ns=True)
    sc = widget_data('Paragraph', 'incidents-scope', allns)
    expect(f, 'may list incidents cluster-wide: "every namespace", no count', (allns['scope'], sc['textKey']), ({'kind': 'all', 'namespace': '', 'count': 0}, 'app.incidents.scope.all'))
    many = resolve({'incidents': {'items': []}, 'alerts': {'items': []}}, {}, read=['a', 'b', 'c'])
    expect(f, 'three readable namespaces, no incident: counted', many['scope'], {'kind': 'many', 'namespace': '', 'count': 3})
    fb = resolve({'incidents': {'items': TENANT_INC}, 'alerts': {'items': NS_ALERTS[:1]}}, {}, read='ERROR')
    expect(f, 'the read set unreadable: the rows decide', fb['scope'], {'kind': 'one', 'namespace': 'team-a', 'name': 'team-a', 'count': 1})
    expect(f, 'the read set unreadable and no rows: no line', resolve({'incidents': {'items': []}, 'alerts': {'items': []}}, {}, read='ERROR')['scope']['kind'], 'none')
    return f


CHECKS = [check_tenant_reads_its_namespace_only, check_admin_reads_every_namespace, check_default_is_open, check_full_list_shows_all, check_no_model_analysis, check_status_param, check_empty_and_failed, check_figures_and_charts, check_resolved_in_range, check_closed_in_range, check_tile_routes, check_routes,
          check_search, check_layout, check_cards_and_table, check_ordinal, check_awaiting, check_severity_is_text_and_absent_when_unknown, check_open_incident_of_an_alert_that_is_over_is_gray, check_columns_without_values_are_absent, check_display_names, check_filter_keys]


def main():
    global CH
    args = sys.argv[1:]
    crds_dir = args[args.index('--crds') + 1] if '--crds' in args else None
    CH = tbi.Chart(tbi.render(CHART))
    failed = 0
    for check in CHECKS:
        try:
            problems = check()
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
