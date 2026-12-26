#!/usr/bin/env python3
"""The dashboard's RETURNING page, for a person who owns compositions and is not a platform admin, over the charts' OWN jq.

A basic user used to meet the operator dashboard: the inbox's sources, its donut of Incidents, Alerts, Agents and Platform review and a tile
repeating the card above it, none of which is theirs, and a "Recent changes" panel that listed reads ("GET compositions/x") from anywhere the trail
was shared. The root now places THEIR page: how their compositions are, the one that needs them and what the platform said, their compositions,
their recent changes (their namespaces', in plain words, never a read) and the blueprints to create from. A platform admin keeps the operator dashboard.

  1. WHO GETS WHICH PAGE: first visit, returning, operator.
  2. THE DATA: the compositions, ranked, counted and worded; the one that needs the person and the platform's own words about it.
  3. THE WIDGETS: header, banner, table, recent changes, blueprints.
  4. THE GRANT: an access grant that lets a person create in a namespace lets them read that namespace's audit trail.

Usage: test-dashboard-first-visit.py
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import re
import os
import subprocess
import sys
import tempfile
from urllib.parse import parse_qs, urlparse

import yaml


# A namespace as the access stage hands it on: its name and its creation time; a namespace with no creation time is left out (see
# audit.access).
NS_CREATED = '2026-12-22T10:00:00Z'
NS_SINCE = 1797933595  # NS_CREATED minus 5 seconds


def nsl(names, created=NS_CREATED):
    return [{'name': n, 'created': created} for n in names]

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.join(tmp, 'c')
        subprocess.run(['cp', '-r', os.path.join(REPO, 'helm', chart), d], check=True)
        meta = os.path.join(d, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        proc = subprocess.run(['helm', 'template', 'c', d], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr)
        return [x for x in yaml.safe_load_all(proc.stdout) if isinstance(x, dict)]


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write('def sha256: "0123456789abcdef0123456789abcdef"; ' + program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


DOCS = render('dashboard-page')


def named(kind, name):
    return next(d for d in DOCS if d.get('kind') == kind and d['metadata']['name'] == name)


def unwrap(expr):
    return expr.strip().removeprefix('${').removesuffix('}').strip()


def resolved(kind, name, data):
    """The widget's widgetData with every top-level forPath of its widgetDataTemplate applied over `data`."""
    spec = named(kind, name)['spec']
    out = json.loads(json.dumps(spec.get('widgetData', {})))
    for t in spec.get('widgetDataTemplate', []):
        out[t['forPath']] = jq(unwrap(t['expression']), data)
    return out


def ra(name):
    return named('RESTAction', name)['spec']['filter']



# --- 1. who gets which page -----------------------------------------------------------------------------------------
LAYOUT_RA = ra('dashboard-layout')


def cm_for(user):
    return {'metadata': {'name': 'x'}, 'data': {}}


def root(owned, admin, readfail=False):
    data = {'username': 'u', 'layoutCm': cm_for('u'), 'allCompositions': [{'name': 'a', 'ns': 'n'}] * owned, 'admin': [{'allowed': admin}]}
    if readfail:
        data['allCompositionsError'] = [{'code': 500}]
    out = jq(LAYOUT_RA, data)
    return [i['resourceRefId'] for i in resolved('Flex', 'page-dashboard', out)['items']][:1]


check('nothing owned: the first visit for a person, the operator dashboard for an administrator (the first visit is worded for somebody who is not one)', (root(0, False), root(0, True)), (['dashboard-first-visit-header'], ['dashboard-page-header']))
check('owns compositions and is not an admin: the returning page', root(2, False), ['dashboard-returning-header'])
check('an admin keeps the operator dashboard', root(2, True), ['dashboard-page-header'])
check('a failed read of the compositions is neither: the operator dashboard says so', root(0, False, readfail=True), ['dashboard-page-header'])
check('a failed admin check reads as not an admin (the returning page, never the operator one)', jq(LAYOUT_RA, {'username': 'u', 'layoutCm': cm_for('u'), 'allCompositions': [{}], 'adminError': [{'code': 500}]})['isAdmin'], False)

# --- 2. the data ---------------------------------------------------------------------------------------------------
def comp(name, conds, ts, kind='WebApp', ns='alex', **status):
    return {'name': name, 'ns': ns, 'ts': ts, 'kind': kind, 'av': 'composition.krateo.io/v1', 'conditions': conds, 'wh': None, 'st': status}


def cond(t, s, r='', m=''):
    return {'type': t, 'status': s, 'reason': r, 'message': m}


READY = [cond('Ready', 'True', 'Available'), cond('Synced', 'True', 'ReconcileSuccess')]
DOWN = [cond('Ready', 'False', 'Unavailable', '0 of 1 replicas available for 12 minutes')]
CREATING = [cond('Ready', 'False', 'Creating')]
RET = ra('dashboard-returning')
ret = lambda items, **x: jq(RET, {'allCompositions': items, **x})  # noqa: E731

out = ret([comp('a', READY, '2026-12-10T10:00:00Z', managed=[]), comp('b', DOWN, '2026-12-14T10:00:00Z', managed=[]),
           comp('c', CREATING, '2026-12-14T11:00:00Z', managed=[], healthyChildrenCount=1, managedChildrenCount=3), comp('d', READY, '2026-12-12T10:00:00Z', managed=[])])
check('counts: how many, how many ready, need a person, on their way', (out['total'], out['ready'], out['needs'], out['progress'], out['namespaces']), (4, 2, 1, 1, ['alex']))
check('the ones that need a person first, then the ones on their way, then the newest', [r['name'] for r in out['rows']], ['b', 'c', 'd', 'a'])
check('each status is ONE composition\'s state (singular: "Pronta", not the chips\' "Pronte"), as a catalog message',
      [(r['status']['label'], r['status']['key'], r['status']['color']) for r in out['rows']],
      [('Not ready', 'app.compositions.rollout.not-ready', 'red'), ('1 of 3 ready', 'app.compositions.rollout.compact-converging', 'orange'), ('Ready', 'app.compositions.rollout.ready', 'green'), ('Ready', 'app.compositions.rollout.ready', 'green')])
check('only five rows', len(ret([comp(f'x{i}', READY, f'2026-12-0{i + 1}T10:00:00Z', managed=[]) for i in range(8)])['rows']), 5)
check('the one that needs the person, with the platform\'s own words and a question that names it', (out['attention']['name'], out['attention']['text'], out['attention']['route'].startswith('/compositions/alex/b?'), 'b' in out['attention']['ask'] and 'alex' in out['attention']['ask']),
      ('b', '0 of 1 replicas available for 12 minutes', True, True))
check('nothing needs the person: no banner', ret([comp('a', READY, '2026-12-10T10:00:00Z', managed=[])])['attention'], None)
check('a failed read says so', ret([], allCompositionsError=[{'code': 500}])['readFailed'], True)
check('the platform\'s words come from P2: the chart\'s last error when the install is failing',
      ret([comp('f', [cond('Ready', 'False', 'InstallFailing', 'x')], '2026-12-14T10:00:00Z', installRecovery={'count': 3}, installFailures={'count': 3, 'lastError': 'values do not match'})])['attention']['text'], 'values do not match')


# the banner waits where the first-composition card already says it
RET_ROOT = lambda owned, guide: [i['resourceRefId'] for i in resolved('Flex', 'page-dashboard', {'available': True, 'owned': owned, 'isAdmin': False, 'firstVisit': False, 'sections': [{'id': 'guide', 'visible': guide}]})['items']]  # noqa: E731
check('one composition, guide shown: the first-composition card is the "needs you" surface, so no banner',
      RET_ROOT(1, True), ['dashboard-first-composition-header', 'dashboard-trial', 'dashboard-ai-budget-slot', 'dashboard-guide-card', 'dashboard-fc-card', 'dashboard-returning-below'])
check('the guide hidden: the banner shows', RET_ROOT(1, False), ['dashboard-returning-header', 'dashboard-trial', 'dashboard-ai-budget-slot', 'dashboard-returning-attention-card', 'dashboard-returning-main'])
check('more than the first composition, guide shown: the banner shows above the guide', RET_ROOT(3, True),
      ['dashboard-returning-header', 'dashboard-trial', 'dashboard-ai-budget-slot', 'dashboard-returning-attention-card', 'dashboard-guide-card', 'dashboard-fc-card', 'dashboard-returning-below'])

# --- 3. the widgets ------------------------------------------------------------------------------------------------
hdr = lambda **d: resolved('PageHeader', 'dashboard-returning-header', d)  # noqa: E731
check('the header: all ready; some need them; some on their way',
      (hdr(total=2, ready=2, needs=0, progress=0, namespaces=['alex'])['subtitleKey'], hdr(total=4, ready=2, needs=1, progress=1, namespaces=['alex'])['subtitleKey'], hdr(total=3, ready=2, needs=0, progress=1, namespaces=['alex'])['subtitleKey']),
      ('app.dashboard.returning.subtitle-ready', 'app.dashboard.returning.subtitle-needs', 'app.dashboard.returning.subtitle-progress'))
check('the header says how many and where, as parameters', hdr(total=4, ready=2, needs=1, progress=1, namespaces=['alex', 'beta'])['subtitleParams'], {'total': 4, 'ready': 2, 'needs': 1, 'progress': 1, 'namespaces': 'alex, beta'})
check('a failed read draws the base line, never a count', hdr(readFailed=True)['subtitleKey'], 'app.dashboard.returning.subtitle')
check('the header has Customize, Ask Agentiko and Create composition', [i['resourceRefId'] for i in named('PageHeader', 'dashboard-returning-header')['spec']['widgetData']['items']], ['dashboard-customize', 'dashboard-ask-agentiko', 'dashboard-new-composition'])

banner = lambda a: resolved('Card', 'dashboard-returning-attention-card', {'attention': a}).get('hidden', False)  # noqa: E731
check('the banner: drawn only when a composition needs the person (the card is hidden otherwise, and there is no Flex around it)', (banner({'name': 'b'}), banner(None), [d['metadata']['name'] for d in DOCS if d.get('kind') == 'Flex' and d['metadata']['name'] == 'dashboard-returning-attention']), (False, True, []))
att = lambda **a: resolved('Card', 'dashboard-returning-attention-card', {'attention': a})  # noqa: E731
check('the banner title (the Card\'s own title: one gap fewer) names the composition and never carries the platform\'s words (those are English and sit on their own line)',
      (att(name='b', text='0 of 1')['titleKey'], att(name='b', text='')['titleKey'], att(name='b', text='0 of 1')['titleParams']),
      ('app.dashboard.returning.attention-title', 'app.dashboard.returning.attention-title', {'name': 'b'}))
detail = lambda t: [i['resourceRefId'] for i in resolved('Card', 'dashboard-returning-attention-card', {'attention': {'name': 'b', 'text': t}})['items']]  # noqa: E731
check('what the platform said is its own verbatim line, only when it said something',
      (detail('0 of 1 replicas available'), detail('')),
      (['dashboard-fc-said-title', 'dashboard-returning-attention-detail', 'dashboard-returning-attention-actions'], ['dashboard-returning-attention-actions']))
sent = lambda **a: [i['resourceRefId'] for i in resolved('Card', 'dashboard-returning-attention-card', {'attention': {'name': 'b', **a}})['items']]  # noqa: E731
check('the reason table\'s sentence is its own keyed line (ours, translated), above what the platform said, and each only when there is one',
      (sent(sentence='Wait.', sentenceKey='k', text='x'), sent(sentence='Wait.', sentenceKey='k'), sent(text='x')),
      (['dashboard-returning-attention-sentence', 'dashboard-fc-said-title', 'dashboard-returning-attention-detail', 'dashboard-returning-attention-actions'],
       ['dashboard-returning-attention-sentence', 'dashboard-returning-attention-actions'], ['dashboard-fc-said-title', 'dashboard-returning-attention-detail', 'dashboard-returning-attention-actions']))
sp = resolved('Paragraph', 'dashboard-returning-attention-sentence', {'attention': {'sentence': 'Wait.', 'sentenceKey': 'app.shared.reason-composition.ready-false-unavailable'}})
check('the sentence line carries the catalog key beside its English', (sp['text'], sp['textKey']), ('Wait.', 'app.shared.reason-composition.ready-false-unavailable'))
check('the composition\'s reason sentence reaches the banner with its key (a reason the table lists)',
      (out['attention']['sentenceKey'].startswith('app.shared.reason-composition.'), out['attention']['sentence'] != ''), (True, True))
check('the platform\'s words are set as code, as everywhere the portal quotes them', named('Paragraph', 'dashboard-returning-attention-detail')['spec']['widgetData'].get('code'), True)
check('the detail line is that text as it is', resolved('Paragraph', 'dashboard-returning-attention-detail', {'attention': {'text': '0 of 1 replicas available'}})['text'], '0 of 1 replicas available')
check('the banner title\'s English literal is a finished sentence that needs no name (lint-chart-keys keeps a keyed literal static; the key adds the name)',
      att(name='b', text='0 of 1')['title'], 'A composition is not ready')
check('Open and Ask Agentiko why sit side by side (a horizontal, wrapping row), not stacked', (lambda w: (w['vertical'], w['wrap']))(named('Flex', 'dashboard-returning-attention-actions')['spec']['widgetData']), (False, True))
btn = lambda n, **a: resolved('Button', n, {'attention': a})  # noqa: E731
check('Open goes to the composition; Ask Agentiko why is a SECONDARY Agentiko button whose question names it',
      (btn('dashboard-returning-open', route='/compositions/alex/b')['actions']['navigate'][0]['path'], btn('dashboard-returning-ask', ask='Why is b in alex?')['intent'], btn('dashboard-returning-ask', ask='Why is b in alex?')['type'],
       parse_qs(urlparse(btn('dashboard-returning-ask', ask='Why is b in alex?')['actions']['navigate'][0]['path']).query)['ask'] == ['Why is b in alex?']),
      ('/compositions/alex/b', 'agentiko', 'default', True))
lst0 = resolved('Listy', 'dashboard-returning-list', out)
rows0 = lst0['dataSource']
check('the list: a row per composition, its route, the status as a tag with the catalog key and colour, "created" as the browser\'s localized moment token',
      (len(rows0), rows0[0]['name'], rows0[0]['label'], rows0[0]['labelKey'], rows0[0]['color'], rows0[0]['route'].startswith('/compositions/alex/b?'), rows0[0]['when'].startswith('{moment:')),
      (4, 'b', 'Not ready', 'app.compositions.rollout.not-ready', 'red', True, True))
tpl = named('Listy', 'dashboard-returning-list')['spec']['widgetData']['itemTemplate']
check('a list, not a table: it reads at any width (a table scrolled sideways on a phone and lost its last column)', (tpl['navigateTo'], tpl['secondaryTextAsTag'], named('Card', 'dashboard-returning-compositions')['spec']['widgetData']['items'][0]['resourceRefId']), ('{route}', True, 'dashboard-returning-list'))

REC = {'username': 'alex', 'scope': 'namespaces', 'failed': False, 'namespaces': ['alex'], 'total': 3, 'rows': [
    {'method': 'PUT', 'verb': 'Update', 'kind': 'WebApp', 'group': 'composition.krateo.io', 'name': 'orders-api', 'namespace': 'alex', 'user': 'alex', 'tsMs': 1781000000000},
    {'method': 'GET', 'verb': 'Get', 'kind': 'WebApp', 'group': 'composition.krateo.io', 'name': 'orders-api', 'namespace': 'alex', 'user': 'alex', 'tsMs': 1780000000000},
    {'method': 'POST', 'verb': 'Create', 'kind': 'StaticSite', 'group': 'composition.krateo.io', 'name': '', 'namespace': 'alex', 'user': 'sam', 'tsMs': 1779000000000},
    {'method': 'DELETE', 'verb': 'Delete', 'kind': 'ConfigMap', 'group': '', 'name': 'env', 'namespace': 'alex', 'user': '', 'tsMs': 1778000000000}]}
lst = resolved('Listy', 'dashboard-returning-recent-list', REC)['dataSource']
check('recent changes in plain words, never a read, who and when', [(r['description'], r['detail'].split(' · ')[0]) for r in lst],
      [('Updated composition orders-api', 'you'), ('Created composition in alex', 'sam'), ('Deleted ConfigMap env', 'a controller')])
check('"when" is the browser\'s localized moment token, the same form as the table\'s Created column', lst[0]['detail'].endswith('}') and '{moment:2026-' in lst[0]['detail'], True)
check('each sentence is a catalog key with its arguments, the English literal the fallback',
      [(r['descriptionKey'], r['descriptionParams']['verb'], r['descriptionParams']['kind'], r['detailKey'], r['detailParams']['actor']) for r in lst],
      [('app.dashboard.returning.change-named', 'update', 'composition', 'app.dashboard.returning.change-who', 'you'),
       ('app.dashboard.returning.change-in', 'create', 'composition', 'app.dashboard.returning.change-who', 'user'),
       ('app.dashboard.returning.change-named', 'delete', 'ConfigMap', 'app.dashboard.returning.change-who', 'controller')])
rc = lambda **d: resolved('Card', 'dashboard-returning-recent', {**REC, **d})  # noqa: E731
check('the card is titled with the namespace they are in, or says "your namespaces"', (rc()['titleKey'], rc()['titleParams'], rc(namespaces=['a', 'b'])['titleKey'], rc(namespaces=[])['titleKey']),
      ('app.dashboard.returning.recent-title-ns', {'namespace': 'alex'}, 'app.dashboard.returning.recent-title-nss', 'app.dashboard.returning.recent-title'))
nt = lambda **d: resolved('Paragraph', 'dashboard-returning-recent-note', {**REC, **d})  # noqa: E731
check('NO ACCESS to the trail (no grant in any of their namespaces) is said apart from NO CHANGES in the week, and from a failed read',
      (nt(scope='none', rows=[])['textKey'], nt(rows=[])['textKey'], nt(failed=True)['textKey']),
      ('app.dashboard.returning.recent-no-access', 'app.dashboard.recent.note-empty', 'app.dashboard.recent.note-failed'))
check('not shared, unreadable or empty is a note, never an empty week', ([i['resourceRefId'] for i in rc(scope='none')['items']], [i['resourceRefId'] for i in rc(failed=True)['items']], [i['resourceRefId'] for i in rc(rows=[])['items']], [i['resourceRefId'] for i in rc()['items']]),
      (['dashboard-returning-recent-note'] * 3, ['dashboard-returning-recent-list']) if False else (['dashboard-returning-recent-note'], ['dashboard-returning-recent-note'], ['dashboard-returning-recent-note'], ['dashboard-returning-recent-list']))

# the audit read leaves reads out, and says which namespaces it read
RECENT_RA = named('RESTAction', 'dashboard-recent-changes')['spec']
path = next(s for s in RECENT_RA['api'] if s['name'] == 'recent')['path']
from urllib.parse import unquote
for who, el in (('an admin (every namespace)', {'r': '7d', 'ns': '', 'usr': '', 'oc': 'success', 'all': True, 'acc': [], 'since': []}), ('a person granted one namespace', {'r': '7d', 'ns': '', 'usr': '', 'oc': 'success', 'all': False, 'acc': ['alex'], 'since': [NS_SINCE]})):
    q = unquote(jq(unwrap(path), el))
    check(f'the audit query leaves reads (GET, HEAD) out for {who}', "LogAttributes['http.request.method'] NOT IN ('GET', 'HEAD')" in q, True)
    check(f'and narrows to the namespaces granted, or to none for {who}', ("LogAttributes['k8s.namespace.name'] IN ('alex')" in q), not el['all'])
rec = jq(RECENT_RA['filter'], {'allNamespaces': False, 'namespaces': nsl(['alex']), 'recent': {'data': []}})
check('the read says the namespaces it was made in', rec.get('namespaces'), ['alex'])

side = lambda **d: [i['resourceRefId'] for i in resolved('Flex', 'dashboard-returning-side', d)['items']]  # noqa: E731
check('the side column: recent changes, and the blueprints card only when there are blueprints', (side(blueprints=[{'name': 'x'}]), side(blueprints=[])), (['dashboard-returning-recent', 'dashboard-returning-create'], ['dashboard-returning-recent']))
cr = resolved('Listy', 'dashboard-returning-create-list', {'blueprints': [{'name': f'b{i}', 'createHref': f'/blueprints/ns/b{i}/new'} for i in range(5)]})['dataSource']
check('three blueprints, each opening its own create page', [(r['name'], r['createHref']) for r in cr], [(f'b{i}', f'/blueprints/ns/b{i}/new') for i in range(3)])
check('the returning page has no operator widget: no donut, no tiles, no inbox', sorted(set(i['resourceRefId'] for d in DOCS if d.get('kind') in ('Flex', 'Row', 'Card') and d['metadata']['name'].startswith('dashboard-returning') for i in d['spec']['widgetData'].get('items', []) if isinstance(i, dict))
      & {'dashboard-strip', 'dashboard-main', 'dashboard-needs-by-source-card', 'dashboard-controls', 'dashboard-side', 'dashboard-health'}), [])
check('no button of the returning page is a primary but Create composition: none of its own is', [d['metadata']['name'] for d in DOCS if d.get('kind') == 'Button' and d['metadata']['name'].startswith('dashboard-returning-') and d['spec']['widgetData'].get('type') not in ('default', 'link')], [])

# no keyed text on this page may show a brace in its English literal: a person sees the literal whenever the catalog lacks the key.
# The only braces are the frontend's own tokens ({displayName}, {greeting}, {ago:...}) a row's link ({route}) and a list's own row template (itemTemplate, filled per row).
SAMPLE = {**out, **REC, 'attention': out['attention'], 'available': True, 'sections': [], 'blueprints': [{'name': 'b', 'createHref': '/x', 'description': 'd', 'kind': 'K', 'version': '1', 'createNs': 'alex'}]}
TOKENS = re.compile(r'\{(displayName|greeting|route|(?:ago|moment):[^}]*)\}')


def strings(o, path=''):
    if isinstance(o, dict):
        for k, v in o.items():
            yield from strings(v, f'{path}.{k}')
    elif isinstance(o, list):
        for i, v in enumerate(o):
            yield from strings(v, f'{path}[{i}]')
    elif isinstance(o, str):
        yield path, o


bad = []
for d in DOCS:
    n = d.get('metadata', {}).get('name', '')
    if n.startswith('dashboard-returning') and d.get('apiVersion', '').startswith('widgets') and d['kind'] in ('PageHeader', 'Paragraph', 'Button', 'Card', 'Listy', 'Table'):
        for pth, sv in strings(resolved(d['kind'], n, SAMPLE)):
            if '{' in TOKENS.sub('', sv) and not pth.rsplit('.', 1)[-1].endswith(('Key', 'Params')) and 'Params' not in pth and '.itemTemplate.' not in pth:
                bad.append((n, pth, sv))
check('no English literal on the returning page shows a placeholder', bad, [])


# --- 4. the grant ---------------------------------------------------------------------------------------------------
GRANT = named('Form', 'access-grant') if any(d.get('kind') == 'Form' and d['metadata']['name'] == 'access-grant' for d in DOCS) else None
SETTINGS = render('settings-page')
form = next(d for d in SETTINGS if d.get('kind') == 'Form' and d['metadata']['name'] == 'access-grant')
rules_expr = json.dumps(form['spec']).replace('\\"', '"')
check('the operator and editor presets of an access grant include reading the namespace\'s audit trail; the viewer\'s does not',
      (rules_expr.count('{"apiGroups":["audit.krateo.io"],"resources":["auditrecords"],"verbs":["get","list"]}'), rules_expr.count('audit.krateo.io')), (2, 2))

for f in failures:
    print(f'FAIL  {f}')
print(f'{"FAILED" if failures else "ok"}: dashboard returning page ({len(failures)} failure(s))')
sys.exit(1 if failures else 0)
