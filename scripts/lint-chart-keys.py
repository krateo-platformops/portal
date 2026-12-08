#!/usr/bin/env python3
"""A portal chart names its static on-screen text by `<field>Key` beside the English literal; the keyed fields are pinned.

WHAT IT GUARDS (X2 step 3, portal issue #524). A widget field `foo` may carry a sibling `fooKey` naming a
catalog key (frontend #317, Shape A); the frontend shows the person's language for it and falls back to the
literal `foo`. The conversion is silent when it is lost: a widget that drops its `fooKey` still renders, in
English, for everyone. So each converted chart's keyed fields are pinned in a fixture.

ONE FIXTURE PER CHART: scripts/fixtures/chart-keys/<chart>.json, for the chart helm/<chart>:
    { "keyPrefix": "app.<area>.", "fields": { "Kind/name": { "path.to.field": "app.<area>.<component>.<purpose>" } } }
A chart is added to this lint by adding its fixture and nothing else (`--write <chart>` generates it from the render;
review it). lint.yaml runs the lint once for every fixture.

THE RULES, over the rendered chart:
  1. Every `<field>Key` in a widget's widgetData names a key that starts with the fixture's keyPrefix and follows the
     frontend's scheme `app.<area>.<component>.<purpose>` (lowercase, kebab inside a segment), and the literal
     `<field>` is still beside it.
  2. The set of (widget, path, key) triples equals the fixture exactly, both ways: a converted field cannot regress to
     literal-only, and a new keyed field is a reviewed change to the fixture.
  3. A keyed field is never a forPath of its widget: the key replaces the field after the server resolved it, so it
     would REPLACE the computed text.

NOT CHECKED HERE: that each key has an entry in the frontend catalog (ui/src/i18n/en.json, it.json). It is another
repository; a key with no entry shows its literal, which is the designed rollout state.

Usage: lint-chart-keys.py [--write] [chart ...]  (no chart: every fixture). Exit code = findings. Runs its own controls first.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--write',), positionals=100)
import importlib.util
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('dangling', os.path.join(HERE, 'lint-dangling-refs.py'))
dangling = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dangling)

FIXTURES = os.path.join(HERE, 'fixtures', 'chart-keys')


def keyed(docs, prefix):
    """({ 'Kind/name': { 'path': key } }, findings of rules 1 and 3) for every widget."""
    scheme = re.compile('^' + re.escape(prefix) + r'[a-z0-9]+(-[a-z0-9]+)*\.[a-z0-9]+(-[a-z0-9]+)*$')
    found, problems = {}, []
    for d in docs:
        if 'widgets.templates' not in d.get('apiVersion', ''):
            continue
        who = f"{d['kind']}/{d['metadata']['name']}"
        spec = d.get('spec') or {}
        overridden = {t.get('forPath') for t in spec.get('widgetDataTemplate') or [] if isinstance(t, dict)}

        def walk(node, path):
            if isinstance(node, dict):
                for k, v in node.items():
                    if k.endswith('Key') and len(k) > 3 and isinstance(v, str) and k[:-3] in node and v.startswith('app.'):
                        field = path + k[:-3]
                        found.setdefault(who, {})[field] = v
                        if not scheme.match(v):
                            problems.append(f'{who} {path}{k}: {v!r} is not {prefix}<component>.<purpose>')
                        if not isinstance(node[k[:-3]], str):
                            problems.append(f'{who} {field}: the literal beside {k} is not a string')
                        if field in overridden:
                            problems.append(f'{who} {field}: computed by a widgetDataTemplate forPath, so the key would replace the computed text')
                    else:
                        walk(v, f'{path}{k}.')
            elif isinstance(node, list):
                for i, v in enumerate(node):
                    walk(v, f'{path[:-1]}[{i}].')

        walk(spec.get('widgetData') or {}, '')
    return found, problems


def compare(found, expected):
    out = []
    for who in sorted(set(found) | set(expected)):
        a, b = found.get(who, {}), expected.get(who, {})
        for path in sorted(set(a) | set(b)):
            if a.get(path) != b.get(path):
                out.append(f'{who} {path}: renders {a.get(path)!r}, the fixture pins {b.get(path)!r}')
    return out


def controls():
    """The check must see each failure it exists for."""
    P = 'app.x.'
    ok = {'Button/b': {'label': 'app.x.y.z'}}
    doc = lambda wd, tpl=None: [{'apiVersion': 'widgets.templates.krateo.io/v1beta1', 'kind': 'Button', 'metadata': {'name': 'b'},
                                'spec': {'widgetData': wd, **({'widgetDataTemplate': tpl} if tpl else {})}}]
    good = keyed(doc({'label': 'L', 'labelKey': 'app.x.y.z'}), P)
    assert good == (ok, []), good
    assert compare(keyed(doc({'label': 'L'}), P)[0], ok), 'a dropped key must be reported'
    assert compare(keyed(doc({'label': 'L', 'labelKey': 'app.x.y.w'}), P)[0], ok), 'a changed key must be reported'
    assert keyed(doc({'label': 'L', 'labelKey': 'Customize'}), P)[1] == [], 'a non-catalog value is not a key'
    assert keyed(doc({'label': 'L', 'labelKey': 'app.page.y.z'}), P)[1], 'a key outside the prefix must be reported'
    assert keyed(doc({'label': 'L', 'labelKey': 'app.x.y.z'}, [{'forPath': 'label', 'expression': '${ "x" }'}]), P)[1], 'a computed field must be reported'
    assert keyed(doc({'valueKey': 'n', 'value': 'x'}), P)[0] == {}, 'a data path named *Key is not a message key'


def lint(chart, write):
    """Findings for one chart (printed with the chart's name)."""
    fixture = os.path.join(FIXTURES, f'{chart}.json')
    chart_dir = os.path.join(HERE, '..', 'helm', chart)
    if not os.path.isdir(chart_dir):
        print(f'FAIL {chart}: no chart helm/{chart} for the fixture {fixture}')
        return 1
    docs = dangling.render(chart_dir)
    if docs is None:
        print(f'FAIL {chart}: helm failed to render it', file=sys.stderr)
        return 1
    if write:
        prefix = 'app.' + chart.split('-')[0] + '.'
        if os.path.exists(fixture):
            prefix = json.load(open(fixture, encoding='utf-8'))['keyPrefix']
        found, _ = keyed(docs, prefix)
        os.makedirs(FIXTURES, exist_ok=True)
        with open(fixture, 'w', encoding='utf-8') as f:
            json.dump({'keyPrefix': prefix, 'fields': found}, f, indent=2, sort_keys=True)
            f.write('\n')
        print(f'{chart}: wrote {fixture}: {sum(len(v) for v in found.values())} keyed fields in {len(found)} widgets (prefix {prefix})')
        return 0
    with open(fixture, encoding='utf-8') as f:
        pinned = json.load(f)
    found, problems = keyed(docs, pinned['keyPrefix'])
    if not found:
        problems.append('the render has no keyed field at all: the walk matched nothing')
    problems += compare(found, pinned['fields'])
    for p in problems:
        print(f'FAIL {chart}: {p}')
    print(f'lint-chart-keys {chart}: {sum(len(v) for v in found.values())} keyed fields in {len(found)} widgets, {len(problems)} finding(s)')
    return len(problems)


def main():
    controls()
    write = '--write' in sys.argv
    charts = [a for a in sys.argv[1:] if not a.startswith('-')]
    if not charts:
        charts = sorted(f[:-5] for f in os.listdir(FIXTURES) if f.endswith('.json'))
        if write or not charts:
            print('lint-chart-keys: name the chart to --write, and there must be at least one fixture', file=sys.stderr)
            return 2 if write else 1
    return min(sum(lint(c, write) for c in charts), 125)


if __name__ == '__main__':
    sys.exit(main())
