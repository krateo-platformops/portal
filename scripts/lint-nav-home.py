#!/usr/bin/env python3
"""
lint-nav-home — at most ONE page root in the shipped charts is the portal's home.

`krateo.io/nav-home: "true"` on a page-root Flex declares the page `/` opens (restaction.sidebar-nav
emits it as the Menu's `home`). Two roots claiming it is a chart error: sidebar-nav still answers
deterministically (lowest nav-order, then namespace/name), but which page a user lands on would then
depend on an order nobody decided. So the charts are rendered together, as a cluster has them, and:

  - more than one root carrying it is refused;
  - the value must be the exact string "true" (an annotation is a string; sidebar-nav compares for it);
  - a home must be a page with a `nav-path` that `/` can navigate to: no `{param}` segment, and not a
    link-only entry (those own no route).

`check(docs)` returns the findings, so test-sidebar-nav can hold it against a control. Exit code =
number of findings.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)

HOME = 'krateo.io/nav-home'
PATH = 'krateo.io/nav-path'
LINK_ONLY = 'krateo.io/nav-link-only'


def check(docs):
    """The findings, as strings, over a list of rendered documents."""
    found = []
    homes = []
    for doc in docs:
        meta = doc.get('metadata') or {}
        notes = meta.get('annotations') or {}
        if HOME not in notes:
            continue
        who = f"{doc.get('kind')} {meta.get('namespace', '?')}/{meta.get('name')}"
        if notes[HOME] != 'true':
            found.append(f'{who}: {HOME} is {notes[HOME]!r}; it must be the string "true"')
            continue
        homes.append(who)
        path = notes.get(PATH) or ''
        if not path:
            found.append(f'{who}: {HOME} with no {PATH}: there is no page to open')
        elif '{' in path:
            found.append(f'{who}: {HOME} on a templated path ({path}): `/` cannot navigate to it')
        if notes.get(LINK_ONLY) == 'true':
            found.append(f'{who}: {HOME} on a link-only entry, which owns no route')
    if len(homes) > 1:
        found.append(f'{len(homes)} roots claim {HOME}, at most one may: {", ".join(sorted(homes))}')
    return found


def main():
    findings = check(tbi.render_portal_and_pages())
    for finding in findings:
        print(f'[FAIL] {finding}')
    print(f'nav-home: {len(findings)} finding(s)')
    return len(findings)


if __name__ == '__main__':
    sys.exit(main())
