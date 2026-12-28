#!/usr/bin/env python3
"""
test-incident-tenant: the incident page for a person who may only VIEW it, and the link to the composition it is about.

WHAT IT GUARDS.
  - WHAT THE CALLER MAY DO is an access review as the caller per verb (patch, delete on the incident, create incidentapplies), never a
    role name: a viewer sees Ask Agentiko and nothing that changes the incident (no Re-analyse, Close, Discard, Run apply); an owner sees
    them; an unanswered review never greys one (only a clear no does);
  - THE COMPOSITION LINK comes from the incident's own krateo.io/composition-{namespace,name,kind,group,resource} labels (all or none),
    else from the Alert the incident names, in the same namespace; with neither there is no link at all, and `-apigroup` is never read;
    it links only to a composition in the incident's own namespace; its route names the kind and the group/version the API's discovery
    document served for that group.
Usage: test-incident-tenant.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(positionals=0)
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(mod, file):
    spec = importlib.util.spec_from_file_location(mod, os.path.join(HERE, file))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


tre = _load('tre', 'test-incident-reanalyze.py')
tpr, tbi, NS, expect = tre.tpr, tre.tbi, tre.NS, tre.expect
TENANT = 'team-a'
LABELS = {'krateo.io/composition-namespace': TENANT, 'krateo.io/composition-name': 'web-app', 'krateo.io/composition-kind': 'WebApp',
          'krateo.io/composition-group': 'composition.krateo.io', 'krateo.io/composition-resource': 'webapps'}
DISCOVERY = {'kind': 'APIGroup', 'name': 'composition.krateo.io', 'preferredVersion': {'groupVersion': 'composition.krateo.io/v1-2-3', 'version': 'v1-2-3'},
             'versions': [{'groupVersion': 'composition.krateo.io/v1-2-3', 'version': 'v1-2-3'}]}
def group(pref, *versions):
    return {'kind': 'APIGroup', 'name': 'composition.krateo.io', 'preferredVersion': {'groupVersion': 'composition.krateo.io/' + pref, 'version': pref},
            'versions': [{'groupVersion': 'composition.krateo.io/' + v, 'version': v} for v in versions]}


def served(version, *plurals):
    # /apis/<group>/<version>: what THAT version serves (each chart brings its own version into the one group)
    return {'kind': 'APIResourceList', 'groupVersion': 'composition.krateo.io/' + version, 'resources': [{'name': n, 'kind': n} for n in plurals]}


VERSIONS = [served('v1-2-3', 'webapps')]
WIDGETS = (('Flex', 'incident-detail-actions'), ('Dropdown', 'incident-detail-more'), ('Flex', 'incident-detail-chips'),
           ('Button', 'incident-composition-link'))


def incident(labels=None, ns=TENANT):
    inc = tre.incident('ten-1', state='Open')
    inc['metadata']['namespace'] = ns
    inc['spec']['alertRef']['namespace'] = ns
    inc['metadata']['labels'] = dict(inc['metadata']['labels'], **(labels or {}))
    return inc


def alert(labels=None, ns=TENANT, about=None):
    ann = {} if about is None else {'observability.krateo.io/about-composition': about}
    return {'apiVersion': 'observability.krateo.io/v1alpha1', 'kind': 'Alert',
            'metadata': {'name': 'sre-probe-failing', 'namespace': ns, 'labels': dict(labels or {}), 'annotations': ann}, 'spec': {'displayName': 'Probe failing'}, 'status': {'state': 'ALERT'}}


def resolve(chart, inc, alert_obj=None, access=None, discovery=DISCOVERY, label='', comp=({'allowed': True},), versions=VERSIONS):
    ex = {'name': inc['metadata']['name'], 'namespace': inc['metadata']['namespace']}
    resp = {'incident': inc, 'incidents': {'items': [inc]}, 'incidentApplies': 'ERROR:the server could not find the requested resource',
            'alert': alert_obj if alert_obj is not None else 'ERROR:alerts "sre-probe-failing" not found'}
    if discovery is not None:
        resp['compgroup'] = discovery
        resp['compversions'] = versions
    if comp is not None:
        resp['compaccess'] = list(comp) if isinstance(comp, tuple) else comp
    resp.update(access if access is not None else tre.OWNER)
    out = tpr.resolved(chart, 'incident-detail', resp, ex)
    w = {n: tbi.resolved_widget(chart, k, n, out, ex, f'{label}: {k} {n}')['spec'].get('widgetData', {}) for k, n in WIDGETS}
    return out, w


def buttons(w):
    return [m for i in w['incident-detail-actions']['items']
            for m in ([j['resourceRefId'] for j in w['incident-detail-more']['items']] if i['resourceRefId'] == 'incident-detail-more' else [i['resourceRefId']])]


ROWS = ('incident-detail-reanalyze', 'incident-detail-close', 'incident-detail-discard', 'incident-rem-run-apply', 'incident-rem-applied')
REASONS = {'incident-detail-reanalyze': 'You need update access to this incident to re-run its analysis. Ask an admin to grant it.',
           'incident-detail-close': 'You need update access to this incident to close it. Ask an admin to grant it.',
           'incident-detail-discard': 'You need delete access to this incident to delete it. Ask an admin to grant it.',
           'incident-rem-run-apply': 'You can’t apply this fix here: that needs permission to run fixes in this namespace. Ask an administrator.',
           'incident-rem-applied': 'You can’t mark this fix as applied: that needs permission to update this incident. Ask an administrator.',
           'incident-rem-apply': 'You can’t apply this fix: that needs permission to update this incident. Ask an administrator.'}
# Only a clear "no" greys an action: an access check that gave no answer (it failed, or was not served) leaves it usable, as the alerts page does.
GREY_ONLY_ON_NO = ROWS + ('incident-rem-apply',)
UNCHECKED = 'Your access to this incident could not be checked, so this is not available. Reload the page, or ask an admin.'
YES, NO = {'allowed': True}, {'allowed': False}
BAD = 'ERROR:the review failed'


def access_state(chart, state, access, applies=None):
    """{button: (drawn, disabled, reason)} for the actions of an incident in `state`, as a caller with these access reviews sees them."""
    inc = incident()
    inc['status'] = dict(inc.get('status') or {}, state=state)
    ex = {'name': inc['metadata']['name'], 'namespace': TENANT}
    resp = {'incident': inc, 'incidents': {'items': [inc]}, 'incidentApplies': {'items': []} if applies is None else applies,
            'alert': 'ERROR:alerts "sre-probe-failing" not found'}
    resp.update(access)
    out = tpr.resolved(chart, 'incident-detail', resp, ex)
    res = lambda k, n: tbi.resolved_widget(chart, k, n, out, ex, f'{state}: {k} {n}')['spec'].get('widgetData', {})
    drawn = [i['resourceRefId'] for i in res('Flex', 'incident-detail-actions')['items']]
    drawn += [i['resourceRefId'] for i in res('Dropdown', 'incident-detail-more')['items']] if 'incident-detail-more' in drawn else []
    drawn += [i['resourceRefId'] for i in res('Flex', 'incident-rem-step-3')['items'] if i['resourceRefId'] == 'incident-rem-close']
    if 'incident-rem-script-actions' in [i['resourceRefId'] for i in res('Flex', 'incident-rem-step-1')['items']]:
        drawn += [i['resourceRefId'] for i in res('Flex', 'incident-rem-script-actions')['items']]
    seen = {}
    for name in ROWS:
        if name in drawn:
            w = res('Button', name)
            seen[name] = (True, w.get('disabled'), w.get('disabledReason') if w.get('disabled') else '')
        else:
            seen[name] = (False, None, None)
    return seen


def check_actions_follow_access(chart):
    f = []
    OWN = {'accessPatch': YES, 'accessDelete': YES, 'accessRun': YES}
    on = lambda name: (True, False, '')
    off = lambda name, why=None: (True, True, REASONS[name] if why is None else why)
    cases = (
        ('a viewer, open', 'Open', {'accessPatch': NO, 'accessDelete': NO, 'accessRun': NO}, {n: off(n) for n in ROWS}),
        ('an owner, open', 'Open', OWN, {n: on(n) for n in ROWS}),
        ('patch only, open', 'Open', {'accessPatch': YES, 'accessDelete': NO, 'accessRun': NO},
         {'incident-detail-reanalyze': on(0), 'incident-detail-close': on(0), 'incident-rem-applied': on(0),
          'incident-detail-discard': off('incident-detail-discard'), 'incident-rem-run-apply': off('incident-rem-run-apply')}),
        ('reviews that failed, open', 'Open', {'accessPatch': BAD, 'accessDelete': BAD, 'accessRun': BAD},
         {n: (on(n) if n in GREY_ONLY_ON_NO else off(n, UNCHECKED)) for n in ROWS}),
        ('no review served, open', 'Open', {}, {n: (on(n) if n in GREY_ONLY_ON_NO else off(n, UNCHECKED)) for n in ROWS}),
        # Not applicable in this state: not drawn at all, whatever the caller may do. Delete still applies to a closed incident.
        ('a viewer, closed', 'Closed', {'accessPatch': NO, 'accessDelete': NO, 'accessRun': NO},
         {'incident-detail-reanalyze': (False, None, None), 'incident-detail-close': (False, None, None), 'incident-detail-discard': off('incident-detail-discard'),
          'incident-rem-run-apply': (False, None, None), 'incident-rem-applied': (False, None, None)}),
        ('an owner, closed', 'Closed', OWN,
         {'incident-detail-reanalyze': (False, None, None), 'incident-detail-close': (False, None, None), 'incident-detail-discard': on(0),
          'incident-rem-run-apply': (False, None, None), 'incident-rem-applied': (False, None, None)}),
    )
    for label, state, access, want in cases:
        got = access_state(chart, state, access)
        for name in ROWS:
            # One filled button on a script-only fix: Apply where the platform can run it, so "Mark as applied" is not beside it.
            w_ = (False, None, None) if name == 'incident-rem-applied' and state == 'Open' else want.get(name, (False, None, None))
            expect(f, f'{label}: {name} (drawn, disabled, reason)', got[name], w_)
        for name, (drawn, dis, why) in got.items():
            if why:
                expect(f, f'{label}: {name}: the reason says nothing of the fix', any(x in why for x in ('kubectl', 'filter', 'script', 'DELETED')), False)
    # The reason is a literal beside its catalog key, written once and shown only while the button is disabled.
    ex0 = {'name': 'x', 'namespace': TENANT}
    # Close, Re-run and Discard compute their reason (empty unless the answer is a clear no; the cases above pin it); the others carry it statically.
    for name in [n for n in GREY_ONLY_ON_NO if n not in ('incident-detail-reanalyze', 'incident-detail-close', 'incident-detail-discard')]:
        w = tbi.resolved_widget(chart, 'Button', name, {}, ex0, f'reason of {name}')['spec']['widgetData']
        expect(f, f'{name}: the reason is a literal with its key', (w.get('disabledReason'), str(w.get('disabledReasonKey')).startswith('app.incidents.remediation.cant-')), (REASONS[name], True))
    # Where the platform cannot run the script (no runs served), "Mark as applied" is the one filled button and Apply is not drawn.
    for label, access, want in (('may patch', {'accessPatch': YES}, (True, False, '')), ('may not', {'accessPatch': NO}, (True, True, REASONS['incident-rem-applied'])),
                                ('unanswered', {}, (True, False, ''))):
        got = access_state(chart, 'Open', access, applies=BAD)
        expect(f, f'no runs, {label}: Mark as applied', got['incident-rem-applied'], want)
        expect(f, f'no runs, {label}: no Apply', got['incident-rem-run-apply'], (False, None, None))
    # Apply (a fix that is one write) is disabled for a caller who may not patch the incident, as the others are; a stale one stays disabled.
    ex = {'name': 'x', 'namespace': TENANT}
    for label, out, want in (('may patch', {'patchAccess': 'yes'}, (False, '')), ('may not', {'patchAccess': 'no'}, (True, REASONS['incident-rem-apply'])),
                             ('unanswered', {}, (False, ''))):
        w = tbi.resolved_widget(chart, 'Button', 'incident-rem-apply', out, ex, f'apply {label}')['spec']['widgetData']
        expect(f, f'Apply, {label}: (disabled, reason)', (w.get('disabled'), w.get('disabledReason') if w.get('disabled') else ''), want)
    return f


def check_close_step_follows_access(chart):
    """Close is the step after Verify, drawn once the verify script has passed (Resolved). It is greyed only on a clear "no" from the
    review, as every other action here; it is not drawn before verification (the menu's "Close without verifying" is that case) nor once Closed."""
    f = []
    on, off = (True, False, ''), (True, True, REASONS['incident-detail-close'])
    for label, state, access, want in (
            ('a viewer, resolved', 'Resolved', {'accessPatch': NO}, off),
            ('an owner, resolved', 'Resolved', {'accessPatch': YES}, on),
            ('a failed review, resolved', 'Resolved', {'accessPatch': BAD}, on),
            ('no review served, resolved', 'Resolved', {}, on),
            ('an owner, open: not yet', 'Open', {'accessPatch': YES}, (False, None, None)),
            ('an owner, verifying: not yet', 'Verifying', {'accessPatch': YES}, (False, None, None)),
            ('an owner, closed: nothing to close', 'Closed', {'accessPatch': YES}, (False, None, None))):
        inc = incident()
        inc['status'] = dict(inc.get('status') or {}, state=state)
        ex = {'name': inc['metadata']['name'], 'namespace': TENANT}
        resp = {'incident': inc, 'incidents': {'items': [inc]}, 'incidentApplies': {'items': []}, 'alert': 'ERROR:alerts "sre-probe-failing" not found'}
        resp.update(access)
        out = tpr.resolved(chart, 'incident-detail', resp, ex)
        step = [i['resourceRefId'] for i in tbi.resolved_widget(chart, 'Flex', 'incident-rem-step-3', out, ex, label)['spec']['widgetData']['items']]
        if 'incident-rem-close' in step:
            w = tbi.resolved_widget(chart, 'Button', 'incident-rem-close', out, ex, label)['spec'].get('widgetData', {})
            got = (True, w.get('disabled'), w.get('disabledReason') if w.get('disabled') else '')
        else:
            got = (False, None, None)
        expect(f, f'{label}: the Close step button (drawn, disabled, reason)', got, want)
    return f


def check_access_checks_have_teeth(chart):
    """Each check above fails against a chart broken the way it guards: a permission folded back into "drawn", a review that fails open."""
    import copy
    f = []

    def broken(kind, name, old, new, path=None):
        docs = copy.deepcopy(chart.docs)
        d = next(x for x in docs if x.get('kind') == kind and x['metadata']['name'] == name)
        if kind == 'RESTAction':
            assert old in d['spec']['filter'], old
            d['spec']['filter'] = d['spec']['filter'].replace(old, new)
        else:
            n = 0
            for t in d['spec']['widgetDataTemplate']:
                if old in t['expression']:
                    t['expression'] = t['expression'].replace(old, new)
                    n += 1
            assert n, old
        return tbi.Chart(docs)
    for label, mutant in (
            ('Close without verifying hidden for a caller who may not patch again', broken('RESTAction', 'incident-detail', 'canCloseUnverified: ($exists and $state != "Closed" and $state != "Resolved")', 'canCloseUnverified: ($exists and $state != "Closed" and $state != "Resolved" and $mayPatch)')),
            ('Discard hidden for a caller who may not delete again', broken('RESTAction', 'incident-detail', 'canDiscard: ($exists and (', 'canDiscard: ($exists and $mayDelete and (')),
            ('an unanswered review greys Close without verifying', broken('Button', 'incident-detail-close', '(.patchAccess // "unchecked") == "no" }', '(.patchAccess // "unchecked") != "yes" }')),
            ('an unanswered review greys Discard', broken('Button', 'incident-detail-discard', '(.deleteAccess // "unchecked") == "no" }', '(.deleteAccess // "unchecked") != "yes" }')),
            ('Close without verifying enabled for a viewer', broken('Button', 'incident-detail-close', '(.patchAccess // "unchecked") == "no" }', 'false }')),
            ('Re-run enabled for a viewer', broken('Button', 'incident-detail-reanalyze', '(.patchAccess // "unchecked") == "no" }', 'false }')),
            ('Apply (script) enabled for a viewer', broken('Button', 'incident-rem-run-apply', '(.runAccess // "unchecked") == "no" }', 'false }')),
            ('Mark as applied enabled for a viewer', broken('Button', 'incident-rem-applied', '(.patchAccess // "unchecked") == "no" }', 'false }')),
            ('Apply (write) greyed on no answer', broken('Button', 'incident-rem-apply', '(.patchAccess // "unchecked") == "no" }', '(.patchAccess // "unchecked") != "yes" }')),
            ('Discard enabled for a viewer', broken('Button', 'incident-detail-discard', '(.deleteAccess // "unchecked") == "no" }', 'false }'))):
        try:
            got = check_actions_follow_access(mutant)
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError) as exc:
            got = [f'{type(exc).__name__}: {exc}']
        if not got:
            f.append(f'control "{label}": the access checks passed on it, they are not looking')
    for label, mutant in (
            ('Close step hidden for a caller who may not patch', broken('RESTAction', 'incident-detail', 'canCloseVerified: ($exists and $state == "Resolved")', 'canCloseVerified: ($exists and $state == "Resolved" and $mayPatch)')),
            ('Close step drawn before the verify script passed', broken('RESTAction', 'incident-detail', 'canCloseVerified: ($exists and $state == "Resolved")', 'canCloseVerified: ($exists and $state != "Closed")')),
            ('Close step enabled for a viewer', broken('Button', 'incident-rem-close', '(.patchAccess // "unchecked") == "no" }', 'false }')),
            ('an unanswered review greys the Close step', broken('Button', 'incident-rem-close', '(.patchAccess // "unchecked") == "no" }', '(.patchAccess // "unchecked") != "yes" }'))):
        try:
            got = check_close_step_follows_access(mutant)
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError) as exc:
            got = [f'{type(exc).__name__}: {exc}']
        if not got:
            f.append(f'control "{label}": the Close step check passed on it, it is not looking')
    # The served-version rule: with compVersion reading only the preferred version again, check_composition_link must fail.
    docs = copy.deepcopy(chart.docs)
    ra = next(x for x in docs if x.get('kind') == 'RESTAction' and x['metadata']['name'] == 'incident-detail')
    i = ra['spec']['filter'].index('def compVersion(')
    j = ra['spec']['filter'].index('\n', i)
    ra['spec']['filter'] = ra['spec']['filter'][:i] + 'def compVersion($g; $vs; $res): ($g // null) | if type == "object" then (.preferredVersion.version // "") else "" end;' + ra['spec']['filter'][j:]
    try:
        got = check_composition_link(tbi.Chart(docs))
    except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError) as exc:
        got = [f'{type(exc).__name__}: {exc}']
    if not got:
        f.append('control "compVersion takes the preferred version only": the composition link check passed on it, it is not looking')
    # The composition link's gate: with it taken out (the link built whatever the caller may read) check_composition_link must fail.
    for label, mutant in (('the link drawn without the access gate', broken('RESTAction', 'incident-detail', 'allowed("compaccess") as $mayReadComp', 'true as $mayReadComp')),
                          ('the about-composition "false" ignored', broken('RESTAction', 'incident-detail', 'if aboutNo($alert) then null else', 'if false then null else')),
                          ('the link gated on any answer, not a yes', broken('RESTAction', 'incident-detail', 'allowed("compaccess") as $mayReadComp', 'answered("compaccess") as $mayReadComp'))):
        try:
            got = check_composition_link(mutant)
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError) as exc:
            got = [f'{type(exc).__name__}: {exc}']
        if not got:
            f.append(f'control "{label}": the composition link check passed on it, it is not looking')
    return f


def check_composition_link(chart):
    f = []
    route = '/compositions/team-a/web-app?apiVersion=composition.krateo.io%2Fv1-2-3&kind=WebApp'
    out, w = resolve(chart, incident(LABELS), label='own labels')
    expect(f, 'the incident\'s own labels: a link, to the composition by group/version and kind', (out['compRoute'], out['compLabel']), (route, 'WebApp web-app'))
    expect(f, 'the chips draw it', 'incident-composition-link' in [i['resourceRefId'] for i in w['incident-detail-chips']['items']], True)
    expect(f, 'its button opens that route', w['incident-composition-link']['actions']['navigate'][0]['path'], route)
    out, w = resolve(chart, incident(), alert_obj=alert(LABELS), label='alert labels')
    expect(f, 'no labels on the incident (opened before alert-provider 0.2.96): the alert\'s, the same five', out['compRoute'], route)
    out, w = resolve(chart, incident(), alert_obj=alert(), label='neither')
    expect(f, 'neither has them: no link at all, not a broken one', (out['compRoute'], 'incident-composition-link' in [i['resourceRefId'] for i in w['incident-detail-chips']['items']]), ('', False))
    # The alert says it is NOT about the composition that brings it (observability.krateo.io/about-composition: "false"): no link, from the
    # incident's own labels or from the alert's. Anything else (true, empty, another spelling, no annotation, an alert that was not read) links as before.
    out, w = resolve(chart, incident(LABELS), alert_obj=alert(LABELS, about='false'), label='about false, incident labels')
    expect(f, 'about-composition "false" with the five labels on the INCIDENT: no link, no button', (out['compRoute'], 'incident-composition-link' in [i['resourceRefId'] for i in w['incident-detail-chips']['items']]), ('', False))
    out, _ = resolve(chart, incident(), alert_obj=alert(LABELS, about='false'), label='about false, alert labels')
    expect(f, 'about-composition "false" with the five labels on the ALERT: no link', out['compRoute'], '')
    for val in ('true', '', 'False', 'no'):
        out, _ = resolve(chart, incident(LABELS), alert_obj=alert(LABELS, about=val), label=f'about {val!r}')
        expect(f, f'about-composition {val!r} is not exactly "false": the link', out['compRoute'], route)
    out, _ = resolve(chart, incident(LABELS), alert_obj=alert(LABELS), label='about absent')
    expect(f, 'no about-composition annotation: the link (the control)', out['compRoute'], route)
    out, _ = resolve(chart, incident(LABELS), label='alert unreadable')
    expect(f, 'the alert was not read: the incident\'s own labels link as today', out['compRoute'], route)
    part = {k: v for k, v in LABELS.items() if not k.endswith('-resource')}
    out, _ = resolve(chart, incident(part), label='partial')
    expect(f, 'all or none: four of the five is none', out['compRoute'], '')
    three = {k: v for k, v in LABELS.items() if k.rsplit('-', 1)[1] in ('namespace', 'name', 'kind')}
    out, _ = resolve(chart, incident(three), label='3 of 5, no alert labels')
    expect(f, 'an incident opened by 0.2.95 carries only -namespace, -name and -kind: that is not enough, and with no alert labels there is no link', out['compRoute'], '')
    out, _ = resolve(chart, incident(three), alert_obj=alert(LABELS), label='3 of 5, alert labels')
    expect(f, 'a 3-of-5 incident falls back to its alert (same namespace) and links from the alert\'s five', out['compRoute'], route)
    old = {k.replace('-group', '-apigroup'): v for k, v in LABELS.items()}
    out, _ = resolve(chart, incident(old), label='apigroup')
    expect(f, '-apigroup is never read', out['compRoute'], '')
    other = dict(LABELS, **{'krateo.io/composition-namespace': 'team-b'})
    out, _ = resolve(chart, incident(other), label='cross namespace')
    expect(f, 'a composition in another namespace: no link (a tenant\'s incident links only into its own)', out['compRoute'], '')
    out, _ = resolve(chart, incident(LABELS), discovery=None, label='discovery failed')
    expect(f, 'discovery not served: the link still goes to the composition, without a version it cannot name', out['compRoute'], '/compositions/team-a/web-app')
    # The version in the link is one in which the resource is SERVED: the preferred version of the group may not know the kind at all.
    many = group('v0-1-1', 'v0-1-0', 'v0-1-1', 'v0-1-2')
    for what, vers, want_v in (('the preferred version lacks the kind: the last that serves it', [served('v0-1-0', 'webapps'), served('v0-1-1', 'selfservicekrateos'), served('v0-1-2', 'webapps')], 'v0-1-2'),
                               ('the preferred version serves it among others: the preferred', [served('v0-1-0', 'webapps'), served('v0-1-1', 'webapps'), served('v0-1-2', 'webapps')], 'v0-1-1'),
                               ('no version serves it: none named', [served('v0-1-0', 'x'), served('v0-1-1', 'x'), served('v0-1-2', 'x')], ''),
                               ('a version document that failed is skipped', ['ERROR:not found', served('v0-1-1', 'webapps'), served('v0-1-2', 'selfservicekrateos')], 'v0-1-1')):
        out, _ = resolve(chart, incident(LABELS), discovery=many, versions=vers, label=what)
        want_route = '/compositions/team-a/web-app' + (f'?apiVersion=composition.krateo.io%2F{want_v}&kind=WebApp' if want_v else '')
        expect(f, f'incident, {what}', out['compRoute'], want_route)
        out, _ = resolve(chart, incident(), alert_obj=alert(LABELS), discovery=many, versions=vers, label=what + ' (alert labels)')
        expect(f, f'incident by its alert, {what}', out['compRoute'], want_route)
    # The caller must be allowed to READ the composition, or the link is not drawn (an answer that is no, missing, failed or empty is no).
    for what, comp in (('the caller may not read it', [{'allowed': False}]), ('the review failed', 'ERROR:the review failed'), ('no review answered', None), ('an empty answer', [])):
        out, w = resolve(chart, incident(LABELS), label=what, comp=comp)
        expect(f, f'{what}: no link, not a link to a page that refuses them',
               (out['compRoute'], 'incident-composition-link' in [i['resourceRefId'] for i in w['incident-detail-chips']['items']]), ('', False))
    out, _ = resolve(chart, incident(), alert_obj=alert(LABELS), label='alert labels, no access', comp=[{'allowed': False}])
    expect(f, 'the alert\'s labels follow the same rule', out['compRoute'], '')
    ra = chart.get('RESTAction', 'incident-detail')
    step = [s for s in ra['spec']['api'] if s['name'] == 'compgroup'][0]
    acc = [s for s in ra['spec']['api'] if s['name'] == 'compaccess'][0]
    iter_acc = lambda inc, al: tbi.jq(acc['dependsOn']['iterator'], {'incident': inc, 'alert': al})
    want = {'group': 'composition.krateo.io', 'resource': LABELS['krateo.io/composition-resource'], 'namespace': TENANT, 'name': LABELS['krateo.io/composition-name']}
    expect(f, 'the access question names the composition the link goes to: the incident\'s labels, else the alert\'s, in its own namespace, and none otherwise',
           (iter_acc(incident(LABELS), {}), iter_acc(incident(), alert(LABELS)), iter_acc(incident(), alert()), iter_acc(incident(part), {}),
            iter_acc(incident(dict(LABELS, **{'krateo.io/composition-namespace': 'team-b'})), {}), acc.get('access', {}).get('verb'), acc.get('verb')),
           ([want], [want], [], [], [], 'get', None))
    iterate = lambda inc, al: tbi.jq(step['dependsOn']['iterator'], {'incident': inc, 'alert': al})
    expect(f, 'the group is read from the incident, else its alert, and not at all without labels',
           (iterate(incident(LABELS), {}), iterate(incident(), alert(LABELS)), iterate(incident(), alert()), iterate(incident({'krateo.io/composition-group': 'bad group/../x'}), {})),
           ([{'group': 'composition.krateo.io'}], [{'group': 'composition.krateo.io'}], [], []))
    return f



def check_analysis_notice_per_reason(chart):
    f = []
    def notice(reason, status='True', msg='the condition says this'):
        inc = incident()
        inc['status'] = {'state': 'Open', 'conditions': [{'type': 'AnalysisUnavailable', 'status': status, 'reason': reason, 'message': msg}]}
        ex = {'name': inc['metadata']['name'], 'namespace': TENANT}
        resp = {'incident': inc, 'incidents': {'items': [inc]}, 'incidentApplies': 'ERROR:x', 'alert': 'ERROR:x'} | tre.OWNER
        out = tpr.resolved(chart, 'incident-detail', resp, ex)
        page = [i['resourceRefId'] for i in tbi.resolved_widget(chart, 'Flex', 'page-incident-detail', out, ex, 'page')['spec']['widgetData']['items']]
        keyed = tbi.resolved_widget(chart, 'Alert', 'incident-no-analysis', out, ex, 'known')['spec']['widgetData']
        return out, page, keyed
    for reason, status, kind in (('NoAnalysisAgent', 'True', 'agent'), ('AnalysisNotConfined', 'True', 'not-confined'), ('AnalysisAgentAvailable', 'False', 'available')):
        out, page, keyed = notice(reason, status)
        expect(f, f'{reason}: a title and a sentence of its own, both catalog messages, never the condition\'s English message',
               (out['noAnalysisTitleKind'], keyed['titleKey'], keyed['descriptionKey'], 'the condition says this' in out['noAnalysisText'],
                'incident-no-analysis' in page, 'incident-no-analysis-other' in page),
               (kind, f'app.incidents.no-analysis.title-{kind}', f'app.incidents.no-analysis.text-{kind}', False, True, False))
    out, page, _ = notice('SomethingNew')
    expect(f, 'a reason this chart does not know: the condition\'s own message, in its own widget',
           (out['noAnalysisTitleKind'], out['noAnalysisText'], 'incident-no-analysis-other' in page, 'incident-no-analysis' in page), ('other', 'the condition says this', True, False))
    return f

def check_alert_pill_words(chart):
    """The pill beside the alert on an incident says the Alerts page's words, from the one definition both include
    (portal.alertWords): Firing, never the raw ALERT; Pending, OK, Not evaluated and Paused likewise, with their keys and colours."""
    f = []
    def pill(state, hyperdx=True, paused=False):
        a = alert()
        a['status'] = {'state': state}
        if hyperdx:
            a['status']['hyperdxAlertId'] = 'hdx-1'
        if paused:
            a['metadata']['annotations'] = {'krateo.io/paused': 'true'}
        out, _ = resolve(chart, incident(), a, label=f'pill {state}')
        tag = tbi.resolved_widget(chart, 'Tag', 'incident-alert-state', out, {'name': 'ten-1', 'namespace': TENANT}, 'pill')['spec']['widgetData']
        return out['alertStateLabel'], out['alertStateWord'], tag['labelKey'], tag['color']
    expect(f, 'firing', pill('ALERT'), ('Firing', 'alert', 'app.alerts.state.firing', 'red'))
    expect(f, 'pending', pill('PENDING'), ('Pending', 'pending', 'app.alerts.state.pending', 'orange'))
    expect(f, 'ok', pill('OK'), ('OK', 'ok', 'app.alerts.state.ok', 'green'))
    expect(f, 'no HyperDX alert behind it: not evaluated, whatever it last said', pill('OK', hyperdx=False), ('Not evaluated', 'not-evaluated', 'app.alerts.state.not-evaluated-one', 'gray'))
    expect(f, 'paused: a state of its own', pill('ALERT', paused=True), ('Paused', 'paused', 'app.alerts.detail.tag-paused', 'gray'))
    return f


def check_open_header_is_gray_once_the_alert_is_over(chart):
    """The incident page's own header follows the list: an Open incident is gray once its alert is over (evaluated, not paused, OK), red while the
    alert is active; the word stays Open; an alert that is gone or no alert at all stays red."""
    f = []
    def head(state, hyperdx=True, paused=False, gone=False, noalert=False):
        a = alert()
        a['status'] = {'state': state}
        if hyperdx:
            a['status']['hyperdxAlertId'] = 'hdx-1'
        if paused:
            a['metadata']['annotations'] = {'krateo.io/paused': 'true'}
        out, _ = resolve(chart, incident(), None if (gone or noalert) else a, label=f'header {state}')
        t = out['headerTags'][0]
        return t['label'], t['color']
    expect(f, 'alert OK: gray', head('OK'), ('Open', 'gray'))
    expect(f, 'alert firing: red', head('ALERT'), ('Open', 'red'))
    expect(f, 'alert pending: red', head('PENDING'), ('Open', 'red'))
    expect(f, 'OK but not evaluated: red', head('OK', hyperdx=False), ('Open', 'red'))
    expect(f, 'OK but paused: red', head('OK', paused=True), ('Open', 'red'))
    expect(f, 'the alert is gone: red', head('OK', gone=True), ('Open', 'red'))
    return f


def check_alert_chip_says_only_what_the_read_said(chart):
    """The alert chip under the incident's title: "no longer exists" only for a not-found answer. A refused read, a timeout or another failure names the alert,
    says nothing about its state and is not "gone"; a refused reader gets no link."""
    f = []
    def chip(alert_obj):
        out, _ = resolve(chart, incident(), alert_obj, label='chip')
        return out['alertGone'], out['alertUnread'], out['alertTextKey'], bool(out['alertRoute'])
    NF = 'ERROR:alerts "sre-probe-failing" not found'
    expect(f, 'the alert exists: a link, not gone', chip(alert()), (False, False, 'app.incidents.detail.alert-label', True))
    expect(f, 'not found: the alert no longer exists', chip('ERROR:the server could not find the requested resource'), (True, False, 'app.incidents.detail.alert-gone', False))
    expect(f, 'refused (403): not gone, the name only, no link', chip('ERROR:alerts is forbidden: User cannot get resource alerts'), (False, True, 'app.incidents.detail.alert-label', False))
    expect(f, 'timeout: not gone, the name with its link', chip('ERROR:context deadline exceeded'), (False, True, 'app.incidents.detail.alert-label', True))
    return f


def check_close_dialog(chart):
    """The Close dialog says that closing opens a new incident at the next check, only while the incident's alert is firing (state
    word "alert": ALERT with a HyperDX alert behind it, not paused). OK, pending, not evaluated, paused or an alert that was not read: the usual sentence."""
    f = []
    ex = {'name': 'ten-1', 'namespace': TENANT}

    def dialog(alert_obj, label):
        out, _ = resolve(chart, incident(LABELS), alert_obj=alert_obj, label=label)
        conf = tbi.resolved_widget(chart, 'Button', 'incident-detail-close', out, ex, f'{label}: close')['spec']['widgetData']['actions']['rest'][0]['confirmation']
        return conf['messageKey'], conf['message']

    def with_state(state, hdx='h1', paused=False):
        a = alert(LABELS)
        a['status'] = {'state': state, **({'hyperdxAlertId': hdx} if hdx else {})}
        if paused:
            a['metadata']['annotations']['krateo.io/paused'] = 'true'
        return a

    usual = 'app.incidents.close-confirm.message'
    firing = 'app.incidents.close-confirm.message-firing'
    for label, a, want in (('firing', with_state('ALERT'), firing), ('OK', with_state('OK'), usual), ('pending', with_state('PENDING'), usual),
                           ('not evaluated (no HyperDX alert behind it)', with_state('ALERT', hdx=''), usual), ('paused', with_state('ALERT', paused=True), usual),
                           ('the alert was not read', None, usual)):
        key, msg = dialog(a, label)
        expect(f, f'[{label}] the dialog message key', key, want)
        expect(f, f'[{label}] the English literal beside the key stays the usual sentence', msg.startswith('Closing cannot be undone.'), True)
    return f


CHECKS = [check_actions_follow_access, check_close_step_follows_access, check_access_checks_have_teeth, check_composition_link, check_analysis_notice_per_reason, check_alert_pill_words, check_open_header_is_gray_once_the_alert_is_over, check_alert_chip_says_only_what_the_read_said, check_close_dialog]


def main():
    chart = tbi.Chart(tbi.render(os.path.join(os.path.dirname(HERE), 'helm', 'incidents-page')))
    failed = 0
    for check in CHECKS:
        try:
            problems = check(chart)
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{len(CHECKS) - failed} of {len(CHECKS)} checks passed ({tbi.JQ}; resolved widgets NOT validated (no --crds))')
    return failed


if __name__ == '__main__':
    sys.exit(main())
