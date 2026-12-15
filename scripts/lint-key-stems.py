#!/usr/bin/env python3
"""A `<field>Key` message key sits only beside a field the frontend can translate.

WHY THIS EXISTS. The frontend resolves a `<x>Key` sibling only where `<x>` is on its translatable-field list (the `x-krateo-translatable`
marks, generated into ui/src/i18n/translatableFields.generated.ts and read by resolveKeys.ts). A key beside `caption`, `who`,
`phaseLabel` or `cta` is silently ignored: the page shows English in Italian, and nothing here failed. Several lanes lost hours to it.

THE RULE, over EVERY chart (not only those with a lint-chart-keys fixture), rendered with defaults:
  1. a static widgetData `<x>Key` whose value is an "app.…" key, at any depth and inside a Form's `stringSchema`;
  2. a widgetDataTemplate forPath that ends in `<x>Key`;
  3. a `<x>Key: "app.…"` a computed item emits inside a jq expression (a widgetDataTemplate or a RESTAction filter);
each has `<x>` in the translatable list. A `valueKey`, `bodyKey`, `parentKey` and the like hold no "app." key and are left alone.
The list is vendored in scripts/_translatable_fields.py (COPIED FROM the frontend); `--catalog DIR` checks it against
DIR/translatableFields.generated.ts so it cannot drift.

Usage: lint-key-stems.py [--catalog DIR]. Exit code = findings (capped at 125). Runs a control first: `captionKey` is refused in all three
places, a translatable `titleKey` is not, and a non-key `valueKey` is not.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--catalog',))
import importlib.util
import json
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _translatable_fields import TRANSLATABLE_FIELD_NAMES  # noqa: E402

spec = importlib.util.spec_from_file_location('dangling', os.path.join(HERE, 'lint-dangling-refs.py'))
dangling = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dangling)

TRANSLATABLE = frozenset(TRANSLATABLE_FIELD_NAMES)
# `<x>Key: <value without , or }>` where the value holds an "app.…" literal: a computed item naming its own message key.
# `def fooKey: ...` is a jq function definition, not an object key.
EMITTED = re.compile(r'(?<!def )"?\b([A-Za-z][A-Za-z0-9]*)Key"?\s*:\s*[^,}]*?"app\.')


def findings_in(docs, label):
    out = []

    def bad(who, where, stem):
        if stem not in TRANSLATABLE:
            out.append(f'{label}: {who} {where}: `{stem}Key` sits beside `{stem}`, which the frontend does not translate (the key is ignored)')

    def walk(node, who, path):
        if isinstance(node, dict):
            for k, v in node.items():
                if k == 'stringSchema' and isinstance(v, str):
                    try:
                        walk(json.loads(v), who, f'{path}{k}.')
                    except ValueError:
                        pass
                elif k.endswith('Key') and len(k) > 3 and isinstance(v, str) and v.startswith('app.'):
                    bad(who, f'{path}{k}', k[:-3])
                else:
                    walk(v, who, f'{path}{k}.')
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, who, f'{path[:-1]}[{i}].')

    for d in docs:
        who = f"{d.get('kind')}/{(d.get('metadata') or {}).get('name')}"
        spec_ = d.get('spec') or {}
        if 'widgets.templates' in d.get('apiVersion', ''):
            walk(spec_.get('widgetData') or {}, who, '')
            for t in spec_.get('widgetDataTemplate') or []:
                if not isinstance(t, dict):
                    continue
                target = str(t.get('forPath') or '')
                last = re.split(r'[.\\]]', target.rstrip(']'))[-1] if target else ''
                if last.endswith('Key') and len(last) > 3:
                    bad(who, f'forPath {target}', last[:-3])
                for m in EMITTED.finditer(str(t.get('expression') or '')):
                    bad(who, f'expression of {target}', m.group(1))
        elif d.get('kind') == 'RESTAction':
            texts = [('filter', spec_.get('filter'))] + [(f"api[{s.get('name', i)}].filter", s.get('filter')) for i, s in enumerate(spec_.get('api') or []) if isinstance(s, dict)]
            for where, text in texts:
                for m in EMITTED.finditer(str(text or '')):
                    bad(who, where, m.group(1))
    return out


def control():
    problems = []
    w = lambda wd=None, tpl=None: [{'apiVersion': 'widgets.templates.krateo.io/v1beta1', 'kind': 'Listy', 'metadata': {'name': 'x'},
                                     'spec': {'widgetData': wd or {}, 'widgetDataTemplate': tpl or []}}]
    ra = lambda f: [{'apiVersion': 'templates.krateo.io/v1', 'kind': 'RESTAction', 'metadata': {'name': 'r'}, 'spec': {'filter': f}}]
    for name, docs in (('a static captionKey', w({'caption': 'a', 'captionKey': 'app.x.y.z'})),
                       ('a forPath captionKey', w(tpl=[{'forPath': 'captionKey', 'expression': '${ "app.x.y.z" }'}])),
                       ('a captionKey in a template expression', w(tpl=[{'forPath': 'dataSource', 'expression': '${ [{caption: "a", captionKey: "app.x.y.z"}] }'}])),
                       ('a captionKey in a RESTAction filter', ra('{ rows: [ { caption: "a", captionKey: (if .a then "app.x.y.z" else "app.x.y.w" end) } ] }')),
                       ('a captionKey in a Form stringSchema', w({'stringSchema': json.dumps({'properties': {'a': {'caption': 'c', 'captionKey': 'app.x.y.z'}}})}))):
        if not findings_in(docs, 'control'):
            problems.append(f'control: {name} was NOT refused')
    ok = (('a translatable titleKey', w({'title': 'a', 'titleKey': 'app.x.y.z'})),
          ('a valueKey holding no message key', w({'columns': [{'valueKey': 'name'}]})),
          ('a translatable key in a filter', ra('{ rows: [ { title: "a", titleKey: "app.x.y.z", detail: "d", detailKey: "app.x.y.w" } ] }')))
    for name, docs in ok:
        if findings_in(docs, 'control'):
            problems.append(f'control: {name} was refused: {findings_in(docs, "control")}')
    return problems


def sync_findings(dir_):
    p = os.path.join(dir_, 'translatableFields.generated.ts')
    if not os.path.exists(p):
        return [f'sync: {p} not found, so the vendored list was not compared']
    src = open(p, encoding='utf-8').read().split('TRANSLATABLE_FIELD_NAMES', 1)[1]
    theirs = set(re.findall(r"'([A-Za-z0-9]+)'", src.split('];')[0]))
    if theirs != TRANSLATABLE:
        return [f"sync: scripts/_translatable_fields.py differs from the frontend's list: only here {sorted(TRANSLATABLE - theirs)}, only there {sorted(theirs - TRANSLATABLE)}"]
    return []


def main():
    problems = control()
    if problems:
        for p in problems:
            print(f'[FAIL] {p}')
        return len(problems)
    print('[PASS] control: a key beside a non-translatable field is refused as a static field, a forPath, in a template expression, in a RESTAction filter and in a Form stringSchema; translatable keys and a valueKey pass')
    found = []
    if '--catalog' in sys.argv:
        found += sync_findings(sys.argv[sys.argv.index('--catalog') + 1])
    if not dangling.CHARTS:
        print('lint-key-stems: FAILED: discovered ZERO charts.')
        return 1
    n = 0
    for chart in dangling.CHARTS:
        text = dangling.render_text(chart, ())
        if text is None:
            print(f'lint-key-stems: FAILED: {os.path.basename(chart)} did not render')
            return 1
        n += 1
        found += findings_in([d for d in yaml.safe_load_all(text) if isinstance(d, dict)], os.path.basename(chart))
    found = sorted(set(found))
    for f in found:
        print(f'[FAIL] {f}')
    print(f'lint-key-stems: {n} chart(s), {len(found)} finding(s)')
    return min(len(found), 125)


if __name__ == '__main__':
    sys.exit(main())
