#!/usr/bin/env python3
"""The announcements slot, over the charts' OWN jq: an optional strip of Alerts at the top of a page.

An install that sets `announcements.apiRef` ({name, namespace} of a RESTAction answering {count, items[], announcementsError}) gets, under the
page header, one Alert per announcement (the first three) and one more Alert that folds the rest under "Show N more". Unset (the default), nothing
is rendered and no page names it. The chart sorts nothing (the RESTAction orders by severity then start), invents nothing (a failed read, the
answer with `announcementsError` and no items, draws nothing) and never names whose RESTAction it is.

  1. OFF: no widget, no reference in any page root, and the default render is the page it always was.
  2. ON: the widgets exist, bound to the named RESTAction; each root places the strip under its header.
  3. THE ITEMS: severity is the Alert's type; title and text are the literals, replaced by their catalog key (titleKey/titleParams, textKey/textParams)
     when the item names one; at most three Alerts, then the folded rest with its count, its most severe type and its rows.

Usage: test-announcements.py
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
failures = []


def check(label, got, want):
    if got != want:
        failures.append(label)
        print(f'FAIL  {label}: {got!r} != {want!r}')


def render(chart, *sets):
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.join(tmp, 'c')
        subprocess.run(['cp', '-r', os.path.join(REPO, 'helm', chart), d], check=True)
        meta = os.path.join(d, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        args = ['helm', 'template', 'c', d] + [x for s in sets for x in ('--set', s)]
        proc = subprocess.run(args, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr)
        return [x for x in yaml.safe_load_all(proc.stdout) if isinstance(x, dict)]


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as f:
        f.write(program)
        path = f.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


def unwrap(expr):
    return expr.strip().removeprefix('${').removesuffix('}').strip()


SET = ('announcements.apiRef.name=announcements', 'announcements.apiRef.namespace=krateo-system')
CPN_EARLY = ['composition-detail-announcement-1', 'composition-detail-announcement-2', 'composition-detail-announcement-3', 'composition-detail-announcement-more']
OFF = render('dashboard-page')
ON = render('dashboard-page', *SET)
CP_ON_EARLY = render('compositions-page', *SET)


def named(docs, kind, name):
    return next((d for d in docs if d.get('kind') == kind and d['metadata']['name'] == name), None)


def resolved(kind, name, data, docs=ON):
    spec = named(docs, kind, name)['spec']
    out = json.loads(json.dumps(spec.get('widgetData', {})))
    for t in spec.get('widgetDataTemplate', []):
        value = jq(unwrap(t['expression']), data)
        node = out
        path = t['forPath'].split('.')
        for part in path[:-1]:
            node = node.setdefault(part, {})
        node[path[-1]] = value
    return out


# --- 1. off ------------------------------------------------------------------------------------------------------
ANN = ['dashboard-announcements', 'dashboard-announcement-1', 'dashboard-announcement-2', 'dashboard-announcement-3', 'dashboard-announcement-more']
check('off: not one announcements widget is rendered', [n for n in ANN if named(OFF, 'Flex', n) or named(OFF, 'Alert', n)], [])
check('off: no page root names the strip', [d['metadata']['name'] for d in OFF if 'dashboard-announcements' in json.dumps(d)], [])
half = render('dashboard-page', 'announcements.apiRef.name=announcements')
check('only a name, no namespace: still off', [n for n in ANN if named(half, 'Flex', n) or named(half, 'Alert', n)], [])

# --- 2. on -------------------------------------------------------------------------------------------------------
check('on: the strip and its four alerts exist', [bool(named(ON, 'Flex', 'dashboard-announcements'))] + [bool(named(ON, 'Alert', n)) for n in ANN[1:]], [True] * 5)
bound = {(named(ON, 'Flex', 'dashboard-announcements') or named(ON, 'Alert', n))['spec']['apiRef']['name'] for n in ANN[1:]} | {named(ON, 'Flex', 'dashboard-announcements')['spec']['apiRef']['name']}
check('on: every widget reads the portal\'s own slot RESTAction, never the one the install named', bound, {'announcements-slot'})
check('on: the slot RESTAction is in the chart\'s own namespace', {named(ON, 'Flex', 'dashboard-announcements')['spec']['apiRef']['namespace'], named(ON, 'RESTAction', 'announcements-slot')['metadata']['namespace']}, {'krateo-dashboard'})
# The first visit and the returning page are the root's own branches now, so all three headers are read in the root's one expression.
for root, header in (('page-dashboard', 'dashboard-page-header'), ('page-dashboard', 'dashboard-returning-header'), ('page-dashboard', 'dashboard-first-visit-header')):
    spec = named(ON, 'Flex', root)['spec']
    expr = unwrap(next(t['expression'] for t in spec['widgetDataTemplate'] if t['forPath'] == 'items'))
    refs = {r['id'] for r in spec['resourcesRefs']['items']}
    check(f'on: the {root} root places the strip under its header and declares it', ('dashboard-announcements' in refs, header in expr and expr.find('dashboard-announcements', max(expr.find(header), 0)) > expr.find(header) >= 0), (True, True))
    off_spec = named(OFF, 'Flex', root)['spec']
    check(f'off: the {root} root does not mention it', 'dashboard-announcements' in json.dumps(off_spec), False)
check('on: the strip draws only Alerts', named(ON, 'Flex', 'dashboard-announcements')['spec']['widgetData']['allowedResources'], ['alerts'])


# --- 3. the items --------------------------------------------------------------------------------------------------
def item(sev, title, text='', **kw):
    return {'severity': sev, 'title': title, 'text': text, **kw}


def strip(items, **extra):
    return resolved('Flex', 'dashboard-announcements', {'count': len(items), 'items': items, **extra})['items']


def alert(i, items):
    return resolved('Alert', f'dashboard-announcement-{i}', {'count': len(items), 'items': items})


three = [item('error', 'Registry outage', 'Pulls fail.'), item('warning', 'Maintenance', 'Read-only.', titleKey='app.x.title', titleParams={'date': 'D'}), item('info', 'New blueprint', 'static-site 0.3', textKey='app.x.text', textParams={'n': 1})]
check('three announcements: three alerts, no fold', [r['resourceRefId'] for r in strip(three)], ['dashboard-announcement-1', 'dashboard-announcement-2', 'dashboard-announcement-3'])
check('none: nothing', strip([]), [])
check('a failed read (no items, the error said): nothing is drawn', strip([], announcementsError=[{'code': 500}]), [])
check('one: one alert', [r['resourceRefId'] for r in strip(three[:1])], ['dashboard-announcement-1'])
check('severity is the type: error, warning, info', [alert(i + 1, three)['type'] for i in range(3)], ['error', 'warning', 'info'])
check('an unknown severity reads as info (never a guess of danger)', alert(1, [item('catastrophe', 'x')])['type'], 'info')
a2 = alert(2, three)
check('title and text are the announcer\'s literals; the title key and its params ride beside', (a2['title'], a2['titleKey'], a2['titleParams'], a2['description']), ('Maintenance', 'app.x.title', {'date': 'D'}, 'Read-only.'))
a3 = alert(3, three)
check('the text key and its params become the Alert\'s description key and params', (a3['description'], a3['descriptionKey'], a3['descriptionParams']), ('static-site 0.3', 'app.x.text', {'n': 1}))
a1 = alert(1, three)
check('an item with no key: empty keys, so the literal shows', (a1['titleKey'], a1['descriptionKey']), ('', ''))
check('every alert of the slot is compact, on both pages (the Alert\'s own dense form: tighter padding, the text on the title\'s line when it fits)', [named(d, 'Alert', n)['spec']['widgetData'].get('compact') for d, names in ((ON, ANN[1:]), (CP_ON_EARLY, CPN_EARLY)) for n in names], [True] * 8)
check('each alert can be closed, with its icon', (a1['closable'], a1['showIcon']), (True, True))
many = three + [item('info', 'Four'), item('warning', 'Five', titleKey='app.x.five', titleParams={'a': 1}), item('info', 'Six')]
check('six: three alerts and the fold', [r['resourceRefId'] for r in strip(many)], ['dashboard-announcement-1', 'dashboard-announcement-2', 'dashboard-announcement-3', 'dashboard-announcement-more'])
check('exactly four: the fourth is folded, not drawn (the fold counts 1)', ([r['resourceRefId'] for r in strip(three + [item('info', 'Four')])][-1], resolved('Alert', 'dashboard-announcement-more', {'count': 4, 'items': three + [item('info', 'Four')]})['titleParams']), ('dashboard-announcement-more', {'count': 1}))
more = resolved('Alert', 'dashboard-announcement-more', {'count': 6, 'items': many})
check('the fold counts the rest, in its title and its button', (more['titleParams'], more['rowsFold']['labelParams']), ({'count': 3}, {'count': 3}))
check('the fold takes the most severe type among the rest', more['type'], 'warning')
check('the fold\'s rows are the rest\'s titles, each with its own key when it has one', more['rowItems'],
      [{'text': 'Four', 'textKey': '', 'textParams': {}}, {'text': 'Five', 'textKey': 'app.x.five', 'textParams': {'a': 1}}, {'text': 'Six', 'textKey': '', 'textParams': {}}])
check('the fold is keyed: title and button', (more['titleKey'], more['rowsFold']['labelKey']), ('app.dashboard.announcements.more-title', 'app.dashboard.announcements.show-more'))
check('the chart does not sort: the order is the RESTAction\'s', [alert(i + 1, list(reversed(three)))['title'] for i in range(3)], ['New blueprint', 'Maintenance', 'Registry outage'])


# --- 4. the composition page ---------------------------------------------------------------------------------------
check('the shared widgets file is byte-identical in both charts', open(os.path.join(REPO, 'helm', 'dashboard-page', 'templates', '_announcements.tpl'), 'rb').read() ==
      open(os.path.join(REPO, 'helm', 'compositions-page', 'templates', '_announcements.tpl'), 'rb').read(), True)
check('the shared widgets file is byte-identical in the blueprints chart too', open(os.path.join(REPO, 'helm', 'dashboard-page', 'templates', '_announcements.tpl'), 'rb').read() ==
      open(os.path.join(REPO, 'helm', 'blueprints-page', 'templates', '_announcements.tpl'), 'rb').read(), True)
CP_OFF = render('compositions-page')
CP_ON = render('compositions-page', *SET)
CPN = ['composition-detail-announcements', 'composition-detail-announcement-1', 'composition-detail-announcement-2', 'composition-detail-announcement-3', 'composition-detail-announcement-more']
check('composition page, off: no announcements widget and no mention in any widget', ([n for n in CPN if named(CP_OFF, 'Flex', n) or named(CP_OFF, 'Alert', n)], 'announcements' in json.dumps(named(CP_OFF, 'Flex', 'page-composition-detail'))), ([], False))
check('composition page, on: the strip and its four alerts', [bool(named(CP_ON, 'Flex', CPN[0]))] + [bool(named(CP_ON, 'Alert', n)) for n in CPN[1:]], [True] * 5)
pg = named(CP_ON, 'Flex', 'page-composition-detail')['spec']
refs = {r['id'] for r in pg['resourcesRefs']['items']}
items_expr = next(t['expression'] for t in pg['widgetDataTemplate'] if t['forPath'] == 'items')
check('composition page, on: the page declares the strip, allows Flex children, and places it right after the header (the static default too)',
      ('composition-detail-announcements' in refs, 'flexes' in pg['widgetData']['allowedResources'],
       items_expr.find('composition-detail-announcements') > items_expr.find('composition-detail-page-header') >= 0,
       [i['resourceRefId'] for i in pg['widgetData']['items']][:2]), (True, True, True, ['composition-detail-page-header', 'composition-detail-announcements']))
spec_all = [named(CP_ON, 'Flex', CPN[0])['spec']] + [named(CP_ON, 'Alert', n)['spec'] for n in CPN[1:]]
check('composition page: every widget is partitioned by the page\'s identity and `blueprint`, and by the caller', {(json.dumps(sp['keyExtras']), json.dumps(sp['identityContext'])) for sp in spec_all},
      {('["name", "namespace", "apiVersion", "kind", "blueprint"]', '["username"]')})
# --- 5. the blueprint page ---------------------------------------------------------------------------------------
BP_OFF = render('blueprints-page')
BP_ON = render('blueprints-page', *SET)
BPN = ['blueprint-detail-announcements', 'blueprint-detail-announcement-1', 'blueprint-detail-announcement-2', 'blueprint-detail-announcement-3', 'blueprint-detail-announcement-more']
check('blueprint page, off: no announcements widget and no mention in any widget', ([n for n in BPN if named(BP_OFF, 'Flex', n) or named(BP_OFF, 'Alert', n)], 'announcements' in json.dumps(named(BP_OFF, 'Flex', 'page-blueprint-detail'))), ([], False))
check('blueprint page, half set (name only): still off', [n for n in BPN if named(render('blueprints-page', 'announcements.apiRef.name=announcements'), 'Flex', n)], [])
check('blueprint page, on: the strip and its four alerts', [bool(named(BP_ON, 'Flex', BPN[0]))] + [bool(named(BP_ON, 'Alert', n)) for n in BPN[1:]], [True] * 5)
bp = named(BP_ON, 'Flex', 'page-blueprint-detail')['spec']
bp_refs = {r['id'] for r in bp['resourcesRefs']['items']}
bp_expr = next(t['expression'] for t in bp['widgetDataTemplate'] if t['forPath'] == 'items')
check('blueprint page, on: declared, Flex children allowed, placed right after the header (the static default too), above the verdict',
      ('blueprint-detail-announcements' in bp_refs, 'flexes' in bp['widgetData']['allowedResources'],
       bp_expr.find('blueprint-detail-page-header') >= 0 and bp_expr.find('blueprint-detail-announcements') > bp_expr.find('blueprint-detail-page-header') and bp_expr.find('blueprint-detail-announcements') < bp_expr.find('card-blueprint-detail-verdict'),
       [i['resourceRefId'] for i in bp['widgetData']['items']][:3]), (True, True, True, ['blueprint-detail-page-header', 'blueprint-detail-announcements', 'card-blueprint-detail-verdict']))
bp_all = [named(BP_ON, 'Flex', BPN[0])['spec']] + [named(BP_ON, 'Alert', n)['spec'] for n in BPN[1:]]
check('blueprint page: every widget is partitioned by the blueprint\'s name and namespace, and by the caller', {(json.dumps(sp['keyExtras']), json.dumps(sp['identityContext'])) for sp in bp_all}, {('["name", "namespace"]', '["username"]')})
check('blueprint page: bound to the slot RESTAction', {sp['apiRef']['name'] for sp in bp_all}, {'announcements-slot'})
for label, data in (('the RESTAction answered with announcementsError', {'count': 0, 'items': [], 'announcementsError': [{'code': 503}]}), ('the RESTAction gave nothing', {})):
    check(f'blueprint page, {label}: no alert is placed', resolved('Flex', 'blueprint-detail-announcements', data, BP_ON)['items'], [])
check('dashboard: every widget is partitioned by the caller', {json.dumps(named(ON, 'Flex', 'dashboard-announcements')['spec']['identityContext'])} | {json.dumps(named(ON, 'Alert', n)['spec']['identityContext']) for n in ANN[1:]}, {'["username"]'})
check('composition page: bound to the slot RESTAction', {sp['apiRef']['name'] for sp in spec_all}, {'announcements-slot'})
# ANNOUNCEMENTS MUST NEVER BLOCK A PAGE: an answer that says it could not read, or no answer at all, draws nothing and no error reaches the page.
for label, data in (('the RESTAction answered with announcementsError', {'count': 0, 'items': [], 'announcementsError': [{'code': 503, 'message': 'unreachable'}]}),
                    ('the RESTAction gave nothing at all', {}), ('items is null', {'items': None})):
    check(f'composition page, {label}: no alert is placed', resolved('Flex', 'composition-detail-announcements', data, CP_ON)['items'], [])
    check(f'dashboard, {label}: no alert is placed', resolved('Flex', 'dashboard-announcements', data)['items'], [])
    check(f'{label}: an alert that is placed anyway is empty, never an error text', (resolved('Alert', 'composition-detail-announcement-1', data, CP_ON)['title'], resolved('Alert', 'composition-detail-announcement-1', data, CP_ON)['description']), ('', ''))


# --- 6. the slot RESTAction: a source that is missing, refused or failing draws nothing, on every page ------------------------
# The widgets point at the slot RESTAction, which always exists; it reads the install's RESTAction in-process as the caller, and a failure of that read lands in
# announcementsError (a missing source otherwise made the frontend draw its "Data source unavailable" card, which an announcement must never do).
import re
PAGES = (('dashboard-page', 'dashboard-announcements'), ('compositions-page', 'composition-detail-announcements'), ('blueprints-page', 'blueprint-detail-announcements'))
shared = [open(os.path.join(REPO, 'helm', c, 'templates', '_announcements.tpl'), 'rb').read() for c in ('dashboard-page', 'compositions-page', 'blueprints-page')]
check('the shared widgets file (with the slot RESTAction) is byte-identical in all three charts', len(set(shared)), 1)
for chart, strip in PAGES:
    off = render(chart)
    on = render(chart, 'announcements.apiRef.name=src-ra', 'announcements.apiRef.namespace=src-ns')
    check(f'{chart}, off: no slot RESTAction', named(off, 'RESTAction', 'announcements-slot'), None)
    check(f'{chart}, name only: no slot RESTAction', named(render(chart, 'announcements.apiRef.name=src-ra'), 'RESTAction', 'announcements-slot'), None)
    ra = named(on, 'RESTAction', 'announcements-slot')
    check(f'{chart}, on: the slot RESTAction exists', ra is not None, True)
    if ra is None:
        continue
    api = ra['spec']['api']
    st = api[0]
    check(f'{chart}: one stage, reading the install\'s RESTAction by its literal path (no template, no placeholder)', (len(api), st['path'], '${' in st['path'], '{' in st['path']), (1, '/apis/templates.krateo.io/v1/namespaces/src-ns/restactions/src-ra', False, False))
    check(f'{chart}: the stage resolves it in-process (resolve is opt-in) and never stops the answer', (st.get('resolve'), st.get('continueOnError'), st.get('errorKey'), st.get('verb')), (True, True, 'announcementsError', 'GET'))
    flt = ra['spec']['filter']
    check(f'{chart}: no consumer name in the slot RESTAction', [w for w in ('announcements"', 'krateo-announcements', 'platform-announcements') if w in json.dumps(ra)], [])
    ans = lambda d: jq(flt, d)
    # (1) the source answered
    src = {'count': 2, 'items': [item('error', 'A'), item('info', 'B')], 'announcementsError': []}
    env = lambda st: {'apiVersion': 'templates.krateo.io/v1', 'kind': 'RESTAction', 'metadata': {'name': 'src-ra', 'namespace': 'src-ns'}, 'spec': {'api': []}, 'status': st}  # the in-process resolve substitutes the WHOLE envelope, as an HTTP /call returns it
    check(f'{chart}: a source that answers (its envelope, answer under status) is passed through unchanged', ans({'source': env(src)}), {'count': 2, 'items': src['items'], 'announcementsError': []})
    check(f'{chart}: a source that answers makes the strip place its alerts', [r['resourceRefId'] for r in resolved('Flex', strip, ans({'source': env(src)}), on)['items']], [strip.replace('announcements', 'announcement-1'), strip.replace('announcements', 'announcement-2')])
    # (2) the source is missing (404), refused (403), or the stage failed: the errorKey list, no source
    for label, d in (('404 missing', {'announcementsError': [{'code': 404, 'message': 'restactions \"src-ra\" not found'}]}),
                     ('403 refused', {'announcementsError': [{'code': 403}]}),
                     ('the error as a bare object, not a list', {'announcementsError': {'code': 404}})):
        out = ans(d)
        check(f'{chart}, source {label}: no items, the failure recorded', (out['count'], out['items'], len(out['announcementsError'])), (0, [], 1))
        check(f'{chart}, source {label}: the strip places nothing', resolved('Flex', strip, out, on)['items'], [])
        check(f'{chart}, source {label}: an alert placed anyway is empty', (resolved('Alert', strip.replace('announcements', 'announcement-1'), out, on)['title'], resolved('Alert', strip.replace('announcements', 'announcement-1'), out, on)['description']), ('', ''))
    # (3) the source answered with its own announcementsError: carried, with the stage's
    check(f'{chart}: the source\'s own announcementsError is carried, with the stage\'s', len(ans({'source': env({'count': 0, 'items': [], 'announcementsError': [{'code': 503}]}), 'announcementsError': [{'code': 1}]})['announcementsError']), 2)
    # (4) nothing at all, a malformed source
    check(f'{chart}: no source and no error: an empty answer', ans({}), {'count': 0, 'items': [], 'announcementsError': []})
    check(f'{chart}: a bare answer with no envelope is not mistaken for one (nothing is invented)', ans({'source': src}), {'count': 0, 'items': [], 'announcementsError': []})
    check(f'{chart}: a malformed source (a string) does not break the answer', ans({'source': 'x'}), {'count': 0, 'items': [], 'announcementsError': []})

if failures:
    print(f'FAILED: announcements ({len(failures)} failure(s))')
    sys.exit(1)
print('ok: announcements (0 failure(s))')
