#!/usr/bin/env python3
"""The composition Access card, over the chart's OWN jq.

composition-detail's `access` object decides what a tenant sees, and the widgets only show it. So
this runs the RESTAction's real filter over every state in the approved mockup, plus the gate's edges.

THE GATE IS AN ALLOW-LIST. Ready must be True with reason Available or AvailablePartialCoverage, so a
reason nobody has heard of shows no button. `reason == Available` alone would have hidden the button
on 14 of 82 compositions on the demo cluster, and a paused composition reports Ready=True. The reason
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
DEGRADED_STATE = ('False', 'Degraded')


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
    state('setting up', {'visible': True, 'open': False, 'plainUrl': '', 'planName': 'trial',
                         'message': 'Setting up. The link appears here when it’s ready.'},
          ready=('False', 'Creating'), plan='trial', expiresAt=FUTURE)
    state('ready on a trial', {'open': True, 'url': URL, 'plainUrl': '', 'label': 'Open your Krateo', 'message': '',
                               'planName': 'trial', 'planTitle': 'Trial', 'whenToken': '{moment:2099-11-08T14:00:00Z}', 'hasLabel': True},
          url=URL, plan='trial', expiresAt=FUTURE, urlLabel='Open your Krateo')
    state('ready on a paid plan: empty means no deadline', {'open': True, 'whenToken': '', 'planName': 'team', 'hasLabel': False, 'label': 'Open'},
          url=URL, plan='team', expiresAt='')
    state('ready with unhealthy workloads', {'open': True, 'url': URL,
                                             'message': 'Some workloads are unhealthy, so parts of it may not respond.'},
          url=URL, plan='trial', workloadHealthy=False)
    # THE DEADLINE IS THE BROWSER'S: the data keeps the gate as it stands without it (`open`, `url`), and the card's Button,
    # link and live message carry showUntil, the ended message showFrom, so what a person sees changes at the instant.
    state('trial ended: the data keeps the gate and the deadline; the words are the page\'s', {'open': True, 'url': URL, 'plainUrl': '', 'planName': 'trial',
                          'whenToken': '{moment:2001-11-08T14:00:00Z}', 'message': ''},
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
    state('an unparseable date is no deadline', {'open': True, 'whenToken': ''}, url=URL, expiresAt='soon')
    state('a plan with no address still shows', {'visible': True, 'open': False, 'message': ''}, plan='team')
    state('a composition publishing neither gets no card', {'visible': False}, plan='')

    # The right column mounts the card only when visible, and leaves its other cards alone.
    page = named(docs, 'composition-detail-side')
    expr = unwrap(next(t['expression'] for t in page['spec']['widgetDataTemplate'] if t['forPath'] == 'items'))
    static = [i['resourceRefId'] for i in page['spec']['widgetData']['items']]
    check('the column without the card is the static list',
          [i['resourceRefId'] for i in jq(expr, {'access': {'visible': False}})], static)
    check('the column keeps every card and only adds the Access card, first', [i['resourceRefId'] for i in jq(expr, {'access': {'visible': True}})],
          ['composition-detail-access'] + static)
    check('the column refs include the card', 'composition-detail-access' in
          [r['id'] for r in page['spec']['resourcesRefs']['items']], True)

    # The card's items, for the Button above all: it must not exist unless the gate passed.
    card = named(docs, 'composition-detail-access')
    items = unwrap(next(t['expression'] for t in card['spec']['widgetDataTemplate'] if t['forPath'] == 'items'))
    declared = {r['id'] for r in card['spec']['resourcesRefs']['items']}

    def mounted_with(data):
        sent = jq(items, data)
        return [i['resourceRefId'].removeprefix('composition-detail-access-') for i in timeswitch.resolve_tree(sent, CLOCK['now'])]

    def mounted(**kw):
        sent = jq(items, access(program, **kw))
        return [i['resourceRefId'].removeprefix('composition-detail-access-') for i in timeswitch.resolve_tree(sent, CLOCK['now'])]

    check('ready: the address row (the address once, the button beside it), then the plan; no alert on a healthy card', mounted(url=URL, plan='trial'), ['address', 'meta'])
    # THE SECOND VERIFICATION (status.urlRequiresAcr, from the blueprint's sso.requiresAcr): one calm sentence under the address, only where the address
    # can be opened. Any non-empty word, also one nobody has heard of (people never read the level); missing or empty is the card as it was.
    check('a console that asks a second verification: the sentence under the address', mounted(url=URL, plan='trial', urlRequiresAcr='gold'), ['address', 'second-check', 'meta'])
    check('any other word shows it too, also an unknown one', mounted(url=URL, plan='trial', urlRequiresAcr='platinum'), ['address', 'second-check', 'meta'])
    check('empty or missing: the card as it was', (mounted(url=URL, plan='trial', urlRequiresAcr=''), mounted(url=URL, plan='trial')), (['address', 'meta'], ['address', 'meta']))
    check('not ready (the address cannot be opened): no sentence', (mounted(ready=('False', 'Creating'), url=URL, plan='trial', urlRequiresAcr='gold'), mounted(api='False', url=URL, plan='trial', urlRequiresAcr='gold')),
          (['alert', 'meta'], ['address', 'alert', 'meta']))
    check('the mark is data: access.secondCheck is open and a non-empty urlRequiresAcr', [access(program, url=URL, urlRequiresAcr=v)['access']['secondCheck'] for v in ('gold', 'x', '')] + [access(program, url=URL)['access']['secondCheck'], access(program, ready=('False', 'Creating'), url=URL, urlRequiresAcr='gold')['access']['secondCheck']],
          [True, True, False, False, False])
    sc = named(docs, 'composition-detail-access-second-check')['spec']['widgetData']
    check('the sentence: a catalog message, muted and small', (sc.get('textKey'), sc.get('type'), sc.get('size'), sc.get('text')), ('app.compositions.access.second-check', 'secondary', 'small', 'Opening it asks for a second verification.'))
    check('stale: the address row (no button) and the alert', mounted(api='False', url=URL, plan='trial'), ['address', 'alert', 'meta'])
    check('url unrefreshed: the address row (no button) and the alert', mounted(api='True', url=URL, plan='trial', unrefreshedFields=['url']),
          ['address', 'alert', 'meta'])
    check('partial, address fresh: the address row and the plan, no alert',
          mounted(api='False', api_reason='ApiPartiallyResolved', url=URL, plan='trial', unrefreshedFields=['plan']),
          ['address', 'meta'])
    check('ended: nothing to open, and it says so', mounted(url=URL, plan='trial', expiresAt=PAST), ['meta', 'ended'])
    check('before the deadline: the address row, not the ended message', mounted(url=URL, plan='trial', expiresAt=FUTURE), ['address', 'meta'])
    check('no deadline: nothing is ever timed', [i for i in jq(items, access(program, url=URL, plan='team', expiresAt='')) if 'showUntil' in i or 'showFrom' in i], [])
    check('setting up: no address, the alert says so', mounted(ready=('False', 'Creating'), plan='trial'), ['alert', 'meta'])
    for kw in ({'url': URL, 'plan': 'trial'}, {'api': 'False', 'url': URL}, {'url': URL, 'expiresAt': PAST, 'plan': 'p'}):
        for item in jq(items, access(program, **kw)):  # as sent: every item, before the browser takes any away
            check('every item is declared', item['resourceRefId'] in declared, True)

    # The instant, from ONE cached result: either side of the deadline, to the millisecond, and in any viewer's zone.
    sent = jq(items, access(program, url=URL, plan='trial', expiresAt='2026-12-02T12:00:00Z'))
    data = access(program, url=URL, plan='trial', expiresAt='2026-12-02T12:00:00Z')['access']
    meta = named(docs, 'composition-detail-access-meta')
    meta_items = unwrap(next(t['expression'] for t in meta['spec']['widgetDataTemplate'] if t['forPath'] == 'items'))
    meta_sent = jq(meta_items, access(program, url=URL, plan='trial', expiresAt='2026-12-02T12:00:00Z'))
    for label, at, want_items, want_meta in [
            ('1 ms before', '2026-12-02T11:59:59.999+00:00', ['address', 'meta'], ['plan', 'when']),
            ('at the instant', '2026-12-02T12:00:00+00:00', ['meta', 'ended'], ['plan-ended', 'when-ended']),
            ('1 ms after', '2026-12-02T12:00:00.001+00:00', ['meta', 'ended'], ['plan-ended', 'when-ended'])]:
        now = datetime.fromisoformat(at)
        check(f'{label}: the card items', [i['resourceRefId'].removeprefix('composition-detail-access-') for i in timeswitch.resolve_tree(sent, now)], want_items)
        check(f'{label}: the plan and the date are the ones of that side of the deadline',
              [i['resourceRefId'].removeprefix('composition-detail-access-') for i in timeswitch.resolve_tree(meta_sent, now)], want_meta)
    check('the same either side in any zone: the deadline is a time, not a zone (the items carry the ISO instant only)',
          sorted({i.get('showUntil') or i.get('showFrom') for i in meta_sent}), ['2026-12-02T12:00:00Z'])
    check('no deadline: the plan alone, never timed', jq(meta_items, access(program, url=URL, plan='team', expiresAt='')),
          [{'resourceRefId': 'composition-detail-access-plan'}])
    check('no plan, a deadline: the date alone, both sides', [i['resourceRefId'].removeprefix('composition-detail-access-') for i in jq(meta_items, access(program, url=URL, expiresAt=FUTURE))], ['when', 'when-ended'])
    check('the plan is data, with braces and a backslash as they are (it is a message parameter, not text inside a token)',
          (access(program, url=URL, plan='a}b{c\\d')['access']['planName'], access(program, url=URL, plan='a}b{c\\d')['access']['planTitle']), ('a}b{c\\d', 'A}b{c\\d'))
    # THE WORDS ARE CATALOG MESSAGES, with the data as parameters; the date is a browser token the message takes whole.
    def widget_of(name):
        return named(docs, name)['spec']
    def params(name, key, **kw):
        tmpl = next(t['expression'] for t in widget_of(name)['widgetDataTemplate'] if t['forPath'] == key)
        return jq(unwrap(tmpl), {'access': access(program, **kw)['access']})
    for name, field, key in (('composition-detail-access-plan', 'label', 'app.compositions.access-plan.active'), ('composition-detail-access-plan-ended', 'label', 'app.compositions.access-plan.ended'),
                             ('composition-detail-access-when', 'text', 'app.compositions.access-when.ends'), ('composition-detail-access-when-ended', 'text', 'app.compositions.access-when.ended'),
                             ('composition-detail-access-open-default', 'label', 'app.compositions.access-open.label')):
        check(f'{name}: its {field} is a catalog message, the English beside it the fallback', widget_of(name)['widgetData'].get(field + 'Key'), key)
    check('the plan chip takes the plan, the ended one its title', (params('composition-detail-access-plan', 'labelParams', url=URL, plan='trial'), params('composition-detail-access-plan-ended', 'labelParams', url=URL, plan='trial')),
          ({'plan': 'trial'}, {'plan': 'Trial'}))
    check('the date lines take the date as a browser token', (params('composition-detail-access-when', 'textParams', url=URL, expiresAt='2026-12-02T12:00:00Z'), params('composition-detail-access-when-ended', 'textParams', url=URL, expiresAt='2026-12-02T12:00:00Z')),
          ({'when': '{moment:2026-12-02T12:00:00Z}'}, {'when': '{moment:2026-12-02T12:00:00Z}'}))
    # The RESTAction no longer reads jq `now` (the lint's own scanner, so the two cannot disagree).
    lint = importlib.util.spec_from_file_location('lintjq', os.path.join(HERE, 'lint-jq-time.py'))
    mod = importlib.util.module_from_spec(lint)
    lint.loader.exec_module(mod)
    check('composition-detail reads no jq `now`', [w for w, p in mod.programs(named(docs, 'composition-detail')) if mod.scan(p)[1]], [])
    ended = next((d for d in docs if d.get('metadata', {}).get('name') == 'composition-detail-access-ended'), None)
    check('the ended message is a widget, in the old words', ended and ended['spec']['widgetData']['text'], 'This has ended, so there’s nothing to open.')

    # THE ADDRESS IS ONE COPYABLE LINE (it was the button and a bare link, the same address twice). It is a Paragraph with
    # `copyable`, never a widget that links it, and the Button is beside it only when the gate passed.
    address = named(docs, 'composition-detail-access-address')
    ids = unwrap(next(t['expression'] for t in address['spec']['widgetDataTemplate'] if t['forPath'] == 'items'))
    row = lambda **kw: [i['resourceRefId'].removeprefix('composition-detail-access-') for i in jq(ids, access(program, **kw))]  # noqa: E731
    check('the address row is the address as text, with no Button (the Button is in the page header, once)', (row(url=URL), row(api='False', url=URL), row(url='http://x.example')), (['url'], ['url'], ['url']))
    # THE BUTTON IS IN THE HEADER, from portal.compositionRollout's address: the blueprint's own label is its own words, shown as written;
    # none gets "Open", a catalog message; and only an address that may be opened gets one.
    header = named(docs, 'composition-detail-actions')
    hdr_ids = unwrap(next(t['expression'] for t in header['spec']['widgetDataTemplate'] if t['forPath'] == 'items'))
    hdr = lambda **kw: [i['resourceRefId'].removeprefix('composition-detail-') for i in jq(hdr_ids, access(program, **kw))]  # noqa: E731
    check('the header: Open first on an open address (own label, or the default), none otherwise',
          (hdr(url=URL, urlLabel='Open your Krateo'), hdr(url=URL), hdr(api='False', url=URL), hdr(url='http://x.example'), hdr()),
          (['access-open', 'diagnose', 'sync-now', 'more'], ['access-open-default', 'diagnose', 'sync-now', 'more'], ['diagnose', 'sync-now', 'more'], ['diagnose', 'sync-now', 'more'], ['diagnose', 'sync-now', 'more']))
    # ONE RULE, TWO READERS: the Access card's `access` and the header's address say the same about whether an address opens, and which.
    for kw in (dict(url=URL), dict(url=URL, urlLabel='Go'), dict(api='False', url=URL), dict(url='http://x.example'), dict(url=URL, unrefreshedFields=['url']),
               dict(ready=DEGRADED_STATE, url=URL), dict(ready=('False', 'Creating'), url=URL), dict(ready=None, url=URL), dict(url=URL, api='False', api_reason='ApiPartiallyResolved')):
        out = access(program, **kw)
        addr = out['rollout']['address'] or {}
        check(f'the Access card and the header agree on whether it opens: {kw}', (bool(addr.get('open')), addr.get('url') if addr.get('open') else ''), (out['access']['open'], out['access']['url']))
        if addr.get('open'):
            check(f'and on the label: {kw}', addr['label'], out['access']['label'])
    own = widget_of('composition-detail-access-open')
    check('the blueprint\'s own label is a literal, never keyed', ('labelKey' in own['widgetData'], any(t['forPath'] == 'label' for t in own['widgetDataTemplate'])), (False, True))
    link = named(docs, 'composition-detail-access-url')
    check('the address is a copyable Paragraph', (link['kind'], link['spec']['widgetData'].get('copyable')), ('Paragraph', True))
    text = unwrap(next(t['expression'] for t in link['spec']['widgetDataTemplate'] if t['forPath'] == 'text'))
    check('the address line reads the gated url, else the plain one (a stale address can be copied, not opened)',
          (jq(text, {'access': {'url': URL, 'plainUrl': ''}}), jq(text, {'access': {'url': '', 'plainUrl': 'http://x.example'}})), (URL, 'http://x.example'))
    check('the bare-link, message, note and plain-address widgets are gone', [n for n in ('plain-url', 'message', 'note') if any(d.get('metadata', {}).get('name') == f'composition-detail-access-{n}' for d in docs)], [])

    # THE STATE, as a code: the Alert says the reason in the person's language, and a healthy card says nothing.
    def alert(**kw):
        a = timeswitch.resolve_tree(access(program, **kw)['access'], CLOCK['now'])
        return {'state': a['state'], 'params': a['messageParams']}
    state_cases = [
        ('healthy: no state, no key', {'url': URL, 'plan': 'trial'}, ('', '', {})),
        ('setting up', {'ready': ('False', 'Creating'), 'plan': 'trial'}, ('creating', 'app.compositions.access-message.creating', {})),
        ('paused', {'ready': ('True', 'ReconcilePaused'), 'url': URL}, ('paused', 'app.compositions.access-message.paused', {})),
        ('stale', {'api': 'False', 'url': URL}, ('stale', 'app.compositions.access-message.stale', {})),
        ('degraded and serving', {'ready': ('False', 'Degraded'), 'url': URL}, ('degraded', 'app.compositions.access-message.degraded', {})),
        ('unhealthy workloads', {'url': URL, 'workloadHealthy': False}, ('workloads', 'app.compositions.access-message.workloads', {})),
        ('not ready carries its reason, verbatim, as the parameter', {'ready': ('False', 'Unavailable'), 'url': URL}, ('not-ready', 'app.compositions.access-message.not-ready', {'reason': 'Unavailable'})),
        ('not https', {'url': 'http://acme.example'}, ('not-https', 'app.compositions.access-message.not-https', {})),
        ('unconfirmed', {'ready': ('Unknown', 'ZeroEvidence'), 'url': URL}, ('unconfirmed', 'app.compositions.access-message.unconfirmed', {})),
    ]
    for label, kw, want in state_cases:
        got = alert(**kw)
        check(f'state: {label}', (got['state'], got['params']), (want[0], want[2]))
    # `status.health`: an optional status convention for ANY composition (generic, nothing selfservice-specific). Absent or `{}` = healthy; `{ready:false, reason, message}`
    # = the child is not ready; it never carries ready:true, so it is read with `== false`. It is not the Ready condition: a composition can be Ready while its child is
    # down. The Ready cascade's own states win; health only speaks where the card would say nothing. The address and Open are unchanged.
    H_CREATING = {'ready': False, 'reason': 'Creating', 'message': 'child portal not ready: snowplow is not Ready'}
    H_OTHER = {'ready': False, 'reason': 'ChildDown', 'message': 'child portal not ready: authn is not Ready'}

    def acc(**kw):
        return access(program, **kw)['access']
    for label, extra in (('absent', {}), ('an empty object', {'health': {}}), ('ready:true (never sent, but never an alert)', {'health': {'ready': True}}),
                         ('ready as the string "false"', {'health': {'ready': 'false'}}), ('a reason with no ready', {'health': {'reason': 'Creating'}}),
                         ('not an object', {'health': 'down'}), ('null', {'health': None})):
        a = acc(url=URL, plan='trial', **extra)
        check(f'health {label}, Ready=True: no alert, nothing changes', (a['state'], a['message'], a['note'], a['open']), ('', '', '', True))
    a = acc(url=URL, plan='trial', health=H_CREATING)
    check('health Creating on a Ready composition: the "Still setting up" state, the child\'s message as the details, the address still opens',
          (a['state'], a['message'], a['note'], a['open'], a['url']), ('health-creating', 'Still setting up. Some parts may not respond yet.', H_CREATING['message'], True, URL))
    a = acc(url=URL, plan='trial', health=H_OTHER)
    check('health with another reason: the generic not-ready state, the child\'s message as the details, the address still opens',
          (a['state'], a['message'], a['note'], a['open']), ('health', 'Its platform reports it isn’t ready, so parts of it may not respond.', H_OTHER['message'], True))
    check('health with no message: the state, no details', (acc(url=URL, health={'ready': False})['state'], acc(url=URL, health={'ready': False})['note']), ('health', ''))
    # ONE ALERT: where the Ready condition (or the address) already says something, that is the card's state and health adds nothing.
    for label, kw, want in (('Ready=False/Creating', {'ready': ('False', 'Creating')}, 'creating'), ('Ready=False/Unavailable', {'ready': ('False', 'Unavailable')}, 'not-ready'),
                            ('paused', {'ready': ('True', 'ReconcilePaused')}, 'paused'), ('a stale address', {'api': 'False'}, 'stale'),
                            ('Degraded', {'ready': DEGRADED_STATE, 'ready_message': 'cache: 0 of 2 replicas ready'}, 'degraded')):
        a = acc(url=URL, plan='trial', health=H_OTHER, **kw)
        check(f'{label} with health down: the Ready cascade wins, one state', a['state'], want)
        check(f'{label} with health down: the card mounts ONE alert', mounted_with(access(program, url=URL, plan='trial', health=H_OTHER, **kw)).count('alert'), 1)
    check('Degraded with health down: the details are the Ready condition\'s message, not health\'s',
          acc(url=URL, ready=DEGRADED_STATE, ready_message='cache: 0 of 2 replicas ready', health=H_OTHER)['note'], 'cache: 0 of 2 replicas ready')
    check('health down with no address: the alert still shows (the card exists for the plan)', mounted_with(access(program, plan='trial', health=H_CREATING)), ['alert', 'meta'])
    check('health down on a ready address: the address row, the alert, the plan', mounted_with(access(program, url=URL, plan='trial', health=H_CREATING)), ['address', 'alert', 'meta'])
    # The Alert widget: its key per state and its kind.
    alert_w = named(docs, 'composition-detail-access-alert')
    k_expr = unwrap(next(t['expression'] for t in alert_w['spec']['widgetDataTemplate'] if t['forPath'] == 'titleKey'))
    t_expr = unwrap(next(t['expression'] for t in alert_w['spec']['widgetDataTemplate'] if t['forPath'] == 'type'))
    d_expr = unwrap(next(t['expression'] for t in alert_w['spec']['widgetDataTemplate'] if t['forPath'] == 'details'))
    for health, key, kind in ((H_CREATING, 'app.compositions.access-message.health-creating', 'info'), (H_OTHER, 'app.compositions.access-message.health', 'warning')):
        data = {'access': acc(url=URL, plan='trial', health=health)}
        check(f'the Alert for health {health["reason"]}: key, type, details', (jq(k_expr, data), jq(t_expr, data), jq(d_expr, data)), (key, kind, health['message']))
    check('state: the English message still says the same words as the key (the fallback)', access(program, ready=('False', 'Unavailable'), url=URL)['access']['message'], 'Unavailable. This address won’t work until it’s back.')
    alert_doc = named(docs, 'composition-detail-access-alert')
    key_expr = unwrap(next(t['expression'] for t in alert_doc['spec']['widgetDataTemplate'] if t['forPath'] == 'titleKey'))
    for label, kw, want in state_cases[1:]:
        shown = {'access': access(program, **kw)['access']}
        check(f'the Alert names the catalog key of its state: {label}', jq(key_expr, shown), want[1])
    type_expr = unwrap(next(t['expression'] for t in alert_doc['spec']['widgetDataTemplate'] if t['forPath'] == 'type'))
    check('the Alert is info while setting up and a warning otherwise', (jq(type_expr, {'access': {'state': 'creating'}}), jq(type_expr, {'access': {'state': 'stale'}})), ('info', 'warning'))
    note = unwrap(next(t['expression'] for t in alert_doc['spec']['widgetDataTemplate'] if t['forPath'] == 'details'))
    check('the chart\'s own message of a degraded composition is the Alert\'s details, verbatim', jq(note, access(program, ready=DEGRADED_STATE, ready_message='cache: 0 of 2 replicas ready', url=URL)), 'cache: 0 of 2 replicas ready')

    # The Button reads the gated url, never status.url.
    button = named(docs, 'composition-detail-access-open')
    actions = unwrap(next(t['expression'] for t in button['spec']['widgetDataTemplate'] if t['forPath'] == 'actions'))
    check('the Button opens the rollout address', jq(actions, {'rollout': {'address': {'url': URL}}})['navigate'][0]['path'], URL)
    check('the Button reads the gate, not the status', 'status' in actions, False)

    for line in failures:
        print(f'FAIL  {line}')
    print(f'{"FAILED" if failures else "ok"}: composition access ({len(failures)} failure(s))')
    return min(len(failures), 125)


if __name__ == '__main__':
    sys.exit(main())
