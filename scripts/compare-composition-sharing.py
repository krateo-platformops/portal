#!/usr/bin/env python3
"""compare-composition-sharing: a person with NO shared composition gets the same pages as before the sharing.

Usage: compare-composition-sharing.py BASE_REF   (the commit before the sharing, e.g. origin/main at the time of the change; a ref `git archive` can read)

It renders every chart that lists compositions (portal, dashboard-page, resources-page, search-page, compositions-page, blueprints-page, clusters-page,
observability-page) at BASE_REF and at the working tree, and compares every object by kind and name:
  - the widgets, forms and every other object must be IDENTICAL (the texts, the layout, the keys);
  - a RESTAction must be identical once what the sharing adds is taken out: the shared stages (sharedVersions, sharedKinds, sharedCompositions, foundShared,
    the twins, openapi), the merged rows put back to the list's own (`(.allCompositions // [])`, `.found`, the twins' merge), the uid the twins key on, and
    what waited on `foundShared` waiting on `found` again.
With nothing shared, each shared read answers an empty list, so the merged rows ARE the list's rows (test-composition-sharing.py runs that merge), and the
filter text is otherwise the same: the answer, the counts and the texts are the same. This is a render comparison, not a run against a cluster.
Exit code: 0 identical, 1 differences (printed), 2 usage.
"""
import difflib, importlib.util, json, os, re, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
if len(sys.argv) != 2:
    print(__doc__); sys.exit(2)
BASE = sys.argv[1]
_s = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_s); _s.loader.exec_module(tbi)

CHARTS = ['portal', 'dashboard-page', 'resources-page', 'search-page', 'compositions-page', 'blueprints-page', 'clusters-page', 'observability-page']
ADDED_STAGES = {'sharedVersions', 'sharedKinds', 'sharedCompositions', 'foundShared', 'compsShared', 'peerCompsShared', 'compositionsShared', 'openapi'}
TWINS = [  # what the filters read before (base), the twin's rows, the key the merge is made on
    ('(.comps.items // [])', '(.compsShared.items // [])', '.metadata.uid'),
    ('(.peerComps | if type == "array" then flatten else [] end)', '(.peerCompsShared | if type == "array" then flatten else [] end)', '.uid'),
    ('(.compositions | lst | flatten)', '(.compositionsShared | lst | flatten)', '(.kind + "/" + .ns + "/" + .name)'),
    ('(.compositions // [] | if type == "array" then flatten else [] end)', '(.compositionsShared // [] | if type == "array" then flatten else [] end)', '.uid'),
]
def twin_merge(base, shared, key):
    return f'(({base}) as $a | $a + [ ({shared})[] | select(({key}) as $k | ([ $a[] | {key} ] | index($k) | not)) ])'
def template_line(path, define):
    src = open(os.path.join(REPO, path)).read()
    m = re.search(r'define "' + re.escape(define) + r'" -\}\}\n(.*?)\n\{\{- end -\}\}', src, re.S)
    return m.group(1)
# the merged rows of compositionRows, with the stage name as a group; the found rows
_cr = [l for l in template_line('helm/portal/templates/_composition-stages.tpl', 'portal.compositionRows').split('\n') if l.startswith('((.{{ $listed }}')][0]
ROWS_RE = re.compile(re.escape(_cr).replace(re.escape('{{ $listed }}'), r'(\w+)'))
FOUND_ROWS = template_line('helm/portal/templates/_composition-pick.tpl', 'compositions.foundRows')
# the errors of the discovery reads, carried only when nothing is listed (portal.sharedReadErrors); with nothing shared the discovery answers and the list is empty: no error
try:
    SHARED_ERR = template_line('helm/portal/templates/_composition-stages.tpl', 'portal.sharedReadErrors')
except AttributeError:  # retired: portal.compositionsRead (_compositions-read.tpl) is the one value every page reads; this tool compares a BASE_REF from before it
    SHARED_ERR = None
UID = ', uid: (.metadata.uid // "")'
# TWO KNOWN, NAMED DELTAS in composition-editdef, normalised here and printed at the end, because they are behaviour, not text: the plural of the kind is also looked for in the kind the
# link names, and the form's schema falls back to the apiserver's OpenAPI. Both act only where nothing else answered (no definition names the kind; no ConfigMap schema came).
CRD_NEW = '| ([ ((.crds[]?), (.namedkind[]?)) | select((try (.group == ($av | split("/")[0]) and .kind == $d.kind) catch false)) ][0] // {}) as $crd'
CRD_OLD = '| ([ .crds[]? | select((try (.group == ($av | split("/")[0]) and .kind == $d.kind) catch false)) ][0] // {}) as $crd'
PARSED_RE = re.compile(r'# No ConfigMap \(a person who may only get this one composition\).*?else \{\} end\) as \$parsed', re.S)
PARSED_OLD = '| (if $raw == null then {} else (try ($raw | fromjson | walk(if type == "number" then . + 0 else . end)) catch {}) end) as $parsed'
normalised = set()

SHARED_ERR_RE = re.compile(r'(?: \+ )?\(if \(\(\(.*?\) \| if type == "array" then \. else \[\] end\) \| length\) == 0 then \(\[ \(\.sharedVersionsError // empty\), \(\.sharedKindsError // empty\) \] \| map\(select\(\. != null and \. != \[\] and \. != ""\)\)\) else \[\] end\)', re.S)
def back(o):
    if isinstance(o, str):
        o = ROWS_RE.sub(lambda m: f'(.{m.group(1)} // [])', o)
        o = o.replace(FOUND_ROWS, '.found')
        for b, sh, k in TWINS:
            o = o.replace(twin_merge(b, sh, k), b)
        if CRD_NEW in o:
            o = o.replace(CRD_NEW, CRD_OLD); normalised.add('composition-editdef: the kind named by the link is also searched for the plural')
        if PARSED_RE.search(o):
            o = PARSED_RE.sub(lambda m: PARSED_OLD, o); normalised.add('composition-editdef: the form schema falls back to the OpenAPI document when no ConfigMap schema came')
        o = SHARED_ERR_RE.sub('', o)
        o = o.replace('(([.crdsError, .allCompositionsError]) | map(', '([.crdsError, .allCompositionsError] | map(')
        o = o.replace('((((.allCompositionsError // []) | length) > 0 or ( | length) > 0) and', '(((.allCompositionsError // []) | length) > 0 and')
        return o.replace(UID, '')
    if isinstance(o, list):
        return [back(x) for x in o if not (isinstance(x, dict) and x.get('name') in ADDED_STAGES and 'path' in x)]
    if isinstance(o, dict):
        d = {k: back(v) for k, v in o.items()}
        if d.get('name') == 'foundShared' and 'path' not in d:
            d['name'] = 'found'
        return d
    return o

def render_all(root):
    out = {}
    for c in CHARTS:
        sets = ['namespace=krateo-composition'] if c == 'compositions-page' else []
        for d in tbi.render(os.path.join(root, 'helm', c), sets):
            if d.get('kind') == 'Secret':
                continue  # random values (a generated password) differ between any two renders
            out[(c, d.get('kind'), (d.get('metadata') or {}).get('name'))] = d
    return out

with tempfile.TemporaryDirectory() as tmp:
    arch = subprocess.run(['git', '-C', REPO, 'archive', BASE, 'helm'], capture_output=True, check=True).stdout
    subprocess.run(['tar', '-x', '-C', tmp], input=arch, check=True)
    old, new = render_all(tmp), render_all(REPO)

problems = []
for k in sorted(set(old) | set(new), key=str):
    if k not in new:
        problems.append(f'{k}: only at {BASE}'); continue
    if k not in old:
        problems.append(f'{k}: new object'); continue
    a, b = json.dumps(old[k], indent=1, sort_keys=True), json.dumps(back(new[k]) if k[1] == 'RESTAction' else new[k], indent=1, sort_keys=True)
    if a != b:
        ctx = []
        for la, lb in zip(a.split('\n'), b.split('\n')):
            if la != lb:
                i = next((n for n, (x, y) in enumerate(zip(la, lb)) if x != y), min(len(la), len(lb)))
                ctx.append(f'first difference at char {i} (base {len(la)} chars, now {len(lb)}):\n      base: ...{la[max(0, i - 100):i + 160]}\n      now:  ...{lb[max(0, i - 100):i + 160]}')
        if len(a.split('\n')) != len(b.split('\n')):
            ctx.append(f'{len(a.split(chr(10)))} lines at base, {len(b.split(chr(10)))} now')
        problems.append(f'{k}: differs\n    ' + '\n    '.join(ctx[:6]))
print(f'compared {len(old)} objects at {BASE} with {len(new)} now')
for p in problems:
    print('DIFF', p)
for n in sorted(normalised):
    print('NORMALISED (behaviour that acts only where nothing else answered):', n)
print('identical for a person with nothing shared (render comparison)' if not problems else f'{len(problems)} object(s) differ')
sys.exit(1 if problems else 0)
