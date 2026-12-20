"""Run helm/portal/files/admins-read/compute.sh (the Job that computes the admins read role) against a fake cluster.

The script talks to the cluster only through `kubectl` (and sleeps between tries), so a stand-in `kubectl` on PATH that serves
a fixture is enough to run the REAL script, not a copy of its logic. The stand-in serves:
  get --raw /api/v1, /apis, /apis/<group>/<version>      the discovery documents of the fixture
  get customresourcedefinitions -o json                   the fixture's CRDs
  get clusterrole <role> -o json                          the role as the last `replace` left it
  replace -f -                                            stores the role (a Conflict first, if asked)
  delete job <name> / annotate clusterrole <role> k=v      recorded (the Job closes itself by deleting its Job)
Everything it is asked is appended to a log, so a test can read what the script did and in what order.

`events` lets a scenario change the cluster while the script runs: {after_n_writes: callable(state)} fires after the Nth
successful replace (a CRD arriving while the script computes). `lag` hides a group from discovery for the first N reads of /apis
(a CRD that is established but not yet served).
"""
import json
import os
import shutil
import stat
import subprocess
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, 'helm', 'portal', 'files', 'admins-read', 'compute.sh')

KUBECTL = r'''#!/usr/bin/env python3
import json, os, sys
D = os.environ['FAKE_DIR']
args = sys.argv[1:]
def load(n):
    return json.load(open(os.path.join(D, n)))
def save(n, v):
    json.dump(v, open(os.path.join(D, n), 'w'))
def log(*a):
    open(os.path.join(D, 'log'), 'a').write(' '.join(a) + '\n')
def count(k):
    c = load('counters') if os.path.exists(os.path.join(D, 'counters')) else {}
    c[k] = c.get(k, 0) + 1
    save('counters', c)
    return c[k]
st = load('state')
if args[:2] == ['get', '--raw']:
    path = args[2]
    log('get-raw', path)
    if path == '/api/v1':
        print(json.dumps(st['api_v1']))
    elif path == '/apis':
        n = count('apis')
        groups = [g for g in st['apis']['groups'] if not (n <= st.get('lag', 0) and g['name'] in st.get('lag_groups', []))]
        print(json.dumps({'kind': 'APIGroupList', 'groups': groups}))
    elif path.startswith('/apis/') and path[len('/apis/'):] in st['group_versions']:
        print(json.dumps(st['group_versions'][path[len('/apis/'):]]))
    else:
        sys.stderr.write('Error from server (ServiceUnavailable): ' + path + '\n'); sys.exit(1)
elif args[:2] == ['get', 'customresourcedefinitions']:
    log('get-crds')
    print(json.dumps({'items': st['crds']}))
elif args[:2] == ['get', 'configmap']:
    key = [a for a in args if a.startswith('-o')]
    out = args[args.index('-o') + 1] if '-o' in args else (key[0][2:] if key else '')
    cm = st['cm']
    if 'resourceVersion' in out:
        sys.stdout.write(cm['metadata']['resourceVersion'])
    else:
        sys.stdout.write(cm['data'][out.split('.data.')[1].rstrip('}')])
    n = count('cmreads')
    for ev in st.get('cm_events', []):
        if ev['after_reads'] == n:
            cm['data'] = ev['data']; cm['metadata']['resourceVersion'] = str(int(cm['metadata']['resourceVersion']) + 1); st['cm'] = cm; save('state', st)
elif args[:2] == ['get', 'clusterrole']:
    print(json.dumps(st['role']))
    if st.get('interfere', 0) > 0:      # another writer changes the role right after this read
        st['interfere'] -= 1
        st['role']['metadata']['resourceVersion'] = str(int(st['role']['metadata'].get('resourceVersion', '1')) + 1)
        save('state', st)
elif args[0] == 'replace':
    role = json.load(sys.stdin)
    if st.get('conflicts', 0) > 0:
        st['conflicts'] -= 1; save('state', st); log('replace-conflict')
        sys.stderr.write('Error from server (Conflict): the object has been modified\n'); sys.exit(1)
    # the apiserver refuses a write that carries a resourceVersion other than the stored one; with none it writes unconditionally
    if role['metadata'].get('resourceVersion') and role['metadata'].get('resourceVersion') != st['role']['metadata'].get('resourceVersion'):
        log('replace-stale'); sys.stderr.write('Error from server (Conflict): stale\n'); sys.exit(1)
    same = {k: v for k, v in role.items() if k != 'metadata'} == {k: v for k, v in st['role'].items() if k != 'metadata'} \
        and (role['metadata'].get('annotations') or {}) == (st['role']['metadata'].get('annotations') or {})
    if same:
        log('replace-noop')
    else:
        role['metadata']['resourceVersion'] = str(int(st['role']['metadata'].get('resourceVersion', '1')) + 1)
        st['role'] = role; st['writes'] = st.get('writes', 0) + 1
        log('replace', json.dumps(role.get('rules')))
        for ev in st.get('events', []):
            if ev['after_writes'] == st['writes']:
                st['crds'] = ev['crds']; st['apis'] = ev['apis']; st['group_versions'] = ev['group_versions']
    save('state', st)
elif args[0] == 'annotate':
    log('annotate', args[1], args[2], args[3])
    if args[1] == 'clusterrole':
        st['role'].setdefault('metadata', {}).setdefault('annotations', {})[args[3].split('=', 1)[0]] = args[3].split('=', 1)[1]
        save('state', st)
elif args[0] == 'delete':
    log('delete', args[1], args[2])
else:
    sys.stderr.write('fake kubectl: unexpected ' + ' '.join(args) + '\n'); sys.exit(2)
'''


def crd(group, plural, established=True, kind=None, served=True):
    return {'metadata': {'name': f'{plural}.{group}', 'uid': f'uid-{plural}', 'generation': 1},
            'spec': {'group': group, 'names': {'plural': plural, 'kind': kind or plural}, 'versions': [{'name': 'v1', 'served': served}]},
            'status': {'conditions': [{'type': 'Established', 'status': 'True' if established else 'False'}]}}


RW = ['create', 'delete', 'get', 'list', 'patch', 'update', 'watch']


def res(*names, extra=()):
    out = []
    for n in names:
        out += [{'name': n, 'verbs': RW}, {'name': n + '/status', 'verbs': ['get', 'patch', 'update']}]
    return out + list(extra)


def cluster(core, groups, crds=()):
    """core: [resource dict]; groups: {group: {version: [resource dict] or None (the version's API is down)}}."""
    gv = {}
    for g, vs in groups.items():
        for v, r in vs.items():
            if r is not None:
                gv[f'{g}/{v}'] = {'kind': 'APIResourceList', 'groupVersion': f'{g}/{v}', 'resources': r}
    return {
        'api_v1': {'kind': 'APIResourceList', 'groupVersion': 'v1', 'resources': core},
        'apis': {'kind': 'APIGroupList', 'groups': [
            {'name': g, 'preferredVersion': {'groupVersion': f'{g}/{next(iter(vs))}', 'version': next(iter(vs))},
             'versions': [{'groupVersion': f'{g}/{v}', 'version': v} for v in vs]} for g, vs in groups.items()]},
        'group_versions': gv, 'crds': list(crds)}


def run(state, deny_groups, deny_core, script=None, role='x-admins-read', initial_rules=None, annotations=None, info=None, timeout=60):
    """-> (exit code, stdout+stderr, the role's rules at the end, the log lines)."""
    d = tempfile.mkdtemp()
    try:
        bindir = os.path.join(d, 'bin')
        os.mkdir(bindir)
        for name, body in (('kubectl', KUBECTL), ('sleep', '#!/bin/sh\nexit 0\n')):
            p = os.path.join(bindir, name)
            open(p, 'w').write(body)
            os.chmod(p, os.stat(p).st_mode | stat.S_IEXEC)
        fake = os.path.join(d, 'fake')
        os.mkdir(fake)
        r = {'metadata': {'name': role, 'resourceVersion': '1'}}
        if initial_rules is not None:
            r['rules'] = initial_rules
        if annotations:
            r['metadata']['annotations'] = dict(annotations)
        json.dump(dict(state, role=r, cm={'metadata': {'resourceVersion': '1'}, 'data': {'DENY_GROUPS': json.dumps(deny_groups), 'DENY_CORE': json.dumps(deny_core)}}), open(os.path.join(fake, 'state'), 'w'))
        env = {'PATH': bindir + os.pathsep + os.environ['PATH'], 'FAKE_DIR': fake, 'ROLE': role, 'NAMESPACE': 'ns', 'DENY_CM': 'deny', 'JOB': 'x-admins-read-compute-0',
               'WAIT_TRIES': '3'}
        src = script or SCRIPT
        p = subprocess.run(['/bin/sh', src], env=env, capture_output=True, text=True, timeout=timeout)
        final = json.load(open(os.path.join(fake, 'state')))
        log = open(os.path.join(fake, 'log')).read().splitlines() if os.path.exists(os.path.join(fake, 'log')) else []
        if info is not None:
            info['role'] = final['role']
        return p.returncode, p.stdout + p.stderr, final['role'].get('rules'), log
    finally:
        shutil.rmtree(d, ignore_errors=True)


def granted(rules):
    """{(group, resource)} a rule list grants (verbs are checked by the caller)."""
    return {(g, r) for rule in rules or [] for g in rule['apiGroups'] for r in rule['resources']}
