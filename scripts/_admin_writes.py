"""The write set the portal's admin-facing pages offer, DERIVED from the rendered charts.

Companion of _admin_reads.py (same rendering). Used by scripts/derive-admin-writes.py (writes the
ClusterRole rules into helm/portal/templates/rbac.admins-write.yaml) and scripts/test-admins-write.py (the guard).

WHAT COUNTS. Every non-GET item of a widget's resourcesRefs / resourcesRefsTemplate (an action a person clicks)
and every non-GET RESTAction stage that is not a self-service review (selfsubjectaccessreviews is open to every
authenticated user). POST -> create, PUT -> update, PATCH -> patch, DELETE -> delete.

RESOLVING A KIND. A literal apiVersion/resource is read as written. A computed one (`${ .gvr.apiVersion }`) is
resolved from the literals the widget's apiRef RESTAction puts in that object (`gvr: { apiVersion: "...",
resource: "..." }`, or the formdef's `apiVersion, kind, resource` triple). Compositions are the one family
whose kind is a runtime CRD: any computed kind in an RA that names the composition.krateo.io group, plus the
widgets in COMPOSITION_WIDGETS, resolve to (composition.krateo.io, `*`).
A write whose kind cannot be resolved and is not in DATA_DRIVEN makes the derivation FAIL: a new action must be
placed on purpose, never dropped silently.

DATA_DRIVEN. The kind is chosen by the data at click time (the incident remediation's apply-target, the resource
page's clear-create-pending, the controller builder's configuration CR). Covering them needs `*`, so they are
deliberately NOT granted: the apiserver answers 403 and the portal shows the refused-action message.

SECRETS. `create` only (a Secret is written, never read back), and only where an action really creates one.
RBAC cannot name a Secret that does not exist yet, so a create rule has no resourceNames.
"""
import json
import re

import _admin_reads as ar

# EXEMPTIONS. A page may offer a write the admins-write ClusterRole deliberately does NOT grant, because another chart's RBAC grants it
# to a narrower set of people (the Access requests page's decision: identity-lifecycle's deciders Role). The widget says so itself:
#     krateo.io/admin-write-exempt: "decide-access-request"          # the resourcesRefs item id(s), comma-separated
#     krateo.io/admin-write-exempt-reason: "deciders only; granted by identity-lifecycle's identity-lifecycle-deciders Role"
# Narrow: only the named items of that widget, only with a non-empty reason; each is reported with the data-driven writes (not granted).
# An exemption with no reason, or naming an item the widget does not have, is a finding (BAD_EXEMPTIONS).
EXEMPT_ANN = 'krateo.io/admin-write-exempt'
EXEMPT_REASON_ANN = 'krateo.io/admin-write-exempt-reason'
BAD_EXEMPTIONS = []


def exemption_of(widget, item_ids):
    """-> ({exempt item ids}, reason, [problems]) for a widget whose resourcesRefs items carry `item_ids`."""
    ann = (widget.get('metadata') or {}).get('annotations') or {}
    ids = {x.strip() for x in str(ann.get(EXEMPT_ANN, '')).split(',') if x.strip()}
    reason = str(ann.get(EXEMPT_REASON_ANN, '')).strip()
    name = widget['metadata']['name']
    bad = []
    if ids and not reason:
        bad.append(f'{name}: {EXEMPT_ANN} without {EXEMPT_REASON_ANN}')
    bad += [f'{name}: exempts item {i}, which it does not have' for i in sorted(ids - set(item_ids))] if reason else []
    return (ids if reason else set()), reason, bad

VERB = {'POST': 'create', 'PUT': 'update', 'PATCH': 'patch', 'DELETE': 'delete'}
WRITE_VERBS = ['create', 'update', 'patch', 'delete']
COMPOSITION_GROUP = 'composition.krateo.io'
# Widgets whose target is a composition of a blueprint's generated kind although their RA does not name the group.
COMPOSITION_WIDGETS = {'review-open-pr-form'}
# (widget, item id) -> why no grant. Kept explicit so a new data-driven write is a decision, not an accident.
DATA_DRIVEN = {
    ('incident-rem-apply', 'apply-target-post'): 'incident remediation applies a patch to a kind the remediation names',
    ('incident-rem-apply', 'apply-target-put'): 'same',
    ('incident-rem-apply', 'apply-target-patch'): 'same',
    ('incident-rem-apply', 'apply-target-delete'): 'same',
    ('incident-rem-apply-stale-btn', 'apply-target-post'): 'the same Apply, drawn greyed while its patch is stale; it never fires',
    ('incident-rem-apply-stale-btn', 'apply-target-put'): 'the same Apply, drawn greyed while its patch is stale; it never fires',
    ('incident-rem-apply-stale-btn', 'apply-target-patch'): 'the same Apply, drawn greyed while its patch is stale; it never fires',
    ('incident-rem-apply-stale-btn', 'apply-target-delete'): 'the same Apply, drawn greyed while its patch is stale; it never fires',
    ('resource-detail-clear-create-pending', 'create-pending-target'): 'the stuck object is any kind the resource page shows',
    ('controller-configure', 'create-configuration'): 'the configuration CR kind comes from the chosen RestDefinition',
}
# Kinds whose cluster-wide write is far wider than any action here needs (delete or patch ANY ConfigMap or
# Deployment in kube-system): each is granted as a Role in the one namespace its actions use, never in the
# ClusterRole. An action on one of them with a computed namespace makes the derivation fail.
NAMESPACED_ONLY = {('', 'configmaps'), ('apps', 'deployments')}
# Kinds granted as a Role in the namespace the action names WHEN that namespace is a literal, and in the ClusterRole only when it is
# computed at click time (a decision made on purpose, listed in CLUSTER_WIDE_BECAUSE_DYNAMIC below).
# user-create writes its Secret in the release namespace (a literal): a Role. The controller builder's configuration form
# takes its namespace from the page's route (the RestDefinition's namespace), so it is not fixed and stays cluster-wide.
NAMESPACED_WHEN_FIXED = {('', 'secrets')}
CLUSTER_WIDE_BECAUSE_DYNAMIC = {('builders-page/controller-configure', '', 'secrets'): 'the namespace is the RestDefinition\'s, from the page route'}
# Writes whose right another chart already grants to the same group, where the thing they act on lives. Not rendered here.
# (where, group, resource) -> the chart and file that grants it.
GRANTED_ELSEWHERE = {
    ('reviews-page/reviews-run-now', 'batch', 'jobs'): 'nightly-review chart (krateo-platformops/nightly-review, helm/nightly-review/templates/rbac.yaml, Role <name>-run-now, in its own namespace)',
}
# Namespaces whose writes belong to someone else's per-person grant (the dashboard layout ConfigMap of the caller).
EXCLUDED_NAMESPACES = {'krateo-user-layouts': 'the per-person Role provisioned outside these charts'}
# A literal `name` that is a placeholder the frontend overwrites at click time, not a fixed object.
PLACEHOLDER_NAMES = {'select-a-draft'}
# Any `select-a-<thing>` is the same kind of sentinel (the table's static ref that the frontend overwrites with the clicked row's name): a rule that
# named it would refuse every real object (a 403 on Turn off / Turn on / Remove for an admin who is not cluster-admin).
PLACEHOLDER_PREFIX = 'select-a-'
# Namespaces a Role rendered by THIS chart may live in (the release namespace always exists). Any other namespace
# (krateo-preview) would fail the install if absent, so its writes are reported, not rendered. krateo-preview is
# owned by the frontend chart (previewSandbox.enabled), whose preview-sandbox-author Role already grants configmaps
# delete to its `authors` (default: Group admins), so the draft discard is covered there, in the namespace's owner.
OWNED_NAMESPACES = {'krateo-system'}
# A namespace owned by ANOTHER chart (the blueprint-rollout chart creates it): its Role is rendered only behind an opt-in value, because the
# install fails if the namespace is absent. namespace -> (the portal value that opts in, the name suffix of its Role).
OPT_IN_NAMESPACES = {'krateo-blueprint-records': ('adminWriteBlueprintRecords', 'blueprint-records')}
# Cluster-wide writes with a SWITCH OF THEIR OWN: derived from the pages like every other, but rendered as a ClusterRole of their
# own, only when the named value is true beside adminGroupWriteAccess. (group, resource) -> (value, suffix of the role's name).
SWITCHED = {('', 'namespaces'): ('adminCreateNamespaces', 'create-namespaces')}
SELF_REVIEWS = ('selfsubjectaccessreviews', 'selfsubjectrulesreviews', 'localsubjectaccessreviews')
PAIR = re.compile(r'apiVersion:\s*\\*"([^"\\]+)\\*"[^}]{0,160}?resource:\s*\\*"([^"\\]+)\\*"')


def _dyn(x):
    return '$' in str(x)


def _group(api_version):
    return api_version.split('/')[0] if '/' in api_version else ''


def _resolve(item, ra_text, key):
    """-> (group, resource) or None."""
    av, res = str(item.get('apiVersion') or ''), str(item.get('resource') or item.get('plural') or '')
    if not _dyn(av) and not _dyn(res):
        return _group(av), res
    pairs = [m for m in PAIR.finditer(ra_text or '')]
    if key:
        pairs = [m for m in pairs if key in ra_text[max(0, m.start() - 60):m.start()]]
    uniq = {(m.group(1), m.group(2)) for m in pairs}
    if len(uniq) == 1:
        a, r = next(iter(uniq))
        return _group(a), r
    if COMPOSITION_GROUP in (ra_text or ''):
        return COMPOSITION_GROUP, '*'
    return None


def _items(widget):
    out = []

    def walk(o):
        if isinstance(o, dict):
            if isinstance(o.get('verb'), str) and 'resource' in o or isinstance(o.get('verb'), str) and 'plural' in o:
                if o['verb'].upper() in VERB:
                    out.append(o)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    sp = widget.get('spec') or {}
    walk({k: sp[k] for k in ('resourcesRefs', 'resourcesRefsTemplate') if k in sp})
    return out


def derive(repo=ar.REPO):
    """-> (writes, uncovered, unresolved, actions, nswrites, excluded). writes: {(group, resource): {verb: set(names)|None}} where a verb maps to
    the set of literal names every use of it carries, or None when any use is unnamed. uncovered: [(page, widget,
    verb, why)]. unresolved: [(page, widget, id)]. actions: list of dicts for the inventory."""
    del BAD_EXEMPTIONS[:]
    ras, widgets = {}, []
    for chart in ar.charts():
        for d in ar.render(chart, repo):
            if d.get('kind') == 'RESTAction':
                ras[d['metadata']['name']] = (chart, d)
            elif isinstance(d.get('spec'), dict):
                widgets.append((chart, d))
    writes, uncovered, unresolved, actions = {}, [], [], []
    nswrites, excluded = {}, []

    def add(group, res, verb, name, where, ns=None):
        if (where, group, res) in GRANTED_ELSEWHERE:
            return
        if ns in EXCLUDED_NAMESPACES:
            excluded.append((where, ns))
            return
        if (group, res) in NAMESPACED_WHEN_FIXED and ns and not _dyn(ns):
            e = nswrites.setdefault(ns, {}).setdefault((group, res), {})
        elif (group, res) in NAMESPACED_WHEN_FIXED:
            if (where, group, res) not in CLUSTER_WIDE_BECAUSE_DYNAMIC:
                unresolved.append((where, 'namespace of a kind granted per namespace when fixed', res))
                return
            e = writes.setdefault((group, res), {})
        elif (group, res) in NAMESPACED_ONLY:
            if not ns or _dyn(ns):
                unresolved.append((where, 'namespace of a namespaced-only kind', res))
                return
            e = nswrites.setdefault(ns, {}).setdefault((group, res), {})
        else:
            e = writes.setdefault((group, res), {})
        n = name if name and not _dyn(name) and name not in PLACEHOLDER_NAMES and not str(name).startswith(PLACEHOLDER_PREFIX) and verb != 'create' else None
        if verb in e:
            e[verb] = None if (e[verb] is None or n is None) else e[verb] | {n}
        else:
            e[verb] = {n} if n else None
        actions.append((where, group, res, verb))

    for chart, w in widgets:
        wname = w['metadata']['name']
        ref = ((w['spec'].get('apiRef') or {}).get('name'))
        ra_text = json.dumps(ras[ref][1]['spec']) if ref in ras else ''
        items = _items(w)
        exempt, why, bad = exemption_of(w, [i.get('id') or '' for i in items])
        BAD_EXEMPTIONS.extend(bad)
        for it in items:
            verb = VERB[it['verb'].upper()]
            iid = it.get('id') or ''
            if iid in exempt:
                uncovered.append((chart, wname, verb, why))
                continue
            if (wname, iid) in DATA_DRIVEN:
                uncovered.append((chart, wname, verb, DATA_DRIVEN[(wname, iid)]))
                continue
            key = None
            m = re.match(r'\$\{\s*\.(\w+)\.(?:apiVersion|resource)', str(it.get('apiVersion') or ''))
            if m:
                key = m.group(1)
            r = _resolve(it, ra_text, key)
            if r is None and wname in COMPOSITION_WIDGETS:
                r = (COMPOSITION_GROUP, '*')
            if r is None:
                unresolved.append((chart, wname, iid))
                continue
            add(r[0], r[1], verb, it.get('name'), f'{chart}/{wname}', it.get('namespace'))
    for chart, (c, d) in ras.items():
        for st in (d['spec'].get('api') or []):
            if st.get('endpointRef') or (st.get('verb') or 'GET').upper() not in VERB:
                continue
            p = ar.parse(st.get('path'))
            if p is None or p[1] in SELF_REVIEWS:
                continue
            if '{}' in p[:2] or p[0] == '?':
                unresolved.append((c, d['metadata']['name'], st.get('name')))
                continue
            add(p[0], p[1], VERB[st['verb'].upper()], None, f'{c}/{d["metadata"]["name"]}/{st.get("name")}', p[2])
    return writes, uncovered, unresolved, actions, nswrites, excluded


def split_switched(writes):
    """(the writes adminGroupWriteAccess grants, {(group, resource): the writes behind a switch of their own})."""
    return ({k: v for k, v in writes.items() if k not in SWITCHED}, {k: {k: writes[k]} for k in SWITCHED if k in writes})


def rules(writes):
    """One rule per (apiGroup, verbs, resourceNames): resources sharing them are merged. A verb that every use
    names by literal (a PATCH of themes/app-theme) carries resourceNames; create never does."""
    buckets = {}
    for (g, res), vmap in sorted(writes.items()):
        by = {}
        for verb, names in vmap.items():
            by.setdefault(tuple(sorted(names)) if names else (), []).append(verb)
        for names, verbs in by.items():
            verbs = [v for v in WRITE_VERBS if v in verbs]
            buckets.setdefault((g, tuple(verbs), names), []).append(res)
    out = []
    for (g, verbs, names), res in sorted(buckets.items()):
        r = {'apiGroups': [g], 'resources': sorted(res)}
        if names:
            r['resourceNames'] = list(names)
        r['verbs'] = list(verbs)
        out.append(r)
    return out


def allows(rule_list, group, resource, verb, name=None):
    for r in rule_list:
        if group not in r.get('apiGroups', []) or verb not in r.get('verbs', []):
            continue
        if resource not in r.get('resources', []) and not ('*' in r.get('resources', []) and group == COMPOSITION_GROUP):
            continue
        rn = r.get('resourceNames')
        if rn and (name is None or name not in rn):
            continue
        return True
    return False


def missing(rule_list, writes):
    out = []
    for (g, res), vmap in sorted(writes.items()):
        for verb, names in sorted(vmap.items()):
            if names:
                out += [f'{verb} {g or "core"}/{res}/{n}' for n in sorted(names) if not allows(rule_list, g, res, verb, n)]
            elif not any(not r.get('resourceNames') and g in r['apiGroups'] and verb in r['verbs'] and res in r['resources']
                         for r in rule_list):
                out.append(f'{verb} {g or "core"}/{res}')
    return out
