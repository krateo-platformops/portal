#!/usr/bin/env python3
"""
test-settings-registries — Settings > Marketplace: the registry list, the Add page's test result, and the writes.

WHAT IT GUARDS (resolved on fixtures shaped like the objects the fetcher Job writes; every resolved widget is
validated against its CRD with --crds):
  1. The list: the built-in registry first, from the installer's catalog (counts and index date, "Built in", no actions);
     then each MarketplaceRegistry with listed/total, the index date, the registry's own last-fetch result, who added it,
     and its On/Off state. A registry never fetched says so (nothing invented); a failed fetch shows the registry's words.
  2. Row actions: Turn off only on an enabled added registry, Turn on only on a disabled one, Remove on every added one and
     never on the built-in. Remove is a DELETE that must be confirmed by typing the registry's name; all three name a
     sentinel ref, so a write with no row cannot happen.
  3. The Add page's test result has four states and says which: waiting, succeeded, failed (the registry's message), and
     unavailable (the policy that starts the fetch is off, or no such probe). Save is on only for a current success;
     what Save creates is exactly the probe's spec; Test again raises spec.attempt.
  4. Live fetch off (an air-gapped install) is said plainly on the tab.
  5. The tab reads the same ConfigMap names and annotation as the portal chart's marketplace.* values.
  6. A person is never given a Secret or `create jobs`: the editors' Role names neither.

Usage: test-settings-registries.py [--crds DIR]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds',), positionals=1)
import importlib.util
import os
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tbi = _load('tbi', 'test-builder-install.py')
expect = tbi.expect
CHART = None
RA = 'marketplace-registries'
PROBE_RA = 'registry-probe'
ANN = 'krateo.io/kind'


def entries(*listed, unlisted=0):
    e = {n: [{'name': n, 'version': '1.0.0', 'annotations': {ANN: 'outcome'}}] for n in listed}
    for i in range(unlisted):
        e[f'other-{i}'] = [{'name': f'other-{i}', 'version': '1.0.0'}]
    return e


import json


def cm(entries_, generated='2026-12-12T09:14:00Z'):
    return json.dumps({'generated': generated, 'entries': entries_})


BUILTIN = {'data': {'blueprints-index.json': cm(entries('a', 'b', unlisted=3), '2026-12-14T00:00:00Z')}}
INDEX = {'data': {'acme.json': cm(entries('x', 'y', 'z', unlisted=2))}}


def reg(name, url, enabled=True, status=None, by=None, cred=None):
    o = {'metadata': {'name': name, 'annotations': {'marketplace.krateo.io/created-by': by} if by else {}},
         'spec': {'url': url, 'enabled': enabled}}
    if cred:
        o['spec']['credentialsRef'] = {'name': cred}
    if status:
        o['status'] = status
    return o


REGS = {'items': [
    reg('acme', 'https://charts.acme.example/helm', status={'ok': True, 'result': 'OK', 'lastFetchTime': '2026-12-14T04:30:00Z', 'entriesTotal': 5, 'indexGenerated': '2026-12-12T09:14:00Z'}, by='priya', cred='acme-charts-endpoint'),
    reg('broken', 'https://broken.example', status={'ok': False, 'result': '401 Unauthorized', 'lastFetchTime': '2026-12-14T07:50:00Z'}),
    reg('fresh', 'https://fresh.example'),
    reg('parked', 'https://parked.example', enabled=False, status={'ok': False, 'result': 'Disabled'}),
]}


def rows(out):
    doc = tbi.resolved_widget(CHART, 'Table', 'marketplace-registries', out, {}, 'marketplace-registries')
    return [{c['valueKey']: c for c in row} for row in doc['spec']['widgetData']['dataSource']]


def check_list():
    f = []
    out = tbi.resolve(CHART, RA, {'regs': REGS, 'index': INDEX, 'builtin': BUILTIN}, {})
    r = rows(out)
    expect(f, 'registries in order', [x['registry']['stringValue'] for x in r], ['krateo-blueprints', 'acme', 'broken', 'fresh', 'parked'])
    b = r[0]
    expect(f, 'built-in: source, listed, no actions', (b['registry']['secondaryTextKey'], b['listed']['stringValueParams'], b['actRmNone']['stringValue'], b['actOff']['stringValue']),
           ('app.settings.registries.source-builtin', {'listed': 2, 'total': 5}, 'false', 'false'))
    a = r[1]
    expect(f, 'acme: listed of total, added by, OK tag', (a['listed']['stringValueParams'], a['registry']['secondaryTextParams'], a['result']['stringValue'], a['result']['color']),
           ({'listed': 3, 'total': 5}, {'name': 'priya'}, 'OK', 'green'))
    expect(f, 'the name carries who added it as its own second line, and there is no Source column',
           ([c['valueKey'] for c in CHART.get('Table', 'marketplace-registries')['spec']['widgetData']['columns']].count('source'), a['registry']['secondaryText']), (0, 'Added here by priya'))
    expect(f, 'the Remove confirmation names the credentials Secret the registry points at, none when it has none',
           (a['credentialsSecret']['stringValue'], r[2]['credentialsSecret']['stringValue']), ('acme-charts-endpoint', 'none'))
    expect(f, 'acme: index date and fetched time are real values', (a['generated']['stringValue'], a['result']['secondaryText'], a['result']['secondaryVariant'], 'fetchedAt' in a), ('2026-12-12T09:14:00Z', '{moment:2026-12-14T04:30:00Z}', 'inline', False))
    expect(f, "broken: the registry's own words, red", (r[2]['result']['stringValue'], r[2]['result']['color']), ('401 Unauthorized', 'red'))
    expect(f, 'broken: a fetch that failed and left no index is "not fetched", not "0 of 0"', r[2]['listed']['stringValueKey'], 'app.settings.registries.not-fetched')
    expect(f, 'fresh: never fetched, nothing invented', (r[3]['listed']['stringValueKey'], r[3]['result']['stringValueKey']),
           ('app.settings.registries.not-fetched', 'app.settings.registries.result-waiting'))
    expect(f, 'parked: Off, never fetched (turned off)', (r[4]['enabled']['stringValue'], r[4]['result']['stringValueKey']),
           ('Off', 'app.settings.registries.result-off'))
    rm = lambda x: [k for k in ('actRmOk', 'actRmNocount', 'actRmNone', 'actRmUnread') if x[k]['stringValue'] == 'true']
    expect(f, 'actions by row: Turn off, Turn on, and exactly one Remove (none on the built-in)', [(x['actOff']['stringValue'], x['actOn']['stringValue'], len(rm(x))) for x in r],
           [('false', 'false', 0), ('true', 'false', 1), ('true', 'false', 1), ('true', 'false', 1), ('false', 'true', 1)])
    cd = lambda n, url, kind: {'metadata': {'name': n}, 'spec': {'chart': {'url': url}}, 'status': {'apiVersion': 'composition.krateo.io/v0-1-0', 'kind': kind, 'resource': kind.lower() + 's'}}
    cds = {'items': [cd('pg', 'https://charts.acme.example/helm/', 'Pg'), cd('web', 'https://charts.acme.example/helm', 'Web'), cd('other', 'https://elsewhere.example', 'Other')]}
    comps = {'items': [{'apiVersion': 'composition.krateo.io/v0-1-0', 'kind': 'Pg'}, {'apiVersion': 'composition.krateo.io/v0-1-0', 'kind': 'Pg'},
                       {'apiVersion': 'composition.krateo.io/v0-1-0', 'kind': 'Other'}]}
    out = tbi.resolve(CHART, RA, {'regs': REGS, 'index': INDEX, 'builtin': BUILTIN, 'cds': cds, 'comps': comps}, {})
    r2 = rows(out)
    expect(f, 'remove panel: the blueprints installed from acme, with their composition counts',
           (r2[1]['affectedState']['stringValue'], r2[1]['affectedBlueprints']['stringValue'], r2[1]['affectedCompositions']['stringValue'], r2[1]['affectedNames']['stringValue']),
           ('ok', '2', '2', 'pg (2), web (0)'))
    expect(f, 'remove panel: a registry nothing came from says so', r2[2]['affectedState']['stringValue'], 'none')
    out = tbi.resolve(CHART, RA, {'regs': REGS, 'index': INDEX, 'builtin': BUILTIN, 'cds': 'ERROR'}, {})
    expect(f, 'remove panel: definitions that cannot be read are "unread", not a guess', rows(out)[1]['affectedState']['stringValue'], 'unread')
    out = tbi.resolve(CHART, RA, {'regs': REGS, 'index': INDEX, 'builtin': BUILTIN, 'cds': cds, 'comps': 'ERROR'}, {})
    expect(f, 'remove panel: compositions that cannot be counted give names only',
           (rows(out)[1]['affectedState']['stringValue'], rows(out)[1]['affectedNames']['stringValue']), ('nocount', 'pg, web'))
    out = tbi.resolve(CHART, RA, {}, {})
    expect(f, 'prewarm: only the built-in row, no error', [x['registry']['stringValue'] for x in rows(out)], ['krateo-blueprints'])
    return f


def check_writes():
    f = []
    t = CHART.get('Table', 'marketplace-registries')['spec']
    acts = {a['id']: a for a in t['widgetData']['actions']['rest']}
    refs = {r['id']: r for r in t['resourcesRefs']['items']}
    removes = [k for k in acts if k.startswith('registry-remove-')]
    expect(f, 'four Remove entries, one per state', sorted(removes), ['registry-remove-nocount', 'registry-remove-none', 'registry-remove-ok', 'registry-remove-unread'])
    expect(f, 'every Remove is a DELETE of a sentinel ref', sorted({(refs[acts[k]['resourceRefId']]['verb'], refs[acts[k]['resourceRefId']]['name']) for k in removes}), [('DELETE', 'select-a-registry')])
    expect(f, 'every Remove confirmation says which credentials Secret stays (a param of its own, never a guess)',
           sorted((acts[k]['confirmation']['messageKey'], 'credentials' in acts[k]['confirmation'].get('messageParams', {})) for k in removes),
           [('app.settings.registries.remove-confirm-nocount', True), ('app.settings.registries.remove-confirm-none', True), ('app.settings.registries.remove-confirm-ok', True), ('app.settings.registries.remove-confirm-unread', True)])
    expect(f, 'every Remove asks for the typed name', sorted({str(acts[k]['confirmation'].get('typeToConfirm')) for k in removes}), ["{'value': '${registryName}'}"])
    expect(f, 'no Remove message branches on a row placeholder (it would resolve before the click)', [k for k in removes if 'select' in acts[k]['confirmation']['message'] or 'plural' in acts[k]['confirmation']['message']], [])
    expect(f, 'turn-off is a merge patch of spec.enabled', (acts['registry-turn-off']['payload'], acts['registry-turn-off']['headers']),
           ({'spec': {'enabled': False}}, ['Content-Type: application/merge-patch+json']))
    for aid in ('registry-turn-off', 'registry-turn-on', *removes):
        names = [o['name'] for o in acts[aid]['payloadToOverride']]
        expect(f, f'{aid} takes its name from the row', names[:1], ['metadata.name'])
    return f


def probe(state, **kw):
    base = {'metadata': {'name': 'probe-x7k2q', 'generation': 2}, 'kind': 'RegistryProbe', 'spec': {'url': 'https://charts.acme.example/helm', 'registryName': 'acme', 'credentialsRef': {'name': 'acme-charts'}}}
    base['status'] = kw
    return base


def portal(trigger=True):
    return {'metadata': {}, 'spec': {'marketplace': {'registries': {'kyverno': {'enabled': trigger}}}}}


PDEF = {'apiVersion': 'composition.krateo.io/v0-1-0', 'resource': 'portals'}


def probe_out(p, trigger=True):
    return tbi.resolve(CHART, PROBE_RA, {'probe': p, 'portalDef': PDEF, 'portal': portal(trigger)}, {'name': 'probe-x7k2q'})


def check_probe_states():
    f = []
    ok = probe('s', phase='Succeeded', message='OK', observedGeneration=2, chartsFound=22, indexGenerated='2026-12-12T09:14:00Z',
               listedCount=6, notListedCount=16, clashes=['aws-rds-postgres-stack'], listed=['redis-cache'])
    o = probe_out(ok)
    expect(f, 'succeeded', (o['state'], o['chartsFound'], o['listedCount'], o['clashes']), ('succeeded', 22, 6, ['aws-rds-postgres-stack']))
    bad = probe('f', phase='Failed', message='401 Unauthorized', reason='Unauthorized', observedGeneration=2)
    o2 = probe_out(bad)
    expect(f, "failed carries the registry's words and its reason", (o2['state'], o2['message'], o2['reason']), ('failed', '401 Unauthorized', 'Unauthorized'))
    stale = probe('s', phase='Succeeded', message='OK', observedGeneration=1, chartsFound=22)
    expect(f, 'a success of an older spec is waiting, not a success', probe_out(stale)['state'], 'waiting')
    expect(f, 'no status yet is waiting', probe_out(probe('n'))['state'], 'waiting')
    expect(f, 'the policy that starts the fetch is off', probe_out(ok, trigger=False)['state'], 'unavailable')
    o3 = tbi.resolve(CHART, PROBE_RA, {'portalDef': PDEF, 'portal': portal()}, {'name': 'probe-x7k2q'})
    expect(f, 'no such probe', (o3['state'], o3['found']), ('unavailable', False))
    # the buttons, resolved
    def save(out):
        return tbi.resolved_widget(CHART, 'Button', 'registry-save', out, {'name': 'probe-x7k2q'}, 'registry-save')['spec']['widgetData']
    expect(f, 'Save is on for a current success only', (save(o)['disabled'], save(o2)['disabled'], save(probe_out(stale))['disabled']), (False, True, True))
    expect(f, "Save creates exactly the probe's spec", save(o)['actions']['rest'][0]['payload'],
           {'apiVersion': 'marketplace.krateo.io/v1alpha1', 'kind': 'MarketplaceRegistry', 'metadata': {'name': 'acme', 'namespace': 'krateo-system'},
            'spec': {'url': 'https://charts.acme.example/helm', 'type': 'helm', 'enabled': True, 'credentialsRef': {'name': 'acme-charts'}}})
    expect(f, 'the registry keeps the name the person typed, not the probe\'s', o['registryName'], 'acme')
    again = tbi.resolved_widget(CHART, 'Button', 'registry-test-again', o, {'name': 'probe-x7k2q'}, 'registry-test-again')['spec']['widgetData']
    expect(f, 'Test again raises spec.attempt', again['actions']['rest'][0]['payload'], {'spec': {'attempt': 2}})
    # The result alert: Alert has `title` (not `message`), validated against the CRD with --crds, in each state.
    for label, out, want in (('succeeded', o, ('success', 'app.settings.registries.test-ok')), ('failed', o2, ('error', 'app.settings.registries.fail-refused')),
                             ('waiting', probe_out(stale), ('info', 'app.settings.registries.test-waiting')),
                             ('unavailable', probe_out(ok, trigger=False), ('warning', 'app.settings.registries.test-unavailable'))):
        alert = tbi.resolved_widget(CHART, 'Alert', 'registry-test-alert', out, {'name': 'probe-x7k2q'}, f'registry-test-alert ({label})')['spec']['widgetData']
        expect(f, f'the alert, {label}', (alert['type'], alert.get('titleKey')), want)
        if not alert.get('title'):
            f.append(f'the alert, {label}, has no title')
    al = tbi.resolved_widget(CHART, 'Alert', 'registry-test-alert', o2, {}, 'registry-test-alert (words)')['spec']['widgetData']
    expect(f, 'failed says what it means and keeps the registry\'s own answer beside it', (al['title'], al['description']), ('The registry refused the request. Check the credentials.', '401 Unauthorized'))
    causes = {'Unauthorized': 'fail-refused', 'Forbidden': 'fail-refused', 'NotFound': 'fail-no-index', 'NotAnIndex': 'fail-no-index', 'Unreachable': 'fail-unreachable',
              'CredentialsMissing': 'fail-credentials-missing', 'CredentialsNotForThisAddress': 'fail-credentials-address', 'Redirected': 'fail-redirect', 'InvalidAddress': 'fail-address', 'HTTPError': 'fail-generic', 'Surprise': 'fail-generic'}
    got = {}
    for reason in causes:
        out_r = probe_out(probe('f', phase='Failed', message='x', reason=reason, observedGeneration=2))
        w_r = tbi.resolved_widget(CHART, 'Alert', 'registry-test-alert', out_r, {}, 'registry-test-alert (cause)')['spec']['widgetData']
        got[reason] = (w_r['titleKey'], bool(w_r['title']) and 'x' != w_r['title'])
    expect(f, 'every cause the fetcher records has its own sentence by key, an unknown one the generic', got, {r: ('app.settings.registries.' + k, True) for r, k in causes.items()})
    # The raw second line only for the registry's or curl's own answer; the script's own sentences are not repeated under their title.
    shown = {}
    for reason in ('Unauthorized', 'Forbidden', 'NotFound', 'Unreachable', 'Redirected', 'HTTPError', 'NotAnIndex', 'InvalidAddress', 'CredentialsMissing', 'CredentialsNotForThisAddress', 'FetchFailed'):
        out_r = probe_out(probe('f', phase='Failed', message='the script said this', reason=reason, observedGeneration=2))
        w_r = tbi.resolved_widget(CHART, 'Alert', 'registry-test-alert', out_r, {}, 'registry-test-alert (detail)')['spec']['widgetData']
        shown[reason] = bool(w_r.get('description'))
    expect(f, "the second line is the registry's own answer only", shown, {r: r in ('Unauthorized', 'Forbidden', 'NotFound', 'Unreachable', 'Redirected', 'HTTPError')
                                                                              for r in shown})
    # Change the address: only after a failed test, back to the Add form with what was typed
    acts = lambda out_s: [i['resourceRefId'] for i in tbi.resolved_widget(CHART, 'Flex', 'registry-test-actions', out_s, {'name': 'probe-x7k2q'}, 'registry-test-actions')['spec']['widgetData']['items']]
    expect(f, 'Change the address is offered after a failed test only', (acts(o2), acts(o), acts(probe_out(stale))), (['registry-save', 'registry-test-again', 'registry-change-address'], ['registry-save', 'registry-test-again'], ['registry-save', 'registry-test-again']))
    ch = tbi.resolved_widget(CHART, 'Button', 'registry-change-address', o2, {'name': 'probe-x7k2q'}, 'registry-change-address')['spec']['widgetData']
    expect(f, 'it returns to the form with name, address and credentials still in it', ch['actions']['navigate'][0]['path'],
           '/settings/marketplace/registries/new?registryName=acme&registryUrl=https%3A%2F%2Fcharts.acme.example%2Fhelm&registryCredentials=acme-charts')
    form_init = tbi.resolve(CHART, 'registry-credentials', {'credentials': 'ERROR'}, {'registryName': 'acme', 'registryUrl': 'https://charts.acme.example/helm', 'registryCredentials': ''})['initial']
    expect(f, 'the Add form takes them back as its initial values (empty ones left out)', form_init, {'name': 'acme', 'registry': {'url': 'https://charts.acme.example/helm'}})
    expect(f, 'with none typed it has none', tbi.resolve(CHART, 'registry-credentials', {'credentials': 'ERROR'}, {})['initial'], {})
    old = probe_out(probe('f', phase='Failed', message='boom', observedGeneration=2))
    expect(f, 'a failure with no recorded reason reads as HTTPError, never blank', old['reason'], 'HTTPError')
    save = lambda out_s: tbi.resolved_widget(CHART, 'Button', 'registry-save', out_s, {'name': 'probe-x7k2q'}, 'registry-save (state)')['spec']['widgetData']
    un = probe_out(ok, trigger=False)
    expect(f, 'Save is on for a probe the install cannot test (no Kyverno): the first fetch comes on the schedule, and the message says so',
           (save(un)['disabled'], save(un)['actions']['rest'][0]['successMessage'], save(un)['actions']['rest'][0]['successMessageKey']),
           (False, 'Registry added. Its first fetch comes on the schedule.', 'app.settings.registries.saved-scheduled'))
    cf = save(o)['actions']['rest'][0]['confirmation']
    expect(f, 'Save asks first, naming the registry, saying its blueprints appear in the Marketplace, with its own OK label',
           (cf['titleKey'], cf['titleParams'], cf['messageKey'], cf['message'], cf['okLabelKey'], cf['okLabel']),
           ('app.settings.registries.save-confirm-title', {'name': o['registryName']}, 'app.settings.registries.save-confirm-message', 'Its blueprints will appear in the Marketplace.', 'app.settings.registries.save-confirm-ok', 'Save registry'))
    expect(f, 'but not for a probe that is not on file', save(tbi.resolve(CHART, PROBE_RA, {'portalDef': PDEF, 'portal': portal(False)}, {'name': 'nope'}))['disabled'], True)
    expect(f, 'a tested success says it is fetched now', (save(o)['actions']['rest'][0]['successMessage'], save(o)['actions']['rest'][0]['successMessageKey']),
           ('Registry added. It is fetched now.', 'app.settings.registries.saved'))
    def names_line(**kw):
        out_n = probe_out(probe('ok', phase='Succeeded', observedGeneration=2, **kw))
        wd = tbi.resolved_widget(CHART, 'Paragraph', 'registry-test-listed', out_n, {'name': 'probe-x7k2q'}, 'registry-test-listed')['spec']['widgetData']
        return wd['text'], wd['textKey'], wd['textParams']
    expect(f, 'the chart names carry their label, by key with their names', names_line(listedCount=2, listed=['a', 'b']),
           ('Charts that would be listed: a, b', 'app.settings.registries.test-listed-names', {'names': 'a, b', 'more': '0'}))
    expect(f, 'more than the 20 the status keeps says how many more', names_line(listedCount=23, listed=['a', 'b']),
           ('Charts that would be listed: a, b and 21 more', 'app.settings.registries.test-listed-names-more', {'names': 'a, b', 'more': '21'}))
    expect(f, 'no names, no label line: a failed or empty test shows no "Charts that would be listed:" with nothing after it',
           [(w_['text'], w_['textKey']) for w_ in (tbi.resolved_widget(CHART, 'Paragraph', 'registry-test-listed', o_, {'name': 'probe-x7k2q'}, 'registry-test-listed (none)')['spec']['widgetData'] for o_ in (un, old, probe_out(probe('ok', phase='Succeeded', observedGeneration=2, listedCount=0, listed=[]))))],
           [('', '')] * 3)
    facts_d = tbi.resolved_widget(CHART, 'Descriptions', 'registry-test-facts', o, {'name': 'probe-x7k2q'}, 'facts date')['spec']['widgetData']['items']
    expect(f, 'the index date is a date, not a raw timestamp', [(i.get('value'), i.get('format')) for i in facts_d if i['labelKey'].endswith('test-index-dated')], [('2026-12-12T09:14:00Z', 'date')])
    facts = tbi.resolved_widget(CHART, 'Descriptions', 'registry-test-facts', o, {'name': 'probe-x7k2q'}, 'registry-test-facts')['spec']['widgetData']['items']
    expect(f, 'facts', [(i['labelKey'], i['value']) for i in facts][:3],
           [('app.settings.registries.test-charts', '22'), ('app.settings.registries.test-index-dated', '2026-12-12T09:14:00Z'), ('app.settings.registries.test-would-list', '6')])
    return f


def check_add_form_writes_the_probe_it_was_given():
    """The Add form starts a RegistryProbe from what was typed: name, and the address and credentials under the Registry section."""
    f = []
    form = CHART.get('Form', 'marketplace-registry-test-form')
    act = form['spec']['widgetData']['actions']['rest'][0]
    typed = {'json': {'name': 'acme', 'registry': {'url': 'https://charts.acme.example/helm', 'credentials': 'acme-charts'}}}
    got = {o['name']: tbi.jq(o['value'][2:-1].strip(), typed) if isinstance(o['value'], str) and o['value'].startswith('${') else o['value'] for o in act['payloadToOverride']}
    expect(f, 'name, address and credentials reach the probe spec', (got['spec.registryName'], got['spec.url'], got['spec.credentialsRef']),
           ('acme', 'https://charts.acme.example/helm', {'name': 'acme-charts'}))
    typed['json']['registry']['credentials'] = '-'
    got2 = {o['name']: tbi.jq(o['value'][2:-1].strip(), typed) for o in act['payloadToOverride'] if o['name'] == 'spec.credentialsRef'}
    expect(f, 'a public registry (-) has no credentialsRef', got2['spec.credentialsRef'], None)
    sch = form['spec']['widgetData']['schema']
    expect(f, 'the address and credentials sit in a section titled Registry, the name stays outside it',
           (sch['required'], sch['properties']['registry']['titleKey'], sorted(sch['properties']['registry']['properties']), 'url' in sch['properties']),
           (['name', 'registry'], 'app.settings.registries.section-registry', ['credentials', 'type', 'url'], False))
    opts = form['spec']['widgetData']['optionLabels'][0]
    expect(f, 'the Type choice offers OCI greyed with a reason; no override writes a type',
           (opts['name'], [(o['value'], o.get('disabled', False), bool(o.get('disabledReasonKey'))) for o in opts['options']], any('type' in o['name'] for o in act['payloadToOverride'])),
           ('registry.type', [('helm', False, False), ('oci', True, True)], False))
    expect(f, 'every Type option says what it means (radio cards), and the old OCI paragraph is gone',
           ([bool(o.get('descriptionKey')) for o in opts['options']], [w for w in CHART.get('Flex', 'page-marketplace-registry-new')['spec']['resourcesRefs']['items'] if 'oci-note' in w['id']]),
           ([True, True], []))
    ra_out = tbi.resolve(CHART, 'registry-credentials', {'credentials': 'ERROR'}, {'registryName': 'acme'})
    iv = tbi.resolved_widget(CHART, 'Form', 'marketplace-registry-test-form', ra_out, {'registryName': 'acme'}, 'registry-credentials')['spec']['widgetData']['initialValues']
    expect(f, 'Helm is the initial Type through initialValues, not a schema default (that prints "default" beside the label); typed values keep their place',
           ('default' in sch['properties']['registry']['properties']['type'], iv), (False, {'name': 'acme', 'registry': {'type': 'helm'}}))
    return f


def check_url_pattern_matches_the_crd():
    """The Add form's URL pattern is the CRD's: the form says at once what the apiserver and the fetcher would refuse (?, #, @, backslash, space)."""
    import re
    f = []
    crd = open(os.path.join(HERE, '..', 'helm', 'portal', 'templates', 'crd.marketplaceregistries.yaml'), encoding='utf-8').read()
    crd_pats = set(re.findall(r"pattern: '(\^https\?://[^']*)'", crd))
    form = tbi.resolved_widget(CHART, 'Form', 'marketplace-registry-test-form', {'names': []}, {}, 'url pattern')['spec']['widgetData']['schema']['properties']['registry']['properties']['url']['pattern']
    expect(f, 'one pattern in both CRDs, and the form has it', (len(crd_pats), form in crd_pats), (1, True))
    expect(f, 'it refuses ?, #, @, a backslash and a space and takes a plain address',
           ([bool(re.search(form, u)) for u in ('https://a.example/x?y', 'https://a.example/#x', 'https://u@a.example', 'https://a.example\\x', 'https://a.example/a b')], bool(re.search(form, 'https://a.example/charts'))),
           ([False] * 5, True))
    return f


def check_credentials_picker():
    f = []
    ra = 'registry-credentials'
    out = tbi.resolve(CHART, ra, {'credentials': {'data': {'names': '["acme-charts","zeta"]'}}}, {})
    expect(f, 'names only, as the fetcher wrote them (and nothing typed yet)', out, {'initial': {}, 'names': ['acme-charts', 'zeta']})
    for resp, want in (({'credentials': 'ERROR'}, []), ({}, []), ({'credentials': {'data': {'names': 'not json'}}}, [])):
        expect(f, f'unreadable or empty gives no names ({resp})', tbi.resolve(CHART, ra, resp, {})['names'], want)
    form = lambda o: tbi.resolved_widget(CHART, 'Form', 'marketplace-registry-test-form', o, {}, 'marketplace-registry-test-form')['spec']['widgetData']['schema']['properties']['registry']['properties']['credentials']
    pick = form({'names': ['acme-charts']})
    expect(f, 'with names the field is a Select of them plus - for public', pick.get('enum'), ['-', 'acme-charts'])
    text = form({'names': []})
    expect(f, 'with none it stays a text field', ('enum' in text, text.get('pattern') is not None), (False, True))
    ra_doc = CHART.get('RESTAction', ra)
    expect(f, 'no step reads a Secret', [st['path'] for st in ra_doc['spec']['api'] if 'secrets' in st['path']], [])
    return f


def check_a_second_test_never_collides():
    f = []
    form = CHART.get('Form', 'marketplace-registry-test-form')['spec']['widgetData']
    act = form['actions']['rest'][0]
    over = {o['name']: o['value'] for o in act['payloadToOverride']}
    expect(f, 'the probe name is generated, never the typed one', ('metadata.generateName' in over, 'metadata.name' in over), (True, False))
    expect(f, 'the typed name rides in spec.registryName', over.get('spec.registryName'), '${ .json.name }')
    expect(f, 'the result page is the generated name', act['onSuccessNavigateTo'], '${ "/settings/marketplace/registries/test/" + .response.metadata.name }')
    expect(f, 'no 409 branch is left to explain', '409' in act['errorMessage'], False)
    return f


def check_air_gap_is_said():
    f = []
    on = tbi.resolve(CHART, RA, {'portalDef': PDEF, 'portal': {'spec': {'marketplace': {'liveIndex': True}}}}, {})
    off = tbi.resolve(CHART, RA, {'portalDef': PDEF, 'portal': {'spec': {'marketplace': {'liveIndex': False}}}}, {})
    keys = []
    for out in (on, off):
        w = tbi.resolved_widget(CHART, 'Paragraph', 'settings-marketplace-fetching-note', out, {}, 'settings-marketplace-fetching-note')['spec']['widgetData']
        keys.append(w['textKey'])
    expect(f, 'live fetch on / off', keys, ['app.settings.registries.fetching-on', 'app.settings.registries.fetching-off'])
    return f


def check_values_match_the_portal_chart():
    f = []
    pv = yaml.safe_load(open(os.path.join(HERE, '..', 'helm', 'portal', 'values.yaml')))['marketplace']
    sv = yaml.safe_load(open(os.path.join(HERE, '..', 'helm', 'settings-page', 'values.yaml')))['marketplace']
    expect(f, 'index ConfigMap', sv['indexConfigMapName'], pv['registries']['indexConfigMapName'])
    expect(f, 'built-in catalog ConfigMap', sv['builtinConfigMapName'], pv['configMapName'])
    expect(f, 'credentials list ConfigMap', sv['credentialsListConfigMapName'], pv['registries']['credentialsListConfigMapName'])
    expect(f, 'listed annotation', sv['listedAnnotation'], pv['registries']['listedAnnotation'])
    expect(f, 'listed value', sv['listedValue'], pv['registries']['listedValue'])
    return f


def check_editors_get_no_secret_and_no_jobs():
    f = []
    for d in CHART.docs:
        if d.get('kind') == 'Role' and d['metadata']['name'].endswith('-edit-marketplace-registries'):
            res = {(g, r) for rule in d['rules'] for g in rule['apiGroups'] for r in rule['resources']}
            expect(f, 'editor Role resources: the two kinds, and the one ConfigMap of credential NAMES', sorted(res), [('', 'configmaps'), ('marketplace.krateo.io', 'marketplaceregistries'), ('marketplace.krateo.io', 'registryprobes')])
            cmr = [r for r in d['rules'] if 'configmaps' in r['resources']]
            expect(f, 'the ConfigMap rule is get on that one name', [(r['verbs'], r['resourceNames']) for r in cmr], [(['get'], ['marketplace-registry-credentials'])])
            expect(f, 'no Secret and no Job anywhere in the editor Role', [r for r in res if r[1] in ('secrets', 'jobs')], [])
            break
    else:
        f.append('no editor Role rendered')
    return f


HOSTILE = ['<img src=x onerror=alert(1)>', '**bold** [x](javascript:alert(1))', '<script>alert(1)</script>', '${ .x }', '{{ 1+1 }}']
HOSTILE_URL = ['javascript:alert(document.cookie)', 'https://x.example/"><svg/onload=alert(1)>', 'data:text/html,<b>x</b>']


def check_markup_stays_text():
    """A registry's name and address are typed by a person. Every widget that shows them takes them as plain data: a table cell of kind
    jsonSchemaType (string) that is the exact value, never a tag, link, markdown or HTML kind; the Remove confirmation names the registry as a
    titleParam / typeToConfirm value, which the frontend draws as text (pictures: lane-settings-954-evil-*)."""
    f = []
    regs = {'items': [reg(n, u) for n, u in zip(HOSTILE + HOSTILE[:1] * 0, HOSTILE_URL + HOSTILE_URL[:2])]}
    regs['items'] += [reg(n, 'https://x.example') for n in HOSTILE[len(HOSTILE_URL):]]
    out = tbi.resolve(CHART, RA, {'regs': regs, 'index': INDEX, 'builtin': BUILTIN}, {})
    r = rows(out)[1:]
    for row, o in zip(r, regs['items']):
        n, u = o['metadata']['name'], o['spec']['url']
        expect(f, f'name {n!r} is a plain string cell with the exact value', (row['registry']['kind'], row['registry']['type'], row['registry']['stringValue']), ('jsonSchemaType', 'string', n))
        expect(f, f'address {u!r} is a plain string cell with the exact value (no link kind)', (row['url']['kind'], row['url']['type'], row['url']['stringValue']), ('jsonSchemaType', 'string', u))
    doc = tbi.resolved_widget(CHART, 'Table', 'marketplace-registries', out, {}, 'marketplace-registries')['spec']['widgetData']
    for a in doc['actions']['rest']:
        c = a.get('confirmation') or {}
        text = ' '.join(str(c.get(k, '')) for k in ('title', 'message'))
        expect(f, f'{a["id"]}: the confirmation never interpolates a name into markup (only placeholders for the frontend to draw as text)', ('<' in text, 'http' in text, '](' in text), (False, False, False))
    for col in doc['columns']:
        expect(f, f'column {col["valueKey"]}: no link or markdown renderer', set(col) & {'link', 'href', 'markdown', 'html', 'render'}, set())
    return f


CHECKS = [check_markup_stays_text, check_list, check_credentials_picker, check_a_second_test_never_collides, check_writes, check_probe_states, check_air_gap_is_said, check_values_match_the_portal_chart, check_editors_get_no_secret_and_no_jobs, check_url_pattern_matches_the_crd, check_add_form_writes_the_probe_it_was_given]


def main():
    global CHART
    args = sys.argv[1:]
    crds_dir = None
    if '--crds' in args:
        i = args.index('--crds')
        crds_dir = args[i + 1]
        del args[i:i + 2]
    CHART = tbi.Chart(tbi.render(args[0]) if args else tbi.render_portal_and_pages())
    failed = 0
    for check in CHECKS:
        try:
            problems = check()
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    total = len(CHECKS)
    if crds_dir:
        total += 1
        problems = tbi.validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} resolved widgets validate against their CRDs')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}{"" if crds_dir else "; resolved widgets NOT validated (no --crds)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
