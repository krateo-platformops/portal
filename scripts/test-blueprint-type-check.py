#!/usr/bin/env python3
"""The number|string type-check warning on the blueprint page (core-provider 2.13.157).

core-provider 2.13.157 writes the CompositionDefinition condition NumberOrStringPolicyChecked, only when the
chart's schema has a number|string field: Checked (True), TypeCheckFailed (False), NotChecked (Unknown). It does
NOT affect Ready. The blueprint page draws ONE warning under the header for TypeCheckFailed alone, with the
condition's message verbatim, core-provider's title and core-provider's own action as the body (the generated
cdReasonAction, one source: no write is refused, so the hand-written "writes can be refused" line is gone, and
so is the old advice to set compositionTypePolicy.actions to Warn). Checked, NotChecked, any other reason and no condition
(an older core-provider) draw nothing: exceptions only, and no floor is needed.

This runs, over the chart as rendered, blueprint-detail's filter, the page's mounted items and the Alert's
widgetDataTemplate as they ship. The failing control: BLUEPRINTS_CHART=<dir> against a checkout without the change.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import _jqprog
import os
import subprocess
import sys
import tempfile

import importlib.util

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CHART = os.environ.get('BLUEPRINTS_CHART') or os.path.join(ROOT, 'helm', 'blueprints-page')
JQ = os.environ.get('JQ', 'jq')
_spec = importlib.util.spec_from_file_location('gen_reason_defs', os.path.join(HERE, 'gen-reason-defs.py'))
gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen)
ID = 'alert-blueprint-detail-type-check'
TITLE = "This blueprint's number-or-string admission policy has type-check warnings"
OLD_LINE = 'can be refused until'
OLD_ADVICE = 'compositionTypePolicy.actions to Warn'
MESSAGE = 'ValidatingAdmissionPolicy shops-number-or-string: expression type check: found no matching overload for _+_ applied to (int, string)'


def upstream_action():
    """core-provider's action for NumberOrStringPolicyChecked=False/TypeCheckFailed, from the JSON at the generator's pin."""
    doc = gen.load_tables()[gen.CD]
    return next(e['action'] for e in doc['reasons']
                if (e['condition'], e['status'], e['reason']) == ('NumberOrStringPolicyChecked', 'False', 'TypeCheckFailed'))


def rendered_text(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', chart, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        return subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', chart, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        out = subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(out) if isinstance(d, dict)}


def jq(prog, data):
    proc = subprocess.run(_jqprog.argv(JQ, prog), input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr.strip()[:400])
    return json.loads(proc.stdout)


def expr(doc, for_path):
    e = next(t['expression'] for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == for_path).strip()
    assert e.startswith('${') and e.endswith('}'), e[:40]
    return e[2:-1]


def compdef(*extra):
    conds = [{'type': 'Ready', 'status': 'True', 'reason': 'Available'}] + list(extra)
    return {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition',
            'metadata': {'name': 'shop', 'namespace': 'krateo-system', 'creationTimestamp': '2026-12-01T00:00:00Z'},
            'spec': {'chart': {'repo': 'shop', 'version': '2.0.0'}},
            'status': {'apiVersion': 'composition.krateo.io/v2-0-0', 'kind': 'Shop', 'resource': 'shops', 'conditions': conds}}


def nsc(status, reason, message=''):
    return {'type': 'NumberOrStringPolicyChecked', 'status': status, 'reason': reason, 'message': message}


def main():
    docs = render(CHART)
    bad = []
    ACTION = upstream_action()

    def check(label, got, want):
        if got != want:
            bad.append(label)
            print(f'FAIL {label}:\n  got  {got!r}\n  want {want!r}')

    ra = docs[('RESTAction', 'blueprint-detail')]['spec']['filter']
    page_items = expr(docs[('Flex', 'page-blueprint-detail')], 'items')
    alert = docs.get(('Alert', ID))

    def page(cd):
        out = jq(ra, {'name': 'shop', 'namespace': 'krateo-system', 'compdef': cd, 'catalog': {'entries': {}}, 'comps': {'items': []}})
        mounted = [i['resourceRefId'] for i in jq(page_items, out)]
        drawn = None
        if ID in mounted:
            drawn = dict(alert['spec']['widgetData'])
            for t in alert['spec']['widgetDataTemplate']:
                drawn[t['forPath']] = jq(expr(alert, t['forPath']), out)
        return mounted, drawn

    for name, chart in (('blueprints-page', CHART), ('portal', os.path.join(ROOT, 'helm', 'portal'))):
        text = rendered_text(chart)
        check(f'{name}: the old sentence and the Warn advice appear nowhere in the rendered chart',
              (OLD_LINE in text, OLD_ADVICE in text.replace('\\u0027', "'")), (False, False))
    check('the chart carries the Alert', alert is not None, True)
    if alert is None:
        return 1
    mounted, w = page(compdef(nsc('False', 'TypeCheckFailed', MESSAGE)))
    check('TypeCheckFailed: mounted under the header', mounted[:2], ['blueprint-detail-page-header', ID])
    check('TypeCheckFailed: a warning with the message verbatim, the reason as its tag and the one plain line',
          (w['type'], w['title'], w['description'], w['tag'], w['details'], w['showIcon']),
          ('warning', TITLE, ACTION, 'TypeCheckFailed', MESSAGE, True))
    # It sits beside a failed Ready (it does not affect Ready) and does not replace that Alert.
    failed = compdef(nsc('False', 'TypeCheckFailed', MESSAGE))
    failed['status']['conditions'][0] = {'type': 'Ready', 'status': 'False', 'reason': 'Unavailable', 'message': 'x'}
    mounted, _ = page(failed)
    check('beside a failed Ready: both are mounted', [m for m in mounted if m.startswith('alert-blueprint-detail-')][:2],
          ['alert-blueprint-detail-definition-failed', ID])
    # Exceptions only.
    for label, cd in (('Checked', compdef(nsc('True', 'Checked'))),
                      ('NotChecked', compdef(nsc('Unknown', 'NotChecked', 'written on the next Update'))),
                      ('absent (an older core-provider)', compdef()),
                      ('another reason on the condition', compdef(nsc('False', 'SomethingElse', 'x'))),
                      ('TypeCheckFailed with status True', compdef(nsc('True', 'TypeCheckFailed', 'x')))):
        mounted, w = page(cd)
        check(f'{label}: nothing mounted, nothing drawn', (ID in mounted, w), (False, None))
    print('ok: blueprint type-check warning' if not bad else f'{len(bad)} failure(s)')
    return len(bad)


if __name__ == '__main__':
    sys.exit(min(main(), 125))
