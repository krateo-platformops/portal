#!/usr/bin/env python3
"""dashboard-page names its static on-screen text by catalog key, and keeps the English literal beside it.

WHAT IT GUARDS (X2 step 3, portal issue #524). A widget field `foo` may carry a sibling `fooKey` naming a
catalog key (frontend #317, Shape A); the frontend shows the person's language for it and falls back to the
literal `foo`. dashboard-page converts its static text this way. The conversion is silent when it is lost: a
widget that drops its `fooKey` still renders, in English, for everyone. So the keyed fields are pinned.

THE RULES, over the rendered chart:
  1. Every `<field>Key` in a widget's widgetData names a key `app.dashboard.<component>.<purpose>` (lowercase,
     kebab inside a segment, the frontend's own scheme), and the literal `<field>` is still beside it.
  2. The set of (widget, path, key) triples equals scripts/fixtures/dashboard-keys.json exactly, both ways: a
     converted field cannot regress to literal-only, and a new keyed field is a reviewed change to the fixture.
     (`--write` regenerates the fixture from the render.)
  3. The literal beside a key is not computed: a widgetDataTemplate that sets the same field would be
     OVERRIDDEN by the key's text (the key replaces the field after the server resolved it), so a keyed field
     is never a forPath of its widget.

NOT CHECKED HERE: that each key has an entry in the frontend catalog (ui/src/i18n/en.json, it.json). It is another
repository; a key with no entry shows its literal, which is the designed rollout state.

Usage: lint-dashboard-keys.py [--write]. Exit code = findings. Runs its own controls first.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--write',))
import importlib.util
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('dangling', os.path.join(HERE, 'lint-dangling-refs.py'))
dangling = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dangling)

CHART = os.path.join(HERE, '..', 'helm', 'dashboard-page')
FIXTURE = os.path.join(HERE, 'fixtures', 'dashboard-keys.json')
KEY_RE = re.compile(r'^app\.dashboard\.[a-z0-9]+(-[a-z0-9]+)*\.[a-z0-9]+(-[a-z0-9]+)*$')


def keyed(docs):
    """{ 'Kind/name': { 'path': key } } for every widget; plus the findings of rules 1 and 3."""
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
                        if not KEY_RE.match(v):
                            problems.append(f'{who} {path}{k}: {v!r} is not app.dashboard.<component>.<purpose>')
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
    ok = {'Button/b': {'label': 'app.dashboard.x.y'}}
    doc = lambda wd, tpl=None: [{'apiVersion': 'widgets.templates.krateo.io/v1beta1', 'kind': 'Button', 'metadata': {'name': 'b'},
                                'spec': {'widgetData': wd, **({'widgetDataTemplate': tpl} if tpl else {})}}]
    good = keyed(doc({'label': 'L', 'labelKey': 'app.dashboard.x.y'}))
    assert good == (ok, []), good
    assert compare(*keyed(doc({'label': 'L'}))[:1], ok), 'a dropped key must be reported'
    assert compare(keyed(doc({'label': 'L', 'labelKey': 'app.dashboard.x.z'}))[0], ok), 'a changed key must be reported'
    assert keyed(doc({'label': 'L', 'labelKey': 'Customize'}))[1] == [], 'a non-catalog value is not a key'
    assert keyed(doc({'label': 'L', 'labelKey': 'app.page.x.y'}))[1], 'a key outside app.dashboard must be reported'
    assert keyed(doc({'label': 'L', 'labelKey': 'app.dashboard.x.y'}, [{'forPath': 'label', 'expression': '${ "x" }'}]))[1], 'a computed field must be reported'
    assert keyed(doc({'valueKey': 'n', 'value': 'x'}))[0] == {}, 'a data path named *Key is not a message key'


def main():
    controls()
    docs = dangling.render(CHART)
    if docs is None:
        print('lint-dashboard-keys: helm failed to render dashboard-page', file=sys.stderr)
        return 1
    found, problems = keyed(docs)
    if '--write' in sys.argv:
        with open(FIXTURE, 'w', encoding='utf-8') as f:
            json.dump(found, f, indent=2, sort_keys=True)
            f.write('\n')
        print(f'wrote {FIXTURE}: {sum(len(v) for v in found.values())} keyed fields in {len(found)} widgets')
        return 0
    with open(FIXTURE, encoding='utf-8') as f:
        expected = json.load(f)
    if not found:
        problems.append('the render has no keyed field at all: the walk matched nothing')
    problems += compare(found, expected)
    for p in problems:
        print('FAIL', p)
    print(f'lint-dashboard-keys: {sum(len(v) for v in found.values())} keyed fields in {len(found)} widgets, {len(problems)} finding(s)')
    return min(len(problems), 125)


if __name__ == '__main__':
    sys.exit(main())
