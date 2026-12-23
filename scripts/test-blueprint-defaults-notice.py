#!/usr/bin/env python3
"""A blueprint's form defaults against its chart's values (core-provider 2.13.137, portal#576).

core-provider writes the CompositionDefinition's status.schemaDefaults
    { differ: [{path, schema?, values?, kind}] (sorted, at most 10), dropped }
only when the form's schema defaults and the chart's values differ. The blueprint page shows ONE neutral
notice under the header: title "Form defaults differ from the chart's values", core-provider's action
sentence, and the fields as the Alert's own `rows` (frontend 1.8.125): open for 3 or fewer, otherwise
under a `rowsFold` disclosure "Show the N fields".
Approved mockup: https://claude.ai/artifact/WmME7NoHKtz4LE78EVPk35.

This runs, over the chart as rendered, blueprint-detail's filter, the page's mounted items and the Alert, with the widgetDataTemplate expressions as they ship:
  absent            no schemaDefaults key: nothing mounted, nothing drawn
  one row per kind  the three row wordings
  JSON values       false, 3, {"a":1}, "text" shown as JSON (strings quoted), never [object Object]
  3 rows            open, no rowsFold; 4 and more folded, the label counts differ + dropped
  dropped           "+N more" as the last row, only when above 0
  action            the sentence is the generated table's (core-provider's JSON via the portal chart),
                    not a string written in the blueprints chart
rowsFold is an optional object: snowplow ASSIGNS what a widgetDataTemplate expression yields (null stays null,
jq `empty` becomes ""), so it cannot be omitted conditionally. The page mounts one of two Alerts: the open one
(no rowsFold template entry) or the -folded one. The resolved widget has NO rowsFold key at 3 or fewer.
Controls: the Alert's description is also checked against the table with its entry removed (the page then
says nothing instead of a stale sentence), and a chart that does not carry the notice fails every case.
BLUEPRINTS_CHART=<dir> runs it against another checkout of the chart (the failing control).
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

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CHART = os.environ.get('BLUEPRINTS_CHART') or os.path.join(ROOT, 'helm', 'blueprints-page')
PORTAL_ACTIONS = os.path.join(ROOT, 'helm', 'portal', 'templates', '_reason-actions.tpl')
JQ = os.environ.get('JQ', 'jq')

DIFFER = {'path': 'replicaCount', 'schema': 1, 'values': 2, 'kind': 'valueDiffers'}
NOVALUE = {'path': 'ingress.enabled', 'schema': False, 'kind': 'schemaDefaultWithoutValuesKey'}
INVALID = {'path': 'image.pullPolicy', 'values': 'Sometimes', 'kind': 'valuesValueInvalid'}


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', chart, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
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


def compdef(schema_defaults):
    status = {'apiVersion': 'composition.krateo.io/v2-0-0', 'kind': 'Shop', 'resource': 'shops',
              'conditions': [{'type': 'Ready', 'status': 'True', 'reason': 'Available'}]}
    if schema_defaults is not None:
        status['schemaDefaults'] = schema_defaults
    return {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition',
            'metadata': {'name': 'shop', 'namespace': 'krateo-system', 'creationTimestamp': '2026-11-23T00:00:00Z'},
            'spec': {'chart': {'repo': 'shop', 'version': '2.0.0'}}, 'status': status}


def generated_action():
    """The SchemaDefaultsDiffer sentence as the portal chart's generated table holds it."""
    with open(PORTAL_ACTIONS, encoding='utf-8') as fh:
        text = fh.read()
    body = text.split('{{- define "portal.reasonActionsDefs" -}}', 1)[1].rsplit('{{- end -}}', 1)[0]
    prog = body + ' {type: "SchemaDefaultsMatchValues", status: "False", reason: "SchemaDefaultsDiffer"} | cdReasonAction | .action'
    return jq(prog, None)


def main():
    docs = render(CHART)
    ra = docs[('RESTAction', 'blueprint-detail')]['spec']['filter']
    page_items = expr(docs[('Flex', 'page-blueprint-detail')], 'items')
    alert = docs[('Alert', 'alert-blueprint-detail-defaults')]
    alert_folded = docs.get(('Alert', 'alert-blueprint-detail-defaults-folded'))
    want_action = generated_action()
    bad = []

    def check(label, got, want):
        if got != want:
            bad.append(label)
            print(f'FAIL {label}:\n  got  {got!r}\n  want {want!r}')

    def page(sd, prog=ra):
        out = jq(prog, {'name': 'shop', 'namespace': 'krateo-system', 'compdef': compdef(sd),
                        'catalog': {'entries': {}}, 'comps': {'items': []}})
        mounted = [i['resourceRefId'] for i in jq(page_items, out)]
        # the Alert the page mounts, resolved as snowplow does: static widgetData, then every
        # widgetDataTemplate entry ASSIGNED (a path is set to whatever its expression yields, null included),
        # so a key that must be absent has to have no template entry at all.
        shown = [docs[('Alert', m)] for m in mounted if m.startswith('alert-blueprint-detail-defaults')]
        alert_wd = {}
        if shown:
            alert_wd = dict(shown[0]['spec']['widgetData'])
            for t in shown[0]['spec']['widgetDataTemplate']:
                alert_wd[t['forPath']] = jq(expr(shown[0], t['forPath']), out)
        else:
            alert_wd = {t['forPath']: jq(expr(alert, t['forPath']), out) for t in alert['spec']['widgetDataTemplate']}
        return out, mounted, alert_wd, None

    check('the generated action is a sentence about the file to change', want_action.startswith('Align values.schema.json'), True)
    ID = 'alert-blueprint-detail-defaults'
    IDF = 'alert-blueprint-detail-defaults-folded'
    TITLE = "Form defaults differ from the chart's values"

    def fold(al):
        return al.get('rowsFold', 'NO KEY')

    NOFOLD = 'NO KEY'

    # absent: nothing
    out, mounted, al, _ = page(None)
    check('absent: the key is null', out.get('schemaDefaults'), None)
    check('absent: no notice is mounted', (ID in mounted, IDF in mounted), (False, False))
    check('absent: the page keeps its header and grid', mounted, ['blueprint-detail-page-header', 'card-blueprint-detail-verdict', 'blueprint-detail-grid'])
    check('absent: the Alert draws nothing', (al['title'], al['rows'], al['description']), ('', [], ''))
    out, mounted, _, _ = page({'differ': [], 'dropped': 0})
    check('present but empty (nothing differs, nothing dropped): nothing', (out.get('schemaDefaults'), ID in mounted or IDF in mounted), (None, False))

    # one row of each kind
    for label, row, line in (
            ('valueDiffers', DIFFER, 'replicaCount: form 1 · chart 2'),
            ('schemaDefaultWithoutValuesKey', NOVALUE, 'ingress.enabled: form default false · no chart value'),
            ('valuesValueInvalid', INVALID, 'image.pullPolicy: chart value "Sometimes" isn\'t valid for the form')):
        out, mounted, al, _ = page({'differ': [row], 'dropped': 0})
        check(f'{label}: mounted between the header and the grid', mounted, ['blueprint-detail-page-header', ID, 'card-blueprint-detail-verdict', 'blueprint-detail-grid'])
        check(f'{label}: the row, inside the Alert', al['rows'], [line])
        check(f'{label}: neutral title and the generated action', (al['title'], al['description']), (TITLE, want_action))
        check(f'{label}: open, no rowsFold key (not null)', fold(al), NOFOLD)
    wd = alert['spec']['widgetData']
    check('the Alert is the neutral info notice with its icon, rows in monospace', (wd['type'], wd['showIcon'], wd['rowsMonospace']), ('info', True, True))
    check('no Flex or Collapse beside the Alert', [k for k in docs if k[1] in ('blueprint-detail-defaults', 'collapse-blueprint-detail-defaults')], [])
    check('the page mounts the Alert directly', 'alerts' in docs[('Flex', 'page-blueprint-detail')]['spec']['widgetData']['allowedResources'], True)

    # JSON values, never [object Object]
    for value, shown in ((False, 'false'), (3, '3'), ({'a': 1}, '{"a":1}'), ('text', '"text"'), (None, 'null'), ([1, 'x'], '[1,"x"]')):
        _, _, al, _ = page({'differ': [{'path': 'p', 'schema': value, 'values': value, 'kind': 'valueDiffers'}], 'dropped': 0})
        check(f'JSON value {value!r}', al['rows'], [f'p: form {shown} · chart {shown}'])

    # open at 3, folded above
    three = [{'path': f'a.{i}', 'schema': i, 'values': i + 1, 'kind': 'valueDiffers'} for i in range(3)]
    _, _, al, _ = page({'differ': three, 'dropped': 0})
    check('3 rows: open, no rowsFold key', (fold(al), len(al['rows'])), (NOFOLD, 3))
    four = three + [{'path': 'a.3', 'schema': 3, 'values': 4, 'kind': 'valueDiffers'}]
    _, m4, al, _ = page({'differ': four, 'dropped': 0})
    check('4 rows: folded, the label counts them', (fold(al), len(al['rows'])), ({'label': 'Show the 4 fields'}, 4))
    check('4 rows: the folded Alert is the one mounted', [i for i in m4 if i.startswith(ID)], [IDF])
    check('3 rows: the open Alert is the one mounted', [i for i in page({'differ': three, 'dropped': 0})[1] if i.startswith(ID)], [ID])
    check('the open Alert has no rowsFold template entry', [t['forPath'] for t in alert['spec']['widgetDataTemplate']], ['title', 'description', 'rows'])
    check('the folded Alert sets rowsFold', alert_folded is not None and 'rowsFold' in [t['forPath'] for t in alert_folded['spec']['widgetDataTemplate']], True)
    _, _, al, _ = page({'differ': three[:2], 'dropped': 2})
    check('2 listed + 2 dropped = 4: folded on the total, "+2 more" last', (fold(al), al['rows'][-1], len(al['rows'])),
          ({'label': 'Show the 4 fields'}, '+2 more', 3))
    ten = [{'path': f'p.{i:02d}', 'schema': i, 'values': i + 1, 'kind': 'valueDiffers'} for i in range(10)]
    _, _, al, _ = page({'differ': ten, 'dropped': 4})
    check('10 + 4 dropped: "Show the 14 fields", ten rows then "+4 more"', (fold(al), len(al['rows']), al['rows'][-1]), ({'label': 'Show the 14 fields'}, 11, '+4 more'))
    _, _, al, _ = page({'differ': ten, 'dropped': 0})
    check('dropped 0: no "+N more"', ('more' in al['rows'][-1], len(al['rows'])), (False, 10))
    _, _, al, _ = page({'differ': [DIFFER], 'dropped': 1})
    check('1 listed + 1 dropped: 2 fields, open, "+1 more"', (fold(al), al['rows']), (NOFOLD, ['replicaCount: form 1 · chart 2', '+1 more']))

    # the action comes from the table: with the entry gone, the chart has no sentence of its own
    entry = ra.replace('"SchemaDefaultsDiffer": {"action": ', '"SchemaDefaultsDifferGone": {"action": ', 1)
    if entry == ra:
        bad.append('control')
        print('FAIL control: the SchemaDefaultsDiffer entry is not in blueprint-detail\'s filter')
    else:
        _, _, al, _ = page({'differ': [DIFFER], 'dropped': 0}, entry)
        check('control: without the table entry the sentence is empty, not a stale one', al['description'], '')

    print(f'blueprint defaults notice: {len(bad)} failure(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
