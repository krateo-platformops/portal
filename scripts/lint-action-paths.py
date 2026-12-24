#!/usr/bin/env python3
"""A navigate path that is ENTIRELY `${word}` is read as a jq program over the widget, not as the row's field: a dead button.

WHAT HAPPENED. Six per-row buttons (the Create of the Create composition drawer, Ask Agentiko why and Open on the
dashboard, Open alert and Investigate on the incidents, Open on the reconciliation table) carried `path: ${createHref}`
and the like. The frontend (ui/src/hooks/actionNavigate.ts) sends a path that starts with `${` to /jq as a program run over the
WIDGET, so `createHref` was compiled as a jq function and the answer was 500 "function not defined: createHref/0": the button
did nothing but show "This page couldn't be opened". A path with a literal part (`/marketplace/${name}/install`) is filled from the
row and works; so does `pathValueKey: <field>`, the field of the row that holds the whole destination.

THE RULE, over the RENDERED widgets of every chart under helm/: a navigate action's `path`, and an `onSuccessNavigateTo` or
`onEventNavigateTo` address, that is entirely `${word}` (a bare name: no leading dot, no operator) is an error. It names the
file's kind and widget, and the right form: `pathValueKey: word` for a row's destination, or `${ .word }` for a value of the widget.

    python3 scripts/lint-action-paths.py [chart ...]      every helm/* chart when none is named
Prints how many paths it looked at. Exit code = findings.
"""
if __name__ == '__main__':
    import _args
    _args.check(positionals=1000)
import glob
import importlib.util
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('dangling', os.path.join(HERE, 'lint-dangling-refs.py'))
dangling = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dangling)

BARE = re.compile(r'^\s*\$\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\s*$')
JQ_WORDS = {'true', 'false', 'null', 'empty', 'now', 'input', 'inputs', 'not', 'length', 'keys', 'env'}


def addresses(node, where=''):
    """(where, address) for every navigate path and every on-success / on-event destination in a document."""
    if isinstance(node, dict):
        if node.get('type') == 'navigate' and isinstance(node.get('path'), str):
            yield where + ' navigate path', node['path']
        for k in ('onSuccessNavigateTo', 'onEventNavigateTo'):
            v = node.get(k)
            if isinstance(v, str):
                yield where + ' ' + k, v
            elif isinstance(v, dict) and isinstance(v.get('url'), str):
                yield where + ' ' + k + '.url', v['url']
        for k, v in node.items():
            yield from addresses(v, where)
    elif isinstance(node, list):
        for v in node:
            yield from addresses(v, where)


def findings(docs):
    """-> (paths looked at, problems)."""
    looked, problems = 0, []
    for d in docs:
        spec = d.get('spec') if isinstance(d, dict) else None
        if not isinstance(spec, dict) or 'widgetData' not in spec:
            continue
        who = f'{d.get("kind")}/{(d.get("metadata") or {}).get("name")}'
        for where, address in addresses(spec['widgetData'], who):
            looked += 1
            m = BARE.match(address)
            if m and m.group(1) not in JQ_WORDS:
                w = m.group(1)
                problems.append(f'{where} is {address!r}: the frontend runs it as a jq program over the widget, where `{w}` is not defined '
                                f'(500 from /jq, a dead button). A row\'s destination is `pathValueKey: {w}`; a value of the widget is `${{ .{w} }}`')
    return looked, problems


def controls():
    doc = lambda wd: [{'kind': 'Listy', 'metadata': {'name': 'l'}, 'spec': {'widgetData': wd}}]
    nav = lambda path: {'actions': {'navigate': [{'id': 'a', 'type': 'navigate', 'path': path}]}}
    assert findings(doc(nav('${createHref}')))[1], 'a bare ${word} navigate path must be reported'
    assert findings(doc(nav('${ createHref }')))[1], 'spaces inside the braces change nothing'
    assert findings(doc(nav('/marketplace/${name}/install')))[1] == [], 'a path with a literal part is filled from the row: fine'
    assert findings(doc(nav('${ .createHref }')))[1] == [], 'a jq path over the widget is fine'
    assert findings(doc({'actions': {'navigate': [{'id': 'a', 'type': 'navigate', 'pathValueKey': 'createHref'}]}})) == (0, []), 'pathValueKey is the right form'
    assert findings(doc({'onSuccessNavigateTo': '${route}'}))[1], 'a bare on-success destination must be reported'
    assert findings(doc({'onEventNavigateTo': {'url': '${route}'}}))[1], 'a bare on-event url must be reported'
    assert findings(doc(nav('${ .a + "/" + .b }')))[0] == 1, 'every path is counted'
    assert findings([{'kind': 'RESTAction', 'spec': {'api': [{'path': '${x}'}]}}]) == (0, []), 'only widgets are read'


def main():
    controls()
    names = [a for a in sys.argv[1:]]
    # builder-publish is a BLUEPRINT chart that a composition renders with its own values; it has no portal widgets (lint-dangling-refs.py leaves it out too).
    charts = names or sorted(os.path.basename(os.path.dirname(p)) for p in glob.glob(os.path.join(HERE, '..', 'helm', '*', 'Chart.yaml'))
                             if os.path.basename(os.path.dirname(p)) != 'builder-publish')
    total, count = 0, 0
    for chart in charts:
        docs = dangling.render(os.path.join(HERE, '..', 'helm', chart))
        if docs is None:
            print(f'FAIL {chart}: helm failed to render it')
            count += 1
            continue
        looked, problems = findings(docs)
        total += looked
        for p in problems:
            print(f'FAIL {chart}: {p}')
        count += len(problems)
    print(f'lint-action-paths: {total} navigate path(s) looked at in {len(charts)} chart(s), {count} finding(s)')
    return count


if __name__ == '__main__':
    sys.exit(main())
