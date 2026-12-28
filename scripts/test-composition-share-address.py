#!/usr/bin/env python3
"""A composition's bare address (/compositions/{namespace}/{name}, no ?apiVersion&kind) finds its kind from what the person can read.

A person whose only right on a composition is a share (`get` by name, no right on its CompositionDefinition) has no `crds`, so the page searched no kind
and said "doesn't exist, or you can't read it" although the composition was theirs. A link from the list carries the kind and always worked; a bare address
(a bookmark, a typed or forwarded one) did not. Now, only for an address WITHOUT a hint and only when the first reads (definitions, the kind a link names)
found nothing, the RESTAction reads the API's own discovery (every kind composition.krateo.io serves, as the list does) and asks, per kind the caller's
definitions did not already name, the same two reads as before (list under the caller's access, get by name). What it finds:

  one or more kinds  `choose`: the page offers one link per kind, each with its ?apiVersion&kind (the same kind in several versions is one);
  nothing, a read failed (definitions, either first read, or any discovery or fallback read; a 404 "kind not served" is not a failure)  `notChecked`: it
                     could not be checked, and it says so with Retry, before "doesn't exist" (which would be a guess);
  nothing, no read failed  the states there were (`gone`, `unreadable`, `notKnown`), unchanged.

Usage: test-composition-share-address.py. Needs helm and jq. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(positionals=0)
import importlib.util, json, os

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


import subprocess, tempfile
import yaml

CHART = os.path.join(REPO, 'helm', 'compositions-page')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', chart, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy, '--set', 'namespace=krateo-compositions'], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def named(docs, name, kind):
    for d in docs:
        if d.get('metadata', {}).get('name') == name and d.get('kind') == kind:
            return d
    raise AssertionError(f'{name} not in the rendered chart')


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run(['jq', '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


docs = render(CHART)
det = named(docs, 'composition-detail', 'RESTAction')['spec']
stages = {s['name']: s for s in det['api']}
fails = []


def expect(what, got, want):
    if got != want:
        fails.append(f'{what}: got {got!r}, want {want!r}')


GROUP = 'composition.krateo.io'
AV = f'{GROUP}/v1-0-0'


def comp(kind='Orders', av=AV, name='redi', ns='ns'):
    return {'apiVersion': av, 'kind': kind, 'metadata': {'name': name, 'namespace': ns, 'uid': 'u-' + kind},
            'status': {'conditions': [{'type': 'Ready', 'status': 'True', 'reason': 'Available'}]}}


ROOT = {'name': 'redi', 'namespace': 'ns', 'crds': [], 'found': [], 'foundShared': []}
NOTSERVED = [{'code': 404, 'reason': 'NotFound'}]
BOOM = [{'code': 500, 'reason': 'InternalError'}]
MAY_NOTHING = [{'verb': 'list', 'group': GROUP, 'resource': 'x', 'namespace': 'ns', 'allowed': False}]


def state(extra):
    out = jq(det['filter'], {**ROOT, **extra})
    return {'kind': out['detail'].get('kind'), 'gone': out['gone'], 'unreadable': out['unreadable'], 'notKnown': out['notKnown'],
            'notChecked': out.get('notChecked'), 'partial': out.get('partial'), 'choose': [(c['kind'], c['route']) for c in (out.get('choose') or [])]}


# ---- the stages exist, in an order that states it
for name in ('fbVersions', 'fbKinds', 'fbFound', 'fbFoundShared'):
    expect(f'stage {name} exists', name in stages, True)
if all(n in stages for n in ('fbVersions', 'fbKinds', 'fbFound', 'fbFoundShared')):
    expect('fbVersions waits on the first reads', stages['fbVersions']['dependsOn']['name'], 'foundShared')
    expect('fbKinds reads the versions', stages['fbKinds']['dependsOn']['name'], 'fbVersions')
    expect('fbFound reads the kinds', stages['fbFound']['dependsOn']['name'], 'fbKinds')
    expect('fbFoundShared waits on fbFound', stages['fbFoundShared']['dependsOn']['name'], 'fbFound')
    gate = stages['fbVersions']['dependsOn']['iterator']
    one = lambda extra: len(jq(gate, {**ROOT, **extra}))
    expect('GATE no hint, nothing found: the discovery is read, once', one({}), 1)
    expect('GATE a hint (apiVersion and kind): no call', one({'apiVersion': AV, 'kind': 'Orders'}), 0)
    expect('GATE a hint (apiVersion alone): no call', one({'apiVersion': AV}), 0)
    expect('GATE a hint (plural alone): no call', one({'plural': 'orders'}), 0)
    expect('GATE a composition was found: no call', one({'found': [comp()]}), 0)
    expect('GATE a composition was found by name: no call', one({'foundShared': [comp()]}), 0)
    expect('GATE no name: no call', one({'name': ''}), 0)
    expect('GATE no namespace: no call', one({'namespace': ''}), 0)
    expect('GATE the definitions were read (crds), still nothing found: the discovery is read too (a kind with no listable definition)',
            one({'crds': [{'plural': 'orders', 'version': 'v1-0-0', 'kind': 'Orders', 'group': GROUP}]}), 1)
    # the per-kind reads: one per kind not already searched, in the highest version served
    kinds = [[{'plural': 'orders', 'kind': 'Orders', 'version': 'v1-0-0'}, {'plural': 'vclusters', 'kind': 'Vcluster', 'version': 'v0-2-0'}],
             [{'plural': 'orders', 'kind': 'Orders', 'version': 'v1-10-0'}, {'plural': 'orders', 'kind': 'Orders', 'version': 'v1-9-0'}]]
    for step in ('fbFound', 'fbFoundShared'):
        it = stages[step]['dependsOn']['iterator']
        got = sorted((t['plural'], t['version']) for t in jq(it, {**ROOT, 'fbKinds': kinds}))
        expect(f'{step}: one read per kind, the highest version (v1-10-0 after v1-9-0)', got, [('orders', 'v1-10-0'), ('vclusters', 'v0-2-0')])
        got = sorted(t['plural'] for t in jq(it, {**ROOT, 'fbKinds': kinds, 'crds': [{'plural': 'orders', 'version': 'v1-0-0'}]}))
        expect(f'{step}: a kind the definitions already named is not read again', got, ['vclusters'])
        expect(f'{step}: a plural that is not a plain word is never put in a path',
               jq(it, {**ROOT, 'fbKinds': [[{'plural': '../x', 'kind': 'X', 'version': 'v1'}]]}), [])
    for step, verb in (('fbFound', 'list'), ('fbFoundShared', 'get')):
        expect(f'{step}: the caller\'s own access decides ({verb})', stages[step]['userAccessFilter']['verb'], verb)
        expect(f'{step}: the namespace is selected again in the filter (an iterator over lists of one kind may become one list over the cluster)',
               'namespace' in stages[step]['filter'] and '.metadata.namespace == $ns' in stages[step]['filter'], True)
        expect(f'{step}: a failed read is kept apart, not swallowed', (stages[step]['continueOnError'], stages[step]['errorKey']), (True, step + 'Error'))

# ---- what the page is told
share_one = {'fbFoundShared': [comp()]}
s = state(share_one)
expect('SHARE-ONLY: the composition is found by its bare address: a choice of one kind, nothing said to be gone or unknown',
       (s['choose'], s['gone'], s['unreadable'], s['notKnown'], s['notChecked']),
       ([('Orders', '/compositions/ns/redi?apiVersion=composition.krateo.io%2Fv1-0-0&kind=Orders')], False, False, False, False))
s = state({'fbFoundShared': [comp(), comp('Vcluster', 'composition.krateo.io/v0-2-0')], 'fbFound': [comp()]})
expect('TWO KINDS of this name: both are offered, once each (the list and the get read the same one)',
       sorted(c[0] for c in s['choose']), ['Orders', 'Vcluster'])
s = state({'fbFoundShared': [comp(av='composition.krateo.io/v1-0-0'), comp(av='composition.krateo.io/v1-1-0')]})
expect('ONE KIND in two versions: one link', [c[0] for c in s['choose']], ['Orders'])
s = state({'fbFoundShared': [comp(name='other')]})
expect('another name in the fallback: not this composition', (s['choose'], s['notKnown']), ([], True))
s = state({'fbFoundShared': [comp(ns='elsewhere')]})
expect('another namespace in the fallback: not this composition (the namespace is selected again)', (s['choose'], s['notKnown']), ([], True))
s = state({'fbFoundShared': [], 'mayGet': MAY_NOTHING})
expect('NOTHING found, no read failed, rights refused: unreadable, as before', (s['unreadable'], s['notChecked'], s['choose']), (True, False, []))
s = state({})
expect('NOTHING found, no read failed, nothing known: "doesn\'t exist, or you can\'t read it", as before', (s['notKnown'], s['notChecked'], s['gone']), (True, False, False))
for key in ('fbVersionsError', 'fbKindsError', 'fbFoundError', 'fbFoundSharedError', 'crdsError', 'foundError', 'foundSharedError'):
    s = state({key: BOOM})
    expect(f'{key} failed and nothing found: it could not be checked, not "doesn\'t exist"', (s['notChecked'], s['notKnown'], s['gone'], s['unreadable']), (True, False, False, False))
s = state({'fbFoundError': NOTSERVED})
expect('a 404 on a kind (not served) is not a failed read', (s['notChecked'], s['notKnown']), (False, True))
s = state({'fbFoundShared': [comp()]})
expect('found and everything read: not partial', s['partial'], False)
s = state({'fbFoundError': NOTSERVED, 'fbFoundShared': [comp()]})
expect('found, one kind not served: not partial', s['partial'], False)
s = state({'fbFoundError': BOOM, 'fbFoundShared': [comp()]})
expect('found although a read failed: partial', s['partial'], True)
expect('SOMETHING found although another kind failed: it is shown', (s['choose'], s['notChecked']), ([('Orders', '/compositions/ns/redi?apiVersion=composition.krateo.io%2Fv1-0-0&kind=Orders')], False))
s = state({'found': [comp()], 'fbFoundShared': [comp('Vcluster', 'composition.krateo.io/v0-2-0')]})
expect('the first reads found it: the page is the composition, no choice', (s['kind'], s['choose']), ('Orders', []))
s = state({'foundError': BOOM, 'found': [comp()]})
expect('found although a read failed: the composition, not "could not be checked"', (s['kind'], s['notChecked']), ('Orders', False))
CRDS = [{'plural': 'orders', 'version': 'v1-0-0', 'kind': 'Orders', 'group': GROUP, 'cdName': 'a', 'cdNamespace': 'ns'}]
MAY_ALL = [{'verb': 'list', 'group': GROUP, 'resource': 'x', 'namespace': 'ns', 'allowed': True}]
s = state({'crds': CRDS, 'mayGet': MAY_ALL})
expect('definition readable, nothing found, nothing failed: gone, as before', (s['gone'], s['choose'], s['notChecked']), (True, [], False))
s = state({'crds': CRDS, 'mayGet': MAY_ALL, 'apiVersion': AV, 'kind': 'NoSuchKind', 'fbFoundShared': [comp()]})
expect('a hint names a kind that matches none: gone, the fallback is never consulted', (s['gone'], s['choose']), (True, []))
s = state({'apiVersion': AV, 'kind': 'NoSuchKind', 'crdsError': BOOM})
expect('a hint and a failed read, nothing found: as before (notKnown), the Retry is for a bare address', (s['notKnown'], s['notChecked']), (True, False))
s = state({'apiVersion': AV, 'kind': 'Orders', 'fbFoundShared': [comp()]})
expect('a hint is present: no choice, whatever the fallback holds', s['choose'], [])

# ---- the page: a choice and a "could not be checked" each get a card, and the header and body step aside as they do for gone
def page_checks():
    flex = named(docs, 'page-composition-detail', 'Flex')['spec']
    items = next(t for t in flex['widgetDataTemplate'] if t['forPath'] == 'items')['expression']
    refs = {r['id'] for r in flex['resourcesRefs']['items']}
    for flag in ('choose', 'notChecked'):
        out = jq(items.strip()[2:-1], {flag: ([{}] if flag == 'choose' else True)}) if items.strip().startswith('${') else None
        expect(f'page: {flag} shows the header and the gone-family card, not the body', [i['resourceRefId'] for i in (out or [])], ['composition-detail-page-header', 'composition-detail-gone'])
    expect('page: the gone card is mounted', 'composition-detail-gone' in refs, True)
    txt = named(docs, 'composition-detail-gone', 'Paragraph')['spec']['widgetDataTemplate'][0]['expression']
    tk = lambda extra: jq(txt.strip()[2:-1], extra)
    expect('text: choose asks which (existing key)', tk({'choose': [{}]}), 'app.compositions.status.which')
    par = next(t for t in named(docs, 'composition-detail-gone', 'Paragraph')['spec']['widgetDataTemplate'] if t['forPath'] == 'textParams')['expression']
    for n in (1, 2):
        expect(f'text: {n} kind(s) found, one pick: "Which one?"', jq(par.strip()[2:-1], {'choose': [{}] * n}), {'count': 1})
    expect('text: gone is untouched', tk({'gone': True}), 'app.compositions.detail.gone')
    expect('text: notKnown is untouched', tk({'notKnown': True}), 'app.compositions.detail.not-known')
    card = named(docs, 'card-composition-detail-gone', 'Card')['spec']
    mount = [t['expression'] for t in card['widgetDataTemplate'] if t['forPath'] == 'items'][-1].strip()[2:-1]
    ids = lambda extra: [i['resourceRefId'] for i in jq(mount, extra)]
    expect('card: notChecked mounts its sentence and the Retry, not the gone sentence', ids({'notChecked': True}), ['paragraph-composition-detail-unchecked', 'button-composition-detail-gone-retry'])
    expect('card: one kind and everything read: the button that opens it, no question', ids({'choose': [{}]}), ['button-composition-detail-open'])
    expect('card: two kinds mount the heading and the list of kinds', ids({'choose': [{}, {}]}), ['paragraph-composition-detail-gone', 'listy-composition-detail-choose'])
    expect('card: one kind but a read failed: the choice stays, and says not everything could be read, with Retry', ids({'choose': [{}], 'partial': True}),
           ['paragraph-composition-detail-gone', 'listy-composition-detail-choose', 'paragraph-composition-detail-unchecked', 'button-composition-detail-gone-retry'])
    opened = named(docs, 'composition-detail-open', 'Button')['spec']
    expect('open: an existing key, written out', opened['widgetData']['labelKey'], 'app.compositions.cards.open')
    path = next(t for t in opened['widgetDataTemplate'] if t['forPath'] == 'actions.navigate[0].path')['expression']
    expect('open: goes to the route composition-detail found', jq(path.strip()[2:-1], {'choose': [{'route': '/compositions/ns/redi?apiVersion=a&kind=Orders'}]}), '/compositions/ns/redi?apiVersion=a&kind=Orders')
    expect('card: gone mounts the sentence only', ids({'gone': True}), ['paragraph-composition-detail-gone'])
    unchecked = named(docs, 'composition-detail-unchecked', 'Paragraph')['spec']['widgetData']
    expect('unchecked: an existing key, written out', unchecked['textKey'], 'app.common.widget-renderer.part-not-loaded')
    retry = named(docs, 'composition-detail-gone-retry', 'Button')['spec']['widgetData']
    expect('retry: an existing key, written out', retry['labelKey'], 'app.common.action.retry')
    expect('card: may hold paragraphs, the list of kinds and the retry button',
           sorted(card['widgetData']['allowedResources']), ['buttons', 'listies', 'paragraphs'])


try:
    page_checks()
except Exception as e:  # a widget the chart does not render (the chart before this behaviour): a failure to report, not a crash that hides the others
    fails.append(f'page: the checks could not run: {type(e).__name__}: {str(e)[:200]}')

if __name__ == '__main__':
    for f in fails:
        print(f'FAIL  {f}')
    n = len(fails)
    print(f'{"FAILED" if n else "ok"}: a bare composition address finds its kind ({n} failure(s))')
    raise SystemExit(1 if n else 0)
