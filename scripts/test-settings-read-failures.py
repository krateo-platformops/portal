#!/usr/bin/env python3
"""
test-settings-read-failures — Settings: a read that FAILED never shows as "none", "0" or "no grant".

WHAT IT GUARDS, per page, each with a control (the read worked and the answer really is empty) that must look different:
  1. Access (existing grants): the RoleBindings or Roles could not be read -> the card says so, by the class of the failure
     (denied, unreachable, unexpected), shows no table and no Change/Revoke, and the grant form is replaced by a sentence:
     a grant could already be there. Read and really empty -> the table and the form, as before. A 404 on the list (the kind
     is not served) is a real empty list.
  2. Add registry (credentials picker): the list of credential names could not be read -> the field says so (and, for a 403,
     that the role cannot read it) and stays a text field. Read and empty, or the list not written yet (404) -> the old text.
  3. Marketplace registries: the built-in totals or the registries' index could not be read -> "not read", never "0 of 0".
     Read and really empty -> "0 of 0". A missing index ConfigMap (live index off) is "not fetched", as before.
  4. Platform (sign-in session length): the sign-in configuration could not be read -> "Not readable", not "Not available".
     Read, key absent -> "Not available", as before.
  5. Access preview: the user list (their groups) could not be read -> the preview is unavailable and says why: it would check
     without the groups and read "No access" for what a group grants. User list not served (404) -> the preview, no groups.
The page never prints the backend's text: only the class is used. Resolved with tbi's model of snowplow's resolver.
Exit code = failed checks. Usage: test-settings-read-failures.py [chart dir]
"""
if __name__ == '__main__':
    import _args
    _args.check(positionals=1)
import copy
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tbi = _load('tbi', 'test-builder-install.py')
expect = tbi.expect
CHART = None

DENIED = [{'code': 403, 'reason': 'Forbidden', 'message': 'rolebindings is forbidden: SECRET-TEXT'}]
GONE = [{'code': 404, 'reason': 'NotFound', 'message': 'the server could not find the requested resource'}]
BROKEN = [{'code': 500, 'reason': 'InternalError', 'message': 'etcd leader changed'}]
DOWN = ['Get "http://snowplow.internal:8081/x": dial tcp 10.0.0.1:8081: connect: connection refused']


def resolve(name, responses, errors, extras):
    """tbi.resolve with errorKey values of the shapes snowplow stores: a list of what each failing call returned."""
    ra = CHART.get('RESTAction', name)
    data = copy.deepcopy(extras)
    for step in ra['spec']['api']:
        if step['name'] in errors:
            data[step['errorKey']] = errors[step['name']]
        elif step['name'] in responses:
            raw = responses[step['name']]
            data[step['name']] = tbi.jq(step['filter'], {step['name']: raw, 'extras': extras}) if step.get('filter') else raw
    return tbi.jq(ra['spec']['filter'], data)


def expr(kind, name, path, data):
    return tbi.jq(CHART.expression(kind, name, path), data)


def binding(ns='demo', who='alice'):
    return {'metadata': {'name': f'{who}-b', 'namespace': ns, 'creationTimestamp': '2026-12-01T10:00:00Z',
                         'labels': {'krateo.io/subject': who}},
            'subjects': [{'kind': 'User', 'name': who}], 'roleRef': {'kind': 'Role', 'name': f'{who}-r'}}


def role(ns='demo', who='alice'):
    return {'metadata': {'name': f'{who}-r', 'namespace': ns}, 'rules': [{'verbs': ['get'], 'resources': ['compositions'], 'apiGroups': ['']}]}


def check_grants():
    f = []
    who = {'username': 'alice', 'ns': 'demo'}
    ok = resolve('access-grants', {'bindings': {'items': [binding()]}, 'roles': {'items': [role()]}}, {}, who)
    expect(f, 'control: read, one grant -> shown, the Change/Revoke row armed', (len(ok['grants']), ok['hasGrantInNs'], ok['readState']), (1, True, ''))
    empty = resolve('access-grants', {'bindings': {'items': []}, 'roles': {'items': []}}, {}, who)
    expect(f, 'control: read, really empty -> no grants, no failure', (empty['grants'], empty['hasGrantInNs'], empty['readState']), ([], False, ''))
    gone = resolve('access-grants', {}, {'bindings': GONE, 'roles': GONE}, who)
    expect(f, 'control: the kinds are not served (404) -> a real empty list, not a failure', gone['readState'], '')
    classes = {}
    for label, errs, want in (('403', {'bindings': DENIED}, 'denied'), ('roles 403', {'roles': DENIED}, 'denied'), ('500', {'roles': BROKEN}, 'unexpected'),
                              ('transport', {'bindings': DOWN, 'roles': DOWN}, 'unreachable'), ('404 and 403', {'bindings': GONE, 'roles': DENIED}, 'denied')):
        # One of the two reads worked and carried data: the rules summary would say "role missing" for a role nobody could read.
        out = resolve('access-grants', {'bindings': {'items': [binding()]}, 'roles': {'items': [role()]}}, errs, who)
        classes[label] = out['readState']
        expect(f, f'{label}: never the "no grant" state, whatever data the other read carried', (out['hasGrantInNs'], out['readState']), (False, want))
        expect(f, f'{label}: no backend text in the output', 'SECRET-TEXT' in json.dumps(out) or 'etcd' in json.dumps(out) or 'snowplow.internal' in json.dumps(out), False)
    items = lambda kind, name, state: [i['resourceRefId'] for i in expr(kind, name, 'items', {'readState': state})]
    page = lambda state: [i['resourceRefId'] for i in expr('Flex', 'page-access-detail', 'items', {'readState': state})]
    page = lambda state, _all=page: [i for i in _all(state) if i in ('access-grants-card', 'access-grants-unread-card')]
    expect(f, 'page: failed -> the same section with the warning (no hint, no table, no actions); read -> the table section',
           (page('denied'), page(''), [i['resourceRefId'] for i in CHART.get('Card', 'access-grants-unread-card')['spec']['widgetData']['items']]),
           (['access-grants-unread-card'], ['access-grants-card'], ['access-grants-unread']))
    expect(f, 'grant form: failed -> paused sentence, no form; read -> the form', (items('Card', 'access-grant-card', 'unexpected'), items('Card', 'access-grant-card', '')),
           (['access-grant-paused'], ['access-grant']))
    keys = {s: expr('Alert', 'access-grants-unread', 'titleKey', {'readState': s}) for s in ('denied', 'unreachable', 'unexpected')}
    expect(f, 'the sentence is by class', keys, {'denied': 'app.settings.access-grants.unread-denied', 'unreachable': 'app.settings.access-grants.unread-unreachable',
                                                 'unexpected': 'app.settings.access-grants.unread-unexpected'})
    return f


def check_credentials():
    f = []
    cm = {'data': {'names': json.dumps(['acme-token'])}}
    pick = lambda out: tbi.jq(CHART.expression('Form', 'marketplace-registry-test-form', 'schema.properties.registry.properties.credentials'), out)
    ok = resolve('registry-credentials', {'credentials': cm}, {}, {})
    expect(f, 'control: read -> names, a picker', (ok['names'], ok['namesUnread'], 'enum' in pick(ok)), (['acme-token'], '', True))
    empty = resolve('registry-credentials', {'credentials': {'data': {'names': '[]'}}}, {}, {})
    expect(f, 'control: read, really empty -> the plain text field description', (empty['namesUnread'], pick(empty)['descriptionKey']), ('', 'app.settings.registries.field-credentials-description'))
    gone = resolve('registry-credentials', {}, {'credentials': GONE}, {})
    expect(f, 'control: the list was never written (404) -> as empty', (gone['namesUnread'], pick(gone)['descriptionKey']), ('', 'app.settings.registries.field-credentials-description'))
    for label, err, want in (('403', DENIED, ('denied', 'app.settings.registries.field-credentials-description-denied')),
                             ('500', BROKEN, ('failed', 'app.settings.registries.field-credentials-description-unread')),
                             ('transport', DOWN, ('failed', 'app.settings.registries.field-credentials-description-unread'))):
        out = resolve('registry-credentials', {}, {'credentials': err}, {})
        got = pick(out)
        expect(f, f'{label}: says the list could not be read, and stays a text field', (out['namesUnread'], got['descriptionKey'], 'enum' in got), (*want, False))
    return f


def check_registries():
    f = []
    ra = 'marketplace-registries'
    entries = {'a': [{'name': 'a', 'version': '1', 'annotations': {'krateo.io/kind': 'outcome'}}]}
    builtin = {'data': {'blueprints-index.json': json.dumps({'generated': '2026-12-14T00:00:00Z', 'entries': entries})}}
    index = {'data': {'acme.json': json.dumps({'generated': '2026-12-12T00:00:00Z', 'entries': entries})}}
    regs = {'items': [{'metadata': {'name': 'acme'}, 'spec': {'url': 'https://charts.acme.example', 'enabled': True},
                       'status': {'ok': True, 'result': 'OK', 'entriesTotal': 1}}]}

    def listed(out):
        doc = tbi.resolved_widget(CHART, 'Table', 'marketplace-registries', out, {}, 'read-failures')
        return [{c['valueKey']: c for c in row}['listed'].get('stringValueKey') for row in doc['spec']['widgetData']['dataSource']]

    ok = listed(resolve(ra, {'regs': regs, 'index': index, 'builtin': builtin}, {}, {}))
    expect(f, 'control: read -> "listed of total" on both rows', ok, ['app.settings.registries.listed-of'] * 2)
    zero = listed(resolve(ra, {'regs': {'items': []}, 'index': {'data': {}}, 'builtin': {'data': {'blueprints-index.json': json.dumps({'generated': '', 'entries': {}})}}}, {}, {}))
    expect(f, 'control: read, really empty -> "0 of 0" (a number the read gave)', zero, ['app.settings.registries.listed-of'])
    unfetched = {'items': [{'metadata': {'name': 'acme'}, 'spec': {'url': 'https://charts.acme.example', 'enabled': True}}]}
    off = listed(resolve(ra, {'regs': unfetched, 'builtin': builtin}, {'index': GONE}, {}))
    expect(f, 'control: no index ConfigMap (live index off) -> built-in counted, the added registry "not fetched"', off,
           ['app.settings.registries.listed-of', 'app.settings.registries.not-fetched'])
    for label, err in (('403', DENIED), ('transport', DOWN)):
        out = listed(resolve(ra, {'regs': regs, 'builtin': builtin}, {'index': err}, {}))
        expect(f, f'index {label}: the added registry says "not read", the built-in keeps its counts', out, ['app.settings.registries.listed-of', 'app.settings.registries.not-read'])
    out = listed(resolve(ra, {'regs': regs, 'index': index}, {'builtin': DENIED}, {}))
    expect(f, 'built-in 403 (and 404: a snapshot that is gone is not "0"): "not read", the added registry keeps its counts', out, ['app.settings.registries.not-read', 'app.settings.registries.listed-of'])
    out = listed(resolve(ra, {'regs': regs, 'index': index}, {'builtin': GONE}, {}))
    expect(f, 'built-in missing: "not read"', out[0], 'app.settings.registries.not-read')
    return f


def check_platform():
    f = []
    sign = lambda out: out['install']['signIn'][0]
    ok = sign(resolve('platform-settings', {'authnConfig': {'data': {'AUTHN_KUBECONFIG_CRT_EXPIRES_IN': '24h'}}}, {}, {}))
    expect(f, 'control: read -> the length', ok.get('valueKey'), 'app.settings.install.value-session-hours')
    absent = sign(resolve('platform-settings', {'authnConfig': {'data': {}}}, {}, {}))
    expect(f, 'control: read, key absent -> "Not available", as before', absent.get('valueKey'), 'app.settings.install.value-not-available')
    for label, err in (('403', DENIED), ('500', BROKEN), ('transport', DOWN)):
        got = sign(resolve('platform-settings', {}, {'authnConfig': err}, {}))
        expect(f, f'{label}: "Not readable"', got.get('valueKey'), 'app.settings.install.value-not-read')
    full = {'authnConfig': {'data': {'AUTHN_KUBECONFIG_CRT_EXPIRES_IN': '24h'}}, 'frontend': {'spec': {'config': {}, 'login': {}}}, 'portal': {'spec': {'platformName': 'P'}}}
    rows = lambda out: [r.get('valueKey') for part in out['install'].values() if isinstance(part, list) for r in part]
    for label, errs in (('frontend 403', {'frontend': DENIED}), ('portal 500', {'portal': BROKEN})):
        out = resolve('platform-settings', {k: v for k, v in full.items() if k not in errs}, errs, {})
        base = resolve('platform-settings', full, {}, {})
        notread = [i for i, (a, b) in enumerate(zip(rows(out), rows(base))) if a == 'app.settings.install.value-not-read']
        na = [i for i, k in enumerate(rows(out)) if k == 'app.settings.install.value-not-available']
        expect(f, f'{label}: every row that needed that read says "Not readable", none says "Not available"', (len(notread) > 0, na), (True, []))
    return f


def check_preview():
    f = []
    ra = CHART.get('RESTAction', 'access-preview')
    sars = {s['name']: {'status': {'allowed': True}} for s in ra['spec']['api'] if s['name'].startswith('sar_')}
    users = {'items': [{'metadata': {'name': 'alice'}, 'spec': {'groups': ['admins']}}]}
    who = {'username': 'alice', 'ns': 'demo'}
    table = lambda out: tbi.resolved_widget(CHART, 'Table', 'access-preview', out, {}, 'read-failures')['spec']['widgetData']['dataSource']
    ok = resolve('access-preview', {'userinfo': users, **sars}, {}, who)
    expect(f, 'control: read -> the preview, with the groups', (ok['available'], ok['groups'], ok['groupsUnread'], len(table(ok))), (True, ['admins'], False, 10))
    gone = resolve('access-preview', {**sars}, {'userinfo': GONE}, who)
    expect(f, 'control: user list not served (404) -> the preview, no groups', (gone['available'], gone['groups'], gone['groupsUnread']), (True, [], False))
    for label, err in (('403', DENIED), ('500', BROKEN), ('transport', DOWN)):
        out = resolve('access-preview', {**sars}, {'userinfo': err}, who)
        items = [i['resourceRefId'] for i in expr('Card', 'access-preview-card', 'items', out)]
        expect(f, f'{label}: no preview, and the reason is the groups: a warning, no table row', (out['available'], out['groupsUnread'], items),
               (False, True, ['access-preview-unread']))
    expect(f, 'control: read -> the table, not the warning', [i['resourceRefId'] for i in expr('Card', 'access-preview-card', 'items', ok)], ['access-preview'])
    other = resolve('access-preview', {'userinfo': users}, {}, who)
    expect(f, 'control: the checks themselves unevaluated -> the old reason, a permission', table(other)[0][0].get('stringValueKey'), 'app.settings.preview.unavailable')
    return f


CHECKS = [check_grants, check_credentials, check_registries, check_platform, check_preview]


def main():
    global CHART
    args = sys.argv[1:]
    CHART = tbi.Chart(tbi.render(args[0] if args else os.path.join(HERE, '..', 'helm', 'settings-page')))
    failed = 0
    for check in CHECKS:
        try:
            problems = check()
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, ValueError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{len(CHECKS) - failed} of {len(CHECKS)} checks passed ({tbi.JQ})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
