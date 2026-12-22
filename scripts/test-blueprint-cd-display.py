#!/usr/bin/env python3
"""How the blueprint page shows a condition that is not Ready, by core-provider's `display` (none, info, warning, error).

core-provider publishes, per (condition, status, reason) of a CompositionDefinition, how much a person has to care (`display`); scripts/gen-reason-defs.py writes
those into `cdDisplay` in portal.cdReadyDefs. blueprint-detail reads it by "Condition/Status/Reason" and writes no condition's name:
  error    counted, red when False (as every problem was before the field existed)
  warning  counted, orange with an exclamation mark, never "failing" (somebody should do something)
  info     shown after the counted ones in gray, NOT counted (conditionsView.hints, hintCount; `shown` is both)
  none     the closed fold, with the True ones
  absent   (the field missing, or a reason the portal does not list) read as before the field existed: a True one or an informational type is none, any other is error.
This runs the page's filter and the widgets' templates as the chart renders them, on a copy of the chart whose cdDisplay holds the map below (the generated one is
empty until core-provider publishes the field). CONTROL: the same checks on a copy whose filter ignores the map fail. Uses `helm` and `jq`. Exit code = failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
_spec = importlib.util.spec_from_file_location('verdict', os.path.join(HERE, 'test-blueprint-detail-verdict.py'))
V = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(V)

CHART = os.path.join(ROOT, 'helm', 'blueprints-page')
TPL = os.path.join('templates', '_cd-ready-reasons.tpl')
RA = os.path.join('templates', 'restaction.blueprint-detail.yaml')
# The rows of core-provider's table, as it will publish the field: a representative few of each weight, for the page to read.
DISPLAY = {
    'KindFromOneChart/False/DifferentChart': 'warning',
    'KindFromOneChart/Unknown/SourcesDiffer': 'info',
    'KindFromOneChart/Unknown/ChartsNotComparable': 'none',
    'KindFromOneChart/True/SameChart': 'none',
    'KindFromOneChart/True/NoEarlierDefinition': 'none',
    'ControllerActive/False/Unavailable': 'error',
    'AuthnMappingApplied/False/AuthnNotInstalled': 'info',
    'ChartImagesRecorded/False/TooManyImages': 'warning',
}


def variant(tmp, display=None, mutate=None):
    """A copy of the chart whose cdDisplay is `display` (the stock one when None), and whose filter is changed by `mutate` ((old, new))."""
    dst = os.path.join(tmp, 'chart')
    shutil.copytree(CHART, dst)
    for rel, old, new in ([(TPL, 'def cdDisplay: {};', 'def cdDisplay: {' + ', '.join(f'"{k}": "{v}"' for k, v in display.items()) + '};')] if display is not None else []) + ([(RA,) + mutate] if mutate else []):
        path = os.path.join(dst, rel)
        text = open(path, encoding='utf-8').read()
        assert text.count(old) == 1, (rel, old, text.count(old))
        open(path, 'w', encoding='utf-8').write(text.replace(old, new))
    return dst


def run_checks(chart):
    docs = V.render(chart)
    ra = docs[('RESTAction', 'blueprint-detail')]['spec']['filter']
    bad = []

    def check(label, got, want):
        if got != want:
            bad.append(label)
            print(f'  FAIL {label}:\n    got  {got!r}\n    want {want!r}')

    def run(conds):
        data = {'name': 'shop', 'namespace': 'krateo-system', 'compdef': V.cd(conds), 'catalog': {'entries': {'shop': [{'version': '1.3.0'}]}}, 'comps': {'items': []}}
        return V.jq(ra, data)

    def first(rows):
        # a control that drops the map shows no row: say so as a failed check, never an IndexError
        return rows[0] if rows else {}

    def tile(out, title):
        return next(f for f in out['facts'] if f['title'] == title)

    base = [V.c('Ready', 'True', 'Available'), V.c('Synced', 'True', 'ReconcileSuccess'), V.c('ControllerActive', 'True', 'Running')]
    c = V.c
    # DifferentChart: an orange warning with its action text, never "failing"
    w = run(base + [c('KindFromOneChart', 'False', 'DifferentChart', 'shop and shop-b both produce Shop')])
    cv = w['conditionsView']
    check('DifferentChart: one counted row, a warning with the exclamation mark', [(a['type'], a['tone'], a['icon']) for a in cv['attention']], [('KindFromOneChart', 'warning', 'fa-triangle-exclamation')])
    check('DifferentChart: the platform message is in the row', 'shop and shop-b both produce Shop' in first(cv['attention']).get('desc', ''), True)
    # the generated next step comes with the action table at core-provider's pin; KindFromOneChart is not in it until the pin moves, so a row that is shows it
    t = run(base + [c('ChartImagesRecorded', 'False', 'TooManyImages', 'm')])
    check('a warning carries the generated next step', ('The chart renders more distinct images' in first(t['conditionsView']['attention']).get('desc', ''), first(t['conditionsView']['attention']).get('tone')), (True, 'warning'))
    i = run(base + [c('AuthnMappingApplied', 'False', 'AuthnNotInstalled', 'm')])
    check('a hint carries the generated next step too', ('installs authn' in first(i['conditionsView']['shown']).get('desc', ''), first(i['conditionsView']['shown']).get('tone'), i['conditionsView']['attentionCount']), (True, 'info', 0))
    check('DifferentChart: "needs attention", orange, not "failing"', (tile(w, 'Conditions')['textKey'], tile(w, 'Conditions')['color'], cv['summaryKey'], cv['summaryType']),
          ('app.blueprints.detail.fact-conditions-attention', 'orange', 'app.blueprints.detail.conditions-summary-attention', 'warning'))
    # SourcesDiffer: a neutral hint, not counted
    h = run(base + [c('KindFromOneChart', 'Unknown', 'SourcesDiffer', 'a and b differ')])
    cv = h['conditionsView']
    check('SourcesDiffer: not counted as a problem', (cv['attentionCount'], cv['hintCount'], cv['summaryKey'], cv['summaryType']), (0, 1, 'app.blueprints.detail.fact-conditions-healthy', 'success'))
    check('SourcesDiffer: shown, gray, with the info mark', [(a['type'], a['tone'], a['icon']) for a in cv['shown']], [('KindFromOneChart', 'info', 'fa-circle-info')])
    check('SourcesDiffer: the tile does not read "needs attention" or "failing"', tile(h, 'Conditions')['textKey'], 'app.blueprints.detail.fact-conditions-healthy')
    check('SourcesDiffer: the fold counts the rest only, and says "other" because something is shown above it', (cv['restCount'], cv['foldKey']), (3, 'app.blueprints.detail.conditions-fold-rest'))
    # ChartsNotComparable and the two True ones: nothing
    n = run(base + [c('KindFromOneChart', 'Unknown', 'ChartsNotComparable'), c('KindFromOneChart', 'True', 'SameChart')])
    cv = n['conditionsView']
    check('ChartsNotComparable and the True ones: not counted, not shown, in the fold', (cv['attentionCount'], cv['hintCount'], cv['shown'], cv['restCount']), (0, 0, [], 5))
    # an error row, and the order: counted first, hints after
    e = run(base + [c('ControllerActive', 'False', 'Unavailable', 'no replicas'), c('KindFromOneChart', 'Unknown', 'SourcesDiffer'), c('KindFromOneChart', 'False', 'DifferentChart')])
    cv = e['conditionsView']
    check('an error row is red; counted rows come first, the hint last', [(a['type'], a['tone']) for a in cv['shown']],
          [('ControllerActive', 'failed'), ('KindFromOneChart', 'warning'), ('KindFromOneChart', 'info')])
    check('an error and a warning: "needs attention", red, the hint is not in the count', (cv['attentionCount'], cv['hintCount'], cv['summaryKey'], tile(e, 'Conditions')['color']),
          (2, 1, 'app.blueprints.detail.conditions-summary-attention', 'red'))
    # a row the map does not list reads as before the field existed
    u = run(base + [c('KindFromOneChart', 'False', 'AReasonFrom2030', 'm'), c('SchemaFullyEnforced', 'False', 'ConstraintsNotEnforced')])
    cv = u['conditionsView']
    check('a reason the map does not list: a problem as before; an informational type stays quiet', ([(a['type'], a['tone']) for a in cv['attention']], cv['hintCount'], cv['restCount']),
          ([('KindFromOneChart', 'failed')], 0, 4))
    # the widgets draw it
    lst = docs[('Listy', 'blueprint-detail-conditions-attention')]
    colors = lst['spec']['widgetData']['itemTemplate']['color']['map']
    check('the list reads `shown` and colours a warning orange', (V.jq(V.expr(lst, 'dataSource'), h) == cv_shown(h), colors.get('warning')), (True, 'orange'))
    card = docs[('Card', 'card-blueprint-detail-conditions')]
    ids = [i['resourceRefId'] for i in V.jq(V.expr(card, 'items'), h)]
    check('with only a hint the list is drawn, with the summary and the fold', ids, ['listy-blueprint-detail-conditions-summary', 'listy-blueprint-detail-conditions-attention', 'collapse-blueprint-detail-conditions-rest'])
    ids = [i['resourceRefId'] for i in V.jq(V.expr(card, 'items'), n)]
    check('with nothing to show the list is not drawn', ids, ['listy-blueprint-detail-conditions-summary', 'collapse-blueprint-detail-conditions-rest'])
    return bad


def cv_shown(out):
    return out['conditionsView']['shown']


def main():
    fails = 0
    with tempfile.TemporaryDirectory() as tmp:
        print('the page with the map')
        fails += len(run_checks(variant(tmp, DISPLAY)))
    with tempfile.TemporaryDirectory() as tmp:
        print('CONTROL: a filter that ignores the map must fail the same checks')
        ignored = run_checks(variant(tmp, DISPLAY, ('if $d != null then $d elif', 'if false then $d elif')))
        if not ignored:
            print('  FAIL control: a filter that ignores cdDisplay passed')
            fails += 1
        else:
            print(f'  control ok: {len(ignored)} check(s) fail without the map')
    with tempfile.TemporaryDirectory() as tmp:
        print('the stock chart (no field published yet): DifferentChart is read as before')
        stock = V.render(variant(tmp))
        data = {'name': 'shop', 'namespace': 'krateo-system', 'compdef': V.cd([V.c('Ready', 'True', 'Available'), V.c('Synced', 'True', 'ReconcileSuccess'), V.c('KindFromOneChart', 'False', 'DifferentChart', 'x')]),
                'catalog': {'entries': {'shop': [{'version': '1.3.0'}]}}, 'comps': {'items': []}}
        out = V.jq(stock[('RESTAction', 'blueprint-detail')]['spec']['filter'], data)
        got = [(a['tone'], out['conditionsView']['hintCount']) for a in out['conditionsView']['attention']]
        if got != [('failed', 0)]:
            print(f'  FAIL the field missing is read as before: {got!r}')
            fails += 1
    # the generator writes the map from the rows that carry the field, and refuses a value it does not know
    gspec = importlib.util.spec_from_file_location('gen', os.path.join(HERE, 'gen-reason-defs.py'))
    gen = importlib.util.module_from_spec(gspec)
    gspec.loader.exec_module(gen)
    doc = {'reasons': [{'condition': 'Ready', 'status': 'False', 'reason': 'Creating', 'display': 'warning'},
                       {'condition': 'KindFromOneChart', 'status': 'False', 'reason': 'DifferentChart', 'display': 'warning'},
                       {'condition': 'KindFromOneChart', 'status': 'Unknown', 'reason': 'SourcesDiffer', 'display': 'info'},
                       {'condition': 'Synced', 'status': 'True', 'reason': 'ReconcileSuccess'}]}
    got = gen.cd_display(doc)
    if got != {'KindFromOneChart/False/DifferentChart': 'warning', 'KindFromOneChart/Unknown/SourcesDiffer': 'info'}:
        print(f'  FAIL the generator keeps the rows that carry display, never Ready, never a row without one: {got!r}')
        fails += 1
    try:
        gen.cd_display({'reasons': [{'condition': 'Synced', 'status': 'True', 'reason': 'X', 'display': 'loud'}]})
        print('  FAIL the generator accepted display "loud"')
        fails += 1
    except ValueError:
        pass
    print('FAIL' if fails else 'ok', f'({fails} failure(s))')
    return fails


if __name__ == '__main__':
    sys.exit(main())
