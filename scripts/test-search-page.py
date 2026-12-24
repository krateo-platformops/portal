#!/usr/bin/env python3
"""The /search page: no dead links, and a useful empty and no-result state (SRCH-1), over the chart's OWN jq.

WHAT IT PINS.
  1. A hit the caller cannot open loses its link. global-search reads each destination page's root Flex AS THE
     CALLER (a plain GET, the object the sidebar must read for the page's entry to show); a hit whose page is not the
     caller's comes back with `link: ""`, `restricted: true`, and a subtitle that says why, in words and in a
     catalog key. A blueprint that is only in the catalog opens the Marketplace, so for anyone who cannot open it the
     subtitle says "Ask your platform team to install it".
  2. An empty (or blank) term is not a search: no items, `termEmpty`. The page draws a Result that asks for a term.
  3. A term that matches nothing draws a Result that names the term, with Clear search and Ask Agentiko →. The Ask
     link is built server-side and carries the term.
  4. The palette's contract holds: search-results is still a named listies ref of the page root, and its rows still
     carry {title, subtitle, type, link} (frontend useSearchTypeahead reads exactly these).

It renders helm/search-page and runs the RESTAction's final filter and the widgets' own expressions with jq, rather
than keeping a copy of the program here. jq is preinstalled on GitHub's ubuntu runners; JQ=<gojq> runs the same
checks on the engine snowplow uses. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import subprocess
import sys
import tempfile
import urllib.parse

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
CHART = os.path.join(REPO, 'helm', 'search-page')
JQ = os.environ.get('JQ', 'jq')
FAILS = []


def render(chart=CHART, *sets):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', chart, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read().replace('version: CHART_VERSION', 'version: 0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        args = ['helm', 'template', 's', copy]
        for s in sets:
            args += ['--set', s]
        proc = subprocess.run(args, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def get(docs, kind, name):
    for d in docs:
        if d.get('kind') == kind and d.get('metadata', {}).get('name') == name:
            return d
    return None


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()}')
        return [json.loads(x) for x in proc.stdout.splitlines()]
    finally:
        os.unlink(path)


def expr(widget, for_path):
    for t in widget['spec'].get('widgetDataTemplate') or []:
        if t['forPath'] == for_path:
            e = t['expression'].strip()
            assert e.startswith('${') and e.endswith('}'), e
            return e[2:-1]
    return None


def check(what, got, want):
    ok = got == want
    print(f"[{'PASS' if ok else 'FAIL'}] {what}" + ('' if ok else f': got {got!r}, want {want!r}'))
    if not ok:
        FAILS.append(what)


def main():
    docs = render()
    ra = get(docs, 'RESTAction', 'global-search')
    flt = ra['spec']['filter']

    # 1. the destination gates: a plain GET as the caller of each page root, never an SA read
    gates = {s['name']: s for s in ra['spec']['api'] if s['name'].startswith('gate')}
    check('one gate per destination page', sorted(gates), ['gateBlueprints', 'gateClusters', 'gateCompositions', 'gateIncidents', 'gateMarketplace'])
    check('each gate is a GET of a page root Flex, as the caller (no userAccessFilter, no endpointRef)',
          sorted((s['path'].split('/flexes/')[1], s['verb'], 'userAccessFilter' in s, 'endpointRef' in s) for s in gates.values()),
          [('page-blueprints', 'GET', False, False), ('page-clusters', 'GET', False, False), ('page-compositions', 'GET', False, False),
           ('page-incidents', 'GET', False, False), ('page-marketplace', 'GET', False, False)])
    check('a refused gate does not fail the RESTAction', all(s.get('continueOnError') is True and s.get('errorKey') for s in gates.values()), True)
    moved = [d for d in render(CHART, 'destinationPages.clusters.namespace=other-clusters') if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'global-search'][0]
    check('a page chart installed in another namespace is named in values', [s['path'] for s in moved['spec']['api'] if s['name'] == 'gateClusters'],
          ['/apis/widgets.templates.krateo.io/v1beta1/namespaces/other-clusters/flexes/page-clusters'])

    comp = {'name': 'payments-db', 'ns': 'shop', 'kind': 'PostgresDatabase', 'av': 'composition.krateo.io/v1',
            'conditions': [{'type': 'Ready', 'status': 'True', 'reason': 'Available'}], 'wh': None}
    base = {'q': 'pay', 'comps': [comp], 'compdefs': [{'name': 'payments-service', 'ns': 'krateo-system'}],
            'catalog': [{'name': 'paypal-checkout', 'category': 'payments'}, {'name': 'payments-service', 'category': 'payments'}],
            'clusters': [{'name': 'pay-edge', 'ns': 'krateo-clusters'}],
            'incidents': [{'name': 'inc-1', 'ns': 'krateo-system', 'title': 'payments-api latency above SLO'}]}
    everything = {'gateCompositions': True, 'gateBlueprints': True, 'gateMarketplace': True, 'gateClusters': True, 'gateIncidents': True}
    tenant = {'gateCompositions': True, 'gateBlueprints': True}

    def hits(data):
        return {i['title']: i for i in jq(flt, data)[0]['items']}

    admin = hits(dict(base, **everything))
    check('a caller who may open every page gets a link on every hit', {t: bool(h['link']) for t, h in admin.items()}, {
        'payments-db': True, 'payments-service': True, 'paypal-checkout': True, 'pay-edge': True, 'payments-api latency above SLO': True})
    check('and none is marked restricted', [h.get('restricted') for h in admin.values()], [None] * 5)
    check('the Marketplace hit still spotlights the blueprint', admin['paypal-checkout']['link'], '/marketplace?q=paypal-checkout&spotlight=paypal-checkout')

    dev = hits(dict(base, **tenant))
    check('a caller who may open compositions and blueprints only: those keep their link',
          {t: bool(dev[t]['link']) for t in ('payments-db', 'payments-service')}, {'payments-db': True, 'payments-service': True})
    check('the cluster, the incident and the not-installed blueprint lose it',
          {t: (dev[t]['link'], dev[t]['restricted']) for t in ('pay-edge', 'payments-api latency above SLO', 'paypal-checkout')},
          {'pay-edge': ('', True), 'payments-api latency above SLO': ('', True), 'paypal-checkout': ('', True)})
    check('a not-installed blueprint says to ask the platform team to install it', (dev['paypal-checkout']['subtitle'], dev['paypal-checkout']['subtitleKey']),
          ('Not installed · Ask your platform team to install it', 'app.search.row.ask-install'))
    check('a cluster or incident says it is not available to the caller, with its kind and place for the catalog',
          [(dev[t]['subtitle'], dev[t]['subtitleKey'], dev[t]['subtitleParams']) for t in ('pay-edge', 'payments-api latency above SLO')],
          [('krateo-clusters · Not available to you', 'app.search.row.no-access', {'place': 'krateo-clusters'}),
           ('krateo-system · Not available to you', 'app.search.row.no-access', {'place': 'krateo-system'})])
    sick = dict(comp, name='payments-bad', conditions=[{'type': 'Ready', 'status': 'False', 'reason': 'Unavailable'}])
    sh = hits(dict(base, comps=[comp, sick], **tenant))
    check('a composition that is not ready names its state by catalog key (the pill), not as an English parameter value',
          [(sh[t]['state'], sh[t]['stateKey']) for t in ('payments-db', 'payments-bad')],
          [('', ''), ('Not ready', 'app.shared.composition-state.failed')])
    nobody = hits(dict(base))
    check('a caller with no gate answered (a refused or failed read) gets no link at all', [h['link'] for h in nobody.values()], [''] * 5)
    check('an installed blueprint is gated by the Blueprints page, not the Marketplace',
          (hits(dict(base, gateBlueprints=True))['payments-service']['link'], hits(dict(base, gateMarketplace=True))['payments-service']['link']),
          ('/blueprints/krateo-system/payments-service', ''))

    # 2 and 3. empty and no-result
    for label, q in (('an empty term', ''), ('a blank term', '   ')):
        out = jq(flt, dict(base, q=q, **everything))[0]
        check(f'{label} lists nothing and says so', (out['items'], out['termEmpty'], out['q']), ([], True, ''))
    none = jq(flt, dict(base, q='zzq', **everything))[0]
    check('a term that matches nothing is not an empty term', (none['items'], none['termEmpty'], none['q']), ([], False, 'zzq'))
    path, _, query = none['askHref'].partition('?')
    qs = urllib.parse.parse_qs(query)
    check('Ask Agentiko opens this page with the term and a prompt that names it', (path, qs['q'], 'zzq' in qs['ask'][0]), ('/search', ['zzq'], True))
    check('the term is trimmed', jq(flt, dict(base, q='  PAY  ', **everything))[0]['q'], 'PAY')

    # the widgets
    page = get(docs, 'Flex', 'page-search')
    items = expr(page, 'items')

    def drawn(termEmpty, n):
        return [i['resourceRefId'] for i in jq(items, {'termEmpty': termEmpty, 'total': n, 'items': [{}] * n})[0]]
    check('no term: the header and the ask for a term', drawn(True, 0), ['search-page-header', 'search-empty'])
    check('a term and no hit: the header, the no-results Result and its two buttons', drawn(False, 0),
          ['search-page-header', 'search-no-results', 'search-no-results-actions'])
    check('a term and hits: the header and the results', drawn(False, 3), ['search-page-header', 'search-type-chips', 'search-results'])
    def drawn_unread(termEmpty, n, unread):
        return [i['resourceRefId'] for i in jq(items, {'termEmpty': termEmpty, 'total': n, 'items': [{}] * n, 'unread': unread})[0]]
    one = [{'type': 'incident', 'cause': 'unexpected'}]
    check('a source that could not be searched: the alert above the results, the other hits still drawn', drawn_unread(False, 3, one),
          ['search-page-header', 'search-unread', 'search-type-chips', 'search-results'])
    check('a source that could not be searched and no hit: the alert in place of "Nothing matches", the buttons stay', drawn_unread(False, 0, one),
          ['search-page-header', 'search-unread', 'search-no-results-actions'])
    check('no term: no alert, nothing was searched', drawn_unread(True, 0, one), ['search-page-header', 'search-empty'])
    check('control: no source failed, no alert', drawn_unread(False, 3, []), ['search-page-header', 'search-type-chips', 'search-results'])
    alert = get(docs, 'Alert', 'search-unread')
    check('the alert names each source and its cause, by one catalog key with the type and the cause',
          jq(expr(alert, 'rowItems'), {'unread': [{'type': 'incident', 'cause': 'unexpected'}, {'type': 'cluster', 'cause': 'denied'}]})[0],
          [{'text': 'Incidents couldn’t be searched (an unexpected error).', 'textKey': 'app.search.unread.source', 'textParams': {'type': 'incident', 'cause': 'unexpected'}},
           {'text': 'Clusters couldn’t be searched (access was denied).', 'textKey': 'app.search.unread.source', 'textParams': {'type': 'cluster', 'cause': 'denied'}}])
    status = lambda code, msg='x': {'code': code, 'reason': 'x', 'message': msg}
    res = jq(flt, dict(base, **everything, incidents=[], incidentsError=[status(500)]))[0]
    check('an incidents read that failed: named, and the compositions, blueprints and clusters are still found',
          (res['unread'], sorted({i['type'] for i in res['items']})), ([{'type': 'incident', 'cause': 'unexpected'}], ['blueprint', 'cluster', 'composition']))
    res = jq(flt, dict(base, **everything, clustersError=[status(403)], compsError=[status(500)], crdsError=[status(503)]))[0]
    check('several sources: each with its own class (denied, unreachable or unexpected)', res['unread'],
          [{'type': 'composition', 'cause': 'unreachable'}, {'type': 'cluster', 'cause': 'denied'}])
    check('a kind the platform does not serve (every entry a 404 on the list) is not a failure', jq(flt, dict(base, **everything, incidentsError=[status(404)]))[0]['unread'], [])
    check('control: every read answered', jq(flt, dict(base, **everything))[0]['unread'], [])
    check('control: a failed read with no hit says the sources, not "no results" about them', jq(flt, dict(base, q='zzq', **everything, incidentsError=[status(500)]))[0]['unread'],
          [{'type': 'incident', 'cause': 'unexpected'}])
    refs = {r['id'] for r in page['spec']['resourcesRefs']['items']}
    check('every ref the page can draw is declared, and so is the one the palette follows',
          {'search-page-header', 'search-empty', 'search-no-results', 'search-no-results-actions', 'search-results'} <= refs, True)
    check('the page declares the kinds it draws', {'results', 'flexes', 'listies', 'pageheaders'} <= set(page['spec']['widgetData']['allowedResources']), True)
    check('the page and its widgets carry the term for the cache', all(
        'q' in (d['spec'].get('keyExtras') or []) for d in docs
        if d.get('kind') in ('Flex', 'Result', 'Button', 'PageHeader', 'Listy') and d['metadata']['name'].startswith('search')), True)

    hdr = get(docs, 'PageHeader', 'search-page-header')
    check('the header counts nothing for no term and the hits for a term',
          (jq(expr(hdr, 'counter'), {'termEmpty': True, 'items': []}), jq(expr(hdr, 'counter'), {'termEmpty': False, 'total': 3, 'items': [1]})), ([], [3]))
    check('the header says what was searched, by catalog key, with the term as parameter',
          (jq(expr(hdr, 'subtitleKey'), {'termEmpty': True})[0], jq(expr(hdr, 'subtitleKey'), {'termEmpty': False})[0], jq(expr(hdr, 'subtitleParams'), {'q': 'pay'})[0]),
          ('app.search.header.subtitle-empty', 'app.search.header.subtitle-term', {'term': 'pay'}))
    check('the header names no literal subtitle as a forPath (it would replace the key)', expr(hdr, 'subtitle'), None)

    nr = get(docs, 'Result', 'search-no-results')
    check('no results names the term it searched for', jq(expr(nr, 'titleParams'), {'q': 'zzq'})[0], {'term': 'zzq'})
    ask = get(docs, 'Button', 'search-ask-agentiko')
    check('Ask Agentiko is the fixed agent entry point, filled from the server-built link',
          (ask['spec']['widgetData']['label'], ask['spec']['widgetData']['intent'], jq(expr(ask, 'actions'), none)[0]['navigate'][0]['path'] == none['askHref']),
          ('Ask Agentiko →', 'agentiko', True))
    clear = get(docs, 'Button', 'search-clear')
    check('Clear search goes back to /search with no term', clear['spec']['widgetData']['actions']['navigate'][0]['path'], '/search')

    # 4. the palette's contract
    row = get(docs, 'Listy', 'search-results')
    check('a hit with no link is not a clickable row (navigateTo resolves empty)', row['spec']['widgetData']['itemTemplate']['navigateTo'], '{link}')
    check('the rows still carry what the palette reads', all(k in admin['payments-db'] for k in ('title', 'subtitle', 'type', 'link')), True)

    # SRCH-2: type chips, the type pill, ordering, description search
    def run(**kw):
        return jq(flt, dict(base, **everything, **kw))[0]
    out = run()
    check('chips: All, then each kind that has a hit, with counts and routes that keep the term',
          [(c['key'], c['total'], c['route'], c['active']) for c in out['chips']],
          [('', 5, '/search?q=pay', True), ('composition', 1, '/search?q=pay&type=composition', False), ('blueprint', 2, '/search?q=pay&type=blueprint', False),
           ('cluster', 1, '/search?q=pay&type=cluster', False), ('incident', 1, '/search?q=pay&type=incident', False)])
    check('a chip carries no `count` of its own: the row would draw it a second time', any('count' in c for c in out['chips']), False)
    check('a chip names its count by catalog key and carries the English fallback', (out['chips'][1]['label'], out['chips'][1]['labelKey'], out['chips'][1]['labelParams']),
          ('Compositions 1', 'app.search.chip.composition', {'count': 1}))
    sel = run(type='blueprint')
    check('?type= narrows the rows, not the chips', ([i['type'] for i in sel['items']], [c['total'] for c in sel['chips']], [c['active'] for c in sel['chips']]),
          (['blueprint', 'blueprint'], [5, 1, 2, 1, 1], [False, False, True, False, False]))
    check('a type that is not one is ignored', (run(type='nonsense')['type'], len(run(type='nonsense')['items'])), ('', 5))
    check('no chips when nothing matched', run(q='zzq')['chips'], [])
    check('every row carries its type word and key for the pill', sorted({(i['label'], i['labelKey']) for i in out['items']}),
          [('Blueprint', 'app.search.type.blueprint'), ('Cluster', 'app.search.type.cluster'), ('Composition', 'app.search.type.composition'), ('Incident', 'app.search.type.incident')])
    check('a composition that is not Ready carries its state for the second pill; a Ready one carries none', sorted({(i['state'], i['tone']) for i in jq(flt, dict(base, comps=[comp, dict(comp, name='payments-bad', conditions=[{'type': 'Ready', 'status': 'False', 'reason': 'InstallFailing'}])], **everything))[0]['items'] if i['type'] == 'composition'}), [('', 'healthy'), ('Not ready', 'failed')])
    check('only a not-installed blueprint the caller may open carries a link of its own (url)', {i['title']: i.get('url', '') for i in out['items']}.get('paypal-checkout') == '/marketplace?q=paypal-checkout&spotlight=paypal-checkout' and all(not i.get('url') for i in out['items'] if i['title'] != 'paypal-checkout'), True)
    check('and not for a caller who may not open the Marketplace', [i['url'] for i in jq(flt, dict(base, **tenant))[0]['items'] if i['title'] == 'paypal-checkout'], [''])
    tmpl = row['spec']['widgetData']['itemTemplate']
    check('the rows draw the state pill and the Marketplace link', (tmpl['extraTag']['text'], tmpl['linkTo'], tmpl['linkTextKey']), ('{state}', '{url}', 'app.search.row.open-marketplace'))
    check('a row no longer repeats the type in its subtitle', [i['subtitle'] for i in out['items'] if i['type'] in ('cluster', 'incident')], ['krateo-clusters', 'krateo-system'])
    check('the header counts all matches, whatever the chip', jq(expr(hdr, 'counter'), sel), [5])
    rank = jq(flt, dict(base, q='pa', **everything, comps=[dict(comp, name='zz-pa'), dict(comp, name='pa'), dict(comp, name='pay-1'), dict(comp, name='xpay')]))[0]['items']
    check('exact, then prefix, then the rest', [i['title'] for i in rank if i['type'] == 'composition'], ['pa', 'pay-1', 'zz-pa', 'xpay'])
    desc = dict(base, q='ledger', catalog=[{'name': 'billing-core', 'category': 'finance', 'description': 'A double-entry Ledger service'}], compdefs=[], comps=[], clusters=[], incidents=[], **everything)
    got = jq(flt, desc)[0]['items']
    check('a blueprint is found by its description', [(i['title'], i['rank']) for i in got], [('billing-core', 3)])
    check('a name match comes before a description match', [i['title'] for i in jq(flt, dict(desc, q='bill', catalog=[
        {'name': 'a-svc', 'category': 'x', 'description': 'handles billing'}, {'name': 'billing-core', 'category': 'x', 'description': ''}]))[0]['items']], ['billing-core', 'a-svc'])
    check('an installed blueprint carries the catalog description for the match', [(i['title'], i['rank']) for i in jq(flt, dict(desc, compdefs=[{'name': 'billing-core', 'ns': 'krateo-system'}]))[0]['items']], [('billing-core', 3)])
    check('the catalog read keeps the description', 'description' in [s for s in ra['spec']['api'] if s['name'] == 'catalog'][0].get('postFilter', json.dumps(ra['spec']['api'])), True)
    pg = expr(page, 'items')
    check('with hits the page draws the chips above the results', [i['resourceRefId'] for i in jq(pg, {'termEmpty': False, 'total': 3})[0]], ['search-page-header', 'search-type-chips', 'search-results'])
    check('a type with no rows is still not "no results" while the term matches', [i['resourceRefId'] for i in jq(pg, {'termEmpty': False, 'total': 3, 'items': []})[0]][-1], 'search-results')
    check('the results rows show the type as a pill', (row['spec']['widgetData']['itemTemplate'].get('secondaryText'), row['spec']['widgetData']['itemTemplate'].get('secondaryTextAsTag')), ('{label}', True))

    inst = jq(flt, dict(base, compdefs=[{'name': 'payments-service', 'ns': 'krateo-system', 'version': '1.2.0'}], **everything))[0]['items']
    check('an installed blueprint says its version', [(i['subtitle'], i['subtitleKey'], i['subtitleParams']) for i in inst if i['title'] == 'payments-service'],
          [('Installed · 1.2.0', 'app.search.row.installed-version', {'version': '1.2.0'})])
    check('the compdefs read projects the chart version', 'spec.chart.version' in [s for s in ra['spec']['api'] if s['name'] == 'compdefs'][0]['filter'], True)

    check('every row carries the term for the bold match, and only the name is marked (not the type pill)', ({i['term'] for i in out['items']}, row['spec']['widgetData']['itemTemplate'].get('highlightTerm'), row['spec']['widgetData']['itemTemplate'].get('highlightSlots')), ({'pay'}, '{term}', ['primaryText', 'subPrimaryText', 'subSecondaryText']))
    check('a hit found only by its description shows that description, the term in it marked; a name hit shows no such line',
          ([i['matchedDescription'] for i in got], {i['title']: i['matchedDescription'] for i in jq(flt, dict(desc, q='bill', catalog=[
              {'name': 'a-svc', 'category': 'x', 'description': 'handles billing'}, {'name': 'billing-core', 'category': 'x', 'description': 'billing'}]))[0]['items']},
           (tmpl.get('subSecondaryText'), tmpl.get('subSecondaryPlacement'))),
          (['A double-entry Ledger service'], {'a-svc': 'handles billing', 'billing-core': ''}, ('{matchedText}', 'left')))
    check('a long description is cut at 200 characters', len(jq(flt, dict(desc, catalog=[{'name': 'b', 'category': 'x', 'description': 'ledger ' + 'x' * 400}]))[0]['items'][0]['matchedDescription']), 200)
    # MORE FIELDS than the name: a composition's namespace and own labels, a blueprint's category. Each has a control that must not match.
    lab = dict(comp, name='orders', ns='team-a', labels=['env=prod', 'tier=web'])
    only = dict(base, comps=[lab], compdefs=[], catalog=[{'name': 'ledger', 'category': 'finance', 'description': ''}], clusters=[], incidents=[], **everything)
    ns_hit = jq(flt, dict(only, q='team-a'))[0]['items']
    check('a composition is found by its namespace, and says nothing under the row (the namespace is in its own line, which is marked)',
          [(i['title'], i['rank'], i['matchedText']) for i in ns_hit], [('orders', 4, '')])
    lab_hit = jq(flt, dict(only, q='env=pr'))[0]['items']
    check('a composition is found by one of its labels, which is shown under the row', [(i['title'], i['rank'], i['matchedLabel'], i['matchedText']) for i in lab_hit], [('orders', 5, 'env=prod', 'env=prod')])
    check('CONTROL: a term that is in no name, namespace, label or description finds nothing', jq(flt, dict(only, q='zzq'))[0]['items'], [])
    check('a name hit still comes before a namespace hit and a namespace hit before a label hit', [i['title'] for i in jq(flt, dict(only, q='a', catalog=[], comps=[dict(lab, name='lbl', ns='zz', labels=['team=a']), dict(lab, name='plb', ns='ns-a', labels=[]), dict(lab, name='a-one', ns='z', labels=[])]))[0]['items']], ['a-one', 'plb', 'lbl'])
    cat = jq(flt, dict(only, q='financ'))[0]['items']
    check('a blueprint that is not installed is found by its category', [(i['title'], i['rank']) for i in cat], [('ledger', 4)])
    check('CONTROL: the word "Installed" of an installed blueprint line is not a field to search', jq(flt, dict(only, q='install', compdefs=[{'name': 'ledger', 'ns': 'krateo-system', 'version': '1.0'}], catalog=[{'name': 'ledger', 'category': 'finance', 'description': ''}]))[0]['items'], [])
    comps_filter = [s_ for s_ in ra['spec']['api'] if s_['name'] == 'comps'][0]['filter']
    obj = {'metadata': {'name': 'orders', 'namespace': 'team-a', 'labels': {'env': 'prod', 'krateo.io/composition-id': 'abc', 'app.kubernetes.io/name': 'web'}}, 'kind': 'K', 'apiVersion': 'g/v1', 'status': {}}
    check("the comps read keeps a composition's own labels and drops the platform's krateo.io ones (every composition has them, they would match everything)",
          jq(comps_filter, {'comps': {'items': [obj]}})[0][0]['labels'], ['env=prod', 'app.kubernetes.io/name=web'])
    check('CONTROL: the labels are not in the row delivered to the page', 'labels' in jq(flt, dict(only, q='env=pr'))[0]['items'][0], False)
    check('the no-results sentence says what is searched', (nr['spec']['widgetData']['subTitleKey'], 'namespaces' in nr['spec']['widgetData']['subTitle'], 'labels' in nr['spec']['widgetData']['subTitle']), ('app.search.no-results.subtitle-fields', True, True))
    check('the type pill is neutral: its colour is its own, not the row state colour of the dot', tmpl.get('secondaryTextColor'), {'default': 'gray'})

    print(f"{'FAILED' if FAILS else 'ok'}: the search page's states and links ({len(FAILS)} failure(s))")
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
