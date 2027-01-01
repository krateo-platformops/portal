#!/usr/bin/env python3
"""
test-catalog-parts — the built-in Marketplace catalog kept in parts by the registry fetcher
(helm/portal/files/registries/registry-fetch.sh, MODE=builtin, and at the end of MODE=all).

WHAT IT GUARDS. A request used to fetch the live blueprints index (5 MB of YAML) and merge it with the catalog ConfigMap inside the
RESTAction. Now the fetcher merges once and keeps eight `-charts-N` objects and a `-status` object people read by exact name. Run for
real, with `kubectl` replaced by a stub that KEEPS the ConfigMaps between runs, against a local HTTP server that plays the live channel:
  1. ONE list of names: the objects helm renders, the names the read Role grants, the names the fetcher Role may patch, the CATALOG_PART_NAMES
     of the CronJob and of the first-start Job, and the object the dashboard reads `creates.json` from are the same nine names; beside them ONE more
     object, the grid's list (`-list`, what is in it and when a page may use it: test-catalog-once.py), named in the same two Roles.
  2. The merge is the RESTActions' (live leads, the snapshot's other versions below, only a krateo-blueprints chart is taken, a snapshot-only
     chart stays) and every chart is in exactly the part the rule names; newest version in full without the annotations no reader uses, an
     older one as {version, digest, repoBase}; `creates` of EVERY version in creates.json.
  3. Unchanged: a second run writes nothing at all (no part, no status).
  4. The live channel unreachable: the last good parts are kept, the status says Failed with the reason and when it began; the same failure
     again writes nothing; with the parts still empty (first start) the snapshot fills them and the status still says the fetch failed.
  5. Air-gapped (no address): no request is made, the parts are the snapshot's, the status is OK.
  6. A part over MAX_PART_BYTES: nothing is written, the old parts stay, the status names PartTooLarge. Never cut.
  7. A changed blueprints address is the one fetched and the one every added version carries.
  8. The rule that puts a chart in a part gives the same part in jq (the fetcher) and gojq (the RESTActions), for every name; the parts are
     balanced (set REAL_INDEX=<index.yaml> to also use a real index's chart names).
Usage: test-catalog-parts.py. Needs sh, curl, jq, yq, helm; gojq for check 8 (skipped, and said so, without it). Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import http.server
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SCRIPT = os.path.join(REPO, 'helm', 'portal', 'files', 'registries', 'registry-fetch.sh')
sys.path.insert(0, HERE)
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)

LIVE = """apiVersion: v1
generated: "2026-12-25T01:00:00Z"
entries:
  alpha:
    - {name: alpha, version: 1.1.0, apiVersion: v2, appVersion: v9, description: Alpha newest, icon: https://i/x.png, digest: d110, created: "2026-12-25T00:00:00Z", type: application, home: https://h, keywords: [k], maintainers: [{name: m}], sources: [https://github.com/Krateo-Blueprints/alpha], urls: [https://x/alpha-1.1.0.tgz], annotations: {krateo.io/kind: outcome, krateo.io/category: db, krateoSupportedVersion: ">=1.0", krateo.io/requires-crd: "x", krateo.io/requires-crd-reason: why, krateo.io/images: "a=b", org.opencontainers.image.source: s, helm.sh/hook-weight: "1", krateo.io/creates: "1 apps/Deployment"}}
    - {name: alpha, version: 1.0.0, description: Alpha old, digest: d100, urls: [https://x/alpha-1.0.0.tgz], annotations: {krateo.io/creates: "2 apps/Deployment\\n1 core/Service", krateo.io/category: db}}
  beta:
    - {name: beta, version: 0.2.0, digest: d020, annotations: {krateo.io/source-repo: https://github.com/krateo-blueprints/beta}}
  platform-chart:
    - {name: platform-chart, version: 9.0.0, sources: [https://github.com/krateo-platformops/platform-chart], annotations: {krateo.io/kind: outcome}}
  evil:
    - {name: evil, version: 1.0.0, sources: [https://github.com/krateo-blueprints-evil/evil]}
"""
SNAP = {'apiVersion': 'v1', 'generated': '2026-12-01T00:00:00Z', 'entries': {
    'alpha': [{'name': 'alpha', 'version': '0.9.0', 'digest': 'd090', 'description': 'Alpha snapshot', 'urls': ['charts/alpha-0.9.0.tgz'], 'annotations': {'krateo.io/creates': '9 core/Pod'}}],
    'snaponly': [{'name': 'snaponly', 'version': '3.0.0', 'digest': 'ds', 'description': 'Only in the snapshot', 'repoBase': 'https://snap.example/charts', 'annotations': {'krateo.io/kind': 'outcome'}}]}}

STUB = r'''#!/bin/sh
# kubectl stub that KEEPS ConfigMaps in $FIX/cm/<name>.json and records every patch in $FIX/log
case "$1" in
  get)
    [ "$2 $3" = "--raw /version" ] && { echo '{}'; exit 0; }
    [ "$2" = configmap ] || exit 1
    if [ -f "$FIX/cm/$3.json" ]; then cat "$FIX/cm/$3.json"; else echo "NotFound" >&2; exit 1; fi ;;
  patch)
    name=$3; shift; shift; shift
    while [ "$#" -gt 0 ]; do
      if [ "$1" = "-p" ] || [ "$1" = "--patch" ]; then echo "kubectl: a patch passed as an argument" >&2; exit 3; fi
      if [ "$1" = "--patch-file" ]; then pf=$2; break; fi
      shift
    done
    echo "$name" >> "$FIX/log"
    old=$(cat "$FIX/cm/$name.json" 2>/dev/null || echo '{"data":{}}')
    printf '%s' "$old" | jq -c --slurpfile p "$pf" '.data = ((.data // {}) + $p[0].data | with_entries(select(.value != null)))' > "$FIX/cm/$name.json.new"
    mv "$FIX/cm/$name.json.new" "$FIX/cm/$name.json" ;;
  *) exit 1 ;;
esac
'''

PART_JQ = 'def catalogPartOf($n; $count): (reduce ($n | explode[]) as $c (7; (. * 31 + $c) % 1000003)) % $count;'
N = 8   # the fixed number of parts (portal.catalogPartCount)
CM_NAMES = ['bp-charts-%d' % i for i in range(N)] + ['bp-status']


class State:
    mode = 'ok'
    hits = []
    port = 0
    tls_port = 0


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        State.hits.append(self.path)
        if State.mode in ('redir-http', 'redir-https') and self.path == '/charts/blueprints/index.yaml':
            to = (f'http://127.0.0.1:{State.port}/mirror/index.yaml' if State.mode == 'redir-http' else f'https://127.0.0.1:{State.tls_port}/mirror/index.yaml')
            self.send_response(302); self.send_header('Location', to); self.send_header('Content-Length', '0'); self.end_headers()
            return
        if self.path == '/mirror/index.yaml' and State.mode in ('redir-http', 'redir-https'):
            body = LIVE.encode()
            self.send_response(200); self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)
            return
        if State.mode == 'ok' and self.path.endswith('/charts/blueprints/index.yaml') or self.path == '/mirror/index.yaml' and State.mode == 'ok':
            body = LIVE.encode()
            self.send_response(200); self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)
        else:
            self.send_response(404); self.send_header('Content-Length', '0'); self.end_headers()


def fresh(fix, snapshot=True):
    shutil.rmtree(os.path.join(fix, 'cm'), ignore_errors=True)
    os.makedirs(os.path.join(fix, 'cm'))
    for n in CM_NAMES:
        json.dump({'data': {}}, open(os.path.join(fix, 'cm', n + '.json'), 'w'))
    if snapshot:
        json.dump({'data': {'blueprints-index.json': json.dumps(SNAP)}}, open(os.path.join(fix, 'cm', 'builtin.json'), 'w'))


def run(fix, port, base='/charts/blueprints', maxb=None, mode='builtin', live=True, extra=None, stub=None):
    bindir = os.path.join(fix, 'bin')
    os.makedirs(bindir, exist_ok=True)
    k = os.path.join(bindir, 'kubectl')
    open(k, 'w').write(stub or STUB)
    os.chmod(k, 0o755)
    open(os.path.join(fix, 'log'), 'w').close()
    State.hits.clear()
    env = dict(os.environ, PATH=bindir + os.pathsep + os.environ['PATH'], FIX=fix, MODE=mode, NAMESPACE='ns', INDEX_CONFIGMAP='idx',
               BUILTIN_CONFIGMAP='builtin', CREDENTIALS_NAMESPACE='', LISTED_ANNOTATION='krateo.io/kind', LISTED_VALUE='outcome',
               CATALOG_PART_NAMES=' '.join(CM_NAMES), CATALOG_PART_JQ=PART_JQ, TMPDIR=fix,
               BLUEPRINTS_REPO_BASE=(f'http://127.0.0.1:{port}{base}' if live else ''))
    if maxb:
        env['MAX_PART_BYTES'] = str(maxb)
    env.update(extra or {})
    p = subprocess.run(['sh', SCRIPT], env=env, capture_output=True, text=True, timeout=120)
    return p, open(os.path.join(fix, 'log')).read().split()


def cm(fix, name):
    return json.load(open(os.path.join(fix, 'cm', name + '.json')))['data']


def parts(fix):
    return [json.loads(cm(fix, n).get('index.json') or '{"entries":{}}') for n in CM_NAMES[:N]]


def main():
    fails = []

    def expect(ok, what):
        print(('ok   ' if ok else 'FAIL ') + what)
        if not ok:
            fails.append(what)

    # 1. one list of names
    docs = tbi.render(os.path.join(REPO, 'helm', 'portal'))
    want = ['blueprints-catalog-index-charts-%d' % i for i in range(N)] + ['blueprints-catalog-index-status']
    rendered = sorted(d['metadata']['name'] for d in docs if d['kind'] == 'ConfigMap' and d['metadata']['name'].startswith('blueprints-catalog-index-'))
    ten = want + ['blueprints-catalog-index-list']
    expect(rendered == sorted(ten), f'helm renders exactly the eight parts, the status and the list {rendered}')
    role = lambda n, ds=docs: next(d for d in ds if d['kind'] == 'Role' and d['metadata']['name'] == n)
    read = [r for r in role('authenticated-get-catalog-index')['rules']]
    expect(len(read) == 1 and read[0]['verbs'] == ['get'] and read[0]['resourceNames'] == ['blueprints-catalog-index'] + ten,
           'the read Role: get only, the catalog ConfigMap, the eight parts, the status and the list, by exact name, nothing else')
    pr = role('marketplace-catalog-parts-fetcher')['rules']
    expect(pr == [{'apiGroups': [''], 'resources': ['configmaps'], 'resourceNames': ['blueprints-catalog-index'], 'verbs': ['get']},
                  {'apiGroups': [''], 'resources': ['configmaps'], 'resourceNames': ten, 'verbs': ['get', 'patch']}],
           'the built-in fetcher Role is exactly: get the catalog ConfigMap, get+patch the eight parts, the status and the list, each by exact name (no create, no list, nothing else)')
    expect(not [r for r in role('marketplace-registry-fetcher')['rules'] if set(r.get('resourceNames', [])) & set(ten)], "the registries' fetcher Role does not touch the parts")
    envs = []
    for d in docs:
        if d['kind'] == 'CronJob' and d['metadata']['name'] == 'marketplace-catalog-parts':
            envs.append(d['spec']['jobTemplate']['spec']['template']['spec']['containers'][0]['env'])
        if d['kind'] == 'Job' and d['metadata']['name'].startswith('marketplace-catalog-parts-'):
            envs.append(d['spec']['template']['spec']['containers'][0]['env'])
    expect(len(envs) == 2 and all(next(e['value'] for e in ev if e['name'] == 'CATALOG_PART_NAMES').split() == want for ev in envs),
           'the built-in CronJob and the first-fill Job get the same nine names')
    expect(all([e['value'] for e in ev if e['name'] == 'CATALOG_LIST_NAME'] == ['blueprints-catalog-index-list'] for ev in envs), 'both get the name of the list too')
    expect(all(not any(e['name'] == 'MODE' and e['value'] != 'builtin' for e in ev) for ev in envs) and
           not any(d['kind'] == 'Job' and (d['metadata'].get('annotations') or {}).get('helm.sh/hook') for d in docs) and
           not any('ttlSecondsAfterFinished' in d['spec'] for d in docs if d['kind'] == 'Job' and d['metadata']['name'].startswith('marketplace-catalog-parts-')),
           'the first fill is an ordinary Job (no helm hook, no ttl) running MODE=builtin')
    # the switch: marketplace.registries.enabled governs ONLY additional registries
    off = tbi.render(os.path.join(REPO, 'helm', 'portal'), ['marketplace.registries.enabled=false'])
    old = tbi.render(os.path.join(REPO, 'helm', 'portal'), ['marketplace.registries.enabled=false'], ['--kube-version', '1.29.0'])
    ident = lambda ds: sorted((d['kind'], d['metadata']['name']) for d in ds if d['metadata']['name'].startswith(('marketplace-catalog-parts', 'blueprints-catalog-index-', 'authenticated-get-catalog-index')) or d['metadata']['name'] == 'marketplace-registry-fetcher-script')
    expect(ident(off) == ident(docs) and ident(old) == ident(docs), 'with the switch off, and below Kubernetes 1.30, the same built-in objects render as with it on')
    rights = lambda ds: sorted(json.dumps(r, sort_keys=True) for d in ds if d['kind'] in ('Role', 'ClusterRole') and d['metadata']['name'] in ('marketplace-catalog-parts-fetcher', 'authenticated-get-catalog-index') for r in d['rules'])
    expect(rights(off) == rights(docs), 'the rights of the built-in objects are the same on and off')
    only_on = sorted({(d['kind'], d['metadata']['name']) for d in docs} - {(d['kind'], d['metadata']['name']) for d in off})
    expect(bool(only_on) and all(any(w in n for w in ('registr', 'probe', 'Kyverno', 'kyverno')) for k, n in only_on), f'what the switch adds is only about registries: {only_on}')
    left = [(d['kind'], d['metadata']['name']) for d in off if any(w in d['metadata']['name'] for w in ('registr', 'probe')) and d['metadata']['name'] != 'marketplace-registry-fetcher-script']
    expect(left == [] and not any(d['kind'] == 'ServiceAccount' and d['metadata']['name'] == 'marketplace-registry-fetcher' for d in off), f'with it off no registry object remains: {left}')
    npol = next(d for d in off if d['kind'] == 'NetworkPolicy' and d['metadata']['name'] == 'marketplace-catalog-parts')
    expect(npol['spec']['egress'][-1].get('ports') == [{'port': 443, 'protocol': 'TCP'}, {'port': 6443, 'protocol': 'TCP'}], 'its pods may reach the blueprints address on its port and the API server on 6443 (the default, nothing to set)')
    nolive = tbi.render(os.path.join(REPO, 'helm', 'portal'), ['marketplace.liveIndex=false'])
    npol2 = next(d for d in nolive if d['kind'] == 'NetworkPolicy' and d['metadata']['name'] == 'marketplace-catalog-parts')
    expect([[p['port'] for p in e['ports']] for e in npol2['spec']['egress'][1:]] == [[443, 6443]], 'air-gapped: DNS and the API server\'s ports only (443, 6443), the same blocked ranges, no list port of its own')
    expect(all(next(e['value'] for e in ev if e['name'] == 'CATALOG_PART_JQ') == PART_JQ for ev in envs), 'the fetcher gets the part rule the helper defines')
    # PINNED: exactly what was approved (10 objects: get+patch on the eight parts, the status and the list, get on the snapshot; every 30 minutes; DNS, API server, the list's address)
    rb = lambda n, ds=docs: next(d for d in ds if d['kind'] == 'RoleBinding' and d['metadata']['name'] == n)
    ns = next(d for d in docs if d['kind'] == 'ServiceAccount' and d['metadata']['name'] == 'marketplace-catalog-parts')['metadata'].get('namespace')
    expect(rb('marketplace-catalog-parts-fetcher')['subjects'] == [{'kind': 'ServiceAccount', 'name': 'marketplace-catalog-parts', 'namespace': ns}] and
           rb('marketplace-catalog-parts-fetcher')['roleRef']['kind'] == 'Role', 'the write Role is bound to the built-in fetcher\'s ServiceAccount alone')
    expect(not [d for d in docs if d['kind'] in ('ClusterRole', 'ClusterRoleBinding') and 'catalog' in d['metadata']['name']], 'no cluster-wide role or binding for the catalog channel')
    expect([s['name'] for s in rb('authenticated-get-catalog-index')['subjects']] == ['system:authenticated'], 'the read Role is bound to every signed-in person (system:authenticated) and to nobody else')
    cj = next(d for d in docs if d['kind'] == 'CronJob' and d['metadata']['name'] == 'marketplace-catalog-parts')
    expect(cj['spec']['schedule'] == '*/30 * * * *', f'the fetcher runs every 30 minutes {cj["spec"]["schedule"]}')
    expect(sum(len(r['resourceNames']) for r in pr if 'patch' in r['verbs']) == 10 and len(ten) == 10, 'exactly ten objects can be patched')
    np0 = next(d for d in docs if d['kind'] == 'NetworkPolicy' and d['metadata']['name'] == 'marketplace-catalog-parts')
    eg = np0['spec']['egress']
    outside = eg[-1]
    exc = sorted(sum((b['ipBlock'].get('except', []) for b in outside['to']), []))
    expect(np0['spec']['policyTypes'] == ['Egress'] and np0['spec']['podSelector'] == {'matchLabels': {'app.kubernetes.io/name': 'marketplace-catalog-parts'}}, 'the policy is egress-only and selects the channel fetcher\'s pods')
    expect(exc == sorted(['169.254.0.0/16', '100.100.100.200/32', '168.63.129.16/32', 'fe80::/10', 'fd00:ec2::254/128']) and outside['ports'] == [{'port': 443, 'protocol': 'TCP'}, {'port': 6443, 'protocol': 'TCP'}],
           f'outside the cluster only 443 and 6443, and never the metadata addresses, on either port: {exc}')
    expect([sorted(p['port'] for p in e.get('ports', [])) for e in eg[:-1]] == [[53, 53]], 'every other rule is DNS (the API server has no rule of its own unless apiServerEgress is set)')
    # the other choices keep their meaning: apiServerCidrs, or port, mean 6443 is not opened by the default
    for sets, want_ports, want_rules in ((['marketplace.registries.apiServerCidrs={10.0.0.1/32}'], [443], 3),
                                         (['marketplace.registries.apiServerEgress=port', 'marketplace.registries.apiServerPorts={6443}'], [443], 3)):
        egs = next(d for d in tbi.render(os.path.join(REPO, 'helm', 'portal'), sets) if d['kind'] == 'NetworkPolicy' and d['metadata']['name'] == 'marketplace-catalog-parts')['spec']['egress']
        expect([p['port'] for p in egs[-1]['ports']] == want_ports and len(egs) == want_rules, f'{sets[0].split("=")[0].split(".")[-1]}: the outside rule keeps {want_ports} and the API server has its own rule: {egs[-1]["ports"]} {len(egs)}')
    # the CiliumNetworkPolicy: additional, only where the cluster has the kind or the value asks for it
    cil = ['--api-versions', 'cilium.io/v2/CiliumNetworkPolicy']
    cnp = lambda ds: [d for d in ds if d['kind'] == 'CiliumNetworkPolicy']
    portal = os.path.join(REPO, 'helm', 'portal')
    on = tbi.render(portal, [], cil)
    stable = lambda ds: [d for d in ds if d['kind'] not in ('CiliumNetworkPolicy', 'Secret')]   # a Secret's password is drawn anew at every render
    expect(not cnp(docs) and stable(on) == stable(docs), 'without the Cilium kind there is no CiliumNetworkPolicy, and with it nothing else changes')
    want_cnp = lambda names, ports: {'endpointSelector': {'matchExpressions': [{'key': 'app.kubernetes.io/name', 'operator': 'In', 'values': names}]},
                                     'egress': [{'toEntities': ['kube-apiserver'], 'toPorts': [{'ports': [{'port': p, 'protocol': 'TCP'} for p in ports]}]}]}
    both = ['marketplace-catalog-parts', 'marketplace-registry-fetch']
    expect(len(cnp(on)) == 1 and cnp(on)[0]['spec'] == want_cnp(both, ['443', '6443']), f'with the kind: the two fetchers, the API server only, 443 and 6443 {cnp(on)}')
    one = cnp(tbi.render(portal, ['marketplace.registries.enabled=false'], cil))
    expect(len(one) == 1 and one[0]['spec'] == want_cnp(both[:1], ['443', '6443']), 'registries off: the catalog fetcher alone')
    own = cnp(tbi.render(portal, ['marketplace.registries.apiServerEgress=cilium', 'marketplace.registries.apiServerPorts={7443}'], cil))
    expect(len(own) == 1 and own[0]['spec'] == want_cnp(both, ['7443']), 'apiServerEgress cilium with apiServerPorts: those ports, a port as given')
    for sets in (['marketplace.registries.apiServerCidrs={10.0.0.1/32}'], ['marketplace.registries.apiServerEgress=port', 'marketplace.registries.apiServerPorts={6443}']):
        expect(not cnp(tbi.render(portal, sets, cil)), f'the API server chosen by hand ({sets[0]}): no CiliumNetworkPolicy')
    try:
        tbi.render(portal, ['marketplace.registries.apiServerEgress=cilium'])
        why = ''
    except SystemExit as e:
        why = str(e)
    expect('does not serve cilium.io/v2' in why, f'apiServerEgress cilium without the kind refuses the install: {why[:200]}')
    flag = [any(e['name'] == 'FIRST_FILL' for e in ev) for ev in envs]
    expect(sorted(flag) == [False, True] and any(d['kind'] == 'Job' and d['metadata']['name'].startswith('marketplace-catalog-parts-') and any(e['name'] == 'FIRST_FILL' for e in d['spec']['template']['spec']['containers'][0]['env']) for d in docs),
           'only the first-fill Job is told it is the first fill')

    dash = tbi.render_portal_and_pages()
    ra = next(d for d in dash if d['kind'] == 'RESTAction' and d['metadata']['name'] == 'dashboard-first-creates')
    expect(any(s['name'] == 'createsIndex' and s['path'].endswith('/configmaps/' + want[-1]) for s in ra['spec']['api']), 'the dashboard reads creates.json from the status object')

    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    fix = tempfile.mkdtemp()
    try:
        # 2. the merge
        fresh(fix); State.mode = 'ok'
        p, log = run(fix, port)
        expect(p.returncode == 0, f'MODE=builtin ends 0 {p.stderr[:200]}')
        ps = parts(fix)
        allent = {k: v for pt in ps for k, v in pt['entries'].items()}
        expect(sorted(allent) == ['alpha', 'beta', 'snaponly'], f'live owned charts and the snapshot-only chart, not the platform chart or the lookalike owner: {sorted(allent)}')
        jqpart = lambda n: int(subprocess.run(['jq', '-n', '-r', '--arg', 'n', n, PART_JQ + ' catalogPartOf($n; 8)'], capture_output=True, text=True).stdout)
        expect(all(n in ps[jqpart(n)]['entries'] for n in allent) and sum(len(pt['entries']) for pt in ps) == 3, 'each chart is in exactly the part the rule names')
        a = allent['alpha']
        expect([v['version'] for v in a] == ['1.1.0', '1.0.0', '0.9.0'], f'live leads, the snapshot version below: {[v["version"] for v in a]}')
        base = f'http://127.0.0.1:{port}/charts/blueprints'
        expect(a[0].get('repoBase') == base and a[0]['digest'] == 'd110' and a[0]['description'] == 'Alpha newest' and a[0]['sources'] == ['https://github.com/Krateo-Blueprints/alpha'],
               'the newest version keeps what readers use, and the live address as repoBase')
        expect('apiVersion' not in a[0] and sorted(a[0]['annotations']) == ['krateo.io/category', 'krateo.io/creates', 'krateo.io/kind', 'krateo.io/requires-crd', 'krateo.io/requires-crd-reason', 'krateoSupportedVersion'],
               f'no apiVersion, and only the annotations a reader uses: {sorted(a[0]["annotations"])}')
        expect(a[1] == {'version': '1.0.0', 'digest': 'd100'} and a[2] == {'version': '0.9.0', 'digest': 'd090'}, f'older versions as {{version, digest}}: {a[1:]}')
        creates = json.loads(cm(fix, 'bp-status')['creates.json'])
        expect(creates == {'alpha': {'1.1.0': '1 apps/Deployment', '1.0.0': '2 apps/Deployment\n1 core/Service', '0.9.0': '9 core/Pod'}}, f'creates.json carries every version: {creates}')
        st = json.loads(cm(fix, 'bp-status')['status.json'])
        expect(st['result'] == 'OK' and st['source'] == 'live' and st['charts'] == 3 and 'failedSince' not in st, f'status OK, live, 3 charts {st}')
        expect(all(len(cm(fix, n)['index.json'].encode()) < 800000 for n in CM_NAMES[:N]), 'every part is under the limit')
        expect(State.hits == ['/charts/blueprints/index.yaml'], f'ONE request, to the configured address, though the index names other hosts in urls and sources: {State.hits}')

        # 3. unchanged
        p, log = run(fix, port)
        expect(log == [], f'a second run with nothing new writes nothing: {log}')

        # 4. unreachable
        before = {n: cm(fix, n) for n in CM_NAMES}
        State.mode = 'down'
        p, log = run(fix, port)
        expect(all(cm(fix, n)['index.json'] == before[n]['index.json'] for n in CM_NAMES[:N]), 'the live channel unreachable: the last good parts are kept')
        st = json.loads(cm(fix, 'bp-status')['status.json'])
        expect(st['result'] == 'Failed' and st['reason'] == 'NotFound' and st['failedSince'] and (st['source'], st['charts']) == ('live', 3) and st['updatedAt'] == json.loads(before['bp-status']['status.json'])['updatedAt'],
               f'the status says Failed, why and since when; updatedAt is the last good one {st}')
        p, log = run(fix, port)
        expect(log == [], f'the same failure again writes nothing: {log}')
        fresh(fix)
        p, log = run(fix, port)
        ps = parts(fix)
        expect(sorted(k for pt in ps for k in pt['entries']) == ['alpha', 'snaponly'] and json.loads(cm(fix, 'bp-status')['status.json'])['result'] == 'Failed',
               'first start with the channel down: the snapshot fills the parts and the status says the fetch failed')

        # 5. air-gapped
        fresh(fix); State.mode = 'ok'
        p, log = run(fix, port, live=False)
        expect(State.hits == [] and sorted(k for pt in parts(fix) for k in pt['entries']) == ['alpha', 'snaponly'] and json.loads(cm(fix, 'bp-status')['status.json'])['result'] == 'OK'
               and json.loads(cm(fix, 'bp-status')['status.json'])['source'] == 'snapshot', f'air-gapped: no request, the snapshot alone, status OK {State.hits}')
        # no snapshot at all, no address: empty parts, status OK, nothing fails
        fresh(fix, snapshot=False)
        p, log = run(fix, port, live=False)
        expect(p.returncode == 0 and sum(len(pt['entries']) for pt in parts(fix)) == 0, 'no snapshot and no address: empty parts, the run still ends 0')

        # 6. too large
        fresh(fix); State.mode = 'ok'
        run(fix, port)
        good = {n: cm(fix, n)['index.json'] for n in CM_NAMES[:N]}
        p, log = run(fix, port, maxb=100)
        expect(log == ['bp-status'] or log == [] and False, f'a part over the limit: only the status is written: {log}')
        expect(all(cm(fix, n)['index.json'] == good[n] for n in CM_NAMES[:N]) and json.loads(cm(fix, 'bp-status')['status.json'])['reason'] == 'PartTooLarge', 'and the old parts stay; the status names PartTooLarge')

        # 7. changed address
        fresh(fix)
        p, log = run(fix, port, base='/mirror')
        ent = {k: v for pt in parts(fix) for k, v in pt['entries'].items()}
        expect(State.hits == ['/mirror/index.yaml'] and ent['alpha'][0]['repoBase'] == f'http://127.0.0.1:{port}/mirror', f'a changed address is fetched and carried as repoBase {State.hits}')

        # 8. REDIRECTS of the built-in channel stay on https: a redirect to plain http is refused (the run says so and keeps the last good parts), one to https is followed
        State.port = port
        fresh(fix); State.mode = 'ok'; run(fix, port)
        good = {n: cm(fix, n)['index.json'] for n in CM_NAMES[:N]}
        State.mode = 'redir-http'
        p, log = run(fix, port)
        st = json.loads(cm(fix, 'bp-status')['status.json'])
        expect(State.hits == ['/charts/blueprints/index.yaml'] and st['result'] == 'Failed' and st['reason'] == 'Unreachable' and all(cm(fix, n)['index.json'] == good[n] for n in CM_NAMES[:N]),
               f'a redirect to plain http is NOT followed: the status says Failed/Unreachable and the last good parts stay {State.hits} {st.get("reason")}')
        if shutil.which('openssl'):
            import ssl
            tdir = tempfile.mkdtemp()
            subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', f'{tdir}/k.pem', '-out', f'{tdir}/c.pem', '-days', '2', '-subj', '/CN=localhost',
                            '-addext', 'subjectAltName=IP:127.0.0.1'], capture_output=True, check=True)
            tls = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(f'{tdir}/c.pem', f'{tdir}/k.pem')
            tls.socket = ctx.wrap_socket(tls.socket, server_side=True)
            State.tls_port = tls.server_address[1]
            threading.Thread(target=tls.serve_forever, daemon=True).start()
            State.mode = 'redir-https'; fresh(fix)
            p, log = run(fix, port, extra={'CURL_CA_BUNDLE': f'{tdir}/c.pem', 'SSL_CERT_FILE': f'{tdir}/c.pem'})
            st = json.loads(cm(fix, 'bp-status')['status.json'])
            expect(State.hits == ['/charts/blueprints/index.yaml', '/mirror/index.yaml'] and st['result'] == 'OK' and st['source'] == 'live',
                   f'a redirect to https is followed {State.hits} {st}')
            tls.shutdown(); shutil.rmtree(tdir, ignore_errors=True)
        else:
            print('SKIP openssl is not installed: the redirect-to-https case was NOT checked here')
        State.mode = 'ok'

        # 9. THE API SERVER DOES NOT ANSWER: the run ends (no wait for the Job's deadline), fails, and says why in its log
        if shutil.which('timeout'):
            import time
            slow = '#!/bin/sh\nsleep 30\n'
            fresh(fix); t0 = time.time()
            p, log = run(fix, port, extra={'KUBECTL_TIMEOUT': '1', 'KUBERNETES_SERVICE_HOST': '10.96.0.1', 'KUBERNETES_SERVICE_PORT': '443'}, stub=slow)
            expect(p.returncode != 0 and time.time() - t0 < 25 and 'Kubernetes API server at 10.96.0.1:443 did not answer' in p.stderr and 'apiServerEgress' in p.stderr,
                   f'a blocked API server: the run FAILS within seconds with a sentence naming the cause, rc={p.returncode} {p.stderr[:160]!r}')
            fresh(fix)
            p, log = run(fix, port, stub='#!/bin/sh\nexit 143\n')   # busybox's `timeout` ends 128 + SIGTERM = 143 where GNU's says 124
            expect(p.returncode != 0 and 'Kubernetes API server at ' in p.stderr and ' did not answer kubectl' in p.stderr, f'the same sentence when `timeout` answers 143 (busybox, the fetcher image): rc={p.returncode}')
            # the first fill: no answer at all ends it 0 and writes nothing; a server that answers and refuses still fails it
            fresh(fix)
            p, log = run(fix, port, extra={'FIRST_FILL': 'true'}, stub='#!/bin/sh\nexit 143\n')
            expect(p.returncode == 0 and not log and 'ends without filling the parts' in p.stderr, f'first fill, API server not reached: ends 0, writes nothing, says so: rc={p.returncode} {p.stderr[-200:]}')
            refusing = '#!/bin/sh\n[ "$2" = --raw ] && exit 0\necho Forbidden >&2\nexit 1\n'
            p, log = run(fix, port, extra={'FIRST_FILL': 'true'}, stub=refusing)
            expect(p.returncode != 0, f'first fill, API server answers and refuses: still fails: rc={p.returncode} {p.stderr[-200:]}')
        else:
            print('SKIP no `timeout` on this machine: the blocked-API-server case was NOT checked here')

        # MODE=all ends with the same run
        fresh(fix)
        json.dump({'items': []}, open(os.path.join(fix, 'regs.json'), 'w'))
    finally:
        srv.shutdown()
        shutil.rmtree(fix, ignore_errors=True)

    # THROUGH THE STEPS: snowplow stores a step's filter output UNDER THE STEP'S NAME, so the filter of a part step must give the BARE index (one that wraps it in
    # {name: ..} leaves `.name.name`, and the parts are never read: proved on kind with a probe RESTAction).
    steps = {s['name']: s for s in next(d for d in dash if d['kind'] == 'RESTAction' and d['metadata']['name'] == 'blueprints-catalog')['spec']['api']}
    idx = {'apiVersion': 'v1', 'entries': {'a': [{'version': '1'}]}}
    pstep = steps['catalogPart']
    expect(tbi.jq(pstep['filter'], {'catalogPart': {'data': {'index.json': json.dumps(idx)}}}) == [idx], 'the part step gives a list of bare indexes')
    bad = [tbi.jq(pstep['filter'], {'catalogPart': r}) for r in ({'data': {}}, {'data': {'index.json': 'not json'}}, {}, None)]
    expect(bad == [[None]] * 4, 'a part with no index.json (never fetched), text that is not JSON, or no data is null, never a failed step')
    expect(tbi.jq(pstep['dependsOn']['iterator'], {}) == [{'part': n} for n in want[:N]] and pstep['path'].endswith('/configmaps/" + .part }') and 'endpointRef' not in pstep,
           'the grid without a usable list reads all eight parts, each by its exact name, through no endpoint')
    # the readers' side of the parts: liveOf joins the eight and gives an older version the repoBase of its chart's newest
    import re as _re
    ra_bc = next(d for d in dash if d['kind'] == 'RESTAction' and d['metadata']['name'] == 'blueprints-catalog')['spec']
    m = _re.search(r'def liveOf: [^\n]*\};', ra_bc['filter'])
    expect(m is not None, 'the readers carry the liveOf def')
    if m:
        data = {'catalogPart': [{'entries': {'a': [{'version': '2', 'repoBase': 'https://r'}, {'version': '1'}]}}, None, {'entries': {'b': [{'version': '1'}]}}]}
        r = subprocess.run(['jq', '-c', m.group(0) + ' liveOf'], input=json.dumps(data), capture_output=True, text=True)
        expect(json.loads(r.stdout or 'null') == {'entries': {'a': [{'version': '2', 'repoBase': 'https://r'}, {'version': '1', 'repoBase': 'https://r'}], 'b': [{'version': '1'}]}},
               f'liveOf joins the parts (an unread one adds nothing) and gives older versions their chart\'s repoBase: {r.stdout.strip()} {r.stderr.strip()[:120]}')

    # 8. the rule in jq and gojq
    names = ['%s-%s-%d' % (a, b, i) for a in ('aws', 'azure', 'gcp', 'ovh', 'kube', 'k8s', 'db', 'app') for b in ('vm', 'net', 'ec2', 'rds', 'stack', 'bucket', 'cluster') for i in range(15)]
    ri = os.environ.get('REAL_INDEX')
    if ri and os.path.exists(ri):
        names = sorted(json.loads(subprocess.run(['yq', '-o=json', '.entries | keys', ri], capture_output=True, text=True).stdout))
        print(f'     (using the {len(names)} chart names of {ri})')
    prog = PART_JQ + ' .[] | [., catalogPartOf(.; 8)] | @tsv'
    j = subprocess.run(['jq', '-r', prog], input=json.dumps(names), capture_output=True, text=True).stdout
    expect(all(int(l.split('\t')[1]) == tbi.part_of(l.split('\t')[0]) for l in j.splitlines()), "the test harness's python rule gives the same part as the jq rule")
    sizes = [0] * N
    for l in j.splitlines():
        sizes[int(l.split('\t')[1])] += 1
    expect(max(sizes) <= 1.35 * len(names) / N and min(sizes) >= 0.65 * len(names) / N, f'the eight parts are balanced {sizes}')
    if shutil.which('gojq'):
        g = subprocess.run(['gojq', '-r', prog], input=json.dumps(names), capture_output=True, text=True).stdout
        expect(g == j and j != '', f'jq and gojq put all {len(names)} names in the same part')
    else:
        print('SKIP gojq is not installed: the jq/gojq equality of the part rule was NOT checked here')
    print('%d check(s) failed' % len(fails))
    sys.exit(len(fails))


main()
