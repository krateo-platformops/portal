#!/usr/bin/env python3
"""The audit page's readers when the caller's ACCESS CHECK failed (audit-facets, audit-unknown-sources, audit-recent-by-resource).

No answer is not a no. `audit.access` says `unread` for a caller whose two access stages failed (an error that is not the apiserver's own
403 or 404) or never answered; a reader then says it could not check, and says "not shared with me" only for an answered no. The 403 and 404
cases are the controls: they must still say "not shared", so the cases tell the two apart.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import json
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.path.join(os.path.dirname(HERE), 'helm', 'audit-page')
JQ = os.environ.get('JQ', 'jq')
STAGE_FAILED = ({'namespaces': None, 'allNamespaces': False, 'namespacesError': [{'code': 500}]},
                {'namespaces': [], 'allNamespacesError': [{'code': 500}]}, {})
ANSWERED_NO = ({'namespaces': [], 'allNamespaces': False}, {'namespaces': [], 'allNamespaces': False, 'namespacesError': [{'code': 403}]},
               {'namespaces': [], 'allNamespacesError': [{'code': 404}]})


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        chart = os.path.join(copy, 'Chart.yaml')
        with open(chart, encoding='utf-8') as handle:
            text = handle.read().replace('CHART_VERSION', '0.0.0')
        with open(chart, 'w', encoding='utf-8') as handle:
            handle.write(text)
        out = subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(out) if d}


def jq(program, data):
    out = subprocess.run(_jqprog.argv(JQ, program.strip()), input=json.dumps(data), capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def main():
    docs = render()
    bad = 0

    def check(what, got, want):
        nonlocal bad
        if got != want:
            bad += 1
            print(f'FAIL {what}:\n  got  {got!r}\n  want {want!r}')

    def ra(name):
        return docs[('RESTAction', name)]['spec']['filter']

    def clean(d):
        return {k: v for k, v in d.items() if v is not None}

    for extra in STAGE_FAILED:
        out = jq(ra('audit-recent-by-resource'), clean(extra))
        check(f'recent-by-resource, access failed {sorted(extra)}: unread and failed, never "none"', (out['scope'], out['failed']), ('unread', True))
        out = jq(ra('audit-facets'), clean(extra))
        check(f'facets, access failed {sorted(extra)}: the prompt says it could not check', out['askHref'].find('could%20not%20check') >= 0 and out['askHref'].find('has%20been%20shared') < 0, True)
        out = jq(ra('audit-unknown-sources'), clean(extra))
        check(f'unknown-sources, access failed {sorted(extra)}: failed', out['failed'], True)
    for extra in ANSWERED_NO:
        out = jq(ra('audit-recent-by-resource'), clean(extra))
        check(f'recent-by-resource, answered no {sorted(extra)}: still "none", not failed', (out['scope'], out['failed']), ('none', False))
        out = jq(ra('audit-facets'), clean(extra))
        check(f'facets, answered no {sorted(extra)}: still "not shared"', out['askHref'].find('has%20been%20shared') >= 0, True)
        out = jq(ra('audit-unknown-sources'), clean(extra))
        check(f'unknown-sources, answered no {sorted(extra)}: not failed', out['failed'], False)
    check('a cluster-wide grant reads (all, not unread)', jq(ra('audit-recent-by-resource'), {'namespaces': [], 'allNamespaces': True, 'recent': {'data': []}})['scope'], 'all')

    print(f'{"PASS" if not bad else "FAIL"}: an access check that failed is "could not check", an answered no is "not shared" ({bad} failure(s))')
    return min(bad, 125)


if __name__ == '__main__':
    sys.exit(main())
