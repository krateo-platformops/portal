#!/usr/bin/env python3
"""
lint-pinned-crds — every widget a chart authors must be admitted by the frontend-crds version the
chart DECLARES as its floor (`krateo.io/requires-frontend-crd`), and that version must exist.

WHAT HAPPENED, and it came within seconds of shipping. Widget CRDs are strict: no
`x-kubernetes-preserve-unknown-fields`, so a field the CRD does not declare is not tolerated.
Every other check in this repo validates widgets against `frontend-crds` pulled with NO `--version`
— i.e. whatever is latest when CI runs. The cluster runs whatever the installer PINS. When those
differ, CI is green on a chart the live apiserver will refuse.

On 2026-10-20 portal#313 added `ellipsis: true` to three Listy row templates. `ellipsis` exists in
frontend-crds 1.8.9, which was published, so CI validated against it and passed. The demo cluster was
pinned at 1.8.8, which does not declare the field. The next portal tag would have delivered those
widgets to a CRD that refuses them, and nothing in CI could have said so.

THE SPLIT OF RESPONSIBILITY. The ordering "the CRD must be released AND PINNED before the chart that
uses the field" has two halves, and each repo owns one:

  * installer owns "the floor is satisfied by the trio in the tag": its check-chart-requires-floors.py
    (krateo-platformops/installer) refuses pinning a portal chart whose floor exceeds the
    frontend-crd pinned in the same tag, and refuses a later pin that moves frontend-crd below a
    chart's floor. It runs on every pin change.
  * THIS lint owns "each chart's floor names a RELEASED frontend-crds, and every widget field the
    chart uses exists in that version's CRDs". It validates each chart's widgets against the CRDs
    AT THAT CHART'S DECLARED FLOOR, pulled from the OCI registry.

It used to validate against installer MAIN's pinned frontend-crd and refuse a chart ahead of it,
which coupled every portal release to installer's tag queue for a check installer already makes at
the point that matters (pinning). It no longer does. Installer main's pin is still read and printed
as information, with the charts whose floor is ahead of it (these need the trio to move before they
can be pinned); that never fails the lint, and an unreadable pin does not either.

THE FLOORS. Each chart that ships widgets declares its minimum in Chart.yaml:

    annotations:
      krateo.io/requires-frontend-crd: ">= 1.8.54"

The key names the installer COMPONENT (frontend-crd), not the chart (frontend-crds). A floor written
by hand goes stale the day the chart starts storing a newer field, so each chart's widgets are
linted against frontend-crds AT ITS FLOOR, and any finding means the floor no longer admits what the
chart ships. Refused: a chart that ships widgets and declares no floor; a floor that is not
">= X.Y.Z" (a placeholder such as 1.8.FRONTEND_ALERT_DETAILS included, because a floor this gate
cannot evaluate has not been checked); a floor that cannot be pulled (not a released version).
Downloads are cached per version; the only network used is the OCI registry (plus a git read of
installer main for the informational line).

WHAT THE EXPRESSIONS ADD (portal#723). A widgetDataTemplate expression builds objects whose KEYS the
CRD must declare too: portal#718's Descriptions items carried `lines`, `foldAfter` and `note` while
the chart's floor (frontend-crds 1.8.136) declared none of them, and snowplow validates the RESOLVED
widget against the installed CRD, so a cluster at the floor would have refused the card. The forPath
walk cannot see that; only the value the expression produces can. So the expressions are EVALUATED, by
the scripts/test-*.py that already do it over their own fixtures (each runs unchanged under
scripts/_jqtrace.py, which records what every jq call on a rendered expression returned), and each
resolved value is walked against the floor's schema at its forPath, with the rules undeclared() uses.
A widgetDataTemplate entry no test evaluates is counted as "not evaluated (no fixture)" in the
summary: reported, never a failure. A value belongs to a chart AND an expression's exact text: the same
text in two charts (`${ .facts // [] }`) reads different data in each, so a value counts for a chart only
when the test that produced it had rendered that chart. A text only one chart carries needs no telling
apart. A shared text's value from a test that rendered none of its charts belongs to no one: it is left
out and counted as "unplaced" in the summary. When the test had rendered SEVERAL of them, the value is one
chart's and nothing says whose: it is a finding only when none of those charts admits it at its own floor.
When some admit it and some do not, it counts for those that do, and the summary counts it as "undecided",
so this gap is a number in the log. Two widgets of ONE chart that share a text share its findings.

WHAT IT DOES NOT DO. It does not evaluate an expression that no test evaluates (above), and it checks
the keys a resolved value carries, not their types (test-builder-install --crds does that, at latest).

Usage: lint-pinned-crds.py. Exit code = findings.
FRONTEND_CRDS_VERSION=<v> overrides only the informational installer-main pin (and the
pinned_version() other scripts use).
"""
if __name__ == '__main__':
    import _args
    _args.check()
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _jqtrace  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NS = 'krateo-system'
# DISCOVERED, not listed. The page-per-namespace split (#261) added eleven charts in three
# batches and a hardcoded list went stale each time — twice silently, once as a confusing failure.
# Every chart under helm/ is checked except builder-publish, which is a BLUEPRINT chart that CDC
# renders with a composition's own values and whose closed schema rejects the values used here.
CHARTS = tuple(sorted(os.path.basename(os.path.dirname(p))
                      for p in glob.glob(os.path.join(REPO, 'helm', '*', 'Chart.yaml'))
                      if os.path.basename(os.path.dirname(p)) != 'builder-publish'))
# Values that switch ON widgets a default render leaves out, so the gate sees them. A widget behind an
# off-by-default flag is still shipped: the day an install sets the flag, the apiserver must admit it.
# observability-page reads these two flags; `portal` no longer does (the page split, #261), yet this
# map still set one of them on `portal` — so the ~70 widgets they gate (the Performance section and
# the snowplow SLI tab) were never checked against the pinned CRDs. Both flags, on the chart that reads them.
# The announcements slot (dashboard-page, compositions-page) is off unless an install names its RESTAction, so a default render leaves
# its Flex and Alerts out; its widgets (Alert titleKey/descriptionKey/rowItems/rowsFold, ...) must still be admitted by the floor's CRDs.
EXTRA_VALUES = {'observability-page': ['observability.snowplowSli=true',
                                       'observability.reconcileTracing=true'],
                'dashboard-page': ['announcements.apiRef.name=announcements', 'announcements.apiRef.namespace=krateo-system'],
                'compositions-page': ['announcements.apiRef.name=announcements', 'announcements.apiRef.namespace=krateo-system']}
INSTALLER_GIT = 'https://github.com/krateo-platformops/installer'
PINS_URL = ('https://raw.githubusercontent.com/krateo-platformops/installer/{ref}/'
            'chart/files/component-pins.yaml')
WIDGET_GROUP = 'widgets.templates.krateo.io'
FLOOR_KEY = 'krateo.io/requires-frontend-crd'
FLOOR_RE = re.compile(r'^>=\s*(\d+\.\d+\.\d+)$')


def installer_main_sha():
    """The commit installer main is at. The pins are read AT this commit, not at `main`, so the
    version this gate reports can be checked later: `main` moves, and could move between resolving
    it and reading the file."""
    out = subprocess.run(['git', 'ls-remote', INSTALLER_GIT, 'refs/heads/main'],
                         capture_output=True, text=True, timeout=30,
                         env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})
    fields = out.stdout.split()
    if out.returncode or not fields:
        raise RuntimeError(f'git ls-remote {INSTALLER_GIT}: {out.stderr.strip() or "no main ref"}')
    return fields[0]


def pinned_version():
    """The frontend-crds version the platform pins, or None when it cannot be determined."""
    if os.environ.get('FRONTEND_CRDS_VERSION'):
        return os.environ['FRONTEND_CRDS_VERSION'], 'FRONTEND_CRDS_VERSION'
    return pinned_component_version('frontend-crd')


def pinned_component_version(component):
    """(version, where it was read) of one installer component pin; version None when it cannot
    be determined."""
    # Three attempts: a transient blip should not red an unrelated PR, but a gate that cannot
    # read the pin must NOT pass. See the exit contract in main().
    last = None
    for attempt in range(3):
        try:
            sha = installer_main_sha()
            with urllib.request.urlopen(PINS_URL.format(ref=sha), timeout=30) as fh:
                pins = yaml.safe_load(fh.read())
            break
        except Exception as exc:                              # noqa: BLE001 - any fetch failure
            last = f'{type(exc).__name__}: {exc}'
            if attempt < 2:
                time.sleep(3 * (attempt + 1))
    else:
        return None, f'could not read the installer pins after 3 attempts: {last}'
    for comp in (pins or {}).get('components') or []:
        if isinstance(comp, dict) and comp.get('name') == component:
            ver = comp.get('version')
            if ver:
                return str(ver), f'installer main @ {sha[:7]}, not a release: chart/files/component-pins.yaml'
            return None, f'the {component} pin entry carries no version'
    return None, f'no .components[] entry named {component} in the installer pins'


_UNPACKED = {}


def try_unpack(version):
    """(dir, None) of frontend-crds `version` pulled from the OCI registry, or (None, error) when it
    cannot be pulled. Cached per version, so a floor shared by many charts is downloaded once."""
    if version not in _UNPACKED:
        d = tempfile.mkdtemp()
        out = subprocess.run(['helm', 'pull', 'oci://ghcr.io/krateo-platformops/charts/frontend-crds',
                              '--version', version, '--untar', '-d', d],
                             capture_output=True, text=True)
        _UNPACKED[version] = ((None, out.stderr.strip()[-400:] or 'helm pull failed') if out.returncode
                              else (os.path.join(d, 'frontend-crds'), None))
    return _UNPACKED[version]


def unpack(version):
    path, err = try_unpack(version)
    if path is None:
        raise SystemExit(f'could not pull frontend-crds {version}:\n{err}')
    return path


def schemas(crds_dir):
    """{Kind: {version: spec-schema}} for every widget CRD in the chart."""
    out = {}
    for path in glob.glob(os.path.join(crds_dir, 'templates', '*.crd.yaml')):
        doc = yaml.safe_load(open(path, encoding='utf-8'))
        if not doc or doc.get('kind') != 'CustomResourceDefinition':
            continue
        if (doc.get('spec') or {}).get('group') != WIDGET_GROUP:
            continue
        kind = doc['spec']['names']['kind']
        for ver in doc['spec'].get('versions') or []:
            sch = ((ver.get('schema') or {}).get('openAPIV3Schema') or {}).get('properties', {}).get('spec')
            if sch:
                out.setdefault(kind, {})[ver['name']] = sch
    return out


def render(chart):
    d = tempfile.mkdtemp()
    dst = os.path.join(d, 'c')
    shutil.copytree(os.path.join(REPO, 'helm', chart), dst)
    meta = os.path.join(dst, 'Chart.yaml')
    text = open(meta, encoding='utf-8').read()
    open(meta, 'w', encoding='utf-8').write(
        text.replace('CHART_VERSION', '0.0.0').replace('APP_VERSION', '0.0.0'))
    cmd = ['helm', 'template', 'x', dst, '--namespace', NS]
    for v in EXTRA_VALUES.get(chart, []):
        cmd += ['--set', v]
    out = subprocess.run(cmd, capture_output=True, text=True)
    if out.returncode:
        raise SystemExit(f'helm template {chart} failed:\n{out.stderr[-900:]}')
    return [d for d in yaml.safe_load_all(out.stdout) if d]


def undeclared(value, schema, path=''):
    """Paths present in `value` that `schema` does not declare and does not preserve."""
    bad = []
    if not isinstance(schema, dict):
        return bad
    if schema.get('x-kubernetes-preserve-unknown-fields'):
        return bad
    if isinstance(value, dict):
        props = schema.get('properties') or {}
        extra_ok = schema.get('additionalProperties')
        for key, sub in value.items():
            if key in props:
                bad += undeclared(sub, props[key], f'{path}.{key}')
            elif extra_ok in (None, False) and not props and extra_ok is None:
                # a schema with neither properties nor additionalProperties is opaque; say nothing
                continue
            elif key not in props and extra_ok in (None, False):
                bad.append(f'{path}.{key}' if path else key)
    elif isinstance(value, list):
        items = schema.get('items')
        if items:
            for i, sub in enumerate(value):
                bad += undeclared(sub, items, f'{path}[{i}]')
    return bad


SEGMENT = re.compile(r'([^.\[\]]+)|\[(\d+)\]')


def undeclared_target(for_path, schema):
    """The first segment of a widgetDataTemplate `forPath` that `schema` (spec.widgetData's) does not
    declare, or None. Same tolerance as undeclared(): a preserve-unknown or opaque node admits
    anything below it, and additionalProperties admits any name.

    WHY THIS EXISTS (portal 1.8.163, 2026-11-22). undeclared() reads only what a chart AUTHORS; a
    field written through widgetDataTemplate appears only in the RESOLVED widget, so a floor below
    the frontend-crds that declares it passed here with 0 findings (control: blueprints-page writing
    Form `notices`, frontend 1.8.68, at a floor of 1.8.59). On the live path the apiserver never
    sees that field and snowplow validates the resolved widget against the CRD, so the floor is the
    only guard, and it has to read the targets too."""
    node, walked = schema, 'widgetData'
    for name, index in SEGMENT.findall(for_path):
        if not isinstance(node, dict) or node.get('x-kubernetes-preserve-unknown-fields'):
            return None
        if name:
            props = node.get('properties') or {}
            extra = node.get('additionalProperties')
            walked += f'.{name}'
            if name in props:
                node = props[name]
            elif isinstance(extra, dict):
                node = extra
            elif extra is True or (not props and extra is None):
                return None
            else:
                return walked
        else:
            walked += f'[{index}]'
            items = node.get('items')
            if isinstance(items, dict):
                node = items
            elif node.get('type') == 'array' or not node.get('properties'):
                return None
            else:
                return walked
    return None


def schema_at(for_path, schema):
    """The sub-schema of spec.widgetData's `schema` at `for_path`, or None when the path leaves the
    declared tree (undeclared_target reports that) or enters an opaque / preserve-unknown node, below
    which anything is admitted."""
    node = schema
    for name, _index in SEGMENT.findall(for_path):
        if not isinstance(node, dict) or node.get('x-kubernetes-preserve-unknown-fields'):
            return None
        if name:
            props = node.get('properties') or {}
            extra = node.get('additionalProperties')
            node = props.get(name) if name in props else (extra if isinstance(extra, dict) else None)
        else:
            node = node.get('items')
        if not isinstance(node, dict):
            return None
    return node


def expression_text(entry):
    """The jq program of a widgetDataTemplate entry (the text inside `${ … }`), or None."""
    e = str((entry or {}).get('expression') or '').strip()
    return _jqtrace.normalise(e[2:-1]) if e.startswith('${') and e.endswith('}') else None


def check(version, sch, rendered, resolved=None, stats=None):
    """(findings, checked) for the rendered widgets of each chart in `rendered` against `sch`.
    `resolved` maps (chart, expression text) to the values tests saw it produce; each is walked against the
    schema at its forPath. `stats` (a dict) gains the counts of expressions evaluated / not."""
    resolved = resolved or {}
    stats = stats if stats is not None else {}
    findings, checked, kinds_missing = [], 0, set()
    for chart, docs in rendered.items():
        for doc in docs:
            api = str(doc.get('apiVersion', ''))
            if not api.startswith(WIDGET_GROUP + '/'):
                continue
            kind, apiver = doc.get('kind'), api.split('/', 1)[1]
            name = (doc.get('metadata') or {}).get('name')
            if kind not in sch:
                kinds_missing.add(f'{kind} ({chart})')
                continue
            spec_schema = sch[kind].get(apiver)
            if not spec_schema:
                kinds_missing.add(f'{kind}/{apiver} ({chart})')
                continue
            checked += 1
            for p in undeclared(doc.get('spec') or {}, spec_schema):
                findings.append((chart, f'{kind}/{name} spec{p}'))
            wd_schema = (spec_schema.get('properties') or {}).get('widgetData') or {}
            for entry in (doc.get('spec') or {}).get('widgetDataTemplate') or []:
                fp = str((entry or {}).get('forPath') or '')
                miss = undeclared_target(fp, wd_schema) if fp else None
                if miss:
                    findings.append((chart, f'{kind}/{name} widgetDataTemplate forPath {fp!r} writes {miss}'))
                    continue
                values = resolved.get((chart, expression_text(entry))) if fp else None
                if not values:
                    stats['not_evaluated'] = stats.get('not_evaluated', 0) + 1
                    continue
                stats['evaluated'] = stats.get('evaluated', 0) + 1
                node = schema_at(fp, wd_schema)
                for key in sorted({k for v in values for k in undeclared(v, node)}) if node else ():
                    findings.append((chart, f'{kind}/{name} widgetDataTemplate forPath {fp!r}: its expression '
                                            f'resolves the key {key.lstrip(".")!r}, which {version} does not declare'))
    for k in sorted(kinds_missing):
        findings.append((k.rsplit(' (', 1)[1].rstrip(')'), f'{k.rsplit(" (", 1)[0]}: no such kind/version served'))
    return findings, checked


def floor_of(chart):
    """(version or None, error or None) from the chart's krateo.io/requires-frontend-crd."""
    meta = yaml.safe_load(open(os.path.join(REPO, 'helm', chart, 'Chart.yaml'), encoding='utf-8')) or {}
    raw = (meta.get('annotations') or {}).get(FLOOR_KEY)
    if raw is None:
        return None, None
    m = FLOOR_RE.match(str(raw).strip())
    if not m:
        return None, (f'{chart}: {FLOOR_KEY}: {raw!r} is not ">= X.Y.Z". Refused: a floor this gate '
                      f'cannot evaluate has not been checked.')
    return m.group(1), None


def floor_crds(*charts):
    """(version, templates dir) of the frontend-crds a test script validates its widgets against: the
    chart's own declared floor, the same one this lint checks (the highest, when a script exercises
    several charts). SystemExit with the reason when a chart declares no usable floor or it cannot be pulled."""
    floors = []
    for chart in charts:
        floor, why = floor_of(chart)
        if floor is None:
            raise SystemExit(f'{chart} declares no usable frontend-crds floor ({FLOOR_KEY}): {why or "none declared"}')
        floors.append(floor)
    version = max(floors, key=vtuple)
    return version, os.path.join(unpack(version), 'templates')


def vtuple(v):
    return tuple(int(x) for x in v.split('.'))


def admits(docs, text, value, sch):
    """Whether every widget in `docs` that carries the expression `text` declares, in `sch`, all the keys of `value`."""
    if not sch:
        return False
    for doc in docs:
        api = str(doc.get('apiVersion', ''))
        if not api.startswith(WIDGET_GROUP + '/'):
            continue
        spec = doc.get('spec') or {}
        for entry in spec.get('widgetDataTemplate') or []:
            fp = str((entry or {}).get('forPath') or '')
            if not fp or expression_text(entry) != text:
                continue
            spec_schema = (sch.get(doc.get('kind')) or {}).get(api.split('/', 1)[1])
            if not spec_schema:
                return False
            wd_schema = (spec_schema.get('properties') or {}).get('widgetData') or {}
            node = None if undeclared_target(fp, wd_schema) else schema_at(fp, wd_schema)
            if node and undeclared(value, node):
                return False
    return True


def settle(shared, rendered, schemas_of, resolved, stats):
    """`resolved` plus the values of `shared` ([(text, value, charts)], each ONE of those charts' value, whose is not
    known). A value some of the charts admit is given to those: the others may never see it. A value none admits is
    wrong whoever's it is, and is given to all of them. `schemas_of(chart)` is the schema set at the chart's floor."""
    resolved = {key: list(values) for key, values in (resolved or {}).items()}
    for text, value, charts in shared:
        admitting = [c for c in charts if admits(rendered.get(c) or [], text, value, schemas_of(c))]
        if admitting and len(admitting) < len(charts):
            stats['undecided'] = stats.get('undecided', 0) + 1
        for chart in admitting or charts:
            values = resolved.setdefault((chart, text), [])
            if value not in values:
                values.append(value)
    return resolved


def floor_findings(rendered, load_schemas, resolved=None, stats=None, shared=()):
    """(findings, floors_checked, floor_by_chart): each chart's widgets against the CRDs at its own
    declared floor. `load_schemas(version)` returns ({Kind: {version: schema}}, None) or (None, why)
    when that version cannot be pulled. `resolved` and `shared` are place()'s."""
    findings, floors, floor_by_chart = [], {}, {}
    stats = stats if stats is not None else {}
    loaded = {}

    def load(version):
        if version not in loaded:
            loaded[version] = load_schemas(version)
        return loaded[version]
    for chart, docs in rendered.items():
        floor, err = floor_of(chart)
        widgets = sum(1 for d in docs if str(d.get('apiVersion', '')).startswith(WIDGET_GROUP + '/'))
        if err:
            findings.append(err)
        elif floor:
            floors.setdefault(floor, []).append(chart)
            floor_by_chart[chart] = floor
        elif widgets:
            # A chart without a floor is one a frontend-crds downgrade can break with nothing refusing
            # it: the day it stores a newer field, nothing here or in the installer would notice.
            findings.append(f'{chart}: ships {widgets} widget(s) but declares no {FLOOR_KEY}. Add the '
                            f'first frontend-crds that admits them (">= 1.8.0" if every published one does).')
    resolved = settle(shared, rendered, lambda c: load(floor_by_chart[c])[0] if c in floor_by_chart else None,
                      resolved, stats)
    checked_floors = 0
    for floor, charts in sorted(floors.items()):
        floor_sch, why = load(floor)
        if floor_sch is None:
            findings.append(f'{", ".join(charts)}: {FLOOR_KEY} ">= {floor}" is not a released, pullable '
                            f'frontend-crds version ({why}). A floor must name a published version.')
            continue
        if not floor_sch:
            findings.append(f'{", ".join(charts)}: frontend-crds {floor} (declared floor) renders no '
                            f'{WIDGET_GROUP} CRDs; refusing to report a pass on an empty schema set')
            continue
        checked_floors += len(charts)
        found, _ = check(floor, floor_sch, {c: rendered[c] for c in charts}, resolved, stats)
        findings += [f'{chart}: {what} — frontend-crds {floor} is this chart\'s DECLARED FLOOR '
                     f'({FLOOR_KEY}) and does not declare it, so the floor no longer admits what the '
                     f'chart ships. Raise the floor to the first frontend-crds that does.'
                     for chart, what in found]
    return findings, checked_floors, floor_by_chart


TRACE_TIMEOUT = 900


def expression_owners(rendered):
    """{expression text: the charts whose widgets carry it in a widgetDataTemplate entry}."""
    owners = {}
    for chart, docs in rendered.items():
        for d in docs:
            if not str(d.get('apiVersion', '')).startswith(WIDGET_GROUP + '/'):
                continue
            for e in (d.get('spec') or {}).get('widgetDataTemplate') or []:
                t = expression_text(e)
                if t:
                    owners.setdefault(t, set()).add(chart)
    return owners


def place(records, owners):
    """({(chart, text): [values]}, shared, unplaced): each recorded value given to the chart it speaks for. A text
    one chart carries is that chart's. A text several carry is the one's the test had rendered; when it had rendered
    several, the value goes to `shared` as (text, value, charts) for settle(), and when none, it is unplaced."""
    resolved, shared, unplaced = {}, [], 0
    for rec in records:
        carriers = owners.get(rec['program'], set())
        mine = sorted(carriers if len(carriers) == 1 else carriers & set(rec['charts']))
        if not mine:
            unplaced += 1
        elif len(mine) > 1:
            if (rec['program'], rec['value'], mine) not in shared:
                shared.append((rec['program'], rec['value'], mine))
        else:
            vals = resolved.setdefault((mine[0], rec['program']), [])
            if rec['value'] not in vals:
                vals.append(rec['value'])
    return resolved, shared, unplaced


def trace_tests(wanted, scripts=None):
    """([records of _jqtrace.py], [problems]): every scripts/test-*.py that runs jq or loads
    another test's helpers (a test can evaluate a widget's expression through either; a script whose
    text never names jq cannot), except test-lint-*.py, which test lints, run unchanged under _jqtrace. A script that fails or times out is
    NOTED, not a finding: it has its own CI job, and what it recorded before stopping still counts."""
    tmp = tempfile.mkdtemp()
    wanted_file, out_file = os.path.join(tmp, 'wanted.json'), os.path.join(tmp, 'out.jsonl')
    with open(wanted_file, 'w', encoding='utf-8') as fh:
        json.dump(sorted(wanted), fh)
    here = os.path.dirname(os.path.abspath(__file__))
    if scripts is None:
        scripts = sorted(p for p in glob.glob(os.path.join(here, 'test-*.py'))
                         if not os.path.basename(p).startswith('test-lint-')
                         and re.search(r"\bjq\b|\bJQ\b|test-[a-z-]+\.py'", open(p, encoding='utf-8').read(), re.I))
    # The scripts are independent (each renders its own copies and writes its own trace file), so they run in a pool and the traces are
    # joined in script order: the same records, in the same order, as one after another. PINNED_TRACE_WORKERS=1 is the serial run.
    import concurrent.futures

    def trace_one(index_path):
        index, path = index_path
        mine = os.path.join(tmp, 'out-%04d.jsonl' % index)
        try:
            out = subprocess.run([sys.executable, os.path.join(here, '_jqtrace.py'), wanted_file, mine, path],
                                 capture_output=True, text=True, timeout=TRACE_TIMEOUT)
            if out.returncode:
                return mine, (f'{os.path.basename(path)} exited {out.returncode} under the tracer: '
                              f'{(out.stdout + out.stderr).strip().splitlines()[-1][:160] if (out.stdout + out.stderr).strip() else "no output"}')
        except subprocess.TimeoutExpired:
            return mine, f'{os.path.basename(path)} timed out after {TRACE_TIMEOUT}s'
        return mine, None

    workers = int(os.environ.get('PINNED_TRACE_WORKERS') or min(8, os.cpu_count() or 1))
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        results = list(pool.map(trace_one, enumerate(scripts)))
    notes = [note for _, note in results if note]
    records = []
    for mine, _ in results:
        if os.path.exists(mine):
            with open(mine, encoding='utf-8') as fh:
                records += [json.loads(line) for line in fh]
    return records, notes


def _load_schemas(version):
    path, why = try_unpack(version)
    return (schemas(path), None) if path else (None, why)


def main():
    rendered = {chart: render(chart) for chart in CHARTS}
    owners = expression_owners(rendered)
    records, notes = trace_tests(owners)
    resolved, shared, unplaced = place(records, owners)
    stats = {}
    findings, floored, floor_by_chart = floor_findings(rendered, _load_schemas, resolved, stats, shared)
    widgets = sum(1 for docs in rendered.values() for d in docs
                  if str(d.get('apiVersion', '')).startswith(WIDGET_GROUP + '/'))

    # INFORMATION ONLY. Whether the installer trio satisfies a floor is installer's gate
    # (check-chart-requires-floors.py, at pin time); here it only says which charts need the trio
    # to move before they can be pinned. Never a finding, and an unreadable pin is not one either.
    pin, source = pinned_version()
    if pin:
        ahead = sorted(c for c, f in floor_by_chart.items() if vtuple(f) > vtuple(pin))
        print(f'  info: installer main pins frontend-crd {pin} ({source}); charts whose floor is ahead '
              f'of it (installer pins them only once the trio carries a frontend-crd >= the floor): '
              f'{", ".join(f"{c} >= {floor_by_chart[c]}" for c in ahead) or "none"}')
    else:
        print(f'  info: installer main pin not read ({source}); not a finding')

    findings += [f'test {n}. The expressions it evaluates cannot be trusted as covered; fix the test or its '
                 f'setup in the pinned-crds job, which installs what the tests job installs.' for n in notes]
    for f in findings:
        print(f'  {f}')
    print(f'\nlint-pinned-crds: {widgets} authored widget(s) rendered; {floored} chart(s) checked '
          f'against the frontend-crds at their own declared floor, widgetDataTemplate targets included; '
          f'expressions: {stats.get("evaluated", 0)} evaluated, {stats.get("not_evaluated", 0)} not evaluated '
          f'(no fixture), {unplaced} value(s) unplaced, {stats.get("undecided", 0)} undecided; {len(findings)} finding(s)')
    return len(findings)


if __name__ == '__main__':
    sys.exit(main())
