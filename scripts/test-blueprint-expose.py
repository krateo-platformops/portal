#!/usr/bin/env python3
"""Step 5 of /blueprints/onboard, Expose to tenants (the staged rollout of one blueprint), over the chart's OWN jq. Raise-only.

Renders helm/blueprint-onboarding-page and runs the real programs (blueprint-expose-state's stages and filter, every widgetDataTemplate, and the expressions a
write evaluates at submit).

WHAT IT PINS, because each is a way the page could lie or lose a tenant:
  - The state: stage (no entry is 1), the Stage 2 list, the tenant count, and the last test as "Not tested for the approved version" when the platform's
    `<name>.tested-digest` is not the record's approved.digest.
  - A raise is offered only from the stage below, only when `<name>.last-test` starts with "Passed" AND `<name>.tested-digest` equals the record's approved.digest
    (the rollout guard, mirrored; NO resourceVersion comparison: approving patches the record and would deadlock it), and never for a blueprint that could not be
    read. An unapproved record says "Approve it first."; otherwise "Pass a sandbox test of the approved version first (step 3)."; a newer version
    registered but not approved leaves the approved digest, and so the raise, as it was; APPROVING the newer one moves approved.digest, the test points at the old
    digest, and the raise is refused with that reason until the newer approved version is tested.
  - Tenants offered are namespaces labelled krateo.io/tenant=true that hold at least one SelfserviceKrateo, stored under their krateo.io/tenant-user label,
    with the served version of SelfserviceKrateo resolved, never pinned.
  - RAISE-ONLY: no widget writes `platform`, no write lowers a stage, the Stage 2 form re-sends the tenants already on the list with the new ones (so none
    is taken off, one whose namespace is gone included), and every stage value the page can write is `selected` or `all`.
  - Stage 3 is behind a confirm that names the tenant count and the last test; Stage 2 asks too, in its own words (who sees it, listed old to new, and that the portal cannot withdraw it), for a person's click as for Agentiko's press.
  - Every write goes through the ONE ref: a PATCH of `blueprint-rollout` in krateo-system, and only with a blueprint name.
  - the nine rollout-guard and eighteen record-guard `blueprint-rollout:` refusals (blueprint-rollout 0.2.89, final texts) show from the prefix on, verbatim; any other failure is shown as it came.
  - The page offers step 5 only for a registered blueprint, and says "Withdrawing a blueprint is not supported yet" once it is past Stage 1.

WHAT THIS CANNOT TEST: whether the rollout guard accepts the write (it is the authority), and the apiserver's RBAC.
Usage: test-blueprint-expose.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=(), valued=())
import _jqprog
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

import yaml

import _admin_reads as ar

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def render():
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, 'blueprint-onboarding-page')
        shutil.copytree(os.path.join(REPO, 'helm', 'blueprint-onboarding-page'), dst)
        chart = os.path.join(dst, 'Chart.yaml')
        text = open(chart).read().replace('CHART_VERSION', '0.0.1')
        open(chart, 'w').write(text)
        done = subprocess.run(['helm', 'template', 'blueprint-onboarding-page', dst], capture_output=True, text=True)
        if done.returncode != 0:
            raise SystemExit(f'helm template failed: {done.stderr.strip()[:500]}')
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(done.stdout) if d}


def jq(program, data):
    p = subprocess.run(_jqprog.argv(JQ, program), input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f'jq failed: {p.stderr.strip()[:400]}')
    return json.loads(p.stdout)


def expr(e):
    e = e.strip()
    assert e.startswith('${') and e.endswith('}'), e
    return e[2:-1]


def tpl(doc, data, path):
    for t in doc['spec'].get('widgetDataTemplate', []):
        if t['forPath'] == path:
            return jq(expr(t['expression']), data)
    raise KeyError(path)


DOCS = render()
RA = DOCS[('RESTAction', 'blueprint-expose-state')]
STAGES = {s['name']: s for s in RA['spec']['api']}
NAME = 'blueprint-a'
GUARD = 'blueprint-rollout:'


D1 = 'sha256:' + 'ab' * 32
D2 = 'sha256:' + 'cd' * 32


def rec(rv='100', version='0.3.1', name=NAME, approved=D1, chart_digest=None, approved_version=None):
    """The onboarding record. `approved`: the digest Approve recorded (None: not approved). `rv` is only noise: nothing compares it."""
    data = {'chart.version': version, 'chart.digest': chart_digest or D1}
    if approved:
        data.update({'approved.by': 'admin-b', 'approved.at': '2026-12-01T08:00:00Z', 'approved.version': approved_version or version, 'approved.digest': approved})
    return {'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': f'blueprint-record-{name}', 'resourceVersion': rv}, 'data': data}


def tenant_ns(name, user, tenant='true'):
    labels = {'krateo.io/tenant': tenant}
    if user:
        labels['krateo.io/tenant-user'] = user
    return {'metadata': {'name': name, 'labels': labels}}


def state(record='DEFAULT', rollout=None, tenants=3, errors=None, name=NAME, namespaces=None, selfservices=None):
    """`tenants`: n generic tenants, each with a namespace, an owner label and a SelfserviceKrateo; or give `namespaces` and `selfservices` (the raw answers)."""
    d = dict(errors or {})
    d['name'] = name
    r = rec() if record == 'DEFAULT' else record
    if r is not None:
        d['record'] = r
    d['rollout'] = jq(STAGES['rollout']['filter'], {'rollout': {'data': rollout or {}}})
    nss = namespaces if namespaces is not None else [tenant_ns(f'tenant-{i}', f'owner-{i}') for i in range(tenants)]
    sss = selfservices if selfservices is not None else {'items': [{'metadata': {'namespace': n['metadata']['name'], 'name': 'x'}} for n in nss]}
    d['tenantNamespaces'] = jq(STAGES['tenantNamespaces']['filter'], {'tenantNamespaces': {'items': nss}})
    d['selfservices'] = jq(STAGES['selfservices']['filter'], {'selfservices': sss})
    return jq(RA['spec']['filter'], d)


PASSED = {f'{NAME}.last-test': 'Passed;run1;2026-12-01T09:41:00Z', f'{NAME}.tested-digest': D1}


def main():
    # --- the state
    s = state(rollout=PASSED)
    check('stage 1 by default, tested, can raise to 2', (s['stage'], s['tested'], s['canStage2'], s['canStage3'], s['why']), (1, True, True, False, ''))
    check('known, version, total', (s['known'], s['version'], s['total']), (True, '0.3.1', 3))
    s = state(rollout={**PASSED, f'{NAME}.stage': 'selected', f'{NAME}.tenants': 'a,b'})
    check('stage 2: the list, and Stage 3 is the raise', (s['stage'], s['tenants'], s['canStage2'], s['canStage3']), (2, ['a', 'b'], False, True))
    s = state(rollout={**PASSED, f'{NAME}.stage': 'all', f'{NAME}.tenants': 'a,b'})
    check('stage 3: the Stage 2 list is kept, nothing to raise', (s['stage'], s['tenants'], s['canStage2'], s['canStage3']), (3, ['a', 'b'], False, False))
    check('a tenant list that is junk is empty', state(rollout={f'{NAME}.tenants': ',,'})['tenants'], [])

    # --- a raise needs a Pass of the APPROVED digest (the rollout guard, mirrored)
    WHY_NOT_TESTED = 'Pass a sandbox test of the approved version first (step 3).'
    s = state(rollout={f'{NAME}.last-test': 'Failed;run1;2026-12-01T09:41:00Z', f'{NAME}.tested-digest': D1})
    check('failed test: no raise, and why', (s['canStage2'], s['why']), (False, WHY_NOT_TESTED))
    s = state(record=rec(approved=None), rollout=PASSED)
    check('not approved: no raise, "Approve it first." (whatever the test says)', (s['approved'], s['canStage2'], s['canStage3'], s['why']), (False, False, False, 'Approve it first.'))
    s = state(record=rec(approved=D2), rollout=PASSED)
    check('approved at a digest the test did not cover: no raise, the test reason', (s['canStage2'], s['why'], s['lastTest']['label']), (False, WHY_NOT_TESTED, 'Not tested for the approved version'))
    s = state(record=rec(approved=D2, chart_digest=D2, version='0.4.0'), rollout=PASSED)
    check('approved, then a NEWER version registered and approved: the old test no longer matches, so no raise', (s['canStage2'], s['why']), (False, WHY_NOT_TESTED))
    s = state(record=rec(approved=D1, chart_digest=D2, version='0.4.0', approved_version='0.3.1'), rollout=PASSED)
    check('a newer version registered but not approved: the approved one is what was tested, so the raise stays (the guard compares the approved digest), and the page names the approved version', (s['canStage2'], s['version']), (True, '0.3.1'))
    check('unapproved AND a Pass with no tested-digest: two empty digests are not a match, so no raise', (lambda s: (s['canStage2'], s['why']))(state(record=rec(approved=None), rollout={f'{NAME}.last-test': 'Passed;run1;2026-12-01T09:41:00Z'})), (False, 'Approve it first.'))
    check('a Pass with no tested-digest at all is not a Pass of the approved version', state(rollout={f'{NAME}.last-test': 'Passed;run1;2026-12-01T09:41:00Z'})['canStage2'], False)
    check('last-test must START with Passed', (state(rollout={f'{NAME}.last-test': 'NotPassed;run1;x', f'{NAME}.tested-digest': D1})['canStage2'], state(rollout={f'{NAME}.last-test': 'Passed', f'{NAME}.tested-digest': D1})['canStage2']), (False, True))
    check('the record being patched (a new resourceVersion) changes nothing: approving then raising does not deadlock', (state(record=rec(rv='101'), rollout=PASSED)['canStage2'], state(record=rec(rv='9999'), rollout=PASSED)['canStage2']), (True, True))
    check('the gate reads no resourceVersion at all', 'resourceVersion' in json.dumps(RA['spec']['filter']), False)
    check('never tested', state(rollout={})['lastTest']['label'], 'Never tested')
    s = state(record=None, rollout=PASSED)
    check('record unread: nothing is offered', (s['known'], s['canStage2'], s['canStage3'], s['why']), (False, False, False, 'This blueprint could not be read, so its rollout cannot be changed.'))
    s = state(rollout=PASSED, errors={'rolloutError': [{'code': 500, 'message': 'boom'}]})
    check('rollout unread: nothing is offered', (s['known'], s['canStage2']), (False, False))
    check('rollout 404 is normal', state(rollout=PASSED, errors={'rolloutError': [{'code': 404, 'message': 'not found'}]})['known'], True)
    # the tenant namespaces that could not be read are not "every tenant of the Stage 2 list was deleted" and not "0 tenants"
    stage2_form = lambda s: 'blueprint-expose-form-stage-2' in [i['resourceRefId'] for i in tpl(DOCS[('Card', 'blueprint-expose-stage-2')], s, 'items')]  # noqa: E731
    TWO = {**PASSED, f'{NAME}.stage': 'selected', f'{NAME}.tenants': 'owner-0,owner-1'}
    for label, err in (('403', [{'code': 403, 'message': 'forbidden'}]), ('500', [{'code': 500, 'message': 'boom'}]), ('transport', ['dial tcp: connection refused'])):
        s = state(rollout=TWO, namespaces=[], selfservices={'items': []}, errors={'tenantNamespacesError': err})
        check(f'tenant namespaces unread ({label}): nothing is said gone, the Stage 2 form stays (the name can be typed), Stage 3 does not',
              (s['gone'], s['known'], stage2_form(s), s['canStage3'], s['why'], s['tenantsUnread']), ([], False, True, False, '', True))
    for ek in ('groupsError', 'versionsError', 'selfservicesError'):
        for label, err in (('403', [{'code': 403, 'message': 'forbidden'}]), ('500', [{'code': 500, 'message': 'boom'}])):
            s = state(rollout=TWO, errors={ek: err})
            check(f'{ek} {label}: the count of tenants is not known, so nothing is offered (no "0 tenants" in the confirmation, no empty pick list)', (s['known'], stage2_form(s), s['canStage3'], s['whyReason'], s['tenantsUnread']), (False, True, False, '', True))
        s = state(rollout=TWO, errors={ek: [{'code': 404, 'message': 'the server could not find the requested resource'}]})
        check(f'control, {ek} 404 (the kind is not served here: no tenant can hold one): as before', (s['known'], s['canStage3']), (True, True))
    s = state(rollout=TWO, namespaces=[tenant_ns('tenant-0', 'owner-0')], errors={})
    check('control, the read worked and one tenant of the list really is gone: it is named', (s['gone'], s['known'], s['why']), (['owner-1'], True, ''))
    s = state(rollout=TWO, namespaces=[], selfservices={'items': []}, errors={'tenantNamespacesError': None})
    check('control, the read worked and no tenant namespace exists: both are gone, said as before', (s['gone'], s['known']), (['owner-0', 'owner-1'], True))
    check('the record of another blueprint is not this one', state(record=rec(name='blueprint-b'))['known'], False)
    # a namespace that is there but lacks the tenant-user label is not a deleted one: the entry is found by the namespace's name or its tenant-user annotation
    s = state(rollout=TWO, namespaces=[tenant_ns('tenant-0', 'owner-0'), tenant_ns('owner-1', '')])
    check('the label missing, the namespace carries the entry as its name: not gone', (s['gone'], s['known']), ([], True))
    annotated = tenant_ns('tenant-1', '')
    annotated['metadata']['annotations'] = {'krateo.io/tenant-user': 'owner-1'}
    s = state(rollout=TWO, namespaces=[tenant_ns('tenant-0', 'owner-0'), annotated])
    check('the label missing, the namespace carries the entry in its annotation: not gone', (s['gone'], s['known']), ([], True))
    s = state(rollout=TWO, namespaces=[tenant_ns('tenant-0', 'owner-0'), tenant_ns('tenant-1', '')])
    check('control, an unlabelled namespace that carries neither is not that tenant', s['gone'], ['owner-1'])

    # --- the reads: literal core paths (so the admin read role is derived from them), and the tenants
    check('the record and the rollout are read by literal core paths', (STAGES['record']['path'], STAGES['rollout']['path']),
          ('${ "/api/v1/namespaces/krateo-blueprint-records/configmaps/blueprint-record-" + .name }', '/api/v1/namespaces/krateo-system/configmaps/blueprint-rollout'))
    check('tenants are selected by krateo.io/tenant=true', STAGES['tenantNamespaces']['path'], '/api/v1/namespaces?labelSelector=krateo.io%2Ftenant%3Dtrue')
    check('the served version of SelfserviceKrateo is resolved, not pinned', 'v0-' in json.dumps(STAGES), False)
    sel = STAGES['selfservices']['dependsOn']['iterator']
    grp = {'kind': 'APIGroup', 'name': 'composition.krateo.io', 'preferredVersion': {'version': 'v-new'}, 'versions': [{'version': 'v-old'}, {'version': 'v-new'}]}
    vs = [{'kind': 'APIResourceList', 'groupVersion': 'composition.krateo.io/v-old', 'resources': [{'name': 'selfservicekrateoes'}]},
          {'kind': 'APIResourceList', 'groupVersion': 'composition.krateo.io/v-new', 'resources': [{'name': 'openstacks'}]}]
    check('the version that serves the resource is read, though the preferred one does not', jq(sel, {'groups': grp, 'versions': vs}), [{'group': 'composition.krateo.io', 'version': 'v-old'}])
    check('no version serves it: nothing is read', jq(sel, {'groups': grp, 'versions': [vs[1]]}), [])
    opt = DOCS[('RESTAction', 'blueprint-expose-options')]
    ostages = {x['name']: x for x in opt['spec']['api']}

    def options(namespaces, selfservices):
        d = {'tenantNamespaces': jq(ostages['tenantNamespaces']['filter'], {'tenantNamespaces': {'items': namespaces}}),
             'selfservices': jq(ostages['selfservices']['filter'], {'selfservices': selfservices})}
        return jq(opt['spec']['filter'], d)

    nsl = [tenant_ns('tenant-a', 'owner-a'), tenant_ns('tenant-b', 'owner-b'), tenant_ns('svc-ns', 'owner-svc')]
    ss = {'items': [{'metadata': {'namespace': 'tenant-a'}}, {'metadata': {'namespace': 'tenant-b'}}, {'metadata': {'namespace': 'tenant-a'}}]}
    check('a tenant namespace with no SelfserviceKrateo is not offered', [o['description'] for o in options(nsl, ss)], ['tenant-a', 'tenant-b'])
    check('the value written is the tenant-user label, never the namespace name; the label is the menu\'s name for it, the namespace its description',
          [(o['label'], o['value'], o['description']) for o in options(nsl, ss)], [('owner-a', 'owner-a', 'tenant-a'), ('owner-b', 'owner-b', 'tenant-b')])
    shown = tenant_ns('tenant-a', 'owner-a')
    shown['metadata']['annotations'] = {'krateo.io/display-name': 'Acme Corp'}
    check('a display name (annotation) is the label, ahead of the owner label; the value is still the owner label',
          [(o['label'], o['value'], o['description']) for o in options([shown], ss)], [('Acme Corp', 'owner-a', 'tenant-a')])
    check('a tenant namespace without the owner label is not offered', [o['description'] for o in options([tenant_ns('tenant-a', ''), tenant_ns('tenant-b', 'owner-b')], ss)], ['tenant-b'])
    check('nothing is offered while no SelfserviceKrateo is readable', options(nsl, {'items': []}), [])
    check('the same set counts for the Stage 3 confirm', state(namespaces=nsl, selfservices=ss)['total'], 2)

    # --- the right to offer: greyed with its reason on a clear no only
    form, button = DOCS[('Form', 'blueprint-expose-form-stage-2')], DOCS[('Button', 'blueprint-expose-enable-all')]
    for label, answer, denied in (('a clear no', {'allowed': False, 'evaluated': True}, True), ('yes', {'allowed': True, 'evaluated': True}, False), ('not evaluated', {'allowed': False, 'evaluated': False}, False), ('no answer', None, False)):
        so = state(rollout=PASSED, errors={} if answer is None else {'mayOffer': answer})
        check(f'may offer, {label}', (so['offerDenied'], tpl(form, so, 'submitDisabled'), tpl(button, so, 'disabled'), [n['titleKey'].rsplit('.', 1)[1] for n in tpl(form, so, 'notices')], tpl(button, so, 'disabledReasonKey').rsplit('.', 1)[-1]),
              (denied, denied, denied, ['offer-denied'] if denied else [], 'offer-denied' if denied else ''))
    # --- the four combinations of "may not offer" and "the list could not be read": one notice, the one that can be acted on
    for denied, unread in ((False, False), (False, True), (True, False), (True, True)):
        errs = {'mayOffer': {'allowed': not denied, 'evaluated': True}}
        if unread:
            errs['selfservicesError'] = [{'code': 403, 'message': 'forbidden'}]
        su = state(rollout=PASSED, errors=errs)
        want = ['offer-denied'] if denied else (['tenants-unread-type'] if unread else [])
        check(f'notices, denied={denied} unread={unread}: the notices, the locked fields, the locked button', ([n['titleKey'].rsplit('.', 1)[1] for n in tpl(form, su, 'notices')], tpl(form, su, 'disabled'), tpl(form, su, 'submitDisabled')), (want, denied, denied))
    both = state(rollout=PASSED, errors={'mayOffer': {'allowed': False, 'evaluated': True}, 'selfservicesError': [{'code': 403, 'message': 'forbidden'}]})
    notices = [t for t in form['spec']['widgetDataTemplate'] if t['forPath'] == 'notices'][0]['expression']
    broken = notices.replace(' and .offerDenied != true', '')
    check('control: the notice that also shows to a denied caller is caught', (broken != notices, [n['titleKey'].rsplit('.', 1)[1] for n in jq(expr(broken), both)]), (True, ['offer-denied', 'tenants-unread-type']))

    # --- a tenant whose namespace is gone stays on the list, is said to be gone, and is written back
    sg = state(rollout={**PASSED, f'{NAME}.stage': 'selected', f'{NAME}.tenants': 'owner-a,owner-gone'}, namespaces=[tenant_ns('tenant-a', 'owner-a')])
    check('a tenant whose namespace is gone is on the list and marked gone', (sg['tenants'], sg['gone']), (['owner-a', 'owner-gone'], ['owner-gone']))
    check('a tenant that is still there is not marked gone', state(rollout={**PASSED, f'{NAME}.stage': 'selected', f'{NAME}.tenants': 'owner-a'}, namespaces=[tenant_ns('tenant-a', 'owner-a')])['gone'], [])

    # --- the read role covers the tenant listing: SelfserviceKrateo is a composition kind (composition.krateo.io, as the platform's onboarding data names it:
    #     group composition.krateo.io, kind SelfserviceKrateo, resource selfservicekrateoes), and adminGroupReadAccess grants
    #     get/list/watch on every resource of every served group but the credential ones (computed by its Kyverno policy), so an admin without cluster-admin CAN list them
    check('the page lists it in that group', STAGES['selfservices']['path'].startswith('${ "/apis/" + .group + "/" + .version + "/selfservicekrateoes" }'), True)
    check('and only that group is resolved', [s['dependsOn']['iterator'] for s in (STAGES['groups'],)][0], '[ { group: "composition.krateo.io" } ]')
    read_docs = ar.render('portal', ar.REPO, ['adminGroupReadAccess=true', 'adminGroupWriteAccess=false', 'enableAdminUser=false'])
    read_pol = next((d for d in read_docs if d['kind'] == 'GeneratingPolicy' and d['metadata']['name'].endswith('admins-read')), None)
    read_agg = next((d for d in read_docs if d['kind'] == 'ClusterRole' and d['metadata']['name'].endswith('admins-read')), {})
    tmpl = ((read_pol or {}).get('spec', {}).get('generate') or [{}])[0].get('template', {}).get('value', '')
    gen_rules = (yaml.safe_load(tmpl.replace('((', '').replace('))', '')) or {}).get('rules', []) if tmpl else []
    denied_hashes = [v for e in read_agg.get('aggregationRule', {}).get('clusterRoleSelectors', [{}])[0].get('matchExpressions', []) if e['operator'] == 'NotIn' for v in e['values']]
    comp_hash = hashlib.sha256(b'composition.krateo.io').hexdigest()[:32]
    check('the admins read role (aggregated from one generated role per APIService) lists composition kinds (get, list, watch), cluster-wide',
          (read_pol is not None, [(r['resources'], sorted(r['verbs'])) for r in gen_rules], comp_hash in denied_hashes),
          (True, [(['*'], ['get', 'list', 'watch'])], False))
    check('and it is read-only', sorted({v for r in gen_rules for v in r['verbs']}), ['get', 'list', 'watch'])

    # --- the widgets
    body = DOCS[('Flex', 'blueprint-expose-body')]
    ids = lambda st: [i['resourceRefId'] for i in tpl(body, st, 'items')]  # noqa: E731
    check('stage 1: the level it stands at, then the three stages', ids(state(rollout=PASSED)), ['blueprint-expose-level', 'blueprint-expose-stage-1', 'blueprint-expose-stage-2', 'blueprint-expose-stage-3'])
    check('a reason is drawn after the level', ids(state(rollout={}))[:2], ['blueprint-expose-level', 'blueprint-expose-why'])
    # The reason's sentence (Alert/blueprint-expose-why): a catalog key chosen from the reason the RESTAction names; evaluated here, then broken once.
    why = DOCS[('Alert', 'blueprint-expose-why')]
    why_key = lambda st: tpl(why, st, 'descriptionKey')  # noqa: E731
    got_keys = (why_key(state(rollout={})), why_key(state(record=rec(approved=None), rollout=PASSED)), why_key(state(record=None, rollout=PASSED)), why_key(state(rollout=PASSED)))
    want_keys = ('app.blueprint-onboarding.expose.why-test', 'app.blueprint-onboarding.expose.why-approve', 'app.blueprint-onboarding.expose.why-unread', 'app.blueprint-onboarding.expose.why-test')
    check('the reason is a catalog key: not tested, not approved, not read; a reason-less state falls back to the commonest', got_keys, want_keys)
    why_expr = [t['expression'] for t in why['spec']['widgetDataTemplate'] if t['forPath'] == 'descriptionKey'][0]
    broken = why_expr.replace('.whyReason', '.whyReasonX')
    check('CONTROL: the check turns red when the widget reads another field', tuple(jq(expr(broken), st) for st in (state(rollout={}), state(record=rec(approved=None), rollout=PASSED), state(record=None, rollout=PASSED), state(rollout=PASSED))) != want_keys, True)
    lvl = DOCS[('Alert', 'blueprint-expose-level')]
    check('the level is "Approved here" with who approved it; Krateo certified is never claimed here', (lvl['spec']['widgetData']['tagKey'], tpl(lvl, state(rollout=PASSED), 'descriptionParams')['by'] != '', 'certified' in json.dumps(lvl)), ('app.blueprint-onboarding.expose.level-title', True, False))
    check('no approval, no level', 'blueprint-expose-level' in ids(state(record=rec(approved=None), rollout=PASSED)), False)
    check('past stage 1: the withdraw note, and no control for it', ids(state(rollout={**PASSED, f'{NAME}.stage': 'selected'}))[-1], 'blueprint-expose-withdraw-note')
    st = lambda n: DOCS[('Card', f'blueprint-expose-stage-{n}')]  # noqa: E731
    s2 = state(rollout={**PASSED, f'{NAME}.stage': 'selected', f'{NAME}.tenants': 'a'}, namespaces=[tenant_ns('tenant-a', 'a')])
    check('live / off', [tpl(st(n), s2, 'extra') for n in (1, 2, 3)], ['Live', 'Live', 'Off'])
    check('stage 2 form: from stage 1, and to add more at stage 2', ([i['resourceRefId'] for i in tpl(st(2), state(rollout=PASSED), 'items')], [i['resourceRefId'] for i in tpl(st(2), s2, 'items')]),
          (['blueprint-expose-form-stage-2'], ['blueprint-expose-stage-2-current', 'blueprint-expose-form-stage-2']))
    check('stage 2 form: not from a failed test', tpl(st(2), state(rollout={}), 'items'), [])
    check('stage 2 form: not at stage 3', tpl(st(2), state(rollout={**PASSED, f'{NAME}.stage': 'all'}), 'items'), [])
    check('stage 2 card shows the gone note with the form', [i['resourceRefId'] for i in tpl(st(2), sg, 'items')], ['blueprint-expose-gone', 'blueprint-expose-stage-2-current', 'blueprint-expose-form-stage-2'])
    check('the gone note is written by catalog key, with the names and their number', (tpl(DOCS[('Alert', 'blueprint-expose-gone')], sg, 'descriptionKey'), tpl(DOCS[('Alert', 'blueprint-expose-gone')], sg, 'descriptionParams')), ('app.blueprint-onboarding.expose.gone-description', {'names': 'owner-gone', 'count': 1}))
    check('the gone note names the tenant', tpl(DOCS[('Alert', 'blueprint-expose-gone')], sg, 'description'), 'This tenant on the list no longer exists: owner-gone')
    check('stage 3 button: only from stage 2', ([i['resourceRefId'] for i in tpl(st(3), s2, 'items')], tpl(st(3), state(rollout=PASSED), 'items')), (['blueprint-expose-enable-all'], []))

    # --- the writes, and raise-only
    form = DOCS[('Form', 'blueprint-expose-form-stage-2')]
    btn = DOCS[('Button', 'blueprint-expose-enable-all')]
    ov = tpl(form, s2, 'actions.rest[0].payloadToOverride')
    check('form writes stage selected and the tenants, by the blueprint name', [o['name'] for o in ov], [f'data["{NAME}.stage"]', f'data["{NAME}.tenants"]'])
    check('form writes selected, never platform or all', ov[0]['value'], 'selected')
    submit = lambda picked, existing_state: jq(expr(tpl(form, existing_state, 'actions.rest[0].payloadToOverride')[1]['value']), {'json': {'tenants': picked}})  # noqa: E731
    check('the tenants already on the list are re-sent with the new ones', submit(['b'], s2), 'a,b')
    check('a tenant left out of the form is not taken off', submit([], s2), 'a')
    check('picked twice, once', submit(['a', 'b'], s2), 'a,b')
    check('from stage 1 there is nothing to keep', submit(['x', 'y'], state(rollout=PASSED)), 'x,y')
    check('what the form writes back still holds the gone tenant (dropping it would be a removal)', submit(['b'], sg), 'b,owner-a,owner-gone')
    act2 = form['spec']['widgetData']['actions']['rest'][0]
    check('form: the label key says what it does', (tpl(form, state(rollout=PASSED), 'buttonConfig.primary.labelKey'), tpl(form, s2, 'buttonConfig.primary.labelKey')),
          ('app.blueprint-onboarding.expose.stage-2-enable', 'app.blueprint-onboarding.expose.stage-2-add-tenants'))
    conf2 = act2.get('confirmation', {})
    check('Stage 2 always asks (never confirmAgentOnly)', 'confirmAgentOnly' in act2, False)
    check('Stage 2 confirm: who sees it, that it cannot be withdrawn', (conf2.get('okLabel'), 'changes' in conf2, 'cannot withdraw' in conf2.get('message', '')),
          ('Offer to these tenants', False, True))
    al = tpl(form, s2, 'actions.rest[0].confirmation.alert')
    check('Stage 2 confirm names who is already on the list, no JSON', [i['label'] for i in al['items']], ['a'])
    check('Stage 2 confirm with nobody on the list', 'items' in tpl(form, state(rollout=PASSED), 'actions.rest[0].confirmation.alert'), False)
    check('Stage 2 names the picked tenants in its message, from the Form\'s values', (conf2.get('messageKey'), conf2.get('messageParams')), ('app.blueprint-onboarding.expose.stage-2-confirm-message-named', {'tenants': '${tenants}'}))
    check('Stage 2 confirm is keyed', sorted(k for k in conf2 if k.endswith('Key')), ['messageKey', 'okLabelKey', 'titleKey'])
    check('the picker starts empty: the tenants already on the list are plain words above it, not chips', ('initialValues' in form['spec']['widgetData'], 'notice' in form['spec']['widgetData']), (False, False))
    cur = DOCS[('Paragraph', 'blueprint-expose-stage-2-current')]
    check('the tenants on the list read as a line', (tpl(cur, s2, 'text'), tpl(cur, s2, 'textParams')), ('Already on the list: a. They stay on it.', {'tenants': 'a'}))
    check('button writes stage all, only', tpl(btn, s2, 'actions.rest[0].payload'), {'data': {f'{NAME}.stage': 'all'}})
    sel2 = lambda n: state(rollout={**PASSED, f'{NAME}.stage': 'selected'}, tenants=n)  # noqa: E731
    conf3 = btn['spec']['widgetData']['actions']['rest'][0]['confirmation']  # catalog messages: the page fills in the name, the version, the count and the last test
    check('stage 3 confirm is keyed', {k: conf3.get(k) for k in conf3 if k.endswith('Key')}, {
        'titleKey': 'app.blueprint-onboarding.expose.enable-all-confirm-title-named', 'messageKey': 'app.blueprint-onboarding.expose.enable-all-confirm-message-named',
        'okLabelKey': 'app.blueprint-onboarding.expose.enable-all'})
    check('stage 3 confirm names the count', tpl(btn, sel2(14), 'actions.rest[0].confirmation.titleParams'), {'name': NAME, 'count': 14})
    check('stage 3 confirm: the name, the version and the last test', tpl(btn, sel2(14), 'actions.rest[0].confirmation.messageParams'), {'name': NAME, 'version': '0.3.1', 'test': 'Passed'})
    check('stage 3 confirm without its catalog still says today and later', "today's and any created later" in conf3['message'], True)
    check('stage 3 always asks (not confirmAgentOnly)', btn['spec']['widgetData']['actions']['rest'][0].get('confirmAgentOnly'), None)
    check('one tenant is counted as one (the message has a plural)', tpl(btn, sel2(1), 'actions.rest[0].confirmation.titleParams')['count'], 1)
    sent = {o['value'] for o in ov if o['name'].endswith('.stage"]')} | {tpl(btn, s2, 'actions.rest[0].payload')['data'][f'{NAME}.stage']}
    check('the page can only ever send selected or all (never an unknown stage, never platform)', sent <= {'selected', 'all'}, True)

    # --- the guard's refusals, verbatim, from the prefix on
    refusal = lambda msg, d: jq(expr(d['spec']['widgetData']['actions']['rest'][0]['errorMessage']), {'response': {'message': msg}})  # noqa: E731
    messages = [
        f'{GUARD} {NAME}: unknown stage bogus; use platform, selected or all.',
        f'{GUARD} {NAME}: lowering the stage from all to selected is not allowed. Withdrawing a blueprint is not supported yet.',
        f'{GUARD} {NAME}: removing the stage is not allowed. Withdrawing a blueprint is not supported yet.',
        f'{GUARD} {NAME}: the stage can be raised only after a second admin approved a version that passed the sandbox test (last-test Passed and tested-digest equal to the approved digest).',
        f'{GUARD} {NAME}: stage selected needs at least one tenant.',
        f'{GUARD} {NAME}: these tenants do not exist: owner-x, owner-y.',
        f'{GUARD} {NAME}: removing tenants from a rollout is not allowed: owner-a, owner-b. Withdrawing a blueprint is not supported yet.',
        f'{GUARD} {NAME}: last-test and tested-digest are written by the platform only.',
        "blueprint-rollout: only rollout approvers can change a blueprint's stage or tenants.",
    ]
    # the record guard's eighteen refusals (record-policy.yaml, 0.2.89): the page that registers shows them in full too
    record_messages = [f'{GUARD} {NAME}: {t}' for t in (
        'the name is used by a platform component and cannot be registered as a blueprint; register it under another name.',
        'registered.by must be the username of the person registering.',
        'registered.at is required when a blueprint is registered.',
        'a blueprint cannot be created already approved; approve a validated record.',
        'chart.by must be the username of the person registering, as registered.by is.',
        'chart.at is required when a blueprint is registered.',
        'registered.by, registered.at and chart.url cannot be changed after registration.',
        'chart.by must be the username of the person submitting this version.',
        'chart.at must be set to the time this version is submitted.',
        'chart.by and chart.at change only together with chart.version or chart.digest.',
        'validated.version, validated.digest, validated.by and validated.at are written together.',
        'validated.by must be the username of the person validating.',
        'approved.by, approved.at, approved.version and approved.digest are written together and cannot be removed.',
        'only rollout approvers can approve a blueprint version.',
        'approved.by must be the username of the person approving.',
        'a version must be approved by a second admin, not the one who submitted it.',
        "the approved version and digest must be the validated ones, and the validated digest must be the record's chart digest.",
        'the sandbox test has not passed for this digest (last-test Passed and tested-digest equal to the approved digest are required).')]
    rg = DOCS[('Form', 'blueprint-register-form')]
    for d in (form, btn, rg):
        for m in record_messages:
            wrapped = ('admission webhook "vpol.validate.kyverno.svc-fail" denied the request: resource ConfigMap/krateo-blueprint-records/blueprint-record-x was blocked due to the following policies\n\n'
                       f'krateo-blueprint-record:\n  record: Policy krateo-blueprint-record failed: {m}')
            check(f'{d["metadata"]["name"]}: record guard "{m[len(GUARD) + len(NAME) + 3:][:50]}" reads from the prefix on, in full', refusal(wrapped, d), m)
    for d in (form, btn):
        for m in messages:
            wrapped = ('admission webhook "vpol.validate.kyverno.svc-fail" denied the request: resource ConfigMap/krateo-system/blueprint-rollout was blocked due to the following policies\n\n'
                       f'krateo-blueprint-rollout:\n  rollout: {m}')
            check(f'{d["metadata"]["name"]}: "{m[:60]}" reads from the prefix on', refusal(wrapped, d), m)
        check(f'{d["metadata"]["name"]}: the policy name alone is not a prefix (it contains it)', refusal('policy krateo-blueprint-rollout: failed', d), 'policy krateo-blueprint-rollout: failed')
        check(f'{d["metadata"]["name"]}: any other failure is shown as it came', refusal('connection refused', d), 'connection refused')
        check(f'{d["metadata"]["name"]}: no message is an empty one, not a crash', refusal(None, d), '')

    # --- one ref, a PATCH of blueprint-rollout in krateo-system, and only with a blueprint
    for d in (form, btn):
        t = d['spec']['resourcesRefsTemplate']
        check(f'{d["metadata"]["name"]}: the one ref', [(x['template']['id'], x['template']['resource'], x['template']['namespace'], x['template']['name'], x['template']['verb'], x['iterator']) for x in t],
              [('rollout-cm', 'configmaps', 'krateo-system', 'blueprint-rollout', 'PATCH', '${ [ select((.name // "") != "") ] }')])
    text = json.dumps([d['spec'] for d in DOCS.values() if d['kind'] in ('Form', 'Button', 'Card', 'Flex', 'Alert') and d['metadata']['name'].startswith('blueprint-expose')])
    check('no widget writes the platform stage', '"platform"' in text, False)
    check('the withdraw sentence', DOCS[('Alert', 'blueprint-expose-withdraw-note')]['spec']['widgetData']['title'], 'Withdrawing a blueprint is not supported yet')

    # --- the page: step 5 only for a registered blueprint
    page = DOCS[('Flex', 'page-blueprint-onboard')]
    onboard = DOCS[('RESTAction', 'blueprint-onboard-state')]
    reg = {'name': NAME, 'step': 'expose', 'record': {'kind': 'ConfigMap', 'metadata': {'name': f'blueprint-record-{NAME}'}, 'data': {'chart.url': 'oci://r/x', 'chart.version': '0.3.1', 'chart.digest': 'sha256:' + 'ab' * 32}}, 'username': 'admin-a'}
    last = lambda d: [i['resourceRefId'] for i in tpl(page, jq(onboard['spec']['filter'], d), 'items')][-1]  # noqa: E731
    check('step=expose with a record shows step 5', last(reg), 'blueprint-onboard-expose')
    check('step=expose with no record is step 1', last({k: v for k, v in reg.items() if k != 'record'}), 'blueprint-onboard-register')
    rail = DOCS[('Steps', 'blueprint-onboard-rail')]
    check('the rail marks step 5', [i['status'] for i in tpl(rail, jq(onboard['spec']['filter'], reg), 'items')][-1], 'process')

    for f in failures:
        print('FAIL', f)
    print(f'test-blueprint-expose: {len(failures)} failure(s)')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
