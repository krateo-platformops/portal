#!/usr/bin/env python3
"""
test-incident-tickets — the incident page's owner verdict, Agentiko's proposal to raise a Zendesk
request and the "Service desk requests for this incident" card, evaluated end to end.

WHAT IT GUARDS:
  - status.rootCause.owner (incident-provider 0.10.0) is the Summary's "Who fixes it" row: "Krateo",
    "Your organization" or "Not determined". ABSENT — an older CRD — means no row and no proposal.
  - Agentiko's proposal shows when the owner is `customer` or `krateo`, the incident is Open or
    Verifying, the request list came back holding no ZendeskRequest for this incident, and it is not
    dismissed (`krateo.io/ticket-proposal: dismissed`, a name kept so past dismissals hold); each
    condition, flipped, hides it. A list that did not come back is never "no request".
  - "Review and raise" and "Raise a service desk request" open service-desk-page's raise form with the
    incident in the query string; FOLLOWED INTO THAT FORM, it reads the incident as the caller,
    pre-fills from it, files the ZendeskRequest through the organisation's configuration with the
    label `krateo.io/incident-uid`, and that request reads back on this page's card. Dismiss
    merge-patches the annotation onto this Incident, the target Close writes to.
  - the card lists the ZendeskRequests carrying `krateo.io/incident-uid: <uid>` across the namespaces
    the caller may list (a userAccessFilter), most recently updated first, with Status, Zendesk #,
    Subject and Updated, opening the service desk's page for each; says "No service desk request yet.";
    says a refused or failed read so, in both errorKey shapes; and does not render on a cluster that
    does not serve the kind (404).
  - THE STATE MAPPING IS ONE DEFINITION: incidents-page's _zendesk.tpl is byte-for-byte
    service-desk-page's, and every row of the documented reason table (test-service-desk.py
    DOCUMENTED_REASONS) comes out of this card exactly as out of the service-desk queue.
  - the page keeps one agent entry point, "Ask Agentiko →": the proposal is not a second one.

HOW. As test-incident-reanalyze: the chart is rendered, incident-detail is resolved over fixtures
shaped like the demo cluster's Incidents by the model in test-platform-review.py — extended so a failed
step's errorKey entry can be a Status object as well as a string — and the widgets are evaluated over
its output. service-desk-page is rendered too, for the raise form the links open.

With --crds DIR or --floor, every widget resolved here is validated against its CRD.
Usage: test-incident-tickets.py [--crds DIR | --floor]. INCIDENTS_CHART / SERVICE_DESK_CHART=<dir>
render other copies (the control run against main). Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--floor',), valued=('--crds',))
import copy
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def _load(mod, file):
    spec = importlib.util.spec_from_file_location(mod, os.path.join(HERE, file))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


tpr = _load('tpr', 'test-platform-review.py')
tsd = _load('tsd', 'test-service-desk.py')
tbi = tpr.tbi
expect, ref_template, expr = tpr.expect, tpr.ref_template, tpr.expr

INCIDENTS_DIR = os.environ.get('INCIDENTS_CHART') or os.path.join(REPO, 'helm', 'incidents-page')
DESK_DIR = os.environ.get('SERVICE_DESK_CHART') or os.path.join(REPO, 'helm', 'service-desk-page')
NS = 'krateo-system'
ORG_NS = 'acme-retail'
NAME = 'krateo-composition-reconcile-error-20261002-194519'
UID = 'b20776b4-8c3c-4940-b981-7597e916f219'
EX = {'name': NAME, 'namespace': NS}
ZR_PATH = '/apis/zendesk.ogen.krateo.io/v2/zendeskrequests'  # re-read from the charts in main()


class Err:
    """A failed call: `value` is what snowplow appends under the step's errorKey."""
    def __init__(self, value):
        self.value = value


def status(code, reason, message):
    return {'kind': 'Status', 'apiVersion': 'v1', 'metadata': {}, 'status': 'Failure',
            'message': message, 'reason': reason, 'code': code}


DENIED = status(403, 'Forbidden', 'zendeskrequests.zendesk.ogen.krateo.io is forbidden: User "erin" cannot list resource '
                                  '"zendeskrequests" in API group "zendesk.ogen.krateo.io" at the cluster scope')
NO_CRD = status(404, 'NotFound', 'the server could not find the requested resource')


def resolve_one(chart, name, responses, extras=EX):
    """tpr.resolve's model of snowplow, plus Err() for a Status-object errorKey entry."""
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
        for item in items:
            if 'access' in step:
                # An `access` stage is an access review as the caller (no path to dial). The fixtures model a caller who may do
                # everything unless a test says otherwise: responses[name] = {'allowed': False} (or an Err) is a viewer.
                data[sname] = responses.get(sname, {'allowed': True})
                if isinstance(data[sname], Err):
                    data.setdefault(key, []).append(data.pop(sname).value)
                continue
            path = tbi.jq(expr(step['path']), item) if expr(step['path']) else step['path']
            dialled.append((sname, path))
            if sname not in responses:
                continue
            raw = responses[sname]
            if isinstance(raw, Err):
                assert step.get('continueOnError'), f'{sname} fails without continueOnError'
                data.setdefault(key, []).append(raw.value)
                continue
            # snowplow runs a step's own filter over its answer; only the raise page's is run here (the other fixtures are written filtered).
            data[sname] = tbi.jq(step['filter'], {sname: raw}) if sname == 'raisePage' else raw
    return tbi.jq(ra['spec']['filter'], data), dialled


def resolve(chart, responses, extras=EX):
    """The page's two RESTActions over the same responses, merged as the widgets see them: incident-detail
    (cacheable: no userAccessFilter, so the page updates live) and incident-tickets (the Zendesk
    requests, read under a userAccessFilter, and the proposal). Each widget reads one of the two; the
    merge lets one `out` serve both, and `sections` holds both sets of flags. A chart without
    incident-tickets (a BASE_REF from before the split) resolves incident-detail alone."""
    out, dialled = resolve_one(chart, 'incident-detail', responses, extras)
    try:
        chart.get('RESTAction', 'incident-tickets')
    except LookupError:
        return out, dialled
    tickets, more = resolve_one(chart, 'incident-tickets', responses, extras)
    sections = dict(out.get('sections') or {}, **(tickets.get('sections') or {}))
    merged = dict(out, **tickets)
    merged['sections'] = sections
    return merged, dialled + more


def incident(state='Open', owner=None, evidence=None, annotations=None, missing=None, statement=True):
    """Shaped like the demo cluster's krateo-composition-reconcile-error-20261002-194519, plus the owner
    fields incident-provider 0.10.0 adds (docs/api.md, examples/incident)."""
    rc = {'category': 'config', 'confidence': '0.6'}
    if statement:
        rc['statement'] = ('Alert krateo-composition-reconcile-error omits incident-controller from its ServiceName '
                           'NOT IN filter, so its own conflict logs count as composition failures.')
    if owner is not None:
        rc['owner'] = owner
    if evidence is not None:
        rc['ownerEvidence'] = evidence
    meta = {'name': NAME, 'namespace': NS, 'uid': UID, 'creationTimestamp': '2026-10-02T19:45:19Z',
            'labels': {'observability.krateo.io/alert': 'krateo-composition-reconcile-error'}}
    if annotations:
        meta['annotations'] = annotations
    return {'apiVersion': 'observability.krateo.io/v1alpha1', 'kind': 'Incident', 'metadata': meta,
            'spec': {'alertRef': {'name': 'krateo-composition-reconcile-error', 'namespace': NS}, 'trigger': 'alert',
                     'triggeredAt': '2026-10-02T19:45:19Z'},
            'status': {'state': state, 'rootCause': rc, 'completedAt': '2026-10-02T19:55:00Z',
                       'missingContext': missing if missing is not None else
                       ['Some reads failed; log queries returned no data']}}


EVIDENCE = [{'kind': 'component', 'ref': 'apps/Deployment/krateo-system/core-provider',
             'note': 'The CRD generator is the only writer of the rejected field.'},
            {'kind': 'log', 'ref': '/Pod/krateo-system/core-provider-6c9d'}]


def zrequest(name, updated, uid=UID, ns=ORG_NS, zid=None, zstatus=None, conditions=None):
    """A ZendeskRequest raised from this incident (tsd.zr, labelled with the incident's uid)."""
    obj = tsd.zr(name, ns=ns, conditions=tsd.FILED if conditions is None else conditions, zid=zid, zstatus=zstatus,
                 updated=updated, created=updated)
    obj['metadata'].setdefault('labels', {})['krateo.io/incident-uid'] = uid
    return obj


def listing(*items):
    return {'kind': 'ZendeskRequestList', 'apiVersion': tsd.ZAPI, 'items': list(items)}


EMPTY = listing()

WIDGETS = (('Flex', 'page-incident-detail'), ('Card', 'incident-why-card'), ('Descriptions', 'incident-summary-desc'),
           ('Flex', 'incident-ticket-proposal'), ('Markdown', 'incident-ticket-proposal-text'),
           ('Button', 'incident-ticket-proposal-raise'), ('Button', 'incident-ticket-proposal-dismiss'),
           ('Card', 'incident-tickets-card'), ('Listy', 'incident-tickets-list'), ('Button', 'incident-raise-ticket'), ('Button', 'incident-ticket-proposal-restore'),
           ('Flex', 'incident-detail-actions'),
           ('Flex', 'incident-tickets-slot'))

SLOTS = ('incident-tickets-slot',)


def page(chart, inc, tickets=EMPTY, label='', access=None):
    responses = {'incident': inc, 'incidents': {'items': [inc] if isinstance(inc, dict) else []},
                 'incidentApplies': Err('the server could not find the requested resource'),
                 'alert': Err(f'alerts.observability.krateo.io "krateo-composition-reconcile-error" not found'),
                 'zendeskRequests': tickets}
    responses.update(access or {})
    out, dialled = resolve(chart, responses)
    w = {n: tbi.resolved_widget(chart, k, n, out, EX, f'{label}: {k} {n}')['spec'].get('widgetData', {}) for k, n in WIDGETS}
    return out, dialled, w


def ids(items):
    return [i['resourceRefId'] for i in items]


def root_ids(w):
    """The page's sections as a reader sees them: page-incident-detail's items with each slot replaced
    by what it renders (an empty slot renders nothing, frontend Flex with no items and no role)."""
    out = []
    for rid in ids(w['page-incident-detail']['items']):
        out.extend(ids(w[rid]['items']) if rid in SLOTS else [rid])
    return out


NEW_IDS = {'incident-ticket-proposal', 'incident-tickets-card'}
OWNER_LABEL = 'Who fixes it'


def owner_row(w):
    """The Summary's "Who fixes it" value, or None when the row is absent."""
    rows = [i['value'] for i in w['incident-summary-desc']['items'] if i['label'] == OWNER_LABEL]
    return rows[0] if rows else None


def base_chart():
    """incidents-page at BASE_REF (e.g. origin/main before this feature), read with `git archive` so
    the working tree is never touched, or None when BASE_REF is not set. A one-off comparison for a
    reviewer, not a standing gate: every later change to the page would differ from a pinned base."""
    ref = os.environ.get('BASE_REF')
    if not ref:
        return None
    tmp = tempfile.mkdtemp(prefix='incidents-page-base-')
    try:
        archive = subprocess.run(['git', '-C', REPO, 'archive', ref, 'helm/incidents-page'], capture_output=True, check=True)
        subprocess.run(['tar', '-x', '-C', tmp], input=archive.stdout, check=True)
        return tbi.Chart(tbi.render(os.path.join(tmp, 'helm', 'incidents-page')))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_owner_absent_is_todays_page(chart, base):
    f = []
    # The demo cluster today: incident-provider 0.9.0 (no owner), and ZendeskRequest not served (a 404).
    out, _, w = page(chart, incident(), Err(NO_CRD), 'absent')
    root = root_ids(w)
    expect(f, 'no owner, no desk: nothing new on the page', sorted(NEW_IDS & set(root)), [])
    expect(f, 'no owner: the why card holds the one tab\'s content, no tab bar', ids(w['incident-why-card']['items']), ['incident-gaps'])
    expect(f, 'no owner: no Summary row, no proposal', (owner_row(w), out['sections']['proposal']), (None, False))
    # With the kind served, the only addition is the requests card, right after "Why did it happen".
    out, _, w = page(chart, incident(), EMPTY, 'absent, desk')
    with_desk = root_ids(w)
    expect(f, 'no owner, the kind served: the same root plus the requests card after Why',
           with_desk, root[:root.index('incident-why-card') + 1] + ['incident-tickets-card'] + root[root.index('incident-why-card') + 1:])
    expect(f, 'no owner: no proposal, even with no request', out['sections']['proposal'], False)
    if base is not None:
        was, _ = resolve(base, {'incident': incident(), 'incidents': {'items': [incident()]},
                                'incidentApplies': Err('the server could not find the requested resource'),
                                'alert': Err('alerts.observability.krateo.io "krateo-composition-reconcile-error" not found')})
        changed = sorted(k for k in was if k != 'sections' and out.get(k) != was[k])
        changed += sorted(f'sections.{k}' for k in was['sections'] if out['sections'].get(k) != was['sections'][k])
        expect(f, f'BASE_REF: every field {os.environ["BASE_REF"]} emits is unchanged', changed, [])
        expect(f, f'BASE_REF: the root is {os.environ["BASE_REF"]}\'s',
               root, ids(tbi.jq(base.expression('Flex', 'page-incident-detail', 'items'), dict(EX, **was))))
        expect(f, f'BASE_REF: the why card is {os.environ["BASE_REF"]}\'s',
               ids(w['incident-why-card']['items']), ids(tbi.jq(base.expression('Card', 'incident-why-card', 'items'), dict(EX, **was))))
    return f


def check_owner_krateo_and_customer(chart):
    f = []
    for owner, line in (('krateo', 'Krateo: the fix belongs in a component Krateo ships'),
                        ('customer', 'Your organization: the fix belongs in your own configuration or services')):
        out, _, w = page(chart, incident(owner=owner, evidence=EVIDENCE), EMPTY, owner)
        expect(f, f'{owner}: the Summary rows', [i['label'] for i in w['incident-summary-desc']['items']], ['Fix', OWNER_LABEL])  # no Why: with no display name the title IS the root cause
        expect(f, f'{owner}: who fixes it', owner_row(w), line)
        expect(f, f'{owner}: the why card holds the one tab\'s content, no tab bar', ids(w['incident-why-card']['items']), ['incident-gaps'])
        expect(f, f'{owner}: no category, confidence or evidence notes on the page',
               [x for x in ('0.6', 'The CRD generator is the only writer') if x in str(w)], [])
    # A value outside the enum (a newer writer, a typo) is not an owner.
    out, _, w = page(chart, incident(owner='vendor', evidence=EVIDENCE), EMPTY, 'vendor')
    expect(f, 'out of enum: nothing', (owner_row(w), out['sections']['proposal']), (None, False))
    # The owner shows even when the analysis left nothing else structured.
    out, _, w = page(chart, incident(owner='krateo', evidence=EVIDENCE, statement=False, missing=[]), EMPTY, 'no statement')
    expect(f, 'no statement: the Summary still renders for the owner', 'incident-summary-card' in root_ids(w), True)
    expect(f, 'no statement, analysis done: Why says so', w['incident-summary-desc']['items'][0],
           {'label': 'Why', 'labelKey': 'app.incidents.summary.why', 'value': 'Not determined.', 'valueKey': 'app.incidents.summary.why-none'})
    return f


def check_owner_unknown(chart):
    f = []
    out, _, w = page(chart, incident(owner='unknown', missing=['gateway access logs for 11:14 to 11:20 UTC']), EMPTY, 'unknown')
    expect(f, 'unknown: Not determined', owner_row(w), 'Not determined')
    expect(f, 'unknown: the why card holds the one tab\'s content, no tab bar', ids(w['incident-why-card']['items']), ['incident-gaps'])
    expect(f, 'unknown: never a proposal', out['sections']['proposal'], False)
    expect(f, 'unknown: the manual raise stays', ('incident-tickets-card' in root_ids(w)), True)
    return f


def check_proposal_conditions(chart):
    f = []
    base = dict(owner='customer', evidence=EVIDENCE)
    out, _, w = page(chart, incident(**base), EMPTY, 'proposal')
    root = root_ids(w)
    # INC-2: one service desk entry. The proposal is a row at the top of the requests card, not a callout
    # above the analysis, and the page's root holds no second Zendesk widget.
    expect(f, 'shown: not at the page root', 'incident-ticket-proposal' in root, False)
    expect(f, 'shown: the first thing in the requests card', ids(w['incident-tickets-card']['items']), ['incident-ticket-proposal'])
    expect(f, 'shown: the sentence and the two answers', ids(w['incident-ticket-proposal']['items']),
           ['incident-ticket-proposal-text', 'incident-ticket-proposal-actions'])
    expect(f, 'shown: the sentence is the customer entry', (w['incident-ticket-proposal-text']['markdownKey'], 'Request #' in w['incident-ticket-proposal-text']['markdown']),
           ('app.incidents.tickets.proposal-customer', False))
    expect(f, 'shown: the card header draws no second raise (one entry to the form)', w['incident-tickets-card'].get('extraRefId'), '')
    _, _, w2 = page(chart, incident(annotations={'krateo.io/ticket-proposal': 'dismissed'}, **base), EMPTY, 'dismissed-raise')
    expect(f, 'no proposal: the card header offers the raise', w2['incident-tickets-card'].get('extraRefId'), 'incident-raise-ticket')
    out, _, w = page(chart, incident(state='Verifying', **base), EMPTY, 'verifying')
    expect(f, 'Verifying: shown', out['sections']['proposal'], True)
    # Krateo-owned: the same request, for now — the send to Krateo waits for the relay.
    out, _, w = page(chart, incident(owner='krateo', evidence=EVIDENCE), EMPTY, 'krateo')
    expect(f, 'krateo: shown, to the organisation\'s service desk', (out['sections']['proposal'], w['incident-ticket-proposal-text']['markdownKey']),
           (True, 'app.incidents.tickets.proposal-krateo'))
    expect(f, 'krateo: nothing about sending to Krateo', 'Krateo support' in str(w['incident-ticket-proposal']), False)
    flips = (
        ('owner unknown', incident(owner='unknown'), EMPTY),
        ('owner absent', incident(), EMPTY),
        ('Analyzing', incident(state='Analyzing', **base), EMPTY),
        ('Resolved', incident(state='Resolved', **base), EMPTY),
        ('Closed', incident(state='Closed', **base), EMPTY),
        ('a request exists', incident(**base), listing(zrequest('zr-maria-rossi-1', '2026-10-02T20:00:00Z'))),
        ('a request exists, still filing', incident(**base), listing(zrequest('zr-maria-rossi-1', '2026-10-02T20:00:00Z', conditions=[]))),
        ('dismissed', incident(annotations={'krateo.io/ticket-proposal': 'dismissed'}, **base), EMPTY),
        ('requests denied [Status]', incident(**base), Err(DENIED)),
        ('requests denied [string]', incident(**base), Err(DENIED['message'])),
        ('requests failed', incident(**base), Err('dial tcp 10.0.0.1:443: i/o timeout')),
        ('kind not served', incident(**base), Err(NO_CRD)),
    )
    for label, inc, tickets in flips:
        out, _, w = page(chart, inc, tickets, label)
        expect(f, f'{label}: no proposal', (out['sections']['proposal'], 'incident-ticket-proposal' in ids(w['incident-tickets-card']['items'])),
               (False, False))
    # Undo of Dismiss: only a dismissed suggestion that would otherwise be made offers it, and it removes the annotation.
    out, _, w = page(chart, incident(annotations={'krateo.io/ticket-proposal': 'dismissed'}, **base), EMPTY, 'restore')
    expect(f, 'dismissed: the card offers to show the suggestion again', (out['sections']['proposalDismissed'], ids(w['incident-tickets-card']['items'])),
           (True, ['incident-ticket-proposal-restore']))
    expect(f, 'the undo patches the annotation away', out['restorePatch'], {'metadata': {'annotations': {'krateo.io/ticket-proposal': None}}})
    out, _, w = page(chart, incident(**base), EMPTY, 'not-dismissed')
    expect(f, 'not dismissed: no undo', (out['sections']['proposalDismissed'], 'incident-ticket-proposal-restore' in ids(w['incident-tickets-card']['items'])), (False, False))
    out, _, _ = page(chart, incident(state='Resolved', annotations={'krateo.io/ticket-proposal': 'dismissed'}, **base), EMPTY, 'resolved-dismissed')
    expect(f, 'dismissed on a Resolved incident: nothing to bring back', out['sections']['proposalDismissed'], False)
    # Another annotation value is not a dismissal.
    out, _, _ = page(chart, incident(annotations={'krateo.io/ticket-proposal': 'later'}, **base), EMPTY, 'other value')
    expect(f, 'an annotation that is not "dismissed": still shown', out['sections']['proposal'], True)
    return f


def check_proposal_actions(chart, desk_chart):
    f = []
    out, _, w = page(chart, incident(owner='customer', evidence=EVIDENCE), EMPTY, 'actions')
    flex = chart.get('Flex', 'incident-ticket-proposal-actions')['spec']['widgetData']
    expect(f, 'Review and raise, then Dismiss', ids(flex['items']), ['incident-ticket-proposal-raise', 'incident-ticket-proposal-dismiss'])
    raise_ = w['incident-ticket-proposal-raise']
    expect(f, 'Review and raise is the row\'s primary', (raise_['label'], raise_['type']), ('Review and raise', 'primary'))
    href = raise_['actions']['navigate'][0]['path']
    path, _, query = href.partition('?')
    params = urllib.parse.parse_qs(query)
    expect(f, 'opens the service desk\'s raise form', path, '/service-desk/new')
    expect(f, 'with this incident', params, {'incidentName': [NAME], 'incidentNamespace': [NS]})
    expect(f, 'never a ?ask= (not an Agentiko entry point)', 'ask=' in href, False)
    expect(f, 'Raise a ticket opens the same form', w['incident-raise-ticket']['actions']['navigate'][0]['path'], href)
    expect(f, 'Raise a service desk request opens the same form', (w['incident-raise-ticket']['label'], w['incident-raise-ticket']['actions']['navigate'][0]['path']),
           ('Raise a service desk request', href))
    # THE ROUND TRIP: follow the link into service-desk-page's form, raise the request it builds, and
    # read it back through this page's own card. The label the form writes must be the one this page
    # selects on, or a raised request never shows here and the proposal never goes away.
    roots = [d for d in desk_chart.docs if d.get('kind') == 'Flex'
             and ((d.get('metadata') or {}).get('annotations') or {}).get('krateo.io/nav-path') == path]
    expect(f, 'the link lands on a route service-desk-page serves', len(roots), 1)
    form_doc = desk_chart.get('Form', 'request-new')
    expect(f, 'its form keys its cell on the link\'s parameters (and the composition link\'s five, the tenant link\'s one and the topic: test-service-desk.py)', sorted(form_doc['spec'].get('keyExtras') or []),
           sorted(list(params) + ['compositionName', 'compositionNamespace', 'compositionApiVersion', 'compositionKind', 'compositionCluster', 'tenantNamespace', 'topic']))
    raise_ex = dict({k: v[0] for k, v in params.items()}, username='maria.rossi@acme.example')
    inc = incident(owner='customer', evidence=EVIDENCE)
    ctx, dialled = tsd.resolve(desk_chart, 'request-raise-context',
                               {'configs': tsd.configs((ORG_NS, 'zendesk-acme')), 'incident': inc}, raise_ex)
    expect(f, 'the form reads exactly this incident', [d for d in dialled if '/incidents/' in d],
           [f'/apis/observability.krateo.io/v1alpha1/namespaces/{NS}/incidents/{NAME}'])
    form_w = tbi.resolved_widget(desk_chart, 'Form', 'request-new', ctx, raise_ex, 'round trip: Form request-new')['spec']['widgetData']
    body = tsd.frontend_body(form_w, dict(form_w['initialValues'], priority='high'))
    expect(f, 'the request carries this incident\'s uid', body['metadata']['labels'].get('krateo.io/incident-uid'), UID)
    expect(f, 'pre-filled from it', (body['spec']['kind'], body['spec']['description'].startswith(f'Incident: {NS}/{NAME}. ')), ('Bug', True))
    expect(f, 'into the organisation\'s namespace, which this page lists across', body['metadata']['namespace'], ORG_NS)
    body['metadata']['creationTimestamp'] = '2026-10-02T20:00:00Z'
    body['status'] = {}
    out, _, w = page(chart, inc, listing(body), 'round trip')
    expect(f, 'read back: listed here, filing', [(r['name'], r['label']) for r in w['incident-tickets-list']['dataSource']],
           [(body['metadata']['name'], 'Filing…')])
    expect(f, 'read back: the proposal is gone', out['sections']['proposal'], False)
    dismiss = w['incident-ticket-proposal-dismiss']
    act = dismiss['actions']['rest'][0]
    expect(f, 'Dismiss is amber, not destructive', (dismiss['label'], dismiss.get('intent'), dismiss.get('danger')), ('Dismiss', 'dismiss', None))
    expect(f, 'Dismiss merge-patches one annotation', (act['headers'], act['payload']),
           (['Content-Type: application/merge-patch+json'], {'metadata': {'annotations': {'krateo.io/ticket-proposal': 'dismissed'}}}))
    ref = ref_template(chart, 'Button', 'incident-ticket-proposal-dismiss', 'dismiss-proposal', out)
    close = ref_template(chart, 'Button', 'incident-detail-close', 'close-incident', out)
    expect(f, 'Dismiss writes where Close writes', ref, dict(close, id='dismiss-proposal'))
    # Dismissed, read back: the proposal goes.
    out, _, _ = page(chart, incident(owner='customer', evidence=EVIDENCE, annotations=act['payload']['metadata']['annotations']), EMPTY, 'after dismiss')
    expect(f, 'the patch, applied, hides it', out['sections']['proposal'], False)
    # ONE agent entry point on the page: the header's "Ask Agentiko →".
    asks = [n for k, n in WIDGETS if k == 'Button' and str(w[n].get('label', '')).lower().startswith('ask ')]
    expect(f, 'the only Ask button is the header\'s', asks, [])
    diag = chart.get('Button', 'incident-detail-diagnose')['spec']['widgetData']
    expect(f, 'the header keeps "Ask Agentiko →"', (diag['label'], diag['intent']), ('Ask Agentiko →', 'agentiko'))
    return f


def check_tickets_card(chart):
    f = []
    out, dialled, w = page(chart, incident(), listing(
        zrequest('zr-maria-rossi-1', '2026-10-02T20:00:00Z', zid=48213, zstatus='open'),
        zrequest('zr-luca-bianchi-2', '2026-10-03T08:30:00Z', ns='tern-logistics', conditions=[]),
        # The list holds every request the caller may see; one for another incident is not shown.
        zrequest('zr-other', '2026-10-04T00:00:00Z', uid='another-uid', zid=1, zstatus='new')), 'requests')
    expect(f, 'lists ZendeskRequests across namespaces', [d for d in dialled if d[0] == 'zendeskRequests'], [('zendeskRequests', ZR_PATH)])
    step = [st for st in chart.get('RESTAction', 'incident-tickets')['spec']['api'] if st['name'] == 'zendeskRequests'][0]
    # THE PAGE STAYS LIVE: snowplow never caches a RESTAction with a userAccessFilter stage (snowplow#561),
    # so one in incident-detail would take the refresh key off every widget on the page (decided 2026-11-21:
    # a re-analysis showed "no sign of life" until a reload). The Zendesk read keeps its caller-access rule
    # in incident-tickets; incident-detail must hold none.
    expect(f, 'incident-detail has no userAccessFilter stage (the page stays cacheable, so it live-refreshes)',
           [st['name'] for st in chart.get('RESTAction', 'incident-detail')['spec']['api'] if st.get('userAccessFilter')], [])
    expect(f, 'refiltered as the caller', step.get('userAccessFilter'),
           {'verb': 'list', 'group': tsd.ZAPI.split('/')[0], 'resource': 'zendeskrequests', 'namespaceFrom': '.metadata.namespace'})
    rows = w['incident-tickets-list']['dataSource']
    expect(f, 'most recently updated first, this incident\'s only', [r['name'] for r in rows], ['zr-luca-bianchi-2', 'zr-maria-rossi-1'])
    expect(f, 'a filed row', rows[1], {'name': 'zr-maria-rossi-1', 'namespace': ORG_NS, 'subject': 'Subject of zr-maria-rossi-1',
                                       'label': 'Open', 'color': 'slate', 'labelKey': 'app.service-desk.status-open.label', 'zendesk': '#48213', 'zendeskKey': '', 'updatedAt': '2026-10-02T20:00:00Z',
                                       'link': f'/service-desk/{ORG_NS}/zr-maria-rossi-1'})
    expect(f, 'a row still filing', (rows[0]['label'], rows[0]['color'], rows[0]['zendesk'], rows[0]['zendeskKey'], rows[0]['namespace']),
           ('Filing…', 'orange', 'No request number yet', 'app.incidents.requests.no-zendesk-number', 'tern-logistics'))
    tmpl = w['incident-tickets-list']['itemTemplate']
    expect(f, 'Status, Zendesk #, Subject, Updated', (tmpl['primaryText'], tmpl['subPrimaryText'], tmpl['secondaryText'], tmpl['subSecondaryText']),
           ('{subject}', '{zendesk}', '{label}', '{updatedAt}'))
    expect(f, 'the Zendesk # is a catalog message when there is none, the time is the browser\'s moment', (tmpl['subPrimaryTextKeyField'], tmpl['formats']), ('zendeskKey', {'subSecondaryText': 'moment'}))
    expect(f, 'the status pill is the service desk\'s catalog message, so an Italian page reads Aperta', (tmpl['secondaryTextKeyField'], [(r['label'], r['labelKey']) for r in rows]),
           ('labelKey', [('Filing…', 'app.service-desk.status-filing.label'), ('Open', 'app.service-desk.status-open.label')]))
    expect(f, 'a row opens the service desk\'s page for it', tmpl['navigateTo'], '{link}')
    expect(f, 'the colour is the one _zendesk.tpl chose', (tmpl['color']['value'], all(k == v for k, v in tmpl['color']['map'].items())), ('{color}', True))
    card = w['incident-tickets-card']
    expect(f, 'title', (card['title'], card['titleKey']), ('Service desk requests', 'app.incidents.tickets.requests-title'))
    expect(f, 'rows: the list, no line', (ids(card['items']), card['headerLeft']), (['incident-tickets-list'], ''))
    expect(f, 'Raise a service desk request in the header', (card['extraRefId'], w['incident-raise-ticket']['label'], w['incident-raise-ticket']['type']),
           ('incident-raise-ticket', 'Raise a service desk request', 'default'))
    out, _, w = page(chart, incident(), EMPTY, 'none')
    expect(f, 'empty: No service desk request yet', (ids(w['incident-tickets-card']['items']), w['incident-tickets-card']['headerLeft']),
           ([], 'No service desk request yet.'))
    expect(f, 'empty: the note is a catalog message', w['incident-tickets-card']['headerLeftKey'], 'app.incidents.requests.none')
    for label, err in (('[Status 403]', Err(DENIED)), ('[string 403]', Err(DENIED['message'])),
                       ('[Status 403, no word]', Err(status(403, 'Forbidden', 'access refused by policy')))):
        out, _, w = page(chart, incident(), err, label)
        expect(f, f'{label}: the refused line', (out['ticketsState'], w['incident-tickets-card']['headerLeft']),
               ('denied', 'Your access to service desk requests could not be confirmed.'))
        expect(f, f'{label}: the refused line is a catalog message', w['incident-tickets-card']['headerLeftKey'], 'app.incidents.requests.access-unconfirmed')
        expect(f, f'{label}: still offers the raise', ('incident-tickets-card' in root_ids(w)), True)
    for label, err in (('[Status 404]', Err(NO_CRD)), ('[string 404]', Err(NO_CRD['message']))):
        out, _, w = page(chart, incident(), err, label)
        expect(f, f'{label}: kind not served, no card', (out['ticketsState'], 'incident-tickets-card' in root_ids(w)),
               ('absent', False))
    out, _, w = page(chart, incident(), Err('dial tcp 10.0.0.1:443: i/o timeout'), 'timeout')
    expect(f, 'another failure: says so, never "No service desk request yet"', w['incident-tickets-card']['headerLeft'],
           'The service desk requests raised for this incident could not be read (the read timed out).')
    expect(f, 'the failure line is a catalog message with its cause', (w['incident-tickets-card']['headerLeftKey'], w['incident-tickets-card']['headerLeftParams']),
           ('app.incidents.requests.read-failed', {'reason': 'timeout'}))
    for label, err, reason, words in (('unreachable', Err(status(500, 'InternalError', 'Get "http://svc.internal:8080/x": dial tcp 10.0.0.1:8080: connect: connection refused')), 'unreachable', 'the source could not be reached'),
                                      ('unknown', Err('boom'), 'other', 'an unexpected error')):
        out, _, w = page(chart, incident(), err, label)
        expect(f, f'failed, {label}: the reason is a closed word, the English reads it, no address on the page',
               (w['incident-tickets-card']['headerLeftParams'], w['incident-tickets-card']['headerLeft'].endswith(f'({words}).'), '10.0.0.1' in json.dumps(w['incident-tickets-card'])),
               ({'reason': reason}, True, False))
    # Two entries accumulate; both are read, in order, and a Status object is read by its message.
    resp = {'incident': incident(), 'incidents': {'items': []}, 'zendeskRequests': Err(status(500, 'InternalError', 'etcd timed out'))}
    ra_out, _ = resolve(chart, resp, EX)
    expect(f, 'one Status entry: its class, not its message', ra_out['ticketsNote'],
           'The service desk requests raised for this incident could not be read (the read timed out).')
    two = tbi.jq(chart.get('RESTAction', 'incident-tickets')['spec']['filter'],
                 dict(EX, incident=incident(), incidents={'items': []},
                      zendeskRequestsError=['first failure', status(500, 'InternalError', 'etcd timed out')]))
    expect(f, 'two entries: the one class', two['ticketsNote'],
           'The service desk requests raised for this incident could not be read (the read timed out).')
    # A missing incident shows no card and no proposal, whatever the list holds.
    out, _, w = page(chart, Err(status(404, 'NotFound', f'incidents.observability.krateo.io "{NAME}" not found')),
                     listing(zrequest('zr-x', '2026-10-02T20:00:00Z')), 'no incident')
    expect(f, 'no incident: no card, no proposal', (out['sections']['tickets'], out['sections']['proposal'], out['ticketRows']), (False, False, []))
    return f


RAISE = ('incident-ticket-proposal-raise', 'incident-raise-ticket')
CANT_RAISE = 'You can’t raise a service desk request: that needs access to the service desk. Ask an administrator.'


def check_raise_greys_only_on_a_clear_no(chart):
    """Both buttons that open the service desk's raise form are usable unless the access review for that page's root said no;
    a review that failed, or was not served, is not a no. A no draws them greyed with the reason, never hides them."""
    f = []
    inc = incident(owner='customer', evidence=EVIDENCE)
    ra = chart.get('RESTAction', 'incident-tickets')['spec']['api']
    review = [x for x in ra if x['name'] == 'accessRaise']
    expect(f, 'one access review, for the page root the buttons open', [(r['access']['verb'], r['access']['group'], r['access']['resource'], r['access']['name'], r['access']['namespace']) for r in review],
           [('get', 'widgets.templates.krateo.io', 'flexes', 'page-request-new', 'krateo-service-desk')])
    for label, access, want in (('may', {}, (False, '')), ('may not', {'accessRaise': {'allowed': False}}, (True, CANT_RAISE)),
                                ('review failed', {'accessRaise': Err('the server is currently unable to handle the request')}, (False, '')),
                                ('review not served', {'accessRaise': Err('the server could not find the requested resource')}, (False, ''))):
        out, _, w = page(chart, inc, EMPTY, f'raise {label}', access)
        for name in RAISE:
            expect(f, f'{label}: {name} disabled', w[name].get('disabled'), want[0])
            # The reason and its key are written once, beside each other, and only show while the button is disabled.
            expect(f, f'{label}: {name} reason and key', (w[name].get('disabledReason'), w[name].get('disabledReasonKey')), (CANT_RAISE, 'app.incidents.tickets.cant-raise'))
    # The namespace is the value, not a literal: another namespace is asked about.
    other = tbi.Chart(tbi.render(INCIDENTS_DIR, sets=('serviceDeskNamespace=desk-two',)))
    expect(f, 'the review follows serviceDeskNamespace', [r['access']['namespace'] for r in other.get('RESTAction', 'incident-tickets')['spec']['api'] if r['name'] == 'accessRaise'], ['desk-two'])
    return f


def check_raise_needs_the_page(chart):
    """The access review says who may open the raise form, not that it is installed. A 404, or an empty answer for somebody who may
    open it, takes both buttons and the proposal away; a refusal keeps the greyed button; a failed read keeps the usable one."""
    f = []
    inc = incident(owner='customer', evidence=EVIDENCE)
    there = {'items': [{'metadata': {'name': 'page-request-new', 'namespace': 'krateo-service-desk'}}]}
    allowed, denied = {'accessRaise': {'allowed': True}}, {'accessRaise': {'allowed': False}}
    failed = Err(status(500, 'InternalError', 'etcd timed out'))
    for label, page_read, access, linked, disabled in (
            ('200', there, allowed, True, False), ('404', Err(NO_CRD), allowed, False, False),
            ('empty, may open', {'items': []}, allowed, False, False), ('403', {'items': []}, denied, True, True),
            ('500', failed, allowed, True, False), ('empty, review unanswered', {'items': []}, {'accessRaise': Err('the server is currently unable to handle the request')}, True, False)):
        out, _, w = page(chart, inc, EMPTY, f'raise page {label}', {**access, 'raisePage': page_read})
        card = w['incident-tickets-card']
        offered = card.get('extraRefId') == 'incident-raise-ticket' or 'incident-ticket-proposal' in ids(card.get('items') or [])
        expect(f, f'{label}: a way to the raise form is drawn', offered, linked)
        if linked:
            expect(f, f'{label}: the button is greyed', w['incident-raise-ticket'].get('disabled'), disabled)
        rows = page(chart, inc, listing(zrequest('zr-row', '2026-10-02T20:00:00Z')), f'rows {label}', {**access, 'raisePage': page_read})[0]['ticketRows']
        expect(f, f'{label}: a row is a link unless the pages are known to be missing', bool(rows and rows[0]['link']), label not in ('404', 'empty, may open'))
    step = [s for s in chart.get('RESTAction', 'incident-tickets')['spec']['api'] if s['name'] == 'raisePage']
    expect(f, 'one read of the page root, refiltered, no dependsOn (no extra wave), its own errorKey',
           [(s['path'], s['userAccessFilter']['resource'], 'dependsOn' in s, s.get('continueOnError'), s.get('errorKey')) for s in step],
           [('/apis/widgets.templates.krateo.io/v1beta1/namespaces/krateo-service-desk/flexes?fieldSelector=metadata.name%3Dpage-request-new',
             'flexes', False, True, 'raisePageError')])
    return f


def check_raise_checks_have_teeth(chart):
    import copy
    f = []

    def broken(name, old, new):
        docs = copy.deepcopy(chart.docs)
        d = next(x for x in docs if x.get('kind') == 'Button' and x['metadata']['name'] == name)
        n = 0
        for t in d['spec']['widgetDataTemplate']:
            if old in t['expression']:
                t['expression'] = t['expression'].replace(old, new)
                n += 1
        assert n, old
        return tbi.Chart(docs)
    for label, mutant in (('Review and raise greyed on no answer', broken('incident-ticket-proposal-raise', '(.raiseAccess // "unchecked") == "no" }', '(.raiseAccess // "unchecked") != "yes" }')),
                          ('Raise a service desk request never greyed', broken('incident-raise-ticket', '(.raiseAccess // "unchecked") == "no" }', 'false }'))):
        try:
            got = check_raise_greys_only_on_a_clear_no(mutant)
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError, StopIteration) as exc:
            got = [f'{type(exc).__name__}: {exc}']
        if not got:
            f.append(f'control "{label}": the check passed on it, it is not looking')
    return f


def check_state_mapping_is_one_definition(chart, desk_chart):
    """The incident card and the service desk read a request through _zendesk.tpl. A `define` cannot
    cross charts and snowplow's shared jq modules cannot be shipped by a page chart (see the file),
    so incidents-page carries a copy — and this is what keeps it a copy."""
    f = []
    def read(chart_dir):
        path = os.path.join(chart_dir, 'templates', '_zendesk.tpl')
        return open(path, encoding='utf-8').read() if os.path.exists(path) else None
    a, b = read(INCIDENTS_DIR), read(DESK_DIR)
    expect(f, 'both charts carry _zendesk.tpl', (a is not None, b is not None), (True, True))
    expect(f, '_zendesk.tpl is byte-for-byte the same in both charts', a == b and a is not None, True)
    for row in tsd.DOCUMENTED_REASONS + [(c[0], 'portal') + c[1:] for c in tsd.PORTAL_CASES]:
        label, conds, zid = row[0], row[2], row[3]
        obj = tsd.state_fixture(conds, zid)
        obj['metadata'].setdefault('labels', {})['krateo.io/incident-uid'] = UID
        out, _, _ = page(chart, incident(), listing(obj), f'parity ({label})')
        desk, _ = tsd.queue(desk_chart, [obj], state='all')
        expect(f, f'{label}: the card says what the service desk says',
               [(r['label'], r['color']) for r in out['ticketRows']], [(r['label'], r['color']) for r in desk['rows']])
        expect(f, f'{label}: and what the documented table says', [(r['label'], r['color']) for r in out['ticketRows']], [(row[5], row[6])])
    return f


def main():
    args = sys.argv[1:]
    crds_dir = None
    if '--crds' in args:
        crds_dir = args[args.index('--crds') + 1]
    elif '--floor' in args:
        pinned = _load('pinned', 'lint-pinned-crds.py')
        version, crds_dir = pinned.floor_crds('incidents-page', 'service-desk-page')
        print(f'validating against frontend-crds {version}, the higher floor of incidents-page and service-desk-page')
    chart = tbi.Chart(tbi.render(INCIDENTS_DIR))
    desk_chart = tbi.Chart(tbi.render(DESK_DIR))
    # The served apiVersion, from service-desk-page's one define; the copy in incidents-page must
    # dial the same (state mapping check), so the expectations follow the chart, not this file.
    global ZR_PATH
    try:
        tsd.ZAPI, tsd.ZCFG = tsd.chart_zapi(desk_chart), tsd.chart_zcfg(desk_chart)
        ZR_PATH = f'/apis/{tsd.ZAPI}/zendeskrequests'
    except (LookupError, KeyError, IndexError):
        pass
    runs = [(check_owner_absent_is_todays_page, (chart, base_chart())), (check_owner_krateo_and_customer, (chart,)),
            (check_owner_unknown, (chart,)), (check_proposal_conditions, (chart,)),
            (check_proposal_actions, (chart, desk_chart)), (check_tickets_card, (chart,)),
            (check_raise_greys_only_on_a_clear_no, (chart,)), (check_raise_needs_the_page, (chart,)), (check_raise_checks_have_teeth, (chart,)),
            (check_state_mapping_is_one_definition, (chart, desk_chart))]
    failed = 0
    for check, a in runs:
        try:
            problems = check(*a)
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError) as exc:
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
