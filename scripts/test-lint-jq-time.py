#!/usr/bin/env python3
"""The control of lint-jq-time: the clean tree passes, and each planted defect, in a COPY of helm/ and the allowlist,
makes it fail for its own reason. A lint that never fails on the defect it names is not a gate.

Planted: (1) a jq-formatted age ("3m ago") in a widgetDataTemplate; (2) a new reader of `now` that is not allowlisted;
(3) the same age written as the browser's token, which must pass; (4) a stale allowlist entry; (5) a malformed entry; and the browser's verdict tokens ({count:today:}, {until:}, {from:}) beside an age, which must pass or fail on the age alone.;
(6-10) `now` where the lint once did not look: a resourcesRefsTemplate field and iterator, a RESTAction stage header, and
mid-string in a stage path and in a stage payload (each must FAIL as a new reader of `now`).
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


TOTAL = 9 + 5 + 3 + 5   # the main checks, the five blind-spot plants (BLIND), the three click-time plants (STORED), and the five "just now" sentences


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


def restaction(step):
    return f'''kind: RESTAction
apiVersion: templates.krateo.io/v1
metadata:
  name: planted-ra
  namespace: {{{{ $.Values.namespace }}}}
spec:
  api:
    - name: s
{step}
'''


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


BLIND = [
    ('now in a resourcesRefsTemplate field', 'Button/planted reads jq `now`',
     button('    - template:\n        id: x\n        apiVersion: v1\n        resource: jobs\n        name: ${ "a-" + (now | floor | tostring) }\n        verb: POST')),
    ('now in a resourcesRefsTemplate iterator', 'Button/planted reads jq `now`',
     button("    - iterator: '${ [ now ] }'\n      template:\n        id: x\n        resource: jobs\n        verb: POST")),
    ('now in a RESTAction stage header', 'RESTAction/planted-ra reads jq `now`',
     restaction('      path: /x\n      headers:\n        - \'${ "If-Modified-Since: " + (now | tostring) }\'')),
    ('now mid-string in a stage path', 'RESTAction/planted-ra reads jq `now`',
     restaction("      path: '/x?since=${ now | floor | tostring }&a=1'")),
    ('now mid-string in a stage payload', 'RESTAction/planted-ra reads jq `now`',
     restaction("      path: /x\n      verb: POST\n      payload: '{\"at\": ${ now }}'")),
]


# `now` in what snowplow stores with the widget (a widgetDataTemplate entry, a resourcesRefsTemplate string): allowlisted as `unique` or
# `stamp` it is still refused, because two clicks would carry the same value; as `window` (an axis) it passes.
STORED_NAME = '    - template:\n        id: x\n        apiVersion: v1\n        resource: jobs\n        name: ${ "a-" + (now | floor | tostring) }\n        verb: POST'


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
        open(plant, 'w').write(paragraph('"app.cards.opened-ago"'))
        case('a catalog key that ends in -ago is a name, not an age', False, 'ok:')
        # "just now" after a negated ability in the same sentence says when a read failed, not an age; alone, or after a sentence end, it is an age.
        open(plant, 'w').write(paragraph('"The compositions couldn\u2019t be read just now, so this pin couldn\u2019t be checked."'))
        case('"couldn\u2019t be read just now" (typographic apostrophe) is a failed read, not an age', False, 'ok:')
        open(plant, 'w').write(paragraph('"The compositions couldn\'\'t be read just now, so this pin could not be checked."'))
        case('"couldn\'t be read just now" (straight apostrophe) is a failed read, not an age', False, 'ok:')
        open(plant, 'w').write(paragraph('"just now"'))
        case('"just now" alone still fails', True, 'a jq-formatted age')
        open(plant, 'w').write(paragraph('"Created just now"'))
        case('"Created just now" still fails', True, 'a jq-formatted age')
        open(plant, 'w').write(paragraph('"The read couldn\u2019t be made. Updated just now"'))
        case('"couldn\u2019t be read. Updated just now" (a sentence end between) still fails', True, 'a jq-formatted age')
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
        shutil.copy(os.path.join(HERE, 'jq-now-allowed.txt'), allowed)
        blind = os.path.join(tree, PLANT_DIR, 'planted-blind.yaml')
        for label, needle, body in BLIND:
            open(blind, 'w').write(body)
            case(f'a planted {label} fails', True, needle)
        open(blind, 'w').write(button(STORED_NAME))
        with open(allowed, 'a') as fh:
            fh.write('Button/planted\tunique\ta unique name suffix\n')
        case('a name made from `now` in a resourcesRefsTemplate is refused even when allowlisted as unique', True, 'is the moment snowplow resolved the widget')
        shutil.copy(os.path.join(HERE, 'jq-now-allowed.txt'), allowed)
        with open(allowed, 'a') as fh:
            fh.write('Button/planted\twindow\tan axis\n')
        case('the same in a `window` entry passes', False, 'ok:')
        shutil.copy(os.path.join(HERE, 'jq-now-allowed.txt'), allowed)
        open(blind, 'w').write(paragraph('(now | todate)'))
        with open(allowed, 'a') as fh:
            fh.write('Paragraph/planted\tstamp\ta time written on click\n')
        case('a time made from `now` in a widgetDataTemplate is refused even when allowlisted as stamp', True, 'is the moment snowplow resolved the widget')
        shutil.copy(os.path.join(HERE, 'jq-now-allowed.txt'), allowed)
        os.unlink(blind)
    print(f'\n{TOTAL - len(failed)} of {TOTAL} checks passed' if not failed else f'\nFAILED: {len(failed)} of {TOTAL}')
    return len(failed)


if __name__ == '__main__':
    sys.exit(main())
