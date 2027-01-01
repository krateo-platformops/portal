#!/usr/bin/env python3
"""A Tabs item that has a text key has a stable `key`, and every `?tab=` a chart writes names a tab that exists.

WHY. The Tabs widget opens the tab a `?tab=<name>` names by its `key`, its `label` or its `resourceRefId` (case-insensitive), and keeps the
open tab in the address as the `key`, else the `label`. A tab with a `labelKey` and no `key` is read in the viewer's language: in Italian
the tab "Platform" is shown as "Piattaforma", and the chart's own link `?tab=platform` opened "Utenti". A `key` is the same in every
language. The old `?tab=<English label>` keeps working, because the label still counts (frontend Tabs, namesOf, since 1.8.236).

THE RULE, over EVERY chart that writes a Tabs: the chart is rendered with its defaults and
  1. every item of every Tabs' `widgetData.items` that has a `labelKey` has a non-empty `key`;
  2. the same for the items a `widgetDataTemplate` expression builds: each `{ ... labelKey: ... }` object in the expression text has a `key:`
     (the object is found by its braces, nested `{ count: ... }` included);
  3. the keys of one Tabs are different from each other (compared case-insensitively, as the address is);
  4. every `tab=<name>` in the rendered charts (an address, `["tab", "<name>"]`) is the key, the label or the resourceRefId of some Tabs item
     of the same chart (case-insensitive). Which page the address opens is not known here, so "of the same chart" is the check, and a name that
     only another chart's tab has is reported too.
A control first: an item with a labelKey and no key, a repeated key, a tab name nobody has, and a good case are each judged correctly.
Usage: lint-tab-keys.py. Exit code = findings.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json, os, re, shutil, subprocess, sys, tempfile, urllib.parse
import yaml

HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.dirname(HERE)
HAS_KEY = re.compile(r'(?<![A-Za-z0-9_])key\s*:')
TAB = [re.compile(r'[?&]tab=([A-Za-z0-9][^&"\'\s\\}{]*)'), re.compile(r'\[\s*"tab"\s*,\s*"([^"]+)"\s*\]')]


def objects_with(text, word):
    """The text of each `{...}` object that directly holds `word:` (the innermost one that has it as its own member)."""
    out = []
    for m in re.finditer(re.escape(word) + r'\s*:', text):
        depth, i = 0, m.start() - 1
        while i >= 0:
            c = text[i]
            if c == '}': depth += 1
            elif c == '{':
                if depth == 0: break
                depth -= 1
            i -= 1
        if i < 0: continue
        depth, j = 0, i
        while j < len(text):
            c = text[j]
            if c == '{': depth += 1
            elif c == '}':
                depth -= 1
                if depth == 0: break
            j += 1
        out.append(text[i:j + 1])
    return out


def own_members(obj):
    """The object's text with its nested {...} blanked: what is left is its own members."""
    out, depth = [], 0
    for c in obj:
        if c == '{': depth += 1; out.append('{' if depth == 1 else ' ')
        elif c == '}': depth -= 1; out.append('}' if depth == 0 else ' ')
        else: out.append(c if depth <= 1 else ' ')
    return ''.join(out)


def judge(chart, tabs, text):
    """tabs: [(name, widgetData, [expression texts])]. Returns (findings, the names of the tab items: key, label, resourceRefId, lower-cased)."""
    bad, names = [], set()
    for name, wd, exprs in tabs:
        static_keys = []
        for it in (wd.get('items') or []):
            for f in ('key', 'label', 'resourceRefId'):
                if isinstance(it.get(f), str) and it[f].strip():
                    names.add(it[f].strip().lower())
            has_key = isinstance(it.get('key'), str) and bool(it['key'].strip())
            if it.get('labelKey') and not has_key:
                bad.append(f'{chart}/{name}: the item "{it.get("label")}" has labelKey {it["labelKey"]} and no key (opened by its shown label, which changes with the language)')
            if has_key:
                static_keys.append(it['key'].strip().lower())
        for k in sorted({x for x in static_keys if static_keys.count(x) > 1}):
            bad.append(f'{chart}/{name}: the key "{k}" is on more than one item of the Tabs')
        for e in exprs:
            for obj in objects_with(e, 'labelKey'):
                mine = own_members(obj)
                if not HAS_KEY.search(mine):
                    flat = re.sub(r'\s+', ' ', obj)[:110]
                    bad.append(f'{chart}/{name}: an item an expression builds has labelKey and no key: {flat}')
                for f in ('key', 'label', 'resourceRefId'):
                    for v in re.findall(r'(?<![A-Za-z0-9_])' + f + r'\s*:\s*"([^"]+)"', mine):
                        names.add(v.strip().lower())
    return bad, names


def tab_names(text):
    out = set()
    for rx in TAB:
        for m in rx.finditer(text):
            v = urllib.parse.unquote(m.group(1)).strip().lower()
            if v and not v.startswith('$'): out.add(v)
    return out


def renders_of(chart):
    """[(name, [helm --set args])]: the default render and every render of the chart's lint-chart-keys fixture (a switch that shows more tabs)."""
    out = [('default', [])]
    f = os.path.join(HERE, 'fixtures', 'chart-keys', chart + '.json')
    if os.path.exists(f):
        for r in json.load(open(f)).get('renders', []):
            sets = r.get('set') or {}
            if sets:
                out.append((r.get('name'), [a for k, v in sets.items() for a in ('--set', f'{k}={str(v).lower() if isinstance(v, bool) else v}')]))
    return out


def render(chart, extra=()):
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, 'c'); shutil.copytree(os.path.join(REPO, 'helm', chart), dst)
        meta = os.path.join(dst, 'Chart.yaml'); t = open(meta).read().replace('CHART_VERSION', '0.0.1'); open(meta, 'w').write(t)
        d = subprocess.run(['helm', 'template', 'rel', dst, *extra], capture_output=True, text=True)
    if d.returncode:
        raise SystemExit(f'helm template {chart} failed: {d.stderr[:400]}')
    return d.stdout


def tabs_of(stdout):
    out = []
    for doc in yaml.safe_load_all(stdout):
        if doc and doc.get('kind') == 'Tabs':
            spec = doc.get('spec') or {}
            exprs = [str(t.get('expression', '')) for t in (spec.get('widgetDataTemplate') or [])]
            out.append(((doc.get('metadata') or {}).get('name'), spec.get('widgetData') or {}, exprs))
    return out


# control
c_bad, c_names = judge('c', [('t', {'items': [{'key': 'a', 'label': 'A', 'labelKey': 'x.a'}, {'label': 'B', 'labelKey': 'x.b'}, {'key': 'A', 'label': 'C', 'labelKey': 'x.c'}]},
                              ['${ [ { label: "D", labelKey: "x.d", labelParams: { count: 1 } } ] + [ { key: "e", label: "E", labelKey: "x.e", labelParams: { count: 1 } } ] }'])], '')
if len(c_bad) != 3 or not any('"B"' in b for b in c_bad) or not any('"A"' in b or 'key "a"' in b for b in c_bad) or not any('"D"' in b or 'label: "D"' in b for b in c_bad):
    raise SystemExit(f'control failed (items without key, a repeated key, an expression item without key): {c_bad}')
if tab_names('/x?y=1&tab=Platform"') != {'platform'} or tab_names('["tab", "tool-servers"]') != {'tool-servers'}:
    raise SystemExit('control failed (tab name extraction)')

# (chart, tab name) -> the chart whose page the address opens. The address must start at that page's route, or it is still reported.
ROUTED = {('resources-page', 'telemetry'): 'observability-page'}


def only_from(outs, name, route):
    """Every address with ?tab=<name> is written in one expression that starts it at `route` (the text since the last ` then ` or line start)."""
    uses = [re.split(r' then |\n', out[:m.start()])[-1] for out in outs for rx in TAB for m in rx.finditer(out) if urllib.parse.unquote(m.group(1)).strip().lower() == name]
    return bool(uses) and all(route in u for u in uses)


if not only_from(['x then "/observability?a=" + $b + "&tab=Telemetry"'], 'telemetry', '/observability?') or only_from(['then "/other?a=1&tab=Telemetry"'], 'telemetry', '/observability?'):
    raise SystemExit('control failed (an address of another page)')

findings, charts, ntabs, nlinks = [], [], 0, 0
rendered = {}
for chart in sorted(os.listdir(os.path.join(REPO, 'helm'))):
    files = [f for f in (os.path.join(REPO, 'helm', chart, 'templates', x) for x in os.listdir(os.path.join(REPO, 'helm', chart, 'templates')) if os.path.isdir(os.path.join(REPO, 'helm', chart, 'templates')) ) if os.path.isfile(f)] if os.path.isdir(os.path.join(REPO, 'helm', chart, 'templates')) else []
    src = ''.join(open(f, encoding='utf-8').read() for f in files)
    if 'kind: Tabs' not in src and 'tab=' not in src and '"tab"' not in src:
        continue
    rendered[chart] = [render(chart, extra) for _, extra in renders_of(chart)]
allnames = {}
for chart, outs in rendered.items():
    names = set()
    for out in outs:
        tabs = tabs_of(out)
        bad, ns = judge(chart, tabs, out)
        findings += [b for b in bad if b not in findings]; names |= ns
        ntabs += len(tabs)
        if tabs and chart not in charts: charts.append(chart)
    allnames[chart] = names
for chart, outs in rendered.items():
    for n in sorted(set().union(*(tab_names(o) for o in outs))):
        nlinks += 1
        if n in allnames[chart]:
            continue
        elsewhere = [c for c, s in allnames.items() if n in s]
        # An address whose every use of the name starts at another page's own route is judged by that page's tabs.
        if (chart, n) in ROUTED and ROUTED[(chart, n)] in elsewhere and only_from(outs, n, '/' + ROUTED[(chart, n)].removesuffix('-page') + '?'):
            continue
        findings.append(f'{chart}: a link opens ?tab={n}, which no tab of this chart has as key, label or resourceRefId' + (f' (a tab of {", ".join(elsewhere)} has it)' if elsewhere else ''))
if not ntabs:
    findings.append('no Tabs was found in any rendered chart: the walk reads nothing')
for f in findings:
    print('FAIL:', f)
print(f'lint-tab-keys: {ntabs} Tabs in {len(charts)} chart(s) ({", ".join(charts)}), {nlinks} ?tab= name(s), {len(findings)} finding(s)')
sys.exit(min(len(findings), 125))
