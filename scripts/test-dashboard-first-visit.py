#!/usr/bin/env python3
"""The dashboard's FIRST VISIT and its default guide (P3, portal.guideSteps), over the charts' OWN jq.

A person who has just signed in and owns no composition used to meet the inbox with its zero figures and four welcome tiles that pointed at the
Marketplace. The page's job for them is one thing, to create the first composition, so the root now places the first visit instead
(the page root: flex.dashboard-flex.yaml): a header that says where what they create lives, the guide, the blueprints they may create from and why there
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
check('every text carries its key and the English beside it', all(i['titleKey'] and i['title'] and i['descriptionKey'] and i['description'] and i['whoKey'] and i['who'] for i in g['defaultGuide']['items']), True)
check('who acts in each step is the shared message (the Steps widget writes "Step N", "Now" and the tick itself): no eyebrow of our own',
      ([(i['who'], i['whoKey']) for i in g['defaultGuide']['items']], any('eyebrow' in i for i in g['defaultGuide']['items'])),
      ([('You', 'app.shared.steps.who-you'), ('You', 'app.shared.steps.who-you'), ('The platform', 'app.shared.steps.who-platform'), ('You', 'app.shared.steps.who-you')], False))
g = guide([comp('web', CREATING, '2026-12-14T10:00:00Z', managed=[])])
check('a composition being created: 1 and 2 done, Krateo creating it', (g['defaultGuide']['phase'], statuses(g), g['defaultGuide']['done']), ('creating', ['finish', 'finish', 'process', 'wait'], 2))
g = guide([comp('web', FAILING, '2026-12-14T10:00:00Z')])
check('a failed one: step 3 is an error, and the guide says it needs attention', (g['defaultGuide']['phase'], statuses(g), g['defaultGuide']['titleKey']),
      ('failed', ['finish', 'finish', 'error', 'wait'], 'app.dashboard.guide-default.title-failed-named'))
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
check('the card names its progress (a key and its numbers, no English sentence) and the pieces of the default guide', ((lambda c: (c['extraKey'], c['extraParams']))(card(source='default', defaultGuide={'done': 2, 'total': 4})), [i['resourceRefId'] for i in card(source='default', defaultGuide={'intro': 'x'})['items']]),
      (('app.dashboard.guide.progress', {'done': 2, 'total': 4}), ['dashboard-guide-heading', 'dashboard-guide-intro', 'dashboard-guide-default-steps']))
check('no intro line while it is being created (step 3 says it, once): the paragraph is not placed', [i['resourceRefId'] for i in card(source='default', defaultGuide={'intro': ''})['items']], ['dashboard-guide-heading', 'dashboard-guide-default-steps'])
check('acmp\'s steps are the card\'s only body', [i['resourceRefId'] for i in card(source='acmp', counts={'done': 1, 'checkable': 3})['items']], ['dashboard-guide-steps'])
check('the Hide button is the card\'s extra', named('Card', 'dashboard-guide-card')['spec']['widgetData']['extraRefId'], 'dashboard-guide-hide')
dg = {'defaultGuide': {'items': [{'who': 'w', 'whoKey': 'wk', 'title': 't', 'titleKey': 'tk', 'description': 'd', 'descriptionKey': 'dk', 'status': s} for s in ('finish', 'process', 'wait', 'wait')]}}
st = resolved('Steps', 'dashboard-guide-default-steps', dg)
check('the steps are drawn as bars, the current one is the first not done', (st['variant'], st['current'], [i['status'] for i in st['items']]), ('bars', 1, ['finish', 'process', 'wait', 'wait']))
check('the Steps widget is given who and its key (the shared message), and no eyebrow of ours: the actor is drawn between "Step N" and "Now"',
      ([(i.get('who'), i.get('whoKey')) for i in st['items']][:2], any('eyebrow' in i for i in st['items'])), ([('w', 'wk'), ('w', 'wk')], False))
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
# The first visit is the root's own items (no Flex of its own: a round saved), so it is the root answering a first visit.
check('the first visit: header, trial, body (the guide is the body\'s to place)', flex('page-dashboard', available=True, sections=[], firstVisit=True),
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
bl = resolved('Listy', 'dashboard-blueprints', {'blueprints': BP})
check('the header and the way to all of them say how many: Blueprints you can use · 2 / See all 2 blueprints →',
      (bl['headerKey'], bl['headerParams'], bl['footerKey'], bl['footerParams'], bl['footerNavigateTo']),
      ('app.dashboard.first-visit.blueprints-header-count', {'count': 2}, 'app.dashboard.first-visit.blueprints-see-all', {'count': 2}, '/blueprints'))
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


# --- 3b. THE STEPS SAY WHERE THE PERSON REALLY IS -----------------------------------------------------------------
def versioned(c, version='v1-4-0'):
    return {**c, 'kind': 'WebApp', 'av': 'composition.krateo.io/' + version}


def descs(g):
    return [(i['descriptionKey'].rsplit('.', 1)[1], i['descriptionParams']) for i in g['defaultGuide']['items']]


g = guide([versioned(comp('my-web-app', CREATING, '2026-12-14T10:00:00Z', managed=[]))])
check('creating: the blueprint and its version, when it was sent, how long, and what comes after',
      descs(g), [('step1-done', {'kind': 'WebApp', 'version': '1.4.0'}), ('step2-done', {'ago': '{ago:2026-12-14T10:00:00Z}'}), ('step3-desc', {}), ('step4-creating', {})])
check('creating: the English beside each key says it', [i['description'] for i in g['defaultGuide']['items']],
      ['WebApp 1.4.0', 'Sent {ago:2026-12-14T10:00:00Z}', 'Usually 1–3 minutes. You can watch it here.', 'When it is ready'])
check('creating: the heading names the composition', (g['defaultGuide']['titleKey'], g['defaultGuide']['titleParams'], g['defaultGuide']['title']),
      ('app.dashboard.guide-default.title-creating-named', {'name': 'my-web-app'}, 'Krateo is creating my-web-app'))
SCHEMA_MSG = "values don't meet the specifications of the schema(s) in the following chart(s):\nwebapp:\n- replicas: Must be greater than or equal to 1\n- (root): Additional property global is not allowed"
g = guide([versioned(comp('my-web-app', [cond('Ready', 'False', 'InstallFailing', SCHEMA_MSG)], '2026-12-14T10:00:00Z'))])
check('failed on a value the schema refused: it says so, and the heading names what failed',
      (descs(g)[2:], g['defaultGuide']['title'], g['defaultGuide']['titleKey']),
      ([('step3-failed-value', {}), ('step4-failed', {})], 'Krateo could not create my-web-app', 'app.dashboard.guide-default.title-failed-named'))
g = guide([versioned(comp('my-web-app', FAILING, '2026-12-14T10:00:00Z'))])
check('failed for any other reason: stopped, with no claim about a value', descs(g)[2:], [('step3-failed', {}), ('step4-failed', {})])
g = guide([])
check('no composition yet: the plain steps, no data in them', descs(g), [('step1-desc', {}), ('step2-desc', {}), ('step3-desc', {}), ('step4-desc', {})])


# --- 4. THE FIRST COMPOSITION'S CARD (P1, P2) --------------------------------------------------------------------
def compx(name, conds, ts, kind='WebApp', **status):
    return {**comp(name, conds, ts, **status), 'kind': kind, 'av': 'composition.krateo.io/v1'}


g = guide([compx('web', CREATING, '2026-12-14T10:00:00Z', managed=[{'path': 'x'}], healthyChildrenCount=2, managedChildrenCount=3)])
first = g['first']
check('creating: the card is the creating one, about the composition, with its route and the counts core-provider wrote',
      (first['card'], first['name'], first['href'], first['ro']['resources'], first['ro']['percent']),
      ('creating', 'web', '/compositions/alex/web?apiVersion=composition.krateo.io%2Fv1&kind=WebApp', {'ready': 2, 'total': 3}, 66))
check('no composition: no card', guide([])['first'], None)
g = guide([compx('web', FAILING, '2026-12-14T10:00:00Z', installRecovery={'count': 3, 'reason': 'Failed'}, installFailures={'count': 3, 'lastError': 'values do not match the schema'})])
check('failed: the card, with the platform\'s own words (P2) and its retries', (g['first']['card'], g['first']['failure']['lastError'], g['first']['failure']['retries']['count']), ('failed', 'values do not match the schema', 3))
g = guide([compx('web', [cond('Ready', 'False', 'InstallFailing', SCHEMA_MSG)], '2026-12-14T10:00:00Z')])
check('failed on the schema: each refused value as the controller worded it, the root one with no field of the person\'s',
      g['first']['failure']['fields'], [{'field': '', 'message': 'Additional property global is not allowed'}, {'field': 'replicas', 'message': 'Must be greater than or equal to 1'}])
g = guide([compx('web', FAILING, '2026-12-14T10:00:00Z')])
check('failed for another reason: no field is made up', g['first']['failure']['fields'], [])
g = guide([compx('web', FAILING, '2026-12-14T10:00:00Z', installRecovery={'count': 3, 'reason': 'Failed'}, installFailures={'count': 3, 'lastError': 'values do not match the schema'})])
check('failed: the sentence has its catalog key (Ready False InstallFailing)', (g['first']['failure']['sentence'] != '', g['first']['failure']['sentenceKey']), (True, 'app.shared.reason-composition.ready-false-install-failing'))
g = guide([compx('old', READY, '2026-12-01T10:00:00Z', managed=[], url='https://old.example.com'), compx('new', FAILING, '2026-12-14T10:00:00Z')])
check('once any composition is Ready the card is about it, not the newest failure', (g['first']['name'], g['first']['card']), ('old', 'ready'))
g = guide([compx('p', [cond('Ready', 'True', 'ReconcilePaused')], '2026-12-14T10:00:00Z')])
check('a paused composition has no card (nothing is being created, and it is not Ready)', g['first']['card'], None)

fc_gate = lambda **d: [i['resourceRefId'] for i in resolved('Flex', 'dashboard-first-composition', d)['items']]  # noqa: E731
FIRST = {'name': 'web', 'ns': 'alex', 'kind': 'WebApp', 'ts': '2026-12-14T10:00:00Z', 'href': '/compositions/alex/web', 'card': 'creating', 'ro': {'stages': [], 'resources': None, 'address': None}, 'failure': {}}
FAILED_FIRST = lambda fields: {**FIRST, 'card': 'failed', 'ro': {**FIRST['ro'], 'phase': 'failed'}, 'failure': {'sentence': 's', 'sentenceKey': 'k', 'message': 'm', 'lastError': '', 'retries': None, 'fields': fields}}  # noqa: E731
refused = lambda fields: [i['resourceRefId'] for i in resolved('Card', 'dashboard-fc-card', {'first': FAILED_FIRST(fields)})['items'] if i['resourceRefId'] == 'dashboard-fc-refused']  # noqa: E731
check('the refused values are drawn only when the controller named some', (refused([{'field': 'replicas', 'message': 'Must be greater than or equal to 1'}]), refused([])), (['dashboard-fc-refused'], []))
rp = resolved('Paragraph', 'dashboard-fc-refused', {'first': FAILED_FIRST([{'field': 'replicas', 'message': 'Must be greater than or equal to 1'}, {'field': '', 'message': 'Additional property global is not allowed'}])})
check('each refused value is the controller\'s own words, the root one without a field', (rp['textKey'], rp['textParams']),
      ('app.dashboard.first-composition.refused', {'count': 2, 'list': 'replicas: Must be greater than or equal to 1; Additional property global is not allowed'}))
# THE HEALTH OF THE COMPOSITION THAT IS ON ITS WAY (the lagging line): its own RESTAction, so dashboard-guide, which everybody reads on every visit, stays small.
steps = {st['name']: st for st in named('RESTAction', 'dashboard-first-composition-health')['spec']['api']}
guide_ra = named('RESTAction', 'dashboard-guide')
check('the replicas read is not part of dashboard-guide (which every visit reads): no per-object step, and its filter stays small',
      ([n for n in ('focusKinds', 'found', 'apiresources', 'resources') if any(st['name'] == n for st in guide_ra['spec']['api'])], len(guide_ra['spec']['filter']) < 100000), ([], True))
KINDS = [{'plural': 'webapps', 'version': 'v1', 'kind': 'WebApp'}, {'plural': 'databases', 'version': 'v1', 'kind': 'Database'}]
iterate = lambda **d: jq(steps['found']['dependsOn']['iterator'], d)  # noqa: E731
newest = [compx('old', CREATING, '2026-12-01T10:00:00Z'), {**compx('db', CREATING, '2026-12-14T10:00:00Z', kind='Database'), 'av': 'composition.krateo.io/v1'}]
check('found runs after focusKinds and reads the ONE newest composition, by name, at its plural',
      (steps['found']['dependsOn']['name'], iterate(allCompositions=newest, focusKinds=KINDS), steps['found']['path'].startswith('${ "/apis/composition.krateo.io/" + (.version) + "/namespaces/')),
      ('focusKinds', [{'plural': 'databases', 'version': 'v1', 'name': 'db', 'namespace': 'alex'}], True))
check('no composition, or no readable kind for it: nothing is called (found yields no element)',
      (iterate(allCompositions=[], focusKinds=KINDS), iterate(allCompositions=newest, focusKinds=[]), iterate(allCompositions=newest, focusKinds=[KINDS[0]])), ([], [], []))
readyOne = [compx('old', READY, '2026-12-01T10:00:00Z'), *newest[1:]]
check('a returning person (one of their compositions is Ready) or a newest that is Ready: the pick ends the read, no object is fetched',
      (iterate(allCompositions=readyOne, focusKinds=KINDS), iterate(allCompositions=[compx('only', READY, '2026-12-14T10:00:00Z')], focusKinds=KINDS)), ([], []))
FOUND = [{'_cn': 'db', '_cns': 'alex', '_capi': 'composition.krateo.io/v1', '_ckind': 'Database', '_meta': True},
         {'_cn': 'db', '_cns': 'alex', '_capi': 'composition.krateo.io/v1', '_ckind': 'Database', '_getpath': '/apis/apps/v1/namespaces/alex/statefulsets/db', '_gvpath': '/apis/apps/v1/statefulsets'}]
check('resources fetches the ONE focus composition\'s managed objects (the iterators bind its name and namespace without losing the dict); none for another composition or for a returning person',
      (jq(steps['resources']['dependsOn']['iterator'], {'allCompositions': newest, 'found': FOUND}),
       jq(steps['resources']['dependsOn']['iterator'], {'allCompositions': [compx('other', CREATING, '2026-12-15T10:00:00Z')], 'found': FOUND}),
       # a returning person: `found` yielded nothing (above), so there is nothing to iterate
       jq(steps['resources']['dependsOn']['iterator'], {'allCompositions': readyOne, 'found': []})),
      ([{'g': 'apps', 'v': 'v1', 'ns': 'alex', 'pl': 'statefulsets', 'nm': 'db'}], [], []))
check('the later steps (apiresources, resources) iterate found, and every step continues on error',
      (steps['apiresources']['dependsOn']['name'], steps['resources']['dependsOn']['name'], all(steps[n].get('continueOnError') for n in ('focusKinds', 'found', 'resources'))), ('found', 'found', True))
lag = {'kind': 'Deployment', 'name': 'web', 'ready': 0, 'desired': 2}
lg = lambda **f: resolved('Paragraph', 'dashboard-fc-lagging', {'lagging': lag, **f})  # noqa: E731
check('the lagging line: its key and the workload as arguments (never a guess)', (lg()['textKey'], lg()['textParams']),
      ('app.dashboard.fc.lagging', {'kind': 'deployment', 'name': 'web', 'ready': 0, 'desired': 2}))
slot = lambda **d: [i['resourceRefId'] for i in resolved('Flex', 'dashboard-fc-lagging-slot', d)['items']]  # noqa: E731
check('the slot holds the line only when a workload is short, and nothing (no empty row) otherwise', (slot(lagging=lag), slot(lagging=None), slot()), (['dashboard-fc-lagging'], [], []))
check('the card mounts the slot while creating, after the stages, and only then',
      ([i['resourceRefId'] for i in resolved('Card', 'dashboard-fc-card', {'first': {**FIRST, 'card': 'creating', 'ro': {**FIRST['ro'], 'resources': {'ready': 1, 'total': 3}}}})['items']],
       [i['resourceRefId'] for i in resolved('Card', 'dashboard-fc-card', {'first': {**FIRST, 'card': 'ready', 'ro': {**FIRST['ro']}}})['items']]),
      (['dashboard-fc-stages', 'dashboard-fc-lagging-slot', 'dashboard-fc-foot'], []))
check('the card is drawn for the default guide only, never for an admin, over a failed read, or with nothing to show',
      (fc_gate(source='default', first=FIRST), fc_gate(source='acmp', first=FIRST), fc_gate(source='default', first=FIRST, isAdmin=True), fc_gate(source='default', first=FIRST, compositionsFailed=True), fc_gate(source='default', first=None)),
      (['dashboard-fc-card'], [], [], [], []))
fc = lambda card, **ro: resolved('Card', 'dashboard-fc-card', {'first': {**FIRST, 'card': card, 'ro': {**FIRST['ro'], **ro.get('ro', {})}, 'failure': ro.get('failure', {})}})  # noqa: E731
ids_of = lambda c: [i['resourceRefId'].removeprefix('dashboard-fc-') for i in c['items']]  # noqa: E731
check('creating: the stages across and the foot (no bar: the stages say the same, no separate meta paragraph: the title says it)',
      (ids_of(fc('creating')), ids_of(fc('creating', ro={'resources': {'ready': 1, 'total': 3}}))), (['stages', 'lagging-slot', 'foot'], ['stages', 'lagging-slot', 'foot']))
check('failed: the sentence when the table has one, the fallback when it has none; the platform\'s words when there are some; the foot',
      (ids_of(fc('failed', failure={'sentence': 'Fix it.', 'message': 'm', 'retries': {'count': 1, 'line': 'l'}})), ids_of(fc('failed', failure={'sentence': '', 'message': '', 'lastError': ''}))),
      (['failure', 'said-title', 'said', 'foot'], ['failure-fallback', 'foot']))
foot = lambda card, **f: resolved('Flex', 'dashboard-fc-foot', {'first': {**FIRST, 'card': card, 'failure': f}})  # noqa: E731
check('the foot is one line: the sentence at the left (creating: the note; failed with attempts: how many), the buttons at the right, alone at the right without a sentence',
      [([i['resourceRefId'].removeprefix('dashboard-fc-') for i in foot(c, **f)['items']], foot(c, **f)['justify']) for c, f in (('creating', {}), ('failed', {'retries': {'count': 3}}), ('failed', {}), ('ready', {}))],
      [(['note', 'actions'], 'space-between'), (['retry', 'actions'], 'space-between'), (['actions'], 'flex-end'), (['actions'], 'flex-end')])
check('the stages go across (the widget takes them down on a phone)', named('Steps', 'dashboard-fc-stages')['spec']['widgetData']['orientation'], 'horizontal')
tt = resolved('Card', 'dashboard-fc-card', {'first': FIRST})
check('the title is one line, a catalog message: name, kind and namespace (the age waits for a Card title that carries time tokens: only `extra` does)', (tt['titleKey'], tt['titleParams']),
      ('app.dashboard.fc.title', {'name': 'web', 'kind': 'WebApp', 'namespace': 'alex'}))
check('ready: the card body is only the foot when there is an address; with none the button stands in the header and the card has no body',
      (ids_of(fc('ready', ro={'address': {'url': 'https://a.example.com', 'open': True, 'label': 'Open'}})), ids_of(fc('ready')),
       [fc('ready', ro={'address': {'url': 'https://a.example.com'}}).get('extraRefId'), fc('ready').get('extraRefId'), fc('creating').get('extraRefId')]),
      (['foot'], [], ['', 'dashboard-fc-actions', '']))
check('the badge says where it is, as a catalog message (singular, not the chips\' plural): creating, not ready (error), ready (success)', [(fc(c)['extraKey'], fc(c)['extraStatus']) for c in ('creating', 'failed', 'ready')],
      [('app.dashboard.fc.badge-creating', 'processing'), ('app.dashboard.fc.badge-not-ready', 'error'), ('app.dashboard.fc.badge-ready', 'success')])
check('its English fallback is true for every state (a literal cannot follow the state: lint-chart-keys keeps a keyed literal static)', [fc(c)['extra'] for c in ('creating', 'failed', 'ready')], ['Status'] * 3)
st = lambda **ro: resolved('Steps', 'dashboard-fc-stages', {'first': {**FIRST, 'ro': {'stages': [{'key': k, 'label': k, 'labelKey': 'k.' + k, 'state': v} for k, v in (('accepted', 'done'), ('installing', 'done'), ('installed', 'done'), ('ready', 'current'))], **ro}}})  # noqa: E731
got = st(resources={'ready': 2, 'total': 3})
check('the stages: the fourth reads Resources ready N of M as a catalog message; without counts it is plain Ready, never 0 of M',
      ([(i['title'], i['status']) for i in got['items']], got['items'][3]['titleKey'], got['current'], st(resources=None)['items'][3]['title']),
      ([('accepted', 'finish'), ('installing', 'finish'), ('installed', 'finish'), ('Resources ready: 2 of 3', 'process')], 'app.compositions.rollout.resources-ready', 3, 'ready'))
txt = lambda name, **f: resolved('Paragraph', name, {'first': {**FIRST, **f}})['text']  # noqa: E731
rt = resolved('Paragraph', 'dashboard-fc-retry', {'first': {**FIRST, 'failure': {'retries': {'count': 3, 'line': 'Install retried 3 times.', 'lineKey': 'app.compositions.failure.retried', 'lineParams': {'count': 3, 'hasAt': 'no', 'at': '', 'reason': 'failed'}}}}})
check('the retry line says the attempts so far, the catalog\'s: its key, the count as the one argument (one thing with the title: the install failed and Krateo keeps trying)', (rt['textKey'], rt['textParams']), ('app.dashboard.fc.attempts', {'count': 3}))
fk = lambda **f: resolved('Paragraph', 'dashboard-fc-failure', {'first': {**FIRST, 'failure': f}})  # noqa: E731
check('the failure sentence is a catalog key when the guide has one (the shared reason sentences), the English beside it', (fk(sentence='Fix it.', sentenceKey='app.shared.reason-composition.ready-false-install-failing')['textKey'], fk(sentence='Fix it.')['textKey']),
      ('app.shared.reason-composition.ready-false-install-failing', ''))
check('the platform\'s words, verbatim: the message, then the chart\'s last error', (txt('dashboard-fc-said', failure={'message': 'Helm install failed', 'lastError': 'values do not match'}), txt('dashboard-fc-failure', failure={'sentence': 'Fix it.'})),
      ('Helm install failed · values do not match', 'Fix it.'))
check('ready: the address is at the left of the foot line with Open composition at the right; without an address the button is alone at the right',
      [([i['resourceRefId'].removeprefix('dashboard-fc-') for i in foot('ready', **{})['items']], foot('ready')['justify'])] + [([i['resourceRefId'].removeprefix('dashboard-fc-') for i in resolved('Flex', 'dashboard-fc-foot', {'first': {**FIRST, 'card': 'ready', 'ro': {**FIRST['ro'], 'address': {'url': 'https://a.example.com'}}}})['items']], resolved('Flex', 'dashboard-fc-foot', {'first': {**FIRST, 'card': 'ready', 'ro': {**FIRST['ro'], 'address': {'url': 'https://a.example.com'}}}})['justify'])],
      [(['actions'], 'flex-end'), (['address', 'actions'], 'space-between')])
check('the address is one copyable line', (named('Paragraph', 'dashboard-fc-address')['spec']['widgetData']['copyable'], txt('dashboard-fc-address', ro={'address': {'url': 'https://a.example.com'}})), (True, 'https://a.example.com'))
acts = lambda card, **ro: [i['resourceRefId'].removeprefix('dashboard-fc-') for i in resolved('Flex', 'dashboard-fc-actions', {'first': {**FIRST, 'card': card, 'ro': {**FIRST['ro'], **ro}}})['items']]  # noqa: E731
check('actions: the composition\'s page, Agentiko\'s question while creating or stopped',
      (acts('creating'), acts('failed'), acts('ready'), acts('ready', address={'url': 'https://a', 'open': True, 'label': 'Open'})),
      (['open', 'ask-creating', 'create-another'], ['open', 'ask-failed'], ['open'], ['open']))
btn = lambda name: resolved('Button', name, {'first': {**FIRST, 'ro': {'address': {'url': 'https://a.example.com', 'label': 'Open orders'}}}})  # noqa: E731
check('Create another composition → is a link to the blueprints the person can create from', (btn('dashboard-fc-create-another')['type'], btn('dashboard-fc-create-another')['label'], btn('dashboard-fc-create-another')['actions']['navigate'][0]['path']), ('link', 'Create another composition →', '/blueprints'))
check('Open composition goes to its page', btn('dashboard-fc-open')['actions']['navigate'][0]['path'], '/compositions/alex/web')
for n in ('dashboard-fc-ask-creating', 'dashboard-fc-ask-failed'):
    w = btn(n)
    path = w['actions']['navigate'][0]['path']
    check(f'{n}: a SECONDARY Agentiko button (locked where Agentiko is off) whose question names the composition', (w['intent'], w['type'], urlparse(path).path, 'web' in parse_qs(urlparse(path).query)['ask'][0] and 'alex' in parse_qs(urlparse(path).query)['ask'][0]), ('agentiko', 'default', '/dashboard', True))
check('no button of the card is a primary: the page has one, Create composition', [d['metadata']['name'] for d in DOCS if d.get('kind') == 'Button' and d['metadata']['name'].startswith('dashboard-fc-') and d['spec']['widgetData'].get('type') not in ('default', 'link')], [])

# the Welcome tiles are gone: no widget points at the Marketplace from here
check('no first-visit widget sends a newcomer to the Marketplace', [d['metadata']['name'] for d in DOCS if 'spec' in d and d['metadata']['name'].startswith(('dashboard-first-visit', 'dashboard-help', 'dashboard-blueprints', 'dashboard-scope')) and '/marketplace' in json.dumps(d['spec'])], [])

for f in failures:
    print(f'FAIL  {f}')
print(f'{"FAILED" if failures else "ok"}: dashboard first visit and default guide ({len(failures)} failure(s))')
sys.exit(1 if failures else 0)
