#!/usr/bin/env python3
"""The composition detail upgrade signal's widgets (DET-2), over the chart's OWN jq.

The Built from card (right column of the page) mounts the upgrade card only when composition-detail says `upgrade.behind`. The card's text is chosen by the definition's upgrade
policy (and whether an upgrade is already asked for); the action, a merge-patch of krateo.io/upgrade-to-version to the latest version, is
there only under a Manual policy with the approval not yet given. A control re-runs the page expression with the flag forced on and requires the
card to appear, so the not-behind cases are known to look at the flag.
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
    proc = subprocess.run(_jqprog.argv(JQ, prog), input=json.dumps(data), capture_output=True, text=True, check=False)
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
    page = program(docs, 'Card', 'card-composition-detail-built-from', 'items')
    base = {'placement': {'show': False}, 'access': {'visible': False}}
    up = lambda **k: dict(base, upgrade=dict({'installed': '1.3.0', 'target': '1.4.0', 'served': 'v1-4-0', 'definition': 'ready', 'resourceVersion': '91', 'policy': 'Manual', 'approved': False, 'mayApprove': True, 'moves': 3, 'behind': True, 'cd': {'apiVersion': 'core.krateo.io/v1alpha1', 'resource': 'compositiondefinitions', 'name': 'bp', 'namespace': 'ns'}}, **k))  # noqa: E731
    ids = lambda data: [i['resourceRefId'] for i in run(page, data)]  # noqa: E731
    check('page: behind, the card leads the Built from card', ids(up()), ['composition-detail-upgrade', 'descriptions-composition-detail-built-from'])
    check('page: not behind, no card', 'composition-detail-upgrade' in ids(up(behind=False)), False)
    check('page: no upgrade object (catalog unread), no card', 'composition-detail-upgrade' in ids(base), False)
    card_items = program(docs, 'Card', 'card-composition-detail-upgrade', 'items')
    cids = lambda data: [i['resourceRefId'] for i in run(card_items, data)]  # noqa: E731
    CAPTION = 'composition-detail-upgrade-caption'
    ALERT = 'composition-detail-upgrade-alert'
    check('card: the alert leads; Manual with the approval ready adds only the caption under it (the approval is inside the alert)', cids(up()), [ALERT, CAPTION])
    acts = program(docs, 'Alert', ALERT, 'actions')
    aids = lambda data: [i['resourceRefId'] for i in run(acts, data)]  # noqa: E731
    check('alert buttons: Review the update beside the primary approval when the blueprint may be opened, the approval alone when not',
          (aids(dict(up(), blueprintOpenable=True)), aids(dict(up(), blueprintOpenable=False))),
          (['composition-detail-upgrade-review', 'composition-detail-upgrade-button'], ['composition-detail-upgrade-button']))
    check('alert: no buttons for Automatic, Paused, approved, no policy, or a definition that is not ready', [aids(up(policy='Automatic')), aids(up(policy='Paused')), aids(up(approved=True)), aids(up(policy='')), aids(up(definition='problem'))], [[]] * 5)
    check('review button goes to the blueprint, and is secondary', (run(program(docs, 'Button', 'composition-detail-upgrade-review', 'actions'), {'blueprintHref': '/blueprints/web'})['navigate'][0]['path'], next(d for d in docs if d['metadata']['name'] == 'composition-detail-upgrade-review')['spec']['widgetData']['type']), ('/blueprints/web', 'default'))
    check('the alert is a warning with its own title and the version it serves', (next(d for d in docs if d['metadata']['name'] == ALERT)['spec']['widgetData']['type'], run(program(docs, 'Alert', ALERT, 'titleParams'), up())), ('warning', {'target': '1.4.0'}))
    key = lambda data: run(program(docs, 'Alert', ALERT, 'descriptionKey'), data)  # noqa: E731
    check('text by policy', [key(up()), key(up(policy='Automatic')), key(up(policy='Paused')), key(up(approved=True))],
          ['app.compositions.upgrade.manual-counted', 'app.compositions.upgrade.automatic', 'app.compositions.upgrade.paused', 'app.compositions.upgrade.approved'])
    check('text: a Manual approval with nothing counted (a failed or empty read) says no number', (key(up(moves=0)), key(dict(base, upgrade={'policy': 'Manual', 'behind': True}))), ('app.compositions.upgrade.manual',) * 2)
    check('text: the fleet could not be read -> no count in a Manual approval, no progress in an approved one (the counts are unknown, not zero)',
          (key(up(fleetRead=False)), key(up(approved=True, total=5, fleetRead=False)), key(up(approved=True, total=5, fleetRead=True)), key(up(approved=True, total=5))),
          ('app.compositions.upgrade.manual', 'app.compositions.upgrade.approved', 'app.compositions.upgrade.approved-progress', 'app.compositions.upgrade.approved-progress'))
    check('text params carry the count', run(program(docs, 'Alert', ALERT, 'descriptionParams'), up()), {'installed': '1.3.0', 'target': '1.4.0', 'count': 3, 'done': 0, 'total': 0})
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
    check('button: merge-patches the annotation to the version the definition serves, with the resourceVersion that was read', (act['payload'], act['headers']),
          ({'metadata': {'resourceVersion': '91', 'annotations': {'krateo.io/upgrade-to-version': 'v1-4-0'}}}, ['Content-Type: application/merge-patch+json']))
    check('button: the annotation is the SERVED version and never the chart version (a write of 1.4.0 is accepted and does nothing)', (act['payload']['metadata']['annotations']['krateo.io/upgrade-to-version'] != '1.4.0'), True)
    # The refusal sentences are NOT evaluated here: `response` exists only in the browser after the click, so the action carries errorMessageCases, plain data the browser picks from.
    act2 = run(program(docs, 'Button', 'composition-detail-upgrade-button', 'actions'), up())['rest'][0]
    check('button: the refusal sentences are catalog keys chosen by status in the browser (409 changed, 403 forbidden), the rest the general one',
          ([(c['status'], c['key']) for c in act2['errorMessageCases']], act2['errorMessageKey']),
          ([('409', 'app.compositions.upgrade.error-changed'), ('403', 'app.compositions.upgrade.error-forbidden')], 'app.compositions.upgrade.error-failed'))
    check('button: the rendered action holds no jq over `response` (it would be evaluated before any response exists)', '.response' in json.dumps(act2), False)
    btn = next(d for d in docs if d.get('kind') == 'Button' and d['metadata']['name'] == 'composition-detail-upgrade-button')
    tpl = btn['spec']['resourcesRefsTemplate'][0]['template']
    check('button: the target is the DEFINITION (core-provider reads the annotation there), verb PATCH', (tpl['verb'], tpl['resource'], tpl['apiVersion']), ('PATCH', '${ .upgrade.cd.resource }', '${ .upgrade.cd.apiVersion }'))
    # THE GUARDS: the approval moves every composition of the blueprint.
    check('card: a caller who may not patch the definition sees the reason under the alert (its approval button is disabled)', cids(up(mayApprove=False)), [ALERT, CAPTION, 'composition-detail-upgrade-denied'])
    check('card: a caller who may, or whose gate could not be evaluated (null), sees no reason', (cids(up(mayApprove=True)), cids(up(mayApprove=None))), ([ALERT, CAPTION],) * 2)
    dis = lambda data: run(program(docs, 'Button', 'composition-detail-upgrade-button', 'disabled'), data)  # noqa: E731
    check('button: disabled only on an explicit no from the access review', (dis(up(mayApprove=False)), dis(up(mayApprove=True)), dis(up(mayApprove=None))), (True, False, False))
    conf = run(program(docs, 'Button', 'composition-detail-upgrade-button', 'actions'), up())['rest'][0]['confirmation']
    check('confirmation: the blueprint is typed, and the dialog names it, the version and how many move',
          (conf['typeToConfirm'], conf['titleParams'], conf['messageParams']), ({'value': 'bp'}, {'blueprint': 'bp', 'target': '1.4.0'}, {'blueprint': 'bp', 'target': '1.4.0', 'count': 3}))
    unread = run(program(docs, 'Button', 'composition-detail-upgrade-button', 'actions'), up(fleetRead=False))['rest'][0]['confirmation']
    check('confirmation: the list of compositions could not be read, no number is named', (unread['messageKey'], '3' in unread['message']), ('app.compositions.upgrade.confirm-message-count-unknown', False))
    check('confirmation: the words are catalog keys', (conf['titleKey'], conf['messageKey'], conf['okLabelKey']),
          ('app.compositions.upgrade.confirm-title', 'app.compositions.upgrade.confirm-message', 'app.compositions.upgrade.confirm-ok'))
    # THE CAPTION under the approval: only where the approval button is (Manual, not yet approved, a ready definition); never after, never for other policies.
    check('caption: the target version is its parameter', run(program(docs, 'Paragraph', 'composition-detail-upgrade-caption', 'textParams'), up()), {'target': '1.4.0'})
    check('CONTROL caption: not with an approval already given, not for an Automatic or Paused policy, not while the definition is not ready',
          (cids(up(approved=True)), cids(up(policy='Automatic')), cids(up(policy='Paused')), cids(up(definition='preparing'))), ([ALERT], [ALERT], [ALERT], [ALERT, 'composition-detail-upgrade-waiting']))
    for st, want in (('preparing', [ALERT, 'composition-detail-upgrade-waiting']), ('problem', [ALERT, 'composition-detail-upgrade-waiting']), ('unknown', [ALERT, 'composition-detail-upgrade-waiting'])):
        check(f'card: the definition is {st}: no Approve button, one sentence instead', cids(up(definition=st)), want)
    wk = lambda st: run(program(docs, 'Paragraph', 'composition-detail-upgrade-waiting', 'textKey'), up(definition=st))  # noqa: E731
    check('waiting: preparing and problem are two different sentences', (wk('preparing'), wk('problem')), ('app.compositions.upgrade.preparing', 'app.compositions.upgrade.problem'))
    check('header: while the definition is not ready no approval is waiting, so Edit values keeps its primary', btype(names[0], up(definition='preparing')), 'primary')
    check('card: a blueprint with a problem offers Open blueprint (default), others do not',
          (cids(dict(up(definition='problem'), blueprintOpenable=True)), cids(dict(up(definition='problem'), blueprintOpenable=False)), cids(dict(up(definition='preparing'), blueprintOpenable=True))),
          ([ALERT, 'composition-detail-upgrade-waiting', 'composition-detail-upgrade-open-blueprint'], [ALERT, 'composition-detail-upgrade-waiting'], [ALERT, 'composition-detail-upgrade-waiting']))
    check('open blueprint: a default button, never primary', run(program(docs, 'Button', 'composition-detail-upgrade-open-blueprint', 'actions'), {'blueprintHref': '/blueprints/ns/bp'})['navigate'][0]['path'], '/blueprints/ns/bp')
    check('text: after the approval the count of compositions on the new version is said, never "upgraded"', (key(up(approved=True, total=4, onNew=3)), key(up(approved=True))), ('app.compositions.upgrade.approved-progress', 'app.compositions.upgrade.approved'))
    check('text: the progress params', run(program(docs, 'Alert', ALERT, 'descriptionParams'), up(approved=True, total=4, onNew=3))['done'], 3)
    forced = ids(dict(up(behind=False), upgrade={'behind': True}))
    check('control: with the flag forced on the card does appear', 'composition-detail-upgrade' in forced, True)
    row_expr = program(docs, 'Row', 'composition-detail-architecture-row', 'items')
    managed = lambda *r: {'detail': {'metadata': {'name': 'x'}, 'status': {'managed': list(r)}}}  # noqa: E731
    pick = lambda d: [i['resourceRefId'] for i in run(row_expr, d)]  # noqa: E731
    check('row: with the architecture ConfigMap, the Topology card; without it, nothing (no edgeless fallback)', (pick(managed({'resource': 'configmaps', 'name': 'x-architecture'})), pick(managed({'resource': 'services', 'name': 'a'}))),
          (['card-composition-detail-architecture'], []))
    print(f'composition upgrade: {bad} failure(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
