#!/usr/bin/env python3
"""The delete confirmation says how many resources go with the composition, from the composition's own record (status.managed).

Runs the two widgetDataTemplate expressions of button.composition-detail-delete as they ship, over the answer's `.detail`:
a record listing resources names the count (key ...-managed, {count}); an absent record, an empty list and a record of the wrong shape say
nothing (the general sentence, never "0"). A control makes the expression ignore the record and must lose the count.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.environ.get('COMPOSITIONS_CHART') or os.path.join(os.path.dirname(HERE), 'helm', 'compositions-page')
JQ = os.environ.get('JQ', 'jq')
KNOWN = 'app.compositions.detail.delete-confirm-message-managed'
GENERAL = 'app.compositions.detail.delete-confirm-message'


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        out = subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout
    return [d for d in yaml.safe_load_all(out) if isinstance(d, dict)]


def ev(expr, answer):
    prog = expr.strip().removeprefix('${').removesuffix('}').strip()
    return json.loads(subprocess.run([JQ, '-c', prog], input=json.dumps(answer), capture_output=True, text=True, check=True).stdout)


def main():
    btn = next(d for d in render() if d['kind'] == 'Button' and d['metadata']['name'] == 'composition-detail-delete')
    tpl = {w['forPath']: w['expression'] for w in btn['spec']['widgetDataTemplate']}
    key, params = tpl['actions.rest[0].confirmation.messageKey'], tpl['actions.rest[0].confirmation.messageParams']
    bad = []

    def check(label, got, want):
        if got != want:
            bad.append(label)
            print(f'FAIL {label}: got {got!r}, want {want!r}')

    three = {'detail': {'status': {'managed': [{'path': '/a'}, {'path': '/b'}, {'path': '/c'}]}}}
    check('a record of three: the count key and 3', (ev(key, three), ev(params, three)), (KNOWN, {'count': 3}))
    one = {'detail': {'status': {'managed': [{'path': '/a'}]}}}
    check('a record of one: the count key and 1', (ev(key, one), ev(params, one)), (KNOWN, {'count': 1}))
    for label, ans in (('no record', {'detail': {'status': {}}}), ('no status', {'detail': {}}), ('no detail', {}),
                       ('an empty list is not a count of zero', {'detail': {'status': {'managed': []}}}),
                       ('a record of the wrong shape', {'detail': {'status': {'managed': 'x'}}})):
        check(label + ': the general sentence', ev(key, ans), GENERAL)
    leaky = key.replace('.detail.status.managed', '.detail.status.nothing')
    check('CONTROL: an expression that ignores the record loses the count', leaky != key and ev(leaky, three), GENERAL)
    print(f'composition delete count: {len(bad)} failure(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
