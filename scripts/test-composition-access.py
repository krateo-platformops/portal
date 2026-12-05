#!/usr/bin/env python3
"""The composition Access card, over the chart's OWN jq.

composition-detail's `access` object decides what a tenant sees, and the widgets only show it. So
this runs the RESTAction's real filter over every state in the approved mockup, plus the gate's edges.

THE GATE IS AN ALLOW-LIST. Ready must be True with reason Available or AvailablePartialCoverage, so a
reason nobody has heard of shows no button. `reason == Available` alone would have hidden the button
on 14 of 82 compositions on krateo-057, and a paused composition reports Ready=True. The reason
strings are the values core-provider emits.

`ApiResolved` is "not False" rather than "True", because a composition with no apiRef has no such
condition. An address is stale when the whole resolve failed (ApiResolved=False with any reason but
ApiPartiallyResolved) or when core-provider lists `url` in status.unrefreshedFields: the projection
did not write it this pass and an old value is still there. A partial failure that left the address
fresh keeps the button.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import json
import os
import subprocess
import sys
import tempfile

import yaml
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
CHART = os.path.join(REPO, 'helm', 'compositions-page')
JQ = os.environ.get('JQ', 'jq')
_ts = importlib.util.spec_from_file_location('timeswitch', os.path.join(HERE, '_timeswitch.py'))
timeswitch = importlib.util.module_from_spec(_ts)
_ts.loader.exec_module(timeswitch)
# What a person sees is the browser's reading of what the RESTAction sent, on its own clock (frontend 1.8.176, WidgetRenderer):
# a fixed one here, so the test reads the same on any day. CLOCK is what a case changes.
CLOCK = {'now': datetime(2026, 12, 2, 10, 0, 0, tzinfo=timezone.utc)}

URL = 'https://acme.example'
FUTURE = '2099-11-08T14:00:00Z'
PAST = '2001-11-08T14:00:00Z'
AVAILABLE = ('True', 'Available')


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy, '--set', 'namespace=krateo-composition'],
                              capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        # LC_ALL=C: jq's strftime names the month in the machine's language; snowplow's engine always says Dec.
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True, check=False,
                              env=dict(os.environ, LC_ALL='C'))
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


def named(docs, name):
    return next(d for d in docs if d.get('metadata', {}).get('name') == name)


def unwrap(expr):
    return expr.strip().removeprefix('${').removesuffix('}').strip()


def access(program, ready=AVAILABLE, api=None, api_reason='x', ready_message=None, **status):
    conditions = [] if ready is None else [{'type': 'Ready', 'status': ready[0], 'reason': ready[1]}]
    if ready is not None and ready_message is not None:
        conditions[0]['message'] = ready_message
    if api is not None:
        conditions.append({'type': 'ApiResolved', 'status': api, 'reason': api_reason})
    composition = {'kind': 'K', 'apiVersion': 'composition.krateo.io/v1', 'metadata': {'name': 'n', 'namespace': 'ns'},
                   'status': {'conditions': conditions, **status}}
    return jq(program, {'name': 'n', 'namespace': 'ns', 'found': [composition], 'crds': []})


def main():
    docs = render()
    program = named(docs, 'composition-detail')['spec']['filter']
    failures = []

    def check(label, got, want):
        if got != want:
            failures.append(f'{label}: got {got!r}, want {want!r}')

    def state(label, want, **kw):
        a = timeswitch.resolve_tree(access(program, **kw)['access'], CLOCK['now'])
        check(label, {k: a[k] for k in want}, want)

    # Every state in the mockup.
    state('setting up', {'visible': True, 'open': False, 'plainUrl': '', 'plan': 'plan: trial',
                         'message': 'Setting up. The link appears here when it’s ready.'},
          ready=('False', 'Creating'), plan='trial', expiresAt=FUTURE)
    state('ready on a trial', {'open': True, 'url': URL, 'plainUrl': '', 'label': 'Open your Krateo', 'message': '',
                               'plan': 'plan: trial', 'planColor': 'blue', 'when': 'ends 8 Nov, 14:00 UTC'},
          url=URL, plan='trial', expiresAt=FUTURE, urlLabel='Open your Krateo')
    state('ready on a paid plan: empty means no deadline', {'open': True, 'when': '', 'plan': 'plan: team'},
          url=URL, plan='team', expiresAt='')
    state('ready with unhealthy workloads', {'open': True, 'url': URL,
                                             'message': 'Some workloads are unhealthy, so parts of it may not respond.'},
          url=URL, plan='trial', workloadHealthy=False)
    # THE DEADLINE IS THE BROWSER'S: the data keeps the gate as it stands without it (`open`, `url`), and the card's Button,
    # link and live message carry showUntil, the ended message showFrom, so what a person sees changes at the instant.
    state('trial ended: the text, the colour and the "ended" are the browser\'s reading', {'open': True, 'url': URL, 'plainUrl': '', 'plan': 'Trial ended',
                          'planColor': 'gray', 'when': 'ended 8 Nov, 14:00 UTC', 'message': ''},
          url=URL, plan='trial', expiresAt=PAST)
    state('not ready after being ready', {'open': False, 'url': '', 'plainUrl': URL,
                                          'message': 'Unavailable. This address won’t work until it’s back.'},
          ready=('False', 'Unavailable'), url=URL, plan='trial')
    state('address may be out of date', {'open': False, 'plainUrl': URL,
                                         'message': 'The address couldn’t be refreshed, so this one may be out of date.'},
          api='False', url=URL, plan='trial')
    for reason in ('ReconcilePaused', 'ReconcileGracefullyPaused'):
        state(f'paused: {reason}', {'open': False, 'plainUrl': URL,
                                    'message': 'Reconciliation is paused, so this address can’t be confirmed.'},
              ready=('True', reason), url=URL, plan='trial')

    # The gate's edges.
    state('partial coverage is still available', {'open': True}, ready=('True', 'AvailablePartialCoverage'), url=URL)
    state('ApiResolved True opens', {'open': True}, api='True', url=URL)
    state('no ApiResolved condition opens', {'open': True}, url=URL)
    state('ApiResolved Unknown opens: the gate is not False, not True', {'open': True}, api='Unknown', url=URL)

    # Stale, by core-provider's two signals (ApiPartiallyResolved and status.unrefreshedFields ship together).
    STALE = {'open': False, 'plainUrl': URL, 'message': 'The address couldn’t be refreshed, so this one may be out of date.'}
    for reason in ('ApiEmpty', 'AuthnUnreachable', 'AuthnError', 'AuthnRejected', 'NoMapping', 'ResolveFailed', 'SomethingNew'):
        state(f'a whole-resolve failure is stale: {reason}', STALE, api='False', api_reason=reason, url=URL)
    state('a partial failure that refreshed the address opens', {'open': True, 'url': URL},
          api='False', api_reason='ApiPartiallyResolved', url=URL, unrefreshedFields=['plan'])
    state('a partial failure that refreshed nothing listed opens', {'open': True},
          api='False', api_reason='ApiPartiallyResolved', url=URL, unrefreshedFields=[])
    state('a partial failure that missed the address is stale', STALE,
          api='False', api_reason='ApiPartiallyResolved', url=URL, unrefreshedFields=['plan', 'url'])
    state('an address kept by `// empty` is stale even when resolved', STALE,
          api='True', api_reason='Resolved', url=URL, unrefreshedFields=['url'])
    state('stage outcomes unknown, address refreshed, opens', {'open': True},
          api='Unknown', api_reason='StageOutcomesUnknown', url=URL, unrefreshedFields=[])
    state('a nested path that merely contains url is not the address', {'open': True},
          api='True', url=URL, unrefreshedFields=['network.url', 'urlLabel'])
    state('a malformed unrefreshedFields is ignored', {'open': True}, api='True', url=URL, unrefreshedFields='url')
    state('a reason nobody knows blocks', {'open': False, 'plainUrl': URL}, ready=('True', 'SomethingNew'), url=URL)
    state('Ready Unknown blocks', {'open': False, 'plainUrl': URL,
                                   'message': 'This address can’t be confirmed right now.'},
          ready=('Unknown', 'ZeroEvidence'), url=URL)
    # core-provider #821: Ready=Unknown/GrantNotSettled. The address is not hidden as "Setting up" and not called broken: it is
    # kept, as text, with the same words as any Unknown.
    state('Ready Unknown GrantNotSettled: kept, unconfirmed, not Setting up', {'open': False, 'plainUrl': URL,
                                   'message': 'This address can’t be confirmed right now.'},
          ready=('Unknown', 'GrantNotSettled'), url=URL, plan='trial')
    # core-provider #828: Ready=False/Degraded, the chart projecting some of its parts not ready. Still serving: the address is KEPT (the
    # link opens), the line says parts of it may not respond, and the chart's message follows verbatim. Never "won't work until it's back".
    DEGRADED = ('False', 'Degraded')
    MSG = 'cache: 0 of 2 replicas ready; queue: ok'
    kept = {'open': True, 'url': URL, 'plainUrl': '', 'message': 'Some parts aren’t ready, so parts of it may not respond.', 'note': MSG}
    state('Degraded keeps the address, says so, and carries the chart message', kept, ready=DEGRADED, ready_message=MSG, url=URL, plan='trial')
    state('Degraded: status.firstReadyTime present changes nothing', kept, ready=DEGRADED, ready_message=MSG, url=URL, firstReadyTime='2026-12-01T10:00:00Z')
    state('Degraded: status.firstReadyTime absent changes nothing', kept, ready=DEGRADED, ready_message=MSG, url=URL)
    state('Degraded without a message: the line stays, no note', {'open': True, 'note': '',
          'message': 'Some parts aren’t ready, so parts of it may not respond.'}, ready=DEGRADED, url=URL)
    state('Degraded on a stale address is not offered', {'open': False, 'url': '', 'note': '',
          'message': 'The address couldn’t be refreshed, so this one may be out of date.'},
          ready=DEGRADED, ready_message=MSG, url=URL, api='False', api_reason='ResolveFailed')
    state('Degraded on an http address: kept as text, not opened', {'open': False, 'plainUrl': 'http://acme.example', 'note': '',
          'message': 'This address isn’t https, so it can’t be opened from here.'}, ready=DEGRADED, ready_message=MSG, url='http://acme.example')
    state('Degraded with no address: nothing to keep', {'visible': False, 'note': ''}, ready=DEGRADED, ready_message=MSG)
    state('Unavailable still closes the address (a failed child wins over Degraded upstream)', {'open': False, 'plainUrl': URL, 'note': '',
          'message': 'Unavailable. This address won’t work until it’s back.'}, ready=('False', 'Unavailable'), ready_message=MSG, url=URL)
    state('Ready=True: no note', {'note': ''}, url=URL, ready_message=MSG)
    state('no Ready condition blocks', {'open': False, 'plainUrl': URL}, ready=None, url=URL)
    state('http is not https', {'open': False, 'plainUrl': 'http://acme.example',
                                'message': 'This address isn’t https, so it can’t be opened from here.'},
          url='http://acme.example')
    state('a script address never opens', {'open': False, 'url': ''}, url='javascript:alert(1)')
    state('no label means Open', {'label': 'Open'}, url=URL)
    state('an unparseable date is no deadline', {'open': True, 'when': ''}, url=URL, expiresAt='soon')
    state('a plan with no address still shows', {'visible': True, 'open': False, 'message': ''}, plan='team')
    state('a composition publishing neither gets no card', {'visible': False}, plan='')

    # The page mounts the card only when visible, and leaves its other rows alone.
    page = named(docs, 'page-composition-detail') if any(d.get('metadata', {}).get('name') == 'page-composition-detail' for d in docs) \
        else next(d for d in docs if d.get('kind') == 'Flex' and 'composition-detail-page-header' in str(d['spec']['widgetData'].get('items')))
    expr = unwrap(next(t['expression'] for t in page['spec']['widgetDataTemplate'] if t['forPath'] == 'items'))
    static = [i['resourceRefId'] for i in page['spec']['widgetData']['items']]
    check('the page without the card is the static list',
          [i['resourceRefId'] for i in jq(expr, {'access': {'visible': False}})], static)
    check('the page keeps every row and only adds the card', sorted(
        i['resourceRefId'] for i in jq(expr, {'access': {'visible': True}})), sorted(static + ['composition-detail-access']))
    check('the page refs include the card', 'composition-detail-access' in
          [r['id'] for r in page['spec']['resourcesRefs']['items']], True)

    # The card's items, for the Button above all: it must not exist unless the gate passed.
    card = named(docs, 'composition-detail-access')
    items = unwrap(next(t['expression'] for t in card['spec']['widgetDataTemplate'] if t['forPath'] == 'items'))
    declared = {r['id'] for r in card['spec']['resourcesRefs']['items']}

    def mounted(**kw):
        sent = jq(items, access(program, **kw))
        return [i['resourceRefId'].removeprefix('composition-detail-access-') for i in timeswitch.resolve_tree(sent, CLOCK['now'])]

    check('ready: meta, button, link', mounted(url=URL, plan='trial'), ['meta', 'open', 'url'])
    check('stale: no button and no link', mounted(api='False', url=URL, plan='trial'), ['meta', 'plain-url', 'message'])
    check('url unrefreshed: no button and no link', mounted(api='True', url=URL, plan='trial', unrefreshedFields=['url']),
          ['meta', 'plain-url', 'message'])
    check('partial, address fresh: meta, button, link',
          mounted(api='False', api_reason='ApiPartiallyResolved', url=URL, plan='trial', unrefreshedFields=['plan']),
          ['meta', 'open', 'url'])
    check('ended: nothing to open, and it says so', mounted(url=URL, plan='trial', expiresAt=PAST), ['meta', 'ended'])
    check('before the deadline: the Button and the link, not the ended message', mounted(url=URL, plan='trial', expiresAt=FUTURE), ['meta', 'open', 'url'])
    check('no deadline: nothing is ever timed', [i for i in jq(items, access(program, url=URL, plan='team', expiresAt='')) if 'showUntil' in i or 'showFrom' in i], [])
    check('setting up: no address', mounted(ready=('False', 'Creating'), plan='trial'), ['meta', 'message'])
    for kw in ({'url': URL, 'plan': 'trial'}, {'api': 'False', 'url': URL}, {'url': URL, 'expiresAt': PAST, 'plan': 'p'}):
        for item in jq(items, access(program, **kw)):  # as sent: every item, before the browser takes any away
            check('every item is declared', item['resourceRefId'] in declared, True)

    # The instant, from ONE cached result: either side of the deadline, to the millisecond, and in any viewer's zone.
    sent = jq(items, access(program, url=URL, plan='trial', expiresAt='2026-12-02T12:00:00Z'))
    data = access(program, url=URL, plan='trial', expiresAt='2026-12-02T12:00:00Z')['access']
    for label, at, want_items, want_plan, want_color, want_when in [
            ('1 ms before', '2026-12-02T11:59:59.999+00:00', ['meta', 'open', 'url'], 'plan: trial', 'blue', 'ends 2 Dec, 12:00 UTC'),
            ('at the instant', '2026-12-02T12:00:00+00:00', ['meta', 'ended'], 'Trial ended', 'gray', 'ended 2 Dec, 12:00 UTC'),
            ('1 ms after', '2026-12-02T12:00:00.001+00:00', ['meta', 'ended'], 'Trial ended', 'gray', 'ended 2 Dec, 12:00 UTC')]:
        now = datetime.fromisoformat(at)
        got = timeswitch.resolve_tree(data, now)
        check(f'{label}: the card items', [i['resourceRefId'].removeprefix('composition-detail-access-') for i in timeswitch.resolve_tree(sent, now)], want_items)
        check(f'{label}: plan, colour, when', (got['plan'], got['planColor'], got['when']), (want_plan, want_color, want_when))
    check('the deadline is a time, not a zone: the same either side in Rome', [
        timeswitch.resolve_text(data['plan'], datetime.fromisoformat(t), 'Europe/Rome') for t in ('2026-12-02T11:59:59+00:00', '2026-12-02T12:00:01+00:00')],
        ['plan: trial', 'Trial ended'])
    check('a plan with braces and a backslash survives the token', (
        lambda a: (timeswitch.resolve_text(a['plan'], datetime(2026, 12, 2, tzinfo=timezone.utc)), timeswitch.resolve_text(a['plan'], datetime(2026, 12, 3, tzinfo=timezone.utc))))(
            access(program, url=URL, plan='a}b{c\\d', expiresAt='2026-12-02T12:00:00Z')['access']),
        ('plan: a}b{c\\d', 'A}b{c\\d ended'))
    # The RESTAction no longer reads jq `now` (the lint's own scanner, so the two cannot disagree).
    lint = importlib.util.spec_from_file_location('lintjq', os.path.join(HERE, 'lint-jq-time.py'))
    mod = importlib.util.module_from_spec(lint)
    lint.loader.exec_module(mod)
    check('composition-detail reads no jq `now`', [w for w, p in mod.programs(named(docs, 'composition-detail')) if mod.scan(p)[1]], [])
    ended = next((d for d in docs if d.get('metadata', {}).get('name') == 'composition-detail-access-ended'), None)
    check('the ended message is a widget, in the old words', ended and ended['spec']['widgetData']['text'], 'This has ended, so there’s nothing to open.')

    # The plain address must not be a widget that links it.
    plain = named(docs, 'composition-detail-access-plain-url')
    check('the plain address is not a Paragraph', plain['kind'], 'Descriptions')

    # The Button reads the gated url, never status.url.
    button = named(docs, 'composition-detail-access-open')
    actions = unwrap(next(t['expression'] for t in button['spec']['widgetDataTemplate'] if t['forPath'] == 'actions'))
    check('the Button opens access.url', jq(actions, {'access': {'url': URL}})['navigate'][0]['path'], URL)
    check('the Button reads the gate, not the status', 'status' in actions, False)

    for line in failures:
        print(f'FAIL  {line}')
    print(f'{"FAILED" if failures else "ok"}: composition access ({len(failures)} failure(s))')
    return min(len(failures), 125)


if __name__ == '__main__':
    sys.exit(main())
