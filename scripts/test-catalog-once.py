#!/usr/bin/env python3
"""
test-catalog-once — the Marketplace catalog is computed once by the fetcher and shared, and the pages show what they showed.

WHAT IT GUARDS. The fetcher (registry-fetch.sh, MODE=builtin) keeps the catalog in eight parts, and ONE more object, `-list`, with what the cards, chips and
counts of the grid show. Run for real (kubectl a stub that keeps the ConfigMaps, the live channel a local server), and the RESTActions as helm renders them,
step by step (iterators, access stages, filters) with jq:
  1. THE GRID gives the SAME answer from the list as from the parts, for searches, filters and sections, and for three people (one who may do everything,
     one who may read the records by name, one who may read none), with registries, installed blueprints and approvals; from the list it reads no part.
  2. THE LIST IS NOT USED, and the answer stays the same, when it is missing, refused by the caller's rights (no refused read is made), of another run, made from another catalog
     ConfigMap, of another format, or not JSON: an older fetcher or an older portal shows the same page.
  3. THE FETCHER writes the list only when it changes, writes it with the moment the status carries, does not write one that is too large (and a page then reads the parts),
     keeps it when the live channel does not answer, and does not fail when it cannot be written. An index that is not valid stays unread (null).
  4. A PAGE ABOUT ONE BLUEPRINT gives the same answer from the one part it reads as from all eight, for blueprints, an operator (all parts: the blueprints that need it), its
     definitions, a deprecated chart with a successor in another part, a registry's copy, a name nobody has, and no name; one part is read, not eight.
  5. A PART THAT CANNOT BE READ is said: the page never calls the blueprint absent from the catalog.
Usage: test-catalog-once.py. Needs sh, curl, jq, yq, helm. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
import http.server
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SCRIPT = os.path.join(REPO, 'helm', 'portal', 'files', 'registries', 'registry-fetch.sh')
sys.path.insert(0, HERE)
import _step_order as so  # noqa: E402
from _liveparts import part_of  # noqa: E402
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)

BASE = 'blueprints-catalog-index'
PARTS = ['%s-charts-%d' % (BASE, i) for i in range(8)]
LIST = BASE + '-list'
STATUS = BASE + '-status'
K = 'krateo.io/'


def chart(name, version, ann=None, live=True, **more):
    e = {'name': name, 'version': version, 'apiVersion': 'v2', 'type': 'application', 'appVersion': '1', 'description': f'{name} {version}', 'digest': (name + version).encode().hex().ljust(64, '0')[:64],
         'created': '2026-0%d-01T00:00:00Z' % (1 + sum(map(ord, name)) % 9), 'urls': [f'https://live.example/{name}-{version}.tgz' if live else f'charts/{name}-{version}.tgz'], 'keywords': [name.split('-')[0], 'demo'],
         'home': 'https://example.test', 'sources': ['https://github.com/krateo-blueprints/' + name], 'annotations': {K + k: v for k, v in (ann or {}).items()}}
    e.update(more)
    return e


OUT = {'kind': 'outcome', 'maturity': 'beta'}
NEEDS = ['database', 'network', 'virtual-machine', 'storage']
LIVE = {'apiVersion': 'v1', 'generated': '2026-12-25T01:00:00Z', 'entries': {}}
SNAP = {'apiVersion': 'v1', 'generated': '2026-12-01T00:00:00Z', 'entries': {}}
for i in range(14):
    n = '%s-%02d' % (('db', 'net', 'vm', 'store')[i % 4], i)
    ann = dict(OUT, category=NEEDS[i % 4], **{'runs-on': ('aws', 'azure', 'any-cluster')[i % 3], 'display-name': 'The %s %d' % (n.split('-')[0], i), 'requires-ec2-chart': '>=1.0.0', 'creates': '1 core/Service'})
    LIVE['entries'][n] = [chart(n, '1.%d.0' % v, ann) for v in (2, 1, 0)]
    if i % 2:   # tested, some at the version the live index leads with, some at an older one, some expired
        t = LIVE['entries'][n][0 if i % 3 else 1]
        SNAP['entries'][n] = [chart(n, t['version'], dict(ann, **{'tested-on': '2026-12-0%d' % (1 + i % 8), 'tested-until': ('2099-01-01', '2020-01-01')[i % 5 == 0]}), live=False, digest=t['digest'], description=n + ' as the list says it')]
for i in range(30):   # single resources: counted, never shown
    n = 'single-%02d' % i
    LIVE['entries'][n] = [chart(n, '0.%d.0' % v, {'category': 'oldword' if i == 3 else 'database', 'maturity': 'alpha'}) for v in (3, 2)]
SNAP['entries']['single-04'] = [chart('single-04', '0.1.0', {'maturity': 'alpha', 'tested-on': '2026-12-01'}, live=False)]
SNAP['entries']['only-snapshot'] = [chart('only-snapshot', '3.0.0', dict(OUT, category='storage'), live=False)]
SNAP['entries']['not-listed'] = [chart('not-listed', '3.0.0', {'kind': 'outcome'}, live=False)]
LIVE['entries']['foreign'] = [chart('foreign', '9.0.0', OUT, sources=['https://github.com/someone/foreign'])]
LIVE['entries']['old-one'] = [chart('old-one', '2.0.0', dict(OUT, **{'deprecated-reason': 'Use the other one', 'deprecated-successor': 'net-01'}), deprecated=True)]
SNAP['entries']['old-two'] = [chart('old-two', '1.0.0', dict(OUT, **{'deprecated-reason': 'x', 'deprecated-successor': 'db-00'}), live=False, deprecated=True)]
OPS = {'apiVersion': 'v1', 'entries': {
    'ec2-chart': [chart('ec2-chart', '1.15.2', {'kind': 'operator', 'manages': 'aws', 'provides-component': 'ec2-chart', 'display-name': 'Amazon EC2', 'maturity': 'beta', 'tested-on': '2026-12-01', 'tested-until': '2099-01-01', 'install-namespace': 'ack-system',
                                                 'requires-crd': 'vpcs.ec2.example.io', 'definitions-chart': 'ec2-chart-crds'}, live=False), chart('ec2-chart', '1.15.1', {}, live=False, urls=['https://elsewhere.example/ops/ec2-chart-1.15.1.tgz'])],
    'ec2-chart-crds': [chart('ec2-chart-crds', '1.15.2', {'kind': 'definitions'}, live=False)],
    'azure-op': [chart('azure-op', '2.0.0', {'kind': 'operator', 'manages': 'azure', 'provides-component': 'azure-op'}, live=False)],
    'retired-op': [chart('retired-op', '1.0.0', {'kind': 'operator', 'manages': 'aws', 'provides-component': 'retired-op', 'deprecated-reason': 'Use the other one', 'deprecated-successor': 'db-00'}, live=False, deprecated=True)],
    'upstream': [chart('upstream', '5.0.0', {}, live=False)]}}
REG = {'_registries.json': json.dumps([{'name': 'acme', 'enabled': True, 'ok': True, 'result': 'ok', 'lastFetch': '2026-12-20T00:00:00Z', 'url': 'https://acme.example/charts/'}, {'name': 'late', 'enabled': True, 'ok': False, 'result': 'Timeout'}]),
       'acme.json': json.dumps({'entries': {'db-00': [chart('db-00', '7.0.0', dict(OUT, category='database'))], 'single-05': [chart('single-05', '1.0.0', {})], 'acme-only': [chart('acme-only', '1.0.0', dict(OUT, category='environment', **{'runs-on': 'openstack'}))]}})}
CDS = [{'metadata': {'name': n + '-cd', 'namespace': 'krateo-system'}, 'spec': {'chart': dict(repo=repo, url=url, version=v)}, 'status': {'kind': kind, 'apiVersion': 'composition.krateo.io/v1-0-0', 'resource': kind.lower() + 's'}}
       for n, repo, url, v, kind in (('db-00', 'db-00', 'http://127.0.0.1:{port}/charts/blueprints', '1.1.0', 'Db00'), ('net-01', 'net-01', 'https://other.example/x', '1.0.0', 'Net01'),
                                     ('ec2', 'ec2-chart', 'https://elsewhere.example/ops', '1.15.1', 'Ec2Chart'), ('oci', '', 'oci://ghcr.io/x/vm-02:1.2.0', '1.2.0', 'Vm02'))]

STUB = r'''#!/bin/sh
# kubectl stub that KEEPS ConfigMaps in $FIX/cm/<name>.json, moves their resourceVersion on a patch and records every patch in $FIX/log
case "$1" in
  get) [ "$2" = configmap ] || exit 1
    if [ -f "$FIX/cm/$3.json" ]; then cat "$FIX/cm/$3.json"; else echo "NotFound" >&2; exit 1; fi ;;
  patch)
    name=$3; shift; shift; shift
    while [ "$#" -gt 0 ]; do if [ "$1" = "--patch-file" ]; then pf=$2; break; fi; shift; done
    [ "$name" != "${REFUSE:-}" ] || { echo "Forbidden" >&2; exit 1; }
    echo "$name" >> "$FIX/log"
    jq -c --slurpfile p "$pf" '.data = ((.data // {}) + $p[0].data) | .metadata.resourceVersion = ((.metadata.resourceVersion // "1" | tonumber) + 1 | tostring)' "$FIX/cm/$name.json" > "$FIX/cm/$name.json.new"
    mv "$FIX/cm/$name.json.new" "$FIX/cm/$name.json" ;;
  *) exit 1 ;;
esac
'''


class Handler(http.server.BaseHTTPRequestHandler):
    up = True

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps(LIVE).encode() if Handler.up else b''
        self.send_response(200 if Handler.up else 404)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


fails, done = [], [0]


def expect(ok, what, more=''):
    done[0] += 1
    if not ok:
        fails.append(what)
        print(f'FAIL {what} {more}'[:1500])


class Cluster:
    """What the RESTActions read: the ConfigMaps the fetcher left, the definitions, the registries, the records."""

    def __init__(self, fix, port):
        self.fix, self.port = fix, port
        self.reads = []
        self.refuse = set()

    def cm(self, name):
        p = os.path.join(self.fix, 'cm', name + '.json')
        return json.load(open(p)) if os.path.exists(p) else None

    def get(self, path, person):
        self.reads.append(path)
        name = path.rsplit('/', 1)[-1]
        if name in self.refuse:
            return None, {'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}
        if '/configmaps/' in path:
            if name == 'marketplace-registries-index' or 'registr' in name:
                return {'data': REG}, None
            if name.startswith('blueprint-record-'):
                if person == 'none':
                    return None, {'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}
                rec = RECORDS.get(name)
                return (rec, None) if rec else (None, {'code': 404, 'reason': 'NotFound', 'message': f'configmaps "{name}" not found', 'details': {'name': name}})
            got = self.cm(name)
            return (got, None) if got else (None, {'code': 404, 'reason': 'NotFound', 'message': f'configmaps "{name}" not found'})
        if path.endswith('/configmaps'):
            return {'items': list(RECORDS.values())}, None
        if path.endswith('/compositiondefinitions'):
            return {'items': [] if person == 'none' else json.loads(json.dumps(CDS).replace('{port}', str(self.port)))}, None
        if path.endswith('/customresourcedefinitions/compositiondefinitions.core.krateo.io'):   # the install form is built from it
            chart_ = {'type': 'object', 'properties': {'url': {'type': 'string'}, 'repo': {'type': 'string'}, 'version': {'type': 'string'}}}
            return {'spec': {'versions': [{'name': 'v1alpha1', 'schema': {'openAPIV3Schema': {'properties': {'spec': {'type': 'object', 'properties': {'chart': chart_}}}}}}]}}, None
        if path == '/apis':
            return {'groups': [{'name': 'composition.krateo.io', 'versions': [{'version': 'v1-0-0'}]}]}, None
        if path == '/apis/composition.krateo.io/v1-0-0':
            return {'resources': [{'kind': 'Db00', 'name': 'db00s'}, {'kind': 'Net01', 'name': 'net01s'}]}, None
        return None, {'code': 404, 'reason': 'NotFound', 'message': 'not found'}

    def may(self, person, access):
        if access.get('name') in self.refuse:
            return False
        if access.get('name') == LIST:
            return self.may_list
        if access.get('resource') == 'configmaps':
            return {'admin': True, 'member': access['verb'] == 'get', 'none': False}[person]
        return person == 'admin'
    may_list = True


RECORDS = {'blueprint-record-' + n: {'metadata': {'name': 'blueprint-record-' + n}, 'data': {'approved.by': 'someone', 'approved.digest': d}} for n, d in
           (('db-00', LIVE['entries']['db-00'][0]['digest']), ('net-05', LIVE['entries']['net-05'][0]['digest']), ('store-03', 'f' * 64))}


def resolve(ra, extras, cluster, person='admin', all_parts=False):
    """The answer of a RESTAction, its steps run as snowplow runs them. all_parts: the comparison, a page about one blueprint given all eight parts."""
    api = {s['name']: s for s in ra['spec']['api']}
    data = copy.deepcopy(extras)
    for name in so.running_order(ra['spec']['api']):
        step = api[name]
        key = step.get('errorKey', 'error')
        if step.get('access'):
            a = {k: (tbi.jq(v[2:-1], data) if isinstance(v, str) and v.startswith('${') else v) for k, v in step['access'].items()}
            data[name] = {'allowed': cluster.may(person, a)}
            continue
        it = (step.get('dependsOn') or {}).get('iterator')
        items = [None]
        if it:
            it = it[2:-1] if it.startswith('${') else it
            items = tbi.jq(it, data, empty_ok=True)
            items = items if isinstance(items, list) else []
            if all_parts and name == 'catalogPart':
                items = [{'part': p} for p in PARTS]
        out, errors, some = None, [], False
        for item in items:
            path = step['path']
            if path.startswith('${'):
                path = tbi.jq(path[2:-1], data if item is None else item)
            got, err = cluster.get(path, person)
            if err:
                errors.append(err)
                continue
            val = tbi.jq(step['filter'], {name: got, 'extras': extras}) if step.get('filter') else got
            if not some:
                out, some = val, True
            elif isinstance(val, list):
                out = (out if isinstance(out, list) else [out]) + val
            else:
                out = (out if isinstance(out, list) else [out]) + [val]
        if some:
            data[name] = out
        if errors:
            data[key] = errors
    return tbi.jq(ra['spec']['filter'], data)


QUERIES = [{}, {'community': '1'}, {'q': 'db'}, {'q': 'the vm'}, {'q': 'nothing-like-this'}, {'category': 'database', 'community': '1'}, {'category': 'NETWORK'}, {'category': 'oldword'}, {'category': 'demo', 'community': '1'}, {'sort': 'recent', 'community': '1'},
           {'section': 'operators'}, {'section': 'operators', 'cloud': 'aws'}, {'section': 'operators', 'q': 'amazon'}, {'section': 'operators', 'show': '2'}, {'cloud': 'azure', 'community': '1'}, {'cloud': 'openstack', 'community': '1'},
           {'spotlight': 'net-05', 'community': '1'}, {'community': '1', 'q': 'as the list'}, {'category': 'all', 'community': '1'}, {'category': 'storage', 'community': '1', 'cloud': 'any-cluster', 'sort': 'recent'}]


def main():
    if not shutil.which('yq'):
        sys.exit('test-catalog-once: `yq` is not on PATH (the fetcher reads the index with it)')
    docs = tbi.render_portal_and_pages()
    ras = {d['metadata']['name']: d for d in docs if d['kind'] == 'RESTAction'}
    cron = next(d for d in docs if d['kind'] == 'CronJob' and d['metadata']['name'] == 'marketplace-catalog-parts')
    env0 = {e['name']: e['value'] for e in cron['spec']['jobTemplate']['spec']['template']['spec']['containers'][0]['env'] if 'value' in e}
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    fix = tempfile.mkdtemp(prefix='catalog-once-')
    os.makedirs(os.path.join(fix, 'cm')); os.makedirs(os.path.join(fix, 'bin'))
    open(os.path.join(fix, 'bin', 'kubectl'), 'w').write(STUB)
    os.chmod(os.path.join(fix, 'bin', 'kubectl'), 0o755)

    def put(name, data, rv='7'):
        json.dump({'metadata': {'name': name, 'resourceVersion': rv}, 'data': data}, open(os.path.join(fix, 'cm', name + '.json'), 'w'))

    def fetch(**extra):
        open(os.path.join(fix, 'log'), 'w').close()
        env = dict(os.environ, **env0)
        env.update(PATH=os.path.join(fix, 'bin') + os.pathsep + os.environ['PATH'], FIX=fix, MODE='builtin', NAMESPACE='krateo-system', TMPDIR=fix, BLUEPRINTS_REPO_BASE=f'http://127.0.0.1:{port}/charts/blueprints', **extra)
        p = subprocess.run(['sh', SCRIPT], env=env, capture_output=True, text=True, timeout=180)
        return p, open(os.path.join(fix, 'log')).read().split()
    try:
        for n in PARTS + [STATUS, LIST]:
            put(n, {})
        put(BASE, {'blueprints-index.json': json.dumps(SNAP), 'operators-index.json': json.dumps(OPS)}, rv='41')
        p, log = fetch()
        expect(p.returncode == 0 and sorted(set(log)) == sorted([*(n for n in PARTS if n in log), STATUS, LIST]) and log[-2:] == [LIST, STATUS], 'the first run writes the parts, the list, then the status', f'{log} {p.stderr[-400:]}')
        c = Cluster(fix, port)
        lst = json.loads(c.cm(LIST)['data'].get('list.json', '{}'))
        status = json.loads(c.cm(STATUS)['data']['status.json'])
        expect(lst.get('updatedAt') == status['updatedAt'] and lst.get('snapshot') == '41' and lst.get('format') == '1', 'the list names the status and the catalog ConfigMap it belongs to')
        expect(lst['blueprints']['single-00'] == [{'name': 'single-00', 'annotations': {'krateo.io/category': 'database'}}], 'a chart that is only counted carries its name and category', lst['blueprints'].get('single-00'))
        expect('foreign' not in lst['blueprints'] and lst['operators']['upstream'] == [], 'a chart nobody of ours published is not in it; an entry that is no operator is there by name only')
        expect('home' not in json.dumps(lst) and 'krateo.io/creates' not in json.dumps(lst), 'it carries only what the grid shows')
        expect(all(isinstance(v, list) and len(v) == 1 for v in lst['published'].values()) and sorted(lst['published']) == sorted(SNAP['entries']) and lst['published']['net-01'][0]['annotations']['krateo.io/maturity'] == 'beta',
               'the published list is in it in the shape of the catalog ConfigMap, with the test levels', lst['published'].get('net-01'))
        p, log = fetch()
        expect(p.returncode == 0 and log == [], 'a second run with nothing new writes nothing', log)

        # 1. the grid: the list against the parts
        grid = ras['blueprints-catalog']
        first = {}
        for person in ('admin', 'member', 'none'):
            for q in QUERIES:
                c.may_list, c.reads = True, []
                a = resolve(grid, q, c, person)
                used = list(c.reads)
                c.may_list, c.reads = False, []
                b = resolve(grid, q, c, person)
                expect(a == b, f'the grid is the same from the list and from the parts: {person} {q}', '\n' + '\n'.join(f'{k}: {json.dumps(a[k])[:300]} != {json.dumps(b[k])[:300]}' for k in b if a.get(k) != b[k]))
                if q in ({}, {'community': '1'}, {'section': 'operators'}):
                    first[(person, json.dumps(q))] = a
                    expect(not [r for r in used if r.rsplit('/', 1)[-1] in PARTS] and any(r.endswith(LIST) for r in used), f'from the list no part is read ({person})', used)
                    expect(len([r for r in c.reads if r.rsplit('/', 1)[-1] in PARTS]) == 8 and not any(r.endswith(LIST) for r in c.reads), f'who may not read the list makes no refused read and reads the parts ({person})')
        c.may_list = True
        full = first[('admin', json.dumps({'community': '1'}))]
        expect(len(full['cards']) >= 14 and full['otherEntries'] >= 30 and full['total'] == full['otherEntries'] + full['outcomeTotal'] + full['operatorTotal'], 'the comparison is over real cards and counts', {k: full[k] for k in ('total', 'otherEntries', 'outcomeTotal', 'operatorTotal')})
        expect(any(x['installed'] for x in full['cards']) and any(x['cert'] == 'approved' for x in full['cards']) and any(x['levelState'] == 'expired' for x in full['cards']) and any(x['registry'] == 'acme' for x in full['cards']) and any(x['deprecated'] == 'true' for x in full['cards']),
               'and over installed, approved, expired, registry and deprecated ones')
        expect(len({json.dumps(first[(p_, '{}')], sort_keys=True) for p_ in ('admin', 'member', 'none')}) == 3, 'the three people see three different answers')

        older = [n for n, v in SNAP['entries'].items() if n in LIVE['entries'] and v[0]['version'] != LIVE['entries'][n][0]['version'] and n.split('-')[0] in ('db', 'net', 'vm', 'store')]
        by_id = {x['id']: x for x in full['cards']}
        expect(older and all(n in by_id and by_id[n]['name'] == n and by_id[n]['version'] == SNAP['entries'][n][0]['version'] for n in older), 'a tested version that is no longer the newest has its card, with its name and version', older)

        # 2. a list that may not be used
        good = c.cm(LIST)
        want = first[('admin', json.dumps({'community': '1'}))]

        def refused_list(what, body=None, rv=None):
            snap0 = c.cm(BASE)
            if body is not None:
                put(LIST, body)
            if rv:
                put(BASE, snap0['data'], rv=rv)
            c.reads = []
            got = resolve(grid, {'community': '1'}, c)
            expect(got == want and len([r for r in c.reads if r.rsplit('/', 1)[-1] in PARTS]) == 8, f'the parts answer, and the same: {what}')
            json.dump(good, open(os.path.join(fix, 'cm', LIST + '.json'), 'w')); json.dump(snap0, open(os.path.join(fix, 'cm', BASE + '.json'), 'w'))
        wrong = lambda **kw: {'list.json': json.dumps(dict(lst, blueprints={}, **kw))}
        refused_list('an empty list (an older fetcher)', {})
        refused_list('not JSON', {'list.json': '{'})
        refused_list('a list of another run', wrong(updatedAt='2020-01-01T00:00:00Z'))
        refused_list('a list of another format', wrong(format='2'))
        refused_list('the catalog ConfigMap has changed since', rv='99')
        # CONTROL: the same broken content under the right names IS used, so the checks above do look
        put(LIST, wrong())
        expect(resolve(grid, {'community': '1'}, c) != want, 'CONTROL: a list with the right moment and nothing in it changes the page')
        json.dump(good, open(os.path.join(fix, 'cm', LIST + '.json'), 'w'))

        # 3. the fetcher
        put(BASE, c.cm(BASE)['data'], rv='42')
        p, log = fetch()
        expect(log == [LIST] and json.loads(c.cm(LIST)['data']['list.json'])['snapshot'] == '42' and json.loads(c.cm(LIST)['data']['list.json'])['updatedAt'] == status['updatedAt'], 'the catalog ConfigMap was written again: only the list follows, the moment stays', log)
        Handler.up = False
        p, log = fetch()
        failed = json.loads(c.cm(STATUS)['data']['status.json'])
        expect(p.returncode == 0 and log == [STATUS] and failed['result'] == 'Failed' and failed['updatedAt'] == status['updatedAt'], 'the live channel does not answer: the list stays and is still the one the status names', log)
        c.reads = []
        stale = resolve(grid, {'community': '1'}, c)
        expect(stale['indexNoteKey'] == 'app.marketplace.catalog.not-refreshed' and any(r.endswith(LIST) for r in c.reads) and not [r for r in c.reads if r.rsplit('/', 1)[-1] in PARTS], 'the page then says when the list is from, from the list')
        Handler.up = True
        fetch()
        for n in PARTS + [STATUS, LIST]:
            put(n, {})
        # over the limit: the parts of this fixture fit in it, the list does not
        sizes = [len(json.dumps(x)) for x in (lst,)]
        p, log = fetch(MAX_PART_BYTES=str(sizes[0] // 2))
        ok_parts = STATUS in log and any(n in log for n in PARTS)
        expect(p.returncode == 0 and ok_parts and LIST not in log and 'over the' in p.stderr, 'a list over the limit is not written and the run says so; the parts and the status are', f'{log} {p.stderr[-300:]}')
        expect(resolve(grid, {'community': '1'}, c) == want, 'and the page reads the parts')
        p, log = fetch(REFUSE=LIST)
        expect(p.returncode == 0 and LIST not in log and 'could not be written' in p.stderr, 'a list that cannot be written does not fail the run', f'{log} {p.stderr[-300:]}')
        p, log = fetch()
        expect(log == [LIST] and json.loads(c.cm(LIST)['data']['list.json'])['updatedAt'] == json.loads(c.cm(STATUS)['data']['status.json'])['updatedAt'], 'the next run writes it, with the moment the status already has', log)
        put(BASE, {'blueprints-index.json': '{broken', 'operators-index.json': json.dumps(OPS)}, rv='50')
        fetch()
        broken = json.loads(c.cm(LIST)['data']['list.json'])
        expect(broken['published'] is None and broken['operators'], 'an index that is not valid stays unread in the list')
        a = resolve(grid, {'community': '1'}, c); c.may_list = False; b = resolve(grid, {'community': '1'}, c); c.may_list = True
        expect(a == b and a['indexNoteKey'] == 'app.marketplace.grid.unread-part', 'and the page says so, the same from the list and from the parts', a['indexNoteKey'])
        put(BASE, {'blueprints-index.json': json.dumps(SNAP), 'operators-index.json': json.dumps(OPS)}, rv='51')
        fetch()

        # 4. and 5. one blueprint, one part
        names = ['db-00', 'net-01', 'vm-02', 'store-03', 'db-04', 'net-05', 'single-00', 'single-04', 'only-snapshot', 'not-listed', 'old-one', 'old-two', 'ec2-chart', 'ec2-chart-crds', 'azure-op', 'retired-op', 'upstream', 'db-00~acme', 'acme-only~acme', 'foreign', 'nobody-has-this', '']
        apart = {n: part_of(n.split('~')[0]) for n in names}
        expect(len(set(apart.values())) >= 6 and apart['retired-op'] != apart['db-00'], 'the names are spread over the parts', apart)
        for ra in ('marketplace-detail', 'blueprint-install-origin', 'blueprint-install-formdef'):
            for n in names:
                c.refuse, c.reads = set(), []
                run = lambda **kw: _try(ras[ra], {'name': n}, c, **kw)
                one = run()
                read = {r.rsplit('/', 1)[-1] for r in c.reads} & set(PARTS)
                expect(one == run(all_parts=True), f'{ra} {n!r}: the same from its part as from all eight', f'\n{json.dumps(one)[:600]}')
                operator = ra == 'marketplace-detail' and n in ('ec2-chart', 'azure-op', 'retired-op')
                expect(PARTS[apart[n]] in read and (len(read) == 8 if operator else len(read) <= 2), f'{ra} {n!r}: reads {"all eight, for the blueprints that need it" if operator else "its own part"}', sorted(read))
        # an operator: its entry is read from the operators index, with its notes (the fetcher keeps no deprecated-* note of a blueprint)
        dep = resolve(ras['blueprint-install-origin'], {'name': 'retired-op'}, c)
        expect((dep.get('deprecated') or {}).get('successor') == 'db-00', 'the successor of a deprecated chart is found in its own part', dep.get('deprecated'))
        det = resolve(ras['marketplace-detail'], {'name': 'ec2-chart'}, c)
        expect('db-00' in json.dumps(det) and 'net-01' in json.dumps(det), 'an operator lists the blueprints that need it, from every part')
        for n in ('db-00', 'nobody-has-this'):
            c.refuse = {PARTS[apart[n]]}
            d = resolve(ras['marketplace-detail'], {'name': n}, c)
            expect(d['indexUnread'] is True, f'marketplace-detail {n}: its part refused: the catalog is said to be unread')
            if n == 'nobody-has-this':
                expect(d['descriptionKey'] == 'app.marketplace.detail.catalog-unread', 'and the name is not called absent', d['descriptionKey'])
                c.refuse = {PARTS[(apart[n] + 1) % 8]}
                d = resolve(ras['marketplace-detail'], {'name': n}, c)
                expect(d['descriptionKey'] == 'app.marketplace.detail.not-in-catalog', 'CONTROL: another part refused changes nothing: this one was read', d['descriptionKey'])
        c.refuse = set()
    finally:
        srv.shutdown()
        shutil.rmtree(fix, ignore_errors=True)
    print(f'test-catalog-once: {done[0]} checks, {len(fails)} failed')
    if done[0] < 200:
        print('FAIL fewer than 200 checks ran')
        fails.append('few')
    sys.exit(min(len(fails), 100))


def _try(ra, extras, c, **kw):
    """The answer, or the kind of its failure (a filter that breaks off breaks off the same way)."""
    try:
        return resolve(ra, extras, c, **kw)
    except RuntimeError as e:
        return {'error': re.sub(r'\(.*?\)', '(..)', str(e))[:200]}


main()
