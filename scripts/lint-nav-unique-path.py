#!/usr/bin/env python3
"""
lint-nav-unique-path — no two page roots in the shipped charts declare the same nav path.

restaction.sidebar-nav shows ONE entry per `krateo.io/nav-path` (and per alias), and when several pages declare
a path it picks one: the platform's page over a tenant's copy, then the lower nav-order, then the namespace and
the name. That is the rule for COPIES (a page generated into each tenant's namespace). Two pages of the platform
itself on one path are a chart error: the answer is still deterministic, but which of the two a person opens would
rest on an order and a name nobody decided. So the charts are rendered together, as a cluster has them, and a path
(a root's nav-path or one of its nav-alias entries) declared by two different roots is refused. Link-only entries
own no route and are left out.

`check(docs)` returns the findings, so test-sidebar-nav can hold it against a control. Exit code = findings.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import collections
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)

PATH = 'krateo.io/nav-path'
ALIAS = 'krateo.io/nav-alias'
LINK_ONLY = 'krateo.io/nav-link-only'


def check(docs):
    """The findings, as strings, over a list of rendered documents."""
    declared = collections.defaultdict(set)
    for doc in docs:
        meta = doc.get('metadata') or {}
        notes = meta.get('annotations') or {}
        if not notes.get(PATH) or notes.get(LINK_ONLY) == 'true':
            continue
        who = f"{doc.get('kind')} {meta.get('namespace', '?')}/{meta.get('name')}"
        for path in [notes[PATH]] + [a for a in (notes.get(ALIAS) or '').split(',') if a]:
            declared[path].add(who)
    return [f'{path} is declared by {len(who)} roots: {", ".join(sorted(who))}'
            for path, who in sorted(declared.items()) if len(who) > 1]


def main():
    findings = check(tbi.render_portal_and_pages())
    for finding in findings:
        print(f'[FAIL] {finding}')
    print(f'nav-unique-path: {len(findings)} finding(s)')
    return len(findings)


if __name__ == '__main__':
    sys.exit(main())
