#!/usr/bin/env python3
"""bench-audit-pairing-sql — the decoded SQL of the audit page's reads, written one file each, from a chart tree.

Used by bench-audit-pairing.sh to time the audit pairing (portal#1058) against what it replaced: run it once on the NEW tree
and once on a checkout of the commit before the change (the old tree has no `audit-record` detail stages, which are skipped there).
It renders the chart with helm and resolves each RESTAction the way test-audit-page.py does, then keeps the ClickHouse requests:
  list.sql      the rows of /audit (the window of $RANGE, default 24h like the page; administrator: no namespace predicate)
  summary.sql   the figures
  trend.sql     the activity bars
  breakdown.sql the outcome / user / namespace breakdown
  facets.sql    the chips (audit-facets)
  unknown.sql   the line about sources the page does not know (audit-unknown-sources; NEW only)
  moments.sql, people.sql   the drawer's two reads for one change (NEW only); the id is bound as param_rid, written to rid.param
Usage: bench-audit-pairing-sql.py <tree> <outdir> [rid]
Needs helm, go and git (snowplow's path renderer, as test-audit-page.py does).
"""
import importlib.util
import os
import sys

tree, out = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
rid = sys.argv[3] if len(sys.argv) > 3 else 'bench-del-1'
scripts = os.path.join(tree, 'scripts')
sys.path.insert(0, scripts)
spec = importlib.util.spec_from_file_location('tap', os.path.join(scripts, 'test-audit-page.py'))
tap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tap)
os.makedirs(out, exist_ok=True)
c = tap.render()


def write(name, sql):
    # The stand-in's {q:String}-style placeholders do not appear without a search; {rid:String} is bound by clickhouse-local --param_rid.
    open(os.path.join(out, name), 'w').write(sql.replace(' FORMAT JSON', '') + '\n')


class Empty:
    """A stand-in that answers every query with no rows: only the requests matter here."""
    def __call__(self, path):
        return {'meta': [], 'data': [], 'rows': 0}


extras = {'range': os.environ.get('RANGE', '24h')}
if os.environ.get('NS'):
    extras['auditNamespace'] = os.environ['NS']   # a namespace filter case: a rare value, or one that does not exist
reqs, _, _ = tap.records_all(c, extras, tap.ADMIN, ch=Empty())
for stage, fname in (('rows', 'list.sql'), ('summary', 'summary.sql'), ('trend', 'trend.sql'), ('breakdown', 'breakdown.sql')):
    write(fname, tap.sql_of(reqs[stage]))
freqs, _ = tap.facets(c, {'range': os.environ.get('RANGE', '24h')}, tap.ADMIN, Empty())  # the chips ignore the chips: the same with and without NS
write('facets.sql', tap.sql_of(freqs[0][1]))
try:
    ureqs, _ = tap.unknown(c, {'range': os.environ.get('RANGE', '24h')}, tap.ADMIN, rows=[])   # new only: the read of audit-unknown-sources (an administrator's)
    write('unknown.sql', tap.sql_of(ureqs[0][1]))
except (KeyError, AttributeError, IndexError):
    pass
try:
    responses, _ = tap.served(Empty())
    responses['moments'] = responses['people'] = Empty()
    ra = c.get('RESTAction', 'audit-record')
    if not any(s['name'] == 'moments' for s in ra['spec']['api']):
        raise KeyError('no detail stages in this tree')
    dreqs, _, _ = tap.resolve(ra, {'recTime': 't', 'recRid': rid, 'recPhase': 'result'}, responses, tap.ADMIN)
    for name, raw in dreqs:
        if name in ('moments', 'people'):
            write(name + '.sql', tap.sql_of(raw))
    open(os.path.join(out, 'rid.param'), 'w').write(rid)
except (KeyError, AttributeError):
    pass
print('wrote', sorted(os.listdir(out)))
