#!/usr/bin/env python3
"""The control of lint-jq-time: the clean tree passes, and each planted defect, in a COPY of helm/ and the allowlist,
makes it fail for its own reason. A lint that never fails on the defect it names is not a gate.

Planted: (1) a jq-formatted age ("3m ago") in a widgetDataTemplate; (2) a new reader of `now` that is not allowlisted;
(3) the same age written as the browser's token, which must pass; (4) a stale allowlist entry; (5) a malformed entry; and the browser's verdict tokens ({count:today:}, {until:}, {from:}) beside an age, which must pass or fail on the age alone.
Usage: test-lint-jq-time.py. Exit code = failed checks.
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
LINT = os.path.join(HERE, 'lint-jq-time.py')
PLANT_DIR = 'helm/compositions-page/templates'
PLANT_FILE = f'{PLANT_DIR}/paragraph.composition-detail-paragraph-planted.yaml'


TOTAL = 9


def run(tree):
    proc = subprocess.run([sys.executable, LINT], capture_output=True, text=True, env=dict(os.environ, LINT_JQ_TIME_REPO=tree), check=False)
    return proc.returncode, proc.stdout + proc.stderr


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
      expression: '${{ {expression} }}'
  resourcesRefs:
    items: []
'''


def main():
    failed = []
    with tempfile.TemporaryDirectory() as tmp:
        tree = os.path.join(tmp, 'tree')
        os.makedirs(os.path.join(tree, 'scripts'))
        shutil.copytree(os.path.join(REPO, 'helm'), os.path.join(tree, 'helm'))
        shutil.copy(os.path.join(HERE, 'jq-now-allowed.txt'), os.path.join(tree, 'scripts', 'jq-now-allowed.txt'))
        plant = os.path.join(tree, PLANT_FILE)

        def case(label, want_fail, needle):
            code, out = run(tree)
            ok = (code != 0) == want_fail and (needle in out if needle else True)
            print(f'[{"PASS" if ok else "FAIL"}] {label}')
            if not ok:
                failed.append(label)
                print('        ' + out.strip().replace('\n', '\n        ')[:1500])

        case('the clean tree passes', False, 'ok:')
        open(plant, 'w').write(paragraph('(.age | tostring) + "m ago"'))
        case('a planted jq-formatted age fails', True, 'a jq-formatted age')
        open(plant, 'w').write(paragraph('"created {ago:" + (.created // "") + "}"'))
        case('the same time written as the browser\'s token passes', False, 'ok:')
        open(plant, 'w').write(paragraph('"{count:today:" + (.created // "") + "} new today"'))
        case('a {count:today:} token passes', False, 'ok:')
        open(plant, 'w').write(paragraph('"{until:" + (.end // "") + "|Ends {ago:" + (.end // "") + "}}{from:" + (.end // "") + "|Ended}"'))
        case('{until:}/{from:} tokens, with an {ago:} inside, pass', False, 'ok:')
        open(plant, 'w').write(paragraph('"{count:today:" + (.created // "") + "} new, " + (.age | tostring) + "m ago"'))
        case('a planted age beside a {count:} token still fails', True, 'a jq-formatted age')
        open(plant, 'w').write(paragraph('(now - (.t | fromdateiso8601)) | floor | tostring'))
        case('a planted new reader of `now` fails', True, 'Paragraph/planted reads jq `now`')
        os.unlink(plant)
        allowed = os.path.join(tree, 'scripts', 'jq-now-allowed.txt')
        with open(allowed, 'a') as fh:
            fh.write('Paragraph/not-a-reader\twindow\ta stale entry\n')
        case('a stale allowlist entry fails', True, 'no longer reads `now`')
        shutil.copy(os.path.join(HERE, 'jq-now-allowed.txt'), allowed)
        with open(allowed, 'a') as fh:
            fh.write('Paragraph/x\tbecause\tbad category\n')
        case('a malformed allowlist entry fails', True, 'want `Kind/name category reason`')
    print(f'\n{TOTAL - len(failed)} of {TOTAL} checks passed' if not failed else f'\nFAILED: {len(failed)} of {TOTAL}')
    return len(failed)


if __name__ == '__main__':
    sys.exit(main())
