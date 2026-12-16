#!/usr/bin/env python3
"""The operations pages' design-system audit findings, over the charts as they render.

Each case pins one finding so it cannot come back:
  #71  the blueprint create card carries no hint that is wrong on the Review step
  #81  an ordinary blueprint's card has no "blueprint" tag and is not tinted
  #78  a composition's search-result dot is its state, the type and place are the neutral description line
  #79  the resource page's Conditions sit in a Card, and an object that is not Available carries a red tag
  #88  the marketplace install form names the chart fields in a person's words, not the CRD's property names
  #89  no onboarding step card repeats the step the rail above it already names
  #90  one Descriptions look across the blueprint, marketplace and composition detail pages
  #92  the dashboard's trial notice is one frame, not a list border around a card
Runs the charts' own jq where there is one. Exit code = failures.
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
HELM = os.path.join(os.path.dirname(HERE), 'helm')
JQ = os.environ.get('JQ', 'jq')
FAILS = []


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', os.path.join(HELM, chart), copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read().replace('CHART_VERSION', '0.0.0')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        out = subprocess.run(['helm', 'template', 't', copy, '--namespace', 'krateo-system'], capture_output=True, text=True, check=True).stdout
    return [d for d in yaml.safe_load_all(out) if d]


def get(docs, kind, name):
    return next(d for d in docs if d.get('kind') == kind and d['metadata']['name'] == name)


def prog(expr):
    return expr.strip().removeprefix('${').removesuffix('}').strip()


def template(doc, path):
    return prog(next(t['expression'] for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == path))


def jq(program, data):
    proc = subprocess.run([JQ, '-c', program], input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode:
        raise AssertionError(f'jq: {proc.stderr.strip()}')
    return json.loads(proc.stdout)


def check(what, got, want):
    ok = got == want
    print(f"[{'PASS' if ok else 'FAIL'}] {what}" + ('' if ok else f': got {got!r}, want {want!r}'))
    if not ok:
        FAILS.append(what)


def main():
    bp, comp, search, res, mkt, onb, dash, obs = (render(c) for c in ('blueprints-page', 'compositions-page', 'search-page', 'resources-page',
                                                                      'marketplace-page', 'blueprint-onboarding-page', 'dashboard-page', 'observability-page'))

    # G10/T6: the blueprint detail's two columns stack on a phone
    cols = get(bp, 'Row', 'blueprint-detail-grid')['spec']['widgetData']['items']
    check('G10 blueprint detail columns are two from lg and one full-width column below', [(c['size'], c.get('xs'), c.get('lg')) for c in cols], [(15, 24, 15), (9, 24, 9)])

    ocols = get(obs, 'Row', 'component-detail-grid')['spec']['widgetData']['items']
    check('G10 component detail columns are two from lg and one full-width column below', [(c['size'], c.get('xs'), c.get('lg')) for c in ocols], [(15, 24, 15), (9, 24, 9)])

    # #71
    check('#71 the create card has no "Fields come from..." caption', [k for k in ('extra', 'extraKey') if k in get(bp, 'Card', 'create-form-card')['spec']['widgetData']], [])

    # #81
    grid = get(bp, 'Listy', 'blueprints-grid')
    cards = [{'metadata': {'name': n, 'namespace': 'ns'}, 'version': '1', 'tier': t, 'chart': 'c'} for n, t in (('a', 'blueprint'), ('b', 'platform'), ('c', 'observability'))]
    tags = {r['name']: r['tag'] for r in jq(template(grid, 'dataSource'), {'cards': cards})}
    check('#81 only a tier that says something is a tag', tags, {'a': '', 'b': 'platform', 'c': 'observability'})
    check('#81 an ordinary blueprint is not tinted', grid['spec']['widgetData']['itemTemplate']['color']['map']['blueprint'], 'gray')

    # #78
    lst = get(search, 'Listy', 'search-results')['spec']['widgetData']['itemTemplate']
    check('#78 the type and place are the description line, not the coloured right-hand text', (lst.get('subPrimaryText'), 'secondaryText' in lst), ('{subtitle}', False))
    cmap = lst['color']['map']
    check('#78 the dot is the composition state, in the Compositions cards\' colours',
          {k: cmap[k] for k in ('failed', 'degraded', 'drift', 'paused', 'unknown', 'pending', 'healthy')},
          {'failed': 'red', 'degraded': 'orange', 'drift': 'orange', 'paused': 'gray', 'unknown': 'gray', 'pending': 'blue', 'healthy': 'green'})
    ra = get(search, 'RESTAction', 'global-search')['spec']
    flt = ra['filter'].strip()

    def cond(t, s, r=''):
        return {'type': t, 'status': s, 'reason': r}

    def row(name, conds, wh=None):
        return {'name': name, 'ns': 'team-a', 'kind': 'WebApp', 'av': 'composition.krateo.io/v1', 'conditions': conds, 'wh': wh}
    out = jq(flt, {'q': 'o', 'comps': [row('ok', [cond('Ready', 'True', 'Available'), cond('Synced', 'True')]),
                                      row('down', [cond('Ready', 'False', 'InstallFailing')]),
                                      row('slow', [cond('Ready', 'True', 'Available')], False)], 'compdefs': [], 'catalog': [], 'clusters': [], 'incidents': [], 'gateCompositions': True})
    by = {i['title']: i for i in out['items']}
    check('#78 each composition result carries its state as the tone',
          {k: v['tone'] for k, v in by.items()}, {'ok': 'healthy', 'down': 'failed', 'slow': 'degraded'})
    check('#78 only a composition that is not Ready says so in words (exception-only)',
          {k: v['subtitle'] for k, v in by.items()}, {'ok': 'Composition · team-a', 'down': 'Composition · team-a · NotReady', 'slow': 'Composition · team-a · Degraded'})

    # #79
    page = get(res, 'Flex', 'page-resource-detail')
    expr = template(page, 'items')
    check('#79 the page lists the Conditions card, not the bare list',
          [i['resourceRefId'] for i in jq(expr, {'conditionsCount': 2})], ['resource-detail-page-header', 'card-resource-detail-conditions', 'card-resource-detail-manifest'])
    check('#79 the Conditions card is the eyebrow-titled outlined card the Manifest is',
          {k: get(res, 'Card', 'card-resource-detail-conditions')['spec']['widgetData'][k] for k in ('title', 'titleVariant', 'variant')},
          {k: get(res, 'Card', 'card-resource-detail-manifest')['spec']['widgetData'][k] for k in ('title', 'titleVariant', 'variant')} | {'title': 'Conditions'})
    check('#79 the list no longer draws its own heading', 'header' in get(res, 'Table', 'resource-detail-conditions')['spec']['widgetData'], False)
    tags = template(get(res, 'PageHeader', 'resource-detail-page-header'), 'tags')
    cs = lambda *c: {'conditions': [{'type': t, 'status': s} for t, s in c]}
    check('#79 Available=False is a red tag', jq(tags, cs(('Available', 'False'), ('Progressing', 'True'))), [{'label': 'NotAvailable', 'color': 'red'}])
    check('#79 healthy, or False on a type where False is fine: no tag', (jq(tags, cs(('Available', 'True'))), jq(tags, cs(('ReplicaFailure', 'False'))), jq(tags, {})), ([], [], []))

    # #88
    formdef = get(mkt, 'RESTAction', 'blueprint-install-formdef')['spec']['filter']
    check('#88 the install formdef titles the chart fields and the target', all(t in formdef for t in (
        '"Chart source"', '"Chart URL"', '"Chart name"', '"Chart version"', '"Target cluster"')), True)
    check('#88 no CRD vocabulary in the help text', '(the CompositionDefinition)' in formdef, False)

    # #89
    for step in ('register', 'validate', 'sandbox', 'expose'):
        wd = get(onb, 'Card', f'blueprint-onboard-{step}')['spec']['widgetData']
        check(f'#89 the {step} card does not repeat the step the rail names', [k for k in ('title', 'titleKey', 'titleVariant') if k in wd], [])

    # #90
    looks = {}
    for label, docs, kind, name in (('blueprint details', bp, 'Descriptions', 'descriptions-blueprint-detail-info'), ('blueprint about', bp, 'Descriptions', 'descriptions-blueprint-detail-about'),
                                    ('marketplace about', mkt, 'Descriptions', 'descriptions-marketplace-detail-about'),
                                    ('composition metadata', comp, 'Descriptions', 'descriptions-composition-detail-metadata'), ('composition spec', comp, 'Descriptions', 'descriptions-composition-detail-spec')):
        wd = get(docs, kind, name)['spec']['widgetData']
        looks[label] = (wd.get('variant'), wd.get('bordered'))
    # The blueprint detail's two fact cards (Versions, About) are the default variant (short label : value pairs, About in two columns; the
    # form variant ignores `column`), ruled in the BPD-2 review; every other detail page keeps the form variant.
    check('#90 one Descriptions look on the detail pages, the blueprint facts excepted', {k: v for k, v in looks.items() if not k.startswith('blueprint ')},
          {k: ('form', False) for k in looks if not k.startswith('blueprint ')})
    check('#90 the blueprint detail facts are the default variant, not bordered', {k: v for k, v in looks.items() if k.startswith('blueprint ')},
          {k: (None, False) for k in looks if k.startswith('blueprint ')})

    # #92
    check('#92 the trial notice list has no frame of its own around its card rows',
          get(dash, 'Listy', 'dashboard-trial')['spec']['widgetData']['bordered'], False)
    return len(FAILS)


if __name__ == '__main__':
    n = main()
    print(f'operations pages audit: {n} failure(s)')
    sys.exit(1 if n else 0)
