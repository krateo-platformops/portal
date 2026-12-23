#!/usr/bin/env python3
"""The chart-images warning on the blueprint page (core-provider #819, ChartImagesRecorded).

core-provider records the container images a blueprint's chart deploys and says so in the CompositionDefinition
condition ChartImagesRecorded: Recorded (True), TooManyImages (False), NotRendered (Unknown). It does NOT affect
Ready. The blueprint page draws ONE warning under the header for False/TooManyImages and Unknown/NotRendered only,
with the condition's message verbatim, the portal's title and core-provider's own action as the body (the generated
cdReasonAction, one source). Recorded, no condition (an older core-provider), an unknown reason and a status that
does not belong to the reason draw nothing: exceptions only.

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
ID = 'alert-blueprint-detail-chart-images'
TYPE_CHECK_ID = 'alert-blueprint-detail-type-check'
TITLE = "This blueprint's images are not recorded"
# Message shapes from core-provider #820 (draft, 4d4dad1f), passed through untouched: TooManyImages is a fixed sentence,
# NotRendered is the render error itself (free text, never pattern-matched here), Recorded names a count and a manifest digest.
MESSAGES = {
    'TooManyImages': 'the chart renders 311 distinct images at its default values, over the fixed cap of 256: nothing is recorded, status.chartImages is absent (a truncated list would be read as complete)',
    'NotRendered': 'template: krateo-selfservice/templates/deploy.yaml:12:3: executing "krateo-selfservice/templates/deploy.yaml" at <.Values.image.name>: nil pointer evaluating interface {}.name',
}
RECORDED = "12 distinct image(s) recorded from the chart's default values, chart manifest sha256:" + 'ab' * 32


def upstream_action(status, reason):
    """core-provider's action for ChartImagesRecorded/<status>/<reason>, from the JSON at the generator's pin."""
    doc = gen.load_tables()[gen.CD]
    return next(e['action'] for e in doc['reasons']
                if (e['condition'], e['status'], e['reason']) == ('ChartImagesRecorded', status, reason))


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


def cir(status, reason, message=''):
    return {'type': 'ChartImagesRecorded', 'status': status, 'reason': reason, 'message': message}


def main():
    docs = render(CHART)
    bad = []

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

    check('the chart carries the Alert', alert is not None, True)
    if alert is None:
        return 1
    flex = docs[('Flex', 'page-blueprint-detail')]
    check('the page lists the Alert in resourcesRefs',
          any(r['id'] == ID and r['resource'] == 'alerts' for r in flex['spec']['resourcesRefs']['items']), True)
    for status, reason in (('False', 'TooManyImages'), ('Unknown', 'NotRendered')):
        mounted, w = page(compdef(cir(status, reason, MESSAGES[reason])))
        check(f'{reason}/{status}: mounted under the header', mounted[:2], ['blueprint-detail-page-header', ID])
        check(f'{reason}/{status}: a warning with the message verbatim, the reason as its tag and the generated action',
              (w['type'], w['title'], w['description'], w['tag'], w['details'], w['showIcon']),
              ('warning', TITLE, upstream_action(status, reason), reason, MESSAGES[reason], True))
    # Order: after the type-check alert, before the defaults notice; beside a failed Ready.
    both = compdef(cir('False', 'TooManyImages', MESSAGES['TooManyImages']),
                   {'type': 'NumberOrStringPolicyChecked', 'status': 'False', 'reason': 'TypeCheckFailed', 'message': 'x'})
    both['status']['conditions'][0] = {'type': 'Ready', 'status': 'False', 'reason': 'Unavailable', 'message': 'x'}
    both['status']['schemaDefaults'] = {'rows': [{'path': 'a', 'form': '1', 'chart': '2'}]}
    mounted, _ = page(both)
    order = [m for m in mounted if m.startswith('alert-blueprint-detail-')]
    check('mount order: failed, type-check, chart-images, then the defaults notice (when there is one)',
          order[:3], ['alert-blueprint-detail-definition-failed', TYPE_CHECK_ID, ID])
    check('chart-images is before the grid', mounted.index(ID) < mounted.index('blueprint-detail-grid'), True)
    if len(order) > 3:
        check('the defaults notice comes after chart-images', order[3].startswith('alert-blueprint-detail-defaults'), True)
    # Exceptions only.
    for label, cd in (('Recorded', compdef(cir('True', 'Recorded', RECORDED))),
                      ('absent (an older core-provider)', compdef()),
                      ('TooManyImages with status Unknown', compdef(cir('Unknown', 'TooManyImages', 'x'))),
                      ('NotRendered with status False', compdef(cir('False', 'NotRendered', 'x'))),
                      ('an unknown reason', compdef(cir('False', 'SomethingElse', 'x'))),
                      ('TooManyImages with status True', compdef(cir('True', 'TooManyImages', 'x')))):
        mounted, w = page(cd)
        check(f'{label}: nothing mounted, nothing drawn', (ID in mounted, w), (False, None))
    print('ok: blueprint chart-images warning' if not bad else f'{len(bad)} failure(s)')
    return len(bad)


if __name__ == '__main__':
    sys.exit(min(main(), 125))
