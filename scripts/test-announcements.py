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
OFF = render('dashboard-page')
ON = render('dashboard-page', *SET)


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
check('on: every widget reads the RESTAction the install named, and no other', bound, {'announcements'})
check('on: the namespace is the install\'s', named(ON, 'Flex', 'dashboard-announcements')['spec']['apiRef']['namespace'], 'krateo-system')
for root, header in (('page-dashboard', 'dashboard-page-header'), ('dashboard-returning', 'dashboard-returning-header'), ('dashboard-first-visit', 'dashboard-first-visit-header')):
    spec = named(ON, 'Flex', root)['spec']
    expr = unwrap(next(t['expression'] for t in spec['widgetDataTemplate'] if t['forPath'] == 'items'))
    refs = {r['id'] for r in spec['resourcesRefs']['items']}
    check(f'on: the {root} root places the strip under its header and declares it', ('dashboard-announcements' in refs, header in expr and expr.index('dashboard-announcements') > expr.index(header)), (True, True))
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

if failures:
    print(f'FAILED: announcements ({len(failures)} failure(s))')
    sys.exit(1)
print('ok: announcements (0 failure(s))')
