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
          ('Blueprint · not installed · Ask your platform team to install it', 'app.search.hit.blueprint-ask-install'))
    check('a cluster or incident says it is not available to the caller, with its kind and place for the catalog',
          [(dev[t]['subtitle'], dev[t]['subtitleKey'], dev[t]['subtitleParams']) for t in ('pay-edge', 'payments-api latency above SLO')],
          [('Cluster · krateo-clusters · Not available to you', 'app.search.hit.no-access', {'kind': 'cluster', 'place': 'krateo-clusters'}),
           ('Incident · krateo-system · Not available to you', 'app.search.hit.no-access', {'kind': 'incident', 'place': 'krateo-system'})])
    sick = dict(comp, name='payments-bad', conditions=[{'type': 'Ready', 'status': 'False', 'reason': 'Unavailable'}])
    sh = hits(dict(base, comps=[comp, sick], **tenant))
    check('a composition that is not ready names its state by catalog key, not as an English parameter value',
          [(sh[t]['subtitleKey'], sh[t]['subtitleParams']) for t in ('payments-db', 'payments-bad')],
          [('app.search.hit.composition', {'place': 'shop'}), ('app.search.hit.composition-failed', {'place': 'shop'})])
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
        return [i['resourceRefId'] for i in jq(items, {'termEmpty': termEmpty, 'items': [{}] * n})[0]]
    check('no term: the header and the ask for a term', drawn(True, 0), ['search-page-header', 'search-empty'])
    check('a term and no hit: the header, the no-results Result and its two buttons', drawn(False, 0),
          ['search-page-header', 'search-no-results', 'search-no-results-actions'])
    check('a term and hits: the header and the results', drawn(False, 3), ['search-page-header', 'search-results'])
    refs = {r['id'] for r in page['spec']['resourcesRefs']['items']}
    check('every ref the page can draw is declared, and so is the one the palette follows',
          {'search-page-header', 'search-empty', 'search-no-results', 'search-no-results-actions', 'search-results'} <= refs, True)
    check('the page declares the kinds it draws', {'results', 'flexes', 'listies', 'pageheaders'} <= set(page['spec']['widgetData']['allowedResources']), True)
    check('the page and its widgets carry the term for the cache', all(
        'q' in (d['spec'].get('keyExtras') or []) for d in docs
        if d.get('kind') in ('Flex', 'Result', 'Button', 'PageHeader', 'Listy') and d['metadata']['name'].startswith('search')), True)

    hdr = get(docs, 'PageHeader', 'search-page-header')
    check('the header counts nothing for no term and the hits for a term',
          (jq(expr(hdr, 'counter'), {'termEmpty': True, 'items': []}), jq(expr(hdr, 'counter'), {'termEmpty': False, 'items': [1, 2, 3]})), ([], [3]))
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

    print(f"{'FAILED' if FAILS else 'ok'}: the search page's states and links ({len(FAILS)} failure(s))")
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
