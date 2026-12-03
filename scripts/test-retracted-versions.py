#!/usr/bin/env python3
"""retracted-versions.yaml is well formed, names only this repo's charts, and points at real releases.

installer's CI reads that file and refuses a pin on a listed version. A malformed entry would not fail
there: it would match nothing, and the pin would go through. So the file is checked here, where it is
written, the way krateo-platformops/frontend checks its own (crdgen/retracted_test.go):

  - the top level is `retracted:` and nothing else, and the list is not empty (a parse that reads
    nothing must not pass);
  - each entry has version, charts and reason, and `use`; version and use are plain semver and differ;
  - every chart is one this repo publishes: a `name:` in helm/*/Chart.yaml, read from the tree, not a
    list kept here. A component name, or another repo's chart, would match nothing in installer;
  - (online, the default) the retracted version and `use` are both PUBLISHED for every chart named, by
    `helm show chart` against the registry. Retracting a version nobody can pin is noise, and a `use`
    that does not exist sends the pinning session to a dead end.

A RETIREMENT is the one entry with NO `use`: a chart that was removed from this repo, so no later release
publishes it and there is nothing to pin instead. installer's gate already accepts that shape (its self-test
pins it). It is allowed only when:
  - the chart is ABSENT from the current tree (a chart still in the tree needs a `use`, exactly as before);
  - `reason` is non-empty (it says why, and that there is no successor);
  - the chart really was published by this repo at that `version`, verified OFFLINE from the git tag of that
    version: `git show <version>:helm/<dir>/Chart.yaml` has that `name:`. The tag is fetched (depth 1) when the
    checkout does not have it, which is how CI reaches it;
  - (online) the retracted version is still pullable from the registry, as for any entry.

Usage: test-retracted-versions.py [--offline]. Exit code = number of failures. Runs its controls first:
an unknown chart, a component name, a bad semver and use == version must each be refused.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--offline',))
import glob
import os
import re
import subprocess
import sys

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OCI = 'oci://ghcr.io/krateo-platformops/charts'
SEMVER = re.compile(r'^\d+\.\d+\.\d+$')
REQUIRED = {'version', 'charts', 'reason'}
KEYS = REQUIRED | {'use'}


def published_charts():
    names = set()
    for cy in glob.glob(os.path.join(REPO, 'helm', '*', 'Chart.yaml')):
        with open(cy, encoding='utf-8') as fh:
            name = (yaml.safe_load(fh) or {}).get('name')
        if name:
            names.add(name)
    return names


def tag_charts(version):
    """The chart names this repo had at the git tag `version` (a helm/*/Chart.yaml `name:` in that tag's tree), or None when the tag
    cannot be read. Fetches the tag (depth 1) when the checkout does not have it."""
    def git(*args):
        return subprocess.run(['git', '-C', REPO, *args], capture_output=True, text=True)
    if git('rev-parse', '-q', '--verify', f'refs/tags/{version}^{{commit}}').returncode != 0:
        if git('fetch', '--quiet', '--depth=1', 'origin', f'refs/tags/{version}:refs/tags/{version}').returncode != 0:
            return None
    listing = git('ls-tree', '-r', '--name-only', version, 'helm')
    if listing.returncode != 0:
        return None
    names = set()
    for path in listing.stdout.split():
        if re.fullmatch(r'helm/[^/]+/Chart\.yaml', path):
            shown = git('show', f'{version}:{path}')
            if shown.returncode == 0:
                try:
                    name = (yaml.safe_load(shown.stdout) or {}).get('name')
                except yaml.YAMLError:
                    name = None
                if name:
                    names.add(name)
    return names


def check(doc, known, at_tag=None):
    """Structural failures for a parsed file. `at_tag(version)` returns the chart names that existed at that version's tag (None if
    unreadable); it is how a retirement (an entry with no `use`) is proved to be a chart this repo really published."""
    if not isinstance(doc, dict) or set(doc) != {'retracted'}:
        return ['the file must hold exactly one key, `retracted`']
    entries = doc['retracted']
    if not isinstance(entries, list) or not entries:
        return ['no entries: a parse that reads nothing must not pass']
    out = []
    for e in entries:
        label = repr(e.get('version')) if isinstance(e, dict) else repr(e)
        if not isinstance(e, dict) or not (REQUIRED <= set(e) <= KEYS):
            out.append(f'{label}: an entry has version, charts and reason, and optionally use ({sorted(KEYS)})')
            continue
        retirement = 'use' not in e
        if not (isinstance(e['version'], str) and SEMVER.match(e['version'])):
            out.append(f'{label}: version must be a plain semver string')
        if not retirement:
            if not (isinstance(e['use'], str) and SEMVER.match(e['use'])):
                out.append(f'{label}: use must be a plain semver string, got {e["use"]!r}')
            if e['version'] == e['use']:
                out.append(f'{label}: use names the retracted version itself')
        if not isinstance(e['reason'], str) or not e['reason'].strip():
            out.append(f'{label}: a retraction needs a reason')
        if not isinstance(e['charts'], list) or not e['charts']:
            out.append(f'{label}: names no chart')
            continue
        for chart in e['charts']:
            if retirement:
                # A retirement: the chart is GONE from the tree, and it really was published at that version.
                if chart in known:
                    out.append(f'{label}: {chart!r} is still in the tree, so it needs a `use`: only a chart that was removed can be retired without one')
                    continue
                if at_tag is None:
                    continue
                at = at_tag(e['version']) if isinstance(e['version'], str) else None
                if at is None:
                    out.append(f'{label}: cannot read the git tag {e["version"]!r}, so {chart!r} cannot be shown to have been published there')
                elif chart not in at:
                    out.append(f'{label}: {chart!r} was never a chart of this repo at {e["version"]} (the tag holds {sorted(at)})')
            elif chart not in known:
                out.append(f'{label}: {chart!r} is not a chart this repo publishes (a component name, or another repo\'s chart, matches nothing in installer)')
    return out


def published(chart, version):
    r = subprocess.run(['helm', 'show', 'chart', f'{OCI}/{chart}', '--version', version], capture_output=True, text=True)
    return r.returncode == 0


def controls(known):
    good = {'version': '1.8.119', 'charts': ['alerts-page'], 'use': '1.8.120', 'reason': 'x'}
    cases = {
        'an unknown chart': {**good, 'charts': ['not-a-chart']},
        'a component name (alerts, not alerts-page)': {**good, 'charts': ['alerts']},
        'a bad semver': {**good, 'version': 'v1.8.119'},
        'use == version': {**good, 'use': '1.8.119'},
        'a missing reason key': {k: v for k, v in good.items() if k != 'reason'},
    }
    problems = []
    if 'alerts-page' not in known:
        return ['control: alerts-page is not among the discovered charts, so the controls mean nothing']
    if check({'retracted': [good]}, known):
        problems.append('control: a valid entry was refused')
    if not check({'retracted': []}, known):
        problems.append('control: an empty list was accepted')
    for name, entry in cases.items():
        if not check({'retracted': [entry]}, known):
            problems.append(f'control: {name} was NOT refused')
    # a RETIREMENT: no `use`, the chart gone from the tree, and proved at its tag
    gone = {'version': '1.8.278', 'charts': ['retired-page'], 'reason': 'Retired. No successor.'}
    at_tag = lambda v: {'retired-page', 'alerts-page'} if v == '1.8.278' else None  # noqa: E731
    if check({'retracted': [gone]}, known, at_tag):
        problems.append(f'control: a valid retirement was refused: {check({"retracted": [gone]}, known, at_tag)}')
    for name, entry in {
        'a retirement of a chart that is still in the tree': {**gone, 'charts': ['alerts-page']},
        'a retirement with an empty reason': {**gone, 'reason': '  '},
        'a retirement of a chart that never existed at that tag': {**gone, 'charts': ['never-existed']},
        'a retirement at a tag that cannot be read': {**gone, 'version': '9.9.9'},
        'a retirement with a use that is not semver': {**gone, 'use': 'later'},
    }.items():
        if not check({'retracted': [entry]}, known, at_tag):
            problems.append(f'control: {name} was NOT refused')
    return problems


def main():
    offline = '--offline' in sys.argv[1:]
    known = published_charts()
    problems = controls(known)
    if problems:
        for p in problems:
            print(f'[FAIL] {p}')
        return len(problems)
    print('[PASS] controls: an unknown chart, a component name, a bad semver, use == version, a missing key, an empty list, and a retirement of a chart still in the tree, with an empty reason, of a chart that never existed at its tag or at an unreadable tag are refused; a valid retirement passes')
    with open(os.path.join(REPO, 'retracted-versions.yaml'), encoding='utf-8') as fh:
        doc = yaml.safe_load(fh)
    failures = check(doc, known, tag_charts)
    if not failures and not offline:
        for e in doc['retracted']:
            for chart in e['charts']:
                for v, role in [(e['version'], 'retracted version')] + ([(e['use'], 'use')] if 'use' in e else []):
                    if not published(chart, v):
                        failures.append(f'{e["version"]}: {chart} {v} ({role}) is not published at {OCI}/{chart}')
    for f in failures:
        print(f'[FAIL] {f}')
    if not failures:
        n = len(doc['retracted'])
        print(f'[PASS] retracted-versions.yaml: {n} entr{"y" if n == 1 else "ies"}, charts from {len(known)} published charts'
              + ('' if offline else ', every version and use published'))
    return min(len(failures), 125)


if __name__ == '__main__':
    sys.exit(main())
