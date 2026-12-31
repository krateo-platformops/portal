#!/usr/bin/env python3
"""The blueprint page shows a caller only the controls they may use.

on demo (2026-11-16): a tenant opening a blueprint saw Uninstall, Update version and Deploy to
fleet. The apiserver refused each write, but the page offered them. Decision: hide them.
blueprint-detail asks the authorizer (SelfSubjectAccessReview) about each control's own request, and
the two Flexes that hold the controls mount them from its `may`.

Two things are checked, over the chart as rendered:
  1. THE PROBE IS THE CONTROL'S REQUEST. Each probe's verb, group, resource and namespace are compared
     with the request the control actually makes (its Button or Form action). A probe that asked
     about a different verb or namespace would hide a control the caller can use, or show one they
     cannot, and nothing else would notice.
  2. THE FLEXES MOUNT WHAT `may` ALLOWS. Both widgetDataTemplate expressions are run with jq over
     every combination of `may`, and over an output with no `may` at all (a probe skipped or failed),
     which must keep every control.

And UNINSTALL'S PLACE AND WORDS (UX audit BP-4, approved mockup): Uninstall is under the header's
"⋯" menu (blueprint-detail-more), never in the row beside Create. Since 2026-12-04 the row holds only Ask
Agentiko and Create; View in marketplace, Deploy to clusters and Uninstall are under "⋯", and the menu,
not the row, follows `may` (fleet, uninstall). Its rest action's `confirmation` is the page's (blueprint-detail's `confirmation`):
"Uninstall <name>?", what it removes, an amber Alert listing the compositions created from it with
their state and a link and the sentence that they are deleted too, none when there are none, and "could not be listed" when they were not read; the blueprint's name is typed
whenever there are compositions or they could not be listed.
The Details card has no Ready or Synced row (the header's pill reads both).
BLUEPRINTS_CHART=<origin/main's chart> is the control: those checks fail there.
And the /blueprints header's words (UX audit BP-3): the page's verb is Create, never the
Marketplace's Install; every blueprint on it is installed already.

Uses `helm` and `jq`. Exit code = number of failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import itertools
import json
import _jqprog
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.environ.get('BLUEPRINTS_CHART') or os.path.join(os.path.dirname(HERE), 'helm', 'blueprints-page')
RELEASE_NS = 'krateo-blueprints-page'


def greyed_failures(spec, out, want):
    """A refused right greys the button and names the reason; an allowed or unanswered one leaves it usable."""
    rules = [t['expression'] for t in spec.get('widgetDataTemplate', []) if t['forPath'] == 'disabled']
    if len(rules) != 1:
        return [f'{len(rules)} rules for disabled, want 1']
    got, wd = jq(template(rules[0]), out), spec['widgetData']
    f = [] if got is want else [f'disabled, may={out.get("may")}: {got} is not {want}']
    return f + ([] if wd.get('disabledReason') and wd.get('disabledReasonKey') else ['a greyed button has no reason'])


def render(*sets):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read().replace('version: CHART_VERSION', 'version: 0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy, '--namespace', RELEASE_NS,
                               '--set', 'namespace=krateo-blueprints'] + [a for v in sets for a in ('--set', v)], capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip())
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def get(docs, kind, name):
    return next(d for d in docs if d.get('kind') == kind and d['metadata']['name'] == name)


def jq(program, data):
    proc = subprocess.run(_jqprog.argv('jq', program), input=json.dumps(data), capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f'jq failed: {proc.stderr.strip()}')
    return json.loads(proc.stdout)


def template(expr):
    expr = expr.strip()
    assert expr.startswith('${') and expr.endswith('}'), expr
    return expr[2:-1]


def probe(ra, name, item):
    """(verb, group, resource, namespace, name) an `access` stage asks about, rendered for `item`. A stage with a POST left on it is not one."""
    step = next(s for s in ra['spec']['api'] if s['name'] == name)
    if set(step) & {'verb', 'path', 'payload'}:
        raise AssertionError(f'{name} keeps a verb, path or payload beside access: {sorted(step)}')
    a = step['access']

    def val(v):
        return jq(template(v), item) if isinstance(v, str) and v.startswith('${') else v
    return (a['verb'], a['group'], a['resource'], val(a.get('namespace')), val(a.get('name')))


ONE_GONE = 'It’s deleted too, usually with its data, unless another blueprint of the same kind takes it over.'
MANY_GONE = 'They’re deleted too, usually with their data, unless another blueprint of the same kind takes them over.'


def confirmation_failures(docs, ra):
    """BP-4: Uninstall's confirmation is the page's words, and Details has no Ready or Synced row."""
    f = []
    button = get(docs, 'Button', 'blueprint-detail-delete')['spec']
    tmpl = {t['forPath']: t['expression'] for t in button.get('widgetDataTemplate') or []}
    if tmpl.get('actions.rest[0].confirmation', '').strip() != '${ .confirmation }':
        f.append(f'Uninstall: the rest action\'s confirmation is not blueprint-detail\'s: {tmpl}')
    if button['widgetData']['actions']['rest'][0].get('requireConfirmation') is not True:
        f.append('Uninstall: requireConfirmation is off')
    prog = ra['spec']['filter']

    def comp(name, ready='True', paused=False):
        conds = [{'type': 'Ready', 'status': ready}]
        if paused:
            conds = [{'type': 'Ready', 'status': 'False', 'reason': 'ReconcilePaused'}, {'type': 'Synced', 'status': 'True'}]
        return {'metadata': {'name': name, 'namespace': 'krateo-system', 'creationTimestamp': f'2026-11-{10 + len(name):02d}T00:00:00Z'},
                'status': {'conditions': conds}}

    def page(**more):
        cd = {'metadata': {'name': 'acme-feedback', 'namespace': 'krateo-system'},
              'spec': {'chart': {'url': 'oci://ghcr.io/krateo-blueprints/charts/acme-feedback', 'version': '0.1.0'}},
              'status': {'apiVersion': 'composition.krateo.io/v0-1-0', 'resource': 'acmefeedbacks',
                         'conditions': [{'type': 'Ready', 'status': 'True'}, {'type': 'Synced', 'status': 'True'}]}}
        return jq(prog, dict({'name': 'acme-feedback', 'namespace': 'krateo-system', 'compdef': cd, 'catalog': {'entries': {}}}, **more))

    def strip(c):
        # the tag's catalog key is the page-wide state key (compositionStateKey); what the tag says is compared, not which key
        if isinstance(c, dict) and isinstance(c.get('alert'), dict) and 'items' in c['alert']:
            c = dict(c, alert=dict(c['alert'], items=[{k: v for k, v in i.items() if k != 'tagKey'} for i in c['alert']['items']]))
        return c

    def check(label, got, want):
        got = strip(got)
        if got != want:
            f.append(f'confirmation, {label}: {got!r} != {want!r}')

    head = {'title': 'Uninstall acme-feedback?', 'titleKey': 'app.blueprints.detail.uninstall-title', 'titleParams': {'name': 'acme-feedback'},
            'message': 'This removes the blueprint acme-feedback from the Platform.', 'messageKey': 'app.blueprints.detail.uninstall-message', 'messageParams': {'name': 'acme-feedback'},
            'okLabel': 'Uninstall', 'okLabelKey': 'app.blueprints.detail.uninstall'}
    check('one composition (the mockup)', page(comps={'items': [comp('acme-feedback-controller', paused=True)]}).get('confirmation'),
          dict(head, typeToConfirm={'value': 'acme-feedback'}, alert={'type': 'warning', 'message': '1 composition was created from it. ' + ONE_GONE, 'messageKey': 'app.blueprints.detail.uninstall-comps', 'messageParams': {'count': 1},
                            'items': [{'label': 'acme-feedback-controller · krateo-system', 'href': '/compositions/krateo-system/acme-feedback-controller', 'tag': 'Paused'}]}))
    two = page(comps={'items': [comp('a'), comp('bb', ready='False')]}).get('confirmation') or {}
    check('twelve and two carry the plural key and the count', ((two.get('alert') or {}).get('messageKey'), (two.get('alert') or {}).get('messageParams')), ('app.blueprints.detail.uninstall-comps', {'count': 2}))
    check('two: plural, newest first, each its state', ((two.get('alert') or {}).get('message'), [(i['label'], i['tag']) for i in (two.get('alert') or {}).get('items', [])]),
          ('2 compositions were created from it. ' + MANY_GONE, [('bb · krateo-system', 'Not ready'), ('a · krateo-system', 'Ready')]))
    check('none: no Alert', page(comps={'items': []}).get('confirmation'), head)
    check('not listed: says so, never "none"', page(compsError=[{'message': 'forbidden'}]).get('confirmation'),
          dict(head, typeToConfirm={'value': 'acme-feedback'}, alert={'type': 'warning', 'message': 'The compositions created from it could not be listed. If there are any, ' + MANY_GONE[0].lower() + MANY_GONE[1:], 'messageKey': 'app.blueprints.detail.uninstall-comps-failed'}))
    check('the by-name reads of the shared compositions failing is "not listed" too, never "none" (the count may be too low)',
          page(compsSharedError=[{'message': 'forbidden'}]).get('confirmation'), page(compsError=[{'message': 'forbidden'}]).get('confirmation'))
    many = page(comps={'items': [comp('c' * (i + 1)) for i in range(12)]}).get('confirmation') or {}
    check('twelve: ten listed, the count is all of them', ((many.get('alert') or {}).get('message'), len((many.get('alert') or {}).get('items', []))),
          ('12 compositions were created from it. ' + MANY_GONE + ' The ten most recent are listed.', 10))
    check('the name is typed when there are compositions, or when they could not be listed; never when there are none',
          [(c or {}).get('typeToConfirm') for c in (many, two, page(compsError=[{'message': 'forbidden'}]).get('confirmation'), page(comps={'items': []}).get('confirmation'))],
          [{'value': 'acme-feedback'}] * 3 + [None])
    # what happens to the compositions is known now (the frontend's 1.8.242 words): they are deleted too, usually with their data
    for c in (many, two, page(compsError=[{'message': 'forbidden'}]).get('confirmation')):
        if 'deleted too' not in json.dumps(c) and 'delet' not in json.dumps(c):
            f.append(f'confirmation does not say that the compositions are deleted too: {c}')
    if 'delet' in json.dumps(head).lower():
        f.append(f'a blueprint with no compositions must not warn about deleting them: {head}')
    info = template(get(docs, 'Descriptions', 'descriptions-blueprint-detail-info')['spec']['widgetDataTemplate'][0]['expression'])
    labels = [i['label'] for i in jq(info, page(comps={'items': []}))]
    check('Details: no Ready or Synced row', [l for l in labels if l in ('Ready', 'Synced')], [])
    return f


def main():
    docs = render()
    f = []
    ra = get(docs, 'RESTAction', 'blueprint-detail')
    item = {'namespace': 'krateo-bp-x', 'name': 'keystone'}

    # 1. Each probe asks about its control's own request.
    delete = get(docs, 'Button', 'blueprint-detail-delete')['spec']['resourcesRefsTemplate'][0]['template']
    update = get(docs, 'Button', 'blueprint-detail-update-latest')['spec']['resourcesRefsTemplate'][0]['template']
    fleet = get(docs, 'Form', 'fleet-rollout')['spec']['resourcesRefs']['items'][0]
    gvr = {'apiVersion': 'core.krateo.io/v1alpha1', 'resource': 'compositiondefinitions', 'name': 'keystone',
           'namespace': 'krateo-bp-x'}       # blueprint-detail's `gvr`, for the page `item` names

    def control(ref):
        def val(v):
            return jq(template(v), {'gvr': gvr}) if isinstance(v, str) and v.startswith('${') else v
        group = val(ref['apiVersion']).split('/')[0]
        verb = {'DELETE': 'delete', 'PATCH': 'patch', 'POST': 'create'}[ref['verb']]
        return (verb, group, val(ref['resource']), val(ref.get('namespace')), val(ref.get('name')))

    for label, stage, ref in [('Uninstall', 'mayDelete', delete), ('Update version', 'mayPatch', update),
                              ('Deploy to fleet', 'mayCreate', fleet)]:
        want, got = control(ref), probe(ra, stage, item)
        if stage == 'mayCreate':
            got = got[:4] + (None,)       # `name` is dropped by snowplow for create
        if got != want:
            f.append(f'{label}: probe {stage} asks about {got}, the control requests {want}')

    # View in marketplace: greyed out, with its reason, only when the caller may not open the Marketplace (an explicit no); a missing answer leaves it live.
    mp = probe(ra, 'mayMarketplace', item)
    if mp != ('list', 'widgets.templates.krateo.io', 'flexes', 'krateo-marketplace', None):
        f.append(f'View in marketplace: probe mayMarketplace asks about {mp}, the page it opens is read as a list of the marketplace-page flexes')
    # marketplacePageNamespace: set to another namespace the stage asks about that one; EMPTY leaves the stage out (an empty namespace would ask about every
    # namespace), so the button has no answer and stays usable, exactly as with a probe that gave none.
    ra_set = get(render('marketplacePageNamespace=my-market'), 'RESTAction', 'blueprint-detail')
    if probe(ra_set, 'mayMarketplace', item) != ('list', 'widgets.templates.krateo.io', 'flexes', 'my-market', None):
        f.append('View in marketplace: a set marketplacePageNamespace must be the namespace the probe asks about')
    ra_empty = get(render('marketplacePageNamespace='), 'RESTAction', 'blueprint-detail')
    if any(s['name'] == 'mayMarketplace' for s in ra_empty['spec']['api']):
        f.append('View in marketplace: an EMPTY marketplacePageNamespace must leave the mayMarketplace stage out, not ask about every namespace')
    if jq(ra_empty['spec']['filter'], {'name': 'k', 'namespace': 'krateo-bp-x', 'compdef': {'metadata': {'name': 'k', 'namespace': 'krateo-bp-x'}, 'spec': {'chart': {'url': 'oci://x/y', 'version': '1'}}, 'status': {}},
                                       'catalog': {'entries': {}}}).get('may', {}).get('marketplace') is not True:
        f.append('View in marketplace: with the stage left out (empty value) the button must stay usable')
    mpb = get(docs, 'Button', 'blueprint-detail-marketplace')['spec']
    mpd = template(next(t['expression'] for t in mpb['widgetDataTemplate'] if t['forPath'] == 'disabled'))
    for may, want in (({'marketplace': False}, True), ({'marketplace': True}, False), ({'marketplace': None}, False), ({}, False)):
        got = jq(mpd, {'may': may})
        if got is not want:
            f.append(f'View in marketplace, may={may}: disabled {got!r} != {want!r}')
    if (mpb['widgetData'].get('disabledReasonKey'), bool(mpb['widgetData'].get('disabledReason'))) != ('app.blueprints.detail.view-marketplace-blocked', True):
        f.append(f'View in marketplace: no reason beside the disabled state: {mpb["widgetData"]}')
    for label, may, want in (('the caller may not list the pages', {'allowed': False}, False), ('the caller may', {'allowed': True}, True)):
        shown = jq(ra['spec']['filter'], {'name': 'k', 'namespace': 'krateo-bp-x', 'compdef': {'metadata': {'name': 'k', 'namespace': 'krateo-bp-x'}, 'spec': {'chart': {'url': 'oci://x/y', 'version': '1'}}, 'status': {}},
                                          'catalog': {'entries': {}}, 'mayMarketplace': may}).get('may', {}).get('marketplace')
        if shown is not want:
            f.append(f'View in marketplace: {label}: may.marketplace {shown!r} != {want!r}')
    if jq(ra['spec']['filter'], {'name': 'k', 'namespace': 'krateo-bp-x', 'compdef': {'metadata': {'name': 'k', 'namespace': 'krateo-bp-x'}, 'spec': {'chart': {'url': 'oci://x/y', 'version': '1'}}, 'status': {}},
                                'catalog': {'entries': {}}}).get('may', {}).get('marketplace') is not True:
        f.append('View in marketplace: no answer from the probe must leave it live')

    # 2. The Flexes mount exactly what `may` allows; no `may` keeps every control.
    # The row (2026-12-04): Ask Agentiko and Create, then "⋯". Onboarding is not in it (it is under the certification evidence); Create stays while the definition failed (drawn disabled, with its reason); it follows nothing else. The menu follows `may`.
    row_spec = get(docs, 'Flex', 'blueprint-detail-actions')['spec']
    row_t = template(row_spec['widgetDataTemplate'][0]['expression'])
    ask, onb, cre, more = 'blueprint-detail-ask-agentiko', 'blueprint-detail-onboard', 'blueprint-detail-create', 'blueprint-detail-more'
    for data, want in (({'onboard': {'show': False}}, [ask, cre, more]), ({'onboard': {'show': True}}, [ask, cre, more]), ({}, [ask, cre, more]),
                       ({'definitionAlert': {'title': 'x'}}, [ask, cre, more]),
                       ({'onboard': {'show': True}, 'definitionAlert': {'title': 'x'}}, [ask, cre, more])):
        got = [i['resourceRefId'] for i in jq(row_t, data)]
        if got != want:
            f.append(f'actions row for {data}: {got} != {want}')
    more = [d for d in docs if d.get('kind') == 'Dropdown' and d['metadata']['name'] == 'blueprint-detail-more']
    if not more:
        f.append('no Dropdown blueprint-detail-more: Uninstall is not under "⋯"')
        menu = None
    else:
        menu = template(more[0]['spec']['widgetDataTemplate'][0]['expression'])
        wd = more[0]['spec']['widgetData']
        if (wd.get('ariaLabel'), wd.get('placement'), more[0]['spec'].get('apiRef', {}).get('name')) != ('More actions', 'bottomRight', 'blueprint-detail'):
            f.append(f'menu: {wd.get("ariaLabel")}, {wd.get("placement")}, apiRef {more[0]["spec"].get("apiRef")}')
    right = template(get(docs, 'Flex', 'blueprint-detail-col-right')['spec']['widgetDataTemplate'][0]['expression'])
    base = {'availableVersions': ['1.0.0', '1.1.0'], 'currentVersion': '1.0.0'}
    for fleet_ok, uninstall_ok, update_ok in itertools.product([True, False], repeat=3):
        out = dict(base, may={'fleet': fleet_ok, 'uninstall': uninstall_ok, 'update': update_ok})
        if menu is not None:
            got_m = [i['resourceRefId'] for i in jq(menu, out)]
            want_m = ['blueprint-detail-marketplace', 'blueprint-detail-fleet', 'blueprint-detail-delete']
            if got_m != want_m:
                f.append(f'menu, may={out["may"]}: {got_m} != {want_m}')
        for b, ok in (('blueprint-detail-fleet', fleet_ok), ('blueprint-detail-delete', uninstall_ok), ('blueprint-detail-update-latest', update_ok), ('blueprint-detail-update-header', update_ok)):
            f.extend(greyed_failures(get(docs, 'Button', b)['spec'], out, not ok))
        got_r = [i['resourceRefId'] for i in jq(right, out)]
        # BPD-1: the right column holds the conditions for EVERY reader (the Versions card, with the update flow, ends the left one); the update flow follows `may`.
        want_r = ['card-blueprint-detail-conditions']
        if got_r != want_r:
            f.append(f'right column, may={out["may"]}: {got_r} != {want_r}')
    for label, out in [('no may', dict(base)), ('may with nulls', dict(base, may={'fleet': None, 'uninstall': None, 'update': None}))]:
        if menu is not None and [i['resourceRefId'] for i in jq(menu, out)] != ['blueprint-detail-marketplace', 'blueprint-detail-fleet', 'blueprint-detail-delete']:
            f.append(f'menu, {label}: {jq(menu, out)} — every control must stay')
        for b in ('blueprint-detail-fleet', 'blueprint-detail-delete', 'blueprint-detail-update-latest', 'blueprint-detail-update-header'):
            f.extend(greyed_failures(get(docs, 'Button', b)['spec'], out, False))
        if [i['resourceRefId'] for i in jq(right, out)] != ['card-blueprint-detail-conditions']:
            f.append(f'right column, {label}: {jq(right, out)} — the conditions must stay')

    f.extend(confirmation_failures(docs, ra))
    subtitle = get(docs, 'PageHeader', 'blueprints-page-header')['spec']['widgetData']['subtitle']
    if 'install a blueprint' in subtitle.lower() or 'Create a composition' not in subtitle:
        f.append(f'/blueprints subtitle: {subtitle!r} — the page creates compositions; installing is the Marketplace\'s')

    for x in f:
        print(f'FAIL  {x}')
    print(f'{"PASS" if not f else "FAIL"}: probes match their controls; Flexes mount what `may` allows ({len(f)} failure(s))')
    return min(len(f), 125)


if __name__ == '__main__':
    sys.exit(main())
