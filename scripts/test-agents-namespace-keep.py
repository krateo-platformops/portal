#!/usr/bin/env python3
"""portal-agents keeps its namespace when its release is removed, and can be installed again over the one that stayed.

WHY. The installer installs portal-agents only while the platform's agents are on. An installation that turns them off removes the
release; without `helm.sh/resource-policy: keep` Helm deletes the namespace, and with it every Secret and object people put there by hand.

WHAT THIS CHECKS, on the chart rendered the way the release renders it (CHART_VERSION stamped):
  1. the Namespace carries `helm.sh/resource-policy: keep`;
  2. it is the only thing that carries it that should: the rest of the chart is rebuilt from templates and is not kept;
  3. REINSTALL OVER THE NAMESPACE THAT STAYED. Helm adopts an existing object only when its ownership stamp (label
     app.kubernetes.io/managed-by=Helm, annotations meta.helm.sh/release-name and meta.helm.sh/release-namespace) names this release;
     Helm writes that stamp itself, so the template must write NONE of it (a hand-written stamp naming another release is refused as
     foreign), and a `helm.sh/resource-policy` other than `keep` (e.g. `delete`) must not appear either. Two renders under different
     release names give the same Namespace manifest: nothing in it depends on the release.
Controls: a Namespace without the annotation, one with a stamp of its own, and one whose manifest depends on the release name must each fail.
No cluster: the ownership rule is Helm's (pkg/action, existing-resource check), reasoned here and held by what the template may not write.
Usage: test-agents-namespace-keep.py. Exit code = failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
POLICY = 'helm.sh/resource-policy'
STAMPS = ('meta.helm.sh/release-name', 'meta.helm.sh/release-namespace')


def render(release):
    work = tempfile.mkdtemp()
    try:
        dst = os.path.join(work, 'portal-agents')
        shutil.copytree(os.path.join(REPO, 'helm', 'portal-agents'), dst)
        cy = os.path.join(dst, 'Chart.yaml')
        text = open(cy).read()
        open(cy, 'w').write(re.sub(r'CHART_VERSION|SOURCE_REF|APP_VERSION', '0.0.0', text))
        proc = subprocess.run(['helm', 'template', release, dst, '--namespace', 'krateo-system'], capture_output=True, text=True)
        if proc.returncode:
            raise RuntimeError(proc.stderr.strip()[-300:])
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]
    finally:
        shutil.rmtree(work, ignore_errors=True)


def findings(docs, other_docs):
    f = []
    nss = [d for d in docs if d.get('kind') == 'Namespace']
    if len(nss) != 1:
        return [f'{len(nss)} Namespace objects, want 1']
    ns = nss[0]
    meta = ns.get('metadata') or {}
    ann, lab = meta.get('annotations') or {}, meta.get('labels') or {}
    if ann.get(POLICY) != 'keep':
        f.append(f'the Namespace carries {POLICY}={ann.get(POLICY)!r}, want "keep"')
    kept = sorted(f"{d['kind']}/{d['metadata']['name']}" for d in docs if ((d.get('metadata') or {}).get('annotations') or {}).get(POLICY) == 'keep' and d.get('kind') != 'Namespace')
    if kept:
        f.append(f'other objects are kept too ({kept[:3]}): only the data is kept')
    foreign = [k for k in STAMPS if k in ann] + (['app.kubernetes.io/managed-by'] if 'app.kubernetes.io/managed-by' in lab else [])
    if foreign:
        f.append(f'the template writes the ownership stamp itself ({foreign}): Helm writes it, and a wrong one is refused on reinstall')
    other = next((d for d in other_docs if d.get('kind') == 'Namespace'), None)
    if other != ns:
        f.append('the Namespace manifest depends on the release name: a reinstall under another name would differ from the one that stayed')
    return f


def main():
    a, b = render('agents-a'), render('agents-b')
    f = findings(a, b)
    # CONTROLS
    ns_i = next(i for i, d in enumerate(a) if d.get('kind') == 'Namespace')
    def mutant(edit):
        m = copy.deepcopy(a)
        edit(m[ns_i])
        return m
    def drop(d): d['metadata']['annotations'].pop(POLICY)
    def stamp(d): d['metadata']['annotations']['meta.helm.sh/release-name'] = 'someone-else'
    def delete(d): d['metadata']['annotations'][POLICY] = 'delete'
    def by_release(d): d['metadata']['labels']['release'] = 'agents-a'
    for label, edit in (('the annotation dropped', drop), ('a stamp of its own', stamp), ('the policy delete', delete), ('a label from the release name', by_release)):
        m = mutant(edit)
        if not findings(m, b):
            f.append(f'control "{label}": the check passed on it, it is not looking')
    for x in f:
        print(f'FAIL  {x}')
    print(f'{"PASS" if not f else "FAIL"}: portal-agents keeps its namespace, writes no ownership stamp, renders the same under any release name, with 4 controls ({len(f)} failure(s))')
    return 1 if f else 0


if __name__ == '__main__':
    sys.exit(main())
