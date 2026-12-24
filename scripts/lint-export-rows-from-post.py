#!/usr/bin/env python3
"""
lint-export-rows-from-post -- a Table whose rows come from a POST step does not offer its export.

WHAT HAPPENED. snowplow sends no POST step when it resolves an export. Two tables took all of their rows from one (the
SubjectAccessReviews of Settings > Access preview, the `impact` step of a blueprint's upgrade impact), so their exported file held
only "Preview unavailable" or only the header row. A Table that reads a RESTAction with a POST step must say
`exportable: false`, or be listed in READS_ONLY below with the reason the POST step is not where its rows come from.

WHAT THIS CHECKS: for every chart the dangling-ref lint renders (default values), each Table whose apiRef names a RESTAction of the same chart that
has a step with verb POST either sets `widgetData.exportable: false` or is in READS_ONLY (Table name -> reason). A stale
READS_ONLY entry (a Table that no longer reads a POST step, or already sets exportable: false) is an error, so the list stays honest.
Controls first: a Table over a POST step that exports fails, one with exportable: false passes, a listed one passes, a stale
entry fails. Usage: lint-export-rows-from-post.py. Exit code = findings.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import glob
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('dangling', os.path.join(HERE, 'lint-dangling-refs.py'))
dangling = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dangling)

# Table name -> why its POST step is not where its rows come from. A new Table over a POST step is decided, not added here by reflex.
READS_ONLY = {
    'settings-users': 'the POST steps are the caller\'s own access probes (SelfSubjectAccessReview) that grey a row action; the rows are a GET list',
}


def post_steps(restaction):
    return [a.get('name') for a in (restaction.get('spec') or {}).get('api') or [] if str(a.get('verb') or 'GET').upper() == 'POST']


def findings(docs, listed):
    """(findings, tables over a POST step) for one chart's rendered documents."""
    restactions = {d['metadata']['name']: d for d in docs if isinstance(d, dict) and d.get('kind') == 'RESTAction'}
    out, over = [], set()
    for d in docs:
        if not isinstance(d, dict) or d.get('kind') != 'Table':
            continue
        name = d['metadata']['name']
        ra = restactions.get(((d.get('spec') or {}).get('apiRef') or {}).get('name'))
        if ra is None or not post_steps(ra):
            continue
        over.add(name)
        off = ((d['spec'].get('widgetData') or {}).get('exportable')) is False
        if off and name in listed:
            out.append(f'READS_ONLY {name}: the table already sets exportable: false, delete the entry')
        elif not off and name not in listed:
            out.append(f'Table {name} reads RESTAction {ra["metadata"]["name"]}, which has a POST step ({", ".join(post_steps(ra))}): snowplow sends no POST step in an export, so set exportable: false, or list it in READS_ONLY with the reason')
    return out, over


def controls():
    def ra(name, verb):
        return {'kind': 'RESTAction', 'metadata': {'name': name}, 'spec': {'api': [{'name': 's', 'verb': verb}]}}

    def table(name, ref, exportable=None):
        wd = {} if exportable is None else {'exportable': exportable}
        return {'kind': 'Table', 'metadata': {'name': name}, 'spec': {'apiRef': {'name': ref}, 'widgetData': wd}}
    bad = []
    if len(findings([ra('r', 'POST'), table('t', 'r')], {})[0]) != 1:
        bad.append('a Table over a POST step that exports must fail')
    if findings([ra('r', 'POST'), table('t', 'r', False)], {})[0]:
        bad.append('a Table over a POST step with exportable: false must pass')
    if findings([ra('r', 'POST'), table('t', 'r')], {'t': 'why'})[0]:
        bad.append('a listed Table must pass')
    if findings([ra('r', 'GET'), table('t', 'r')], {})[0]:
        bad.append('a Table over GET steps must pass')
    if len(findings([ra('r', 'POST'), table('t', 'r', False)], {'t': 'why'})[0]) != 1:
        bad.append('a listed Table that already sets exportable: false is a stale entry')
    return bad


def main():
    bad = controls()
    if bad:
        print('\n'.join(f'FAIL control: {b}' for b in bad))
        return 1
    count, seen = 0, set()
    for chart in dangling.CHARTS:
        docs = dangling.render(chart, [])
        if docs is None:
            print(f'FAIL {os.path.basename(chart)}: helm failed to render it')
            count += 1
            continue
        found, over = findings(docs, READS_ONLY)
        seen |= over
        for line in found:
            print(f'FAIL {os.path.basename(chart)}: {line}')
        count += len(found)
    for name in sorted(set(READS_ONLY) - seen):
        print(f'FAIL READS_ONLY {name}: no rendered Table of that name reads a POST step, delete the entry')
        count += 1
    print(f'lint-export-rows-from-post: {len(seen)} table(s) over a POST step, {count} finding(s)')
    return 1 if count else 0


if __name__ == '__main__':
    sys.exit(main())
