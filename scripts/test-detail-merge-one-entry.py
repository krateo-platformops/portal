#!/usr/bin/env python3
"""
test-detail-merge-one-entry: the detail RESTActions merge ONE entry (withLiveOne) and give exactly the answer the whole-catalogue merge (withLive) gave.

WHAT IT PROVES. marketplace-detail, blueprint-install-formdef and blueprint-install-origin used to call `withLive`, which merges the live index and the
registries into EVERY catalogue entry, 19 to 24 times for one call. They now call `withLiveOne`, which first keeps the entries of the blueprint the route names
and merges those. This test renders the chart as it was (OLD) and as it is (NEW), takes every jq program of the three RESTActions that can reach the merge
(the final filter, every step's iterator and userAccessFilter), runs OLD and NEW in SNOWPLOW'S OWN JQ (its gojq fork, built from a snowplow checkout as
scripts/lint-jq-snowplow.py does; not the ordinary jq) on the same input, and compares what comes out, value by value, or the error text when both fail. A difference is sorted: (a) OLD breaks off and NEW answers and (d) both break off differently are printed; (b) OLD answers and NEW answers differently and (c) OLD answers and NEW breaks off fail the test.

INPUTS. A catalogue (the published index files with --catalog DIR holding blueprints-index.json and operators-index.json, else a built-in one), a live index
(--live FILE, a helm index as JSON, else built-in), two registries, installed definitions and the other steps' answers. SCENARIOS: the plain input, and one
broken variant of each part (catalogue not an object / entries not an object / entry not a list; live index absent, error, not an object; registry index
missing, not JSON, JSON that is not an object, entries not an object; no registryIndex step at all; no name; null name; numeric name). NAMES: plain names of the
catalogue and of the operators, a name only the live index has, a live entry the merge leaves out (not owned), a name only a registry has, `chart~registry` for
each registry, a `chart~registry` that exists in no registry, two registries with the same name, a name with two `~`, a name that is not anywhere.

CONTROLS (run first, and every run): (1) 0 comparisons is a failure; (2) the same programs on OLD against OLD are identical (the harness itself is
deterministic); (3) NEW with a deliberately WRONG selection (the entries that are NOT the blueprint's) must DIFFER from OLD in some comparison, or the test is
not looking; (4) the share of comparisons where OLD itself answered (no error) is printed and must be at least half, or the inputs are not valid enough to test.

Usage: test-detail-merge-one-entry.py (no arguments: OLD is built from the tree and a fixed SAMPLE of the inputs is compared in snowplow's jq, under 90 s, as in CI; --all: every scenario and name in both readers) [--old CHART_DIR | --old-from-withlive] [--new CHART_DIR] [--catalog DIR] [--live FILE]. OLD and NEW are the marketplace-page chart before and
after (git archive of the base commit). Needs helm, go, python3 with yaml. Exit code = failures.
"""
import argparse
import atexit
import copy
import importlib.util
import json
import re
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from _liveparts import live_as_parts  # noqa: E402
RESTACTIONS = ('marketplace-detail', 'blueprint-install-formdef', 'blueprint-install-origin')
OVERLAY_AS = 'zz_portal_jqrun_main.go'
DRIVER = os.path.join(HERE, 'snowplow-jqrun', 'main.go')


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


os.environ.setdefault('LINT_JQ_TIME_REPO', REPO)
jqtime = _load('lint_jq_time_for_merge', 'lint-jq-time.py')
sp = _load('snowplow_path_for_merge', 'snowplow-path.py')


class Runner:
    """snowplow's own jq: compile and RUN a program on an input (driver overlaid into a snowplow checkout, as lint-jq-snowplow does)."""

    def __init__(self):
        if not shutil.which('go'):
            raise SystemExit('test-detail-merge-one-entry: `go` is not on PATH (it builds snowplow\'s jq driver)')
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
        self._proc = subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        atexit.register(self._proc.kill)

    def run(self, program, value):
        self._proc.stdin.write(json.dumps({'program': program, 'input': value}) + '\n')
        self._proc.stdin.flush()
        line = self._proc.stdout.readline()
        if not line:
            raise RuntimeError('the jq driver exited')
        return json.loads(line)


def render_programs(chart_dir):
    """{(restaction, where): program} of the three RESTActions, rendered as CI renders them."""
    out = {}
    for doc in jqtime.render(chart_dir, []):
        if doc.get('kind') == 'RESTAction' and (doc.get('metadata') or {}).get('name') in RESTACTIONS:
            for where, prog in jqtime.programs(doc):
                if 'def withLive' in prog:
                    out[(doc['metadata']['name'], where)] = prog
    return out


# ---------------------------------------------------------------- inputs
def entry(name, version, owned=True, annotations=None, extra=None):
    e = {'name': name, 'version': version, 'appVersion': '1.0.0', 'description': name + ' ' + version, 'type': 'application',
         'digest': ('d' + name + version).ljust(64, '0')[:64], 'created': '2026-01-0%dT00:00:00Z' % (1 + len(version) % 8),
         'urls': ['https://krateo-blueprints.github.io/charts/blueprints/%s-%s.tgz' % (name, version)], 'keywords': ['krateo'],
         'annotations': dict(annotations or {}), 'sources': (['https://github.com/krateo-blueprints/' + name] if owned else ['https://github.com/someone/' + name])}
    e.update(extra or {})
    return e


def synthetic():
    cat, ops, live = {}, {}, {}
    for i in range(40):
        n = 'bp-%02d' % i
        ann = {'krateo.io/category': 'storage', 'krateo.io/maturity': 'beta'}
        if i % 5 == 0:
            ann['krateo.io/requires-portal'] = '>=1.0.0'
        if i % 7 == 0:
            ann['krateo.io/requires-crd'] = 'widgets.templates.krateo.io'
        if i % 11 == 0:
            ann['krateo.io/requires-namespace'] = 'krateo-system'
        if i % 13 == 0:
            ann['krateo.io/requires-provider'] = 'github.krateo.io'
        cat[n] = [entry(n, '0.2.%d' % j, annotations=ann) for j in (3, 2, 1)]
    for i in range(10):
        n = 'op-%02d' % i
        ops[n] = [entry(n, '1.%d.0' % j, annotations={'krateo.io/maturity': 'stable'}) for j in (2, 1)]
    for i in range(0, 40, 3):                       # live versions for some catalogue names (merge, live leads)
        n = 'bp-%02d' % i
        live[n] = [entry(n, '0.3.%d' % j, annotations={'krateo.io/category': 'network'}) for j in (5, 4)] + [entry(n, '0.2.3')]
    live['live-only'] = [entry('live-only', '0.1.0', annotations={'krateo.io/category': 'ai'})]       # only the live index has it
    live['live-foreign'] = [entry('live-foreign', '0.9.0', owned=False)]                              # not owned: the merge leaves it out
    live['bp-02'] = [entry('bp-02', '9.0.0', owned=False)]                                             # a live chart of a catalogue name that is not owned
    return {'apiVersion': 'v1', 'entries': cat}, {'apiVersion': 'v1', 'entries': ops}, {'apiVersion': 'v1', 'entries': live}


def load_catalog(dirpath, live_path):
    cat, ops, live = synthetic()
    if dirpath:
        cat = json.load(open(os.path.join(dirpath, 'blueprints-index.json')))
        ops = json.load(open(os.path.join(dirpath, 'operators-index.json')))
    if live_path:
        live = json.load(open(live_path))
    elif dirpath:
        # the real catalogue's own names: live gets newer versions of every 9th chart and one chart only it has
        live = {'apiVersion': 'v1', 'entries': {}}
        for k in sorted((cat.get('entries') or {}))[::9]:
            v = (cat['entries'][k] or [{}])[0]
            live['entries'][k] = [dict(v, version='99.0.0', digest='f' * 64, urls=['https://krateo-blueprints.github.io/charts/blueprints/%s-99.0.0.tgz' % k],
                                       sources=['https://github.com/krateo-blueprints/' + k])]
        live['entries']['live-only'] = [entry('live-only', '0.1.0')]
        live['entries']['live-foreign'] = [entry('live-foreign', '0.9.0', owned=False)]
    return cat, ops, live


def registries(cat):
    names = sorted((cat.get('entries') or {}))[:6] or ['bp-00']
    a = {'entries': {names[0]: [entry(names[0], '5.0.0', annotations={'krateo.io/category': 'alpha'})],
                     'alpha-only': [entry('alpha-only', '1.0.0')], 'a~b': [entry('a~b', '1.0.0')]}}
    b = {'entries': {names[0]: [entry(names[0], '6.0.0')], 'beta-only': [entry('beta-only', '2.0.0')]}}
    c = {'entries': {names[1 % len(names)]: [entry(names[1 % len(names)], '7.0.0')]}}
    regs = [{'name': 'alpha', 'enabled': True, 'ok': True, 'result': 'ok', 'lastFetch': '2026-12-01T00:00:00Z', 'url': 'https://alpha.example/charts'},
            {'name': 'beta', 'enabled': True, 'ok': True, 'result': 'ok', 'lastFetch': '2026-12-01T00:00:00Z', 'url': 'https://beta.example/charts/'},
            {'name': 'off', 'enabled': False, 'ok': True, 'result': 'ok', 'lastFetch': '', 'url': 'https://off.example'},
            {'name': 'alpha', 'enabled': True, 'ok': True, 'result': 'ok', 'lastFetch': '2026-12-02T00:00:00Z', 'url': 'https://alpha2.example'}]   # two registries, same name
    data = {'_registries.json': json.dumps(regs), 'alpha.json': json.dumps(a), 'beta.json': json.dumps(b), 'off.json': json.dumps(c)}
    return data, names


def base_input(cat, ops, live, reg):
    cats = sorted((cat.get('entries') or {}))
    compdefs = []
    for k in cats[:5] + ['live-only']:
        e = (cat.get('entries') or {}).get(k) or (live.get('entries') or {}).get(k) or [{}]
        base = ((e[0].get('urls') or [''])[0]).rsplit('/', 1)[0]
        compdefs.append({'name': k + '-cd', 'ns': 'krateo-system', 'version': e[0].get('version', ''), 'repo': k, 'url': base, 'chart': k, 'kind': k.title().replace('-', ''),
                         'apiVersion': 'composition.krateo.io/v1-0-0', 'resource': k.replace('-', '') + 's',
                         'status': {'conditions': [{'type': 'Ready', 'status': 'True'}], 'contents': []}})
    # definitions whose source is a REGISTRY copy of a catalogue chart, and one from a source nobody lists: install-formdef's "same kind from another
    # source" check (kindHolder / heldFrom / digests over every copy of the chart) is exercised, not only the plain-name path
    first = cats[0] if cats else 'bp-00'
    for cdn, url in (('alpha', 'https://alpha.example/charts'), ('beta', 'https://beta.example/charts'), ('elsewhere', 'https://elsewhere.example/charts')):
        compdefs.append({'name': first + '-' + cdn, 'ns': 'team-' + cdn, 'version': '5.0.0', 'repo': first, 'url': url, 'chart': first, 'kind': first.title().replace('-', ''),
                         'apiVersion': 'composition.krateo.io/v1-0-0', 'resource': first.replace('-', '') + 's',
                         'status': {'conditions': [{'type': 'Ready', 'status': 'True'}], 'contents': []}})
    return live_as_parts({'catalog': cat, 'catalogLive': live, 'operators': ops, 'registryIndex': reg, 'compdefs': compdefs, 'comps': {'items': []},
            'records': [], 'rollout': {}, 'components': [], 'crds': [], 'reqNamespaces': [], 'reqNamespaceAccess': [], 'providerGroups': [], 'providerKinds': [],
            'providers': [], 'servedGroups': {'read': True, 'versions': ['v1-0-0']}, 'servedKinds': [{'kinds': [{'kind': 'Bp00'}]}], 'namespaces': [], 'targets': [], 'builderPrs': [], 'builderCds': [],
            'crd': {'spec': {'versions': [{'name': 'v1alpha1', 'schema': {'openAPIV3Schema': {'properties': {'spec': {'properties': {}}}}}}]}}}, raw=False)


def scenarios(inp):
    """(label, input) variants: the plain one and one broken part at a time."""
    out = [('plain', inp)]

    def v(label, fn):
        x = copy.deepcopy(inp)
        fn(x)
        out.append((label, x))
    v('catalog is a string', lambda x: x.update(catalog='nope'))
    v('catalog null', lambda x: x.update(catalog=None))
    v('catalog.entries is a list', lambda x: x['catalog'].update(entries=[1, 2]))
    v('catalog entry is not a list', lambda x: x['catalog']['entries'].update({'bp-00': {'a': 1}}))
    v('catalog entry holds non-objects', lambda x: x['catalog']['entries'].update({'bp-01': [1, None, 'x']}))
    v('operators missing', lambda x: x.pop('operators'))
    v('operators.entries is a string', lambda x: x['operators'].update(entries='x'))
    v('catalogLive missing', lambda x: x.pop('catalogPart'))
    v('catalogLive is an error list', lambda x: x.update(catalogPart=[[{'message': 'timeout'}]] + x['catalogPart'][1:], catalogPartError=[{'message': 'timeout'}]))
    v('catalogLive.entries is a list', lambda x: x['catalogPart'][0].update(entries=[1]))
    v('catalogLive entry not a list', lambda x: x['catalogPart'][0]['entries'].update({'bp-00': 'x'}))
    v('registryIndex missing (no step)', lambda x: x.pop('registryIndex'))
    v('registryIndex is a list', lambda x: x.update(registryIndex=[1]))
    v('registryIndex error', lambda x: x.update(registryIndex={}, registryIndexError=[{'message': 'forbidden'}]))
    v('registry file is not JSON', lambda x: x['registryIndex'].update({'alpha.json': '{not json'}))
    v('registry file is a JSON list', lambda x: x['registryIndex'].update({'beta.json': '[1,2]'}))
    v('registry entries is a list', lambda x: x['registryIndex'].update({'alpha.json': json.dumps({'entries': [1]})}))
    v('registry file missing', lambda x: x['registryIndex'].pop('beta.json'))
    v('_registries.json is not JSON', lambda x: x['registryIndex'].update({'_registries.json': 'x'}))
    v('registry value is not a string', lambda x: x['registryIndex'].update({'alpha.json': {'entries': {}}}))
    v('compdefs missing', lambda x: x.pop('compdefs'))
    v('compdefs error', lambda x: x.update(compdefs=[], compdefsError=[{'message': 'x'}]))
    v('empty dictionary', lambda x: [x.pop(k) for k in list(x)])
    return out


def names(cat, ops, reg_names):
    cs = sorted((cat.get('entries') or {}))
    os_ = sorted((ops.get('entries') or {}))
    r0 = reg_names[0]
    n = [cs[0], cs[1], cs[3], cs[-1], os_[0] if os_ else cs[2], 'live-only', 'live-foreign', 'bp-02', 'alpha-only~alpha', 'beta-only~beta', 'alpha-only', r0 + '~alpha',
         r0 + '~beta', r0 + '~nowhere', r0 + '~alpha~beta', 'a~b~alpha', 'does-not-exist', '~alpha', 'x~', '']
    return n + [None, 12345]


def canon(r):
    """Canonical text of an answer. An error is reduced to its kind: both readers print a shortened dump of the offending
    value inside the message (which differs, because OLD's value holds more entries), so the quoted value is blanked."""
    if isinstance(r, dict) and 'error' in r:
        r = {'error': re.sub(r'\(.*?\)', '(..)', str(r['error']))}
    return json.dumps(r, sort_keys=True)


class JqRunner:
    """The ordinary jq binary, with snowplow's built-in jq modules on its path: the second reader of the same programs."""

    def __init__(self):
        if not shutil.which('jq'):
            raise SystemExit('test-detail-merge-one-entry: `jq` is not on PATH')
        self.modules = sp.jq_modules()
        self.source = 'jq ' + subprocess.run(['jq', '--version'], capture_output=True, text=True).stdout.strip()

    def run(self, program, value):
        proc = subprocess.run(['jq', '-c', '-L', self.modules, program], input=json.dumps(value), capture_output=True, text=True)
        if proc.returncode:
            return {'error': proc.stderr.strip()[:400]}
        return {'outputs': [json.loads(l) for l in proc.stdout.splitlines() if l.strip()]}


def count_entries(x):
    n = 0
    parts = x.get('catalogPart')
    for v in (x.get('catalog'), *(parts if isinstance(parts, list) else []), x.get('operators')):
        if isinstance(v, dict) and isinstance(v.get('entries'), dict):
            n += len(v['entries'])
    for k, v in (x.get('registryIndex') or {}).items() if isinstance(x.get('registryIndex'), dict) else []:
        if k.endswith('.json') and k != '_registries.json' and isinstance(v, str):
            try:
                e = json.loads(v).get('entries')
                n += len(e) if isinstance(e, dict) else 0
            except Exception:
                pass
    return n


def is_error(r):
    return isinstance(r, dict) and 'error' in r


def difference_kind(ro, rn):
    """How OLD and NEW differ. (a) OLD breaks off and NEW answers: a broken input no longer takes the page down (not a failure, printed).
    (d) both break off with different messages (not a failure, printed). (b) OLD answers and NEW answers differently, and (c) OLD answers and NEW breaks off: the failures."""
    if is_error(ro) and not is_error(rn):
        return 'a'
    if is_error(ro) and is_error(rn):
        return 'd'
    if not is_error(ro) and is_error(rn):
        return 'c'
    return 'b'


def matrix(runner, label, old, new, wrong_new, exact_new, plan, tally):
    """plan: [(scenario label, input, [names])]. Compares OLD and NEW (and the controls) on every program."""
    keys = sorted(set(old) & set(new))
    t_old = t_new = 0.0
    for sl, x, nms in plan:
        for nm in nms:
            y = copy.deepcopy(x)
            y['name'] = nm
            tally['entries'] += count_entries(y)
            tally['inputs'] = tally.get('inputs', 0) + 1
            for key in keys:
                t = time.time(); ro = runner.run(old[key], y); t_old += time.time() - t
                t = time.time(); rn = runner.run(new[key], y); t_new += time.time() - t
                tally['compared'] += 1
                tally['answered'] += 'outputs' in ro
                if canon(ro) == canon(rn):
                    tally['same'] += 1
                else:
                    tally['diffs'].append((runner.source + ' / ' + label + ' / ' + sl, nm, key, canon(ro)[:160], canon(rn)[:160], difference_kind(ro, rn), rn))
                tally['self_total'] += 1
                tally['self_same'] += canon(ro) == canon(runner.run(old[key], y))
                if sl == 'plain' and nm not in (None, ''):
                    if wrong_new[key] != new[key] and canon(runner.run(wrong_new[key], y)) != canon(ro):
                        tally['wrong_differs'] += 1
                    if exact_new[key] != new[key] and canon(runner.run(exact_new[key], y)) != canon(ro):
                        tally['exact_differs'] += 1
    tally['t_old'] += t_old
    tally['t_new'] += t_new
    print(f'  [{runner.source}] {label}: {len(keys)} programs per input; jq time OLD {t_old:.1f} s, NEW {t_new:.1f} s')


def main():
    import _args
    _args.check(flags=('--old-from-withlive', '--all'), valued=('--old', '--new', '--catalog', '--live', '--runners'))
    ap = argparse.ArgumentParser()
    ap.add_argument('--old', help='the marketplace-page chart before the change (git archive of the base commit)')
    ap.add_argument('--old-from-withlive', action='store_true', help='OLD = --new with every call site of withLiveOne put back to withLive (the whole merge): no base commit needed, as in CI')
    ap.add_argument('--new', default=os.path.join(REPO, 'helm', 'marketplace-page'), help='the chart after the change (default: this tree)')
    ap.add_argument('--catalog', help='DIR holding blueprints-index.json and operators-index.json: the published catalogue, compared in addition to the built-in one')
    ap.add_argument('--live', help='a live helm index as JSON, with --catalog')
    ap.add_argument('--all', action='store_true', help='the FULL comparison (every scenario and name, snowplow jq and jq): about 8 minutes. Without it, a fixed sample, under 90 s, for CI')
    ap.add_argument('--runners', default=None, help='snowplow (its own jq), jq (the ordinary binary), or both')
    a = ap.parse_args()
    if a.runners is None:
        a.runners = 'snowplow,jq' if a.all else 'snowplow'
    runners = []
    for r in a.runners.split(','):
        runners.append(Runner() if r.strip() == 'snowplow' else JqRunner())
    if a.old and a.old_from_withlive:
        raise SystemExit('test-detail-merge-one-entry: give --old CHART_DIR or --old-from-withlive, not both')
    if not a.old:
        a.old_from_withlive = True      # by itself (CI): OLD is built from the tree
    if a.old_from_withlive:
        tmp = tempfile.mkdtemp(prefix='old-withlive-')
        atexit.register(shutil.rmtree, tmp, True)
        a.old = os.path.join(tmp, os.path.basename(os.path.normpath(a.new)))
        shutil.copytree(a.new, a.old)
        n_call = 0
        for root, _, files in os.walk(a.old):
            for f in files:
                if f.endswith(('.yaml', '.tpl')) and f != '_catalog-registries.tpl':
                    path = os.path.join(root, f)
                    txt = open(path, encoding='utf-8').read()
                    new_txt, k = re.subn(r'\bwithLiveOne\b', 'withLive', txt)
                    if k:
                        open(path, 'w', encoding='utf-8').write(new_txt)
                        n_call += k
        if n_call == 0:
            raise SystemExit('test-detail-merge-one-entry: no call site of withLiveOne found to put back: nothing to compare')
        print(f'OLD = NEW with {n_call} call site(s) of withLiveOne put back to withLive')
    old, new = render_programs(a.old), render_programs(a.new)
    problems = []
    if not old or set(old) != set(new):
        problems.append(f'FAIL: the programs of OLD and NEW differ in where they are: only OLD {sorted(set(old) - set(new))[:4]}, only NEW {sorted(set(new) - set(old))[:4]}')
    PRED = '(((.key | split("~")[0]) // "") == $n)'
    wrong_new = {k: p.replace(PRED, '(((.key | split("~")[0]) // "") != $n)') for k, p in new.items()}      # keeps the wrong entries
    exact_new = {k: p.replace(PRED, '(.key == $n)') for k, p in new.items()}                              # keeps only the exact name: loses `chart~registry` copies
    tally = dict(compared=0, same=0, answered=0, diffs=[], t_old=0.0, t_new=0.0, self_same=0, self_total=0, wrong_differs=0, exact_differs=0, entries=0)
    cat, ops, live = synthetic()
    reg, reg_names = registries(cat)
    sets = [('built-in catalogue', cat, ops, live, 'all')]
    if a.catalog:
        c2, o2, l2 = load_catalog(a.catalog, a.live)
        sets.append(('published catalogue', c2, o2, l2, 'sampled'))
    for runner in runners:
        for label, c, o, l, mode in sets:
            r, rn = registries(c)
            inp = base_input(c, o, l, r)
            plan = []
            for sl, x in scenarios(inp):
                nms = names(c, o, rn)
                if not a.all:                      # the fixed sample of CI: five scenarios, the names that matter (chart~registry copies, two ~, unknown, empty, null, number)
                    if sl not in ('plain', 'catalogLive missing', 'registry file is not JSON', 'catalog entry is not a list', 'empty dictionary'):
                        continue
                    nms = [nms[i] for i in (0, 4, 5, 6, 8, 11, 12, 13, 15, 16, 19, 20, 21)]
                elif mode == 'sampled':
                    if sl not in ('plain', 'catalogLive missing', 'registry file is not JSON', 'catalog entry is not a list', 'empty dictionary'):
                        continue
                    cs = sorted((c.get('entries') or {}))
                    nms = nms[:8] + cs[::max(1, len(cs) // 12)][:12]
                plan.append((sl, x, nms))
            matrix(runner, label, old, new, wrong_new, exact_new, plan, tally)
        print(f'snowplow/jq reader: {runner.source}')
    compared = tally['compared']
    print(('FULL comparison' if a.all else 'SAMPLE (fixed; --all runs the full comparison)') + f': {tally.get("inputs", 0)} inputs')
    print(f'comparisons: {compared}; identical: {tally["same"]}; different: {len(tally["diffs"])}; OLD answered without error in {tally["answered"]} ({100 * tally["answered"] // max(compared, 1)} %)')
    print(f'entries present in the compared inputs (summed over inputs): {tally["entries"]}')
    print(f'jq time (all comparisons): OLD {tally["t_old"]:.1f} s, NEW {tally["t_new"]:.1f} s')
    print(f'control 2 (OLD against OLD identical): {tally["self_same"]} of {tally["self_total"]}')
    print(f'control 3 (a wrong selection, the entries that are NOT the blueprint\'s, differs from OLD): {tally["wrong_differs"]} comparisons')
    print(f'control 5 (a selection by the exact name only, which loses the same chart from other registries, differs from OLD): {tally["exact_differs"]} comparisons')
    if compared == 0:
        problems.append('FAIL: 0 comparisons')
    if tally['self_same'] != tally['self_total']:
        problems.append('FAIL: control 2, the harness is not deterministic')
    if tally['wrong_differs'] == 0:
        problems.append('FAIL: control 3, a deliberately wrong selection did not change any answer: the test is not looking')
    if tally['exact_differs'] == 0:
        problems.append('FAIL: control 5, a selection by exact name only did not change any answer: two entries with the same base name are not exercised')
    if compared and tally['answered'] * 2 < compared:
        problems.append('FAIL: control 4, OLD answered in fewer than half of the comparisons: the inputs are not valid enough')
    # EVERY difference, sorted: (a) OLD breaks off, NEW answers; (d) both break off differently: printed, not failures. (b) OLD answers, NEW answers differently; (c) OLD answers, NEW breaks off: failures.
    kinds = {k: [x for x in tally['diffs'] if x[5] == k] for k in 'abcd'}
    print('differences: ' + ', '.join(f'({k}) {len(v)}' for k, v in kinds.items()) + f' of {len(tally["diffs"])}')
    for k, label in (('a', 'OLD breaks off, NEW answers'), ('d', 'both break off with different messages'), ('b', 'OLD answers, NEW answers differently'), ('c', 'OLD answers, NEW breaks off')):
        by = {}
        for sc, nm, prog, oc, nc, _, raw in kinds[k]:
            by.setdefault((sc, prog), []).append(nm)
        for (sc, prog), nms in sorted(by.items(), key=lambda t: (t[0][0], str(t[0][1]))):
            print(f'  ({k}) {label}: {len(nms)} x scenario {sc!r}, program {prog}, names {sorted(set(map(str, nms)))[:6]}')
    seen = set()
    for sc, nm, prog, oc, nc, _, raw in kinds['a']:
        if (sc, prog) not in seen and len(seen) < 3:
            seen.add((sc, prog))
            print(f'  (a) one NEW answer in full: scenario {sc!r}, name {nm!r}, program {prog}\n      OLD {oc}\n      NEW {json.dumps(raw, sort_keys=True)[:1500]}')
    for x in kinds['b'][:20] + kinds['c'][:20]:
        problems.append('FAIL: different answer (%s): scenario %r name %r program %s\n   OLD %s\n   NEW %s' % (x[5], x[0], x[1], x[2], x[3], x[4]))
    if len(kinds['b']) + len(kinds['c']) > 40:
        problems.append(f'FAIL: ... and {len(kinds["b"]) + len(kinds["c"]) - 40} more of kinds (b) and (c)')
    for p in problems:
        print(p)
    print('FAIL' if problems else ('ok: NEW gives the answers OLD gave in all %d comparisons' % compared) + (' except %d where OLD broke off (a: NEW answers, d: both break off, listed above)' % (len(kinds['a']) + len(kinds['d'])) if kinds['a'] or kinds['d'] else ''))
    return len(problems)


if __name__ == '__main__':
    sys.exit(main())
