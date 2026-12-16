#!/usr/bin/env python3
"""A Flex mounted by a PageHeader that holds buttons or dropdowns must wrap.

WHY. The PageHeader lays its actions out in a row; a Flex that does not set `wrap: true` keeps every button on one line, so at
390 px the row runs off the left edge and the first button is cut (seen on a composition detail header in Italian, whose Flex then got
`wrap: true` with a comment about the cut; the others had not). Nothing else notices: the widget validates, the page renders.

THE RULE, over every rendered chart in every single-flag state (the same sweep as lint-duplicate-keys.py): for each PageHeader, each Flex
it mounts, directly or through nested Flexes, that holds buttons or dropdowns (its allowedResources names them, or one of its resourcesRefs is
one) has `widgetData.wrap: true`. No exemptions. A finding names the chart, the header, the Flex and the template.

Usage: lint-header-actions-wrap.py. Exit code = number of findings (capped at 125). Runs a control first.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import os
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('dangling', os.path.join(HERE, 'lint-dangling-refs.py'))
dangling = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dangling)

ACTIONS = {'buttons', 'dropdowns'}


def refs_of(doc):
    """[(id, resource, name)] of a widget's static resourcesRefs."""
    items = ((doc.get('spec') or {}).get('resourcesRefs') or {}).get('items') or []
    return [(i.get('id'), i.get('resource'), i.get('name')) for i in items if isinstance(i, dict)]


def holds_actions(flex):
    wd = (flex.get('spec') or {}).get('widgetData') or {}
    return bool(ACTIONS & set(wd.get('allowedResources') or [])) or any(r[1] in ACTIONS for r in refs_of(flex))


def findings(docs):
    """[(header, flex)] for every Flex a PageHeader mounts that holds actions and does not wrap."""
    flexes = {(d.get('metadata') or {}).get('name'): d for d in docs if d.get('kind') == 'Flex'}
    out = []
    for hdr in (d for d in docs if d.get('kind') == 'PageHeader'):
        hname = (hdr.get('metadata') or {}).get('name')
        seen, todo = set(), [r[2] for r in refs_of(hdr) if r[1] == 'flexes']
        while todo:
            name = todo.pop()
            if name in seen or name not in flexes:
                continue
            seen.add(name)
            flex = flexes[name]
            if holds_actions(flex) and ((flex.get('spec') or {}).get('widgetData') or {}).get('wrap') is not True:
                out.append((hname, name))
            todo += [r[2] for r in refs_of(flex) if r[1] == 'flexes']
    return out


def control():
    def pageheader(*flexes):
        return {'kind': 'PageHeader', 'metadata': {'name': 'h'}, 'spec': {'resourcesRefs': {'items': [{'id': f, 'resource': 'flexes', 'name': f} for f in flexes]}}}

    def flex(name, wrap=None, allowed=('buttons',), refs=()):
        wd = {'allowedResources': list(allowed)}
        if wrap is not None:
            wd['wrap'] = wrap
        return {'kind': 'Flex', 'metadata': {'name': name}, 'spec': {'widgetData': wd, 'resourcesRefs': {'items': [{'id': r[1], 'resource': r[0], 'name': r[1]} for r in refs]}}}
    problems = []
    want = lambda label, docs, expect: None if findings(docs) == expect else problems.append(f'control: {label}: got {findings(docs)}, want {expect}')
    want('no wrap key', [pageheader('a'), flex('a')], [('h', 'a')])
    want('wrap: false', [pageheader('a'), flex('a', wrap=False)], [('h', 'a')])
    want('dropdowns only', [pageheader('a'), flex('a', allowed=('dropdowns',))], [('h', 'a')])
    want('wrap: true passes', [pageheader('a'), flex('a', wrap=True)], [])
    want('a Flex of non-actions passes', [pageheader('a'), flex('a', allowed=('paragraphs',))], [])
    want('a nested Flex is reached', [pageheader('a'), flex('a', wrap=True, allowed=('flexes',), refs=[('flexes', 'b')]), flex('b')], [('h', 'b')])
    want('a Flex no PageHeader mounts is not asked', [flex('a')], [])
    return problems


def main():
    problems = control()
    if problems:
        for p in problems:
            print(f'[FAIL] {p}')
        return len(problems)
    print('[PASS] control: a missing or false wrap, a dropdowns-only row and a nested Flex are found; wrap: true, a Flex with no actions and an unmounted Flex pass')
    if not dangling.CHARTS:
        print('lint-header-actions-wrap: FAILED: discovered ZERO charts. A run that checked nothing is not a clean run.')
        return 1
    states = [('defaults', {})]
    for chart in dangling.CHARTS:
        for flag, on in dangling.gate_flags(chart):
            states.append((f'{os.path.basename(chart)}:{flag}={on}', {chart: [f'{flag}={on}']}))
    # Each chart is rendered once with its defaults, and once more per flag of its OWN (a flag of one chart changes only that chart).
    found, renders, headers, defaults = set(), 0, 0, {}
    for chart in dangling.CHARTS:
        text = dangling.render_text(chart)
        if text is None:
            print(f'lint-header-actions-wrap: FAILED: {os.path.basename(chart)} did not render')
            return 1
        renders += 1
        defaults[chart] = [d for d in yaml.safe_load_all(text) if isinstance(d, dict) and d.get('kind')]
    for label, overrides in states:
        docs_by = dict(defaults)
        for chart, sets in overrides.items():
            text = dangling.render_text(chart, sets)
            if text is None:
                print(f'lint-header-actions-wrap: FAILED: {os.path.basename(chart)} did not render in state {label}')
                return 1
            renders += 1
            docs_by[chart] = [d for d in yaml.safe_load_all(text) if isinstance(d, dict) and d.get('kind')]
        docs = [d for ds in docs_by.values() for d in ds]
        headers += sum(d['kind'] == 'PageHeader' for d in docs)
        for hdr, flex in findings(docs):
            found.add(f'PageHeader {hdr}: Flex {flex} holds buttons or dropdowns and has no `wrap: true`')
    for f in sorted(found):
        print(f'[FAIL] {f}')
    print(f'lint-header-actions-wrap: {len(dangling.CHARTS)} chart(s), {len(states)} flag state(s), {renders} render(s), {headers} PageHeader(s) seen, {len(found)} finding(s)')
    return min(len(found), 125)


if __name__ == '__main__':
    sys.exit(main())
