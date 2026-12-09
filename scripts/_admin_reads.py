"""The read set the portal's admin-facing pages need, DERIVED from the rendered charts.

One definition, two users: scripts/derive-admin-reads.py (prints / writes the ClusterRole rules into
helm/portal/templates/rbac.admins-read.yaml) and scripts/test-admins-read.py (the guard that re-derives
the set and compares it with what the chart renders). Nothing here is a hand-kept list of resources.

WHAT COUNTS. Every RESTAction stage, in every chart under helm/ (builder-publish excluded: a blueprint
chart rendered with a composition's own values), that
  * is a GET (a POST stage is a write or a SubjectAccessReview create: never part of a READ grant), and
  * names no `endpointRef` (that endpoint's own credential dials it, the caller needs nothing).
A `userAccessFilter` stage IS counted: snowplow dials it with its own service account but narrows each item
by what the CALLER may read, so a caller with no grant sees an empty list ("0 of 0"), which is the symptom
this grant exists for.
Widget `resourcesRefs` GETs are not counted: they read the widget CRs in each page's own namespace, which
each page chart's own `admins-read-*-pages` Role already grants. Writes (POST/PATCH/DELETE actions) are not
read grants and are not counted.

DYNAMIC GVRs. A stage whose group or plural is a jq expression (`/apis/" + .group + "/" + .version + ...`)
is the generic resource browser / composition-resource listing: the kind is chosen by the data. No
enumerated read-only ClusterRole can cover it without `*`, and `*` includes Secrets. Those stages are
returned separately (DYNAMIC) and the grant deliberately does not cover them.

SECRETS. Excluded by construction; a stage that reads one is reported in SECRET_READS (lint-ra-secrets.py
is the gate that keeps that list empty).

EXEMPTIONS. A page may read a kind that is DELIBERATELY not in the admins-read ClusterRole because another chart's RBAC
grants it to a narrower set of people (the Access requests page: identity-lifecycle's deciders Role, never every admin,
because the requests hold personal data). The page says so on the RESTAction itself:

    krateo.io/admin-read-exempt: "identity.krateo.io/accessrequests"            # group/resource[, group/resource]
    krateo.io/admin-read-exempt-reason: "deciders only; granted by identity-lifecycle's identity-lifecycle-deciders Role"

Narrow by construction: only the named group/resource, only that RESTAction's stages, and only with a non-empty reason. Every
other stage of the same RESTAction, and every other RESTAction, is derived as before. An exemption that has no reason, or
that no stage of its RESTAction reads (stale), is a finding (BAD_EXEMPTIONS), so the list cannot rot into a blanket.
"""
import glob
import os
import re
import shutil
import subprocess
import tempfile

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NS = 'krateo-system'
READ_VERBS = ['get', 'list', 'watch']
# Flag states under which every stage is rendered (the same ones lint-caller-cluster-reads uses).
EXTRA_VALUES = {'portal': ['observability.snowplowSli=true', 'enableIncidentResponse=true'],
                'observability-page': ['observability.reconcileTracing=true'],
                # The Agent clients tab (its RESTAction reads agentclientrequests, a deciders-only read) exists only with the flag on: render it, so its exemption is
                # derived and tested, and a read added there without one fails here.
                'access-requests-page': ['agentClients.enabled=true']}
EXCLUDED_CHARTS = ('builder-publish',)


def charts():
    return sorted(os.path.basename(os.path.dirname(p))
                  for p in glob.glob(os.path.join(REPO, 'helm', '*', 'Chart.yaml'))
                  if os.path.basename(os.path.dirname(p)) not in EXCLUDED_CHARTS)


def render(chart, repo=REPO, extra=()):
    d = tempfile.mkdtemp()
    try:
        dst = os.path.join(d, 'c')
        shutil.copytree(os.path.join(repo, 'helm', chart), dst)
        cy = os.path.join(dst, 'Chart.yaml')
        txt = open(cy).read().replace('CHART_VERSION', '0.0.0').replace('APP_VERSION', '0.0.0')
        open(cy, 'w').write(txt)
        cmd = ['helm', 'template', 'x', dst, '--namespace', NS]
        for v in list(EXTRA_VALUES.get(chart, [])) + list(extra):
            cmd += ['--set', v]
        out = subprocess.run(cmd, capture_output=True, text=True)
        if out.returncode:
            raise SystemExit(f'helm template {chart} failed:\n{out.stderr[-2000:]}')
        return [x for x in yaml.safe_load_all(out.stdout) if x]
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _terms(expr):
    """Split a jq expression on its top-level `+` (outside quotes and brackets)."""
    out, cur, depth, q, i = [], '', 0, False, 0
    while i < len(expr):
        c = expr[i]
        if q:
            cur += c
            if c == '\\':
                cur += expr[i + 1]
                i += 1
            elif c == '"':
                q = False
        elif c == '"':
            q = True
            cur += c
        elif c in '([{':
            depth += 1
            cur += c
        elif c in ')]}':
            depth -= 1
            cur += c
        elif c == '+' and depth == 0:
            out.append(cur.strip())
            cur = ''
        else:
            cur += c
        i += 1
    out.append(cur.strip())
    return out


def skeleton(path):
    """A stage path as a string with every non-literal piece replaced by `{}`."""
    path = (path or '').strip()
    if path.startswith('${'):
        expr = path[2:].rstrip()
        expr = expr[:-1] if expr.endswith('}') else expr
        parts = []
        for t in _terms(expr):
            m = re.fullmatch(r'"((?:[^"\\]|\\.)*)"', t)
            parts.append(re.sub(r'\\\([^)]*\)', '{}', m.group(1)) if m else '{}')
        path = ''.join(parts)
        if path.startswith('{}') or path.replace('{}', '') == '':
            return '/{}'              # the whole path is computed (generic discovery)
    return path.split('?')[0]


def parse(path):
    """-> (group, resource, namespace, name) with None for the unknown / absent parts, or None if the path is
    not a resource read (discovery, `/apis`, `/apis/g/v`)."""
    s = skeleton(path)
    parts = [p for p in s.split('/') if p != '']
    if not parts:
        return None
    if parts[0] == 'api':
        group, rest = '', parts[2:]
        if len(parts) < 2:
            return None
    elif parts[0] == 'apis':
        if len(parts) < 3:
            return None
        group, rest = parts[1], parts[3:]
    else:
        return ('?', '?', '?', '?')
    ns = None
    if rest and rest[0] == 'namespaces' and len(rest) >= 3:
        ns, rest = rest[1], rest[2:]
    if not rest:
        return None
    res = rest[0]
    name = rest[1] if len(rest) > 1 else None
    if rest[0] == 'namespaces' and ns is None:     # /api/v1/namespaces[/<name>]
        res, name = 'namespaces', (rest[1] if len(rest) > 1 else None)
    if len(rest) > 2:
        res = res + '/' + rest[2]                  # subresource
    return (group, res, ns, name)


EXEMPT_ANN = 'krateo.io/admin-read-exempt'
EXEMPT_REASON_ANN = 'krateo.io/admin-read-exempt-reason'


def exemption_of(doc):
    """-> ({(group, resource)}, reason) a RESTAction declares; group '' is the core group."""
    ann = (doc.get('metadata') or {}).get('annotations') or {}
    names = {tuple((x.strip().split('/', 1) + [''])[:2]) for x in str(ann.get(EXEMPT_ANN, '')).split(',') if x.strip()}
    return names, str(ann.get(EXEMPT_REASON_ANN, '')).strip()


def derive_docs(docs):
    """-> (reads, dynamic, secret_reads, exempted, bad_exemptions) over rendered documents.
    reads: {(group, resource): {'named': set of literal names, 'whole': bool}}
           whole = at least one stage reads the collection (or a name that is computed).
    dynamic: [(ra, stage, path)]   secret_reads: [(ra, stage, path)]
    exempted: [(ra, group, resource, reason)] reads left out by a declared exemption
    bad_exemptions: [str] an exemption with no reason, or that nothing in its RESTAction reads."""
    reads, dynamic, secret_reads, exempted, bad = {}, [], [], [], []
    for d in docs:
        if d.get('kind') != 'RESTAction':
            continue
        ra = d['metadata']['name']
        ex, reason = exemption_of(d)
        if ex and not reason:
            bad.append(f'{ra}: {EXEMPT_ANN} without {EXEMPT_REASON_ANN}')
        hit = set()
        for st in (d.get('spec') or {}).get('api') or []:
            if st.get('endpointRef'):
                continue
            if (st.get('verb') or 'GET').upper() != 'GET':
                continue
            p = parse(st.get('path'))
            if p is None:
                continue
            g, res, ns, name = p
            if g not in ('', '{}', '?') and res == '{}':
                res = '*'          # a Krateo-owned group whose plural is chosen by the data (compositions)
            if '{}' in (g, res) or g == '?' or res == '?':
                dynamic.append((ra, st.get('name'), (st.get('path') or '')[:90]))
                continue
            if res.split('/')[0] == 'secrets' and g == '':
                secret_reads.append((ra, st.get('name'), st.get('path')))
                continue
            if (g, res) in ex and reason:
                hit.add((g, res))
                exempted.append((ra, g, res, reason))
                continue
            e = reads.setdefault((g, res), {'named': set(), 'whole': False})
            if name and '{}' not in name:
                e['named'].add(name)
            else:
                e['whole'] = True
        for g, res in sorted(ex - hit):
            if reason:
                bad.append(f'{ra}: exempts {g}/{res}, which none of its stages reads')
    return reads, dynamic, secret_reads, sorted(set(exempted)), bad


def finish(reads):
    # REQUIRED, not only derived: the platform-admin gate asks "may list composition.krateo.io `*` at cluster
    # scope" (the literal RBAC wildcard), and composition kinds are CRDs created at runtime, so the rule must
    # exist even on a platform whose stages happen not to name a composition plural.
    reads.setdefault(('composition.krateo.io', '*'), {'named': set(), 'whole': True})['whole'] = True
    return reads


# What the last derive() left out by exemption, and what it found wrong with the exemptions (read by test-admins-read).
EXEMPTED = []
BAD_EXEMPTIONS = []


def derive(repo=REPO):
    """-> (reads, dynamic, secret_reads) over every chart's render; see derive_docs."""
    docs = [d for chart in charts() for d in render(chart, repo)]
    reads, dynamic, secret_reads, exempted, bad = derive_docs(docs)
    EXEMPTED[:] = exempted
    BAD_EXEMPTIONS[:] = bad
    return finish(reads), sorted(set(dynamic)), secret_reads


def rules(reads):
    """The ClusterRole rules for `reads`: one rule per apiGroup, the resources it needs, verbs get/list/watch.
    A resource every stage reads BY LITERAL NAME gets `resourceNames` in a rule of its own, so a name-only
    read never becomes a read of the whole kind."""
    whole, named = {}, {}
    for (g, res), e in sorted(reads.items()):
        if e['whole']:
            whole.setdefault(g, []).append(res)
        else:
            named.setdefault((g, tuple(sorted(e['named']))), []).append(res)
    out = []
    for g in sorted(whole):
        out.append({'apiGroups': [g], 'resources': sorted(whole[g]), 'verbs': list(READ_VERBS)})
    for (g, names), res in sorted(named.items()):
        out.append({'apiGroups': [g], 'resources': sorted(res), 'resourceNames': list(names),
                    'verbs': list(READ_VERBS)})
    return out


def allows(rule_list, group, resource, name=None, verb='get'):
    for r in rule_list:
        if group not in r.get('apiGroups', []) and '*' not in r.get('apiGroups', []):
            continue
        if resource not in r.get('resources', []) and '*' not in r.get('resources', []):
            continue
        if verb not in r.get('verbs', []) and '*' not in r.get('verbs', []):
            continue
        rn = r.get('resourceNames')
        if rn and (name is None or name not in rn):
            continue
        return True
    return False


def missing(rule_list, reads):
    """Every derived read the rendered rules do not allow, as strings. A whole-kind read is only satisfied by a
    rule WITHOUT resourceNames (a name-restricted rule does not let you list)."""
    out = []
    for (g, res), e in sorted(reads.items()):
        for verb in READ_VERBS:
            if e['whole']:
                ok = any(not r.get('resourceNames') and verb in r.get('verbs', []) and res in r.get('resources', [])
                         and g in r.get('apiGroups', []) for r in rule_list)
                if not ok:
                    out.append(f'{verb} {g or "core"}/{res}')
            for n in sorted(e['named']):
                if not allows(rule_list, g, res, n, verb):
                    out.append(f'{verb} {g or "core"}/{res}/{n}')
    return out
