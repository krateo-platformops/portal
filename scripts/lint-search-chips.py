#!/usr/bin/env python3
"""lint-search-chips — every page search shows what it is searching for, the same way (2026-12-04).

A page with a search (an Input writing ?q=) draws the active search as one removable chip under its
toolbar: "Search: <q> ×". /blueprints searched and showed nothing, while /compositions drew the chip;
the reader could not tell a narrowed grid from a full one.

For every chart with an Input whose queryParam is q, the rendered chart must mount (be referenced from a
widget's resourcesRefs) a Listy that draws that chip, either:
  - from the request extras (no apiRef): its dataSource expression is evaluated here with jq —
    no search: no chip; a search: one removable "Search: <q>" chip whose link keeps every other param
    and drops q; or
  - from its RESTAction's chips (apiRef): that RESTAction, in any chart, builds a "Search: " chip; or
  - a Button (no apiRef; for a page whose readers' Role allows flexes and buttons but no listies): its label is
    "Search: <q>", its navigate path keeps every other param and drops q, and the widget that mounts it lists it
    only while there is a search.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import glob
import json
import os
import subprocess
import sys
import _chart_values
import tempfile
import urllib.parse

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')


def render(chart_dir):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', chart_dir, copy], check=True)
        chart = os.path.join(copy, 'Chart.yaml')
        with open(chart, encoding='utf-8') as handle:
            text = handle.read().replace('CHART_VERSION', '0.0.0')
        with open(chart, 'w', encoding='utf-8') as handle:
            handle.write(text)
        out = subprocess.run(['helm', 'template', 't', copy] + _chart_values.ci_values_args(copy), capture_output=True, text=True)
    if out.returncode != 0:
        # A chart that does not render has not been checked: say so, do not skip it.
        raise SystemExit(f'helm template {chart_dir} failed:\n{out.stderr.strip()[-600:]}')
    return [d for d in yaml.safe_load_all(out.stdout) if isinstance(d, dict)]


def jq(program, data):
    out = subprocess.run(_jqprog.argv(JQ, program), input=json.dumps(data), capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def main():
    charts = {os.path.basename(os.path.dirname(c)): render(os.path.dirname(c)) for c in sorted(glob.glob(os.path.join(ROOT, 'helm', '*', 'Chart.yaml')))}
    ra_chips = {d['metadata']['name'] for docs in charts.values() if docs for d in docs
                if d.get('kind') == 'RESTAction' and '\\"Search: \\"' in json.dumps(d.get('spec', {}))}
    bad = []
    searched = 0
    for chart, docs in charts.items():
        if not docs:
            continue
        inputs = [d for d in docs if d.get('kind') == 'Input' and ((d.get('spec') or {}).get('widgetData') or {}).get('queryParam') == 'q']
        if not inputs:
            continue
        searched += 1
        mounted = {i.get('name') for d in docs for i in (((d.get('spec') or {}).get('resourcesRefs') or {}).get('items') or [])}
        listies = [d for d in docs if d.get('kind') == 'Listy' and d['metadata']['name'] in mounted]
        ok = False
        for listy in listies:
            spec = listy['spec']
            expr = next((t['expression'] for t in spec.get('widgetDataTemplate') or [] if t.get('forPath') == 'dataSource'), '')
            if 'apiRef' in spec:
                if spec['apiRef'].get('name') in ra_chips and 'chips' in expr:
                    ok = True
                continue
            if '"Search: "' not in expr:
                continue
            program = expr.strip()[2:-1]
            keys = spec.get('keyExtras') or []
            other = next((k for k in keys if k not in ('q', 'spotlight')), None)
            name = listy['metadata']['name']
            if jq(program, {}) != []:
                bad.append(f'{chart}/{name}: draws a chip without a search')
                continue
            extras = {'q': '  web app  '}
            if other:
                extras[other] = 'x y'
            got = jq(program, extras)
            if len(got) != 1 or got[0].get('label') != 'Search: web app' or got[0].get('removable') is not True:
                bad.append(f'{chart}/{name}: the chip is not one removable "Search: web app": {got}')
                continue
            query = urllib.parse.parse_qs(urllib.parse.urlparse(got[0].get('href', '')).query)
            if 'q' in query or (other and query.get(other) != ['x y']):
                bad.append(f'{chart}/{name}: removing the search must drop q and keep {other}: {got[0].get("href")}')
                continue
            ok = True
        for button in [d for d in docs if d.get('kind') == 'Button' and d['metadata']['name'] in mounted and 'apiRef' not in (d.get('spec') or {})]:
            spec = button['spec']
            exprs = {t.get('forPath'): t.get('expression', '') for t in spec.get('widgetDataTemplate') or []}
            literal = (spec.get('widgetData') or {}).get('label', '')
            if '"Search: "' not in exprs.get('label', '') and not literal.startswith('Search: {q}'):
                continue
            name = button['metadata']['name']
            keys = spec.get('keyExtras') or []
            other = next((k for k in keys if k not in ('q', 'spotlight')), None)
            extras = {'q': '  web app  '}
            if other:
                extras[other] = 'x y'
            if 'label' in exprs:
                label = jq(exprs['label'].strip()[2:-1], extras)
            else:  # the words are a literal with {q}, and the computed labelParams carry the search
                label = literal.replace('{q}', str(jq(exprs.get('labelParams', '{}').strip()[2:-1], extras).get('q', '')))
            path = jq(exprs.get('actions.navigate[0].path', '').strip()[2:-1] or '""', extras)
            query = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)
            if label != 'Search: web app' or 'q' in query or (other and query.get(other) != ['x y']):
                bad.append(f'{chart}/{name}: the chip button must read "Search: web app" and its action drop q and keep {other}: {label!r} {path!r}')
                continue
            mounters = [d for d in docs if name in {i.get('name') for i in (((d.get('spec') or {}).get('resourcesRefs') or {}).get('items') or [])}]
            shown = []
            for m in mounters:
                items = next((t['expression'] for t in (m['spec'].get('widgetDataTemplate') or []) if t.get('forPath') == 'items'), '')
                if not items:
                    shown.append(True)  # a static list draws it without a search
                    continue
                prog = items.strip()[2:-1]
                ids = lambda data: [i.get('resourceRefId') for i in jq(prog, data)]
                shown.append(name in ids({}) or name not in ids({'q': 'web app'}))
            if mounters and not any(shown):
                ok = True
            else:
                bad.append(f'{chart}/{name}: the chip button must be drawn only while there is a search')
                continue
        if not ok:
            bad.append(f'{chart}: has a search ({inputs[0]["metadata"]["name"]}) but mounts no "Search: <q>" chip')
    for b in bad:
        print('FAIL', b)
    print(f'search chips: {searched} charts with a search, {len(bad)} failure(s)')
    return 1 if bad or searched == 0 else 0


if __name__ == '__main__':
    sys.exit(main())
