#!/usr/bin/env python3
"""/service-desk with every request of the organisation, over the chart's OWN jq.

zendesk-kog can serve one read-only list of requests per organisation beside the ZendeskRequests. WHAT THIS PINS, because each is a way
the page could lie:
  - where the kind isn't installed, or the reader has no right on it, the queue answers exactly as without lists;
  - one row per request number WITHIN one namespace, the ZendeskRequest's; a request only the list holds says where it came from and opens nothing;
  - a list's state is read from its items and the STATUS of Ready, never from a message: a list that was never read, was not refreshed or is cut to
    the requests that changed last says so, with the organisation's name, and an empty view never claims "no requests" while something was not read;
  - the Origin filter and the figures, chips and charts count the same rows;
  - a list is filtered by the caller's right on lists, not on requests.

WHAT THIS CANNOT TEST: snowplow's refilter of the two reads (who gets a list at all).

With --crds DIR or --floor every widget resolved here is validated against its CRD. SERVICE_DESK_CHART=<dir> renders another copy of the chart (the
control run). SERVICE_DESK_BASE=<dir> is a copy of the chart from before lists: "exactly as without lists" is then compared with THAT chart's answers.
Usage: test-service-desk-all.py [--crds DIR | --floor]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--floor',), valued=('--crds',))
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(mod, file):
    spec = importlib.util.spec_from_file_location(mod, os.path.join(HERE, file))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


sd = _load('sd', 'test-service-desk.py')
tbi, expect, zr, FILED, Err, status = sd.tbi, sd.expect, sd.zr, sd.FILED, sd.Err, sd.status

NS, ORG = 'acme-retail', 'Harbor Logistics'
NS2, ORG2 = 'tern-logistics', 'Northwind Foods'
# The list's kind, as zendesk-kog serves it. The chart names it once, in _request-list.tpl.
LIST_API, LIST_KIND, LIST_PLURAL = 'zendesk.ogen.krateo.io/v1alpha1', 'ZendeskRequestOverview', 'zendeskrequestoverviews'
SINCE = '2026-12-12T11:02:00Z'
PAGE_404 = status(404, 'NotFound', 'the server could not find the requested resource')
TIMEOUT = status(504, 'Timeout', 'the request timed out')
REFUSED = status(403, 'Forbidden', 'forbidden')


def item(i, st='open', portal=False, updated='2026-11-12T10:00:00Z', subject=None, priority='normal', created='2026-11-10T08:00:00Z'):
    return {'id': str(i), 'subject': f'Listed request {i}' if subject is None else subject, 'status': st, 'priority': priority,
            'createdAt': created, 'updatedAt': updated, 'fromPortal': portal}


def lst(items=None, ns=NS, org=ORG, ready='True', since=SINCE, message='', read=True, **status_fields):
    """One list object. ready: the status of its Ready condition, or None for no conditions at all."""
    st = {}
    if ready is not None:
        st['conditions'] = [{'type': 'Ready', 'status': ready, 'reason': 'Available' if ready == 'True' else 'Unavailable', 'message': message,
                             **({'lastTransitionTime': since} if since else {})},
                            {'type': 'Synced', 'status': ready, 'reason': 'ReconcileSuccess' if ready == 'True' else 'ReconcileError', 'message': message}]
    if read:
        st.update(items=items or [], count=len(items or []), total=len(items or []), truncated=False)
    st.update(status_fields)
    return {'apiVersion': LIST_API, 'kind': LIST_KIND,
            'metadata': {'name': 'all-requests', 'namespace': ns, 'annotations': {'zendesk.krateo.io/organization': org}},
            'status': st}


def portal_requests():
    me = ('ana.rossi-example.com', 'ana.rossi@example.com')
    return [zr('zr-1', conditions=FILED, zid=1001, zstatus='solved', updated='2026-11-03T12:00:00Z', raised_by=me),
            zr('zr-2', conditions=FILED, zid=1002, zstatus='open', updated='2026-11-13T09:00:00Z')]


def full_list():
    return [item(1001, 'solved', portal=True, updated='2026-11-03T12:00:00Z'), item(1042, updated='2026-11-12T10:44:00Z'),
            item(1043, 'pending', updated='2026-11-09T09:30:00Z', priority='low')]


class Page:
    """What the person sees: the queue's output and the widgets drawn from it."""

    def __init__(self, chart, requests=None, lists=None, requests_err=None, lists_err=None, desks=(), may=None, **params):
        self.chart = chart
        self.ex = {'username': 'ana.rossi@example.com', **params}
        responses = {'requests': Err(requests_err) if requests_err else {'items': requests if requests is not None else []},
                     'desks': {'items': [{'metadata': {'name': 'support', 'namespace': ns}} for ns in desks]}}
        if lists_err or lists is not None:
            responses['lists'] = Err(lists_err) if lists_err else {'items': lists}
        if may is not None:
            responses['mayReadLists'] = may   # True/False, an Err, or {namespace: answer}
        self.out, self.dialled = sd.resolve(chart, 'zendesk-requests', responses, self.ex)

    def w(self, kind, name):
        return sd.widget(self.chart, kind, name, self.out, self.ex, f'{name} ({self.ex})')

    def page(self):
        return sd.ids(self.w('Flex', 'page-service-desk')['items'])

    def card(self):
        return sd.ids(self.w('Card', 'service-desk-list-card')['items'])

    def numbers(self):
        return sorted(r['id'] for r in self.out['rows'])

    def notes(self):
        """(key, organisation) of every sentence above the figures, as the alert draws them."""
        return [(k, p['organization']) for k, p in self.sentences()]

    def sentences(self):
        """(key, values) of every sentence above the figures."""
        if 'service-desk-list-notes' not in self.page():
            return []
        a = self.w('Alert', 'service-desk-list-notes')
        rows = [(a['titleKey'], a['titleParams'])] + [(r['textKey'], r['textParams']) for r in a.get('rowItems') or []]
        return [(k.replace('app.service-desk.list.', ''), p) for k, p in rows]

    def table(self):
        cells = self.w('Table', 'service-desk-requests-all')['dataSource']
        return {next(c['stringValue'] for c in row if c['valueKey'] == 'zendesk'): {c['valueKey']: c for c in row} for row in cells}

    def cards(self):
        return {c['number']: c for c in ({**c, 'number': c['lineParams']['number']} for c in self.w('Listy', 'service-desk-cards-all')['dataSource'])}

    def empty(self):
        r = self.w('Result', 'service-desk-empty')
        return (r.get('titleKey'), r.get('subTitleKey'))


WIDGETS = [('Flex', 'page-service-desk'), ('Card', 'service-desk-list-card'), ('Listy', 'service-desk-chips-work'), ('Listy', 'service-desk-chips-done'),
           ('Listy', 'service-desk-chips-whose'), ('Listy', 'service-desk-cards'), ('Table', 'service-desk-requests'), ('Listy', 'service-desk-stats'),
           ('Listy', 'service-desk-waiting'), ('Listy', 'service-desk-by-priority'), ('PieChart', 'service-desk-by-status'), ('BarChart', 'service-desk-trend'),
           ('Result', 'service-desk-empty'), ('Result', 'service-desk-first'), ('Result', 'service-desk-unavailable'), ('Button', 'service-desk-ask-agentiko'),
           ('Button', 'service-desk-raise')]


def same_as_today(f, label, page, today):
    """The queue's whole answer and every widget drawn from it, as text: byte for byte."""
    text = lambda v: json.dumps(v, sort_keys=True, ensure_ascii=False)  # noqa: E731

    def drawn(chart_page, kind, name):
        """Two static fields are left out. allowedResources says which kinds a container may hold and draws nothing: the requests card may hold an alert,
        the foot note. stackBelow folds a table's columns on a phone, with or without lists."""
        data = {k: v for k, v in chart_page.w(kind, name).items() if k != 'allowedResources'}
        if kind == 'Table':
            data['columns'] = [{k: v for k, v in c.items() if k != 'stackBelow'} for c in data['columns']]
        return data
    expect(f, f'{label}: the queue answers as without lists', text(page.out), text(today.out))
    for kind, name in WIDGETS:
        expect(f, f'{label}: {name} is the same', text(drawn(page, kind, name)), text(drawn(today, kind, name)))


def check_no_list_is_today(chart, today):
    f = []
    cases = {'not installed (404)': dict(lists_err=PAGE_404), 'no right, or no object: the filter leaves nothing': dict(lists=[])}
    compared = 0
    for label, kw in cases.items():
        for params in ({}, {'state': 'all', 'view': 'table'}, {'origin': 'other'}, {'q': 'nothing-like-this'}):
            for requests in (portal_requests(), []):
                same_as_today(f, f'{label} {params} {len(requests)} requests', Page(chart, requests, **kw, **params), Page(today, requests, **params))
                compared += 1
    expect(f, 'something was compared', compared, 16)
    p = Page(chart, portal_requests(), [])
    expect(f, 'nothing of the lists is in the answer', [k for k in p.out if k in ('hasLists', 'originChips', 'listNotes', 'scopeNotes', 'mergedRows')], [])
    failed = Page(chart, requests_err=REFUSED, lists_err=PAGE_404)
    same_as_today(f, 'a refused read of the requests themselves', failed, Page(today, requests_err=REFUSED))
    return f


def check_reader(chart, today):
    f = []
    stage = [s for s in chart.get('RESTAction', 'zendesk-requests')['spec']['api'] if s['name'] == 'lists']
    expect(f, 'one lists stage', len(stage), 1)
    if stage:
        u = stage[0]['userAccessFilter']
        expect(f, 'a list is filtered by the right on LISTS, per namespace', (u['verb'], u['resource'], u['namespaceFrom']),
               ('list', LIST_PLURAL, '.metadata.namespace'))
        expect(f, 'the version the provider serves lists at', stage[0]['path'], f'/apis/{LIST_API}/{LIST_PLURAL}')
    rbac = [d for d in tbi.render(sd.CHART_DIR) if d.get('kind') in ('Role', 'ClusterRole')]
    expect(f, 'some roles were read', len(rbac) > 0, True)
    expect(f, 'the chart grants nothing on any zendesk kind', [r for d in rbac for r in d['rules'] if 'zendesk.ogen.krateo.io' in r.get('apiGroups', [])], [])
    return f


def check_merge(chart, today):
    f = []
    p = Page(chart, portal_requests(), [lst(full_list())], state='all')
    expect(f, 'one row per request', p.numbers(), ['1001', '1002', '1042', '1043'])
    t = p.table()
    expect(f, 'newest change first', list(t), ['#1002', '#1042', '#1043', '#1001'])
    expect(f, 'origins', {k: v['origin']['stringValue'] for k, v in t.items()},
           {'#1001': 'This portal', '#1002': 'This portal', '#1042': 'Other', '#1043': 'Other'})
    expect(f, 'origin by key', t['#1042']['origin']['stringValueKey'], 'app.service-desk.origin.other')
    expect(f, 'routes: only a request with an object opens', {k: v['route']['stringValue'] for k, v in t.items()},
           {'#1001': '/service-desk/acme-retail/zr-1', '#1002': '/service-desk/acme-retail/zr-2', '#1042': '', '#1043': ''})
    c = p.cards()
    expect(f, 'card links', {k: (v['route'], v['cta'], v['ctaKey']) for k, v in c.items() if k in ('1042', '1002')},
           {'1042': ('', '', ''), '1002': ('/service-desk/acme-retail/zr-2', 'Open request', 'app.service-desk.cards.open')})
    expect(f, 'the pill only on a request from elsewhere', {k: v['originText'] for k, v in c.items()}, {'1001': '', '1002': '', '1042': 'Other', '1043': 'Other'})
    line = next(x['line'] for x in p.out['cards'] if x['lineParams']['number'] == '1043')
    expect(f, 'the English line of a list row has no dash for the kind', (line.startswith('#1043 · '), ' priority · updated ' in line, '—' in line), (True, True, False))
    expect(f, 'a list row has no kind and no raiser', (c['1043']['lineParams']['hasKind'], c['1043']['lineParams']['hasBy'], c['1043']['lineKey']),
           ('no', 'no', 'app.service-desk.cards.line-optional'))
    expect(f, 'the merged widgets are the ones drawn', p.card()[:3], ['service-desk-state-chips', 'service-desk-origin-row', 'service-desk-cards-all'])
    expect(f, 'the table view', Page(chart, portal_requests(), [lst(full_list())], view='table').card()[2], 'service-desk-requests-all')
    # The same number in another namespace is another request.
    p = Page(chart, portal_requests(), [lst([item(1002)], ns=NS2, org=ORG2)], state='all')
    expect(f, 'the same number in two namespaces is two rows', p.numbers(), ['1001', '1002', '1002'])
    # A request that has no number yet is a row of its own, and stays when the list doesn't hold it.
    filing = Page(chart, [zr('zr-9', conditions=[])], [lst([item(2001, portal=True)])], state='all')
    expect(f, 'not filed yet: its own row beside the listed one', filing.numbers(), ['', '2001'])
    expect(f, 'and it still opens', sorted(r['route'] for r in filing.out['mergedRows']), ['', '/service-desk/acme-retail/zr-9'])
    # A number is the same number whether it is a string or an integer.
    expect(f, 'merged by number, as a string', len(Page(chart, [zr('zr-3', conditions=FILED, zid=1200, zstatus='open')], [lst([item(1200)])], state='all').out['rows']), 1)
    # A portal request whose object is gone, or that the caller may not list, still says it came from the portal; a request with an object is always the portal's.
    t = Page(chart, portal_requests(), [lst([item(2002, portal=True), item(2003), {k: v for k, v in item(2004).items() if k != 'fromPortal'}, item(1002, portal=False)])], state='all').table()
    expect(f, 'fromPortal makes the origin of a row with no object', {k: v['origin']['stringValue'] for k, v in t.items()},
           {'#1001': 'This portal', '#1002': 'This portal', '#2002': 'This portal', '#2003': 'Other', '#2004': 'Other'})
    expect(f, 'and it opens nothing', t['#2002']['route']['stringValue'], '')
    # priority null and missing are one dash, on the card and in the table.
    bare = {k: v for k, v in item(3003).items() if k != 'priority'}
    for view in ('', 'table'):
        q = Page(chart, [], [lst([item(3002, priority=None), bare])], state='all', view=view)
        if view:
            expect(f, 'no priority: a dash', [q.table()[k]['priority']['stringValue'] for k in ('#3002', '#3003')], ['—', '—'])
        else:
            expect(f, 'no priority: nor in the English line', ['priority' in q.out['cards'][i]['line'] or '—' in q.out['cards'][i]['line'] for i in (0, 1)], [False, False])
            expect(f, 'no priority: not on the card', [q.cards()[k]['lineParams']['hasPriority'] for k in ('3002', '3003')], ['no', 'no'])
    t = Page(chart, [], [lst([item(3001, st='escalated', subject='', priority=None), item(3002)])], state='all').table()
    expect(f, 'an unknown status word is the word, with no pill', (t['#3001']['status']['kind'], t['#3001']['status']['stringValue'], 'color' in t['#3001']['status']),
           ('jsonSchemaType', 'escalated', False))
    expect(f, 'a known one is a pill', t['#3002']['status']['kind'], 'tag')
    expect(f, 'no subject and no priority are dashes', (t['#3001']['subject']['stringValue'], t['#3001']['priority']['stringValue']), ('—', '—'))
    return f


def check_states(chart, today):
    f = []
    listed = ['1001', '1002', '1042', '1043']
    own = ['1001', '1002']
    when = '{moment:' + SINCE + '}'
    many = dict(count=3, total=250, truncated=True)
    org = {'organization': ORG}
    no_total = lst(full_list(), count=3, truncated=True)
    del no_total['status']['total']
    unread_null = lst(full_list())
    unread_null['status']['items'] = None
    cases = [
        ('complete', lst(full_list()), listed, []),
        ('cut, 250 held', lst(full_list(), **many), listed, [('recent-of', {**org, 'shown': 3, 'total': 250})]),
        ('cut, total null', lst(full_list(), count=3, total=None, truncated=True), listed, [('recent-some', {**org, 'shown': 3})]),
        ('cut, total missing', no_total, listed, [('recent-some', {**org, 'shown': 3})]),
        ('cut, total no more than shown', lst(full_list(), count=3, total=3, truncated=True), listed, [('recent-some', {**org, 'shown': 3})]),
        ('complete, total null', lst(full_list(), total=None), listed, []),
        ('Ready False', lst(full_list(), ready='False'), listed, [('stale-since', {**org, 'when': when})]),
        ('Ready Unknown', lst(full_list(), ready='Unknown'), listed, [('stale-since', {**org, 'when': when})]),
        ('Ready False, no time', lst(full_list(), ready='False', since=None), listed, [('stale', org)]),
        ('no Ready condition', lst(full_list(), ready=None), listed, [('stale', org)]),
        ('Ready False and cut', lst(full_list(), ready='False', **many), listed, [('stale-since', {**org, 'when': when}), ('recent-of', {**org, 'shown': 3, 'total': 250})]),
        ('never read, Ready False', lst(read=False, ready='False'), own, [('not-checked', org)]),
        ('never read, Ready True', lst(read=False), own, [('not-checked', org)]),
        ('never read, items null', unread_null, own, [('not-checked', org)]),
        ('no status at all', {**lst(), 'status': {}}, own, [('not-checked', org)]),
    ]
    for label, l, numbers, notes in cases:
        p = Page(chart, portal_requests(), [l], state='all')
        expect(f, f'{label}: rows', p.numbers(), numbers)
        expect(f, f'{label}: sentences', p.sentences(), notes)
        expect(f, f'{label}: the scope note goes with a list that is shown', 'service-desk-list-foot' in p.card(), numbers == listed)
        expect(f, f'{label}: the warning stands above the figures', [x for x in p.page() if x in ('service-desk-list-notes', 'service-desk-stats')],
               (['service-desk-list-notes'] if notes else []) + ['service-desk-stats'])
    # A message decides nothing, whatever it says.
    for message in ('OrganizationNotVerified', 'UnexpectedAnswer', 'not ready', 'Forbidden'):
        expect(f, f'message {message!r} on a ready list: nothing is said', Page(chart, portal_requests(), [lst(full_list(), message=message)]).sentences(), [])
    foot = Page(chart, portal_requests(), [lst(full_list())]).w('Alert', 'service-desk-list-foot')
    expect(f, 'the note under the list', (foot['titleKey'], foot['titleParams'], foot.get('rowItems') or []), ('app.service-desk.list.scope-note', org, []))
    # The English beside each key says the same numbers.
    text = Page(chart, portal_requests(), [lst(full_list(), **many)]).w('Alert', 'service-desk-list-notes')['title']
    expect(f, 'the English of a cut list', text, ORG + ': showing the 3 requests that changed last, of 250. An older request can be missing here, even if it is still open. The figures count only what is shown.')
    # An empty list read completely is an empty list: today's page, with nothing about lists drawn.
    p = Page(chart, [], [lst([])])
    expect(f, 'read and empty: today’s empty page', (p.sentences(), p.out['rows'], p.out['firstRun'], p.out['emptyKind'], p.card()),
           ([], [], True, 'none', Page(today, []).card()))
    # A hundred of 250, all on the page.
    p = Page(chart, [], [lst([item(5000 + i) for i in range(100)], count=100, total=250, truncated=True)], state='all')
    expect(f, 'a hundred rows', (len(p.out['mergedRows']), p.out['total'], p.sentences()), (100, 100, [('recent-of', {**org, 'shown': 100, 'total': 250})]))
    return f


def check_two_organisations(chart, today):
    f = []
    other = [zr('zr-t', ns=NS2, cfg='zendesk-tern', conditions=FILED, zid=500, zstatus='open')]
    p = Page(chart, portal_requests() + other, [lst(full_list()), lst(ns=NS2, org=ORG2, read=False, ready='False')], state='all')
    expect(f, 'the unread list adds nothing, the other does', p.numbers(), ['1001', '1002', '1042', '1043', '500'])
    expect(f, 'one sentence, naming the unread one', p.notes(), [('not-checked', ORG2)])
    expect(f, 'the scope note names the one shown', p.w('Alert', 'service-desk-list-foot')['titleParams'], {'organization': ORG})
    p = Page(chart, [], [lst(ready='False', read=False), lst(ready='False', read=False, ns=NS2, org=ORG2)])
    expect(f, 'two sentences in one box', p.notes(), [('not-checked', ORG), ('not-checked', ORG2)])
    # The same number in both lists and in one ZendeskRequest: two requests, one with a page.
    p = Page(chart, portal_requests(), [lst([item(1002)]), lst([item(1002)], ns=NS2, org=ORG2)], state='all')
    expect(f, 'one number, two organisations: two rows', sorted((r['namespace'], r['id'], r['route']) for r in p.out['mergedRows']),
           [(NS, '1001', '/service-desk/acme-retail/zr-1'), (NS, '1002', '/service-desk/acme-retail/zr-2'), (NS2, '1002', '')])
    return f


def check_list_read_failed(chart, today):
    f = []
    for label, err in (('timed out', TIMEOUT), ('server error', status(500, 'InternalError', 'etcdserver: leader changed')),
                       ('storage error whose words say "not found"', status(429, 'TooManyRequests', 'storage is (re)initializing: conversion webhook failed: service "x" not found'))):
        p = Page(chart, portal_requests(), lists_err=err, state='all')
        expect(f, f'{label}: the portal’s requests stay', p.numbers(), ['1001', '1002'])
        expect(f, f'{label}: said, named by the namespace', p.notes(), [('unreadable', NS)])
        expect(f, f'{label}: no Origin without a list object', (p.out['originChips'], p.card()[1]), ([], 'service-desk-cards'))
        p = Page(chart, [], lists_err=err)
        expect(f, f'{label}, no request: never "no requests yet"', (p.out['firstRun'], p.empty()),
               (False, ('app.service-desk.empty-unread.title', 'app.service-desk.empty-unread.body')))
    return f


def check_without_the_right(chart, today):
    f = []
    # A requester: may not list the lists. A read that works comes back empty for them (the filter is on the right on lists).
    requester = dict(desks=[NS], may=False)
    for params in ({}, {'state': 'all', 'view': 'table'}, {'origin': 'other'}):
        for requests in (portal_requests(), []):
            same_as_today(f, f'requester, read empty {params}', Page(chart, requests, [], **requester, **params), Page(today, requests, **params))
            for label, err in (('timeout', TIMEOUT), ('server error', status(500, 'InternalError', 'x')), ('403', REFUSED)):
                same_as_today(f, f'requester, {label} {params} {len(requests)} requests',
                            Page(chart, requests, lists_err=err, **requester, **params), Page(today, requests, **params))
    same_as_today(f, '403 with no answer about the right', Page(chart, portal_requests(), lists_err=REFUSED, desks=[NS]), Page(today, portal_requests()))
    stage = [s for s in chart.get('RESTAction', 'zendesk-requests')['spec']['api'] if s['name'] == 'mayReadLists'][0]
    expect(f, 'the check asks about listing lists', (stage['access']['verb'], stage['access']['resource']), ('list', LIST_PLURAL))
    p = Page(chart, portal_requests(), [lst(full_list())], may=False)
    expect(f, 'the check is not asked when the read worked', [d for d in p.dialled if d.startswith('access:')], [])
    expect(f, 'nor are the desks read', [d for d in p.dialled if 'zendeskrequestconfigurations' in d], [])
    for quiet in (PAGE_404, REFUSED):
        q = Page(chart, portal_requests(), lists_err=quiet, desks=[NS])
        expect(f, f'{quiet["code"]}: neither the desks nor the right are asked', [d for d in q.dialled if 'zendeskrequestconfigurations' in d or d.startswith('access:')], [])
    failed = Page(chart, portal_requests(), lists_err=TIMEOUT, desks=[NS], may=True)
    expect(f, 'they are read when the lists could not be', len([d for d in failed.dialled if 'zendeskrequestconfigurations' in d]), 1)
    # Said only where the right is there or unknown.
    for label, may, notes in (('allowed', True, [('unreadable', NS)]), ('the check failed', Err(TIMEOUT), [('unreadable', NS)]),
                              ('no answer', None, [('unreadable', NS)])):
        p = Page(chart, portal_requests(), lists_err=TIMEOUT, desks=[NS], may=may)
        expect(f, f'{label}: said', p.notes(), notes)
    p = Page(chart, portal_requests(), lists_err=TIMEOUT, desks=[NS, NS2], may={NS: False, NS2: True})
    expect(f, 'two places, one refused: only the other is named', p.notes(), [('unreadable', NS2)])
    p = Page(chart, [], lists_err=TIMEOUT, desks=[NS], may=True)
    expect(f, 'an administrator who never raised anything is told', p.notes(), [('unreadable', NS)])
    return f


def check_reference(chart, today):
    """A request that is filed but whose number is not written back yet: known by the portal's reference, where the list carries it."""
    f = []

    def waiting(name, ref, ns=NS, **kw):
        o = zr(name, ns=ns, conditions=[], **kw)
        o['spec'].pop('krateo_reference', None)
        if ref is not None:
            o['spec']['krateo_reference'] = ref
        return o

    def listed(i, ref=None):
        return {**item(i, portal=True), **({} if ref is None else {'reference': ref})}

    def rows(requests, lists):
        return sorted((r['namespace'], r['name'], r['id']) for r in Page(chart, requests, lists, state='all').out['mergedRows'])
    mine = (NS, 'zr-9', '')
    p = Page(chart, [waiting('zr-9', 'ref-9')], [lst([listed(2001, 'ref-9')])], state='all')
    expect(f, 'same reference: one row, the request that has a page', [(r['name'], r['route'], r['originKey']) for r in p.out['mergedRows']],
           [('zr-9', '/service-desk/acme-retail/zr-9', 'app.service-desk.origin.portal')])
    expect(f, 'and it is counted once', (p.out['total'], p.out['counts']['all']), (1, 1))
    for label, ref in (('no field', None), ('an empty one', ''), ('another reference', 'ref-8'), ('another case', 'REF-9'), ('with a space behind', 'ref-9 ')):
        expect(f, f'{label}: two rows', rows([waiting('zr-9', 'ref-9')], [lst([listed(2001, ref)])]), [(NS, '', '2001'), mine])
    for on_request, on_item in (('', ''), (None, ''), ('', None), (None, None)):
        expect(f, f'empty never matches ({on_request!r}, {on_item!r})', rows([waiting('zr-9', on_request)], [lst([listed(2001, on_item)])]), [(NS, '', '2001'), mine])
    null = {**listed(2001), 'reference': None}
    expect(f, 'null never matches', rows([waiting('zr-9', None)], [lst([null])]), [(NS, '', '2001'), mine])
    # It is for the comparison only: not in the answer (rows, cards, links, the Agentiko prompt), not in a widget, and no search finds a request by it.
    unseen = [waiting('zr-9', 'secret-ref-9'), waiting('zr-7', 'secret-ref-7')]
    lists = [lst([listed(2001, 'secret-ref-9'), listed(2002, 'secret-ref-8')])]
    for view in ('', 'table'):
        for requests in (unseen, []):
            q = Page(chart, requests, lists, state='all', view=view)
            drawn = [q.out] + [q.w(kind, name) for kind, name in WIDGETS] + [q.w('Table', 'service-desk-requests-all'), q.w('Listy', 'service-desk-cards-all')]
            expect(f, f'the reference is nowhere ({view or "cards"}, {len(requests)} requests)', 'secret-ref' in json.dumps(drawn), False)
        expect(f, f'no search by it ({view or "cards"})', Page(chart, unseen, lists, state='all', view=view, q='secret-ref').numbers(), [])
    # The same reference in two organisations: each merges within its own.
    both = [lst([listed(2001, 'ref-9')]), lst([listed(2001, 'ref-9')], ns=NS2, org=ORG2)]
    expect(f, 'the other organisation’s request stays', rows([waiting('zr-9', 'ref-9')], both), [mine, (NS2, '', '2001')])
    expect(f, 'each its own', rows([waiting('zr-9', 'ref-9'), waiting('zr-9', 'ref-9', ns=NS2)], both), [mine, (NS2, 'zr-9', '')])
    # The number comes first: a request with a number is that number, and another number is another request.
    numbered = zr('zr-1', conditions=FILED, zid=1001, zstatus='open')
    numbered['spec']['krateo_reference'] = 'ref-1'
    expect(f, 'same number, another reference: one row', rows([numbered], [lst([listed(1001, 'ref-x')])]), [(NS, 'zr-1', '1001')])
    expect(f, 'another number, same reference: two rows', rows([numbered], [lst([listed(1002, 'ref-1')])]), [(NS, '', '1002'), (NS, 'zr-1', '1001')])
    expect(f, 'two items with one reference: none is dropped', rows([waiting('zr-9', 'ref-9')], [lst([listed(2001, 'ref-9'), listed(2002, 'ref-9')])]),
           [(NS, '', '2001'), (NS, '', '2002'), mine])
    return f


def check_no_row_is_dropped(chart, today):
    f = []
    odd = [item(4001, st='escalated'), item(4002, st=''), {**item(4003), 'status': None, 'subject': None, 'priority': None, 'createdAt': None, 'updatedAt': None,}]
    for view in ('', 'table'):
        p = Page(chart, [], [lst(odd)], view=view)
        expect(f, f'{view or "cards"}: every row, on Active', p.numbers(), ['4001', '4002', '4003'])
        drawn = p.table() if view else p.cards()
        expect(f, f'{view or "cards"}: every row is drawn', len(drawn), 3)
    t = Page(chart, [], [lst(odd)], view='table').table()
    expect(f, 'no subject and no time are dashes, not a hole', (t['#4003']['subject']['stringValue'], t['#4003']['updated']['stringValue'], 'format' in t['#4003']['updated']),
           ('—', '—', False))
    expect(f, 'the card has a title', Page(chart, [], [lst(odd)]).cards()['4003']['subject'], '—')
    expect(f, 'the word as it is, on the card', Page(chart, [], [lst(odd)]).cards()['4001']['label'], 'escalated')
    return f


def check_not_read_is_not_none(chart, today):
    f = []
    unread = ('app.service-desk.empty-unread.title', 'app.service-desk.empty-unread.body')
    held = lst(read=False, ready='False')
    for label, params, requests in (('nothing at all', {}, []), ('Other', {'origin': 'other'}, portal_requests()),
                                    ('a state with no row', {'state': 'new'}, portal_requests()),
                                    ('a search', {'q': 'zzz'}, portal_requests())):
        p = Page(chart, requests, [held], **params)
        expect(f, f'unread list, {label}: the view doesn’t claim none', (p.empty(), p.out['firstRun']), (unread, False))
    p = Page(chart, [], [lst(read=False)], origin='portal')
    expect(f, 'the portal’s own requests are complete', p.empty(), ('app.service-desk.empty-origin.title', 'app.service-desk.empty-origin.body'))
    p = Page(chart, portal_requests(), [lst([])], origin='other')
    expect(f, 'read and empty, Other: says the filter', (p.empty(), p.out['firstRun']),
           (('app.service-desk.empty-origin.title', 'app.service-desk.empty-origin.body'), False))
    p = Page(chart, portal_requests(), [held], state='mine')
    expect(f, 'Mine never depends on a list', p.out['emptyKind'], '' if p.out['rows'] else 'mine')
    return f


def check_origin_filter(chart, today):
    f = []
    lists = [lst(full_list())]
    p = Page(chart, portal_requests(), lists, origin='other', state='all', view='table')
    expect(f, 'Other', p.numbers(), ['1042', '1043'])
    expect(f, 'the chips count the same rows', (p.out['counts']['all'], p.out['counts']['pending'], p.out['total']), (2, 1, 2))
    stats = {s['titleKey']: s for s in p.out['stats']}
    expect(f, 'the figures count the same rows', stats['app.service-desk.stats-active.title']['value'], '2')
    expect(f, 'the status chart too', sum(x['count'] for x in p.out['byStatus']), 2)
    expect(f, 'state chips keep the filter', next(c['route'] for c in p.out['chips'] if c['labelKey'] == 'app.service-desk.chip-open.label'), '/service-desk?state=open&view=table&origin=other')
    expect(f, 'the Ask link keeps it', p.out['askHref'].startswith('/service-desk?state=all&origin=other&ask='), True)
    chips = p.w('Listy', 'service-desk-origin-chips')['dataSource']
    expect(f, 'origin chips', [(c['label'], c['active'], c.get('count'), c['route']) for c in chips],
           [('This portal', False, 2, '/service-desk?view=table&origin=portal'), ('Other', True, 2, '/service-desk?view=table')])
    p = Page(chart, portal_requests(), lists, origin='portal', state='all')
    expect(f, 'This portal', p.numbers(), ['1001', '1002'])
    expect(f, 'no All chip', [c['labelKey'] for c in p.out['originChips']], ['app.service-desk.origin.portal', 'app.service-desk.origin.other'])
    # The bars by priority add up to the active requests: the ones with no priority are the last row, gray.
    mixed = [lst([item(2001, priority=None), item(2002, priority=None), item(2003, priority='urgent'), item(2004, 'solved', priority=None)])]
    bars = Page(chart, [], mixed)
    rows = [(b['nameKey'], b['name'], b['count'], b['percent'], b['tone']) for b in bars.w('Listy', 'service-desk-by-priority')['dataSource']]
    expect(f, 'no priority is the last bar', rows, [('app.service-desk.priority-urgent.label', 'Urgent', '1', 50, 'urgent'), ('app.service-desk.priority-none.label', 'No priority', '2', 100, 'low')])
    expect(f, 'the bars add up to Active', sum(int(b['count']) for b in bars.out['byPriority']), bars.out['counts']['active'])
    named = Page(chart, [], [lst([item(2001)])]).out['byPriority']
    expect(f, 'no such bar when every request has one', [b['nameKey'] for b in named], ['app.service-desk.priority-normal.label'])
    active = Page(chart, portal_requests(), lists)
    expect(f, 'Active: figures and rows are the merged ones', (active.out['total'], active.out['counts']['active']), (4, 3))
    expect(f, 'a list row in the waiting box opens nothing', [w['href'] for w in active.out['waiting']], [''])
    held = Page(chart, portal_requests(), [lst(read=False, ready='False')])
    expect(f, 'Other has no number while its list is unread', ['count' in c for c in held.out['originChips']], [True, False])
    search = Page(chart, portal_requests(), lists, origin='other', q='1042')
    expect(f, 'the search applies to list rows', search.numbers(), ['1042'])
    removed = sd.widget(chart, 'Listy', 'service-desk-active-search', {}, {'q': 'x', 'origin': 'other'}, 'active search')['dataSource'][0]['href']
    expect(f, 'removing the search keeps the origin', removed, '/service-desk?origin=other')
    return f


CHECKS = [check_no_list_is_today, check_reader, check_merge, check_reference, check_states, check_two_organisations,
          check_list_read_failed, check_without_the_right, check_no_row_is_dropped, check_not_read_is_not_none, check_origin_filter]


def main():
    args = sys.argv[1:]
    crds_dir = args[args.index('--crds') + 1] if '--crds' in args else None
    if '--floor' in args:
        version, crds_dir = _load('pinned', 'lint-pinned-crds.py').floor_crds('service-desk-page')
        print(f'validating against frontend-crds {version}, the floor service-desk-page declares')
    chart = tbi.Chart(tbi.render(sd.CHART_DIR))
    base = os.environ.get('SERVICE_DESK_BASE')
    today = tbi.Chart(tbi.render(base)) if base else chart
    print(f'"as without lists" is compared with {base or "this chart when no list is read"}')
    failed = 0
    for check in CHECKS:
        try:
            problems = check(chart, today)
        except (AssertionError, LookupError, RuntimeError, TypeError, ValueError, StopIteration) as exc:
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
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}{"" if crds_dir else "; resolved widgets NOT validated (no --crds / --floor)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
