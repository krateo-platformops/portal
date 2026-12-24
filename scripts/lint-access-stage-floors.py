#!/usr/bin/env python3
"""A chart whose templates carry an `access` stage declares BOTH snowplow floors, at 1.12.92 or above.

WHY. A RESTAction api step with `access:` (the caller's own access review) exists from snowplow 1.12.92. The snowplow image reads the stage,
the snowplow-crds chart's RESTAction CRD admits the field: an older image takes the stage for an api call with no path, an older CRD prunes it.
So a chart with such a step needs `krateo.io/requires-snowplow` AND `krateo.io/requires-snowplow-crd`, each >= 1.12.92 (the installer's
check-chart-requires-floors refuses a pin below them). A chart that had one and not the other passed every check until a person found it.

    python3 scripts/lint-access-stage-floors.py [chart ...]      all helm/<chart> when none is named
Usage of the rule from a test: scripts/test-access-stage-floors.py (controls over in-memory charts).
"""
if __name__ == '__main__':
    import _args
    _args.check(positionals=None)
import glob
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
NEED = (1, 12, 92)
STAGE = re.compile(r'^\s*(?:-\s+)?access:\s*(?:#.*)?$', re.M)
ANN = {k: re.compile(r'^\s*krateo\.io/requires-%s:\s*["\']?>=\s*(\d+)\.(\d+)\.(\d+)' % k, re.M) for k in ('snowplow', 'snowplow-crd')}


def has_access_stage(templates):
    """templates: {file name: text}. An `access:` key line in a template that is not a comment-only line."""
    return sorted(n for n, t in templates.items() if STAGE.search(re.sub(r'\{\{/\*.*?\*/\}\}', '', t, flags=re.S)))


def findings(name, chart_yaml, templates):
    users = has_access_stage(templates)
    if not users:
        return []
    out = []
    for k, rx in ANN.items():
        m = rx.search(chart_yaml)
        if not m:
            out.append(f'{name}: {users[0]} declares an access stage but Chart.yaml has no krateo.io/requires-{k} (>= 1.12.92)')
        elif tuple(int(x) for x in m.groups()) < NEED:
            out.append(f'{name}: krateo.io/requires-{k} is below 1.12.92, the release that has the access stage')
    return out


def main(names):
    bad = []
    for d in sorted(glob.glob(os.path.join(ROOT, 'helm', '*'))):
        n = os.path.basename(d)
        if names and n not in names or not os.path.exists(os.path.join(d, 'Chart.yaml')):
            continue
        tpl = {os.path.basename(f): open(f).read() for f in glob.glob(os.path.join(d, 'templates', '*.yaml'))}
        bad += findings(n, open(os.path.join(d, 'Chart.yaml')).read(), tpl)
    for b in bad:
        print('  ' + b)
    print(f'lint-access-stage-floors: {len(bad)} finding(s)')
    return len(bad)


if __name__ == '__main__':
    sys.exit(1 if main([a for a in sys.argv[1:] if not a.startswith('-')]) else 0)
