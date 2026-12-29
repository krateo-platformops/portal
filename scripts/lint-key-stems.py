#!/usr/bin/env python3
"""A `<field>Key` message key sits only beside a field the frontend can translate.

WHY THIS EXISTS. The frontend resolves a `<x>Key` sibling only where `<x>` is on its translatable-field list (the `x-krateo-translatable`
marks, generated into ui/src/i18n/translatableFields.generated.ts and read by resolveKeys.ts). A key beside `caption`, `who`,
`phaseLabel` or `cta` is silently ignored: the page shows English in Italian, and nothing here failed. Several lanes lost hours to it.

THE RULE, over EVERY chart (not only those with a lint-chart-keys fixture), rendered with defaults:
  1. a static widgetData `<x>Key` whose value is an "app.…" key, at any depth and inside a Form's `stringSchema`;
  2. a widgetDataTemplate forPath that ends in `<x>Key`;
  3. a `<x>Key: "app.…"` a computed item emits inside a widgetDataTemplate's jq expression;
each has `<x>` in the translatable list. A RESTAction's filter is NOT checked: its objects are internal data (a template turns a
`lineKey` field into the widget's `textKey`), not widget fields, so a `<x>Key` there names nothing the frontend reads. A `valueKey`, `bodyKey`, `parentKey` and the like hold no "app." key and are left alone.
The list is vendored in scripts/_translatable_fields.py (COPIED FROM the frontend); `--catalog DIR` checks it against
DIR/translatableFields.generated.ts: a name only HERE fails (the frontend would ignore a key beside it), a name only THERE is a note (a chart
that puts a key beside it is refused by the rule above until the name is copied, so nothing can go wrong silently).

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
# Fields that are a message key BY THEIR OWN NAME, read by the widget that declares them (Button `drafts.catalogKey`, Form
# `preview.catalogKey`: previewSentence), not by the sibling-key rule. Nothing sits beside a `catalog` to be translated.
OWN_KEY_FIELDS = frozenset({'catalogKey'})
# An entry of a Form action's `confirmation.fields` ({param, field, ...}) names its own messages: `moreKey` ("and N more") and `emptyKey`, read by the
# Form (confirmationFields.ts), not by the sibling-key rule. Only inside such an entry: a `moreKey` anywhere else is judged like any other.
CONFIRMATION_FIELD = re.compile(r'\{\s*"?param"?\s*:[^{}]*\}')
# `<x>Key: <value without , or }>` where the value holds an "app.…" literal: a computed item naming its own message key (in a widgetDataTemplate).
# `def fooKey: ...` is a jq function definition, not an object key.
CONDITIONS_CELL = re.compile(r'kind\s*:\s*"conditions"')
# A shared reason table included in an expression (`def <x>ReasonActions: {...};`, _reason-actions.tpl) is data the expression LOOKS UP, not fields it emits:
# its `action`/`actionKey` pairs are renamed by whoever uses them (the conditions card: `hint`/`hintKey`). One line per table, so the line is left out.
LOOKUP_TABLE = re.compile(r'def [A-Za-z0-9_]*ReasonActions\s*:[^\n]*')
EMITTED = re.compile(r'(?<!def )"?\b([A-Za-z][A-Za-z0-9]*)Key"?\s*:\s*[^,}]*?"app\.')


def findings_in(docs, label):
    out = []

    named = set()  # `<x>Key` fields a widget is TOLD to read: `descriptionKeyField: descKey`, `disabledReasonKeyField: …`

    def collect(node):
        if isinstance(node, dict):
            for k, v in node.items():
                if k.endswith('KeyField') and isinstance(v, str):
                    named.add(v)
                collect(v)
        elif isinstance(node, list):
            for v in node:
                collect(v)

    for d in docs:
        collect(d.get('spec') or {})

    def bad(who, where, stem):
        if f'{stem}Key' in OWN_KEY_FIELDS or f'{stem}Key' in named:
            return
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
                elif k in ('moreKey', 'emptyKey') and 'param' in node and 'field' in node:
                    continue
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
                last = re.split(r'[.\[\]]', target.rstrip(']'))[-1] if target else ''
                if last.endswith('Key') and len(last) > 3:
                    bad(who, f'forPath {target}', last[:-3])
                expression = CONFIRMATION_FIELD.sub('', LOOKUP_TABLE.sub('', str(t.get('expression') or '')))
                for m in EMITTED.finditer(expression):
                    # A Table `kind: "conditions"` cell carries its pills as JSON text whose `typeKey` the Table resolves itself
                    # (tableConditions.ts: PILL_TRANSLATABLE), so `typeKey` beside `type` is read there.
                    if m.group(1) == 'type' and CONDITIONS_CELL.search(expression):
                        continue
                    bad(who, f'expression of {target}', m.group(1))
    return out


def control():
    problems = []
    w = lambda wd=None, tpl=None: [{'apiVersion': 'widgets.templates.krateo.io/v1beta1', 'kind': 'Listy', 'metadata': {'name': 'x'},
                                     'spec': {'widgetData': wd or {}, 'widgetDataTemplate': tpl or []}}]
    ra = lambda f: [{'apiVersion': 'templates.krateo.io/v1', 'kind': 'RESTAction', 'metadata': {'name': 'r'}, 'spec': {'filter': f}}]
    for name, docs in (('a static captionKey', w({'caption': 'a', 'captionKey': 'app.x.y.z'})),
                       ('a forPath captionKey', w(tpl=[{'forPath': 'captionKey', 'expression': '${ "app.x.y.z" }'}])),
                       ('a nested forPath captionKey', w(tpl=[{'forPath': 'actions.rest[0].captionKey', 'expression': '${ "app.x.y.z" }'}])),
                       ('a captionKey in a template expression', w(tpl=[{'forPath': 'dataSource', 'expression': '${ [{caption: "a", captionKey: "app.x.y.z"}] }'}])),
                       ('a moreKey outside a confirmation field', w(tpl=[{'forPath': 'dataSource', 'expression': '${ [{more: "a", moreKey: "app.x.y.z"}] }'}])),
                       ('a captionKey in a Form stringSchema', w({'stringSchema': json.dumps({'properties': {'a': {'caption': 'c', 'captionKey': 'app.x.y.z'}}})}))):
        if not findings_in(docs, 'control'):
            problems.append(f'control: {name} was NOT refused')
    ok = (('a moreKey of a confirmation field', w(tpl=[{'forPath': 'actions.rest[0].confirmation', 'expression': '${ {fields: [{param: "a", field: "a", maxItems: 3, moreKey: "app.x.y.z"}]} }'}])),
          ('a `<x>Key` a `…KeyField` names', w({'descriptionKeyField': 'descKey'}, [{'forPath': 'dataSource', 'expression': '${ [{desc: "a", descKey: "app.x.y.z"}] }'}])),
          ('a typeKey in a conditions cell, which the Table resolves itself', w(tpl=[{'forPath': 'dataSource', 'expression': '${ [{kind: "conditions", stringValue: ([{type: "Paused", typeKey: "app.x.y.z"}] | tojson)}] }'}])),
          ('catalogKey, a message key by its own name', w({'drafts': {'catalogKey': 'app.x.y.z'}})),
          ('a nested forPath titleKey, judged by its last segment, not the whole path', w(tpl=[{'forPath': 'actions.rest[0].confirmation.titleKey', 'expression': '${ "app.x.y.z" }'}])),
          ('a translatable titleKey', w({'title': 'a', 'titleKey': 'app.x.y.z'})),
          ('a valueKey holding no message key', w({'columns': [{'valueKey': 'name'}]})),
          ('a data field in a RESTAction filter (not a widget field)', ra('{ rows: [ { caption: "a", captionKey: "app.x.y.z" } ] }')),
          ('a translatable key in a filter', ra('{ rows: [ { title: "a", titleKey: "app.x.y.z", detail: "d", detailKey: "app.x.y.w" } ] }')),
          ('a shared reason table the expression looks up', w(tpl=[{'forPath': 'dataSource', 'expression': 'def compositionReasonActions: {"a": {"action": "b", "actionKey": "app.x.y.z"}};\n[]'}])))
    for name, docs in ok:
        if findings_in(docs, 'control'):
            problems.append(f'control: {name} was refused: {findings_in(docs, "control")}')
    return problems


def compare(theirs):
    """(findings, notes) for the frontend's names against the vendored ones."""
    gone, new = sorted(TRANSLATABLE - theirs), sorted(theirs - TRANSLATABLE)
    return (
        [f"sync: the frontend no longer translates {gone}: a key beside these is ignored; update scripts/_translatable_fields.py"] if gone else [],
        [f"sync: the frontend also translates {new}; add them to scripts/_translatable_fields.py before a chart uses them"] if new else [])


def sync_control():
    known = set(TRANSLATABLE)
    dropped = sorted(known)[0]
    cases = (('the same names', known, 0, 0), ('a name only the frontend has', known | {'zzNew'}, 0, 1),
             ('a name the frontend dropped', known - {dropped}, 1, 0))
    return [f'control: {name}: expected {f} finding(s) and {n} note(s), got {compare(theirs)}'
            for name, theirs, f, n in cases if tuple(map(len, compare(theirs))) != (f, n)]


def sync(dir_):
    p = os.path.join(dir_, 'translatableFields.generated.ts')
    if not os.path.exists(p):
        return [f'sync: {p} not found, so the vendored list was not compared'], []
    src = open(p, encoding='utf-8').read().split('TRANSLATABLE_FIELD_NAMES', 1)[1]
    theirs = set(re.findall(r"'([A-Za-z0-9]+)'", src.split('];')[0]))
    if not theirs:
        return [f'sync: no names could be read from {p}, so the vendored list was not compared'], []
    return compare(theirs)


def main():
    problems = control() + sync_control()
    if problems:
        for p in problems:
            print(f'[FAIL] {p}')
        return len(problems)
    print('[PASS] control: a key beside a non-translatable field is refused as a static field, a forPath, in a template expression and in a Form stringSchema; translatable keys, a valueKey and a RESTAction filter\'s data pass')
    found = []
    if '--catalog' in sys.argv:
        findings, notes = sync(sys.argv[sys.argv.index('--catalog') + 1])
        found += findings
        for note in notes:
            print(f'[NOTE] {note}')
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
