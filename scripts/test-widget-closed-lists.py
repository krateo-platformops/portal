#!/usr/bin/env python3
"""A widget's closed lists hold for what its widgetDataTemplate can emit.

WHY. snowplow validates every widget it resolves against the widget's CRD, and the CRD is closed: an enum (a colour, a status, a type),
maxLength, pattern, `required`, and no key it does not know. One value outside any of them and the WHOLE widget is refused. A card whose
extraStatus said "orange" (not in the list) lost the versions card and its update button exactly when a newer version existed, and no
test saw it because a picture of a mocked answer never goes through that check.

WHAT THIS CHECKS, over everything the portal and its page charts render. For each widgetDataTemplate entry it takes the CRD subschema at
its forPath and walks the expression's OWN shape against it: the objects it builds (`{ key: value }`), the arrays of them, and for each
value its output positions in every branch (the branches of if/elif/else, the sides of `//`; never a condition or a comparison).
  TIER 1, fails: a string literal sitting directly in such a position whose field has an enum, maxLength or pattern it does not meet; a
    key the CRD does not know in an object built whole (snowplow closes every object); a required key missing from an object built whole.
    "Whole" means nothing is added to it afterwards (`+`), and it is not computed.
  TIER 2, printed, never failing: the same kinds of finding when the value is a path (`.tone`) that this follows into the RESTAction's
    filter. These can be wrong (the same key name in another object of the filter), so each one is a list entry to read, with the RA.
  UNRESOLVED, counted and listed with --list: a value that is a variable, a function, a `+` merge, an interpolated string or anything this
    does not read. It is never counted as fine.
The number of field x literal comparisons is printed; 0 is a failure (the check read nothing). Controls: a planted literal outside the
list, an unknown key and a missing required key must each be TIER 1; the same literal reached through a RESTAction path must be TIER 2 and
not TIER 1.
CRDs: --crds DIR (a frontend-crds chart, as `helm pull --untar` leaves it); with no argument the released chart is pulled into a temp
folder (helm and the registry are needed, as for the other CRD checks).
Usage: test-widget-closed-lists.py [--crds DIR] [--list]. Exit code = TIER 1 findings + failed controls.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--list',), valued=('--crds',))
import functools
import glob
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)

TOK = re.compile(r'\s*(?:("(?:[^"\\]|\\.)*")|([A-Za-z_][A-Za-z0-9_]*)|(//=|//|\|=|==|!=|<=|>=|\.\.|[-+*/%|,:;()\[\]{}<>=?])|(\$?[A-Za-z_.][A-Za-z0-9_.$]*)|(\S))')
OPEN, CLOSE = ('(', '[', '{'), (')', ']', '}')


@functools.lru_cache(maxsize=None)
def tokens(text):
    out, pos = [], 0
    while pos < len(text):
        m = TOK.match(text, pos)
        if not m:
            break
        kind = 'str' if m.group(1) else 'word' if m.group(2) else 'sym' if m.group(3) else 'path' if m.group(4) else 'other'
        out.append((kind, m.group(1) or m.group(2) or m.group(3) or m.group(4) or m.group(5)))
        pos = m.end()
    return tuple(out)


def split_top(toks, seps):
    parts, cur, depth = [], [], 0
    for tk in toks:
        k, t = tk
        if k == 'sym' and t in OPEN or (k, t) == ('word', 'if'):
            depth += 1
        elif k == 'sym' and t in CLOSE or (k, t) == ('word', 'end'):
            depth -= 1
        if depth == 0 and (k, t) in seps:
            parts.append(cur)
            cur = []
            continue
        cur.append(tk)
    parts.append(cur)
    return parts


def balanced(toks):
    depth = 0
    for k, t in toks:
        if k == 'sym' and t in OPEN or (k, t) == ('word', 'if'):
            depth += 1
        elif k == 'sym' and t in CLOSE or (k, t) == ('word', 'end'):
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def if_branches(toks):
    """the token lists of the branches that OUTPUT (then/elif/else bodies) of `if ... end`, or None"""
    if not toks or toks[0] != ('word', 'if') or toks[-1] != ('word', 'end') or not balanced(toks[1:-1]):
        return None
    depth, parts, cur, state = 0, [], [], 'cond'
    for tk in toks[1:-1]:
        k, t = tk
        if k == 'sym' and t in OPEN or (k, t) == ('word', 'if'):
            depth += 1
        elif k == 'sym' and t in CLOSE or (k, t) == ('word', 'end'):
            depth -= 1
        if depth == 0 and (k, t) == ('word', 'then'):
            state, cur = 'body', []
            continue
        if depth == 0 and k == 'word' and t in ('elif', 'else'):
            parts.append(cur)
            cur, state = [], 'cond' if t == 'elif' else 'body'
            continue
        if state == 'body':
            cur.append(tk)
    parts.append(cur)
    return parts


def shapes(toks, whole=True):
    """The output positions of an expression: ('obj', body, whole) | ('arr', inner) | ('path', key) | ('lit', str|None) | ('other', text)."""
    out = []
    if not toks:
        return out
    operands = split_top(toks, {('sym', '+')})
    whole = whole and len(operands) == 1
    for operand in operands:
        last = split_top(operand, {('sym', '|')})[-1]
        for alt in split_top(last, {('sym', '//'), ('sym', ',')}):
            if not alt:
                continue
            br = if_branches(alt)
            if br is not None:
                for b in br:
                    out += shapes(b, whole)
            elif alt[0] == ('sym', '(') and alt[-1] == ('sym', ')') and balanced(alt[1:-1]):
                out += shapes(alt[1:-1], whole)
            elif alt[0] == ('sym', '{') and alt[-1] == ('sym', '}') and balanced(alt[1:-1]):
                out.append(('obj', alt[1:-1], whole))
            elif alt[0] == ('sym', '[') and alt[-1] == ('sym', ']') and balanced(alt[1:-1]):
                out.append(('arr', alt[1:-1]))
            elif len(alt) == 1 and alt[0][0] == 'str':
                s = alt[0][1][1:-1]
                out.append(('lit', None if '\\(' in s else json.loads('"' + s + '"')))
            elif len(alt) == 1 and alt[0][0] == 'path' and re.fullmatch(r'\.[A-Za-z_][A-Za-z0-9_.]*', alt[0][1]):
                out.append(('path', alt[0][1].split('.')[-1]))
            elif len(alt) == 1 and (alt[0][1] in ('null', 'true', 'false', 'empty') or re.fullmatch(r'-?\d+(\.\d+)?', alt[0][1])):
                continue
            else:
                out.append(('other', ' '.join(t for _, t in alt)[:70]))
    return out


def program(expr):
    """the tokens of the program that OUTPUTS: what follows the last `;` outside every bracket and if. A literal inside a definition is a definition's, not the field's"""
    return split_top(tokens(expr), {('sym', ';')})[-1]


def obj_pairs(body):
    pairs = []
    for part in split_top(body, {('sym', ',')}):
        if not part:
            continue
        if len(part) >= 2 and part[1] == ('sym', ':') and part[0][0] in ('word', 'str', 'path'):
            pairs.append((part[0][1].strip('"') if part[0][0] == 'str' else part[0][1], part[2:]))
        elif len(part) == 1 and part[0][0] == 'word':
            pairs.append((part[0][1], (('path', '.' + part[0][1]),)))
        elif len(part) == 1 and part[0][0] == 'path' and part[0][1].startswith('$'):
            pairs.append((part[0][1][1:], tuple(part)))
        else:
            pairs.append((None, tuple(part)))
    return pairs


@functools.lru_cache(maxsize=None)
def objects(text):
    out, stack, i, quote = [], [], 0, False
    while i < len(text):
        c = text[i]
        if quote:
            if c == '\\':
                i += 1
            elif c == '"':
                quote = False
        elif c == '"':
            quote = True
        elif c == '{':
            stack.append(i)
        elif c == '}' and stack:
            start = stack.pop()
            out.append(text[start + 1:i])
        i += 1
    return out


@functools.lru_cache(maxsize=None)
def ra_key_values(filt, key):
    return tuple(_join(v) for body in objects(filt) for k, v in obj_pairs(tokens(body)) if k == key)


def _join(toks):
    return ' '.join(t for _, t in toks)


class Run:
    def __init__(self):
        self.compared = 0
        self.fields = set()
        self.tier1 = []
        self.tier2 = []
        self.unresolved = []

    def hit(self, tier, widget, fp, path, value, why, via=''):
        self.compared += 1
        self.fields.add((widget, fp, path))
        if why:
            (self.tier1 if tier == 1 else self.tier2).append((widget, fp, path, value, why, via))

    def check_lit(self, tier, widget, fp, path, sch, lit, via=''):
        why = ''
        if 'enum' in sch and lit not in sch['enum']:
            why = f'not in {sch["enum"]}'
        elif 'maxLength' in sch and len(lit) > sch['maxLength']:
            why = f'longer than maxLength {sch["maxLength"]}'
        elif 'pattern' in sch and not re.search(sch['pattern'], lit):
            why = f'does not match pattern {sch["pattern"]}'
        if {'enum', 'maxLength', 'pattern'} & set(sch):
            self.hit(tier, widget, fp, path, lit, why, via)

    def walk(self, toks, sch, ctx, rafilt='', rname='', tier=1, depth=0):
        widget, fp, path = ctx
        closed = bool({'enum', 'maxLength', 'pattern'} & set(sch))
        for kind, *rest in shapes(tuple(toks)):
            if kind == 'lit':
                if rest[0] is None:
                    if closed:
                        self.unresolved.append((widget, fp, f'{path}: interpolated string'))
                else:
                    self.check_lit(tier, widget, fp, path, sch, rest[0], via=rname)
            elif kind == 'path':
                vals = ra_key_values(rafilt, rest[0]) if rafilt and depth < 3 else ()
                if not vals:
                    if closed or sch.get('type') in ('object', 'array'):
                        self.unresolved.append((widget, fp, f'{path}: .{rest[0]} not built by a literal in the RESTAction filter'))
                for v in vals:
                    self.walk(tokens(v), sch, ctx, rafilt, rname or 'RA', 2, depth + 1)
            elif kind == 'obj':
                node = sch['items'] if sch.get('type') == 'array' and sch.get('items') else sch
                props = node.get('properties')
                if props is None:
                    continue
                present = set()
                for k, vt in obj_pairs(rest[0]):
                    if k is None:
                        self.unresolved.append((widget, fp, f'{path}: computed key'))
                        continue
                    present.add(k)
                    if k in props:
                        self.walk(vt, props[k], (widget, fp, f'{path}.{k}'), rafilt, rname, tier, depth)
                    elif isinstance(node.get('additionalProperties'), dict):
                        self.walk(vt, node['additionalProperties'], (widget, fp, f'{path}.{k}'), rafilt, rname, tier, depth)
                    elif not node.get('x-kubernetes-preserve-unknown-fields') and not node.get('additionalProperties'):
                        self.hit(tier if rest[1] else 2, widget, fp, f'{path}.{k}', '(key)', 'a key the CRD does not know; snowplow closes the object', rname)
                if rest[1]:
                    for req in node.get('required') or []:
                        if req not in present:
                            self.hit(tier, widget, fp, f'{path}.{req}', '(missing)', 'required by the CRD and not set in the object built here', rname)
            elif kind == 'arr':
                items = sch.get('items') if sch.get('type') == 'array' else None
                if items is not None:
                    for el in split_top(tuple(rest[0]), {('sym', ',')}):
                        self.walk(el, items, (widget, fp, path + '[]'), rafilt, rname, tier, depth)
            else:
                if closed or sch.get('type') in ('object', 'array'):
                    self.unresolved.append((widget, fp, f'{path}: {rest[0]}'))


def load_crds(crds_dir):
    crds = {}
    for p in glob.glob(os.path.join(crds_dir, '**', '*.yaml'), recursive=True):
        for d in yaml.safe_load_all(open(p)):
            if isinstance(d, dict) and d.get('kind') == 'CustomResourceDefinition':
                crds[d['spec']['names']['kind']] = d
    return crds


def widget_schema(crds, doc):
    crd = crds.get(doc['kind'])
    if not crd:
        return None
    version = doc['apiVersion'].split('/')[1]
    for v in crd['spec']['versions']:
        if v['name'] == version:
            return v['schema']['openAPIV3Schema'].get('properties', {}).get('spec', {}).get('properties', {}).get('widgetData')
    return None


def descend(schema, forpath):
    node = schema
    for part in re.findall(r'[^.\[\]]+|\[\d*\]', re.sub(r'^(spec\.)?widgetData\.?', '', forpath)):
        if node is None:
            return None
        if part.startswith('['):
            node = node.get('items')
            continue
        if node.get('type') == 'array' and 'items' in node and part not in (node.get('properties') or {}):
            node = node['items']
        node = (node.get('properties') or {}).get(part)
    return node


def analyse(run, crds, doc, ras):
    name = f'{doc["kind"]} {doc["metadata"]["name"]}'
    ws = widget_schema(crds, doc)
    if ws is None:
        return
    spec = doc.get('spec') or {}
    ar = spec.get('apiRef') or {}
    ra = (ras.get((ar.get('namespace'), ar.get('name'))) or ras.get((None, ar.get('name')))) if ar else None
    rafilt = ((ra or {}).get('spec') or {}).get('filter') or ''
    for entry in spec.get('widgetDataTemplate') or []:
        fp = entry.get('forPath', '')
        node = descend(ws, fp)
        if node is None:
            run.unresolved.append((name, fp, 'forPath is not in the CRD'))
            continue
        expr = str(entry.get('expression', '')).strip()
        if expr.startswith('${') and expr.endswith('}'):
            expr = expr[2:-1]
        run.walk(program(expr), node, (name, fp, fp), rafilt, ar.get('name', ''))


def controls():
    """planted faults: each must land in the tier it belongs to"""
    failures = []
    schema = {'type': 'object', 'required': ['label'], 'properties': {
        'label': {'type': 'string', 'maxLength': 5},
        'color': {'type': 'string', 'enum': ['red', 'blue']},
        'sub': {'type': 'array', 'items': {'type': 'object', 'properties': {'kind': {'type': 'string', 'enum': ['a', 'b']}}}}}}
    cases = [
        ('a literal outside the list', '{ label: "x", color: "orange" }', '', 1, 'orange'),
        ('the same in an else branch', '{ label: "x", color: (if .a then "red" else "gold" end) }', '', 1, 'gold'),
        ('the same behind //', '{ label: "x", color: (.c // "gold") }', '', 1, 'gold'),
        ('a literal too long', '{ label: "toolong" }', '', 1, 'toolong'),
        ('an unknown key', '{ label: "x", colour: "red" }', '', 1, '(key)'),
        ('a missing required key', '{ color: "red" }', '', 1, '(missing)'),
        ('an object inside an array', '{ label: "x", sub: [ { kind: "z" } ] }', '', 1, 'z'),
        ('through a RESTAction path', '{ label: "x", color: .tone }', 'x: { tone: (if .a then "red" else "gold" end) }', 2, 'gold'),
    ]
    clean = [
        ('a value in range', '{ label: "x", color: (if .a == "gold" then "red" else "blue" end) }'),
        ('a comparison is not an output', '{ label: "x", color: (if .a == "gold" then "red" else "blue" end) }'),
        ('a merge is not whole', '{ color: "red" } + { label: "x" }'),
        ('a definition is not an output', 'def rows($a; $b): (.c // []) + (if .d then [ { color: "gold" } ] else [] end); { label: "x", color: "red" }'),
    ]
    for label, expr, filt, tier, want in cases:
        run = Run()
        run.walk(program(expr), schema, ('control', 'fp', 'fp'), '{ ' + filt + ' }' if filt else '', 'RA')
        hits = (run.tier1 if tier == 1 else run.tier2)
        other = (run.tier2 if tier == 1 else run.tier1)
        if not any(h[3] == want for h in hits) or any(h[3] == want for h in other):
            failures.append(f'control: {label} should be a tier {tier} finding for {want!r}, got tier1={run.tier1} tier2={run.tier2}')
    for label, expr in clean:
        run = Run()
        run.walk(tokens(expr), schema, ('control', 'fp', 'fp'), '', '')
        if run.tier1:
            failures.append(f'control: {label} should not be a finding, got {run.tier1}')
    return failures


def main(crds_dir, show):
    failures = controls()
    tmp = None
    if not crds_dir:
        tmp = tempfile.TemporaryDirectory()
        proc = subprocess.run(['helm', 'pull', 'oci://ghcr.io/krateo-platformops/charts/frontend-crds', '--untar', '-d', tmp.name], capture_output=True, text=True)
        if proc.returncode != 0:
            raise SystemExit(f'could not pull frontend-crds: {proc.stderr.strip()[:300]}')
        crds_dir = tmp.name
    crds = load_crds(crds_dir)
    docs = tbi.render_portal_and_pages()
    ras = {}
    for d in docs:
        if d.get('kind') == 'RESTAction':
            md = d['metadata']
            ras[(md.get('namespace'), md['name'])] = d
            ras.setdefault((None, md['name']), d)
    run = Run()
    widgets = 0
    for d in docs:
        if d.get('kind') in crds and str(d.get('apiVersion', '')).startswith('widgets.templates.krateo.io'):
            widgets += 1
            analyse(run, crds, d, ras)
    for f in sorted(set(run.tier1)):
        print('TIER 1', ' | '.join(map(str, f)))
        failures.append('tier 1')
    if run.compared == 0:
        failures.append('0 comparisons: nothing was read')
    for f in sorted(set(run.tier2)):
        print('tier 2 (read it)', ' | '.join(map(str, f)))
    if show:
        for u in sorted(set(run.unresolved)):
            print('unresolved', ' | '.join(map(str, u)))
    print(f'test-widget-closed-lists: {widgets} widgets, {run.compared} field x literal comparisons over {len(run.fields)} fields, '
          f'{len(set(run.tier1))} tier 1, {len(set(run.tier2))} tier 2 to read, {len(set(run.unresolved))} unresolved; {len(failures)} failure(s)')
    for f in failures:
        if f != 'tier 1':
            print('FAIL', f)
    if tmp:
        tmp.cleanup()
    return len(failures)


if __name__ == '__main__':
    crds = sys.argv[sys.argv.index('--crds') + 1] if '--crds' in sys.argv else None
    sys.exit(1 if main(crds, '--list' in sys.argv) else 0)
