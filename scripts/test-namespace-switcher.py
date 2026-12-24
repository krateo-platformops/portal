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
print(f'namespace switcher: {failures} failure(s)')
sys.exit(failures)
