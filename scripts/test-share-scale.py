#!/usr/bin/env python3
"""
test-share-scale: the share RESTActions grow about LINEARLY with the number of shares and of compositions.

WHY. The Access page's "Share a composition" form stopped showing on a platform with about 6,900 shares: snowplow answered "context deadline exceeded". The
RESTAction's final filter searched ALL the RoleBindings for every Role (twice: the state and bindingElsewhere) and, for every composition, ALL the kinds
(options, levels, kindOptions, kindLevels, and the two iterators): square growth, 82 s of jq at 7,000 shares. Each list is now searched ONCE, into one object
(keys are the JSON text of an array, so two names cannot collide), and read by lookup.

WHAT IT RUNS. Every jq program of the share RESTActions (the final filter, and the iterators of the access stages) rendered from the charts, in SNOWPLOW'S OWN
jq (its gojq fork, built from a snowplow checkout as test-detail-merge-one-entry does; not the ordinary jq: an ordinary jq grows differently), on made-up
data at N and at 4N shares (and at C and 4C compositions with 4 times the kinds). Linear growth is a factor of 4, square growth 16: the test is RED above
GROWTH_LIMIT. The time of a program is the processor time the jq process spends on running it (one thread; not the clock on the wall, which on a machine busy with
other tests also counts the waiting), the best of 3 runs, and a program is only judged when its small size takes at least MIN_SECONDS, so a noisy millisecond
cannot fail it. A CONTROL runs the same measure on a program that searches the list inside a loop and must be red.

  test-share-scale.py              the growth check
  test-share-scale.py --old DIR    also the EQUALITY of this tree's programs with another tree's (a `git archive` of the base commit) on the same inputs,
                                   made-up pairs with a Role without a binding, a binding without a Role, the same name in another namespace, a roleRef
                                   elsewhere, duplicates, a kind twice, a kind at another version, a composition of no known kind (the answers are compared value by value)

Usage: test-share-scale.py [--old CHART_ROOT]   (CHART_ROOT holds helm/settings-page and helm/compositions-page). Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--old',))
import atexit
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
OVERLAY_AS = 'zz_portal_jqrun_main.go'
DRIVER = os.path.join(HERE, 'snowplow-jqrun', 'main.go')
GROWTH_LIMIT = 6.0           # linear is 4 (measured 2 to 3 after the fix), square is 16 (measured 8 to 15 before it)
MIN_SECONDS = 0.02
SHARES = (800, 3200)
COMPS = ((600, 40), (2400, 160))   # (compositions, kinds), both four times larger


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


os.environ.setdefault('LINT_JQ_TIME_REPO', REPO)
jqtime = _load('lint_jq_time_for_share_scale', 'lint-jq-time.py')
sp = _load('snowplow_path_for_share_scale', 'snowplow-path.py')

# The RESTActions that carry the share lists: (chart, name). A chart that renders none of them fails loudly, so a renamed one cannot slip out of the test.
RESTACTIONS = (('settings-page', 'access-share'), ('settings-page', 'access-shared'), ('compositions-page', 'composition-share'), ('compositions-page', 'composition-share-who'))
OPTIONAL = {('settings-page', 'access-shared')}     # exists once the list has a RESTAction of its own


class Runner:
    """snowplow's own jq: compile and RUN a program on an input (the driver is overlaid into a snowplow checkout, as test-detail-merge-one-entry does)."""

    def __init__(self):
        if not shutil.which('go'):
            raise SystemExit('test-share-scale: `go` is not on PATH (it builds snowplow\'s jq driver)')
        root, self.source = sp.source()
        module = os.path.realpath(os.path.join(root, sp.MODULE))
        work = tempfile.mkdtemp(prefix='snowplow-jqrun-')
        atexit.register(shutil.rmtree, work, True)
        overlay = os.path.join(work, 'overlay.json')
        with open(overlay, 'w', encoding='utf-8') as fh:
            json.dump({'Replace': {os.path.join(module, OVERLAY_AS): DRIVER}}, fh)
        binary = os.path.join(work, 'jqrun')
        out = sp._run(['go', 'build', '-overlay', overlay, '-o', binary, './' + OVERLAY_AS], cwd=module, timeout=900)
        if out.returncode:
            raise SystemExit(f'building the jq driver against {self.source} failed:\n{out.stderr.strip()[-1500:]}')
        self._proc = subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=dict(os.environ, GOMAXPROCS='1'))
        atexit.register(self._proc.kill)

    def run(self, program, value, **asked):
        self._proc.stdin.write(json.dumps({'program': program, 'input': value, **asked}) + '\n')
        self._proc.stdin.flush()
        line = self._proc.stdout.readline()
        if not line:
            raise RuntimeError('the jq driver exited')
        return json.loads(line)


# What the tree under test ADDS to the answers (the old tree has none of it): the plural of the composition a share names (so that "Finish" can read it again) and, in the
# drawer's answer, the `readFirst` the form runs. Everything else must stay equal.
ADDED = ('ownerPlural', 'readFirst')


# The one expression the tree under test CHANGES: the reference the drawer's ops put on a Role and a RoleBinding. It used to be built from the composition's value
# (apiVersion and UID the list carried); it is now built from the read made as the button is pressed (readFirst). Mapped back before the comparison.
OLD_REF = '[{"apiVersion":$p[0],"kind":$p[1],"name":$p[4],"uid":$p[5]}]'
NEW_REF = '([ (.read.fresh.status.items // [])[] | select(.name == $p[4] and .ns == $p[3] and .kind == $p[1]) ] | first // {}) as $f | [{"apiVersion":$f.apiVersion,"kind":$p[1],"name":$p[4],"uid":$f.uid}]'


# The drawer's ops take that read from the composition itself (`live`), the Access page's from the RESTAction's answer: the same list, by two ways.
LIVE_ITEMS = '([.read.live] | flatten | map(select(type == "object" and .metadata.uid != null) | {name: .metadata.name, ns: .metadata.namespace, uid: .metadata.uid, apiVersion: .apiVersion, kind: .kind}))'
FRESH_ITEMS = '(.read.fresh.status.items // [])'


def comparable(x):
    return json.dumps(without_added(x), sort_keys=True).replace(json.dumps(LIVE_ITEMS)[1:-1], json.dumps(FRESH_ITEMS)[1:-1]).replace(json.dumps(NEW_REF)[1:-1], json.dumps(OLD_REF)[1:-1])


def without_added(x):
    if isinstance(x, dict):
        return {k: without_added(v) for k, v in x.items() if k not in ADDED}
    if isinstance(x, list):
        return [without_added(v) for v in x]
    return x


def programs_of(root):
    """{(chart, restaction, where): program} for the share RESTActions of the chart tree at `root`."""
    out, seen = {}, set()
    for chart in sorted({c for c, _ in RESTACTIONS}):
        for doc in jqtime.render(os.path.join(root, 'helm', chart), []):
            name = (doc.get('metadata') or {}).get('name')
            if doc.get('kind') == 'RESTAction' and (chart, name) in RESTACTIONS:
                seen.add((chart, name))
                for where, prog in jqtime.programs(doc):
                    if where == 'filter' or 'iterator' in where:
                        out[(chart, name, where)] = prog
    missing = [k for k in RESTACTIONS if k not in seen and k not in OPTIONAL]
    if missing:
        raise SystemExit(f'test-share-scale: the charts render no RESTAction {missing}: the test must be told about a rename')
    return out


# ---------------------------------------------------------------- inputs
def data(shares, comps, kinds, edge=False):
    """What the stages leave for the final filter and the iterators, in the shape the stage filters give."""
    names = [f'team-{i}' for i in range(max(1, min(60, shares // 20 + 1)))]
    cns = [f'cns-{i}' for i in range(max(1, min(12, comps // 10 + 1)))]
    kd = [{'kind': f'Kind{i}', 'plural': f'kind{i}s', 'version': 'v1'} for i in range(kinds)]
    if edge and kinds:
        kd += [{'kind': 'Kind0', 'plural': 'dupkind0s', 'version': 'v1'}, {'kind': 'Other', 'plural': 'others', 'version': 'v2'}]
    allc = []
    for i in range(comps):
        k = kd[i % kinds]
        allc.append({'uid': f'u{i}', 'name': f'c{i}', 'ns': cns[i % len(cns)], 'kind': k['kind'], 'av': f'composition.krateo.io/{k["version"]}'})
    if edge and comps:
        allc.append({'uid': 'ux', 'name': 'orphan', 'ns': cns[0], 'kind': 'NoSuchKind', 'av': 'composition.krateo.io/v1'})
        allc.append({'uid': 'uy', 'name': 'oldver', 'ns': cns[0], 'kind': 'Kind0', 'av': 'composition.krateo.io/v9'})

    def answers(verb, c, named):
        k = next((x for x in kd if x['kind'] == c['kind'] and x['version'] == c['av'].split('/')[1]), None)
        if k is None:
            return None
        a = {'verb': verb, 'group': 'composition.krateo.io', 'resource': k['plural'], 'namespace': c['ns'], 'allowed': (zlib.crc32(f"{verb}/{c['name']}".encode()) % 10) < 7}
        if named:
            a['name'] = c['name']
        return a
    roles, binds = [], []
    for i in range(shares):
        ns = names[i % len(names)]
        roles.append({'name': f'share-{i}', 'namespace': ns, 'created': '2026-12-01T10:00:00Z', 'subject': f'u{i}', 'subjectKind': 'Group' if i % 5 == 0 else 'User',
                      'subjectName': f'g{i % 3}' if i % 5 == 0 else f'ada{i}', 'subjectNames': '', 'owner': {'kind': 'Kind0', 'name': 'c0', 'apiVersion': 'composition.krateo.io/v1', 'uid': f'u{i}'},
                      'scope': 'kind' if i % 9 == 0 else 'composition', 'scopeKind': 'Kind0', 'verbs': ['get'] + (['patch'] if i % 2 else []) + (['delete'] if i % 4 == 1 else [])})
        if not edge or i % 7 != 3:
            binds.append({'name': f'share-{i}', 'namespace': ns, 'roleName': f'share-{i}', 'names': [f'ada{i}']})
    if edge and shares > 5:
        roles.append({'name': 'no-namespace', 'created': '', 'subject': 'q', 'verbs': ['get']})
        roles.append({'name': 'group-empty', 'namespace': names[0], 'subject': 'g0', 'subjectKind': 'Group', 'subjectName': '', 'verbs': ['get']})
        roles.append({'name': 'group-none', 'namespace': names[0], 'subject': 'g1', 'subjectKind': 'Group', 'verbs': ['get']})
        roles.append({'name': 'bare', 'namespace': names[0]})
        binds += [{'name': 'share-0', 'namespace': names[0], 'roleName': 'share-0', 'names': ['dup']},
                  {'name': 'ghost', 'namespace': names[0], 'roleName': 'ghost-role', 'names': ['x']},
                  {'name': 'share-1', 'namespace': 'elsewhere', 'roleName': 'share-1', 'names': ['y']},
                  {'name': 'share-2', 'namespace': names[2 % len(names)], 'roleName': 'other-role', 'names': ['z']},
                  {'name': 'share-4', 'namespace': names[4 % len(names)], 'roleName': 'share-4', 'names': ['w']},
                  {'name': 'share-4', 'namespace': names[4 % len(names)], 'roleName': 'zzz', 'names': ['w']}]
    comp_ans = lambda verb: [a for a in (answers(verb, c, True) for c in allc[:500]) if a]
    kind_ans = lambda verb: [a for a in (answers(verb, c, False) for c in allc) if a][:200]
    return {'username': 'ada', 'ns': names[0], 'namespace': names[0], 'kind': 'Kind0', 'name': 'c0', 'apiVersion': 'composition.krateo.io/v1',
            'kinds': [kd] if kd else [], 'crds': [], 'allCompositions': [allc],
            'sharedRoles': roles, 'sharedBindings': binds,
            'mayRemove': [{'namespace': n, 'allowed': i % 3 != 0} for i, n in enumerate(names)] + ([{'allowed': False}] if edge else []),
            'mayRemoveBinding': [{'namespace': n, 'allowed': i % 4 != 0} for i, n in enumerate(names)],
            'mayGet': comp_ans('get'), 'mayPatch': comp_ans('patch'), 'mayDelete': comp_ans('delete'),
            'mayKindList': kind_ans('list'), 'mayKindPatch': kind_ans('patch'), 'mayKindDelete': kind_ans('delete'),
            'mayCreateRole': [{'namespace': names[0], 'allowed': True}], 'mayCreateRoleBinding': [{'namespace': names[0], 'allowed': True}],
            'mayListRoles': [{'namespace': names[0], 'allowed': True}], 'mayListBindings': [{'namespace': names[0], 'allowed': True}],
            'isClusterAdmin': [{'allowed': True}], 'mayReadGroups': [{'allowed': True}],
            'groupsSvc': {'items': [{'id': f'g{i}', 'name': f'/group-{i}'} for i in range(5)]}}


# ---------------------------------------------------------------- measure
def seconds(runner, program, x, rounds=3):
    best = None
    for _ in range(rounds):
        out = runner.run(program, x, cpu=True)
        el = out.get('cpu', 0.0)
        best = el if best is None else min(best, el)
    return best, out


FAILED = 0


def expect(label, got, want):
    global FAILED
    ok = got == want
    FAILED += 0 if ok else 1
    print(('[PASS] ' if ok else '[FAIL] ') + label + ('' if ok else f'\n        got {got!r}\n       want {want!r}'))


def growth(runner, progs, label_of=lambda k: '/'.join(k)):
    """For each program: time at the small size and at the large one; red above GROWTH_LIMIT. Two sweeps: the shares, the compositions with the kinds."""
    rows = []
    for sweep, sizes in (('shares', [(s, 60, 20) for s in SHARES]), ('compositions and kinds', [(0, c, k) for c, k in COMPS])):
        small, large = (data(*sizes[0]), data(*sizes[1]))
        for key, prog in sorted(progs.items()):
            t1, o1 = seconds(runner, prog, small)
            t2, o2 = seconds(runner, prog, large)
            if 'error' in o1 or 'error' in o2:
                rows.append((sweep, key, None, None, None, (o1.get('error') or o2.get('error'))[:120]))
                continue
            rows.append((sweep, key, t1, t2, t2 / t1 if t1 > 0 else 0.0, ''))
    return rows


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--old')
    a = ap.parse_args()
    runner = Runner()
    print(f'snowplow jq: {runner.source}')
    new = programs_of(REPO)
    expect('the share RESTActions render programs to judge', len(new) >= 6, True)

    # THE CONTROL: a program that searches the list inside its loop is red under the same measure, so a green result means something.
    control = '. as $d | [ .sharedRoles[] | . as $r | { s: ([ $d.sharedBindings[] | select(.namespace == $r.namespace and .roleName == $r.name) ] | length > 0) } ]'
    c1, _ = seconds(runner, control, data(SHARES[0], 0, 1))
    c2, _ = seconds(runner, control, data(SHARES[1], 0, 1))
    expect(f'CONTROL: a list searched inside a loop is square ({c1:.2f} s to {c2:.2f} s, x{c2 / c1:.1f}) and the measure says red', c2 / c1 > GROWTH_LIMIT and c1 >= MIN_SECONDS, True)

    rows = growth(runner, new)
    for sweep, key, t1, t2, ratio, err in rows:
        label = f'{sweep}: {key[0]} {key[1]} {key[2]}'
        if err:
            expect(f'{label}: the program answers', err, '')
        elif t1 < MIN_SECONDS:
            print(f'[PASS] {label}: {t1 * 1000:.0f} ms to {t2 * 1000:.0f} ms (too small to judge; under {MIN_SECONDS * 1000:.0f} ms)')
        else:
            expect(f'{label}: x4 the size takes x{ratio:.1f} the time ({t1 * 1000:.0f} ms to {t2 * 1000:.0f} ms; linear is 4, square 16, limit {GROWTH_LIMIT:.0f})', ratio <= GROWTH_LIMIT, True)

    if a.old:
        old = programs_of(a.old)
        keys = sorted(set(old) & set(new))
        expect('the old tree renders the same programs', sorted(set(old) - set(new)), [])
        same = diffs = 0
        for shares, comps, kinds, edge in ((0, 0, 0, False), (0, 40, 6, False), (500, 60, 20, False), (2000, 60, 20, False), (500, 60, 20, True), (2000, 300, 20, True), (7, 12, 3, True), (60, 0, 0, True)):
            x = data(shares, comps, kinds, edge)
            variants = [x]
            if edge:       # an answer that is not a list: one object, a string, nothing
                variants += [dict(x, sharedRoles=x['sharedRoles'][0]), dict(x, sharedRoles='ERROR'), dict(x, sharedRoles=None), dict(x, sharedBindings={'items': []})]
            for x in variants:
              for k in keys:
                ro, rn = runner.run(old[k], x), runner.run(new[k], x)
                if comparable(ro) == comparable(rn):
                    same += 1
                else:
                    diffs += 1
                    print(f'  DIFFERENT {k} shares={shares} comps={comps} kinds={kinds} edge={edge}: {json.dumps(ro)[:140]} | {json.dumps(rn)[:140]}')
        expect(f'every program answers the same on every input ({same} comparisons, edge cases included)', diffs, 0)
    print(f'\n{FAILED} failed')
    sys.exit(FAILED)


if __name__ == '__main__':
    main()
