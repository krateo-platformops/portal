#!/usr/bin/env python3
"""One filled button per row of actions (rule P6), over every rendered chart.

A header, a Flex or an Alert that holds several buttons draws ONE filled (primary) button: the main action. A secondary button is
outlined (`type: default`). "Ask Agentiko" is the one that is easy to forget: `intent: agentiko` makes the frontend draw it filled
unless the CR says `type: default`, and any other type is ignored. So it is outlined beside a main action that is always drawn,
and where that main action is only sometimes there, the button says `type: default` AND a widgetDataTemplate gives "primary" when it
is alone (alerts-page/templates/button.alerts-ask-agentiko.yaml).

What is read: every widget that lists buttons, by `widgetData.items[].resourceRefId` or by a `resourceRefId: "<id>"` inside a
resourcesRefsTemplate / widgetDataTemplate, resolved through that widget's own resourcesRefs to the Button in the same chart.
A button is FILLED when its type is missing or `primary`; an agentiko button is filled unless `type: default`. A button whose
`type` is set by a widgetDataTemplate is DYNAMIC: it must say `type: default` and its expression must be able to return "primary"
(it is outlined beside a main action and filled alone). Any other button whose `type` comes from a template is the page's own state machine (which of several is the main one) and is not counted. Two filled buttons in one row fail.
CONTROLS: two primaries, an Ask Agentiko without `type: default` beside a primary, a dynamic button that cannot become primary, and the
real compositions header with the Ask button's `type` removed."""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
import importlib.util
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
spec = importlib.util.spec_from_file_location('lintjq', os.path.join(HERE, 'lint-jq-time.py'))
lintjq = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lintjq)

REF = re.compile(r'resourceRefId:\s*"([^"]+)"')
FILLED, OUTLINE, DYNAMIC = 'filled', 'outlined', 'dynamic'


def type_of(button):
    """FILLED, OUTLINE or DYNAMIC for one Button document."""
    data = (button.get('spec') or {}).get('widgetData') or {}
    tmpl = (button.get('spec') or {}).get('widgetDataTemplate') or []
    agentiko = data.get('intent') == 'agentiko'
    own = data.get('type')
    dynamic = [t for t in tmpl if t.get('forPath') == 'type']
    if data.get('intent') == 'dismiss':
        return OUTLINE        # the frontend draws a dismiss button outlined whatever its type says
    if dynamic and agentiko:
        return DYNAMIC
    if dynamic:
        return OUTLINE        # its own template picks which of several buttons is the main one; not decided from the files
    if agentiko:
        return OUTLINE if own == 'default' else FILLED
    return FILLED if own in (None, 'primary') else OUTLINE


def dynamic_can_be_primary(button):
    tmpl = (button.get('spec') or {}).get('widgetDataTemplate') or []
    data = (button.get('spec') or {}).get('widgetData') or {}
    return data.get('type') == 'default' and any('"primary"' in (t.get('expression') or '') for t in tmpl if t.get('forPath') == 'type')


def row_ids(doc):
    """The ref ids a widget lists as its children (items and every id a template can emit)."""
    ids = []
    for item in ((doc.get('spec') or {}).get('widgetData') or {}).get('items') or []:
        if isinstance(item, dict) and item.get('resourceRefId'):
            ids.append(item['resourceRefId'])
    spec = doc.get('spec') or {}
    for key in ('resourcesRefsTemplate', 'widgetDataTemplate'):
        ids += REF.findall(repr(spec.get(key) or ''))
        ids += REF.findall(str(spec.get(key) or '').replace("'", '"').replace('\\"', '"'))
    return list(dict.fromkeys(ids))


# Buttons a template picks ONE of: they are never in the row together.
ALTERNATIVES = [{'resource-detail-ask-agentiko', 'resource-detail-ask-agentiko-off'}]


def check(docs, buttons=None):
    """Findings for a list of rendered documents. `buttons` = every Button of every chart by name (a header can list a button that another chart ships, for example `portal`'s new-composition)."""
    buttons = buttons or {d['metadata']['name']: d for d in docs if d.get('kind') == 'Button'}
    out = []
    for doc in docs:
        refs = {r.get('id'): r.get('name') for r in ((doc.get('spec') or {}).get('resourcesRefs') or {}).get('items') or []}
        kids = []
        for rid in row_ids(doc):
            name = refs.get(rid)
            if name in buttons:
                kids.append(buttons[name])
        kinds = [(b['metadata']['name'], type_of(b)) for b in kids]
        filled = [n for n, k in kinds if k == FILLED]
        for alt in ALTERNATIVES:
            if len(set(filled) & alt) > 1:
                filled = [n for n in filled if n not in alt] + [sorted(alt)[0]]
        for n, k in kinds:
            if k == DYNAMIC and not dynamic_can_be_primary(buttons[n]):
                out.append(f'{doc["kind"]}/{doc["metadata"]["name"]}: {n} sets its type by a template, so it must say `type: default` and its expression must be able to return "primary"')
        if len(filled) > 1:
            out.append(f'{doc["kind"]}/{doc["metadata"]["name"]}: {len(filled)} filled buttons side by side ({", ".join(filled)}): one is the main action, the others `type: default`')
    return out


def row_action_findings(doc):
    """A list or card with several row actions (`rowActions` of an itemTemplate) draws one filled action at most; an agentiko one is outlined
    (a row action is outlined unless it says `type: primary`; one that has a `visibleWhenKey` is shown by a row's state, as one of several steps, and is not counted)."""
    found = []

    def walk(v, path):
        if isinstance(v, dict):
            for k, x in v.items():
                if k == 'rowActions' and isinstance(x, list):
                    filled = [a.get('actionId') for a in x if isinstance(a, dict) and a.get('type') == 'primary' and not a.get('visibleWhenKey')]
                    if len(filled) > 1:
                        found.append(f'{doc["kind"]}/{doc["metadata"]["name"]}: {len(filled)} filled row actions side by side ({", ".join(map(str, filled))})')
                walk(x, path + [k])
        elif isinstance(v, list):
            for x in v:
                walk(x, path)
    walk((doc.get('spec') or {}).get('widgetData') or {}, [])
    return found


def button(name, **data):
    return {'kind': 'Button', 'metadata': {'name': name}, 'spec': {'widgetData': data}}


def row(*names):
    return {'kind': 'Flex', 'metadata': {'name': 'row'}, 'spec': {'widgetData': {'items': [{'resourceRefId': n} for n in names]},
                                                                 'resourcesRefs': {'items': [{'id': n, 'name': n} for n in names]}}}


fails = 0


def expect(label, got, want):
    global fails
    ok = got == want
    fails += 0 if ok else 1
    print(('[PASS] ' if ok else '[FAIL] ') + label + ('' if ok else f'\n  got  {got}\n  want {want}'))


# controls
ctl = lambda *b: [row(*[x['metadata']['name'] for x in b])] + list(b)
expect('control: two primaries side by side are caught', len(check(ctl(button('a'), button('b', type='primary')))), 1)
expect('control: an Ask Agentiko without type: default beside a primary is caught', len(check(ctl(button('a'), button('ask', intent='agentiko')))), 1)
expect('control: an outlined Ask beside a primary passes', check(ctl(button('a'), button('ask', intent='agentiko', type='default'))), [])
expect('control: a filled button beside outlined ones passes', check(ctl(button('a'), button('b', type='default'), button('c', type='link'))), [])
dyn = button('ask', intent='agentiko', type='default')
dyn['spec']['widgetDataTemplate'] = [{'forPath': 'type', 'expression': '${ if .x then "primary" else "default" end }'}]
expect('control: a dynamic Ask that can be primary beside a primary passes', check(ctl(button('a'), dyn)), [])
bad = copy.deepcopy(dyn)
bad['spec']['widgetDataTemplate'] = [{'forPath': 'type', 'expression': '${ "default" }'}]
expect('control: two filled row actions in one list are caught', len(row_action_findings({'kind': 'Listy', 'metadata': {'name': 'l'}, 'spec': {'widgetData': {'itemTemplate': {'rowActions': [{'actionId': 'a', 'type': 'primary'}, {'actionId': 'b', 'type': 'primary'}]}}}})), 1)
expect('control: one filled and one outlined row action pass', row_action_findings({'kind': 'Listy', 'metadata': {'name': 'l'}, 'spec': {'widgetData': {'itemTemplate': {'rowActions': [{'actionId': 'a', 'type': 'primary'}, {'actionId': 'b', 'type': 'default'}]}}}}), [])
expect('control: a dynamic Ask that can never be primary is caught', len(check(ctl(button('a'), bad))), 1)

# every chart, as CI renders it
rendered = {}
for chart in sorted(os.listdir(os.path.join(REPO, 'helm'))):
    path = os.path.join(REPO, 'helm', chart)
    if os.path.isdir(os.path.join(path, 'templates')):
        rendered[chart] = lintjq.render(path, lintjq.EXTRA_VALUES.get(chart, []))
every = {d['metadata']['name']: d for docs in rendered.values() for d in docs if d.get('kind') == 'Button'}
total = len(every)
for chart, docs in rendered.items():
    for f in [x for d in docs for x in row_action_findings(d)] + check(docs, every):
        fails += 1
        print(f'[FAIL] {chart}: {f}')
mutated = copy.deepcopy(every)
mutated['compositions-ask-agentiko']['spec']['widgetData'].pop('type', None)
expect('control: the real compositions header with the Ask button\'s type removed is caught', len(check(rendered['compositions-page'], mutated)) >= 1, True)
print(f'[{"FAIL" if fails else "PASS"}] {total} buttons over every chart: {fails} failure(s)')
sys.exit(1 if fails else 0)
