#!/usr/bin/env python3
"""Did the page READ the compositions? One value (portal.compositionsRead, _composition-stages.tpl) answers it for every page.

The compositions are read twice: the list as the caller (crds, allCompositions) and by name what only `get` reaches (sharedVersions, sharedKinds,
sharedCompositions). Each page used to look at one or two of those five error keys, so when the by-name twin failed the rows held only by name
vanished and, with nothing else, the page said "none". portal.compositionsRead returns {state: ok | partial | failed, errors, cause, slug}:
failed = no row found and a read failed (the page must say it could not read, never "none"); partial = rows found and a read failed.
For the by-name twin an answer that is only a 404 is a kind that is not served, not a failure.

This runs the chart's own jq of the compositions list and the dashboard's returning, pinned, layout and guide RESTActions with each error key set,
each with its control (the same input with no error, and with a 404). CHART_DIR variables run the same cases over another tree.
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
JQ = os.environ.get('JQ', 'jq')
CHARTS = {c: os.environ.get(c.upper().replace('-', '_') + '_DIR', os.path.join(REPO, 'helm', c)) for c in ('portal', 'dashboard-page', 'compositions-page', 'search-page', 'observability-page')}
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: got {got!r}, want {want!r}')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHARTS[chart], copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy, '--set', 'namespace=krateo-compositions'], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def named(docs, name, kind='RESTAction'):
    for d in docs:
        if d.get('metadata', {}).get('name') == name and d.get('kind') == kind:
            return d['spec']
    raise AssertionError(f'{name} not in the rendered chart')


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()[:600]}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


GROUP = 'composition.krateo.io'
S503 = [{'code': 503, 'message': 'unavailable'}]
S403 = [{'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}]
S404 = [{'code': 404, 'reason': 'NotFound', 'message': 'not found'}]
row = lambda name: {'uid': 'u-' + name, 'name': name, 'ns': 'a', 'ts': '2026-11-04T10:00:00Z', 'kind': 'K', 'av': f'{GROUP}/v1-0-0', 'lv': '',
                    'cd': 'bp', 'cdNs': 'ns-bp', 'conditions': [{'type': 'Ready', 'status': 'True'}]}
KEYS = ['crdsError', 'allCompositionsError', 'sharedVersionsError', 'sharedKindsError', 'sharedCompositionsError']
TWIN = KEYS[2:]

portal = render('portal')
dash = render('dashboard-page')
LIST = named(portal, 'compositions-list')['filter']
RETURNING = named(dash, 'dashboard-returning')['filter']
PINNED = named(dash, 'dashboard-pinned')['filter']
LAYOUT = named(dash, 'dashboard-layout')['filter']
page = render('compositions-page')
PAGE_ITEMS = next(x['expression'] for x in named(page, 'page-compositions', 'Flex')['widgetDataTemplate'] if x['forPath'] == 'items')

# 1. The compositions list: readState, failed, readError.
def lst(rows=(), shared=(), **err):
    d = {'allCompositions': list(rows), 'sharedCompositions': list(shared), 'cds': [], 'targets': [], 'status': 'all'}
    d.update(err)
    o = jq(LIST, d)
    return (o['readState'], o['failed'], bool(o['readError']))


def lst_out(rows=(), **err):
    d = {'allCompositions': list(rows), 'sharedCompositions': [], 'cds': [], 'targets': [], 'status': 'all'}
    d.update(err)
    return jq(LIST, d)


check('list control: rows, no error', lst([row('x')]), ('ok', False, False))
check('list control: nothing found, no error: "none" is true', lst(), ('ok', False, False))
for k in KEYS:
    check(f'list: nothing found and {k} failed: it could not read', lst(**{k: S503}), ('failed', True, True))
    check(f'list: rows found and {k} failed: a part', lst([row('x')], **{k: S503}), ('partial', False, True))
for k in KEYS:
    # a stage that ran with nothing to do leaves an empty list, one that never started leaves no key: neither is a failed read
    check(f'list control: {k} an empty list (a stage with nothing to do) is no error', lst([row('x')], **{k: []}), ('ok', False, False))
    check(f'list control: nothing found and {k} an empty list: "none" is true', lst(**{k: []}), ('ok', False, False))
for k in TWIN:
    check(f'list control: nothing found and {k} answered only 404 (a kind not served): "none"', lst(**{k: S404}), ('ok', False, False))
check('list: nothing found and the list refused (403): it could not read', lst(allCompositionsError=S403), ('failed', True, True))
check('list: a row held only by name makes the page whole when the twin read fine', lst(shared=[row('byname')]), ('ok', False, False))

# the cluster each composition runs on: when its definitions (cds) or its targets' health could not be read, a composition on a Down remote cluster reads Ready from
# its own stale status, so the read is partial (or failed with nothing found)
for k in ('cdsError', 'targetsError'):
    check(f'list: rows found and {k} failed: a part', lst([row('x')], **{k: S503}), ('partial', False, True))
    check(f'list: nothing found and {k} failed: it could not read', lst(**{k: S503}), ('failed', True, True))
    check(f'list control: {k} answered only 404 (not served): whole', lst([row('x')], **{k: S404}), ('ok', False, False))

# the partial notice: on the page only when rows were found and a read failed, with the cause as a word
def partial_on(o):
    items = jq(PAGE_ITEMS.strip()[2:-1].strip(), o)
    return any(i.get('resourceRefId') == 'compositions-partial' for i in items)


check('partial: the notice is on the page when the twin failed and rows exist', partial_on(lst_out([row('x')], sharedCompositionsError=S503)), True)
check('partial control: not on the page when nothing failed', partial_on(lst_out([row('x')])), False)
check('partial control: not on the page when nothing was found and a read failed (the empty state says it)', partial_on(lst_out(sharedCompositionsError=S503)), False)
check('partial: the cause is a word: denied', lst_out([row('x')], sharedKindsError=S403)['readSlug'], 'denied')
check('partial: the cause is a word: unreachable', lst_out([row('x')], sharedKindsError=S503)['readSlug'], 'unreachable')

# 2. The dashboard.
def returning(rows=(), **err):
    d = {'allCompositions': list(rows), 'sharedCompositions': [], 'username': 'alex', 'status': 'all'}
    d.update(err)
    return jq(RETURNING, d)['readFailed']


check('returning control: no error', returning(), False)
check('returning control: a 404 on the twin', returning(sharedKindsError=S404), False)
for k in KEYS:
    check(f'returning: {k} failed: the page draws nothing about the compositions', returning(**{k: S503}), True)


CARD = next(x['expression'] for x in named(dash, 'dashboard-returning-compositions', 'Card')['widgetDataTemplate'] if x['forPath'] == 'items')


def returning_card(**err):
    d = {'allCompositions': [], 'sharedCompositions': [], 'username': 'alex', 'status': 'all'}
    d.update(err)
    o = jq(RETURNING, d)
    return ([i['resourceRefId'] for i in jq(CARD.strip()[2:-1].strip(), o)], o['readSlug'])


check('returning card control: no error: the list', returning_card(), (['dashboard-returning-list'], ''))
check('returning card: the by-name read failed (nothing listed): it says it could not read, with the cause as a word', returning_card(sharedCompositionsError=S503), (['dashboard-returning-unread'], 'unreachable'))
check('returning card: refused', returning_card(allCompositionsError=S403), (['dashboard-returning-unread'], 'denied'))
UNREAD_PARAMS = next(x['expression'] for x in named(dash, 'dashboard-returning-unread', 'Paragraph')['widgetDataTemplate'] if x['forPath'] == 'textParams')


def unread_params(out):
    return jq(UNREAD_PARAMS.strip()[2:-1].strip(), out)


# the sentence's {cause} is the word the read left (the Paragraph is evaluated over the RESTAction's own answer), and "other" when the answer carries none
check('returning unread sentence: its {cause} is the slug of the failed read', [unread_params(jq(RETURNING, {'allCompositions': [], 'sharedCompositions': [], 'username': 'alex', 'status': 'all', **e})) for e in ({'sharedCompositionsError': S503}, {'allCompositionsError': S403})], [{'cause': 'unreachable'}, {'cause': 'denied'}])
check('returning unread sentence control: an answer with no slug says "other"', unread_params({}), {'cause': 'other'})


def pinned(rows=(), **err):
    d = {'allCompositions': list(rows), 'sharedCompositions': [], 'username': 'alex', 'layoutCm': {'data': {'layout.json': json.dumps({'pinned': [{'kind': 'K', 'namespace': 'a', 'name': 'gone'}]})}}}
    d.update(err)
    o = jq(PINNED, d)
    return (o['failed'], o['rows'][0]['stateKey'] if o['rows'] else None)


check('pinned control: nothing read wrong, a pin not found: Not available', pinned(), (False, 'app.dashboard.pinned.unavailable'))
for k in KEYS:
    check(f'pinned: {k} failed: could not be read, and the pin is kept', pinned(**{k: S503}), (True, 'app.dashboard.pinned.unread'))


def layout(**err):
    # The administrator check is part of every real answer: an explicit no here (allowed false), so the first visit is judged on what is owned.
    d = {'allCompositions': [], 'sharedCompositions': [], 'username': 'alex', 'layoutCm': None, 'admin': [{'allowed': False}]}
    d.update(err)
    return jq('def sha256: "0123456789abcdef0123456789abcdef"; ' + LAYOUT, d)['firstVisit']


check('layout control: nothing owned, no error: a first visit', layout(), True)
# NO ANSWER IS NOT A NO: with the administrator check unanswered (the stage failed) nothing owned is not a first visit either.
_unanswered = {'allCompositions': [], 'sharedCompositions': [], 'username': 'alex', 'layoutCm': None, 'adminError': S503}
check('layout: the administrator check unanswered: never a first visit', jq('def sha256: "0123456789abcdef0123456789abcdef"; ' + LAYOUT, _unanswered)['firstVisit'], False)
for k in KEYS:
    check(f'layout: {k} failed: never a first visit', layout(**{k: S503}), False)

# 3. Search: the catalog of installable blueprints is a source too; "Nothing matches" must not hide that it could not be read.
SEARCH = named(render('search-page'), 'global-search')['filter']


def search_unread(**err):
    d = {'crds': [], 'comps': [], 'catalog': [], 'compdefs': [], 'clusters': [], 'incidents': [], 'q': 'anything', 'username': 'alex'}
    d.update(err)
    return {u['type']: u['cause'] for u in jq(SEARCH, d)['unread']} if isinstance(jq(SEARCH, d).get('unread'), list) else None


check('search control: nothing failed: no source is unread', {k: v for k, v in (search_unread() or {}).items() if v}, {})
check('search: the catalog read failed: the blueprint source is unread', (search_unread(catalogError=S503) or {}).get('blueprint'), 'unreachable')
check('search control: the catalog answered only 404 (no index): not unread', (search_unread(catalogError=S404) or {}).get('blueprint'), None)
for k in TWIN:
    check(f'search: the by-name read {k} failed: the composition source is unread (a hit held only by name may be missing)', (search_unread(**{k: S503}) or {}).get('composition'), 'unreachable')
check('search control: the by-name read answered only 404 (a kind not served): not unread', (search_unread(sharedKindsError=S404) or {}).get('composition'), None)
check('search: the list read failed: still unread, as before', (search_unread(compsError=S403) or {}).get('composition'), 'denied')

# 4. The resources of one composition: found by the list read, or by name (the twin) for a person who only holds it by name.
RESOURCES = named(page, 'composition-resources')['filter']


def resources_failed(**err):
    d = {'name': 'x', 'namespace': 'a', 'crds': [], 'found': [], 'foundShared': []}
    d.update(err)
    return jq(RESOURCES, d)['readFailed']


check('resources control: nothing failed: not a failed read', resources_failed(), None)
check('resources: the list read failed (refused)', resources_failed(foundErr=S403), 'denied')
check('resources: the by-name read failed (refused): it could not read, not "no resources"', resources_failed(foundSharedErr=S403), 'denied')
check('resources: the by-name read failed (timeout)', resources_failed(foundSharedErr=S503), 'failed')
check('resources control: the by-name read answered only 404 (a kind not served)', resources_failed(foundSharedErr=S404), None)

# 5. Observability's reconciliation list: nothing listed and the by-name twin failed is "could not read", never "no compositions".
RECON = named(render('observability-page'), 'obs-reconciliation')['filter']


def recon(**err):
    d = {'crds': [], 'comps': [], 'sharedCompositions': [], 'projects': '', 'range': '24h'}
    d.update(err)
    o = jq('def sha256: "0"; ' + RECON, d)
    return (o['failed'], o['emptyKind'])


check('reconciliation control: nothing listed, nothing failed: no compositions', recon()[0], False)
check('reconciliation: the list read failed', recon(compsError=S503)[0], True)
for k in TWIN:
    check(f'reconciliation: nothing listed and {k} failed: could not read', recon(**{k: S503})[0], True)
check('reconciliation control: the twin answered only 404: no compositions', recon(sharedKindsError=S404)[0], False)

# 6. A component's pods: a failed read is not "no pods".
COMPONENT = named(render('observability-page'), 'component-detail')['filter']


def pods_failed(**err):
    d = {'name': 'snowplow', 'dep': {'metadata': {'name': 'snowplow', 'namespace': 'krateo-system'}, 'spec': {'replicas': 1}, 'status': {'readyReplicas': 1}},
         'pods': [], 'events': []}
    d.update(err)
    return jq(COMPONENT, d)['podsFailed']


check('component control: the pods were read: not failed', pods_failed(), False)
check('component: the pods read failed: the card says so, not an empty table', pods_failed(podsError=S403), True)

# lint-extras-read: the dashboard's creating-card read has ONE composition-resources stage (the focus is a stage result), so it has no `foundShared` stage and
# its filter must not read `.foundSharedErr`: snowplow would take the name for a request extra the two widgets do not declare. The composition page, which
# does have both stages (composition-resources), still reads it (the control).
def reads_shared_err(docs, name):
    spec = named(docs, name)
    return ('.foundSharedErr' in spec['filter'], any(st.get('name') == 'foundShared' for st in spec['api']))

check('dashboard-first-composition-health: no foundShared stage, so no read of foundSharedErr (reads, has stage)', reads_shared_err(dash, 'dashboard-first-composition-health'), (False, False))
check('CONTROL composition-resources: both stages, the filter reads foundSharedErr', reads_shared_err(page, 'composition-resources'), (True, True))
check('dashboard-first-composition-health still reads foundErr', '.foundErr' in named(dash, 'dashboard-first-composition-health')['filter'], True)

if failures:
    print('FAIL: compositions read')
    for f in failures:
        print(' - ' + f)
    raise SystemExit(len(failures))
print('ok: compositions read (0 failures)')
