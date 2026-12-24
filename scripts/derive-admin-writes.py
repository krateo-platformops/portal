#!/usr/bin/env python3
"""derive-admin-writes — print the write set the admin-facing pages offer, derived from the rendered charts, and
(with --write) regenerate the rule blocks of helm/portal/templates/rbac.admins-write.yaml from it.

The rules in that template are GENERATED, never hand-edited: scripts/test-admins-write.py re-derives the set in CI.
See scripts/_admin_writes.py for what counts, how a kind is resolved, and what is deliberately not granted.

Usage: derive-admin-writes.py [--write]
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--write',))
import os
import sys

import yaml

import _admin_reads as ar
import _admin_writes as aw

TEMPLATE = os.path.join(ar.REPO, 'helm', 'portal', 'templates', 'rbac.admins-write.yaml')
C_BEGIN, C_END = '# BEGIN GENERATED CLUSTER RULES (scripts/derive-admin-writes.py --write)', '# END GENERATED CLUSTER RULES'
N_BEGIN, N_END = '# BEGIN GENERATED NAMESPACE RULES (scripts/derive-admin-writes.py --write)', '# END GENERATED NAMESPACE RULES'
R_BEGIN, R_END = '# BEGIN GENERATED RECORDS RULES (scripts/derive-admin-writes.py --write)', '# END GENERATED RECORDS RULES'

S_BEGIN, S_END = '# BEGIN GENERATED NAMESPACE CREATION RULES (scripts/derive-admin-writes.py --write)', '# END GENERATED NAMESPACE CREATION RULES'


def indent(rules):
    body = yaml.safe_dump(rules, sort_keys=False, default_flow_style=False)
    return ''.join('  ' + l if l.strip() else l for l in body.splitlines(True))


def blocks(repo=ar.REPO):
    writes, uncovered, unresolved, actions, nswrites, excluded = aw.derive(repo)
    if unresolved:
        raise SystemExit(f'writes the derivation cannot place (add them to DATA_DRIVEN or fix the resolver): {unresolved}')
    ns_rules = {ns: aw.rules(w) for ns, w in nswrites.items() if ns in aw.OWNED_NAMESPACES}
    opt_in = {ns: aw.rules(w) for ns, w in nswrites.items() if ns in aw.OPT_IN_NAMESPACES}
    elsewhere = {ns: aw.rules(w) for ns, w in nswrites.items() if ns not in aw.OWNED_NAMESPACES and ns not in aw.OPT_IN_NAMESPACES}
    assert set(ns_rules) <= {'krateo-system'}, 'the template renders the Role for krateo-system only'
    writes, switched = aw.split_switched(writes)
    assert set(switched) == {('', 'namespaces')}, 'the template renders one switched ClusterRole: the creation of namespaces'
    creation = f'{S_BEGIN}\nrules:\n{indent(aw.rules(switched[("", "namespaces")]))}{S_END}'
    cluster = f'{C_BEGIN}\nrules:\n{indent(aw.rules(writes))}{C_END}'
    ns = f'{N_BEGIN}\nrules:\n{indent(ns_rules.get("krateo-system", []))}{N_END}' if ns_rules.get('krateo-system') else \
        f'{N_BEGIN}\nrules: []\n{N_END}'
    records = f'{R_BEGIN}\nrules:\n{indent(opt_in["krateo-blueprint-records"])}{R_END}' if opt_in.get('krateo-blueprint-records') else f'{R_BEGIN}\nrules: []\n{R_END}'
    return cluster, ns, uncovered, elsewhere, excluded, writes, records, creation


def main():
    cluster, ns, uncovered, elsewhere, excluded, writes, records, creation = blocks()
    if '--write' in sys.argv[1:]:
        t = open(TEMPLATE).read()
        for b, e, new in ((C_BEGIN, C_END, cluster), (N_BEGIN, N_END, ns), (R_BEGIN, R_END, records), (S_BEGIN, S_END, creation)):
            i, j = t.index(b), t.index(e) + len(e)
            t = t[:i] + new + t[j:]
        open(TEMPLATE, 'w').write(t)
        print(f'wrote {len(writes)} cluster (group, resource) writes into {os.path.relpath(TEMPLATE, ar.REPO)}')
    else:
        print(cluster + '\n' + ns + '\n' + records + '\n' + creation)
    print('\nNOT granted (data-driven kind):', file=sys.stderr)
    for chart, w, verb, why in uncovered:
        print(f'  {chart}/{w} {verb}: {why}', file=sys.stderr)
    print('NOT rendered (namespace this chart does not own):', file=sys.stderr)
    for nsn, r in elsewhere.items():
        print(f'  {nsn}: {r}', file=sys.stderr)
    print(f'EXCLUDED (per-person grant elsewhere): {len(excluded)} actions in {sorted({n for _, n in excluded})}',
          file=sys.stderr)


if __name__ == '__main__':
    main()
