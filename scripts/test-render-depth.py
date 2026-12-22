#!/usr/bin/env python3
"""The render-depth lint (scripts/lint-render-depth.py) over a chart of its own, so that it is known to fail when a page grows a round.

A chart with one page root is built in a temporary directory: page > row > card > text, where a Button's drawer and a Listy are
leaves (their children are not rounds of the page). The lint must

  - pass when the budget equals the depth, and say nothing about a page below its budget except a note,
  - fail when a wrapper is added between two widgets (the depth is one more than the budget),
  - fail for a page root with no budget, and for a budget that names a widget that is not there,
  - count a branch's own number: a widget the budget names is measured from itself, so a branch that grows is caught while a
    longer one in the same root hides it,
  - not follow a Button's or a Listy's refs (the kinds that draw no children on first render).
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
LINT = os.path.join(HERE, 'lint-render-depth.py')
failures = []


def check(what, got, want):
    if got != want:
        failures.append(what)
        print(f'FAIL {what}: got {got!r}, want {want!r}')


def widget(kind, name, children=(), root=False):
    ann = '\n  annotations:\n    "krateo.io/nav-path": "/p"' if root else ''
    refs = ''.join(f'\n    - id: {c}\n      apiVersion: widgets.templates.krateo.io/v1beta1\n      name: {c}\n      namespace: ns\n      resource: x\n      verb: GET' for c in children)
    return (f'---\nkind: {kind}\napiVersion: widgets.templates.krateo.io/v1beta1\nmetadata:\n  name: {name}\n  namespace: ns{ann}\n'
            f'spec:\n  resourcesRefs:\n    items:{refs if refs else " []"}\n')


def chart(root, docs):
    os.makedirs(os.path.join(root, 'c', 'templates'))
    with open(os.path.join(root, 'c', 'Chart.yaml'), 'w', encoding='utf-8') as fh:
        fh.write('apiVersion: v2\nname: c\nversion: 0.0.1\n')
    with open(os.path.join(root, 'c', 'templates', 'w.yaml'), 'w', encoding='utf-8') as fh:
        fh.write(''.join(docs))


def lint(charts, budget, *args):
    with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False) as fh:
        json.dump(budget, fh)
    env = dict(os.environ, CHART_DIR_ROOT=charts, RENDER_DEPTH_BUDGET=fh.name)
    out = subprocess.run([sys.executable, LINT, *args], capture_output=True, text=True, env=env, check=False)
    os.unlink(fh.name)
    return out.returncode, out.stdout


with tempfile.TemporaryDirectory() as tmp:
    chart(tmp, [widget('Flex', 'page', ['row'], root=True), widget('Row', 'row', ['card']), widget('Card', 'card', ['text', 'btn', 'list']),
                widget('Paragraph', 'text'), widget('Button', 'btn', ['drawer']), widget('Flex', 'drawer', ['deep']), widget('Paragraph', 'deep'),
                widget('Listy', 'list', ['deep'])])
    rc, out = lint(tmp, {'c/page': 4})
    check('the budget equals the depth (page > row > card > text): passes', (rc, 'ok:' in out), (0, True))
    rc, out = lint(tmp, {'c/page': 5})
    check('below its budget: passes and says to lower it', (rc, 'note c/page' in out), (0, True))
    rc, out = lint(tmp, {'c/page': 3})
    check('one round over the budget: fails and names the chain', (rc, 'page > row > card > text' in out), (1, True))
    rc, out = lint(tmp, {})
    check('a page root with no budget fails', (rc, 'no budget' in out), (1, True))
    rc, out = lint(tmp, {'c/page': 4, 'c/gone': 2})
    check('a budget naming a widget that is not rendered fails', (rc, 'no such widget' in out), (1, True))
    rc, out = lint(tmp, {'c/page': 4, 'c/row': 3})
    check('a branch budget counts from the widget itself (row > card > text = 3)', (rc, 'ok:' in out), (0, True))
    rc, out = lint(tmp, {'c/page': 4, 'c/row': 2})
    check('a branch over its own budget fails while the root is within its', (rc, 'FAIL c/row' in out), (1, True))
    # The same chart with a wrapper between the page and the row: the depth grows by one, and the lint says so.
with tempfile.TemporaryDirectory() as tmp:
    chart(tmp, [widget('Flex', 'page', ['wrap'], root=True), widget('Flex', 'wrap', ['row']), widget('Row', 'row', ['card']), widget('Card', 'card', ['text']), widget('Paragraph', 'text')])
    rc, out = lint(tmp, {'c/page': 4})
    check('a wrapper added: the page is 5 deep against a budget of 4, and the lint fails', (rc, 'depth 5 is above its budget 4' in out), (1, True))
    rc, out = lint(tmp, {'c/page': 4}, '--write')
    check('--write never raises a number silently', rc != 0, True)

print(f'{"FAILED" if failures else "ok"}: render depth lint ({len(failures)} failure(s))')
sys.exit(1 if failures else 0)
