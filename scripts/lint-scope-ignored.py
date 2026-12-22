#!/usr/bin/env python3
"""
lint-scope-ignored: a page that says it ignores the header's scope really does.

A page root annotated `krateo.io/scope-ignored: "true"` makes the shell draw the scope selector disabled, with the reason beside it
(frontend Shell.tsx, PageScopeContext.tsx): "this page does not use the selection". That is a promise, and it is false the day a widget or RESTAction
of the page starts reading `projects`. This reads every rendered doc of the chart that holds an annotated root and fails when
  * a spec reads `projects` anywhere but a `keyExtras` list (a widgetDataTemplate, a RESTAction path/filter/iterator, a payload ...), or
  * the root's own `krateo.io/filter-keys` lists `projects` (the page would then carry the scope on its URL).
The check is textual over the rendered YAML (a comment never reaches it), and conservative: `projects` as a word inside a jq program or a path counts.
Usage: lint-scope-ignored.py [--control]. --control also proves the check by breaking a page: it must then fail.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--control',))
import copy
import importlib.util
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tbi)
ANNOTATION = 'krateo.io/scope-ignored'
WORD = re.compile(r'(?<![A-Za-z0-9_])projects(?![A-Za-z0-9_])')


def reads_projects(node, path=''):
    """The paths of every string in a spec that holds the word `projects`, except inside a `keyExtras` list."""
    out = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k == 'keyExtras':
                continue
            out += reads_projects(v, f'{path}/{k}')
    elif isinstance(node, list):
        for i, v in enumerate(node):
            out += reads_projects(v, f'{path}[{i}]')
    elif isinstance(node, str) and WORD.search(node):
        out.append(path)
    return out


def check(docs):
    problems, roots = [], []
    for d in docs:
        ann = (d.get('metadata') or {}).get('annotations') or {}
        if str(ann.get(ANNOTATION, '')).lower() == 'true':
            roots.append(d)
            if 'projects' in [x.strip() for x in str(ann.get('krateo.io/filter-keys', '')).split(',')]:
                problems.append(f"{d['kind']}/{d['metadata']['name']}: ignores the scope but its filter-keys carry `projects`")
    if roots:
        for d in docs:
            if d.get('kind') == 'Namespace':
                continue
            for p in reads_projects(d.get('spec') or {}):
                problems.append(f"{d['kind']}/{(d.get('metadata') or {}).get('name')}{p}: reads `projects` in a chart whose page says it ignores the scope")
    return roots, problems


def main():
    failures, total = [], 0
    for name in tbi.PAGE_CHARTS + ('portal',):
        docs = tbi.render(os.path.join(HERE, '..', 'helm', name))
        roots, problems = check(docs)
        total += len(roots)
        failures += [f'{name}: {x}' for x in problems]
    for x in failures:
        print('FAIL', x)
    if '--control' in sys.argv:
        docs = tbi.render(os.path.join(HERE, '..', 'helm', 'clusters-page'))
        broken = copy.deepcopy(docs)
        for d in broken:
            if d.get('kind') == 'Table':
                d['spec'].setdefault('widgetDataTemplate', []).append({'forPath': 'x', 'expression': '${ .projects }'})
                break
        if not check(broken)[1]:
            print('FAIL control: a page that reads `projects` was not caught')
            failures.append('control')
        else:
            print('control ok: a clusters-page widget reading .projects is caught')
        un = copy.deepcopy(docs)
        for d in un:
            ann = (d.get('metadata') or {}).get('annotations') or {}
            if ANNOTATION in ann:
                ann['krateo.io/filter-keys'] = 'health,projects'
                break
        if not check(un)[1]:
            print('FAIL control: filter-keys with projects was not caught')
            failures.append('control2')
        else:
            print('control ok: filter-keys carrying projects is caught')
    print(f'lint-scope-ignored: {total} page root(s) say they ignore the scope, {len(failures)} finding(s)')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
