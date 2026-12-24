#!/usr/bin/env python3
"""The shared target picker of Deploy to clusters and Marketplace install, over the charts' OWN jq.

Two forms choose where a blueprint's CompositionDefinition runs: "Deploy to clusters" on the blueprint
page (blueprints-page: fleet-rollout-formdef + the fleet-rollout Form) and the Marketplace install form
(marketplace-page: blueprint-install-formdef + the blueprint-install Form). Both read the registered
KubernetesTargets through ONE jq definition (portal.targetHealthDefs, _target-health.tpl; copied into
each chart, and into clusters-page, which reads a cluster the same way). This renders the charts and
runs the real programs (each RESTAction's steps and final filter, every widgetDataTemplate and the
payload expressions the Form POSTs) rather than keeping a copy of the jq here.

WHAT IT PINS, because each is a way the picker could send a deployment somewhere it cannot run:
  - A target is OFFERED only when it is Healthy, Ready and at or above Kubernetes 1.36. Down, never
    probed, below the floor (core-provider's Ready.reason VersionTooOld, or status.version below 1.36
    when it writes no reason) and any other not-ready target are LEFT OUT of the choices and NAMED,
    with the reason, in ONE warning notice (the Form's notices[].type), never silently.
  - A core-provider that writes no Ready.reason is read by the two message prefixes it writes and by
    status.version; one that writes a reason is read by it.
  - Only targets in the namespace the definition is created in are offered (a targetRef resolves
    only there); a target in another namespace is not offered and not named.
  - The hub is worded "This platform (hub)", never the `local` sentinel. In Deploy to clusters it is
    one of the choices; in Marketplace install it is the default of "Deploy to cluster" and, chosen,
    leaves no spec.deploy in the POSTed definition.
  - A blueprint whose chart is private (spec.chart.credentials, either form) is offered every usable
    cluster, with no notice: core-provider 2.13.156 projects the credential to the target. Deploy to
    clusters offers the hub only when its origin runs remotely.
  - A list that could not be read is said, and offers only the hub: it is not "no clusters".
  - Deploy to clusters carries the origin CompositionDefinition's WHOLE spec but its deploy (chart
    with its credentials, upgradePolicy, controller, apiRef, statusDataTemplate), with the form's
    non-empty chart fields on top and the target as spec.deploy.targetRef.name, and names each
    definition <prefix>-<cluster> (the hub <prefix>-hub).
  - After Deploy to clusters the person lands on the origin blueprint's page, not /compositions.
  - The button and the drawer say "Deploy to clusters".

WHAT THIS CANNOT TEST: the userAccessFilter itself (which targets snowplow drops for a caller who may
not list them) and the fan-out (one POST per cluster, the aggregated confirm, stop on the first
error), which are snowplow's and the frontend's. This file covers the charts' half: what the form
OFFERS and what it WRITES.

With --crds DIR or --floor, every widget resolved here is validated against its CRD.
Usage: test-target-picker.py [--crds DIR | --floor]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--floor',), valued=('--crds',))
import copy
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def _load(mod, file):
    spec = importlib.util.spec_from_file_location(mod, os.path.join(HERE, file))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


tbi = _load('tbi', 'test-builder-install.py')
NS = tbi.NS                       # krateo-system: the release namespace helm template is run with
HUB = 'This platform (hub)'
DISCOVERY = 'target discovery failed: Get "https://10.0.0.1/version": dial tcp 10.0.0.1:443: i/o timeout'
CREDENTIALS = 'cannot build target clients: secret "prod-kc" not found'

PLAIN = 'actions.rest[0].payloadToOverride[2].value'
PROJECTED = 'actions.rest[1].ops[1].payloadToOverride[2].value'
FLEET_NAME = 'actions.rest[0].payloadToOverride[0].value'
FLEET_SPEC = 'actions.rest[0].payloadToOverride[2].value'
FLEET_ROUTE = 'actions.rest[0].onSuccessNavigateTo'

BLUEPRINTS = None                 # the rendered blueprints-page chart, set by main()


def expect(f, what, got, want):
    if got != want:
        f.append(f'{what}: got {got!r}, want {want!r}')


def target(name, conn='', version='', ns=NS, msg='', ready=None, reason=None):
    """A KubernetesTarget as the apiserver serves it. A Down one carries Ready=False and the message
    core-provider writes; a Healthy one Ready=True/Available. `reason` overrides the Ready reason."""
    st = {'connectionStatus': conn}
    if version:
        st['version'] = version
    if ready is None:
        ready = 'False' if conn == 'Down' else ('True' if conn == 'Healthy' else '')
    if ready:
        c = {'type': 'Ready', 'status': ready, 'reason': reason or ('Unavailable' if ready == 'False' else 'Available')}
        if msg:
            c['message'] = msg
        st['conditions'] = [c]
    return {'metadata': {'name': name, 'namespace': ns}, 'status': st}


def fleet_targets():
    """Healthy, Down, never probed, below the floor (by reason, and by version alone), a healthy one in
    another namespace and a Down one in another namespace. The last two must not appear anywhere."""
    return [
        target('prod-eu', 'Healthy', 'v1.36.2'),
        target('ok-2', 'Healthy', 'v1.37.0'),
        target('prod-us', 'Down', 'v1.36.1', msg=DISCOVERY, reason='Unreachable'),
        target('edge-milan'),
        target('lab-reason', 'Healthy', ready='False', reason='VersionTooOld', msg='Kubernetes is too old'),
        target('lab-35', 'Healthy', 'v1.35.5'),
        target('staging', 'Healthy', 'v1.36.0', ns='team-payments'),
        target('dead-elsewhere', 'Down', 'v1.36.0', ns='team-payments', msg=DISCOVERY),
    ]


# A private chart: credentials set (core-provider 2.13.156 projects them to a remote cluster).
CREDENTIALS_REF = {'username': 'ci', 'passwordRef': {'name': 'ghcr', 'namespace': NS, 'key': 'token'}}

ORIGIN_SPEC = {
    'chart': {'url': 'oci://ghcr.io/example-org/charts/payments-api', 'version': '1.4.2',
              'insecureSkipVerifyTLS': True},
    'upgradePolicy': 'Manual',
    'controller': {'resyncInterval': '4h', 'workers': 2},
    'apiRef': {'name': 'payments-api-status', 'namespace': NS},
    'statusDataTemplate': [{'forPath': 'status.ready', 'expression': '${ .x // "no" }'}],
    'deploy': {'targetRef': {'name': 'old-home'}},
}


def origin_cd():
    return {'metadata': {'name': 'payments-api', 'namespace': NS}, 'spec': copy.deepcopy(ORIGIN_SPEC)}


def fleet(chart, targets, extras=None, cd=None, err=False, may=None):
    extras = {'namespace': NS, 'name': 'payments-api'} if extras is None else extras
    resp = {}
    if extras.get('name'):
        resp['compdef'] = cd or origin_cd()
    resp['targets'] = 'ERROR' if err else {'items': targets}
    if may is not None:
        resp['mayTargets'] = [{'verb': 'list', 'group': 'core.krateo.io', 'resource': 'kubernetestargets', 'namespace': 'krateo-system', 'allowed': may}]
    out = tbi.resolve(chart, 'fleet-rollout-formdef', resp, extras)
    return out, extras


def fleet_values(chart, out, extras, json_values):
    """What the Form POSTs per fanned-out cluster: name and spec."""
    form = lambda path: tbi.widget(chart, 'Form', 'fleet-rollout', path, out, extras)
    name = tbi.jq(form(FLEET_NAME)[2:-1], {'json': json_values})
    spec = tbi.jq(form(FLEET_SPEC)[2:-1], {'json': json_values})
    return name, spec


def notices_of(out):
    return [n for n in out['notices'] if n.get('type') == 'warning']


def body(notice):
    """A notice's body paragraphs as the English text (each also names a catalog key: checked in check_notice_keys)."""
    return [p['text'] for p in notice['paragraphs']]


def enum_of(out):
    return out['schemaSpec']['properties']['clusters']['items']['enum']


def check_fleet_offers_only_what_can_take_a_deployment(chart):
    f = []
    out, ex = fleet(chart, fleet_targets())
    tbi.resolved_widget(chart, 'Form', 'fleet-rollout', out, ex, 'fleet-rollout (mixed targets)')
    enum = enum_of(out)
    expect(f, 'choices: the hub first, then the healthy targets of THIS namespace, by name', enum, [HUB, 'ok-2', 'prod-eu'])
    expect(f, 'no local sentinel', 'local' in enum, False)
    expect(f, 'the hub reads from the catalog while the stored value stays the hub word', out['optionLabels'],
           [{'name': 'clusters', 'options': [{'value': HUB, 'label': HUB, 'labelKey': 'app.shared.target.hub-label'}]}])
    warn = notices_of(out)
    expect(f, 'one warning notice', len(warn), 1)
    w = warn[0]
    expect(f, 'its title counts the clusters left out', w['title'], '4 clusters are left out')
    expect(f, 'each left-out cluster is named with its reason, in name order', body(w), [
        'edge-milan has not been probed yet.',
        'lab-35 runs v1.35.5, below the 1.36 floor.',
        'lab-reason is below the 1.36 floor.',
        'prod-us is Down: Unreachable.'])
    expect(f, 'the notice title and each paragraph name catalog keys with their words as params', (w['titleKey'], w['titleParams'], [(p['textKey'], p['textParams']) for p in w['paragraphs']]), (
        'app.shared.target-health.notice-excluded-title', {'n': 4}, [
            ('app.shared.target-health.why-unprobed', {'name': 'edge-milan'}),
            ('app.shared.target-health.why-below-version', {'name': 'lab-35', 'version': 'v1.35.5', 'floor': '1.36'}),
            ('app.shared.target-health.why-below', {'name': 'lab-reason', 'floor': '1.36'}),
            ('app.shared.target-health.why-down', {'name': 'prod-us', 'hasReason': 'yes', 'reasonCode': 'Unreachable', 'reasonText': 'Unreachable', 'floor': '1.36'})]))
    props = out['schemaSpec']['properties']
    expect(f, 'every field of the form names its title and help as catalog keys', (props['name']['titleKey'], props['name']['descriptionKey'], props['clusters']['titleKey'], props['clusters']['descriptionKey'],
           props['chart']['titleKey'], props['chart']['descriptionKey'], [props['chart']['properties'][k]['titleKey'] for k in ('url', 'repo', 'version')]),
           ('app.blueprints.fleet.field-name-title', 'app.blueprints.fleet.field-name-description', 'app.blueprints.fleet.field-clusters-title', 'app.blueprints.fleet.field-clusters-description',
            'app.blueprints.fleet.field-chart-title', 'app.blueprints.fleet.field-chart-description', ['app.blueprints.fleet.field-chart-url', 'app.blueprints.fleet.field-chart-repo', 'app.blueprints.fleet.field-chart-version']))
    expect(f, 'the clusters help names the namespace as {namespace}: `ns` is an i18next option name and would stop the message resolving',
           ('namespace' in props['clusters']['descriptionParams'], 'ns' in props['clusters']['descriptionParams']), (True, False))
    expect(f, 'the clusters help says, as params, whether the blueprint already runs here and whether no cluster can take a deployment', (props['clusters']['descriptionParams']['local'], props['clusters']['descriptionParams']['none']), ('no', 'no'))
    last_notice = out['notices'][-1]
    expect(f, 'the confirm copy is keyed too', (last_notice['titleKey'], [p['textKey'] for p in last_notice['paragraphs']]),
           ('app.blueprints.fleet.notice-title', ['app.blueprints.fleet.notice-body-one', 'app.blueprints.fleet.notice-body-two']))
    text = ' '.join(body(w)) + w['title']
    for other in ('staging', 'dead-elsewhere', 'team-payments'):
        if other in text:
            f.append(f'a target in another namespace is named in the notice: {other}')
    last = out['notices'][-1]
    expect(f, 'the confirm copy is an info notice, last', (last.get('type'), last['title']), (None, 'One confirm, one definition per cluster'))
    desc = out['schemaSpec']['properties']['clusters']['description']
    expect(f, 'the field says which namespace it lists', f'Only clusters in {NS} that can take a deployment are listed.' in desc, True)
    # Nothing to leave out: no warning, only the confirm copy.
    out, _ = fleet(chart, [target('prod-eu', 'Healthy', 'v1.36.2')])
    expect(f, 'all healthy: no warning', notices_of(out), [])
    # No target in this namespace can take a deployment: only the hub, and the page says how to unlock more.
    out, _ = fleet(chart, [target('staging', 'Healthy', 'v1.36.0', ns='team-payments')])
    expect(f, 'none usable: only the hub', enum_of(out), [HUB])
    if 'Register a cluster' not in out['schemaSpec']['properties']['clusters']['description']:
        f.append('none usable: the field does not say how to register a cluster')
    return f


def check_an_older_core_provider_with_no_reason(chart):
    """No Ready.reason (today's core-provider): the two message prefixes, then the message as it is, and
    the floor from status.version. A reason, when there is one, wins over the message."""
    f = []
    old = [
        target('prod-eu', 'Healthy', 'v1.36.2'),
        target('down-disc', 'Down', msg=DISCOVERY),
        target('down-cred', 'Down', msg=CREDENTIALS),
        target('down-other', 'Down', msg='something else entirely'),
        target('down-bare', 'Down'),
        target('old-version', 'Healthy', 'v1.35.9'),
        target('down-auth', 'Down', msg=DISCOVERY, reason='AuthFailed'),
        target('down-creds-reason', 'Down', msg='x', reason='CredentialsUnreadable'),
    ]
    out, _ = fleet(chart, old)
    expect(f, 'only the healthy one is offered', enum_of(out), [HUB, 'prod-eu'])
    expect(f, 'reasons', body(notices_of(out)[0]), [
        'down-auth is Down: Credential rejected.',
        'down-bare is Down.',
        'down-cred is Down: Credentials unreadable.',
        'down-creds-reason is Down: Credentials unreadable.',
        'down-disc is Down: Discovery failed.',
        'down-other is Down: something else entirely.',
        'old-version runs v1.35.9, below the 1.36 floor.'])
    # A Healthy connection with Ready False for a reason that is not the floor is not offered either.
    out, _ = fleet(chart, [target('odd', 'Healthy', 'v1.36.0', ready='False', reason='CredentialsUnreadable')])
    expect(f, 'healthy but not ready: left out and named', (enum_of(out), body(notices_of(out)[0])),
           ([HUB], ['odd is not ready: Credentials unreadable.']))
    # An unparseable version is not "below".
    out, _ = fleet(chart, [target('weird', 'Healthy', 'dev-build')])
    expect(f, 'unparseable version is offered', enum_of(out), [HUB, 'weird'])
    return f


def check_credentials_not_explicit(chart):
    """core-provider 2.13.183: Ready=False, reason CredentialsNotExplicit. Left out and named with its own label; an unknown reason is left out with the message; a healthy target is offered."""
    f = []
    out, _ = fleet(chart, [target('prod-eu', 'Healthy', 'v1.36.2'),
                           target('down-explicit', 'Down', msg='kubeconfig user gets its credential from exec', reason='CredentialsNotExplicit'),
                           target('down-future', 'Down', msg='a reason from the future', reason='SomeFutureReason')])
    expect(f, 'only the healthy one is offered', enum_of(out), [HUB, 'prod-eu'])
    expect(f, 'named: its own label; an unknown reason says the message', body(notices_of(out)[0]),
           ['down-explicit is Down: Credential not in the Secret.', 'down-future is Down: a reason from the future.'])
    return f


def check_many_exclusions_are_capped(chart):
    f = []
    out, _ = fleet(chart, [target(f'down-{i:02d}', 'Down', msg=DISCOVERY) for i in range(11)])
    w = notices_of(out)[0]
    expect(f, 'title counts all', w['title'], '11 clusters are left out')
    expect(f, 'eight named and the rest counted', (len(body(w)), body(w)[-1]), (9, 'and 3 more.'))
    out, _ = fleet(chart, [target('only', 'Down', msg=DISCOVERY)])
    expect(f, 'one reads in the singular', notices_of(out)[0]['title'], '1 cluster is left out')
    return f


def check_a_failed_read_is_not_no_clusters(chart):
    f = []
    out, ex = fleet(chart, [], err=True)
    expect(f, 'only the hub', enum_of(out), [HUB])
    expect(f, 'one warning that says the list could not be read', [n['title'] for n in notices_of(out)], ['The clusters could not be read'])
    out, _ = fleet(chart, [])
    expect(f, 'an empty registry is not a warning', notices_of(out), [])
    return f


def check_a_missing_right_is_not_no_clusters(chart):
    """The list is filtered by the caller's right: without it the answer is an EMPTY list, no error. The access review tells
    "not visible with your access" from "none registered": the first says so and does not tell the person to register one."""
    f = []
    out, ex = fleet(chart, [], may=False)
    expect(f, 'only the hub', enum_of(out), [HUB])
    expect(f, 'one warning, in the words of the access', [n['title'] for n in notices_of(out)], ['Clusters are not visible with your access'])
    desc = out["schemaSpec"]["properties"]["clusters"]["description"]
    expect(f, 'the field does not say to register a cluster', 'Register a cluster' in desc, False)
    expect(f, 'its key says none: no', out['schemaSpec']['properties']['clusters']['descriptionParams']['none'], 'no')
    out, _ = fleet(chart, [], may=None)
    expect(f, 'no answer from the access stage says nothing (as the list says)', (notices_of(out), 'Register a cluster' in out['schemaSpec']['properties']['clusters']['description']), ([], True))
    out, _ = fleet(chart, [], may=True)
    expect(f, 'allowed and empty is the plain "none registered"', (notices_of(out), 'Register a cluster' in out['schemaSpec']['properties']['clusters']['description']), ([], True))
    out, _ = fleet(chart, [target('prod-eu', 'Healthy', 'v1.36.2')], may=True)
    expect(f, 'allowed with a cluster: no warning', notices_of(out), [])
    return f


def check_fleet_carries_the_origin_spec(chart):
    f = []
    out, ex = fleet(chart, fleet_targets())
    expect(f, 'specBase is the origin spec without its deploy', out['specBase'],
           {k: v for k, v in ORIGIN_SPEC.items() if k != 'deploy'})
    values = {'name': 'payments-api', 'clusters': 'prod-eu',
              'chart': {'url': ORIGIN_SPEC['chart']['url'], 'repo': '', 'version': '1.4.2'}}
    name, spec = fleet_values(chart, out, ex, values)
    expect(f, 'named <prefix>-<cluster>', name, 'payments-api-prod-eu')
    want = copy.deepcopy(ORIGIN_SPEC)
    want['deploy'] = {'targetRef': {'name': 'prod-eu'}}
    expect(f, 'the spec: the origin\'s, with the target as its deploy (chart settings, policy, controller, apiRef, statusDataTemplate kept)', spec, want)
    # The form's chart fields win; an empty one never blanks the origin's.
    values['chart'] = {'url': ORIGIN_SPEC['chart']['url'], 'repo': '', 'version': '1.5.0'}
    _, spec = fleet_values(chart, out, ex, values)
    expect(f, 'an edited chart version wins, the rest of the chart stays', (spec['chart']['version'], spec['chart']['insecureSkipVerifyTLS'], 'repo' in spec['chart']),
           ('1.5.0', True, False))
    # The hub: its own wording, a name that is a valid object name, and no deploy at all.
    values['clusters'] = HUB
    name, spec = fleet_values(chart, out, ex, values)
    expect(f, 'the hub is named <prefix>-hub', name, 'payments-api-hub')
    expect(f, 'the hub has no deploy', 'deploy' in spec, False)
    keep = lambda s: {k: v for k, v in s.items() if k not in ('deploy', 'chart')}
    expect(f, 'the hub keeps the rest of the origin spec', keep(spec), keep(ORIGIN_SPEC))
    # An origin with only a chart still works (nothing else to carry).
    bare = {'metadata': {'name': 'b', 'namespace': NS}, 'spec': {'chart': {'url': 'oci://x/y', 'version': '1'}}}
    out2, ex2 = fleet(chart, fleet_targets(), extras={'namespace': NS, 'name': 'b'}, cd=bare)
    values = {'name': 'b', 'clusters': 'ok-2', 'chart': {'url': 'oci://x/y', 'repo': '', 'version': '1'}}
    _, spec = fleet_values(chart, out2, ex2, values)
    expect(f, 'a bare chart', spec, {'chart': {'url': 'oci://x/y', 'version': '1'}, 'deploy': {'targetRef': {'name': 'ok-2'}}})
    return f


def check_fleet_lands_on_the_blueprint(chart):
    f = []
    out, ex = fleet(chart, fleet_targets())
    route = tbi.widget(chart, 'Form', 'fleet-rollout', FLEET_ROUTE, out, ex)
    expect(f, 'after a rollout: the blueprint\'s page', route, f'/blueprints/{NS}/payments-api')
    action = chart.get('Form', 'fleet-rollout')['spec']['widgetData']['actions']['rest'][0]
    expect(f, 'the static route is not /compositions either', action['onSuccessNavigateTo'], '/blueprints')
    expect(f, 'it is still a fan-out, and the only navigation is onSuccessNavigateTo',
           (action['fanOutPath'], 'onEventNavigateTo' in action), ('clusters', False))
    out, ex = fleet(chart, [], extras={})
    expect(f, 'with no blueprint named: the blueprints list', tbi.widget(chart, 'Form', 'fleet-rollout', FLEET_ROUTE, out, ex), '/blueprints')
    return f


def check_a_private_chart_offers_the_usual_list(chart):
    """core-provider 2.13.156 projects the chart credential to a target (both forms), so a private chart
    is offered every usable cluster, with no notice, and the credentials travel with the definition."""
    f = []
    for label, credentials in (('username+passwordRef', CREDENTIALS_REF), ('pullSecretRef', {'pullSecretRef': {'name': 'ps', 'namespace': 'x'}})):
        private = origin_cd()
        private['spec']['chart']['credentials'] = credentials
        out, ex = fleet(chart, fleet_targets(), cd=private)
        expect(f, f'private chart ({label}): the usual list', enum_of(out), [HUB, 'ok-2', 'prod-eu'])
        expect(f, f'private chart ({label}): no private-chart notice', [n['title'] for n in notices_of(out) if 'rivate' in n['title']], [])
        values = {'name': 'payments-api', 'clusters': HUB, 'chart': {'url': ORIGIN_SPEC['chart']['url'], 'repo': '', 'version': '1.4.2'}}
        _, spec = fleet_values(chart, out, ex, values)
        expect(f, f'private chart ({label}): the credentials are carried', spec['chart']['credentials'], credentials)
    return f


def check_a_target_that_is_the_hub_is_left_out(chart):
    """core-provider 2.13.156 (#767): Ready=False, reason TargetIsHub on a Healthy connection means the target IS
    this platform's own cluster. It is left out like any other bad target, and named with that reason."""
    f = []
    hub_self = target('self', 'Healthy', 'v1.36.2', ready='False', reason='TargetIsHub', msg='the target\'s kube-system UID equals the hub\'s')
    want = 'self is the platform\'s own cluster: deploy here with a local blueprint.'
    out, _ = fleet(chart, [target('prod-eu', 'Healthy', 'v1.36.2'), hub_self])
    expect(f, 'fleet: not offered', enum_of(out), [HUB, 'prod-eu'])
    expect(f, 'fleet: named with the reason', [(n['title'], body(n)) for n in notices_of(out)], [('1 cluster is left out', [want])])
    # An older core-provider writes no such reason: a Healthy, Ready target is offered, as before.
    out, _ = fleet(chart, [target('self', 'Healthy', 'v1.36.2')])
    expect(f, 'older core-provider: offered, nothing named', (enum_of(out), notices_of(out)), ([HUB, 'self'], []))
    return f


def check_install_leaves_out_a_target_that_is_the_hub(chart):
    f = []
    hub_self = target('self', 'Healthy', 'v1.36.2', ready='False', reason='TargetIsHub', msg='the target\'s kube-system UID equals the hub\'s')
    want = 'self is the platform\'s own cluster: deploy here with a local blueprint.'
    out, _ = install(chart, [target('prod-eu', 'Healthy', 'v1.36.2'), hub_self])
    expect(f, 'install: not offered', name_field(out)['enum'], [HUB, 'prod-eu'])
    expect(f, 'install: named with the reason', [body(n) for n in notices_of(out)], [[want]])
    out, _ = install(chart, [target('self', 'Healthy', 'v1.36.2')])
    expect(f, 'older core-provider: offered, nothing named', (name_field(out)['enum'], notices_of(out)), ([HUB, 'self'], []))
    return f


def check_install_credentials_not_explicit(chart):
    """Marketplace install: CredentialsNotExplicit is left out and named with its own label; an unknown reason says its message; a healthy target is offered."""
    f = []
    out, _ = install(chart, [target('prod-eu', 'Healthy', 'v1.36.2'),
                             target('down-explicit', 'Down', msg='kubeconfig user gets its credential from exec', reason='CredentialsNotExplicit'),
                             target('down-future', 'Down', msg='a reason from the future', reason='SomeFutureReason')])
    expect(f, 'install: only the healthy one is offered', name_field(out)['enum'], [HUB, 'prod-eu'])
    expect(f, 'install: named', [body(n) for n in notices_of(out)],
           [['down-explicit is Down: Credential not in the Secret.', 'down-future is Down: a reason from the future.']])
    return f


def check_a_local_origin_does_not_offer_the_hub(chart):
    """An origin with no deploy.targetRef already runs on this platform: a hub definition would duplicate it."""
    f = []
    local = origin_cd()
    del local['spec']['deploy']
    out, ex = fleet(chart, fleet_targets(), cd=local)
    expect(f, 'local origin: the targets only, no hub', enum_of(out), ['ok-2', 'prod-eu'])
    desc = out['schemaSpec']['properties']['clusters']['description']
    expect(f, 'the field says why', desc.startswith('This blueprint already runs on this platform. '), True)
    expect(f, 'the exclusions are still named', notices_of(out)[0]['title'], '4 clusters are left out')
    # A remote origin keeps the hub and says nothing of the sort.
    out, _ = fleet(chart, fleet_targets())
    expect(f, 'remote origin: the hub is offered, no such note', (HUB in enum_of(out), 'already runs' in out['schemaSpec']['properties']['clusters']['description']), (True, False))
    # No cluster usable and a local origin: nothing to choose, and the field says how to unlock some.
    out, _ = fleet(chart, [], cd=local)
    expect(f, 'local origin, no clusters: no choices', enum_of(out), [])
    if 'Register a cluster' not in out['schemaSpec']['properties']['clusters']['description']:
        f.append('local origin, no clusters: does not say how to register one')
    return f


def check_the_button_says_deploy_to_clusters(chart):
    f = []
    button = chart.get('Button', 'blueprint-detail-fleet')['spec']['widgetData']
    expect(f, 'button label', button['label'], 'Deploy to clusters')
    expect(f, 'drawer title', button['actions']['openDrawer'][0]['title'], 'Deploy to clusters')
    form = chart.get('Form', 'fleet-rollout')['spec']['widgetData']
    expect(f, 'primary', form['buttonConfig']['primary']['label'], 'Deploy to clusters')
    for d in chart.docs:
        if 'Deploy to fleet' in str(d.get('spec', '')):
            f.append(f'{d["kind"]} {d["metadata"]["name"]} still says "Deploy to fleet"')
    return f


# ---------------------------------------------------------------------------------------------
# Marketplace install
# ---------------------------------------------------------------------------------------------

def install(chart, targets, err=False, name='my-bp'):
    resp = copy.deepcopy(tbi.MERGED)
    resp['targets'] = 'ERROR' if err else {'items': targets}
    extras = {'name': name}
    out = tbi.resolve(chart, 'blueprint-install-formdef', resp, extras)
    tbi.resolved_widget(chart, 'Form', 'blueprint-install', out, extras, f'blueprint-install ({len(targets)} targets)')
    return out, extras


def install_specs(chart, out, extras, json_values):
    """The `spec` the install form POSTs, by both of its writers (plain, and with a status projection)."""
    specs = []
    for path in (PLAIN, PROJECTED):
        expr = tbi.widget(chart, 'Form', 'blueprint-install', path, out, extras)
        specs.append(tbi.jq(expr[2:-1], {'json': json_values}))
    return specs


def name_field(out):
    return out['schemaSpec']['properties']['deploy']['properties']['targetRef']['properties']['name']


def check_install_offers_the_same_list(chart):
    f = []
    out, ex = install(chart, fleet_targets())
    field = name_field(out)
    expect(f, 'Deploy to cluster: the hub, then the usable targets of this namespace', field['enum'], [HUB, 'ok-2', 'prod-eu'])
    expect(f, 'the hub is the default', (field['default'], field['title']), (HUB, 'Deploy to cluster'))
    expect(f, 'the hub is pre-filled', out['initialValues']['deploy'], {'targetRef': {'name': HUB}})
    expect(f, 'the field says which namespace and why', f'only clusters in {NS} that can take a deployment' in field['description'], True)
    warn = notices_of(out)
    expect(f, 'the same exclusions, named with their reasons', [(n['title'], body(n)) for n in warn], [(
        '4 clusters are left out', [
            'edge-milan has not been probed yet.',
            'lab-35 runs v1.35.5, below the 1.36 floor.',
            'lab-reason is below the 1.36 floor.',
            'prod-us is Down: Unreachable.'])])
    expect(f, 'and the hub word the form drops', out['hub'], HUB)
    # THE SAME LIST as Deploy to clusters, from the same definition.
    fleet_out, _ = fleet(BLUEPRINTS, fleet_targets())
    expect(f, 'identical to Deploy to clusters', (field['enum'], warn[0]), (enum_of(fleet_out), notices_of(fleet_out)[0]))
    return f


def check_install_posts_no_deploy_for_the_hub(chart):
    f = []
    out, ex = install(chart, fleet_targets())
    base = {'name': 'my-bp', 'namespace': NS, 'chart': {'url': 'oci://x/y', 'version': '1'}}
    # The hub, as the form holds it by default: no deploy in the POSTed spec, by either writer.
    for spec in install_specs(chart, out, ex, dict(base, deploy={'targetRef': {'name': HUB}})):
        expect(f, 'hub: no deploy', 'deploy' in spec, False)
        expect(f, 'hub: the rest is kept', (spec['chart'], spec['upgradePolicy']), ({'url': 'oci://x/y', 'version': '1'}, 'Automatic'))
    # A cluster: its targetRef.
    for spec in install_specs(chart, out, ex, dict(base, deploy={'targetRef': {'name': 'prod-eu'}})):
        expect(f, 'cluster: the targetRef', spec['deploy'], {'targetRef': {'name': 'prod-eu'}})
    # Nothing in deploy (the section never opened): none either.
    for spec in install_specs(chart, out, ex, base):
        expect(f, 'untouched: no deploy', 'deploy' in spec, False)
    return f


def check_install_with_no_registered_cluster_is_unchanged(chart):
    f = []
    out, ex = install(chart, [])
    field = name_field(out)
    expect(f, 'no choices, no default, no hub pre-fill', ('enum' in field, 'default' in field, 'deploy' in out['initialValues']), (False, False, False))
    expect(f, 'no cluster notices (the install summary line is not about clusters)', [n for n in out['notices'] if not n.get('titleKey', '').startswith('app.marketplace.install.summary-')], [])
    # Targets exist but none in this namespace: the field is shown (hub only), nothing is named for them.
    out, ex = install(chart, [target('staging', 'Healthy', 'v1.36.0', ns='team-payments')])
    expect(f, 'another namespace only: hub only', name_field(out)['enum'], [HUB])
    expect(f, '... and nothing named', notices_of(out), [])
    return f


def check_install_no_longer_warns_about_private_charts(chart):
    """The install form carried a notice beside the field while core-provider could not copy a chart credential; it is gone."""
    f = []
    ours = lambda out: [n for n in out['notices'] if 'rivate' in n['title']]
    for label, targets, err in (('a remote cluster offered', fleet_targets(), False), ('all Down', [target('d', 'Down', msg=DISCOVERY)], False),
                                ('no targets', [], False), ('failed read', [], True)):
        out, _ = install(chart, targets, err=err)
        expect(f, f'{label}: no private-chart notice', ours(out), [])
    return f


def check_the_forms_declare_the_notices(chart):
    f = []
    paths = [e['forPath'] for e in chart.get('Form', 'blueprint-install')['spec']['widgetDataTemplate']]
    expect(f, 'blueprint-install writes notices', 'notices' in paths, True)
    paths = [e['forPath'] for e in BLUEPRINTS.get('Form', 'fleet-rollout')['spec']['widgetDataTemplate']]
    expect(f, 'fleet-rollout writes notices', 'notices' in paths, True)
    return f


FLEET_CHECKS = [check_fleet_offers_only_what_can_take_a_deployment, check_an_older_core_provider_with_no_reason, check_credentials_not_explicit,
                check_many_exclusions_are_capped, check_a_failed_read_is_not_no_clusters, check_a_missing_right_is_not_no_clusters, check_fleet_carries_the_origin_spec,
                check_fleet_lands_on_the_blueprint, check_a_private_chart_offers_the_usual_list, check_a_target_that_is_the_hub_is_left_out, check_a_local_origin_does_not_offer_the_hub, check_the_button_says_deploy_to_clusters]
INSTALL_CHECKS = [check_install_offers_the_same_list, check_install_credentials_not_explicit, check_install_posts_no_deploy_for_the_hub,
                  check_install_with_no_registered_cluster_is_unchanged, check_install_no_longer_warns_about_private_charts, check_install_leaves_out_a_target_that_is_the_hub, check_the_forms_declare_the_notices]


def main():
    global BLUEPRINTS
    args = sys.argv[1:]
    crds_dir = None
    if '--crds' in args:
        crds_dir = args[args.index('--crds') + 1]
    elif '--floor' in args:
        pinned = _load('pinned', 'lint-pinned-crds.py')
        version, crds_dir = pinned.floor_crds('blueprints-page', 'marketplace-page')
        print(f'validating against frontend-crds {version}, the higher floor of the two charts')
    BLUEPRINTS = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'blueprints-page')))
    market = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'marketplace-page')))
    failed = total = 0
    for chart, checks in ((BLUEPRINTS, FLEET_CHECKS), (market, INSTALL_CHECKS)):
        for check in checks:
            total += 1
            try:
                problems = check(chart)
            except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError, ValueError) as exc:
                problems = [f'{type(exc).__name__}: {exc}']
            print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
            for p in dict.fromkeys(problems):
                print(f'        {p}')
            failed += bool(problems)
    if crds_dir:
        total += 1
        problems = tbi.validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} resolved widgets validate against their CRDs')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}{"" if crds_dir else "; resolved widgets NOT validated (no --crds / --floor)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
