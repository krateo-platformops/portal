#!/usr/bin/env python3
"""
test-server-dry-run — every object every chart renders is ADMITTED by a real apiserver, against the CRDs the chart
declares it needs.

WHAT HAPPENED. portal 1.8.307 shipped a compositions-page Button with `spec.widgetData.actions: null`. The apiserver drops a
null field before it validates, the Button CRD requires `actions`, so the object was refused ("failed to create resource ...
spec.widgetData.actions: Required value"), the chart could never install, and the upgrade stopped halfway on a cluster. CI
was green: lint-pinned-crds.py checks that widget KEYS are declared at the chart's floor, not required fields, types, enums
or nulls. A JSON-schema emulation of the apiserver would keep missing what only the apiserver does (null pruning,
defaulting, structural-schema rules, CEL validation rules), so this check IS the apiserver.

WHAT THIS DOES.
  1. Discovers every chart (helm/*/Chart.yaml) and renders it with `helm template` and its default values, the
     CHART_VERSION / APP_VERSION placeholders replaced by a valid semver, as the other jobs do.
  2. Reads the CRD floors each chart declares in its Chart.yaml annotations, `krateo.io/requires-<component>-crd: ">= X.Y.Z"`
     (component `frontend-crd` -> OCI chart `frontend-crds`, and so on), and pulls each CRD chart at EXACTLY the floor.
  3. Groups the charts by their tuple of CRD versions. For each group the CRDs of the previous group are deleted, the
     group's are applied and awaited (Established), and every namespace the group's objects name is created for real.
  4. Runs `kubectl apply --server-side --dry-run=server` on every rendered object, one object at a time so a refusal
     names the object, and prints one line per refusal: `<chart>: <Kind>/<name>: <apiserver message>`.
  A kind no declared CRD provides is a finding like any other refusal ("no matches for kind"): the chart forgot a
  requires-*-crd floor. Nothing is skipped or allow-listed.

Prints a summary line (charts, groups, objects checked, refused). Exit code 1 when any object is refused. Creates a
throwaway kind cluster (kind, kubectl, helm and docker on PATH) with its own kubeconfig, and deletes it on exit.
Usage: test-server-dry-run.py [--chart NAME]...   (--chart limits the run to those charts; default every chart)
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--chart',))
import concurrent.futures
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NS = 'krateo-system'
OCI = 'oci://ghcr.io/krateo-platformops/charts/'
CLUSTER = os.environ.get('KIND_CLUSTER_NAME', 'portal-server-dry-run')
# kind's node image by digest, through Google's Docker Hub mirror (shared runners get 429 from Docker Hub);
# the same pin as test-registry-install-rights.sh. KIND_NODE_IMAGE overrides it locally.
KIND_NODE_IMAGE = os.environ.get(
    'KIND_NODE_IMAGE',
    'mirror.gcr.io/kindest/node:v1.37.0@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5')
# `requires-x-crd` (an installer component) and `requires-x-crds` (an installer chart dependency, e.g. core-provider-crds) both name the CRDs of x.
REQUIRES = re.compile(r'^krateo\.io/requires-(.+?)-crds?$')
FLOOR = re.compile(r'^>=\s*(\d+\.\d+\.\d+)$')
WORKERS = 8
# CRD charts may declare a kubeVersion (core-provider needs >= 1.36); the kind node image above is 1.37.
KUBE_VERSION = '1.37.0'


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def crd_floors(chart_dir):
    """{component: version} the chart's Chart.yaml declares, e.g. `krateo.io/requires-snowplow-crd` -> {'snowplow': '1.12.92'}."""
    meta = yaml.safe_load(open(os.path.join(chart_dir, 'Chart.yaml'), encoding='utf-8')) or {}
    out, bad = {}, []
    for key, raw in (meta.get('annotations') or {}).items():
        m = REQUIRES.match(key)
        if not m:
            continue
        f = FLOOR.match(str(raw).strip())
        if f:
            out[m.group(1)] = f.group(1)
        else:
            bad.append(f'{key}: {raw!r} is not ">= X.Y.Z"')
    return out, bad


def render(chart_dir, work):
    dst = os.path.join(work, 'render-' + os.path.basename(chart_dir))
    shutil.copytree(chart_dir, dst)
    meta = os.path.join(dst, 'Chart.yaml')
    text = open(meta, encoding='utf-8').read()
    open(meta, 'w', encoding='utf-8').write(text.replace('CHART_VERSION', '0.0.0').replace('APP_VERSION', '0.0.0'))
    out = run(['helm', 'template', 'x', dst, '--namespace', NS])
    if out.returncode:
        return None, out.stderr.strip()[-600:]
    return [d for d in yaml.safe_load_all(out.stdout) if isinstance(d, dict) and d.get('kind')], None


def pull(component, version, work, cache):
    """(path of a file holding the CRDs, None) of component `x` at `version`, or (None, error). The CRDs of component `x-crd` are
    in the OCI chart `x-crds` when it exists; otherwise in the CRDs the chart `x` itself ships (crds/ or templates), at that version."""
    key = (component, version)
    if key in cache:
        return cache[key]
    d = os.path.join(work, f'{component}-{version}')
    os.makedirs(d)
    err, chart = '', None
    for cand in (component + '-crds', component):
        out = run(['helm', 'pull', OCI + cand, '--version', version, '--untar', '-d', os.path.join(d, cand)])
        if out.returncode == 0:
            chart = cand
            break
        err += f'{cand}: {out.stderr.strip()[-200:]}; '
    if chart is None:
        cache[key] = (None, err)
        return cache[key]
    # The CRDs a chart ships may be rendered templates (some carry values), so render it rather than read the files.
    r = run(['helm', 'template', chart, os.path.join(d, chart, chart), '--include-crds', '--kube-version', KUBE_VERSION])
    if r.returncode:
        cache[key] = (None, r.stderr.strip()[-400:])
        return cache[key]
    crds = [x for x in yaml.safe_load_all(r.stdout) if isinstance(x, dict) and x.get('kind') == 'CustomResourceDefinition']
    if not crds:
        cache[key] = (None, f'chart {chart} {version} ships no CustomResourceDefinition')
        return cache[key]
    path = os.path.join(d, 'crds.yaml')
    yaml.safe_dump_all(crds, open(path, 'w', encoding='utf-8'))
    cache[key] = (path, None)
    return cache[key]


class Cluster:
    def __init__(self, work):
        self.kubeconfig = os.path.join(work, 'kubeconfig')
        # kubectl caches API discovery on disk; a cache from the previous group would still map a kind whose CRD was removed.
        self.cache = os.path.join(work, 'kubectl-cache')
        self.applied = []     # CRD names currently installed by this run

    def create(self):
        out = run(['kind', 'create', 'cluster', '--name', CLUSTER, '--image', KIND_NODE_IMAGE,
                   '--kubeconfig', self.kubeconfig, '--wait', '120s'])
        if out.returncode:
            raise SystemExit('kind create cluster failed:\n' + out.stderr[-800:])

    def delete(self):
        run(['kind', 'delete', 'cluster', '--name', CLUSTER])

    def k(self, *args, **kw):
        return run(['kubectl', '--kubeconfig', self.kubeconfig, '--cache-dir', self.cache, *args], **kw)

    def set_crds(self, files):
        """Replace the installed CRDs by those of `files`, and wait until they are Established."""
        if self.applied:
            self.k('delete', 'crd', *self.applied, '--wait=true', '--timeout=120s')
            self.applied = []
        names = []
        for f in files:
            names += [d['metadata']['name'] for d in yaml.safe_load_all(open(f, encoding='utf-8')) if d]
            out = self.k('apply', '--server-side', '--force-conflicts', '-f', f)
            if out.returncode:
                raise SystemExit(f'applying the CRDs of {f} failed:\n{out.stderr[-800:]}')
        self.applied = names
        if names:
            out = self.k('wait', '--for=condition=Established', '--timeout=120s', *[f'crd/{n}' for n in names])
            if out.returncode:
                raise SystemExit('CRDs not Established:\n' + out.stderr[-800:])
        # Established is not yet served everywhere: wait until each resource answers a list, then drop the discovery cache.
        for f in files:
            for d in yaml.safe_load_all(open(f, encoding='utf-8')):
                res = f"{d['spec']['names']['plural']}.{d['spec']['group']}"
                for _ in range(60):
                    if self.k('get', res, '-A').returncode == 0:
                        break
                    time.sleep(1)
                else:
                    raise SystemExit(f'{res} is Established but does not answer a list')
        shutil.rmtree(self.cache, ignore_errors=True)

    def ensure_namespaces(self, namespaces):
        for ns in sorted(namespaces):
            if self.k('get', 'namespace', ns).returncode:
                out = self.k('create', 'namespace', ns)
                if out.returncode and 'AlreadyExists' not in out.stderr:
                    raise SystemExit(f'creating namespace {ns} failed:\n{out.stderr[-400:]}')

    def dry_run(self, obj):
        """None when the apiserver admits the object, else its message."""
        out = self.k('apply', '--server-side', '--force-conflicts', '--dry-run=server', '-f', '-',
                     input=yaml.safe_dump(obj))
        if out.returncode == 0:
            return None
        msg = ' '.join(out.stderr.split())
        return re.sub(r'^Error from server \(\w+\): ', '', msg) or 'refused'


def namespaces_of(objs):
    ns = {NS}
    for o in objs:
        n = (o.get('metadata') or {}).get('namespace')
        if n:
            ns.add(n)
        if o.get('kind') == 'Namespace':
            ns.add(o['metadata']['name'])
    return ns


def label(o):
    return f"{o['kind']}/{(o.get('metadata') or {}).get('name', '?')}"


def main():
    only = [sys.argv[i + 1] for i, a in enumerate(sys.argv) if a == '--chart']
    charts = sorted(os.path.basename(os.path.dirname(p)) for p in glob.glob(os.path.join(REPO, 'helm', '*', 'Chart.yaml')))
    if only:
        missing = [c for c in only if c not in charts]
        if missing:
            raise SystemExit(f'no such chart: {", ".join(missing)}')
        charts = only
    work = tempfile.mkdtemp()
    refused, problems, checked = [], [], 0
    cluster = Cluster(work)
    try:
        rendered, groups, cache = {}, {}, {}
        for c in charts:
            objs, err = render(os.path.join(REPO, 'helm', c), work)
            if objs is None:
                problems.append(f'{c}: helm template failed: {err}')
                continue
            floors, bad = crd_floors(os.path.join(REPO, 'helm', c))
            problems += [f'{c}: {b}' for b in bad]
            rendered[c] = objs
            groups.setdefault(tuple(sorted(floors.items())), []).append(c)
        for key in groups:
            for chart, ver in key:
                path, err = pull(chart, ver, work, cache)
                if path is None:
                    problems.append(f'{", ".join(groups[key])}: cannot get the CRDs of {chart} {ver}: {err}')
        cluster.create()
        for key, members in sorted(groups.items()):
            files = [cache[(c, v)][0] for c, v in key if cache.get((c, v), (None,))[0]]
            print(f'group {", ".join(f"{c} {v}" for c, v in key) or "(no CRDs declared)"}: {", ".join(members)}', flush=True)
            cluster.set_crds(files)
            cluster.ensure_namespaces(set().union(*[namespaces_of(rendered[c]) for c in members]))
            jobs = [(c, o) for c in members for o in rendered[c]]
            with concurrent.futures.ThreadPoolExecutor(WORKERS) as ex:
                for (c, o), msg in zip(jobs, ex.map(lambda j: cluster.dry_run(j[1]), jobs)):
                    checked += 1
                    if msg:
                        refused.append(f'{c}: {label(o)}: {msg}')
    finally:
        cluster.delete()
        shutil.rmtree(work, ignore_errors=True)
    for line in problems + refused:
        print(line)
    print(f'server dry-run: {len(rendered)} charts, {len(groups)} CRD groups, {checked} objects checked, '
          f'{len(refused)} refused, {len(problems)} chart problems')
    return 1 if refused or problems else 0


if __name__ == '__main__':
    sys.exit(main())
