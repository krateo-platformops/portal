#!/usr/bin/env python3
"""The dashboard's FIRST VISIT and its default guide (P3, portal.guideSteps), over the charts' OWN jq.

A person who has just signed in and owns no composition used to meet the inbox with its zero figures and four welcome tiles that pointed at the
Marketplace. The page's job for them is one thing, to create the first composition, so the root now places the first visit instead
(the page root: flex.dashboard-flex.yaml): a header that says where what they create lives, the guide, the blueprints they may create from and why there
may be none, an Agentiko help card whose buttons stay LOCKED where Agentiko is off, and what they can do here. Every widget is read here through
the jq it ships with, over the answers of the RESTActions it binds.

  1. THE GUIDE (P3): the default four steps for each phase of a person's compositions (none, creating, failed, ready); a step is Done only when what
     it says has happened; the platform's guide, when configured, replaces them; a failed read of the compositions draws no default guide at all.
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
import re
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


def put(obj, path, value):
    """Set `value` at a forPath such as `actions.openDrawer[0].extrasValues.name` (a plain name sets a top-level key)."""
    keys = [int(k) if k.isdigit() else k for k in re.findall(r'[^.\[\]]+', path)]
    for k in keys[:-1]:
        obj = obj[k]
    obj[keys[-1]] = value


def resolved(kind, name, data):
    """The widget's widgetData with every top-level forPath of its widgetDataTemplate applied over `data`."""
    spec = named(kind, name)['spec']
    out = json.loads(json.dumps(spec.get('widgetData', {})))
    for t in spec.get('widgetDataTemplate', []):
        put(out, t['forPath'], jq(unwrap(t['expression']), data))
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


def guide(items, platform=None, **extra):
    return jq(ra('dashboard-guide'), {'username': 'alex', 'guide': platform, 'allCompositions': items, **extra})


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
check('once it is created, step 3 says nothing more (no released key for a finished step, and the old "usually 1-3 minutes" no longer applies)', (g['defaultGuide']['items'][2]['description'], g['defaultGuide']['items'][2]['descriptionKey'], g['defaultGuide']['items'][2]['status']), ('', '', 'finish'))
check('once it is Ready, step 4 says nothing either (its title is the composition\'s name and its link is all that is left); before that its sentence stays', (g['defaultGuide']['items'][3]['description'], g['defaultGuide']['items'][3]['descriptionKey'], guide([comp('web', CREATING, '2026-12-14T10:00:00Z', managed=[])])['defaultGuide']['items'][3]['descriptionKey']), ('', '', 'app.dashboard.guide-default.step4-creating'))
check('ready: the guide names the composition ("web is ready"), step 4 (the person\'s own act) is still the one to do, never ticked without an address that opens',
      (g['defaultGuide']['phase'], statuses(g), g['defaultGuide']['titleKey'], g['defaultGuide']['done']), ('ready', ['finish', 'finish', 'finish', 'process'], 'app.dashboard.guide-default.title-ready-named', 3))
check('ready: the heading carries the name as its parameter, with the English beside it', (g['defaultGuide']['titleParams'], g['defaultGuide']['title']), ({'name': 'web'}, 'web is ready'))
# HOW LONG IT TOOK: creation to status.firstReadyTime, in whole minutes and seconds, only when the platform recorded both
took = lambda fr, ts='2026-12-14T10:00:00Z': guide([comp('web', READY, ts, managed=[], **({'firstReadyTime': fr} if fr else {}))])['defaultGuide']  # noqa: E731
check('it took: 2 minutes and 10 seconds, as parameters of one whole message',
      (lambda d: (d['introKey'], d['introParams']))(took('2026-12-14T10:02:10Z')), ('app.dashboard.guide-default.intro-ready-took', {'minutes': 2, 'seconds': 10, 'both': 'yes'}))
check('it took: whole minutes say no seconds, under a minute says no minutes (the message leaves the part out, never "0 minutes")',
      (took('2026-12-14T10:02:00Z')['introParams'], took('2026-12-14T10:00:45Z')['introParams']), ({'minutes': 2, 'seconds': 0, 'both': 'no'}, {'minutes': 0, 'seconds': 45, 'both': 'no'}))
check('control: no time recorded, a time before the creation or inside the same second says the plain ready line, never a made-up duration',
      [took(fr)['introKey'] for fr in (None, '2026-12-14T09:59:00Z', '2026-12-14T10:00:00Z', 'not a time')], ['app.dashboard.guide-default.intro-ready'] * 4)
check('the intro paragraph hands the parameters to the message', resolved('Paragraph', 'dashboard-guide-intro', {'defaultGuide': took('2026-12-14T10:02:10Z')})['textParams'], {'minutes': 2, 'seconds': 10, 'both': 'yes'})
g = guide([comp('web', READY, '2026-12-14T10:00:00Z', managed=[], url='https://web.example.com')])
check('ready with an address that opens: all four done', (statuses(g), g['defaultGuide']['done']), (['finish'] * 4, 4))
g = guide([comp('old', READY, '2026-12-01T10:00:00Z', managed=[]), comp('new', FAILING, '2026-12-14T10:00:00Z')])
check('any ready composition makes the guide ready, even when the newest failed', g['defaultGuide']['phase'], 'ready')
g = guide([comp('a', CREATING, '2026-12-01T10:00:00Z'), comp('b', FAILING, '2026-12-14T10:00:00Z')])
check('the phase is the NEWEST composition\'s when none is ready', g['defaultGuide']['phase'], 'failed')

platform_guide = {'steps': [{'id': 'signin', 'title': 'Sign in', 'actor': 'tenant', 'description': 'd', 'doneWhen': {'authenticated': True}}]}  # the guide stage's own filtered answer
g = guide([], platform=platform_guide)
check('the platform guide configured with something to check: its guide, not the default four', (g['source'], g['counts']['checkable'], g['failed']), ('acmp', 1, False))
g = guide([], platform=None)
check('no platform guide ConfigMap: the default four (a person without one used to get no guide)', (g['source'], g['failed']), ('default', True))
g = guide([], platform={'steps': [{'id': 'm', 'title': 'Manual', 'actor': 'tenant', 'description': '', 'doneWhen': {'manual': True}}]})
check('a platform guide whose steps cannot be checked: the default four', g['source'], 'default')
g = guide([], allCompositionsError=[{'code': 500}])
check('a failed read of the compositions is said, and the default guide is not drawn over it', g['compositionsFailed'], True)

gate = lambda **d: [] if resolved('Card', 'dashboard-guide-card', d).get('hidden', False) else ['dashboard-guide-card']  # noqa: E731  (the card says for itself whether it is drawn)
check('the card is drawn for the default guide, for the platform\'s with steps to check, never for an admin, never over a failed read',
      (gate(source='default'), gate(source='acmp', counts={'checkable': 2}), gate(source='acmp', counts={'checkable': 0}), gate(source='default', isAdmin=True), gate(source='default', compositionsFailed=True)),
      (['dashboard-guide-card'], ['dashboard-guide-card'], [], [], []))
card = lambda **d: resolved('Card', 'dashboard-guide-card', d)  # noqa: E731
check('the card names its progress (a key and its numbers, no English sentence) and the pieces of the default guide', ((lambda c: (c['extraKey'], c['extraParams']))(card(source='default', defaultGuide={'done': 2, 'total': 4})), [i['resourceRefId'] for i in card(source='default', defaultGuide={'intro': 'x'})['items']]),
      (('app.dashboard.guide.progress', {'done': 2, 'total': 4}), ['dashboard-guide-heading', 'dashboard-guide-intro', 'dashboard-guide-default-steps']))
check('no intro line while it is being created (step 3 says it, once): the paragraph is not placed', [i['resourceRefId'] for i in card(source='default', defaultGuide={'intro': ''})['items']], ['dashboard-guide-heading', 'dashboard-guide-default-steps'])
check('the platform\'s steps are the card\'s only body', [i['resourceRefId'] for i in card(source='acmp', counts={'done': 1, 'checkable': 3})['items']], ['dashboard-guide-steps'])
check('the Hide button is the card\'s extra', named('Card', 'dashboard-guide-card')['spec']['widgetData']['extraRefId'], 'dashboard-guide-hide')
dg = {'defaultGuide': {'items': [{'who': 'w', 'whoKey': 'wk', 'title': 't', 'titleKey': 'tk', 'description': 'd', 'descriptionKey': 'dk', 'status': s} for s in ('finish', 'process', 'wait', 'wait')]}}
st = resolved('Steps', 'dashboard-guide-default-steps', dg)
check('the steps are drawn as bars, the current one is the first not done', (st['variant'], st['current'], [i['status'] for i in st['items']]), ('bars', 1, ['finish', 'process', 'wait', 'wait']))
check('the Steps widget is given who and its key (the shared message), and no eyebrow of ours: the actor is drawn between "Step N" and "Now"',
      ([(i.get('who'), i.get('whoKey')) for i in st['items']][:2], any('eyebrow' in i for i in st['items'])), ([('w', 'wk'), ('w', 'wk')], False))
LINKS = lambda items: [i.get('link') for i in items]  # noqa: E731
BP = {'label': 'Browse blueprints', 'labelKey': 'app.dashboard.guide-default.step1-link', 'navigateTo': '/blueprints'}
check('a step\'s link reaches the Steps widget when the guide gives one, and no key appears otherwise',
      (LINKS(resolved('Steps', 'dashboard-guide-default-steps', {'defaultGuide': {'items': [{**dg['defaultGuide']['items'][0], 'link': BP}, dg['defaultGuide']['items'][1]]}})['items']),
       ['link' in i for i in st['items']]), ([BP, None], [False] * 4))
g0 = guide([])['defaultGuide']['items']
check('no composition yet: step 1, the one the person does now, links to the blueprints; no other step has a link', LINKS(g0), [BP, None, None, None])
gc = guide([comp('web', CREATING, '2026-12-14T10:00:00Z', managed=[])])['defaultGuide']['items']
check('CONTROL: once a composition exists step 1 is done and has no link', LINKS(gc), [None] * 4)
rdy = {**comp('web', READY, '2026-12-14T10:00:00Z', managed=[]), 'kind': 'WebApp', 'av': 'composition.krateo.io/v1-0-0'}
gr = guide([rdy])['defaultGuide']['items']
check('Ready: step 4 links to the composition\'s own page with the existing Open composition text',
      LINKS(gr), [None, None, None, {'label': 'Open composition', 'labelKey': 'app.dashboard.first-composition.open', 'navigateTo': '/compositions/alex/web?apiVersion=composition.krateo.io%2Fv1-0-0&kind=WebApp'}])
check('a Ready composition whose kind is not known still links to the plain route', LINKS(guide([comp('web', READY, '2026-12-14T10:00:00Z', managed=[])])['defaultGuide']['items'])[3]['navigateTo'], '/compositions/alex/web')
check('CONTROL: failed or still being created gives step 4 no link', [LINKS(guide([comp('web', FAILING, '2026-12-14T10:00:00Z')])['defaultGuide']['items'])[3], LINKS(gc)[3]], [None, None])
check('heading and paragraph take their key from the phase', (resolved('Paragraph', 'dashboard-guide-heading', {'defaultGuide': {'titleKey': 'app.dashboard.guide-default.title-ready'}})['textKey'],
                                                            resolved('Paragraph', 'dashboard-guide-intro', {'defaultGuide': {}})['textKey']),
      ('app.dashboard.guide-default.title-ready', 'app.dashboard.guide-default.intro-first'))

# --- 1b. THE PLATFORM'S OWN COMPOSITIONS ARE NOT THE PERSON'S ----------------------------------------------------------------
# A composition in one of the platform's Namespaces (tenancy.platformNamespaces, the preset kube-system, kube-public, kube-node-lease, krateo-*) is
# the platform's own: a person who can read only those is still at their first visit, and the guide is about what they own elsewhere. The layout
# (the page root's `firstVisit`) and the guide count the same way; the Health card and every other count keep counting everything.
def inns(c, ns):
    return {**c, 'ns': ns}


def layout(items, **extra):
    # `sha256` is a snowplow builtin (the layout names its ConfigMap by it); here a stand-in, the layout's name is not what this reads.
    d = {'username': 'alex', 'allCompositions': items, 'admin': [{'allowed': False}], **extra}  # an explicit no unless a case says otherwise
    if d['admin'] == 'ABSENT':
        d.pop('admin')   # no `admin` key at all, as when the stage failed
    return jq('def sha256: "0123456789abcdef0123456789abcdef"; ' + ra('dashboard-layout'), d)


PLATFORM = [inns(comp(f'platform-{n}', READY, f'2026-12-1{n % 10}T10:00:00Z'), 'krateo-system') for n in range(17)]
lay = layout(PLATFORM)
check('17 Ready compositions in the platform Namespace and none elsewhere: the layout says first visit, owning none', (lay['firstVisit'], lay['owned']), (True, 0))
g = guide(PLATFORM)
check('... and the guide is the first one, owning none, with no card', (g['owned'], g['defaultGuide']['phase'], g['first']), (0, 'first', None))
mine = comp('web', CREATING, '2026-12-14T10:00:00Z', managed=[])
mine['kind'], mine['av'] = 'WebApp', 'composition.krateo.io/v1'
lay = layout(PLATFORM + [mine])
check('one being created elsewhere beside them: not a first visit, owning one', (lay['firstVisit'], lay['owned']), (False, 1))
g = guide(PLATFORM + [mine])
check('... the guide is about that one: creating, owning one, the card names it, not a Ready one of the platform',
      (g['owned'], g['defaultGuide']['phase'], g['first']['name'], g['first']['card']), (1, 'creating', 'web', 'creating'))
g = guide(PLATFORM + [comp('web', READY, '2026-12-14T10:00:00Z', managed=[])])
check('a Ready one of their own beside the platform\'s: the guide is on theirs', (g['owned'], g['first']['name'], g['first']['card']), (1, 'web', 'ready'))
check('no platform Namespace named: the person\'s own ones count as before', (layout([comp('web', READY, '2026-12-14T10:00:00Z')])['owned'], guide([comp('web', READY, '2026-12-14T10:00:00Z')])['owned']), (1, 1))
check('an empty list is a first visit, as before', (layout([])['firstVisit'], layout([])['owned'], guide([])['owned']), (True, 0, 0))
check('the platform prefix is a prefix, not a substring: a Namespace that merely contains it is the person\'s',
      (layout([inns(comp('x', READY, '2026-12-14T10:00:00Z'), 'my-krateo-app')])['owned'], layout([inns(comp('x', READY, '2026-12-14T10:00:00Z'), 'kube-system')])['owned']), (1, 0))
check('a failed read of the compositions is never a first visit, platform or not', layout(PLATFORM, allCompositionsError=[{'code': 500}])['firstVisit'], False)


# THE FIRST VISIT IS NOT AN ADMINISTRATOR'S: its words are addressed to somebody who is not one. An administrator with nothing, or with only the platform's own,
# has the operator page; a person who owns nothing and is explicitly not one gets the first visit. A person whose administrator check gave no answer (the read
# failed) gets neither: no answer is not a no, so they are not told they are not an administrator, and they are not given the operator figures as one either.
ADMIN_YES = [{'verb': 'list', 'group': 'composition.krateo.io', 'resource': '*', 'namespace': '', 'name': '', 'allowed': True}]
ADMIN_NO = [{'verb': 'list', 'group': 'composition.krateo.io', 'resource': '*', 'namespace': '', 'name': '', 'allowed': False}]
for label, items, admin, want in [
        ('an administrator with nothing at all', [], ADMIN_YES, False),
        ('an administrator with only the platform\'s compositions', PLATFORM, ADMIN_YES, False),
        ('a person with nothing who is not an administrator', [], ADMIN_NO, True),
        ('a person with only the platform\'s compositions who is not an administrator', PLATFORM, ADMIN_NO, True),
        ('nothing at all and the administrator check gave no answer (empty)', [], [], False),
        ('nothing at all and the administrator check is absent', [], None, False)]:
    extra = {'admin': 'ABSENT'} if admin is None else {'admin': admin}
    got = layout(items, **extra)
    check(f'{label}: first visit', got['firstVisit'], want)
    check(f'{label}: the page root draws {"the first visit" if want else "the operator page"}',
          [i['resourceRefId'] for i in resolved('Flex', 'page-dashboard', {'available': True, 'sections': [], 'firstVisit': got['firstVisit'], 'isAdmin': got['isAdmin'], 'owned': got['owned']})['items']][:1],
          ['dashboard-first-visit-header'] if want else ['dashboard-page-header'])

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
# The first visit is the root's own items (no Flex of its own, no body Flex between the root and the columns: a round each saved). The root lists the guide's Flex, the columns Row and
# the empty card; each says for itself, from the blueprint read it carries, whether it is drawn (`hidden`).
check('the first visit: header, trial, the guide, the columns and the card that says why (the last waits quietly: it is usually hidden)',
      [(i['resourceRefId'], i.get('skeleton', True)) for i in resolved('Flex', 'page-dashboard', {'available': True, 'sections': [], 'firstVisit': True})['items']],
      [('dashboard-first-visit-header', True), ('dashboard-trial', True), ('dashboard-ai-budget-slot', True), ('dashboard-first-visit-guide', True), ('dashboard-first-visit-columns', True), ('dashboard-first-visit-empty', False)])
hid = lambda kind, name, **d: resolved(kind, name, d).get('hidden', False)  # noqa: E731
drawn = lambda **d: [n for n, k in (('dashboard-first-visit-guide', 'Flex'), ('dashboard-first-visit-columns', 'Row'), ('dashboard-first-visit-empty', 'Card')) if not hid(k, n, **d)]  # noqa: E731
check('blueprints and the guide not hidden: the guide, then the columns', drawn(blueprints=BP, guideHidden=False), ['dashboard-first-visit-guide', 'dashboard-first-visit-columns'])
check('blueprints and the guide hidden by the person: the columns only', drawn(blueprints=BP, guideHidden=True), ['dashboard-first-visit-columns'])
check('no blueprints shared: only the card that says why, never a guide that tells them to pick one',
      (drawn(blueprints=[], none=True, guideHidden=False), drawn(blueprints=[], none=True)), (['dashboard-first-visit-empty'], ['dashboard-first-visit-empty']))
check('no namespace to create in: only the card', drawn(blueprints=[], noNamespace=True), ['dashboard-first-visit-empty'])
check('a failed blueprint read: only the read-failed card, not the guide and not "nothing shared"', drawn(blueprints=[], readFailed=True, guideHidden=False), ['dashboard-first-visit-empty'])
check('the three read the blueprints as the person (the username, for the layout read), and there is no body Flex',
      ([named(k, n)['spec'].get('identityContext') for k, n in (('Flex', 'dashboard-first-visit-guide'), ('Row', 'dashboard-first-visit-columns'), ('Card', 'dashboard-first-visit-empty'))],
       [d['metadata']['name'] for d in DOCS if d.get('kind') == 'Flex' and d['metadata']['name'] == 'dashboard-first-visit-body']), ([['username']] * 3, []))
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
check('the header offers Ask Agentiko and Create composition', ids(head(BP)), ['dashboard-ask-agentiko', 'dashboard-new-composition'])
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
check('the help card holds its text and the three questions itself, with no Flex between the card and the buttons (a round of the page less)', ([i['resourceRefId'] for i in named('Card', 'dashboard-help')['spec']['widgetData']['items']], [d['metadata']['name'] for d in DOCS if d.get('kind') == 'Flex' and d['metadata']['name'] == 'dashboard-help-questions']), (['dashboard-help-text', 'dashboard-help-which', 'dashboard-help-diff', 'dashboard-help-first'], []))
check('what you can do here is plain lines of text, not a card', (named('Flex', 'dashboard-scope')['kind'], [i['resourceRefId'] for i in named('Flex', 'dashboard-scope')['spec']['widgetData']['items']]), ('Flex', ['dashboard-scope-title', 'dashboard-scope-create', 'dashboard-scope-managed']))
# THE EMPTY FIRST VISIT'S WAY TO ASK: Raise a request, only for somebody who has that page, and never over a failed read
emptyids = lambda **d: [i['resourceRefId'] for i in resolved('Card', 'dashboard-first-visit-empty', d)['items']]  # noqa: E731
check('the empty card offers the way to ask where nothing is shared or no namespace allows creating, never over a failed read',
      (emptyids(none=True), emptyids(noNamespace=True), emptyids(readFailed=True)),
      (['dashboard-first-visit-empty-result', 'dashboard-first-visit-empty-ask'], ['dashboard-first-visit-empty-result', 'dashboard-first-visit-empty-ask'], ['dashboard-first-visit-empty-result']))
askids = lambda **d: [i['resourceRefId'] for i in resolved('Flex', 'dashboard-first-visit-empty-ask', d)['items']]  # noqa: E731
check('the way to ask is centred under the centred empty state, with the button and with the note alike',
      [resolved('Flex', 'dashboard-first-visit-empty-ask', d)['justify'] for d in ({'canRaiseRequest': True}, {'canRaiseRequest': False})], ['center', 'center'])
check('the button is drawn only when Raise a request is in the caller\'s menu (restaction.dashboard-request-page); otherwise the sentence naming whom to ask: no link to a refusal',
      (askids(canRaiseRequest=True), askids(canRaiseRequest=False), askids()), (['dashboard-first-visit-ask-team'], ['dashboard-first-visit-ask-admin'], ['dashboard-first-visit-ask-admin']))
rp = named('RESTAction', 'dashboard-request-page')['spec']
step = rp['api'][0]
check('the menu check reads the service desk page root AS THE CALLER (a GET filtered by the caller\'s own access), tolerating a refusal',
      (step['path'].endswith('/flexes/page-request-new'), step['userAccessFilter']['verb'], step['userAccessFilter']['resource'], step.get('continueOnError')),
      (True, 'get', 'flexes', True))
check('the filter answers true only for the root itself, false for a missing or other object', (jq(step['filter'], {'raisePage': {'metadata': {'name': 'page-request-new'}}}), jq(step['filter'], {'raisePage': {}}), jq(step['filter'], {'raisePage': {'metadata': {'name': 'other'}}})), (True, False, False))
adm = named('Paragraph', 'dashboard-first-visit-ask-admin')['spec']['widgetData']
check('the way to ask is centred under the empty state, and its sentence is the same quiet text', (named('Flex', 'dashboard-first-visit-empty-ask')['spec']['widgetData'].get('justify'), adm.get('type')), ('center', 'secondary'))
check('the no-service-desk sentence is the audit page\'s catalog message', (adm['textKey'], adm['text']), ('app.audit.scope.ask-administrator', 'An administrator can grant you another namespace.'))
check('the RESTAction\'s answer is canRaiseRequest, and false when the read was refused', (jq(rp['filter'], {'raisePage': True}), jq(rp['filter'], {})), ({'canRaiseRequest': True}, {'canRaiseRequest': False}))
ask = named('Button', 'dashboard-first-visit-ask-team')['spec']['widgetData']
check('the button goes to the service desk\'s Raise a request form, and its word is a catalog message (no "access request": that is the account\'s name)', (ask['actions']['navigate'][0]['path'], ask['labelKey'], 'access' in ask['label'].lower()), ('/service-desk/new?topic=another-namespace', 'app.audit.scope.ask-namespace', False))
check('the request opens with its topic chosen, no text rides in the link', ask['actions']['navigate'][0].get('queryKeys'), None)
pathof = lambda **d: resolved('Button', 'dashboard-first-visit-ask-team', d)['actions']['navigate'][0]['path']  # noqa: E731
check('the support link passes the chosen tenant beside the topic, and only a single namespace: none, a list, the platform, an odd value send nothing more',
      [pathof(projects=v) for v in ('alex', '', 'alex,bo', '~platform', 'A/b', '../x')] + [pathof()],
      ['/service-desk/new?topic=another-namespace&tenantNamespace=alex'] + ['/service-desk/new?topic=another-namespace'] * 6)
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


# --- 4. THE FIRST COMPOSITION'S CARD --------------------------------------------------------------------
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
# core-provider writes the helm text in status.installFailures.lastError (cut at 1,024 bytes, "..." after the cut), the retry counts in installRecovery and
# installFailures, and Ready InstallFailing with its own sentence, all together from the 3rd failed install: the refused fields come from lastError.
RETRY_MSG = 'the first install has failed 3 times (3 automatic retries so far)'
FAILED_RT = lambda last, msg=RETRY_MSG + '; last error: ' + SCHEMA_MSG, filt=None: (jq(filt or ra('dashboard-guide'), {'username': 'alex', 'guide': None, 'allCompositions': [compx('web', [cond('Ready', 'False', 'InstallFailing', msg)], '2026-12-14T10:00:00Z', installRecovery={'count': 3, 'reason': 'Failed'}, installFailures={'count': 3, 'lastError': last})]})['first']['failure'])  # noqa: E731
WANT_FIELDS = [{'field': '', 'message': 'Additional property global is not allowed'}, {'field': 'replicas', 'message': 'Must be greater than or equal to 1'}]
fr = FAILED_RT(SCHEMA_MSG)
check('failed with installFailures and installRecovery both written (helm text in lastError): the refused fields are named and the attempts are shown',
      (fr['fields'], fr['retries']['count']), (WANT_FIELDS, 3))
fr = FAILED_RT(SCHEMA_MSG, RETRY_MSG)
check('the fields come from lastError alone when the Ready message is only the retry sentence', (fr['fields'], fr['retries']['count']), (WANT_FIELDS, 3))
no_last = ra('dashboard-guide').replace('schemaFields($f.lastError)', '[]')
check('control: the lastError read is in the file (the replace changes it)', no_last != ra('dashboard-guide'), True)
check('control (red without the lastError read): the retry sentence alone then names no field', FAILED_RT(SCHEMA_MSG, RETRY_MSG, no_last)['fields'], [])
HEAD = SCHEMA_MSG + '\n- image: Must be a string'
for what, cut in (('in a field name', HEAD[:HEAD.index('- image') + 4] + '...'), ('in a message', HEAD[:HEAD.index('Must be a') + 7] + '...')):
    fr = FAILED_RT(cut, RETRY_MSG)
    check(f'lastError cut {what} at 1,024 bytes: the whole lines only, no half a name, no field that was not written, no half message',
          fr['fields'], WANT_FIELDS)
g = guide([compx('web', FAILING, '2026-12-14T10:00:00Z')])
check('failed for another reason: no field is made up', g['first']['failure']['fields'], [])
g = guide([compx('web', FAILING, '2026-12-14T10:00:00Z', installRecovery={'count': 3, 'reason': 'Failed'}, installFailures={'count': 3, 'lastError': 'values do not match the schema'})])
check('failed: the sentence says what to do next, by its catalog key', (g['first']['failure']['sentence'] != '', g['first']['failure']['sentenceKey']), (True, 'app.compositions.failed.install-next'))
g = guide([compx('old', READY, '2026-12-01T10:00:00Z', managed=[], url='https://old.example.com'), compx('new', FAILING, '2026-12-14T10:00:00Z')])
check('once any composition is Ready the card is about it, not the newest failure', (g['first']['name'], g['first']['card']), ('old', 'ready'))
g = guide([compx('p', [cond('Ready', 'True', 'ReconcilePaused')], '2026-12-14T10:00:00Z')])
check('a paused composition has no card (nothing is being created, and it is not Ready)', g['first']['card'], None)

fc_gate = lambda **d: [] if resolved('Card', 'dashboard-fc-card', d).get('hidden', False) else ['dashboard-fc-card']  # noqa: E731
FIRST = {'name': 'web', 'ns': 'alex', 'kind': 'WebApp', 'av': 'composition.krateo.io/v1-0-0', 'writeAv': 'composition.krateo.io/v1-0-0', 'plural': 'webapps', 'ts': '2026-12-14T10:00:00Z', 'href': '/compositions/alex/web', 'card': 'creating', 'ro': {'stages': [], 'resources': None, 'address': None}, 'failure': {}}
FAILED_FIRST = lambda fields: {**FIRST, 'card': 'failed', 'ro': {**FIRST['ro'], 'phase': 'failed'}, 'failure': {'sentence': 's', 'sentenceKey': 'k', 'message': 'm', 'lastError': '', 'retries': None, 'fields': fields}}  # noqa: E731
refused = lambda fields: [i['resourceRefId'] for i in resolved('Card', 'dashboard-fc-card', {'first': FAILED_FIRST(fields)})['items'] if i['resourceRefId'] == 'dashboard-fc-refused']  # noqa: E731
check('the refused values are drawn only when the controller named some', (refused([{'field': 'replicas', 'message': 'Must be greater than or equal to 1'}]), refused([])), (['dashboard-fc-refused'], []))
rp = resolved('Paragraph', 'dashboard-fc-refused', {'first': FAILED_FIRST([{'field': 'replicas', 'message': 'Must be greater than or equal to 1'}, {'field': '', 'message': 'Additional property global is not allowed'}])})
check('each refused value is named in the sentence (the reasons stay in the block below), the root one by the property it names', (rp['textKey'], rp['textParams']),
      ('app.dashboard.first-composition.refused', {'count': 2, 'list': 'replicas, global'}))
check('the sentence holds field names only, in the order read, each once, and no English reason; a root line that names no property adds nothing',
      [resolved('Paragraph', 'dashboard-fc-refused', {'first': FAILED_FIRST(fl)})['textParams'] for fl in ([{'field': 'a', 'message': 'Must be x'}, {'field': 'a', 'message': 'Must be y'}, {'field': '', 'message': 'Something else'}], [{'field': '', 'message': 'Additional property g is not allowed'}], [])],
      [{'count': 3, 'list': 'a'}, {'count': 1, 'list': 'g'}, {'count': 0, 'list': ''}])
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
check('the card mounts the slot while creating, after the stages, and only then (the meta line is the first row of every state)',
      ([i['resourceRefId'] for i in resolved('Card', 'dashboard-fc-card', {'first': {**FIRST, 'card': 'creating', 'ro': {**FIRST['ro'], 'resources': {'ready': 1, 'total': 3}}}})['items']],
       [i['resourceRefId'] for i in resolved('Card', 'dashboard-fc-card', {'first': {**FIRST, 'card': 'ready', 'ro': {**FIRST['ro']}}})['items']]),
      (['dashboard-fc-meta', 'dashboard-fc-stages', 'dashboard-fc-lagging-slot', 'dashboard-fc-creates-slot', 'dashboard-fc-foot'], ['dashboard-fc-meta', 'dashboard-fc-foot']))
check('the card is drawn for the default guide only, never for an admin, over a failed read, or with nothing to show',
      (fc_gate(source='default', first=FIRST), fc_gate(source='acmp', first=FIRST), fc_gate(source='default', first=FIRST, isAdmin=True), fc_gate(source='default', first=FIRST, compositionsFailed=True), fc_gate(source='default', first=None)),
      (['dashboard-fc-card'], [], [], [], []))
fc = lambda card, **ro: resolved('Card', 'dashboard-fc-card', {'first': {**FIRST, 'card': card, 'ro': {**FIRST['ro'], **ro.get('ro', {})}, 'failure': ro.get('failure', {})}})  # noqa: E731
ids_of = lambda c: [i['resourceRefId'].removeprefix('dashboard-fc-') for i in c['items']]  # noqa: E731
check('creating: the meta line under the name, the stages across and the foot (no bar: the stages say the same)',
      (ids_of(fc('creating')), ids_of(fc('creating', ro={'resources': {'ready': 1, 'total': 3}}))), (['meta', 'stages', 'lagging-slot', 'creates-slot', 'foot'], ['meta', 'stages', 'lagging-slot', 'creates-slot', 'foot']))
check('failed: the sentence when the table has one, the fallback when it has none; the platform\'s words when there are some; the foot',
      (ids_of(fc('failed', failure={'sentence': 'Fix it.', 'message': 'm', 'retries': {'count': 1, 'line': 'l'}})), ids_of(fc('failed', failure={'sentence': '', 'message': '', 'lastError': ''}))),
      (['meta', 'failure', 'said-title', 'said', 'creates-slot', 'foot'], ['meta', 'failure-fallback', 'creates-slot', 'foot']))
foot = lambda card, **f: resolved('Flex', 'dashboard-fc-foot', {'first': {**FIRST, 'card': card, 'failure': f}})  # noqa: E731
check('the foot is one line: the sentence at the left (creating: the note; failed with attempts: how many), the buttons at the right, alone at the right without a sentence',
      [([i['resourceRefId'].removeprefix('dashboard-fc-') for i in foot(c, **f)['items']], foot(c, **f)['justify']) for c, f in (('creating', {}), ('failed', {'retries': {'count': 3}}), ('failed', {}), ('ready', {}))],
      [(['note', 'actions'], 'space-between'), (['retry', 'actions'], 'space-between'), (['actions'], 'flex-end'), (['actions'], 'flex-end')])
check('the stages go across (the widget takes them down on a phone)', named('Steps', 'dashboard-fc-stages')['spec']['widgetData']['orientation'], 'horizontal')
tt = resolved('Card', 'dashboard-fc-card', {'first': FIRST})
check('the title is the composition\'s name alone; the kind, the namespace and the age are the line under it (a Card title cannot carry a time token, a Paragraph can)', (tt['titleKey'], tt['titleParams']),
      ('app.dashboard.fc.title-name', {'name': 'web'}))
mt = lambda **f: resolved('Paragraph', 'dashboard-fc-meta', {'first': {**FIRST, **f}})  # noqa: E731
check('the meta line: kind, namespace and, when the creation time is known, "created {when}" with the browser\'s own wording of the token; with none, it ends at the namespace (never a made-up time)',
      ((mt()['textKey'], mt()['textParams']), mt(ts='')['textParams']),
      (('app.dashboard.fc.meta', {'kind': 'WebApp', 'namespace': 'alex', 'hasWhen': 'yes', 'when': '{ago:2026-12-14T10:00:00Z}'}), {'kind': 'WebApp', 'namespace': 'alex', 'hasWhen': 'no', 'when': ''}))
check('ready: the card body is the meta line and the foot in both cases: the address, or the button Open composition when there is none',
      (ids_of(fc('ready', ro={'address': {'url': 'https://a.example.com', 'open': True, 'label': 'Open'}})), ids_of(fc('ready')),
       [fc('ready', ro={'address': {'url': 'https://a.example.com'}}).get('extraRefId'), fc('ready').get('extraRefId'), fc('creating').get('extraRefId')]),
      (['meta', 'foot'], ['meta', 'foot'], [None, None, None]))
check('the badge says where it is, as a catalog message (singular, not the chips\' plural): creating, not ready (error), ready (success)', [(fc(c)['extraKey'], fc(c)['extraStatus']) for c in ('creating', 'failed', 'ready')],
      [('app.dashboard.fc.badge-creating', 'processing'), ('app.dashboard.fc.badge-not-ready', 'error'), ('app.dashboard.fc.badge-ready', 'success')])
check('its English fallback is true for every state (a literal cannot follow the state: lint-chart-keys keeps a keyed literal static)', [fc(c)['extra'] for c in ('creating', 'failed', 'ready')], ['Status'] * 3)
st = lambda **ro: resolved('Steps', 'dashboard-fc-stages', {'first': {**FIRST, 'ro': {'stages': [{'key': k, 'label': k, 'labelKey': 'k.' + k, 'state': v} for k, v in (('accepted', 'done'), ('installing', 'done'), ('installed', 'done'), ('ready', 'current'))], **ro}}})  # noqa: E731
got = st(resources={'ready': 2, 'total': 3})
check('the stages are THREE bars, as the composition page draws them: Accepted, Installed (the two install stages are one bar), and Ready, which reads Resources ready N of M as a catalog message; without counts it is plain Ready, never 0 of M',
      ([(i['title'], i['status']) for i in got['items']], got['items'][2]['titleKey'], got['current'], st(resources=None)['items'][2]['title']),
      ([('accepted', 'finish'), ('installed', 'finish'), ('Resources ready: 2 of 3', 'process')], 'app.compositions.rollout.resources-ready', 2, 'ready'))
mid = lambda ins, inst, rd='pending': resolved('Steps', 'dashboard-fc-stages', {'first': {**FIRST, 'ro': {'stages': [{'key': k, 'label': k, 'labelKey': 'k.' + k, 'state': v} for k, v in (('accepted', 'done'), ('installing', ins), ('installed', inst), ('ready', rd))]}}})  # noqa: E731
check('the middle bar follows the install: running (Installing), done (Installed), pending (waits); a failed install says Install, in error, and the bar before it stays done',
      ([(i['title'], i['status']) for i in mid('current', 'pending')['items']][1], [(i['title'], i['status']) for i in mid('done', 'done')['items']][1], [(i['title'], i['status']) for i in mid('pending', 'pending')['items']][1],
       [(i['title'], i['status']) for i in mid('failed', 'pending')['items']], mid('failed', 'pending')['current']),
      (('installing', 'process'), ('installed', 'finish'), ('installing', 'wait'), [('accepted', 'finish'), ('Install', 'error'), ('ready', 'wait')], 1))
check('control (fails on the old four-bar form): the bar count is three whatever the stages give', (len(mid('current', 'pending')['items']), len(mid('failed', 'pending')['items'])), (3, 3))
txt = lambda name, **f: resolved('Paragraph', name, {'first': {**FIRST, **f}})['text']  # noqa: E731
rt = resolved('Paragraph', 'dashboard-fc-retry', {'first': {**FIRST, 'failure': {'retries': {'count': 3, 'line': 'Install retried 3 times.', 'lineKey': 'app.compositions.failure.retried', 'lineParams': {'count': 3, 'hasAt': 'no', 'at': '', 'reason': 'failed'}}}}})
check('the retry line says the attempts so far, the catalog\'s: its key, the count as the one argument (one thing with the title: the install failed and Krateo keeps trying)', (rt['textKey'], rt['textParams']), ('app.dashboard.fc.attempts', {'count': 3}))
fk = lambda **f: resolved('Paragraph', 'dashboard-fc-failure', {'first': {**FIRST, 'failure': f}})  # noqa: E731
check('the failure sentence is a catalog key when the guide has one (the shared reason sentences), the English beside it', (fk(sentence='Fix it.', sentenceKey='app.shared.reason-composition.ready-false-install-failing')['textKey'], fk(sentence='Fix it.')['textKey']),
      ('app.shared.reason-composition.ready-false-install-failing', ''))
check('the platform\'s words, verbatim: the message, then the chart\'s last error', (txt('dashboard-fc-said', failure={'message': 'Helm install failed', 'lastError': 'values do not match'}), txt('dashboard-fc-failure', failure={'sentence': 'Fix it.'})),
      ('Helm install failed · values do not match', 'Fix it.'))
check('ready: with an address it is at the left of the foot line and nothing else; without one the line is the card\'s button, Open composition',
      [([i['resourceRefId'].removeprefix('dashboard-fc-') for i in foot('ready', **{})['items']], foot('ready')['justify'])] + [([i['resourceRefId'].removeprefix('dashboard-fc-') for i in resolved('Flex', 'dashboard-fc-foot', {'first': {**FIRST, 'card': 'ready', 'ro': {**FIRST['ro'], 'address': {'url': 'https://a.example.com'}}}})['items']], resolved('Flex', 'dashboard-fc-foot', {'first': {**FIRST, 'card': 'ready', 'ro': {**FIRST['ro'], 'address': {'url': 'https://a.example.com'}}}})['justify'])],
      [(['actions'], 'flex-end'), (['address-row'], 'space-between')])
check('the address is one copyable line', (named('Paragraph', 'dashboard-fc-address')['spec']['widgetData']['copyable'], txt('dashboard-fc-address', ro={'address': {'url': 'https://a.example.com'}})), (True, 'https://a.example.com'))
acts = lambda card, **ro: [i['resourceRefId'].removeprefix('dashboard-fc-') for i in resolved('Flex', 'dashboard-fc-actions', {'first': {**FIRST, 'card': card, 'ro': {**FIRST['ro'], **ro}}})['items']]  # noqa: E731
check('actions: the composition\'s page and Agentiko\'s question while creating or stopped; when Ready, Open composition alone',
      (acts('creating'), acts('failed'), acts('ready'), acts('ready', address={'url': 'https://a', 'open': True, 'label': 'Open'})),
      (['open', 'ask-creating', 'create-another'], ['edit', 'ask-failed', 'open', 'delete'], ['open'], ['open']))
btn = lambda name: resolved('Button', name, {'first': {**FIRST, 'ro': {'address': {'url': 'https://a.example.com', 'label': 'Open orders'}}}})  # noqa: E731
check('Create another composition → is a link to the blueprints the person can create from', (btn('dashboard-fc-create-another')['type'], btn('dashboard-fc-create-another')['label'], btn('dashboard-fc-create-another')['actions']['navigate'][0]['path']), ('link', 'Create another composition →', '/blueprints'))
check('Open composition goes to its page', btn('dashboard-fc-open')['actions']['navigate'][0]['path'], '/compositions/alex/web')
for n in ('dashboard-fc-ask-creating', 'dashboard-fc-ask-failed'):
    w = btn(n)
    path = w['actions']['navigate'][0]['path']
    check(f'{n}: a SECONDARY Agentiko button (locked where Agentiko is off) whose question names the composition', (w['intent'], w['type'], urlparse(path).path, 'web' in parse_qs(urlparse(path).query)['ask'][0] and 'alex' in parse_qs(urlparse(path).query)['ask'][0]), ('agentiko', 'default', '/dashboard', True))
# EDIT VALUES on the failed card: the composition page's edit form, handed the composition's identity as values the SERVER wrote (no row on a card)
ed = btn('dashboard-fc-edit')
drawer = ed['actions']['openDrawer'][0]
check('Edit values opens the composition page\'s edit form in a drawer, with the composition\'s identity as server-written values',
      (drawer['resourceRefId'], drawer['extrasValues'], ed['labelKey'], ed['type']),
      ('edit-form', {'name': 'web', 'namespace': 'alex', 'apiVersion': 'composition.krateo.io/v1-0-0', 'kind': 'WebApp'}, 'app.compositions.detail.edit-values', 'primary'))
edit_ref = next(d for d in DOCS if d.get('kind') == 'Button' and d['metadata']['name'] == 'dashboard-fc-edit')['spec']['resourcesRefs']['items'][0]
check('the form it opens is composition-edit, a Form, in the compositions page\'s namespace', (edit_ref['name'], edit_ref['resource'], edit_ref['namespace']), ('composition-edit', 'forms', 'krateo-compositions'))
check('CONTROL: a composition with no apiVersion read leaves the value empty (the client then leaves the key out), never the word null',
      resolved('Button', 'dashboard-fc-edit', {'first': {**FIRST, 'av': None}})['actions']['openDrawer'][0]['extrasValues']['apiVersion'], '')
# DELETE on the failed card: the composition page's own destructive action, its target from the definition that serves the kind and version
dl = btn('dashboard-fc-delete')
check('Delete asks for confirmation, is the danger button, and names the composition as the DELETE target from the guide\'s data',
      (dl['actions']['rest'][0]['requireConfirmation'], dl['danger'], dl['labelKey'], dl['type']), (True, True, 'app.compositions.detail.delete', 'default'))
tpl = next(d for d in DOCS if d.get('kind') == 'Button' and d['metadata']['name'] == 'dashboard-fc-delete')['spec']['resourcesRefsTemplate'][0]['template']
check('the DELETE target is the composition\'s apiVersion, plural, name and namespace, verb DELETE',
      ({k: jq(unwrap(v), {'first': FIRST}) for k, v in tpl.items() if k in ('apiVersion', 'resource', 'name', 'namespace')}, tpl['verb']),
      ({'apiVersion': 'composition.krateo.io/v1-0-0', 'resource': 'webapps', 'name': 'web', 'namespace': 'alex'}, 'DELETE'))
check('CONTROL: with no plural resource known, there is no Delete (never a name made up)',
      [i['resourceRefId'] for i in resolved('Flex', 'dashboard-fc-actions', {'first': {**FAILED_FIRST([]), 'plural': ''}})['items']], ['dashboard-fc-edit', 'dashboard-fc-ask-failed', 'dashboard-fc-open'])
SERVED = [{'plural': 'webapps', 'version': 'v1-0-0', 'kind': 'WebApp'}, {'plural': 'webapps-old', 'version': 'v0-9-0', 'kind': 'WebApp'}, {'plural': 'dbs', 'version': 'v1-0-0', 'kind': 'Db'}]
mine = {**comp('web', FAILING, '2026-12-14T10:00:00Z', managed=[]), 'kind': 'WebApp', 'av': 'composition.krateo.io/v1-0-0'}
check('the plural is the definition that serves THIS kind at THIS version', guide([mine], crds=SERVED)['first']['plural'], 'webapps')
# THE ADDRESS OF DELETE is the version the composition is ON (its label, when that version is served for the kind), not the one it was read at
# (compositions.writeTarget, _composition-pick.tpl): core-provider labels an instance with the version of the endpoint a write came through.
check('the Delete address: no label, the version read', guide([mine], crds=SERVED)['first']['writeAv'], 'composition.krateo.io/v1-0-0')
behind = {**mine, 'lv': 'v0-9-0'}
check('the Delete address: a label that differs and is served for the kind, that version',
      guide([behind], crds=SERVED, labelServed=[{'servedVersion': 'v0-9-0', 'kind': 'WebApp'}])['first']['writeAv'], 'composition.krateo.io/v0-9-0')
check('the Delete address: a label whose version is not served for the kind, the version read',
      guide([behind], crds=SERVED, labelServed=[{'servedVersion': 'v0-9-0', 'kind': 'Db'}])['first']['writeAv'], 'composition.krateo.io/v1-0-0')
ERR503 = [{'code': 503, 'message': 'unavailable'}]
check('the Delete is off (writeUnknown) when the label\'s version was never checked because the discovery read FAILED', guide([behind], crds=SERVED, labelServedError=ERR503)['first']['writeUnknown'], True)
check('control: the discovery answered (not served): the Delete stays on, through the version read', guide([behind], crds=SERVED, labelServed=[])['first']['writeUnknown'], False)
check('control: the discovery failed and the composition has no label: the Delete stays on', guide([mine], crds=SERVED, labelServedError=ERR503)['first']['writeUnknown'], False)
check('control: the label was served: the Delete stays on', guide([behind], crds=SERVED, labelServed=[{'servedVersion': 'v0-9-0', 'kind': 'WebApp'}], labelServedError=ERR503)['first']['writeUnknown'], False)
check('CONTROL: the same kind at another version, an unserved kind, an empty crds list or none read: no plural', 
      [guide([{**mine, 'av': 'composition.krateo.io/v2-0-0'}], crds=SERVED)['first']['plural'], guide([{**mine, 'kind': 'Nope'}], crds=SERVED)['first']['plural'], guide([mine], crds=[])['first']['plural'], guide([mine])['first']['plural']], ['', '', '', ''])
# MAY THE CALLER CHANGE OR DELETE IT: an access stage per verb inside dashboard-guide (no extra round), greyed only on an explicit no
STAGES = {a['name']: a for a in named('RESTAction', 'dashboard-guide')['spec']['api']}
ITER = lambda stage, d: jq(STAGES[stage]['dependsOn']['iterator'], d)  # noqa: E731
old = {**comp('old', READY, '2026-12-01T10:00:00Z'), 'kind': 'WebApp', 'av': 'composition.krateo.io/v1-0-0'}
new = {**comp('new', FAILING, '2026-12-14T10:00:00Z'), 'kind': 'WebApp', 'av': 'composition.krateo.io/v1-0-0'}
mid = {**comp('mid', READY, '2026-12-10T10:00:00Z'), 'kind': 'WebApp', 'av': 'composition.krateo.io/v1-0-0'}
check('the two access stages ask the caller\'s own RBAC for patch and delete on the composition by name, both inside the guide, after the compositions are read',
      [(STAGES[n]['access']['verb'], STAGES[n]['access']['group'], STAGES[n]['access']['resource'], STAGES[n]['access']['namespace'], STAGES[n]['access']['name'], STAGES[n]['dependsOn']['name'], STAGES[n].get('continueOnError'), 'path' in STAGES[n]) for n in ('mayPatchFirst', 'mayDeleteFirst')],
      [('patch', 'composition.krateo.io', '${ .plural }', '${ .namespace }', '${ .name }', 'sharedCompositions', True, False), ('delete', 'composition.krateo.io', '${ .plural }', '${ .namespace }', '${ .name }', 'sharedCompositions', True, False)])
check('the delete stage names the two compositions the card can be about: the newest, and the newest that is Ready, with the plural of their own kind and version',
      sorted((x['name'], x['plural'], x['namespace']) for x in ITER('mayDeleteFirst', {'allCompositions': [old, new, mid], 'crds': SERVED})),
      [('mid', 'webapps', 'alex'), ('new', 'webapps', 'alex')])
check('the patch stage names those two and every other of the 50 newest (the guide counts only what the caller may change), each with the plural of its own kind and version',
      sorted((x['name'], x['plural'], x['namespace']) for x in ITER('mayPatchFirst', {'allCompositions': [old, new, mid], 'crds': SERVED})),
      [('mid', 'webapps', 'alex'), ('new', 'webapps', 'alex'), ('old', 'webapps', 'alex')])
# A caller with no list right who holds ONE composition by name: it is among the two the stages ask about (portal.compositionRows), as the list and the counts show it.
check('a composition shared by name is asked about, for a caller who may not list',
      sorted((x['name'], x['plural'], x['namespace']) for x in ITER('mayPatchFirst', {'allCompositions': [], 'sharedCompositions': [new], 'crds': SERVED})), [('new', 'webapps', 'alex')])
# A caller who may list NO definition (`crds` empty): the plural of the shared composition's kind comes from the kinds found by discovery, which carry the kind
DISC = [[{'plural': 'webapps', 'kind': 'WebApp', 'version': 'v1-0-0'}, {'plural': 'dbs', 'kind': 'Db', 'version': 'v1-0-0'}]]
check('a caller who may list no definition (crds empty) and holds one share: the two stages still ask about it, with the plural the discovery gives for its kind and version',
      (ITER('mayPatchFirst', {'allCompositions': [], 'sharedCompositions': [new], 'crds': [], 'sharedKinds': DISC}), ITER('mayDeleteFirst', {'allCompositions': [], 'sharedCompositions': [new], 'crds': [], 'sharedKinds': DISC})),
      ([{'plural': 'webapps', 'namespace': 'alex', 'name': 'new'}],) * 2)
check('CONTROL: discovery that does not know the kind (or carries no kind), no discovery at all, or a failed one, leave it unasked, as before: nothing is guessed',
      (ITER('mayPatchFirst', {'allCompositions': [], 'sharedCompositions': [new], 'crds': [], 'sharedKinds': [[{'plural': 'dbs', 'kind': 'Db', 'version': 'v1-0-0'}]]}),
       ITER('mayPatchFirst', {'allCompositions': [], 'sharedCompositions': [new], 'crds': [], 'sharedKinds': [[{'plural': 'webapps', 'version': 'v1-0-0'}]]}),
       ITER('mayPatchFirst', {'allCompositions': [], 'sharedCompositions': [new], 'crds': []}), ITER('mayPatchFirst', {'allCompositions': [], 'sharedCompositions': [new], 'crds': [], 'sharedKinds': None})), ([], [], [], []))
check('CONTROL: the definitions still win when the caller lists them (one target, the definitions\' plural)',
      ITER('mayPatchFirst', {'allCompositions': [], 'sharedCompositions': [new], 'crds': SERVED, 'sharedKinds': DISC}), [{'plural': 'webapps', 'namespace': 'alex', 'name': 'new'}])
gm = guide([new], crds=[], sharedKinds=DISC, mayPatchFirst=[{'name': 'new', 'namespace': 'alex', 'resource': 'webapps', 'allowed': False}], mayDeleteFirst=[{'name': 'new', 'namespace': 'alex', 'resource': 'webapps', 'allowed': False}])['first']['may']
check('end to end for that caller: the guide reads the two reviews it now asked for (a clear no on both), where it used to know nothing (null)', gm, {'patch': False, 'delete': False})
check('CONTROL: the same caller without the share has nothing to ask about',
      (ITER('mayPatchFirst', {'allCompositions': [], 'crds': SERVED}), ITER('mayPatchFirst', {'allCompositions': [], 'sharedCompositions': [], 'crds': SERVED})), ([], []))
check('CONTROL: no served definition for the kind, or no compositions: nothing to ask',
      (ITER('mayDeleteFirst', {'allCompositions': [new], 'crds': []}), ITER('mayDeleteFirst', {'allCompositions': [], 'crds': SERVED}), ITER('mayDeleteFirst', {})), ([], [], []))
ans = lambda verb, name, allowed: {'verb': verb, 'group': 'composition.krateo.io', 'resource': 'webapps', 'namespace': 'alex', 'name': name, 'allowed': allowed}  # noqa: E731
may = lambda **a: guide([new], crds=SERVED, **a)['first']['may']  # noqa: E731
check('each verb has its own answer: yes and yes, no and no, yes and no',
      (may(mayPatchFirst=[ans('patch', 'new', True)], mayDeleteFirst=[ans('delete', 'new', True)]), may(mayPatchFirst=[ans('patch', 'new', False)], mayDeleteFirst=[ans('delete', 'new', False)]),
       may(mayPatchFirst=[ans('patch', 'new', True)], mayDeleteFirst=[ans('delete', 'new', False)])),
      ({'patch': True, 'delete': True}, {'patch': False, 'delete': False}, {'patch': True, 'delete': False}))
check('CONTROL: no answer, a failed stage, an answer for another composition: unknown (null), never a no',
      (may(), may(mayPatchFirstError=[{'message': 'x'}], mayDeleteFirstError=[{'message': 'x'}]), may(mayPatchFirst=[ans('patch', 'other', False)], mayDeleteFirst=[ans('delete', 'other', False)])),
      ({'patch': None, 'delete': None},) * 3)
check('an answer that is one object, not a list, is read the same', may(mayPatchFirst=ans('patch', 'new', False))['patch'], False)
# THE GUIDE SPEAKS TO THE PERSON WHO CREATED AND RUNS THE COMPOSITION: one the caller may only read is not counted in any step (a clear no on patch), the card still describes it
rd = lambda **a: guide([old], crds=SERVED, **a)  # noqa: E731
gd = lambda g: (g['defaultGuide']['phase'], statuses(g), g['defaultGuide']['done'], g['first']['name'] if g['first'] else None, g['owned'])  # noqa: E731
check('a composition the caller may only READ (a clear no on patch): the guide is at its first step, as for a person with none; the card still describes it; it is still one of the visible compositions',
      gd(rd(mayPatchFirst=[ans('patch', 'old', False)])), ('first', ['process', 'wait', 'wait', 'wait'], 0, 'old', 1))
check('CONTROL: the right to change, no answer, a failed stage, or an answer for another composition: the guide counts it, as before',
      [gd(rd(mayPatchFirst=[ans('patch', 'old', True)])), gd(rd()), gd(rd(mayPatchFirstError=[{'message': 'x'}])), gd(rd(mayPatchFirst=[ans('patch', 'other', False)]))],
      [('ready', ['finish', 'finish', 'finish', 'process'], 3, 'old', 1)] * 4)
check('two compositions, the newer one read-only, the older one the caller\'s: the guide counts the older (its phase is the older one\'s)',
      guide([new, old], crds=SERVED, mayPatchFirst=[ans('patch', 'new', False), ans('patch', 'old', True)])['defaultGuide']['phase'], 'ready')
check('the stage that asks the right to change covers the 50 newest compositions (as well as the two the card is about), one check each; the delete stage keeps the card\'s choices (here one: the newest is also the newest Ready)',
      (len(ITER('mayPatchFirst', {'allCompositions': [{**old, 'name': f'c{i}', 'ts': f'2026-12-{(i % 28) + 1:02d}T10:00:00Z'} for i in range(60)], 'crds': SERVED})),
       len(ITER('mayDeleteFirst', {'allCompositions': [{**old, 'name': f'c{i}', 'ts': f'2026-12-{(i % 28) + 1:02d}T10:00:00Z'} for i in range(60)], 'crds': SERVED}))), (50, 1))


def fc(btn_name, may_value):
    return resolved('Button', btn_name, {'first': {**FIRST, 'may': may_value}})


for b, verb in (('dashboard-fc-edit', 'patch'), ('dashboard-fc-delete', 'delete')):
    no, yes, unk = fc(b, {verb: False}), fc(b, {verb: True}), fc(b, {verb: None})
    check(f'{b}: greyed out with the reason key only on a clear no; yes, unknown and no answer at all leave it usable',
          ((no['disabled'], no['disabledReasonKey']), (yes['disabled'], yes['disabledReasonKey']), (unk['disabled'], unk['disabledReasonKey']), fc(b, None)['disabled'], resolved('Button', b, {'first': FIRST})['disabled']),
          ((True, 'app.compositions.edit.denied'), (False, ''), (False, ''), False, False))
    check(f'{b}: carries the English reason beside its key', no.get('disabledReason'), 'You don’t have permission to change this composition.')
check('CONTROL: the right to change does not grey Delete, nor the right to delete grey Edit',
      (fc('dashboard-fc-delete', {'patch': False, 'delete': True})['disabled'], fc('dashboard-fc-edit', {'patch': True, 'delete': False})['disabled']), (False, False))
check('no button of the card is a primary but Edit values (the one next step of a failed card, drawn filled and first): the page\'s other primary is Create composition', [d['metadata']['name'] for d in DOCS if d.get('kind') == 'Button' and d['metadata']['name'].startswith('dashboard-fc-') and d['spec']['widgetData'].get('type') not in ('default', 'link')], ['dashboard-fc-edit'])

# --- THE LAYOUT BELOW THE GUIDE, THE NEXT STEPS AND THE ADDRESS ROW -----------------------------------------------
below = lambda **d: [i['resourceRefId'] for i in resolved('Row', 'dashboard-returning-below', d)['items']]  # noqa: E731
check('below the guide: nothing while the first composition is on its way or has failed (the guide is the page); the next steps and the list once it is Ready',
      (below(source='default', first={**FIRST, 'card': 'creating'}), below(source='default', first={**FIRST, 'card': 'failed'}), below(source='default', first={**FIRST, 'card': 'ready'})),
      ([], [], ['dashboard-next-steps', 'dashboard-returning-compositions']))
check('control: with the platform\'s own guide, or no card the guide knows, the whole returning body stays (nothing is hidden on a guess)',
      (below(source='acmp', first={**FIRST, 'card': 'creating'}), below(source='default', first=None), below(source='default', first={**FIRST, 'card': None})), (['dashboard-returning-compositions', 'dashboard-returning-side'], ['dashboard-returning-compositions', 'dashboard-returning-side'], ['dashboard-returning-compositions', 'dashboard-returning-side']))
ns = lambda **f: resolved('Listy', 'dashboard-next-steps', {'first': {**FIRST, **f}})['dataSource']  # noqa: E731
check('three next steps once Ready: change the values opens the form (its card is no link), see what it is made of leads to the composition\'s page, create another to the blueprints; each text is a catalog message with its English beside it',
      ([(i['titleKey'].rsplit('.', 1)[1], i['href']) for i in ns(card='ready')], all(i['title'] and i['text'] and i['textKey'] for i in ns(card='ready'))),
      ([('change-title', ''), ('see-title', '/compositions/alex/web'), ('another-title', '/blueprints')], True))
check('control: no next steps while it is being created or has failed', (ns(card='creating'), ns(card='failed')), ([], []))
nsm = lambda may: [i['titleKey'].rsplit('.', 1)[1] for i in ns(card='ready', may=may)]  # noqa: E731
step = lambda may: next((i['edits'], i['editDenied'], i['name'], i['ns']) for i in ns(card='ready', may=may) if i['titleKey'].endswith('change-title'))  # noqa: E731
check('a person who may only READ the composition (a clear no on change) sees "Change its values" with its button greyed out; anyone else can press it',
      (step({'patch': False, 'delete': False})[:2], step({'patch': True})[:2], step({'patch': None})[:2], step(None)[:2]), (('true', 'true'), ('true', 'false'), ('true', 'false'), ('true', 'false')))
nswd = resolved('Listy', 'dashboard-next-steps', {'first': {**FIRST, 'card': 'ready'}})  # noqa: E731
act = nswd['itemTemplate']['rowActions'][0]
check('its button opens the values form with the composition of the row, and says why when it is greyed out',
      (act['visibleWhenKey'], act['disabledWhenKey'], act['disabledReasonKey'], nswd['actions']['openDrawer'][0]['extras']), ('edits', 'editDenied', 'app.compositions.edit.denied', {'name': 'name', 'namespace': 'ns', 'apiVersion': 'av', 'kind': 'kind'}))
check('CONTROL: a clear no on delete alone, a yes, no answer (null), or no review at all leave all three',
      (nsm({'patch': True, 'delete': False}), nsm({'patch': True, 'delete': True}), nsm({'patch': None, 'delete': None}), nsm(None)),
      (['change-title', 'see-title', 'another-title'],) * 4)
# "Create another" leads to the blueprints: left out when the definitions read ANSWERED and is empty (nothing the person can see; no error, the same answer as a platform with none), kept on anything else
nb = lambda **x: guide([mine], **x)['first']['noBlueprint']  # noqa: E731
check('the guide knows when no blueprint is visible: an answered, empty definitions list is true; an answered list with entries is false',
      (nb(crds=[]), nb(crds=SERVED)), (True, False))
check('CONTROL: a failed definitions read (an error key, no answer), or no answer at all, claims nothing: the card stays',
      (nb(crdsError=[ERR503]), nb(crdsError={'message': 'forbidden'}), nb(), nb(crds=None)), (False, False, False, False))
check('CONTROL: an error key beside an empty list is still not a clear empty answer', nb(crds=[], crdsError=[ERR503]), False)
nsb = lambda nobp: [i['titleKey'].rsplit('.', 1)[1] for i in ns(card='ready', noBlueprint=nobp)]  # noqa: E731
check('with no blueprint visible the next steps leave out "Create another"; the two read pages stay',
      nsb(True), ['change-title', 'see-title'])
check('CONTROL: false, no answer (null) or no field at all keep all three',
      (nsb(False), nsb(None), [i['titleKey'].rsplit('.', 1)[1] for i in ns(card='ready')]), (['change-title', 'see-title', 'another-title'],) * 3)
check('both together (a read-only share and no visible blueprint): See what it is made of, and Edit values greyed out with its reason',
      [i['titleKey'].rsplit('.', 1)[1] for i in ns(card='ready', noBlueprint=True, may={'patch': False, 'delete': False})], ['change-title', 'see-title'])
check('the next steps name no blueprint, field or workload (no example is the product\'s)', [i for i in ns(card='ready') if any(w in (i['title'] + i['text']).lower() for w in ('replica', 'image', 'database', 'cache'))], [])
ar = lambda **ro: [i['resourceRefId'].removeprefix('dashboard-fc-') for i in resolved('Flex', 'dashboard-fc-address-row', {'first': {**FIRST, 'card': 'ready', 'ro': {**FIRST['ro'], **ro}}})['items']]  # noqa: E731
check('the address row: label, the copyable line and Open (↗) when the address is to be opened, with the blueprint\'s own word when it gave one; nothing for a composition with no address; no Open for one that is not to be opened',
      (ar(address={'url': 'https://a.example.com', 'open': True, 'label': 'Open'}), ar(address={'url': 'https://a.example.com', 'open': True, 'label': 'Open orders'}), ar(address={'url': 'https://a.example.com', 'open': False, 'label': 'Open'}), ar(address=None)),
      (['address-title', 'address', 'address-open-default'], ['address-title', 'address', 'address-open'], ['address-title', 'address'], []))
ob = lambda n: resolved('Button', n, {'first': {**FIRST, 'ro': {'address': {'url': 'https://a.example.com', 'label': 'Open orders'}}}})  # noqa: E731
check('Open goes to the address itself (a new tab, as the composition page does it), with the blueprint\'s word as written, or the catalog\'s "Open"',
      (ob('dashboard-fc-address-open')['actions']['navigate'][0]['path'], ob('dashboard-fc-address-open')['label'], ob('dashboard-fc-address-open-default')['labelKey']),
      ('https://a.example.com', 'Open orders', 'app.dashboard.first-composition.open-address'))
fh = lambda **d: resolved('Flex', 'dashboard-fc-foot', {'first': {**FIRST, 'card': 'ready', 'ro': {**FIRST['ro'], **d}}})  # noqa: E731
check('the foot places the address row (not the bare line) when there is an address, and the old bare address line is no longer a direct child',
      [i['resourceRefId'] for i in fh(address={'url': 'https://a.example.com'})['items']], ['dashboard-fc-address-row'])
check('no button of the card is a primary but Edit values (the one next step of a failed card, drawn filled and first): the page\'s other primary is Create composition', [d['metadata']['name'] for d in DOCS if d.get('kind') == 'Button' and d['metadata']['name'].startswith('dashboard-fc-') and d['spec']['widgetData'].get('type') not in ('default', 'link')], ['dashboard-fc-edit'])

# the Welcome tiles are gone: no widget points at the Marketplace from here
check('no first-visit widget sends a newcomer to the Marketplace', [d['metadata']['name'] for d in DOCS if 'spec' in d and d['metadata']['name'].startswith(('dashboard-first-visit', 'dashboard-help', 'dashboard-blueprints', 'dashboard-scope')) and '/marketplace' in json.dumps(d['spec'])], [])

# --- WHAT THE FIRST COMPOSITION'S BLUEPRINT CREATES (restaction.dashboard-first-creates) ------------------------------
CR = ra('dashboard-first-creates')
CD = {'name': 'webapp', 'ns': 'krateo-system', 'chart': 'webapp', 'chartVersion': '1.3.0'}
CAT = {'entries': {'webapp': [{'version': '1.4.0', 'annotations': {'krateo.io/creates': '1 apps/Deployment\n1 core/Service\n  2 gateway.networking.k8s.io/HTTPRoute  \nnot a line'}},
                              {'version': '1.3.0', 'annotations': {'krateo.io/creates': '1 apps/Deployment'}}]}}
ONE = {'name': 'my-web-app', 'ns': 'alex', 'kind': 'WebApp', 'cd': 'webapp', 'cdNs': 'krateo-system', 'st': {'helmChartVersion': '1.4.0'}}
def creates(allc=(ONE,), cds=(CD,), cat=CAT):
    return jq(CR, {'allCompositions': list(allc), 'cds': list(cds), 'catalog': cat})
got = creates()
check('creates: the counts and kinds as the chart stamped them, a line that does not parse left out, never guessed',
      (got['known'], [(i['count'], i['group'], i['kind']) for i in got['items']], got['summary']),
      (True, [(1, 'apps', 'Deployment'), (1, '', 'Service'), (2, 'gateway.networking.k8s.io', 'HTTPRoute')], '1 Deployment · 1 Service · 2 HTTPRoute'))
check('creates: the blueprint and the version the composition RUNS (its installed chart version, not the definition\'s)', (got['blueprint'], got['version'], got['kind']), ('webapp', '1.4.0', 'WebApp'))
check('creates: with no installed version yet, the definition\'s version is the entry', creates(allc=({**ONE, 'st': {}},))['version'], '1.3.0')
check('CONTROL creates: a chart with no annotation is not known (never a zero)', creates(cat={'entries': {'webapp': [{'version': '1.4.0', 'annotations': {}}]}})['known'], False)
check('CONTROL creates: two compositions owned: says nothing (which is "the first" is the guide\'s choice)', creates(allc=(ONE, {**ONE, 'name': 'b'}))['known'], False)
check('CONTROL creates: a composition without the labels that name its definition is not guessed by kind', creates(allc=({**ONE, 'cd': '', 'cdNs': ''},))['known'], False)
check('CONTROL creates: a definition the caller cannot list, or a catalog that could not be read, is not known', (creates(cds=())['known'], creates(cat=None)['known']), (False, False))
# creates.json (the fetched small index {chart: {version: text}}) answers for a version the rendered catalogue has not: the card no longer waits for the internet
def creates2(idx, cat=CAT, **kw):
    return jq(CR, {'allCompositions': [ONE], 'cds': [CD], 'catalog': cat, 'createsIndex': idx, **kw})
NEWV = {'webapp': {'1.4.0': '1 apps/Deployment\n3 core/ConfigMap'}}
got = creates2(NEWV)
check('creates.json: its text wins for the version the composition runs (the fetched index is newer than the rendered catalogue)', (got['known'], got['summary'], got['version']), (True, '1 Deployment · 3 ConfigMap', '1.4.0'))
check('creates.json: a version only it names (the catalogue has no entry at all) is known', creates2({'webapp': {'1.4.0': '2 apps/Deployment'}}, cat={'entries': {}})['summary'], '2 Deployment')
check('creates.json: a version that neither source names is NOT KNOWN, never "creates nothing" (no items, no summary)',
      (lambda g: (g['known'], g['items'], g['summary'], g['version']))(creates2({'webapp': {'0.0.1': '1 apps/Deployment'}}, cat={'entries': {}})), (False, [], '', ''))
check('creates.json: absent, null or not an object is the catalogue alone (no failure)', [creates2(i)['summary'] for i in (None, 'x', [], {})], ['1 Deployment · 1 Service · 2 HTTPRoute'] * 4)
check('creates.json: a version it names with no text is not known (the version is named, nothing is invented)', creates2({'webapp': {'1.4.0': ''}})['known'], False)
_api = named('RESTAction', 'dashboard-first-creates')['spec']['api']
check('dashboard-first-creates reads NO outside source: no catalogLive step and no endpointRef in any step', ([s['name'] for s in _api if s['name'] == 'catalogLive'], [s['name'] for s in _api if 'endpointRef' in s]), ([], []))
check('dashboard-first-creates reads creates.json as a tolerant step (a missing key or text that is not JSON is null, never a failed step that keeps an old answer)',
      next(s for s in _api if s['name'] == 'createsIndex')['filter'], '(.createsIndex.data["creates.json"]? | if type == "string" then (try fromjson catch null) else null end)')
# THROUGH THE STEP: snowplow stores a step's filter output UNDER THE STEP'S NAME, so what the step's filter gives must be the bare index (an earlier filter that wrapped it
# in {createsIndex: ..} left `.createsIndex.createsIndex` and creates.json was never read: proved on kind with a probe RESTAction).
_step = next(s for s in _api if s['name'] == 'createsIndex')['filter']
_raw = lambda data: {'data': data}
check('creates.json through its step: the status object\'s text comes out as the bare index, which the filter reads',
      (jq(_step, {'createsIndex': _raw({'creates.json': json.dumps(NEWV)})}), creates2(jq(_step, {'createsIndex': _raw({'creates.json': json.dumps(NEWV)})}))['summary']),
      (NEWV, '1 Deployment · 3 ConfigMap'))
check('creates.json through its step: a missing key, text that is not JSON, or no data at all is null (the catalogue alone answers)',
      [jq(_step, {'createsIndex': r}) for r in (_raw({}), _raw({'creates.json': 'not json'}), {}, None)], [None] * 4)
sl = lambda **d: [i['resourceRefId'] for i in resolved('Flex', 'dashboard-fc-creates-slot', d)['items']]  # noqa: E731
check('the slot holds the line only when the chart said what it creates', (sl(known=True), sl(known=False), sl()), (['dashboard-fc-creates'], [], []))
cp = resolved('Paragraph', 'dashboard-fc-creates', {'summary': '1 Deployment', 'blueprint': 'webapp', 'version': '1.4.0'})
check('the line is one catalog message with its counts, blueprint and version (and says no version when it has none)',
      (cp['textKey'], cp['textParams'], resolved('Paragraph', 'dashboard-fc-creates', {'summary': 'x', 'blueprint': 'b'})['textParams']['hasVersion']),
      ('app.dashboard.fc.creates', {'summary': '1 Deployment', 'blueprint': 'webapp', 'version': '1.4.0', 'hasVersion': 'yes'}, 'no'))
cardids = lambda card: [i['resourceRefId'] for i in resolved('Card', 'dashboard-fc-card', {'first': {**FIRST, 'card': card}})['items']]  # noqa: E731
check('the card holds the slot while it is being created or has stopped, not once ready', ('dashboard-fc-creates-slot' in cardids('creating'), 'dashboard-fc-creates-slot' in cardids('failed'), 'dashboard-fc-creates-slot' in cardids('ready')), (True, True, False))

for f in failures:
    print(f'FAIL  {f}')
print(f'{"FAILED" if failures else "ok"}: dashboard first visit and default guide ({len(failures)} failure(s))')
sys.exit(1 if failures else 0)
