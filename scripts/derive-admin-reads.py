#!/usr/bin/env python3
"""derive-admin-reads — print the read set the admin-facing pages need, derived from the rendered charts,
and (with --write) regenerate the rules block of helm/portal/templates/rbac.admins-read.yaml from it.

The rules in that template are GENERATED, never hand-edited: scripts/test-admins-read.py re-derives the set in
CI and fails if the template has fallen behind (a new page reading a new kind) or grew something the pages
do not read. See scripts/_admin_reads.py for exactly what counts as a read and what is excluded and why.

Usage: derive-admin-reads.py [--write]
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--write',))
import os
import sys

import yaml

import _admin_reads as ar

TEMPLATE = os.path.join(ar.REPO, 'helm', 'portal', 'templates', 'rbac.admins-read.yaml')
BEGIN, END = '# BEGIN GENERATED RULES (scripts/derive-admin-reads.py --write)', '# END GENERATED RULES'


def block():
    reads, dynamic, secrets = ar.derive()
    if secrets:
        raise SystemExit(f'a RESTAction reads Secrets, refusing to derive a grant: {secrets}')
    body = yaml.safe_dump(ar.rules(reads), sort_keys=False, default_flow_style=False)
    body = ''.join('  ' + l if l.strip() else l for l in body.splitlines(True))
    return reads, dynamic, f'{BEGIN}\nrules:\n{body}{END}'


def main():
    reads, dynamic, b = block()
    if '--write' in sys.argv[1:]:
        t = open(TEMPLATE).read()
        i, j = t.index(BEGIN), t.index(END) + len(END)
        open(TEMPLATE, 'w').write(t[:i] + b + t[j:])
        print(f'wrote {len(reads)} (group, resource) reads into {os.path.relpath(TEMPLATE, ar.REPO)}')
    else:
        print(b)
    print(f'\n{len(reads)} (group, resource) reads; {len(dynamic)} dynamic-GVR stages NOT covered:', file=sys.stderr)
    for ra, st, path in dynamic:
        print(f'  {ra}/{st}: {path}', file=sys.stderr)


if __name__ == '__main__':
    main()
