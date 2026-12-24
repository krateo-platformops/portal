#!/usr/bin/env python3
"""The composition detail header's actions (approved redesign, step 2), over the rendered chart.

  - the row holds Ask Agentiko, "Sync now" (a secondary write, test-composition-sync-now.py) and the menu;
  - View blueprint (a secondary button), View cluster (a remote composition only), Refresh, Pause and
    Delete live under the "More actions" Dropdown, in that order;
  - there is no re-read ("Refresh") button: "Sync now" is a different action, it asks the controller to reconcile.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import json
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.path.join(os.path.dirname(HERE), 'helm', 'compositions-page')
JQ = os.environ.get('JQ', 'jq')


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        chart = os.path.join(copy, 'Chart.yaml')
        with open(chart, encoding='utf-8') as handle:
            text = handle.read().replace('CHART_VERSION', '0.0.0')
        with open(chart, 'w', encoding='utf-8') as handle:
            handle.write(text)
        out = subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(out) if d}


def main():
    docs = render()
    bad = 0

    def check(what, got, want):
        nonlocal bad
        if got != want:
            bad += 1
            print(f'FAIL {what}: got {got!r}, want {want!r}')

    row = docs[('Flex', 'composition-detail-actions')]['spec']['widgetData']['items']
    check('row order', [i['resourceRefId'] for i in row],
          ['composition-detail-diagnose', 'composition-detail-sync-now', 'composition-detail-more'])
    _t = next(t['expression'] for t in docs[('Flex', 'composition-detail-actions')]['spec']['widgetDataTemplate'] if t['forPath'] == 'items').strip().removeprefix('${').removesuffix('}').strip()
    _got = json.loads(subprocess.run(_jqprog.argv(JQ, _t), input=json.dumps({'rollout': {'address': {'open': False}}}), capture_output=True, text=True, check=True).stdout)
    check('the templated row (what is drawn) names no Refresh either', [i['resourceRefId'] for i in _got], ['composition-detail-diagnose', 'composition-detail-sync-now', 'composition-detail-more'])
    check('no Refresh button: the page is pushed live, a re-read has no job', ('Button', 'composition-detail-sync') in docs, False)
    more = docs[('Dropdown', 'composition-detail-more')]
    menu = more['spec']['widgetData']
    check('menu items', [i['resourceRefId'] for i in menu['items']],
          ['composition-detail-blueprint', 'composition-detail-pin', 'composition-detail-share', 'composition-detail-support', 'composition-detail-pause', 'composition-detail-delete'])
    check('menu name', menu['ariaLabel'], 'More actions')
    expr = next(t['expression'] for t in more['spec']['widgetDataTemplate'] if t['forPath'] == 'items').strip().removeprefix('${').removesuffix('}').strip()
    expr_items = expr
    for label, cluster, want in [
        ('this platform', {'name': 'This platform', 'hub': True}, []),
        ('no cluster', {}, []),
        ('a remote cluster', {'name': 'prod-eu', 'hub': False}, ['composition-detail-cluster']),
    ]:
        got = json.loads(subprocess.run(_jqprog.argv(JQ, expr), input=json.dumps({'cluster': dict(cluster, openable=True), 'blueprintOpenable': True}), capture_output=True, text=True, check=True).stdout)
        check(f'menu, {label}', [i['resourceRefId'] for i in got],
              ['composition-detail-blueprint'] + want + ['composition-detail-pin', 'composition-detail-share', 'composition-detail-support', 'composition-detail-pause', 'composition-detail-delete'])
    # DET-1: a caller who cannot open the blueprint or the cluster page gets no entry for it (their name is plain text in the Metadata card).
    got = json.loads(subprocess.run(_jqprog.argv(JQ, expr), input=json.dumps({'cluster': {'name': 'prod-eu', 'hub': False, 'openable': False}, 'blueprintOpenable': False}), capture_output=True, text=True, check=True).stdout)
    check('menu, nothing the caller can open', [i['resourceRefId'] for i in got], ['composition-detail-pin', 'composition-detail-share', 'composition-detail-support', 'composition-detail-pause', 'composition-detail-delete'])
    declared = {r['id'] for r in more['spec']['resourcesRefs']['items']}
    check('every menu item is declared', declared >= {'composition-detail-blueprint', 'composition-detail-cluster',
                                                       'composition-detail-support', 'composition-detail-pause', 'composition-detail-delete'}, True)
    # "Raise a support request" sits between Pin and Pause. It is LEFT OUT only when the cluster does not serve the ZendeskRequest kind (`support.served` is false: no
    # service desk installed); a caller who may not open the Raise a request page keeps the entry, greyed with the reason (below); no answer at all keeps it too.
    for label, support, present in [('service desk served', {'served': True, 'allowed': True}, True), ('service desk not installed', {'served': False, 'allowed': None}, False),
                                    ('may not raise requests: the entry stays, greyed', {'served': True, 'allowed': False}, True), ('no answer about the service desk', None, True)]:
        data = {'blueprintOpenable': True} if support is None else {'blueprintOpenable': True, 'support': support}
        got = json.loads(subprocess.run([JQ, '-c', expr_items], input=json.dumps(data), capture_output=True, text=True, check=True).stdout)
        check(f'menu, {label}', [i['resourceRefId'] for i in got],
              ['composition-detail-blueprint', 'composition-detail-pin', 'composition-detail-share'] + (['composition-detail-support'] if present else []) + ['composition-detail-pause', 'composition-detail-delete'])
    support = docs[('Button', 'composition-detail-support')]['spec']
    sup_t = {t['forPath']: t['expression'].strip().removeprefix('${').removesuffix('}').strip() for t in support['widgetDataTemplate']}
    for label, data, disabled, reason_key in [('refused', {'support': {'allowed': False}}, True, 'app.compositions.detail.raise-request-denied'),
                                             ('allowed', {'support': {'allowed': True}}, False, ''), ('no answer', {}, False, '')]:
        out = {k: json.loads(subprocess.run([JQ, '-c', sup_t[k]], input=json.dumps(data), capture_output=True, text=True, check=True).stdout) for k in ('disabled', 'disabledReasonKey')}
        check(f'support entry, {label}: locked, and why', (out['disabled'], out['disabledReasonKey']), (disabled, reason_key))
    check('support entry carries the sentence for a refusal', bool(support['widgetData'].get('disabledReason')), True)

    buttons = {name: docs[('Button', name)]['spec']['widgetData'] for name in
               ['composition-detail-blueprint', 'composition-detail-diagnose', 'composition-detail-edit']}
    check('one primary, and it is Edit values (on the Values card)', [(n, b['label']) for n, b in buttons.items() if b.get('type') == 'primary'],
          [('composition-detail-edit', 'Edit values')])
    check('View blueprint is a secondary button', (buttons['composition-detail-blueprint']['label'], buttons['composition-detail-blueprint']['type']), ('View blueprint', 'default'))
    cluster = docs[('Button', 'composition-detail-cluster')]['spec']['widgetData']
    check('View cluster is a secondary button', (cluster['label'], cluster['type']), ('View cluster', 'default'))

    check('the blueprint label is static', [t['forPath'] for t in docs[('Button', 'composition-detail-blueprint')]['spec']['widgetDataTemplate']], ['actions'])

    tmpl = docs[('Descriptions', 'descriptions-composition-detail-built-from')]['spec']['widgetDataTemplate']
    expr = next(t['expression'] for t in tmpl if t['forPath'] == 'items').strip().removeprefix('${').removesuffix('}').strip()
    data = {'detail': {'metadata': {'uid': 'u', 'labels': {'krateo.io/composition-installed-version': 'v0-3-706'}}, 'status': {'helmChartVersion': '1.8.83'}}, 'builtFrom': {'installed': '1.8.83'}}
    got = json.loads(subprocess.run(_jqprog.argv(JQ, expr), input=json.dumps(data), capture_output=True, text=True, check=True).stdout)
    check('the Built from card says the installed version', [i['value'] for i in got if i['label'] == 'Version'], ['1.8.83'])

    # Pause asks first (it stops reconciling); Resume does not. The words are the rest action's own
    # `confirmation`, and the composition is named in the Alert's item.
    pause = docs[('Button', 'composition-detail-pause')]['spec']
    expr = next(t['expression'] for t in pause['widgetDataTemplate'] if t['forPath'] == 'actions').strip().removeprefix('${').removesuffix('}').strip()

    def action_for(annotations):
        data = {'detail': {'metadata': {'name': 'orders-api', 'namespace': 'team-alpha', 'annotations': annotations}}}
        out = subprocess.run(_jqprog.argv(JQ, expr), input=json.dumps(data), capture_output=True, text=True, check=True).stdout
        return json.loads(out)['rest'][0]

    pausing = action_for({})
    conf = pausing.get('confirmation', {})
    check('Pause asks first', (conf.get('okLabel'), 'stops reconciling' in conf.get('message', '')), ('Pause reconciling', True))
    check('Pause confirmation is keyed', sorted(k for k in conf if k.endswith('Key')), ['messageKey', 'okLabelKey', 'titleKey'])
    check('Pause names the composition', conf.get('alert', {}).get('items'), [{'label': 'orders-api \u00b7 team-alpha'}])
    check('Pause still sets the annotation', pausing['payload']['metadata']['annotations'], {'krateo.io/paused': 'true'})
    resuming = action_for({'krateo.io/paused': 'true'})
    # Resume is the safe direction, so it has no warning list; but the engine's gate asks for every write, so its dialog says in words what resuming does
    # (a Resume without words read "Confirm write / Update <name> in <ns>").
    check('Resume says what it does, without a warning list', (sorted(k for k in resuming.get('confirmation', {}) if k.endswith('Key')), 'alert' in resuming.get('confirmation', {})),
          (['messageKey', 'okLabelKey', 'titleKey'], False))
    check('Resume still clears the annotation', resuming['payload']['metadata']['annotations'], {'krateo.io/paused': 'false'})
    check('static fallback asks too', 'confirmation' in pause['widgetData']['actions']['rest'][0], True)

    print(f'composition header actions: {bad} failure(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
