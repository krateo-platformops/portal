#!/usr/bin/env python3
"""
test-access-requests-page — /access-requests (helm/access-requests-page), resolved on fixtures.

WHAT IT GUARDS. The page lists identity-lifecycle's AccessRequests for the people who decide who gets an account, in two
tables, and lets them Approve or Reject a Pending one. Everything it shows is jq over one RESTAction read, and a
decision is one PATCH. Each defect below is a thing a person would see or a record would carry:
  1. WAITING is the Pending requests only (a request with no spec.decision is Pending, as the Kyverno policy reads it), oldest first.
  2. DECIDED is the rest, newest decision first (status.decidedAt, else the creation time), with one row action: Copy client ID.
  3. THE PRIVACY BOUNDARY: spec.phone, spec.consentNewsletter, spec.consentProcessing, spec.hubspotContactId, spec.submissionUID,
     status.keycloakUserId and the status.hubspot block are on no row, no cell and nowhere in the RESTAction's output.
  4. THE STATUS TAG is status.phase verbatim, in its colour: Onboarded green; Approved, UserCreated, EmailQueued blue; Conflict orange with
     its explanation as the tooltip; Rejected gray; a decided request with no phase yet shows its decision.
  5. EMPTY: no requests is an empty Waiting card that says so; a request list the caller may not read is NOT an empty list: the step
     is not continueOnError, so a 403 or 404 fails the RESTAction (the portal's denied state) and no row is ever drawn.
  6. THE DECISION is a merge PATCH of {spec:{decision}} on the row's request: the target is one static sentinel ref (verb PATCH), the row's
     request name and the chart's namespace override metadata.name/namespace, the Content-Type is merge-patch, no decided-by or
     decided-value annotation is anywhere in the action, and the body the frontend builds is exactly the one asserted here.
  7. CONFIRMATION, success and error words are the mockup's, and Reject's row button is the danger one.
  8. THE REFUSAL shows the guard's sentence without the apiserver's wrapper, and the wrapper is ONE constant in one place.
  9. The chart creates no RBAC and no Namespace, and the widget kinds a reader needs are exactly the ones listed here (the
     list identity-lifecycle's deciders Role grants).
 10. Every widget resolved above validates against its CRD (--crds).
 11. DRIFT GUARD: identity-lifecycle's deciders Role grants exactly the kinds this chart installs (see the comment above IDENTITY_LIFECYCLE_FLOOR).

THE AGENT CLIENTS TAB (chart value agentClients.enabled; identity-lifecycle >= 0.7.1; the drift guards run at 0.10.0: the prior-trial choice came with 0.8.0, and 0.8.1 gates tabs/inputs behind the flag). A second part of the page, resolved on fixtures the same way:
 12. THE FLAG: absent, false and default render the People page BYTE FOR BYTE as before (a golden under scripts/fixtures); true adds the tabs and
     nothing else changes for People. No object of the tab exists with the flag off.
 13. WAITING is decision Pending AND phase Pending, oldest registration first; a request still Observing is counted, never listed; DECIDED is every
     other decision, newest decision first.
 14. THE STATUS: Approved and not Enabled reads Enabling..., Enabled, Rejected, ClientGone (orange, with its hover line).
 15. SEARCH is a case-insensitive prefix of the client ID, on the server, applied to both tables and the count.
 16. THE WHITELIST: conditions and every other field are on no output; the name is cut to 200 characters and is only ever a string.
 17. THE DECISION is one merge PATCH of {spec:{decision}} on the row's request, with the mockup's words; the refusal is the guard's sentence.
 18. Every widget reachable from the page declares the search extra (F6), and the drift guard holds at identity-lifecycle 0.8.1 with the flag on.

Usage: test-access-requests-page.py [chart-dir] [--crds DIR] [--identity-lifecycle-version V]   (default helm/access-requests-page). Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds', '--identity-lifecycle-version'), positionals=1)
import copy
import importlib.util
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tbi = _load('tbi', 'test-builder-install.py')
expect = tbi.expect
CHART = None
IL_VERSION = None
CHART_DIR = os.path.join(HERE, '..', 'helm', 'access-requests-page')
NS = 'krateo-access-requests'
RA = 'access-requests'
PREFIX = 'Policy identity-lifecycle-access-request-decided-by failed:'
GUARD = 'only a member of the decider groups or a listed decider changes spec.decision or spec.priorTrialChoice, never a ServiceAccount'
# identity-lifecycle #82's CRD rules (apiextensions CEL), whose refusals the apiserver words as <Kind>.<group> "<name>" is invalid: <field>: Invalid value: "<type>": <message>
CEL_NEEDS_DECISION = 'spec.priorTrialChoice is part of an approval: it needs a decision'
CEL_SET_ONCE = 'spec.priorTrialChoice cannot be changed or removed once set'

# The personal fields the page must never carry, as VALUES planted in the fixtures: finding one anywhere in an output is the leak.
PHONE, NEWS, HUBSPOT, KCID, HUBSPOT_STATE = '+441234567890', 'consent-news-marker', 'hs-contact-12345', 'kc-user-id-9f8e7d', 'hubspot-sync-marker'
LEAKS = (PHONE, HUBSPOT, KCID, HUBSPOT_STATE, 'consentNewsletter', 'consentProcessing', 'hubspotContactId', 'submissionUID', 'keycloakUserId', 'phone')


def req(name, username, created, decision='Pending', phase=None, decided_by=None, decided_at=None, first='Jordan', last='Doe',
        email=None, company='Example Logistics', country='DE', use_case='Evaluate self-service databases for our analytics team before a Q1 rollout.',
        source='agentiko.eu'):
    spec = {'username': username, 'firstName': first, 'lastName': last, 'email': email or f'{username}@example.com', 'company': company,
            'country': country, 'useCase': use_case, 'source': source, 'decision': decision, 'phone': PHONE,
            'consentNewsletter': True, 'consentProcessing': True, 'hubspotContactId': HUBSPOT, 'submissionUID': 'sub-uid-1'}
    status = {'keycloakUserId': KCID, 'hubspot': {'state': HUBSPOT_STATE}}
    if phase:
        status['phase'] = phase
    if decided_by:
        status['decidedBy'] = decided_by
    if decided_at:
        status['decidedAt'] = decided_at
    return {'apiVersion': 'identity.krateo.io/v1alpha1', 'kind': 'AccessRequest',
            'metadata': {'name': name, 'namespace': NS, 'creationTimestamp': created,
                         'annotations': {'access.krateo.io/decided-by': 'someone'}},
            'spec': spec, 'status': status}


# Deliberately NOT in creation order, and the Pending ones interleaved with the decided ones.
ITEMS = [
    req('ar-03', 'sam-k', '2026-12-05T11:02:00Z', first='Sam', last='Kowalski', company='', country='PL', use_case='Personal learning.'),
    req('ar-10', 't.ng', '2026-11-20T10:00:00Z', 'Approved', 'Onboarded', 'admin', '2026-12-03T15:02:00Z', first='Taylor', last='Ng'),
    req('ar-01', 'jdoe', '2026-12-02T09:14:00Z'),
    req('ar-11', 'admin2', '2026-11-21T10:00:00Z', 'Approved', 'Conflict', 'admin', '2026-12-02T11:20:00Z', first='Casey', last='Lee'),
    req('ar-02', 'a.bianchi', '2026-12-04T16:40:00Z', first='Alex', last='Bianchi', source='portal'),
    req('ar-12', 'spam-bot', '2026-11-22T10:00:00Z', 'Rejected', 'Rejected', 'admin', '2026-12-01T08:05:00Z', first='', last=''),
    req('ar-13', 'r.moreau', '2026-11-23T10:00:00Z', 'Approved', 'EmailQueued', 'admin', '2026-12-05T10:31:00Z', first='Robin', last='Moreau'),
    req('ar-14', 'u.created', '2026-11-24T10:00:00Z', 'Approved', 'UserCreated', 'admin', '2026-12-04T09:00:00Z'),
    req('ar-15', 'fresh', '2026-11-25T10:00:00Z', 'Approved', None, 'admin', None),
    req('ar-16', 'rej2', '2026-11-26T10:00:00Z', 'Rejected', None, 'admin', None),
]
# A request with no spec.decision at all: Pending, as the Kyverno policy reads it.
NODECISION = req('ar-00', 'nodec', '2026-12-01T00:00:00Z')
del NODECISION['spec']['decision']


def out_of(items, extras=None):
    return tbi.resolve(CHART, RA, {'requests': {'items': items}}, extras or {})


def cells(table_name, rows, extras=None):
    ra_out = {'waiting': [], 'decided': [], 'waitingCount': 0, 'decidedCount': 0}
    ra_out.update(rows)
    doc = tbi.resolved_widget(CHART, 'Table', table_name, ra_out, extras or {}, table_name)
    return doc['spec']['widgetData']['dataSource']


def by_key(row):
    return {c['valueKey']: c for c in row}


def check_waiting_is_pending_oldest_first():
    f = []
    out = out_of(ITEMS + [NODECISION])
    expect(f, 'waiting: Pending only (a missing decision is Pending), oldest first',
           [r['name'] for r in out['waiting']], ['ar-00', 'ar-01', 'ar-02', 'ar-03'])
    expect(f, 'counts', (out['waitingCount'], out['decidedCount']), (4, 7))
    rows = cells('access-requests-waiting', out)
    expect(f, 'the waiting table lists the same rows in the same order', [by_key(r)['requestName']['stringValue'] for r in rows],
           ['ar-00', 'ar-01', 'ar-02', 'ar-03'])
    first = by_key(rows[1])
    expect(f, 'cells of a row: only what the list shows, and the request name the Review action hands the panel',
           {k: v['stringValue'] for k, v in first.items()},
           {'person': 'Jordan Doe', 'email': 'jdoe@example.com', 'company': 'Example Logistics', 'asked': '2026-12-02T09:14:00Z', 'requestName': 'ar-01'})
    expect(f, 'Asked is a time formatted as ago', first['asked'].get('format'), 'ago')
    sam = by_key(rows[3])
    expect(f, 'an empty company is a dash', sam['company']['stringValue'], '—')
    shown = [c['valueKey'] for c in tbi.Chart.get(CHART, 'Table', 'access-requests-waiting')['spec']['widgetData']['columns']]
    expect(f, 'the columns: Name, Email, Company, Asked (the rest of the request is in the review panel)', shown, ['person', 'email', 'company', 'asked'])
    expect(f, 'the request name is a cell with no column (a row action fires with every cell)', 'requestName' in shown, False)
    unnamed = out_of([req('ar-40', 'only-username', '2026-12-01T00:00:00Z', first='', last='')])
    expect(f, 'a request with no name is listed (and later named) by its username', by_key(cells('access-requests-waiting', unnamed)[0])['person']['stringValue'], 'only-username')
    return f


def check_decided_newest_first_and_no_actions():
    f = []
    out = out_of(ITEMS)
    expect(f, 'decided: newest decision first (decidedAt, else the creation time)', [r['name'] for r in out['decided']],
           ['ar-13', 'ar-14', 'ar-10', 'ar-11', 'ar-12', 'ar-16', 'ar-15'])
    expect(f, 'a request with no decidedAt sorts by its creation time', [r['name'] for r in out['decided']][-2:], ['ar-16', 'ar-15'])
    rows = cells('access-requests-decided', out)
    expect(f, 'the decided table shows the same order', [by_key(r)['username']['stringValue'] for r in rows],
           ['r.moreau', 'u.created', 't.ng', 'admin2', 'spam-bot', 'rej2', 'fresh'])
    row = by_key(rows[2])
    expect(f, 'a decided row', {k: v['stringValue'] for k, v in row.items()},
           {'username': 't.ng', 'person': 'Taylor Ng', 'email': 't.ng@example.com', 'source': 'agentiko.eu', 'decision': 'Approved',
            'status': 'Onboarded', 'priorTrial': '—', 'decidedBy': 'admin', 'decided': '2026-12-03T15:02:00Z', 'requestName': 'ar-10', 'display': 'Taylor Ng',
            'hasAccount': 'true', 'isConflict': 'false', 'canReopen': 'false', 'reason': '—', 'retry': '—'})
    expect(f, 'the decision time is a moment', row['decided'].get('format'), 'moment')
    expect(f, 'an unnamed person is a dash', by_key(rows[4])['person']['stringValue'], '—')
    expect(f, 'a decision with no time yet is a dash', by_key(rows[6])['decided']['stringValue'], '—')
    wd = CHART.get('Table', 'access-requests-decided')['spec']['widgetData']
    expect(f, 'the decided table\'s actions: Open user, Open existing user, Reopen, each shown by its own cell', [(a['actionId'], a.get('visibleWhenKey')) for a in wd['rowActions']],
           [('openUser', 'hasAccount'), ('openExisting', 'isConflict'), ('reopen', 'canReopen')])
    flags = {by_key(r)['username']['stringValue']: tuple(by_key(r)[k]['stringValue'] for k in ('hasAccount', 'isConflict', 'canReopen')) for r in rows}
    expect(f, 'who gets which: an account that exists opens its user; a taken username opens the existing one; only a REJECTED request reopens', flags,
           {'r.moreau': ('true', 'false', 'false'), 'u.created': ('true', 'false', 'false'), 't.ng': ('true', 'false', 'false'), 'admin2': ('false', 'true', 'false'),
            'spam-bot': ('false', 'false', 'true'), 'rej2': ('false', 'false', 'true'), 'fresh': ('false', 'false', 'false')})
    expect(f, 'the cells that decide are on no column', [c['valueKey'] for c in wd['columns'] if c['valueKey'] in ('requestName', 'display', 'hasAccount', 'isConflict', 'canReopen')], [])
    nav = {a['id']: a['path'] for a in wd['actions']['navigate']}
    expect(f, 'the links go to the person\'s access page in Settings, by the row\'s username', nav, {'openUser': '/settings/access/${username}', 'openExisting': '/settings/access/${username}'})
    rest = wd['actions']['rest'][0]
    refs = CHART.get('Table', 'access-requests-decided')['spec']['resourcesRefs']['items']
    expect(f, 'Reopen is ONE DELETE of the row\'s request: a sentinel ref, the name from the row, the chart\'s namespace',
           ([{k: r[k] for k in ('id', 'resource', 'name', 'namespace', 'verb')} for r in refs], rest['resourceRefId'], [(o['name'], o['value']) for o in rest['payloadToOverride']]),
           ([{'id': 'reopen-access-request', 'resource': 'accessrequests', 'name': 'select-a-request', 'namespace': NS, 'verb': 'DELETE'}], 'reopen-access-request',
            [('metadata.name', '${ .json.requestName }'), ('metadata.namespace', NS)]))
    c = rest['confirmation']
    expect(f, 'its confirmation names the person and says they can ask again', (c['titleParams'], c['messageParams'], 'can ask for an account again' in c['message']),
           ({'name': '${display}'}, {'name': '${display}', 'email': '${email}'}, True))
    expect(f, 'Reopen is not a decision: no decided-by or annotation in what is sent', [m for m in ('access.krateo.io', 'decided-by', 'annotations') if m in json.dumps({k: v for k, v in rest.items() if k != 'errorMessage'})], [])
    expect(f, 'the decided columns', [c['valueKey'] for c in wd['columns']],
           ['username', 'person', 'email', 'source', 'decision', 'status', 'priorTrial', 'retry', 'reason', 'decidedBy', 'decided'])
    return f


def check_personal_fields_never_leave_the_server():
    f = []
    out = out_of(ITEMS + [NODECISION])
    blob = json.dumps(out)
    expect(f, 'the RESTAction output carries none of the personal fields', [m for m in LEAKS if m in blob], [])
    expect(f, 'every row has exactly the whitelisted keys', sorted({tuple(sorted(r)) for r in out['waiting'] + out['decided']}),
           [tuple(sorted(['name', 'display', 'username', 'firstName', 'lastName', 'email', 'company', 'country', 'useCase', 'source', 'createdAt',
                          'decision', 'phase', 'phaseColor', 'phaseTooltip', 'decidedBy', 'decidedAt', 'awaitingChoice', 'priorExpiredAt', 'priorResolution', 'rejectReason', 'conflictAttempts', 'conflictMax', 'conflictExhausted', 'phaseTooltipKey']))])
    shown = json.dumps(cells('access-requests-waiting', out)) + json.dumps(cells('access-requests-decided', out))
    expect(f, 'no cell carries one either', [m for m in LEAKS if m in shown], [])
    expect(f, 'nor does any annotation', 'access.krateo.io' in blob or 'someone' in blob, False)
    return f


def check_no_download_on_personal_tables():
    """Each of the four tables shows personal or identifying data, so each sets `exportable: false` (the Table's Export control is off).
    The field is validated against the CRDs at the chart's frontend floor by the --crds step, which resolves these same widgets."""
    f = []
    for chart, label, names in ((CHART, 'People', ('access-requests-waiting', 'access-requests-decided')),
                                (CHART_ON, 'Agent clients', ('agent-clients-waiting', 'agent-clients-decided'))):
        for name in names:
            expect(f, f'{label} table {name} sets exportable: false', chart.get('Table', name)['spec']['widgetData'].get('exportable'), False)
    return f


def check_search_and_status_filter():
    f = []
    people = [req('ar-60', 'dana', '2026-12-01T00:00:00Z', first='Dana', last='Whitfield', email='dana@northwind.example', company='Northwind'),
              req('ar-61', 'tomas', '2026-12-02T00:00:00Z', first='Tomas', last='Aguilar', email='t@helios.example', company='Helios Energy'),
              req('ar-62', 'ok', '2026-11-01T00:00:00Z', 'Approved', 'Onboarded', 'admin', '2026-11-02T00:00:00Z', first='Okay', last='Person', company='Northwind'),
              req('ar-63', 'bad', '2026-11-03T00:00:00Z', 'Rejected', 'Rejected', 'admin', '2026-11-04T00:00:00Z', first='Bad', last='Actor', company='Spam Inc'),
              req('ar-64', 'clash', '2026-11-05T00:00:00Z', 'Approved', 'Conflict', 'admin', '2026-11-06T00:00:00Z', first='Cleo', last='Clash', company='Helios Energy')]
    out = lambda **x: tbi.resolve(CHART, RA, {'requests': {'items': people}}, x)
    expect(f, 'no search: everything', ([r['name'] for r in out()['waiting']], [r['name'] for r in out()['decided']]), (['ar-60', 'ar-61'], ['ar-64', 'ar-63', 'ar-62']))
    o = out(q='NORTHWIND')
    expect(f, 'a search is a case-insensitive substring of name, username, email or company, on BOTH lists', ([r['name'] for r in o['waiting']], [r['name'] for r in o['decided']]), (['ar-60'], ['ar-62']))
    expect(f, 'by email, by username, by a name', [[r['name'] for r in out(q=q)['waiting']] for q in ('helios', 'tomas', 'whitf')], [['ar-61'], ['ar-61'], ['ar-60']])
    expect(f, 'surrounding spaces are ignored', [r['name'] for r in out(q='  dana ')['waiting']], ['ar-60'])
    expect(f, 'the flags say a search is on, and the counts follow it', (o['searching'], o['filtered'], o['waitingCount'], o['statusCounts']['all']), (True, True, 1, 1))
    expect(f, 'no personal field is a search key: the phone is not matched', [r['name'] for r in out(q=PHONE)['waiting']], [])
    st = lambda v: [r['name'] for r in out(status=v)['decided']]
    expect(f, 'the status filter: approved, rejected, needs attention (a Conflict), all', [st('approved'), st('rejected'), st('attention'), st('all')],
           [['ar-64', 'ar-62'], ['ar-63'], ['ar-64'], ['ar-64', 'ar-63', 'ar-62']])
    expect(f, 'an unknown status is all', st('nonsense'), st('all'))
    expect(f, 'the filter never touches Waiting', [r['name'] for r in out(status='rejected')['waiting']], [r['name'] for r in out()['waiting']])
    c = out()['statusCounts']
    expect(f, 'the chips count the decided requests the SEARCH leaves, whatever the status', (c, out(status='rejected')['statusCounts']), ({'all': 3, 'approved': 2, 'rejected': 1, 'attention': 1},) * 2)
    from urllib.parse import unquote
    expect(f, 'the seed names no search and no person', [m for m in ('Dana', 'northwind') if m in unquote(out(q='northwind')['askHref'])], [])
    expect(f, 'the seed counts all of them', unquote(out(q='northwind')['askHref']).startswith('/access-requests?ask=Account requests: 2 waiting for a decision, 3 decided.'), True)
    # the widgets
    seg = tbi.resolved_widget(CHART, 'Segmented', 'access-requests-decided-filter', out(), {}, 'decided filter')['spec']['widgetData']
    expect(f, 'the filter: one param, All the default, four options with their counts', (seg['queryParam'], seg['defaultValue'], [(o_['value'], o_['labelParams']['count']) for o_ in seg['options']]),
           ('status', 'all', [('all', 3), ('approved', 2), ('rejected', 1), ('attention', 1)]))
    expect(f, 'every option label is a catalog message with the English beside', all(o_.get('label') and o_.get('labelKey') for o_ in seg['options']), True)
    inp = CHART.get('Input', 'access-requests-search')['spec']['widgetData']
    expect(f, 'the one search writes ?q=, for both tabs', (inp['name'], inp['queryParam']), ('q', 'q'))
    card = lambda o_: [i['resourceRefId'] for i in tbi.resolved_widget(CHART, 'Card', 'access-requests-waiting-card', o_, {}, 'waiting card')['spec']['widgetData']['items']]
    expect(f, 'a search with no waiting match says so; it does not say nobody asked', card(out(q='nobody-like-this')), ['access-requests-none-matching'])
    expect(f, 'no one waiting and no search is the next-step empty state', card(out_of([])), ['access-requests-none-waiting', 'access-requests-request-address', 'access-requests-copy-address'])
    # every widget reachable declares the page's params, flag off too
    page = {d['metadata']['name']: d for d in CHART.docs if d['apiVersion'].startswith('widgets.templates.krateo.io/')}
    expect(f, 'the page names its params', CHART.get('Flex', 'page-access-requests')['metadata']['annotations'].get('krateo.io/filter-keys'), 'q,status')
    seen, todo = set(), ['page-access-requests']
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        seen.add(n)
        keys = page[n]['spec'].get('keyExtras') or []
        for want in ('q', 'status'):
            if want not in keys:
                f.append(f'{page[n]["kind"]} {n} is reachable from the page and does not declare the extra {want}')
        for ref in (page[n]['spec'].get('resourcesRefs') or {}).get('items') or []:
            if ref['apiVersion'].startswith('widgets.templates.krateo.io/'):
                todo.append(ref['name'])
    expect(f, 'the walk reached every widget', sorted(seen), sorted(page))
    return f


def check_sidebar_badge():
    f = []
    people = [req('ar-90', 'a', '2026-12-01T00:00:00Z'), req('ar-91', 'b', '2026-11-01T00:00:00Z', 'Approved', 'Onboarded', 'admin', '2026-11-02T00:00:00Z'),
              with_prior(req('ar-92', 'd', '2026-12-03T00:00:00Z', 'Approved', 'AwaitingPriorTrialChoice', 'admin', '2026-12-04T00:00:00Z'), expired='2026-12-01T10:00:00Z')]
    clients = [acr('a', '2026-12-01T00:00:00Z'), acr('c', '2026-12-03T00:00:00Z', 'Approved', 'Enabled')]
    for chart, label, want in ((CHART, 'People only', 2), (CHART_ON, 'with Agent clients', 3)):
        expect(f, f'{label}: the page names the RESTAction that counts for its sidebar entry', chart.get('Flex', 'page-access-requests')['metadata']['annotations'].get('krateo.io/nav-badge-ref'), f'{NS}/access-requests-badge')
        r = tbi.resolve(chart, 'access-requests-badge', {'requests': {'items': people}, 'clients': {'items': clients}}, {})
        expect(f, f'{label}: ONE number, what waits (Pending and awaiting; plus Pending clients when the tab is on), and nothing else', r, {'count': want})
        try:
            tbi.resolve(chart, 'access-requests-badge', {'requests': 'ERROR'}, {})
            f.append(f'{label}: a refused read resolved to a count (a person who may not decide would see a badge)')
        except RuntimeError:
            pass
    expect(f, 'where the clients kind is not served the People count still draws', tbi.resolve(CHART_ON, 'access-requests-badge', {'requests': {'items': people}, 'clients': 'ERROR'}, {}), {'count': 2})
    expect(f, 'the People-only badge reads one list, as the caller', [(s_['name'], bool(s_.get('continueOnError'))) for s_ in CHART.get('RESTAction', 'access-requests-badge')['spec']['api']], [('kinds', True), ('requests', False)])
    return f


def check_not_set_up():
    # where account requests are not installed the page says so; a refused read is NOT that
    f = []
    gone = {'kinds': None, 'kindsError': [{'code': 404, 'message': 'the server could not find the requested resource'}]}
    served = {'kinds': {'resources': [{'name': 'accessrequests'}]}}
    for chart, label, tail in ((CHART, 'People only', ['access-requests-waiting-card', 'access-requests-decided-card']), (CHART_ON, 'with Agent clients', ['access-requests-tabs'])):
        for what, stubs, want in (('the group is not served', gone, True), ('the group serves other kinds only', {'kinds': {'resources': [{'name': 'agentclientrequests'}]}}, True),
                                  ('served', served, False), ('refused: no answer', {'kindsError': [{'code': 403, 'message': 'forbidden'}]}, False), ('a prewarm with nothing', {}, False)):
            q = chart.get('RESTAction', 'access-requests-setup')['spec']['filter']
            r = json.loads(subprocess.run(['jq', '-c', q], input=json.dumps(stubs), capture_output=True, text=True, check=True).stdout)
            expect(f, f'{label}, {what}', r['notSetUp'], want)
            items = tbi.resolved_widget(chart, 'Flex', 'page-access-requests', r, {}, what)['spec']['widgetData']['items']
            expect(f, f'{label}, {what}: what the page draws', [i['resourceRefId'] for i in items],
                   ['access-requests-page-header'] + (['access-requests-not-set-up'] if want else ['access-requests-search'] + tail))
    refs = [i['id'] for i in CHART.get('Flex', 'page-access-requests')['spec']['resourcesRefs']['items']]
    expect(f, 'the line is one of the page\'s references', 'access-requests-not-set-up' in refs, True)
    expect(f, 'the words', CHART.get('Paragraph', 'access-requests-not-set-up')['spec']['widgetData']['text'], 'Account requests aren’t set up on this platform.')
    it = CHART.get('RESTAction', 'access-requests-badge')['spec']['api'][1]['dependsOn']['iterator']
    for label, stubs, want in (('gone', gone, []), ('served', served, [1]), ('refused', {'kindsError': [{'code': 403}]}, [1])):
        out = subprocess.run(['jq', '-c', it], input=json.dumps(stubs), capture_output=True, text=True, check=True).stdout
        expect(f, f'badge, {label}: the read is made', json.loads(out), want)
    return f


def check_tab_counts():
    f = []
    people = [req('ar-70', 'a', '2026-12-01T00:00:00Z'), req('ar-71', 'b', '2026-12-02T00:00:00Z'), req('ar-72', 'c', '2026-11-01T00:00:00Z', 'Approved', 'Onboarded', 'admin', '2026-11-02T00:00:00Z'),
              with_prior(req('ar-73', 'd', '2026-12-03T00:00:00Z', 'Approved', 'AwaitingPriorTrialChoice', 'admin', '2026-12-04T00:00:00Z'), expired='2026-12-01T10:00:00Z')]
    clients = [acr('a', '2026-12-01T00:00:00Z'), acr('b', '2026-12-02T00:00:00Z'), acr('c', '2026-12-03T00:00:00Z', 'Approved', 'Enabled')]
    ra = CHART_ON.get('RESTAction', 'access-requests-counts')
    expect(f, 'the People read is the caller\'s own and fails the RESTAction when refused; the Agent clients read does not',
           [(s_['name'], bool(s_.get('continueOnError')), [k for k in ('endpointRef', 'userAccessFilter') if k in s_]) for s_ in ra['spec']['api']], [('requests', False, []), ('clients', True, [])])
    r = tbi.resolve(CHART_ON, 'access-requests-counts', {'requests': {'items': people}, 'clients': {'items': clients}}, {})
    expect(f, 'People waiting counts Pending and awaiting; Agent clients counts Pending decision AND phase', r, {'peopleWaiting': 3, 'clientsWaiting': 2})
    expect(f, 'where the clients kind is not served the People count still draws', tbi.resolve(CHART_ON, 'access-requests-counts', {'requests': {'items': people}, 'clients': 'ERROR'}, {}),
           {'peopleWaiting': 3, 'clientsWaiting': 0})
    try:
        tbi.resolve(CHART_ON, 'access-requests-counts', {'requests': 'ERROR', 'clients': {'items': []}}, {})
        f.append('a denied People read resolved to a count instead of failing the RESTAction')
    except RuntimeError:
        pass
    expect(f, 'no row, name or email leaves the counts read', sorted(r), ['clientsWaiting', 'peopleWaiting'])
    tabs = tbi.resolved_widget(CHART_ON, 'Tabs', 'access-requests-tabs', r, {}, 'tabs')['spec']['widgetData']['items']
    expect(f, 'the tab LABEL (the address key) stays the plain name; what it SHOWS is a catalog message carrying the count',
           [(i['label'], i['labelKey'], i['labelParams'], 'title' in i) for i in tabs],
           [('People', 'app.access-requests.tabs.people-count', {'count': 3}, False), ('Agent clients', 'app.access-requests.tabs.agent-clients-count', {'count': 2}, False)])
    return f


def check_status_tag_colours():
    f = []
    out = out_of(ITEMS)
    rows = {by_key(r)['username']['stringValue']: by_key(r)['status'] for r in cells('access-requests-decided', out)}
    want = {'t.ng': ('Onboarded', 'green'), 'r.moreau': ('EmailQueued', 'blue'), 'u.created': ('UserCreated', 'blue'),
            'admin2': ('Conflict', 'orange'), 'spam-bot': ('Rejected', 'gray'), 'rej2': ('Rejected', 'gray'), 'fresh': ('Approved', 'blue')}
    for user, (label, color) in want.items():
        tag = rows[user]
        expect(f, f'{user}: a tag, verbatim, in its colour', (tag['kind'], tag['stringValue'], tag['color']), ('tag', label, color))
    expect(f, 'Conflict explains itself on hover', rows['admin2'].get('tooltip'),
           'The username is already taken. The person has to ask again with another username.')
    expect(f, 'no other tag has a tooltip', sorted(u for u, t in rows.items() if 'tooltip' in t), ['admin2'])
    approved = out_of([req('ar-20', 'x', '2026-12-01T00:00:00Z', 'Approved', 'Approved', 'admin', '2026-12-02T00:00:00Z')])
    expect(f, 'phase Approved is blue', by_key(cells('access-requests-decided', approved)[0])['status']['color'], 'blue')
    return f


def check_empty_and_denied():
    f = []
    out = out_of([])
    expect(f, 'an empty list is two empty lists and two zeros', {k: v for k, v in out.items() if k != 'askHref'},
           {'waiting': [], 'decided': [], 'waitingCount': 0, 'decidedCount': 0, 'filtered': False, 'searching': False, 'searchQuery': '', 'statusFilter': 'all',
            'statusCounts': {'all': 0, 'approved': 0, 'rejected': 0, 'attention': 0}})
    expect(f, 'no rows in either table', (cells('access-requests-waiting', out), cells('access-requests-decided', out)), ([], []))
    card = tbi.resolved_widget(CHART, 'Card', 'access-requests-waiting-card', out, {}, 'waiting card, empty')['spec']['widgetData']
    expect(f, 'an empty Waiting card says so instead of showing a table', ([i['resourceRefId'] for i in card['items']], card['titleParams']['count'], card.get('extra')),
           (['access-requests-none-waiting', 'access-requests-request-address', 'access-requests-copy-address'], 0, None))
    expect(f, 'empty: the next step, then the address, then a Copy address button', [i['resourceRefId'] for i in card['items']], ['access-requests-none-waiting', 'access-requests-request-address', 'access-requests-copy-address'])
    expect(f, 'the words', CHART.get('Paragraph', 'access-requests-none-waiting')['spec']['widgetData']['text'], 'Nothing is waiting for a decision. People ask for an account at this address:')
    addr = CHART.get('Paragraph', 'access-requests-request-address')['spec']['widgetData']
    expect(f, 'the address is the portal path when no address is configured, and has no copy icon of its own beside the button', (addr.get('copyable'), addr['text']), (None, '{portalAddress}/public/request-access'))
    btn = CHART.get('Button', 'access-requests-copy-address')['spec']['widgetData']
    expect(f, 'Copy address is a button that copies that address', (btn['label'], btn['clickActionId'], btn['actions']['copy']), ('Copy address', 'copy-address', [{'id': 'copy-address', 'type': 'copy', 'text': '{portalAddress}/public/request-access', 'successMessage': 'Address copied.', 'successMessageKey': 'app.access-requests.request-address.copied'}]))
    named = tbi.Chart(tbi.render(CHART_DIR, ('publicRequestAddress=https://portal.example.com/request-access',)))
    expect(f, 'a configured address is the one shown and the one copied', (named.get('Paragraph', 'access-requests-request-address')['spec']['widgetData']['text'], named.get('Button', 'access-requests-copy-address')['spec']['widgetData']['actions']['copy'][0]['text']), ('https://portal.example.com/request-access',) * 2)
    busy = tbi.resolved_widget(CHART, 'Card', 'access-requests-waiting-card', out_of(ITEMS), {}, 'waiting card')['spec']['widgetData']
    expect(f, 'with Pending requests the card shows the table and the count', ([i['resourceRefId'] for i in busy['items']], busy['titleParams']['count'], busy.get('extra')),
           (['access-requests-waiting'], 3, None))
    decided = tbi.resolved_widget(CHART, 'Card', 'access-requests-decided-card', out_of(ITEMS), {}, 'decided card')['spec']['widgetData']
    expect(f, 'the Decided card counts the decided, in its title (beside it, in brackets: P4), not at the far right', (decided['titleParams']['count'], decided.get('extra')), (7, None))
    # prewarm: snowplow resolves widgets with nothing served
    expect(f, 'a prewarm with no step output is empty, not a jq error', tbi.resolve(CHART, RA, {}, {})['waitingCount'], 0)
    # 403 / 404
    steps = CHART.get('RESTAction', RA)['spec']['api']
    expect(f, 'one list step', [s['name'] for s in steps], ['requests'])
    expect(f, 'the step is neither continueOnError nor errorKey: a refused read fails the RESTAction',
           [k for k in ('continueOnError', 'errorKey') if k in steps[0]], [])
    try:
        tbi.resolve(CHART, RA, {'requests': 'ERROR'}, {})
        f.append('a denied read (403/404) resolved to rows instead of failing the RESTAction')
    except RuntimeError as exc:
        if 'does not continue on error' not in str(exc):
            f.append(f'a denied read failed for another reason: {exc}')
    expect(f, 'the read is the caller\'s own: a bare path, no endpointRef, no userAccessFilter',
           [k for k in ('endpointRef', 'userAccessFilter') if k in steps[0]], [])
    expect(f, 'the one namespace', steps[0]['path'], f'/apis/identity.krateo.io/v1alpha1/namespaces/{NS}/accessrequests')
    return f


def wire_body(action, ref_payload, row_values):
    """The request body the frontend builds (ui/src/hooks/buildPayload.ts): action.payload merged under the ref's payload, then each
    payloadToOverride written at its path with the jq value over {json: row values}."""
    body = copy.deepcopy(action.get('payload') or {})
    for k, v in (ref_payload or {}).items():
        body[k] = v if not isinstance(v, dict) else {**body.get(k, {}), **v}
    for o in action.get('payloadToOverride') or []:
        value = o['value']
        if isinstance(value, str) and value.startswith('${'):
            value = tbi.jq(value.strip()[2:-1], {'json': row_values})
        cur = body
        keys = o['name'].split('.')
        for key in keys[:-1]:
            cur = cur.setdefault(key, {})
        cur[keys[-1]] = value
    return body


RV = 'access-request-review'
REVIEW_BUTTONS = ('approve', 'new-trial', 'standard')
REVIEW_ACTIONS = REVIEW_BUTTONS + ('reject',)
DRAWER_WIDGETS = [('Card', 'access-request-review'), ('Paragraph', 'access-request-review-gone'), ('Paragraph', 'access-request-review-name'), ('Paragraph', 'access-request-review-email'),
                  ('Descriptions', 'access-request-review-facts'), ('Paragraph', 'access-request-review-use-case-title'), ('Paragraph', 'access-request-review-use-case'),
                  ('Alert', 'access-request-review-prior'), ('Flex', 'access-request-review-actions'), ('Flex', 'access-request-review-choices')] + [('Button', f'access-request-review-{k}') for k in REVIEW_BUTTONS] + [('Form', 'access-request-review-reject')]


def button_action(key):
    """The one rest action of a review panel decision: a Button's, or the Reject Form's."""
    return CHART.get('Form' if key == 'reject' else 'Button', f'access-request-review-{key}')['spec']['widgetData']['actions']['rest'][0]


def review_of(items, name):
    """The review RESTAction's output for the request `name`, as snowplow resolves it with the extra the row hands the drawer."""
    return tbi.resolve(CHART, RV, {'requests': {'items': items}}, {'reviewName': name})


def review_button(key, rv):
    """The button as snowplow resolves it over the review output: its widgetData with the template written in, and its PATCH target ref."""
    doc = tbi.resolved_widget(CHART, 'Form' if key == 'reject' else 'Button', f'access-request-review-{key}', rv, {'reviewName': rv.get('name', '')}, f'review {key}')
    ref = doc['spec']['resourcesRefsTemplate'][0]['template']
    target = {k: (tbi.jq(v.strip()[2:-1], rv) if isinstance(v, str) and v.strip().startswith('${') else v) for k, v in ref.items()}
    return doc['spec']['widgetData'], target


def check_the_row_opens_the_review_panel():
    f = []
    table = CHART.get('Table', 'access-requests-waiting')
    wd, refs = table['spec']['widgetData'], table['spec']['resourcesRefs']['items']
    expect(f, 'the one row action is Review, shown as a button', (wd['rowActionsDisplay'], [(a['actionId'], a['label'], a['labelKey']) for a in wd['rowActions']]),
           ('buttons', [('review', 'Review', 'app.access-requests.review.action')]))
    expect(f, 'nothing is decided from a row: the table has no rest action and no write ref', ('rest' in wd['actions'], sorted({r['verb'] for r in refs})), (False, ['GET']))
    drawer = wd['actions']['openDrawer'][0]
    expect(f, 'Review opens the drawer holding the card', (drawer['id'], drawer['type'], drawer['resourceRefId']), ('review', 'openDrawer', 'access-request-review'))
    expect(f, 'the row hands the drawer ONE field: the request name, as `reviewName` (never the row)', drawer['extras'], {'reviewName': 'requestName'})
    expect(f, 'the card is the ref the action names', [(r['id'], r['resource'], r['verb']) for r in refs], [('access-request-review', 'cards', 'GET')])
    # every widget the drawer holds declares the extra, or snowplow keys its cache without the row and can serve one request's panel for another's
    for kind, name in DRAWER_WIDGETS:
        d = CHART.get(kind, name)
        want = 'reviewName'
        keys = d['spec'].get('keyExtras') or []
        reads = bool(d['spec'].get('apiRef'))
        if reads and want not in keys:
            f.append(f'{kind} {name} reads the review and does not declare keyExtras reviewName')
    return f


def check_review_read():
    f = []
    # the RESTAction: the caller's own read, not continued on error, one list, the same whitelist
    steps = CHART.get('RESTAction', RV)['spec']['api']
    expect(f, 'one list step, the caller\'s own: a bare path, no endpointRef, no userAccessFilter, neither continueOnError nor errorKey',
           ([s_['name'] for s_ in steps], [k for k in ('endpointRef', 'userAccessFilter', 'continueOnError', 'errorKey') if k in steps[0]]), (['requests'], []))
    expect(f, 'the one namespace', steps[0]['path'], f'/apis/identity.krateo.io/v1alpha1/namespaces/{NS}/accessrequests')
    try:
        tbi.resolve(CHART, RV, {'requests': 'ERROR'}, {'reviewName': 'ar-01'})
        f.append('a denied read (403/404) resolved to a panel instead of failing the RESTAction')
    except RuntimeError as exc:
        if 'does not continue on error' not in str(exc):
            f.append(f'a denied read failed for another reason: {exc}')
    rv = review_of(ITEMS + [NODECISION], 'ar-01')
    expect(f, 'a waiting plain request: found, the plain view, exactly the whitelisted fields', rv,
           {'found': True, 'view': 'plain', 'name': 'ar-01', 'display': 'Jordan Doe', 'username': 'jdoe', 'email': 'jdoe@example.com', 'company': 'Example Logistics',
            'country': 'DE', 'source': 'agentiko.eu', 'createdAt': '2026-12-02T09:14:00Z', 'useCase': ITEMS[2]['spec']['useCase'], 'priorExpiredAt': ''})
    expect(f, 'no personal field rides along', [m for m in LEAKS if m in json.dumps(rv)], [])
    expect(f, 'a request with no spec.decision is waiting, as the policy reads it', review_of(ITEMS + [NODECISION], 'ar-00')['view'], 'plain')
    for gone, why in (('ar-10', 'decided'), ('ar-12', 'rejected'), ('ar-99', 'not there at all'), ('', 'no name given')):
        expect(f, f'a request that is {why} is not found, and offers nothing', review_of(ITEMS, gone), {'found': False, 'view': 'gone'})
    expect(f, 'a prewarm with no step output is gone, not a jq error', tbi.resolve(CHART, RV, {}, {}), {'found': False, 'view': 'gone'})
    prior = review_of(PRIOR, 'ar-21')
    expect(f, 'an expired trial is the choice view, with the date', (prior['view'], prior['priorExpiredAt']), ('choice', '2026-12-01T10:00:00Z'))
    expect(f, 'one already awaiting the choice is the choice view too', review_of(PRIOR, 'ar-22')['view'], 'choice')
    expect(f, 'a plain request among them is plain', review_of(PRIOR, 'ar-20')['view'], 'plain')
    expect(f, 'an approved, onboarded one is not waiting', review_of(PRIOR, 'ar-23')['found'], False)
    unnamed = review_of([req('ar-40', 'only-username', '2026-12-01T00:00:00Z', first='', last='')], 'ar-40')
    expect(f, 'with no name the confirmation calls the person by the username', unnamed['display'], 'only-username')
    return f


def check_review_panel_content():
    f = []
    plain, choice = review_of(ITEMS, 'ar-01'), review_of(PRIOR, 'ar-21')
    gone = review_of(ITEMS, 'ar-10')
    card = lambda rv: tbi.resolved_widget(CHART, 'Card', 'access-request-review', rv, {'reviewName': 'x'}, 'review card')['spec']['widgetData']
    name = lambda rv: tbi.resolved_widget(CHART, 'Paragraph', 'access-request-review-name', rv, {'reviewName': 'x'}, 'review name')['spec']['widgetData']
    expect(f, 'the panel opens with the person\'s name, as the confirmation will call them', (name(plain)['text'], name(plain).get('strong')), ('Jordan Doe', True))
    expect(f, 'the card has no title of its own (the drawer\'s is "Review request", a catalog message)', 'title' in CHART.get('Card', 'access-request-review')['spec']['widgetData'], False)
    expect(f, 'the email is under it', tbi.resolved_widget(CHART, 'Paragraph', 'access-request-review-email', plain, {'reviewName': 'x'}, 'review email')['spec']['widgetData']['text'], 'jdoe@example.com')
    expect(f, 'a plain request: email, facts, use case, decisions', [i['resourceRefId'] for i in card(plain)['items']],
           ['access-request-review-name', 'access-request-review-email', 'access-request-review-facts', 'access-request-review-use-case-title', 'access-request-review-use-case', 'access-request-review-actions', 'access-request-review-reject'])
    expect(f, 'an expired trial adds the sentence that says a choice is part of approving, before the decisions', [i['resourceRefId'] for i in card(choice)['items']],
           ['access-request-review-name', 'access-request-review-email', 'access-request-review-facts', 'access-request-review-use-case-title', 'access-request-review-use-case', 'access-request-review-prior',
            'access-request-review-choices', 'access-request-review-reject'])
    expect(f, 'a request no longer waiting is one line and no decision', [i['resourceRefId'] for i in card(gone)['items']], ['access-request-review-gone'])
    allowed = set(CHART.get('Card', 'access-request-review')['spec']['widgetData']['allowedResources'])
    refs = {r['id']: r['resource'] for r in CHART.get('Card', 'access-request-review')['spec']['resourcesRefs']['items']}
    expect(f, 'every item the card can show is a ref of an allowed kind', sorted({refs[i] for i in refs} - allowed), [])
    facts = lambda rv: tbi.resolved_widget(CHART, 'Descriptions', 'access-request-review-facts', rv, {'reviewName': 'x'}, 'review facts')['spec']['widgetData']['items']
    expect(f, 'the facts of a plain request, each label a catalog message', [(r['label'], r['labelKey'], r['value'], r.get('format')) for r in facts(plain)],
           [('Username', 'app.access-requests.review.field-username', 'jdoe', None),
            ('Company', 'app.access-requests.review.field-company', 'Example Logistics · DE', None),
            ('From', 'app.access-requests.review.field-from', 'agentiko.eu', None),
            ('Asked', 'app.access-requests.review.field-asked', '2026-12-02T09:14:00Z', 'ago')])
    expect(f, 'an expired trial adds when, as a date', (facts(choice)[-1]['label'], facts(choice)[-1]['format']), ('Previous trial expired', 'date'))
    bare = review_of([req('ar-41', 'bare', '2026-12-01T00:00:00Z', company='', country='', source='')], 'ar-41')
    expect(f, 'a fact with nothing to say is left out, not shown as a dash', [r['label'] for r in facts(bare)], ['Username', 'Asked'])
    uc = lambda rv: tbi.resolved_widget(CHART, 'Paragraph', 'access-request-review-use-case', rv, {'reviewName': 'x'}, 'use case')['spec']['widgetData']['text']
    expect(f, 'the use case is shown in full (the list cut it to 200 characters)', uc(plain), ITEMS[2]['spec']['useCase'])
    long_text = 'x' * 600
    expect(f, 'even when long', len(uc(review_of([req('ar-42', 'long', '2026-12-01T00:00:00Z', use_case=long_text)], 'ar-42'))), 600)
    expect(f, 'no use case is a dash', uc(review_of([req('ar-43', 'none', '2026-12-01T00:00:00Z', use_case='')], 'ar-43')), '—')
    note = tbi.resolved_widget(CHART, 'Alert', 'access-request-review-prior', choice, {'reviewName': 'x'}, 'prior note')['spec']['widgetData']
    expect(f, 'the choice sentence is a catalog message that takes the day the trial expired as its argument', (note['titleParams'], note['titleKey'], note['type']),
           ({'date': '{date:2026-12-01T10:00:00Z}'}, 'app.access-requests.review.prior-trial-note', 'warning'))
    flex = lambda name: [i['resourceRefId'] for i in CHART.get('Flex', name)['spec']['widgetData']['items']]
    expect(f, 'a plain request is approved with Approve (Reject is the form under it)', flex('access-request-review-actions'), ['access-request-review-approve'])
    expect(f, 'one with an expired trial with New trial or Standard plan', flex('access-request-review-choices'), ['access-request-review-new-trial', 'access-request-review-standard'])
    for name in ('access-request-review-actions', 'access-request-review-choices'):
        expect(f, f'{name}: every decision it draws is a ref of it', sorted(r['id'] for r in CHART.get('Flex', name)['spec']['resourcesRefs']['items']), sorted(flex(name)))
    expect(f, 'one primary button per container (composition rule P6): Approve and New trial are in different flexes',
           [sum(1 for i in flex(n) if CHART.get('Button', i)['spec']['widgetData'].get('type') == 'primary') for n in ('access-request-review-actions', 'access-request-review-choices')], [1, 1])
    expect(f, 'the Reject form is under the approvals, on every request that is still waiting', [i['resourceRefId'] for i in card(plain)['items']][-1], 'access-request-review-reject')
    return f


def check_decision_is_one_merge_patch():
    f = []
    plain, choice = review_of(ITEMS, 'ar-01'), review_of(PRIOR, 'ar-21')
    want = {'approve': ('Approved', None), 'new-trial': ('Approved', 'newTrial'), 'standard': ('Approved', 'standard')}
    for key, (decision, pick) in want.items():
        rv = choice if key in ('new-trial', 'standard') else plain
        wd, target = review_button(key, rv)
        a = wd['actions']['rest'][0]
        spec = {'decision': decision, **({'priorTrialChoice': pick} if pick else {})}
        expect(f, f'{key}: the target is a PATCH on THIS request, in the chart\'s namespace, built from the read (the PATCH has a name or it does not exist)',
               {k: target[k] for k in ('apiVersion', 'resource', 'name', 'namespace', 'verb')},
               {'apiVersion': 'identity.krateo.io/v1alpha1', 'resource': 'accessrequests', 'name': rv['name'], 'namespace': NS, 'verb': 'PATCH'})
        expect(f, f'{key}: the action writes to that ref, with merge-patch content type', (a['resourceRefId'], [h for h in a['headers'] if h.lower().startswith('content-type')]),
               (target['id'], ['Content-Type: application/merge-patch+json']))
        expect(f, f'{key}: the body is the spec and nothing else (decision{" and choice together" if pick else ""})', a['payload'], {'spec': spec})
        expect(f, f'{key}: no override, so the name is the ref\'s', 'payloadToOverride' in a, False)
        expect(f, f'{key}: no decided-by or decided-value annotation anywhere in what is sent (errorMessage names the policy, and only reads)',
               [m for m in ('access.krateo.io', 'decided-by', 'decided-value', 'annotations') if m in json.dumps({k: v for k, v in a.items() if k != 'errorMessage'})], [])
        expect(f, f'{key}: the button is the click that decides', (wd['clickActionId'], a['id']), ('decide', 'decide'))
    wd = lambda k, rv: review_button(k, rv)[0]
    expect(f, 'the approvals are not danger buttons', [(k, bool(wd(k, choice if k in ("new-trial", "standard") else plain).get('danger'))) for k in want],
           [('approve', False), ('new-trial', False), ('standard', False)])
    expect(f, 'the buttons say what they did on the page before', [(wd(k, plain)['label'], wd(k, plain)['labelKey']) for k in ('approve',)] + [(wd(k, choice)['label'], wd(k, choice)['labelKey']) for k in ('new-trial', 'standard')],
           [('Approve', 'app.access-requests.actions.approve'),
            ('New trial', 'app.access-requests.actions.new-trial'), ('Standard plan', 'app.access-requests.actions.standard-plan')])
    return f


def check_static_tooltips_are_catalog_messages():
    f = []
    out = out_of(ITEMS)
    rows = {by_key(r)['username']['stringValue']: by_key(r)['status'] for r in cells('access-requests-decided', out)}
    expect(f, 'the Conflict tooltip is a catalog message with the English beside it', (rows['admin2']['tooltip'], rows['admin2'].get('tooltipKey')),
           ('The username is already taken. The person has to ask again with another username.', 'app.access-requests.decided.conflict-tooltip'))
    expect(f, 'a tag with no static tooltip has no key', [u for u, t in rows.items() if 'tooltipKey' in t], ['admin2'])
    waiting = out_of([with_prior(req('ar-t1', 'dana', '2026-12-04T08:00:00Z', 'Approved', 'AwaitingPriorTrialChoice', 'admin', '2026-12-07T08:00:00Z'), expired='2026-12-01T10:00:00Z', ready_msg=READY_MSG)])
    st = by_key(cells('access-requests-waiting', waiting)[0]) if False else None
    expect(f, 'the controller\'s own message (data) is never keyed', waiting['waiting'][0]['phaseTooltipKey'], '')
    return f


def check_phase_words_are_catalog_messages():
    f = []
    out = out_of(ITEMS)
    rows = {by_key(r)['username']['stringValue']: by_key(r)['status'] for r in cells('access-requests-decided', out)}
    expect(f, 'each status word is a catalog message with the phase verbatim beside it (a person reading Italian sees the state in Italian)',
           {u: (t['stringValue'], t.get('stringValueKey')) for u, t in rows.items()},
           {'t.ng': ('Onboarded', 'app.access-requests.decided.phase-onboarded'), 'r.moreau': ('EmailQueued', 'app.access-requests.decided.phase-email-queued'),
            'u.created': ('UserCreated', 'app.access-requests.decided.phase-user-created'), 'admin2': ('Conflict', 'app.access-requests.decided.phase-conflict'),
            'spam-bot': ('Rejected', 'app.access-requests.decided.phase-rejected'), 'rej2': ('Rejected', 'app.access-requests.decided.phase-rejected'),
            'fresh': ('Approved', 'app.access-requests.decided.phase-approved')})
    return f


def check_conflict_retry_state():
    f = []
    def conflict(name, **c):
        r = req(name, name, '2026-12-01T00:00:00Z', 'Approved', 'Conflict', 'admin', '2026-12-02T00:00:00Z')
        if c:
            r['status']['conflict'] = c
        return r
    rows = {by_key(r)['requestName']['stringValue']: by_key(r)['retry'] for r in cells('access-requests-decided', out_of([
        conflict('ar-c0'), conflict('ar-c1', attempts=2, maxAttempts=5, nextAttemptAt='2026-12-03T00:00:00Z'),
        conflict('ar-c2', attempts=5, maxAttempts=5, exhaustedAt='2026-12-03T00:00:00Z'),
        req('ar-c3', 'ok', '2026-12-01T00:00:00Z', 'Approved', 'Onboarded', 'admin', '2026-12-02T00:00:00Z')]))}
    expect(f, 'a Conflict with no retry state (an older controller) shows nothing', (rows['ar-c0']['stringValue'], rows['ar-c0'].get('kind')), ('—', 'jsonSchemaType'))
    t = rows['ar-c1']
    expect(f, 'a Conflict being retried says which attempt, as a catalog message with its arguments', (t['kind'], t['stringValue'], t['stringValueKey'], t['stringValueParams'], t['color']),
           ('tag', 'Retrying, attempt 2 of 5', 'app.access-requests.decided.conflict-retrying', {'attempts': 2, 'max': 5}, 'orange'))
    x = rows['ar-c2']
    expect(f, 'one whose retries are exhausted says so, in red', (x['kind'], x['stringValue'], x['stringValueKey'], x['color']), ('tag', 'Retries exhausted', 'app.access-requests.decided.conflict-exhausted', 'red'))
    expect(f, 'only a Conflict shows a retry state', rows['ar-c3']['stringValue'], '—')
    return f


def check_reject_takes_an_optional_reason():
    f = []
    plain = review_of(ITEMS, 'ar-01')
    wd, target = review_button('reject', plain)
    a = wd['actions']['rest'][0]
    field = wd['schema']['properties']['reason']
    expect(f, 'one optional text field, at most 500 characters (identity-lifecycle#89), drawn as a text area, named by catalog keys',
           (list(wd['schema']['properties']), field['maxLength'], 'required' in wd['schema'], [t['name'] for t in wd['textareas']], field['titleKey'], field['descriptionKey']),
           (['reason'], 500, False, ['reason'], 'app.access-requests.review.reject-reason-title', 'app.access-requests.review.reject-reason-description'))
    expect(f, 'the submit is a danger button, so Reject is not drawn as the main action beside the approvals', (wd['buttonConfig']['primary'].get('danger'), wd['buttonConfig']['primary']['labelKey']), (True, 'app.access-requests.actions.reject'))
    expect(f, 'the field says who sees it and that nobody is emailed', 'not emailed' in field['description'], True)
    expect(f, 'the submit is the rest action, a PATCH on THIS request, merge-patch', (wd['submitActionId'], a['id'], target['verb'], target['name'], [h for h in a['headers'] if h.lower().startswith('content-type')]),
           ('reject', 'reject', 'PATCH', 'ar-01', ['Content-Type: application/merge-patch+json']))
    ov = a['payloadToOverride'][0]
    expect(f, 'the override writes the whole spec', ov['name'], 'spec')
    body = lambda reason: tbi.jq(ov['value'].strip()[2:-1], {'json': {} if reason is None else {'reason': reason}})
    expect(f, 'a reason rides in the same update as the decision', body('Spam: not a real company'), {'decision': 'Rejected', 'rejectReason': 'Spam: not a real company'})
    expect(f, 'no reason, an empty one or only spaces sends the decision alone', [body(None), body(''), body('   ')], [{'decision': 'Rejected'}] * 3)
    expect(f, 'surrounding spaces are cut', body('  too hasty  '), {'decision': 'Rejected', 'rejectReason': 'too hasty'})
    expect(f, 'no decided-by, annotation or reason is anywhere else in what is sent', [m for m in ('access.krateo.io', 'decided-by', 'annotations') if m in json.dumps({k: v for k, v in a.items() if k != 'errorMessage'})], [])
    # the Decided table shows it
    plain_rej = req('ar-80', 'nor', '2026-12-01T00:00:00Z', 'Rejected', 'Rejected', 'admin', '2026-12-02T00:00:00Z')
    bad = req('ar-81', 'why', '2026-12-01T00:00:00Z', 'Rejected', 'Rejected', 'admin', '2026-12-03T00:00:00Z'); bad['status']['rejectReason'] = 'Not a real company'
    long_ = req('ar-82', 'lng', '2026-12-01T00:00:00Z', 'Rejected', 'Rejected', 'admin', '2026-12-04T00:00:00Z'); long_['status']['rejectReason'] = 'y' * 700
    rows = {by_key(r)['requestName']['stringValue']: by_key(r) for r in cells('access-requests-decided', out_of([plain_rej, bad, long_]))}
    expect(f, 'a reason is a cell with its full text on hover; none is a quiet dash', [(rows[n]['reason']['stringValue'], rows[n]['reason'].get('tooltip'), rows[n]['reason'].get('color')) for n in ('ar-81', 'ar-80')],
           [('Not a real company', 'Not a real company', None), ('—', None, 'faint')])
    expect(f, 'a stored reason longer than the 500 the CRD allows is cut on the server', len(rows['ar-82']['reason']['stringValue']), 500)
    expect(f, 'the Reason column is in Decided', [c['title'] for c in CHART.get('Table', 'access-requests-decided')['spec']['widgetData']['columns'] if c['valueKey'] == 'reason'], ['Reason'])
    return f


def check_confirmations_name_the_person():
    f = []
    plain, choice = review_of(ITEMS, 'ar-01'), review_of(PRIOR, 'ar-21')
    ana = review_of([req('ar-50', 'dwhitfield', '2026-12-01T00:00:00Z', first='Dana', last='Whitfield', email='dana.whitfield@northwind.example')], 'ar-50')
    conf = lambda k, rv: review_button(k, rv)[0]['actions']['rest'][0]['confirmation']  # a Button's, or the Reject Form's
    c = conf('approve', ana)
    expect(f, 'Approve names the person and says what Krateo creates', (c['title'], c['message']),
           ('Approve Dana Whitfield?', 'Krateo creates the account dwhitfield and emails dana.whitfield@northwind.example a sign-in link. Your name is recorded as the decider.'))
    expect(f, 'its catalog messages carry the same arguments', (c['titleKey'], c['titleParams'], c['messageKey'], c['messageParams'], c['okLabelKey']),
           ('app.access-requests.review.approve-title', {'name': 'Dana Whitfield'}, 'app.access-requests.review.approve-message',
            {'username': 'dwhitfield', 'email': 'dana.whitfield@northwind.example'}, 'app.access-requests.actions.approve'))
    ana_choice = review_of([with_prior(req('ar-51', 'dwhitfield', '2026-12-01T00:00:00Z', first='Dana', last='Whitfield'), expired='2026-12-01T10:00:00Z')], 'ar-51')
    c = conf('new-trial', ana_choice)
    expect(f, 'New trial names the person and what happens to the old trial', (c['title'], c['message'], c['okLabel']),
           ('Approve Dana Whitfield with a new trial?', 'Krateo creates the account dwhitfield. The previous trial is cleared, so the next sign-in starts a new trial. Your name is recorded as the decider.',
            'Approve with a new trial'))
    c = conf('standard', ana_choice)
    expect(f, 'Standard plan names the person and the plan', (c['title'], c['message'], c['okLabel']),
           ('Approve Dana Whitfield on the standard plan?', 'Krateo creates the account dwhitfield and sets its tenant to the standard plan; the previous trial no longer blocks sign-in. Your name is recorded as the decider.',
            'Approve on the standard plan'))
    c = conf('reject', ana)
    expect(f, 'Reject names the person and says it is undone by Reopen', (c['title'], c['message']),
           ('Reject Dana Whitfield?', "No account is created. dana.whitfield@northwind.example can't ask again until a decider reopens the request from Decided. Your name is recorded as the decider."))
    expect(f, 'Reject\'s warning is in its catalog message as well', c['messageKey'], 'app.access-requests.review.reject-reopen-message')
    for k in REVIEW_ACTIONS:
        c = conf(k, choice if k in ('new-trial', 'standard') else plain)
        expect(f, f'{k}: title, message and button are catalog messages with the English beside', all(c.get(x) and c.get(x + 'Key') for x in ('title', 'message', 'okLabel')), True)
        a = button_action(k)
        expect(f, f'{k}: success words are a catalog message with the English beside', bool(a['successMessage'] and a['successMessageKey']), True)
    # a name with a placeholder-looking text is data, never a template
    odd = review_of([req('ar-52', 'x', '2026-12-01T00:00:00Z', first='${ .evil }', last='{name}')], 'ar-52')
    expect(f, 'a name that looks like a placeholder is shown as it is', conf('approve', odd)['title'], 'Approve ${ .evil } {name}?')
    return f


def check_words_are_the_mockups():
    f = []
    wd = CHART.get('Table', 'access-requests-waiting')['spec']['widgetData']
    expect(f, 'success messages', (button_action('approve')['successMessage'], button_action('reject')['successMessage']), ('Request approved', 'Request rejected'))
    expect(f, 'page header', {k: CHART.get('PageHeader', 'access-requests-page-header')['spec']['widgetData'][k] for k in ('title', 'subtitle')},
           {'title': 'Account requests',
            'subtitle': 'Approving creates the account and emails the person a sign-in link. The request then shows who decided.'})
    w, d = (CHART.get('Card', n)['spec']['widgetData'] for n in ('access-requests-waiting-card', 'access-requests-decided-card'))
    expect(f, 'card titles and hints', [(c['title'], c['headerLeft']) for c in (w, d)],
           [('Waiting for a decision', 'Oldest first.'),
            ('Decided', 'Newest decision first. The status follows the account through to its first sign-in.')])
    expect(f, 'column titles', ([c['title'] for c in wd['columns']], [c['title'] for c in CHART.get('Table', 'access-requests-decided')['spec']['widgetData']['columns']]),
           (['Name', 'Email', 'Company', 'Asked'],
            ['Username', 'Name', 'Email', 'From', 'Decision', 'Status', 'Previous trial', 'Retry', 'Reason', 'Decided by', 'Decided']))
    root = CHART.get('Flex', 'page-access-requests')
    ann = root['metadata']['annotations']
    expect(f, 'the sidebar entry, in Administration',
           {k: ann[k] for k in ('krateo.io/nav-group', 'krateo.io/nav-label', 'krateo.io/nav-path')},
           {'krateo.io/nav-group': 'Administration', 'krateo.io/nav-label': 'Account requests', 'krateo.io/nav-path': '/access-requests'})
    expect(f, 'the page order: header, search, Waiting, Decided', [i['resourceRefId'] for i in root['spec']['widgetData']['items']],
           ['access-requests-page-header', 'access-requests-search', 'access-requests-waiting-card', 'access-requests-decided-card'])
    flex = lambda q: [i['resourceRefId'] for i in tbi.resolved_widget(CHART, 'Flex', 'page-access-requests', {}, {'q': q} if q is not None else {}, 'page root')['spec']['widgetData']['items']]
    expect(f, 'the search chip stands under the search only while there is a search (blank is none)',
           (flex(None), flex('   '), flex('ana')),
           (['access-requests-page-header', 'access-requests-search', 'access-requests-waiting-card', 'access-requests-decided-card'], ['access-requests-page-header', 'access-requests-search', 'access-requests-waiting-card', 'access-requests-decided-card'],
            ['access-requests-page-header', 'access-requests-search', 'access-requests-search-chip', 'access-requests-waiting-card', 'access-requests-decided-card']))
    chip = tbi.resolved_widget(CHART, 'Button', 'access-requests-search-chip', {}, {'q': '  ana  ', 'status': 'rejected'}, 'search chip')['spec']['widgetData']
    expect(f, 'the chip says what is searched and removing it keeps the status but drops q',
           (chip['label'], chip['labelKey'], chip['labelParams'], chip['actions']['navigate'][0]['path']),
           ('Search: {q}', 'app.access-requests.toolbar.search-chip', {'q': 'ana'}, '/access-requests?status=rejected'))
    return f


# The two refusals, as the apiserver answers them (identity-lifecycle 0.6.4 on kind): the Kyverno policy's is a 400 with NO reason; the RBAC one
# is a 403 Forbidden whose message names the caller. Both bodies are verbatim captures.
KYVERNO_BODY = {'kind': 'Status', 'apiVersion': 'v1', 'metadata': {}, 'status': 'Failure', 'code': 400,
                'message': 'admission webhook "nvpol.validate.kyverno.svc-fail" denied the request: ' + PREFIX + ' ' + GUARD}
RBAC_BODY = json.loads(r'''{"kind":"Status","apiVersion":"v1","metadata":{},"status":"Failure","message":"accessrequests.identity.krateo.io \"refusal-probe\" is forbidden: User \"probe-nobody\" cannot get resource \"accessrequests\" in API group \"identity.krateo.io\" in the namespace \"krateo-access-requests\"","reason":"Forbidden","details":{"name":"refusal-probe","group":"identity.krateo.io","kind":"accessrequests"},"code":403}''')


def refusal_of(body):
    expr = button_action('reject')['errorMessage'].strip()
    return tbi.jq(expr[2:-1], {'response': body})


def refusal(message):
    expr = button_action('approve')['errorMessage'].strip()
    assert expr.startswith('${') and expr.endswith('}'), expr
    return tbi.jq(expr[2:-1], {'response': {'message': message}})


def check_refusal_is_the_guards_sentence():
    f = []
    wrapped = f'admission webhook "validate.kyverno.svc" denied the request: {PREFIX} {GUARD}'
    expect(f, 'the wrapper is cut', refusal(wrapped), GUARD)
    expect(f, 'the captured Kyverno refusal (400, no reason): exactly the guard\'s sentence', refusal_of(KYVERNO_BODY), GUARD)
    expect(f, 'the captured RBAC refusal (403 Forbidden): as it came, nothing stripped', refusal_of(RBAC_BODY), RBAC_BODY['message'])
    expect(f, 'a bare prefix at the start', refusal(f'{PREFIX} {GUARD}'), GUARD)
    # identity-lifecycle #82's CRD rules: the apiserver's own wrapper is cut and the CRD's sentence stays. (Built from the apiserver's
    # documented format <Kind>.<group> "<name>" is invalid: <field>: Invalid value: "<type>": <message>, not captured live.)
    for sentence in (CEL_NEEDS_DECISION, CEL_SET_ONCE):
        expect(f, 'a CRD rule refusal: the wrapper is cut, the sentence stays',
               refusal(f'AccessRequest.identity.krateo.io "ar-0123456789abcdef0123456789abcdef" is invalid: spec: Invalid value: "object": {sentence}'), sentence)
        expect(f, 'the same refusal, as a 422 Status body', refusal_of({'kind': 'Status', 'code': 422, 'reason': 'Invalid',
               'message': f'AccessRequest.identity.krateo.io "ar-x" is invalid: spec: Invalid value: "object": {sentence}'}), sentence)
    expect(f, 'a message that merely says "is invalid" is not cut', refusal('the form is invalid: fix it'), 'the form is invalid: fix it')
    expect(f, 'a message with no wrapper is shown as it came', refusal('the server is on fire'), 'the server is on fire')
    expect(f, 'another policy\'s failure is not cut', refusal('Policy other-policy failed: nope'), 'Policy other-policy failed: nope')
    expect(f, 'no message at all is empty, not an error', tbi.jq(button_action('approve')['errorMessage'].strip()[2:-1], {'response': {}}), '')
    # the prefix is ONE constant, in one place
    where = []
    for name in sorted(os.listdir(os.path.join(CHART_DIR, 'templates'))):
        text = open(os.path.join(CHART_DIR, 'templates', name), encoding='utf-8').read()
        n = len(re.findall(r'access-request-decided-by failed:', text))
        if n:
            where.append((name, n))
    expect(f, 'the Kyverno prefix is written in one file, once', where, [('_access-requests.tpl', 1)])
    both = {button_action(k)['errorMessage'] for k in REVIEW_ACTIONS}
    expect(f, 'every decision button uses the same refusal', len(both), 1)
    return f


# identity-lifecycle #82: a username whose trial expired (status.priorTrial.expiredAt) is approved WITH a choice (spec.priorTrialChoice).
# Without one the request is Approved but waits (phase AwaitingPriorTrialChoice, Ready=False/PriorTrialChoiceRequired): it is back in Waiting.
READY_MSG = 'the trial of "dana" expired on 2026-12-01T10:00:00Z; set spec.priorTrialChoice to newTrial or standard to create the user (nothing was created)'


def with_prior(item, expired=None, resolution=None, resolved_at=None, ready_msg=None):
    item = copy.deepcopy(item)
    if expired or resolution:
        item['status']['priorTrial'] = {k: v for k, v in (('expiredAt', expired), ('resolution', resolution), ('resolvedAt', resolved_at)) if v}
    if ready_msg:
        item['status']['conditions'] = [{'type': 'Ready', 'status': 'False', 'reason': 'PriorTrialChoiceRequired', 'message': ready_msg}]
    return item


PRIOR = [
    req('ar-20', 'plain', '2026-12-06T08:00:00Z'),
    with_prior(req('ar-21', 'bob', '2026-12-05T08:00:00Z'), expired='2026-12-01T10:00:00Z'),
    with_prior(req('ar-22', 'dana', '2026-12-04T08:00:00Z', 'Approved', 'AwaitingPriorTrialChoice', 'admin', '2026-12-07T08:00:00Z'), expired='2026-12-01T10:00:00Z', ready_msg=READY_MSG),
    with_prior(req('ar-23', 'erin', '2026-12-03T08:00:00Z', 'Approved', 'Onboarded', 'admin', '2026-12-06T08:00:00Z'), expired='2026-11-20T10:00:00Z', resolution='newTrial', resolved_at='2026-12-06T08:00:01Z'),
    with_prior(req('ar-24', 'frank', '2026-12-02T08:00:00Z', 'Approved', 'EmailQueued', 'admin', '2026-12-05T08:00:00Z'), expired='2026-11-21T10:00:00Z', resolution='standard', resolved_at='2026-12-05T08:00:01Z'),
]


def check_prior_trial_choice():
    f = []
    out = out_of(PRIOR)
    expect(f, 'waiting: Pending requests AND the Approved one awaiting its choice, oldest first', [r['name'] for r in out['waiting']], ['ar-22', 'ar-21', 'ar-20'])
    expect(f, 'decided holds neither of them', [r['name'] for r in out['decided']], ['ar-23', 'ar-24'])
    expect(f, 'the counts follow', (out['waitingCount'], out['decidedCount']), (3, 2))
    rows = {by_key(r)['requestName']['stringValue']: by_key(r) for r in cells('access-requests-waiting', out)}
    expect(f, 'the list shows the three the same way: the prior-trial state is in the panel, not in the table', sorted({tuple(sorted(r)) for r in rows.values()}),
           [('asked', 'company', 'email', 'person', 'requestName')])
    refs = CHART.get('Table', 'access-requests-waiting')['spec']['resourcesRefs']['items']
    expect(f, 'Review is on every row (no key hides it): an awaiting request is decided from the same panel', [a['actionId'] for a in CHART.get('Table', 'access-requests-waiting')['spec']['widgetData']['rowActions']], ['review'])
    actions = {k: button_action(k) for k in REVIEW_ACTIONS}
    for aid, choice in (('new-trial', 'newTrial'), ('standard', 'standard')):
        a = actions[aid]
        expect(f, f'{aid}: one merge patch of the decision AND the choice, together', a['payload'], {'spec': {'decision': 'Approved', 'priorTrialChoice': choice}})
        expect(f, f'{aid}: the refusal is the decision\'s', a['errorMessage'], actions['approve']['errorMessage'])
    expect(f, 'Reject on an awaiting request is the same write as everywhere: only the decision', actions['reject']['payload'], {'spec': {'decision': 'Rejected'}})
    # what was chosen, in Decided
    drows = {by_key(r)['username']['stringValue']: by_key(r) for r in cells('access-requests-decided', out)}
    expect(f, 'Decided shows what was chosen, as a catalog label with the English beside it',
           [(drows[n]['priorTrial']['kind'], drows[n]['priorTrial']['stringValue'], drows[n]['priorTrial'].get('stringValueKey')) for n in ('erin', 'frank')],
           [('tag', 'New trial', 'app.access-requests.prior-trial.resolution-new-trial'), ('tag', 'Standard plan', 'app.access-requests.prior-trial.resolution-standard')])
    plain_d = by_key(cells('access-requests-decided', out_of(ITEMS))[0])
    expect(f, 'a decided request with no prior trial has a dash', plain_d['priorTrial']['stringValue'], '—')
    # the whitelist stays: only these three new facts leave the server, and no personal field with them
    blob = json.dumps(out)
    expect(f, 'no personal field rides along', [m for m in LEAKS if m in blob], [])
    # THE STEP-UP PATH IS APPROVE'S. A decision is gated by the platform (the installer's gated-actions policy; identity-lifecycle >= 0.8.0 includes a
    # change of spec.priorTrialChoice): the frontend decides from the write's verb and path BEFORE it sends, and reopens the action when the cluster
    # answers 403 `krateo:step-up-required`. Neither reads the action's id or its payload, so a choice goes through it exactly as Approve does when
    # it is the same write to the same target: same verb, same headers, same refusal text.
    approve = actions['approve']
    same = ('headers', 'errorMessage', 'loading')
    for aid in ('new-trial', 'standard', 'reject'):
        expect(f, f'{aid}: the write is Approve\'s as far as the step-up path reads it (verb and path of the ref, headers, refusal, loading)',
               {k: actions[aid].get(k) for k in same}, {k: approve.get(k) for k in same})
        expect(f, f'{aid}: the only difference from Approve in what is sent is the payload (and its id-independent words)',
               sorted(k for k in set(actions[aid]) | set(approve) if actions[aid].get(k) != approve.get(k)),
               sorted(k for k in ('payload', 'successMessage', 'successMessageKey') + (('payloadToOverride', 'id') if aid == 'reject' else ()) if actions[aid].get(k) != approve.get(k)))
    for k in REVIEW_ACTIONS:
        tpl = CHART.get('Form' if k == 'reject' else 'Button', f'access-request-review-{k}')['spec']['resourcesRefsTemplate']
        expect(f, f'{k}: one ref, one verb and path shape, so the gate sees the same write', [(t['template']['verb'], t['template']['resource'], t['template']['apiVersion']) for t in tpl],
               [('PATCH', 'accessrequests', 'identity.krateo.io/v1alpha1')])
    # The cluster's step-up refusal, as the gated-actions policy words it (a 403 the frontend turns into the Verify dialog; shown as it came where it cannot).
    STEP_UP = ('The accessrequests "ar-21" is invalid: : ValidatingAdmissionPolicy \'krateo-gated-actions\' with binding \'krateo-gated-actions\' denied request: '
               'krateo:step-up-required acr=gold capability=identity-lifecycle.access-request.decide; Approving or rejecting an access request')
    body = {'kind': 'Status', 'apiVersion': 'v1', 'status': 'Failure', 'reason': 'Forbidden', 'code': 403, 'message': STEP_UP}

    def shown(aid):
        return tbi.jq(actions[aid]['errorMessage'].strip()[2:-1], {'response': body})
    expect(f, 'a step-up-required 403 on a choice is handled exactly like one on Approve (same text, nothing cut from it, the token intact for the frontend)',
           [shown(a) for a in ('new-trial', 'standard')], [shown('approve')] * 2)
    expect(f, 'the refusal keeps the step-up token whole (the CRD-rule wrapper cut does not touch it)', 'krateo:step-up-required acr=gold' in shown('new-trial'), True)
    # a request whose phase is AwaitingPriorTrialChoice with no Ready message still tags, with no tooltip (the Decided/Waiting RA row keeps it)
    bare = out_of([with_prior(req('ar-30', 'gus', '2026-12-01T00:00:00Z', 'Approved', 'AwaitingPriorTrialChoice', 'admin', '2026-12-02T00:00:00Z'), expired='2026-12-01T10:00:00Z')])
    expect(f, 'no Ready message, no tooltip text in the row', (bare['waiting'][0]['phaseTooltip'], bare['waiting'][0]['phase']), ('', 'AwaitingPriorTrialChoice'))
    return f


EXPECTED_KINDS = {
    'widgets.templates.krateo.io': ['alerts', 'buttons', 'cards', 'descriptions', 'flexes', 'forms', 'inputs', 'pageheaders', 'paragraphs', 'segmenteds', 'tables'],
    'templates.krateo.io': ['restactions'],
    'identity.krateo.io': ['accessrequests'],
}


def needed_kinds(docs=None):
    """{group: {plural}} the rendered page needs readable, derived from what the chart renders and refs, not written by hand."""
    needed = {}
    for d in (docs if docs is not None else CHART.docs):
        if d['apiVersion'].startswith('widgets.templates.krateo.io/'):
            plural = d['kind'].lower() + ('' if d['kind'].endswith('s') else 'es' if d['kind'].endswith('x') else 's')
            needed.setdefault('widgets.templates.krateo.io', set()).add(plural)
        elif d['kind'] == 'RESTAction':
            needed.setdefault('templates.krateo.io', set()).add('restactions')
        # a ref is written statically (resourcesRefs) or built from the read (resourcesRefsTemplate: the review panel's decisions)
        spec = d.get('spec') or {}
        for ref in ((spec.get('resourcesRefs') or {}).get('items') or []) + [t['template'] for t in spec.get('resourcesRefsTemplate') or []]:
            group = ref['apiVersion'].split('/')[0]
            needed.setdefault(group, set()).add(ref['resource'])
    return needed


def check_no_rbac_and_the_kinds_a_reader_needs():
    f = []
    kinds = sorted({d.get('kind') for d in CHART.docs})
    expect(f, 'the chart creates no RBAC and no Namespace', [k for k in kinds if k in ('Role', 'RoleBinding', 'ClusterRole', 'ClusterRoleBinding', 'Namespace', 'ServiceAccount')], [])
    needed = needed_kinds()
    expect(f, 'group/resource a reader needs (the list the PR states)', {g: sorted(v) for g, v in sorted(needed.items())}, dict(sorted(EXPECTED_KINDS.items())))
    expect(f, 'every object is in the one namespace', sorted({d['metadata']['namespace'] for d in CHART.docs}), [NS])
    return f


def check_ask_agentiko():
    f = []
    out = out_of(ITEMS)
    btn = tbi.resolved_widget(CHART, 'Button', 'access-requests-ask-agentiko', out, {}, 'ask agentiko')['spec']['widgetData']
    href = btn['actions']['navigate'][0]['path']
    expect(f, 'the link seeds this page with the two counts', href.startswith('/access-requests?ask='), True)
    from urllib.parse import unquote
    seed = unquote(href.split('ask=', 1)[1])
    expect(f, 'the seed', seed, 'Account requests: 3 waiting for a decision, 7 decided. Which should I look at first, and what does each status mean?')
    expect(f, 'the seed names no requester', [m for m in ('jdoe', 'example.com', 'Jordan') if m in seed], [])
    expect(f, 'label and intent', (btn['label'], btn['intent']), ('Ask Agentiko →', 'agentiko'))
    hdr = CHART.get('PageHeader', 'access-requests-page-header')['spec']['widgetData']['items']
    expect(f, 'it sits in the page header', [i['resourceRefId'] for i in hdr], ['access-requests-ask-agentiko'])
    return f


def check_cell_contract():
    f = []
    allowed = {'jsonSchemaType', 'icon', 'widget', 'tag', 'bar', 'conditions', 'span'}
    out = out_of(ITEMS)
    for name in ('access-requests-waiting', 'access-requests-decided'):
        for row in cells(name, out):
            for c in row:
                if c['kind'] not in allowed or 'valueKey' not in c or (c['kind'] == 'jsonSchemaType' and c.get('type') != 'string'):
                    f.append(f'{name}: a cell outside the contract: {c}')
    return f


# THE DRIFT GUARD. identity-lifecycle's `identity-lifecycle-deciders` Role is what lets a decider read this page, and this chart grants nothing, so the two
# can drift apart in either direction: a kind the page uses that the Role lacks is a page that 403s, and a kind the Role grants that the page
# does not use is a read nobody reviewed. This renders identity-lifecycle at IDENTITY_LIFECYCLE_FLOOR and compares its Role with the (group, resource)
# pairs derived from THIS chart's render. Widgets: exactly get, list, watch. restactions: exactly get. accessrequests: at least get, list, watch, patch
# (identity-lifecycle owns that rule). The version is read from the constant; `--identity-lifecycle-version` overrides it for a local run. When the
# version cannot be pulled (not tagged yet) the guard is SKIPPED, loudly, and is not counted as a pass.
# identity-lifecycle 0.10.0 grants the deciders Role read on inputs and segmenteds for the People search and the Decided filter, which arrive with AR-3 (portal#939).
# Until that PR merges this page does not use them: a known, named over-grant, tolerated here and removed (the set emptied) by AR-3. A tolerated kind the Role stops granting is itself refused.
TOLERATED_OVER_GRANTS = set()  # AR-3 uses inputs and segmenteds: nothing is over-granted any more
IDENTITY_LIFECYCLE_FLOOR = '0.11.0'
IL_VALUES = """accessRequest:
  enabled: true
  keycloak: {url: "https://kc.example.com", realm: krateo, issuer: "https://kc.example.com/realms/krateo", clientId: il, clientSecretRef: {name: kc, key: secret}}
  hubspot: {enabled: true, portalId: "1", formGuid: g, processingConsentText: x, tokenSecretRef: {name: hs-token, key: token}}
  authn: {usernameCheckCRDVerified: true}
  confirmation: {linkBaseUrl: "https://cmp.example.com/request-access/confirm"}
  smtp: {mailbox: noreply@example.com, tenantId: tenant, clientId: app}
  intake:
    enabled: true
    publicBaseUrl: https://cmp.example.com
    trustedProxies: [10.0.0.0/8]
    hubspotWebhook: {enabled: true, secretName: hs, secretKey: k}
"""
SKIP = 'skip'


def render_deciders_role(version, il_values=None):
    """The `identity-lifecycle-deciders` Role at `version`, or SKIP when that version cannot be pulled."""
    import subprocess
    import tempfile
    import yaml
    with tempfile.TemporaryDirectory() as tmp:
        pulled = subprocess.run(['helm', 'pull', 'oci://ghcr.io/krateo-platformops/charts/identity-lifecycle', '--version', version, '--untar', '-d', tmp],
                                capture_output=True, text=True, check=False)
        if pulled.returncode != 0:
            return SKIP, pulled.stderr.strip().splitlines()[-1] if pulled.stderr.strip() else 'helm pull failed'
        values = os.path.join(tmp, 'values.yaml')
        open(values, 'w').write(il_values or IL_VALUES)
        proc = subprocess.run(['helm', 'template', 'identity-lifecycle', os.path.join(tmp, 'identity-lifecycle'), '--namespace', 'krateo-system', '-f', values],
                              capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template identity-lifecycle {version} failed: {proc.stderr.strip()[:300]}')
        for d in yaml.safe_load_all(proc.stdout):
            if isinstance(d, dict) and d.get('kind') == 'Role' and d['metadata']['name'] == 'identity-lifecycle-deciders' \
                    and d['metadata'].get('namespace') == NS:
                return d, None
        raise LookupError(f'identity-lifecycle {version} renders no Role identity-lifecycle-deciders in {NS}')


def role_pairs(role):
    """{(group, resource): set(verbs)} a Role's rules grant. A wildcard is kept as '*' so it can never equal a named kind."""
    pairs = {}
    for rule in role.get('rules') or []:
        for g in rule.get('apiGroups') or []:
            for r in rule.get('resources') or []:
                pairs.setdefault((g, r), set()).update(rule.get('verbs') or [])
    return pairs


def drift(role, needed, tolerated=()):
    """What is wrong between a deciders Role and the kinds the page needs (strings; empty = they agree). The guard is strict: it passes no `tolerated` today. The parameter exists for a
    known over-grant that must be named with its reason where it is declared (as 0.7.1-0.8.0's tabs/inputs were); one the Role no longer makes is itself a problem (stale entry)."""
    want = {(g, r) for g, rs in needed.items() for r in rs}
    have = role_pairs(role)
    problems = []
    tolerated = set(tolerated) - want  # a kind the page uses is never an "over-grant"
    for pair in sorted(tolerated - set(have)):
        problems.append(f'{pair[0]}/{pair[1]} is tolerated as an over-grant, but the Role no longer grants it: remove it from the tolerated list')
    have_checked = {k: v for k, v in have.items() if k not in tolerated}
    have = have_checked
    for pair in sorted(want - set(have)):
        problems.append(f'the Role does not grant {pair[0]}/{pair[1]}, which the page uses')
    for pair in sorted(set(have) - want):
        problems.append(f'the Role grants {pair[0]}/{pair[1]}, which the page does not use')
    for (g, r), verbs in sorted(have.items()):
        if (g, r) not in want:
            continue
        if g == 'widgets.templates.krateo.io' and verbs != {'get', 'list', 'watch'}:
            problems.append(f'{g}/{r}: verbs {sorted(verbs)}, want exactly [get, list, watch]')
        elif g == 'templates.krateo.io' and verbs != {'get'}:
            problems.append(f'{g}/{r}: verbs {sorted(verbs)}, want exactly [get]')
        elif g == 'identity.krateo.io' and r == 'accessrequests' and not {'get', 'list', 'watch', 'patch', 'delete'} <= verbs:
            problems.append(f'{g}/{r}: verbs {sorted(verbs)}, want at least [delete, get, list, patch, watch] (Reopen deletes a rejected request: identity-lifecycle#90)')
        elif g == 'identity.krateo.io' and not {'get', 'list', 'watch', 'patch'} <= verbs:
            problems.append(f'{g}/{r}: verbs {sorted(verbs)}, want at least [get, list, patch, watch]')
    return problems


def check_deciders_role_matches_the_page():
    """Returns (problems, skipped_reason)."""
    role, why = render_deciders_role(IL_VERSION)
    if role == SKIP:
        return [], f'identity-lifecycle {IL_VERSION} cannot be pulled yet ({why}); the guard did NOT run'
    return drift(role, needed_kinds(), TOLERATED_OVER_GRANTS), None


def check_drift_guard_has_teeth():
    """The comparison itself: it passes on a Role that matches, and fails on a Role short of a kind, over a kind, or loose on a verb."""
    f = []
    # The tolerance of a known over-grant: a tolerated kind is let through, one that is not named still fails, and a tolerated kind the Role stopped granting is refused.
    base = {'rules': [{'apiGroups': ['identity.krateo.io'], 'resources': ['accessrequests'], 'verbs': ['get', 'list', 'watch', 'patch', 'delete']},
                      {'apiGroups': ['widgets.templates.krateo.io'], 'resources': ['flexes', 'tabs'], 'verbs': ['get', 'list', 'watch']},
                      {'apiGroups': ['templates.krateo.io'], 'resources': ['restactions'], 'verbs': ['get']}]}
    need = {'widgets.templates.krateo.io': ['flexes'], 'templates.krateo.io': ['restactions'], 'identity.krateo.io': ['accessrequests']}
    tol = {('widgets.templates.krateo.io', 'tabs')}
    expect(f, 'a tolerated over-grant passes', drift(base, need, tol), [])
    expect(f, 'the same grant, not tolerated, is flagged', drift(base, need), ['the Role grants widgets.templates.krateo.io/tabs, which the page does not use'])
    expect(f, 'an over-grant that is not the tolerated one still fails', drift(base, need, {('widgets.templates.krateo.io', 'inputs')}),
           ['widgets.templates.krateo.io/inputs is tolerated as an over-grant, but the Role no longer grants it: remove it from the tolerated list',
            'the Role grants widgets.templates.krateo.io/tabs, which the page does not use'])
    gated = {'rules': [base['rules'][0], {**base['rules'][1], 'resources': ['flexes']}, base['rules'][2]]}
    expect(f, 'a tolerated grant the Role no longer makes is refused (the entry is stale)', drift(gated, need, tol),
           ['widgets.templates.krateo.io/tabs is tolerated as an over-grant, but the Role no longer grants it: remove it from the tolerated list'])
    expect(f, 'a kind the page uses is never tolerated away', drift(base, {**need, 'widgets.templates.krateo.io': ['flexes', 'tabs']}, tol), [])
    needed = needed_kinds()
    good = {'rules': [
        {'apiGroups': ['widgets.templates.krateo.io'], 'resources': sorted(needed['widgets.templates.krateo.io']), 'verbs': ['get', 'list', 'watch']},
        {'apiGroups': ['templates.krateo.io'], 'resources': ['restactions'], 'verbs': ['get']},
        {'apiGroups': ['identity.krateo.io'], 'resources': ['accessrequests'], 'verbs': ['get', 'list', 'watch', 'patch', 'update', 'delete']}]}
    expect(f, 'a matching Role has no drift', drift(good, needed), [])
    short = copy.deepcopy(good)
    short['rules'][0]['resources'].remove('tables')
    expect(f, 'a Role missing a widget kind', drift(short, needed), ['the Role does not grant widgets.templates.krateo.io/tables, which the page uses'])
    over = copy.deepcopy(good)
    over['rules'][0]['resources'].append('markdowns')
    expect(f, 'a Role granting a kind the page does not use', drift(over, needed), ['the Role grants widgets.templates.krateo.io/markdowns, which the page does not use'])
    star = copy.deepcopy(good)
    star['rules'][0]['resources'] = ['*']
    expect(f, 'a wildcard is not the list', len(drift(star, needed)), len(needed['widgets.templates.krateo.io']) + 1)
    loose = copy.deepcopy(good)
    loose['rules'][1]['verbs'] = ['get', 'list']
    expect(f, 'restactions with list', drift(loose, needed), ['templates.krateo.io/restactions: verbs [\'get\', \'list\'], want exactly [get]'])
    return f



# ---------------------------------------------------------------------------------------------------------------------------------------
# THE AGENT CLIENTS TAB (agentClients.enabled). Rendered a second time, with the flag on, as CHART_ON.
# ---------------------------------------------------------------------------------------------------------------------------------------
CHART_ON = None
ARA = 'agent-client-requests'
APREFIX = 'Policy identity-lifecycle-agent-client-request-decided-by failed:'
GOLDEN = os.path.join(HERE, 'fixtures', 'access-requests-page.people-only.yaml')
COND_MARKER, ANN_MARKER = 'cond-marker-9d3f', 'ann-marker-77ab'
CB = 'http://127.0.0.1:{}/oauth/callback'
CBM = 'http://127.0.0.1:{}/oauth/mcp/callback'

U = {'a': 'bd81e2a0-602d-463d-bf04-7e7088064555', 'b': '4f0c9a17-2b6e-4c1d-9e55-0a1f3c8d7b42', 'c': 'c2d4e6f8-1a3b-4c5d-8e7f-9a0b1c2d3e4f',
     'd': '9a3e55c0-7d21-4f8a-b6c3-11e0d2f4a988', 'e': 'e17b0d44-5c90-4a3b-8f12-6d7e9c0b1a23', 'f': '0c6d2f81-3a4b-4e5f-9d6c-7b8a9e0f1d2c',
     'g': 'bd81ffff-0000-4000-8000-000000000001', 'h': '11111111-2222-4333-8444-555555555555', 'i': '22222222-2222-4333-8444-555555555555',
     'j': '33333333-2222-4333-8444-555555555555'}


def acr(key, registered, decision='Pending', phase='Pending', name='OpenClaw MCP', redirects=None, default=('mcp',), optional=('offline_access',),
        decided_by=None, decided_at=None, cleanup=False, no_decision=False, no_phase=False, ready=None, revoked_by=None, revoked_at=None):
    cid = U[key]
    spec = {'clientId': cid, 'registeredAt': registered, 'decision': decision}
    if no_decision:
        del spec['decision']
    status = {'clientName': name, 'redirectUris': redirects if redirects is not None else [CB.format(53682)],
              'defaultClientScopes': list(default), 'optionalClientScopes': list(optional), 'cleanupCandidate': cleanup,
              'conditions': [{'type': 'Synced', 'status': 'False', 'message': COND_MARKER}]}
    if ready:
        status['conditions'].append({'type': 'Ready', 'status': 'False', 'reason': ready[0], 'message': ready[1]})
    if not no_phase:
        status['phase'] = phase
    if decided_by:
        status['decidedBy'] = decided_by
    if decided_at:
        status['decidedAt'] = decided_at
    if revoked_by:
        status['revokedBy'] = revoked_by
    if revoked_at:
        status['revokedAt'] = revoked_at
    return {'apiVersion': 'identity.krateo.io/v1alpha1', 'kind': 'AgentClientRequest',
            'metadata': {'name': f'acr-{cid}', 'namespace': NS, 'creationTimestamp': registered,
                         'annotations': {'access.krateo.io/decided-by': ANN_MARKER}},
            'spec': spec, 'status': status}


# Deliberately NOT in order. Waiting: a (2 Dec), b (5 Dec), g (4 Dec, shares the prefix bd81 with a); Observing: h, i (no phase yet); Decided: the rest.
ACR_ITEMS = [
    acr('b', '2026-12-05T17:51:12Z', redirects=[CBM.format(41207)], default=('mcp',), optional=('offline_access', 'mcp')),
    acr('c', '2026-12-05T09:00:00Z', 'Approved', 'Pending', decided_by='admin', decided_at='2026-12-05T17:55:00Z', ready=('Enabling', 'waiting for Keycloak')),
    acr('a', '2026-12-03T14:08:51Z', cleanup=True),
    acr('d', '2026-12-01T09:00:00Z', 'Approved', 'Enabled', decided_by='admin', decided_at='2026-12-05T16:02:00Z'),
    acr('h', '2026-12-05T17:59:00Z', phase='Observing'),
    acr('e', '2026-11-20T09:00:00Z', 'Rejected', 'Rejected', name='totally-legit-admin-tool', decided_by='admin', decided_at='2026-12-02T09:40:00Z', cleanup=True),
    acr('g', '2026-12-04T10:00:00Z'),
    acr('f', '2026-11-10T09:00:00Z', 'Approved', 'ClientGone', decided_by='admin', decided_at='2026-11-28T11:15:00Z'),
    acr('i', '2026-12-05T18:00:00Z', no_phase=True),
]


def a_out(items, extras=None, may=None):
    stages = {'requests': {'items': items}}
    if may is not None:
        stages['mayDecide'] = may
    return tbi.resolve(CHART_ON, ARA, stages, extras or {})


def a_cells(table, out, extras=None):
    ra_out = {'waiting': [], 'decided': []}
    ra_out.update(out)
    doc = tbi.resolved_widget(CHART_ON, 'Table', table, ra_out, extras or {}, table)
    return doc['spec']['widgetData']['dataSource']


def a_ids(rows):
    return [r['clientId'][:4] for r in rows]


def check_flag_off_is_the_page_as_before():
    f = []
    want = open(GOLDEN, encoding='utf-8').read()
    for label, sets in (('the default values', ()), ('agentClients.enabled=false', ('agentClients.enabled=false',)), ('agentClients absent', ('agentClients=null',))):
        got = render_text(CHART_DIR, sets)
        if got != want:
            import difflib
            diff = ''.join(list(difflib.unified_diff(want.splitlines(True), got.splitlines(True), 'before', 'now'))[:12])
            f.append(f'with {label} the page is NOT byte for byte the People page it was (regenerate the golden only for a deliberate People change):\n{diff}')
    on = {d['metadata']['name'] for d in CHART_ON.docs}
    off = {d['metadata']['name'] for d in CHART.docs}
    expect(f, 'the flag adds the tab\'s objects and removes none', sorted(off - on), [])
    expect(f, 'the objects the flag adds', sorted(on - off),
           sorted(['access-requests-tabs', 'access-requests-tab-people', 'access-requests-counts', 'access-requests-tab-agent-clients', ARA, 'agent-clients-waiting',
                   'agent-clients-decided', 'agent-clients-waiting-card', 'agent-clients-decided-card', 'agent-clients-decided-filter', 'agent-clients-none-waiting', 'agent-clients-none-decided',
                   'agent-clients-observing']))
    expect(f, 'with the flag off there is no object of the tab',
           sorted(n for n in off if 'agent-client' in n or n in ('access-requests-tabs', 'access-requests-tab-people', 'access-requests-counts')), [])
    return f


def check_flag_on_page_has_two_tabs():
    f = []
    root = CHART_ON.get('Flex', 'page-access-requests')
    expect(f, 'the page root holds the header, the one search and the tabs', [i['resourceRefId'] for i in root['spec']['widgetData']['items']],
           ['access-requests-page-header', 'access-requests-search', 'access-requests-tabs'])
    expect(f, 'the root names what it holds', root['spec']['widgetData']['allowedResources'], ['paragraphs', 'pageheaders', 'inputs', 'buttons', 'tabs'])
    # A tab shows its count only when something waits: "People", not "People (0)".
    for counts, want in (({'peopleWaiting': 0, 'clientsWaiting': 0}, ('app.access-requests.tabs.people', 'app.access-requests.tabs.agent-clients')),
                         ({'peopleWaiting': 3, 'clientsWaiting': 2}, ('app.access-requests.tabs.people-count', 'app.access-requests.tabs.agent-clients-count'))):
        shown = tbi.resolved_widget(CHART_ON, 'Tabs', 'access-requests-tabs', counts, {}, 'tabs')['spec']['widgetData']['items']
        expect(f, f'tab labels with {counts}', tuple(i['labelKey'] for i in shown), want)
    tabs = CHART_ON.get('Tabs', 'access-requests-tabs')['spec']['widgetData']
    expect(f, 'the two tabs, People first, with no count in the label (the label is the tab\'s address key)',
           [(i['label'], i['resourceRefId']) for i in tabs['items']],
           [('People', 'access-requests-tab-people'), ('Agent clients', 'access-requests-tab-agent-clients')])
    expect(f, 'People holds today\'s two cards',
           [i['resourceRefId'] for i in CHART_ON.get('Flex', 'access-requests-tab-people')['spec']['widgetData']['items']],
           ['access-requests-waiting-card', 'access-requests-decided-card'])
    expect(f, 'Agent clients: Waiting and Decided (the one search is above the tabs)',
           [i['resourceRefId'] for i in CHART_ON.get('Flex', 'access-requests-tab-agent-clients')['spec']['widgetData']['items']],
           ['agent-clients-waiting-card', 'agent-clients-decided-card'])
    # People is unchanged: the same RESTAction, the same columns, the same actions
    for kind, name in (('Table', 'access-requests-waiting'), ('Table', 'access-requests-decided')):
        a, b = copy.deepcopy(CHART.get(kind, name)['spec']), copy.deepcopy(CHART_ON.get(kind, name)['spec'])
        a.pop('keyExtras', None)
        b.pop('keyExtras', None)
        expect(f, f'{name}: the People table is the same with the flag on (but for the search extra it declares)', b, a)
    # Every widget reachable from the root declares the search extra: snowplow declines to cache one that receives an extra it does not declare (F6)
    ann = root['metadata']['annotations']
    expect(f, 'the root names the URL param its search writes', ann.get('krateo.io/filter-keys'), 'q,status')
    by_name = {d['metadata']['name']: d for d in CHART_ON.docs if d['apiVersion'].startswith('widgets.templates.krateo.io/')}
    seen, todo = set(), ['page-access-requests']
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        d = by_name[name]
        if 'q' not in (d['spec'].get('keyExtras') or []):
            f.append(f'{d["kind"]} {name} is reachable from the page and does not declare the search extra q')
        for ref in (d['spec'].get('resourcesRefs') or {}).get('items') or []:
            if ref['apiVersion'].startswith('widgets.templates.krateo.io/'):
                todo.append(ref['name'])
    expect(f, 'the walk reached every widget of the page', sorted(seen), sorted(by_name))
    return f


def check_agent_waiting_decided_observing():
    f = []
    out = a_out(ACR_ITEMS)
    expect(f, 'waiting: decision Pending AND phase Pending, oldest registration first (Observing and decided ones are not here)',
           [r['clientId'][:4] for r in out['waiting']], ['bd81', 'bd81', '4f0c'])
    expect(f, 'waiting order is by registration time: a (3 Dec) before g (4 Dec) before b (5 Dec)', [r['clientId'] for r in out['waiting']], [U['a'], U['g'], U['b']])
    expect(f, 'decided: everything that is neither waiting nor observing, newest decision first', [r['clientId'] for r in out['decided']], [U['c'], U['d'], U['e'], U['f']])
    expect(f, 'counts', (out['waitingCount'], out['decidedCount'], out['observingCount']), (3, 4, 2))
    expect(f, 'a request still Observing (and one with no phase yet) is counted, never listed',
           [r['clientId'] for r in out['waiting'] + out['decided'] if r['clientId'] in (U['h'], U['i'])], [])
    expect(f, 'the line under the table says how many',
           out['observingText'], '2 more registrations are still being read from Keycloak. They appear here when their details are in, usually within seconds.')
    one = a_out([ACR_ITEMS[4]])
    expect(f, 'one', one['observingText'], '1 more registration is still being read from Keycloak. It appears here when its details are in, usually within seconds.')
    none = a_out([ACR_ITEMS[0]])
    expect(f, 'zero omits the line', (none['observingCount'], none['observingText']), (0, ''))
    card = tbi.resolved_widget(CHART_ON, 'Card', 'agent-clients-waiting-card', out, {}, 'agents waiting card')['spec']['widgetData']
    expect(f, 'with some Observing, the card holds the table and then the line', ([i['resourceRefId'] for i in card['items']], card['titleParams']['count']),
           (['agent-clients-waiting', 'agent-clients-observing'], 3))
    card0 = tbi.resolved_widget(CHART_ON, 'Card', 'agent-clients-waiting-card', none, {}, 'agents waiting card, none observing')['spec']['widgetData']
    expect(f, 'with none Observing the card has no line', [i['resourceRefId'] for i in card0['items']], ['agent-clients-waiting'])
    para = tbi.resolved_widget(CHART_ON, 'Paragraph', 'agent-clients-observing', out, {}, 'observing line')['spec']['widgetData']['text']
    expect(f, 'the line\'s fixed text is the English fallback; the words and the count come by catalogue key', para, 'Some registrations are still being read from Keycloak.')
    # the request with no spec.decision is Pending, as the Kyverno policy reads it
    nodec = a_out([acr('b', '2026-12-05T17:51:12Z', no_decision=True)])
    expect(f, 'a request with no spec.decision is waiting', [r['clientId'][:4] for r in nodec['waiting']], ['4f0c'])
    # a decided request with no decidedAt sorts by registration
    undated = a_out([acr('d', '2026-12-01T09:00:00Z', 'Approved', 'Enabled'), acr('e', '2026-12-02T09:00:00Z', 'Rejected', 'Rejected')])
    expect(f, 'no decidedAt: sorted by registration, newest first', [r['clientId'][:4] for r in undated['decided']], ['e17b', '9a3e'])
    # the status filter of Decided, as on People: the counts are of what the search leaves, the rows of what the status leaves
    every = a_out(ACR_ITEMS)
    expect(f, 'decided status counts', every['statusCounts'], {'all': 4, 'approved': 3, 'rejected': 1, 'attention': 1})
    expect(f, 'each status keeps its own clients, newest decision first', {st: a_ids(a_out(ACR_ITEMS, {'status': st})['decided']) for st in ('approved', 'rejected', 'attention')},
           {'approved': [U['c'][:4], U['d'][:4], U['f'][:4]], 'rejected': [U['e'][:4]], 'attention': [U['f'][:4]]})
    expect(f, 'a status nobody has: no row, the line says so, the counts stay so the filter can be changed back',
           (a_out(ACR_ITEMS[:1] + [ACR_ITEMS[3]], {'status': 'rejected'})['decidedCount'], a_out(ACR_ITEMS[:1] + [ACR_ITEMS[3]], {'status': 'rejected'})['decidedEmptyText'], a_out(ACR_ITEMS[:1] + [ACR_ITEMS[3]], {'status': 'rejected'})['statusCounts']['all']),
           (0, 'No decided client has this status.', 1))
    expect(f, 'an unknown status is All', a_out(ACR_ITEMS, {'status': 'bogus'})['decidedCount'], 4)
    card = lambda o: [i['resourceRefId'] for i in tbi.resolved_widget(CHART_ON, 'Card', 'agent-clients-decided-card', o, {}, 'agents decided card')['spec']['widgetData']['items']]
    expect(f, 'the card shows the filter with the table, the filter with the line when the status leaves none, the line alone when nothing is decided',
           (card(every), card(a_out(ACR_ITEMS[:1] + [ACR_ITEMS[3]], {'status': 'rejected'})), card(a_out([]))),
           (['agent-clients-decided-filter', 'agent-clients-decided'], ['agent-clients-decided-filter', 'agent-clients-none-decided'], ['agent-clients-none-decided']))
    # empty
    empty = a_out([])
    expect(f, 'empty is two empty lists, zeros and the plain sentences',
           {k: v for k, v in empty.items() if k != 'observingText'},
           {'waiting': [], 'decided': [], 'waitingCount': 0, 'decidedCount': 0, 'observingCount': 0, 'decideDenied': False, 'searchQuery': '',
            'statusFilter': 'all', 'statusCounts': {'all': 0, 'approved': 0, 'rejected': 0, 'attention': 0},
            'waitingEmptyText': 'Nothing is waiting for a decision.', 'decidedEmptyText': 'No agent client has been decided yet.'})
    ecard = tbi.resolved_widget(CHART_ON, 'Card', 'agent-clients-waiting-card', empty, {}, 'agents waiting card, empty')['spec']['widgetData']
    expect(f, 'an empty Waiting card says so', [i['resourceRefId'] for i in ecard['items']], ['agent-clients-none-waiting'])
    dcard = tbi.resolved_widget(CHART_ON, 'Card', 'agent-clients-decided-card', empty, {}, 'agents decided card, empty')['spec']['widgetData']
    expect(f, 'an empty Decided card says so', [i['resourceRefId'] for i in dcard['items']], ['agent-clients-none-decided'])
    # prewarm
    expect(f, 'a prewarm with no step output is empty, not a jq error', tbi.resolve(CHART_ON, ARA, {}, {})['waitingCount'], 0)
    return f


def check_agent_every_request_is_in_exactly_one_place():
    f = []
    items, n = [], 0
    for decision in ('Pending', 'Approved', 'Rejected'):
        for phase in ('Observing', 'Pending', 'Enabled', 'Rejected', 'ClientGone', 'Odd', None):
            for ready in (None, ('Enabling', 'm')):
                n += 1
                cid = '%08x-0000-4000-8000-000000000000' % n
                it = acr('a', '2026-12-0%dT09:00:00Z' % (n % 9 + 1), decision, phase or 'Pending', no_phase=phase is None, ready=ready)
                it['spec']['clientId'] = cid
                it['metadata']['name'] = 'acr-' + cid
                items.append((cid, decision, phase, it))
    out = a_out([i[3] for i in items])
    waiting, decided = {r['clientId'] for r in out['waiting']}, {r['clientId'] for r in out['decided']}
    observing = 0
    for cid, decision, phase, _ in items:
        places = []
        if cid in waiting:
            places.append('waiting')
        if cid in decided:
            places.append('decided')
        is_obs = phase in (None, 'Observing')
        if is_obs:
            observing += 1
        want = ['waiting'] if decision == 'Pending' and phase == 'Pending' else [] if is_obs else ['decided']
        expect(f, f'{decision}/{phase}: in exactly one place (waiting, the Observing count, or decided)', places, want)
    expect(f, 'the Observing count is the Observing ones, and the three places add up to every request',
           (out['observingCount'], out['waitingCount'] + out['decidedCount'] + out['observingCount'], len(items)), (observing, len(items), len(items)))
    expect(f, 'no request is listed twice', len(out['waiting']) + len(out['decided']), len(waiting | decided))
    dec = {by_key(r)['clientId']['stringValue']: by_key(r) for r in a_cells('agent-clients-decided', out)}
    gone = next(c for c, d, p, _ in items if d == 'Pending' and p == 'ClientGone')
    expect(f, 'an undecided request whose client is gone: Decision a dash, status Client deleted', (dec[gone]['decision']['stringValue'], dec[gone]['status']['stringValue']), ('—', 'Client deleted'))
    return f


def check_agent_decided_copies_the_client_id():
    """The Decided agent clients carry one row action, Copy client ID, which copies the row's own client ID (as the waiting table's does). A decision is
    final, so there is no other action here."""
    f = []
    wd = CHART_ON.get('Table', 'agent-clients-decided')['spec']['widgetData']
    expect(f, 'two row actions: Copy client ID, then Revoke, by key', [(a['actionId'], a['labelKey']) for a in wd['rowActions']], [('copyClientId', 'app.access-requests.clients.copy-client-id'), ('revoke', 'app.access-requests.clients.revoke')])
    expect(f, 'it copies the row\'s client ID', [(a['id'], a['type'], a['text']) for a in wd['actions']['copy']], [('copyClientId', 'copy', '${clientId}')])
    waiting = CHART_ON.get('Table', 'agent-clients-waiting')['spec']['widgetData']
    expect(f, 'the same word and key as the waiting table\'s', [a['labelKey'] for a in waiting['rowActions'] if a['actionId'] == 'copyClientId'], ['app.access-requests.clients.copy-client-id'])
    return f


def check_agent_decided_shows_a_short_client_id():
    """THE DECIDED TABLE SHOWS A SHORT CLIENT ID, as drawn ("91ce02aa-…-77d1": the first eight characters and the last four), with the whole ID on hover; the whole ID is what the
    Copy client ID action copies and what the export carries (an export-only column), and the waiting table keeps the whole ID. The three computed English lines under the tables
    are catalogue messages (the English stays as the fallback)."""
    f = []
    out = a_out(ACR_ITEMS)
    rows = {by_key(r)['clientId']['stringValue']: by_key(r) for r in a_cells('agent-clients-decided', out)}
    d = rows[U['d']]
    expect(f, 'the shown cell is the first eight characters, an ellipsis and the last four', d['clientShort']['stringValue'], U['d'][:8] + '-…-' + U['d'][-4:])
    expect(f, 'the whole ID is on hover and in the row', (d['clientShort'].get('tooltip'), d['clientId']['stringValue']), (U['d'], U['d']))
    wd = CHART_ON.get('Table', 'agent-clients-decided')['spec']['widgetData']
    cols = {c['valueKey']: c for c in wd['columns'] if c['valueKey'] in ('clientShort', 'clientId')}
    expect(f, 'the short ID is drawn and left out of the export; the whole ID is exported and not drawn', (cols['clientShort'].get('notExported'), cols['clientShort'].get('exportOnly'), cols['clientId'].get('exportOnly'), cols['clientId'].get('notExported')), (True, None, True, None))
    comp = tbi.resolved_widget(CHART_ON, 'Table', 'agent-clients-decided', {'waiting': [], 'decided': []}, {}, 'decided short id width')['spec']['widgetData']['columns']
    expect(f, 'the short ID keeps a floor wide enough for the whole short form (the column ended it in an ellipsis at 1240), as drawn and as computed', (cols['clientShort'].get('minWidth'), [c.get('minWidth') for c in comp if c['valueKey'] == 'clientShort']), (150, [150]))
    expect(f, 'both carry the one heading, by key', (cols['clientShort']['titleKey'], cols['clientId']['titleKey']), ('app.access-requests.clients.column-client-id',) * 2)
    expect(f, 'the copy action copies the whole ID', [a['text'] for a in wd['actions']['copy']], ['${clientId}'])
    wcol = [c for c in CHART_ON.get('Table', 'agent-clients-waiting')['spec']['widgetData']['columns'] if c['valueKey'] == 'clientId'][0]
    expect(f, 'the whole client ID of the waiting table wraps inside its cell at any width (people compare it character by character), and is never cut with an ellipsis', (wcol.get('wrap'), wcol.get('minWidth'), wcol.get('sizeToContent')), (True, 200, None))
    waiting = {by_key(r)['clientId']['stringValue']: by_key(r) for r in a_cells('agent-clients-waiting', out)}
    expect(f, 'the waiting table keeps the whole ID, and has no short one', ('clientShort' in next(iter(waiting.values())), next(iter(waiting.values()))['clientId']['stringValue'] in waiting), (False, True))
    ids = {'a': 'bd81e2a0-602d-463d-bf04-7e7088064555'}
    tiny = acr('a', '2026-12-05T09:00:00Z', 'Approved', 'Enabled', decided_by='admin', decided_at='2026-12-05T10:00:00Z')
    tiny['spec']['clientId'] = 'abcd-1234'
    expect(f, 'an ID too short to cut is shown whole', by_key(a_cells('agent-clients-decided', a_out([tiny]))[0])['clientShort']['stringValue'], 'abcd-1234')
    # the three computed lines carry a catalogue key and their values; the text is the fallback
    para = lambda name, o: tbi.resolved_widget(CHART_ON, 'Paragraph', name, o, {}, name)['spec']['widgetData']
    expect(f, 'the fixed English text stays as the fallback beside each key', [para(n, two)['text'] for n in ('agent-clients-none-waiting', 'agent-clients-none-decided', 'agent-clients-observing')] if (two := a_out(ACR_ITEMS)) else [],
           ['Nothing is waiting for a decision.', 'No agent client has been decided yet.', 'Some registrations are still being read from Keycloak.'])
    two = a_out(ACR_ITEMS)
    expect(f, 'the observing line: key and count', (para('agent-clients-observing', two).get('textKey'), para('agent-clients-observing', two).get('textParams')),
           ('app.access-requests.clients.observing', {'count': two['observingCount']}))
    expect(f, 'the waiting empty line: key, with and without a search', [(para('agent-clients-none-waiting', o).get('textKey'), para('agent-clients-none-waiting', o).get('textParams')) for o in (a_out([]), a_out([], {'q': 'bd81'}))],
           [('app.access-requests.clients.waiting-empty', {'hasQuery': 'false', 'q': ''}), ('app.access-requests.clients.waiting-empty', {'hasQuery': 'true', 'q': 'bd81'})])
    expect(f, 'the decided empty line: key, filtered, searched, or nothing decided yet', [(para('agent-clients-none-decided', o).get('textKey'), para('agent-clients-none-decided', o).get('textParams')) for o in (a_out([]), a_out([], {'q': 'bd81'}), a_out([], {'status': 'rejected'}))],
           [('app.access-requests.clients.decided-empty', {'filtered': 'false', 'hasQuery': 'false', 'q': ''}), ('app.access-requests.clients.decided-empty', {'filtered': 'false', 'hasQuery': 'true', 'q': 'bd81'}),
            ('app.access-requests.clients.decided-empty', {'filtered': 'true', 'hasQuery': 'false', 'q': ''})])
    return f


def check_agent_status_mapping():
    f = []
    out = a_out(ACR_ITEMS)
    rows = {by_key(r)['clientId']['stringValue'][:4]: by_key(r) for r in a_cells('agent-clients-decided', out)}
    want = {'c2d4': ('Approved', 'Enabling…', 'blue'), '9a3e': ('Approved', 'Enabled', 'green'), 'e17b': ('Rejected', 'Rejected', 'gray'),
            '0c6d': ('Approved', 'Client deleted', 'orange')}
    for cid, (decision, label, color) in want.items():
        r = rows[cid]
        expect(f, f'{cid}: decision, then the status tag in its colour', (r['decision']['stringValue'], r['status']['kind'], r['status']['stringValue'], r['status']['color']),
               (decision, 'tag', label, color))
    expect(f, 'each status word is a catalog message with the English beside it', {k: rows[k]['status'].get('stringValueKey') for k in want},
           {'c2d4': 'app.access-requests.clients.status-enabling', '9a3e': 'app.access-requests.clients.status-enabled', 'e17b': 'app.access-requests.clients.status-rejected',
            '0c6d': 'app.access-requests.clients.status-client-deleted'})
    expect(f, 'a deleted client explains itself on hover', rows['0c6d']['status'].get('tooltip'), 'The client was deleted in Keycloak after the decision.')
    expect(f, 'Enabling… carries the Ready message', rows['c2d4']['status'].get('tooltip'), 'waiting for Keycloak')
    expect(f, 'Enabled and Rejected have no tooltip', [k for k in ('9a3e', 'e17b') if 'tooltip' in rows[k]['status']], [])
    # every case: (decision, phase, Ready condition) -> (label, colour, hover text)
    M = 'Keycloak answered 403: the realm admin token cannot manage clients'
    cases = [
        ('Approved', 'Pending', ('Enabling', 'waiting for Keycloak'), 'Enabling…', 'blue', 'waiting for Keycloak'),
        ('Approved', 'Pending', None, 'Enabling…', 'blue', 'Keycloak has not recorded the change yet.'),
        ('Approved', 'Pending', ('EnablementFailed', M), 'Enablement failed', 'red', M),
        ('Approved', 'Pending', ('DecisionNotAttributed', 'no decider is recorded'), 'Not applied', 'red', 'no decider is recorded'),
        ('Approved', 'Pending', ('DecisionStampStale', 'the stamp is stale'), 'Not applied', 'red', 'the stamp is stale'),
        ('Approved', 'Pending', ('DecisionByServiceAccount', 'a service account decided'), 'Not applied', 'red', 'a service account decided'),
        ('Approved', 'Pending', ('SomethingNew', 'an unknown reason'), 'Not applied', 'red', 'an unknown reason'),
        ('Rejected', 'Pending', ('DecisionNotAttributed', 'no decider is recorded'), 'Not applied', 'red', 'no decider is recorded'),
        ('Approved', 'Enabled', None, 'Enabled', 'green', ''),
        ('Approved', 'Enabled', ('EnablementFailed', M), 'Enabled', 'green', ''),
        ('Rejected', 'Rejected', None, 'Rejected', 'gray', ''),
        ('Approved', 'ClientGone', None, 'Client deleted', 'orange', 'The client was deleted in Keycloak after the decision.'),
        ('Rejected', 'ClientGone', None, 'Client deleted', 'orange', 'The client was deleted in Keycloak after the decision.'),
        ('Pending', 'ClientGone', None, 'Client deleted', 'orange', 'The client was deleted in Keycloak after the decision.'),
        ('Pending', 'Enabled', None, 'Enabled', 'green', ''),
        ('Pending', 'Rejected', None, 'Rejected', 'gray', ''),
        ('Pending', 'Odd', ('Stuck', 'a message'), 'Odd', 'gray', 'a message'),
    ]
    for decision, phase, ready, label, color, tip in cases:
        got = a_out([acr('d', '2026-12-01T09:00:00Z', decision, phase, decided_at='2026-12-02T00:00:00Z', ready=ready)])['decided'][0]
        expect(f, f'{decision}/{phase}/{ready and ready[0]}: label, colour, hover text', (got['status'], got['statusColor'], got['statusTooltip']), (label, color, tip))
    # the message is the one condition text that leaves: only the Ready one, never another condition's, never the whole condition
    failed = a_out([acr('d', '2026-12-01T09:00:00Z', 'Approved', 'Pending', decided_at='2026-12-02T00:00:00Z', ready=('EnablementFailed', M))])
    blob = json.dumps(failed)
    expect(f, 'the Ready message is on the wire; the other conditions and the reason are not', (M in blob, COND_MARKER in blob, 'EnablementFailed' in blob, 'conditions' in blob), (True, False, False, False))
    row = by_key(a_cells('agent-clients-decided', failed)[0])
    expect(f, 'the cell shows the tag with the message as hover', (row['status']['stringValue'], row['status']['color'], row['status'].get('tooltip')), ('Enablement failed', 'red', M))
    long = a_out([acr('d', '2026-12-01T09:00:00Z', 'Approved', 'Pending', decided_at='2026-12-02T00:00:00Z', ready=('EnablementFailed', 'm' * 900))])['decided'][0]['statusTooltip']
    expect(f, 'a long message is cut to 500 characters', len(long), 500)
    expect(f, 'a row of Decided: its cells and its order',
           {k: v['stringValue'] for k, v in rows['c2d4'].items()},
           {'clientShort': U['c'][:8] + '-…-' + U['c'][-4:], 'clientId': U['c'], 'name': 'OpenClaw MCP', 'decision': 'Approved', 'status': 'Enabling…', 'decidedBy': 'admin',
            'decided': '2026-12-05T17:55:00Z', 'revokedBy': '', 'revoked': '', 'note': '', 'requestName': f'acr-{U["c"]}', 'revocable': 'false', 'cannotDecide': 'false'})
    expect(f, 'the decision time is a moment', rows['c2d4']['decided'].get('format'), 'moment')
    expect(f, 'Never enabled is a tag on a Decided row too', {k: (r['note']['kind'], r['note']['stringValue']) for k, r in rows.items() if r['note']['kind'] == 'tag'},
           {'e17b': ('tag', 'Never enabled')})
    wd = CHART_ON.get('Table', 'agent-clients-decided')['spec']['widgetData']
    expect(f, 'the row actions are a menu on Decided: two buttons took the width the date needed, and "Decided" (when) was hidden behind them at 1240', wd['rowActionsDisplay'], 'menu')
    expect(f, 'the row actions of Decided: Copy client ID on every row, then Revoke, a danger button drawn outlined (type default, like Reject: filled is for the confirmation), shown only where the revocable cell says so and greyed with its reason where the caller may not decide',
           (wd['rowActionsDisplay'] and 'menu', wd['rowActions']),
           ('menu', [{'actionId': 'copyClientId', 'label': 'Copy client ID', 'labelKey': 'app.access-requests.clients.copy-client-id', 'type': 'default'},
                        {'actionId': 'revoke', 'label': 'Revoke', 'labelKey': 'app.access-requests.clients.revoke', 'danger': True, 'type': 'default', 'visibleWhenKey': 'revocable',
                         'disabledWhenKey': 'cannotDecide', 'disabledReason': 'You need permission to decide agent clients to revoke one. Ask an admin for access.',
                         'disabledReasonKey': 'app.access-requests.clients.revoke-denied'}]))
    expect(f, 'the writes on Decided: the copy and the one Revoke', ([a['id'] for a in (wd.get('actions') or {}).get('copy', [])], [a['id'] for a in (wd.get('actions') or {}).get('rest', [])]), (['copyClientId'], ['revoke']))
    expect(f, 'the Decided columns, in the mockup order: the revoke pair after the approval pair, before Note', [c['title'] for c in wd['columns']],
           ['Client ID', 'Client ID', 'Name (as sent)', 'Decision', 'Status', 'Decided', 'Decided by', 'Revoked by', 'Revoked', 'Note'])
    expect(f, 'the client ID column is NOT sized to its content: a whole ID took the room the dates, states and headings need; Copy client ID gives the whole ID', [c.get('sizeToContent') for c in wd['columns'] if c['valueKey'] == 'clientId'], [None])
    expect(f, 'on a phone every column but the client ID leaves the table and sits under it, in the column order (stackBelow 640): the ID is the only text column left',
           {c['valueKey']: c.get('stackBelow') for c in wd['columns']}, {'clientShort': None, 'clientId': None, 'name': 640, 'decision': 640, 'status': 640, 'decidedBy': 640, 'decided': 640, 'revokedBy': 640, 'revoked': 640, 'note': 640})
    def computed_cols(decided):
        ra_out = {'waiting': [], 'decided': decided}
        doc = tbi.resolved_widget(CHART_ON, 'Table', 'agent-clients-decided', ra_out, {}, 'decided columns')
        return [c['valueKey'] for c in doc['spec']['widgetData']['columns']]
    comp = tbi.resolved_widget(CHART_ON, 'Table', 'agent-clients-decided', {'waiting': [], 'decided': []}, {}, 'decided columns sizing')['spec']['widgetData']['columns']
    expect(f, 'the computed column list (what is drawn) does not size the client ID to its content either', [c.get('sizeToContent') for c in comp if c['valueKey'] == 'clientId'], [None])
    full = ['clientShort', 'clientId', 'name', 'decision', 'status', 'decided', 'decidedBy', 'revokedBy', 'revoked', 'note']
    short = [k for k in full if k not in ('revokedBy', 'revoked')]
    one_revoked = a_out([acr('e', '2026-11-20T09:00:00Z', 'Revoked', 'Revoked', decided_by='admin', decided_at='2026-11-28T11:20:00Z', revoked_by='ops', revoked_at='2026-12-03T14:05:00Z')])['decided']
    none_revoked = a_out([acr('a', '2026-11-20T09:00:00Z', 'Approved', 'Enabled', decided_by='admin', decided_at='2026-11-28T11:20:00Z')])['decided']
    expect(f, 'Revoked by and Revoked: hidden when no row is revoked (zero), shown when one is, shown when the list is not a list (unreadable)',
           (computed_cols(none_revoked), computed_cols(one_revoked), computed_cols(None), computed_cols({})), (short, full, full, full))
    rev_row = by_key(a_cells('agent-clients-decided', a_out([acr('e', '2026-11-20T09:00:00Z', 'Revoked', 'Revoked', decided_by='admin', decided_at='2026-11-28T11:20:00Z', revoked_by='ops', revoked_at='2026-12-03T14:05:00Z')]))[0])
    expect(f, 'a Revoked decision is a catalogue message like Approved and Rejected, never the English word on its own',
           (rev_row['decision']['stringValue'], rev_row['decision'].get('stringValueKey')), ('Revoked', 'app.access-requests.clients.decision-revoked'))
    expect(f, 'the request name and the revocable and cannotDecide flags ride in cells with no column', [c['valueKey'] for c in wd['columns'] if c['valueKey'] in ('requestName', 'revocable', 'cannotDecide')], [])
    return f


def check_agent_waiting_cells():
    f = []
    out = a_out(ACR_ITEMS)
    rows = a_cells('agent-clients-waiting', out)
    expect(f, 'the waiting table lists the same rows in the same order', [by_key(r)['clientId']['stringValue'] for r in rows], [U['a'], U['g'], U['b']])
    first = by_key(rows[0])
    expect(f, 'columns of a row', {k: v['stringValue'] for k, v in first.items()},
           {'clientId': U['a'], 'name': 'OpenClaw MCP', 'callback': '127.0.0.1:53682', 'scopes': 'mcp, offline_access', 'registered': '2026-12-03T14:08:51Z',
            'note': 'Never enabled', 'requestName': f'acr-{U["a"]}'})
    expect(f, 'Registered is a time formatted ago (the full date to the second is its hover)', first['registered'].get('format'), 'ago')
    expect(f, 'the name carries its full text as the tooltip', first['name'].get('tooltip'), 'OpenClaw MCP')
    expect(f, 'Never enabled is a gray tag with its explanation', (first['note']['kind'], first['note']['color'], bool(first['note'].get('tooltip'))), ('tag', 'gray', True))
    second = by_key(rows[2])
    expect(f, 'the /oauth/mcp/callback form gives its port, and a scope in both lists is listed once', (second['callback']['stringValue'], second['scopes']['stringValue']),
           ('127.0.0.1:41207', 'mcp, offline_access'))
    expect(f, 'no tag where the request is not a cleanup candidate', (second['note']['kind'], second['note']['stringValue']), ('jsonSchemaType', ''))
    cols = [c['valueKey'] for c in CHART_ON.get('Table', 'agent-clients-waiting')['spec']['widgetData']['columns']]
    expect(f, 'the columns: the Note, which says Never enabled, comes before the Callback so it stays in view beside the buttons at 1240', cols, ['clientId', 'name', 'note', 'callback', 'scopes', 'registered'])
    expect(f, 'the request name is a cell with no column', 'requestName' in cols, False)
    # callback: the realm accepts only the loopback form; anything else shows nothing of it
    odd = a_out([acr('a', '2026-12-03T14:08:51Z', redirects=['https://evil.example/cb', 'http://127.0.0.1:9/oauth/callback', 'http://127.0.0.1:7/oauth/mcp/callback', 'http://127.0.0.1:9/oauth/callback', 'http://127.0.0.1:x/oauth/callback', 5])])
    expect(f, 'only loopback callbacks give a port: sorted, once each', odd['waiting'][0]['callback'], '127.0.0.1:7, 127.0.0.1:9')
    bare = a_out([acr('a', '2026-12-03T14:08:51Z', redirects=[], default=(), optional=())])['waiting'][0]
    expect(f, 'no callback and no scopes', (bare['callback'], bare['scopes']), ('', ''))
    cb = by_key(a_cells('agent-clients-waiting', {'waiting': [bare]})[0])
    expect(f, 'an empty one is a dash', (cb['callback']['stringValue'], cb['scopes']['stringValue']), ('—', '—'))
    # the name: the client's own free text, cut to 200, a string, never markup
    long_name = 'x' * 250
    n = a_out([acr('a', '2026-12-03T14:08:51Z', name=long_name)])['waiting'][0]['name']
    expect(f, 'a name is cut to 200 characters', len(n), 200)
    multi = ('é' * 150 + '日本語' * 40 + '😀' * 30)
    mn = a_out([acr('a', '2026-12-03T14:08:51Z', name=multi)])['waiting'][0]['name']
    expect(f, 'the cut counts characters, not bytes: multi-byte text is cut at 200 characters', (mn, len(mn)), (multi[:200], 200))
    mm = a_out([acr('d', '2026-12-01T09:00:00Z', 'Approved', 'Pending', decided_at='2026-12-02T00:00:00Z', ready=('EnablementFailed', multi * 3))])['decided'][0]['statusTooltip']
    expect(f, 'the Ready message is cut at 500 characters the same way', (mm, len(mm)), ((multi * 3)[:500], 500))
    html = '<img src=x onerror=alert(1)>'
    h = by_key(a_cells('agent-clients-waiting', a_out([acr('a', '2026-12-03T14:08:51Z', name=html)]))[0])
    expect(f, 'markup is carried as text: a plain string cell, the same text as its tooltip', (h['name']['kind'], h['name']['type'], h['name']['stringValue'], h['name']['tooltip']),
           ('jsonSchemaType', 'string', html, html))
    nn = a_out([{**acr('a', '2026-12-03T14:08:51Z'), 'status': {'phase': 'Pending', 'clientName': {'a': 1}}}])['waiting'][0]['name']
    expect(f, 'a name that is not a string is empty', nn, '')
    return f


def check_agent_search_is_a_server_side_prefix():
    f = []
    for q in ('bd81e2a0', 'BD81E2A0', '  Bd81E2a0 ', 'bd81e2a0-602d-463d-bf04-7e7088064555'):
        out = a_out(ACR_ITEMS, {'q': q})
        expect(f, f'q={q!r}: the one client, in Waiting', [r['clientId'] for r in out['waiting']], [U['a']])
        expect(f, f'q={q!r}: none decided', (out['decidedCount'], [r['clientId'] for r in out['decided']]), (0, []))
        expect(f, f'q={q!r}: the count follows the search', out['observingCount'], 0)
    upper = acr('a', '2026-12-03T14:08:51Z')
    upper['spec']['clientId'] = U['a'].upper()
    expect(f, 'a client ID that is not lowercase is still found by a lowercase query', [r['clientId'] for r in a_out([upper], {'q': 'bd81e2a0'})['waiting']], [U['a'].upper()])
    both = a_out(ACR_ITEMS, {'q': 'bd81'})
    expect(f, 'a shorter prefix matches every client that starts with it, oldest first', [r['clientId'] for r in both['waiting']], [U['a'], U['g']])
    hit = a_out(ACR_ITEMS, {'q': '9A3E'})
    expect(f, 'the search applies to Decided as well', ([r['clientId'] for r in hit['waiting']], [r['clientId'] for r in hit['decided']]), ([], [U['d']]))
    obs = a_out(ACR_ITEMS, {'q': '2222'})
    expect(f, 'and to the count of registrations still being read', (obs['observingCount'], obs['waitingCount'], obs['decidedCount']), (1, 0, 0))
    expect(f, 'a match in the middle of the ID is not a match', a_out(ACR_ITEMS, {'q': '602d'})['waitingCount'], 0)
    expect(f, 'a match on the name is not a match (the name proves nothing)', a_out(ACR_ITEMS, {'q': 'openclaw'})['waitingCount'], 0)
    expect(f, 'an empty or blank query is no search', (a_out(ACR_ITEMS, {'q': ''})['waitingCount'], a_out(ACR_ITEMS, {'q': '   '})['waitingCount'], a_out(ACR_ITEMS, {'q': 5})['waitingCount']), (3, 3, 3))
    none = a_out(ACR_ITEMS, {'q': 'ffffffff'})
    expect(f, 'no match: the sentences name the search', (none['waitingEmptyText'], none['decidedEmptyText'], none['searchQuery']),
           ('No waiting client starts with ffffffff.', 'No decided client starts with ffffffff.', 'ffffffff'))
    # the metacharacters of a regular expression or a jq string are literal
    expect(f, 'regex characters are literal', (a_out(ACR_ITEMS, {'q': '.*'})['waitingCount'], a_out(ACR_ITEMS, {'q': '"'})['waitingCount']), (0, 0))
    para = tbi.resolved_widget(CHART_ON, 'Paragraph', 'agent-clients-none-decided', none, {'q': 'ffffffff'}, 'none decided under a search')['spec']['widgetData']
    expect(f, 'the Decided line names the search by catalogue key and parameters (the RESTAction keeps the English sentence)', (para['textKey'], para['textParams']),
           ('app.access-requests.clients.decided-empty', {'filtered': 'false', 'hasQuery': 'true', 'q': 'ffffffff'}))
    s = CHART_ON.get('Input', 'access-requests-search')['spec']
    expect(f, 'the search box writes ?q= and declares it', (s['widgetData']['name'], s['widgetData']['queryParam'], s['keyExtras']), ('q', 'q', ['q', 'status']))
    expect(f, 'the search is a server-side extra: the RESTAction reads .q and no widget filters', 'startswith($q)' in CHART_ON.get('RESTAction', ARA)['spec']['filter'], True)
    return f


def check_agent_whitelist():
    f = []
    out = a_out(ACR_ITEMS)
    blob = json.dumps(out)
    expect(f, 'no condition and no annotation leaves the server', [m for m in (COND_MARKER, ANN_MARKER, 'conditions', 'annotations', 'access.krateo.io') if m in blob], [])
    expect(f, 'every row has exactly the whitelisted keys', sorted({tuple(sorted(r)) for r in out['waiting'] + out['decided']}),
           [tuple(sorted(['requestName', 'clientId', 'name', 'callback', 'scopes', 'registeredAt', 'decision', 'phase', 'status', 'statusColor', 'statusKey', 'statusTooltip', 'statusTooltipKey',
                          'neverEnabled', 'decidedBy', 'decidedAt', 'revokedBy', 'revokedAt', 'revocable']))])
    shown = json.dumps(a_cells('agent-clients-waiting', out)) + json.dumps(a_cells('agent-clients-decided', out))
    expect(f, 'no cell carries one either', [m for m in (COND_MARKER, ANN_MARKER) if m in shown], [])
    # a field the RESTAction does not name does not appear, even when it is in the object
    odd = acr('a', '2026-12-03T14:08:51Z')
    odd['spec']['secretNote'] = 'spec-extra-marker'
    odd['status']['keycloakInternalId'] = 'status-extra-marker'
    odd['status']['clientSecret'] = 'client-secret-marker'
    got = json.dumps(a_out([odd]))
    expect(f, 'a spec or status field that is not in a column is not on the wire', [m for m in ('spec-extra-marker', 'status-extra-marker', 'client-secret-marker') if m in got], [])
    return f


def a_refusal(body):
    action = {a['id']: a for a in CHART_ON.get('Table', 'agent-clients-waiting')['spec']['widgetData']['actions']['rest']}['reject']
    return tbi.jq(action['errorMessage'].strip()[2:-1], {'response': body})


AGUARD = 'the request is not ready to decide yet: its client details are still being read'
AFINAL = 'the request is decided already: a decision is final'
AKYVERNO = {'kind': 'Status', 'apiVersion': 'v1', 'metadata': {}, 'status': 'Failure', 'code': 400,
            'message': 'admission webhook "nvpol.validate.kyverno.svc-fail" denied the request: ' + APREFIX + ' ' + AGUARD}


def check_agent_refusal_is_the_guards_sentence():
    f = []
    expect(f, 'the not-ready sentence, the prefix cut', a_refusal(AKYVERNO), AGUARD)
    expect(f, 'the decided-already sentence', a_refusal({'message': f'{APREFIX} {AFINAL}'}), AFINAL)
    expect(f, 'the RBAC refusal is shown as it came', a_refusal(RBAC_BODY), RBAC_BODY['message'])
    expect(f, 'the People policy\'s prefix is not this tab\'s: not cut', a_refusal({'message': f'{PREFIX} {GUARD}'}), f'{PREFIX} {GUARD}')
    expect(f, 'no message is empty', a_refusal({}), '')
    expect(f, 'a message with no wrapper is shown as it came', a_refusal({'message': 'the server is on fire'}), 'the server is on fire')
    where = []
    for name in sorted(os.listdir(os.path.join(CHART_DIR, 'templates'))):
        text = open(os.path.join(CHART_DIR, 'templates', name), encoding='utf-8').read()
        n = len(re.findall(r'agent-client-request-decided-by failed:', text))
        if n:
            where.append((name, n))
    expect(f, 'the policy suffix of this tab is written in one file (the test and the capture of the one helper)', where, [('_access-requests.tpl', 3)])   # the comment and the two matches in the filter
    both = {a['errorMessage'] for t in ('agent-clients-waiting', 'agent-clients-decided') for a in CHART_ON.get('Table', t)['spec']['widgetData']['actions']['rest']}
    expect(f, 'Approve, Reject and Revoke use the same refusal', len(both), 1)
    cause = {'response': {'message': 'is invalid', 'details': {'causes': [{'message': 'Invalid value: "Revoked": only an Approved request can be revoked'}]}}}
    expr = next(iter(both)).strip()[2:-1]
    expect(f, 'a CRD rule (422) shows its sentence without the apiserver lead', tbi.jq(expr, cause), 'only an Approved request can be revoked')
    expect(f, 'CONTROL: a cause with no message falls back to the plain message', tbi.jq(expr, {'response': {'message': 'plain', 'details': {'causes': [{'reason': 'x'}]}}}), 'plain')
    for w, pol in (('validate.kyverno.svc', 'identity-lifecycle-'), ('x', 'my-release-'), ('y', '')):
        expect(f, f'any release prefix and webhook name are cut ({pol or "none"})',
               tbi.jq(expr, {'response': {'message': f'admission webhook "{w}" denied the request: Policy {pol}agent-client-request-decided-by failed: {AGUARD}'}}), AGUARD)
    return f


def check_agent_decision_is_one_merge_patch():
    f = []
    table = CHART_ON.get('Table', 'agent-clients-waiting')
    wd, refs = table['spec']['widgetData'], table['spec']['resourcesRefs']['items']
    expect(f, 'buttons: Copy client ID, Approve, Reject the danger one', (wd['rowActionsDisplay'], [(a['actionId'], a['label'], a.get('danger', False)) for a in wd['rowActions']]),
           ('buttons', [('copyClientId', 'Copy client ID', False), ('approve', 'Approve', False), ('reject', 'Reject', True)]))
    expect(f, 'Copy client ID copies the row\'s full client ID and sends nothing', wd['actions']['copy'], [{'id': 'copyClientId', 'type': 'copy', 'text': '${clientId}'}])
    expect(f, 'one static target: PATCH on a sentinel that is never a request',
           [{k: r[k] for k in ('id', 'apiVersion', 'resource', 'name', 'namespace', 'verb')} for r in refs],
           [{'id': 'decide-agent-client-request', 'apiVersion': 'identity.krateo.io/v1alpha1', 'resource': 'agentclientrequests', 'name': 'select-an-agent-client',
             'namespace': NS, 'verb': 'PATCH'}])
    expect(f, 'the sentinel is not a name a request takes (acr-<uuid>)', bool(re.match(r'^acr-[0-9a-f-]{36}$', refs[0]['name'])), False)
    actions = {a['id']: a for a in wd['actions']['rest']}
    expect(f, 'two rest actions, the ones the row actions name', sorted(actions), ['approve', 'reject'])
    out = a_out(ACR_ITEMS)
    row = by_key(a_cells('agent-clients-waiting', out)[0])
    values = {k: c['stringValue'] for k, c in row.items()}
    expect(f, 'the row\'s request name is acr-<clientId>', values['requestName'], f'acr-{U["a"]}')
    for aid, decision in (('approve', 'Approved'), ('reject', 'Rejected')):
        a = actions[aid]
        expect(f, f'{aid}: the target ref', a['resourceRefId'], 'decide-agent-client-request')
        expect(f, f'{aid}: merge-patch content type', [h for h in a['headers'] if h.lower().startswith('content-type')], ['Content-Type: application/merge-patch+json'])
        expect(f, f'{aid}: the action payload is only spec.decision', a['payload'], {'spec': {'decision': decision}})
        expect(f, f'{aid}: the body the frontend sends', wire_body(a, refs[0].get('payload'), values),
               {'metadata': {'name': values['requestName'], 'namespace': NS}, 'spec': {'decision': decision}})
        expect(f, f'{aid}: no annotation or stamp in what is sent', [m for m in ('access.krateo.io', 'decided-by', 'decided-value', 'annotations') if m in json.dumps({k: v for k, v in a.items() if k != 'errorMessage'})], [])
    expect(f, 'confirmations, with the okLabel of the row button',
           {k: actions[k]['confirmation'] for k in actions},
           {'approve': {'title': 'Enable client ${clientId}?', 'titleKey': 'app.access-requests.clients.approve-named-title', 'titleParams': {'clientId': '${clientId}'},
                        'okLabel': 'Approve', 'okLabelKey': 'app.access-requests.actions.approve',
                        'message': 'Keycloak enables client ${clientId}. The agent can then sign in as whoever logs in with it, with the scopes it registered (${scopes}); no scopes are added. A decision is final.',
                        'messageKey': 'app.access-requests.clients.approve-named-message', 'messageParams': {'clientId': '${clientId}', 'scopes': '${scopes}'}},
            'reject': {'title': 'Reject client ${clientId}?', 'titleKey': 'app.access-requests.clients.reject-named-title', 'titleParams': {'clientId': '${clientId}'},
                       'okLabel': 'Reject', 'okLabelKey': 'app.access-requests.actions.reject',
                       'message': 'Client ${clientId} stays disabled in Keycloak; it is not deleted. A decision is final.',
                       'messageKey': 'app.access-requests.clients.reject-named-message', 'messageParams': {'clientId': '${clientId}'}}})
    # the placeholders are filled by the frontend from the clicked row's cells: each one must be a cell the table sends
    names = {c['valueKey'] for c in wd['columns']} | {'requestName'}
    expect(f, 'every ${field} a confirmation names is a cell of the row', sorted({m for a in actions.values() for m in re.findall(r'\$\{(\w+)\}', json.dumps(a['confirmation'])) if m not in names}), [])
    expect(f, 'success messages', (actions['approve']['successMessage'], actions['reject']['successMessage']), ('Client approved. Keycloak is enabling it.', 'Client rejected'))
    expect(f, 'the tab\'s words', ([CHART_ON.get('Card', n)['spec']['widgetData']['title'] for n in ('agent-clients-waiting-card', 'agent-clients-decided-card')],
                                   [c['title'] for c in wd['columns']]),
           (['Waiting for a decision', 'Decided'], ['Client ID', 'Name (as sent)', 'Note', 'Callback', 'Scopes', 'Registered']))
    expect(f, 'the client ID is shown whole: its column keeps room for the whole ID (minWidth) and the ID wraps when there is less (phone), so the page asks the person to match it', [(c.get('minWidth'), c.get('wrap')) for c in wd['columns'] if c['valueKey'] == 'clientId'], [(200, True)])
    expect(f, 'the callback is shown whole as well (the port is what a person compares): its column is sized to its content', [c.get('sizeToContent') for c in wd['columns'] if c['valueKey'] == 'callback'], [True])
    expect(f, 'on a phone every column but the client ID leaves the table and sits under it, in the column order (stackBelow 640)',
           {c['valueKey']: c.get('stackBelow') for c in wd['columns']}, {'clientId': None, 'name': 640, 'callback': 640, 'scopes': 640, 'registered': 640, 'note': 640})
    expect(f, 'Name and Scopes wrap inside their cells (floors 130 and 110) so the Note, "Never enabled", is not pushed behind the buttons at 1240',
           {c['valueKey']: (c.get('wrap'), c.get('minWidth'), c.get('width')) for c in wd['columns'] if c['valueKey'] in ('name', 'scopes')}, {'name': (True, 130, None), 'scopes': (True, 110, None)})
    return f


def check_agent_read_is_the_callers_and_not_continued():
    f = []
    steps = CHART_ON.get('RESTAction', ARA)['spec']['api']
    expect(f, 'one list step, then the caller\'s own right to decide (an access stage, continueOnError, so a refused probe never fails the read)', [s['name'] for s in steps], ['requests', 'mayDecide'])
    expect(f, 'neither continueOnError nor errorKey: a refused read fails the RESTAction', [k for k in ('continueOnError', 'errorKey') if k in steps[0]], [])
    try:
        tbi.resolve(CHART_ON, ARA, {'requests': 'ERROR'}, {})
        f.append('a denied read (403/404) resolved to rows instead of failing the RESTAction')
    except RuntimeError as exc:
        if 'does not continue on error' not in str(exc):
            f.append(f'a denied read failed for another reason: {exc}')
    expect(f, 'the caller\'s own read: a bare path, no endpointRef, no userAccessFilter', [k for k in ('endpointRef', 'userAccessFilter') if k in steps[0]], [])
    expect(f, 'the one namespace, the one kind', steps[0]['path'], f'/apis/identity.krateo.io/v1alpha1/namespaces/{NS}/agentclientrequests')
    expect(f, 'the People RESTAction does not read the new kind (a 404 here cannot break People)',
           'agentclientrequests' in json.dumps(CHART_ON.get('RESTAction', RA)['spec']), False)
    ann = CHART_ON.get('RESTAction', ARA)['metadata']['annotations']
    expect(f, 'no read exemption is declared: admins read everything, so there is nothing to exempt', [k for k in ann if k.startswith('krateo.io/admin-read-exempt')], [])
    wann = CHART_ON.get('Table', 'agent-clients-waiting')['metadata']['annotations']
    expect(f, 'the write exemption is declared, with its reason', (wann.get('krateo.io/admin-write-exempt'), bool(wann.get('krateo.io/admin-write-exempt-reason'))),
           ('decide-agent-client-request', True))
    return f


def check_agent_cell_contract():
    f = []
    allowed = {'jsonSchemaType', 'icon', 'widget', 'tag', 'bar', 'conditions', 'span'}
    out = a_out(ACR_ITEMS)
    for name in ('agent-clients-waiting', 'agent-clients-decided'):
        for row in a_cells(name, out):
            for c in row:
                if c['kind'] not in allowed or 'valueKey' not in c or (c['kind'] == 'jsonSchemaType' and c.get('type') != 'string'):
                    f.append(f'{name}: a cell outside the contract: {c}')
    return f


def check_agent_drift_guard_with_the_flag_on():
    """The Role of identity-lifecycle >= 0.7.1, rendered with agentClientRequests.enabled, grants exactly what the flag-on page needs. Returns (problems, skipped)."""
    role, why = render_deciders_role(AGENT_IL_FLOOR, AGENT_IL_VALUES)
    if role == SKIP:
        return [], f'identity-lifecycle {AGENT_IL_FLOOR} cannot be pulled yet ({why}); the guard did NOT run'
    return drift(role, needed_kinds(CHART_ON.docs), TOLERATED_OVER_GRANTS), None


def check_agent_drift_guard_has_teeth():
    f = []
    needed = needed_kinds(CHART_ON.docs)
    expect(f, 'the flag-on page needs the old kinds, plus tabs and inputs, plus agentclientrequests',
           {g: sorted(v) for g, v in sorted(needed.items())},
           {'widgets.templates.krateo.io': ['alerts', 'buttons', 'cards', 'descriptions', 'flexes', 'forms', 'inputs', 'pageheaders', 'paragraphs', 'segmenteds', 'tables', 'tabs'], 'templates.krateo.io': ['restactions'],
            'identity.krateo.io': ['accessrequests', 'agentclientrequests']})
    good = {'rules': [
        {'apiGroups': ['widgets.templates.krateo.io'], 'resources': sorted(needed['widgets.templates.krateo.io']), 'verbs': ['get', 'list', 'watch']},
        {'apiGroups': ['templates.krateo.io'], 'resources': ['restactions'], 'verbs': ['get']},
        {'apiGroups': ['identity.krateo.io'], 'resources': ['accessrequests', 'agentclientrequests'], 'verbs': ['get', 'list', 'watch', 'patch', 'update', 'delete']}]}
    expect(f, 'a matching Role has no drift', drift(good, needed), [])
    for kind in ('tabs', 'inputs', 'segmenteds'):
        short = copy.deepcopy(good)
        short['rules'][0]['resources'].remove(kind)
        expect(f, f'a Role without {kind}', drift(short, needed), [f'the Role does not grant widgets.templates.krateo.io/{kind}, which the page uses'])
    no_acr = copy.deepcopy(good)
    no_acr['rules'][2]['resources'] = ['accessrequests']
    expect(f, 'a Role without agentclientrequests', drift(no_acr, needed), ['the Role does not grant identity.krateo.io/agentclientrequests, which the page uses'])
    ro = copy.deepcopy(good)
    ro['rules'][2]['verbs'] = ['get', 'list', 'watch']
    expect(f, 'a Role that cannot patch', sorted(drift(ro, needed)),
           sorted(['identity.krateo.io/accessrequests: verbs [\'get\', \'list\', \'watch\'], want at least [delete, get, list, patch, watch] (Reopen deletes a rejected request: identity-lifecycle#90)',
                   'identity.krateo.io/agentclientrequests: verbs [\'get\', \'list\', \'watch\'], want at least [get, list, patch, watch]']))
    # With the flag OFF the page needs none of the new kinds: today's Role (0.6.5) is still exactly right for it
    off = needed_kinds(CHART.docs)
    expect(f, 'with the flag off the page needs none of the tab\'s kinds (inputs now serve the People search, segmenteds the Decided filter)', ('tabs' in off['widgets.templates.krateo.io'], 'agentclientrequests' in off['identity.krateo.io']),
           (False, False))
    return f


def render_text(chart_dir, sets=()):
    """`helm template` output as bytes-as-text, the CHART_VERSION placeholder stamped as tbi.render does."""
    import shutil
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, 'chart')
        shutil.copytree(chart_dir, staged)
        meta = os.path.join(staged, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        open(meta, 'w', encoding='utf-8').write(text.replace('CHART_VERSION', '0.0.0-dev').replace('APP_VERSION', '0.0.0-dev'))
        proc = subprocess.run(['helm', 'template', 'portal', staged, '--namespace', tbi.NS] + [a for s in sets for a in ('--set', s)], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template failed: {proc.stderr.strip()[:300]}')
        return proc.stdout


AGENT_IL_FLOOR = '0.11.0'
AGENT_IL_VALUES = IL_VALUES + """agentClientRequests:
  enabled: true
  kog:
    configurationRef: {name: kc-config, namespace: krateo-system}
    crdVerified: true
"""


def check_decided_words_are_keyed():
    """Decision and Status of the Decided table are catalog messages for every value the API can return (spec.decision: Approved, Rejected; status.phase: the
    identity-lifecycle phases), each as `stringValueKey` beside its English `stringValue`; a value the table does not know is shown as it is, with no key."""
    f = []
    PH = {'Pending': 'pending', 'Approved': 'approved', 'AwaitingPriorTrialChoice': 'awaiting-prior-trial-choice', 'Conflict': 'conflict', 'UserCreated': 'user-created',
          'EmailQueued': 'email-queued', 'Onboarded': 'onboarded', 'Rejected': 'rejected'}
    rows = [{'name': f'r{i}', 'username': f'u{i}', 'firstName': '', 'lastName': '', 'email': 'e@example.com', 'source': '', 'decision': d, 'phase': ph, 'phaseColor': 'gray', 'phaseTooltip': '',
             'priorResolution': '', 'rejectReason': '', 'decidedBy': '', 'decidedAt': '', 'conflictMax': 0, 'conflictExhausted': False, 'conflictAttempts': 0, 'display': 'x'}
            for i, (d, ph) in enumerate([('Approved', p) for p in PH] + [('Rejected', 'Rejected'), ('Maybe', 'Frozen')])]
    got = cells('access-requests-decided', {'decided': rows})
    pick = lambda row, k: next(c for c in row if c['valueKey'] == k)
    expect(f, 'every phase is keyed', [pick(r, 'status').get('stringValueKey') for r in got[:len(PH)]], [f'app.access-requests.decided.phase-{v}' for v in PH.values()])
    expect(f, 'both decisions are keyed', [pick(r, 'decision').get('stringValueKey') for r in got[:1] + got[len(PH):len(PH) + 1]],
           ['app.access-requests.decided.decision-approved', 'app.access-requests.decided.decision-rejected'])
    unknown = got[-1]
    expect(f, 'an unknown decision and phase show as they are, with no key', [(pick(unknown, k)['stringValue'], 'stringValueKey' in pick(unknown, k)) for k in ('decision', 'status')],
           [('Maybe', False), ('Frozen', False)])
    return f


def check_decided_optional_columns():
    """Previous trial, Retry and Reason are columns only when some row has one to show: a column of dashes on every row takes the width the
    names and emails need. Reason has a minimum width, not a fixed one: a long reason is cut and the cell's tooltip holds it (no `wrap`,
    which the chart's frontend-crds floor does not declare)."""
    f = []
    base = t_out = out_of(ITEMS)['decided']

    def cols(rows):
        doc = tbi.resolved_widget(CHART, 'Table', 'access-requests-decided', {'waiting': [], 'decided': rows, 'waitingCount': 0, 'decidedCount': len(rows)}, {}, 'decided columns')
        return [c['valueKey'] for c in doc['spec']['widgetData']['columns']], {c['valueKey']: c for c in doc['spec']['widgetData']['columns']}
    every = ['username', 'person', 'email', 'source', 'decision', 'status', 'decidedBy', 'decided']
    expect(f, 'no row has a previous trial, a retry or a reason: none of those columns', cols(base)[0], every)
    with_reason = [dict(r, rejectReason='Duplicate of an existing request.') if r['username'] == 'spam-bot' else r for r in base]
    keys, by = cols(with_reason)
    expect(f, 'one rejected row with a reason: the Reason column, a minimum width and no fixed one, before Decided by',
           (keys, by['reason'].get('minWidth'), 'width' in by['reason'], 'wrap' in by['reason']), (every[:6] + ['reason'] + every[6:], 160, False, False))
    retrying = [dict(r, conflictMax=3, conflictAttempts=1) if r['username'] == 'admin2' else r for r in base]
    expect(f, 'a Conflict row the controller retries: the Retry column', 'retry' in cols(retrying)[0], True)
    exhausted = [dict(r, conflictExhausted=True) if r['username'] == 'admin2' else r for r in base]
    expect(f, 'a Conflict row whose retries are exhausted: the Retry column', 'retry' in cols(exhausted)[0], True)
    prior = [dict(r, priorResolution='newTrial') if r['username'] == 't.ng' else r for r in base]
    expect(f, 'a row resolved as a new trial: the Previous trial column', 'priorTrial' in cols(prior)[0], True)
    del t_out
    return f


def check_empty_decided_is_one_line():
    """An empty Decided list is one line, never an empty table: a search that leaves nothing decided says so; a status with no
    request keeps the filter (so it can be changed back) above the line; nothing decided at all is its own line, with no filter of zeros."""
    f = []
    def items(extras):
        ra = out_of(ITEMS, extras)
        doc = tbi.resolved_widget(CHART, 'Card', 'access-requests-decided-card', ra, extras, 'decided card')
        return [i['resourceRefId'] for i in doc['spec']['widgetData']['items']]
    expect(f, 'rows: the filter and the table', items({}), ['access-requests-decided-filter', 'access-requests-decided'])
    expect(f, 'a search that leaves rows, a status with none: the filter, then the line', items({'q': 'taylor', 'status': 'rejected'}),
           ['access-requests-decided-filter', 'access-requests-decided-none-with-status'])
    expect(f, 'a search that leaves nothing decided: the line alone', items({'q': 'zzz'}), ['access-requests-decided-none-matching'])
    ra = tbi.resolve(CHART, RA, {'requests': {'items': [i for i in ITEMS if i['spec'].get('decision', 'Pending') == 'Pending']}}, {})
    expect(f, 'nothing decided yet: its own line', [i['resourceRefId'] for i in tbi.resolved_widget(CHART, 'Card', 'access-requests-decided-card', ra, {}, 'decided card')['spec']['widgetData']['items']],
           ['access-requests-decided-none-decided'])
    words = {d['metadata']['name']: (d['spec']['widgetData']['text'], d['spec']['widgetData']['textKey']) for d in CHART.docs
             if d['kind'] == 'Paragraph' and d['metadata']['name'].startswith('access-requests-decided-none-')}
    expect(f, 'each line is a catalog message beside its English', words, {
        'access-requests-decided-none-matching': ('No decided request matches your search.', 'app.access-requests.decided.none-matching'),
        'access-requests-decided-none-with-status': ('No decided request has this status.', 'app.access-requests.decided.none-with-status'),
        'access-requests-decided-none-decided': ('Nothing has been decided yet.', 'app.access-requests.decided.none-decided')})
    return f


REVOKE_ITEMS = [
    acr('c', '2026-12-05T09:00:00Z', 'Approved', 'Pending', decided_by='admin', decided_at='2026-12-05T17:55:00Z', ready=('Enabling', 'waiting for Keycloak')),
    acr('d', '2026-12-01T09:00:00Z', 'Approved', 'Enabled', decided_by='admin', decided_at='2026-12-05T16:02:00Z'),
    acr('a', '2026-12-02T09:00:00Z', 'Revoked', 'Enabled', decided_by='admin', decided_at='2026-12-04T10:00:00Z'),
    acr('b', '2026-11-30T09:00:00Z', 'Rejected', 'Rejected', decided_by='admin', decided_at='2026-12-01T08:05:00Z'),
    acr('e', '2026-11-20T09:00:00Z', 'Revoked', 'Revoked', decided_by='admin', decided_at='2026-11-28T11:20:00Z', revoked_by='ops', revoked_at='2026-12-03T14:05:00Z'),
    acr('f', '2026-11-10T09:00:00Z', 'Approved', 'ClientGone', decided_by='admin', decided_at='2026-11-28T11:15:00Z'),
    acr('g', '2026-12-03T09:00:00Z', 'Approved', 'Enabled', decided_by='admin', decided_at='2026-12-04T09:00:00Z', ready=('Revoking', 'The identity provider is disabling the client')),
]


def check_agent_revoke():
    """An Enabled client can be revoked, once: one merge PATCH of spec.decision Revoked, offered only on a row whose computed Status is Enabled."""
    f = []
    table = CHART_ON.get('Table', 'agent-clients-decided')
    wd, refs = table['spec']['widgetData'], table['spec']['resourcesRefs']['items']
    expect(f, 'the same static target as Approve and Reject',
           [{k: r[k] for k in ('id', 'apiVersion', 'resource', 'name', 'namespace', 'verb')} for r in refs],
           [{'id': 'decide-agent-client-request', 'apiVersion': 'identity.krateo.io/v1alpha1', 'resource': 'agentclientrequests', 'name': 'select-an-agent-client', 'namespace': NS, 'verb': 'PATCH'}])
    a = {x['id']: x for x in wd['actions']['rest']}['revoke']
    expect(f, 'merge-patch of only spec.decision: Revoked, on the row\'s own request', (a['resourceRefId'], [h for h in a['headers'] if h.lower().startswith('content-type')], a['payload']),
           ('decide-agent-client-request', ['Content-Type: application/merge-patch+json'], {'spec': {'decision': 'Revoked'}}))
    expect(f, 'the dialog and the success message are catalog messages', (a['confirmation']['titleKey'], a['confirmation']['messageKey'], a['confirmation']['okLabelKey'], a['successMessageKey']),
           ('app.access-requests.clients.revoke-title', 'app.access-requests.clients.revoke-message', 'app.access-requests.clients.revoke', 'app.access-requests.clients.revoked'))
    import yaml
    meta = yaml.safe_load(open(os.path.join(CHART_DIR, 'Chart.yaml'), encoding='utf-8').read())['annotations']
    expect(f, 'the identity-lifecycle floor is declared with its reason, never one without the other, and the reason names Revoked',
           (meta.get('krateo.io/requires-identity-lifecycle'), 'spec.decision: Revoked' in meta.get('krateo.io/requires-identity-lifecycle-reason', '')), ('>= 0.11.0', True))
    expect(f, 'the write exemption is declared on Decided too, with its reason', (table['metadata']['annotations'].get('krateo.io/admin-write-exempt'), bool(table['metadata']['annotations'].get('krateo.io/admin-write-exempt-reason'))), ('decide-agent-client-request', True))
    rows = {by_key(r)['clientId']['stringValue']: by_key(r) for r in a_cells('agent-clients-decided', a_out(REVOKE_ITEMS))}
    want = {'c': ('Enabling…', 'false'), 'd': ('Enabled', 'true'), 'a': ('Revoking…', 'false'), 'b': ('Rejected', 'false'), 'e': ('Revoked', 'false'), 'f': ('Client deleted', 'false'), 'g': ('Revoking…', 'false')}
    for k, (label, revocable) in want.items():
        r = rows[U[k]]
        expect(f, f'{k}: status and revocable', (r['status']['stringValue'], r['revocable']['stringValue']), (label, revocable))
    expect(f, 'CONTROL: only the Enabled row can be revoked', [k for k in want if rows[U[k]]['revocable']['stringValue'] == 'true'], ['d'])
    # May the caller decide? An access stage answers a LIST [{verb, group, resource, namespace, allowed}]; only an explicit allowed:false greys Revoke.
    ra = CHART_ON.get('RESTAction', 'agent-client-requests')['spec']['api']
    stage = [a for a in ra if a['name'] == 'mayDecide']
    expect(f, 'the RESTAction asks the caller\'s own right to patch agentclientrequests with an access stage (no verb or path, nothing else), and a probe that cannot be evaluated does not fail the read',
           ([{k: v for k, v in a['access'].items() if k != 'namespace'} for a in stage], [set(a) for a in stage], stage[0].get('continueOnError')),
           ([{'verb': 'patch', 'group': 'identity.krateo.io', 'resource': 'agentclientrequests'}], [{'name', 'access', 'continueOnError', 'errorKey'}], True))
    for label, may, denied in (('explicit no', [{'verb': 'patch', 'allowed': False}], True), ('explicit yes', [{'verb': 'patch', 'allowed': True}], False), ('no answer', None, False),
                               ('empty answer', [], False), ('an error answer', {'error': 'x'}, False), ('allowed missing', [{'verb': 'patch'}], False), ('allowed is a string', [{'allowed': 'false'}], False)):
        out = a_out(REVOKE_ITEMS, None, may)
        cells = [by_key(r)['cannotDecide']['stringValue'] for r in a_cells('agent-clients-decided', out)]
        expect(f, f'{label}: Revoke is greyed only on an explicit no', (out['decideDenied'], set(cells)), (denied, {'true' if denied else 'false'}))
    expect(f, 'Revoked by and Revoked fill only on a revoked row; Decided by keeps the approver',
           [(rows[U[k]]['revokedBy']['stringValue'], rows[U[k]]['revoked']['stringValue'], rows[U[k]]['decidedBy']['stringValue']) for k in ('e', 'd')],
           [('ops', '2026-12-03T14:05:00Z', 'admin'), ('', '', 'admin')])
    expect(f, 'Revoking… keeps the controller\'s own message on hover, or says by key what it waits for',
           (rows[U['g']]['status'].get('tooltip'), rows[U['a']]['status'].get('tooltipKey')), ('The identity provider is disabling the client', 'app.access-requests.clients.revoking-tooltip'))
    return f


CHECKS = [check_agent_revoke, check_empty_decided_is_one_line, check_decided_optional_columns, check_decided_words_are_keyed, check_waiting_is_pending_oldest_first, check_decided_newest_first_and_no_actions, check_personal_fields_never_leave_the_server, check_no_download_on_personal_tables,
          check_status_tag_colours, check_search_and_status_filter, check_tab_counts, check_sidebar_badge, check_not_set_up, check_empty_and_denied, check_the_row_opens_the_review_panel, check_review_read, check_review_panel_content, check_decision_is_one_merge_patch,
          check_reject_takes_an_optional_reason, check_conflict_retry_state, check_static_tooltips_are_catalog_messages, check_phase_words_are_catalog_messages, check_confirmations_name_the_person, check_words_are_the_mockups, check_prior_trial_choice,
          check_refusal_is_the_guards_sentence, check_no_rbac_and_the_kinds_a_reader_needs, check_ask_agentiko, check_cell_contract, check_drift_guard_has_teeth,
          check_flag_off_is_the_page_as_before, check_flag_on_page_has_two_tabs, check_agent_waiting_decided_observing, check_agent_every_request_is_in_exactly_one_place, check_agent_decided_copies_the_client_id, check_agent_decided_shows_a_short_client_id, check_agent_status_mapping,
          check_agent_waiting_cells, check_agent_search_is_a_server_side_prefix, check_agent_whitelist, check_agent_refusal_is_the_guards_sentence,
          check_agent_decision_is_one_merge_patch, check_agent_read_is_the_callers_and_not_continued, check_agent_cell_contract, check_agent_drift_guard_has_teeth]


def main():
    global CHART, CHART_DIR
    args = sys.argv[1:]
    crds_dir = None
    if '--crds' in args:
        i = args.index('--crds')
        crds_dir = args[i + 1]
        del args[i:i + 2]
    global IL_VERSION
    IL_VERSION = IDENTITY_LIFECYCLE_FLOOR
    if '--identity-lifecycle-version' in args:
        i = args.index('--identity-lifecycle-version')
        IL_VERSION = args[i + 1]
        del args[i:i + 2]
    if args:
        CHART_DIR = args[0]
    CHART = tbi.Chart(tbi.render(CHART_DIR))
    global CHART_ON
    CHART_ON = tbi.Chart(tbi.render(CHART_DIR, ('agentClients.enabled=true',)))
    failed = 0
    for check in CHECKS:
        try:
            problems = check()
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    problems, skipped = check_deciders_role_matches_the_page()
    if skipped:
        print(f'[SKIP] deciders role matches the page: {skipped}')
    else:
        print(f'[{"FAIL" if problems else "PASS"}] deciders role matches the page (identity-lifecycle {IL_VERSION})')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    problems, skipped_on = check_agent_drift_guard_with_the_flag_on()
    if skipped_on:
        print(f'[SKIP] deciders role matches the page with the Agent clients tab: {skipped_on}')
    else:
        print(f'[{"FAIL" if problems else "PASS"}] deciders role matches the page with the Agent clients tab (identity-lifecycle {AGENT_IL_FLOOR})')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    total = len(CHECKS) + (0 if skipped else 1) + (0 if skipped_on else 1)
    if crds_dir:
        total += 1
        # Every static widget too: the page root, the header and the paragraph are validated as rendered.
        out = out_of(ITEMS)
        for d in CHART.docs:
            if d['apiVersion'].startswith('widgets.templates.krateo.io/') and not d['spec'].get('widgetDataTemplate'):
                tbi.RESOLVED.append((f'{d["kind"]} {d["metadata"]["name"]}', d))
        for kind, name in (('Card', 'access-requests-waiting-card'), ('Card', 'access-requests-decided-card'),
                           ('Table', 'access-requests-waiting'), ('Table', 'access-requests-decided')):
            tbi.resolved_widget(CHART, kind, name, out, {}, f'{kind} {name} (rows)')
        # …and with the prior-trial rows (an expired trial, one awaiting its choice, a resolved one): the cells and tags they add must validate too.
        out_prior = out_of(PRIOR)
        for kind, name in (('Card', 'access-requests-waiting-card'), ('Card', 'access-requests-decided-card'),
                           ('Table', 'access-requests-waiting'), ('Table', 'access-requests-decided')):
            tbi.resolved_widget(CHART, kind, name, out_prior, {}, f'{kind} {name} (prior-trial rows)')
        # The review panel, for a plain request, one with an expired trial, and one no longer waiting: every widget it can draw must validate too.
        for rv in (review_of(ITEMS, 'ar-01'), review_of(PRIOR, 'ar-21'), review_of(ITEMS, 'ar-10')):
            for kind, name in DRAWER_WIDGETS:
                if CHART.get(kind, name)['spec'].get('widgetDataTemplate'):
                    tbi.resolved_widget(CHART, kind, name, rv, {'reviewName': rv.get('name', '')}, f'{kind} {name} (review, view {rv["view"]})')
        for o_ in (out, out_of(ITEMS, {'q': 'jdoe', 'status': 'approved'})):
            for kind, name in (('Segmented', 'access-requests-decided-filter'), ('Card', 'access-requests-decided-card')):
                tbi.resolved_widget(CHART, kind, name, o_, {}, f'{kind} {name} (filters)')
        tbi.resolved_widget(CHART, 'Card', 'access-requests-waiting-card', out_of([], {'q': 'zz'}), {}, 'waiting card (search, none)')
        # The Agent clients tab, flag on: every static widget, then the data widgets with rows, with no row, and under a search.
        for d in CHART_ON.docs:
            if d['apiVersion'].startswith('widgets.templates.krateo.io/') and not d['spec'].get('widgetDataTemplate'):
                tbi.RESOLVED.append((f'{d["kind"]} {d["metadata"]["name"]} (flag on)', d))
        aout = a_out(ACR_ITEMS)
        for q, o in (('', aout), ('ffffffff', a_out(ACR_ITEMS, {'q': 'ffffffff'})), ('', a_out([]))):
            for kind, name in (('Card', 'agent-clients-waiting-card'), ('Card', 'agent-clients-decided-card'), ('Table', 'agent-clients-waiting'),
                               ('Table', 'agent-clients-decided'), ('Paragraph', 'agent-clients-none-waiting'), ('Paragraph', 'agent-clients-none-decided'),
                               ('Paragraph', 'agent-clients-observing')):
                tbi.resolved_widget(CHART_ON, kind, name, o, {'q': q} if q else {}, f'{kind} {name} (agent clients, q={q!r}, {o["waitingCount"]} waiting)')
        problems = tbi.validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} resolved widgets validate against their CRDs')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}{"" if crds_dir else "; resolved widgets NOT validated (no --crds)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
