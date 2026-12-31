#!/usr/bin/env python3
"""The service desk on Zendesk, over the chart's OWN jq.

The page files ZendeskRequests (zendesk-kog 0.2.1) and tracks them. It
renders the chart and runs the real programs (the three RESTActions and every widgetDataTemplate)
rather than keeping copies here: a test holding its own copy of the jq passes while the chart drifts.

WHAT IT PINS, because each is a way the page could lie:
  - A request's state comes from its Ready/Synced condition STATUS AND REASON, never the message.
    An unknown reason is shown verbatim and is never drawn as "Filing…" (progress).
  - The queue's chips: Active by default (hides Solved and Closed), then All, the six Zendesk
    statuses verbatim, and Mine (the raised-by label against the caller, slugged the same way the
    form slugs it).
  - The dashboard (the /incidents layout): the range (24h, 7d, 30d) windows the Opened and Solved
    figures and the opened-vs-solved chart, and the Solved chip, never the other chips or the list;
    SOLVED IS THE RANGE'S: the Solved figure, its chip's count and the rows ?state=solved lists
    (cards and table) are one number, every request Solved OR Closed last updated in the window,
    an older one (or one with no update time) left out; Active, Pending (Zendesk
    waiting on someone here) and Need attention count now; one card per request or, with
    ?view=table, the table; every route keeps the other params and leaves the defaults out.
  - ONE warning above the queue names each organisation whose requests can't be read from Zendesk;
    no row is marked, and those rows keep their last known status.
  - A cluster that does not serve the kind, a denied read and a failed read each say so in place of
    the queue, distinctly, and never render as an empty list.
  - The raise form: one configuration used silently, several as an Organisation select first, none
    as a sentence; the name `zr-<unix seconds>` (no part of the person) equals krateo_reference; the body the frontend
    would POST lands in the configuration's namespace with configurationRef naming it; a 403 says
    the person may not raise requests for that organisation.
  - A request's page: the facts in the decided order, the line saying replies come later, and NO
    link to Zendesk: status.url and status.html_url are never read (the requester Zendesk records is
    the organisation's support account, so nobody could open it).
  - Raised from an incident: the form reads the Incident AS THE CALLER, pre-fills from it and labels
    the request `krateo.io/incident-uid`; an unreadable incident leaves the form empty with one line.
  - Nothing of the Ticket desk is left in the chart, and its namespace stays kept.

WHAT THIS CANNOT TEST: the userAccessFilter itself. Whether snowplow drops the requests a caller may
not list is snowplow's refilter against a live apiserver. This file covers the chart's half — what
the page SAYS about what it got back. The fixtures follow the field list of zendesk-kog 0.2.1; the
CRD was not served on the demo cluster when they were written.

With --crds DIR or --floor, every widget resolved here is validated against its CRD.
Usage: test-service-desk.py [--crds DIR | --floor]. SERVICE_DESK_CHART=<dir> renders another copy
of the chart (the control run against main's templates). Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--floor',), valued=('--crds',))
import copy
import datetime
import importlib.util
import json
import os
import re
import sys
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def _load(mod, file):
    spec = importlib.util.spec_from_file_location(mod, os.path.join(HERE, file))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


tbi = _load('tbi', 'test-builder-install.py')
counts = _load('counts', 'chart-counts.py')     # the count charts' shared rules (CHART-3)
CHART_DIR = os.environ.get('SERVICE_DESK_CHART') or os.path.join(REPO, 'helm', 'service-desk-page')
GROUP = 'zendesk.ogen.krateo.io'
# The served apiVersions are read FROM THE CHART (servicedesk.zendeskRequestAPIVersion and
# servicedesk.zendeskConfigurationAPIVersion, set in main()), so a change to either is one edit there.
# Two versions on purpose: ZendeskRequest is v2 (its OAS info.version), its Configuration v1alpha1.
ZAPI = GROUP + '/v2'
ZCFG = GROUP + '/v1alpha1'


def chart_zapi(chart):
    return chart.get('Form', 'request-new')['spec']['widgetData']['actions']['rest'][0]['payload']['apiVersion']


def chart_zcfg(chart):
    path = chart.get('RESTAction', 'request-raise-context')['spec']['api'][0]['path']
    return '/'.join(path.split('/')[2:4])


class Err:
    """A failed step: snowplow appends it to the step's errorKey list (a Status object or a string)."""
    def __init__(self, value):
        self.value = value


def status(code, reason, message):
    return {'kind': 'Status', 'apiVersion': 'v1', 'status': 'Failure', 'code': code, 'reason': reason,
            'message': message}


NOT_SERVED = status(404, 'NotFound', 'the server could not find the requested resource')
DENIED = status(403, 'Forbidden', 'zendeskrequests.zendesk.ogen.krateo.io is forbidden: User "erin" cannot '
                'list resource "zendeskrequests" in API group "zendesk.ogen.krateo.io" at the cluster scope')
BROKEN = status(500, 'InternalError', 'etcdserver: request timed out')


def expr(s):
    s = (s or '').strip()
    return s[2:-1] if s.startswith('${') and s.endswith('}') else None


def resolve(chart, name, responses, extras):
    """snowplow's resolution of RESTAction `name`, with dependsOn iterators and errorKey lists.
    Returns (output, the paths it dialled)."""
    ra = chart.get('RESTAction', name)
    data = copy.deepcopy(extras)
    dialled = []
    for step in ra['spec']['api']:
        sname, key = step['name'], step.get('errorKey', 'error')
        it = (step.get('dependsOn') or {}).get('iterator')
        items = [data]
        if it:
            items = tbi.jq(it, data)
            items = items if isinstance(items, list) else []
        collected = []
        for item in items:
            if 'access' in step:
                # An `access` stage (snowplow #1730): the caller's own RBAC, no request. One entry per element, `{verb, group, resource, namespace, name, allowed}`;
                # `responses[stage]` is allowed (bool), an Err (the stage failed: an error entry and no result) or absent (no answer).
                blk = {k: (tbi.jq(expr(v), item) if isinstance(v, str) and v.strip().startswith('${') else v) for k, v in step['access'].items()}
                dialled.append('access:%s:%s:%s' % (blk['verb'], blk['resource'], blk.get('namespace', '')))
                raw = responses.get(sname)
                if isinstance(raw, dict):
                    raw = raw.get(blk.get('namespace'), raw.get(blk['resource']))   # one answer per element: by the namespace or the resource asked about, absent = no answer
                if isinstance(raw, Err):
                    data.setdefault(key, []).append(raw.value)
                elif raw is not None:
                    collected.append({'verb': blk['verb'], 'group': blk['group'], 'resource': blk['resource'], 'namespace': blk.get('namespace', ''), 'name': blk.get('name', ''), 'allowed': raw})
                continue
            path = tbi.jq(expr(step['path']), item) if expr(step['path']) else step['path']
            dialled.append(path)
            if sname not in responses:
                continue
            raw = responses[sname]
            if isinstance(raw, Err):
                assert step.get('continueOnError'), f'{sname} fails without continueOnError'
                data.setdefault(key, []).append(raw.value)
                continue
            data[sname] = raw
        if 'access' in step:
            data[sname] = collected   # a list, [] for an empty iterator
    return tbi.jq(ra['spec']['filter'], data), dialled


def chips_of(chart, out, ex):
    """The queue's chips as drawn: the open work, what is over, then All and Mine."""
    return [c for group in ('work', 'done', 'whose') for c in widget(chart, 'Listy', f'service-desk-chips-{group}', out, ex, f'chips ({group})')['dataSource']]


def widget(chart, kind, name, output, extras, label):
    return tbi.resolved_widget(chart, kind, name, output, extras, label)['spec']['widgetData']


def ids(items):
    return [i['resourceRefId'] for i in items]


def expect(f, what, got, want):
    if got != want:
        f.append(f'{what}: got {got!r}, want {want!r}')


def cond(t, s, r, message=''):
    c = {'type': t, 'status': s, 'reason': r, 'lastTransitionTime': '2026-11-13T06:00:00Z'}
    if message:
        c['message'] = message
    return c


def zr(name, ns='acme-retail', conditions=None, zid=None, zstatus=None, subject=None, raised_by=None,
       created='2026-11-13T09:00:00Z', updated=None, cfg='zendesk-acme', html_url=None, priority='normal',
       kind='Bug', description='The authn-crd composition reports Ready=False.', uid=None):
    md = {'name': name, 'namespace': ns, 'creationTimestamp': created}
    if uid is not None:
        md['uid'] = uid
    if raised_by:
        md['labels'] = {'krateo.io/raised-by': raised_by[0]}
        md['annotations'] = {'krateo.io/raised-by': raised_by[1]}
    st = {}
    if conditions is not None:
        st['conditions'] = conditions
    if zid is not None:
        st['id'] = zid
        st['url'] = f'https://acme-retail.zendesk.com/api/v2/requests/{zid}.json'
        st['created_at'] = '2026-11-13T09:32:00Z'
    if zstatus is not None:
        st['status'] = zstatus
    if updated:
        st['updated_at'] = updated
    if html_url:
        st['html_url'] = html_url
    return {'apiVersion': ZAPI, 'kind': 'ZendeskRequest', 'metadata': md,
            'spec': {'configurationRef': {'name': cfg, 'namespace': ns}, 'subject': subject or f'Subject of {name}',
                     'description': description, 'priority': priority, 'kind': kind, 'krateo_reference': name},
            'status': st}


FILED = [cond('Ready', 'True', 'Available'), cond('Synced', 'True', 'ReconcileSuccess')]
UNREACHABLE = [cond('Ready', 'Unknown', 'ObserveFailed', 'get requests: 401 Unauthorized'),
               cond('Synced', 'False', 'ReconcileError', 'observe failed')]

# THE DOCUMENTED REASON TABLE, one case per row: krateo-blueprints/krateo-zendesk-kog docs/api.md,
# "Conditions a reader can key on" (PR #11, measured in the zendesk-kog 0.2.0 end-to-end run). The
# reasons are not zendesk-kog's own: Available, Creating, ObserveFailed and ReconcileError are
# provider-runtime's, set by rest-dynamic-controller; CorrelationTokenMissing is oasgen-provider's
# `dispatch` verb. A reason that changes with a rest-dynamic-controller or oasgen-provider release is
# changed HERE first, and the page (_zendesk.tpl, in both charts) follows.
#   (doc row, owner of the reasons, conditions, status.id, want state, pill label, pill colour, alert)
DOCUMENTED_REASONS = [
    ('filed and observed', 'rest-dynamic-controller',
     [cond('Ready', 'True', 'Available'), cond('Synced', 'True', 'ReconcileSuccess')], 48213,
     'filed', 'Open', 'slate', None),
    ('token expired or revoked (401), after filing', 'rest-dynamic-controller',
     [cond('Ready', 'Unknown', 'ObserveFailed', 'get requests: 401 Unauthorized'), cond('Synced', 'False', 'ReconcileError', 'observe failed')], 48190,
     'unreachable', 'Open', 'slate', 'warning'),
    ('token expired or revoked (401), before filing', 'rest-dynamic-controller',
     [cond('Ready', 'Unknown', 'ObserveFailed', 'get requests: 401 Unauthorized'), cond('Synced', 'False', 'ReconcileError', 'observe failed')], None,
     'unreachable', 'Not filed', 'gray', 'warning'),
    ('Zendesk refuses the filing (e.g. 422)', 'rest-dynamic-controller',
     [cond('Ready', 'False', 'Creating'), cond('Synced', 'False', 'ReconcileError', 'create request: 422 Unprocessable Entity: subject is too long')], None,
     'refused', 'Refused by the service desk', 'red', 'error'),
    # oasgen-provider#846: after an hour not Ready, Ready's REASON becomes CreateRefusedPersistently. By then
    # rest-dynamic-controller's retries are spent: bounded (REST_CONTROLLER_MAX_ERROR_RETRIES, default 5,
    # 1s..90s), counted over the object's lifetime, and once spent the resource is dropped with nothing
    # set (read at oasgen-provider 0.84.0, go/rest-dynamic-controller/main.go:194-196). So it is not the
    # same refused request still being worked: an operator must look (decided 2026-11-22).
    ('Zendesk kept refusing the filing for over an hour', 'rest-dynamic-controller (oasgen-provider#846)',
     [cond('Ready', 'False', 'CreateRefusedPersistently', 'the vendor has refused this create and the resource has not been Ready for 1h2m0s (last status 422): unexpected status: 422.'
                                                                  ' The in-cycle retry budget is spent, and the controller will try again on the next resync -- it has NOT stopped retrying'),
      cond('Synced', 'False', 'ReconcileError', 'create request: 422 Unprocessable Entity: subject is too long')], None,
     'stalled', 'Needs attention', 'red', 'error'),
    ('held: empty krateo_reference', 'oasgen-provider dispatch',
     [cond('Ready', 'False', 'CorrelationTokenMissing', 'krateo_reference is empty'), cond('Synced', 'True', 'ReconcileSuccess')], None,
     'held', 'Held', 'orange', 'warning'),
]

# The PORTAL'S OWN cases, which the documented table does not list: a request the provider has not
# looked at yet, and a reason nobody documented. An unknown reason is shown verbatim and never as
# progress — the safe direction when a provider release adds one.
PORTAL_CASES = [
    ('no conditions yet', [], None, 'filing', 'Filing…', 'orange', 'info'),
    ('no status at all', None, None, 'filing', 'Filing…', 'orange', 'info'),
    ('Ready=False/Creating, Synced=True', [cond('Ready', 'False', 'Creating'), cond('Synced', 'True', 'ReconcileSuccess')],
     None, 'filing', 'Filing…', 'orange', 'info'),
    # CreateRefusedPersistently needs attention whatever Synced says: the budget is gone either way.
    ('Ready=False/CreateRefusedPersistently, Synced=True', [cond('Ready', 'False', 'CreateRefusedPersistently'), cond('Synced', 'True', 'ReconcileSuccess')],
     None, 'stalled', 'Needs attention', 'red', 'error'),
    # THE MESSAGE IS NOT READ: a Creating condition whose message happens to say "ObserveFailed" or
    # "refused" is still filing.
    ('Ready=False/Creating whose message says ObserveFailed',
     [cond('Ready', 'False', 'Creating', 'ObserveFailed: refused, token expired')], None, 'filing', 'Filing…', 'orange', 'info'),
    ('Ready=False/QuotaExceeded2028', [cond('Ready', 'False', 'QuotaExceeded2028', 'quota')], None, 'other', 'QuotaExceeded2028', 'gray', 'warning'),
    ('Ready=True/SomethingElse', [cond('Ready', 'True', 'SomethingElse')], 48001, 'other', 'SomethingElse', 'gray', 'warning'),
    ('Ready=Unknown/Unexpected', [cond('Ready', 'Unknown', 'Unexpected')], None, 'other', 'Unexpected', 'gray', 'warning'),
]

STATES = [(row, conds, zid, st, pill, colour, alert) for row, _owner, conds, zid, st, pill, colour, alert in DOCUMENTED_REASONS] + PORTAL_CASES


def state_fixture(conds, zid):
    """A request in one of the STATES, with a Zendesk status of `open` once it has a number."""
    obj = zr('zr-a', conditions=conds, zid=zid, zstatus='open' if zid else None,
             html_url=f'https://acme-retail.zendesk.com/hc/requests/{zid}' if zid else None)
    if conds is None:
        obj['status'] = {}
    return obj


ZD_WORDS = [('new', 'New', 'slate'), ('open', 'Open', 'slate'), ('pending', 'Pending', 'orange'),
            ('hold', 'On-hold', 'orange'), ('solved', 'Solved', 'faint'), ('closed', 'Closed', 'faint')]


def queue(chart, items=None, err=None, state=None, username='ana.rossi@example.com'):
    extras = {'username': username}
    if state is not None:
        extras['state'] = state
    responses = {'requests': Err(err) if err else {'items': items or []}}
    out, _ = resolve(chart, 'zendesk-requests', responses, extras)
    return out, extras


def detail(chart, obj=None, err=None, name='zr-a', ns='acme-retail'):
    extras = {'name': name, 'namespace': ns}
    responses = {'request': Err(err) if err else obj}
    out, dialled = resolve(chart, 'zendesk-request', responses, extras)
    return out, extras, dialled


def check_state_mapping(chart):
    f = []
    for label, conds, zid, state, pill, colour, alert in STATES:
        obj = state_fixture(conds, zid)
        out, ex = queue(chart, [obj], state='all')
        rows = out.get('rows') or []
        expect(f, f'{label}: one row', len(rows), 1)
        if rows:
            expect(f, f'{label}: queue pill', (rows[0]['label'], rows[0]['color']), (pill, colour))
            if state != 'filing':
                expect(f, f'{label}: not drawn as progress', rows[0]['label'] == 'Filing…', False)
        cells = widget(chart, 'Table', 'service-desk-requests', out, ex, f'queue table ({label})')['dataSource']
        tag = [c for c in cells[0] if c['valueKey'] == 'status'][0] if cells else {}
        expect(f, f'{label}: the table draws the RA pill', (tag.get('stringValue'), tag.get('color')), (pill, colour))
        d, dex, _ = detail(chart, obj)
        expect(f, f'{label}: detail pill = queue pill', (d['pill']['label'], d['pill']['color']), (pill, colour))
        expect(f, f'{label}: detail alert', d['alert'].get('type') if d['alert'].get('show') else None, alert)
    # The six Zendesk statuses, verbatim, in their colours.
    for zs, word, colour in ZD_WORDS:
        out, _ = queue(chart, [zr('zr-a', conditions=FILED, zid=1, zstatus=zs)], state='all')
        expect(f, f'status {zs}', (out['rows'][0]['label'], out['rows'][0]['color']), (word, colour))
    out, _ = queue(chart, [zr('zr-a', conditions=FILED, zid=1, zstatus='escalated')], state='all')
    expect(f, 'a Zendesk status outside the six is shown as itself', (out['rows'][0]['label'], out['rows'][0]['color']), ('escalated', 'gray'))
    return f


def mixed():
    me = ('ana.rossi-example.com', 'ana.rossi@example.com')
    return [
        zr('zr-filing', conditions=[], raised_by=me, created='2026-11-13T09:59:00Z'),
        zr('zr-new', conditions=FILED, zid=48236, zstatus='new', updated='2026-11-13T09:50:00Z'),
        zr('zr-open', conditions=FILED, zid=48213, zstatus='open', updated='2026-11-13T09:40:00Z', raised_by=me),
        zr('zr-pending', ns='tern-logistics', cfg='zendesk-tern', conditions=UNREACHABLE, zid=48190, zstatus='pending',
           updated='2026-11-12T08:00:00Z'),
        zr('zr-hold', conditions=FILED, zid=48102, zstatus='hold', updated='2026-11-11T08:00:00Z'),
        zr('zr-solved', conditions=FILED, zid=47988, zstatus='solved', updated='2026-11-08T08:00:00Z', raised_by=me),
        zr('zr-closed', conditions=FILED, zid=47001, zstatus='closed', updated='2026-11-01T08:00:00Z'),
    ]


def check_chips(chart):
    f = []
    out, ex = queue(chart, mixed())
    expect(f, 'no ?state= selects Active', out['state'], 'active')
    expect(f, 'Active hides Solved and Closed, keeps Filing', [r['name'] for r in out['rows']],
           ['zr-filing', 'zr-new', 'zr-open', 'zr-pending', 'zr-hold'])
    # The Solved chip counts requests whose status is Solved, whatever their date, like Closed: the status chips add up to the requests that have a status.
    expect(f, 'counts', out['counts'], {'active': 5, 'all': 7, 'new': 1, 'open': 1, 'pending': 1, 'hold': 1,
                                        'solved': 1, 'closed': 1, 'attention': 0, 'mine': 3})
    chips = chips_of(chart, out, ex)
    expect(f, 'chip order and words', [c['label'] for c in chips],
           ['Active', 'New', 'Open', 'Pending', 'On-hold', 'Need attention', 'Solved', 'Closed', 'All', 'Mine'])
    expect(f, 'Active is the selected chip', [c['label'] for c in chips if c['active']], ['Active'])
    expect(f, 'chip routes', chips[4]['route'], '/service-desk?state=hold')
    out, _ = queue(chart, mixed(), state='all')
    expect(f, 'All, newest change first', [r['name'] for r in out['rows']],
           ['zr-filing', 'zr-new', 'zr-open', 'zr-pending', 'zr-hold', 'zr-solved', 'zr-closed'])
    out, _ = queue(chart, mixed(), state='pending')
    expect(f, 'a status chip', [r['name'] for r in out['rows']], ['zr-pending'])
    out, _ = queue(chart, mixed(), state='mine')
    expect(f, 'Mine is every status the caller raised', [r['name'] for r in out['rows']], ['zr-filing', 'zr-open', 'zr-solved'])
    expect(f, 'Raised by shows the identity verbatim', out['rows'][0]['raisedBy'], 'ana.rossi@example.com')
    out, _ = queue(chart, mixed(), state='mine', username='marco.bianchi@example.com')
    expect(f, 'Mine for someone who raised nothing', (out['rows'], out['emptyTitle']), ([], 'You haven’t raised a request here.'))
    out, _ = queue(chart, mixed(), state='mine', username='')
    expect(f, 'Mine without an identity matches nothing (an unlabelled request is nobody\'s)', out['rows'], [])
    out, ex = queue(chart, mixed(), state='bogus')
    expect(f, 'a ?state= that is not one', (out['stateValid'], out['rows'], out['emptyTitle']), (False, [], 'That is not a request status'))
    root = widget(chart, 'Flex', 'page-service-desk', out, ex, 'root (bogus state)')
    card = widget(chart, 'Card', 'service-desk-list-card', out, ex, 'list card (bogus state)')
    expect(f, 'a bogus state still draws chips and says so', (ids(root['items']), ids(card['items'])),
           (['service-desk-header', 'service-desk-unreachable', 'service-desk-toolbar', 'service-desk-active-search', 'service-desk-stats', 'service-desk-main'], ['service-desk-state-chips', 'service-desk-empty']))
    return f


def check_dashboard(chart):
    """The /incidents layout: the range, the five figures, the cards or the table, the charts."""
    f = []
    now = tbi.one_clock('SERVICE_DESK_NOW')
    ago = lambda h: (now - datetime.timedelta(hours=h)).strftime('%Y-%m-%dT%H:%M:%SZ')
    items = [
        zr('zr-new', conditions=FILED, zid=101, zstatus='new', created=ago(2), updated=ago(1), priority='urgent'),
        zr('zr-pend', conditions=FILED, zid=102, zstatus='pending', created=ago(30), updated=ago(20), priority='high',
           raised_by=('ana.rossi-example.com', 'ana.rossi@example.com')),
        zr('zr-ref', conditions=DOCUMENTED_REASONS[3][2], created=ago(3), priority='normal'),
        zr('zr-solved', conditions=FILED, zid=103, zstatus='solved', created=ago(24 * 9), updated=ago(5)),
        zr('zr-old', conditions=FILED, zid=104, zstatus='closed', created=ago(24 * 40), updated=ago(24 * 20)),
    ]
    for o in items:
        if o['status'].get('created_at'):
            o['status']['created_at'] = o['metadata']['creationTimestamp']
    out, ex = queue(chart, items)
    expect(f, 'the five figures', [(s_['title'], s_['value'], s_['caption'], s_['tone']) for s_ in widget(chart, 'Listy', 'service-desk-stats', out, ex, 'stats')['dataSource']],
           [('Active', '3', 'of 5 requests', 'active'), ('Pending in the service desk', '1', 'The support team is waiting for a reply', 'pending'),
            ('Need attention', '1', 'didn’t reach the service desk, or in a state the portal doesn’t know', 'attention'), ('Raised', '3', 'in the last 7 days', 'active'),
            ('Solved or closed', '1', 'solved or closed in the last 7 days', 'solved')])
    tiles = widget(chart, 'Listy', 'service-desk-stats', out, ex, 'stats')['dataSource']
    expect(f, 'every tile names its title and caption by catalog key, with the values the message needs',
           [(t_['titleKey'], t_['captionKey'], t_.get('captionParams')) for t_ in tiles],
           [('app.service-desk.stats-active.title', 'app.service-desk.stats-active.caption', {'total': 5}), ('app.service-desk.stats-pending-zendesk.title', 'app.service-desk.stats-pending.caption', None),
            ('app.service-desk.stats-attention.title', 'app.service-desk.stats-attention.caption', None), ('app.service-desk.stats-raised.title', 'app.service-desk.stats-opened.caption', {'range': '7d'}),
            ('app.service-desk.stats-solved-or-closed.title', 'app.service-desk.stats-solved.caption', {'range': '7d'})])
    expect(f, 'CONTROL: the Pending tile says whose reply it waits for, the old word is not there', [t_['title'] for t_ in tiles if t_['title'] == 'Pending'], [])
    pie = widget(chart, 'PieChart', 'service-desk-by-status', out, ex, 'by status')
    expect(f, 'the by-status legend lists the statuses that have a request, not the whole vocabulary (PieChart keeps every colorMap key in its legend)',
           (sorted(r['status'] for r in pie['data']), sorted(pie['colorMap'])), (['Closed', 'New', 'Pending', 'Refused by the service desk', 'Solved'],) * 2)
    expect(f, 'and a status keeps its colour', pie['colorMap'].get('Pending'), 'orange')
    full = widget(chart, 'PieChart', 'service-desk-by-status', {'byStatus': [{'status': k, 'statusKey': '', 'count': 1} for k in ('New', 'Open', 'Pending', 'On-hold', 'Solved', 'Closed', 'Filing…', 'Refused by the service desk', 'Held', 'Not filed')]}, ex, 'by status (every status)')
    expect(f, 'two statuses, two colours: no colour is shared in the donut', len(set(full['colorMap'].values())), len(full['colorMap']))
    expect(f, 'Closed and Solved are told apart by eye: gray beside violet, and the faint grey stands for no status of the donut', (full['colorMap']['Closed'], full['colorMap']['Solved'], 'faint' in full['colorMap'].values()), ('gray', 'violet', False))
    tpl = widget(chart, 'Listy', 'service-desk-stats', out, ex, 'stats')['itemTemplate']
    expect(f, 'the strip takes colour and border from the data (portal.tileDefs)', (tpl['color'], tpl.get('highlight')),
           ({'value': '{color}'}, '{highlight}'))
    expect(f, 'the tiles name their title and caption by the item\'s own catalog keys',
           (tpl.get('primaryTextKeyField'), tpl.get('subPrimaryTextKeyField'), tpl.get('subPrimaryTextParamsField')), ('titleKey', 'captionKey', 'captionParams'))
    expect(f, 'every tile carries both keys', [(bool(s_.get('titleKey')), bool(s_.get('captionKey'))) for s_ in out['stats']], [(True, True)] * 5)
    looks = lambda o: [(s_['title'], s_['value'], s_['color'], s_['highlight']) for s_ in o['stats']]
    expect(f, 'above 0, Pending and Need attention wear their pill colour, highlighted; Active, Raised and Solved neutral', looks(out),
           [('Active', '3', '', False), ('Pending in the service desk', '1', 'orange', True), ('Need attention', '1', 'red', True),
            ('Raised', '3', '', False), ('Solved or closed', '1', '', False)])
    calm, _ = queue(chart, [o for o in items if o['metadata']['name'] not in ('zr-pend', 'zr-ref')])
    expect(f, 'nobody waits and nothing refused: Pending and Need attention at 0, neutral and plain', looks(calm)[1:3],
           [('Pending in the service desk', '0', '', False), ('Need attention', '0', '', False)])
    ref = [o for o in items if o['metadata']['name'] == 'zr-ref'][0]
    three, _ = queue(chart, [dict(ref, metadata=dict(ref['metadata'], name=f'zr-ref{i}', uid=f'uid-ref{i}')) for i in range(3)])
    expect(f, 'Need attention at 3: red and highlighted', looks(three)[2], ('Need attention', '3', 'red', True))
    out30, _ = resolve(chart, 'zendesk-requests', {'requests': {'items': items}}, {'username': 'ana.rossi@example.com', 'range': '30d'})
    expect(f, '?range=30d widens Opened and Solved', [s_['value'] for s_ in out30['stats']][3:], ['4', '2'])
    expect(f, 'the trend: a point per day and series, the newest today',
           (len(out['trend']), sum(p_['v'] for p_ in out['trend'] if p_['series'] == 'Opened'), out['trendUnit']), (14, 3, 'day'))
    out24, _ = resolve(chart, 'zendesk-requests', {'requests': {'items': items}}, {'username': 'ana.rossi@example.com', 'range': '24h'})
    expect(f, '?range=24h: per hour', (len(out24['trend']), out24['trendUnit']), (48, 'hour'))
    for label, o, unit in (('7d', out, 'day'), ('24h', out24, 'hour')):
        bars = widget(chart, 'BarChart', 'service-desk-trend', o, ex, f'service-desk-trend ({label})')
        expect(f, f'{label}: the bars label {unit}s', bars['xTimeUnit'], unit)
        f += counts.problems(f'{label}: Requests opened and solved', bars, title='requests', colors={'Opened': 'blue', 'Solved': 'gray'},
                             resolve_rows=lambda rows, o=o, label=label: widget(chart, 'BarChart', 'service-desk-trend', dict(o, trend=rows), ex,
                                                                               f'service-desk-trend ({label}, counts)'))
    # The range and the view are URL-bound Segmented: the frontend writes the param and keeps every
    # other one, so the chart owns only the param, the options and the default (zendesk-requests' own).
    rng = widget(chart, 'Segmented', 'service-desk-range', {}, {}, 'range')
    expect(f, 'the range: ?range=, 24h 7d 30d, 7d when absent (as zendesk-requests reads it)',
           (rng['queryParam'], [o['value'] for o in rng['options']], rng['defaultValue']), ('range', ['24h', '7d', '30d'], '7d'))
    expect(f, 'the state chips keep the range and the view', [c['route'] for c in out30['chips']][:2],
           ['/service-desk?range=30d', '/service-desk?state=new&range=30d'])
    card = widget(chart, 'Card', 'service-desk-list-card', out, ex, 'list card')
    expect(f, 'cards by default', ids(card['items']), ['service-desk-state-chips', 'service-desk-cards'])
    cards = widget(chart, 'Listy', 'service-desk-cards', out, ex, 'cards')['dataSource']
    expect(f, 'a card per active request, newest change first', [c['name'] for c in cards], ['zr-new', 'zr-ref', 'zr-pend'])
    c0 = cards[0]
    expect(f, 'a card: the pill, kind and priority, the number and when', (c0['label'], c0['color'], c0['meta'], c0['foot'].split(' · ')[0], c0['markIcon']),
           ('New', 'slate', 'Bug · Urgent priority', '#101', ''))
    expect(f, 'a refused request is marked and not in the service desk yet', (cards[1]['markIcon'], cards[1]['foot'].split(' · ')[0]),
           ('fa-triangle-exclamation', 'not in the service desk yet'))
    expect(f, 'raised by, as recorded', 'raised by ana.rossi@example.com' in cards[2]['foot'], True)
    outT, _ = resolve(chart, 'zendesk-requests', {'requests': {'items': items}}, {'username': 'x', 'view': 'table'})
    exT = {'view': 'table'}
    expect(f, '?view=table: the table', ids(widget(chart, 'Card', 'service-desk-list-card', outT, exT, 'list card (table)')['items']),
           ['service-desk-state-chips', 'service-desk-requests'])
    view = widget(chart, 'Segmented', 'service-desk-view', {}, exT, 'view')
    expect(f, 'the view: "Summary" and "Full list" on ?view=, Summary when absent',
           (view['queryParam'], [(o['value'], o['label']) for o in view['options']], view['defaultValue']),
           ('view', [('summary', 'Summary'), ('table', 'Full list')], 'summary'))
    expect(f, 'zendesk-requests no longer builds view or range routes', ('viewChips' in outT, 'rangeChips' in outT), (False, False))
    expect(f, 'by status, largest first', [(b['status'], b['count']) for b in widget(chart, 'PieChart', 'service-desk-by-status', out, ex, 'by status')['data']],
           [('Closed', 1), ('New', 1), ('Pending', 1), ('Refused by the service desk', 1), ('Solved', 1)])
    expect(f, 'active by priority, Urgent first, none left out', [(b['name'], b['count'], b['percent']) for b in out['byPriority']],
           [('Urgent', '1', 100), ('High', '1', 100), ('Normal', '1', 100)])
    expect(f, 'waiting for your reply: the Pending ones, a row opens it', [(w_['name'], w_['href']) for w_ in out['waiting']],
           [('Subject of zr-pend', '/service-desk/acme-retail/zr-pend')])
    expect(f, 'the side shows priority and waiting while there are any', ids(widget(chart, 'Flex', 'service-desk-side', out, ex, 'side')['items']),
           ['service-desk-by-status-card', 'service-desk-trend-card', 'service-desk-by-priority-card', 'service-desk-waiting-card'])
    wc = widget(chart, 'Card', 'service-desk-waiting-card', out, ex, 'waiting card')
    expect(f, 'the side card is Pending in the service desk (never the product name), its list and then the note', (wc['title'], wc['titleKey'], ids(wc['items'])),
           ('Pending in the service desk', 'app.service-desk.cards.pending-zendesk', ['service-desk-waiting', 'service-desk-waiting-note']))
    wn = widget(chart, 'Paragraph', 'service-desk-waiting-note', out, ex, 'waiting note')
    expect(f, 'the note says who the support team waits for and why the reply goes through somebody else', (wn['textKey'], 'Zendesk' in wn['text'], wn['text'].startswith('The support team is waiting for a reply.')), ('app.service-desk.cards.pending-waiting-note', False, True))
    expect(f, 'the note holds no sentence that turns false when replies are switched on', 'Replies are not shown' in wn['text'], False)
    rl = widget(chart, 'Paragraph', 'service-desk-range-label', out, ex, 'range label')
    expect(f, 'the range label reads Raised in the last', (rl['text'], rl['textKey']), ('Raised in the last', 'app.service-desk.toolbar.range-label-raised'))
    quiet, qex = queue(chart, [items[3]])
    expect(f, 'and not without', ids(widget(chart, 'Flex', 'service-desk-side', quiet, qex, 'side (quiet)')['items']),
           ['service-desk-by-status-card', 'service-desk-trend-card'])
    # THE TILE AND ITS CHIP COUNT THE SAME SET. A request that never reached Zendesk because its organisation cannot be read
    # ("Not filed", no Zendesk number) needs attention; one with a last known status does not (it is in Zendesk, only stale);
    # a stalled request counts in both (the chip once left it out while the tile counted it).
    STALLED = [cond('Ready', 'False', 'CreateRefusedPersistently'), cond('Synced', 'True', 'ReconcileSuccess')]
    def figures(objs):
        o, _ = queue(chart, objs)
        tile = [t['value'] for t in o['stats'] if t['title'] == 'Need attention'][0]
        listed = [r['name'] for r in queue(chart, objs, state='attention')[0]['rows']]
        return tile, sorted(listed)
    expect(f, 'Not filed while Zendesk cannot be reached: counted in the tile and listed at the chip',
           figures([zr('zr-nf', conditions=UNREACHABLE)]), ('1', ['zr-nf']))
    expect(f, 'unreachable with a last known Zendesk status: in Zendesk, not counted',
           figures([zr('zr-lk', conditions=UNREACHABLE, zid=48190, zstatus='pending')]), ('0', []))
    expect(f, 'stalled: the chip lists what the tile counts',
           figures([zr('zr-st', conditions=STALLED)]), ('1', ['zr-st']))
    expect(f, 'filed and well: neither',
           figures([zr('zr-ok', conditions=FILED, zid=1, zstatus='open')]), ('0', []))
    expect(f, 'Need attention: refused, held or unknown, at its own chip',
           ([r['name'] for r in queue(chart, items, state='attention')[0]['rows']], queue(chart, [items[0]], state='attention')[0]['emptyTitle']),
           (['zr-ref'], 'No request needs attention.'))
    tiles = widget(chart, 'Listy', 'service-desk-stats', out, ex, 'stats')
    expect(f, 'the tiles navigate to their route', tiles['itemTemplate'].get('navigateTo'), '{route}')
    tx = {'username': 'x', 'state': 'pending', 'range': '30d', 'view': 'table', 'q': 'subject'}
    outx, _ = resolve(chart, 'zendesk-requests', {'requests': {'items': items}}, tx)
    chip = {c['label']: c['route'] for c in outx['chips']}
    expect(f, 'a state tile routes as its state chip (q, view and range kept), the Solved tile to the solved-or-closed list it counts; Raised is a total, not a link',
           [(t['title'], t['route']) for t in outx['stats']],
           [('Active', chip['Active']), ('Pending in the service desk', chip['Pending']), ('Need attention', chip['Need attention']),
            ('Raised', ''), ('Solved or closed', '/service-desk?state=resolved&range=30d&view=table&q=subject')])
    expect(f, 'the routes keep every param', chip['Need attention'], '/service-desk?state=attention&range=30d&view=table&q=subject')
    expect(f, 'a state at 0 is still a link', [t['route'] for t in queue(chart, [items[0]])[0]['stats'] if t['title'] == 'Need attention'],
           ['/service-desk?state=attention'])
    for err in (DENIED, NOT_SERVED, BROKEN):
        expect(f, 'an unavailable or denied read is never a link', {t['route'] for t in queue(chart, err=err)[0]['stats']}, {''})
    # The chips' state, the figures' range, summary or full list, the search, and where a request came from.
    expect(f, 'the root names its filter keys', chart.get('Flex', 'page-service-desk')['metadata']['annotations'].get('krateo.io/filter-keys'), 'state,range,view,q,origin')
    expect(f, 'the header has no subtitle', 'subtitle' in chart.get('PageHeader', 'service-desk-header')['spec']['widgetData'], False)
    return f


def check_full_list_shows_all(chart):
    """Full list is every request unless a state was picked; Summary keeps Active as its default."""
    f = []
    now = tbi.one_clock('SERVICE_DESK_NOW')
    ago = lambda h: (now - datetime.timedelta(hours=h)).strftime('%Y-%m-%dT%H:%M:%SZ')
    items = [zr('zr-new', conditions=FILED, zid=101, zstatus='new', created=ago(2), updated=ago(1)),
             zr('zr-solved', conditions=FILED, zid=103, zstatus='solved', created=ago(24 * 9), updated=ago(5)),
             zr('zr-old', conditions=FILED, zid=104, zstatus='closed', created=ago(24 * 40), updated=ago(24 * 20))]
    for o in items:
        if o['status'].get('created_at'):
            o['status']['created_at'] = o['metadata']['creationTimestamp']
    res = lambda extras: resolve(chart, 'zendesk-requests', {'requests': {'items': items}}, dict({'username': 'x'}, **extras))[0]
    act = lambda o: [c['label'] for c in o['chips'] if c['active']]
    shown = lambda o: len(o['rows'])
    out = res({'view': 'table'})
    expect(f, 'Full list with no ?state shows every request', (out['state'], shown(out)), ('all', 3))
    expect(f, 'Full list with no ?state: All is the active chip', act(out), ['All'])
    out = res({})
    expect(f, 'Summary with no ?state still defaults to Active', (out['state'], shown(out), act(out)), ('active', 1, ['Active']))
    out = res({'view': 'table', 'state': 'resolved', 'range': '30d'})
    expect(f, 'Full list with ?state=resolved (the Solved tile): solved and closed, both inside 30d, no chip is active', (shown(out), act(out)), (2, []))
    out = res({'view': 'table', 'state': 'solved', 'range': '30d'})
    expect(f, 'Full list with ?state=solved (the Solved chip): only the solved one, and the chip is active', (shown(out), act(out)), (1, ['Solved']))
    # The view Segmented keeps ?state across the switch: an explicit state applies on both views.
    out_s = res({'state': 'solved', 'range': '30d'})
    expect(f, 'an explicit state applies on the Summary too', (shown(out_s), act(out_s)), (1, ['Solved']))
    out = res({'view': 'table', 'state': 'active'})
    expect(f, 'Full list with ?state=active: Active applies and is active', (shown(out), act(out)), (1, ['Active']))
    expect(f, 'Full list -> Summary keeps ?state=active: the Summary default, the same requests',
           (shown(res({'state': 'active'})), shown(res({}))), (1, 1))
    chips = {c['label']: c['route'] for c in res({'view': 'table'})['chips']}
    expect(f, 'Full list: the Active chip names its state, the All chip is the default and leaves it out',
           (chips['Active'], chips['All']), ('/service-desk?state=active&view=table', '/service-desk?view=table'))
    return f


def check_solved_in_range(chart):
    f = []
    now = tbi.one_clock('SERVICE_DESK_NOW')
    ago = lambda h: (now - datetime.timedelta(hours=h)).strftime('%Y-%m-%dT%H:%M:%SZ')
    items = [
        zr('zr-s-new', conditions=FILED, zid=1, zstatus='solved', updated=ago(5)),
        zr('zr-c-new', conditions=FILED, zid=2, zstatus='closed', updated=ago(30)),
        zr('zr-s-20d', conditions=FILED, zid=3, zstatus='solved', updated=ago(24 * 20)),
        zr('zr-c-40d', conditions=FILED, zid=4, zstatus='closed', updated=ago(24 * 40)),
        zr('zr-s-noat', conditions=FILED, zid=5, zstatus='solved'),  # no updated_at: no time to place it
        zr('zr-open', conditions=FILED, zid=6, zstatus='open', updated=ago(1)),
    ]
    for rng, want in (('24h', ['zr-s-new']), (None, ['zr-s-new', 'zr-c-new']), ('30d', ['zr-s-new', 'zr-c-new', 'zr-s-20d'])):
        ex = {'username': 'x', 'state': 'resolved', **({'range': rng} if rng else {})}
        out, _ = resolve(chart, 'zendesk-requests', {'requests': {'items': items}}, ex)
        tile = {t['title']: t['value'] for t in widget(chart, 'Listy', 'service-desk-stats', out, ex, 'stats')['dataSource']}['Solved or closed']
        chips_ = {c['label']: c['count'] for c in chips_of(chart, out, ex)}
        cards = [c['name'] for c in widget(chart, 'Listy', 'service-desk-cards', out, ex, 'cards')['dataSource']]
        table = widget(chart, 'Table', 'service-desk-requests', out, {**ex, 'view': 'table'}, 'table')['dataSource']
        subjects = [{c['valueKey']: c.get('stringValue') for c in row}['subject'] for row in table]
        expect(f, f'{rng or "7d"}: Solved figure == cards == table rows, solved or closed in the range',
               (tile, cards, subjects), (str(len(want)), want, [f'Subject of {n}' for n in want]))
        # THE CHIPS ARE NOT WINDOWED AND NONE COUNTS A REQUEST TWICE: Solved is the solved ones, Closed the closed ones, whatever their date.
        expect(f, f'{rng or "7d"}: the status chips count each request once, in no window, and add up to the requests that have a status',
               ({k: v for k, v in out['counts'].items() if k not in ('all', 'active', 'mine', 'attention')}, chips_['Solved'] + chips_['Closed'] + chips_['Open'], out['counts']['all']),
               ({'new': 0, 'open': 1, 'pending': 0, 'hold': 0, 'solved': 3, 'closed': 2}, 6, 6))
    out, ex = queue(chart, [items[2], items[3], items[5]], state='resolved')
    card = widget(chart, 'Card', 'service-desk-list-card', out, ex, 'list card (none solved in range)')
    expect(f, 'none solved in the range: 0, the empty sentence says the range',
           ({t['title']: t['value'] for t in out['stats']}['Solved or closed'], ids(card['items']), out['emptyTitle'], out['emptyText']),
           ('0', ['service-desk-state-chips', 'service-desk-empty'], 'No request solved or closed in the last 7 days.',
            'Requests solved or closed earlier are under a longer range, or All.'))
    return f


def check_tiles_match_bars(chart):
    """One word on a page, one number: the Raised and Solved or closed tiles count exactly the days (or hours) the chart draws,
    from the start of its first bucket, so the bars add up to the tiles. Requests are placed on the window's edges."""
    f = []
    now = tbi.one_clock('SERVICE_DESK_NOW')
    at = lambda t: datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    for rng, size, n in (('24h', 3600, 24), ('7d', 86400, 7), ('30d', 86400, 30)):
        start = int(now.timestamp() // size) * size - (n - 1) * size
        end = start + n * size
        # (name, raised, updated): the first second of the window, the first hours of it, the middle, now,
        # and one second BEFORE the window (the rolling "now minus n days" used to count it), one after its end.
        places = [('first-second', start), ('first-hours', start + min(size, 7200) // 2), ('middle', start + n * size // 2),
                  ('last-second', end - 1), ('just-before', start - 1), ('long-before', start - size), ('after-end', end)]
        items = []
        for name, t in places:
            items.append(zr('zr-r-' + name, conditions=FILED, zid=len(items) + 1, zstatus='open', created=at(t)))
            items.append(zr('zr-s-' + name, conditions=FILED, zid=len(items) + 1, zstatus='solved', created='2026-01-01T00:00:00Z', updated=at(t)))
        for o in items:
            if o['status'].get('created_at'):
                o['status']['created_at'] = o['metadata']['creationTimestamp']
        ex = {'username': 'x', **({'range': rng} if rng != '7d' else {})}
        out, _ = resolve(chart, 'zendesk-requests', {'requests': {'items': items}}, ex)
        tiles = {t['title']: int(t['value']) for t in out['stats']}
        bars = {sr: sum(p_['v'] for p_ in out['trend'] if p_['series'] == sr) for sr in ('Opened', 'Solved')}
        want = len([1 for name, t in places if start <= t < end])
        expect(f, f'{rng}: Raised tile == bars == the requests placed inside the window', (tiles['Raised'], bars['Opened']), (want, want))
        expect(f, f'{rng}: Solved or closed tile == bars == the requests placed inside the window', (tiles['Solved or closed'], bars['Solved']), (want, want))
        # The first bucket holds the request from the first hours of the window; the one a second before it is in no bar and no tile.
        first = [p_['v'] for p_ in out['trend'] if p_['series'] == 'Opened'][:1]
        expect(f, f'{rng}: the first bucket has the first-second and first-hours requests', first, [2])
        ex2 = {**ex, 'state': 'resolved'}
        out2, _ = resolve(chart, 'zendesk-requests', {'requests': {'items': items}}, ex2)
        expect(f, f'{rng}: the Solved or closed list is the tile\'s number',
               len(widget(chart, 'Listy', 'service-desk-cards', out2, ex2, 'cards')['dataSource']), want)
    return f


def check_search(chart):
    f = []
    items = [zr('zr-new', conditions=FILED, zid=101, zstatus='new', priority='urgent'),
             zr('zr-pend', conditions=FILED, zid=102, zstatus='pending', subject='VPN access for the new office',
                raised_by=('ana.rossi-example.com', 'ana.rossi@example.com')),
             zr('zr-solved', conditions=FILED, zid=103, zstatus='solved', subject='VPN certificate expired')]
    ask = lambda st=None, q=None: resolve(chart, 'zendesk-requests', {'requests': {'items': items}},
                                         dict({'username': 'ana.rossi@example.com'}, **({'state': st} if st else {}), **({'q': q} if q is not None else {})))[0]
    out = ask(q=' vpn ')
    expect(f, 'subject, case-insensitive, trimmed; the chip still applies', (out['q'], [r['name'] for r in out['rows']]), ('vpn', ['zr-pend']))
    expect(f, 'the counts and figures follow it', (out['counts']['all'], out['counts']['active'], [s_['value'] for s_ in out['stats']][:3]),
           (2, 1, ['1', '1', '0']))
    expect(f, 'by Zendesk number and by raiser too', ([r['name'] for r in ask(q='101')['rows']], [r['name'] for r in ask('all', 'ana.rossi')['rows']]),
           (['zr-new'], ['zr-pend']))
    expect(f, 'every route keeps it', [c['route'] for c in out['chips']][:2], ['/service-desk?q=vpn', '/service-desk?state=new&q=vpn'])
    prompt = urllib.parse.parse_qs(out['askHref'].partition('?')[2])['ask'][0]
    expect(f, 'the prompt names it', prompt.startswith('Go through my organization’s service desk requests (active requests) matching the search "vpn": 1 in view'), True)
    none = ask(q='zzz')
    expect(f, 'nothing matches: said, never "no requests yet"', (none['emptyTitle'], none['emptyText']), ('No request matches "zzz".', 'Clear the search to see every request.'))
    bar = chart.get('Row', 'service-desk-toolbar')['spec']['widgetData']
    expect(f, 'the toolbar: the range left, the search in a quarter (as on /marketplace), stacked when narrow',
           [(i['resourceRefId'], i['size'], i['xs']) for i in bar['items']], [('service-desk-range-group', 18, 24), ('service-desk-search-wrap', 6, 24)])
    expect(f, 'the search wrap holds the search', ids(chart.get('Flex', 'service-desk-search-wrap')['spec']['widgetData']['items']), ['service-desk-search'])
    search = chart.get('Input', 'service-desk-search')['spec']
    expect(f, 'the search writes ?q= on Enter, at the standard size', (search['widgetData']['queryParam'], search['widgetData']['size'], search['keyExtras']),
           ('q', 'middle', ['state', 'range', 'view', 'q', 'origin']))
    return f


def check_unreachable_warning(chart):
    f = []
    items = mixed() + [zr('zr-other-cfg', ns='tern-logistics', cfg='zendesk-tern-eu', conditions=UNREACHABLE)]
    out, ex = queue(chart, items, state='all')
    expect(f, 'one warning', out['unreachable']['show'], True)
    expect(f, 'it names each organisation, telling two configurations in one namespace apart',
           out['unreachable']['titleParams'], {'count': 2, 'first': 'tern-logistics (zendesk-tern)', 'last': 'tern-logistics (zendesk-tern-eu)'})
    pending = [r for r in out['rows'] if r['name'] == 'zr-pending'][0]
    expect(f, 'no per-row mark: the row keeps its last known status', pending['label'], 'Pending')
    root = widget(chart, 'Flex', 'page-service-desk', out, ex, 'root (unreachable)')
    expect(f, 'the warning sits above everything but the header', ids(root['items']), ['service-desk-header', 'service-desk-unreachable', 'service-desk-toolbar', 'service-desk-active-search', 'service-desk-stats', 'service-desk-main'])
    alert = widget(chart, 'Alert', 'service-desk-unreachable', out, ex, 'unreachable alert')
    expect(f, 'the alert is a warning', alert['type'], 'warning')
    out, ex = queue(chart, [zr('zr-a', conditions=UNREACHABLE, zid=48190, zstatus='pending')], state='all')
    expect(f, 'one organisation', out['unreachable']['titleParams'], {'count': 1, 'first': '', 'last': 'acme-retail'})
    out, ex = queue(chart, [zr('zr-a', conditions=FILED, zid=1, zstatus='open')])
    root = widget(chart, 'Flex', 'page-service-desk', out, ex, 'root (healthy)')
    expect(f, 'nothing marks the healthy case', 'service-desk-unreachable' in ids(root['items']), False)
    return f


def check_failures_are_not_an_empty_queue(chart):
    f = []
    seen = set()
    for label, err, want_key, absent in [
            ('kind not served', NOT_SERVED, 'app.service-desk.unavailable-absent.title', True),
            ('kind not served, as a string', 'the server could not find the requested resource', 'app.service-desk.unavailable-absent.title', True),
            ('denied', DENIED, 'app.service-desk.unavailable-denied.title', False),
            ('denied, as a string', '403 Forbidden', 'app.service-desk.unavailable-denied.title', False),
            ('failed', BROKEN, 'app.service-desk.unavailable-failed.title', False)]:
        out, ex = queue(chart, err=err)
        root = widget(chart, 'Flex', 'page-service-desk', out, ex, f'root ({label})')
        expect(f, f'{label}: the sentence replaces chips and table', ids(root['items']), ['service-desk-header', 'service-desk-unavailable'])
        res = widget(chart, 'Result', 'service-desk-unavailable', out, ex, f'unavailable ({label})')
        expect(f, f'{label}: title, by catalog key', res['titleKey'], want_key)
        seen.add(res['titleKey'])
        if label == 'failed':
            expect(f, 'failed: the body names the class of the failure by a catalog word, never the raw cause', (res['subTitleKey'], res['subTitleParams']),
                   ('app.service-desk.unavailable-failed-reason.body', {'reason': out['unavailableReason']}))
            expect(f, 'failed: the class is one the message selects on (failed falls to its other branch)', out['unavailableReason'] in ('denied', 'timeout', 'unreachable', 'notfound', 'failed'), True)
        head = widget(chart, 'PageHeader', 'service-desk-header', out, ex, f'header ({label})')
        expect(f, f'{label}: Raise a request is never taken away', 'service-desk-raise' in ids(head['items']), True)
        raise_btn = widget(chart, 'Button', 'service-desk-raise', out, ex, f'raise ({label})')
        expect(f, f'{label}: Raise a request is disabled only where nothing can be raised, with its reason',
               (raise_btn['disabled'], raise_btn['disabledReasonKey']), (absent, 'app.service-desk.raise.disabled'))
        expect(f, f'{label}: Ask Agentiko stays', 'service-desk-ask-agentiko' in ids(head['items']), True)
        expect(f, f'{label}: no empty-queue sentence', out['emptyTitle'], '')
        ask = widget(chart, 'Button', 'service-desk-ask-agentiko', out, ex, f'ask ({label})')
        prompt = urllib.parse.unquote(ask['actions']['navigate'][0]['path'].split('ask=')[1])
        expect(f, f'{label}: the prompt asks about the error', 'could not be read' in prompt, True)
    expect(f, 'the three failures are worded distinctly', len(seen), 3)
    out, _ = queue(chart, err=BROKEN)
    expect(f, 'a failed read says its class, never the backend text', ('the read timed out' in out['unavailable']['subTitle'], 'etcdserver' in out['unavailable']['subTitle']), (True, False))
    return f


def check_empty_queue(chart):
    f = []
    out, ex = queue(chart, [])
    root = widget(chart, 'Flex', 'page-service-desk', out, ex, 'root (empty)')
    card = widget(chart, 'Card', 'service-desk-list-card', out, ex, 'list card (empty)')
    expect(f, 'the chips stay, at 0, over the first-request sentence and the Raise a request button', (ids(root['items']), ids(card['items'])),
           (['service-desk-header', 'service-desk-toolbar', 'service-desk-active-search', 'service-desk-stats', 'service-desk-main'],
            ['service-desk-state-chips', 'service-desk-first', 'service-desk-raise']))
    res = widget(chart, 'Result', 'service-desk-first', out, ex, 'first')
    expect(f, 'first-request title, by catalog key', (res['title'], res['titleKey']), ('No requests yet', 'app.service-desk.first.title'))
    expect(f, 'it says where a request goes', ('filed with the service desk' in res['subTitle'], res['subTitleKey']), (True, 'app.service-desk.first.body'))
    btn = widget(chart, 'Button', 'service-desk-raise', out, ex, 'raise (empty)')
    expect(f, 'the empty queue carries an enabled Raise a request', (btn['label'], btn['disabled']), ('Raise a request', False))
    out2, ex2 = queue(chart, [zr('zr-s', conditions=FILED, zid=1, zstatus='solved')])
    card2 = widget(chart, 'Card', 'service-desk-list-card', out2, ex2, 'list card (a chip with none, requests exist)')
    expect(f, 'a chip with none is not the first-request state', ids(card2['items']), ['service-desk-state-chips', 'service-desk-empty'])
    head = widget(chart, 'PageHeader', 'service-desk-header', out, ex, 'header (empty)')
    expect(f, 'header actions', ids(head['items']), ['service-desk-ask-agentiko', 'service-desk-raise'])
    out, _ = queue(chart, [zr('zr-s', conditions=FILED, zid=1, zstatus='solved')])
    expect(f, 'Active empty but requests exist', (out['emptyTitle'], 'Choose All' in out['emptyText']), ('No active requests.', True))
    return f


def configs(*pairs):
    return {'items': [{'apiVersion': ZCFG, 'kind': 'ZendeskRequestConfiguration',
                       'metadata': {'name': n, 'namespace': ns},
                       # The served v1alpha1 spec (the demo cluster, zendesk-kog 0.2.2): authentication.bearer.tokenRef only.
                       'spec': {'authentication': {'bearer': {'tokenRef': {'name': 'zendesk-request-token', 'namespace': ns, 'key': 'token'}}}}}
                      for ns, n in pairs]}


def raise_ctx(chart, resp, username='ana.rossi@example.com'):
    extras = {'username': username}
    out, _ = resolve(chart, 'request-raise-context', {'configs': resp}, extras)
    return out, extras


def check_raise_context(chart):
    f = []
    for label, resp, has_form, title in [
            ('none', configs(), False, 'No service desk configuration for your organization. Ask an administrator.'),
            ('kind not served', Err(NOT_SERVED), False, 'Requests cannot be raised on this cluster'),
            ('read failed', Err(BROKEN), False, 'Your organization’s service desk configuration could not be read'),
            ('one', configs(('acme-retail', 'zendesk-acme')), True, None),
            ('several', configs(('tern-logistics', 'zendesk-tern'), ('acme-retail', 'zendesk-acme')), True, None)]:
        out, ex = raise_ctx(chart, resp)
        root = widget(chart, 'Flex', 'page-request-new', out, {}, f'raise root ({label})')
        expect(f, f'{label}: page', ids(root['items']), ['request-new-header', 'request-new-form'] if has_form else ['request-new-header', 'request-new-unavailable'])
        hdr = widget(chart, 'PageHeader', ids(root['items'])[0], out, {}, f'raise header ({label})')
        if not has_form:
            res = widget(chart, 'Result', 'request-new-unavailable', out, {}, f'raise unavailable ({label})')
            expect(f, f'{label}: says why', res['title'], title)
            expect(f, f'{label}: says why by key, with the cause as a closed word', (res['titleKey'], res['subTitleKey'], res['subTitleParams']),
                   {'none': ('app.service-desk.raise-unavailable-none.title', 'app.service-desk.raise-unavailable-none.body', {}),
                    'kind not served': ('app.service-desk.unavailable-absent.title', 'app.service-desk.unavailable-absent.body', {}),
                    'read failed': ('app.service-desk.raise-unavailable-failed.title', 'app.service-desk.raise-unavailable-failed.body', {'reason': 'timeout'})}[label])
            continue
        schema = json.loads(out['stringSchema'])
        order = list(schema['properties'])
        want = (['organisation'] if label == 'several' else []) + ['subject', 'description', 'kind', 'priority']
        expect(f, f'{label}: field order', order, want)
        expect(f, f'{label}: every field up front', schema['required'], want)
        kind = schema['properties']['kind']
        expect(f, f'{label}: kind options', [(o['const'], o['title']) for o in kind['oneOf']],
               [('Bug', 'Something is broken'), ('FeatureRequest', 'A feature or change I’d like')])
        expect(f, f'{label}: kind enum beside oneOf, so today\'s Form submits a real value', kind['enum'], ['Bug', 'FeatureRequest'])
        prio = schema['properties']['priority']
        expect(f, f'{label}: priority', ([o['title'] for o in prio['oneOf']], prio['enum'], prio['default']),
               (['Low', 'Normal', 'High', 'Urgent'], ['low', 'normal', 'high', 'urgent'], 'normal'))
        expect(f, f'{label}: every priority has a hint', all(o.get('description') for o in prio['oneOf']), True)
        expect(f, f'{label}: no schema `format` on Description (a format is meaning, not a control)',
               'format' in schema['properties']['description'], False)
        # The presentation change refuses a field whose oneOf consts differ from its enum.
        for fld in [k for k in ('organisation', 'kind', 'priority') if k in schema['properties']]:
            node = schema['properties'][fld]
            expect(f, f'{label}: {fld} enum == the set of oneOf consts',
                   (sorted(node['enum']), len(node['enum']) == len(set(node['enum']))), (sorted(o['const'] for o in node['oneOf']), True))
        if label == 'several':
            org = schema['properties']['organisation']
            expect(f, 'several: options are namespace with the configuration under it, sorted',
                   [(o['const'], o['title'], o['description']) for o in org['oneOf']],
                   [('acme-retail/zendesk-acme', 'acme-retail', 'configuration zendesk-acme'),
                    ('tern-logistics/zendesk-tern', 'tern-logistics', 'configuration zendesk-tern')])
            expect(f, 'several: no default organisation', 'default' in org, False)
    return f


def stamp_tokens(value, at):
    """The frontend's click-time tokens (hooks/buildPayload.ts): `{now}` is the ISO instant of the send, `{unix}` its whole seconds, the same instant for both."""
    from datetime import datetime, timezone
    iso = datetime.fromtimestamp(at, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')
    return value.replace('{now}', iso).replace('{unix}', str(int(at))) if isinstance(value, str) and not value.startswith('${') else value


def frontend_body(form, values, served_kind='ZendeskRequest', at=1766400000):
    """The frontend's buildPayload: action payload < served ref payload < overrides, then {} pruned.
    The served create-ref payload carries an EMPTY metadata.name and namespace (snowplow Reference,
    no omitempty) — which is why name and namespace must be overrides."""
    action = form['actions']['rest'][0]
    body = copy.deepcopy(action.get('payload') or {})
    served = {'apiVersion': ZAPI if served_kind == 'ZendeskRequest' else GROUP + '/v1alpha1', 'kind': served_kind, 'metadata': {'name': '', 'namespace': ''}}

    def merge(a, b):
        for k, v in b.items():
            a[k] = merge(a.get(k) if isinstance(a.get(k), dict) else {}, v) if isinstance(v, dict) else v
        return a
    body = merge(body, served)
    for o in action.get('payloadToOverride') or []:
        e = expr(o['value'])
        v = tbi.jq(e, {'json': values}) if e is not None else stamp_tokens(o['value'], at)
        tgt = body
        keys = o['name'].split('.')
        for k in keys[:-1]:
            tgt = tgt.setdefault(k, {})
        tgt[keys[-1]] = v

    def prune(n):
        if isinstance(n, dict):
            return {k: prune(v) for k, v in n.items() if not (isinstance(v, dict) and not prune(v))}
        return n
    return prune(body)


def create_ref(chart, out, extras):
    """The create-request ref as snowplow resolves it: each resourcesRefsTemplate field is a literal or a
    jq over the apiRef output + extras (resourcesrefstemplate/resolve.go createResourceRef). Items in
    resourcesRefs.items are served as written."""
    spec = chart.get('Form', 'request-new')['spec']
    dic = dict(extras, **out)
    refs = [dict(i) for i in spec['resourcesRefs'].get('items') or []]
    for t in spec.get('resourcesRefsTemplate') or []:
        r = {}
        for k, v in t['template'].items():
            e = expr(v) if isinstance(v, str) else None
            r[k] = tbi.jq(e, dic) if e is not None else v
        refs.append(r)
    return next(r for r in refs if r['id'] == 'create-request')


def namespaced_requester_allowed(ref, can_create_in):
    """snowplow's `allowed` (resourcesrefs/resolve.go): rbac.UserCan with Namespace = ref.namespace. An
    empty namespace is the all-namespaces check, true only for a cluster-wide grant."""
    return ref.get('namespace', '') in can_create_in


def check_create_ref_is_in_the_target_namespace(chart):
    f = []
    values = {'subject': 's', 'description': 'd', 'kind': 'Bug', 'priority': 'low'}
    # A caller who may create requests in acme-retail only (no cluster-wide grant: the '' key is absent).
    grants = {'acme-retail'}
    out, ex = raise_ctx(chart, configs(('acme-retail', 'zendesk-acme')))
    form = widget(chart, 'Form', 'request-new', out, ex, 'form (one)')
    expect(f, 'the plain form keeps 6 rows', form['textareas'], [{'name': 'description', 'rows': 6}])
    ref = create_ref(chart, out, ex)
    body = frontend_body(form, values)
    expect(f, 'the ref names the namespace the body is created in', ref.get('namespace'), body['metadata'].get('namespace'))
    expect(f, 'a namespaced-only requester is allowed the ref (else the frontend finds no ref and sends nothing)',
           namespaced_requester_allowed(ref, grants), True)
    # Several organisations: the ref is checked against the first, sorted; the submit goes where chosen.
    out, ex = raise_ctx(chart, configs(('tern-logistics', 'zendesk-tern'), ('acme-retail', 'zendesk-acme')))
    ref = create_ref(chart, out, ex)
    expect(f, 'several: the ref has a namespace, never the cluster-wide check', bool(ref.get('namespace')), True)
    # No organisation (none): no form is drawn, and the page says why instead of a button that does nothing.
    out, ex = raise_ctx(chart, configs())
    root = widget(chart, 'Flex', 'page-request-new', out, {}, 'raise root (none)')
    expect(f, 'none: the form is not drawn, the unavailable result is', ids(root['items'])[-1], 'request-new-unavailable')
    return f


def check_empty_keys(chart):
    f = []
    cases = [('invalid', {'state': 'bogus'}, mixed()), ('mine', {'state': 'mine', 'username': 'nobody@example.test'}, mixed()),
             ('attention', {'state': 'attention'}, [zr('zr-ok', conditions=FILED, zid=1, zstatus='open')])]
    for kind, ex, items in cases:
        out, extras = queue(chart, items, state=ex.get('state'), username=ex.get('username', 'ana.rossi@example.com'))
        res = widget(chart, 'Result', 'service-desk-empty', out, extras, f'empty ({kind})')
        expect(f, f'{kind}: the sentence is named by key', (out['emptyKind'], res['titleKey'].startswith('app.service-desk.empty-')), (kind, True))
    out, extras = queue(chart, [zr('zr-s', conditions=FILED, zid=1, zstatus='solved')])
    res = widget(chart, 'Result', 'service-desk-empty', out, extras, 'empty (active, one solved)')
    expect(f, 'active empty with one request: its own body', (out['emptyKind'], res['subTitleKey']), ('active-one', 'app.service-desk.empty-active.body-one'))
    return f


def check_generic_prefill(chart):
    f = []
    cfg = configs(('acme-retail', 'zendesk-acme'))
    def ctx(**extras):
        ex = dict({'username': 'ana.rossi@example.com'}, **extras)
        return resolve(chart, 'request-raise-context', {'configs': cfg}, ex)[0], ex
    out, ex = ctx(subject='Request audit read access', body='I need audit read in namespace team-a.\nThanks')
    form = widget(chart, 'Form', 'request-new', out, ex, 'form (prefilled)')
    expect(f, '?subject= and ?body= pre-fill the form as plain text', form['initialValues'],
           {'subject': 'Request audit read access', 'description': 'I need audit read in namespace team-a.\nThanks'})
    out, ex = ctx(subject='  a\n<b>b</b>\t' + 'x' * 400, body='y' * 5000 + '\x07')
    iv = widget(chart, 'Form', 'request-new', out, ex, 'form (long)')['initialValues']
    expect(f, 'the subject is one line of at most 200 characters, markup left as text; the body at most 4000, no control characters',
           (len(iv['subject']), '\n' in iv['subject'], iv['subject'].startswith('a <b>b</b> x'), len(iv['description']), '\x07' in iv['description']), (200, False, True, 4000, False))
    out, ex = ctx(subject='only a subject')
    expect(f, 'a subject alone', widget(chart, 'Form', 'request-new', out, ex, 'form (subject)')['initialValues'], {'subject': 'only a subject'})
    out, ex = ctx(subject=' ', body='')
    expect(f, 'blank values pre-fill nothing', widget(chart, 'Form', 'request-new', out, ex, 'form (blank)')['initialValues'], {})
    for d in chart.docs:
        if d.get('metadata', {}).get('name') in ('request-new', 'request-new-unavailable', 'page-request-new') and d['kind'] in ('Form', 'Result', 'Flex', 'PageHeader'):
            expect(f, f'{d["kind"]} {d["metadata"]["name"]} declares the new params', {'subject', 'body'} <= set(d['spec'].get('keyExtras') or []), True)
    return f


def check_form_submit(chart):
    f = []
    values = {'subject': 'Raise the CPU quota in payments-staging to 24 cores', 'description': 'The quota caps requests.cpu at 16.',
              'kind': 'FeatureRequest', 'priority': 'high'}
    out, ex = raise_ctx(chart, configs(('acme-retail', 'zendesk-acme')))
    form = widget(chart, 'Form', 'request-new', out, ex, 'form (one)')
    expect(f, 'the notice says how the service desk records the requester',
           form.get('notice'), 'The service desk records this request as coming from your organization’s support account, not from you by name. The support team answers it there.')
    expect(f, 'Description is multi-line through the textareas list', form.get('textareas'), [{'name': 'description', 'rows': 6}])
    expect(f, 'a plain visit: nothing pre-filled, no incident label, Cancel to the queue',
           (form.get('initialValues'), form['buttonConfig']['secondary']['navigateTo']), ({}, '/service-desk'))
    body = frontend_body(form, values)
    name = body['metadata'].get('name', '')
    expect(f, 'name scheme: zr- and the Unix seconds of the click, nothing of the person', bool(re.fullmatch(r'zr-\d{9,}', name)), True)
    expect(f, 'krateo_reference is the same name', body['spec'].get('krateo_reference'), name)
    # The same widget answer, sent twice: the second send is a different name (the seconds are the click's, not a `now` stored with the widget).
    again = frontend_body(form, values, at=1766400007)
    expect(f, 'two sends of the same form answer: two names, each equal to its krateo_reference',
           (again['metadata']['name'] != name, again['spec'].get('krateo_reference') == again['metadata']['name']), (True, True))
    expect(f, 'created in the configuration\'s namespace', body['metadata'].get('namespace'), 'acme-retail')
    expect(f, 'configurationRef', body['spec'].get('configurationRef'), {'name': 'zendesk-acme', 'namespace': 'acme-retail'})
    expect(f, 'the fields the person typed', {k: body['spec'].get(k) for k in values}, values)
    expect(f, 'raised-by label (a slug) and annotation (verbatim)',
           (body['metadata'].get('labels'), body['metadata'].get('annotations')),
           ({'krateo.io/raised-by': 'ana.rossi-example.com'}, {'krateo.io/raised-by': 'ana.rossi@example.com'}))
    # spec goes to Zendesk (the reference, the text): the user name the portal knows must be in none of its values, and
    # not in the object's name either; it is only in the label and the annotation, which stay in the platform.
    for user in ['claude-user1@krateo.io', 'Zoe.Quinn@Example.com', 'oidc:https://idp/u/42']:
        out, ex = raise_ctx(chart, configs(('acme-retail', 'zendesk-acme')), username=user)
        form = widget(chart, 'Form', 'request-new', out, ex, f'form (spec has no user: {user[:12]})')
        b = frontend_body(form, values)
        slug = (b['metadata'].get('labels') or {}).get('krateo.io/raised-by', '')
        spec_text = json.dumps([b['spec'][k] for k in sorted(b['spec'])]).lower()  # the values: the key krateo_reference is not the user
        parts = [p for p in re.split(r'[^a-z0-9]+', user.lower()) if len(p) > 3]
        expect(f, f'{user[:14]}: no part of the user name in spec or in the object name',
               [p for p in parts if p in spec_text or p in b['metadata']['name'].lower()] + ([user] if user.lower() in spec_text else []), [])
        expect(f, f'{user[:14]}: the name and krateo_reference are one zr-<seconds> string',
               (bool(re.fullmatch(r'zr-\d{9,}', b['metadata']['name'])), b['spec'].get('krateo_reference') == b['metadata']['name']), (True, True))
        expect(f, f'{user[:14]}: the person is still recorded, in the label and the annotation',
               (bool(slug), (b['metadata'].get('annotations') or {}).get('krateo.io/raised-by')), (True, user))
    expect(f, 'the kind', (body.get('apiVersion'), body.get('kind')), (ZAPI, 'ZendeskRequest'))
    ref = create_ref(chart, out, ex)
    expect(f, 'the POST collection', (ref['apiVersion'], ref['resource'], ref['verb'], ref['id']), (ZAPI, 'zendeskrequests', 'POST', 'create-request'))
    action = form['actions']['rest'][0]
    expect(f, 'on success, the new request\'s page',
           tbi.jq(expr(action['onSuccessNavigateTo']), {'json': body, 'response': {}}), f'/service-desk/acme-retail/{name}')
    _cn = action['confirmation']
    expect(f, 'raise: a worded write confirmation, its OK label the form\'s own submit key', (_cn['title'], _cn['titleKey'], _cn['message'], _cn['messageKey'], _cn['okLabel'], _cn['okLabelKey'], form['buttonConfig']['primary']['labelKey'] == _cn['okLabelKey'] and form['buttonConfig']['primary']['label'] == _cn['okLabel']),
           ('Send this request to the service desk?', 'app.service-desk.new.confirm-title', 'It can’t be edited or withdrawn from here.', 'app.service-desk.new.confirm-message', 'Raise a request', 'app.service-desk.header.raise', True))
    _nc = {c['status']: c for c in action['errorMessageCases']}
    expect(f, 'raise: 403 and 409 (two sends in the same second) are keyed cases, the generic message is keyed too, none is a jq literal',
           (_nc['403']['key'], _nc['403']['fallback'], _nc['409']['key'], 'already exists' in _nc['409']['fallback'], action['errorMessageKey'], action['errorMessage'].startswith('${')),
           ('app.service-desk.new.error-forbidden', 'You don’t have permission to raise requests for this organization. Nothing was filed, and what you typed is still in the form.', 'app.service-desk.new.error-exists', True, 'app.service-desk.new.error-failed', False))
    # Several: the organisation the person chose decides namespace and configurationRef.
    out, ex = raise_ctx(chart, configs(('tern-logistics', 'zendesk-tern'), ('acme-retail', 'zendesk-acme')))
    form = widget(chart, 'Form', 'request-new', out, ex, 'form (several)')
    body = frontend_body(form, dict(values, organisation='tern-logistics/zendesk-tern'))
    expect(f, 'several: namespace and configurationRef from the choice',
           (body['metadata'].get('namespace'), body['spec'].get('configurationRef')),
           ('tern-logistics', {'name': 'zendesk-tern', 'namespace': 'tern-logistics'}))
    expect(f, 'several: the organisation is not sent as a spec field', 'organisation' in body['spec'], False)
    # The label the form writes is the one "Mine" compares against, for awkward names too.
    for user in ['Maria.Rossi@Acme-Retail.example', '-weird--user-', 'a' * 80 + '@x.io', 'oidc:https://idp/u/42']:
        out, ex = raise_ctx(chart, configs(('acme-retail', 'zendesk-acme')), username=user)
        form = widget(chart, 'Form', 'request-new', out, ex, f'form ({user[:20]})')
        label = (frontend_body(form, values)['metadata'].get('labels') or {}).get('krateo.io/raised-by', '')
        ok = bool(re.fullmatch(r'([a-z0-9]([-a-z0-9_.]{0,61}[a-z0-9])?)?', label))
        expect(f, f'{user[:24]}: a legal label value', ok, True)
        req = zr('zr-x', conditions=FILED, zid=1, zstatus='open', raised_by=(label, user))
        q, _ = queue(chart, [req], state='mine', username=user)
        expect(f, f'{user[:24]}: the form\'s label is Mine for the same person', [r['name'] for r in q['rows']], ['zr-x'])
    return f


def check_raised_for_a_topic(chart):
    f = []
    cfg = configs(('acme-retail', 'zendesk-acme'))
    ex = {'username': 'maria.rossi@acme.example', 'topic': 'another-namespace'}
    out, dialled = resolve(chart, 'request-raise-context', {'configs': cfg}, ex)
    form = widget(chart, 'Form', 'request-new', out, ex, 'form (topic)')
    expect(f, 'the topic key writes the page\'s own sentence', form['initialValues'],
           {'subject': 'Access to another namespace', 'description': 'I need access to another namespace. The namespace is: ', 'kind': 'FeatureRequest'})
    # A topic's sentence is the same wherever the link is drawn (the audit page, the dashboard's first visit): it names no page.
    PAGE_WORDS = ('audit', 'dashboard', 'page', 'compositions', 'blueprint')
    texts = [form['initialValues'].get('subject', ''), form['initialValues'].get('description', '')]
    expect(f, 'no topic text names a page', [(t, w) for t in texts for w in PAGE_WORDS if w in t.lower()], [])
    expect(f, 'nothing is read for a topic', [p for p in dialled if 'zendeskrequestconfigurations' not in p], [])
    for bad in ('nope', '', 'ANOTHER-NAMESPACE', '../x'):
        o, _ = resolve(chart, 'request-raise-context', {'configs': cfg}, {'username': 'x', 'topic': bad})
        expect(f, f'an unknown topic {bad!r} is the plain form', o['initialValues'], {})
    o, _ = resolve(chart, 'request-raise-context', {'configs': cfg, 'incident': incident_obj()}, {'username': 'x', 'topic': 'another-namespace', 'incidentName': INC_NAME, 'incidentNamespace': INC_NS})
    expect(f, 'an incident decides before a topic', o['initialValues'].get('kind'), 'Bug')
    # No text parameter is read any more: a link cannot carry a sentence.
    o, _ = resolve(chart, 'request-raise-context', {'configs': cfg}, {'username': 'x', 'subject': 'Words in your mouth', 'body': 'More words'})
    expect(f, '?subject= and ?body= write nothing', o['initialValues'], {})
    return f


def check_request_page(chart):
    f = []
    html = 'https://acme-retail.zendesk.com/hc/requests/48213'
    obj = zr('zr-a', conditions=FILED, zid=48213, zstatus='open', priority='high', subject='Composition authn-crd shows children pending',
             updated='2026-11-13T11:20:00Z', html_url=html, raised_by=('ana.rossi-example.com', 'ana.rossi@example.com'))
    d, ex, _ = detail(chart, obj)
    root = widget(chart, 'Flex', 'page-request-detail', d, ex, 'detail root (filed)')
    expect(f, 'filed: sections', ids(root['items']),
           ['request-detail-header', 'request-detail-pills', 'request-detail-facts', 'request-detail-summary'])
    expect(f, 'filed: the asked card, then the replies under it (left column)', ids(widget(chart, 'Flex', 'request-detail-main', d, ex, 'detail main (filed)')['items']), ['request-asked-card', 'request-replies-card'])
    head = widget(chart, 'PageHeader', 'request-detail-header', d, ex, 'detail header (filed)')
    expect(f, 'title is the subject', head['title'], 'Composition authn-crd shows children pending')
    expect(f, 'subtitle gives the Zendesk number and when it was filed, a time the browser writes', (head['subtitleKey'], head['subtitleParams']),
           ('app.service-desk.request-detail.subtitle', {'state': 'filed', 'id': '48213', 'when': '{moment:2026-11-13T09:32:00Z}'}))
    facts = widget(chart, 'Descriptions', 'request-detail-facts', d, ex, 'detail facts (filed)')['items']
    expect(f, 'facts, in the decided order', [(i['label'], i['value']) for i in facts], [
        ('Priority', 'High'), ('Kind', 'Bug'), ('Request #', '#48213'),
        ('Created', '2026-11-13T09:32:00Z'), ('Updated', '2026-11-13T11:20:00Z'), ('Organisation', 'acme-retail'),
        ('Raised by', 'ana.rossi@example.com'), ('Portal reference', 'zr-a')])
    expect(f, 'the header\'s actions: Ask Agentiko and Copy reference', ids(head['items']), ['request-ask-agentiko', 'request-copy-reference'])
    replies = chart.get('Paragraph', 'request-replies-text')['spec']['widgetData']['text']
    expect(f, 'the replies sentence names an installation without the kind', replies, 'Replies aren’t available on this installation. The support team answers in its own system.')
    txt = widget(chart, 'Paragraph', 'request-asked-text', d, ex, 'asked text')
    expect(f, 'the request text verbatim', txt['text'], obj['spec']['description'])
    expect(f, 'status.url and status.html_url are never read', ('api/v2/requests' in json.dumps(d), 'hc/requests' in json.dumps(d)), (False, False))
    expect(f, 'no Zendesk link anywhere in the chart', [x for x in ('html_url', 'Open in Zendesk')
                                                        if x in json.dumps([dd for dd in chart.docs if dd['kind'] != 'RESTAction'])], [])
    expect(f, 'the pill', widget(chart, 'Tag', 'request-status', d, ex, 'status tag')['label'], 'Open')
    # Just filed.
    d, ex, _ = detail(chart, zr('zr-a', conditions=[]))
    root = widget(chart, 'Flex', 'page-request-detail', d, ex, 'detail root (filing)')
    expect(f, 'filing: the alert, then the rest', ids(root['items']),
           ['request-detail-header', 'request-detail-pills', 'request-detail-alert', 'request-detail-facts', 'request-detail-summary'])
    expect(f, 'filing: the replies show under the asked card too', ids(widget(chart, 'Flex', 'request-detail-main', d, ex, 'detail main (filing)')['items']), ['request-asked-card', 'request-replies-card'])
    al = widget(chart, 'Alert', 'request-detail-alert', d, ex, 'alert (filing)')
    expect(f, 'filing: says reload, and does not say the state again (the pill does)',
           (al['type'], d['alert']['title'], 'Filing' in d['alert']['title'] or 'Filing' in d['alert']['description']), ('info', 'Sending your request to the service desk', False))
    head = widget(chart, 'PageHeader', 'request-detail-header', d, ex, 'header (filing)')
    expect(f, 'filing: no number yet', head['subtitleParams'], {'state': 'raised', 'id': '', 'when': '{moment:2026-11-13T09:00:00Z}'})
    facts = {i['label']: i['value'] for i in widget(chart, 'Descriptions', 'request-detail-facts', d, ex, 'facts (filing)')['items']}
    expect(f, 'filing: the status is the pill\'s alone, and a fact with no value is left out, not drawn as a dash',
           ('Status' in facts, [k for k, v in facts.items() if v in ('', '—')], 'Request #' in facts, 'Updated' in facts), (False, [], False, False))
    expect(f, 'filing: what it has is shown', sorted(facts), ['Created', 'Kind', 'Organisation', 'Portal reference', 'Priority'])
    # Pending: Zendesk's word, who it waits for, and whether replies can be sent from here.
    P = dict(conditions=FILED, zid=4821, zstatus='pending')
    d, ex, _ = detail(chart, zr('zr-p', updated='2026-11-14T11:40:00Z', created='2026-11-14T09:03:00Z', raised_by=('ana.rossi-example.com', 'ana.rossi@example.com'), **P), name='zr-p')
    PX = {'name': 'zr-p', 'namespace': 'acme-retail'}
    NS = status(404, 'NotFound', 'the server could not find the requested resource')
    def conv(rid=4821, name='anything', comments=None, truncated=False, count=None):
        o = {'metadata': {'name': name, 'creationTimestamp': '2026-11-14T10:00:00Z'}, 'spec': {'request_id': rid, 'configurationRef': {'name': 'zendesk-acme', 'namespace': 'acme-retail'}}}
        if comments is not None:
            o['status'] = {'comments': comments, 'comment_count': len(comments) if count is None else count, 'truncated': truncated}
        return o
    def listing(*items):
        return {'kind': 'List', 'items': list(items)}
    def rd(**kw):
        resp = {'request': zr('zr-p', **P), 'conversations': listing(), 'histories': listing(), 'replyKind': listing(), 'mayOpen': True, 'mayReply': True}
        resp.update(kw)
        return resolve(chart, 'zendesk-request', resp, PX)[0]
    # Replies, by state.
    d, ex = resolve(chart, 'zendesk-request', {'request': zr('zr-p', **P), 'conversations': Err(NS), 'histories': Err(NS), 'replyKind': Err(NS)}, PX)[0], PX
    al = widget(chart, 'Alert', 'request-detail-alert', d, ex, 'alert (pending, unserved)')
    expect(f, 'pending: who it waits for, replies cannot be sent where the kinds are not served', (d['alert']['title'], 'support account' in d['alert']['description'], 'cannot be read or sent' in d['alert']['description'], al['titleKey']),
           ('The support team is waiting for a reply', True, True, 'app.service-desk.request-pending.title'))
    expect(f, 'pending: the replies sentence is keyed and says unserved', (al['descriptionKey'], al['descriptionParams']), ('app.service-desk.request-pending.body-replies', {'replies': 'unserved'}))
    pending = widget(chart, 'Alert', 'request-detail-alert', *[rd()] + [PX, 'alert (sendable)'])
    expect(f, 'pending where a reply can be written: the sendable sentence, under its own key', (pending['descriptionKey'], pending['descriptionParams']), ('app.service-desk.request-pending.body-replies-send', {'replies': 'sendable'}))
    out = rd(conversations=Err(NS))
    expect(f, 'replies: conversation kind not served is its own state, not an error and not an empty thread', (out['replies']['state'], out['replies']['items'], out['canReply']), ('unserved', [], False))
    card = widget(chart, 'Card', 'request-replies-card', out, PX, 'replies (unserved)')
    expect(f, 'replies: unserved says it in one sentence and offers nothing', [i['resourceRefId'] for i in card['items']], ['request-replies-text'])
    expect(f, 'replies: unserved sentence is keyed', widget(chart, 'Paragraph', 'request-replies-text', out, PX, 'replies text (unserved)')['textKey'], 'app.service-desk.replies-unavailable.text')
    out = rd(conversations=Err(status(404, 'NotFound', 'no matches for kind "ZendeskRequestConversation" in version "zendesk.ogen.krateo.io/v1alpha1"')))
    expect(f, 'replies: the other 404 wording for an unserved kind', out['replies']['state'], 'unserved')
    # A LIST of an installed kind answers 200, so a 404 on a list is proof the kind is not served, whatever its message says. The shape is snowplow's:
    # the apiserver's Status (kind, apiVersion, status, code, reason, message; no details), as an object for one iterator element. An unknown GROUP answers
    # "404 page not found", and a CRD removed from a served group answers "the server could not find the requested resource".
    NOWORDS = status(404, 'NotFound', '404 page not found')
    out = rd(conversations=Err(NOWORDS))
    expect(f, 'replies: the conversation kind missing, a 404 whose message names no resource: unserved, not "could not be read"', (out['replies']['state'], out['canReply']), ('unserved', False))
    out = rd(replyKind=Err(NOWORDS))
    card = widget(chart, 'Card', 'request-replies-card', out, PX, 'replies (reply kind missing, no wording)')
    expect(f, 'replies: the reply kind missing, a 404 whose message names no resource: no Reply, and the page says replying happens in Zendesk',
           (out['replyKindServed'], out['canReply'], out['replyForm'], [i['resourceRefId'] for i in card['items']],
            widget(chart, 'Paragraph', 'request-replies-zendesk-only', out, PX, 'zendesk-only line (no wording)')['text']),
           (False, False, None, ['request-replies-text', 'request-replies-start', 'request-replies-zendesk-only'], 'On this installation, replies are written in the support team’s own system.'))
    out = rd(conversations=Err(DENIED))
    expect(f, 'replies: a 403 on the conversation list is denied, never unserved', out['replies']['state'], 'denied')
    out = rd(conversations=Err(status(503, 'ServiceUnavailable', 'the apiserver is not ready')))
    expect(f, 'replies: a 503 on the conversation list is a failed read', out['replies']['state'], 'failed')
    out = rd(conversations=Err(NOWORDS), replyKind=Err(DENIED))
    expect(f, 'replies: the reply kind answering 403 is still served as far as the page can tell (the check is the caller\'s own RBAC)', out['replyKindServed'], True)
    def raw(**kw):
        """The filter over a dict built by hand: the errorKey as snowplow stores it, an object for one iterator element or a list for several."""
        data = dict({'request': zr('zr-p', **P), 'histories': listing(), 'replyKind': listing(), 'mayOpen': True, 'mayReply': True}, **PX)
        data.update(kw)
        return tbi.jq(chart.get('RESTAction', 'zendesk-request')['spec']['filter'], data)
    expect(f, 'replies: a 404 mixed with a 5xx is not proof of anything: a failed read', raw(conversationsError=[NOWORDS, BROKEN])['replies']['state'], 'failed')
    expect(f, 'replies: a single 404 stored as the object itself is read the same as a list of one', raw(conversationsError=NOWORDS)['replies']['state'], 'unserved')
    expect(f, 'replies: every entry a 404 (several iterator elements): unserved', raw(conversationsError=[NOWORDS, NOT_SERVED])['replies']['state'], 'unserved')
    out = rd()
    expect(f, 'replies: both kinds installed and no replies yet: the thread starts, Reply is offered', (out['replies']['state'], out['replyKindServed'], out['canReply']), ('start', True, True))
    # The control: the old test (the wording alone) must fail the two cases above.
    ra = chart.get('RESTAction', 'zendesk-request')
    kept = ra['spec']['filter']
    assert 'notServed($e) or ' in kept, 'the code test is not in the rendered filter'
    ra['spec']['filter'] = kept.replace('notServed($e) or ', '')
    try:
        old_conv = rd(conversations=Err(NOWORDS))['replies']['state']
        old_reply = rd(replyKind=Err(NOWORDS))['replyKindServed']
        expect(f, 'control: with the wording alone, a missing conversation kind reads as a failed read (the defect)', old_conv, 'failed')
        expect(f, 'control: with the wording alone, a missing reply kind still counts as served (the defect)', old_reply, True)
    finally:
        ra['spec']['filter'] = kept
    out = rd(histories=Err(NS))
    expect(f, 'replies: the history kind not served leaves the thread as it is (the timeline just has no Resolved step)', (out['replies']['state'], [t['titleKey'] for t in out['timeline']]),
           ('start', ['app.service-desk.request-timeline.saved', 'app.service-desk.request-timeline.filed']))
    out = rd(replyKind=Err(NS))
    expect(f, 'replies: the reply kind not served: the thread starts, there is no reply form', (out['replies']['state'], out['canReply'], out['replyForm']), ('start', False, None))
    card = widget(chart, 'Card', 'request-replies-card', out, PX, 'replies (start, no reply kind)')
    expect(f, 'combination 2 (conversation served, reply kind not): the thread, the muted Zendesk-only line, no Reply', (out['replyKindServed'], [i['resourceRefId'] for i in card['items']]), (False, ['request-replies-text', 'request-replies-start', 'request-replies-zendesk-only']))
    expect(f, 'combination 2: the line is keyed and secondary', [(w['textKey'], w['type'], w['text']) for w in [widget(chart, 'Paragraph', 'request-replies-zendesk-only', out, PX, 'zendesk-only line')]], [('app.service-desk.replies-zendesk-only.text', 'secondary', 'On this installation, replies are written in the support team’s own system.')])
    out = rd(replyKind=Err(NS), conversations=listing(conv(4821, 'x', [{'author_id': 1, 'author_role': 'other', 'body': 'Example agent reply.', 'created_at': '2026-11-14T10:00:00Z'}])))
    expect(f, 'combination 2 with a filled thread: the list, the Zendesk-only line, no Reply', (out['replies']['state'], [i['resourceRefId'] for i in widget(chart, 'Card', 'request-replies-card', out, PX, 'replies (ready, no reply kind)')['items']]), ('ready', ['request-replies-list', 'request-replies-zendesk-only']))
    out = rd(conversations=listing(conv(4821, 'x', [{'author_id': 1, 'author_role': 'other', 'body': 'Example agent reply.', 'created_at': '2026-11-14T10:00:00Z'}])))
    expect(f, 'combination 1 (both served): the thread and Reply, no Zendesk-only line', [i['resourceRefId'] for i in widget(chart, 'Card', 'request-replies-card', out, PX, 'replies (ready)')['items']], ['request-replies-list', 'request-reply-open'])
    out = rd(conversations=Err(NS), replyKind=Err(NS))
    card = widget(chart, 'Card', 'request-replies-card', out, PX, 'replies (both absent)')
    expect(f, 'combination 4 (neither kind served): the unavailable sentence alone', (out['replies']['state'], out['canReply'], [i['resourceRefId'] for i in card['items']]), ('unserved', False, ['request-replies-text']))
    out = rd(conversations=Err(NS))
    expect(f, 'combination 3 (conversation absent, reply kind served): no Reply is offered, the unavailable sentence stands alone (a blind reply could not promise to show in the thread)', (out['replyKindServed'], out['canReply'], out['replyForm'], [i['resourceRefId'] for i in widget(chart, 'Card', 'request-replies-card', out, PX, 'replies (combination 3)')['items']]), (True, False, None, ['request-replies-text']))
    out = rd()
    expect(f, 'replies: not opened yet, Show replies creates the conversation as the person', (out['replies']['state'], out['replyCreate']['name'], out['replyCreate']['requestId']), ('start', 'zr-p', 4821))
    card = widget(chart, 'Card', 'request-replies-card', out, PX, 'replies (start)')
    expect(f, 'replies: start offers the button under the sentence, then Reply', [i['resourceRefId'] for i in card['items']], ['request-replies-text', 'request-replies-start', 'request-reply-open'])
    btn = widget(chart, 'Button', 'request-replies-start', out, PX, 'replies start')
    body = btn['actions']['rest'][0]['payload']
    expect(f, 'replies: the POST body names the conversation kind, the configuration and the Zendesk number', (body['apiVersion'], body['kind'], body['spec']['request_id'], body['spec']['configurationRef']['name']),
           ('zendesk.ogen.krateo.io/v1alpha1', 'ZendeskRequestConversation', 4821, 'zendesk-acme'))
    # The access stages: as the caller, no verb, path, payload, headers or endpointRef, so the RESTAction stays stored and pushed; NO name (snowplow drops it for create).
    api = {s['name']: s for s in chart.get('RESTAction', 'zendesk-request')['spec']['api']}
    for stage, res, err in [('mayOpen', 'zendeskrequestconversations', 'mayOpenError'), ('mayReply', 'zendeskrequestreplies', 'mayReplyError')]:
        probe = api[stage]
        expect(f, f'{stage} is an access stage asking create on {res} in the request\'s namespace', (stage, [k for k in ('verb', 'path', 'payload', 'headers', 'endpointRef', 'userAccessFilter') if k in probe], probe['access'], probe.get('continueOnError'), probe.get('errorKey')),
               (stage, [], {'verb': 'create', 'group': 'zendesk.ogen.krateo.io', 'resource': res, 'namespace': '${ .namespace }'}, True, err))
    expect(f, 'every stage of zendesk-request is a GET or an access stage', [n for n, s in api.items() if 'access' not in s and s.get('verb') != 'GET'], [])
    expect(f, 'the list reads are namespaced (no cluster-wide list) and name no object', [s['path'] for n, s in api.items() if n in ('conversations', 'histories', 'replyKind')],
           [f'${{ "/apis/zendesk.ogen.krateo.io/v1alpha1/namespaces/" + .namespace + "/{r}" }}' for r in ('zendeskrequestconversations', 'zendeskrequesthistories', 'zendeskrequestreplies')])
    for label, may, want in [('explicit no', False, 'noreply'), ('yes', True, 'start'), ('the check failed (an error entry, no result)', Err({'message': 'evaluation failed', 'code': 500}), 'start'), ('no answer', None, 'start')]:
        resp = {'request': zr('zr-p', **P), 'conversations': listing(), 'histories': listing(), 'replyKind': listing()}
        if may is not None:
            resp['mayOpen'] = may
        o = resolve(chart, 'zendesk-request', resp, PX)[0]
        expect(f, f'replies: not opened yet, the caller may open them: {label}', (o['replies']['state'], o['replyCreate'] is not None), (want, want == 'start'))
    card = widget(chart, 'Card', 'request-replies-card', rd(mayOpen=False, mayReply=False), PX, 'replies (noreply)')
    expect(f, 'replies: a caller who may neither open nor reply gets the sentence and no button', [i['resourceRefId'] for i in card['items']], ['request-replies-text'])
    o, dl = resolve(chart, 'zendesk-request', {'request': zr('zr-p', **P), 'conversations': listing(), 'mayOpen': True}, {'name': '', 'namespace': ''})
    expect(f, 'replies: no request named is no read and no check (an empty iterator)', (dl, o['replies']['state'], o['replyCreate'], o['canReply']), ([], 'none', None, False))
    expect(f, 'replies: refused', rd(conversations=Err(status(403, 'Forbidden', 'zendeskrequestconversations is forbidden')))['replies']['state'], 'denied')
    expect(f, 'replies: another failure is said as a failure, not as unavailable', rd(conversations=Err(BROKEN))['replies']['state'], 'failed')
    # Not filed: no Zendesk number, so nothing to read or reply to.
    o = resolve(chart, 'zendesk-request', {'request': zr('zr-p', conditions=[]), 'conversations': listing(conv(4821)), 'replyKind': listing(), 'mayOpen': True, 'mayReply': True}, PX)[0]
    expect(f, 'replies: not filed yet', (o['replies']['state'], o['canReply']), ('unfiled', False))
    # Ready: the conversation is the one whose spec.request_id is the request's status.id, whatever its name; others are left alone.
    cs = [{'id': 1, 'author_id': 111, 'author_role': 'requester', 'body': 'Please look.', 'created_at': '2026-11-14T09:03:00Z'},
          {'id': 2, 'author_id': 222, 'author_role': 'other', 'body': 'We rotated the pull secret.', 'created_at': '2026-11-14T10:00:00Z'},
          {'id': 3, 'author_id': 333, 'author_role': 'unknown', 'body': 'A third voice.', 'created_at': '2026-11-14T10:30:00Z'}]
    others = [conv(9999, 'zr-p', [{'id': 7, 'author_id': 1, 'author_role': 'other', 'body': 'WRONG THREAD', 'created_at': '2026-11-14T10:00:00Z'}]),
              conv('4821x', 'zr-p-x', [{'id': 8, 'author_id': 1, 'author_role': 'other', 'body': 'WRONG TOO', 'created_at': '2026-11-14T10:00:00Z'}])]
    out = rd(conversations=listing(*others, conv(4821, 'a-name-nobody-would-guess', cs)))
    expect(f, 'replies: ready, matched by spec.request_id, oldest first, each by its Zendesk role and author id, never as the signed-in person',
           ([(i['whoKey'], i['authorId'], i['body']) for i in out['replies']['items']], out['replies']['truncated'], out['replies']['count']),
           ([('app.service-desk.replies-role-requester.label', '111', 'Please look.'), ('app.service-desk.replies-role-other.label', '222', 'We rotated the pull secret.'),
             ('app.service-desk.replies-role-unknown.label', '333', 'A third voice.')], False, 3))
    expect(f, 'replies: no "You" anywhere in the thread', 'You' in json.dumps(out['replies']), False)
    card = widget(chart, 'Card', 'request-replies-card', out, PX, 'replies (ready)')
    expect(f, 'replies: ready shows the thread, then Reply', [i['resourceRefId'] for i in card['items']], ['request-replies-list', 'request-reply-open'])
    rl = chart.get('Listy', 'request-replies-list')['spec']['widgetData']['itemTemplate']
    expect(f, 'replies: the author is named by key, with the Zendesk id beside', (rl.get('primaryTextKeyField'), rl.get('secondaryText')), ('whoKey', 'Service desk #{authorId} · {ago:{created}}'))
    # Truncated: said.
    out = rd(conversations=listing(conv(4821, 'x', cs, truncated=True)))
    card = widget(chart, 'Card', 'request-replies-card', out, PX, 'replies (truncated)')
    expect(f, 'replies: a truncated thread says so', (out['replies']['truncated'], [i['resourceRefId'] for i in card['items']]), (True, ['request-replies-list', 'request-replies-more', 'request-reply-open']))
    out = rd(conversations=listing(conv(4821, 'x', [])))
    expect(f, 'replies: an empty thread is "no replies", not an error', (out['replies']['state'], out['replies']['items']), ('ready', []))
    out = rd(conversations=listing(conv(4821, 'x')))
    expect(f, 'replies: created and not filled yet', out['replies']['state'], 'loading')
    # History: the Resolved step.
    hist = {'metadata': {'name': 'h', 'creationTimestamp': '2026-11-14T10:00:00Z'}, 'spec': {'request_id': 4821},
            'status': {'status': 'solved', 'solved': True, 'created_at': '2026-11-14T09:03:00Z', 'updated_at': '2026-11-14T13:33:00Z', 'resolved_at': '2026-11-14T13:33:00Z', 'resolution_seconds': 16200}}
    out = rd(histories=listing(hist, dict(hist, spec={'request_id': 1}, status={'status': 'solved', 'solved': True, 'resolved_at': '2020-01-01T00:00:00Z', 'resolution_seconds': 1})))
    steps = widget(chart, 'Steps', 'request-timeline', out, PX, 'timeline (resolved)')['items']
    expect(f, 'timeline: a solved History replaces the status step with Resolved, with the time and how long it took', ([x['titleKey'] for x in steps], steps[-1]['descriptionParams']),
           (['app.service-desk.request-timeline.saved', 'app.service-desk.request-timeline.filed', 'app.service-desk.request-timeline.resolved'], {'when': '{moment:2026-11-14T13:33:00Z}', 'after': '4 h 30 min'}))
    nohist = {'metadata': {'name': 'h', 'creationTimestamp': '2026-11-14T10:00:00Z'}, 'spec': {'request_id': 4821},
              'status': {'status': 'solved', 'solved': True, 'resolved_at': '2026-11-14T13:33:00Z'}}
    out = rd(histories=listing(nohist))
    last = widget(chart, 'Steps', 'request-timeline', out, PX, 'timeline (resolved, no duration)')['items'][-1]
    expect(f, 'timeline: resolved without a duration uses resolved-detail-at, one param, no dangling ", after it was filed"', (last['descriptionKey'], last['descriptionParams'], last['description'].startswith('Resolved ') and 'after it was filed' not in last['description']),
           ('app.service-desk.request-timeline.resolved-detail-at', {'when': '{moment:2026-11-14T13:33:00Z}'}, True))
    out = rd(histories=listing(hist))
    last = widget(chart, 'Steps', 'request-timeline', out, PX, 'timeline (resolved, duration)')['items'][-1]
    expect(f, 'timeline: resolved with a duration keeps resolved-detail, both params, and its literal says the same', (last['descriptionKey'], sorted(last['descriptionParams']), last['description'].endswith(', 4 h 30 min after it was filed')),
           ('app.service-desk.request-timeline.resolved-detail', ['after', 'when'], True))
    d, ex, _ = detail(chart, zr('zr-p', updated='2026-11-14T11:40:00Z', created='2026-11-14T09:03:00Z', raised_by=('ana.rossi-example.com', 'ana.rossi@example.com'), **P), name='zr-p')
    steps = widget(chart, 'Steps', 'request-timeline', d, ex, 'timeline (pending)')['items']
    expect(f, 'timeline: saved, filed with its number, the status now', [(x['status'], x['titleKey']) for x in steps],
           [('finish', 'app.service-desk.request-timeline.saved'), ('finish', 'app.service-desk.request-timeline.filed'), ('process', 'app.service-desk.request-timeline.status-known')])
    expect(f, 'timeline: the status step names Zendesk\'s word', steps[2]['title'], 'Pending in the service desk')
    # The reply form: one ZendeskRequestReply, AS THE CALLER, in the request's namespace, naming the request by its Zendesk number.
    out = rd(conversations=listing(conv(4821, 'x', cs)))
    expect(f, 'reply: the form data names the request, its namespace and the organisation\'s configuration', out['replyForm'], {'name': 'zr-p', 'namespace': 'acme-retail', 'configName': 'zendesk-acme', 'configNamespace': 'acme-retail', 'requestId': 4821})
    form = widget(chart, 'Form', 'request-reply', out, PX, 'reply form')
    fb = frontend_body(form, {'body': 'Thanks, that fixed it.'}, served_kind='ZendeskRequestReply')
    expect(f, 'reply: the POST body', (fb['apiVersion'], fb['kind'], fb['metadata']['namespace'], fb['spec']['request_id'], fb['spec']['configurationRef'], fb['spec']['body']),
           ('zendesk.ogen.krateo.io/v1alpha1', 'ZendeskRequestReply', 'acme-retail', 4821, {'name': 'zendesk-acme', 'namespace': 'acme-retail'}, 'Thanks, that fixed it.'))
    expect(f, 'reply: the name is the request\'s and the reference is a legal correlation token, unique per reply', (fb['metadata']['name'].startswith('zr-p-reply-'), bool(re.fullmatch(r'[A-Za-z0-9._-]{1,64}', fb['spec']['reference'])), fb['spec']['reference'].startswith('rp-4821-')), (True, True, True))
    # THE COPIES GO WITH THEIR REQUEST (ownerReferences). One reference to the request that was read: its apiVersion, kind, name and uid, controller false, no blockOwnerDeletion. Without the uid (or in another namespace), none at all, not an empty list.
    UID = '9b1f2c3d-aaaa-4bbb-8ccc-0123456789ab'
    want_ref = [{'apiVersion': ZAPI, 'kind': 'ZendeskRequest', 'name': 'zr-p', 'uid': UID, 'controller': False}]
    own = rd(request=zr('zr-p', uid=UID, **P), conversations=listing(conv(4821, 'x', cs)))
    fbo = frontend_body(widget(chart, 'Form', 'request-reply', own, PX, 'reply form (uid)'), {'body': 'Thanks.'}, served_kind='ZendeskRequestReply')
    expect(f, 'reply with the request\'s uid: one ownerReference, controller false, no blockOwnerDeletion', fbo['metadata'].get('ownerReferences'), want_ref)
    expect(f, 'reply with the uid: name and namespace are as before', (fbo['metadata']['name'], fbo['metadata']['namespace']), (fb['metadata']['name'], 'acme-retail'))
    own2 = rd(request=zr('zr-p', uid=UID, **P))
    bodyo = widget(chart, 'Button', 'request-replies-start', own2, PX, 'replies start (uid)')['actions']['rest'][0]['payload']
    expect(f, 'conversation with the request\'s uid: the same single ownerReference, name and namespace kept', (bodyo['metadata'].get('ownerReferences'), bodyo['metadata']['name'], bodyo['metadata']['namespace']), (want_ref, 'zr-p', 'acme-retail'))
    expect(f, 'no blockOwnerDeletion anywhere', ['blockOwnerDeletion' in r for r in fbo['metadata']['ownerReferences'] + bodyo['metadata']['ownerReferences']], [False, False])
    expect(f, 'without a uid: the reply carries no ownerReferences key at all, and its metadata is as today', (('ownerReferences' in fb['metadata']), sorted(fb['metadata'])), (False, ['name', 'namespace']))
    expect(f, 'without a uid: the conversation carries none either', 'ownerReferences' in body['metadata'], False)
    for label, req in [('an empty uid', zr('zr-p', uid='', **P)), ('a uid that is not text', zr('zr-p', uid=7, **P))]:
        o = rd(request=req, conversations=listing(conv(4821, 'x', cs)))
        expect(f, f'{label}: no ownerReferences, in either copy', ('ownerReferences' in frontend_body(widget(chart, 'Form', 'request-reply', o, PX, 'reply form'), {'body': 'x'}, served_kind='ZendeskRequestReply')['metadata'],
               'ownerReferences' in widget(chart, 'Button', 'request-replies-start', rd(request=req), PX, 'replies start')['actions']['rest'][0]['payload']['metadata']), (False, False))
    other = zr('zr-p', uid=UID, **P); other['metadata']['namespace'] = 'other-ns'
    o = rd(request=other, conversations=listing(conv(4821, 'x', cs)))
    expect(f, 'a request whose namespace is not the one asked for owns nothing', (o['replyForm'].get('ownerUid'), 'ownerReferences' in frontend_body(widget(chart, 'Form', 'request-reply', o, PX, 'reply form'), {'body': 'x'}, served_kind='ZendeskRequestReply')['metadata']), (None, False))
    rf = chart.get('Form', 'request-reply')['spec']
    expect(f, 'reply: name and reference carry nothing of the person (no username, no digest): only the request, its number and the second the browser wrote at the click',
           (fb['metadata']['name'], fb['spec']['reference']), ('zr-p-reply-1766400000', 'rp-4821-1766400000'))
    fb2 = frontend_body(form, {'body': 'Again.'}, served_kind='ZendeskRequestReply', at=1766400007)
    expect(f, 'reply: two clicks at two moments give two names and two references, and name and reference carry the same instant',
           (fb['metadata']['name'] != fb2['metadata']['name'], fb['spec']['reference'] != fb2['spec']['reference'],
            fb2['metadata']['name'].rsplit('-', 1)[1] == fb2['spec']['reference'].rsplit('-', 1)[1] == '1766400007'), (True, True, True))
    expect(f, 'reply: no jq now is left in the form', 'now' in re.findall(r'\bnow\b', json.dumps({k: v for k, v in chart.get('Form', 'request-reply')['spec'].items() if k == 'widgetDataTemplate'})), False)
    expect(f, 'reply: the time is a token written at the click, never one snowplow stored with the widget', '{unix}' in json.dumps(form['actions']['rest'][0]['payloadToOverride']), True)
    expect(f, 'reply: no identityContext (nothing of the person is read)', rf.get('identityContext'), None)
    expect(f, 'reply: a textarea that fills the drawer (fill, frontend 1.8.230) with 12 rows as the floor', rf['widgetData']['textareas'], [{'name': 'body', 'rows': 12, 'fill': True}])
    _act = rf['widgetData']['actions']['rest'][0]
    _cf = _act['confirmation']
    expect(f, 'reply: a worded write confirmation, its OK label the drawer button\'s own key', (_cf['title'], _cf['titleKey'], _cf['message'], _cf['messageKey'], _cf['okLabel'], _cf['okLabelKey'], rf['widgetData']['buttonConfig']['primary']['labelKey'] == _cf['okLabelKey'] and rf['widgetData']['buttonConfig']['primary']['label'] == _cf['okLabel']),
           ('Send this reply to the service desk?', 'app.service-desk.request-reply.confirm-title', 'It can’t be edited or withdrawn from here.', 'app.service-desk.request-reply.confirm-message', 'Send reply', 'app.service-desk.request-reply.send', True))
    _cases = {c['status']: c for c in _act['errorMessageCases']}
    expect(f, 'reply: 409 and 403 are keyed cases (the engine adds the keep-and-retry sentence)', (_cases['409']['key'], _cases['409']['fallback'], _cases['403']['key'], _act['errorMessageKey']), ('app.service-desk.request-reply.conflict', 'Another reply was sent at the same moment.', 'app.service-desk.request-reply.error-forbidden', 'app.service-desk.request-reply.error-failed'))
    expect(f, 'reply: the 409 says another reply took the moment, not that this one was sent', 'already sent' not in _cases['409']['fallback'] and 'Send yours again' not in _cases['409']['fallback'], True)
    expect(f, 'reply: the form says who Zendesk records as the author', ('support account' in form['notice'], form['noticeKey']), (True, 'app.service-desk.request-reply.notice'))
    rspec = chart.get('Form', 'request-reply')['spec']
    refs = []
    for t in rspec.get('resourcesRefsTemplate') or []:
        for el in tbi.jq(expr(t['iterator']), dict(PX, **out)):
            refs.append({k: (tbi.jq(expr(v), el) if isinstance(v, str) and expr(v) is not None else v) for k, v in t['template'].items()})
    expect(f, 'reply: the POST collection is the reply kind in the request\'s namespace', [(r['resource'], r['verb'], r['namespace'], r['apiVersion']) for r in refs if r['id'] == 'create-reply'],
           [('zendeskrequestreplies', 'POST', 'acme-retail', 'zendesk.ogen.krateo.io/v1alpha1')])
    expect(f, 'reply: the reply button opens that form in a drawer', chart.get('Button', 'request-reply-open')['spec']['widgetData']['actions']['openDrawer'][0]['resourceRefId'], 'reply-form')
    cp = widget(chart, 'Button', 'request-copy-reference', d, ex, 'copy reference')
    expect(f, 'Copy reference copies the portal reference', (cp['actions']['copy'][0]['type'], cp['actions']['copy'][0]['text']), ('copy', 'zr-p'))
    # Token expired, with a number: last known.
    d, ex, _ = detail(chart, zr('zr-a', conditions=UNREACHABLE, zid=48190, zstatus='pending', updated='2026-11-12T16:00:00Z',
                                html_url='https://acme-retail.zendesk.com/hc/requests/48190'))
    pills = widget(chart, 'Flex', 'request-detail-pills', d, ex, 'pills (expired)')
    expect(f, 'expired: Last known beside the pill', ids(pills['items']), ['request-status', 'request-last-known'])
    al = widget(chart, 'Alert', 'request-detail-alert', d, ex, 'alert (expired)')
    expect(f, 'expired: warning', (al['type'], d['alert']['title']), ('warning', 'Can’t reach the service desk for this request'))
    expect(f, 'expired: who fixes it, and when it was last read',
           d['alert']['description'], 'Your organization’s service desk token may have expired. Ask an administrator. The portal last read this request at 2026-11-13 06:00 UTC, so the status shown may be out of date.')
    facts = {i['label']: i['value'] for i in widget(chart, 'Descriptions', 'request-detail-facts', d, ex, 'facts (expired)')['items']}
    expect(f, 'expired: the update is marked last known; the status is the pill\'s, with Last known beside it',
           ('Status' in facts, 'Updated' in facts, facts['Updated (last known)']), (False, False, '2026-11-12T16:00:00Z'))
    d, ex, _ = detail(chart, zr('zr-a', conditions=UNREACHABLE))
    expect(f, 'expired before filing', d['alert']['description'].endswith('Nothing has reached the service desk yet.'), True)
    expect(f, 'expired before filing: no Last known', d['lastKnown'], False)
    # Refused: the provider's message verbatim.
    msg = 'create request: 422 Unprocessable Entity: subject is too long'
    d, ex, _ = detail(chart, zr('zr-a', conditions=[cond('Ready', 'False', 'Creating'), cond('Synced', 'False', 'ReconcileError', msg)]))
    al = widget(chart, 'Alert', 'request-detail-alert', d, ex, 'alert (refused)')
    expect(f, 'refused: one sentence, the provider\'s message behind Details', (al['type'], d['alert']['title'], d['alert']['description'], al['details'], al['titleKey']),
           ('error', 'The service desk refused this request', 'Ask an administrator.', msg + '.', 'app.service-desk.request-refused.title'))
    # An unknown reason: verbatim title.
    d, ex, _ = detail(chart, zr('zr-a', conditions=[cond('Ready', 'False', 'QuotaExceeded2028', 'quota')]))
    expect(f, 'unknown reason is the title', d['alert']['title'], 'Ready=False · QuotaExceeded2028')
    # Unreadable.
    for label, err, title in [('missing', status(404, 'NotFound', 'zendeskrequests.zendesk.ogen.krateo.io "zr-a" not found'), 'This request isn’t here'),
                              ('not served', NOT_SERVED, 'Requests can’t be raised on this platform'),
                              ('denied', status(403, 'Forbidden', 'zendeskrequests "zr-a" is forbidden'), 'You can’t read this request'),
                              ('failed', BROKEN, 'This request could not be read')]:
        d, ex, _ = detail(chart, err=err)
        root = widget(chart, 'Flex', 'page-request-detail', d, ex, f'detail root ({label})')
        expect(f, f'{label}: one sentence', ids(root['items']), ['request-detail-header', 'request-detail-unavailable'])
        expect(f, f'{label}: title in English, and its catalog key', (d['unavailable']['title'], widget(chart, 'Result', 'request-detail-unavailable', d, ex, f'detail unavailable ({label})')['titleKey']),
               (title, {'missing': 'app.service-desk.request-unavailable-missing.title', 'not served': 'app.service-desk.unavailable-absent.title', 'denied': 'app.service-desk.request-unavailable-denied.title', 'failed': 'app.service-desk.request-unavailable-failed.title'}[label]))
    # What kube-apiserver really answers (snowplow's own unserved-API test server): a resource it does not serve is `404 page not found` in text/plain, with no
    # Status; a served resource's missing object is a NotFound Status. Read by name, the words are the only thing that tells them apart.
    PAGE = status(404, 'NotFound', '404 page not found')
    GONE = status(404, 'NotFound', 'zendeskrequests.zendesk.ogen.krateo.io "zr-a" not found')
    for label, err, title in [('not served: 404 page not found, as the Status snowplow stores', PAGE, 'Requests can’t be raised on this platform'),
                              ('not served: 404 page not found, as text', '404 page not found', 'Requests can’t be raised on this platform'),
                              ('deleted: the NotFound Status of a served kind', GONE, 'This request isn’t here')]:
        d, ex, _ = detail(chart, err=err)
        expect(f, f'{label}: one sentence', (widget(chart, 'Result', 'request-detail-unavailable', d, ex, f'detail unavailable ({label})'), d['unavailable']['title'])[1], title)
    # The control: with the old wording test, an installation without the provider tells people their request was deleted.
    ra = chart.get('RESTAction', 'zendesk-request')
    kept = ra['spec']['filter']
    assert '|page not found"; "i"))) as $absent' in kept, 'the page-not-found wording is not in the rendered $absent'
    ra['spec']['filter'] = kept.replace('|page not found"; "i"))) as $absent', '"; "i"))) as $absent')
    try:
        d, ex, _ = detail(chart, err=PAGE)
        expect(f, 'control: with the old $absent wording, a kind that is not served reads as a deleted request (the defect)',
               (widget(chart, 'Result', 'request-detail-unavailable', d, ex, 'detail unavailable (control)'), d['unavailable']['title'])[1], 'This request isn’t here')
    finally:
        ra['spec']['filter'] = kept
    return f


def check_request_read_is_gated_and_as_the_caller(chart):
    f = []
    _, _, dialled = detail(chart, obj=None, name='', ns='')
    expect(f, 'no route params, nothing dialled (prewarm)', dialled, [])
    _, _, dialled = detail(chart, obj=zr('zr-a'))
    expect(f, 'the reads: the request, then the namespace\'s conversations, histories and replies (matched by request_id in the filter), all as the caller, then whether the caller may open the thread and reply', dialled,
           [f'/apis/{ZAPI}/namespaces/acme-retail/zendeskrequests/zr-a'] + [f'/apis/{GROUP}/v1alpha1/namespaces/acme-retail/{r}' for r in ('zendeskrequestconversations', 'zendeskrequesthistories', 'zendeskrequestreplies')]
           + ['access:create:zendeskrequestconversations:acme-retail', 'access:create:zendeskrequestreplies:acme-retail'])
    step = chart.get('RESTAction', 'zendesk-request')['spec']['api'][0]
    expect(f, 'a request is read with the caller\'s own credential', ('userAccessFilter' in step, 'endpointRef' in step), (False, False))
    for ra, res, ver in [('zendesk-requests', 'zendeskrequests', ZAPI), ('request-raise-context', 'zendeskrequestconfigurations', ZCFG)]:
        s = chart.get('RESTAction', ra)['spec']['api'][0]
        expect(f, f'{ra}: listed across namespaces, refiltered as the caller',
               (s['path'], s.get('userAccessFilter')), (f'/apis/{ver}/{res}',
                                                       {'verb': 'list', 'group': ZAPI.split('/')[0], 'resource': res, 'namespaceFrom': '.metadata.namespace'}))
        expect(f, f'{ra}: no endpointRef', 'endpointRef' in s, False)
    return f


def check_ticket_desk_is_gone(chart):
    f = []
    text = json.dumps(chart.docs)
    for gone in ['servicedesk.krateo.io', 'raiseNamespace', 'deskActions', 'assign-to-me', 'keep-open', 'ticket-reply',
                 'ticket-activity', 'objectRef']:
        expect(f, f'no {gone} left', gone in text, False)
    expect(f, 'no CRD rendered', [d['metadata']['name'] for d in chart.docs if d['kind'] == 'CustomResourceDefinition'], [])
    nss = [d for d in chart.docs if d['kind'] == 'Namespace']
    expect(f, 'one namespace, still kept (it holds the orphaned Tickets)',
           [(d['metadata']['name'], d['metadata'].get('annotations', {}).get('helm.sh/resource-policy')) for d in nss],
           [('krateo-service-desk', 'keep')])
    seen = set(re.findall(GROUP.replace('.', r'\.') + r'/[a-z0-9]+', text))
    expect(f, 'the Zendesk apiVersions across the chart are the defines\' two (request v2, configuration and the thread kinds v1alpha1)', seen, {ZAPI, ZCFG})
    expect(f, 'the configuration is read at its own version, never the request\'s',
           sorted(set(re.findall(r'/apis/[^"\' ]*zendeskrequestconfigurations', text))), [f'/apis/{ZCFG}/zendeskrequestconfigurations'])
    # Two steps read it: the raise form's (where may this person raise?) and the queue's `desks` (whose lists could not be read?).
    expect(f, 'who reads the configuration', sorted((d['metadata']['name'], s['name']) for d in chart.docs if d['kind'] == 'RESTAction' for s in d['spec']['api']
                                                    if str(s.get('path') or '').endswith('/zendeskrequestconfigurations')), [('request-raise-context', 'configs'), ('zendesk-requests', 'desks')])
    expect(f, 'ZendeskRequest is v2 and its Configuration v1alpha1 (zendesk-kog 0.2.1 assets; confirm on the served CRDs)',
           (ZAPI, ZCFG), (GROUP + '/v2', GROUP + '/v1alpha1'))
    rules = [r for d in chart.docs if d['kind'] == 'Role' for r in d['rules']]
    expect(f, 'the page grant reads widgets and RESTActions only', sorted({g for r in rules for g in r['apiGroups']}),
           ['templates.krateo.io', 'widgets.templates.krateo.io'])
    expect(f, 'no write verb', sorted({v for r in rules for v in r['verbs']}), ['get', 'list'])
    # Every queue widget reads zendesk-requests with the same identity and the same chip key, so they
    # cannot disagree about Mine.
    readers = [d for d in chart.docs if isinstance(d.get('spec'), dict)
               and (d['spec'].get('apiRef') or {}).get('name') == 'zendesk-requests']
    # By name: 20 draw the queue with or without a request list, and five only with one (its two notes, the Origin chips, the merged cards and table).
    always = ['Alert/service-desk-unreachable', 'BarChart/service-desk-trend', 'Button/service-desk-ask-agentiko', 'Button/service-desk-raise', 'Card/service-desk-list-card',
              'Card/service-desk-trend-card', 'Flex/page-service-desk', 'Flex/service-desk-side', 'Listy/service-desk-by-priority', 'Listy/service-desk-cards',
              'Listy/service-desk-chips-done', 'Listy/service-desk-chips-whose', 'Listy/service-desk-chips-work', 'Listy/service-desk-stats', 'Listy/service-desk-waiting',
              'PieChart/service-desk-by-status', 'Result/service-desk-empty', 'Result/service-desk-first', 'Result/service-desk-unavailable', 'Table/service-desk-requests']
    with_list = ['Alert/service-desk-list-foot', 'Alert/service-desk-list-notes', 'Listy/service-desk-cards-all', 'Listy/service-desk-origin-chips', 'Table/service-desk-requests-all']
    expect(f, 'the queue widgets reading zendesk-requests', sorted(f'{d["kind"]}/{d["metadata"]["name"]}' for d in readers), sorted(always + with_list))
    for d in readers:
            expect(f, f'{d["kind"]}/{d["metadata"]["name"]}: identity and the page\'s keys',
                   (d['spec'].get('identityContext'), d['spec'].get('keyExtras')), (['username'], ['state', 'range', 'view', 'q', 'origin']))
    return f


INC_NS, INC_NAME, INC_UID = 'krateo-system', 'krateo-composition-reconcile-error-20261002-194519', 'b20776b4-8c3c-4940-b981-7597e916f219'


def incident_obj(statement=True):
    """Shaped like the demo cluster's krateo-composition-reconcile-error-20261002-194519, with the owner
    fields incident-provider 0.10.0 adds."""
    rc = {'category': 'config', 'confidence': '0.6', 'owner': 'customer',
          'ownerEvidence': [{'kind': 'component', 'ref': 'apps/Deployment/krateo-system/core-provider'}]}
    if statement:
        rc['statement'] = ('Alert krateo-composition-reconcile-error omits incident-controller from its ServiceName '
                           'NOT IN filter. So its own conflict logs count as composition failures.')
    return {'apiVersion': 'observability.krateo.io/v1alpha1', 'kind': 'Incident',
            'metadata': {'name': INC_NAME, 'namespace': INC_NS, 'uid': INC_UID, 'creationTimestamp': '2026-10-02T19:45:19Z'},
            'spec': {'triggeredAt': '2026-10-02T19:45:19Z'}, 'status': {'state': 'Open', 'rootCause': rc}}


def check_raised_from_an_incident(chart):
    f = []
    ex = {'username': 'maria.rossi@acme.example', 'incidentName': INC_NAME, 'incidentNamespace': INC_NS}
    cfg = configs(('acme-retail', 'zendesk-acme'))
    out, dialled = resolve(chart, 'request-raise-context', {'configs': cfg, 'incident': incident_obj()}, ex)
    expect(f, 'reads exactly this incident', [p for p in dialled if 'incidents' in p],
           [f'/apis/observability.krateo.io/v1alpha1/namespaces/{INC_NS}/incidents/{INC_NAME}'])
    step = [st for st in chart.get('RESTAction', 'request-raise-context')['spec']['api'] if st['name'] == 'incident'][0]
    expect(f, 'as the caller', ('userAccessFilter' in step, 'endpointRef' in step), (False, False))
    form = widget(chart, 'Form', 'request-new', out, ex, 'form (from incident)')
    expect(f, 'the incident form keeps the plain 6 rows', form['textareas'], [{'name': 'description', 'rows': 6}])
    iv = form['initialValues']
    expect(f, 'Subject: the root cause\'s first sentence', iv.get('subject'),
           'Alert krateo-composition-reconcile-error omits incident-controller from its ServiceName NOT IN filter')
    expect(f, 'Description: the incident in plain text, when it started, its summary', iv.get('description', '').startswith(
        f'Incident: {INC_NS}/{INC_NAME}. Started 2026-10-02 19:45 UTC. Root cause (Agentiko, confidence 0.6, category config): '), True)
    expect(f, 'Description: no portal link (Zendesk agents cannot open a customer\'s portal)', '/incidents/' in iv.get('description', ''), False)
    expect(f, 'Kind: Bug', iv.get('kind'), 'Bug')
    expect(f, 'one line above the standing notice: the notice message with the incident it names', (form['noticeKey'], form['noticeParams']), ('app.service-desk.raise-notice.lead', {'lead': 'incident', 'name': INC_NAME, 'namespace': INC_NS}))
    expect(f, 'Cancel goes back to the incident', form['buttonConfig']['secondary']['navigateTo'], f'/incidents/{INC_NS}/{INC_NAME}')
    body = frontend_body(form, dict(iv, priority='high'))
    expect(f, 'the request carries the incident\'s uid', body['metadata']['labels'],
           {'krateo.io/raised-by': 'maria.rossi-acme.example', 'krateo.io/incident-uid': INC_UID})
    expect(f, 'filed through the organisation, as on the plain form', (body['metadata']['namespace'], body['spec']['configurationRef']),
           ('acme-retail', {'name': 'zendesk-acme', 'namespace': 'acme-retail'}))
    expect(f, 'every label value fits', all(len(v) <= 63 for v in body['metadata']['labels'].values()), True)
    keyed = chart.get('Form', 'request-new')['spec'].get('keyExtras')
    expect(f, 'each incident\'s form is its own cache cell (and each composition\'s: check_raised_from_a_composition)', sorted(keyed or []),
           ['compositionApiVersion', 'compositionCluster', 'compositionKind', 'compositionName', 'compositionNamespace', 'incidentName', 'incidentNamespace', 'tenantNamespace', 'topic'])
    # Several configurations: the select, as on the plain form.
    out, _ = resolve(chart, 'request-raise-context', {'configs': configs(('a', 'za'), ('b', 'zb')), 'incident': incident_obj()}, ex)
    expect(f, 'several: the Organisation select comes first', list(json.loads(out['stringSchema'])['properties'])[0], 'organisation')
    # None: the ask-an-administrator page, even from an incident.
    out, _ = resolve(chart, 'request-raise-context', {'configs': configs(), 'incident': incident_obj()}, ex)
    expect(f, 'none: no form', out['hasForm'], False)
    # The incident cannot be read: the form opens empty, with one line.
    for label, inc in [('403', Err(status(403, 'Forbidden', 'incidents "x" is forbidden'))),
                       ('another incident came back', dict(incident_obj(), metadata=dict(incident_obj()['metadata'], name='other')))]:
        out, _ = resolve(chart, 'request-raise-context', {'configs': cfg, 'incident': inc}, ex)
        form = widget(chart, 'Form', 'request-new', out, ex, f'form (incident {label})')
        expect(f, f'{label}: empty form', form['initialValues'], {})
        expect(f, f'{label}: one line says why', (form['noticeKey'], form['noticeParams']), ('app.service-desk.raise-notice.lead', {'lead': 'unread', 'name': INC_NAME, 'namespace': INC_NS}))
        expect(f, f'{label}: no incident label', 'krateo.io/incident-uid' in (frontend_body(form, {'subject': 's', 'description': 'd', 'kind': 'Bug', 'priority': 'low'})['metadata'].get('labels') or {}), False)
        root = widget(chart, 'Flex', 'page-request-new', out, ex, f'raise root (incident {label})')
        expect(f, f'{label}: the form still opens', ids(root['items']), ['request-new-header', 'request-new-form'])
    # No statement yet: Subject names the incident.
    out, _ = resolve(chart, 'request-raise-context', {'configs': cfg, 'incident': incident_obj(statement=False)}, ex)
    expect(f, 'no statement: Subject', out['initialValues']['subject'], f'Incident {INC_NAME}')
    # No parameters (prewarm, a plain visit), or a name without a namespace: nothing dialled.
    _, dialled = resolve(chart, 'request-raise-context', {'configs': cfg}, {'username': 'x'})
    expect(f, 'no parameters: no incident read', [p for p in dialled if 'incidents' in p], [])
    _, dialled = resolve(chart, 'request-raise-context', {'configs': cfg}, {'username': 'x', 'incidentName': INC_NAME})
    expect(f, 'a name without a namespace: no incident read', [p for p in dialled if 'incidents' in p], [])
    # Carried over from test-ticket-from-incident.py, whose subject (pre-fill from an incident) is
    # still here: the owner sentence, one line, no agent note text, the person's edits win, a
    # returned incident with no uid is not used, and the bounds.
    def ctx_for(inc):
        return resolve(chart, 'request-raise-context', {'configs': cfg, 'incident': inc}, ex)[0]
    base = incident_obj()
    desc = ctx_for(base)['initialValues']['description']
    expect(f, 'customer owner', ' Owner: your organization.' in desc, True)
    expect(f, 'evidence, by kind and ref', ' Evidence: component: apps/Deployment/krateo-system/core-provider.' in desc, True)
    expect(f, 'one line until the textarea ships', '\n' in desc, False)
    noted = copy.deepcopy(base)
    noted['status']['rootCause']['ownerEvidence'][0]['note'] = 'conflict logs are the lines that matter'
    expect(f, 'no agent note text', 'conflict logs are the lines' in ctx_for(noted)['initialValues']['description'], False)
    for owner, want in (('unknown', ' Owner: not determined.'), ('vendor', None), (None, None)):
        inc = copy.deepcopy(base)
        if owner is None:
            del inc['status']['rootCause']['owner']
        else:
            inc['status']['rootCause']['owner'] = owner
        d2 = ctx_for(inc)['initialValues']['description']
        expect(f, f'owner {owner}', (want in d2) if want else ('Owner' in d2), bool(want))
    nouid = copy.deepcopy(base)
    del nouid['metadata']['uid']
    expect(f, 'no uid, no label to write: not from the incident', ctx_for(nouid)['fromIncident'], False)
    long_inc = copy.deepcopy(base)
    long_inc['status']['rootCause']['statement'] = 'x' * 400
    iv = ctx_for(long_inc)['initialValues']
    expect(f, 'Subject is not capped: the served schema sets no maxLength', (len(iv['subject']), len(iv['description']) <= 8000), (400, True))
    out, _ = resolve(chart, 'request-raise-context', {'configs': cfg, 'incident': base}, ex)
    form = widget(chart, 'Form', 'request-new', out, ex, 'form (edits win)')
    body = frontend_body(form, {'subject': 'Mine', 'description': 'My words', 'kind': 'FeatureRequest', 'priority': 'low'})
    expect(f, 'the person\'s edits win', (body['spec']['subject'], body['spec']['description'], body['spec']['kind']), ('Mine', 'My words', 'FeatureRequest'))
    return f


CMP_NS, CMP_NAME, CMP_AV, CMP_KIND, CMP_UID = 'shop', 'orders', 'composition.krateo.io/v1-2-0', 'Db', 'c3c1f6a0-2d1b-4c11-9a54-0a5d9d6b1e11'
CMP_PATH = '/apis/composition.krateo.io/v1-2-0/namespaces/shop/dbs/orders'
DISCOVERY = {'kind': 'APIResourceList', 'groupVersion': CMP_AV,
             'resources': [{'name': 'dbs', 'kind': 'Db', 'namespaced': True}, {'name': 'dbs/status', 'kind': 'Db', 'namespaced': True},
                           {'name': 'caches', 'kind': 'Cache', 'namespaced': True}]}


def composition_obj(conditions=None, annotations=None, labels=None, name=CMP_NAME, namespace=CMP_NS, version='1.2.0', uid=None, ticketing=None):
    st = {} if conditions is None else {'conditions': conditions}
    if ticketing is not None:
        st['ticketing'] = ticketing
    if version is not None:
        st['helmChartVersion'] = version
    return {'apiVersion': CMP_AV, 'kind': CMP_KIND,
            'metadata': {'name': name, 'namespace': namespace, 'uid': CMP_UID if uid is None else uid, 'annotations': annotations or {},
                         'labels': dict({'krateo.io/composition-definition-name': 'orders-db', 'krateo.io/composition-version': 'v1-2-0'}, **(labels or {}))},
            'status': st}


def cond(t, s, reason='', message=''):
    c = {'type': t, 'status': s, 'lastTransitionTime': '2026-12-23T09:40:00Z'}
    if reason:
        c['reason'] = reason
    if message:
        c['message'] = message
    return c


def comp_extras(**kw):
    return dict({'username': 'maria.rossi@acme.example', 'compositionName': CMP_NAME, 'compositionNamespace': CMP_NS,
                 'compositionApiVersion': CMP_AV, 'compositionKind': CMP_KIND}, **kw)


ZD_GROUP_VERSION = ('zendesk.ogen.krateo.io', 'v2')


def request_openapi(has_queue=True, kind='ZendeskRequest', ref_spec=False):
    """The apiserver's /openapi/v3/apis/<group>/<version> document for the request kind: the schema the CRD serves, with or without spec.queue."""
    spec = {'$ref': '#/components/schemas/spec'} if ref_spec else {'type': 'object', 'properties': dict({'subject': {'type': 'string'}, 'description': {'type': 'string'}}, **({'queue': {'type': 'string'}} if has_queue else {}))}
    return {'openapi': '3.0.0', 'components': {'schemas': {
        'io.krateo.ogen.zendesk.v2.' + kind: {'type': 'object', 'properties': {'spec': spec}, 'x-kubernetes-group-version-kind': [{'group': ZD_GROUP_VERSION[0], 'version': ZD_GROUP_VERSION[1], 'kind': kind}]},
        'io.krateo.ogen.zendesk.v2.ZendeskRequestList': {'type': 'object', 'properties': {'items': {'type': 'array'}}, 'x-kubernetes-group-version-kind': [{'group': ZD_GROUP_VERSION[0], 'version': ZD_GROUP_VERSION[1], 'kind': 'ZendeskRequestList'}]}}}}


def comp_resolve(chart, comp, extras=None, cfg=None, discovery=DISCOVERY, request_schema=True, extra_resp=None):
    """request-raise-context with the composition steps. The harness stores a step's raw response, so the step's own `filter` (compKind's, which picks the plural out of
    the discovery document) is run here first, on the document and the extras, the way snowplow applies it."""
    ex = extras if extras is not None else comp_extras()
    steps = {s['name']: s for s in chart.get('RESTAction', 'request-raise-context')['spec']['api']}
    resp = {'configs': cfg if cfg is not None else configs(('acme-retail', 'zendesk-acme'))}
    if discovery is not None:
        picked = tbi.jq(steps['compKind']['filter'], {'compKind': discovery, 'extras': ex}) if not isinstance(discovery, Err) else None
        resp['compKind'] = discovery if isinstance(discovery, Err) else picked
    if comp is not None:
        resp['composition'] = comp
    if request_schema is not None:
        # The requestSchema step's own filter, on the OpenAPI document (True = the kind has spec.queue, False = it has not, a dict = that document, an Err = unreadable).
        doc = request_openapi(request_schema) if isinstance(request_schema, bool) else request_schema
        resp['requestSchema'] = doc if isinstance(doc, Err) else tbi.jq(steps['requestSchema']['filter'], {'requestSchema': doc})
    resp.update(extra_resp or {})
    out, dialled = resolve(chart, 'request-raise-context', resp, ex)
    return out, dialled, ex


def check_raised_from_a_composition(chart):
    f = []
    sentinel = 'S3CRET-TOKEN-hunter2'
    msg = f'deployment orders-api has 0 of 2 ready: password={sentinel}'
    ready_false = [cond('Ready', 'False', 'ReconcileError', msg), cond('Synced', 'True', 'Reconciled')]
    comp = composition_obj(ready_false)
    out, dialled, ex = comp_resolve(chart, comp)
    expect(f, 'reads the kind\'s discovery document, then exactly this composition', [p for p in dialled if 'composition.krateo.io' in p], ['/apis/composition.krateo.io/v1-2-0', CMP_PATH])
    steps = {s['name']: s for s in chart.get('RESTAction', 'request-raise-context')['spec']['api']}
    expect(f, 'both reads are the caller\'s own: no userAccessFilter, no endpointRef, a GET, continueOnError',
           [(('userAccessFilter' in steps[n]), ('endpointRef' in steps[n]), steps[n]['verb'], steps[n]['continueOnError']) for n in ('compKind', 'composition')], [(False, False, 'GET', True)] * 2)
    form = widget(chart, 'Form', 'request-new', out, ex, 'form (from composition)')
    iv = form['initialValues']
    expect(f, 'Subject names the composition and says it is not ready', iv.get('subject'), 'Composition orders in shop is not ready')
    expect(f, 'Description: name, kind and blueprint with its chart version, namespace and cluster, state since when (UTC) with the condition type and reason, the message ("shortened" only if it was cut), in lines',
           iv.get('description', '').split('\n'),
           ['Composition: orders', 'Kind: Db (composition.krateo.io/v1-2-0) · Blueprint: orders-db 1.2.0', 'Namespace: shop · Cluster: this platform',
            'State: not ready since 2026-12-23 09:40 UTC · Condition: Ready=False, reason ReconcileError', f'Last error: {msg}'])
    expect(f, 'Kind: Bug when it is not ready', iv.get('kind'), 'Bug')
    expect(f, 'one line above the standing notice, by its key and params',
           (form['notice'].startswith('From composition orders in shop. The request goes to your organization’s service desk. '), form['noticeKey'], form['noticeParams']),
           (True, 'app.service-desk.raise-notice.lead', {'lead': 'composition', 'name': 'orders', 'namespace': 'shop'}))
    expect(f, 'filled from a composition the description box shows 10 rows, so the last error is not left below the fold',
           form['textareas'], [{'name': 'description', 'rows': 10}])
    expect(f, 'Cancel goes back to the composition, by the kind its page was opened with', form['buttonConfig']['secondary']['navigateTo'],
           '/compositions/shop/orders?apiVersion=composition.krateo.io%2Fv1-2-0&kind=Db')
    schema = json.loads(out['stringSchema'])
    expect(f, 'Description\'s help is the password line, by its key, only in this case',
           (schema['properties']['description']['description'], schema['properties']['description']['descriptionKey']),
           ('What happened, or what you need. Check the text for passwords before you send it.', 'app.service-desk.raise-description.description-composition'))
    plain, _ = raise_ctx(chart, configs(('acme-retail', 'zendesk-acme')))
    expect(f, 'the plain form keeps its own help line', json.loads(plain['stringSchema'])['properties']['description']['descriptionKey'], 'app.service-desk.raise-description.description')
    # What the request carries: the message only in the description; no user name anywhere but the raised-by label and annotation the form already wrote.
    body = frontend_body(form, dict(iv, priority='high'))
    spec_without = {k: v for k, v in body['spec'].items() if k != 'description'}
    expect(f, 'the message is in the description and nowhere else in the request',
           (sentinel in body['spec']['description'], sentinel in json.dumps(spec_without), sentinel in json.dumps(body['metadata']), sentinel in json.dumps({k: v for k, v in body.items() if k not in ('spec',)})),
           (True, False, False, False))
    expect(f, 'no user name in any spec field, the reference included', 'maria' in json.dumps(body['spec']), False)
    expect(f, 'the request carries the composition\'s uid as its label, and no label or annotation names the composition otherwise',
           (body['metadata'].get('labels'), sorted(body['metadata'].get('annotations', {}))),
           ({'krateo.io/raised-by': 'maria.rossi-acme.example', 'krateo.io/composition-uid': CMP_UID}, ['krateo.io/raised-by']))
    expect(f, 'every label value fits', all(len(v) <= 63 for v in body['metadata']['labels'].values()), True)
    nouid = composition_obj(ready_false)
    del nouid['metadata']['uid']
    o_nouid, _, ex_nouid = comp_resolve(chart, nouid)
    expect(f, 'a composition with no uid carries no label', 'krateo.io/composition-uid' in (frontend_body(widget(chart, 'Form', 'request-new', o_nouid, ex_nouid, 'form (no uid)'), dict(iv, priority='low'))['metadata'].get('labels') or {}), False)
    o_bad, _, ex_bad = comp_resolve(chart, Err(status(403, 'Forbidden', 'no')))
    expect(f, 'an unreadable composition carries no label', 'krateo.io/composition-uid' in (frontend_body(widget(chart, 'Form', 'request-new', o_bad, ex_bad, 'form (unread)'), {'subject': 's', 'description': 'd', 'kind': 'Bug', 'priority': 'low'})['metadata'].get('labels') or {}), False)
    expect(f, 'neither the message nor the user name is in the cancel address', (sentinel in form['buttonConfig']['secondary']['navigateTo'], 'maria' in form['buttonConfig']['secondary']['navigateTo']), (False, False))
    expect(f, 'neither is in the page address the form was reached by (the output carries only names)', (sentinel in json.dumps({k: v for k, v in out.items() if k not in ('initialValues',)}), 'maria' in json.dumps(out)), (False, False))
    expect(f, 'filed through the organisation, as on the plain form', (body['metadata']['namespace'], body['spec']['configurationRef']), ('acme-retail', {'name': 'zendesk-acme', 'namespace': 'acme-retail'}))
    # A message longer than 500 characters is cut to 500 (with an ellipsis), in the description only.
    long = composition_obj([cond('Ready', 'False', 'ReconcileError', 'x' * 900)])
    desc = comp_resolve(chart, long)[0]['initialValues']['description']
    last = [l for l in desc.split('\n') if l.startswith('Last error')][0]
    expect(f, 'a long message is cut to 500 characters and says it was shortened', (last.startswith('Last error (shortened): '), len(last) - len('Last error (shortened): '), last.endswith('…')), (True, 500, True))
    exact = composition_obj([cond('Ready', 'False', 'ReconcileError', 'y' * 500)])
    last = [l for l in comp_resolve(chart, exact)[0]['initialValues']['description'].split('\n') if l.startswith('Last error')][0]
    expect(f, 'a message of exactly 500 characters is kept whole and is not called shortened', (last.startswith('Last error: '), len(last) - len('Last error: '), last.endswith('…')), (True, 500, False))
    over = composition_obj([cond('Ready', 'False', 'ReconcileError', 'z' * 501)])
    last = [l for l in comp_resolve(chart, over)[0]['initialValues']['description'].split('\n') if l.startswith('Last error')][0]
    expect(f, '501 characters is cut: says shortened', (last.startswith('Last error (shortened): '), len(last) - len('Last error (shortened): ')), (True, 500))
    # Quotes, apostrophes, line breaks, tabs, a brace and a backslash: one line, kept as text, and the schema string is still JSON.
    odd = 'failed: "x" and \'y\'\nsecond line\r\n\tthird {braces} \\ done'
    out2, _, ex2 = comp_resolve(chart, composition_obj([cond('Ready', 'False', 'ReconcileError', odd)]))
    last = [l for l in out2['initialValues']['description'].split('\n') if l.startswith('Last error')][0]
    expect(f, 'quotes, line breaks, tabs, braces and a backslash: one line, the words kept', last,
           'Last error: failed: "x" and \'y\' second line third {braces} \\ done')
    expect(f, 'the schema is still JSON', sorted(json.loads(out2['stringSchema'])['properties']), ['description', 'kind', 'priority', 'subject'])
    json.dumps(out2)
    # No conditions at all, a Ready one, and a paused one.
    none = comp_resolve(chart, composition_obj(None))[0]['initialValues']
    expect(f, 'no conditions: says so, names no condition and no error, sets no kind', (none['description'].split('\n')[3:], none['subject'], 'kind' in none),
           (['State: no Ready condition reported'], 'Composition orders in shop', False))
    expect(f, 'an empty list is the same', comp_resolve(chart, composition_obj([]))[0]['initialValues']['description'].split('\n')[3:], ['State: no Ready condition reported'])
    ok = comp_resolve(chart, composition_obj([cond('Ready', 'True', 'Available'), cond('Synced', 'True', 'Reconciled')]))[0]['initialValues']
    expect(f, 'ready: the Ready condition, no error line, no kind', (ok['description'].split('\n')[3:], ok['subject'], 'kind' in ok),
           (['State: ready since 2026-12-23 09:40 UTC · Condition: Ready=True, reason Available'], 'Composition orders in shop', False))
    other = comp_resolve(chart, composition_obj([cond('Ready', 'True', 'Available'), cond('Synced', 'False', 'SyncFailed', 'cannot sync')]))[0]['initialValues']
    expect(f, 'a condition that is not True is the one reported, even beside a True Ready', other['description'].split('\n')[3:],
           ['State: ready since 2026-12-23 09:40 UTC · Condition: Synced=False, reason SyncFailed', 'Last error: cannot sync'])
    paused = comp_resolve(chart, composition_obj(ready_false, annotations={'krateo.io/paused': 'true'}))[0]['initialValues']
    expect(f, 'paused: the subject says so', paused['subject'], 'Composition orders in shop is paused')
    junk = comp_resolve(chart, composition_obj([{'type': 7, 'status': None, 'reason': ['x'], 'message': {'a': 1}}, 'nope']))[0]['initialValues']
    expect(f, 'conditions of the wrong shape do not break it', junk['subject'], 'Composition orders in shop')
    # The composition cannot be read: an empty form with the honest sentence, the form still opens.
    for label, c in [('403', Err(status(403, 'Forbidden', 'dbs.composition.krateo.io "orders" is forbidden: User "maria" cannot get resource')) ),
                     ('404', Err(status(404, 'NotFound', 'dbs.composition.krateo.io "orders" not found'))),
                     ('another composition came back', composition_obj(ready_false, name='other')),
                     ('another namespace came back', composition_obj(ready_false, namespace='elsewhere')),
                     ('nothing came back', None)]:
        o, _, ex3 = comp_resolve(chart, c)
        fm = widget(chart, 'Form', 'request-new', o, ex3, f'form (composition {label})')
        expect(f, f'{label}: empty form', fm['initialValues'], {})
        expect(f, f'{label}: one line says why, by its key', (fm['notice'].startswith('Composition orders in shop could not be read, so this form is not filled in from it. '), fm['noticeParams']),
               (True, {'lead': 'compositionUnread', 'name': 'orders', 'namespace': 'shop'}))
        expect(f, f'{label}: Cancel goes to the queue', fm['buttonConfig']['secondary']['navigateTo'], '/service-desk')
        expect(f, f'{label}: the plain help line, no password line', json.loads(o['stringSchema'])['properties']['description']['descriptionKey'], 'app.service-desk.raise-description.description')
        root = widget(chart, 'Flex', 'page-request-new', o, ex3, f'raise root (composition {label})')
        expect(f, f'{label}: the form still opens', ids(root['items']), ['request-new-header', 'request-new-form'])
        expect(f, f'{label}: no composition detail leaks into the output', (sentinel in json.dumps(o), 'ReconcileError' in json.dumps(o)), (False, False))
    # The kind the link names is not in the discovery document, or the document could not be read: nothing is read, and it says so.
    for label, disc in [('kind not served', dict(DISCOVERY, resources=[{'name': 'caches', 'kind': 'Cache'}])), ('discovery failed', Err(BROKEN)), ('discovery 404', Err(NOT_SERVED))]:
        o, dialled, ex3 = comp_resolve(chart, comp, discovery=disc)
        expect(f, f'{label}: the composition is not read', [p for p in dialled if p.endswith('/orders')], [])
        expect(f, f'{label}: an empty form with the unreadable line', (o['initialValues'], o['noticeLead']), ({}, 'compositionUnread'))
    pl = tbi.jq(steps['compKind']['filter'], {'compKind': dict(DISCOVERY, resources=[{'name': 'dbs/status', 'kind': 'Db'}, {'name': 'DBS', 'kind': 'Db'}, {'name': 'dbs', 'kind': 'Db'}]), 'extras': comp_extras()})
    expect(f, 'only a plain plural that discovery serves for that Kind is used (no subresource, no odd characters)', [(p['plural'], p['version'], p['name'], p['namespace']) for p in pl], [('dbs', 'v1-2-0', 'orders', 'shop')])
    # Another person\'s composition through a typed address: the read is the caller\'s, so a refusal reads as unreadable; and a value that is not a plain name is never dialled.
    for label, change in [('no parameters', {k: None for k in ('compositionName', 'compositionNamespace', 'compositionApiVersion', 'compositionKind')}),
                          ('no namespace', {'compositionNamespace': None}), ('no name', {'compositionName': None}), ('no kind', {'compositionKind': None}),
                          ('another group', {'compositionApiVersion': 'apps/v1'}), ('a path in the version', {'compositionApiVersion': 'composition.krateo.io/v1/../../x'}),
                          ('a path in the group', {'compositionApiVersion': 'composition.krateo.io/../x/v1'}), ('a query in the version', {'compositionApiVersion': 'composition.krateo.io/v1?x=1'}),
                          ('a slash in the kind', {'compositionKind': 'Db/../x'}), ('a dot in the kind', {'compositionKind': 'Db.x'}),
                          ('a slash in the namespace', {'compositionNamespace': 'a/b'}), ('upper case in the name', {'compositionName': 'Orders'}),
                          ('a path in the name', {'compositionName': '../secrets/x'}), ('a query in the name', {'compositionName': 'orders?watch=1'}),
                          ('an empty name', {'compositionName': ''}), ('a number', {'compositionName': 7})]:
        ex3 = {k: v for k, v in dict(comp_extras(), **change).items() if v is not None}
        _, dialled, _ = comp_resolve(chart, comp, extras=ex3)
        expect(f, f'{label}: nothing about a composition is dialled', [p for p in dialled if 'composition.krateo.io' in p], [])
    # Version, cluster and since: read from the composition, never converted from the apiVersion; the cluster is a plain name or this platform.
    nov = comp_resolve(chart, composition_obj(ready_false, version=None))[0]['initialValues']['description'].split('\n')
    expect(f, 'no chart version on the composition: the blueprint line has the name and no version (the apiVersion is not converted)', nov[1], 'Kind: Db (composition.krateo.io/v1-2-0) · Blueprint: orders-db')
    nolbl = comp_resolve(chart, composition_obj(ready_false, labels={'krateo.io/composition-definition-name': ''}))[0]['initialValues']['description'].split('\n')
    expect(f, 'no blueprint label: no blueprint part at all', nolbl[1], 'Kind: Db (composition.krateo.io/v1-2-0)')
    nots = comp_resolve(chart, composition_obj([{'type': 'Ready', 'status': 'False', 'reason': 'ReconcileError'}]))[0]['initialValues']['description'].split('\n')
    expect(f, 'no transition time: no "since"', nots[3], 'State: not ready · Condition: Ready=False, reason ReconcileError')
    odd_ts = comp_resolve(chart, composition_obj([dict(cond('Ready', 'False', 'X'), lastTransitionTime='yesterday')]))[0]['initialValues']['description'].split('\n')
    expect(f, 'a time that is not a time: no "since"', odd_ts[3], 'State: not ready · Condition: Ready=False, reason X')
    frac = comp_resolve(chart, composition_obj([dict(cond('Ready', 'False', 'X'), lastTransitionTime='2026-12-03T08:05:09.123456+00:00')]))[0]['initialValues']['description'].split('\n')
    expect(f, 'a fractional second and an offset are read, written in UTC', frac[3], 'State: not ready since 2026-12-03 08:05 UTC · Condition: Ready=False, reason X')
    for given, want in [('edge-2', 'Cluster: edge-2'), ('', 'Cluster: this platform'), ('a/b', 'Cluster: this platform'), ('x' * 80, 'Cluster: this platform'), ('has space', 'Cluster: this platform')]:
        d_ = comp_resolve(chart, comp, extras=comp_extras(compositionCluster=given))[0]['initialValues']['description'].split('\n')
        expect(f, f'cluster {given[:12]!r}', d_[2].split(' · ')[1], want)
    # Several organisations and none, with a composition.
    o, _, ex3 = comp_resolve(chart, comp, cfg=configs(('a', 'za'), ('b', 'zb')))
    expect(f, 'several: the Organisation select comes first, and the pre-fill is there', (list(json.loads(o['stringSchema'])['properties'])[0], bool(o['initialValues'].get('subject'))), ('organisation', True))
    o, _, ex3 = comp_resolve(chart, comp, cfg=configs())
    expect(f, 'none: no form, from a composition too', o['hasForm'], False)
    # Every widget on this screen is its own cache cell per composition.
    for kind, name in [('Form', 'request-new'), ('Flex', 'page-request-new'), ('PageHeader', 'request-new-header'), ('Result', 'request-new-unavailable')]:
        expect(f, f'{kind}/{name}: keyExtras carry the incident\'s two and the composition\'s five', sorted(chart.get(kind, name)['spec'].get('keyExtras') or []),
               ['compositionApiVersion', 'compositionCluster', 'compositionKind', 'compositionName', 'compositionNamespace', 'incidentName', 'incidentNamespace', 'tenantNamespace', 'topic'])
    # No composition parameters: the incident case and the plain case are unchanged.
    plain_out, dialled = resolve(chart, 'request-raise-context', {'configs': configs(('acme-retail', 'zendesk-acme'))}, {'username': 'x'})
    expect(f, 'a plain visit dials nothing about a composition', [p for p in dialled if 'composition.krateo.io' in p], [])
    expect(f, 'a plain visit carries no notice lead', (plain_out['noticeLead'], plain_out['incidentNotice']), ('other', ''))
    return f


SERVED = os.path.join(HERE, 'fixtures', 'zendesk-crds-served-demo.json')


QUEUE = 'invented-queue_7'


def check_raised_from_a_composition_with_the_blueprints_queue(chart):
    """The composition's own status.ticketing.queue (a string; absent means none), sent as spec.queue only if the request kind's published schema has the property."""
    f = []
    ready = [cond('Ready', 'True'), cond('Synced', 'True')]
    steps = {s['name']: s for s in chart.get('RESTAction', 'request-raise-context')['spec']['api']}
    expect(f, 'the schema read is the caller\'s own: a GET of the request kind\'s OpenAPI document, no userAccessFilter, no endpointRef, continueOnError, no error key',
           (('userAccessFilter' in steps['requestSchema']), ('endpointRef' in steps['requestSchema']), steps['requestSchema']['verb'], steps['requestSchema']['continueOnError'], 'errorKey' in steps['requestSchema'], steps['requestSchema']['path']),
           (False, False, 'GET', True, False, '/openapi/v3/apis/zendesk.ogen.krateo.io/v2'))

    def run(ticketing, schema=True):
        comp = composition_obj(ready, ticketing=ticketing)
        out, dialled, ex = comp_resolve(chart, comp, request_schema=schema)
        form = widget(chart, 'Form', 'request-new', out, ex, 'form (queue)')
        body = frontend_body(form, {'subject': 's', 'description': 'd', 'kind': 'Bug', 'priority': 'normal', 'organisation': 'acme-retail/zendesk-acme'})
        return out, [p for p in dialled if p.startswith('/openapi/')], body

    out, read, body = run({'queue': QUEUE})
    expect(f, 'queue present and the kind has the field: spec.queue is the blueprint\'s own value, after one read of the OpenAPI document', (body['spec'].get('queue'), read), (QUEUE, ['/openapi/v3/apis/zendesk.ogen.krateo.io/v2']))
    expect(f, 'nothing but the one boolean leaves the schema read', ('components' in json.dumps(out), 'x-kubernetes-group-version-kind' in json.dumps(out)), (False, False))
    out2, read2, body2 = run({'queue': QUEUE}, schema=False)
    expect(f, 'queue present but the kind has no such field: no queue is sent, the request still goes', ('queue' in body2['spec'], body2['spec'].get('subject'), body2['spec'].get('kind')), (False, 's', 'Bug'))
    for label, schema in [('the document cannot be read', Err(status(403, 'Forbidden', 'no'))), ('the kind is not in the document', request_openapi(True, kind='SomethingElse')),
                          ('the spec is a reference the document does not inline', request_openapi(True, ref_spec=True)), ('an empty document', {}), ('no document at all', None)]:
        _, _, b = run({'queue': QUEUE}, schema=schema)
        expect(f, f'{label}: no queue, the request still goes', ('queue' in b['spec'], b['spec'].get('subject')), (False, 's'))
    for label, tk in [('no ticketing in the status', None), ('ticketing without a queue', {}), ('an empty queue', {'queue': ''}), ('upper case', {'queue': 'Support'}), ('a space', {'queue': 'a b'}),
                      ('64 characters', {'queue': 'a' * 64}), ('a path', {'queue': '../x'}), ('a number', {'queue': 7}), ('an object', {'queue': {'a': 'b'}}), ('ticketing is a string', 'support')]:
        _, rd, b = run(tk)
        expect(f, f'{label}: no queue is sent and the OpenAPI document is not even read', ('queue' in b['spec'], rd), (False, []))
    expect(f, 'the longest valid value is accepted', run({'queue': 'a' * 63})[2]['spec'].get('queue'), 'a' * 63)
    # Only from a composition's page: a plain form and an incident's form never read the schema.
    out3, dl3 = resolve(chart, 'request-raise-context', {'configs': configs(('acme-retail', 'zendesk-acme'))}, {'username': 'maria.rossi@acme.example'})
    expect(f, 'the plain form reads no OpenAPI document', [p for p in dl3 if p.startswith('/openapi/')], [])
    return f


ROLE_STAGES = ('roleCreate', 'roleList', 'roleUpdate', 'rolePatch')


def check_the_role_word_in_a_request(chart):
    """The person's role goes into the request as ONE word, the last line of the description (the provider passes the description on and nothing else of the object:
    a label or an annotation never reaches the ticket). Asked AS THE PERSON when the form is resolved, with `access` stages (GET-only, so the form stays cached).
    The rule, in this order: may create rolebindings in the composition's namespace -> administrator; else may list them -> NO line; else may update OR patch the
    composition by name -> member; else reader. A stage that gave no answer (failed, no result) before the deciding one is NO line, never reader."""
    f = []
    comp = composition_obj([cond('Ready', 'True', 'Available')])
    T, F, X = True, False, None   # X = no answer at all (the stage failed or left no result)

    def ask(c, l, u, p, composition=comp, extras=None):
        resp = {}
        for name, v in zip(ROLE_STAGES, (c, l, u, p)):
            if v is not None:
                resp[name] = Err({'code': 403}) if v == 'err' else v
        out, dialled, ex = comp_resolve(chart, composition, extras=extras, extra_resp=resp)
        return out, dialled, ex
    cases = [
        ('may create rolebindings', (T, F, F, F), 'administrator'), ('administrator whatever else says', (T, T, T, T), 'administrator'),
        ('cannot create, may list: no line', (F, T, T, T), ''), ('cannot create, may list, cannot write: no line', (F, T, F, F), ''),
        ('may update', (F, F, T, F), 'member'), ('may only patch', (F, F, F, T), 'member'), ('may do both', (F, F, T, T), 'member'),
        ('may do nothing', (F, F, F, F), 'reader'),
        ('create unanswered, the rest says no: NOT reader', (X, F, F, F), ''), ('create failed (403), the rest says no: NOT reader', ('err', F, F, F), ''),
        ('create unanswered, the rest allows: NOT administrator, NOT member', (X, T, T, T), ''),
        ('list unanswered after a no: NOT reader', (F, X, F, F), ''), ('list failed: NOT member', (F, 'err', T, T), ''),
        ('update unanswered, patch says no: NOT reader', (F, F, X, F), ''), ('patch unanswered, update says no: NOT reader', (F, F, F, X), ''),
        ('update unanswered, patch allows: member', (F, F, X, T), 'member'), ('update failed, patch allows: member', (F, F, 'err', T), 'member'),
        ('nothing answered', (X, X, X, X), '')]
    for label, answers, want in cases:
        out, _, ex = ask(*answers)
        form = widget(chart, 'Form', 'request-new', out, ex, 'form (role: ' + label + ')')
        body = frontend_body(form, {'subject': 'Slow', 'description': 'It is slow.', 'kind': 'Bug', 'priority': 'low'})
        desc = body['spec']['description']
        expect(f, f'{label}: the word', out.get('roleWord', 'MISSING'), want)
        expect(f, f'{label}: the description ends with the English line after ONE empty line, and nothing else was added',
               desc, 'It is slow.' + ('\n\nUser role on this resource: ' + want if want else ''))
        helps = form.get('fieldHelp') or []
        expect(f, f'{label}: one calm line under Description, by its key, in English beside it; none without a word',
               [(h['name'], h['textKey'], h['text']) for h in helps],
               [('description', 'app.service-desk.raise-role-note.resource-' + want, 'Added to the request: your role on this resource, ' + want + '.')] if want else [])
        expect(f, f'{label}: nothing of the person (name, group) and no annotation or label for the role is written',
               ('maria.rossi' in json.dumps(body['spec']), 'role' in json.dumps(body['metadata']).lower()), (False, False))
    # The person types the line themselves: the real one still stands as the LAST line, not replaced and not left out.
    out, _, ex = ask(F, F, F, F)
    form = widget(chart, 'Form', 'request-new', out, ex, 'form (typed line)')
    typed = 'Please help.\n\nUser role on this resource: administrator\n\n'
    desc = frontend_body(form, {'subject': 'S', 'description': typed, 'kind': 'Bug', 'priority': 'low'})['spec']['description']
    expect(f, 'a line typed by the person stays where it is and the real one is the last line (trailing blank lines are not kept)',
           desc, 'Please help.\n\nUser role on this resource: administrator\n\nUser role on this resource: reader')
    # No composition read (the link names none, or the read was refused): no line, whatever the stages say.
    none_ex = comp_extras(compositionName=None, compositionNamespace=None, compositionApiVersion=None, compositionKind=None)
    out, dialled, ex = comp_resolve(chart, None, extras=none_ex, extra_resp={n: T for n in ROLE_STAGES})
    expect(f, 'no composition and no tenant: no word, and no access question is dialled', (out.get('roleWord'), [d for d in dialled if d.startswith('access:')]), ('', []))
    out, dialled, ex = comp_resolve(chart, Err({'code': 403}), extra_resp={n: T for n in ROLE_STAGES})
    expect(f, 'a composition the person cannot read: no word', out.get('roleWord'), '')
    # The stages: GET-only `access` stages asked as the person, in the composition's own namespace and by its own name.
    steps = {s['name']: s for s in chart.get('RESTAction', 'request-raise-context')['spec']['api']}
    got = {n: ((steps[n].get('access') or {}).get('verb'), (steps[n].get('access') or {}).get('group'), (steps[n].get('access') or {}).get('resource'),
               (steps[n].get('access') or {}).get('namespace'), (steps[n].get('access') or {}).get('name'), sorted(k for k in steps[n] if k in ('verb', 'path', 'payload', 'endpointRef', 'userAccessFilter')))
           for n in ROLE_STAGES if n in steps}
    want_stages = {'roleCreate': ('create', 'rbac.authorization.k8s.io', 'rolebindings', '${ .namespace }', None, []),
                   'roleList': ('list', 'rbac.authorization.k8s.io', 'rolebindings', '${ .namespace }', None, []),
                   'roleUpdate': ('update', 'composition.krateo.io', '${ .plural }', '${ .namespace }', '${ .name }', []),
                   'rolePatch': ('patch', 'composition.krateo.io', '${ .plural }', '${ .namespace }', '${ .name }', [])}
    expect(f, 'the four stages: access only (no verb, path, payload or endpoint), the composition ones by name (a Role with resourceNames passes)', got, want_stages)
    out, dialled, ex = ask(F, F, F, F)
    expect(f, 'the questions asked are about this composition: rolebindings in its namespace, its kind\'s plural in its namespace',
           sorted(d for d in dialled if d.startswith('access:')),
           sorted(['access:create:rolebindings:shop', 'access:list:rolebindings:shop', 'access:update:dbs:shop', 'access:patch:dbs:shop']))
    ra = chart.get('RESTAction', 'request-raise-context')['spec']
    expect(f, 'the form stays cacheable: no stage of request-raise-context is anything but a GET', [s['name'] for s in ra['api'] if 'access' not in s and str(s.get('verb', 'GET')).upper() != 'GET'], [])
    return f


def check_the_role_word_in_a_tenant(chart):
    """From a tenant (`tenantNamespace`, no composition): administrator / no line from the two rolebinding questions in the tenant's namespace; only when neither decided, one
    `access` create per served plural of composition.krateo.io there (no subresource): one yes is member, every kind answered no is reader, no kinds / a failed discovery / a kind
    with no answer and no yes is NO line. The line says 'in this tenant'."""
    import time
    f = []
    T, F = True, False
    steps = {s['name']: s for s in chart.get('RESTAction', 'request-raise-context')['spec']['api']}
    plurals = ['kind%02d' % i for i in range(40)]
    docs = [{'groupVersion': 'composition.krateo.io/v1-0-0', 'resources': [{'name': p, 'kind': p.title()} for p in plurals[:25]] + [{'name': plurals[0] + '/status', 'kind': 'Kind00'}]},
            {'groupVersion': 'composition.krateo.io/v1-1-0', 'resources': [{'name': p, 'kind': p.title()} for p in plurals[20:]]}]
    group = {'versions': [{'version': 'v1-0-0'}, {'version': 'v1-1-0'}, {'version': 'not a version'}]}

    def ask(c, l, kinds, tenant='alex', group_doc=group, kind_docs=docs, extras=None):
        ex = extras if extras is not None else {'username': 'maria.rossi@acme.example', 'tenantNamespace': tenant}
        resp = {'configs': configs(('acme-retail', 'zendesk-acme'))}
        for n, v in (('roleCreate', c), ('roleList', l)):
            if v is not None:
                resp[n] = Err({'code': 403}) if v == 'err' else v
        if group_doc is not None:
            resp['tenantVersions'] = group_doc if isinstance(group_doc, Err) else tbi.jq(steps['tenantVersions']['filter'], {'tenantVersions': group_doc})
        if kind_docs is not None:
            resp['tenantKinds'] = kind_docs
        if kinds is not None:
            resp['roleKind'] = kinds
        t0 = time.time()
        out, dialled = resolve(chart, 'request-raise-context', resp, ex)
        return out, dialled, ex, time.time() - t0
    none_yes = {p: F for p in plurals}
    cases = [
        ('may create rolebindings there', (T, F, None), 'administrator', 0), ('may list them', (F, T, None), '', 0),
        ('one kind may be created', (F, F, dict(none_yes, kind33=T)), 'member', 40), ('no kind may be created', (F, F, none_yes), 'reader', 40),
        ('one kind has no answer, no yes', (F, F, {p: F for p in plurals[1:]}), '', 40),
        ('one kind has no answer, one yes', (F, F, dict({p: F for p in plurals[1:]}, kind05=T)), 'member', 40),
        ('create unanswered', (None, F, none_yes), '', 0), ('create failed', ('err', F, none_yes), '', 0), ('list unanswered', (F, None, none_yes), '', 0),
        ('no kind answered at all', (F, F, {}), '', 40)]
    for label, (c, l, kinds), want, asked in cases:
        out, dialled, ex, _ = ask(c, l, kinds)
        n_kind = len([d for d in dialled if d.startswith('access:create:kind')])
        expect(f, f'tenant, {label}: the word, and the kinds asked about only when the rolebindings did not decide',
               (out.get('roleWord'), n_kind, sorted(d for d in dialled if d.startswith('access:') and 'kind' not in d)),
               (want, asked, ['access:create:rolebindings:alex', 'access:list:rolebindings:alex'] if (c is not None or l is not None) else sorted(['access:create:rolebindings:alex', 'access:list:rolebindings:alex'])))
        form = widget(chart, 'Form', 'request-new', out, ex, 'form (tenant: ' + label + ')')
        desc = frontend_body(form, {'subject': 'S', 'description': 'It is slow.', 'kind': 'Bug', 'priority': 'low'})['spec']['description']
        expect(f, f'tenant, {label}: the line, and its calm sentence by key', (desc, [(h['textKey'], h['text']) for h in form.get('fieldHelp') or []]),
               ('It is slow.' + ('\n\nUser role in this tenant: ' + want if want else ''),
                [('app.service-desk.raise-role-note.tenant-' + want, 'Added to the request: your role in this tenant, ' + want + '.')] if want else []))
    out, dialled, _, took = ask(F, F, none_yes)
    expect(f, 'tenant: the 40 kinds are asked once each (the subresource and the kind served in both versions are not), and the group\'s two real versions are read, not the odd one',
           (len([d for d in dialled if d.startswith('access:create:kind')]), [d for d in dialled if d.startswith('/apis/composition.krateo.io')]),
           (40, ['/apis/composition.krateo.io', '/apis/composition.krateo.io/v1-0-0', '/apis/composition.krateo.io/v1-1-0']))
    print(f'        (stand-in: resolving the form with 40 kinds took {took * 1000:.0f} ms of jq in this test; the real cost is 1 + versions plain reads and 40 access answers that are no request)')
    out, _, _, _ = ask(F, F, none_yes, group_doc=Err({'code': 403}))
    expect(f, 'tenant: a failed discovery is no line', out.get('roleWord'), '')
    out, _, _, _ = ask(F, F, {}, kind_docs=[{'resources': []}])
    expect(f, 'tenant: no kind served is no line, not reader', out.get('roleWord'), '')
    for label, ex in [('no tenant and no composition', {'username': 'u'}), ('an invalid tenant', {'username': 'u', 'tenantNamespace': 'A/b'}), ('a path as tenant', {'username': 'u', 'tenantNamespace': '../x'}),
                      ('a number', {'username': 'u', 'tenantNamespace': 7}), ('empty', {'username': 'u', 'tenantNamespace': ''})]:
        out, dialled, _, _ = ask(T, T, none_yes, extras=ex)
        expect(f, f'{label}: no word and nothing asked or read', (out.get('roleWord'), [d for d in dialled if d.startswith('access:') or 'composition.krateo.io' in d]), ('', []))
    # A composition named wins over a tenant: an unreadable composition is no line, not a tenant answer.
    out, dialled, _, _ = ask(T, T, none_yes, extras={'username': 'u', 'tenantNamespace': 'alex', 'compositionName': 'x', 'compositionNamespace': 'y'})
    expect(f, 'a composition asked for and not read, with a tenant too: no word', out.get('roleWord'), '')
    ra = chart.get('RESTAction', 'request-raise-context')['spec']
    expect(f, 'the form stays cacheable with the tenant stages too: only GETs and access stages', [s['name'] for s in ra['api'] if 'access' not in s and str(s.get('verb', 'GET')).upper() != 'GET'], [])
    return f


def check_the_tenant_role_line_follows_the_installations_word(chart):
    """An installation that calls its customers organizations (tenancy.word) gets the sentence with its own catalog key (`<key>-organization`) and its English beside it; the default word is
    unchanged. The line that goes into the ticket is not part of this (it is the one the service desk was told, in English)."""
    f = []
    org = tbi.Chart(tbi.render(CHART_DIR, ['tenancy.word=organization']))
    for label, c, key_suffix, word in (('default', chart, '', 'tenant'), ('organization', org, '-organization', 'organization')):
        steps = {s['name']: s for s in c.get('RESTAction', 'request-raise-context')['spec']['api']}
        ra = c.get('RESTAction', 'request-raise-context')['spec']
        data = {'configs': configs(('acme-retail', 'zendesk-acme')), 'username': 'u', 'tenantNamespace': 'alex', 'roleCreate': [{'allowed': False}], 'roleList': [{'allowed': False}],
                'tenantKinds': [{'resources': [{'name': 'orders'}]}], 'roleKind': [{'verb': 'create', 'group': 'composition.krateo.io', 'resource': 'orders', 'namespace': 'alex', 'allowed': True}]}
        out = tbi.jq(ra['filter'], data)
        expect(f, f'{label}: the calm line, by its key and its English literal', [(h['textKey'], h['text']) for h in out['roleHelp']],
               [(f'app.service-desk.raise-role-note.tenant-member{key_suffix}', f'Added to the request: your role in this {word}, member.')])
        expect(f, f'{label}: the ticket line says what the service desk was told', [o['value'] for o in out['overrides'] if o['name'] == 'spec.description'][0].count('User role in this tenant: member'), 1)
    return f


def check_against_the_served_crds(chart):
    """What the page writes and reads, against the CRDs the demo cluster serves (zendesk-kog 0.2.2, captured
    verbatim in fixtures/zendesk-crds-served-demo.json). A request body the served schema refuses, a
    status field it does not declare, or a version it does not serve is a finding here, not on the
    cluster."""
    import jsonschema
    f = []
    served = json.load(open(SERVED, encoding='utf-8'))
    zr_crd = served['zendeskrequests.zendesk.ogen.krateo.io']
    zrc_crd = served['zendeskrequestconfigurations.zendesk.ogen.krateo.io']
    expect(f, 'the chart\'s versions are the served ones', (ZAPI, ZCFG), (f'{GROUP}/{zr_crd["version"]}', f'{GROUP}/{zrc_crd["version"]}'))
    spec_schema = zr_crd['openAPIV3Schema']['properties']['spec']
    status_props = set(zr_crd['openAPIV3Schema']['properties']['status']['properties'])
    values = {'subject': 'x' * 300, 'description': 'd', 'kind': 'FeatureRequest', 'priority': 'urgent'}
    bodies = []
    out, ex = raise_ctx(chart, configs(('acme-retail', 'zendesk-acme')))
    bodies.append(('one configuration', frontend_body(widget(chart, 'Form', 'request-new', out, ex, 'form (served one)'), values)))
    out, ex = raise_ctx(chart, configs(('a', 'za'), ('b', 'zb')))
    bodies.append(('several', frontend_body(widget(chart, 'Form', 'request-new', out, ex, 'form (served several)'), dict(values, organisation='b/zb'))))
    ex2 = {'username': 'maria.rossi@acme.example', 'incidentName': INC_NAME, 'incidentNamespace': INC_NS}
    out, _ = resolve(chart, 'request-raise-context', {'configs': configs(('acme-retail', 'zendesk-acme')), 'incident': incident_obj()}, ex2)
    form = widget(chart, 'Form', 'request-new', out, ex2, 'form (served incident)')
    bodies.append(('from an incident, as pre-filled', frontend_body(form, dict(form['initialValues'], priority='normal'))))
    for label, body in bodies:
        errs = [e.message for e in jsonschema.Draft7Validator(spec_schema).iter_errors(body['spec'])]
        expect(f, f'{label}: the served schema admits the spec', errs, [])
        expect(f, f'{label}: no spec field the served schema does not declare', sorted(set(body['spec']) - set(spec_schema['properties'])), [])
        expect(f, f'{label}: the apiVersion served', body['apiVersion'], f'{GROUP}/{zr_crd["version"]}')
    # The form's choices are exactly the served enums.
    schema = json.loads(raise_ctx(chart, configs(('a', 'za')))[0]['stringSchema'])
    for fld in ('kind', 'priority'):
        expect(f, f'{fld}: the form\'s values are the served enum', sorted(schema['properties'][fld]['enum']), sorted(spec_schema['properties'][fld]['enum']))
    expect(f, 'every field the served schema requires, the form requires', sorted(set(spec_schema['required']) - {'configurationRef'} - set(schema['required'])), [])
    expect(f, 'Subject: the served schema sets no maxLength, and neither does the form',
           ('maxLength' in spec_schema['properties']['subject'], 'maxLength' in schema['properties']['subject']), (False, False))
    # Every status field the page reads is one the served schema declares.
    read = ['id', 'status', 'priority', 'created_at', 'updated_at', 'conditions']
    expect(f, 'every status field read is served', sorted(set(read) - status_props), [])
    cond_req = set(zr_crd['openAPIV3Schema']['properties']['status']['properties']['conditions']['items']['required'])
    expect(f, 'a condition always carries the type, status and reason the state is read from', sorted({'type', 'status', 'reason'} - cond_req), [])
    # The configuration fixture is the served shape.
    cfg_errs = [e.message for e in jsonschema.Draft7Validator(zrc_crd['openAPIV3Schema']['properties']['spec']).iter_errors(configs(('a', 'za'))['items'][0]['spec'])]
    expect(f, 'the configuration fixture is the served shape', cfg_errs, [])
    return f


# THE WORDS THE CATALOG NAMES (status, priority, kind) go by catalog key on every surface, so an Italian page does not show "Open", "High", "Bug". A value Zendesk
# sends outside the known ones has no key and is shown as Zendesk says it. The catalog has them from 1.8.218; the page's floor is above that.
def check_keyed_words(chart):
    f = []
    ST = 'app.service-desk.status-%s.label'
    # --- the request page: pill, facts, timeline.
    d, ex, _ = detail(chart, zr('zr-k', conditions=FILED, zid=4821, zstatus='open', priority='high', kind='Bug', updated='2026-11-14T11:40:00Z'), name='zr-k')
    tag = widget(chart, 'Tag', 'request-status', d, ex, 'pill (open)')
    expect(f, 'page: the pill is Open by its key, the literal beside it', (tag['label'], tag['labelKey']), ('Open', ST % 'open'))
    facts = {i['label']: i for i in widget(chart, 'Descriptions', 'request-detail-facts', d, ex, 'facts (keyed)')['items']}
    expect(f, 'page: priority and kind are keyed, the literal stays', [(facts[k]['value'], facts[k].get('valueKey')) for k in ('Priority', 'Kind')],
           [('High', 'app.service-desk.priority-high.label'), ('Bug', 'app.service-desk.kind-bug.label')])
    expect(f, 'page: a fact that is not a catalog word carries no value key', [k for k, i in facts.items() if 'valueKey' in i], ['Priority', 'Kind'])
    last = widget(chart, 'Steps', 'request-timeline', d, ex, 'timeline (open)')['items'][-1]
    expect(f, 'page: the timeline step is the select over the code', (last['titleKey'], last['titleParams']['code'], last['title']), ('app.service-desk.request-timeline.status-known', 'open', 'Open in the service desk'))
    for code, word in [('new', 'New'), ('pending', 'Pending'), ('hold', 'On-hold'), ('solved', 'Solved'), ('closed', 'Closed')]:
        d1, ex1, _ = detail(chart, zr('zr-k', conditions=FILED, zid=4821, zstatus=code), name='zr-k')
        expect(f, f'page: {code} is keyed', (widget(chart, 'Tag', 'request-status', d1, ex1, 'pill')['labelKey'], widget(chart, 'Tag', 'request-status', d1, ex1, 'pill')['label']), (ST % code, word))
    for state, key in [('filing', 'filing'), ('refused', 'refused'), ('held', 'held')]:
        for label, conds, zid, st, pill, colour, alert in STATES:
            if label == state:
                o = zr('zr-k', conditions=conds, zid=zid, zstatus=st)
                d1, ex1, _ = detail(chart, o, name='zr-k')
                expect(f, f'page: the portal\'s own state {state} is keyed', widget(chart, 'Tag', 'request-status', d1, ex1, 'pill')['labelKey'], ST % key)
    # --- a value Zendesk sends that the catalog does not word: shown as Zendesk says it, with no key (the control).
    o = zr('zr-u', conditions=FILED, zid=4821, zstatus='awaiting-vendor', kind='Idea', updated='2026-11-14T11:40:00Z')
    o['status']['priority'] = 'critical'
    d, ex, _ = detail(chart, o, name='zr-u')
    tag = widget(chart, 'Tag', 'request-status', d, ex, 'pill (unknown)')
    expect(f, 'control, page: an unknown Zendesk status stays as Zendesk says it, with no key', (tag['label'], tag.get('labelKey') or ''), ('awaiting-vendor', ''))
    facts = {i['label']: i for i in widget(chart, 'Descriptions', 'request-detail-facts', d, ex, 'facts (unknown)')['items']}
    expect(f, 'control, page: an unknown priority and kind stay as they came, with no key', [(facts[k]['value'], 'valueKey' in facts[k]) for k in ('Priority', 'Kind')], [('critical', False), ('Idea', False)])
    last = widget(chart, 'Steps', 'request-timeline', d, ex, 'timeline (unknown)')['items'][-1]
    expect(f, 'control, page: the timeline of an unknown status takes the generic key with Zendesk\'s word', (last['titleKey'], last['titleParams']['status']), ('app.service-desk.request-timeline.status', 'awaiting-vendor'))
    # --- the queue: table cells, chips, cards, waiting, priorities, legend.
    items = mixed() + [zr('zr-odd', conditions=FILED, zid=49000, zstatus='awaiting-vendor', priority='low', kind='Idea', updated='2026-11-13T09:55:00Z')]
    items[1]['spec']['priority'] = 'urgent'
    out, ex = queue(chart, items, state='all')
    rows = widget(chart, 'Table', 'service-desk-requests', out, ex, 'queue table (keys)')['dataSource']
    def cell(row, k):
        return next(c for c in row if c['valueKey'] == k)
    byname = {cell(r, 'name')['stringValue']: r for r in rows}
    expect(f, 'queue table: status, priority and kind of a known request are keyed', [cell(byname['zr-open'], k).get('stringValueKey') for k in ('status', 'priority', 'kind')],
           [ST % 'open', 'app.service-desk.priority-normal.label', 'app.service-desk.kind-bug.label'])
    expect(f, 'control, queue table: the odd values carry no key and read as they came', [(cell(byname['zr-odd'], k)['stringValue'], 'stringValueKey' in cell(byname['zr-odd'], k)) for k in ('status', 'kind')],
           [('awaiting-vendor', False), ('Idea', False)])
    expect(f, 'queue table: the priority a request asked for is keyed too', cell(byname['zr-new'], 'priority').get('stringValueKey'), 'app.service-desk.priority-urgent.label')
    chips = chips_of(chart, out, ex)
    expect(f, 'chips: every chip has its key', [(c['label'], c['labelKey']) for c in chips],
           [(l, 'app.service-desk.chip-%s.label' % k) for k, l in [('active', 'Active'), ('new', 'New'), ('open', 'Open'), ('pending', 'Pending'), ('hold', 'On-hold'), ('attention', 'Need attention'), ('solved', 'Solved'), ('closed', 'Closed'), ('all', 'All'), ('mine', 'Mine')]])
    cards = widget(chart, 'Listy', 'service-desk-cards', out, ex, 'cards')
    tpl = cards['itemTemplate']
    expect(f, 'cards: the template reads the status and the line by key fields', (tpl['secondaryTextKeyField'], tpl['subPrimaryTextKeyField'], tpl['subPrimaryTextParamsField']), ('labelKey', 'lineKey', 'lineParams'))
    card = {c['name']: c for c in cards['dataSource']}
    o1 = card['zr-open']
    expect(f, 'cards: a request\'s line is the one catalog message with its values', (o1['labelKey'], o1['lineKey'], o1['lineParams']['kind'], o1['lineParams']['priority'], o1['lineParams']['hasNumber'], o1['lineParams']['number'], o1['lineParams']['hasBy']),
           (ST % 'open', 'app.service-desk.cards.line-number-first', 'Bug', 'normal', 'yes', '48213', 'yes'))
    expect(f, 'cards: a moment is a token the browser writes', o1['lineParams']['when'], '{moment:2026-11-13T09:40:00Z}')
    expect(f, 'cards: a request not in Zendesk yet says so by the same message (hasNumber no)', (card['zr-filing']['lineParams']['hasNumber'], card['zr-filing']['lineParams']['hasWhen']), ('no', 'yes'))
    expect(f, 'control, cards: an unknown status has no key, so the template shows its literal', card['zr-odd']['labelKey'], '')
    expect(f, 'cards: the ticket number leads the line (a narrow card cuts its end), and the literal is still there for a catalog that lacks the key', o1['line'].startswith('#48213 · Bug · Normal priority'), True)
    prio = widget(chart, 'Listy', 'service-desk-by-priority', out, ex, 'priorities')
    expect(f, 'priorities: each by its key', (prio['itemTemplate']['primaryTextKeyField'], [(p['name'], p['nameKey']) for p in prio['dataSource']][:1]), ('nameKey', [('Urgent', 'app.service-desk.priority-urgent.label')]))
    wt = widget(chart, 'Listy', 'service-desk-waiting', out, ex, 'waiting')
    expect(f, 'waiting: the sentence by its key', (wt['itemTemplate']['subPrimaryTextKeyField'], wt['dataSource'][0]['whyKey'], wt['dataSource'][0]['whyParams']['number'], wt['dataSource'][0]['whyParams']['hasWhen']),
           ('whyKey', 'app.service-desk.waiting.why', '48190', 'yes'))
    pie = widget(chart, 'PieChart', 'service-desk-by-status', out, ex, 'legend')
    leg = {l['value']: l['labelKey'] for l in pie['legendLabels']}
    expect(f, 'legend: the known statuses are worded by key, the unknown one is listed as it is', ('Open' in leg and leg['Open'] == ST % 'open', 'awaiting-vendor' in leg, [d_['status'] for d_ in pie['data']].count('awaiting-vendor')), (True, False, 1))
    return f


def unkeyed(node, path='schema'):
    """Every title / description in a schema node, at any depth, that has no titleKey / descriptionKey beside it."""
    bad = []
    if isinstance(node, dict):
        for k in ('title', 'description'):
            if isinstance(node.get(k), str) and not node.get(k + 'Key'):
                bad.append(f'{path}.{k}')
        for k, v in node.items():
            if isinstance(v, (dict, list)):
                bad += unkeyed(v, f'{path}.{k}')
    elif isinstance(node, list):
        for i, v in enumerate(node):
            bad += unkeyed(v, f'{path}[{i}]')
    return bad


def check_texts_by_key(chart):
    """The words a person reads in Italian: the new-request form, the warning above the queue, the trend chart's axis and legend are catalog keys,
    each with its English beside it as the fallback."""
    f = []
    # CONTROL: the walker sees a missing key.
    expect(f, 'CONTROL: an unkeyed title and description are found', unkeyed({'properties': {'a': {'title': 'A', 'description': 'd'}}}), ['schema.properties.a.title', 'schema.properties.a.description'])
    for label, cfg in (('one', configs(('acme-retail', 'zendesk-acme'))), ('several', configs(('tern-logistics', 'zendesk-tern'), ('acme-retail', 'zendesk-acme')))):
        schema = json.loads(raise_ctx(chart, cfg)[0]['stringSchema'])
        # An organisation option's title is the organisation's own name (data, not a word of the portal's).
        expect(f, f'form ({label}): every title and description has its key', [b for b in unkeyed(schema) if '.organisation.oneOf[' not in b or not b.endswith('.title')], [])
        p = schema['properties']
        expect(f, f'form ({label}): the keys are the catalog\'s', [(k, v['titleKey']) for k, v in p.items()],
               ([('organisation', 'app.service-desk.raise-organisation.title')] if label == 'several' else []) + [
                   ('subject', 'app.service-desk.raise-subject.title'), ('description', 'app.service-desk.raise-description.title'),
                   ('kind', 'app.service-desk.raise-kind.title'), ('priority', 'app.service-desk.raise-priority.title')])
        expect(f, f'form ({label}): the options are keyed one by one', ([o['titleKey'] for o in p['priority']['oneOf']], [o['descriptionKey'] for o in p['priority']['oneOf']], [o['titleKey'] for o in p['kind']['oneOf']]),
               (['app.service-desk.raise-priority-%s.title' % x for x in ('low', 'normal', 'high', 'urgent')], ['app.service-desk.raise-priority-%s.description' % x for x in ('low', 'normal', 'high', 'urgent')],
                ['app.service-desk.raise-kind-bug.title', 'app.service-desk.raise-kind-feature.title']))
        if label == 'several':
            expect(f, 'form (several): an organisation option names its configuration by key and parameter',
                   [(o['descriptionKey'], o['descriptionParams']) for o in p['organisation']['oneOf']],
                   [('app.service-desk.raise-organisation.option', {'name': 'zendesk-acme'}), ('app.service-desk.raise-organisation.option', {'name': 'zendesk-tern'})])
    # The warning: one organisation, several, none.
    items = mixed() + [zr('zr-other-cfg', ns='tern-logistics', cfg='zendesk-tern-eu', conditions=UNREACHABLE)]
    out, ex = queue(chart, items, state='all')
    alert = widget(chart, 'Alert', 'service-desk-unreachable', out, ex, 'unreachable alert (keyed)')
    expect(f, 'warning, two organisations: the title key with the names split for the catalog, the plural sentence, the English beside them',
           (alert['titleKey'], alert['titleParams'], alert['descriptionKey'], alert['title'], alert['description'].startswith('A service desk token')),
           ('app.service-desk.unreachable.title', {'count': 2, 'first': 'tern-logistics (zendesk-tern)', 'last': 'tern-logistics (zendesk-tern-eu)'}, 'app.service-desk.unreachable.many', 'Can’t reach the service desk', True))
    out1, ex1 = queue(chart, [zr('zr-a', conditions=UNREACHABLE, zid=48190, zstatus='pending')], state='all')
    alert1 = widget(chart, 'Alert', 'service-desk-unreachable', out1, ex1, 'unreachable alert (one)')
    expect(f, 'warning, one organisation: its name is {last}, the singular sentence', (alert1['titleParams'], alert1['descriptionKey']),
           ({'count': 1, 'first': '', 'last': 'acme-retail'}, 'app.service-desk.unreachable.one'))
    out0, ex0 = queue(chart, [zr('zr-a', conditions=FILED, zid=1, zstatus='open')])
    expect(f, 'no organisation down: nothing is drawn', (out0['unreachable']['show'], 'service-desk-unreachable' in ids(widget(chart, 'Flex', 'page-service-desk', out0, ex0, 'root (no warning)')['items'])), (False, False))
    # The trend chart: the y axis and the legend.
    bar = widget(chart, 'BarChart', 'service-desk-trend', out0, ex0, 'trend chart')
    expect(f, 'trend: the axis title is the catalog\'s, the English beside it', (bar['axis']['y']['title'], bar['axis']['y']['titleKey']), ('requests', 'app.service-desk.trend.axis'))
    expect(f, 'trend: the legend words are the tiles\' keys', [(l['value'], l['label'], l['labelKey']) for l in bar['legendLabels']],
           [('Opened', 'Raised', 'app.service-desk.stats-raised.title'), ('Solved', 'Solved or closed', 'app.service-desk.stats-solved-or-closed.title')])
    expect(f, 'one word, one number: the tile and the chart legend call solved-or-closed by the same key, and the Solved chip (status solved only) keeps its own', ([t for t in [('tile', widget(chart, 'Listy', 'service-desk-stats', out0, ex0, 'stats')['dataSource'][4]['titleKey'])]], widget(chart, 'BarChart', 'service-desk-trend', out0, ex0, 'trend')['legendLabels'][1]['labelKey']), ([('tile', 'app.service-desk.stats-solved-or-closed.title')], 'app.service-desk.stats-solved-or-closed.title'))
    expect(f, 'trend: the legend values are the series the data carries', sorted({d['series'] for d in widget(chart, 'BarChart', 'service-desk-trend', out0, ex0, 'trend data')['data']}), ['Opened', 'Solved'])
    for rng_ in ('24h', '7d', '30d'):
        e_ = {'username': 'ana.rossi@example.com', 'range': rng_}
        o_, _ = resolve(chart, 'zendesk-requests', {'requests': {'items': []}}, e_)
        card = widget(chart, 'Card', 'service-desk-trend-card', o_, e_, f'trend card ({rng_})')
        expect(f, f'trend card, {rng_}: the range under the title is the tiles\' sentence by key, the English beside it', (card['extraKey'], card['extraParams'], card['extra']),
               ('app.service-desk.stats-opened.caption', {'range': rng_}, 'in the last 7 days'))
    return f


CHECKS = [check_state_mapping, check_chips, check_dashboard, check_full_list_shows_all, check_solved_in_range, check_tiles_match_bars, check_search, check_unreachable_warning, check_failures_are_not_an_empty_queue,
          check_empty_queue, check_empty_keys, check_raise_context, check_form_submit, check_create_ref_is_in_the_target_namespace, check_raised_from_an_incident, check_raised_from_a_composition, check_raised_from_a_composition_with_the_blueprints_queue, check_the_role_word_in_a_request, check_the_role_word_in_a_tenant, check_the_tenant_role_line_follows_the_installations_word, check_raised_for_a_topic, check_request_page, check_keyed_words, check_texts_by_key,
          check_request_read_is_gated_and_as_the_caller, check_against_the_served_crds, check_ticket_desk_is_gone]


def main():
    args = sys.argv[1:]
    crds_dir = None
    if '--crds' in args:
        crds_dir = args[args.index('--crds') + 1]
    elif '--floor' in args:
        pinned = _load('pinned', 'lint-pinned-crds.py')
        version, crds_dir = pinned.floor_crds('service-desk-page')
        print(f'validating against frontend-crds {version}, the floor service-desk-page declares')
    chart = tbi.Chart(tbi.render(CHART_DIR))
    global ZAPI, ZCFG
    try:
        ZAPI, ZCFG = chart_zapi(chart), chart_zcfg(chart)
    except (LookupError, KeyError, IndexError):
        pass
    failed = 0
    for check in CHECKS:
        try:
            problems = check(chart)
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError, ValueError) as exc:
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
