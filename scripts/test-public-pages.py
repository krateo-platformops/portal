#!/usr/bin/env python3
"""
test-public-pages — the public pages publish exactly what they show, to the public identity only.

WHAT IT GUARDS. helm/public-pages serves /public/request-access and
/public/request-access-confirm to visitors who are not signed in. snowplow serves a token-less
request as the user `krateo:public` (snowplow#1334) and decides what it may read by RBAC alone, so
the chart's one Role IS the definition of what is public. Rendered from the chart:

  1. The Role's resourceNames equal, EXACTLY, the set of objects reachable from the two page roots
     (page-request-access, page-request-access-confirm) through resourcesRefs and apiRef: a name
     missing is a widget that 403s for every visitor, an extra one is an object published for no
     reason. Every rule is `get` with resourceNames; nothing is listable, watchable or writable.
     Every ref resolves to an object the chart renders, in the chart's namespace. A templated ref
     (resourcesRefsTemplate) or a RESTAction cannot be enumerated from the chart, so either one is
     a finding until this test learns to enumerate it.
  2. ITS OWN CONTROL, run every time: the same comparison over the Role with one name removed, and
     with one name added, must each report a finding. A comparison that cannot fail proves nothing.
  3. The Role is bound to the USER krateo:public and to nothing else — never the group
     system:unauthenticated (also what an anonymous apiserver caller is) — and the chart renders no
     ClusterRole or ClusterRoleBinding.
  4. The roots: page-<slug> names, `krateo.io/fragment-keys: "s,t"` on the confirm root only, and
     NO `krateo.io/nav-*` annotation on any object: these are public routes, not sidebar entries.
  5. The namespace: created by the chart, NOT kept (it holds no data), and every object lives in it
     — also when `namespace` is overridden.
  6. The forms post only to identity-lifecycle's three intake paths, with no snowplow write
     (`actions`/`submitActionId`), and send only fragment keys the root declares.
  7. Every intake answer is mapped (README @66b93b8), `retry` falling to `otherwise` by design, and
     the approved copy added to mockup v3 is present verbatim.
  8. The country select: the complete ISO 3166-1 alpha-2 set (249 codes, Norway included — a bare
     NO is YAML false), `enum` and `oneOf` naming the same codes; cross-checked against pycountry
     wherever it is installed.
  9. The per-installation legal copy comes from values.
  With --crds DIR (an unpacked frontend-crds chart) every rendered widget is validated against its
  CRD, after checking that the validator refuses an undeclared key.

Usage: test-public-pages.py [--crds DIR]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds',))
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHART_DIR = os.path.join(REPO, 'helm', 'public-pages')
WIDGET_GROUP = 'widgets.templates.krateo.io'
PUBLIC_USER = 'krateo:public'
ROOTS = ('page-request-access', 'page-request-access-confirm')
INTAKE = '/request-access/api/v1/'
DEFAULT_NS = 'krateo-public'


def render(*sets):
    """The chart's rendered objects, with the release placeholders substituted."""
    work = tempfile.mkdtemp()
    try:
        dst = os.path.join(work, 'public-pages')
        shutil.copytree(CHART_DIR, dst)
        meta = os.path.join(dst, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        open(meta, 'w', encoding='utf-8').write(text.replace('CHART_VERSION', '0.0.0').replace('APP_VERSION', '0.0.0'))
        cmd = ['helm', 'template', 'x', dst, '--namespace', 'krateo-system']
        for s in sets:
            cmd += ['--set', s]
        out = subprocess.run(cmd, capture_output=True, text=True)
        if out.returncode:
            raise RuntimeError(f'helm template failed: {out.stderr.strip()[-800:]}')
        return [d for d in yaml.safe_load_all(out.stdout) if d]
    finally:
        shutil.rmtree(work, ignore_errors=True)


def group_of(api_version):
    return api_version.split('/')[0] if '/' in api_version else ''


def plural_of(doc):
    """The plural a ref names this object by: lower-case kind + the CRD's plural rule. Widget kinds
    are checked against their CRD's real plural with --crds; here every kind the chart renders is
    listed, so a new kind fails loudly instead of being guessed."""
    return {'Flex': 'flexes', 'Card': 'cards', 'Form': 'forms', 'Markdown': 'markdowns', 'Steps': 'steps',
            'RESTAction': 'restactions'}[doc['kind']]


class Chart:
    def __init__(self, docs):
        self.docs = docs
        self.by_key = {}
        for d in docs:
            if d['kind'] in ('Namespace', 'Role', 'RoleBinding', 'ClusterRole', 'ClusterRoleBinding'):
                continue
            key = (group_of(d['apiVersion']), plural_of(d), d['metadata'].get('namespace'), d['metadata']['name'])
            self.by_key[key] = d

    def kind(self, kind):
        return [d for d in self.docs if d['kind'] == kind]

    def get(self, kind, name):
        hits = [d for d in self.docs if d['kind'] == kind and d['metadata']['name'] == name]
        if len(hits) != 1:
            raise LookupError(f'{kind}/{name}: rendered {len(hits)} times')
        return hits[0]


def reachable(chart, ns):
    """(group, resource, name) of every object the roots reach, and the problems met on the way."""
    seen, problems = set(), []
    stack = []
    for root in ROOTS:
        stack.append((WIDGET_GROUP, 'flexes', ns, root, f'root {root}'))
    while stack:
        grp, res, rns, name, via = stack.pop()
        if rns != ns:
            problems.append(f'{via} -> {res}/{name} is in namespace {rns!r}, not the chart\'s {ns!r}')
            continue
        key = (grp, res, rns, name)
        if (grp, res, name) in seen:
            continue
        doc = chart.by_key.get(key)
        if doc is None:
            problems.append(f'{via} -> {res}/{name}: no such object is rendered (a dangling ref)')
            continue
        seen.add((grp, res, name))
        spec = doc.get('spec') or {}
        if spec.get('resourcesRefsTemplate'):
            problems.append(f'{res}/{name} has a resourcesRefsTemplate: its refs are made at request time, '
                            f'so the grant cannot be checked from the chart')
        if doc['kind'] == 'RESTAction':
            problems.append(f'restactions/{name} is reached: what its steps read must be granted too, and '
                            f'this test does not enumerate RESTAction reads yet — extend it')
        for ref in (spec.get('resourcesRefs') or {}).get('items') or []:
            stack.append((group_of(ref.get('apiVersion', '')), ref.get('resource'), ref.get('namespace'),
                          ref.get('name'), f'{res}/{name}'))
        api_ref = spec.get('apiRef')
        if api_ref:
            stack.append(('templates.krateo.io', 'restactions', api_ref.get('namespace'), api_ref.get('name'),
                          f'{res}/{name} apiRef'))
    return seen, problems


def granted(role):
    """(group, resource, name) the Role grants, and the rules that grant more than `get` by name."""
    names, problems = set(), []
    for i, rule in enumerate(role.get('rules') or []):
        if rule.get('verbs') != ['get']:
            problems.append(f'rule {i}: verbs {rule.get("verbs")}, want exactly [get]')
        if not rule.get('resourceNames'):
            problems.append(f'rule {i}: no resourceNames — it grants every object of {rule.get("resources")}')
        if '*' in (rule.get('resources') or []) or '*' in (rule.get('apiGroups') or []):
            problems.append(f'rule {i}: a wildcard')
        for grp in rule.get('apiGroups') or []:
            for res in rule.get('resources') or []:
                for name in rule.get('resourceNames') or []:
                    names.add((grp, res, name))
    return names, problems


def compare(grant, reach):
    missing = sorted(reach - grant)
    extra = sorted(grant - reach)
    return ([f'reached but NOT granted (403 for every visitor): {"/".join(m[1:])}' for m in missing]
            + [f'granted but NOT reached (published for nothing): {"/".join(e[1:])}' for e in extra])


def the_role(chart):
    roles = chart.kind('Role')
    if len(roles) != 1:
        raise LookupError(f'{len(roles)} Roles rendered, want exactly one: the public identity\'s')
    return roles[0]


# ---------------------------------------------------------------------------------------------- #

def check_rbac_is_exactly_what_the_roots_reach(chart):
    f = []
    reach, problems = reachable(chart, DEFAULT_NS)
    f += problems
    grant, rule_problems = granted(the_role(chart))
    f += rule_problems
    f += compare(grant, reach)
    # Every object the chart renders is reached: a widget nothing shows is dead weight, and one the
    # Role grants is a publication nobody reviewed.
    for (grp, res, _, name) in chart.by_key:
        if (grp, res, name) not in reach:
            f.append(f'{res}/{name} is rendered but no root reaches it')
    print(f'        reached from the roots: {sorted("/".join(x[1:]) for x in reach)}')
    print(f'        granted by the Role:    {sorted("/".join(x[1:]) for x in grant)}')
    return f


def check_the_comparison_fails_on_a_mutation(chart):
    """The control: one name removed, one name added, each must be reported."""
    f = []
    reach, _ = reachable(chart, DEFAULT_NS)
    grant, _ = granted(the_role(chart))
    if compare(grant, reach):
        return ['the unmutated Role already disagrees; the control is meaningless until check 1 passes']
    for removed in sorted(grant):
        out = compare(grant - {removed}, reach)
        if out != [f'reached but NOT granted (403 for every visitor): {"/".join(removed[1:])}']:
            f.append(f'removing {removed} was not reported as exactly one missing name: {out}')
    bogus = (WIDGET_GROUP, 'forms', 'not-a-page-widget')
    out = compare(grant | {bogus}, reach)
    if out != ['granted but NOT reached (published for nothing): forms/not-a-page-widget']:
        f.append(f'adding {bogus} was not reported as exactly one extra name: {out}')
    # The same through the Role object, so the rule parsing is in the loop too.
    role = json.loads(json.dumps(the_role(chart)))
    role['rules'][0]['resourceNames'] = role['rules'][0]['resourceNames'][1:]
    if not compare(granted(role)[0], reach):
        f.append('a Role with its first resourceName dropped compared equal')
    role = json.loads(json.dumps(the_role(chart)))
    role['rules'][0]['resourceNames'].append('page-not-public')
    if not compare(granted(role)[0], reach):
        f.append('a Role with an extra resourceName compared equal')
    role = json.loads(json.dumps(the_role(chart)))
    role['rules'][0]['verbs'] = ['get', 'list']
    if not granted(role)[1]:
        f.append('a rule granting list was not reported')
    return f


def check_bound_to_the_public_user_only(chart):
    f = []
    role = the_role(chart)
    bindings = chart.kind('RoleBinding')
    if len(bindings) != 1:
        return [f'{len(bindings)} RoleBindings rendered, want exactly one']
    b = bindings[0]
    want_subjects = [{'kind': 'User', 'name': PUBLIC_USER, 'apiGroup': 'rbac.authorization.k8s.io'}]
    if b.get('subjects') != want_subjects:
        f.append(f'subjects {b.get("subjects")}, want exactly {want_subjects}')
    if b.get('roleRef') != {'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'Role', 'name': role['metadata']['name']}:
        f.append(f'roleRef {b.get("roleRef")} is not the Role {role["metadata"]["name"]}')
    for d in chart.docs:
        for s in d.get('subjects') or []:
            if s.get('kind') == 'Group':
                f.append(f'{d["kind"]}/{d["metadata"]["name"]} binds the group {s.get("name")}')
    for kind in ('ClusterRole', 'ClusterRoleBinding'):
        if chart.kind(kind):
            f.append(f'a {kind} is rendered; public pages are granted in their namespace only')
    return f


def check_roots_are_public_routes_not_nav_entries(chart):
    f = []
    fragment = {}
    for root in ROOTS:
        ann = chart.get('Flex', root)['metadata'].get('annotations') or {}
        fragment[root] = ann.get('krateo.io/fragment-keys')
    if fragment != {'page-request-access': None, 'page-request-access-confirm': 's,t'}:
        f.append(f'fragment-keys {fragment}, want only the confirm root, with "s,t"')
    for d in chart.docs:
        nav = [k for k in (d['metadata'].get('annotations') or {}) if k.startswith('krateo.io/nav-')]
        if nav:
            f.append(f'{d["kind"]}/{d["metadata"]["name"]} carries {nav}: it would enter the signed-in sidebar')
    return f


def check_namespace_created_not_kept_and_holds_everything(_chart):
    f = []
    for ns, sets in ((DEFAULT_NS, ()), ('public-elsewhere', ('namespace=public-elsewhere',))):
        docs = render(*sets)
        nss = [d for d in docs if d['kind'] == 'Namespace']
        if [d['metadata']['name'] for d in nss] != [ns]:
            f.append(f'namespace={ns}: the chart creates {[d["metadata"]["name"] for d in nss]}, want [{ns}]')
        for d in nss:
            if 'helm.sh/resource-policy' in (d['metadata'].get('annotations') or {}):
                f.append(f'{ns}: carries helm.sh/resource-policy, but it holds no data')
        for d in docs:
            if d['kind'] != 'Namespace' and d['metadata'].get('namespace') != ns:
                f.append(f'namespace={ns}: {d["kind"]}/{d["metadata"]["name"]} renders into {d["metadata"].get("namespace")!r}')
        moved = Chart(docs)
        reach, problems = reachable(moved, ns)
        f += [f'namespace={ns}: {p}' for p in problems]
        f += [f'namespace={ns}: {p}' for p in compare(granted(the_role(moved))[0], reach)]
    return f


def forms(chart):
    return {d['metadata']['name']: d['spec']['widgetData'] for d in chart.kind('Form')}


def check_forms_post_only_to_the_intake(chart):
    f = []
    want = {'request-access': {'submit': INTAKE + 'requests', 'checks': [], 'extras': None, 'root': 'page-request-access'},
            'request-access-confirm': {'submit': INTAKE + 'confirmations', 'checks': [INTAKE + 'username-checks'],
                                       'extras': {'submission': 's', 'token': 't'}, 'root': 'page-request-access-confirm'},
            'request-access-resend': {'submit': INTAKE + 'resend', 'checks': [], 'extras': None, 'root': 'page-request-access-confirm'},
            'request-access-resend-sent': {'submit': INTAKE + 'resend', 'checks': [], 'extras': None, 'root': 'page-request-access'}}
    got = forms(chart)
    if sorted(got) != sorted(want):
        return [f'forms {sorted(got)}, want {sorted(want)}']
    for name, w in want.items():
        wd = got[name]
        for key in ('actions', 'submitActionId', 'submitActionSelector', 'draftActionId'):
            if key in wd:
                f.append(f'{name}: has `{key}` — a snowplow write; these forms post to the intake only')
        if (wd.get('submitPost') or {}).get('path') != w['submit']:
            f.append(f'{name}: submitPost.path {(wd.get("submitPost") or {}).get("path")!r}, want {w["submit"]!r}')
        checks = [c.get('path') for c in wd.get('fieldChecks') or []]
        if checks != w['checks']:
            f.append(f'{name}: fieldChecks paths {checks}, want {w["checks"]}')
        declared = set(((chart.get('Flex', w['root'])['metadata'].get('annotations') or {})
                        .get('krateo.io/fragment-keys') or '').split(',')) - {''}
        for where, extras in [('submitPost', (wd.get('submitPost') or {}).get('bodyExtras'))] + \
                             [(f'fieldChecks[{c.get("name")}]', c.get('bodyExtras')) for c in wd.get('fieldChecks') or []]:
            if extras != w['extras']:
                f.append(f'{name} {where}: bodyExtras {extras}, want {w["extras"]}')
            undeclared = set((extras or {}).values()) - declared
            if undeclared:
                f.append(f'{name} {where}: sends fragment keys {sorted(undeclared)} its root does not declare')
    return f


def whens(entries):
    out = []
    for e in entries:
        w = e.get('when') or {}
        if w.get('bodyField'):
            out += [f'{s}:{v}' for s in w.get('status') or ['*'] for v in w.get('equals') or []]
        else:
            out += [str(s) for s in w.get('status') or ['*']]
    return out


SUBMIT_LIMIT = {
    'status': 'warning',
    'title': 'This link has used up its tries',
    'subtitle': 'You tried 3 usernames that were already taken. You can request an account again tomorrow, once this link has expired.',
    'extra': [{'kind': 'link', 'text': 'Already have an account?', 'label': 'Sign in', 'href': '/login'}],
}
CHECK_LIMIT = "You’ve used up this link’s availability checks. You can still submit; if the name is taken we’ll tell you."
SCREEN1_429 = ("We’ve had too many requests in a short time. Wait a while, then try again.",
               "We’ve had too many requests in a short time. Try again in {retryAfter}.")


def literal(node):
    """The node without its `<field>Key` catalog siblings (lint-chart-keys pins those): the English literal is what these checks compare."""
    if isinstance(node, dict):
        return {k: literal(v) for k, v in node.items() if not (k.endswith('Key') and isinstance(v, str) and v.startswith('app.'))}
    if isinstance(node, list):
        return [literal(v) for v in node]
    return node


def check_every_intake_answer_is_mapped(chart):
    f = []
    got = forms(chart)
    req, conf = got['request-access'], got['request-access-confirm']
    for label, entries, want in (
            ('screen 1 submit', req['submitPost']['responses'], ['202', '400', '429', '409:ConsentTextChanged', '409:ConsentNotOffered']),
            ('screen 2 check', conf['fieldChecks'][0]['answers'],
             ['200:available', '200:unavailable', '200:limit', '200:expired', '400', '429']),
            ('screen 2 submit', conf['submitPost']['responses'],
             ['200:filed', '200:unavailable', '200:expired', '200:limit', '400', '429'])):
        if whens(entries) != want:
            f.append(f'{label}: answers mapped {whens(entries)}, want {want} (retry, 5xx and no answer are `otherwise`)')
    if not req['submitPost'].get('otherwise') or not conf['submitPost'].get('otherwise') or not conf['fieldChecks'][0].get('otherwise'):
        f.append('an `otherwise` is missing')
    by = {whens([e])[0]: e for e in conf['submitPost']['responses']}
    if literal(by.get('200:limit', {}).get('result')) != SUBMIT_LIMIT:
        f.append(f'submit limit result {by.get("200:limit", {}).get("result")}, want {SUBMIT_LIMIT}')
    by = {whens([e])[0]: e for e in conf['fieldChecks'][0]['answers']}
    lim = by.get('200:limit', {})
    if (lim.get('validateStatus'), lim.get('message')) != ('warning', CHECK_LIMIT):
        f.append(f'check limit {(lim.get("validateStatus"), lim.get("message"))}, want warning / {CHECK_LIMIT!r}')
    if literal(conf.get('validationMessages')) != [{'name': 'username', 'requiredMessage': 'Choose a username.'}]:
        f.append(f'empty-username copy {conf.get("validationMessages")}, want "Choose a username."')
    by = {whens([e])[0]: e for e in req['submitPost']['responses']}
    alert = by.get('429', {}).get('alert') or {}
    if (alert.get('description'), alert.get('retryAfterDescription')) != SCREEN1_429:
        f.append(f'screen 1 429 copy {(alert.get("description"), alert.get("retryAfterDescription"))}, want {SCREEN1_429}')
    # The two expired Results are one message for three cases (2.5), on both routes.
    exp = [e['result'] for e in conf['submitPost']['responses'] + conf['fieldChecks'][0]['answers']
           if whens([e]) == ['200:expired']]
    if len(exp) != 2 or exp[0] != exp[1]:
        f.append(f'the two expired Results differ or are missing: {exp}')
    return f


def countries(chart):
    schema = json.loads(forms(chart)['request-access']['stringSchema'])
    return schema['properties']['country']


def check_country_is_the_complete_iso_list(chart):
    f = []
    c = countries(chart)
    enum = c.get('enum') or []
    consts = [o.get('const') for o in c.get('oneOf') or []]
    if enum != consts:
        f.append('enum and oneOf consts differ (the Form refuses to render then)')
    if len(enum) != 249 or len(set(enum)) != 249:
        f.append(f'{len(enum)} codes ({len(set(enum))} unique), want the 249 of ISO 3166-1')
    bad = [x for x in enum if not (isinstance(x, str) and re.fullmatch(r'[A-Z]{2}', x))]
    if bad:
        f.append(f'not alpha-2 codes: {bad[:10]}')
    for code in ('NO', 'IT', 'US', 'GB', 'DE'):
        if code not in enum:
            f.append(f'{code} is missing')
    untitled = [o.get('const') for o in c.get('oneOf') or [] if not o.get('title')]
    if untitled:
        f.append(f'options with no title: {untitled[:10]}')
    try:
        import pycountry
    except ImportError:
        print('        pycountry not installed: the cross-check against it is skipped (the shape is checked)')
    else:
        want = {x.alpha_2 for x in pycountry.countries}
        if set(enum) != want:
            f.append(f'differs from pycountry: missing {sorted(want - set(enum))}, extra {sorted(set(enum) - want)}')
    return f


def check_legal_copy_comes_from_values(_chart):
    f = []
    docs = render('requestAccess.processingConsent=Acme Ltd processes this. Read our notice.',
                  'requestAccess.privacyPolicy.text=our notice',
                  'requestAccess.privacyPolicy.url=https://acme.example/privacy',
                  'requestAccess.newsletterConsent=Acme news please.')
    wd = Chart(docs).get('Form', 'request-access')['spec']['widgetData']
    props = json.loads(wd['stringSchema'])['properties']
    if props['consentProcessing']['title'] != 'Acme Ltd processes this. Read our notice.':
        f.append(f'processing consent label {props["consentProcessing"]["title"]!r} is not the value')
    if props['consentNewsletter']['title'] != 'Acme news please.':
        f.append(f'newsletter label {props["consentNewsletter"]["title"]!r} is not the value')
    link = next((c.get('link') for c in wd['checkboxes'] if c['name'] == 'consentProcessing'), None)
    if link != {'text': 'our notice', 'href': 'https://acme.example/privacy'}:  # no textKey: the catalog must not replace an operator's phrase
        f.append(f'privacy link {link} is not the values')
    return f



def check_newsletter_shows_no_optional_mark(chart):
    """The approved mockup draws the newsletter checkbox with no "(optional)" after it (frontend
    1.8.44's checkboxes[].hideOptionalMark). It is optional, so the Form would add the marker;
    the required processing consent never shows one, so it carries no such key."""
    f = []
    boxes = {c['name']: c for c in chart.get('Form', 'request-access')['spec']['widgetData']['checkboxes']}
    if boxes.get('consentNewsletter', {}).get('hideOptionalMark') is not True:
        f.append(f'consentNewsletter has no hideOptionalMark: true ({boxes.get("consentNewsletter")})')
    if 'hideOptionalMark' in boxes.get('consentProcessing', {}):
        f.append('consentProcessing is required: hideOptionalMark has nothing to hide there')
    return f


def source_problems(form):
    """What the form must carry so the texts of its two ticks come from the service and their versions go with the request."""
    f = []
    intake = INTAKE + 'config'
    if (form.get('publicSource') or {}).get('path') != intake:
        f.append(f'publicSource.path is {(form.get("publicSource") or {}).get("path")}, want {intake}')
    if form.get('submitNeedsSource') is not True:
        f.append('submitNeedsSource is not true: with the service unreadable the form could be sent, with the written labels standing in for its texts')
    picks = {p['name']: p for p in form.get('sourcePicks') or []}
    if sorted(picks) != ['newsletter', 'processing']:
        f.append(f'sourcePicks name {sorted(picks)}, want newsletter and processing')
    for name, want_from in (('processing', 'processing.texts'), ('newsletter', 'newsletter.texts')):
        p = picks.get(name, {})
        if (p.get('block'), p.get('from'), p.get('fallbackLanguage')) != ('consent', want_from, 'defaultLanguage'):
            f.append(f'pick {name}: {p}')
    boxes = {c['name']: c.get('fromPick') for c in form.get('checkboxes') or []}
    if boxes != {'consentProcessing': 'processing', 'consentNewsletter': 'newsletter'}:
        f.append(f'checkboxes fromPick {boxes}')
    body = {b['key']: b for b in (form.get('submitPost') or {}).get('bodyFromPicks') or []}
    if (body.get('processingConsentVersion', {}).get('pick'), body.get('newsletterConsentVersion', {}).get('pick'),
            body.get('newsletterConsentVersion', {}).get('onlyWhenChecked')) != ('processing', 'newsletter', 'consentNewsletter') or \
            any(b.get('field') != 'version' for b in body.values()):
        f.append(f'bodyFromPicks {body}: both versions, the newsletter one only with a yes')
    if sorted(body) != ['newsletterConsentVersion', 'processingConsentVersion']:
        f.append(f'bodyFromPicks keys {sorted(body)}: no `website` or other key is sent')
    answers = {}
    for e in (form.get('submitPost') or {}).get('responses') or []:
        w = e.get('when') or {}
        if w.get('status') == [409] and w.get('bodyField') == 'code':
            answers[tuple(w.get('equals') or [])] = e.get('changedSource')
    if sorted(answers) != [('ConsentNotOffered',), ('ConsentTextChanged',)]:
        f.append(f'409 answers {sorted(answers)}, want ConsentTextChanged and ConsentNotOffered, each its own')
    changed = answers.get(('ConsentTextChanged',)) or {}
    if changed.get('namesFrom') != 'fields' or changed.get('fieldMap') != {'processingConsentVersion': 'consentProcessing', 'newsletterConsentVersion': 'consentNewsletter'}:
        f.append(f'ConsentTextChanged: {changed}')
    if (changed.get('alert') or {}).get('type') != 'warning' or not changed.get('fieldMessage'):
        f.append('ConsentTextChanged needs its alert (warning) and the line under the unticked box')
    if (answers.get(('ConsentNotOffered',)) or {}).get('namesFrom') != 'fields':
        f.append('ConsentNotOffered does not name its fields from `fields`')
    return f


def check_the_ticks_read_their_texts_from_the_service(chart):
    form = chart.get('Form', 'request-access')['spec']['widgetData']
    f = source_problems(form)
    # CONTROL: each guarded key, taken away, is found (a check that cannot fail guards nothing).
    for label, mutate in (('submitNeedsSource', lambda w: w.pop('submitNeedsSource')),
                          ('a pick', lambda w: w['sourcePicks'].pop()),
                          ('a version', lambda w: w['submitPost']['bodyFromPicks'].pop()),
                          ('the 409 answers', lambda w: w['submitPost']['responses'].pop())):
        copy = json.loads(json.dumps(form))
        mutate(copy)
        if not source_problems(copy):
            f.append(f'the check does not notice that {label} is gone')
    return f


def check_no_dead_ends_and_a_trail(chart):
    """SH-P1: both pages carry the three-step trail (this page is step 1 or 2), and no result state is a dead end:
    "Check your inbox" offers a different email (the card's own sign-in line under it leads to sign in), "with an administrator" offers Back to sign in,
    and an expired link also Sign in."""
    f = []
    for page, trail, cur in (('page-request-access', 'request-access-trail', 0), ('page-request-access-confirm', 'request-access-confirm-trail', 1)):
        root = chart.get('Flex', page)['spec']['widgetData']
        if root['items'][0].get('resourceRefId') != trail:
            f.append(f'{page}: the trail is not the first item ({root["items"][0]})')
        w = chart.get('Steps', trail)['spec']['widgetData']
        if (w['current'], [i['title'] for i in w['items']]) != (cur, ['Your details', 'Confirm your email', 'Approval']):
            f.append(f'{trail}: wrong steps or current step ({w["current"]})')
    form = chart.get('Form', 'request-access')['spec']['widgetData']
    sent = [r for r in form['submitPost']['responses'] if r['when'].get('status') == [202]][0]['result']
    hrefs = {(a['kind'], a.get('href')) for a in sent.get('extra', [])}
    if hrefs != {('reopen', None)}:
        f.append(f'"Check your inbox" actions: {hrefs}')
    if [a.get('clear') for a in sent.get('extra', []) if a['kind'] == 'reopen'] != [True]:
        f.append('"Use a different email" must carry clear: true (the form comes back empty, ticks included: the consent belongs to the address just used)')
    conf = chart.get('Form', 'request-access-confirm')['spec']['widgetData']['submitPost']
    filed = [r for r in conf['responses'] if r['when'].get('equals') == ['filed']][0]['result']
    if {(a['kind'], a['href']) for a in filed.get('extra', [])} != {('button', '/login')}:
        f.append(f'"filed" actions: {filed.get("extra")}')
    rs = chart.get('Form', 'request-access-resend')['spec']['widgetData']['submitPost']
    sent202 = [r for r in rs['responses'] if r['when'].get('status') == [202]][0]['result']
    if 'pending' not in sent202['title'] or 'sent a new link' not in sent202['title']:
        f.append(f'resend 202 must not say the address is known: {sent202["title"]!r}')
    if sorted(s for r in rs['responses'] for s in r['when'].get('status', [])) != [202, 400, 429] or 'alert' not in rs['otherwise']:
        f.append('resend: 202, 400 and 429 are mapped and anything else falls to an alert')
    if 'retryAfterDescription' not in [r for r in rs['responses'] if r['when'].get('status') == [429]][0]['alert']:
        f.append('resend 429 does not show the wait')
    rf = chart.get('Form', 'request-access-resend')['spec']['widgetData']
    if (rf.get('publicSource'), rf.get('visibleWhenSource')) != ({'path': INTAKE + 'config', 'fill': [{'forPath': 'submitCooldown.seconds', 'source': 'resendIntervalSeconds'}]}, {'field': 'resendEnabled', 'equals': True}):
        f.append(f'the resend form is not hidden unless the intake says resendEnabled: {rf.get("publicSource")} {rf.get("visibleWhenSource")}')
    if (rf.get('footerNoticeKey'), rf.get('footerNoticeParams')) != ('app.public.resend.lifetime-duration', {'duration': '{source:confirmationTtlSeconds|duration}'}) or (rf.get('publicSource') or {}).get('path') != INTAKE + 'config':
        f.append(f'the link lifetime is not read from the intake config: {rf.get("publicSource")} {rf.get("footerNoticeParams")}')
    if rf.get('publicSource', {}).get('fill') != [{'forPath': 'submitCooldown.seconds', 'source': 'resendIntervalSeconds'}] or 'submitCooldown' in rf:
        f.append(f'resend: the cooldown must be filled from the intake config, never a literal: {rf.get("publicSource")} {rf.get("submitCooldown")}')
    # The resend form drawn after a request was sent is the SAME form as the expired-link one (one define), minus the expired-link notice: right after
    # sending there is no newer link to look for. The notice stays on the expired-link one.
    sf = chart.get('Form', 'request-access-resend-sent')['spec']['widgetData']
    if any(k in sf for k in ('notice', 'noticeKey', 'noticeVariant')):
        f.append(f'the resend form after a request was sent carries the expired-link notice: {sf.get("notice")!r}')
    if not rf.get('notice') or rf.get('noticeKey') != 'app.public.resend.notice-expired':
        f.append(f'the expired-link resend form lost its notice: {rf.get("notice")!r} {rf.get("noticeKey")!r}')
    if {k: v for k, v in rf.items() if k not in ('notice', 'noticeKey', 'noticeVariant')} != sf:
        f.append('the two resend forms differ in more than the notice (they come from one define)')
    if sent.get('items') != [{'resourceRefId': 'request-access-resend-sent'}]:
        f.append(f'"Check your inbox" does not carry the resend form without the notice: {sent.get("items")}')
    sent_refs = {r['id']: r['name'] for r in chart.get('Form', 'request-access')['spec']['resourcesRefs']['items']}
    if sent_refs.get('request-access-resend-sent') != 'request-access-resend-sent':
        f.append(f'the request form does not reference the sent resend form: {sent_refs}')
    # The request page has ONE form: the resend form is drawn inside the confirm form's expired-link Results (their `items`), and the
    # request page says so in one line with its two links.
    def reaches(root):
        return {r['name'] for r in chart.get('Flex', root)['spec']['resourcesRefs']['items']}
    if 'request-access-resend-card' in reaches('page-request-access') or 'request-access-resend-card' in reaches('page-request-access-confirm'):
        f.append('the resend card is gone: the resend form lives in the expired-link Result')
    line = chart.get('Markdown', 'request-access-sign-in')['spec']['widgetData']
    if not ('](/login)' in line['markdown'] and '](/public/request-access-confirm)' in line['markdown']) or not line.get('markdownKey'):
        f.append(f'the one line under the request form does not link Sign in and Get a new link: {line}')
    expired = [conf['requiresExtras']['result']] + [r['result'] for r in conf['responses'] if r['when'].get('equals') == ['expired']]
    for r in expired:
        if r.get('items') != [{'resourceRefId': 'request-access-resend'}]:
            f.append(f'an expired link does not carry the resend form: {r.get("items")}')
        if any(a['kind'] == 'button' for a in r.get('extra', [])):
            f.append(f'an expired link still has a request-again button: {r.get("extra")}')
        if ('link', '/login') not in {(a['kind'], a['href']) for a in r.get('extra', [])}:
            f.append(f'an expired link has no Sign in: {r.get("extra")}')
        if ('link', '/public/request-access') not in {(a['kind'], a['href']) for a in r.get('extra', [])}:
            f.append(f'an expired link has no way on where the intake sends no new links: {r.get("extra")}')
        if r.get('subtitleKey') != 'app.public.request-access-confirm.link-expired-text':
            f.append(f'an expired link does not say that a link works once: {r.get("subtitle")!r}')
    return f


def check_country_carries_the_localization_marker(chart):
    """The country names are localized in the browser from the ISO code only when the property says so."""
    f = []
    c = countries(chart)
    if c.get('format') != 'iso3166-alpha2':
        f.append(f"country property format is {c.get('format')!r}, want 'iso3166-alpha2' (frontend >= 1.8.193)")
    return f


def check_consent_labels_are_generic_translated_and_overridable(_chart):
    """The first tick is a NOTICE the person confirms having read, not a consent: the chart's stand-in is one catalogue sentence with no
    parameter (a visitor reads it in their language, and no operator or service name reaches it); the newsletter tick still names the
    operator when one is set. An operator whose legal text must be verbatim sets processingConsent / newsletterConsent:
    a value that is set is the literal alone, with NO key (a key always replaces the literal beside it)."""
    f = []
    schema = lambda docs: json.loads(Chart(docs).get('Form', 'request-access')['spec']['widgetData']['stringSchema'])['properties']
    # With no privacy policy address (the default) the sentence does not mention a policy and there is no link: never a link to nowhere.
    bare = Chart(render()).get('Form', 'request-access')['spec']['widgetData']
    bare_proc = json.loads(bare['stringSchema'])['properties']['consentProcessing']
    consent_box = next(c for c in bare['checkboxes'] if c['name'] == 'consentProcessing')
    if 'link' in consent_box or bare_proc.get('titleKey') != 'app.public.request-account-fields.notice-read-title' or bare_proc.get('titleParams') is not None:
        f.append(f'with no privacy address the first tick must carry no link and the notice-read key with no params: {consent_box} {bare_proc}')
    if bare_proc['title'] != 'I have read the privacy notice and I understand how my details are used.':
        f.append(f'the English literal beside the key is not the notice sentence: {bare_proc["title"]!r}')
    for word in ('agree', 'consent', 'processes', 'operator'):
        if word in bare_proc['title']:
            f.append(f'the first tick says {word!r}: it is a notice the person has read, not a consent')
    URL = 'requestAccess.privacyPolicy.url=https://acme.example/privacy'
    render_url = lambda *a: render(URL, *a)  # noqa: E731
    props = schema(render_url())
    proc, news = props['consentProcessing'], props['consentNewsletter']
    blob = json.dumps([proc, news])
    for word in ('Krateo', 'Agentiko', 'demo'):
        if word in blob:
            f.append(f'the default consent copy names {word!r}: a product or deployment, not a neutral default')
    # No name set: the catalog's own entry for the generic wording, no parameter (a parameter would carry English into Italian).
    if (proc.get('titleKey'), proc.get('titleParams')) != ('app.public.request-account-fields.notice-read-title', None):
        f.append(f'default first tick is not the notice entry with no params: {proc}')
    if (news.get('titleKey'), news.get('titleParams')) != ('app.public.request-access-fields.consent-newsletter-default-title', None):
        f.append(f'default newsletter consent is not the unnamed entry with no params: {news}')
    # A name set is the parameter of the newsletter entry that has a slot for it; the first tick never carries one (a service name is not used at all).
    for sets, nkey, nparams in (
            (('requestAccess.operator=Acme Ltd', 'requestAccess.service=the Acme cloud'), 'consent-newsletter-title', {'operator': 'Acme Ltd'}),
            (('requestAccess.operator=Acme Ltd',), 'consent-newsletter-title', {'operator': 'Acme Ltd'}),
            (('requestAccess.service=the Acme cloud',), 'consent-newsletter-default-title', None)):
        o = schema(render_url(*sets))
        got = (o['consentProcessing'].get('titleKey'), o['consentProcessing'].get('titleParams'), o['consentNewsletter'].get('titleKey'), o['consentNewsletter'].get('titleParams'))
        want = ('app.public.request-account-fields.notice-read-title', None, 'app.public.request-access-fields.' + nkey, nparams)
        if got != want:
            f.append(f'{sets}: keys and params {got}, want {want}')
        if any(n in o['consentProcessing']['title'] for n in ('Acme Ltd', 'the Acme cloud')):
            f.append(f'{sets}: the first tick names the operator or the service: {o["consentProcessing"]["title"]!r}')
    own = schema(render_url('requestAccess.processingConsent=Acme verbatim. privacy policy', 'requestAccess.newsletterConsent=Acme news'))
    for name, want in (('consentProcessing', 'Acme verbatim. privacy policy'), ('consentNewsletter', 'Acme news')):
        if own[name] != {'type': 'boolean', 'title': want}:
            f.append(f'{name} set by the operator must be the literal alone, with no key and no params (a key would replace it): {own[name]}')
    # Per locale: a map of locale to text. The chart sends the English as the literal and the map beside it (the
    # frontend picks the visitor's locale, else en, else the literal); still no key.
    loc = schema(render_url('requestAccess.processingConsentI18n.en=Acme EN text. privacy policy', 'requestAccess.processingConsentI18n.it=Testo Acme. informativa',
                        'requestAccess.newsletterConsentI18n.it=Solo italiano'))
    if loc['consentProcessing'] != {'type': 'boolean', 'title': 'Acme EN text. privacy policy',
                                    'titleLocales': {'en': 'Acme EN text. privacy policy', 'it': 'Testo Acme. informativa'}}:
        f.append(f'a locale map must be the English literal plus titleLocales, no key: {loc["consentProcessing"]}')
    if loc['consentNewsletter'].get('titleLocales') != {'it': 'Solo italiano'} or 'titleKey' in loc['consentNewsletter']:
        f.append(f'a map with no en still carries the map and no key: {loc["consentNewsletter"]}')
    # The privacy link's phrase per locale: the map is the English literal plus textLocales (found inside each locale's label), no key.
    def link(*sets):
        wd = Chart(render_url(*sets)).get('Form', 'request-access')['spec']['widgetData']
        return next(c['link'] for c in wd['checkboxes'] if c['name'] == 'consentProcessing')
    got = link('requestAccess.privacyPolicy.textI18n.en=privacy policy', 'requestAccess.privacyPolicy.textI18n.it=informativa sulla privacy')
    if (got.get('text'), got.get('textLocales'), 'textKey' in got) != ('privacy policy', {'en': 'privacy policy', 'it': 'informativa sulla privacy'}, False):
        f.append(f'a phrase map must be the English phrase plus textLocales, no key: {got}')
    if 'textLocales' in link():
        f.append('the default phrase is a string with the catalog key, not a map')
    dflt = link()
    if (dflt.get('text'), dflt.get('textKey')) != ('privacy notice', 'app.public.request-access.notice-read-phrase'):
        f.append(f'the stand-in label\'s link phrase is not "privacy notice" with its own key: {dflt}')
    if 'privacy notice' not in schema(render_url())['consentProcessing']['title']:
        f.append('the phrase that becomes the link is not inside the stand-in label')
    # An operator's own phrase beside the stand-in stays theirs: no catalogue key replaces it.
    own_phrase = link('requestAccess.privacyPolicy.text=our notice')
    if (own_phrase.get('text'), 'textKey' in own_phrase) != ('our notice', False):
        f.append(f'an operator phrase must be the literal alone: {own_phrase}')
    # PRECEDENCE, not a merge: both set, the map wins; the string is used only without a map.
    both = schema(render_url('requestAccess.processingConsent=Plain string text', 'requestAccess.processingConsentI18n.en=Map english text',
                         'requestAccess.processingConsentI18n.it=Map italian text'))['consentProcessing']
    if (both['title'], both.get('titleLocales'), 'titleKey' in both) != ('Map english text', {'en': 'Map english text', 'it': 'Map italian text'}, False):
        f.append(f'with both set the map must win and the string be ignored: {both}')
    only_string = schema(render_url('requestAccess.processingConsent=Plain string text'))['consentProcessing']
    if only_string != {'type': 'boolean', 'title': 'Plain string text'}:
        f.append(f'string only is the literal alone: {only_string}')
    no_en = schema(render_url('requestAccess.processingConsent=Plain string text', 'requestAccess.processingConsentI18n.it=Solo italiano'))['consentProcessing']
    if (no_en['title'], no_en['titleLocales']) != ('Plain string text', {'it': 'Solo italiano'}):
        f.append(f'a map with no en keeps the string as the literal beside it: {no_en}')
    # Empty means generic, for either shape of "nothing".
    for sets in (('requestAccess.processingConsent=',), ('requestAccess.processingConsent=null',), ('requestAccess.processingConsentI18n=null',)):
        if 'titleKey' not in schema(render_url(*sets))['consentProcessing']:
            f.append(f'{sets[0]} must mean the generic keyed sentence')
    return f


def notice_link_problems(form, address):
    """The link that goes with the service's text of the processing tick: its address comes from the chosen entry (`noticeUrl`), else from the
    chart's own address, and when there is neither the form must draw no link. `address` is what the values gave ('' for nothing)."""
    f = []
    box = next((c for c in form.get('checkboxes') or [] if c['name'] == 'consentProcessing'), {})
    link = box.get('sourceLink')
    if not isinstance(link, dict):
        return ['the processing tick has no sourceLink: a service text that refers to a notice would carry no link, or the written one']
    if link.get('from') != 'noticeUrl':
        f.append(f'sourceLink.from is {link.get("from")!r}: the address must come from the SAME entry as the text (noticeUrl)')
    if link.get('href', '') != address:
        f.append(f'sourceLink.href is {link.get("href", "")!r}, want {address!r}: the chart address only as the fallback, and never an empty or invented one')
    if not (link.get('text') or '').strip():
        f.append('sourceLink has no words')
    if link.get('text') == 'Read the privacy notice' and link.get('textKey') != 'app.public.request-access.privacy-notice-link':
        f.append(f'the default words need their catalogue key: {link}')
    if any(v == '' for v in link.values()):
        f.append(f'an empty value in sourceLink would draw a link to nowhere: {link}')
    if 'link' in box and not address:
        f.append(f'a written link without an address: {box["link"]}')
    return f


def check_the_notice_link_never_points_nowhere(chart):
    f = []
    address = 'https://acme.example/privacy'
    for sets, want in (((), ''), (('requestAccess.privacyPolicy.url=' + address,), address)):
        form = Chart(render(*sets)).get('Form', 'request-access')['spec']['widgetData']
        f += [f'{sets or "no address"}: {p}' for p in notice_link_problems(form, want)]
    # CONTROL: a link with a made-up address, or one without the entry's address, is found.
    form = Chart(render()).get('Form', 'request-access')['spec']['widgetData']
    for label, mutate in (('an address of its own', lambda w: next(c for c in w['checkboxes'] if c['name'] == 'consentProcessing')['sourceLink'].update(href='https://invented.example/x')),
                          ('the entry address gone', lambda w: next(c for c in w['checkboxes'] if c['name'] == 'consentProcessing')['sourceLink'].update({'from': 'other'})),
                          ('no sourceLink', lambda w: next(c for c in w['checkboxes'] if c['name'] == 'consentProcessing').pop('sourceLink'))):
        copy = json.loads(json.dumps(form))
        mutate(copy)
        if not notice_link_problems(copy, ''):
            f.append(f'the check does not notice {label}')
    return f


def check_both_pages_open_on_the_brand_frame(chart):
    """A public page has no PageHeader (the shell's header is not drawn outside the shell), so its heading and its
    brand mark come from the Card's `brand` frame, as the sign-in card's do: the Form's title becomes the page's one
    h1 in the display face, under the logo band. Without it both pages had no h1 and no brand (visual audit P25/C5)."""
    f = []
    for card in ('request-access-card', 'request-access-confirm-card'):
        if chart.get('Card', card)['spec']['widgetData'].get('brand') is not True:
            f.append(f'{card} is not a brand frame (brand: true): its page has no h1 and no brand mark')
    return f


def check_no_address_no_form(_chart):
    """The first tick is a notice the person confirms having read, so with nothing to link it to the form is not offered: the tick carries
    `withoutLinkResult` (one sentence, one key, nothing else), the browser decides at run time whether it applies. An operator's own text keeps
    the form as it always was (no such field), whatever the address."""
    f = []
    tick = lambda *sets: next(c for c in Chart(render(*sets)).get('Form', 'request-access')['spec']['widgetData']['checkboxes'] if c['name'] == 'consentProcessing')  # noqa: E731
    want = {'status': 'info', 'title': 'Requests for an account can’t be made here at the moment.', 'titleKey': 'app.public.request-access.not-offered-title'}
    for label, sets in (('no address', ()), ('an address', ('requestAccess.privacyPolicy.url=https://acme.example/privacy',)),
                        ('a named operator', ('requestAccess.operator=Acme Ltd',))):
        got = tick(*sets).get('withoutLinkResult')
        if got != want:
            f.append(f'{label}: withoutLinkResult is {got}, want {want}')
    for label, sets in (('own text', ('requestAccess.processingConsent=Acme verbatim.',)),
                        ('own text per language', ('requestAccess.processingConsentI18n.en=Acme verbatim.',))):
        if 'withoutLinkResult' in tick(*sets):
            f.append(f'{label}: an operator\'s own text must keep the form as it was, but the tick carries withoutLinkResult')

    # own text and NO address: the form stays as it was (the tick is there, nothing stands in its place), the text has no link, and no sentence of ours
    sets = ('requestAccess.processingConsent=Acme verbatim.',)
    form = Chart(render(*sets)).get('Form', 'request-access')['spec']['widgetData']
    own = tick(*sets)
    if 'Acme verbatim.' not in json.dumps(form, ensure_ascii=False):
        f.append('own text, no address: the form does not carry the operator\'s text')
    if own.get('link') is not None:
        f.append(f'own text, no address: the tick must have no link of the operator\'s, it has {own.get("link")}')
    if any(w in json.dumps(own, ensure_ascii=False) for w in ('not-offered-title', 'can’t be made here')):
        f.append('own text, no address: the sentence that stands in place of the form is on the tick')
    # CONTROL: the check reads the field, it does not take its presence for granted.
    if want == {} or tick().get('withoutLinkResult', {}).get('titleKey') != want['titleKey']:
        f.append('the key of the sentence is not the catalogue\'s')
    # whoever cannot ask has no step 1: the request page's trail hides while the form is not offered; the confirm page's trail does not (that page has no such form)
    if Chart(render()).get('Steps', 'request-access-trail')['spec']['widgetData'].get('hideWhenFormNotOffered') is not True:
        f.append('the request page\'s trail does not hide while the form is not offered')
    if 'hideWhenFormNotOffered' in Chart(render()).get('Steps', 'request-access-confirm-trail')['spec']['widgetData']:
        f.append('the confirm page\'s trail must not carry hideWhenFormNotOffered')
    # the way back stays: the card's own line leads to sign in
    line = Chart(render()).get('Markdown', 'request-access-sign-in')['spec']['widgetData']['markdown']
    if '(/login)' not in line:
        f.append(f'the way back to sign in is not in the card\'s line: {line!r}')
    return f


CHECKS = [check_rbac_is_exactly_what_the_roots_reach, check_the_comparison_fails_on_a_mutation, check_the_notice_link_never_points_nowhere,
          check_bound_to_the_public_user_only, check_roots_are_public_routes_not_nav_entries,
          check_namespace_created_not_kept_and_holds_everything, check_forms_post_only_to_the_intake,
          check_every_intake_answer_is_mapped, check_country_is_the_complete_iso_list,
          check_legal_copy_comes_from_values, check_newsletter_shows_no_optional_mark, check_the_ticks_read_their_texts_from_the_service, check_no_dead_ends_and_a_trail,
          check_country_carries_the_localization_marker, check_both_pages_open_on_the_brand_frame, check_consent_labels_are_generic_translated_and_overridable, check_no_address_no_form]


def crd_schemas(crds_dir):
    out = {}
    for path in glob.glob(os.path.join(crds_dir, 'templates', '*.crd.yaml')):
        doc = yaml.safe_load(open(path, encoding='utf-8'))
        if not doc or doc.get('kind') != 'CustomResourceDefinition' or doc['spec'].get('group') != WIDGET_GROUP:
            continue
        for ver in doc['spec']['versions']:
            out[(doc['spec']['names']['kind'], ver['name'])] = (doc['spec']['names']['plural'],
                                                                ver['schema']['openAPIV3Schema'])
    return out


def undeclared(value, schema, path=''):
    """Paths in `value` the structural schema neither declares nor preserves. A CRD schema without
    additionalProperties does not REJECT an unknown field in JSON-Schema terms (the apiserver prunes
    it, or refuses it under strict field validation), so a plain jsonschema pass would miss exactly
    the failure that matters: a key the deployed CRD does not know. Same rule as lint-pinned-crds."""
    bad = []
    if not isinstance(schema, dict) or schema.get('x-kubernetes-preserve-unknown-fields'):
        return bad
    if isinstance(value, dict):
        props = schema.get('properties') or {}
        extra = schema.get('additionalProperties')
        for key, sub in value.items():
            here = f'{path}.{key}' if path else key
            if key in props:
                bad += undeclared(sub, props[key], here)
            elif isinstance(extra, dict):
                bad += undeclared(sub, extra, here)
            elif not props and extra is None:
                continue  # an opaque object: neither properties nor additionalProperties
            elif extra in (None, False):
                bad.append(here)
    elif isinstance(value, list) and isinstance(schema.get('items'), dict):
        for i, sub in enumerate(value):
            bad += undeclared(sub, schema['items'], f'{path}[{i}]')
    return bad


def validate(chart, crds_dir):
    import jsonschema
    schemas = crd_schemas(crds_dir)
    problems = []
    widgets = [d for d in chart.docs if group_of(d['apiVersion']) == WIDGET_GROUP]
    # The validator's own control: an undeclared key must be refused, or a pass means nothing.
    form = json.loads(json.dumps(chart.get('Form', 'request-access')))
    form['spec']['widgetData']['notAFormKey'] = True
    plural, schema = schemas.get(('Form', 'v1beta1'), (None, None))
    if schema is None or 'spec.widgetData.notAFormKey' not in undeclared(form, schema):
        problems.append('an undeclared widgetData key was not reported: validation is not live')
    for d in widgets:
        key = (d['kind'], d['apiVersion'].split('/')[1])
        if key not in schemas:
            problems.append(f'{d["kind"]}/{d["metadata"]["name"]}: no CRD for {key}')
            continue
        plural, schema = schemas[key]
        if plural != plural_of(d):
            problems.append(f'{d["kind"]}: the CRD plural is {plural}, the refs and the Role say {plural_of(d)}')
        for e in jsonschema.Draft7Validator(schema).iter_errors(d):
            problems.append(f'{d["kind"]}/{d["metadata"]["name"]} {".".join(map(str, e.path))}: {e.message[:200]}')
        for path in undeclared(d, schema):
            problems.append(f'{d["kind"]}/{d["metadata"]["name"]} {path}: not declared by the CRD (widget CRDs are strict)')
    return problems, len(widgets)


def main():
    args = sys.argv[1:]
    crds_dir = None
    if '--crds' in args:
        i = args.index('--crds')
        crds_dir = args[i + 1]
        del args[i:i + 2]
    chart = Chart(render())
    failed = 0
    for check in CHECKS:
        try:
            problems = check(chart)
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, ValueError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    total = len(CHECKS)
    if crds_dir:
        total += 1
        problems, n = validate(chart, crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {n} rendered widgets validate against the CRDs in {crds_dir}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed{"" if crds_dir else " (widgets NOT validated: no --crds)"}')
    return failed


if __name__ == '__main__':
    sys.exit(main())
