#!/usr/bin/env python3
"""The composition header's "Sync now" and its state (core-provider#965, 2.13.180), over the chart's OWN jq.

The state is computed once, in composition-detail (`.sync`, _sync-now.tpl); the button and the line beside it only read it. This runs the
rendered `syncNow` definition against compositions in every state the contract names and pins what each one says:

  requested  the annotation is set and status.lastReconcileRequest is not it (or is absent)
  synced     the echo equals the annotation and Synced is not False
  failed     the echo equals the annotation and Synced is False, with the condition's reason
  idle       no request has been made (no annotation): nothing is said
  paused / deleting / denied   the button is DISABLED with a reason key and nothing is said beside it

and that the button's write is a merge-patch of the one annotation whose value is the moment of the click (`{now}`), as the caller.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import json
import os
import subprocess
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.path.join(os.path.dirname(HERE), 'helm', 'compositions-page')
JQ = os.environ.get('JQ', 'jq')
ANN = 'krateo.io/reconcile-requested-at'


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


def jq(prog, data):
    proc = subprocess.run(_jqprog.argv(JQ, prog), input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f'jq failed: {proc.stderr.strip()}')
    return json.loads(proc.stdout)


def template(doc, path):
    expr = next(t['expression'] for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == path)
    return expr.strip().removeprefix('${').removesuffix('}').strip()


def comp(annotation=None, echo=None, time='2026-12-20T10:00:05Z', synced=None, ready_reason='Available', deleting=False, paused_annotation=False):
    conds = [{'type': 'Ready', 'status': 'True', 'reason': ready_reason}]
    if synced is not None:
        conds.append({'type': 'Synced', 'status': synced[0], 'reason': synced[1], 'lastTransitionTime': '2026-12-20T10:00:04Z'})
    ann = {}
    if annotation is not None:
        ann[ANN] = annotation
    if paused_annotation:
        ann['krateo.io/paused'] = 'true'
    st = {'conditions': conds}
    if echo is not None:
        st['lastReconcileRequest'] = echo
        st['lastReconcileRequestTime'] = time
    meta = {'name': 'c', 'namespace': 'n', 'annotations': ann}
    if deleting:
        meta['deletionTimestamp'] = '2026-12-20T10:00:00Z'
    return {'apiVersion': 'composition.krateo.io/v1-0-0', 'kind': 'Thing', 'metadata': meta, 'status': st}


def main():
    docs = render()
    bad = 0

    def check(what, got, want):
        nonlocal bad
        if got != want:
            bad += 1
            print(f'FAIL {what}: got {got!r}, want {want!r}')

    ra = docs[('RESTAction', 'composition-detail')]['spec']
    filt = ra['filter']
    start = filt.index('def syncNow')
    defs = filt[start:filt.index('};', filt.index('time:', start)) + 2]

    def sync(d, may=True):
        return jq(defs + ' syncNow(.d; .may)', {'d': d, 'may': may})

    ok = ('False', 'ReconcileError')

    s = sync(comp())
    check('idle: no annotation', (s['state'], s['disabled']), ('idle', False))
    s = sync(comp(annotation='T1'))
    check('requested: no echo yet', (s['state'], s['disabled']), ('requested', False))
    s = sync(comp(annotation='T2', echo='T1'))
    check('requested: the echo is an older request', s['state'], 'requested')
    s = sync(comp(annotation='T1', echo='T1', synced=('True', 'ReconcileSuccess')))
    check('synced', (s['state'], s['textParams']), ('synced', {'when': '{moment:2026-12-20T10:00:05Z}'}))
    s = sync(comp(annotation='T1', echo='T1'))
    check('synced: no Synced condition at all is not a failure', s['state'], 'synced')
    s = sync(comp(annotation='T1', echo='T1', synced=ok))
    check('failed', (s['state'], s['textParams']), ('failed', {'reason': 'ReconcileError'}))
    s = sync(comp(annotation='T1', echo='T0', synced=ok))
    check('an old echo with Synced=False is still only requested (the failure is of an earlier pass)', s['state'], 'requested')

    for what, d, may, state, key in [
        ('paused (Ready reason)', comp(annotation='T1', ready_reason='ReconcilePaused'), True, 'paused', 'app.compositions.sync.paused'),
        ('gracefully paused', comp(annotation='T1', ready_reason='ReconcileGracefullyPaused'), True, 'paused', 'app.compositions.sync.paused'),
        ('paused (annotation)', comp(paused_annotation=True), True, 'paused', 'app.compositions.sync.paused'),
        ('deleting', comp(annotation='T1', deleting=True), True, 'deleting', 'app.compositions.sync.deleting'),
        ('the caller may not patch', comp(), False, 'denied', 'app.compositions.sync.denied'),
    ]:
        s = sync(d, may)
        check(what, (s['state'], s['disabled']), (state, True))
        check(what + ': the tooltip key', jq(template(docs[('Button', 'composition-detail-sync-now')], 'tooltipKey'), {'sync': s}), key)
        check(what + ': nothing beside the button', jq(template(docs[('Paragraph', 'composition-detail-sync-state')], 'textKey'), {'sync': s}), '')

    # No access answer never reads as a refusal: the button stays enabled, the apiserver decides.
    s = sync(comp(annotation='T1'), may=None)
    check('no access answer: enabled', (s['state'], s['disabled']), ('requested', False))
    s = sync(comp(annotation='T1', echo='T1'), may=False)
    check('denied wins over a settled request', s['state'], 'denied')

    # The state is computed in the RESTAction only: no timer, no clock.
    check('no `now` in the sync definition', 'now' in defs.replace('lastReconcileRequest', '').split(), False)

    # The write: one annotation, merge-patch, the click's own moment, the caller's identity (no SA), the composition's own GVR.
    btn = docs[('Button', 'composition-detail-sync-now')]['spec']
    act = btn['widgetData']['actions']['rest'][0]
    check('merge patch', act['headers'], ['Content-Type: application/merge-patch+json'])
    check('the value is the moment of the click', act['payloadToOverride'], [{'name': f'metadata.annotations["{ANN}"]', 'value': '{now}'}])
    check('nothing else is written', list(act['payload']), ['metadata'])
    check('only the annotation', list(act['payload']['metadata']), ['annotations'])
    ref = btn['resourcesRefsTemplate'][0]['template']
    check('target resolved server-side', (ref['resource'], ref['verb'], ref['name']), ('${ .gvr.resource }', 'PATCH', '${ .gvr.name }'))
    for st, key in (('requested', 'app.compositions.sync.requested'), ('synced', 'app.compositions.sync.synced'), ('failed', 'app.compositions.sync.failed')):
        check(f'line, {st}', jq(template(docs[('Paragraph', 'composition-detail-sync-state')], 'textKey'), {'sync': {'state': st}}), key)
    check('no tooltip when the button is enabled', jq(template(docs[('Button', 'composition-detail-sync-now')], 'tooltipKey'), {'sync': {'state': 'requested'}}), '')
    check('button disabled from .sync', jq(template(docs[('Button', 'composition-detail-sync-now')], 'disabled'), {'sync': {'disabled': True}}), True)
    check('button disabled: no sync object, enabled', jq(template(docs[('Button', 'composition-detail-sync-now')], 'disabled'), {}), False)

    # The dialogs speak in words, not in the generic "Confirm write / Update <name> in <ns> / change to send": Sync now, Resume and Delete carry their own
    # confirmation (title, sentence, button), and the request itself stays under the engine's "What will be sent". The computed action (the title names
    # the composition) must not drift from the static one: same write, same override, only the title's params added.
    conf = act.get('confirmation') or {}
    check('Sync now carries its words', (conf.get('titleKey'), conf.get('messageKey'), conf.get('okLabelKey')),
          ('app.compositions.detail.sync-confirm-title', 'app.compositions.detail.sync-confirm-message', 'app.compositions.detail.sync-confirm-ok'))
    comp_act = jq(template(docs[('Button', 'composition-detail-sync-now')], 'actions'), {'detail': {'metadata': {'name': 'sync-ok', 'namespace': 'sync-demo'}}})['rest'][0]
    check('the title names the composition', comp_act['confirmation'].get('titleParams'), {'name': 'sync-ok'})
    check('computed action writes exactly what the static one writes', {k: comp_act[k] for k in ('id', 'resourceRefId', 'headers', 'payload', 'payloadToOverride')},
          {k: act[k] for k in ('id', 'resourceRefId', 'headers', 'payload', 'payloadToOverride')})
    check('computed action: same words as the static one', {k: comp_act['confirmation'][k] for k in ('titleKey', 'messageKey', 'okLabelKey')},
          {k: conf[k] for k in ('titleKey', 'messageKey', 'okLabelKey')})
    pause = docs[('Button', 'composition-detail-pause')]
    pact = lambda paused: jq(template(pause, 'actions'), {'detail': {'metadata': {'name': 'c', 'namespace': 'n', 'annotations': {'krateo.io/paused': 'true' if paused else 'false'}}}})['rest'][0]
    check('Resume carries its own words', {k: pact(True)['confirmation'].get(k) for k in ('titleKey', 'messageKey', 'okLabelKey')},
          {'titleKey': 'app.compositions.detail.resume-confirm-title', 'messageKey': 'app.compositions.detail.resume-confirm-message', 'okLabelKey': 'app.compositions.detail.resume-confirm-ok'})
    check('Pause still carries its own', pact(False)['confirmation'].get('titleKey'), 'app.compositions.detail.pause-confirm-title')
    dconf = docs[('Button', 'composition-detail-delete')]['spec']['widgetData']['actions']['rest'][0].get('confirmation') or {}
    check('Delete carries its words', (dconf.get('titleKey'), dconf.get('messageKey'), dconf.get('okLabelKey')),
          ('app.compositions.detail.delete-confirm-title', 'app.compositions.detail.delete-confirm-message', 'app.compositions.detail.delete-confirm-ok'))
    # Edit values: greyed out, with the reason, exactly when the caller may not change the composition (the same review as Sync now)
    edit = docs[('Button', 'composition-detail-edit')]
    for state, want in (('denied', True), ('idle', False), ('synced', False), ('paused', False)):
        check(f'Edit values disabled, {state}', jq(template(edit, 'disabled'), {'sync': {'state': state}}), want)
        check(f'Edit values reason key, {state}', jq(template(edit, 'disabledReasonKey'), {'sync': {'state': state}}), 'app.compositions.edit.denied' if want else '')
    check('Edit values: no sync object (not evaluated), stays enabled', jq(template(edit, 'disabled'), {}), False)

    # The header row.
    flex = docs[('Flex', 'composition-detail-actions')]['spec']
    row = template(docs[('Flex', 'composition-detail-actions')], 'items')
    ids = lambda data: [i['resourceRefId'] for i in jq(row, data)]  # noqa: E731
    check('row, nothing to say', ids({'sync': {'state': 'idle'}}), ['composition-detail-diagnose', 'composition-detail-sync-now', 'composition-detail-more'])
    check('row, a request in flight', ids({'sync': {'state': 'requested', 'disabled': False}}),
          ['composition-detail-sync-state', 'composition-detail-diagnose', 'composition-detail-sync-now', 'composition-detail-more'])
    check('row, disabled says it on the button, not beside it', 'composition-detail-sync-state' in ids({'sync': {'state': 'paused', 'disabled': True}}), False)
    declared = {r['id'] for r in flex['resourcesRefs']['items']}
    check('every row item is declared', {'composition-detail-sync-now', 'composition-detail-sync-state'} <= declared, True)
    check('paragraphs are allowed in the row', 'paragraphs' in flex['widgetData']['allowedResources'], True)

    # The stages.
    stages = {s['name']: s for s in ra['api']}
    check('the access stage asks patch on the composition kind, named', (stages['maySync']['access']['verb'], stages['maySync']['access']['group'], stages['maySync']['access']['name']), ('patch', 'composition.krateo.io', '${ .name }'))
    check('no CRD is read (no caller reads CRDs on this page)', 'syncCrd' in stages, False)
    # The stage asks about the ONE composition the page shows, by the plural the definitions/discovery name for its kind.
    dict_ = {'name': 'c', 'namespace': 'n', 'crds': [{'group': 'composition.krateo.io', 'kind': 'Thing', 'plural': 'things'}, {'group': 'composition.krateo.io', 'kind': 'Other', 'plural': 'others'}],
             'found': [{'apiVersion': 'composition.krateo.io/v1-0-0', 'kind': 'Thing', 'metadata': {'name': 'c', 'namespace': 'n'}}]}
    want = [{'plural': 'things', 'namespace': 'n', 'name': 'c'}]
    for stage in ('maySync',):
        it = stages[stage]['dependsOn']['iterator']
        check(f'{stage}: the composition shown', jq(it, dict_), want)
        check(f'{stage}: nothing found, nothing asked', jq(it, dict(dict_, found=[])), [])
        check(f'{stage}: a kind no definition names, nothing asked', jq(it, dict(dict_, crds=[])), [])
        two = dict(dict_, found=dict_['found'] + [{'apiVersion': 'composition.krateo.io/v1-0-0', 'kind': 'Other', 'metadata': {'name': 'c', 'namespace': 'n'}}])
        check(f'{stage}: two kinds of one name, the link names one', jq(it, dict(two, apiVersion='composition.krateo.io/v1-0-0', kind='Other')), [{'plural': 'others', 'namespace': 'n', 'name': 'c'}])

    # Delete, Pause and Resume: greyed with the reason on an explicit no from the access review, usable with no answer (the apiserver decides on the click).
    del_stage = stages['mayDelete']
    check('the delete access stage asks delete on the composition kind, named', (del_stage['access']['verb'], del_stage['access']['group'], del_stage['access']['resource'], del_stage['access']['name']),
          ('delete', 'composition.krateo.io', '${ .plural }', '${ .name }'))
    check('the delete stage asks about the same composition as maySync', del_stage['dependsOn'], stages['maySync']['dependsOn'])
    check('the delete stage fails open (continueOnError, its own error key)', (del_stage.get('continueOnError'), del_stage.get('errorKey')), (True, 'mayDeleteError'))
    defs_access = filt[filt.index('def accessAnswers'):filt.index('def readVerdict')]
    may_expr = filt[filt.index('may: {', filt.index('sync: syncNow')):].split('\n')[0].strip().removeprefix('may: ').removesuffix(',')
    def may(delete, patch):
        return jq(defs_access + may_expr, {'mayDelete': delete, 'maySync': patch})
    ans = lambda verb, allowed: [{'verb': verb, 'group': 'composition.krateo.io', 'resource': 'things', 'namespace': 'n', 'name': 'c', 'allowed': allowed}]
    check('may: both refused', may(ans('delete', False), ans('patch', False)), {'delete': False, 'pause': False})
    check('may: change level (patch yes, delete no)', may(ans('delete', False), ans('patch', True)), {'delete': False, 'pause': True})
    check('may: delete level', may(ans('delete', True), ans('patch', True)), {'delete': True, 'pause': True})
    check('may: no answer is not a refusal', may(None, None), {'delete': None, 'pause': None})
    check('may: a failed stage (no entry) is not a refusal', may([], []), {'delete': None, 'pause': None})
    dele, pause = docs[('Button', 'composition-detail-delete')], docs[('Button', 'composition-detail-pause')]
    paused = {'metadata': {'annotations': {'krateo.io/paused': 'true'}}}
    for label, ctx, dis, dkey, pkey, ptext in [
            ('refused', {'may': {'delete': False, 'pause': False}, 'detail': {}}, True, 'app.compositions.delete.denied', 'app.compositions.pause.denied', 'You don’t have permission to pause this composition.'),
            ('refused, paused', {'may': {'delete': False, 'pause': False}, 'detail': paused}, True, 'app.compositions.delete.denied', 'app.compositions.resume.denied', 'You don’t have permission to resume this composition.'),
            ('allowed', {'may': {'delete': True, 'pause': True}, 'detail': {}}, False, '', '', ''),
            ('no answer', {'may': {'delete': None, 'pause': None}, 'detail': {}}, False, '', '', ''),
            ('no may at all', {'detail': {}}, False, '', '', '')]:
        check(f'Delete, {label}: disabled', jq(template(dele, 'disabled'), ctx), dis)
        check(f'Delete, {label}: reason key', jq(template(dele, 'disabledReasonKey'), ctx), dkey)
        check(f'Pause, {label}: disabled', jq(template(pause, 'disabled'), ctx), dis)
        check(f'Pause, {label}: reason key', jq(template(pause, 'disabledReasonKey'), ctx), pkey)
    check('Pause carries its reason sentence as a literal that holds for Pause and Resume (the key says which)', pause['spec']['widgetData']['disabledReason'], 'You don’t have permission to pause or resume this composition.')
    check('Pause has no template for the literal (the lint wants it static beside the computed key)', [t for t in pause['spec'].get('widgetDataTemplate', []) if t.get('forPath') == 'disabledReason'], [])
    check('Delete carries its reason sentence', dele['spec']['widgetData']['disabledReason'], 'You don’t have permission to delete this composition.')
    # The one agreed exception to "an explicit no only": a write waits while the version the composition is on could not be checked (`.writeUnknown`), because
    # a write made then could move the composition to another version. Everything else is `== false`; `!= true` would grey a button that has no answer.
    check('Pause and Delete grey only on an explicit no (`== false`, never `!= true`) or while the version is unknown (`.writeUnknown == true`)',
          [t['expression'] for t in dele['spec']['widgetDataTemplate'] + pause['spec']['widgetDataTemplate'] if t['forPath'] == 'disabled'],
          ['${ (.may.delete == false) or (.writeUnknown == true) }', '${ (.may.pause == false) or (.writeUnknown == true) }'])
    for label, ctx, dis in [('the version is unknown, access allowed', {'may': {'delete': True, 'pause': True}, 'detail': {}, 'writeUnknown': True}, True),
                            ('the version is unknown, no answer on access', {'may': {'delete': None, 'pause': None}, 'detail': {}, 'writeUnknown': True}, True),
                            ('the version is known, no answer on access', {'may': {'delete': None, 'pause': None}, 'detail': {}, 'writeUnknown': False}, False),
                            ('no writeUnknown at all', {'may': {'delete': None, 'pause': None}, 'detail': {}}, False)]:
        check(f'Delete, {label}: disabled', jq(template(dele, 'disabled'), ctx), dis)
        check(f'Pause, {label}: disabled', jq(template(pause, 'disabled'), ctx), dis)
    check('Delete, the version is unknown: the reason names it', jq(template(dele, 'disabledReasonKey'), {'may': {'delete': True}, 'detail': {}, 'writeUnknown': True}), 'app.compositions.write.version-unknown')

    floor = yaml.safe_load(open(os.path.join(CHART, 'Chart.yaml').replace('Chart.yaml', 'Chart.yaml')).read().replace('CHART_VERSION', '0.0.0'))['annotations']
    check('floor', floor['krateo.io/requires-core-provider'], '>= 2.13.180')

    print('OK' if not bad else f'{bad} failure(s)')
    raise SystemExit(bad)


main()
