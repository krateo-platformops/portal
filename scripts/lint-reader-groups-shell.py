#!/usr/bin/env python3
"""lint-reader-groups-shell — a group a page chart presets in `readerGroups` must be granted the SHELL by default too.

A group needs BOTH grants: the shell's (portal `readerGroups`, plus the `groups.admins` and `groups.devs` the portal's own
RBAC hardcodes) and each page chart's `readerGroups`. A page that presets a group the shell does not grant by default gives
that group a Role it cannot use: it gets no layout at all and sees nothing. (#1022 preset `tenants` in alerts-page and
incidents-page while the shell's list is empty by default.) A group that exists only on some clusters is set on BOTH
through the installer's componentValues, never preset on one side.

Reads helm/*/values.yaml only (no render). Usage: lint-reader-groups-shell.py. Exit code = findings. It proves it can fail:
it first runs on a copy of the data with a group the shell does not grant, and expects a finding.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import glob
import os
import sys

import yaml

HELM = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'helm')


def load(chart):
    with open(os.path.join(HELM, chart, 'values.yaml'), encoding='utf-8') as fh:
        return yaml.safe_load(fh) or {}


def shell_floor(portal):
    groups = portal.get('groups') or {}
    floor = set(portal.get('readerGroups') or [])
    for key in ('admins', 'devs'):
        floor |= set(groups.get(key) or [])
    return floor


def findings(portal, pages):
    """pages: {chart: values}. One finding per preset group the shell does not grant by default."""
    floor = shell_floor(portal)
    out = []
    for chart, values in sorted(pages.items()):
        for g in values.get('readerGroups') or []:
            if g not in floor:
                out.append(f'{chart}: readerGroups presets {g!r}, which the shell does not grant by default ({sorted(floor)}); '
                           f'set it on both (portal.readerGroups and this) through componentValues, or drop it from the preset')
    return out


def main():
    portal = load('portal')
    pages = {}
    for path in sorted(glob.glob(os.path.join(HELM, '*', 'values.yaml'))):
        chart = os.path.basename(os.path.dirname(path))
        if chart == 'portal':
            continue
        v = load(chart)
        if 'readerGroups' in v:
            pages[chart] = v
    if not pages:
        print('lint-reader-groups-shell: no page chart with readerGroups found: a check that reads nothing must not pass')
        return 1
    # the control: a group the shell does not grant, preset on a page, must be caught; the shell's own groups must not
    bad = findings(portal, dict(pages, control={'readerGroups': ['no-such-group-anywhere']}))
    if not any(b.startswith('control:') for b in bad):
        print('lint-reader-groups-shell: the control did not fail: the check cannot see')
        return 1
    if findings(portal, {'control': {'readerGroups': sorted(shell_floor(portal))}}):
        print('lint-reader-groups-shell: the control with the shell\'s own groups failed')
        return 1
    found = findings(portal, pages)
    for f in found:
        print('FAIL', f)
    print(f'lint-reader-groups-shell: {len(pages)} page chart(s), {len(found)} finding(s)')
    return len(found)


if __name__ == '__main__':
    sys.exit(main())
