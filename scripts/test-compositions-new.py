#!/usr/bin/env python3
"""
test-compositions-new — step 1 of Create composition (/compositions/new), over the charts' own jq.

WHAT IT GUARDS:
  - the count line is a catalog key with its values: the count in the plural, "none yet", "none match
    <q>", and for a failed read ONE KEY PER CAUSE (denied, unreachable, unexpected) with no value in the
    sentence: a translated sentence never carries the backend's English cause;
  - the platform line is a key with the count, and none when no platform blueprint is installed;
  - the Browse all blueprints button is in the footer only for a caller who may open the Blueprints
    page (compositions-new-access), and Cancel always;
  - compositions-new-access answers a boolean and nothing else.
blueprints-cards and compositions-new-access live in helm/portal; the widgets in helm/compositions-page.

Usage: test-compositions-new.py. JQ=gojq runs the same on snowplow's engine.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)

CH = None
KEYS = {'denied': 'app.blueprints.wizard.count-unreadable-denied',
        'unreachable': 'app.blueprints.wizard.count-unreadable',
        'unexpected': 'app.blueprints.wizard.count-unreadable'}


def cd(name, tier=None, ready=True):
    labels = {'krateo.io/tier': tier} if tier else {}
    return {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition',
            'metadata': {'name': name, 'namespace': 'blueprints', 'uid': 'u-' + name, 'labels': labels},
            'spec': {'chart': {'version': '1.0.0', 'url': f'oci://registry.example/{name}'}},
            'status': {'kind': name.title().replace('-', ''),
                       'conditions': [{'type': 'Ready', 'status': 'True' if ready else 'False', 'reason': 'Available' if ready else 'Creating'},
                                      {'type': 'Synced', 'status': 'True', 'reason': 'ReconcileSuccess'}]}}


def cards(extras=None, items=(), error=None):
    ra = CH.get('RESTAction', 'blueprints-cards')['spec']
    stage = next(s for s in ra['api'] if s['name'] == 'compdefs')
    data = dict(extras or {})
    data['compdefs'] = tbi.jq(stage['filter'], {'compdefs': {'items': list(items)}})
    if error is not None:
        data['compdefsError'] = error
    return tbi.jq(ra['filter'], data)['pick']


def widget(kind, name, out, extras=None):
    return tbi.resolved_widget(CH, kind, name, out, extras or {}, f'{kind} {name}')['spec']['widgetData']


def expect(f, what, got, want):
    if got != want:
        f.append(f'{what}: got {got!r}, want {want!r}')


def check_count_line():
    f = []
    some = [cd('web-app'), cd('postgres'), cd('queue', ready=False), cd('authn-crd', tier='platform')]
    p = cards(items=some)
    expect(f, 'two ready blueprints: the plural key with the count', (p['summaryKey'], p['summaryParams']), ('app.blueprints.wizard.count', {'count': 2}))
    expect(f, 'the English sentence stays beside it', p['summary'], '2 blueprints you can create from')
    p = cards(items=[])
    expect(f, 'none installed', (p['summaryKey'], p['summaryParams']), ('app.blueprints.wizard.count-none', {}))
    p = cards({'q': 'zzz'}, items=some)
    expect(f, 'none match the search: the search is the value', (p['summaryKey'], p['summaryParams']), ('app.blueprints.wizard.count-no-match', {'q': 'zzz'}))
    para = widget('Paragraph', 'composition-new-count', {'pick': p})
    expect(f, 'the Paragraph carries the key, its values and the fallback text', (para['textKey'], para['textParams'], para['text']),
           ('app.blueprints.wizard.count-no-match', {'q': 'zzz'}, p['summary']))
    return f


def check_unreadable_names_its_cause_by_key():
    f = []
    causes = {'denied': {'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'},
              'unreachable': {'code': 503, 'reason': 'ServiceUnavailable', 'message': 'dial tcp: connection refused'},
              'unexpected': {'code': 500, 'reason': 'InternalError', 'message': 'boom'}}
    for slug, err in causes.items():
        p = cards(items=[], error=err)
        expect(f, f'{slug}: the key for its kind of failure, no value in the sentence', (p['summaryKey'], p['summaryParams']), (KEYS[slug], {}))
        expect(f, f'{slug}: nothing the backend said is in the output', 'boom' in json.dumps(p) or 'forbidden' in json.dumps(p).lower().replace('access was denied', ''), False)
    p = cards(items=[], error={'code': 403, 'reason': 'Forbidden'})
    # The class of the failure and its key ride in the output for a Details line (Paragraph detailsItems, in the frontend release after 1.8.215):
    expect(f, 'the failure class and its shared key are emitted for a Details line', (p['summaryDetail'], p['summaryDetailKey']), ('access was denied', 'app.shared.read-cause.denied'))
    p = cards(items=[], error='transport failure')
    expect(f, 'a bare transport string is not denied', p['summaryKey'], KEYS['unexpected'])
    return f


def check_platform_line():
    f = []
    p = cards(items=[cd('web-app'), cd('authn-crd', tier='platform'), cd('kagent-crds', tier='platform')])
    expect(f, 'two platform blueprints: the key with the count', (p['platformKey'], p['platformParams']), ('app.blueprints.wizard.platform-note', {'count': 2}))
    para = widget('Paragraph', 'composition-new-platform-note', {'pick': p})
    expect(f, 'the Paragraph carries it', (para['textKey'], para['textParams']), ('app.blueprints.wizard.platform-note', {'count': 2}))
    p = cards(items=[cd('web-app')])
    expect(f, 'none installed: no key', p['platformKey'], '')
    return f


def check_browse_all_only_when_the_page_opens():
    f = []
    ra = CH.get('RESTAction', 'compositions-new-access')['spec']
    expect(f, 'a root found: may open', tbi.jq(ra['filter'], {'root': [{'namespace': 'krateo-blueprints'}]}), {'mayOpenBlueprints': True})
    expect(f, 'a root found but the blueprints unreadable: may not', tbi.jq(ra['filter'], {'root': [{'namespace': 'krateo-blueprints'}], 'compdefsError': {'code': 403}}), {'mayOpenBlueprints': False})
    expect(f, 'no root answered: may not', tbi.jq(ra['filter'], {'root': []}), {'mayOpenBlueprints': False})
    expect(f, 'nothing read at all: may not', tbi.jq(ra['filter'], {}), {'mayOpenBlueprints': False})
    items = lambda out: [i['resourceRefId'] for i in widget('Flex', 'composition-new-actions', out)['items']]
    expect(f, 'may open: Browse all blueprints, then Cancel', items({'mayOpenBlueprints': True}), ['composition-new-all-blueprints', 'composition-new-cancel'])
    expect(f, 'may not: Cancel only', items({'mayOpenBlueprints': False}), ['composition-new-cancel'])
    expect(f, 'no answer: Cancel only', items({}), ['composition-new-cancel'])
    return f


def check_nothing_to_search_or_list_is_left_out():
    f = []
    ids = lambda name, out: [i['resourceRefId'] for i in widget('Flex', name, out)['items']]
    some = [cd('web-app'), cd('postgres')]
    for what, extras, items, error, searchable, grid in (
            ('some blueprints', {}, some, None, True, True),
            ('none at all, no search', {}, [], None, False, False),
            ('none match the search', {'q': 'zzz'}, some, None, True, False),
            ('unreadable', {}, [], {'code': 503, 'reason': 'ServiceUnavailable'}, False, False)):
        p = cards(extras, items=items, error=error)
        expect(f, f'{what}: searchable', p['searchable'], searchable)
        has = lambda name, ref: ref in ids(name, {'pick': p})
        expect(f, f'{what}: the search box', has('composition-new-toolbar', 'composition-new-search'), searchable)
        expect(f, f'{what}: the list', has('page-composition-new', 'composition-new-grid'), grid)
        expect(f, f'{what}: the count line stays', has('composition-new-toolbar', 'composition-new-count'), True)
    return f


CHECKS = [check_nothing_to_search_or_list_is_left_out, check_count_line, check_unreadable_names_its_cause_by_key, check_platform_line, check_browse_all_only_when_the_page_opens]


def main():
    global CH
    CH = tbi.Chart(tbi.render(os.path.join(HERE, '..', 'helm', 'portal')) + tbi.render(os.path.join(HERE, '..', 'helm', 'compositions-page')))
    failed = 0
    for check in CHECKS:
        try:
            problems = check()
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{len(CHECKS) - failed} of {len(CHECKS)} checks passed ({tbi.JQ})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
