#!/usr/bin/env python3
"""The control of lint-jq-syntax: the clean tree passes, and each planted defect, in a COPY of helm/, makes it fail for its own reason.
A lint that never fails on the defect it names is not a gate.

Planted: (1) the fault that blanked two pages (a pipe after a `def ...;`) in a RESTAction's spec.filter, (2) the same in a stage's filter,
(3) the same in a widgetDataTemplate expression, (4) an undefined function in an expression, (5) an undefined variable in a stage path,
(6) an unbalanced parenthesis in a resourcesRefsTemplate iterator, (7) an include of a module that does not exist; and what must PASS:
(8) the corrected form (a definition, then its body, no pipe), (9) an include of snowplow's quantity module, (10) a row action's `${ name }`
(the frontend's own template, no jq program).
Usage: test-lint-jq-syntax.py. Exit code = failed checks. Needs SNOWPLOW_SRC (as the lint does) so the include controls run.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
LINT = os.path.join(HERE, 'lint-jq-syntax.py')
PLANT_DIR = 'helm/compositions-page/templates'

FAULT = 'def inScope($ns): $ns == "a";\n| (.q // "") as $q | inScope($q)'
FIXED = 'def inScope($ns): $ns == "a";\n(.q // "") as $q | inScope($q)'


def run(tree):
    proc = subprocess.run([sys.executable, LINT], capture_output=True, text=True, env=dict(os.environ, LINT_JQ_SYNTAX_REPO=tree), check=False)
    return proc.returncode, proc.stdout + proc.stderr


def indent(text, n):
    return '\n'.join(' ' * n + line for line in text.split('\n'))


def paragraph(expression):
    return f'''kind: Paragraph
apiVersion: widgets.templates.krateo.io/v1beta1
metadata:
  name: planted
  namespace: {{{{ $.Values.namespace }}}}
spec:
  widgetData:
    text: x
  widgetDataTemplate:
    - forPath: text
      expression: |
        ${{
{indent(expression, 10)}
        }}
  resourcesRefs:
    items: []
'''


def restaction(filter_text=None, step=''):
    top = f'  filter: |\n{indent(filter_text, 4)}\n' if filter_text else ''
    return f'''kind: RESTAction
apiVersion: templates.krateo.io/v1
metadata:
  name: planted-ra
  namespace: {{{{ $.Values.namespace }}}}
spec:
  api:
    - name: s
{step if step else "      path: /x"}
{top}'''


def button(refs):
    return f'''kind: Button
apiVersion: widgets.templates.krateo.io/v1beta1
metadata:
  name: planted
  namespace: {{{{ $.Values.namespace }}}}
spec:
  widgetData:
    label: x
  resourcesRefs:
    items: []
  resourcesRefsTemplate:
{refs}
'''


def row_action():
    return '''kind: Table
apiVersion: widgets.templates.krateo.io/v1beta1
metadata:
  name: planted
  namespace: {{ $.Values.namespace }}
spec:
  widgetData:
    columns: []
    actions:
      navigate:
        - id: go
          label: Go
          path: /things/${ name }
  resourcesRefs:
    items: []
'''


CASES = [
    # (label, want_fail, needle, document)
    ('a pipe after a definition in a RESTAction filter (the fault that blanked two pages)', True, 'RESTAction/planted-ra filter: does not compile', restaction(FAULT)),
    ('the same in a stage filter', True, 'RESTAction/planted-ra s.filter: does not compile', restaction(None, '      path: /x\n      filter: |\n' + indent(FAULT, 8))),
    ('the same in a widgetDataTemplate expression', True, 'Paragraph/planted widgetDataTemplate[text]: does not compile', paragraph(FAULT)),
    ('an undefined function in an expression', True, 'nosuchfunction/0 is not defined', paragraph('.a | nosuchfunction')),
    ('an undefined variable in a stage path', True, '$nowhere is not defined', restaction(None, "      path: '/x?a=${ $nowhere }'")),
    ('an unbalanced parenthesis in a resourcesRefsTemplate iterator', True, 'Button/planted',
     button("    - iterator: '${ (.a | length }'\n      template:\n        id: x\n        resource: jobs\n        verb: POST")),
    ('an include of a module that is not there', True, 'no-such-module', restaction('include "no-such-module";\n.a')),
    ('a list kind compared with one literal (snowplow says "WidgetsList", the API server "WidgetList")', True, 'RESTAction/planted-ra filter: compares a list kind with the one literal "WidgetList"', restaction('[ .items[]? | select(.kind == "WidgetList") ]')),
    ('a list kind built with + "List"', True, 'builds a list kind with `+ "List"`', restaction('.kind == (.k + "List")')),
    ('both spellings of a list pass', False, 'ok:', restaction('[ .l | select(.kind as $x | (["WidgetsList", "WidgetList"] | index($x)) != null) ]')),
    ('the corrected form (a definition, then its body) compiles', False, 'ok:', restaction(FIXED)),
    ('an include of snowplow\'s quantity module compiles (with the module path)', False, 'ok:', restaction('include "quantity";\n(.a | quantity)')),
    ('a row action\'s ${ name } is the frontend\'s template, not a jq program', False, 'ok:', row_action()),
]


def main():
    failed = []
    with tempfile.TemporaryDirectory() as tmp:
        tree = os.path.join(tmp, 'tree')
        os.makedirs(os.path.join(tree, 'scripts'))
        shutil.copytree(os.path.join(REPO, 'helm'), os.path.join(tree, 'helm'))
        planted = os.path.join(tree, PLANT_DIR, 'planted.yaml')

        def case(label, want_fail, needle):
            code, out = run(tree)
            ok = (code != 0) == want_fail and (needle in out if needle else True)
            print(f'[{"PASS" if ok else "FAIL"}] {label}')
            if not ok:
                failed.append(label)
                print('        ' + out.strip().replace('\n', '\n        ')[:1500])

        case('the clean tree passes', False, 'ok:')
        for label, want_fail, needle, doc in CASES:
            open(planted, 'w').write(doc)
            case(label, want_fail, needle)
    print(f'\n{len(CASES) + 1 - len(failed)} of {len(CASES) + 1} checks passed')
    return len(failed)


if __name__ == '__main__':
    sys.exit(main())
