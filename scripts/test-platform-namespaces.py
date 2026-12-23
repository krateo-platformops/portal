#!/usr/bin/env python3
"""The namespace menu's server side: tenants, and one entry Platform for who may read a platform namespace.

WHAT IT PINS
  - tenancy.platformNamespaces (names, and prefixes with a closing `*`; unset or empty: kube-system, kube-public, kube-node-lease and krateo-*;
    `default` is NOT in the preset): every readable namespace outside it is a tenant's; the options (restaction.projects) list the tenants and, only when
    at least one platform namespace is among the readable ones, one more, Platform (value `~platform`). A tenant's user never gets it.
  - the tenant's name: annotation krateo.io/display-name, else label krateo.io/tenant-user, else the namespace; the namespace is the hint when it differs.
  - `~platform` in ?projects= is resolved by one shared define (tenancy.platformDefs) in the seven RESTActions that filter rows by `.projects` (dashboard-tenants only marks the picked row, and reads no row by it): it covers a
    platform namespace's rows only, mixes with names, never matches a tenant's, and an old address (names only) reads as before.
  - a bad entry (not a namespace name or prefix, a bare `*`) fails the render.
  - tenancy.tenantsBy=label (never by itself; a wrong value fails the render): only a namespace carrying tenancy.label (unset: krateo.io/tenant) is a tenant's, every
    other readable one is the platform's, and what tenancy.platformNamespaces names is the platform's even with the label (its preset is not applied). The menu
    and the seven RESTActions (the menu's own two read steps, `platformCrds` and `platformNs`, only in this mode) agree. A tenant's user who may read only unlabelled namespaces
    sees no tenant and one entry Platform.
CONTROLS (--controls): a menu that always offers Platform, a define that reads `~platform` as every namespace, and a label mode that reads the label backwards, are each caught.
WHAT IT CANNOT TEST: snowplow's own evaluation of the programs (JQ=gojq runs the same checks on gojq), and the rows of each RESTAction end to end
(they need a cluster: a person who may read none of the platform namespaces opens ?projects=~platform on each of the seven pages and sees no row).
Usage: test-platform-namespaces.py [--controls]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--controls',))
import _jqprog
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
CONTROLS = '--controls' in sys.argv
failures = []

READERS = (('portal', 'compositions-list'), ('portal', 'blueprints-cards'), ('dashboard-page', 'dashboard-inbox'), ('dashboard-page', 'dashboard-since'),
           ('incidents-page', 'incidents-list'), ('alerts-page', 'obs-alerts'), ('observability-page', 'obs-reconciliation'))


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def render(chart, *sets, root=None):
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, chart)
        shutil.copytree(os.path.join(root or REPO, 'helm', chart), dst)
        meta = os.path.join(dst, 'Chart.yaml')
        text = open(meta).read().replace('CHART_VERSION', '0.0.1').replace('APP_VERSION', '0.0.1')
        open(meta, 'w').write(text)
        done = subprocess.run(['helm', 'template', chart, dst] + [a for s in sets for a in (('--set-json', s[5:]) if s.startswith('json:') else ('--set', s))], capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip()[:300])
    return [d for d in yaml.safe_load_all(done.stdout) if isinstance(d, dict)]


def filter_of(chart, name, *sets):
    [ra] = [d for d in render(chart, *sets) if d['kind'] == 'RESTAction' and d['metadata']['name'] == name]
    return ra['spec']['filter']


def jq(program, data=None):
    p = subprocess.run(_jqprog.argv(JQ, program), input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip()[:300])
    return json.loads(p.stdout)


def ns(name, labels=None, annotations=None):
    return {'metadata': {'name': name, **({'labels': labels} if labels else {}), **({'annotations': annotations} if annotations else {})}}


def options(namespaces, *sets, program=None):
    return jq(program or filter_of('portal', 'projects', *sets), {'namespaces': {'items': namespaces}})['options']


def values(opts):
    return sorted(o['value'] for o in opts)


TENANT = {'krateo.io/tenant': 'true'}


def tenants_by_checks():
    by = 'tenancy.tenantsBy=label'
    allns = [ns('shop', TENANT), ns('team-b', TENANT), ns('cilium-secrets'), ns('krateo-system'), ns('labelled-platform', TENANT)]
    got = options(allns, by, 'tenancy.platformNamespaces={labelled-platform}')
    check('label mode: the labelled namespaces are tenants, an unlabelled one is the platform', [values(got)], [['shop', 'team-b', '~platform']])
    check('label mode: a namespace in platformNamespaces is the platform even with the label', 'labelled-platform' in values(got), False)
    got = options([ns('cilium-secrets'), ns('kube-system')], by)
    check("label mode: a user who may read only unlabelled namespaces sees no tenant and one entry Platform", [[o['value'] for o in got], [o.get('group') for o in got]],
          [['~platform'], ['Platform']])
    check('label mode: the preset list is not applied (kube-system without the label is the platform by the label alone)', values(options([ns('shop', TENANT)], by)), ['shop'])
    check('namespace mode (the default): cilium-secrets is a tenant', values(options([ns('cilium-secrets')])), ['cilium-secrets'])
    got = options([ns('shop', {'tenant-x': 'y'}), ns('other')], by, 'tenancy.label=tenant-x')
    check('label mode: tenancy.label is the label asked for', values(got), ['shop', '~platform'])
    for bad in ('both', 'Label'):
        try:
            render('portal', f'tenancy.tenantsBy={bad}')
            failures.append(f'tenantsBy {bad!r} rendered')
        except RuntimeError:
            pass
    program = filter_of('portal', 'projects', by)
    defs = program[:program.index('([ .namespaces.items[]?')]
    seen = {'namespaces': {'items': [ns('shop', TENANT), ns('cilium-secrets')]}}
    for label, expr, want in (('an unlabelled namespace is the platform', 'inProjects(["~platform"]; "cilium-secrets")', True),
                              ('a tenant is not', 'inProjects(["~platform"]; "shop")', False),
                              ('a namespace never read is not', 'inProjects(["~platform"]; "ghost")', False)):
        check('label mode define: ' + label, jq(defs + expr, seen), want)
    [menu] = [d for d in render('portal') if d['kind'] == 'RESTAction' and d['metadata']['name'] == 'projects']
    menu_steps = {a['name']: a for a in menu['spec']['api']}
    for chart, name in READERS:
        plain = [a['name'] for a in [d for d in render(chart) if d['kind'] == 'RESTAction' and d['metadata']['name'] == name][0]['spec']['api']]
        lab = {a['name']: a for a in [d for d in render(chart, by) if d['kind'] == 'RESTAction' and d['metadata']['name'] == name][0]['spec']['api']}
        check(f'{name}: no platformNs step in the default mode', [n for n in plain if n.startswith('platform') and n != 'platformNs'] + (['platformNs'] if 'platformNs' in plain else []), [])
        check(f'{name}: the two steps with tenantsBy=label', [n for n in lab if n in ('platformCrds', 'platformNs')], ['platformCrds', 'platformNs'])
        check(f'{name}: it reads the Namespaces the way the menu does (same userAccessFilter, same order)', platform_steps_like_menu(lab, menu_steps), True)
    # A person who may not list Namespaces cluster-wide but may read in one unlabelled namespace: the filtered list holds that namespace only, and that is
    # what `~platform` gives on the page (the control: the old plain step has no userAccessFilter, so it is not the menu's read).
    page = filter_of('dashboard-page', 'dashboard-since', by)
    page_defs = page[:page.index('def epoch')]
    seen = {'platformNs': ['cilium-secrets']}
    for label, expr, want in (('the namespace they may read', 'inProjects(["~platform"]; "cilium-secrets")', True),
                              ('not another', 'inProjects(["~platform"]; "kube-system")', False)):
        check('label mode, without list namespaces: ' + label, jq(page_defs + expr, seen), want)
    old_step = {'name': 'platformNs', 'path': '/api/v1/namespaces', 'verb': 'GET', 'continueOnError': True}
    check('control: the old plain step (no userAccessFilter) is not the menu\'s read', platform_steps_like_menu({'platformCrds': menu_steps['crds'], 'platformNs': old_step}, menu_steps), False)


def platform_steps_like_menu(lab, menu_steps):
    """The platformCrds / platformNs steps carry the menu's own userAccessFilter (the menu's crds / namespaces steps), differing only in the names they read."""
    try:
        crds, nss = lab['platformCrds'], lab['platformNs']
        same_crds = crds['userAccessFilter'] == menu_steps['crds']['userAccessFilter'] and crds['path'] == menu_steps['crds']['path']
        want = dict(menu_steps['namespaces']['userAccessFilter'])
        got = dict(nss['userAccessFilter'])
        same_ns = (got.pop('resourcesFrom').replace('platformCrds', 'crds') == want.pop('resourcesFrom') and got == want
                   and nss['path'] == menu_steps['namespaces']['path'] and nss.get('dependsOn', {}).get('name') == 'platformCrds')
        return bool(same_crds and same_ns)
    except KeyError:
        return False


ALL = [ns(n) for n in ('shop', 'default', 'krateo-system', 'krateo-showback', 'kube-system', 'kube-public', 'kube-node-lease', 'krateo', 'team-x')]


def menu_checks(program=None):
    got = options(ALL, program=program)
    check('preset: tenants are every readable namespace outside the preset (default included, "krateo" without the dash too)',
          values([o for o in got if o['value'] != '~platform']), ['default', 'krateo', 'shop', 'team-x'])
    check('preset: one Platform entry, last, for who reads a platform namespace', [o['value'] for o in got][-1:], ['~platform'])
    check('the Platform entry says so, with its catalog key', [(o['label'], o['labelKey']) for o in got if o['value'] == '~platform'],
          [('Platform', 'app.portal.namespaces.platform')])
    tenant_user = options([ns('shop'), ns('acme-ns', {'krateo.io/tenant-user': 'acme'}), ns('team-x', annotations={'krateo.io/display-name': 'Team X'}),
                           ns('both', {'krateo.io/tenant-user': 'owner'}, {'krateo.io/display-name': 'Shown'})], program=program)
    check('a tenant is named by the annotation, else the label, else the namespace; the namespace is the hint when it differs',
          [(o['label'], o.get('hint'), o['value']) for o in tenant_user],
          [('acme', 'acme-ns', 'acme-ns'), ('shop', None, 'shop'), ('Shown', 'both', 'both'), ('Team X', 'team-x', 'team-x')])
    only_tenants = options([ns('shop'), ns('tenant-acme')], program=program)
    check("a tenant's user (no platform namespace among the readable ones) gets no Platform entry", values(only_tenants), ['shop', 'tenant-acme'])
    check('a person who reads only platform namespaces gets Platform alone', values(options([ns('krateo-system')], program=program)), ['~platform'])
    check('nothing readable: no options', options([], program=program), [])


if not CONTROLS:
    menu_checks()
    custom = ('tenancy.platformNamespaces={shop,corp-*}',)
    got = options(ALL + [ns('corp-a')], *custom)
    check('a given list replaces the preset: shop and corp-* are the platform, krateo-system is a tenant',
          values([o for o in got if o['value'] != '~platform']), ['default', 'krateo', 'krateo-showback', 'krateo-system', 'kube-node-lease', 'kube-public', 'kube-system', 'team-x'])
    check('and the Platform entry is there', '~platform' in values(got), True)
    check('an empty list is the preset', values(options(ALL, 'json:tenancy.platformNamespaces=[]')), values(options(ALL)))
    for bad in ('*', 'Shop', 'a b', '-x*', 'x/y'):
        try:
            render('portal', f'tenancy.platformNamespaces={{{bad.replace(" ", chr(92) + " ")}}}')
            failures.append(f'an entry {bad!r} rendered')
        except RuntimeError:
            pass

    # The shared define, read out of the rendered menu RESTAction (the seven others carry the same text: test-copied-helpers).
    program = filter_of('portal', 'projects')
    defs = program[:program.index('([ .namespaces.items[]?')]
    for label, expr, want in (
        ('~platform covers a platform namespace', 'inProjects(["~platform"]; "krateo-system")', True),
        ('~platform covers a prefix match', 'inProjects(["~platform"]; "krateo-anything")', True),
        ('~platform never covers a tenant', 'inProjects(["~platform"]; "shop")', False),
        ('~platform never covers "krateo" (the prefix has a dash) or a namespace that merely contains the word', 'inProjects(["~platform"]; "my-krateo-x") or inProjects(["~platform"]; "krateo")', False),
        ('~platform mixes with names: the name', 'inProjects(["~platform","shop"]; "shop")', True),
        ('~platform mixes with names: the platform', 'inProjects(["~platform","shop"]; "kube-system")', True),
        ('~platform mixes with names: another tenant is out', 'inProjects(["~platform","shop"]; "acme")', False),
        ('an old address (names only) reads as before', 'inProjects(["shop","acme"]; "acme")', True),
        ('an old address never reaches the platform', 'inProjects(["shop"]; "krateo-system")', False),
        ('a row with no namespace is no platform row, and breaks nothing', 'inProjects(["~platform"]; null)', False),
        ('the words: platform alone', 'projectsView(["~platform"])', 'the platform namespaces'),
        ('the words: a name', 'projectsView(["shop"])', 'namespace shop'),
        ('the words: names', 'projectsView(["a","b"])', 'namespaces a, b'),
        ('the words: both', 'projectsView(["shop","~platform"])', 'namespace shop and the platform namespaces'),
    ):
        check(label, jq(defs + expr, None), want)

    tenants_by_checks()

    # Every RESTAction that reads `.projects` carries the define and decides membership by it: none keeps the plain list test.
    OLD = ('any($projSel[]; . == $ns)', 'any($projSel[]; . == $n)', '([.ns] - $projects)', '([.metadata.namespace] - $projects)', '$projects | index($n)')
    for chart, name in READERS:
        f = filter_of(chart, name)
        check(f'{name}: carries the define', 'def inProjects(' in f and 'def isPlatformNs(' in f, True)
        check(f'{name}: decides by inProjects', 'inProjects(' in f.replace('def inProjects(', ''), True)
        check(f'{name}: no plain membership test is left', [o for o in OLD if o in f], [])
        check(f'{name}: the preset is in it', 'krateo-*' in f, True)
        check(f'{name}: a given list reaches it', 'corp-*' in filter_of(chart, name, 'tenancy.platformNamespaces={corp-*}'), True)
else:
    # controls
    path = os.path.join(REPO, 'helm', 'portal', 'templates', 'restaction.projects.yaml')
    original = open(path).read()
    broken = original.replace('if ($platform | length) > 0 then', 'if true then')
    if broken == original:
        failures.append('control: nothing to break (the guard)')
    else:
        try:
            open(path, 'w').write(broken)
            prog = filter_of('portal', 'projects')
        finally:
            open(path, 'w').write(original)
        got = options([ns('shop'), ns('tenant-acme')], program=prog)
        check("control: a menu that always offers Platform is caught (a tenant's user gets it)", '~platform' in values(got), True)
    tpl = os.path.join(REPO, 'helm', 'portal', 'templates', '_tenancy-platform.tpl')
    original = open(tpl).read()
    broken = original.replace('if . == "~platform" then isPlatformNs($ns) else . == $ns end', 'if . == "~platform" then true else . == $ns end')
    if broken == original:
        failures.append('control: nothing to break (the define)')
    else:
        try:
            open(tpl, 'w').write(broken)
            program = filter_of('portal', 'projects')
        finally:
            open(tpl, 'w').write(original)
        defs = program[:program.index('([ .namespaces.items[]?')]
        check('control: a define that reads ~platform as every namespace is caught', jq(defs + 'inProjects(["~platform"]; "shop")', None), True)
    # a label mode that ignores the label
    tpl = os.path.join(REPO, 'helm', 'portal', 'templates', 'restaction.projects.yaml')
    original = open(tpl).read()
    broken = original.replace('| not) | .metadata.name ] }) |', '| not | not) | .metadata.name ] }) |')
    if broken == original:
        failures.append('control: nothing to break (the label mode)')
    else:
        try:
            open(tpl, 'w').write(broken)
            prog = filter_of('portal', 'projects', 'tenancy.tenantsBy=label')
        finally:
            open(tpl, 'w').write(original)
        got = options([ns('shop', TENANT), ns('cilium-secrets')], program=prog)
        check('control: a label mode that reads the label backwards is caught (cilium-secrets stays a tenant)', 'cilium-secrets' in values(got), True)
print(f'{"FAILED" if failures else "ok"}: platform namespaces{" controls" if CONTROLS else ""} ({len(failures)} failure(s))')
for f in failures:
    print('  ' + f)
sys.exit(1 if failures else 0)
