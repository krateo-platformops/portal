#!/usr/bin/env python3
"""lint-dangling-refs — every widget resourcesRefs item must resolve to a widget that EXISTS,
in the namespace the ref names, across the whole fleet, with every feature flag both OFF and ON.

Why this is separate from lint-ref-namespace: that gate checks whether a ref names the RIGHT KIND
of namespace (a widget plural is a location, so it must be the page's namespace; anything else is
data and must be the shell). It cannot tell whether the object is actually THERE. A ref can satisfy
the rule and still dangle, and after #261 split every page into its own chart, four of them did --
live on the demo cluster for the whole 1.8.78-1.8.81 window:

  obs-stat-card-healthy      -> stat-healthy @ krateo-system      (it had moved to krateo-dashboard)
  obs-stat-card-failed       -> stat-failed  @ krateo-system       (likewise)
  compositions-page-header   -> new-composition @ krateo-compositions  (shell-owned, stayed put)
  dashboard-page-header      -> dashboard-new-composition @ krateo-dashboard  (the dashboard's own copy)

WHY NO GATE SAW THEM. Two reasons, and both are the point of this script:

  1. NOBODY RENDERED THE FLEET TOGETHER. Each chart validated alone, so a ref crossing a chart
     boundary -- which did not exist before the split -- had no checker. `composition-rules` loads
     the union now, but it reports a ref whose TARGET is missing, not one whose NAMESPACE is wrong
     while a same-named object exists elsewhere.
  2. NOBODY RENDERED WITH THE FEATURE FLAGS ON. 15 observability widgets sat in the shell behind
     `observability.reconcileTracing`, which defaults false, while the page that refs them is gated
     on the same flag. With the flag off neither side renders and everything looks consistent; the
     breakage only exists in a state no gate ever built. A default-only gate is blind to every
     gated feature in the repo by construction.

  3. NOBODY FOLLOWED apiRef AT ALL. This script's first version collected only widget CRs into
     `defined` and read only `spec.resourcesRefs`. But a widget names its DATA SOURCE through
     `spec.apiRef`, which resolves to a RESTAction -- a different group, reached through a
     different field. That whole axis was uncovered, so when the split left 21 apiRefs naming
     `{{ $.Values.namespace }}` for `compositions-list` and `blueprints-cards`, which the shell
     still owns, the gate stayed green while the Dashboard, the Compositions table and the
     Blueprints grid all rendered "Not found" on the demo cluster. A gate that does not LOOK at a
     field cannot assert anything about it.

So: render every chart, in every single-flag-on state, and resolve every ref -- `resourcesRefs`
items AND `apiRef` targets -- against the objects the whole fleet actually produced, always as the
pair (name, namespace). Resolving by name alone passes on exactly the bug this exists to catch.
Exit 1 on any that does not resolve.

Run: python3 scripts/lint-dangling-refs.py
"""
if __name__ == '__main__':
    import _args
    _args.check()
import glob
import json
import os
import re
import subprocess
import sys
import tempfile

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHELL_NS = 'krateo-system'
WIDGET_GROUP = 'widgets.templates.krateo.io'
# A widget's apiRef resolves to a RESTAction, so the fleet's RESTActions are part of what a ref
# may legitimately point at and must be collected alongside the widgets.
RESTACTION_GROUP = 'templates.krateo.io'
# Objects a ref may name that NO chart renders, because the UI writes them at runtime. Each needs its
# reason. The shell mounts the tenant Theme as an effect; the portal chart used to ship it (empty), and
# no longer does: Settings > Platform creates it on the first save and is its only writer. A fresh
# install therefore has no app-theme, and the frontend reads that 404 as "no overrides" (a Layout's
# effect is optional). test-settings-platform.py checks the other half: nothing renders a Theme, and
# the form that writes it names the same object in the same namespace.
RUNTIME_OWNED = {('app-theme', SHELL_NS): 'the tenant Theme, created by Settings > Platform'}

# builder-publish is a BLUEPRINT chart CDC renders with a composition's own values, not a portal
# chart -- rendering it with portal values is meaningless. Same exclusion, same reason, as the
# other gates.
CHARTS = [d for d in sorted(glob.glob(os.path.join(REPO, 'helm', '*')))
          if os.path.isfile(os.path.join(d, 'Chart.yaml'))
          and os.path.basename(d) != 'builder-publish']


# A gate is anything a template tests for truthiness, and helm's truthiness covers more than
# `bool`. An EMPTY STRING is just as much an off-switch as `false`: `{{- if .Values.
# observabilityConsoleUrl }}` wraps a Button that exists only on installs configuring a console.
# Sweeping booleans alone missed exactly that -- obs-console-link sat in the shell while the
# observability page referenced it at its own namespace, a dangling ref no default render and no
# boolean sweep could reach. The page's own comment had already predicted the blind spot: "X13
# cannot catch this one: both sides are behind the same helm conditional."
SENTINEL = 'https://zz-sentinel.invalid'
# What goes into an empty text value when the usual SENTINEL is not a value that field may hold: a value whose schema has a `pattern` (a
# label key, a name, a namespace) refuses a URL, and a chart that then fails to render is no gate at all. The first of these the pattern
# accepts is used, so the field still turns its gate on; none fitting is said (stderr), never silently skipped.
SENTINEL_FALLBACKS = ('zzsentinel', 'zz-sentinel', 'zz.sentinel')


def _schema_node(schema, path):
    """The values.schema.json node of a dotted values path, or None when the schema does not describe it."""
    node = schema
    for key in path.split('.'):
        props = node.get('properties') if isinstance(node, dict) else None
        if not isinstance(props, dict) or key not in props:
            return None
        node = props[key]
    return node if isinstance(node, dict) else None


def sentinel_for(schema, path):
    """The test value for an empty text field at `path`: SENTINEL unless the field's schema has a `pattern` it does not match,
    then the first SENTINEL_FALLBACKS word that does; None when no candidate fits."""
    node = _schema_node(schema, path) if schema else None
    pattern = node.get('pattern') if node else None
    if not pattern:
        return SENTINEL
    for candidate in (SENTINEL, *SENTINEL_FALLBACKS):
        if re.search(pattern, candidate):
            return candidate
    return None


def gate_flags(chart):
    """Every values leaf that acts as an on/off gate, as (path, on_value) pairs: booleans flipped
    to true, and empty strings set to a sentinel. A gate that only renders the defaults is blind to
    every gated feature in the repo by construction."""
    path = os.path.join(chart, 'values.yaml')
    if not os.path.isfile(path):
        return []
    values = yaml.safe_load(open(path, encoding='utf-8').read()) or {}
    schema_path = os.path.join(chart, 'values.schema.json')
    schema = json.load(open(schema_path, encoding='utf-8')) if os.path.isfile(schema_path) else None
    out = []

    def walk(node, prefix=''):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, f'{prefix}.{k}' if prefix else k)
        elif isinstance(node, bool):
            out.append((prefix, 'true'))
        elif isinstance(node, str) and node == '':
            on = sentinel_for(schema, prefix)
            if on is None:
                print(f'  NOTE {os.path.basename(chart)}: no sentinel fits the pattern of {prefix}; that gate is not swept', file=sys.stderr)
            else:
                out.append((prefix, on))
    walk(values)
    return out


# A chart's render depends only on the chart and its --set list, and each lint here sweeps every chart in every flag
# state: 20 charts x 52 states is 1,040 renders per lint, of which only 71 differ (a chart renders differently only in
# its own flag states). Each (chart, sets) is therefore rendered and parsed ONCE per process and reused. No template
# here calls a non-deterministic function (now, rand*, uuidv4, gen*), so a second render would return the same text.
# Only successes are kept: a failed render is re-run and re-reported every time, exactly as before.
_RENDERED, _PARSED = {}, {}


def render_text(chart, sets=()):
    key = (chart, tuple(sets))
    if key not in _RENDERED:
        text = _render_text(chart, sets)
        if text is None:
            return None
        _RENDERED[key] = text
    return _RENDERED[key]


def _render_text(chart, sets=()):
    """CHART_VERSION is a placeholder stamped at release, so a bare `helm template` of any chart
    here FAILS -- and a parser reading its stdout then reports a confident zero. Stamp a version
    into a copy, and assert the exit status rather than trusting the output. Returns the rendered
    YAML text, or None when helm failed."""
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, os.path.basename(chart))
        subprocess.run(['cp', '-R', chart, dst], check=True)
        cf = os.path.join(dst, 'Chart.yaml')
        text = open(cf, encoding='utf-8').read()
        open(cf, 'w', encoding='utf-8').write(
            re.sub(r'(?m)^version: CHART_VERSION$', 'version: 0.0.0-lint', text))
        argv = ['helm', 'template', os.path.basename(chart), dst, '--namespace', SHELL_NS]
        for s in sets:
            argv += ['--set', s]
        proc = subprocess.run(argv, capture_output=True, text=True)
        if proc.returncode != 0:
            print(f'  HELM FAILED for {os.path.basename(chart)} {list(sets)}: '
                  f'{proc.stderr.strip().splitlines()[0] if proc.stderr.strip() else "?"}',
                  file=sys.stderr)
            return None
        return proc.stdout


def render(chart, sets=()):
    """The rendered documents that have a kind, parsed; None when helm failed (see render_text)."""
    key = (chart, tuple(sets))
    if key not in _PARSED:
        text = render_text(chart, sets)
        if text is None:
            return None
        _PARSED[key] = [d for d in yaml.safe_load_all(text)
                        if isinstance(d, dict) and d.get('kind')]
    return _PARSED[key]


def find_api_refs(node):
    """Every apiRef mapping anywhere in a spec."""
    out = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k == 'apiRef' and isinstance(v, dict):
                out.append(v)
            else:
                out.extend(find_api_refs(v))
    elif isinstance(node, list):
        for i in node:
            out.extend(find_api_refs(i))
    return out


def index_docs(chart_name, docs, defined, restactions, refs):
    """Fold one chart's rendered documents into `defined` (widgets and RESTActions), `restactions`
    (RESTActions only) and `refs` (name, ns, chart, owner, is_api). An apiRef resolves ONLY to a
    RESTAction, so a widget that shares its name must not satisfy it: Collapse
    `dashboard-recent-changes-collapsed` apiRef'd a RESTAction of the same name that no chart
    defined, and passed because the Collapse itself was in `defined`."""
    for d in docs:
        av = str(d.get('apiVersion', ''))
        if WIDGET_GROUP not in av and d.get('kind') != 'RESTAction':
            continue
        meta = d.get('metadata') or {}
        defined.add((meta.get('name'), meta.get('namespace')))
        if d.get('kind') == 'RESTAction':
            restactions.add((meta.get('name'), meta.get('namespace')))
    for d in docs:
        meta = d.get('metadata') or {}
        owner, owner_ns = meta.get('name'), meta.get('namespace')
        items = ((d.get('spec') or {}).get('resourcesRefs') or {}).get('items') or []
        for it in items:
            if not isinstance(it, dict) or WIDGET_GROUP not in str(it.get('apiVersion', '')):
                continue
            if it.get('name'):
                refs.append((it['name'], it.get('namespace'), chart_name, owner, False))
        # apiRef carries no apiVersion -- it always names a RESTAction. It can sit at the top
        # of a spec or nested inside one, so walk rather than index. An omitted namespace
        # resolves to the owner's own, which is how snowplow reads it.
        for ref in find_api_refs(d.get('spec') or {}):
            if ref.get('name'):
                refs.append((ref['name'], ref.get('namespace', owner_ns), chart_name, owner, True))


def unresolved(defined, restactions, refs):
    """The refs that resolve to nothing, as sorted (name, ns, chart, owner, is_api)."""
    return sorted({r for r in refs
                   if (r[0], r[1]) not in (restactions if r[4] else defined)
                   and (r[0], r[1]) not in RUNTIME_OWNED})


def describe(bad, defined, restactions):
    lines = []
    for name, ns, chart, owner, is_api in bad:
        where = sorted({dns for dn, dns in (restactions if is_api else defined) if dn == name})
        hint = f' — a {name} exists in {where}' if where else ' — defined nowhere'
        kind = 'apiRef, a RESTAction' if is_api else 'resourcesRefs'
        lines.append(f'    {chart}: {owner} refs {name} @ {ns} ({kind}){hint}')
    return lines


def collect(sets_for):
    """((defined, restactions), refs) across the fleet for one flag state. `sets_for(chart)` gives
    that chart's --set list, so a flag is applied only to the chart that declares it."""
    defined, restactions, refs = set(), set(), []
    for chart in CHARTS:
        docs = render(chart, sets_for(chart))
        if docs is None:
            return None, None
        index_docs(os.path.basename(chart), docs, defined, restactions, refs)
    return (defined, restactions), refs


def main():
    if not CHARTS:
        print('lint-dangling-refs: FAILED — discovered ZERO charts. A run that checked nothing '
              'is not a clean run.', file=sys.stderr)
        return 1

    # One state per gate, plus the defaults. Not the power set: a single-flag sweep catches
    # a feature whose widgets and refs disagree, which is the failure this exists for, and stays
    # linear instead of exponential in the number of gates.
    states = [('defaults', {})]
    for chart in CHARTS:
        for flag, on in gate_flags(chart):
            states.append((f'{os.path.basename(chart)}:{flag}={on}',
                           {chart: [f'{flag}={on}']}))

    total = 0
    for label, overrides in states:
        found, refs = collect(lambda c: overrides.get(c, ()))
        if found is None:
            print(f'lint-dangling-refs: FAILED — a chart did not render in state {label}',
                  file=sys.stderr)
            return 1
        defined, restactions = found
        bad = unresolved(defined, restactions, refs)
        if bad:
            print(f'  state {label}: {len(bad)} dangling ref(s)')
            print('\n'.join(describe(bad, defined, restactions)))
            total += len(bad)

    print(f'lint-dangling-refs: {len(CHARTS)} chart(s), {len(states)} flag state(s), '
          f'{total} dangling ref(s)')
    return 1 if total else 0


if __name__ == '__main__':
    sys.exit(main())
