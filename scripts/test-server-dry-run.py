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
  3. Groups the charts by their tuple of CRD versions. For each group the installed CRDs become exactly the group's: a CRD
     identical to the one already installed is kept, every other one of the previous group is deleted, the group's new or
     changed ones are created and awaited (Established), and every namespace the group's objects name is created for real.
  4. Runs `kubectl apply --server-side --dry-run=server` on every rendered object, one object at a time so a refusal
     names the object, and prints one line per refusal: `<chart>: <Kind>/<name>: <apiserver message>`.
  A kind no declared CRD provides is a finding like any other refusal ("no matches for kind"): the chart forgot a
  requires-*-crd floor. Nothing is skipped or allow-listed.

OPERATOR-GENERATED CRDs. Some kinds have no CRD chart: a KOG provider chart ships RestDefinitions and oasgen-provider GENERATES
the CRD at runtime. A chart declares `krateo.io/requires-<provider>: ">= X"` for it; the provider is recognised by the installer's
component-pins.yaml (main), which names its chart repo and says `requiresApiGroups: [ogen.krateo.io]`. For such a floor the job
installs oasgen-provider(-crds) at the floor the provider chart declares (`krateo.io/requires-oasgen-provider`), renders the
provider chart at EXACTLY the floor, applies the RestDefinitions (and the ConfigMaps holding their OpenAPI documents) that
generate a kind the group's objects use, waits (bounded) until the generated CRD is Established, and only then dry-runs.

Prints a summary line (charts, groups, objects checked, refused). Exit code 1 when any object is refused. Creates a
throwaway kind cluster (kind, kubectl, helm and docker on PATH) with its own kubeconfig, and deletes it on exit.
Usage: test-server-dry-run.py [--chart NAME]...   (--chart limits the run to those charts; default every chart)
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--chart',))
import concurrent.futures
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import _chart_values
import tempfile
import time
import urllib.request

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NS = 'krateo-system'
OCI = 'oci://ghcr.io/krateo-platformops/charts/'
# One name per run: two runs on one machine (two sessions, or a local run beside CI's docker) used a fixed name and each one's
# create/delete hit the other's cluster. KIND_CLUSTER_NAME still overrides it.
CLUSTER = os.environ.get('KIND_CLUSTER_NAME') or 'portal-server-dry-run-%d' % os.getpid()
# kind's node image by digest, through Google's Docker Hub mirror (shared runners get 429 from Docker Hub);
# the same pin as test-registry-install-rights.sh. KIND_NODE_IMAGE overrides it locally.
KIND_NODE_IMAGE = os.environ.get(
    'KIND_NODE_IMAGE',
    'mirror.gcr.io/kindest/node:v1.37.0@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5')
# `requires-x-crd` (an installer component) and `requires-x-crds` (an installer chart dependency, e.g. core-provider-crds) both name the CRDs of x.
INSTALLER = 'krateo-platformops/installer'
DEFAULT_REPO = 'oci://ghcr.io/krateo-platformops/charts'
OASGEN_NS = 'krateo-system'
GENERATED_WAIT = 300   # seconds a generated CRD may take to be Established
REQUIRES = re.compile(r'^krateo\.io/requires-(.+?)-crds?$')
FLOOR = re.compile(r'^>=\s*(\d+\.\d+\.\d+)$')
WORKERS = 8
# CRD charts may declare a kubeVersion (core-provider needs >= 1.36); the kind node image above is 1.37.
KUBE_VERSION = '1.37.0'


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


_PINS = []


def _get(url):
    req = urllib.request.Request(url, headers={'Accept': 'application/vnd.github+json'})
    if os.environ.get('GITHUB_TOKEN') and 'api.github.com' in url:
        req.add_header('Authorization', 'Bearer ' + os.environ['GITHUB_TOKEN'])
    return urllib.request.urlopen(req, timeout=60).read()


def installer_pins():
    """{component name: entry} of the installer's component pins at its LATEST RELEASED tag, so the job tests what clusters run
    and an unreleased pin cannot move it. Entries are keyed on `name`; fields this script does not use are ignored.
    chart/files/component-pins.min.yaml is read, and component-pins.yaml at the same tag when the min file lacks `repo` or
    `requiresApiGroups` for a component it needs. INSTALLER_PINS_FILE (a local pins file) overrides, and no tag is read."""
    if not _PINS:
        path = os.environ.get('INSTALLER_PINS_FILE')
        last = None
        for attempt in range(3):
            try:
                if path:
                    raw, where = open(path, encoding='utf-8').read(), path
                else:
                    tag = json.loads(_get(f'https://api.github.com/repos/{INSTALLER}/releases/latest'))['tag_name']
                    where = f'installer release {tag}'
                    raw = _get(f'https://raw.githubusercontent.com/{INSTALLER}/{tag}/chart/files/component-pins.min.yaml')
                _PINS.append({c['name']: c for c in (yaml.safe_load(raw) or {}).get('components') or [] if isinstance(c, dict) and 'name' in c})
                print(f'component pins read from {where}', flush=True)
                break
            except Exception as exc:    # noqa: BLE001 - any fetch failure
                last = f'{type(exc).__name__}: {exc}'
                time.sleep(3 * (attempt + 1))
        else:
            raise SystemExit(f'could not read the installer pins: {last}')
    return _PINS[0]


def floors_of(chart_dir):
    """(crd, generated, problems) from the chart's `krateo.io/requires-*` annotations.
    crd: {component: version} of the CRD floors (`requires-x-crd` / `requires-x-crds`).
    generated: {component: version} of floors on a provider whose CRDs oasgen-provider generates (the installer pins it with
    requiresApiGroups ogen.krateo.io)."""
    meta = yaml.safe_load(open(os.path.join(chart_dir, 'Chart.yaml'), encoding='utf-8')) or {}
    crd, gen, bad = {}, {}, []
    for key, raw in (meta.get('annotations') or {}).items():
        m = re.match(r'^krateo\.io/requires-(.+)$', key)
        if not m or m.group(1).endswith('-reason'):
            continue
        name, f = m.group(1), FLOOR.match(str(raw).strip())
        crdm = REQUIRES.match(key)
        if crdm:
            if f:
                crd[crdm.group(1)] = f.group(1)
            else:
                bad.append(f'{key}: {raw!r} is not ">= X.Y.Z"')
        elif f and 'ogen.krateo.io' in (installer_pins().get(name) or {}).get('requiresApiGroups', []):
            gen[name] = f.group(1)
    return crd, gen, bad


def render(chart_dir, work):
    dst = os.path.join(work, 'render-' + os.path.basename(chart_dir))
    shutil.copytree(chart_dir, dst)
    meta = os.path.join(dst, 'Chart.yaml')
    text = open(meta, encoding='utf-8').read()
    open(meta, 'w', encoding='utf-8').write(text.replace('CHART_VERSION', '0.0.0').replace('APP_VERSION', '0.0.0'))
    out = run(['helm', 'template', 'x', dst, '--namespace', NS] + _chart_values.ci_values_args(dst))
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


def pull_provider(component, version, work, cache):
    """(chart dir, None) of an operator-generated provider's chart at `version`, from the repo the installer pins name."""
    key = ('gen', component, version)
    if key not in cache:
        entry = installer_pins().get(component) or {}
        repo = entry.get('repo') or DEFAULT_REPO
        d = os.path.join(work, f'gen-{component}-{version}')
        os.makedirs(d)
        out = run(['helm', 'pull', f"{repo}/{entry.get('chart') or component}", '--version', version, '--untar', '-d', d])
        cache[key] = ((None, out.stderr.strip()[-300:]) if out.returncode else (os.path.join(d, entry.get('chart') or component), None))
    return cache[key]


def oasgen_floor(chart_dir):
    meta = yaml.safe_load(open(os.path.join(chart_dir, 'Chart.yaml'), encoding='utf-8')) or {}
    f = FLOOR.match(str((meta.get('annotations') or {}).get('krateo.io/requires-oasgen-provider', '')).strip())
    return f.group(1) if f else None


def every_definition_on(chart_dir):
    """['--set', 'restDefinitions.<name>.enabled=true', ...] for each definition of the chart's values that has a switch."""
    defs = (yaml.safe_load(open(os.path.join(chart_dir, 'values.yaml'), encoding='utf-8')) or {}).get('restDefinitions') or {}
    return [a for name, d in defs.items() if isinstance(d, dict) and 'enabled' in d for a in ('--set', f'restDefinitions.{name}.enabled=true')]


def generating_defs(component, chart_dir, objects):
    """The RestDefinitions (and the ConfigMaps their OpenAPI documents come from) of the provider chart that generate a kind
    `objects` use, and the (group, kind) pairs they generate. Rendered with the chart's own ci values (a provider may refuse to
    render without its instance's address) and with every definition switched on: a page may use a kind that is off by default."""
    out = run(['helm', 'template', component, chart_dir, '--namespace', OASGEN_NS, '--kube-version', KUBE_VERSION]
              + _chart_values.ci_values_args(chart_dir) + every_definition_on(chart_dir))
    if out.returncode:
        raise SystemExit(f'helm template of provider {component} failed:\n{out.stderr[-600:]}')
    docs = [d for d in yaml.safe_load_all(out.stdout) if isinstance(d, dict)]
    used = {((o.get('apiVersion') or '').split('/')[0], o['kind']) for o in objects}
    versions = {}
    for o in objects:
        g, _, v = (o.get('apiVersion') or '').partition('/')
        versions.setdefault((g, o['kind']), set()).add(v)
    chosen, pairs = [], set()
    for d in docs:
        if d['kind'] == 'RestDefinition' and (d['spec'].get('resourceGroup'), d['spec']['resource']['kind']) in used:
            chosen.append(d)
            pairs.add((d['spec']['resourceGroup'], d['spec']['resource']['kind'], frozenset(versions[(d['spec']['resourceGroup'], d['spec']['resource']['kind'])])))
    wanted = {m.group(1) for d in chosen for m in [re.match(r'configmap://[^/]+/([^/]+)/', d['spec'].get('oasPath', ''))] if m}
    return chosen + [d for d in docs if d['kind'] == 'ConfigMap' and d['metadata']['name'] in wanted], pairs


class Cluster:
    def __init__(self, work):
        self.kubeconfig = os.path.join(work, 'kubeconfig')
        # kubectl caches API discovery on disk; a cache from the previous group would still map a kind whose CRD was removed.
        self.cache = os.path.join(work, 'kubectl-cache')
        self.applied = []     # CRD names currently installed by this run
        self.applied_docs = {}  # their manifests as installed (canonical JSON), to tell an unchanged CRD from a changed one
        self.generated = []   # (RestDefinition name, generated CRD name) applied by this run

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
        """Make the installed CRDs exactly those of `files`, and wait until they are Established and serve a list.

        A CRD whose manifest is identical to the one already installed (same name, same content) is kept as it is: the apiserver
        serves exactly the object it would serve after a delete and a create. Every other installed CRD is deleted (and awaited),
        and every CRD that is new or changed is created fresh, as before; a changed CRD is never updated in place, because an
        update gives no signal of when the apiserver serves its new schema, while a create does (Established, and the apply's
        "delay" message that dry_run() retries)."""
        wanted = {}
        for f in files:
            for d in yaml.safe_load_all(open(f, encoding='utf-8')):
                if d:
                    wanted[d['metadata']['name']] = d
        same = {n for n, d in wanted.items() if n in self.applied_docs and self.applied_docs[n] == json.dumps(d, sort_keys=True)}
        gone = [n for n in self.applied if n not in same]
        if gone:
            self.k('delete', 'crd', *gone, '--wait=true', '--timeout=120s')
        new = [d for n, d in wanted.items() if n not in same]
        if new:
            out = self.k('apply', '--server-side', '--force-conflicts', '-f', '-', input=yaml.safe_dump_all(new))
            if out.returncode:
                raise SystemExit(f'applying the CRDs of {", ".join(files)} failed:\n{out.stderr[-800:]}')
        self.applied = list(wanted)
        self.applied_docs = {n: json.dumps(d, sort_keys=True) for n, d in wanted.items()}
        if new:
            out = self.k('wait', '--for=condition=Established', '--timeout=120s', *[f"crd/{d['metadata']['name']}" for d in new])
            if out.returncode:
                raise SystemExit('CRDs not Established:\n' + out.stderr[-800:])
        # Established is not yet served everywhere: wait until each resource answers a list (every CRD of the group, the kept ones
        # included, in parallel), then drop the discovery cache.
        def answers(d):
            res = f"{d['spec']['names']['plural']}.{d['spec']['group']}"
            for _ in range(60):
                if self.k('get', res, '-A').returncode == 0:
                    return None
                time.sleep(1)
            return res
        with concurrent.futures.ThreadPoolExecutor(WORKERS) as ex:
            silent = [r for r in ex.map(answers, wanted.values()) if r]
        if silent:
            raise SystemExit(f'{silent[0]} is Established but does not answer a list')
        print(f'  CRDs: {len(same)} kept unchanged, {len(gone)} deleted, {len(new)} created', flush=True)
        shutil.rmtree(self.cache, ignore_errors=True)

    def helm(self, *args):
        return run(['helm', '--kubeconfig', self.kubeconfig, *args])

    def install_oasgen(self, version):
        """oasgen-provider-crds and oasgen-provider at `version` (the floor the provider chart declares), in the cluster."""
        for chart in ('oasgen-provider-crds', 'oasgen-provider'):
            out = self.helm('upgrade', '--install', chart, f'{DEFAULT_REPO}/{chart}', '--version', version,
                            '-n', OASGEN_NS, '--create-namespace', '--wait', '--timeout', '8m')
            if out.returncode:
                raise SystemExit(f'installing {chart} {version} failed:\n{out.stderr[-800:]}')

    def drop_generated(self):
        """Remove the RestDefinitions applied for the previous group and the CRDs oasgen generated from them."""
        for rd, crd in self.generated:
            self.k('delete', 'restdefinition', rd, '-n', OASGEN_NS, '--ignore-not-found', '--wait=true', '--timeout=120s')
            self.k('delete', 'crd', crd, '--ignore-not-found', '--wait=true', '--timeout=120s')
        self.generated = []

    def set_generated(self, docs, pairs):
        """Apply the RestDefinitions and ConfigMaps, then wait (bounded) until every generated CRD is Established."""
        self.drop_generated()
        self.ensure_namespaces({OASGEN_NS})
        out = self.k('apply', '--server-side', '--force-conflicts', '-f', '-', input=yaml.safe_dump_all(docs))
        if out.returncode:
            raise SystemExit('applying the RestDefinitions failed:\n' + out.stderr[-800:])
        rds = {(d['spec']['resourceGroup'], d['spec']['resource']['kind']): d['metadata']['name'] for d in docs if d['kind'] == 'RestDefinition'}
        for group, kind, versions in sorted(pairs, key=lambda p: p[:2]):
            deadline, crd = time.time() + GENERATED_WAIT, None
            while time.time() < deadline and crd is None:
                got = self.k('get', 'crd', '-o', 'json')
                if got.returncode == 0:
                    for item in json.loads(got.stdout)['items']:
                        if item['spec']['group'] == group and item['spec']['names']['kind'] == kind:
                            crd = item['metadata']['name']
                if crd is None:
                    time.sleep(3)
            if crd is None:
                st = self.k('get', 'restdefinition', rds[(group, kind)], '-n', OASGEN_NS, '-o', 'jsonpath={.status.conditions}').stdout
                raise SystemExit(f'oasgen-provider did not generate the CRD for {kind}.{group} within {GENERATED_WAIT}s; RestDefinition status: {st[:600]}')
            self.generated.append((rds[(group, kind)], crd))
            out = self.k('wait', '--for=condition=Established', f'--timeout={GENERATED_WAIT}s', f'crd/{crd}')
            if out.returncode:
                raise SystemExit(f'generated CRD {crd} not Established within {GENERATED_WAIT}s:\n{out.stderr[-400:]}')
            # Established is not served yet: wait until the CRD serves the version the objects use and answers a list.
            plural = json.loads(self.k('get', 'crd', crd, '-o', 'json').stdout)['spec']['names']['plural']
            for v in sorted(versions):
                while time.time() < deadline + GENERATED_WAIT:
                    served = json.loads(self.k('get', 'crd', crd, '-o', 'json').stdout)['spec']['versions']
                    if any(x['name'] == v and x.get('served') for x in served) and self.k('get', f'{plural}.{v}.{group}', '-A').returncode == 0:
                        break
                    time.sleep(3)
                else:
                    raise SystemExit(f'generated CRD {crd} does not serve {v} within {GENERATED_WAIT}s')
        shutil.rmtree(self.cache, ignore_errors=True)

    def ensure_namespaces(self, namespaces):
        for ns in sorted(namespaces):
            if self.k('get', 'namespace', ns).returncode:
                out = self.k('create', 'namespace', ns)
                if out.returncode and 'AlreadyExists' not in out.stderr:
                    raise SystemExit(f'creating namespace {ns} failed:\n{out.stderr[-400:]}')

    def dry_run(self, obj):
        """None when the apiserver admits the object, else its message."""
        for attempt in range(30):
            out = self.k('apply', '--server-side', '--force-conflicts', '--dry-run=server', '-f', '-', input=yaml.safe_dump(obj))
            if out.returncode == 0:
                return None
            msg = ' '.join(out.stderr.split())
            # A CRD that was just Established can be unknown to the apiserver's apply for a few seconds ("There can be a delay
            # between when CustomResourceDefinitions are created and when they are available"): that is not a refusal yet.
            if 'There can be a delay between when CustomResourceDefinitions' not in msg:
                break
            time.sleep(2)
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
    t0 = time.time()

    def lap(what):
        # where the minutes go: one line per phase, seconds since the start
        print(f'  [{time.time() - t0:6.0f}s] {what}', flush=True)
    cluster = Cluster(work)
    try:
        rendered, groups, cache = {}, {}, {}
        for c in charts:
            objs, err = render(os.path.join(REPO, 'helm', c), work)
            if objs is None:
                problems.append(f'{c}: helm template failed: {err}')
                continue
            crd, gen, bad = floors_of(os.path.join(REPO, 'helm', c))
            problems += [f'{c}: {b}' for b in bad]
            rendered[c] = objs
            groups.setdefault((tuple(sorted(crd.items())), tuple(sorted(gen.items()))), []).append(c)
        for (crd_key, gen_key), members in groups.items():
            for chart, ver in crd_key:
                path, err = pull(chart, ver, work, cache)
                if path is None:
                    problems.append(f'{", ".join(members)}: cannot get the CRDs of {chart} {ver}: {err}')
            for comp, ver in gen_key:
                path, err = pull_provider(comp, ver, work, cache)
                if path is None:
                    problems.append(f'{", ".join(members)}: cannot get the provider chart {comp} {ver}: {err}')
        lap('rendered and pulled')
        cluster.create()
        lap('kind cluster ready')
        for (crd_key, gen_key), members in sorted(groups.items()):
            files = [cache[(c, v)][0] for c, v in crd_key if cache.get((c, v), (None,))[0]]
            names = [f'{c} {v}' for c, v in crd_key] + [f'{c} {v} (generated by oasgen-provider)' for c, v in gen_key]
            print(f'group {", ".join(names) or "(no CRDs declared)"}: {", ".join(members)}', flush=True)
            cluster.set_crds(files)
            lap('CRDs of the group established')
            cluster.ensure_namespaces(set().union(*[namespaces_of(rendered[c]) for c in members]))
            if gen_key:
                objs = [o for c in members for o in rendered[c]]
                provs = [(comp, pull_provider(comp, ver, work, cache)[0]) for comp, ver in gen_key]
                floor = max((oasgen_floor(d) for _, d in provs if oasgen_floor(d)), key=lambda v: tuple(map(int, v.split('.'))), default=None)
                if floor is None:
                    raise SystemExit('a provider chart declares no krateo.io/requires-oasgen-provider floor: ' + ', '.join(c for c, _ in provs))
                docs, pairs = [], set()
                for comp, d in provs:
                    got, p = generating_defs(comp, d, objs)
                    docs += got
                    pairs |= p
                if docs:
                    cluster.install_oasgen(floor)
                    cluster.set_generated(docs, pairs)
                else:
                    # A page can need a provider only for what its widgets read and write; then it renders no object of those kinds.
                    print(f'  {", ".join(members)}: renders no object of a kind {", ".join(c for c, _ in provs)} generates: nothing to generate', flush=True)
                    cluster.drop_generated()
            else:
                cluster.drop_generated()
            lap('generated CRDs ready' if gen_key else 'no generated CRDs')
            jobs = [(c, o) for c in members for o in rendered[c]]
            with concurrent.futures.ThreadPoolExecutor(WORKERS) as ex:
                for (c, o), msg in zip(jobs, ex.map(lambda j: cluster.dry_run(j[1]), jobs)):
                    checked += 1
                    if msg:
                        refused.append(f'{c}: {label(o)}: {msg}')
            lap(f'{len(jobs)} objects dry-run')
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
