#!/usr/bin/env python3
"""The Alerts list links each alert to the service (composition) it is about, from the alert's own card and, in the table, from a Composition column.

THE RULE is the alert page's (portal.compositionLinkDefs, test-alert-composition-link.py): the five krateo.io/composition-* labels all there, the
composition in the alert's own namespace, the alert not marked about-composition "false", and the CALLER may GET the composition (an `access`
stage on their own RBAC; FAILS CLOSED: only an explicit yes draws the link, so no new right is needed and nobody is sent to a page that refuses them).

THE COST: two stages, none per alert. compdefs is ONE read of the CompositionDefinitions the caller may list (their served versions; a resource path, so cached; NOT the discovery document, which is never cached), compaccess
one check per DISTINCT composition, so 100 alerts about 12 compositions make 12 checks. An alert without the labels asks for nothing.

THE PAGE when no alert has a service is the page it was: no button on a card (visibleWhenKey) and no Composition column.

Runs the chart's own jq. Controls: the checks are run against a mutant (the access gate failing open) and must fail there. JQ=<gojq> runs the same on snowplow's engine.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)

G = 'composition.krateo.io'
NS = 'team-a'
L = 'krateo.io/composition-'


def alert(name, comp=None, plural='webapps', kind='WebApp', ns=NS, cns=None, about=None, drop=None):
    labels = {}
    if comp:
        labels = {L + 'namespace': cns or ns, L + 'name': comp, L + 'kind': kind, L + 'group': G, L + 'resource': plural}
        if drop:
            labels.pop(L + drop)
    ann = {} if about is None else {'observability.krateo.io/about-composition': about}
    return {'metadata': {'name': name, 'namespace': ns, 'labels': labels, 'annotations': ann},
            'spec': {'displayName': name, 'description': 'd', 'threshold': 1, 'thresholdType': 'above', 'interval': '5m'},
            'status': {'state': 'OK', 'type': 'Logs', 'hyperdxAlertId': 'h-' + name}}


ALERTS = [alert('a-shop', 'shop'), alert('a-backup', 'backup-copy', 'backups', 'Backup'), alert('a-shop-2', 'shop'),
          alert('a-none'), alert('a-denied', 'vault-prod', 'vaults', 'Vault'), alert('a-other-ns', 'queue', cns='team-b'),
          alert('a-no-about', 'shop', about='false'), alert('a-partial', 'shop', drop='kind')]
READABLE = {('webapps', 'shop'), ('backups', 'backup-copy')}
def defs(*rows):
    """The CompositionDefinitions list as the API answers it: (plural, kind, version[, group]) -> an item with status.resource / apiVersion / kind."""
    return {'items': [{'status': {'resource': r[0], 'kind': r[1], 'apiVersion': (r[3] if len(r) > 3 else G) + '/' + r[2]}} for r in rows]}


DEFS = defs(('webapps', 'WebApp', 'v1-0-0'), ('backups', 'Backup', 'v1-0-0'), ('vaults', 'Vault', 'v1-0-0'), ('queues', 'Queue', 'v1-0-0'))


def access_for(alerts, readable=READABLE):
    seen = []
    for a in alerts:
        lab = a['metadata']['labels']
        if lab and L + 'kind' in lab and lab[L + 'namespace'] == a['metadata']['namespace']:
            key = (lab[L + 'resource'], lab[L + 'name'])
            if key not in seen:
                seen.append(key)
    return [{'verb': 'get', 'group': G, 'resource': r, 'namespace': NS, 'name': n, 'allowed': (r, n) in readable} for r, n in seen]


def raw(alerts, access='auto'):
    d = {'alerts': {'items': alerts}, 'incidents': {'items': []}, 'listAll': {'allowed': True}, 'readNamespaces': {'items': [{'metadata': {'name': NS}}]},
         'compdefs': DEFS}
    if access == 'auto':
        d['compaccess'] = access_for(alerts)
    elif access is not None:
        d['compaccess'] = access
    return d


def expect(f, what, got, want):
    if got != want:
        f.append(f'{what}: got {got!r}, want {want!r}')


def stage(ra, name):
    return next(s for s in ra['spec']['api'] if s['name'] == name)


def checks(ch, ra_override=None):
    f = []
    ra = ch.get('RESTAction', 'obs-alerts')
    if ra_override:
        ra = ra_override(ra)
        ch.get = lambda kind, name, _o=ch.get, _r=ra: _r if (kind, name) == ('RESTAction', 'obs-alerts') else _o(kind, name)
    out = tbi.resolve(ch, 'obs-alerts', raw(ALERTS), {'status': 'all'})
    rows = {r['routeName']: r for r in out['rows']}
    expect(f, 'the alerts with a link: labels all there, own namespace, readable, not about=false',
           sorted(k for k, r in rows.items() if r['compLinked'] == 'true'), ['a-backup', 'a-shop', 'a-shop-2'])
    expect(f, 'the link: name, namespace, version and kind', (rows['a-backup']['compName'], rows['a-backup']['compNs'], rows['a-backup']['compQuery']),
           ('backup-copy', NS, '?apiVersion=composition.krateo.io%2Fv1-0-0&kind=Backup'))
    expect(f, 'the words come as a catalog key and its value', (rows['a-shop']['compOpenKey'], rows['a-shop']['compOpenParams']), ('app.alerts.cards.open-service', {'name': 'shop'}))
    for n in ('a-none', 'a-denied', 'a-other-ns', 'a-no-about', 'a-partial'):
        expect(f, f'{n}: no link, no key, no route', (rows[n]['compLinked'], rows[n]['compOpenKey'], rows[n]['compRoute'], rows[n]['compShown']), ('false', '', '', ''))
    # FAILS CLOSED: an access check that was not answered, or not asked, draws nothing.
    for what, acc in (('not answered', None), ('answered empty', [])):
        o = tbi.resolve(ch, 'obs-alerts', raw(ALERTS, acc), {'status': 'all'})
        expect(f, f'access {what}: no alert is linked', [r['routeName'] for r in o['rows'] if r['compLinked'] == 'true'], [])
    # THE COST: none per alert.
    many = [alert(f'a{i}', f'svc-{i % 12}', 'backups' if i % 2 else 'webapps', 'Backup' if i % 2 else 'WebApp') for i in range(100)]
    it = lambda s, d: tbi.jq(stage(ra, s)['dependsOn']['iterator'], d)
    expect(f, '100 alerts about 12 compositions: one access check per composition', len(it('compaccess', {'alerts': {'items': many}})), 12)
    expect(f, '8 mixed alerts: the checks cover the composition once however many alerts share it', len(it('compaccess', {'alerts': {'items': ALERTS}})), 3)
    none = {'alerts': {'items': [alert('x'), alert('y')]}}
    expect(f, 'alerts without the labels ask for nothing', len(it('compaccess', none)), 0)
    expect(f, 'the check asks for GET on the composition by name', stage(ra, 'compaccess')['access'], {'verb': 'get', 'group': '${ .group }', 'resource': '${ .resource }', 'namespace': '${ .namespace }', 'name': '${ .name }'})
    expect(f, 'the two stages go on when one fails', [stage(ra, s).get('continueOnError') for s in ('compdefs', 'compaccess')], [True, True])
    # THE VERSION comes from a CACHEABLE read: the definitions list under the caller's own gate, not a discovery document (a non-resource path is never cached by snowplow: the list was recomputed on every load).
    names = [st['name'] for st in ra['spec']['api']]
    expect(f, 'no discovery stage (/apis/<group>) is left in the list', [st['path'] for st in ra['spec']['api'] if str(st.get('path', '')).startswith('${ "/apis/" + .group')], [])
    expect(f, 'no stage named compgroup or compversions', [n for n in names if n in ('compgroup', 'compversions')], [])
    cd = stage(ra, 'compdefs')
    expect(f, 'compdefs: the definitions the caller may list, as the compositions list reads them', (cd['path'], cd['verb'], cd['userAccessFilter']),
           ('/apis/core.krateo.io/v1alpha1/compositiondefinitions', 'GET', {'verb': 'list', 'group': 'core.krateo.io', 'resource': 'compositiondefinitions', 'namespaceFrom': '.metadata.namespace'}))
    # the version in the link: the highest served version of that group+resource+kind (by numbers), and NO link version when the caller may not list definitions (never a wrong one)
    two = defs(('webapps', 'WebApp', 'v1-0-0'), ('webapps', 'WebApp', 'v1-10-0'), ('webapps', 'WebApp', 'v1-9-0'), ('webapps', 'WebApp', 'v9-9-9', 'other.example.io'))
    q = lambda defs, **kw: next(r for r in tbi.resolve(ch, 'obs-alerts', dict(raw(ALERTS), compdefs=defs), {'status': 'all'})['rows'] if r['routeName'] == 'a-shop')['compQuery']
    expect(f, 'the highest version by numbers, in the alert\'s own group', q(two), '?apiVersion=composition.krateo.io%2Fv1-10-0&kind=WebApp')
    expect(f, 'definitions not listable (none): the link has no version', q(defs()), '')
    # THE CARD.
    lst = ch.get('Listy', 'alerts-cards')['spec']['widgetData']
    act = lst['itemTemplate']['rowActions']
    expect(f, 'the card action: shown only where the alert has a service, its words per row', [(a['actionId'], a.get('visibleWhenKey'), a.get('labelKeyField'), a.get('labelParamsField'), a.get('type')) for a in act],
           [('open-service', 'compLinked', 'compOpenKey', 'compOpenParams', 'default')])
    expect(f, 'the card action opens the composition from the row', lst['actions']['navigate'], [{'id': 'open-service', 'type': 'navigate', 'path': '/compositions/${compNs}/${compName}${compQuery}'}])
    expect(f, 'the whole card still opens the alert', lst['itemTemplate']['navigateTo'], '/alerts/{routeNs}/{routeName}')
    # THE TABLE.
    tb = ch.get('Table', 'obs-alerts')
    static = [c['valueKey'] for c in tb['spec']['widgetData']['columns']]
    cols = lambda o: [c['valueKey'] for c in tbi.resolved_widget(ch, 'Table', 'obs-alerts', o, {}, 'table')['spec']['widgetData']['columns']]
    expect(f, 'an alert with a service: Composition right after State', cols(out), ['name', 'state', 'service', 'firesWhen', 'severity', 'interval', 'incidents'])
    o2 = tbi.resolve(ch, 'obs-alerts', raw([alert('x'), alert('y', 'vault-prod', 'vaults', 'Vault')]), {'status': 'all'})
    expect(f, 'no alert with a service: the columns the page always had', cols(o2), static)
    return f


def main():
    ch = tbi.Chart(tbi.render(os.path.join(HERE, '..', 'helm', 'alerts-page')))
    f = checks(ch)
    for p in f:
        print(f'FAIL {p}')
    # CONTROL: the access gate failing open (a missing answer counts as yes) must be noticed.
    def open_gate(ra):
        import copy
        r = copy.deepcopy(ra)
        old = '.[0].allowed) != true'
        assert old in r['spec']['filter'], 'the access gate is not where the control expects it'
        r['spec']['filter'] = r['spec']['filter'].replace(old, '.[0].allowed) == false')
        return r
    got = checks(tbi.Chart(tbi.render(os.path.join(HERE, '..', 'helm', 'alerts-page'))), open_gate)
    hit = [g for g in got if 'access not answered' in g or 'access answered empty' in g]
    bad = 0
    if hit:
        print(f'ok   control "the access gate fails open": fails ({hit[0][:110]})')
    else:
        print(f'FAIL control "the access gate fails open": the checks did not fail on it ({got[:2] or "none"})')
        bad = 1
    if not f:
        print('ok   alerts service link: rule, fails closed, cost per distinct composition, card action, Composition column only with a service')
    return len(f) + bad


if __name__ == '__main__':
    sys.exit(main())
