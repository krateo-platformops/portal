#!/usr/bin/env python3
"""lint-render-depth: how many rounds a page asks in before it is fully drawn, and a budget that does not let it grow.

WHY. The browser learns which widgets a page draws one answer at a time: a container's answer names its children, and the
frontend starts the children's reads the moment that answer arrives (hooks/prefetchChildren.ts). Every level of nesting is one
more round that waits for the one before it, so a page's load time is (rounds) x (the slowest read of each round), and a
wrapper that only decides whether a card exists costs a whole round. A widget's own apiRef costs no round: snowplow
resolves it inside the widget's own call.

WHAT IT MEASURES, from the rendered chart and nothing else: for every page root (a widget carrying krateo.io/nav-path) the
longest chain of widgets that can be asked for one after the other. A widget's children are the ids in its resourcesRefs (the
ones an `items` expression can emit and the static ones), followed only through the kinds that draw children on first render
(components/RefChild/renderedChildren.ts: Card, Col, Flex, Row, Collapse, Layout, Table, Tabs, Timeline); a Button's drawer
or a Listy's rows are not rounds of the page. The count is an upper bound on a given reader's rounds (an expression drops
children for some readers), and it is the same number on every run.

THE BUDGET is scripts/render-depth-budget.json, one number per page root ("<chart>/<widget>": rounds). The lint fails when a
page's depth is above its number, and prints the longest chain so the level that was added is visible. It does not fail when
the depth is below: lower the number in the same change, so the gain stays. A page root with no entry fails (give it one).

A widget that is not a page root may have an entry too ("<chart>/<widget>", counting that widget as round 1): a page whose branches differ by reader
(the dashboard's operator, returning and first-visit pages are branches of one root) keeps each branch's own number, so a branch that grows is
caught even while a longer one hides it in the root's number. The entry names the widget the branch starts at.

    python3 scripts/lint-render-depth.py [chart ...]       all charts, or the ones named
    python3 scripts/lint-render-depth.py --write           record the current depths as the budget (never raises one silently:
                                                           a number that would go UP needs --allow-growth)
    python3 scripts/lint-render-depth.py --chains          print every page's longest chain

CHART_DIR_ROOT overrides the directory holding the charts and RENDER_DEPTH_BUDGET the budget file (scripts/test-render-depth.py runs the lint over a chart of its own).
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--write', '--allow-growth', '--chains'), positionals=99)
import json
import os
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
CHARTS = os.environ.get('CHART_DIR_ROOT', os.path.join(REPO, 'helm'))
BUDGET = os.environ.get('RENDER_DEPTH_BUDGET', os.path.join(HERE, 'render-depth-budget.json'))

# The kinds that draw children of theirs on first render, by components/RefChild/renderedChildren.ts.
CONTAINERS = frozenset({'Card', 'Col', 'Flex', 'Row', 'Collapse', 'Layout', 'Table', 'Tabs', 'Timeline'})
WIDGETS = 'widgets.templates.krateo.io'


def render(chart_dir):
    with tempfile.TemporaryDirectory(prefix='render-depth-') as tmp:
        copy = os.path.join(tmp, 'chart')
        shutil.copytree(chart_dir, copy)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read().replace('CHART_VERSION', '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        out = subprocess.run(['helm', 'template', 'render-depth', copy, '--namespace', 'krateo-system'],
                             capture_output=True, text=True, check=False)
        if out.returncode != 0:
            sys.exit(f'FATAL: helm template {chart_dir} failed: {out.stderr.strip()}')
        return [d for d in yaml.safe_load_all(out.stdout) if isinstance(d, dict)]


def index(docs):
    widgets = {}
    for d in docs:
        if str(d.get('apiVersion', '')).startswith(WIDGETS) and isinstance(d.get('spec'), dict):
            widgets[(d['metadata'].get('namespace', ''), d['metadata']['name'])] = d
    return widgets


def children(doc, widgets):
    """The widgets a container's answer can name: its resourcesRefs that are widgets of this chart."""
    if doc['kind'] not in CONTAINERS:
        return []
    out = []
    for ref in (doc['spec'].get('resourcesRefs') or {}).get('items') or []:
        if not str(ref.get('apiVersion', '')).startswith(WIDGETS):
            continue
        key = (ref.get('namespace', ''), ref.get('name', ''))
        if key in widgets and key not in out:
            out.append(key)
    return out


def longest(root, widgets):
    """The longest chain (a list of widget names) from root, and a guard against a cycle."""
    memo = {}

    def walk(key, path):
        if key in path:
            return [key]
        if key in memo:
            return memo[key]
        best = []
        for child in children(widgets[key], widgets):
            chain = walk(child, path | {key})
            if len(chain) > len(best):
                best = chain
        memo[key] = [key] + best
        return memo[key]
    return walk(root, frozenset())


def roots(widgets):
    return sorted(k for k, d in widgets.items() if 'krateo.io/nav-path' in (d['metadata'].get('annotations') or {}))


def measure(charts, budget):
    """{ 'chart/widget': (depth, [names]) } over the named charts: every page root, and every other widget the budget names."""
    found = {}
    for chart in charts:
        widgets = index(render(os.path.join(CHARTS, chart)))
        names = {k[1]: k for k in widgets}
        wanted = {k for k in roots(widgets)} | {names[n.split('/', 1)[1]] for n in budget if n.startswith(chart + '/') and n.split('/', 1)[1] in names}
        for key in sorted(wanted):
            chain = longest(key, widgets)
            found[f'{chart}/{key[1]}'] = (len(chain), [k[1] for k in chain])
    return found


def page_charts():
    """The charts that have a page root: a template that carries krateo.io/nav-path (the others, a blueprint's chart, need values of their own to render)."""
    out = []
    for name in sorted(os.listdir(CHARTS)):
        templates = os.path.join(CHARTS, name, 'templates')
        if os.path.isdir(templates) and any('krateo.io/nav-path' in open(os.path.join(templates, f), encoding='utf-8').read() for f in os.listdir(templates) if f.endswith(('.yaml', '.tpl'))):
            out.append(name)
    return out


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    charts = args or page_charts()
    budget = {}
    if os.path.exists(BUDGET):
        with open(BUDGET, encoding='utf-8') as fh:
            budget = json.load(fh)
    found = measure(charts, budget)
    if '--write' in sys.argv:
        out = dict(budget)
        for name, (depth, _) in found.items():
            if name in out and depth > out[name] and '--allow-growth' not in sys.argv:
                sys.exit(f'{name}: depth {depth} is above its budget {out[name]}; --allow-growth records it')
            out[name] = depth
        with open(BUDGET, 'w', encoding='utf-8') as fh:
            json.dump(dict(sorted(out.items())), fh, indent=2)
            fh.write('\n')
        print(f'wrote {len(found)} page root(s) to {os.path.relpath(BUDGET, REPO)}')
        return 0
    bad = 0
    for name, (depth, chain) in sorted(found.items()):
        if '--chains' in sys.argv:
            print(f'{name}: {depth}  ' + ' > '.join(chain))
        if name not in budget:
            bad += 1
            print(f'FAIL {name}: depth {depth} and no budget; run with --write')
        elif depth > budget[name]:
            bad += 1
            print(f'FAIL {name}: depth {depth} is above its budget {budget[name]}: ' + ' > '.join(chain))
        elif depth < budget[name]:
            print(f'note {name}: depth {depth} is below its budget {budget[name]}; lower the number in scripts/render-depth-budget.json')
    gone = [n for n in budget if n.split('/')[0] in charts and n not in found]  # a widget the budget names that is not rendered any more
    for n in gone:
        bad += 1
        print(f'FAIL {n}: in the budget, but no such widget any more; remove it')
    print(f'{"FAILED" if bad else "ok"}: {len(found)} measured widget(s) in {len(charts)} chart(s), {bad} finding(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
