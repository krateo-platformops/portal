#!/usr/bin/env python3
"""The namespace switcher (approved mockup, 2026-11-24): one word per thing.

- Every namespace the caller may read is a tenant's (a customer's), except the platform's own (tenancy.platformNamespaces;
  test-platform-namespaces.py holds that). A tenant is listed by its name (the krateo.io/tenant-user label) with the namespace muted
  beside it, under "Tenants"; one entry Platform follows, only where a platform namespace is readable. The value is always the
  namespace (?projects= unchanged).
- The panel says Namespaces / All namespaces, never "project", and several picked read as one line.
- The chip is the PLATFORM's name (platformName); with none set there is no chip at all.

The `projects` RESTAction's own filter is run over namespace lists. Controls: the old filter puts no
tenant first and names none; an old-default chip renders with no platformName.
JQ=gojq runs the same checks on gojq. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import importlib.util
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)
_spec = importlib.util.spec_from_file_location('pinned', os.path.join(HERE, 'lint-pinned-crds.py'))
pinned = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pinned)
JQ = os.environ.get('JQ', 'jq')
CHART = os.path.join(HERE, '..', 'helm', 'portal')
failures = 0


def check(name, got, want):
    global failures
    ok = got == want
    failures += not ok
    print(f"[{'PASS' if ok else 'FAIL'}] {name}{'' if ok else f': got {got!r}, want {want!r}'}")


def ns(name, tenant=None):
    """A namespace; `tenant` makes it a tenant's, as the onboarding policy labels one: the marker
    krateo.io/tenant "true" and the name in krateo.io/tenant-user ('' leaves the name out)."""
    if tenant is None:
        return {'metadata': {'name': name}}
    labels = {'krateo.io/tenant': 'true', **({'krateo.io/tenant-user': tenant} if tenant else {})}
    return {'metadata': {'name': name, 'labels': labels}}


def options(expr, namespaces):
    proc = subprocess.run(_jqprog.argv(JQ, expr), input=json.dumps({'namespaces': {'items': namespaces}}),
                          capture_output=True, text=True, check=False)
    if proc.returncode:
        raise SystemExit(f'{JQ}: {proc.stderr}')
    return json.loads(proc.stdout)['options']


def docs_with(value):
    """The chart rendered with one --set value, as tbi.render renders it otherwise."""
    import shutil
    import tempfile
    import yaml
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, 'chart')
        shutil.copytree(CHART, staged)
        meta = os.path.join(staged, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        open(meta, 'w', encoding='utf-8').write(text.replace('CHART_VERSION', '0.0.0-dev').replace('APP_VERSION', '0.0.0-dev'))
        proc = subprocess.run(['helm', 'template', 'portal', staged, '--namespace', tbi.NS, '--set', value], capture_output=True, text=True, check=False)
        if proc.returncode:
            raise SystemExit(f'helm template failed:\n{proc.stderr.strip()}')
        out = proc.stdout
    return [d for d in yaml.safe_load_all(out) if d]


docs = tbi.render(CHART)
named = {(d.get('kind'), d['metadata']['name']): d for d in docs if d}
expr = named[('RESTAction', 'projects')]['spec']['filter']

TK = 'app.portal.namespaces.tenants-heading'
NOTE = {'groupNote': 'Each tenant is a namespace.', 'groupNoteKey': 'app.portal.namespaces.tenants-note'}
PLATFORM = {'label': 'Platform', 'labelKey': 'app.portal.namespaces.platform', 'hint': 'The platform\u2019s own namespaces', 'hintKey': 'app.portal.namespaces.platform-hint', 'value': '~platform', 'standalone': True}
# A namespace outside the platform's is a tenant's, named by its label, else by itself; the platform's own become one entry Platform.
check('namespaces with no name label: listed by themselves under Tenants, alphabetical, and Platform after them',
      options(expr, [ns('krateo-system'), ns('cert-manager'), ns('shop')]),
      [{'label': 'cert-manager', 'value': 'cert-manager', 'group': 'Tenants', 'groupKey': TK, **NOTE}, {'label': 'shop', 'value': 'shop', 'group': 'Tenants', 'groupKey': TK}, PLATFORM])
got = options(expr, [ns('krateo-system'), ns('tenant-zeta', 'zeta'), ns('tenant-acme', 'acme'), ns('cert-manager')])
check('tenants by name, the namespace muted; Platform last', got, [
    {'label': 'acme', 'hint': 'tenant-acme', 'value': 'tenant-acme', 'group': 'Tenants', 'groupKey': TK, **NOTE},
    {'label': 'cert-manager', 'value': 'cert-manager', 'group': 'Tenants', 'groupKey': TK},
    {'label': 'zeta', 'hint': 'tenant-zeta', 'value': 'tenant-zeta', 'group': 'Tenants', 'groupKey': TK},
    PLATFORM])
check('a tenant with no name label shows the namespace alone',
      options(expr, [ns('tenant-x', ''), ns('a')])[1], {'label': 'tenant-x', 'value': 'tenant-x', 'group': 'Tenants', 'groupKey': TK})
old = "{ options: ([ .namespaces.items[]? | { label: .metadata.name, value: .metadata.name } ] | sort_by(.value)) }"
check('control: the old filter names no tenant', 'Tenants' in json.dumps(options(old, [ns('tenant-acme', 'acme')])), False)

select = named[('Select', 'project-select')]['spec']['widgetData']
check('the panel says namespaces, never project',
      (select['label'], select['placeholder'], select['summary'], select['panelFooter']),
      ('Namespaces', 'All tenants', '{count} tenants', 'Kept from page to page'))
check('the closed control and the panel, as drawn: Everything with the Platform entry, pinned, a search from 12, "Platform and 2 tenants"',
      (select['summaryWith'], select['panelHeading'], select['searchFrom'], select['searchPlaceholder']), ('{standalone} and {rest}', False, 12, 'Search {count} tenants'))
check('no word "project" on screen (name and queryParam are the URL\'s, not words)',
      'roject' in json.dumps({k: v for k, v in select.items() if k not in ('name', 'queryParam')}), False)

orgs = {(d.get('kind'), d['metadata']['name']): d for d in docs_with('tenancy.word=organization') if d}
osel = orgs[('Select', 'project-select')]['spec']['widgetData']
check('tenancy.word=organization: the menu says organizations, by its own keys (the tenant keys stay for the tenant word)',
      (osel['placeholder'], osel['placeholderKey'], osel['summary'], osel['summaryKey'], osel['searchPlaceholder'], osel['searchPlaceholderKey']),
      ('All organizations', 'app.portal.namespaces.all-tenants-organization', '{count} organizations', 'app.portal.namespaces.summary-tenants-organization',
       'Search {count} organizations', 'app.portal.namespaces.search-organization'))
oopts = options(orgs[('RESTAction', 'projects')]['spec']['filter'], [ns('shop')])
check('tenancy.word=organization: the group and its note', (oopts[0]['group'], oopts[0]['groupKey'], oopts[0]['groupNote'], oopts[0]['groupNoteKey']),
      ('Organizations', 'app.portal.namespaces.tenants-heading-organization', 'Each organization is a namespace.', 'app.portal.namespaces.tenants-note-organization'))

# THE NOTE UNDER "Tenants" IS ONLY TRUE WHEN IT IS: a tenant with several readable Namespaces makes it false, so the list says that instead.
SEVERAL = {'groupNote': 'A tenant can have several namespaces.', 'groupNoteKey': 'app.portal.namespaces.tenants-note-several'}
two = options(expr, [ns('pay-dev', 'pay'), ns('pay-prod', 'pay'), ns('shop', 'shop')])
check('one tenant with two Namespaces: the note says a tenant can have several', (two[0]['value'], {k: two[0].get(k) for k in SEVERAL}), ('pay-dev', SEVERAL))
check('one tenant with two Namespaces: only the first row carries a note', [o.get('groupNoteKey') for o in two], ['app.portal.namespaces.tenants-note-several', None, None])
check('control: one Namespace each keeps "Each tenant is a namespace."', {k: options(expr, [ns('pay-dev', 'pay'), ns('pay-prod', 'pay2')])[0].get(k) for k in NOTE}, NOTE)
check('control: a tenant whose second Namespace is not readable keeps "Each tenant is a namespace."', {k: options(expr, [ns('pay-prod', 'pay')])[0].get(k) for k in NOTE}, NOTE)
check('control: Namespaces with no owner label are not one tenant', {k: options(expr, [ns('a'), ns('b')])[0].get(k) for k in NOTE}, NOTE)
check('control: the platform\'s Namespaces of one owner do not count as a tenant with several', {k: options(expr, [ns('krateo-system', 'pay'), ns('krateo-other', 'pay'), ns('shop', 'shop')])[0].get(k) for k in NOTE}, NOTE)
two_o = options(orgs[('RESTAction', 'projects')]['spec']['filter'], [ns('pay-dev', 'pay'), ns('pay-prod', 'pay')])
check('tenancy.word=organization: several Namespaces of one organization', (two_o[0]['groupNote'], two_o[0]['groupNoteKey']), ('An organization can have several namespaces.', 'app.portal.namespaces.tenants-note-several-organization'))
# THE FIGURE BESIDE THE TOP ROW counts tenants, not rows: one tenant with two Namespaces is two rows and one tenant.
def whole(expr, namespaces, extra=None):
    proc = subprocess.run(_jqprog.argv(JQ, expr), input=json.dumps({'namespaces': {'items': namespaces}, **(extra or {})}), capture_output=True, text=True, check=False)
    if proc.returncode:
        raise SystemExit(f'{JQ}: {proc.stderr}')
    return json.loads(proc.stdout)


three = whole(expr, [ns('pay-dev', 'pay'), ns('pay-prod', 'pay'), ns('shop', 'shop')])
check('3 rows, 2 tenants: the figure is 2', (len(three['options']), three['allCount']), (3, 2))
check('control: one Namespace each, the figure is the number of rows', whole(expr, [ns('a', 'a'), ns('b', 'b'), ns('c', 'c')])['allCount'], 3)
check('a Namespace with no owner label is a tenant of its own; the platform\'s are none', whole(expr, [ns('x'), ns('y'), ns('krateo-system', 'pay'), ns('pay-1', 'pay'), ns('pay-2', 'pay')])['allCount'], 3)
check('nothing readable, and the read answered: 0 (the person may see no Namespace)', whole(expr, [])['allCount'], 0)
# A READ THAT FAILED IS NOT "NO TENANTS": the figure is absent (the menu draws what it drew before), never 0.
ERR = [{'code': 504, 'message': 'the read timed out'}]
check('the Namespaces read failed: no figure', 'allCount' in whole(expr, [], {'namespacesError': ERR}), False)
check('the Namespaces read failed after some rows came: no figure either', 'allCount' in whole(expr, [ns('a', 'a')], {'namespacesError': ERR}), False)
check('the composition kinds read failed: no figure', 'allCount' in whole(expr, [ns('a', 'a')], {'crdsError': ERR}), False)
check('a failed read still lists the rows it has', [o['value'] for o in whole(expr, [ns('a', 'a')], {'namespacesError': ERR})['options']], ['a'])
check('control: both reads answered, the figure is there', whole(expr, [ns('a', 'a')], {'namespacesError': None, 'crdsError': None}).get('allCount'), 1)
check('the Select takes the figure from the data', [(e['forPath'], e['expression']) for e in named[('Select', 'project-select')]['spec']['widgetDataTemplate'] if e['forPath'] == 'allCount'], [('allCount', '${ .allCount // empty }')])
flex = named[('Flex', 'header-context')]['spec']
check('no platformName: no chip, no ref', (('Tag', 'tenant-chip') in named, [i['resourceRefId'] for i in flex['widgetData']['items']],
      [r['id'] for r in flex['resourcesRefs']['items']]), (False, ['project-select'], ['project-select']))
named2 = {(d.get('kind'), d['metadata']['name']): d for d in docs_with('platformName=demo-platform') if d}
check('platformName: the chip says it, before the switcher',
      (named2[('Tag', 'tenant-chip')]['spec']['widgetData']['label'], [i['resourceRefId'] for i in named2[('Flex', 'header-context')]['spec']['widgetData']['items']]),
      ('⬡ demo-platform', ['tenant-chip', 'project-select']))

# The options are computed, so lint-pinned-crds cannot see their fields: hold them, with the widget's own
# fields, against the Select CRD at the chart's declared floor (FRONTEND_CRDS_DIR: an unpacked frontend-crds chart from a frontend checkout stands in for the pulled floor, before that release is published; the control always pulls). Control: 1.8.91, before frontend#790.
sample = dict(select, options=got)
def refused(version, crds_dir=None):
    spec = pinned.schemas(crds_dir or pinned.unpack(version))['Select'][named[('Select', 'project-select')]['apiVersion'].split('/', 1)[1]]
    return sorted({p.rsplit('.', 1)[-1] for p in pinned.undeclared(sample, spec['properties']['widgetData'])})
floor, floor_error = pinned.floor_of('portal')
check(f'the Select CRD at the floor ({floor}) declares every field', (floor_error, refused(floor, os.environ.get('FRONTEND_CRDS_DIR'))), (None, []) if floor_error is None else ('', []))
# The Key siblings (labelKey, panelFooterKey, placeholderKey, X2 step 3) are among what 1.8.91 does not declare.
check('control: 1.8.91 refuses the new fields', refused('1.8.91'), ['group', 'groupKey', 'groupNote', 'groupNoteKey', 'hint', 'hintKey', 'labelKey', 'panelFooterKey', 'panelHeading', 'placeholderKey', 'searchFrom', 'searchPlaceholder',
                                                 'searchPlaceholderKey', 'standalone', 'summary', 'summaryKey', 'summaryWith', 'summaryWithKey'])

# A person who holds `list` on the composition kinds in their own namespace and nothing on compositiondefinitions (the blueprint lives in another namespace) has `crds` = []:
# the menu would have no entry. The kinds are also read from the API server's discovery as the caller (portal.sharedKindsStages), and the question stays "where may I `list` one of these kinds".
menu = named[('RESTAction', 'projects')]['spec']['api']
steps = {a['name']: a for a in menu}
check('the menu reads the kinds from the discovery too, after crds, and the Namespaces wait for them', ([a['name'] for a in menu], steps['sharedVersions']['dependsOn']['name'], steps['namespaces']['dependsOn']['name']),
      (['crds', 'sharedVersions', 'sharedKinds', 'namespaces'], 'crds', 'sharedKinds'))
check('the Namespaces are still those where the caller may LIST a kind (not get: a person shared one composition by name does not get a namespace)', (steps['namespaces']['userAccessFilter']['verb'], steps['namespaces']['userAccessFilter']['group']), ('list', 'composition.krateo.io'))
def kinds_asked(crds, shared):
    proc = subprocess.run(_jqprog.argv(JQ, steps['namespaces']['userAccessFilter']['resourcesFrom']), input=json.dumps({'crds': crds, 'sharedKinds': shared}), capture_output=True, text=True, check=False)
    if proc.returncode:
        raise SystemExit(f'{JQ}: {proc.stderr}')
    return json.loads(proc.stdout)
DISC = [[{'plural': 'webapps', 'version': 'v1'}, {'plural': 'dbs', 'version': 'v1'}], [{'plural': 'caches', 'version': 'v2'}]]
check('a person who may not list the definitions (crds is []): the kinds are those the discovery names', kinds_asked([], DISC), ['caches', 'dbs', 'webapps'])
check('an administrator: the kinds the definitions name and the discovery names are the same set as before, once each', kinds_asked(['dbs', 'webapps', 'caches'], DISC), ['caches', 'dbs', 'webapps'])
check('a platform that restricts discovery keeps what the definitions gave (added, never replaced)', kinds_asked(['dbs'], []), ['dbs'])
check('nothing readable: nothing asked, no namespace offered', kinds_asked([], []), [])
print(f'namespace switcher: {failures} failure(s)')
sys.exit(failures)
