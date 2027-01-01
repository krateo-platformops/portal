#!/usr/bin/env python3
"""The composition page lists the service desk requests raised for it, found by the composition's uid, over the chart's own jq.

  1. composition-requests reads the composition AS THE CALLER (no userAccessFilter, no endpointRef) at the plural discovery names for its
     kind, gated on four non-empty strings and an apiVersion made of `<group>/<version>` name characters;
  2. a row is a ZendeskRequest carrying `krateo.io/composition-uid: <this composition's uid>`, never one carrying another uid or the name;
  3. a composition that could not be read, or another one that came back, has no card; a read that failed says so; a 404 has no card;
  4. the page mounts the slot, and the slot, card and list declare the four page parameters.

CHART_DIR (compositions-page) overrides the chart.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import subprocess
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
CHART = os.environ.get('CHART_DIR', os.path.join(REPO, 'helm', 'compositions-page'))
JQ = os.environ.get('JQ', 'jq')
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: got {got!r}, want {want!r}')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', chart, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy, '--set', 'namespace=krateo-compositions'], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def named(docs, name, kind=None):
    for d in docs:
        if d.get('metadata', {}).get('name') == name and (kind is None or d.get('kind') == kind):
            return d
    raise AssertionError(f'{name} not in the rendered chart')


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


docs = render(CHART)
ra = named(docs, 'composition-requests', 'RESTAction')['spec']
steps = {s['name']: s for s in ra['api']}
NS, NAME, UID = 'team-a', 'orders-db', '7f3c2a10-5b1e-4d2a-9a55-0e8d1c2b3a44'
AV, KIND, PLURAL = 'composition.krateo.io/v1-0-0', 'PostgresDatabase', 'postgresdatabases'
EX = {'name': NAME, 'namespace': NS, 'apiVersion': AV, 'kind': KIND}
ZAPI = 'zendesk.ogen.krateo.io/v2'


def comp(uid=UID, name=NAME):
    return {'apiVersion': AV, 'kind': KIND, 'metadata': {'name': name, 'namespace': NS, 'uid': uid}}


def zr(name, uid=UID, updated='2026-12-23T09:00:00Z', ns='acme-retail', labels=None):
    lab = {'krateo.io/composition-uid': uid} if labels is None else labels
    return {'apiVersion': ZAPI, 'kind': 'ZendeskRequest',
            'metadata': {'name': name, 'namespace': ns, 'creationTimestamp': updated, 'labels': lab},
            'spec': {'configurationRef': {'name': 'zendesk-acme', 'namespace': ns}, 'subject': f'Subject of {name}', 'description': 'd', 'priority': 'normal', 'kind': 'Bug', 'krateo_reference': name},
            'status': {'id': 1234, 'status': 'open', 'updated_at': updated, 'created_at': updated}}


def listing(*items):
    return {'kind': 'ZendeskRequestList', 'apiVersion': ZAPI, 'items': list(items)}


def out(composition, tickets, err=None, extras=EX, **steps_read):
    data = {**extras, **steps_read}
    if composition is not None:
        data['composition'] = composition
    if tickets is not None:
        data['zendeskRequests'] = tickets
    if err is not None:
        data['zendeskRequestsError'] = err
    return jq(ra['filter'], data)


# 1. As the caller, gated.
check('the two composition steps read as the caller', [(n, 'userAccessFilter' in steps[n], 'endpointRef' in steps[n]) for n in ('compositionApi', 'composition')],
      [('compositionApi', False, False), ('composition', False, False)])
check('the requests and the raise page are the only steps under a userAccessFilter', [n for n, s in steps.items() if 'userAccessFilter' in s], ['zendeskRequests', 'raisePage'])
it = steps['compositionApi']['dependsOn']['iterator']
check('the discovery read is gated on the four parameters', [len(jq(it, EX)), len(jq(it, {k: v for k, v in EX.items() if k != 'kind'})), len(jq(it, {**EX, 'apiVersion': 'composition.krateo.io'})),
                                                              len(jq(it, {**EX, 'apiVersion': '../../x/y'})), len(jq(it, {}))], [1, 0, 0, 0, 0])
it2 = steps['composition']['dependsOn']['iterator']
api = {'groupVersion': AV, 'resources': [{'name': PLURAL + '/status', 'kind': KIND}, {'name': PLURAL, 'kind': KIND}]}
check('the plural is the one discovery names', [(x['plural'], x['group'], x['version']) for x in jq(it2, {**EX, 'compositionApi': api})], [(PLURAL, 'composition.krateo.io', 'v1-0-0')])
check('a kind the API does not serve: no read', jq(it2, {**EX, 'compositionApi': {'groupVersion': AV, 'resources': [{'name': 'other', 'kind': 'Other'}]}}), [])
check('a list for another groupVersion: no read', jq(it2, {**EX, 'compositionApi': {**api, 'groupVersion': 'composition.krateo.io/v9-9-9'}}), [])

# 2. Rows by uid.
rows = out(comp(), listing(zr('a', updated='2026-12-23T08:00:00Z'), zr('b', updated='2026-12-23T09:30:00Z'), zr('c', uid='another-uid'), zr('d', labels={'krateo.io/composition-uid': NAME}), zr('e', labels={})))['ticketRows']
check('only the requests carrying this uid, newest first', [r['name'] for r in rows], ['b', 'a'])
check('a row opens the request in the service desk', sorted(rows[0]), ['color', 'label', 'labelKey', 'link', 'name', 'namespace', 'subject', 'updatedAt', 'zendesk', 'zendeskKey'])

# 3. States.
o = out(comp(), listing())
may, may_not = [{'allowed': True}], [{'allowed': False}]
link = lambda **kw: out(comp(), listing(zr('a')), **kw)['ticketRows'][0]['link']  # noqa: E731
gone404 = [{'kind': 'Status', 'code': 404, 'reason': 'NotFound', 'message': 'the server could not find the requested resource'}]
check('a row is a link only while the service desk\'s pages are not known to be missing (200, empty for who may open it, 404, refused, 500, no read)',
      [link(raisePage=True, mayOpenDesk=may), link(raisePage=False, mayOpenDesk=may), link(mayOpenDesk=may, raisePageError=gone404), link(raisePage=False, mayOpenDesk=may_not),
       link(mayOpenDesk=may, raisePageError=[{'kind': 'Status', 'code': 500, 'message': 'etcd timed out'}]), link()],
      ['/service-desk/acme-retail/a', '', '', '/service-desk/acme-retail/a', '/service-desk/acme-retail/a', '/service-desk/acme-retail/a'])
check('the list takes its address from the row, so an empty one is no link', named(docs, 'composition-requests-list', 'Listy')['spec']['widgetData']['itemTemplate']['navigateTo'], '{link}')
check('none yet: the card says so', (o['sections'], o['ticketsNote']), ({'tickets': True, 'retry': False, 'ticketRows': False}, 'No support requests for this composition yet.'))
o = out(None, listing(zr('a')))
check('the composition could not be read: no card, no rows', (o['sections']['tickets'], o['ticketRows']), (False, []))
o = out(comp(uid='x', name='other'), listing(zr('a', uid='x')))
check('another composition came back: no card', (o['sections']['tickets'], o['ticketRows']), (False, []))
o = out({k: v for k, v in comp().items() if k != 'metadata'} | {'metadata': {'name': NAME, 'namespace': NS}}, listing(zr('a')))
check('no uid: no card', o['sections']['tickets'], False)
o = out(comp(), None, err=[{'code': 404, 'reason': 'NotFound', 'message': 'the server could not find the requested resource'}])
check('the kind is not served: no card', (o['ticketsState'], o['sections']['tickets']), ('absent', False))
o = out(comp(), None, err=[{'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}])
check('refused: the card says it could not confirm access', (o['ticketsState'], o['sections']['tickets'], o['ticketsNote']), ('denied', True, 'Your access to service desk requests could not be confirmed.'))
o = out(comp(), None, err=['boom'])
check('failed (unknown error): the card says the read failed', (o['ticketsState'], o['sections']['tickets'], o['ticketsNote']), ('error', True, 'Couldn’t read the support requests for this composition (an unexpected error).'))
check('failed: the reason the message is given', (o['ticketsNoteKey'], o['ticketsNoteParams']), ('app.compositions.requests.read-failed', {'reason': 'other'}))
for label, err, reason, words in (('a timeout', [{'code': 504, 'reason': 'Timeout', 'message': 'context deadline exceeded'}], 'timeout', 'the read timed out'),
                                  ('unreachable', [{'code': 500, 'message': 'Get "http://svc.internal:8080/x": dial tcp 10.0.0.1:8080: connect: connection refused'}], 'unreachable', 'the source could not be reached'),
                                  ('unknown', ['boom'], 'other', 'an unexpected error')):
    o = out(comp(), None, err=err)
    check(f'failed, {label}: the reason is a closed word, the English reads it, no address on the page',
          (o['ticketsNoteParams'], o['ticketsNote'].endswith(f'({words}).'), 'internal' in json.dumps(o['ticketsNote']) or '10.0.0.1' in json.dumps(o['ticketsNoteParams'])), ({'reason': reason}, True, False))


o = out(comp(), None, err=['boom'], extras={**EX, 'compositionApi': api})
check('failed: Retry, re-reading the composition at the plural discovery names', (o['sections']['retry'], o['gvr']), (True, {'apiVersion': AV, 'resource': PLURAL, 'name': NAME, 'namespace': NS}))
o = out(comp(), None, err=[{'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}])
check('refused: no Retry (asking again changes nothing)', o['sections']['retry'], False)
o = out(comp(), listing(zr('a')))
check('read: no Retry', o['sections']['retry'], False)

# 4. Mounting and cache cells.
page = named(docs, 'page-composition-detail', 'Flex')['spec']
side = named(docs, 'composition-detail-side', 'Flex')['spec']
check('the right column mounts the slot, the page does not (a gone or unreadable composition has no card to promise)',
      (any(i.get('id') == 'composition-requests-slot' for i in side['resourcesRefs']['items']), any(i.get('id') == 'composition-requests-slot' for i in page['resourcesRefs']['items'])), (True, False))
check('the slot comes last in the right column, under the details',
      [i['resourceRefId'] for i in jq(side['widgetDataTemplate'][0]['expression'].strip()[2:-1], {'access': {'visible': False}})][-2:],
      ['card-composition-detail-details', 'composition-requests-slot'])
for kind, name in (('Flex', 'composition-requests-slot'), ('Card', 'composition-requests-card'), ('Listy', 'composition-requests-list'), ('Button', 'composition-requests-retry')):
    check(f'{kind} {name} declares the four page parameters', sorted(named(docs, name, kind)['spec']['keyExtras']), ['apiVersion', 'kind', 'name', 'namespace'])
check('the card is reload-only: composition-detail carries no userAccessFilter for it', [n for n, s in {s['name']: s for s in named(docs, 'composition-detail', 'RESTAction')['spec']['api']}.items() if 'userAccessFilter' in s and 'zendesk' in json.dumps(s)], [])

# 5. The card's heading is its own key, and the note is a Paragraph like the other cards' notes (not a header line).
card = named(docs, 'composition-requests-card', 'Card')['spec']
check('the card heading names its catalog key', (card['widgetData']['title'], card['widgetData']['titleKey']), ('Requests of your organization', 'app.compositions.requests.title'))
items = next(t['expression'] for t in card['widgetDataTemplate'] if t['forPath'] == 'items').strip()[2:-1]
check('a note mounts the Paragraph, and not with rows', [i['resourceRefId'] for i in jq(items, {'ticketsNote': 'x', 'sections': {'ticketRows': False}})], ['composition-requests-note'])
check('rows mount the list and no note, and the note is no header line', ([i['resourceRefId'] for i in jq(items, {'ticketsNote': '', 'sections': {'ticketRows': True}})], [t['forPath'] for t in card['widgetDataTemplate'] if t['forPath'].startswith('headerLeft')]), (['composition-requests-list'], []))
check('a request with no Zendesk number says so in words', [r['zendesk'] for r in out(comp(), listing({**zr('a'), 'status': {'status': 'open', 'updated_at': '2026-12-23T09:00:00Z'}}))['ticketRows']], ['No request number yet'])

# 6. The four widgets that draw the RESTAction's answer, over the chart's own jq: the slot, the note, the list, and the "part of this list could not be read" alert of the
#    compositions list. Each case feeds the expression what the RESTAction above really produces (out), not a hand-written stand-in.
def wexpr(kind, name, path):
    spec = named(docs, name, kind)['spec']
    return next(t['expression'] for t in spec['widgetDataTemplate'] if t['forPath'] == path).strip()[2:-1].strip()


SLOT, NOTE_T, NOTE_K, NOTE_P = (wexpr('Flex', 'composition-requests-slot', 'items'), wexpr('Paragraph', 'composition-requests-note', 'text'),
                                wexpr('Paragraph', 'composition-requests-note', 'textKey'), wexpr('Paragraph', 'composition-requests-note', 'textParams'))
LIST = wexpr('Listy', 'composition-requests-list', 'dataSource')
PARTIAL = wexpr('Alert', 'compositions-partial', 'titleParams')
NONE_YET, DENIED_SENTENCE = 'No support requests for this composition yet.', 'Your access to service desk requests could not be confirmed.'
READ_ERR = [{'code': 500, 'message': 'Get "http://svc.internal:8080/x": dial tcp 10.0.0.1:8080: connect: connection refused'}]
FORBIDDEN = [{'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}]
NOT_FOUND = [{'code': 404, 'reason': 'NotFound', 'message': 'the server could not find the requested resource'}]


def widgets(o):
    """What the four widgets of the card carry for one answer of the RESTAction."""
    return {'slot': [i['resourceRefId'] for i in jq(SLOT, o)], 'text': jq(NOTE_T, o), 'textKey': jq(NOTE_K, o), 'textParams': jq(NOTE_P, o), 'rows': jq(LIST, o)}


# nothing there: the card is on the page and says so in the one sentence, with no rows
w = widgets(out(comp(), listing()))
check('nothing there: the card is mounted, the note says none yet, the list is empty', (w['slot'], w['text'], w['rows']), (['composition-requests-card'], NONE_YET, []))
check('nothing there: the note carries its catalog key, and the reason word the RESTAction gives', (w['textKey'], w['textParams']), ('app.compositions.requests.none', {'reason': 'other'}))
# not readable: a refused read and a failed read each say so, and neither is drawn as "none yet" or as an empty list that claims there are no requests
w = widgets(out(comp(), None, err=FORBIDDEN))
check('refused: the card is there with its own sentence, not "none yet", and no rows', (w['slot'], w['text'], w['rows']), (['composition-requests-card'], DENIED_SENTENCE, []))
w = widgets(out(comp(), None, err=READ_ERR))
check('failed: the card is there with the read-failed sentence and its reason word, not "none yet", no address, no rows',
      (w['slot'], w['text'] != NONE_YET and w['text'].startswith('Couldn’t read'), w['textKey'], w['textParams'], 'internal' in w['text'] or '10.0.0.1' in json.dumps(w), w['rows']),
      (['composition-requests-card'], True, 'app.compositions.requests.read-failed', {'reason': 'unreachable'}, False, []))
w = widgets(out(comp(), None, err=NOT_FOUND))
check('the kind is not served (404): no card, so no sentence either, and no rows', (w['slot'], w['text'], w['rows']), ([], '', []))
w = widgets(out(None, listing(zr('a'))))
# the note is only ever mounted by the card, so with no card its text is never drawn: what must hold is that nothing mounts it and no row is listed
check('the composition could not be read: no card mounted, no rows', (w['slot'], w['rows']), ([], []))
w = widgets(out(comp(), None))
check('nothing came back at all (no list, no error): no sentence that claims "none yet"', (w['text'] != NONE_YET, w['rows']), (True, []))
# rows, and more than fits: every request of this composition is in the list, newest first, none cut and none counted as "0"
many = [zr(f'r{n:03d}', updated=f'2026-12-{(n % 20) + 1:02d}T09:{n % 60:02d}:00Z') for n in range(120)]
w = widgets(out(comp(), listing(*many)))
check('120 requests: all are rows, newest first, the note is empty', (len(w['rows']), w['text'], [r['updatedAt'] for r in w['rows']] == sorted([r['updatedAt'] for r in w['rows']], reverse=True)), (120, '', True))
check('120 requests: the card is mounted and a row names its request', (w['slot'], sorted(w['rows'][0])[:3]), (['composition-requests-card'], ['color', 'label', 'labelKey']))
w = widgets(out(comp(), listing(zr('a'))))
check('one request: one row, no sentence', (len(w['rows']), w['text']), (1, ''))
# the alert over the compositions list: the cause is the word the list gives, and "other" when it gives none
check('partial alert: the cause is the word the list gives', [jq(PARTIAL, {'readSlug': slug}) for slug in ('denied', 'timeout', 'unreachable')],
      [{'cause': 'denied'}, {'cause': 'timeout'}, {'cause': 'unreachable'}])
check('partial alert: no word, or a null one, reads as "other"', [jq(PARTIAL, d) for d in ({}, {'readSlug': None})], [{'cause': 'other'}, {'cause': 'other'}])

if __name__ == '__main__':
    for f in failures:
        print(f'FAIL  {f}')
    print(f'{"FAILED" if failures else "ok"}: composition requests card ({len(failures)} failure(s))')
    raise SystemExit(1 if failures else 0)
