#!/usr/bin/env python3
"""
test-access-requests-page — /access-requests (helm/access-requests-page), resolved on fixtures.

WHAT IT GUARDS. The page lists identity-lifecycle's AccessRequests for the people who decide who gets an account, in two
tables, and lets them Approve or Reject a Pending one. Everything it shows is jq over one RESTAction read, and a
decision is one PATCH. Each defect below is a thing a person would see or a record would carry:
  1. WAITING is the Pending requests only (a request with no spec.decision is Pending, as the Kyverno policy reads it), oldest first.
  2. DECIDED is the rest, newest decision first (status.decidedAt, else the creation time), with no row action.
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
GUARD = 'only a member of the decider groups or a listed decider changes spec.decision, never a ServiceAccount'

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
    expect(f, 'the waiting table lists the same rows in the same order', [by_key(r)['username']['stringValue'] for r in rows],
           ['nodec', 'jdoe', 'a.bianchi', 'sam-k'])
    first = by_key(rows[1])
    expect(f, 'columns of a row', {k: v['stringValue'] for k, v in first.items()},
           {'username': 'jdoe', 'person': 'Jordan Doe', 'email': 'jdoe@example.com', 'company': 'Example Logistics', 'country': 'DE',
            'useCase': ITEMS[2]['spec']['useCase'], 'source': 'agentiko.eu', 'asked': '2026-12-02T09:14:00Z', 'requestName': 'ar-01'})
    expect(f, 'the use case carries its full text as the tooltip', first['useCase'].get('tooltip'), ITEMS[2]['spec']['useCase'])
    expect(f, 'Asked is a time formatted as ago', first['asked'].get('format'), 'ago')
    sam = by_key(rows[3])
    expect(f, 'an empty company is a dash', sam['company']['stringValue'], '—')
    shown = [c['valueKey'] for c in tbi.Chart.get(CHART, 'Table', 'access-requests-waiting')['spec']['widgetData']['columns']]
    expect(f, 'the columns, in the mockup order', shown, ['username', 'person', 'email', 'company', 'country', 'useCase', 'source', 'asked'])
    expect(f, 'the request name is a cell with no column (a row action fires with every cell)', 'requestName' in shown, False)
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
            'status': 'Onboarded', 'decidedBy': 'admin', 'decided': '2026-12-03T15:02:00Z'})
    expect(f, 'the decision time is a moment', row['decided'].get('format'), 'moment')
    expect(f, 'an unnamed person is a dash', by_key(rows[4])['person']['stringValue'], '—')
    expect(f, 'a decision with no time yet is a dash', by_key(rows[6])['decided']['stringValue'], '—')
    wd = CHART.get('Table', 'access-requests-decided')['spec']['widgetData']
    expect(f, 'no row actions, no actions on the decided table', [k for k in ('rowActions', 'rowActionsDisplay', 'actions') if k in wd], [])
    expect(f, 'the decided columns', [c['valueKey'] for c in wd['columns']],
           ['username', 'person', 'email', 'source', 'decision', 'status', 'decidedBy', 'decided'])
    return f


def check_personal_fields_never_leave_the_server():
    f = []
    out = out_of(ITEMS + [NODECISION])
    blob = json.dumps(out)
    expect(f, 'the RESTAction output carries none of the personal fields', [m for m in LEAKS if m in blob], [])
    expect(f, 'every row has exactly the whitelisted keys', sorted({tuple(sorted(r)) for r in out['waiting'] + out['decided']}),
           [tuple(sorted(['name', 'username', 'firstName', 'lastName', 'email', 'company', 'country', 'useCase', 'source', 'createdAt',
                          'decision', 'phase', 'phaseColor', 'phaseTooltip', 'decidedBy', 'decidedAt']))])
    shown = json.dumps(cells('access-requests-waiting', out)) + json.dumps(cells('access-requests-decided', out))
    expect(f, 'no cell carries one either', [m for m in LEAKS if m in shown], [])
    expect(f, 'nor does any annotation', 'access.krateo.io' in blob or 'someone' in blob, False)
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
    expect(f, 'an empty list is two empty lists and two zeros', {k: v for k, v in out.items() if k != 'askHref'}, {'waiting': [], 'decided': [], 'waitingCount': 0, 'decidedCount': 0})
    expect(f, 'no rows in either table', (cells('access-requests-waiting', out), cells('access-requests-decided', out)), ([], []))
    card = tbi.resolved_widget(CHART, 'Card', 'access-requests-waiting-card', out, {}, 'waiting card, empty')['spec']['widgetData']
    expect(f, 'an empty Waiting card says so instead of showing a table', ([i['resourceRefId'] for i in card['items']], card['extra']),
           (['access-requests-none-waiting'], '0'))
    expect(f, 'the words', CHART.get('Paragraph', 'access-requests-none-waiting')['spec']['widgetData']['text'], 'Nothing is waiting for a decision.')
    busy = tbi.resolved_widget(CHART, 'Card', 'access-requests-waiting-card', out_of(ITEMS), {}, 'waiting card')['spec']['widgetData']
    expect(f, 'with Pending requests the card shows the table and the count', ([i['resourceRefId'] for i in busy['items']], busy['extra']),
           (['access-requests-waiting'], '3'))
    decided = tbi.resolved_widget(CHART, 'Card', 'access-requests-decided-card', out_of(ITEMS), {}, 'decided card')['spec']['widgetData']
    expect(f, 'the Decided card counts the decided', decided['extra'], '7')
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


def check_decision_is_one_merge_patch():
    f = []
    table = CHART.get('Table', 'access-requests-waiting')
    wd, refs = table['spec']['widgetData'], table['spec']['resourcesRefs']['items']
    expect(f, 'row actions show as buttons, Approve first', (wd['rowActionsDisplay'], [(a['actionId'], a['label']) for a in wd['rowActions']]),
           ('buttons', [('approve', 'Approve'), ('reject', 'Reject')]))
    expect(f, 'Reject is the danger button, Approve is not', [(a['actionId'], a.get('danger', False)) for a in wd['rowActions']],
           [('approve', False), ('reject', True)])
    expect(f, 'one static target ref: PATCH on a sentinel that is never a request', [{k: r[k] for k in ('id', 'apiVersion', 'resource', 'name', 'namespace', 'verb')} for r in refs],
           [{'id': 'decide-access-request', 'apiVersion': 'identity.krateo.io/v1alpha1', 'resource': 'accessrequests', 'name': 'select-a-request',
             'namespace': NS, 'verb': 'PATCH'}])
    expect(f, 'the sentinel is not a name an AccessRequest takes (they are ar-<hash>)', bool(re.match(r'^ar-[0-9a-f]{32}$', refs[0]['name'])), False)
    actions = {a['id']: a for a in wd['actions']['rest']}
    expect(f, 'two rest actions, the ones the row actions name', sorted(actions), ['approve', 'reject'])
    row = by_key(cells('access-requests-waiting', out_of(ITEMS))[0])
    values = {k: c['stringValue'] for k, c in row.items()}
    for aid, decision in (('approve', 'Approved'), ('reject', 'Rejected')):
        a = actions[aid]
        expect(f, f'{aid}: the target ref', a['resourceRefId'], 'decide-access-request')
        expect(f, f'{aid}: merge-patch content type', [h for h in a['headers'] if h.lower().startswith('content-type')],
               ['Content-Type: application/merge-patch+json'])
        expect(f, f'{aid}: the action payload is only spec.decision', a['payload'], {'spec': {'decision': decision}})
        expect(f, f'{aid}: the overrides address the row\'s request and the chart\'s namespace',
               [(o['name'], o['value']) for o in a['payloadToOverride']],
               [('metadata.name', '${ .json.requestName }'), ('metadata.namespace', NS)])
        expect(f, f'{aid}: the body the frontend sends', wire_body(a, refs[0].get('payload'), values),
               {'metadata': {'name': values['requestName'], 'namespace': NS}, 'spec': {'decision': decision}})
        expect(f, f'{aid}: no decided-by or decided-value annotation anywhere in what is sent (errorMessage names the policy, and only reads)', [m for m in ('access.krateo.io', 'decided-by', 'decided-value', 'annotations') if m in json.dumps({k: v for k, v in a.items() if k != 'errorMessage'})], [])
        expect(f, f'{aid}: no annotations in the body', 'annotations' in json.dumps(wire_body(a, None, values)), False)
    expect(f, 'the row\'s request name is what the override reads', values['requestName'], 'ar-01')
    return f


def check_words_are_the_mockups():
    f = []
    wd = CHART.get('Table', 'access-requests-waiting')['spec']['widgetData']
    actions = {a['id']: a for a in wd['actions']['rest']}
    expect(f, 'Approve confirmation', actions['approve']['confirmation'],
           {'title': 'Approve this request?', 'okLabel': 'Approve',
            'message': 'Krateo creates the account and emails the person a sign-in link. Your name is recorded as the decider.'})
    expect(f, 'Reject confirmation', actions['reject']['confirmation'],
           {'title': 'Reject this request?', 'okLabel': 'Reject',
            'message': "No account is created. This email address can't ask again until an admin deletes the request. Your name is recorded as the decider."})
    expect(f, 'success messages', (actions['approve']['successMessage'], actions['reject']['successMessage']), ('Request approved', 'Request rejected'))
    expect(f, 'page header', {k: CHART.get('PageHeader', 'access-requests-page-header')['spec']['widgetData'][k] for k in ('title', 'subtitle')},
           {'title': 'Access requests',
            'subtitle': 'Approving creates the account and emails the person a sign-in link. Every decision is recorded with your name.'})
    w, d = (CHART.get('Card', n)['spec']['widgetData'] for n in ('access-requests-waiting-card', 'access-requests-decided-card'))
    expect(f, 'card titles and hints', [(c['title'], c['headerLeft']) for c in (w, d)],
           [('Waiting for a decision', 'Oldest first.'),
            ('Decided', 'Newest decision first. The status follows the account through to its first sign-in.')])
    expect(f, 'column titles', ([c['title'] for c in wd['columns']], [c['title'] for c in CHART.get('Table', 'access-requests-decided')['spec']['widgetData']['columns']]),
           (['Username', 'Name', 'Email', 'Company', 'Country', 'Use case', 'From', 'Asked'],
            ['Username', 'Name', 'Email', 'From', 'Decision', 'Status', 'Decided by', 'Decided']))
    root = CHART.get('Flex', 'page-access-requests')
    ann = root['metadata']['annotations']
    expect(f, 'the sidebar entry, in Administration',
           {k: ann[k] for k in ('krateo.io/nav-group', 'krateo.io/nav-label', 'krateo.io/nav-path')},
           {'krateo.io/nav-group': 'Administration', 'krateo.io/nav-label': 'Access requests', 'krateo.io/nav-path': '/access-requests'})
    expect(f, 'the page order: header, Waiting, Decided', [i['resourceRefId'] for i in root['spec']['widgetData']['items']],
           ['access-requests-page-header', 'access-requests-waiting-card', 'access-requests-decided-card'])
    return f


# The two refusals, as the apiserver answers them (identity-lifecycle 0.6.4 on kind): the Kyverno policy's is a 400 with NO reason; the RBAC one
# is a 403 Forbidden whose message names the caller. Both bodies are verbatim captures.
KYVERNO_BODY = {'kind': 'Status', 'apiVersion': 'v1', 'metadata': {}, 'status': 'Failure', 'code': 400,
                'message': 'admission webhook "nvpol.validate.kyverno.svc-fail" denied the request: ' + PREFIX + ' ' + GUARD}
RBAC_BODY = json.loads(r'''{"kind":"Status","apiVersion":"v1","metadata":{},"status":"Failure","message":"accessrequests.identity.krateo.io \"refusal-probe\" is forbidden: User \"probe-nobody\" cannot get resource \"accessrequests\" in API group \"identity.krateo.io\" in the namespace \"krateo-access-requests\"","reason":"Forbidden","details":{"name":"refusal-probe","group":"identity.krateo.io","kind":"accessrequests"},"code":403}''')


def refusal_of(body):
    action = {a['id']: a for a in CHART.get('Table', 'access-requests-waiting')['spec']['widgetData']['actions']['rest']}['reject']
    expr = action['errorMessage'].strip()
    return tbi.jq(expr[2:-1], {'response': body})


def refusal(message):
    action = {a['id']: a for a in CHART.get('Table', 'access-requests-waiting')['spec']['widgetData']['actions']['rest']}['approve']
    expr = action['errorMessage'].strip()
    assert expr.startswith('${') and expr.endswith('}'), expr
    return tbi.jq(expr[2:-1], {'response': {'message': message}})


def check_refusal_is_the_guards_sentence():
    f = []
    wrapped = f'admission webhook "validate.kyverno.svc" denied the request: {PREFIX} {GUARD}'
    expect(f, 'the wrapper is cut', refusal(wrapped), GUARD)
    expect(f, 'the captured Kyverno refusal (400, no reason): exactly the guard\'s sentence', refusal_of(KYVERNO_BODY), GUARD)
    expect(f, 'the captured RBAC refusal (403 Forbidden): as it came, nothing stripped', refusal_of(RBAC_BODY), RBAC_BODY['message'])
    expect(f, 'a bare prefix at the start', refusal(f'{PREFIX} {GUARD}'), GUARD)
    expect(f, 'a message with no wrapper is shown as it came', refusal('the server is on fire'), 'the server is on fire')
    expect(f, 'another policy\'s failure is not cut', refusal('Policy other-policy failed: nope'), 'Policy other-policy failed: nope')
    expect(f, 'no message at all is empty, not an error', tbi.jq(CHART.get('Table', 'access-requests-waiting')['spec']['widgetData']['actions']['rest'][0]['errorMessage'].strip()[2:-1], {'response': {}}), '')
    # the prefix is ONE constant, in one place
    where = []
    for name in sorted(os.listdir(os.path.join(CHART_DIR, 'templates'))):
        text = open(os.path.join(CHART_DIR, 'templates', name), encoding='utf-8').read()
        n = len(re.findall(r'decided-by failed:', text))
        if n:
            where.append((name, n))
    expect(f, 'the Kyverno prefix is written in one file, once', where, [('_access-requests.tpl', 1)])
    both = {a['errorMessage'] for a in CHART.get('Table', 'access-requests-waiting')['spec']['widgetData']['actions']['rest']}
    expect(f, 'both actions use the same refusal', len(both), 1)
    return f


EXPECTED_KINDS = {
    'widgets.templates.krateo.io': ['buttons', 'cards', 'flexes', 'pageheaders', 'paragraphs', 'tables'],
    'templates.krateo.io': ['restactions'],
    'identity.krateo.io': ['accessrequests'],
}


def needed_kinds():
    """{group: {plural}} the rendered page needs readable, derived from what the chart renders and refs, not written by hand."""
    needed = {}
    for d in CHART.docs:
        if d['apiVersion'].startswith('widgets.templates.krateo.io/'):
            plural = d['kind'].lower() + ('es' if d['kind'].endswith('x') else 's')
            needed.setdefault('widgets.templates.krateo.io', set()).add(plural)
        elif d['kind'] == 'RESTAction':
            needed.setdefault('templates.krateo.io', set()).add('restactions')
        for ref in ((d.get('spec') or {}).get('resourcesRefs') or {}).get('items') or []:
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
    expect(f, 'the seed', seed, 'Access requests: 3 waiting for a decision, 7 decided. Which should I look at first, and what does each status mean?')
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
IDENTITY_LIFECYCLE_FLOOR = '0.6.5'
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


def render_deciders_role(version):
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
        open(values, 'w').write(IL_VALUES)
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


def drift(role, needed):
    """What is wrong between a deciders Role and the kinds the page needs (strings; empty = they agree)."""
    want = {(g, r) for g, rs in needed.items() for r in rs}
    have = role_pairs(role)
    problems = []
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
        elif g == 'identity.krateo.io' and not {'get', 'list', 'watch', 'patch'} <= verbs:
            problems.append(f'{g}/{r}: verbs {sorted(verbs)}, want at least [get, list, patch, watch]')
    return problems


def check_deciders_role_matches_the_page():
    """Returns (problems, skipped_reason)."""
    role, why = render_deciders_role(IL_VERSION)
    if role == SKIP:
        return [], f'identity-lifecycle {IL_VERSION} cannot be pulled yet ({why}); the guard did NOT run'
    return drift(role, needed_kinds()), None


def check_drift_guard_has_teeth():
    """The comparison itself: it passes on a Role that matches, and fails on a Role short of a kind, over a kind, or loose on a verb."""
    f = []
    needed = needed_kinds()
    good = {'rules': [
        {'apiGroups': ['widgets.templates.krateo.io'], 'resources': sorted(needed['widgets.templates.krateo.io']), 'verbs': ['get', 'list', 'watch']},
        {'apiGroups': ['templates.krateo.io'], 'resources': ['restactions'], 'verbs': ['get']},
        {'apiGroups': ['identity.krateo.io'], 'resources': ['accessrequests'], 'verbs': ['get', 'list', 'watch', 'patch', 'update']}]}
    expect(f, 'a matching Role has no drift', drift(good, needed), [])
    short = copy.deepcopy(good)
    short['rules'][0]['resources'].remove('tables')
    expect(f, 'a Role missing a widget kind', drift(short, needed), ['the Role does not grant widgets.templates.krateo.io/tables, which the page uses'])
    over = copy.deepcopy(good)
    over['rules'][0]['resources'].append('forms')
    expect(f, 'a Role granting a kind the page does not use', drift(over, needed), ['the Role grants widgets.templates.krateo.io/forms, which the page does not use'])
    star = copy.deepcopy(good)
    star['rules'][0]['resources'] = ['*']
    expect(f, 'a wildcard is not the list', len(drift(star, needed)), len(needed['widgets.templates.krateo.io']) + 1)
    loose = copy.deepcopy(good)
    loose['rules'][1]['verbs'] = ['get', 'list']
    expect(f, 'restactions with list', drift(loose, needed), ['templates.krateo.io/restactions: verbs [\'get\', \'list\'], want exactly [get]'])
    return f



CHECKS = [check_waiting_is_pending_oldest_first, check_decided_newest_first_and_no_actions, check_personal_fields_never_leave_the_server,
          check_status_tag_colours, check_empty_and_denied, check_decision_is_one_merge_patch, check_words_are_the_mockups,
          check_refusal_is_the_guards_sentence, check_no_rbac_and_the_kinds_a_reader_needs, check_ask_agentiko, check_cell_contract, check_drift_guard_has_teeth]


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
    total = len(CHECKS) + (0 if skipped else 1)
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
        problems = tbi.validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} resolved widgets validate against their CRDs')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}{"" if crds_dir else "; resolved widgets NOT validated (no --crds)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
