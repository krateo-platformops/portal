#!/usr/bin/env python3
"""The dashboard's FIRST VISIT and its default guide (P3, portal.guideSteps), over the charts' OWN jq.

A person who has just signed in and owns no composition used to meet the inbox with its zero figures and four welcome tiles that pointed at the
Marketplace. The page's job for them is one thing, to create the first composition, so the root now places the first visit instead
(flex.dashboard-first-visit.yaml): a header that says where what they create lives, the guide, the blueprints they may create from and why there
may be none, an Agentiko help card whose buttons stay LOCKED where Agentiko is off, and what they can do here. Every widget is read here through
the jq it ships with, over the answers of the RESTActions it binds.

  1. THE GUIDE (P3): the default four steps for each phase of a person's compositions (none, creating, failed, ready); a step is Done only when what
     it says has happened; acmp's guide, when configured, replaces them; a failed read of the compositions draws no default guide at all.
  2. HIDE THIS GUIDE: writes the `guide` section of the person's own layout hidden, keeping everything else, and Undo puts the layout back.
  3. THE FIRST VISIT: placed only while nothing is owned; its header, its blueprint cards, its empty states (nothing shared, no namespace, a failed read
     said apart), its help buttons (intent agentiko, ask seeds) and its scope card.

Usage: test-dashboard-first-visit.py
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import subprocess
import sys
import tempfile
from urllib.parse import parse_qs, urlparse

import yaml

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
        fh.write(program)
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


# --- 1. the guide ----------------------------------------------------------------------------------------------
def comp(name, conds, ts, **status):
    return {'name': name, 'ns': 'alex', 'ts': ts, 'conditions': conds, 'wh': None, 'st': status}


def cond(t, s, r='', m=''):
    return {'type': t, 'status': s, 'reason': r, 'message': m}


READY = [cond('Ready', 'True', 'Available'), cond('Synced', 'True', 'ReconcileSuccess')]
CREATING = [cond('Ready', 'False', 'Creating')]
FAILING = [cond('Ready', 'False', 'InstallFailing', 'boom')]


def guide(items, acmp=None, **extra):
    return jq(ra('dashboard-guide'), {'username': 'alex', 'guide': acmp, 'allCompositions': items, **extra})


def statuses(g):
    return [i['status'] for i in g['defaultGuide']['items']]


g = guide([])
check('no composition: step 1 is now, the rest wait', (g['source'], g['owned'], g['defaultGuide']['phase'], statuses(g), g['defaultGuide']['done']),
      ('default', 0, 'first', ['process', 'wait', 'wait', 'wait'], 0))
check('first: the title and the paragraph are catalog messages', (g['defaultGuide']['titleKey'], g['defaultGuide']['introKey']),
      ('app.dashboard.guide-default.title-first', 'app.dashboard.guide-default.intro-first'))
check('every text carries its key and the English beside it', all(i['titleKey'] and i['title'] and i['descriptionKey'] and i['description'] and i['eyebrowKey'] and i['eyebrow'] for i in g['defaultGuide']['items']), True)
check('the eyebrow of the current step says Now, with its number', (g['defaultGuide']['items'][0]['eyebrow'], g['defaultGuide']['items'][0]['eyebrowParams'], g['defaultGuide']['items'][2]['eyebrow']),
      ('Step 1 · You · Now', {'n': 1}, 'Step 3 · The platform'))
g = guide([comp('web', CREATING, '2026-12-14T10:00:00Z', managed=[])])
check('a composition being created: 1 and 2 done, Krateo creating it', (g['defaultGuide']['phase'], statuses(g), g['defaultGuide']['done']), ('creating', ['finish', 'finish', 'process', 'wait'], 2))
g = guide([comp('web', FAILING, '2026-12-14T10:00:00Z')])
check('a failed one: step 3 is an error, and the guide says it needs attention', (g['defaultGuide']['phase'], statuses(g), g['defaultGuide']['titleKey']),
      ('failed', ['finish', 'finish', 'error', 'wait'], 'app.dashboard.guide-default.title-failed'))
g = guide([comp('web', READY, '2026-12-14T10:00:00Z', managed=[])])
check('ready: "You are set up", step 4 (the person\'s own act) is still the one to do, never ticked without an address that opens',
      (g['defaultGuide']['phase'], statuses(g), g['defaultGuide']['titleKey'], g['defaultGuide']['done']), ('ready', ['finish', 'finish', 'finish', 'process'], 'app.dashboard.guide-default.title-ready', 3))
g = guide([comp('web', READY, '2026-12-14T10:00:00Z', managed=[], url='https://web.example.com')])
check('ready with an address that opens: all four done', (statuses(g), g['defaultGuide']['done']), (['finish'] * 4, 4))
g = guide([comp('old', READY, '2026-12-01T10:00:00Z', managed=[]), comp('new', FAILING, '2026-12-14T10:00:00Z')])
check('any ready composition makes the guide ready, even when the newest failed', g['defaultGuide']['phase'], 'ready')
g = guide([comp('a', CREATING, '2026-12-01T10:00:00Z'), comp('b', FAILING, '2026-12-14T10:00:00Z')])
check('the phase is the NEWEST composition\'s when none is ready', g['defaultGuide']['phase'], 'failed')

acmp = {'steps': [{'id': 'signin', 'title': 'Sign in', 'actor': 'tenant', 'description': 'd', 'doneWhen': {'authenticated': True}}]}  # the guide stage's own filtered answer
g = guide([], acmp=acmp)
check('acmp configured with something to check: its guide, not the default four', (g['source'], g['counts']['checkable'], g['failed']), ('acmp', 1, False))
g = guide([], acmp=None)
check('no acmp ConfigMap: the default four (a person without one used to get no guide)', (g['source'], g['failed']), ('default', True))
g = guide([], acmp={'steps': [{'id': 'm', 'title': 'Manual', 'actor': 'tenant', 'description': '', 'doneWhen': {'manual': True}}]})
check('acmp whose steps cannot be checked: the default four', g['source'], 'default')
g = guide([], allCompositionsError=[{'code': 500}])
check('a failed read of the compositions is said, and the default guide is not drawn over it', g['compositionsFailed'], True)

gate = lambda **d: [i['resourceRefId'] for i in resolved('Flex', 'dashboard-guide', d)['items']]  # noqa: E731
check('the card is drawn for the default guide, for acmp\'s with steps to check, never for an admin, never over a failed read',
      (gate(source='default'), gate(source='acmp', counts={'checkable': 2}), gate(source='acmp', counts={'checkable': 0}), gate(source='default', isAdmin=True), gate(source='default', compositionsFailed=True)),
      (['dashboard-guide-card'], ['dashboard-guide-card'], [], [], []))
card = lambda **d: resolved('Card', 'dashboard-guide-card', d)  # noqa: E731
check('the card names its progress (a key and its numbers, no English sentence) and the pieces of the default guide', ((lambda c: (c['extraKey'], c['extraParams']))(card(source='default', defaultGuide={'done': 2, 'total': 4})), [i['resourceRefId'] for i in card(source='default')['items']]),
      (('app.dashboard.guide.progress', {'done': 2, 'total': 4}), ['dashboard-guide-heading', 'dashboard-guide-intro', 'dashboard-guide-default-steps']))
check('acmp\'s steps are the card\'s only body', [i['resourceRefId'] for i in card(source='acmp', counts={'done': 1, 'checkable': 3})['items']], ['dashboard-guide-steps'])
check('the Hide button is the card\'s extra', named('Card', 'dashboard-guide-card')['spec']['widgetData']['extraRefId'], 'dashboard-guide-hide')
dg = {'defaultGuide': {'items': [{'eyebrow': 'e', 'eyebrowKey': 'k', 'eyebrowParams': {'n': 1}, 'title': 't', 'titleKey': 'tk', 'description': 'd', 'descriptionKey': 'dk', 'status': s} for s in ('finish', 'process', 'wait', 'wait')]}}
st = resolved('Steps', 'dashboard-guide-default-steps', dg)
check('the steps are drawn as bars, the current one is the first not done', (st['variant'], st['current'], [i['status'] for i in st['items']]), ('bars', 1, ['finish', 'process', 'wait', 'wait']))
check('heading and paragraph take their key from the phase', (resolved('Paragraph', 'dashboard-guide-heading', {'defaultGuide': {'titleKey': 'app.dashboard.guide-default.title-ready'}})['textKey'],
                                                            resolved('Paragraph', 'dashboard-guide-intro', {'defaultGuide': {}})['textKey']),
      ('app.dashboard.guide-default.title-ready', 'app.dashboard.guide-default.intro-first'))

# --- 2. hide this guide ----------------------------------------------------------------------------------------
hide = lambda **d: resolved('Button', 'dashboard-guide-hide', d)  # noqa: E731
LAYOUT = {'version': 1, 'sections': [{'id': 'guide', 'visible': True, 'order': 0}, {'id': 'stats', 'visible': False, 'order': 1}], 'pinned': [{'kind': 'App', 'namespace': 'a', 'name': 'b'}], 'scope': {'namespaces': ['a']}}
act = hide(available=True, raw=json.dumps(LAYOUT))['actions']['rest'][0]
sent = json.loads(act['payload']['data']['layout.json'])
check('Hide writes the guide section hidden and keeps every other section, the pins and the scope',
      ({s['id']: s['visible'] for s in sent['sections']}, sent['pinned'], sent['scope'], sent['version']), ({'stats': False, 'guide': False}, LAYOUT['pinned'], LAYOUT['scope'], 1))
check('Undo puts the previous layout back', act['undo'], {'restore': [{'name': 'data["layout.json"]', 'value': json.dumps(LAYOUT)}]})
check('the person\'s own click writes at once; Agentiko\'s press asks first', (act['confirmAgentOnly'], bool(act['confirmation'])), (True, True))
sent = json.loads(hide(available=True, raw='')['actions']['rest'][0]['payload']['data']['layout.json'])
check('with no saved layout it writes one that hides the guide and nothing else', sent, {'version': 1, 'sections': [{'id': 'guide', 'visible': False}]})
check('where personalization is not enabled the button is disabled', (hide(available=False)['disabled'], hide(available=True, raw='')['disabled']), (True, False))
check('it writes the layout ConfigMap by PATCH, as Reset does', named('Button', 'dashboard-guide-hide')['spec'].get('resourcesRefsTemplate', [{}])[0].get('template', {}).get('verb'), 'PATCH')

# --- 3. the first visit ----------------------------------------------------------------------------------------
BP = [{'name': 'web-app', 'ns': 'bp', 'kind': 'WebApp', 'version': '1.4.0', 'createNs': 'alex', 'createHref': '/blueprints/bp/web-app/new', 'description': 'A web application.'},
      {'name': 'db', 'ns': 'bp', 'kind': 'PostgresDatabase', 'version': '2.1.0', 'createNs': 'alex', 'createHref': '/blueprints/bp/db/new'}]
flex = lambda name, **d: [i['resourceRefId'] for i in resolved('Flex', name, d)['items']]  # noqa: E731
body = lambda **d: flex('dashboard-first-visit-body', **d)  # noqa: E731
check('the first visit: header, trial, body (the guide is the body\'s to place)', flex('dashboard-first-visit', available=True, sections=[]),
      ['dashboard-first-visit-header', 'dashboard-trial', 'dashboard-first-visit-body'])
check('blueprints and the guide not hidden: the guide, then the columns', body(blueprints=BP, guideHidden=False), ['dashboard-guide', 'dashboard-first-visit-columns'])
check('blueprints and the guide hidden by the person: the columns only', body(blueprints=BP, guideHidden=True), ['dashboard-first-visit-columns'])
check('no blueprints shared: only the card that says why, never a guide that tells them to pick one',
      (body(blueprints=[], none=True, guideHidden=False), body(blueprints=[], none=True)), (['dashboard-first-visit-empty'], ['dashboard-first-visit-empty']))
check('no namespace to create in: only the card', body(blueprints=[], noNamespace=True), ['dashboard-first-visit-empty'])
check('a failed blueprint read: only the read-failed card, not the guide and not "nothing shared"', body(blueprints=[], readFailed=True, guideHidden=False), ['dashboard-first-visit-empty'])
check('the body carries the username for the layout read', named('Flex', 'dashboard-first-visit-body')['spec'].get('identityContext'), ['username'])
cols = named('Row', 'dashboard-first-visit-columns')['spec']['widgetData']['items']
check('the blueprints, the help card and the scope line are each a full-width row of the body', [(i['resourceRefId'], i['lg'], i['xs']) for i in cols], [('dashboard-blueprints', 24, 24), ('dashboard-help', 24, 24), ('dashboard-scope', 24, 24)])

rows = resolved('Listy', 'dashboard-blueprints', {'blueprints': BP})['dataSource']
check('a card per blueprint: its name, its description when the catalog has one, kind and version, and its own create page', [(r['name'], r['description'], r['meta'], r['createHref']) for r in rows],
      [('web-app', 'A web application.', 'WebApp · 1.4.0', '/blueprints/bp/web-app/new'), ('db', '', 'PostgresDatabase · 2.1.0', '/blueprints/bp/db/new')])
check('Create opens the blueprint, never the Marketplace', any('marketplace' in r['createHref'] for r in rows), False)
tmpl = named('Listy', 'dashboard-blueprints')['spec']['widgetData']['itemTemplate']
check('the card links to the row\'s own page and carries a catalog key for its call to action', (tmpl['navigateTo'], tmpl['cardCtaKey']), ('{createHref}', 'app.dashboard.first-visit.blueprint-create'))

head = lambda bps: resolved('PageHeader', 'dashboard-first-visit-header', {'blueprints': bps})  # noqa: E731
h = head(BP)
check('the title is the catalog\'s, its {displayName} left for the header to fill (the message escapes the braces)', (h['title'], h['titleKey']), ('Welcome, {displayName}', 'app.dashboard.first-visit.title'))
check('the header says where what they create lives: the one namespace they may create in', (h['title'], h['subtitleKey'], h['subtitleParams']['namespace']), ('Welcome, {displayName}', 'app.dashboard.first-visit.subtitle-ns', 'alex'))
h = head(BP + [dict(BP[0], name='x', createNs='beta')])
check('several namespaces: all named', (h['subtitleKey'], h['subtitleParams']['namespaces']), ('app.dashboard.first-visit.subtitle-nss', 'alex, beta'))
check('none: it says nothing about a namespace, never a guess', (head([])['subtitleKey'], head([])['subtitleParams']['namespace']), ('app.dashboard.first-visit.subtitle', ''))
check('the header\'s Ask Agentiko is secondary, so Create composition is the one primary', named('Button', 'dashboard-ask-agentiko')['spec']['widgetData']['type'], 'default')
ids = lambda hh: [i['resourceRefId'] for i in hh['items']]  # noqa: E731
check('the header offers Ask Agentiko and Create composition', ids(head(BP)), ['dashboard-ask-agentiko', 'new-composition'])
check('with no blueprint to create from, Create composition is left out (it would lead nowhere)', ids(head([])), ['dashboard-ask-agentiko'])

empty = lambda **d: resolved('Result', 'dashboard-first-visit-empty-result', d)  # noqa: E731
check('nothing shared: says so', (empty(none=True)['titleKey'], empty(none=True)['subTitleKey']), ('app.dashboard.first-visit.none-title', 'app.dashboard.first-visit.none-text'))
check('no namespace to create in: "You cannot create compositions yet"', (empty(noNamespace=True)['titleKey'], empty(noNamespace=True)['subTitleKey']), ('app.dashboard.first-visit.no-namespace-title', 'app.dashboard.first-visit.no-namespace-text'))
check('a failed read is said apart from nothing shared (and wins over it)', (empty(readFailed=True, none=True)['titleKey'], empty(readFailed=True)['subTitleKey']), ('app.dashboard.first-visit.failed-title', 'app.dashboard.first-visit.failed-text'))

for k in ('which', 'diff', 'first'):
    w = named('Button', f'dashboard-help-{k}')['spec']['widgetData']
    path = w['actions']['navigate'][0]['path']
    q = parse_qs(urlparse(path).query)
    check(f'help {k}: a SECONDARY Agentiko button (type default: outlined; locked where Agentiko is off), a plain navigate that seeds the question', (w['intent'], w['type'], urlparse(path).path, q['ask'] == [w['label']]), ('agentiko', 'default', '/dashboard', True))
check('the help card holds its text and one row of the three questions', [i['resourceRefId'] for i in named('Card', 'dashboard-help')['spec']['widgetData']['items']], ['dashboard-help-text', 'dashboard-help-questions'])
check('the questions are one row (wrapping when narrow), the three buttons', ([i['resourceRefId'] for i in named('Flex', 'dashboard-help-questions')['spec']['widgetData']['items']], named('Flex', 'dashboard-help-questions')['spec']['widgetData']['vertical']), (['dashboard-help-which', 'dashboard-help-diff', 'dashboard-help-first'], False))
check('what you can do here is plain lines of text, not a card', (named('Flex', 'dashboard-scope')['kind'], [i['resourceRefId'] for i in named('Flex', 'dashboard-scope')['spec']['widgetData']['items']]), ('Flex', ['dashboard-scope-create', 'dashboard-scope-managed']))
bp = lambda n: resolved('Listy', 'dashboard-blueprints', {'blueprints': [{'name': f'b{i}', 'createHref': f'/x/{i}'} for i in range(n)]})['grid']
check('the blueprints fill the row: one is the full width, two are halves, three and more are three columns (one column on a phone)',
      [(bp(n)['column'], bp(n)['lg'], bp(n)['md'], bp(n)['xs']) for n in (0, 1, 2, 3, 6)], [(1, 1, 1, 1), (1, 1, 1, 1), (2, 2, 2, 1), (3, 3, 2, 1), (3, 3, 2, 1)])
sc = lambda **d: resolved('Paragraph', 'dashboard-scope-create', d)  # noqa: E731
check('the scope card names the namespace they may create in, as it is, and says nothing of one when there is none',
      (sc(blueprints=BP)['textKey'], sc(blueprints=BP)['textParams']['namespace'], sc(blueprints=[])['textKey']),
      ('app.dashboard.first-visit.scope-create-ns', 'alex', 'app.dashboard.first-visit.scope-create'))

# the Welcome tiles are gone: no widget points at the Marketplace from here
check('no first-visit widget sends a newcomer to the Marketplace', [d['metadata']['name'] for d in DOCS if 'spec' in d and d['metadata']['name'].startswith(('dashboard-first-visit', 'dashboard-help', 'dashboard-blueprints', 'dashboard-scope')) and '/marketplace' in json.dumps(d['spec'])], [])

for f in failures:
    print(f'FAIL  {f}')
print(f'{"FAILED" if failures else "ok"}: dashboard first visit and default guide ({len(failures)} failure(s))')
sys.exit(1 if failures else 0)
