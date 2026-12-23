#!/usr/bin/env python3
"""No chart renders a YAML mapping with a repeated key.

WHY THIS EXISTS. A repeated mapping key is invalid YAML, yet PyYAML's safe_load (what every schema test in this repo parses the
render with) accepts it and silently keeps the LAST value. Strict parsers (js-yaml, the harness that screenshots the pages) refuse it,
and go-yaml / the apiserver behave differently again. A comment moved into the wrong indentation in restaction.sidebar-nav left that
RESTAction with TWO top-level `filter:` keys, the pages step without its own filter, and every test green: only the screenshot harness
noticed ("duplicated mapping key").

THE RULE, per rendered chart, in every chart and every single-flag state (the same sweep as lint-dangling-refs.py, whose render and flag
discovery this reuses): no mapping, at any depth, in any document, repeats a key. A finding names the template (the nearest `# Source:`
comment helm writes), the key and the line.

Usage: lint-duplicate-keys.py. Exit code = number of findings (capped at 125). Runs a control first: a repeated key at the top level, nested,
and inside a list item must each be found; the same key in two different mappings, and a merge-key override, must not be.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import functools
import importlib.util
import os
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('dangling', os.path.join(HERE, 'lint-dangling-refs.py'))
dangling = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dangling)


class _Seen(Exception):
    pass


# Pure in its arguments, and called with the same rendered text in every flag state that leaves this chart alone (see
# lint-dangling-refs.py, render_text): computed once per distinct text.
@functools.lru_cache(maxsize=None)
def duplicates(text):
    """[(key, line)] for every mapping key repeated within its own mapping, in every document of `text`."""
    found = []
    try:
        for root in yaml.compose_all(text, Loader=yaml.SafeLoader):
            stack = [root]
            while stack:
                node = stack.pop()
                if isinstance(node, yaml.MappingNode):
                    seen = {}
                    for k, v in node.value:
                        if isinstance(k, yaml.ScalarNode):
                            if k.tag == 'tag:yaml.org,2002:merge':
                                stack.append(v)
                                continue
                            if k.value in seen:
                                found.append((k.value, k.start_mark.line + 1))
                            seen[k.value] = True
                        stack.append(v)
                elif isinstance(node, yaml.SequenceNode):
                    stack.extend(node.value)
    except yaml.YAMLError as e:
        found.append(('<unparseable: %s>' % str(e).splitlines()[0], 0))
    return found


def source_of(lines, n):
    for i in range(min(n, len(lines)) - 1, -1, -1):
        if lines[i].startswith('# Source: '):
            return lines[i][len('# Source: '):].strip()
    return '?'


def control():
    problems = []
    for name, doc in (('top level', 'a: 1\nb: 2\na: 3\n'),
                      ('nested', 'x:\n  y: 1\n  y: 2\n'),
                      ('in a list item', 'l:\n  - k: 1\n    k: 2\n'),
                      ('a second document', 'a: 1\n---\nb: 1\nb: 2\n'),
                      ('the sidebar-nav shape', 'spec:\n  api:\n    - name: pages\n      filter: a\n  filter: b\n  filter: c\n')):
        if not duplicates(doc):
            problems.append(f'control: a repeated key ({name}) was NOT found')
    for name, doc in (('the same key in two mappings', 'a:\n  k: 1\nb:\n  k: 2\n'),
                      ('the same key in two list items', 'l:\n  - k: 1\n  - k: 2\n'),
                      ('a merge-key override', 'base: &b\n  k: 1\nuse:\n  <<: *b\n  k: 2\n')):
        if duplicates(doc):
            problems.append(f'control: {name} was flagged: {duplicates(doc)}')
    return problems


def main():
    problems = control()
    if problems:
        for p in problems:
            print(f'[FAIL] {p}')
        return len(problems)
    print('[PASS] control: a repeated key is found at the top level, nested, in a list item, in a later document and in the sidebar-nav shape; '
          'the same key in different mappings and a merge-key override pass')
    if not dangling.CHARTS:
        print('lint-duplicate-keys: FAILED: discovered ZERO charts. A run that checked nothing is not a clean run.')
        return 1
    states = [('defaults', {})]
    for chart in dangling.CHARTS:
        for flag, on in dangling.gate_flags(chart):
            states.append((f'{os.path.basename(chart)}:{flag}={on}', {chart: [f'{flag}={on}']}))
    found, renders = set(), 0
    for label, overrides in states:
        for chart in dangling.CHARTS:
            text = dangling.render_text(chart, overrides.get(chart, ()))
            if text is None:
                print(f'lint-duplicate-keys: FAILED: {os.path.basename(chart)} did not render in state {label}')
                return 1
            renders += 1
            lines = text.splitlines()
            for key, line in duplicates(text):
                found.add(f'{os.path.basename(chart)}: {source_of(lines, line)}: key {key!r} repeated (rendered line {line})')
    for f in sorted(found):
        print(f'[FAIL] {f}')
    print(f'lint-duplicate-keys: {len(dangling.CHARTS)} chart(s), {len(states)} flag state(s), {renders} render(s), {len(found)} repeated key(s)')
    return min(len(found), 125)


if __name__ == '__main__':
    sys.exit(main())
