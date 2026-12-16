#!/usr/bin/env python3
"""The composition detail upgrade signal's widgets (DET-2), over the chart's OWN jq.

The page mounts the upgrade card only when composition-detail says `upgrade.behind`. The card's text is chosen by the definition's upgrade
policy (and whether an upgrade is already asked for); the action, a merge-patch of krateo.io/upgrade-to-version to the latest version, is
there only under a Manual policy with the approval not yet given. A control re-runs the page expression with the flag forced on and requires the
card to appear, so the not-behind cases are known to look at the flag.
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
REPO = os.path.dirname(HERE)
CHART = os.path.join(REPO, 'helm', 'compositions-page')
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
    return [d for d in yaml.safe_load_all(out) if d]


def program(docs, kind, name, path):
    doc = next(d for d in docs if d.get('kind') == kind and d['metadata']['name'] == name)
    expr = next(t['expression'] for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == path)
    return expr.strip().removeprefix('${').removesuffix('}').strip()


def run(prog, data):
    proc = subprocess.run([JQ, '-c', prog], input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f'jq failed: {proc.stderr.strip()}')
    return json.loads(proc.stdout)



def main():
    docs = render()
    bad = 0

    def check(what, got, want):
        nonlocal bad
        if got != want:
            bad += 1
            print(f'FAIL {what}: got {got!r}, want {want!r}')
    page = program(docs, 'Flex', 'page-composition-detail', 'items')
    base = {'placement': {'show': False}, 'access': {'visible': False}}
    up = lambda **k: dict(base, upgrade=dict({'installed': '1.3.0', 'target': '1.4.0', 'policy': 'Manual', 'approved': False, 'mayApprove': True, 'moves': 3, 'behind': True, 'cd': {'apiVersion': 'core.krateo.io/v1alpha1', 'resource': 'compositiondefinitions', 'name': 'bp', 'namespace': 'ns'}}, **k))  # noqa: E731
    ids = lambda data: [i['resourceRefId'] for i in run(page, data)]  # noqa: E731
    check('page: behind, the card follows the status row', ids(up()), ['composition-detail-page-header', 'composition-detail-status-row', 'composition-detail-upgrade', 'composition-detail-tabs'])
    check('page: not behind, no card', 'composition-detail-upgrade' in ids(up(behind=False)), False)
    check('page: no upgrade object (catalog unread), no card', 'composition-detail-upgrade' in ids(base), False)
    card_items = program(docs, 'Card', 'card-composition-detail-upgrade', 'items')
    cids = lambda data: [i['resourceRefId'] for i in run(card_items, data)]  # noqa: E731
    check('card: Manual with nothing pending carries the action', cids(up()), ['composition-detail-upgrade-text', 'composition-detail-upgrade-button'])
    check('card: Automatic says so and has no action', cids(up(policy='Automatic')), ['composition-detail-upgrade-text'])
    check('card: Paused says so and has no action', cids(up(policy='Paused')), ['composition-detail-upgrade-text'])
    check('card: already approved, no second action', cids(up(approved=True)), ['composition-detail-upgrade-text'])
    check('card: no policy known (an older core-provider is Automatic) has no action', cids(up(policy='')), ['composition-detail-upgrade-text'])
    check('card title carries the version it serves', run(program(docs, 'Card', 'card-composition-detail-upgrade', 'titleParams'), up()), {'target': '1.4.0'})
    key = lambda data: run(program(docs, 'Paragraph', 'composition-detail-upgrade-text', 'textKey'), data)  # noqa: E731
    check('text by policy', [key(up()), key(up(policy='Automatic')), key(up(policy='Paused')), key(up(approved=True))],
          ['app.compositions.upgrade.manual-counted', 'app.compositions.upgrade.automatic', 'app.compositions.upgrade.paused', 'app.compositions.upgrade.approved'])
    check('text: a Manual approval with nothing counted (a failed or empty read) says no number', (key(up(moves=0)), key(dict(base, upgrade={'policy': 'Manual', 'behind': True}))), ('app.compositions.upgrade.manual',) * 2)
    check('text params carry the count', run(program(docs, 'Paragraph', 'composition-detail-upgrade-text', 'textParams'), up()), {'installed': '1.3.0', 'target': '1.4.0', 'count': 3})
    # ONE PRIMARY PER PAGE: while the approval waits for a caller who can give it, the header's buttons are outlined; otherwise nothing changes.
    def btype(name, data, rollout_open=False):
        return run(program(docs, 'Button', name, 'type'), dict(data, rollout={'address': {'open': rollout_open}}))
    names = ('composition-detail-edit', 'composition-detail-access-open', 'composition-detail-access-open-default')
    check('header: an approval is waiting and may be given, every header button is outlined', [btype(n, up(), True) for n in names], ['default'] * 3)
    check('control: nothing waits (approved, Automatic, not behind), Edit values / Open stay the primary', [btype(n, up(approved=True), True) for n in names[1:]] + [btype(names[0], up(policy='Automatic'))], ['primary', 'primary', 'primary'])
    check('control: a caller who may not approve keeps Edit values as the one primary (the approve button is disabled)', btype(names[0], up(mayApprove=False)), 'primary')
    check('control: an evaluated-unknown gate still counts as waiting (the button is enabled)', btype(names[0], up(mayApprove=None)), 'default')
    check('control: no open address and nothing waiting, Edit values is primary', btype(names[0], up(behind=False)), 'primary')
    act = run(program(docs, 'Button', 'composition-detail-upgrade-button', 'actions'), up())['rest'][0]
    check('button: merge-patches the annotation to the version the definition serves', (act['payload'], act['headers']),
          ({'metadata': {'annotations': {'krateo.io/upgrade-to-version': '1.4.0'}}}, ['Content-Type: application/merge-patch+json']))
    btn = next(d for d in docs if d.get('kind') == 'Button' and d['metadata']['name'] == 'composition-detail-upgrade-button')
    tpl = btn['spec']['resourcesRefsTemplate'][0]['template']
    check('button: the target is the DEFINITION (core-provider reads the annotation there), verb PATCH', (tpl['verb'], tpl['resource'], tpl['apiVersion']), ('PATCH', '${ .upgrade.cd.resource }', '${ .upgrade.cd.apiVersion }'))
    # THE GUARDS: the approval moves every composition of the blueprint.
    check('card: a caller who may not patch the definition sees the reason above a disabled button', cids(up(mayApprove=False)), ['composition-detail-upgrade-text', 'composition-detail-upgrade-denied', 'composition-detail-upgrade-button'])
    check('card: a caller who may, or whose gate could not be evaluated (null), sees no reason', (cids(up(mayApprove=True)), cids(up(mayApprove=None))), (['composition-detail-upgrade-text', 'composition-detail-upgrade-button'],) * 2)
    dis = lambda data: run(program(docs, 'Button', 'composition-detail-upgrade-button', 'disabled'), data)  # noqa: E731
    check('button: disabled only on an explicit no from the access review', (dis(up(mayApprove=False)), dis(up(mayApprove=True)), dis(up(mayApprove=None))), (True, False, False))
    conf = run(program(docs, 'Button', 'composition-detail-upgrade-button', 'actions'), up())['rest'][0]['confirmation']
    check('confirmation: the blueprint is typed, and the dialog names it, the version and how many move',
          (conf['typeToConfirm'], conf['titleParams'], conf['messageParams']), ({'value': 'bp'}, {'blueprint': 'bp', 'target': '1.4.0'}, {'blueprint': 'bp', 'target': '1.4.0', 'count': 3}))
    check('confirmation: the words are catalog keys', (conf['titleKey'], conf['messageKey'], conf['okLabelKey']),
          ('app.compositions.upgrade.confirm-title', 'app.compositions.upgrade.confirm-message', 'app.compositions.upgrade.confirm-ok'))
    forced = ids(dict(up(behind=False), upgrade={'behind': True}))
    check('control: with the flag forced on the card does appear', 'composition-detail-upgrade' in forced, True)
    row_expr = program(docs, 'Row', 'composition-detail-architecture-row', 'items')
    managed = lambda *r: {'detail': {'metadata': {'name': 'x'}, 'status': {'managed': list(r)}}}  # noqa: E731
    pick = lambda d: [i['resourceRefId'] for i in run(row_expr, d)]  # noqa: E731
    check('row: with the architecture ConfigMap, the Topology card; without it nothing (the graph is a later change, drawn only from a topology or real references)', (pick(managed({'resource': 'configmaps', 'name': 'x-architecture'})), pick(managed({'resource': 'services', 'name': 'a'}))),
          (['card-composition-detail-architecture'], []))
    print(f'composition upgrade: {bad} failure(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
