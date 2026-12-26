#!/usr/bin/env python3
"""
test-share-fresh-read: the share forms and "Finish sharing" read the composition AGAIN as the button is pressed, and write the reference from that read.

WHAT IT CHECKS, on the charts rendered from this tree, with SNOWPLOW'S OWN jq (as test-share-scale.py does):
  1. every RESTAction a `readFirst` names is a PLAIN READ: no step with another verb than GET, none with a payload or a body (a RESTAction that wrote would make the
     "read" a write the person never confirmed). A control: a copy with one POST step must be found.
  2. THE VERSION RULE (the iterator of the stage `fresh`, the one place it lives): the first served version of the kind that no definition lists as waiting to be
     removed; definitions unreadable: the label's version if it is served; else none. The cases: an old version waiting to be removed; nothing waiting; two kinds;
     the definitions unreadable with a served label; with a label that is not served; a kind that is not served at all.
  3. THE FOUR CHECKS of the form's readFirst, in order, on one pick and on two: all there and the same UID (all hold); unread (the unread sentence); gone (a definite 404,
     with the name); created again, same name (the last speaks); two picks, one created again (nothing is written for either: the check fails as a whole); the check that cannot
     be worked out does not hold.
  4. THE WRITE builds the reference from the read: the apiVersion and the UID are the ones of `.read.fresh`, not the ones the list carried.
Usage: test-share-fresh-read.py   Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
import importlib.util
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


os.environ.setdefault('LINT_JQ_TIME_REPO', REPO)
scale = _load('test_share_scale_for_fresh_read', 'test-share-scale.py')
jqtime = scale.jqtime

FAILED = 0
FRESH = {'settings-page': 'access-fresh-read', 'compositions-page': 'composition-fresh-read'}


def expect(label, got, want):
    global FAILED
    ok = got == want
    FAILED += 0 if ok else 1
    print(('[PASS] ' if ok else '[FAIL] ') + label + ('' if ok else f'\n        got {got!r}\n       want {want!r}'))


def strip(prog):
    p = prog.strip()
    return p[2:-1] if p.startswith('${') and p.endswith('}') else p


def walk(x):
    yield x
    if isinstance(x, dict):
        for v in x.values():
            yield from walk(v)
    elif isinstance(x, list):
        for v in x:
            yield from walk(v)


def non_reads(doc):
    """The steps of a RESTAction that are not a plain read."""
    bad = []
    for step in (doc.get('spec') or {}).get('api') or []:
        verb = (step.get('verb') or 'GET').upper()
        if verb != 'GET' or 'payload' in step or 'body' in step:
            bad.append(step.get('name'))
    return bad


def main():
    root = REPO
    docs = {c: jqtime.render(os.path.join(root, 'helm', c), []) for c in FRESH}
    runner = scale.Runner()
    run = lambda prog, x: runner.run(prog, x)

    # ---- 1. a readFirst names only plain reads
    named = {}
    for chart, ds in docs.items():
        for d in ds:
            for node in walk(d):
                if isinstance(node, str):
                    for m in re.finditer(r'resource=restactions&apiVersion=templates\.krateo\.io/v1&name=([a-z0-9-]+)&namespace=', node):
                        named.setdefault(m.group(1), set()).add(chart)
    expect('the RESTActions a readFirst names are the two fresh reads (one per chart)', sorted(named), sorted(FRESH.values()))
    ras = {}
    for chart, ds in docs.items():
        for d in ds:
            if d.get('kind') == 'RESTAction' and (d.get('metadata') or {}).get('name') in named:
                ras[d['metadata']['name']] = d
    expect('each of them is rendered by the chart that names it', sorted(ras), sorted(FRESH.values()))
    for name, d in sorted(ras.items()):
        expect(f'{name} is a plain read (no step with a verb other than GET, a payload or a body)', non_reads(d), [])
    control = copy.deepcopy(ras['access-fresh-read'])
    control['spec']['api'].append({'name': 'oops', 'verb': 'POST', 'path': '/x', 'payload': '{}'})
    expect('CONTROL: a copy with one POST step is found', non_reads(control), ['oops'])

    # ---- 2. the version rule
    ra = ras['access-fresh-read']
    stage = {s['name']: s for s in ra['spec']['api']}
    iterator = strip(stage['fresh']['dependsOn']['iterator'])
    crd = lambda plural, served, stored: {'plural': plural, 'served': served, 'stored': stored}

    def pick(name, plural='orders'):
        return {'name': name, 'ns': 'ns1', 'plural': plural}

    def _unused(case):
        out = run(iterator, case)
        return out.get('outputs', out) if 'error' not in out else out

    def one(case):
        o = run(iterator, case)
        return o['outputs'][0] if 'outputs' in o else o
    def one_with(prog, case):
        o = run(prog, case)
        return o['outputs'][0] if 'outputs' in o else o
    lab = lambda name, v: {'name': name, 'ns': 'ns1', 'label': v}
    expect('old version waiting to be removed is passed over', [(i['name'], i['version']) for i in one({'picks': [pick('a')], 'crd': [crd('orders', ['v1-0-0', 'v1-1-0'], 'v1-1-0')], 'defs': [{'resource': 'orders', 'version': 'v1-0-0'}], 'label': [lab('a', 'v1-0-0')]})], [('a', 'v1-1-0')])
    expect('nothing waiting: the first served version', [i['version'] for i in one({'picks': [pick('a')], 'crd': [crd('orders', ['v1-0-0', 'v1-1-0'], 'v1-1-0')], 'defs': [], 'label': [lab('a', 'v1-1-0')]})], ['v1-0-0'])
    expect('a waiting version of ANOTHER kind does not count', [i['version'] for i in one({'picks': [pick('a')], 'crd': [crd('orders', ['v1-0-0', 'v1-1-0'], 'v1-1-0')], 'defs': [{'resource': 'others', 'version': 'v1-0-0'}], 'label': [lab('a', 'v1-1-0')]})], ['v1-0-0'])
    expect('two kinds, each by its own rule', sorted((i['plural'], i['version']) for i in one({'picks': [pick('a'), pick('b', 'carts')], 'crd': [crd('orders', ['v1', 'v2'], 'v2'), crd('carts', ['v3'], 'v3')], 'defs': [{'resource': 'orders', 'version': 'v1'}], 'label': [lab('a', 'v2'), lab('b', 'v3')]})), [('carts', 'v3'), ('orders', 'v2')])
    expect('definitions unreadable: the label version, if served', [i['version'] for i in one({'picks': [pick('a')], 'crd': [crd('orders', ['v1', 'v2'], 'v2')], 'defs': [], 'defsError': {'code': 403}, 'label': [lab('a', 'v2')]})], ['v2'])
    expect('definitions unreadable and the label version not served: no version (the pick is then unread: the write stops)', one({'picks': [pick('a')], 'crd': [crd('orders', ['v2'], 'v2')], 'defs': [], 'defsError': {'code': 403}, 'label': [lab('a', 'v1')]}), [])
    labels = strip(stage['label']['dependsOn']['iterator'])
    expect('the label is read through a SERVED version, also when the stored one is not served (core-provider keeps a "vacuum" version for storage only)', [i['version'] for i in one_with(labels, {'picks': [pick('a')], 'crd': [crd('orders', ['v1-0-0', 'v1-1-0'], 'vacuum')], 'defs': []})], ['v1-0-0'])
    expect('a kind with no served version: none', one({'picks': [pick('a')], 'crd': [crd('orders', [], '')], 'defs': [], 'label': []}), [])

    # ---- 3. the four checks of the Access page's form
    form = next(d for d in docs['settings-page'] if d.get('kind') == 'Form' and d['metadata']['name'] == 'access-share')
    action = form['spec']['widgetData']['actions']['rest'][0]
    rf = action['readFirst']
    expect('the form reads once, through the settings chart\'s RESTAction', [r['name'] for r in rf['reads']], ['fresh'])
    expect('four checks, in order, each with its own key (the unread sentence twice: no answer, a pick that could not be read)', [c['messageKey'] for c in rf['mustHold']], ['app.common.read-first.unread', 'app.common.read-first.unread', 'app.common.read-first.gone', 'app.common.read-first.recreated'])
    token = lambda name, uid, av='composition.krateo.io/v1-1-0': f'{av}|Orders|orders|ns1|{name}|{uid}'
    item = lambda name, uid, av='composition.krateo.io/v1-1-0': {'name': name, 'ns': 'ns1', 'kind': 'Orders', 'uid': uid, 'apiVersion': av}
    ref = lambda n: {'name': n, 'ns': 'ns1', 'plural': 'orders'}
    ans = lambda items, gone=(), unread=(): {'items': items, 'gone': [ref(n) for n in gone], 'unread': [ref(n) for n in unread]}
    ev = lambda i, key, picks, status: run(strip(rf['mustHold'][i][key] if key == 'that' else rf['mustHold'][i]['messageParams']['name']), {'json': {'compositions': picks}, 'read': {'fresh': {'status': status}}})['outputs']
    holds = lambda i, picks, status: ev(i, 'that', picks, status)
    param = lambda i, picks, status: ev(i, 'name', picks, status)
    # (label, picks, answer, a, b, c, d): which of the four checks hold
    T = True; F = False
    cases = [
        ('one pick, same UID', [token('a', 'u1')], ans([item('a', 'u1')]), T, T, T, T),
        ('one pick, the version ended and the list named it: the read has the new one, same UID', [token('a', 'u1', 'composition.krateo.io/v1-0-0')], ans([item('a', 'u1')]), T, T, T, T),
        ('one pick, definitely gone (404)', [token('a', 'u1')], ans([], gone=['a']), T, T, F, T),
        ('one pick, could not be read (403, 5xx, time limit)', [token('a', 'u1')], ans([], unread=['a']), T, F, T, F),
        ('one pick, created again (another UID)', [token('a', 'u1')], ans([item('a', 'u2')]), T, T, T, F),
        ('two picks, one created again: the check fails as a whole', [token('a', 'u1'), token('b', 'u2')], ans([item('a', 'u1'), item('b', 'u9')]), T, T, T, F),
        ('two picks, one gone, one read', [token('a', 'u1'), token('b', 'u2')], ans([item('a', 'u1')], gone=['b']), T, T, F, T),
        ('two picks, one gone, one unread: unread comes first', [token('a', 'u1'), token('b', 'u2')], ans([], gone=['b'], unread=['a']), T, F, F, F),
        ('the read found it twice: not exactly one', [token('a', 'u1')], ans([item('a', 'u1'), item('a', 'u1')]), T, T, T, F),
    ]
    for label, picks, status, *want in cases:
        for i, (w, nm) in enumerate(zip(want, ('a (the answer is there)', 'b (nothing unread)', 'c (nothing gone)', 'd (same UID)'))):
            if i == 3 and not (want[0] and want[1] and want[2]):
                continue   # d only matters once a, b and c hold
            expect(f'check {nm}: {label}', holds(i if i < 3 else 3, picks, status), [w])
    expect('check a: no answer at all (a read that gave nothing usable) stops with the unread sentence', holds(0, [token('a', 'u1')], {}), [False])
    expect('check a: the answer of the OLD shape (errors, no gone/unread) stops too', holds(0, [token('a', 'u1')], {'items': [item('a', 'u1')], 'errors': []}), [False])
    expect('the unread check names the pick that could not be read', param(1, [token('a', 'u1'), token('b', 'u2')], ans([item('a', 'u1')], unread=['b'])), ['b'])
    expect('the gone check names the pick that is gone', param(2, [token('a', 'u1'), token('b', 'u2')], ans([item('a', 'u1')], gone=['b'])), ['b'])
    expect('the UID check names the composition that was created again', param(3, [token('a', 'u1'), token('b', 'u2')], ans([item('a', 'u1'), item('b', 'u9')])), ['b'])
    # the path asks for the picks the form carries
    got = run(strip(rf['reads'][0]['path']), {'json': {'compositions': [token('a', 'u1'), token('b', 'u2')]}})['outputs'][0]
    ok = got.startswith('/call?resource=restactions&apiVersion=templates.krateo.io/v1&name=access-fresh-read&namespace=') and 'extras=' in got
    expect('the read is a GET on /call for the settings chart\'s RESTAction', ok, True)
    extras = json.loads(__import__('urllib.parse', fromlist=['x']).unquote(got.split('extras=')[1]))
    expect('the extras carry name, namespace and plural of each pick', extras, {'picks': [{'name': 'a', 'ns': 'ns1', 'plural': 'orders'}, {'name': 'b', 'ns': 'ns1', 'plural': 'orders'}]})
    expect('a form with nothing picked (a whole blueprint) reads nothing in particular and holds', tuple(holds(i, [], ans([])) for i in (0, 1, 2, 3)), ([True], [True], [True], [True]))

    # ---- 4. the write builds the reference from the read
    for op in action['ops']:
        if op.get('resourceRefId') in ('create-role', 'create-rolebinding') and (op.get('when') or '') != '${ .json.scope == "kind" }':
            over = {o['name']: o['value'] for o in op['payloadToOverride']}
            out = run(strip(over['metadata.ownerReferences']), {'json': {'compositions': token('a', 'u1', 'composition.krateo.io/v1-0-0'), 'subjectKind': 'User', 'subjectName': 'alice'}, 'read': {'fresh': {'status': ans([item('a', 'u1')])}}})
            expect(f'{op["resourceRefId"]}: the reference carries the version and the UID of the READ, not the list\'s',
                   out.get('outputs'), [[{'apiVersion': 'composition.krateo.io/v1-1-0', 'kind': 'Orders', 'name': 'a', 'uid': 'u1'}]])
    # ---- 5. the final filter: {items, gone, unread}, no error text; and the REAL answer of GET /call
    final = strip(ras['access-fresh-read']['spec']['filter'])
    fx = os.path.join(root, 'scripts', 'fixtures', 'share-fresh-read')
    real = json.load(open(os.path.join(fx, 'real-get-call-answer.json')))
    st = json.load(open(os.path.join(fx, 'real-statuses.json')))
    fi = lambda name, uid='u1', ns='ns1': {'name': name, 'ns': ns, 'uid': uid, 'apiVersion': 'composition.krateo.io/v1-1-0', 'kind': 'Orders'}
    P = lambda name, ns='ns1': {'name': name, 'ns': ns, 'plural': 'orders'}
    sel = lambda d: (sorted(x['name'] for x in d['items']), sorted(x['name'] for x in d['gone']), sorted(x['name'] for x in d['unread']))
    fin = lambda d: one_with(final, d)
    base = {'picks': [P('a'), P('b')]}
    r = fin({**base, 'fresh': [fi('a'), {'name': None, 'ns': None, 'uid': None, 'apiVersion': None, 'kind': None}], 'freshError': [st['notFound'] | {'details': {**st['notFound']['details'], 'name': 'b'}}], 'labelError': []})
    expect('a definite 404 for exactly its name and kind: gone', sel(r), (['a'], ['b'], []))
    expect('the answer has items, gone and unread and nothing else (no error text leaves the RESTAction)', sorted(r), ['gone', 'items', 'unread'])
    for label, extra in (('403 on the composition', {'freshError': [st['forbiddenGet'] | {'details': {**st['forbiddenGet']['details'], 'name': 'b'}}]}),
                         ('500 on the composition', {'freshError': [{'kind': 'Status', 'code': 500, 'details': {'kind': 'orders', 'name': 'b'}, 'message': 'internal error SENTINEL'}]}),
                         ('a transport error string', {'freshError': ['dial tcp 10.0.0.1:443: i/o timeout SENTINEL']}),
                         ('the CRD list refused', {'crdError': [st['forbiddenDefs']]})):
        r = fin({**base, 'fresh': [fi('a')], **extra})
        expect(f'{label}: unread, never gone', (sel(r)[1], 'b' in sel(r)[2]), ([], True))
        expect(f'{label}: no error text in the answer', 'SENTINEL' not in json.dumps(r) and 'forbidden' not in json.dumps(r), True)
    r = fin({'picks': [P('a', 'ns1'), P('a', 'ns2')], 'fresh': [fi('a')], 'freshError': [st['notFound'] | {'details': {**st['notFound']['details'], 'name': 'a'}}]})
    expect('the same name in two namespaces: a 404 cannot be assigned, so unread, never gone', (sel(r)[1], [(x['ns']) for x in r['unread']]), ([], ['ns2']))
    r = fin({**base, 'fresh': [fi('a')], 'freshError': [{'kind': 'Status', 'code': 404, 'message': 'the server could not find the requested resource'}]})
    expect('a 404 with no name (an unserved version, not a missing object): unread', (sel(r)[1], sel(r)[2]), ([], ['b']))
    r = fin({**base, 'fresh': [fi('a'), fi('b')], 'freshError': []})
    expect('both read: nothing gone, nothing unread', sel(r), (['a', 'b'], [], []))
    # the real answer, as the browser gets it
    for who in ('sh1', 'nc1'):
        a = real[who]['answer']
        expect(f'REAL answer ({who}): the filter result is under .status', sorted(a['status']), ['gone', 'items', 'unread'])
        wrong = run('.read.fresh.items', {'read': {'fresh': a}})['outputs']
        expect(f'CONTROL ({who}): the old path .read.fresh.items is null with the real answer (red for the old check)', wrong, [None])
    sh1 = real['sh1']['answer']['status']
    picks = [f'composition.krateo.io/v1-0-0|Orders|orders|{x["ns"]}|{x["name"]}|uid-order-a' for x in real['sh1']['extras']['picks']]
    expect('REAL answer (sh1): check b stops it (a pick of the other namespace could not be read)', holds(1, picks, sh1), [False])
    expect('REAL answer (sh1): it names that pick', param(1, picks, sh1), ['order-a'])
    nc1 = real['nc1']['answer']['status']
    expect('REAL answer (nc1, no right on the composition): the unread sentence, not "gone"', (holds(1, picks[:1], nc1), holds(2, picks[:1], nc1)), ([False], [True]))
    gone_only = dict(sh1, unread=[])
    expect('REAL answer shape with only the deleted one left: the gone sentence, with its name', (holds(2, picks[:2], gone_only), param(2, picks[:2], gone_only)), ([False], ['order-b']))
    print(f'\n{FAILED} failure(s)')
    sys.exit(FAILED)


if __name__ == '__main__':
    main()
