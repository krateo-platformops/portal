#!/usr/bin/env python3
"""A DEPRECATED blueprint stays visible, installed ones keep working, and the index's words reach the tile, the install page and its form,
over the chart's OWN jq (marketplace.deprecatedDefs, one rule for all three readers).

WHAT IT PINS:
  - Deprecated means the NEWEST version carries the boolean `deprecated: true`. The text "true", a deprecated OLDER version and a
    reason annotation without the flag do not count.
  - The tile of a deprecated blueprint stays in the grid with a Deprecated label; a deprecated chart is NOT OFFERED FOR NEW
    INSTALLATIONS: Install is off on the tile and in the form, with the reason. An installed one keeps its Open.
  - The install page says it (origin RESTAction): the reason (first line, 200 characters), the successor only when the catalog holds a
    chart of that name (and not the chart itself), and its route id. The form button is off.
  - An entry that is not deprecated carries none of it.

Usage: test-marketplace-deprecated.py. JQ=gojq runs the same on gojq. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)


OUTCOME = {'krateo.io/kind': 'outcome'}


def entry(name, version='1.0.0', ann=None, **extra):
    return {'name': name, 'version': version,
            'urls': [f'https://krateo-blueprints.github.io/charts/blueprints/{name}-{version}.tgz'],
            'annotations': dict(OUTCOME, **(ann or {})), **extra}


def merged(blueprints):
    resp = copy.deepcopy(tbi.MERGED)
    resp.update({'servedGroups': {'groups': []}, 'servedKinds': [], 'compdefs': {'items': []},
                 'catalog': tbi.snapshot_catalog(blueprints)})
    return resp


def card(chart, blueprints, cid):
    out = tbi.resolve(chart, 'blueprints-catalog', merged(blueprints), {'community': '1'})
    return {c['id']: c for c in out['cards']}[cid]


def formdef(chart, blueprints, name):
    return tbi.resolve(chart, 'blueprint-install-formdef', merged(blueprints), {'name': name})


def origin(chart, blueprints, name):
    return tbi.resolve(chart, 'blueprint-install-origin', merged(blueprints), {'name': name})


def expect(f, what, got, want):
    if got != want:
        f.append(f'{what}: got {got!r}, want {want!r}')


REASON = 'Replaced by a version that works on every cloud.'


def check_only_a_boolean_on_the_newest_version_counts(chart):
    f = []
    cases = {
        'newest true': ([entry('bp', '2.0.0', deprecated=True), entry('bp', '1.0.0')], 'true'),
        'newest text true': ([entry('bp', '2.0.0', deprecated='true')], 'false'),
        'only an older one': ([entry('bp', '2.0.0'), entry('bp', '1.0.0', deprecated=True)], 'false'),
        'reason without the flag': ([entry('bp', '1.0.0', {'krateo.io/deprecated-reason': REASON})], 'false'),
        'no word at all': ([entry('bp')], 'false'),
    }
    for what, (versions, want) in cases.items():
        c = card(chart, {'bp': versions}, 'bp')
        expect(f, f'{what}: tile flag', c['deprecated'], want)
        expect(f, f'{what}: label', c['deprecatedLabel'], 'Deprecated' if want == 'true' else '')
        expect(f, f'{what}: label key', c['deprecatedKey'], 'app.marketplace.deprecated.tag' if want == 'true' else '')
        expect(f, f'{what}: origin', origin(chart, {'bp': versions}, 'bp')['deprecated']['on'], want == 'true')
    return f


def check_a_deprecated_chart_is_not_offered_for_a_new_installation(chart):
    f = []
    bps = {'bp': [entry('bp', deprecated=True)]}
    c = card(chart, bps, 'bp')
    expect(f, 'the tile stays with Install off', (c['installVisible'], c['installBlocked']), ('true', 'true'))
    expect(f, 'tile reason key', c['installBlockedKey'], 'app.marketplace.deprecated.not-offered')
    fd = formdef(chart, bps, 'bp')
    expect(f, 'form button off', fd['submitDisabled'], True)
    # The install page's own warning says why; the form adds no second notice.
    if any('deprecated' in (n.get('titleKey') or '') for n in fd['notices']):
        f.append(f'the form repeats the warning: {[n.get("titleKey") for n in fd["notices"]]}')
    # Not deprecated: nothing changes.
    ok = {'bp': [entry('bp')]}
    expect(f, 'plain chart installable', (card(chart, ok, 'bp')['installBlocked'], formdef(chart, ok, 'bp')['submitDisabled']), ('false', False))
    # An installed one keeps working: its tile offers Open, never a blocked Install.
    resp = merged(bps)
    resp['compdefs'] = {'items': [{'metadata': {'name': 'bp', 'namespace': tbi.NS},
                                    'spec': {'chart': {'url': 'https://krateo-blueprints.github.io/charts/blueprints', 'repo': 'bp', 'version': '1.0.0'}}, 'status': {}}]}
    got = {c['id']: c for c in tbi.resolve(chart, 'blueprints-catalog', resp, {'community': '1'})['cards']}['bp']
    expect(f, 'installed: Open, Install hidden', (got['openVisible'], got['installVisible'], got['installBlocked']), ('true', 'false', 'false'))
    return f


def check_the_install_page_names_the_reason_and_a_real_successor(chart):
    f = []
    ann = {'krateo.io/deprecated-reason': '  ' + REASON + '\nSecond line is not shown.', 'krateo.io/deprecated-successor': 'bp2'}
    bps = {'bp': [entry('bp', ann=ann, deprecated=True)], 'bp2': [entry('bp2')]}
    d = origin(chart, bps, 'bp')['deprecated']
    expect(f, 'reason, first line only', d['reason'], REASON)
    expect(f, 'successor', (d['successor'], d['successorId']), ('bp2', 'bp2'))
    long = {'bp': [entry('bp', ann={'krateo.io/deprecated-reason': 'x' * 300}, deprecated=True)]}
    expect(f, 'reason length', len(origin(chart, long, 'bp')['deprecated']['reason']), 200)
    gone = {'bp': [entry('bp', ann={'krateo.io/deprecated-successor': 'nowhere'}, deprecated=True)]}
    expect(f, 'a successor the catalog lacks is not offered', origin(chart, gone, 'bp')['deprecated']['successor'], '')
    self_ = {'bp': [entry('bp', ann={'krateo.io/deprecated-successor': 'bp'}, deprecated=True)]}
    expect(f, 'itself is not a successor', origin(chart, self_, 'bp')['deprecated']['successor'], '')
    return f


CHECKS = [check_only_a_boolean_on_the_newest_version_counts, check_a_deprecated_chart_is_not_offered_for_a_new_installation,
          check_the_install_page_names_the_reason_and_a_real_successor]


def main():
    chart = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'marketplace-page')))
    failed = 0
    for check in CHECKS:
        try:
            problems = check(chart)
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError, ValueError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{len(CHECKS) - failed} of {len(CHECKS)} checks passed ({tbi.JQ})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
